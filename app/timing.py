"""Narration timing check for state-change shots (V2 spec §4.1.1, R3).

A shot like S01 ("the lighthouse went out") can show the right end state and still be wrong:
the narrator says "went out" while the lamp is still lit. This module measures

  t_state  - when the state change happens on screen: mean brightness of the light-source
             region, sampled every 0.25 s, first drops below 30% of its starting level and
             stays there to the end (the region comes from the vision model, or the whole
             upper frame when that fails)
  t_speech - when the narrator says the state word (e.g. 熄): word timestamps from
             qwen-audio-3.1-asr-flash on the narration track, plus where the assembler places
             that track in the shot

and passes when t_speech >= t_state - 0.2 s. Repairs, cheapest first: delay the narration in
the timeline; move the line to the start of the next shot; then (needs new video) extend or
regenerate. The first two cost nothing to render.
"""
from __future__ import annotations

import base64
import tempfile
import time
from pathlib import Path

import requests
from PIL import Image

from . import llm, media, settings, store

TOLERANCE_S = 0.2
STEP_S = 0.25
DROP_RATIO = 0.30
MAX_HOLD_S = 1.5        # how long the last frame may be held to fit a delayed narration line

# words that name the state change in narration, and which way the light goes
STATE_WORDS = [("熄", "off"), ("灭", "off"), ("暗", "off"), ("黑", "off"), ("关", "off"),
               ("亮", "on"), ("点燃", "on"), ("点亮", "on"), ("燃", "on"), ("开灯", "on")]

REGION_PROMPT = """这是一个分镜视频的第一帧。剧本动作：{action}
旁白：{speech}
请找出画面中会发生“亮/灭”状态变化的光源区域（例如灯塔顶部的灯室、煤油灯、窗户的灯光）。
只输出合法 JSON：{{"found": true或false, "label": "区域是什么", "box": [x0, y0, x1, y1]}}
box 为归一化坐标（0 到 1，左上角为原点），框住光源本身，宁小勿大。"""


# ---------------------------------------------------------------- pure helpers (unit-tested)
def state_word(text: str) -> tuple[str, str] | None:
    """The first state-change word in the narration and its direction ("off" / "on")."""
    best = None
    for w, kind in STATE_WORDS:
        i = (text or "").find(w)
        if i >= 0 and (best is None or i < best[0]):
            best = (i, w, kind)
    return (best[1], best[2]) if best else None


def find_state_time(series: list[tuple[float, float]], kind: str = "off") -> float | None:
    """First sample time after which the region stays changed until the end.

    off: brightness below DROP_RATIO x the starting level; on: above the start level plus
    70% of the rise to the final level (only when it clearly rises). None if no change."""
    if len(series) < 3:
        return None
    base = sum(v for _, v in series[:2]) / 2
    if kind == "off":
        if base <= 1e-6:
            return None
        thr = base * DROP_RATIO
        changed = [v < thr for _, v in series]
    else:
        top = max(v for _, v in series[-3:])
        if top < base * 1.5 + 5:
            return None
        thr = base + 0.7 * (top - base)
        changed = [v > thr for _, v in series]
    if not changed[-1]:
        return None
    k = len(changed) - 1
    while k > 0 and changed[k - 1]:
        k -= 1
    return round(series[k][0], 2)


def word_onset(words: list[dict], word: str) -> float | None:
    """Start time (s) of `word` in ASR word timestamps (ms), matching inside multi-char tokens."""
    for w in words:
        if word in (w.get("text") or ""):
            return round(float(w.get("begin_time") or 0) / 1000.0, 3)
    joined, spans = "", []
    for w in words:
        t = w.get("text") or ""
        spans.append((len(joined), len(joined) + len(t), w))
        joined += t
    i = joined.find(word)
    if i >= 0:
        for a, b, w in spans:
            if a <= i < b:
                return round(float(w.get("begin_time") or 0) / 1000.0, 3)
    return None


def default_narr_delay(shot: dict) -> float:
    """Where the assembler starts the narration track in a shot (must match pipeline.assemble)."""
    dlg = 0.0
    if shot.get("audio") and not shot.get("video_has_voice"):
        dlg = float(shot.get("audio_len") or 0) + 0.2
    base = 0.2 + dlg
    if shot.get("narr_delay") is not None:
        return max(base, float(shot["narr_delay"]))
    return base


