"""Production steps. Every step reads/writes the project through store.edit() so the UI
(which polls project.json) always sees live status. Steps are idempotent: already-done
items are skipped unless force=True."""
from __future__ import annotations

import copy
import io
import json
import math
import threading
import shutil
import time
import traceback
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

from . import media, qa, runs, settings, store
from .agents import crew
from .agents import skills as sk
from .providers.dashscope import DashScope, DashScopeError, VOICES

Progress = Callable[[int, int, str], None]


def _noop(done, total, label):  # noqa: D401
    pass


class Cancelled(Exception):
    pass


def _check(pid):
    if store.runtime(pid).get("cancel"):
        raise Cancelled()


# ====================================================================== media backend
class Media:
    """Real DashScope generation (with V2 cost tracking & error audit), or a free local mock."""

    def __init__(self, pid: str):
        self.pid = pid
        self.s = settings.load()
        self.mode = settings.media_mode(self.s)
        self._tl = threading.local()     # per-thread: workers share one Media, each call has its own cost/key
        self.ds = DashScope(self.s, audit_hook=self._on_audit, task_hook=self._on_task) if self.mode == "real" else None

    def _on_task(self, event: str, *, task_id: str, kind: str, model: str, out) -> None:
        # spec §10.1: remember remote tasks until their result is on disk
        if event == "submitted":
            runs.task_submitted(self.pid, task_id=task_id, kind=kind, model=model, out=Path(out),
                                key=getattr(self._tl, "key", ""), est_cost=getattr(self._tl, "cost", 0.0))
        elif event == "done":
            runs.task_finished(self.pid, task_id)

    def _on_audit(self, rec: dict) -> None:
        cost = getattr(self._tl, "cost", 0.0) if rec.get("final_status") == "succeeded" else 0.0
        qa.record_cost_and_call(self.pid, cost, rec)

    def cancelled(self) -> bool:
        return bool(store.runtime(self.pid).get("cancel"))

    def image(self, prompt: str, out: Path, size: str, refs: list[Path] | None = None, negative: str = "",
              title: str = "", mock_text: str = "") -> Path:
        if self.ds:
            self._tl.key = runs.request_key(kind="image", model=self.s.get("image_model"), prompt=prompt,
                                                 size=size, refs=list(refs or []), negative=negative)
            reused = runs.take_recovered(self.pid, self._tl.key)
            if reused:
                return reused
            est = qa.estimate_cost_cny("image")
            qa.check_budget(self.pid, est, self.s)
            self._tl.cost = est
            return self.ds.image(prompt, out, size=size, refs=refs, negative=negative, cancelled=self.cancelled)
        w, h = (int(x) for x in size.split("*"))
        scale = 1280 / max(w, h)
        return media.placeholder_image(out, title or "画面", mock_text or prompt[:160],
                                       (int(w * scale) // 2 * 2, int(h * scale) // 2 * 2), refs=refs)

    def music(self, prompt: str, out: Path) -> Path:
        if not self.ds:
            raise RuntimeError("模拟模式不调用配乐模型")
        est = qa.UNIT_COST_CNY.get("music", 0.1)
        qa.check_budget(self.pid, est, self.s)
        self._tl.cost = est
        return self.ds.music(prompt, out)

    def tts(self, text: str, out: Path, voice: str, instructions: str = "") -> Path:
        if self.ds:
            est = qa.estimate_cost_cny("tts")
            qa.check_budget(self.pid, est, self.s)
            self._tl.cost = est
            return self.ds.tts(text, out, voice=voice, instructions=instructions)
        return media.silent_wav(out, max(1.2, len(text) * 0.23))

    def post_lipsync(self, video_path: Path, audio_path: Path, out: Path) -> Path:
        if not self.ds:
            return video_path
        est = qa.UNIT_COST_CNY.get("lipsync", 0.60)
        qa.check_budget(self.pid, est, self.s)
        self._tl.cost = est
        return self.ds.post_lipsync(video_path, audio_path, out, cancelled=self.cancelled)

    def video(self, prompt: str, out: Path, *, mode: str, image: Path | None, last_image: Path | None = None,
              refs: list[Path], audio: Path | None, duration: int, aspect: str, negative: str,
              movement: str, model: str | None = None, shot: dict | None = None) -> tuple[Path, bool]:
        """Returns (path, is_real_model_output)."""
        if model is None and shot is not None:
            model = route_model(shot, mode=mode, audio=audio, last_image=last_image, s=self.s)
        if self.ds and mode != "animatic":
            strat = resolve_dialogue_strategy(shot, self.s) if (shot and audio is not None) else ""
            if strat == "tts_drive" and model is None:
                model = "wan2.7-i2v"
            primary = model or self.s.get("video_model", "wan3.0-video")
            # Wan 3.0 rejects any audio next to a first frame, so "drive" means post lip-sync there.
            use_post_lip = audio is not None and last_image is None and (
                strat == "post_lipsync" or (strat == "wan3_drive" and primary.startswith("wan3")))
            drive_audio = None if use_post_lip else audio
            if use_post_lip:   # without the audio, "开口说话" can make the model burn made-up captions into the picture
                prompt = f"{prompt} 画面中不出现任何字幕、文字或水印。"

            self._tl.key = runs.request_key(kind="video", mode=mode, model=primary, prompt=prompt, image=image,
                                            last_image=last_image, audio=drive_audio, duration=duration, aspect=aspect,
                                            post_lip=use_post_lip)
            reused = runs.take_recovered(self.pid, self._tl.key)
            if reused:
                return reused, True
            res = (self.s.get("video_resolution") or "1080P").upper()
            est = qa.estimate_cost_cny("video", duration_s=duration, resolution=res, mode=mode)
            qa.check_budget(self.pid, est, self.s)
            self._tl.cost = est
            base_out = out.with_name(f"_raw_{out.name}") if use_post_lip else out
            try:
                p = self.ds.video(
                    prompt, base_out, mode=mode, image=image, last_image=last_image, refs=refs, audio=drive_audio,
                    duration=duration, ratio=aspect, negative=negative, model=primary, cancelled=self.cancelled,
                )
            except DashScopeError as err1:
                fb = self.s.get("video_fallback_model") or "wan2.7-i2v"
                # Model or parameter mismatch on primary (e.g. wan3.0-video-prime on driving_audio / FLF): fallback cleanly
                if mode == "i2v" and fb and fb != primary and err1.category in ("Model Unavailable", "Invalid Parameters", "Invalid Endpoint"):
                    qa.check_budget(self.pid, est, self.s)
                    self._tl.cost = est
                    try:
                        p = self.ds.video(
                            prompt, base_out, mode=mode, image=image, last_image=last_image, refs=refs, audio=drive_audio,
                            duration=duration, ratio=aspect, negative=negative, model=fb, cancelled=self.cancelled,
                        )
                    except DashScopeError:
                        if last_image is not None:
                            est_kf = qa.estimate_cost_cny("video", duration_s=duration, resolution=res, mode="kf2v")
                            qa.check_budget(self.pid, est_kf, self.s)
                            self._tl.cost = est_kf
                            p = self.ds.video(
                                prompt, base_out, mode="kf2v", image=image, last_image=last_image, refs=refs, audio=None,
                                duration=duration, ratio=aspect, negative=negative, cancelled=self.cancelled,
                            )
                        else:
                            raise
                elif last_image is not None and mode == "i2v":
                    est_kf = qa.estimate_cost_cny("video", duration_s=duration, resolution=res, mode="kf2v")
                    qa.check_budget(self.pid, est_kf, self.s)
                    self._tl.cost = est_kf
                    p = self.ds.video(
                        prompt, base_out, mode="kf2v", image=image, last_image=last_image, refs=refs, audio=None,
                        duration=duration, ratio=aspect, negative=negative, cancelled=self.cancelled,
                    )
                else:
                    raise
            if use_post_lip and audio is not None:
                try:
                    synced = self.post_lipsync(p, audio, out)
                    p = media.restore_length(synced, p, out)
                    base_out.unlink(missing_ok=True)
                except Cancelled:
                    raise
                except Exception as e:  # keep the paid clip with its voice line, and let QA fail it
                    media.mux_audio(p, audio, out)
                    media.lipsync_failure_marker(out).write_text(str(e)[:300], encoding="utf-8")
                    Path(p).unlink(missing_ok=True)
                    p = out
            return p, True
        if image is None:
            raise RuntimeError("没有首帧图，无法做动态分镜")
        return media.animatic(image, out, duration, media.frame_size(aspect), movement), False


# ====================================================================== model routing (spec §11)
WIDE_SIZES = ("大远景", "远景", "全景")
CLOSE_SIZES = ("特写", "大特写", "近景")


def shot_type(shot: dict) -> str:
    """portrait | state_change | scenic | other: the shot classes used in the Wan 3.0 comparison."""
    if qa.shot_has_state_transition(shot):
        return "state_change"
    if shot.get("shot_size") in WIDE_SIZES and not shot.get("characters"):
        return "scenic"
    if shot.get("shot_size") in CLOSE_SIZES and shot.get("characters"):
        return "portrait"
    return "other"


def route_model(shot: dict, *, mode: str, audio=None, last_image=None, s: dict | None = None) -> str | None:
    """Model for a shot from settings.video_model_routes; None keeps the default. Lip-sync shots
    (driving audio) and first+last-frame shots always keep the default model."""
    s = s or settings.load()
    routes = s.get("video_model_routes") or {}
    if not routes or mode != "i2v" or audio is not None or last_image is not None:
        return None
    return routes.get(shot_type(shot)) or None


# ====================================================================== V3 lip-sync, physics & continuity (spec §3.2, §3.3)
HIGH_MOTION_WORDS = ("奔跑", "冲进", "撞开", "推门", "海浪", "暴雨", "涉水", "火焰", "点燃", "火柴", "划燃", "握紧",
                     "拿起", "递给", "拥抱", "滑倒", "攀爬", "旋转")
HIGH_MOTION_NEG = "穿模，物体互相穿透，手部畸形，多余手指，人物悬浮，动作瞬移，物理规律异常"


def speaker_face_visible(shot: dict) -> bool:
    """V3 §3.2.4: avoid forcing close-up lip-sync when the speaker's face is tiny or turned away."""
    if shot.get("shot_size") in WIDE_SIZES or shot.get("angle") in ("鸟瞰",):
        return False
    txt = " ".join(str(shot.get(k) or "") for k in ("action", "image_prompt", "video_prompt"))
    if any(w in txt for w in ("背对镜头", "背影", "远景剪影", "看不见脸")):
        return False
    return True


def resolve_dialogue_strategy(shot: dict | None, s: dict | None = None) -> str:
    """Return effective dialogue handling: wan3_drive | wan3_native | post_lipsync | tts_drive | overlay."""
    s = s or settings.load()
    if shot and not speaker_face_visible(shot):
        return "overlay"
    legacy = s.get("dialogue_audio", "tts_drive")
    if legacy in ("overlay", "native") and s.get("lipsync_strategy", "auto") == "auto":
        return "wan3_native" if legacy == "native" else "overlay"
    strat = s.get("lipsync_strategy", "auto")
    if strat in ("wan3_drive", "wan3_native", "post_lipsync", "tts_drive", "overlay"):
        return strat
    return "wan3_drive"


def dialogue_input(shot: dict, s: dict, mode: str = "i2v", end_kf=None) -> tuple[bool, str, bool]:
    """How a dialogue shot gets its voice: (send the TTS audio to the video step, text to add to the
    prompt, clip already carries the voice). Wide / turned-away shots stay overlay, mixed in at assembly."""
    if not shot.get("dialogue"):
        return False, "", False
    strat = resolve_dialogue_strategy(shot, s)
    if strat in ("wan3_drive", "tts_drive", "post_lipsync") and shot.get("audio") and mode == "i2v" and not end_kf:
        return True, "", True
    if strat == "wan3_native":
        return False, f" 【{shot.get('speaker','')}】说：“{shot['dialogue']}”", True
    return False, "", False


def needs_new_voice(qa_res: dict, shot: dict, s: dict) -> bool:
    """A mismatch in a TTS line cannot be fixed by rendering the picture again."""
    kinds = ["旁白语音与剧本不符"]
    if resolve_dialogue_strategy(shot, s) != "wan3_native":     # native dialogue is voiced by the video model
        kinds.append("台词语音与剧本不符")
    return any(r.startswith(tuple(kinds)) for r in qa_res.get("l1_failures") or [])


def physics_negative(shot: dict, base_neg: str = "") -> str:
    """Append anti-clipping / physics guardrails for high-motion or hand-interaction shots (V3 §3.3)."""
    txt = " ".join(str(shot.get(k) or "") for k in ("action", "image_prompt", "video_prompt", "movement"))
    if any(w in txt for w in HIGH_MOTION_WORDS):
        return f"{base_neg}，{HIGH_MOTION_NEG}".strip("，")
    return base_neg


def _tts_instructions(p: dict, shot: dict, narration: bool) -> str:
    """Extract concise acting/emotion instructions for qwen3-tts-instruct-flash (V3 §2.1)."""
    sc = p.get("script") or {}
    tone = (sc.get("tone") or "").strip()
    target = (shot.get("narration") if narration else shot.get("dialogue") or "").strip()
    if not narration and target:
        for scene in sc.get("scenes") or []:
            for line in scene.get("lines") or []:
                if line.get("type") == "dialogue" and (line.get("text") or "").strip() == target and line.get("emotion"):
                    return f"情绪：{line['emotion']}，语气自然真实"[:60]
    if narration:
        return f"沉稳叙事旁白，基调{tone or '温暖克制'}，吐字清晰自然"[:60]
    act = (shot.get("action") or "")[:30]
    return f"贴合画面情境（{act}），语气自然有电影表演感"[:60] if act else ""


def _chained_prev_frame(pid: str, p: dict, shot: dict) -> Path | None:
    """V3 §3.3: optional continuity frame from the previous shot when both share the same scene."""
    s0 = settings.load()
    if not (p.get("settings", {}).get("chain_last_frame") or s0.get("chain_last_frame")):
        return None
    shots = p.get("shots") or []
    idx = next((i for i, x in enumerate(shots) if x.get("id") == shot.get("id")), -1)
    if idx <= 0:
        return None
    prev = shots[idx - 1]
    if not shot.get("scene") or prev.get("scene") != shot.get("scene"):
        return None
    pdir = store.project_dir(pid)
    if prev.get("video"):
        vp = store.abspath(pid, prev["video"])
        if vp.exists():
            out = pdir / "keyframes" / f"_chain_{prev['id']}_to_{shot['id']}.jpg"
            try:
                return media.extract_frame(vp, out, last=True)
            except Exception:
                pass
    if prev.get("keyframe"):
        kp = store.abspath(pid, prev["keyframe"])
        if kp.exists():
            return kp
    return None


# ====================================================================== helpers
def _style(p: dict) -> tuple[str, str]:
    st = p["settings"]
    pos, neg = st.get("style_prompt", ""), st.get("negative_prompt", "")
    if not pos and st.get("style_id"):
        s = sk.style(st["style_id"])
        if s:
            pos, neg = s["positive_prompt"], s["negative_prompt"]
    return pos, neg


def anchor_by_name(p: dict, name: str) -> dict | None:
    if not name:
        return None
    for a in p["anchors"]:
        if a["name"] == name:
            return a
    for a in p["anchors"]:   # tolerant match: "林夏" vs "林夏(婚纱)"
        if name in a["name"] or a["name"] in name:
            return a
    return None


def shot_anchors(p: dict, shot: dict) -> list[dict]:
    out, seen = [], set()
    for n in (shot.get("characters") or []) + [shot.get("scene")] + (shot.get("props") or []):
        a = anchor_by_name(p, n)
        if a and a["id"] not in seen:
            out.append(a)
            seen.add(a["id"])
    return out


def _set_anchor(pid, aid, **kw):
    with store.edit(pid) as p:
        for a in p["anchors"]:
            if a["id"] == aid:
                a.update(kw)


def _set_shot(pid, sid, **kw):
    with store.edit(pid) as p:
        for s in p["shots"]:
            if s["id"] == sid:
                s.update(kw)


def _status(obj: dict, key: str, value: str, err: str = "") -> None:
    obj.setdefault("status", {})[key] = value
    if err:
        obj.setdefault("errors", {})[key] = err[:400]
    elif key in obj.get("errors", {}):
        obj["errors"].pop(key, None)


def _parallel(pid: str, items: list, fn, workers: int, progress: Progress, label: str) -> list[str]:
    errors: list[str] = []
    total = len(items)
    if not total:
        return errors
    done = 0
    progress(0, total, label)
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = {ex.submit(fn, it): it for it in items}
        for f in as_completed(futs):
            done += 1
            try:
                f.result()
            except Cancelled:
                errors.append("已取消")
            except Exception as e:  # noqa: BLE001
                errors.append(str(e)[:300])
                traceback.print_exc()
            progress(done, total, label)
    return errors


# ====================================================================== 1. script
def apply_script(pid: str, data: dict) -> dict:
    with store.edit(pid) as p:
        p["script"] = data
        if data.get("title"):
            p["title"] = data["title"]
        st = p["settings"]
        if not st.get("style_id") and not st.get("style_prompt") and data.get("style_suggestion"):
            s = sk.style(str(data["style_suggestion"]).split("(")[0].strip())
            if s:
                st["style_id"], st["style_name"] = s["id"], s["name_zh"]
                st["style_prompt"], st["negative_prompt"] = s["positive_prompt"], s["negative_prompt"]
        return p["script"]


# ====================================================================== 2. anchors
_PREFIX = {"character": "char", "scene": "scene", "prop": "prop"}


def _default_voice(p: dict, gender: str) -> str:
    used = {a.get("voice") for a in p["anchors"] if a.get("voice")}
    for v in VOICES:
        if (not gender or v["gender"] == gender) and v["id"] not in used:
            return v["id"]
    return "Cherry" if gender == "female" else "Ethan"


def apply_anchors(pid: str, data: dict) -> list[dict]:
    with store.edit(pid) as p:
        remove = set(data.get("remove") or [])
        p["anchors"] = [a for a in p["anchors"] if a.get("locked") or a["name"] not in remove]
        for item in data.get("anchors") or []:
            typ = item.get("type") if item.get("type") in _PREFIX else "prop"
            name = (item.get("name") or "").strip()
            if not name:
                continue
            ex = next((a for a in p["anchors"] if a["name"] == name), None)
            if ex:
                if ex.get("locked"):
                    continue
                changed = (item.get("visual_prompt") or "") != (ex.get("visual_prompt") or "")
                ex.update({k: item[k] for k in ("description", "visual_prompt", "gender", "age", "voice") if item.get(k)})
                if changed and ex.get("image") and not ex.get("uploaded"):
                    _status(ex, "image", "stale")
                continue
            n = sum(1 for a in p["anchors"] if a["type"] == typ) + 1
            aid = f"{_PREFIX[typ]}_{n}"
            while any(a["id"] == aid for a in p["anchors"]):
                n += 1
                aid = f"{_PREFIX[typ]}_{n}"
            a = {"id": aid, "type": typ, "name": name, "description": item.get("description", ""),
                 "visual_prompt": item.get("visual_prompt") or item.get("description", ""),
                 "gender": item.get("gender", ""), "age": item.get("age", ""), "image": "", "locked": False,
                 "status": {"image": "pending"}}
            if typ == "character":
                valid = {v["id"] for v in VOICES}
                a["voice"] = item.get("voice") if item.get("voice") in valid else _default_voice(p, item.get("gender", ""))
            p["anchors"].append(a)
        return p["anchors"]


def anchor_prompt(p: dict, a: dict) -> str:
    pos, _ = _style(p)
    look = a.get("visual_prompt") or a.get("description")
    if a["type"] == "character":
        body = (f"角色设定图（character sheet），同一个角色【{a['name']}】的全身正面、侧面、背面三视图，左侧加一张面部特写。"
                f"{look}。纯白色背景，均匀柔光，服装与发型在各视图中完全一致，无文字，无水印。")
    elif a["type"] == "scene":
        body = f"场景设定图（空镜，无人物）：【{a['name']}】。{look}。电影感构图，展示完整空间结构与关键陈设。"
    else:
        body = f"道具设定图：【{a['name']}】。{look}。居中特写，干净的浅灰色背景，展示完整造型与材质细节，无文字。"
    return f"{body}\n画风：{pos}" if pos else body


def render_anchors(pid: str, ids: list[str] | None = None, force: bool = False, progress: Progress = _noop) -> dict:
    p = store.get(pid)
    m = Media(pid)
    todo = [a for a in p["anchors"] if (not ids or a["id"] in ids or a["name"] in ids)
            and (force or not a.get("image") or a.get("status", {}).get("image") in ("stale", "failed"))
            and not (a.get("uploaded") and not force)]
    _, neg = _style(p)

    def one(a):
        _check(pid)
        _set_anchor(pid, a["id"], status={**a.get("status", {}), "image": "running"})
        try:
            kind = a["type"] if a["type"] in ("character", "prop") else "frame"
            out = store.project_dir(pid) / "anchors" / f"{a['id']}_{int(time.time())}.png"
            refs = [store.abspath(pid, a["upload"])] if a.get("upload") else None
            prompt = anchor_prompt(p, a)
            if refs:
                prompt = "参考图1中的主体，保持其外观特征不变。\n" + prompt
            m.image(prompt, out, media.image_size_param(p["settings"]["aspect"], kind), refs=refs, negative=neg,
                    title=f"{a['name']} · {'角色' if a['type']=='character' else '场景' if a['type']=='scene' else '道具'}",
                    mock_text=a.get("visual_prompt") or a.get("description", ""))
            with store.edit(pid) as pp:
                for x in pp["anchors"]:
                    if x["id"] == a["id"]:
                        x["image"] = store.rel(pid, out)
                        x.setdefault("history", []).append(x["image"])
                        _status(x, "image", "done")
            runs.mark_done(pid, f"anchor:{a['id']}")
        except Exception as e:  # noqa: BLE001
            with store.edit(pid) as pp:
                for x in pp["anchors"]:
                    if x["id"] == a["id"]:
                        _status(x, "image", "failed", str(e))
            raise

    errs = _parallel(pid, todo, one, m.s.get("image_workers", 3), progress, "主体设定图")
    return {"rendered": len(todo) - len(errs), "failed": len(errs), "errors": errs[:3], "mode": m.mode}


# ====================================================================== 3. storyboard
def apply_storyboard(pid: str, data: dict, prompts: dict[str, dict] | None = None) -> list[dict]:
    with store.edit(pid) as p:
        old = {s["id"]: s for s in p["shots"]}
        new = []
        for i, raw in enumerate(data.get("shots") or [], 1):
            keep = old.get(raw.get("keep_id") or "")
            sid = f"S{i:02d}"
            shot = dict(keep) if keep else {"status": {}}
            shot.update({
                "id": sid, "scene": raw.get("scene", ""), "characters": raw.get("characters") or [],
                "props": raw.get("props") or [], "shot_size": raw.get("shot_size", "中景"), "angle": raw.get("angle", "平视"),
                "movement": raw.get("movement", "固定"),
                "duration": int(max(2, min(15, round(float(raw.get("duration") or 5))))),
                "action": raw.get("action", ""), "dialogue": raw.get("dialogue") or "", "speaker": raw.get("speaker") or "",
                "narration": raw.get("narration") or "", "transition": raw.get("transition") or "切",
            })
            if keep and keep["id"] != sid:
                shot["_was"] = keep["id"]
            new.append(shot)
        p["shots"] = new
        p["output"] = {**p.get("output", {}), "stale": True}
        shots = p["shots"]
    if prompts is None:
        need = [s for s in shots if not s.get("image_prompt")]
        prompts = crew.engineer_prompts(store.get(pid), need) if need else {}
    with store.edit(pid) as p:
        for s in p["shots"]:
            pr = prompts.get(s["id"])
            if pr:
                if pr.get("image_prompt") and pr["image_prompt"] != s.get("image_prompt"):
                    s["image_prompt"] = pr["image_prompt"]
                    if s.get("keyframe"):
                        _status(s, "keyframe", "stale")
                if pr.get("video_prompt"):
                    s["video_prompt"] = pr["video_prompt"]
            s.pop("_was", None)
            s.setdefault("image_prompt", s.get("action", ""))
            s.setdefault("video_prompt", s.get("action", ""))
        return p["shots"]


def keyframe_prompt(p: dict, shot: dict, anchors: list[dict], fix: str = "", override_prompt: str = "") -> str:
    pos, _ = _style(p)
    refs = [a for a in anchors if a.get("image")]
    kinds = {"character": "角色", "scene": "场景", "prop": "道具"}
    lines = []
    if refs:
        lines.append("参考图说明：" + "；".join(f"图{i}是{kinds[a['type']]}【{a['name']}】" for i, a in enumerate(refs, 1)) +
                     "。画面中的角色、场景、道具必须与对应参考图外观保持一致（脸、发型、服装、配色）。")
    core = override_prompt or shot.get("image_prompt") or shot.get("action")
    lines.append(f"画面（{shot.get('shot_size')}，{shot.get('angle')}）：{core}")
    if fix:
        lines.append(f"修正重点：{fix}")
    lines.append(f"画幅 {p['settings']['aspect']}，电影级构图，画面中不要出现字幕和水印。")
    if pos:
        lines.append(f"画风：{pos}")
    return "\n".join(lines)


def render_keyframes(pid: str, ids: list[str] | None = None, force: bool = False, progress: Progress = _noop,
                     review: bool | None = None) -> dict:
    p = store.get(pid)
    m = Media(pid)
    review = m.s.get("keyframe_review", True) if review is None else review
    max_tries = int(m.s.get("max_retries", 3)) if (review and m.mode == "real") else 1
    threshold = float(m.s.get("qa_threshold", 80))

    missing = [a["id"] for a in p["anchors"] if not a.get("image")]
    if missing:
        render_anchors(pid, missing, progress=progress)
        p = store.get(pid)
    todo = [s for s in p["shots"] if (not ids or s["id"] in ids)
            and (force or not s.get("keyframe") or s.get("status", {}).get("keyframe") in ("stale", "failed"))]
    _, base_neg = _style(p)

    def one(shot):
        _check(pid)
        _set_shot(pid, shot["id"], status={**shot.get("status", {}), "keyframe": "running"}, v2_status="Generating")
        pp = store.get(pid)
        shot_now = next(x for x in pp["shots"] if x["id"] == shot["id"])
        anchors = shot_anchors(pp, shot_now)
        valid_anchors = [a for a in anchors if a.get("image")]
        refs = [store.abspath(pid, a["image"]) for a in valid_anchors]
        ref_names = [a["name"] for a in valid_anchors]
        pdir = store.project_dir(pid)

        attempts = list(shot_now.get("attempts_keyframe") or [])
        cur_img_prompt = shot_now.get("image_prompt") or shot_now.get("action", "")
        cur_neg = physics_negative(shot_now, base_neg)
        chain_ref = _chained_prev_frame(pid, pp, shot_now)
        if chain_ref and chain_ref not in refs:
            refs = [*refs[:8], chain_ref]
        fix = ""
        budget_stopped = False

        try:
            for attempt_idx in range(1, max_tries + 1):
                _check(pid)
                _set_shot(pid, shot["id"], v2_status="Generating")
                out = pdir / "keyframes" / f"{shot['id']}_{int(time.time()*1000)}.png"
                full_prompt = keyframe_prompt(pp, shot_now, anchors, fix=fix, override_prompt=cur_img_prompt)
                m.image(
                    full_prompt, out, media.image_size_param(pp["settings"]["aspect"]),
                    refs=refs[:9], negative=cur_neg,
                    title=f"{shot['id']} · {shot_now.get('shot_size','')} · {shot_now.get('movement','')}",
                    mock_text=shot_now.get("action", "") + (f"\n{shot_now.get('speaker')}：{shot_now.get('dialogue')}" if shot_now.get("dialogue") else ""),
                )
                rel_out = store.rel(pid, out)
                qa_res = None
                if review and m.mode == "real":
                    _set_shot(pid, shot["id"], v2_status=qa.CHECKING)
                    shot_eval_view = {**shot_now, "image_prompt": cur_img_prompt}
                    qa_res = qa.evaluate_keyframe(pid, pp, shot_eval_view, out, refs, ref_names, threshold=threshold)

                att_rec = {
                    "attempt": len(attempts) + 1,
                    "ts": time.time(),
                    "model": m.s.get("image_model", "wan2.7-image-pro") if m.mode == "real" else "mock",
                    "prompt": cur_img_prompt,
                    "negative_prompt": cur_neg,
                    "path": rel_out,
                    "qa": qa_res,
                }
                attempts.append(att_rec)
                with store.edit(pid) as px:
                    sx = next(x for x in px["shots"] if x["id"] == shot["id"])
                    sx.setdefault("history", [])
                    if rel_out not in sx["history"]:
                        sx["history"].append(rel_out)
                    sx["attempts_keyframe"] = attempts

                if not qa_res or qa_res.get("passed"):
                    break
                if attempt_idx < max_tries:
                    fix = qa_res.get("fix_prompt") or "；".join(qa_res.get("issues", [])[:3])
                    if fix and fix not in cur_img_prompt:
                        cur_img_prompt = f"{cur_img_prompt}。细节要求：{fix}"
                    cur_neg = f"{base_neg}，畸形手指，乱码文字，水印".strip("，")
        except qa.BudgetExceededError as be:
            budget_stopped = True
            if not attempts:
                with store.edit(pid) as px:
                    sx = next(x for x in px["shots"] if x["id"] == shot["id"])
                    sx["v2_status"] = qa.NEEDS_REVIEW
                    _status(sx, "keyframe", "failed", str(be))
                raise
        except Exception as e:  # noqa: BLE001
            if not attempts:
                with store.edit(pid) as px:
                    for s in px["shots"]:
                        if s["id"] == shot["id"]:
                            s["v2_status"] = "Failed"
                            _status(s, "keyframe", "failed", str(e))
                raise

        best = qa.pick_best_attempt(attempts, pdir) or attempts[-1]
        best_qa = best.get("qa")
        with store.edit(pid) as px:
            for s in px["shots"]:
                if s["id"] == shot["id"]:
                    s["keyframe"] = best["path"]
                    s["attempts_keyframe"] = attempts
                    if best_qa:
                        s["qa"] = best_qa
                        s["qa_keyframe"] = best_qa
                        if best_qa.get("passed"):
                            s["v2_status"] = qa.PASSED
                            _status(s, "keyframe", "done")
                        elif budget_stopped or (not best_qa.get("hard_fail") and best_qa.get("total_score", 0) >= 65):
                            s["v2_status"] = qa.NEEDS_REVIEW
                            _status(s, "keyframe", "done", "首帧未达80分阈值，需人工复核")
                        else:
                            s["v2_status"] = "Failed"
                            _status(s, "keyframe", "failed", "；".join(best_qa.get("issues", [])[:2]) or "首帧QA未通过")
                    else:
                        s["v2_status"] = qa.PASSED
                        _status(s, "keyframe", "done")
                    if s.get("video"):
                        _status(s, "video", "stale")
        runs.mark_done(pid, f"keyframe:{shot['id']}")

    errs = _parallel(pid, todo, one, m.s.get("image_workers", 3), progress, "分镜首帧")
    return {"rendered": len(todo) - len(errs), "failed": len(errs), "errors": errs[:3], "mode": m.mode}


# ====================================================================== 4. voice
def _voice_for(p: dict, shot: dict, narration: bool) -> str:
    s = settings.load()
    if narration:
        if p["settings"].get("narrative_mode") == "first_person":
            lead = next((a for a in p["anchors"] if a["type"] == "character" and a.get("voice")), None)
            if lead:
                return lead["voice"]
        v = p["settings"].get("narrator_voice") or s.get("narrator_voice", "Ethan")
        used = {a.get("voice") for a in p["anchors"] if a["type"] == "character"}
        if v in used and not p["settings"].get("narrator_voice"):
            v = next((x["id"] for x in VOICES if x["id"] not in used and x["id"] in ("Kai", "Neil", "Eldric Sage", "Elias", "Maia")), v)
        return v
    a = anchor_by_name(p, shot.get("speaker", ""))
    return (a or {}).get("voice") or "Cherry"


def synth_voices(pid: str, ids: list[str] | None = None, force: bool = False, progress: Progress = _noop) -> dict:
    p = store.get(pid)
    m = Media(pid)
    todo = []
    for s in p["shots"]:
        if ids and s["id"] not in ids:
            continue
        if s.get("dialogue") and (force or not s.get("audio")):
            todo.append((s, "dialogue"))
        if s.get("narration") and (force or not s.get("narr_audio")):
            todo.append((s, "narration"))

    def one(item):
        shot, kind = item
        _check(pid)
        text = shot["dialogue"] if kind == "dialogue" else shot["narration"]
        voice = _voice_for(p, shot, kind == "narration")
        instr = _tts_instructions(p, shot, kind == "narration")
        out = store.project_dir(pid) / "audio" / f"{shot['id']}_{kind}_{int(time.time()*1000)}.wav"
        m.tts(text, out, voice, instructions=instr)
        dur = media.wav_duration(out)
        field = "audio" if kind == "dialogue" else "narr_audio"
        with store.edit(pid) as px:
            for s in px["shots"]:
                if s["id"] == shot["id"]:
                    s[field] = store.rel(pid, out)
                    s[field + "_len"] = round(dur, 2)
                    other = s.get("narr_audio_len", 0) if kind == "dialogue" else s.get("audio_len", 0)
                    need = math.ceil(dur + (other + 0.2 if other else 0) + 0.6)
                    if need > s["duration"]:
                        s["duration"] = min(15, need)
                    _status(s, "audio", "done")
                    if kind == "dialogue" and s.get("video") and s.get("video_has_voice"):
                        _status(s, "video", "stale")

    errs = _parallel(pid, todo, one, 4, progress, "配音")
    return {"lines": len(todo) - len(errs), "failed": len(errs), "errors": errs[:3]}


# ====================================================================== 5. video (with V2 multi-frame QA & retry)
def _generate_end_keyframe(pid: str, m: Media, pp: dict, shot: dict, anchors: list[dict],
                           first_kf: Path | None, end_prompt: str, neg: str) -> Path:
    """Generate a geometrically consistent ending keyframe conditioned on the first keyframe + scene anchors."""
    pdir = store.project_dir(pid)
    out = pdir / "keyframes" / f"{shot['id']}_end_{int(time.time()*1000)}.png"
    refs: list[Path] = []
    if first_kf and first_kf.exists():
        refs.append(first_kf)
    for a in anchors:
        if a.get("image"):
            ap = store.abspath(pid, a["image"])
            if ap.exists() and ap not in refs:
                refs.append(ap)
    pos, _ = _style(pp)
    lines = []
    if first_kf and first_kf.exists():
        lines.append("参考图1是本镜头的起始首帧，请严格保持完全一致的摄影机机位、焦距、透视角度与建筑/环境主体位置结构不变，仅改变光线和状态！")
    lines.append(f"镜头结束瞬间画面（{shot.get('shot_size')}，{shot.get('angle')}）：{end_prompt}")
    lines.append(f"画幅 {pp['settings']['aspect']}，电影级写实画面，不要出现任何文字、字幕或水印。")
    if pos:
        lines.append(f"画风：{pos}")
    m.image("\n".join(lines), out, media.image_size_param(pp["settings"]["aspect"]), refs=refs[:6], negative=neg)
    return out


def render_videos(pid: str, ids: list[str] | None = None, force: bool = False, progress: Progress = _noop,
                  mode: str | None = None, review: bool | None = None) -> dict:
    s0 = settings.load()
    mode = mode or s0.get("video_mode", "i2v")
    p = store.get(pid)
    if mode in ("i2v", "animatic"):
        need_kf = [s["id"] for s in p["shots"] if (not ids or s["id"] in ids) and not s.get("keyframe")]
        if need_kf:
            render_keyframes(pid, need_kf, progress=progress)
    drive = s0.get("dialogue_audio", "tts_drive")
    if drive in ("tts_drive", "overlay"):
        need_v = [s["id"] for s in p["shots"] if (not ids or s["id"] in ids) and
                  ((s.get("dialogue") and not s.get("audio")) or (s.get("narration") and not s.get("narr_audio")))]
        if need_v:
            synth_voices(pid, need_v, progress=progress)
    p = store.get(pid)
    m = Media(pid)
    review_on = bool(s0.get("video_review", True) if review is None else review) and m.mode == "real" and mode != "animatic"
    max_tries = int(s0.get("max_retries", 3)) if review_on else 1
    threshold = float(s0.get("qa_threshold", 80))

    todo = [s for s in p["shots"] if (not ids or s["id"] in ids)
            and (force or not s.get("video") or s.get("status", {}).get("video") in ("stale", "failed"))]
    _, base_neg = _style(p)
    aspect = p["settings"]["aspect"]
    pdir = store.project_dir(pid)

    def one(shot):
        _check(pid)
        _set_shot(pid, shot["id"], status={**shot.get("status", {}), "video": "running"}, v2_status="Generating")
        pp = store.get(pid)
        shot_now = next(x for x in pp["shots"] if x["id"] == shot["id"])
        anchors = shot_anchors(pp, shot_now)
        valid_anchors = [a for a in anchors if a.get("image")]
        refs = [store.abspath(pid, a["image"]) for a in valid_anchors]
        ref_names = [a["name"] for a in valid_anchors]

        # Fast path for mock / animatic mode (preserves 100% compatibility with offline unit tests)
        if not review_on:
            kf = store.abspath(pid, shot_now["keyframe"]) if shot_now.get("keyframe") else None
            end_kf = store.abspath(pid, shot_now["end_keyframe"]) if shot_now.get("end_keyframe") else None
            prompt = (shot_now.get("video_prompt") or shot_now.get("action", "")) + f" 镜头运动：{shot_now.get('movement', '固定')}。"
            if mode == "r2v" and refs:
                prompt = "；".join(f"图{i}是【{a['name']}】" for i, a in enumerate(valid_anchors, 1)) + "。" + prompt
            audio = None
            has_voice = False
            use_audio, line_prompt, has_voice = dialogue_input(shot_now, m.s, mode, end_kf)
            prompt += line_prompt
            if use_audio:
                audio = store.abspath(pid, shot_now["audio"])
            dur = shot_now["duration"]
            out = pdir / "videos" / f"{shot['id']}_{int(time.time()*1000)}.mp4"
            if audio is not None:
                alen = shot_now.get("audio_len") or media.wav_duration(audio)
                dur = int(min(15, max(dur, math.ceil(alen + 0.6))))
                if m.mode == "real":
                    audio = media.pad_audio(audio, pdir / "audio" / f"{shot['id']}_drive.wav",
                                            min_sec=max(3.0, min(dur, alen + 0.5)))
            try:
                fallback_err = ""
                if m.mode == "real":
                    path, real = m.video(prompt, out, mode=mode, image=kf, last_image=end_kf, refs=refs, audio=audio,
                                         duration=dur, aspect=aspect, negative=base_neg, movement=shot_now.get("movement", ""), shot=shot_now)
                else:
                    path, real = m.video(prompt, out, mode=mode, image=kf, refs=refs, audio=audio, duration=dur,
                                         aspect=aspect, negative=base_neg, movement=shot_now.get("movement", ""), shot=shot_now)
                with store.edit(pid) as px:
                    for s in px["shots"]:
                        if s["id"] == shot["id"]:
                            s["video"] = store.rel(pid, path)
                            s["video_real"] = real
                            s["video_has_voice"] = bool(real and has_voice)
                            s.setdefault("history_video", []).append(s["video"])
                            s["v2_status"] = qa.PASSED
                            _status(s, "video", "done", fallback_err)
                    px["output"] = {**px.get("output", {}), "stale": True}
                runs.mark_done(pid, f"video:{shot['id']}")
                return
            except Exception as e:
                with store.edit(pid) as px:
                    for s in px["shots"]:
                        if s["id"] == shot["id"]:
                            s["v2_status"] = "Failed"
                            _status(s, "video", "failed", str(e))
                raise

        # V2/V3 Real Multi-Frame QA + Up-to-3 Diagnostic Retries + Best-Candidate Selection
        attempts = list(shot_now.get("attempts_video") or [])
        cur_img_p = shot_now.get("image_prompt") or shot_now.get("action", "")
        cur_vid_p = shot_now.get("video_prompt") or shot_now.get("action", "")
        cur_neg = physics_negative(shot_now, base_neg)
        cur_kf = store.abspath(pid, shot_now["keyframe"]) if shot_now.get("keyframe") else None
        cur_end_kf = store.abspath(pid, shot_now["end_keyframe"]) if shot_now.get("end_keyframe") else None
        budget_stopped = False
        last_err = ""

        for try_idx in range(1, max_tries + 1):
            _check(pid)
            _set_shot(pid, shot["id"], v2_status="Generating")
            prompt = cur_vid_p + f" 镜头运动：{shot_now.get('movement', '固定')}。"
            if mode == "r2v" and refs:
                prompt = "；".join(f"图{i}是【{a['name']}】" for i, a in enumerate(valid_anchors, 1)) + "。" + prompt

            audio = None
            has_voice = False
            use_audio, line_prompt, has_voice = dialogue_input(shot_now, m.s, mode, cur_end_kf)
            prompt += line_prompt
            if use_audio:
                audio = store.abspath(pid, shot_now["audio"])

            dur = shot_now["duration"]
            if audio is not None:
                alen = shot_now.get("audio_len") or media.wav_duration(audio)
                dur = int(min(15, max(dur, math.ceil(alen + 0.6))))
                audio = media.pad_audio(audio, pdir / "audio" / f"{shot['id']}_drive.wav",
                                        min_sec=max(3.0, min(dur, alen + 0.5)))

            out = pdir / "videos" / f"{shot['id']}_{int(time.time()*1000)}.mp4"
            try:
                try:
                    path, real = m.video(
                        prompt, out, mode=mode, image=cur_kf, last_image=cur_end_kf, refs=refs,
                        audio=audio, duration=dur, aspect=aspect, negative=cur_neg, movement=shot_now.get("movement", ""),
                        shot=shot_now)
                except DashScopeError as e_aud:
                    if audio is not None and e_aud.category == "Invalid Parameters":
                        has_voice = False
                        path, real = m.video(
                            prompt, out, mode=mode, image=cur_kf, last_image=cur_end_kf, refs=refs,
                            audio=None, duration=dur, aspect=aspect, negative=cur_neg, movement=shot_now.get("movement", ""),
                            shot=shot_now)
                    else:
                        raise
            except qa.BudgetExceededError as be:
                budget_stopped = True
                last_err = str(be)
                break
            except Exception as e:
                last_err = str(e)
                if try_idx >= max_tries:
                    break
                cur_vid_p = f"{cur_vid_p}（重试修正参数与镜头运动稳定性）"
                continue

            rel_vid = store.rel(pid, path)
            rel_kf = store.rel(pid, cur_kf) if cur_kf and cur_kf.exists() else shot_now.get("keyframe", "")
            rel_end_kf = store.rel(pid, cur_end_kf) if cur_end_kf and cur_end_kf.exists() else ""

            _set_shot(pid, shot["id"], v2_status=qa.CHECKING)
            try:
                eval_shot_view = {
                    **shot_now,
                    "image_prompt": cur_img_p,
                    "video_prompt": cur_vid_p,
                    "video_has_voice": bool(real and has_voice),
                }
                qa_res = qa.evaluate_shot_video(pid, pp, eval_shot_view, path, refs, ref_names, threshold=threshold)
            except qa.BudgetExceededError as be:
                budget_stopped = True
                last_err = str(be)
                qa_res = {"total_score": 0.0, "passed": False, "hard_fail": False, "issues": [str(be)]}

            att_rec = {
                "attempt": len(attempts) + 1,
                "source": "V2",
                "ts": time.time(),
                "model": (route_model(shot_now, mode=mode, audio=audio if has_voice else None, last_image=cur_end_kf, s=m.s)
                          or m.s.get("video_model", "wan2.7-i2v")),
                "mode": "i2v_flf" if cur_end_kf else mode,
                "keyframe": rel_kf,
                "end_keyframe": rel_end_kf,
                "image_prompt": cur_img_p,
                "video_prompt": cur_vid_p,
                "negative_prompt": cur_neg,
                "path": rel_vid,
                "video_real": real,
                "video_has_voice": bool(real and has_voice),
                "qa": qa_res,
            }
            attempts.append(att_rec)
            with store.edit(pid) as px:
                sx = next(x for x in px["shots"] if x["id"] == shot["id"])
                sx.setdefault("history_video", [])
                if rel_vid not in sx["history_video"]:
                    sx["history_video"].append(rel_vid)
                sx["attempts_video"] = attempts

            if qa_res.get("passed") or budget_stopped or needs_new_voice(qa_res, shot_now, m.s):
                break

            if try_idx < max_tries:
                try:
                    rw = qa.diagnose_and_rewrite(pid, pp, {**shot_now, "image_prompt": cur_img_p, "video_prompt": cur_vid_p}, qa_res, try_idx)
                    cur_img_p = rw["image_prompt"]
                    cur_vid_p = rw["video_prompt"]
                    if rw.get("negative_prompt"):
                        cur_neg = f"{base_neg}，{rw['negative_prompt']}".strip("，")
                    if rw.get("rerender_keyframe"):
                        new_kf = pdir / "keyframes" / f"{shot['id']}_r{try_idx}_{int(time.time()*1000)}.png"
                        m.image(
                            keyframe_prompt(pp, shot_now, anchors, override_prompt=cur_img_p),
                            new_kf, media.image_size_param(aspect), refs=refs[:9], negative=cur_neg,
                        )
                        cur_kf = new_kf
                        with store.edit(pid) as px:
                            sx = next(x for x in px["shots"] if x["id"] == shot["id"])
                            sx.setdefault("history", []).append(store.rel(pid, new_kf))
                    if rw.get("use_end_frame") and rw.get("end_image_prompt") and not shot_now.get("dialogue"):
                        cur_end_kf = _generate_end_keyframe(pid, m, pp, shot_now, anchors, cur_kf, rw["end_image_prompt"], cur_neg)
                except qa.BudgetExceededError as be:
                    budget_stopped = True
                    last_err = str(be)
                    break

        best = qa.pick_best_attempt(attempts, pdir)
        if not best:
            with store.edit(pid) as px:
                sx = next(x for x in px["shots"] if x["id"] == shot["id"])
                sx["v2_status"] = qa.NEEDS_REVIEW if budget_stopped else "Failed"
                _status(sx, "video", "failed", last_err or "视频生成失败")
            raise RuntimeError(last_err or f"{shot['id']} 视频生成失败")

        best_qa = best.get("qa") or {}
        with store.edit(pid) as px:
            sx = next(x for x in px["shots"] if x["id"] == shot["id"])
            sx["video"] = best["path"]
            if best.get("keyframe"):
                sx["keyframe"] = best["keyframe"]
            if best.get("end_keyframe"):
                sx["end_keyframe"] = best["end_keyframe"]
            if best.get("image_prompt"):
                sx["image_prompt"] = best["image_prompt"]
            if best.get("video_prompt"):
                sx["video_prompt"] = best["video_prompt"]
            sx["video_real"] = bool(best.get("video_real", True))
            sx["video_has_voice"] = bool(best.get("video_has_voice", False))
            sx["attempts_video"] = attempts
            sx["qa_video"] = best_qa
            sx["qa"] = best_qa
            sx["v2_status"] = qa.v2_status_for(best_qa, budget_stopped=budget_stopped)
            if sx["v2_status"] == qa.PASSED:
                _status(sx, "video", "done")
            elif sx["v2_status"] == qa.NEEDS_REVIEW:
                _status(sx, "video", "done", last_err or "；".join(best_qa.get("review_reasons") or [])
                        or f"QA得分 {best_qa.get('total_score')}/100 未过阈值，转人工审核")
            else:
                sx["v2_status"] = "Failed"
                _status(sx, "video", "failed", "；".join((best_qa.get("hard_fail_reasons") or best_qa.get("issues", []))[:2]) or "QA未通过")
            px["output"] = {**px.get("output", {}), "stale": True}
        runs.mark_done(pid, f"video:{shot['id']}")

    errs = _parallel(pid, todo, one, m.s.get("video_workers", 2), progress, "镜头视频")
    return {"rendered": len(todo) - len(errs), "failed": len(errs), "errors": errs[:3], "mode": m.mode if mode != "animatic" else "animatic"}


# ====================================================================== V2 full-project QA & multi-candidate remediation
def review_all_shots(pid: str, ids: list[str] | None = None, *, check_audio: bool = True,
                     record_v1_baseline: bool = False, progress: Progress = _noop) -> dict:
    """Run the 7-dimension QA engine across all (or specified) shots of an existing project."""
    p = store.get(pid)
    s0 = settings.load()
    threshold = float(s0.get("qa_threshold", 80))
    targets = [s for s in p["shots"] if not ids or s["id"] in ids]

    def one(shot):
        _check(pid)
        sid = shot["id"]
        if _human_locked(shot):          # a person already decided on this video: keep it
            runs.mark_done(pid, f"review:{sid}")
            return
        _set_shot(pid, sid, v2_status=qa.CHECKING)
        pp = store.get(pid)
        s_now = next(x for x in pp["shots"] if x["id"] == sid)
        anchors = shot_anchors(pp, s_now)
        valid_anchors = [a for a in anchors if a.get("image")]
        refs = [store.abspath(pid, a["image"]) for a in valid_anchors]
        ref_names = [a["name"] for a in valid_anchors]

        kf_qa = None
        if s_now.get("keyframe"):
            kf_path = store.abspath(pid, s_now["keyframe"])
            if kf_path.exists():
                kf_qa = qa.evaluate_keyframe(pid, pp, s_now, kf_path, refs, ref_names, threshold=threshold)

        vid_qa = None
        if s_now.get("video"):
            vid_path = store.abspath(pid, s_now["video"])
            if vid_path.exists():
                vid_qa = qa.evaluate_shot_video(pid, pp, s_now, vid_path, refs, ref_names,
                                                threshold=threshold, check_audio=check_audio)

        with store.edit(pid) as px:
            sx = next(x for x in px["shots"] if x["id"] == sid)
            if kf_qa:
                sx["qa_keyframe"] = kf_qa
            if vid_qa:
                sx["qa_video"] = vid_qa
                sx["qa"] = vid_qa
                if record_v1_baseline and "v1_qa_video" not in sx:
                    sx["v1_qa_video"] = vid_qa
                # Seed attempts_video with the existing baseline asset so future retries compare against it
                atts = list(sx.get("attempts_video") or [])
                if not any(a.get("path") == sx.get("video") for a in atts):
                    atts.insert(0, {
                        "attempt": 0,
                        "source": "V1" if record_v1_baseline else "existing",
                        "ts": time.time(),
                        "model": "wan2.7-i2v (V1)",
                        "mode": "i2v",
                        "keyframe": sx.get("keyframe", ""),
                        "image_prompt": sx.get("image_prompt", ""),
                        "video_prompt": sx.get("video_prompt", ""),
                        "path": sx.get("video", ""),
                        "video_real": bool(sx.get("video_real", True)),
                        "video_has_voice": bool(sx.get("video_has_voice", False)),
                        "qa": vid_qa,
                    })
                    sx["attempts_video"] = atts
                if not _human_locked(sx):
                    sx["v2_status"] = qa.v2_status_for(vid_qa)
        runs.mark_done(pid, f"review:{sid}")

    errs = _parallel(pid, targets, one, 3, progress, "全量分镜质检")
    p_after = store.get(pid)
    passed = [s["id"] for s in p_after["shots"] if s.get("v2_status") == qa.PASSED]
    failed = [s["id"] for s in p_after["shots"] if s.get("v2_status") in (qa.FAILED, qa.NEEDS_REVIEW)]
    return {"checked": len(targets), "passed": passed, "needs_fix": failed, "errors": errs}


def _apply_plan_extras(pid: str, sid: str, plan: dict, anchors: list[dict], refs: list[Path]) -> tuple[list[dict], list[Path], dict]:
    """Apply the parts of a repair plan that go beyond prompts.

    - revised_action: the script itself was self-contradictory (found by the QA judges); store the
      repaired action, keep the original and the reason, so QA judges the next attempt against it.
    - exclude_refs: anchor reference images that show the opposite of the required state (a lit
      lighthouse for a shot that needs it dark) are left out of image generation.
    Returns (anchors, refs, shot) for the next generation."""
    excl = set(plan.get("exclude_refs") or [])
    if plan.get("revised_action"):
        with store.edit(pid) as px:
            sx = next(x for x in px["shots"] if x["id"] == sid)
            if sx.get("action") != plan["revised_action"]:
                sx.setdefault("action_v1", sx.get("action", ""))
                sx.setdefault("script_revisions", []).append({
                    "ts": time.time(), "from": sx.get("action", ""), "to": plan["revised_action"],
                    "reason": plan.get("revision_reason") or "QA 发现剧本对结束状态的要求自相矛盾"})
                sx["action"] = plan["revised_action"]
    pp = store.get(pid)
    shot_now = next(x for x in pp["shots"] if x["id"] == sid)
    if excl:
        keep = [a for a in anchors if a.get("name") not in excl]
        refs = [store.abspath(pid, a["image"]) for a in keep if a.get("image")]
        anchors = keep
    return anchors, refs, shot_now


def _with_human_request(shot: dict, q: dict) -> dict:
    """Put a reviewer's repair request (spec §9.3.1) in front of the issues the rewriter reads."""
    req = (shot.get("human_fix_request") or "").strip()
    if not req:
        return q
    return {**q, "issues": [f"人工审核要求：{req}", *(q.get("issues") or [])]}


def remediate_shot(pid: str, sid: str, *, num_candidates: int = 1, max_retries: int | None = None,
                   override_plan: dict | None = None) -> dict:
    """Remediate a single shot: supports multi-candidate side-by-side generation (e.g. S10)
    or first+last-frame state-transition generation (e.g. S01) + diagnostic retries."""
    s0 = settings.load()
    threshold = float(s0.get("qa_threshold", 80))
    max_tries = int(max_retries if max_retries is not None else s0.get("max_retries", 3))
    drive = s0.get("dialogue_audio", "tts_drive")
    m = Media(pid)
    pdir = store.project_dir(pid)

    pp = store.get(pid)
    shot_now = next(x for x in pp["shots"] if x["id"] == sid)
    _, base_neg = _style(pp)
    aspect = pp["settings"]["aspect"]
    anchors = shot_anchors(pp, shot_now)
    valid_anchors = [a for a in anchors if a.get("image")]
    refs = [store.abspath(pid, a["image"]) for a in valid_anchors]
    ref_names = [a["name"] for a in valid_anchors]

    attempts = list(shot_now.get("attempts_video") or [])
    prev_qa = shot_now.get("qa_video") or shot_now.get("qa") or {"issues": ["画面需要优化提升"], "total_score": 0}

    # Cheapest repair first (spec §4.1.1): a narration that names the change too early is fixed in
    # the timeline, not by generating new video.
    nt = prev_qa.get("narration_timing") or {}
    if (override_plan is None and nt.get("verdict") == "too_early"
            and (nt.get("fix_plan") or {}).get("option") in ("delay_narration", "move_to_next") and attempts):
        fx = fix_narration_timing(pid, sid)
        if (fx.get("applied") or {}).get("applied"):
            cur = next((a for a in attempts if a.get("path") == shot_now.get("video")), None)
            if cur and cur.get("qa"):
                cur["qa"] = {**cur["qa"], "qa_version": f"{qa.QA_VERSION}-pre-timing-fix"}
            res = _finalize_shot_selection(pid, sid, attempts, False)
            res["timing_fix"] = fx
            return res

    total_runs = max(num_candidates, 1)
    budget_stopped = False

    for run_idx in range(1, total_runs + 1):
        _check(pid)
        # Build plan for this candidate / retry
        if override_plan and run_idx == 1:
            plan = dict(override_plan)
        elif override_plan and num_candidates > 1:
            # Slight variation per candidate in multi-candidate mode (e.g. S10)
            plan = dict(override_plan)
            variants = [
                "",
                "光影更加柔和细腻，特写景深突出眼角晶莹泪珠与温暖笑容的层次感。",
                "电影级微距质感，楼梯间微弱暖光映亮脸庞，人物神情真挚动人，手部动作自然清晰。",
            ]
            extra = variants[(run_idx - 1) % len(variants)]
            if extra:
                plan["image_prompt"] = f"{plan['image_prompt']} {extra}"
                plan["video_prompt"] = f"{plan['video_prompt']} {extra}"
        else:
            # use whichever verdict is newer: the last attempt's, or a later re-review of the chosen video
            last_q = (attempts[-1].get("qa") if attempts else None) or {}
            latest_fail_qa = prev_qa if float(prev_qa.get("ts") or 0) > float(last_q.get("ts") or 0) else (last_q or prev_qa)
            latest_fail_qa = _with_human_request(shot_now, latest_fail_qa)
            plan = qa.diagnose_and_rewrite(pid, pp, {**shot_now, "_last_mode": attempts[-1].get("mode", "") if attempts else ""},
                                           latest_fail_qa, run_idx)

        gen_anchors, gen_refs, shot_now = _apply_plan_extras(pid, sid, plan, anchors, refs)
        cur_img_p = plan.get("image_prompt") or shot_now.get("image_prompt") or shot_now.get("action", "")
        cur_vid_p = plan.get("video_prompt") or shot_now.get("video_prompt") or shot_now.get("action", "")
        cur_neg = f"{base_neg}，{plan.get('negative_prompt', '')}".strip("，")

        try:
            _set_shot(pid, sid, v2_status="Generating", status={**shot_now.get("status", {}), "video": "running"})
            cur_kf = store.abspath(pid, shot_now["keyframe"]) if shot_now.get("keyframe") else None
            if plan.get("rerender_keyframe", True) or cur_kf is None or not cur_kf.exists():
                kf_out = pdir / "keyframes" / f"{sid}_v2c{run_idx}_{int(time.time()*1000)}.png"
                m.image(
                    keyframe_prompt(pp, shot_now, gen_anchors, override_prompt=cur_img_p),
                    kf_out, media.image_size_param(aspect), refs=gen_refs[:9], negative=cur_neg,
                )
                cur_kf = kf_out
                with store.edit(pid) as px:
                    sx = next(x for x in px["shots"] if x["id"] == sid)
                    sx.setdefault("history", []).append(store.rel(pid, kf_out))

            cur_end_kf = None
            if plan.get("use_end_frame") and plan.get("end_image_prompt") and not shot_now.get("dialogue"):
                cur_end_kf = _generate_end_keyframe(pid, m, pp, shot_now, gen_anchors, cur_kf, plan["end_image_prompt"], cur_neg)

            audio = None
            has_voice = False
            use_audio, line_prompt, has_voice = dialogue_input(shot_now, m.s, "i2v", cur_end_kf)
            if use_audio:
                audio = store.abspath(pid, shot_now["audio"])

            dur = shot_now["duration"]
            if audio is not None:
                alen = shot_now.get("audio_len") or media.wav_duration(audio)
                dur = int(min(15, max(dur, math.ceil(alen + 0.6))))
                audio = media.pad_audio(audio, pdir / "audio" / f"{sid}_drive.wav",
                                        min_sec=max(3.0, min(dur, alen + 0.5)))

            vid_out = pdir / "videos" / f"{sid}_v2c{run_idx}_{int(time.time()*1000)}.mp4"
            full_vid_p = cur_vid_p + f" 镜头运动：{shot_now.get('movement', '固定')}。" + line_prompt
            vmode = "kf2v" if (cur_end_kf and plan.get("video_mode") == "kf2v") else "i2v"
            vpath, real = m.video(
                full_vid_p, vid_out, mode=vmode, image=cur_kf, last_image=cur_end_kf, refs=refs,
                audio=audio, duration=dur, aspect=aspect, negative=cur_neg, movement=shot_now.get("movement", ""),
                shot=shot_now)

            _set_shot(pid, sid, v2_status=qa.CHECKING)
            eval_view = {**shot_now, "image_prompt": cur_img_p, "video_prompt": cur_vid_p, "video_has_voice": bool(real and has_voice)}
            qa_res = qa.evaluate_shot_video(pid, pp, eval_view, vpath, refs, ref_names, threshold=threshold)

            rec = {
                "attempt": len(attempts) + 1,
                "source": f"V2-cand-{run_idx}",
                "ts": time.time(),
                "model": "wan2.2-kf2v-flash" if vmode == "kf2v" else (route_model(shot_now, mode=vmode, audio=audio, last_image=cur_end_kf, s=m.s)
                                                                  or m.s.get("video_model", "wan2.7-i2v")),
                "mode": "kf2v" if vmode == "kf2v" else ("i2v_flf" if cur_end_kf else "i2v"),
                "excluded_refs": plan.get("exclude_refs") or [],
                "action": shot_now.get("action", ""),
                "keyframe": store.rel(pid, cur_kf) if cur_kf else "",
                "end_keyframe": store.rel(pid, cur_end_kf) if cur_end_kf else "",
                "image_prompt": cur_img_p,
                "video_prompt": cur_vid_p,
                "negative_prompt": cur_neg,
                "diagnosis": plan.get("diagnosis", ""),
                "path": store.rel(pid, vpath),
                "video_real": real,
                "video_has_voice": bool(real and has_voice),
                "qa": qa_res,
            }
            attempts.append(rec)
            with store.edit(pid) as px:
                sx = next(x for x in px["shots"] if x["id"] == sid)
                sx.setdefault("history_video", []).append(rec["path"])
                sx["attempts_video"] = attempts

            if needs_new_voice(qa_res, shot_now, m.s):
                break
            # In single-target retry mode (num_candidates == 1), stop early once QA passes; else keep going up to max_tries
            if num_candidates == 1:
                if qa_res.get("passed"):
                    break
                if run_idx == total_runs and total_runs < max_tries:
                    # Extend up to max_tries if first remediation didn't pass yet
                    return _continue_retries(pid, sid, attempts, max_tries - 1)
        except qa.BudgetExceededError:
            budget_stopped = True
            break

    return _finalize_shot_selection(pid, sid, attempts, budget_stopped)


def _continue_retries(pid: str, sid: str, attempts: list[dict], remaining: int) -> dict:
    s0 = settings.load()
    threshold = float(s0.get("qa_threshold", 80))
    drive = s0.get("dialogue_audio", "tts_drive")
    m = Media(pid)
    pdir = store.project_dir(pid)
    pp = store.get(pid)
    shot_now = next(x for x in pp["shots"] if x["id"] == sid)
    _, base_neg = _style(pp)
    aspect = pp["settings"]["aspect"]
    anchors = shot_anchors(pp, shot_now)
    valid_anchors = [a for a in anchors if a.get("image")]
    refs = [store.abspath(pid, a["image"]) for a in valid_anchors]
    ref_names = [a["name"] for a in valid_anchors]
    budget_stopped = False

    for step_idx in range(1, remaining + 1):
        _check(pid)
        latest_qa = attempts[-1].get("qa") or {}
        cur_state = {
            **shot_now,
            "image_prompt": attempts[-1].get("image_prompt") or shot_now.get("image_prompt", ""),
            "video_prompt": attempts[-1].get("video_prompt") or shot_now.get("video_prompt", ""),
            "_last_mode": attempts[-1].get("mode", ""),
        }
        try:
            plan = qa.diagnose_and_rewrite(pid, pp, cur_state, _with_human_request(shot_now, latest_qa), step_idx + 1)
            gen_anchors, gen_refs, shot_now = _apply_plan_extras(pid, sid, plan, anchors, refs)
            pp = store.get(pid)
            cur_img_p = plan["image_prompt"]
            cur_vid_p = plan["video_prompt"]
            cur_neg = f"{base_neg}，{plan.get('negative_prompt', '')}".strip("，")

            _set_shot(pid, sid, v2_status="Generating")
            cur_kf = store.abspath(pid, attempts[-1].get("keyframe") or shot_now.get("keyframe", ""))
            if plan.get("rerender_keyframe", True) or not cur_kf.exists():
                kf_out = pdir / "keyframes" / f"{sid}_v2r{step_idx}_{int(time.time()*1000)}.png"
                m.image(
                    keyframe_prompt(pp, shot_now, gen_anchors, override_prompt=cur_img_p),
                    kf_out, media.image_size_param(aspect), refs=gen_refs[:9], negative=cur_neg,
                )
                cur_kf = kf_out
                with store.edit(pid) as px:
                    sx = next(x for x in px["shots"] if x["id"] == sid)
                    sx.setdefault("history", []).append(store.rel(pid, kf_out))

            cur_end_kf = None
            if plan.get("use_end_frame") and plan.get("end_image_prompt") and not shot_now.get("dialogue"):
                cur_end_kf = _generate_end_keyframe(pid, m, pp, shot_now, gen_anchors, cur_kf, plan["end_image_prompt"], cur_neg)

            audio = None
            has_voice = False
            use_audio, line_prompt, has_voice = dialogue_input(shot_now, m.s, "i2v", cur_end_kf)
            if use_audio:
                audio = store.abspath(pid, shot_now["audio"])

            dur = shot_now["duration"]
            if audio is not None:
                alen = shot_now.get("audio_len") or media.wav_duration(audio)
                dur = int(min(15, max(dur, math.ceil(alen + 0.6))))
                audio = media.pad_audio(audio, pdir / "audio" / f"{sid}_drive.wav",
                                        min_sec=max(3.0, min(dur, alen + 0.5)))

            vid_out = pdir / "videos" / f"{sid}_v2r{step_idx}_{int(time.time()*1000)}.mp4"
            vmode = "kf2v" if (cur_end_kf and plan.get("video_mode") == "kf2v") else "i2v"
            vpath, real = m.video(
                cur_vid_p + f" 镜头运动：{shot_now.get('movement', '固定')}。" + line_prompt,
                vid_out, mode=vmode, image=cur_kf, last_image=cur_end_kf, refs=refs,
                audio=audio, duration=dur, aspect=aspect, negative=cur_neg, movement=shot_now.get("movement", ""),
                shot=shot_now)
            _set_shot(pid, sid, v2_status=qa.CHECKING)
            eval_view = {**shot_now, "image_prompt": cur_img_p, "video_prompt": cur_vid_p, "video_has_voice": bool(real and has_voice)}
            qa_res = qa.evaluate_shot_video(pid, pp, eval_view, vpath, refs, ref_names, threshold=threshold)
            rec = {
                "attempt": len(attempts) + 1,
                "source": f"V2-retry-{step_idx+1}",
                "ts": time.time(),
                "model": "wan2.2-kf2v-flash" if vmode == "kf2v" else (route_model(shot_now, mode=vmode, audio=audio, last_image=cur_end_kf, s=m.s)
                                                                  or m.s.get("video_model", "wan2.7-i2v")),
                "mode": "kf2v" if vmode == "kf2v" else ("i2v_flf" if cur_end_kf else "i2v"),
                "excluded_refs": plan.get("exclude_refs") or [],
                "action": shot_now.get("action", ""),
                "keyframe": store.rel(pid, cur_kf),
                "end_keyframe": store.rel(pid, cur_end_kf) if cur_end_kf else "",
                "image_prompt": cur_img_p,
                "video_prompt": cur_vid_p,
                "negative_prompt": cur_neg,
                "diagnosis": plan.get("diagnosis", ""),
                "path": store.rel(pid, vpath),
                "video_real": real,
                "video_has_voice": bool(real and has_voice),
                "qa": qa_res,
            }
            attempts.append(rec)
            with store.edit(pid) as px:
                sx = next(x for x in px["shots"] if x["id"] == sid)
                sx.setdefault("history_video", []).append(rec["path"])
                sx["attempts_video"] = attempts
            if qa_res.get("passed"):
                break
        except qa.BudgetExceededError:
            budget_stopped = True
            break

    return _finalize_shot_selection(pid, sid, attempts, budget_stopped)


def rescore_stale_attempts(pid: str, sid: str, attempts: list[dict]) -> dict:
    """Re-judge candidates whose QA came from older rules before any comparison (spec §5.4, R5).

    The old verdict is kept in the attempt's ``qa_history``; nothing is overwritten silently.
    Stops at the budget cap; candidates it could not re-judge are then left out of the
    comparison by ``qa.pick_best_attempt`` (it compares current-version results only)."""
    pdir = store.project_dir(pid)
    s0 = settings.load()
    threshold = float(s0.get("qa_threshold", 80))
    pp = store.get(pid)
    shot_now = next(x for x in pp["shots"] if x["id"] == sid)
    anchors = [a for a in shot_anchors(pp, shot_now) if a.get("image")]
    refs = [store.abspath(pid, a["image"]) for a in anchors]
    names = [a["name"] for a in anchors]
    done, skipped, stopped = [], [], False
    for a in attempts:
        q = a.get("qa") or {}
        if q.get("qa_version") == qa.QA_VERSION:
            continue
        vp = pdir / (a.get("path") or "")
        if not a.get("path") or not vp.exists():
            skipped.append(a.get("attempt"))
            continue
        if stopped:
            skipped.append(a.get("attempt"))
            continue
        view = {**shot_now, "image_prompt": a.get("image_prompt") or shot_now.get("image_prompt", ""),
                "video_prompt": a.get("video_prompt") or shot_now.get("video_prompt", ""),
                "video_has_voice": bool(a.get("video_has_voice"))}
        try:
            new_q = qa.evaluate_shot_video(pid, pp, view, vp, refs, names, threshold=threshold)
        except qa.BudgetExceededError:
            stopped = True
            skipped.append(a.get("attempt"))
            continue
        hist = list(a.get("qa_history") or [])
        if q:
            hist.append({**q, "superseded_at": time.time()})
        a["qa_history"] = hist
        a["qa"] = new_q
        done.append(a.get("attempt"))
    if done:
        with store.edit(pid) as px:
            sx = next(x for x in px["shots"] if x["id"] == sid)
            sx["attempts_video"] = attempts
    return {"rescored": done, "skipped": skipped, "budget_stopped": stopped}


def _finalize_shot_selection(pid: str, sid: str, attempts: list[dict], budget_stopped: bool) -> dict:
    pdir = store.project_dir(pid)
    rs = rescore_stale_attempts(pid, sid, attempts)
    budget_stopped = budget_stopped or rs["budget_stopped"]
    best = qa.pick_best_attempt(attempts, pdir)
    if not best:
        raise RuntimeError(f"{sid} 无有效候选版本")
    bqa = best.get("qa") or {}
    with store.edit(pid) as px:
        sx = next(x for x in px["shots"] if x["id"] == sid)
        sx["video"] = best["path"]
        if best.get("keyframe"):
            sx["keyframe"] = best["keyframe"]
        if best.get("end_keyframe"):
            sx["end_keyframe"] = best["end_keyframe"]
        else:
            sx.pop("end_keyframe", None)
        if best.get("image_prompt"):
            sx["image_prompt"] = best["image_prompt"]
        if best.get("video_prompt"):
            sx["video_prompt"] = best["video_prompt"]
        sx["video_real"] = bool(best.get("video_real", True))
        sx["video_has_voice"] = bool(best.get("video_has_voice", False))
        sx["selected_source"] = best.get("source", "V2")
        sx["attempts_video"] = attempts
        sx["qa_video"] = bqa
        sx["qa"] = bqa
        sx["v2_status"] = qa.v2_status_for(bqa, budget_stopped=budget_stopped)
        if sx["v2_status"] == qa.PASSED:
            _status(sx, "video", "done")
        elif sx["v2_status"] == qa.NEEDS_REVIEW:
            _status(sx, "video", "done", "；".join(bqa.get("review_reasons") or [])
                    or f"最高分 {bqa.get('total_score')}/100 未过阈值，需人工复核")
        else:
            sx["v2_status"] = "Failed"
            _status(sx, "video", "failed", "；".join((bqa.get("hard_fail_reasons") or bqa.get("issues", []))[:2]) or "QA未通过")
        px["output"] = {**px.get("output", {}), "stale": True}
    return {
        "shot_id": sid,
        "selected_source": best.get("source"),
        "selected_video": best["path"],
        "total_attempts": len(attempts),
        "score": bqa.get("total_score"),
        "passed": bqa.get("passed"),
        "v2_status": qa.v2_status_for(bqa, budget_stopped=budget_stopped),
        "rescored": rs["rescored"],
    }


def rescore_shot(pid: str, sid: str) -> dict:
    """Re-judge a shot's stale candidates under the current QA rules and re-pick the best (no generation)."""
    shot = next(x for x in store.get(pid)["shots"] if x["id"] == sid)
    attempts = list(shot.get("attempts_video") or [])
    if not attempts:
        raise RuntimeError(f"{sid} 没有候选版本")
    if _human_locked(shot):
        return {"shot_id": sid, "skipped": "已有人工结论，未改动"}
    return _finalize_shot_selection(pid, sid, attempts, False)


# ====================================================================== narration timing (spec §4.1.1)
def fix_narration_timing(pid: str, sid: str) -> dict:
    """Check a state-change shot's narration timing and apply the cheapest repair that needs no
    new video (delay the line, or move it to the next shot). Returns the before/after checks."""
    from . import timing
    shot = next(x for x in store.get(pid)["shots"] if x["id"] == sid)
    before = timing.check_narration_timing(pid, shot)
    out = {"shot_id": sid, "before": before}
    if before.get("verdict") != "too_early":
        out["action"] = "none"
        return out
    plan = before["fix_plan"]
    out["applied"] = timing.apply_timing_fix(pid, sid, plan, before)
    if plan["option"] in ("delay_narration", "move_to_next"):
        shot2 = next(x for x in store.get(pid)["shots"] if x["id"] == sid)
        out["after"] = timing.check_narration_timing(pid, shot2) if shot2.get("narration") else {
            "applicable": False, "reason": "旁白已移到下一镜"}
    return out


# ====================================================================== manual review (spec §9.3.1)
def _human_locked(shot: dict) -> bool:
    """A human decision stands while the shot still uses the video that was decided on."""
    hr = shot.get("human_review") or {}
    return bool(hr) and hr.get("video") == shot.get("video") and shot.get("v2_status") in qa.HUMAN_STATUSES


def _apply_attempt(pid: str, sx: dict, chosen: dict) -> None:
    """Make a candidate the shot's current video (keyframe, prompts, QA follow it)."""
    if not (store.project_dir(pid) / chosen["path"]).exists():
        raise ValueError(f"候选 {chosen.get('attempt')} 的视频文件不存在")
    sx["video"] = chosen["path"]
    for k in ("keyframe", "image_prompt", "video_prompt"):
        if chosen.get(k):
            sx[k] = chosen[k]
    if chosen.get("end_keyframe"):
        sx["end_keyframe"] = chosen["end_keyframe"]
    else:
        sx.pop("end_keyframe", None)
    sx["video_real"] = bool(chosen.get("video_real", True))
    sx["video_has_voice"] = bool(chosen.get("video_has_voice", False))
    sx["selected_source"] = chosen.get("source", "")
    if chosen.get("qa"):
        sx["qa_video"] = chosen["qa"]
        sx["qa"] = chosen["qa"]


def _find_attempt(sx: dict, attempt) -> dict | None:
    return next((a for a in sx.get("attempts_video") or [] if int(a.get("attempt", -1)) == int(attempt)), None)


def human_review(pid: str, sid: str, decision: str, *, attempt: int | None = None, reason: str = "",
                 reviewer: str = "", fix_request: str = "") -> dict:
    """Record a human verdict on a shot (spec §5.3). AI scores are kept as they were.

    decision: "pass" -> Approved (optionally choosing which candidate to use), "fail" -> Rejected
    (optionally with a repair request for the next generation), "script_issue" -> Script Issue.
    Every verdict is also written to the calibration set (spec §5.5)."""
    from . import calibration
    if decision not in ("pass", "fail", "script_issue"):
        raise ValueError("decision 必须是 pass / fail / script_issue")
    if not (reason or "").strip():
        raise ValueError("请填写审核理由")
    with store.edit(pid) as px:
        sx = next((x for x in px["shots"] if x["id"] == sid), None)
        if sx is None:
            raise KeyError(sid)
        before = sx.get("v2_status", "")
        chosen = None
        if decision == "pass" and attempt is not None:
            chosen = _find_attempt(sx, attempt)
            if chosen is None:
                raise ValueError(f"候选 {attempt} 不存在")
            _apply_attempt(pid, sx, chosen)
            px["output"] = {**px.get("output", {}), "stale": True}
        cur = chosen or next((a for a in sx.get("attempts_video") or [] if a.get("path") == sx.get("video")), None)
        if cur is not None and decision in ("pass", "fail"):
            cur["human"] = "approved" if decision == "pass" else "rejected"
        after = {"pass": qa.APPROVED, "fail": qa.REJECTED, "script_issue": qa.SCRIPT_ISSUE}[decision]
        rec = {"ts": time.time(), "reviewer": (reviewer or "").strip() or "reviewer", "decision": decision,
               "reason": reason.strip(), "status_before": before, "status_after": after, "video": sx.get("video", ""),
               "attempt": (cur or {}).get("attempt", attempt),
               "ai_score": (sx.get("qa_video") or {}).get("total_score")}
        if fix_request.strip():
            rec["fix_request"] = fix_request.strip()
            sx["human_fix_request"] = fix_request.strip()
        sx.setdefault("review_log", []).append(rec)
        sx["human_review"] = rec
        sx["v2_status"] = after
        q = (cur or {}).get("qa") or sx.get("qa_video") or {}
    calibration.add_label(pid=pid, sid=sid, attempt=rec["attempt"], video=rec["video"],
                          human={"pass": "ok", "fail": "bad", "script_issue": "script"}[decision],
                          source="review", qa=q, reason=rec["reason"], reviewer=rec["reviewer"])
    return rec


def use_candidate(pid: str, sid: str, attempt: int, reviewer: str = "") -> dict:
    """Switch the shot to another candidate (spec §8.2). Leaves an audit record; the status follows
    that candidate's own QA result unless a person already decided on it."""
    with store.edit(pid) as px:
        sx = next((x for x in px["shots"] if x["id"] == sid), None)
        if sx is None:
            raise KeyError(sid)
        chosen = _find_attempt(sx, attempt)
        if chosen is None:
            raise ValueError(f"候选 {attempt} 不存在")
        before = sx.get("v2_status", "")
        _apply_attempt(pid, sx, chosen)
        h = chosen.get("human")
        sx["v2_status"] = qa.APPROVED if h == "approved" else qa.REJECTED if h == "rejected" else qa.v2_status_for(chosen.get("qa"))
        rec = {"ts": time.time(), "reviewer": (reviewer or "").strip() or "reviewer", "decision": "select",
               "reason": "切换当前使用的候选", "status_before": before, "status_after": sx["v2_status"],
               "video": sx["video"], "attempt": chosen.get("attempt")}
        sx.setdefault("review_log", []).append(rec)
        sx.pop("human_review", None)
        px["output"] = {**px.get("output", {}), "stale": True}
        return rec


def migrate_statuses(pid: str) -> int:
    """Rename V2.0-V2.2 status names to the spec §5.3 names; QA records are not touched."""
    n = 0
    with store.edit(pid) as px:
        for sx in px.get("shots", []):
            st = sx.get("v2_status")
            new = qa.normalize_status(st)
            if st == "Failed" and (sx.get("human_review") or {}).get("decision") == "fail":
                new = qa.REJECTED
            if new != st:
                sx["v2_status"] = new
                n += 1
    return n


def review_queue(pid: str) -> dict:
    """Everything the review screen needs: shots awaiting a person, plus counts for the report."""
    p = store.get(pid)
    items = []
    for s in p["shots"]:
        q = s.get("qa_video") or {}
        st = qa.normalize_status(s.get("v2_status"))
        if st not in (qa.NEEDS_REVIEW, qa.SCRIPT_ISSUE, qa.FAILED, qa.REJECTED) and not s.get("review_log"):
            continue
        reasons = list(q.get("review_reasons") or [])
        if not reasons and st == qa.NEEDS_REVIEW:
            sc = q.get("total_score")
            reasons.append(f"模型评分 {sc}/100" if sc is not None else "预算停止或无法判断")
        items.append({
            "id": s["id"], "status": st, "reasons": reasons, "video": s.get("video", ""),
            "narration": s.get("narration", ""), "dialogue": s.get("dialogue", ""), "action": s.get("action", ""),
            "qa": {k: q.get(k) for k in ("total_score", "passed", "hard_fail", "hard_fail_reasons", "l1_failures", "flags",
                                         "issues", "qa_version", "state_confirmation", "lip_sync", "narration_timing",
                                         "sampled_frames", "frame_progression", "audio_check")},
            "candidates": [{"attempt": a.get("attempt"), "source": a.get("source"), "path": a.get("path"),
                            "mode": a.get("mode"), "score": (a.get("qa") or {}).get("total_score"),
                            "hard_fail": (a.get("qa") or {}).get("hard_fail"), "human": a.get("human"),
                            "qa_version": (a.get("qa") or {}).get("qa_version"),
                            "in_use": a.get("path") == s.get("video")} for a in s.get("attempts_video") or []],
            "review_log": s.get("review_log") or [],
        })
    sts = [qa.normalize_status(s.get("v2_status")) for s in p["shots"]]
    counts = {"passed": sts.count(qa.PASSED), "approved": sts.count(qa.APPROVED),
              "needs_review": sts.count(qa.NEEDS_REVIEW), "failed": sts.count(qa.FAILED),
              "rejected": sts.count(qa.REJECTED), "script_issue": sts.count(qa.SCRIPT_ISSUE), "total": len(sts)}
    counts["accepted"] = counts["passed"] + counts["approved"]
    return {"items": items, "counts": counts}


# ====================================================================== 6. assemble
MUSIC_SEGMENT_S = 60


def music_prompt(p: dict, seconds: float) -> str:
    sc = p.get("script") or {}
    mood = "，".join(x for x in (sc.get("genre"), sc.get("tone")) if x) or "温暖、克制"
    story = (sc.get("logline") or p.get("brief") or "")[:60]
    return (f"[纯音乐，无人声，无旁白，无歌词，为一部短片配乐：{story}。整体情绪：{mood}。"
            f"配器克制、旋律简单、留出对白空间，{int(round(seconds))}秒]")


def _vocal_free(pid: str, path: Path) -> dict:
    """Spec §7.1: generated music must not contain speech. ASR finding more than 2 characters = vocals."""
    from . import timing
    try:
        r = timing.asr_words(pid, path)
    except qa.BudgetExceededError:
        raise
    except Exception as e:  # noqa: BLE001
        return {"checked": False, "ok": None, "reason": str(e)[:120]}
    if not r.get("ok"):
        return {"checked": False, "ok": None, "reason": r.get("reason", "")}
    heard = "".join(ch for ch in (r.get("text") or "") if ch.isalnum())
    return {"checked": True, "ok": len(heard) <= 2, "heard": heard[:60], "model": r.get("model")}


def ai_music(pid: str, seconds: float) -> dict:
    """Generate (or reuse) the project's AI score. Returns {path, prompt, vocal_check} or raises."""
    p = store.get(pid)
    cached = p.get("ai_bgm") or {}
    # reuse while it was made for a film at least this long (shorter music is looped by the mixer)
    if cached.get("path") and store.abspath(pid, cached["path"]).exists() and float(cached.get("requested", 0)) >= seconds - 1:
        return cached
    m = Media(pid)
    d = store.project_dir(pid) / "audio"
    d.mkdir(exist_ok=True)
    stamp = int(time.time() * 1000)
    n = max(1, math.ceil(seconds / MUSIC_SEGMENT_S))
    seg = seconds / n + (2.0 if n > 1 else 0.0)
    prompt = music_prompt(p, seg)
    parts, checks = [], []
    for k in range(n):
        for attempt in range(2):
            pr = prompt if attempt == 0 else prompt.replace("[纯音乐", "[纯器乐演奏，绝对不要任何人声、朗读或念出文字")
            out = d / f"bgm_{stamp}_{k}_{attempt}.mp3"
            m.music(pr, out)
            chk = _vocal_free(pid, out)
            checks.append({"segment": k, "attempt": attempt, **chk})
            if chk.get("ok") is not False:
                parts.append(out)
                break
        else:
            raise RuntimeError("AI 配乐两次都检出人声")
    final = media.join_music(parts, d / f"bgm_{stamp}.wav")
    rec = {"path": store.rel(pid, final), "prompt": prompt, "seconds": round(media.wav_duration(final), 2),
           "requested": round(seconds, 2),
           "segments": len(parts), "vocal_check": checks, "model": m.s.get("music_model", "qwen-audio-3.1-tts-next"),
           "ts": time.time()}
    with store.edit(pid) as px:
        px["ai_bgm"] = rec
    return rec


def _choose_bgm(pid: str, seconds: float, d: Path, stamp: str) -> tuple[Path | None, str, str]:
    """Spec §7.1 order: uploaded > AI music > procedural score. Returns (path, kind, note)."""
    s0 = settings.load()
    p = store.get(pid)
    up = store.abspath(pid, p["bgm"]) if p.get("bgm") else None
    if up and up.exists():
        return up, "uploaded", ""
    src = s0.get("bgm_source", "ai" if s0.get("auto_bgm", True) else "none")
    if src == "none":
        return None, "", ""
    note = ""
    if src == "ai":
        if settings.media_mode(s0) != "real":
            note = "模拟模式不调用配乐模型，已用程序合成配乐"
        else:
            try:
                rec = ai_music(pid, seconds)
                return store.abspath(pid, rec["path"]), "ai", ""
            except qa.BudgetExceededError:
                raise
            except Exception as e:  # noqa: BLE001
                note = f"AI 配乐不可用，已降级为程序合成：{str(e)[:120]}"
    tone = ((p.get("script") or {}).get("tone") or "") + ((p.get("script") or {}).get("genre") or "")
    mood = "tense" if any(k in tone for k in ("悬疑", "紧张", "惊悚", "黑暗", "动作", "tense")) else "calm"
    return media.ambient_score(d / f"score_{stamp}.wav", seconds, mood), f"ambient-{mood}", note


def upload_shot_video(pid: str, sid: str, filename: str, data: bytes) -> dict:
    """Replace a shot's current video with an uploaded clip (supports QA-5 and manual overrides)."""
    ext = Path(filename or "clip.mp4").suffix.lower() or ".mp4"
    pdir = store.project_dir(pid)
    out = pdir / "videos" / f"{sid}_upload_{int(time.time() * 1000)}{ext}"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    rel = store.rel(pid, out)
    with store.edit(pid) as px:
        sx = next((x for x in px["shots"] if x["id"] == sid), None)
        if sx is None:
            out.unlink(missing_ok=True)
            raise KeyError(sid)
        atts = list(sx.get("attempts_video") or [])
        rec = {
            "attempt": max((int(a.get("attempt") or 0) for a in atts), default=0) + 1,
            "source": "upload",
            "ts": time.time(),
            "model": "upload",
            "mode": "upload",
            "keyframe": sx.get("keyframe", ""),
            "image_prompt": sx.get("image_prompt", ""),
            "video_prompt": sx.get("video_prompt", ""),
            "path": rel,
            "video_real": True,
            "video_has_voice": False,
        }
        atts.append(rec)
        sx["attempts_video"] = atts
        sx["video"] = rel
        sx["video_real"] = True
        sx["video_has_voice"] = False
        sx["selected_source"] = "upload"
        sx.setdefault("history_video", []).append(rel)
        sx.pop("human_review", None)
        sx.pop("qa_video", None)
        sx["v2_status"] = qa.PENDING
        _status(sx, "video", "done")
        px["output"] = {**px.get("output", {}), "stale": True}
        return sx


def assemble(pid: str, subtitles: bool | None = None, progress: Progress = _noop, allow_failed: bool = False) -> dict:
    s0 = settings.load()
    subtitles = s0.get("burn_subtitles", True) if subtitles is None else subtitles
    p = store.get(pid)
    if not p["shots"]:
        raise RuntimeError("还没有分镜")
    if not allow_failed:
        bad = [s["id"] for s in p["shots"] if qa.normalize_status(s.get("v2_status")) in (qa.FAILED, qa.REJECTED)]
        if bad:
            raise RuntimeError(f"存在未通过质检的镜头（{'、'.join(bad)}），请先在「QA 审核」中修复或人工确认后再合成成片")
    size = media.frame_size(p["settings"]["aspect"], int(s0.get("render_height") or 1080))
    crf = int(s0.get("render_crf") or 18)
    d = store.project_dir(pid) / "render"
    d.mkdir(exist_ok=True)
    clips, durs, trans, srt_rel, t = [], [], [], [], 0.0
    vwins: list[list[tuple[float, float]]] = []
    n = len(p["shots"])
    for i, shot in enumerate(p["shots"]):
        _check(pid)
        progress(i, n, "合成成片")
        src = store.abspath(pid, shot["video"]) if shot.get("video") else None
        if not src or not src.exists():
            kf = store.abspath(pid, shot["keyframe"]) if shot.get("keyframe") else None
            if not kf or not kf.exists():
                kf = media.placeholder_image(d / f"ph_{shot['id']}.jpg", shot["id"], shot.get("action", ""), size, "缺少画面")
            src = media.animatic(kf, d / f"anim_{shot['id']}.mp4", shot["duration"], size, shot.get("movement", ""))
        voices = []
        dlg_len = narr_len = 0.0
        if shot.get("audio") and not shot.get("video_has_voice"):
            voices.append((store.abspath(pid, shot["audio"]), 0.2))
            dlg_len = shot.get("audio_len", 0)
        narr_delay = 0.2 + (dlg_len + 0.2 if voices else 0)
        if shot.get("narr_delay") is not None:          # set by the narration timing repair (spec §4.1.1)
            narr_delay = max(narr_delay, float(shot["narr_delay"]))
        if shot.get("narr_audio"):
            voices.append((store.abspath(pid, shot["narr_audio"]), narr_delay))
            narr_len = shot.get("narr_audio_len", 0)
        dur = max(float(shot["duration"]), dlg_len + narr_len + 0.6, (narr_delay + narr_len + 0.4) if narr_len else 0)
        if shot.get("video_has_voice") and shot.get("video_real"):
            dur = max(dur, media.probe(src)["duration"])
        native_vol = 1.0 if shot.get("video_has_voice") else (0.3 if voices else 0.8)
        win = []
        if dlg_len:
            win.append((0.2, 0.2 + dlg_len))
        if narr_len:
            win.append((narr_delay, narr_delay + narr_len))
        if shot.get("video_has_voice"):
            win.append((0.2, 0.2 + float(shot.get("audio_len") or dur)))
        vwins.append(win)
        # timed subtitles: dialogue first, then narration (matches the voice track order)
        subs, srt_items = [], []
        cursor = 0.2
        if shot.get("dialogue"):
            dl = shot.get("audio_len") or max(1.5, len(shot["dialogue"]) * 0.25)
            end = cursor + dl if shot.get("narration") else dur - 0.05
            srt_items.append((shot["dialogue"], cursor, end))
            cursor = end + 0.2
        if shot.get("narration"):
            srt_items.append((shot["narration"], max(cursor if shot.get("dialogue") else 0.2, narr_delay), dur - 0.05))
        if subtitles:
            for k, (txt, st_, en_) in enumerate(srt_items):
                subs.append((media.subtitle_png(txt, size, d / f"sub_{shot['id']}_{k}.png"), st_, en_))
        tr = shot.get("transition") or ""
        clip = d / f"clip_{shot['id']}.mp4"
        media.build_clip(video=src, out=clip, size=size, duration=round(dur, 2), voices=voices,
                         native_volume=native_vol, subtitles=subs, fade_in=(i == 0), fade_out=(i == n - 1),
                         crf=max(12, crf - 2))
        clips.append(clip)
        durs.append(media.frames_to_sec(media.sec_to_frames(dur)))
        trans.append(tr if i else "")
        srt_rel.append(srt_items)
        t += dur
    progress(n, n, "合成成片")
    stamp = time.strftime("%H%M%S")
    final = d / f"final_{stamp}.mp4"
    bgm, bgm_kind, bgm_note = _choose_bgm(pid, t + 3, d, stamp)
    raw = d / f"premix_{stamp}.mp4"
    raw, starts = media.concat_xfade(clips, durs, trans, raw, bgm=bgm if bgm_kind else None,
                                     bgm_volume=0.22 if bgm_kind == "uploaded" else (0.30 if bgm_kind == "ai" else 0.16),
                                     crf=crf, voice_windows=vwins, duck_db=float(s0.get("duck_db", 10.0)))
    try:               # spec §7.2: -16 LUFS, true peak <= -1 dBTP
        media.loudnorm(raw, final, float(s0.get("target_lufs", -16.0)), float(s0.get("target_true_peak", -1.0)))
        raw.unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001
        shutil.move(str(raw), str(final))
        bgm_note = (bgm_note + "；" if bgm_note else "") + f"响度标准化失败：{str(e)[:120]}"
    loud = media.loudness(final)
    srt = []
    for st0, items in zip(starts, srt_rel):
        for txt, st_, en_ in items:
            srt.append(f"{len(srt)+1}\n{media.srt_time(st0 + st_)} --> {media.srt_time(st0 + en_)}\n{txt}\n")
    t = media.probe(final)["duration"] or t
    v_len, a_len = media.stream_duration(final, "v"), media.stream_duration(final, "a")
    if abs(v_len - a_len) > 0.3:
        raise RuntimeError(f"成片校验失败：视频轨 {v_len:.2f}s 与音频轨 {a_len:.2f}s 长度不一致")
    srt_path = d / f"final_{stamp}.srt"
    srt_path.write_text("\n".join(srt), encoding="utf-8")
    cover = d / f"cover_{stamp}.jpg"
    try:
        media.extract_frame(final, cover, at=min(1.0, t / 3))
    except Exception:
        cover = None
    for old in list(d.glob("final_*")) + list(d.glob("cover_*")) + list(d.glob("score_*")) + list(d.glob("premix_*")):
        if old.stem.split("_")[-1] != stamp:
            try:
                old.unlink()
            except Exception:
                pass
    with store.edit(pid) as px:
        px["output"] = {"video": store.rel(pid, final), "srt": store.rel(pid, srt_path),
                        "cover": store.rel(pid, cover) if cover else "", "duration": round(t, 1),
                        "stale": False, "made_at": time.time(),
                        "real_shots": sum(1 for s in px["shots"] if s.get("video_real")), "shots": len(px["shots"]),
                        "resolution": f"{size[0]}x{size[1]}", "bgm": bgm_kind, "bgm_note": bgm_note,
                        "loudness": loud,
                        "video_track": round(v_len, 2), "audio_track": round(a_len, 2),
                        "size_mb": round(final.stat().st_size / 1e6, 1)}
        return px["output"]


# ====================================================================== quick modes (图片 / 视频 tabs)
def quick_image(pid: str, prompt: str, refs: list[str] | None = None, aspect: str | None = None) -> str:
    p = store.get(pid)
    m = Media(pid)
    aspect = aspect or p["settings"]["aspect"]
    out = store.project_dir(pid) / "quick" / f"img_{int(time.time()*1000)}.png"
    ref_paths = [store.abspath(pid, r) for r in (refs or [])]
    m.image(prompt, out, media.image_size_param(aspect), refs=ref_paths, title="图片生成")
    rel = store.rel(pid, out)
    with store.edit(pid) as px:
        px["quick"].append({"kind": "image", "path": rel, "prompt": prompt, "ts": time.time()})
    return rel


def quick_video(pid: str, prompt: str, image: str | None = None, duration: int = 5, aspect: str | None = None) -> str:
    p = store.get(pid)
    m = Media(pid)
    aspect = aspect or p["settings"]["aspect"]
    img = store.abspath(pid, image) if image else None
    if img is None:
        img_rel = quick_image(pid, prompt, aspect=aspect)
        img = store.abspath(pid, img_rel)
    out = store.project_dir(pid) / "quick" / f"vid_{int(time.time()*1000)}.mp4"
    try:
        path, _ = m.video(prompt, out, mode="i2v", image=img, refs=[], audio=None, duration=duration, aspect=aspect,
                          negative="", movement="缓慢推进")
    except Cancelled:
        raise
    except Exception:
        path = media.animatic(img, out, duration, media.frame_size(aspect), "缓慢推进")
    rel = store.rel(pid, path)
    with store.edit(pid) as px:
        px["quick"].append({"kind": "video", "path": rel, "prompt": prompt, "ts": time.time()})
    return rel


def add_upload(pid: str, filename: str, data: bytes, note: str = "") -> dict:
    ext = Path(filename).suffix.lower()
    kind = "image" if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp") else "audio" if ext in (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg") else "text"
    out = store.project_dir(pid) / "uploads" / f"{int(time.time()*1000)}{ext or '.bin'}"
    out.write_bytes(data)
    item = {"name": filename, "path": store.rel(pid, out), "kind": kind, "note": note}
    if kind == "text":
        try:
            item["text"] = data.decode("utf-8")[:20000]
        except UnicodeDecodeError:
            item["text"] = data.decode("gbk", "ignore")[:20000]
    with store.edit(pid) as p:
        p["uploads"].append(item)
    return item


def import_library_anchor(pid: str, lib_id: str) -> dict:
    lib = {x["lib_id"]: x for x in store.library()}
    item = lib[lib_id]
    with store.edit(pid) as p:
        same = next((a for a in p["anchors"] if a["name"] == item["name"]), None)
        if same:   # same name already in project -> adopt the library look for it
            aid = same["id"]
        else:
            n = sum(1 for a in p["anchors"] if a["type"] == item["type"]) + 1
            aid = f"{_PREFIX.get(item['type'], 'prop')}_{n}"
            while any(a["id"] == aid for a in p["anchors"]):
                n += 1
                aid = f"{_PREFIX.get(item['type'], 'prop')}_{n}"
        dst = store.project_dir(pid) / "anchors" / f"{aid}_lib{int(time.time())}{Path(item['image']).suffix}"
        shutil.copy(store.LIBRARY_DIR / item["image"], dst)
        a = same if same else {"id": aid}
        a.update({k: item.get(k, "") for k in ("type", "name", "description", "visual_prompt", "gender", "age", "voice") if item.get(k)})
        a.update({"image": store.rel(pid, dst), "locked": True, "status": {"image": "done"}, "from_library": lib_id})
        a.setdefault("history", []).append(a["image"])
        if not same:
            p["anchors"].append(a)
        for s in p["shots"]:
            if a["name"] in s.get("characters", []) + s.get("props", []) + [s.get("scene")] and s.get("keyframe"):
                s.setdefault("status", {})["keyframe"] = "stale"
        return a


def save_to_library(pid: str, aid: str) -> dict:
    p = store.get(pid)
    a = next(x for x in p["anchors"] if x["id"] == aid)
    if not a.get("image"):
        raise RuntimeError("这个主体还没有设定图")
    items = store.library()
    lib_id = f"lib_{int(time.time()*1000)}"
    src = store.abspath(pid, a["image"])
    dst_name = f"{lib_id}{src.suffix}"
    shutil.copy(src, store.LIBRARY_DIR / dst_name)
    item = {k: a.get(k, "") for k in ("type", "name", "description", "visual_prompt", "gender", "age", "voice")}
    item.update({"lib_id": lib_id, "image": dst_name, "saved_at": time.time(), "from_project": pid})
    items.append(item)
    store.library_save(items)
    return item


# ====================================================================== V3 project clone & ZIP bundle (spec §5.3, §5.4)
def clone_project_v3(src_pid: str, title: str = "", keep_keyframes: bool = True, keep_voices: bool = True) -> dict:
    """Clone an existing project's script, settings, anchors, and storyboard into a fresh V3 copy
    with `source_project` linked for instant blind A/B against the source version."""
    src = store.snapshot(src_pid)
    src_dir = store.project_dir(src_pid)
    new_title = title.strip() or f"{src.get('title') or src_pid} · V3"
    dst = store.new_project(brief=src.get("brief", ""), skill=src.get("skill", ""), title=new_title)
    dst_pid = dst["id"]
    dst_dir = store.project_dir(dst_pid)

    def _copy_asset(rel_p: str) -> str:
        if not rel_p or rel_p.startswith("lib:"):
            return rel_p
        sp = src_dir / rel_p
        if not sp.exists():
            return ""
        dp = dst_dir / rel_p
        dp.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(sp, dp)
        return rel_p

    new_anchors = []
    for a in copy.deepcopy(src.get("anchors") or []):
        a["image"] = _copy_asset(a.get("image", ""))
        a["upload"] = _copy_asset(a.get("upload", ""))
        a["history"] = [x for x in (_copy_asset(h) for h in (a.get("history") or [])) if x]
        new_anchors.append(a)

    new_shots = []
    for s in copy.deepcopy(src.get("shots") or []):
        clean_s = {k: s.get(k) for k in ("id", "scene", "characters", "props", "shot_size", "angle", "movement",
                                          "duration", "action", "dialogue", "speaker", "narration", "transition",
                                          "image_prompt", "video_prompt", "narr_delay") if k in s}
        clean_s["status"] = {}
        if keep_keyframes and s.get("keyframe"):
            kf = _copy_asset(s["keyframe"])
            if kf:
                clean_s["keyframe"] = kf
                clean_s["history"] = [kf]
                clean_s["status"]["keyframe"] = "done"
        if keep_keyframes and s.get("end_keyframe"):     # same first+last inputs as the source, for a fair A/B
            ekf = _copy_asset(s["end_keyframe"])
            if ekf:
                clean_s["end_keyframe"] = ekf
        if keep_voices:
            for af in ("audio", "narr_audio"):
                if s.get(af):
                    copied = _copy_asset(s[af])
                    if copied:
                        clean_s[af] = copied
                        if s.get(af + "_len"):
                            clean_s[af + "_len"] = s[af + "_len"]
            if clean_s.get("audio") or clean_s.get("narr_audio"):
                clean_s["status"]["audio"] = "done"
        clean_s["v2_status"] = qa.PENDING
        new_shots.append(clean_s)

    with store.edit(dst_pid) as px:
        px["settings"] = copy.deepcopy(src.get("settings") or px["settings"])
        px["script"] = copy.deepcopy(src.get("script"))
        px["anchors"] = new_anchors
        px["shots"] = new_shots
        px["source_project"] = src_pid
    return store.get(dst_pid)


def export_bundle_zip(pid: str) -> bytes:
    """Pack final MP4, SRT, script.json, qa_summary.json, and cost_summary.json into an in-memory ZIP (V3 §5.4)."""
    p = store.snapshot(pid)
    pdir = store.project_dir(pid)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        out = p.get("output") or {}
        if out.get("video") and (pdir / out["video"]).exists():
            zf.write(pdir / out["video"], arcname=f"{p.get('title') or pid}.mp4")
        if out.get("srt") and (pdir / out["srt"]).exists():
            zf.write(pdir / out["srt"], arcname=f"{p.get('title') or pid}.srt")
        zf.writestr("script.json", json.dumps(p.get("script") or {}, ensure_ascii=False, indent=2))
        qa_sum = [{
            "id": s["id"],
            "status": s.get("v2_status"),
            "video": s.get("video", ""),
            "score": (s.get("qa_video") or {}).get("total_score"),
            "l1_failures": (s.get("qa_video") or {}).get("l1_failures") or [],
            "flags": (s.get("qa_video") or {}).get("flags") or [],
            "human_review": s.get("human_review"),
        } for s in p.get("shots") or []]
        zf.writestr("qa_summary.json", json.dumps(qa_sum, ensure_ascii=False, indent=2))
        zf.writestr("cost_summary.json", json.dumps(p.get("cost") or {}, ensure_ascii=False, indent=2))
    return buf.getvalue()