def plan_fix(t_state: float, t_speech: float, delay: float, narr_len: float, video_len: float,
             next_shot: dict | None) -> dict:
    """Cheapest repair that makes the narration land after the change (spec §4.1.1 step 4)."""
    need = round(t_state - t_speech + 0.15, 2)          # small margin after the change
    new_delay = round(delay + max(0.0, need), 2)
    end_at = new_delay + narr_len + 0.4
    if end_at <= video_len + MAX_HOLD_S:
        return {"option": "delay_narration", "narr_delay": new_delay,
                "hold_s": round(max(0.0, end_at - video_len), 2),
                "why": f"旁白推迟 {new_delay - delay:.2f}s，镜头末帧最多停留 {max(0.0, end_at - video_len):.2f}s"}
    if next_shot is not None and not (next_shot.get("narration") or "").strip():
        return {"option": "move_to_next", "target": next_shot.get("id"),
                "why": f"推迟后需要停留 {end_at - video_len:.2f}s，超过 {MAX_HOLD_S}s；改为放到下一镜开头"}
    return {"option": "regenerate", "why": "推迟或挪到下一镜都不可行，需要延长镜头或重新生成画面"}


# ---------------------------------------------------------------- measurements (need ffmpeg / API)
def brightness_series(video: str | Path, box: list[float] | None, step: float = STEP_S) -> list[tuple[float, float]]:
    """Mean luma of `box` (normalised x0,y0,x1,y1) every `step` seconds."""
    video = Path(video)
    with tempfile.TemporaryDirectory() as td:
        media.run(["-i", video, "-vf", f"fps={1 / step:.4f},scale=320:-2", "-q:v", "3", Path(td) / "f_%04d.jpg"])
        files = sorted(Path(td).glob("f_*.jpg"))
        out = []
        for i, fp in enumerate(files):
            im = Image.open(fp).convert("L")
            w, h = im.size
            x0, y0, x1, y1 = box or (0.0, 0.0, 1.0, 0.5)
            crop = im.crop((int(x0 * w), int(y0 * h), max(int(x0 * w) + 1, int(x1 * w)), max(int(y0 * h) + 1, int(y1 * h))))
            px = list(crop.getdata())
            out.append((round(i * step + step / 2, 2), sum(px) / max(1, len(px))))
        return out


def _valid_box(box) -> list[float] | None:
    try:
        x0, y0, x1, y1 = (float(v) for v in box)
    except Exception:
        return None
    if max(x0, y0, x1, y1) > 1.5:              # model answered in per-mille or pixels of a 1000 grid
        x0, y0, x1, y1 = (v / 1000.0 for v in (x0, y0, x1, y1))
    x0, x1 = sorted((max(0.0, min(1.0, x0)), max(0.0, min(1.0, x1))))
    y0, y1 = sorted((max(0.0, min(1.0, y0)), max(0.0, min(1.0, y1))))
    if x1 - x0 < 0.01 or y1 - y0 < 0.01:
        return None
    return [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)]


def locate_region(pid: str | None, shot: dict, video: Path) -> dict:
    from . import qa
    s = settings.load()
    with tempfile.TemporaryDirectory() as td:
        f0 = Path(td) / "first.jpg"
        media.extract_frame(video, f0, at=0.15)
        if pid:
            qa.check_budget(pid, qa.UNIT_COST_CNY["vlm_qa"], s)
        res = llm.vision_json(REGION_PROMPT.format(action=shot.get("action", ""), speech=shot.get("narration", "")), [f0])
    if pid:
        qa.record_cost_and_call(pid, qa.UNIT_COST_CNY["vlm_qa"], {
            "ts": round(time.time(), 3), "request_type": "vlm_state_region", "model": s.get("vl_model", "qwen3-vl-plus"),
            "shot_id": shot.get("id"), "final_status": "succeeded"})
    box = _valid_box(res.get("box")) if res.get("found") else None
    return {"box": box, "label": res.get("label", ""), "method": "vlm_region" if box else "upper_half_fallback"}


def asr_words(pid: str | None, audio: Path) -> dict:
    """Word timestamps from qwen-audio-3.1-asr-flash (DashScope synchronous call).

    Measured in this project: the call needs `format` and `sample_rate`; it returns
    output.sentence.words[] with begin_time / end_time in milliseconds."""
    from . import qa
    s = settings.load()
    key = settings.llm_key(s)
    if not key:
        return {"ok": False, "reason": "未配置密钥"}
    model = s.get("asr_model", "qwen-audio-3.1-asr-flash")
    audio = Path(audio)
    rate = _sample_rate(audio)
    fmt = audio.suffix.lstrip(".").lower() or "wav"
    body = {"model": model,
            "input": {"messages": [{"role": "user", "content": [
                {"audio": f"data:audio/{fmt};base64,{base64.b64encode(audio.read_bytes()).decode()}"}]}]},
            "parameters": {"format": fmt, "sample_rate": rate or 24000, "asr_options": {"enable_words": True}}}
    if pid:
        qa.check_budget(pid, qa.UNIT_COST_CNY["asr"], s)
    url = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
    r = requests.post(url, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                      json=body, timeout=90)
    no_words = r.status_code == 400 and "ASR_RESPONSE_HAVE_NO_WORDS" in (r.text or "")
    if pid:
        qa.record_cost_and_call(pid, qa.UNIT_COST_CNY["asr"], {
            "ts": round(time.time(), 3), "request_type": "asr_words", "model": model,
            "final_status": "succeeded" if (r.status_code == 200 or no_words) else "failed",
            **({} if (r.status_code == 200 or no_words) else {"error_reason": r.text[:200]})})
    if no_words:
        return {"ok": True, "model": model, "text": "", "words": [], "no_speech": True}
    if r.status_code != 200:
        return {"ok": False, "reason": f"HTTP {r.status_code}", "model": model}
    out = r.json().get("output") or {}
    sent = out.get("sentence") or (out.get("output") or {}).get("sentence") or {}
    return {"ok": True, "model": model, "text": sent.get("text") or out.get("text", ""),
            "words": [{"text": w.get("text", ""), "begin_time": w.get("begin_time"), "end_time": w.get("end_time")}
                      for w in sent.get("words") or []]}


def _silence_onset(audio: Path) -> float:
    """Fallback when ASR is unavailable: first non-silent moment of the narration track."""
    import subprocess
    import sys
    flags = 0x08000000 if sys.platform == "win32" else 0
    try:
        p = subprocess.run([media.ffmpeg(), "-hide_banner", "-i", str(audio), "-af", "silencedetect=n=-40dB:d=0.05",
                            "-f", "null", "-"], capture_output=True, creationflags=flags)
        log = p.stderr.decode("utf-8", "ignore")
    except Exception:
        return 0.0
    import re
    starts = [float(x) for x in re.findall(r"silence_start:\s*(-?[\d.]+)", log)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([\d.]+)", log)]
    if starts and ends and starts[0] <= 0.02:          # the track opens with silence
        return round(ends[0], 3)
    return 0.0


def _sample_rate(audio: Path) -> int:
    import wave
    try:
        with wave.open(str(audio), "rb") as w:
            return int(w.getframerate())
    except Exception:
        return 0


def check_narration_timing(pid: str, shot: dict, video: str | Path | None = None) -> dict:
    """Measure t_state and t_speech for one shot and decide whether they agree (spec §4.1.1)."""
    narration = (shot.get("narration") or "").strip()
    if not narration or not shot.get("narr_audio"):
        return {"applicable": False, "reason": "无旁白"}
    sw = state_word(narration)
    if not sw:
        return {"applicable": False, "reason": "旁白不描述亮/灭状态变化"}
    word, kind = sw
    vpath = Path(video) if video else store.abspath(pid, shot["video"])
    narr = store.abspath(pid, shot["narr_audio"])
    if not vpath.exists() or not narr.exists():
        return {"applicable": True, "evaluated": False, "reason": "缺少视频或旁白文件"}

    # cache per (video, narration) so a re-check after a repair costs nothing
    cache = shot.get("timing_cache") or {}
    key = f"{vpath.name}|{shot.get('narr_audio')}"
    if cache.get("key") == key:
        region, words, asr_model = cache["region"], cache["words"], cache.get("asr_model", "")
    else:
        region = locate_region(pid, shot, vpath)
        asr = asr_words(pid, narr)
        words, asr_model = (asr.get("words") or []), asr.get("model", "")
        cache = {"key": key, "region": region, "words": words, "asr_model": asr_model if asr.get("ok") else ""}
        with store.edit(pid) as px:
            sx = next(x for x in px["shots"] if x["id"] == shot["id"])
            sx["timing_cache"] = cache

    series = brightness_series(vpath, region.get("box"))
    t_state = find_state_time(series, kind)
    onset = word_onset(words, word) if words else None
    method_speech = f"asr_words:{asr_model}" if onset is not None else "silence_onset+char_position"
    if onset is None:                                      # fallback: proportional position in the line
        lead = _silence_onset(narr)
        nlen = float(shot.get("narr_audio_len") or media.wav_duration(narr))
        i = narration.find(word)
        onset = round(lead + (nlen - lead) * i / max(1, len(narration)), 3)
    delay = default_narr_delay(shot)
    t_speech = round(delay + onset, 3)
    vlen = media.probe(vpath)["duration"] or float(shot.get("duration") or 5)
    res = {
        "applicable": True, "evaluated": True, "word": word, "kind": kind,
        "t_state": t_state, "t_speech": t_speech, "narr_delay": delay, "word_onset_in_track": onset,
        "region": region, "method_state": f"brightness_{region.get('method')}", "method_speech": method_speech,
        "series": [[t, round(v, 1)] for t, v in series], "video_len": round(vlen, 2), "tolerance_s": TOLERANCE_S,
    }
    if t_state is None:
        res.update(consistent=None, verdict="no_state_change",
                   note="画面里没有测到持续的状态变化；是否达成末态由画面评委判断")
        return res
    ok = t_speech >= t_state - TOLERANCE_S
    res.update(consistent=ok, verdict="consistent" if ok else "too_early")
    if not ok:
        pp = store.get(pid)
        ids = [x["id"] for x in pp["shots"]]
        k = ids.index(shot["id"]) if shot["id"] in ids else -1
        nxt = pp["shots"][k + 1] if 0 <= k < len(ids) - 1 else None
        nlen = float(shot.get("narr_audio_len") or media.wav_duration(narr))
        res["fix_plan"] = plan_fix(t_state, t_speech, delay, nlen, vlen, nxt)
    return res


CONFIRM_PROMPT = """你是独立的第二位质检评委。这 {n} 张图取自同一个视频，时间分别是 {stamps}。
旁白在 {t_speech:.2f}s 说出“{word}”（{line}）。
请判断：在旁白说出“{word}”的那一刻（看对应时间的图），画面里的光源处于什么状态？
只输出合法 JSON：{{"state_at_speech": "on|off|unclear", "evidence": "第几张图看到了什么"}}
on 表示仍然明亮发光；off 表示已经熄灭/变暗；无法判断填 unclear。"""


def confirm_timing(pid: str | None, shot: dict, video: Path, check: dict) -> dict:
    """Second look at a timing conflict: what does the screen show when the word is spoken?"""
    from . import qa
    s = settings.load()
    vlen = float(check.get("video_len") or media.probe(video)["duration"] or 5)
    ts = sorted({round(min(vlen - 0.1, max(0.1, t)), 2) for t in
                 (check["t_speech"] - 0.25, check["t_speech"], check["t_speech"] + 0.25, check["t_state"] + 0.3)})
    with tempfile.TemporaryDirectory() as td:
        frames = []
        for i, t in enumerate(ts):
            fp = Path(td) / f"t_{i}.jpg"
            media.extract_frame(video, fp, at=t)
            frames.append(fp)
        if pid:
            qa.check_budget(pid, qa.UNIT_COST_CNY["vlm_qa"], s)
        res = llm.vision_json(CONFIRM_PROMPT.format(n=len(frames), stamps="，".join(f"图{i + 1}={t:.2f}s" for i, t in enumerate(ts)),
                                                    t_speech=check["t_speech"], word=check["word"],
                                                    line=shot.get("narration", "")), frames)
    if pid:
        qa.record_cost_and_call(pid, qa.UNIT_COST_CNY["vlm_qa"], {
            "ts": round(time.time(), 3), "request_type": "vlm_timing_confirm", "model": s.get("vl_model", "qwen3-vl-plus"),
            "shot_id": shot.get("id"), "final_status": "succeeded"})
    st = str(res.get("state_at_speech") or "unclear").lower()
    expect_before = "on" if check.get("kind") == "off" else "off"     # state before the change
    res["state_at_speech"] = st if st in ("on", "off", "unclear") else "unclear"
    res["confirmed"] = res["state_at_speech"] == expect_before
    res["frame_times"] = ts
    return res


def apply_timing_fix(pid: str, sid: str, plan: dict, check: dict) -> dict:
    """Apply a no-regeneration repair and keep the audit trail on the shot."""
    opt = plan.get("option")
    with store.edit(pid) as px:
        ids = [x["id"] for x in px["shots"]]
        sx = px["shots"][ids.index(sid)]
        rec = {"ts": time.time(), "option": opt, "why": plan.get("why", ""),
               "t_state": check.get("t_state"), "t_speech_before": check.get("t_speech")}
        if opt == "delay_narration":
            rec["narr_delay_before"] = check.get("narr_delay")
            sx["narr_delay"] = plan["narr_delay"]
            rec["narr_delay_after"] = plan["narr_delay"]
        elif opt == "move_to_next":
            nx = px["shots"][ids.index(plan["target"])]
            sx.setdefault("narration_v1", sx.get("narration", ""))
            for k in ("narration", "narr_audio", "narr_audio_len"):
                if sx.get(k) not in (None, ""):
                    nx[k] = sx[k]
            nx["narr_delay"] = 0.2
            nx.setdefault("script_revisions", []).append({"ts": time.time(), "field": "narration", "from": "",
                                                         "to": nx.get("narration", ""), "reason": f"从 {sid} 移入（旁白时序修复）"})
            sx.setdefault("script_revisions", []).append({"ts": time.time(), "field": "narration", "from": sx.get("narration", ""),
                                                         "to": "", "reason": f"移到 {plan['target']} 开头（旁白时序修复）"})
            for k in ("narration", "narr_audio", "narr_audio_len", "narr_delay"):
                sx.pop(k, None)
        else:
            return {"applied": False, **plan}
        sx.setdefault("timing_fixes", []).append(rec)
        px["output"] = {**px.get("output", {}), "stale": True}
    return {"applied": True, **plan}
