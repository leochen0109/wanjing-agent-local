"""Mock Video Agent V1 / V2 / V3 (spec §5.6). Deterministic: the same task + version + config always
produces the same decisions and a byte-identical MOCK-watermarked clip."""
from __future__ import annotations

import json
import random
from pathlib import Path

from PIL import Image, ImageDraw

from ..core import media
from ..core.ids import sha
from .base import AgentAdapter, ExecutionResult

PROFILES = {
    "mock-video-agent@1.0": {
        "label": "V1", "tool_failure": 0.10, "planning_error": 0.06, "fixed_duration": 6.0, "fixed_aspect": "16:9",
        "subject_ok": 0.90, "setting_ok": 0.85, "action_ok": {"easy": 0.85, "medium": 0.70, "hard": 0.50},
        "style_ok": 0.60, "subtitle_missing": 0.70, "audio_ok": 0.50, "resolution_cap": 720,
        "ambiguous": 0.15, "latency": (20, 40), "cost": 0.12,
        "summary": "任务理解较好，但时长 / 画幅不遵循（固定 6 s、16:9），风格与字幕弱。",
    },
    "mock-video-agent@2.0": {
        "label": "V2", "tool_failure": 0.04, "planning_error": 0.02, "fixed_duration": None, "fixed_aspect": None,
        "subject_ok": 0.95, "setting_ok": 0.95, "action_ok": {"easy": 0.95, "medium": 0.85, "hard": 0.65},
        "style_ok": 0.85, "subtitle_missing": 0.50, "audio_ok": 0.90, "resolution_cap": 2160,
        "ambiguous": 0.10, "latency": (30, 60), "cost": 0.18,
        "summary": "整体完成率更高，约束遵循正确；字幕 / 音频类与困难动作仍会失败。",
    },
    "mock-video-agent@2.1": {
        "label": "V3", "tool_failure": 0.04, "planning_error": 0.02, "fixed_duration": None, "fixed_aspect": None,
        "subject_ok": 0.95, "setting_ok": 0.95, "action_ok": {"easy": 0.95, "medium": 0.85, "hard": 0.65},
        "style_ok": 0.85, "subtitle_missing": 0.05, "audio_ok": 0.95, "resolution_cap": 2160,
        "vertical_crop_bug": 0.35, "ambiguous": 0.10, "latency": (30, 60), "cost": 0.18,
        "summary": "修复字幕 / 音频；但新的裁切逻辑使 35% 的 9:16 任务被错误输出为 1:1（回归）。",
    },
}

ASPECT_SIZE = {"16:9": (640, 360), "9:16": (360, 640), "1:1": (480, 480), "4:3": (480, 360), "3:4": (360, 480), "21:9": (840, 360)}
WRONG = {"subject": "a parked car", "setting": "an empty office", "action": "standing still", "style": "flat stock footage"}


class MockVideoAgent(AgentAdapter):
    mode = "mock"

    def __init__(self, key: str):
        self.key = key
        self.p = PROFILES[key]

    def run(self, task: dict, config: dict, workdir: Path, emit) -> ExecutionResult:
        p = self.p
        rng = random.Random(int(sha(f"{self.key}|{task['fingerprint']}|{config.get('config_hash', '')}"), 16))
        parsed = task.get("parsed", {})
        cons = task.get("constraints", {})
        diff = task.get("difficulty", "medium")
        res = ExecutionResult(status="succeeded")
        lat = round(rng.uniform(*p["latency"]), 1)
        res.latency_s, res.est_cost_usd = lat, p["cost"]
        steps = [("parse_request", 0.08), ("plan_shots", 0.12), ("generate_video", 0.6), ("post_process", 0.1), ("export_file", 0.1)]
        draw = {k: rng.random() for k in ("tool", "plan", "subject", "setting", "action", "style", "subs", "audio", "amb", "crop", "fail_step", "amb_crit", "conflict")}
        fail = draw["tool"] < p["tool_failure"]
        fail_step = ["generate_video", "export_file", "plan_shots"][int(draw["fail_step"] * 3)]
        plan_err = draw["plan"] < p["planning_error"]

        # ---- decide what the mock "really" produced (this is the ground truth for the heuristic judge)
        target_d = float(str(cons.get("duration_s") or parsed.get("duration_s") or 8.0).rstrip("~"))
        out_d = p["fixed_duration"] if p["fixed_duration"] else target_d
        out_d = min(max(out_d, 2.0), 60.0)      # the render service cannot make clips < 2 s or > 60 s
        target_ar = cons.get("aspect_ratio") or "16:9"
        out_ar = p["fixed_aspect"] or target_ar
        if p.get("vertical_crop_bug") and target_ar == "9:16" and draw["crop"] < p["vertical_crop_bug"]:
            out_ar = "1:1"
        w, h = ASPECT_SIZE.get(out_ar, (640, 360))
        if cons.get("resolution"):
            short = min(int(cons["resolution"]), p["resolution_cap"])
            scale = short / min(w, h)
            w, h = int(w * scale) // 2 * 2, int(h * scale) // 2 * 2
        content = {}
        for k in ("subject", "setting", "action", "style"):
            want = parsed.get(k)
            if not want:
                continue
            prob = p["action_ok"][diff] if k == "action" else p[f"{k}_ok"]
            ok = draw[k] < prob and not (plan_err and k in ("subject", "setting"))
            content[k] = {"wanted": want, "rendered": want if ok else WRONG[k], "correct": ok}
        if parsed.get("time_of_day") and "setting" in content:
            content["setting"]["wanted"] += f" ({parsed['time_of_day']})"
            if content["setting"]["correct"]:
                content["setting"]["rendered"] = content["setting"]["wanted"]
        want_subs = bool(task.get("deliverables", {}).get("subtitles") or parsed.get("subtitles"))
        has_subs = want_subs and not (draw["subs"] < p["subtitle_missing"])
        want_audio = bool(parsed.get("narration") or parsed.get("music"))
        has_audio = (draw["audio"] < p["audio_ok"]) if want_audio else (draw["audio"] < 0.5)
        ambiguous = draw["amb"] < p["ambiguous"]

        # ---- emit trajectory
        t = 0.0
        for i, (name, frac) in enumerate(steps):
            dt = round(lat * frac, 1)
            args = {"parse_request": {"text": task["prompt"][:200]},
                    "plan_shots": {"shots": 3 if out_d >= 6 else 1, "style": parsed.get("style")},
                    "generate_video": {"duration_s": out_d, "aspect_ratio": out_ar, "size": f"{w}x{h}"},
                    "post_process": {"subtitles": has_subs, "audio": has_audio},
                    "export_file": {"format": "mp4"}}[name]
            if fail and name == fail_step:
                err = {"generate_video": "render service returned 503 after 2 retries",
                       "export_file": "muxer error: moov atom not written",
                       "plan_shots": "planner returned an empty shot list"}[name]
                res.tool_calls.append({"name": name, "args": args, "result": {"error": err}, "status": "error", "latency_s": dt})
                emit(name, "error", f"{name} failed: {err}", {"t": round(t + dt, 1)})
                res.status = "failed"
                res.retry_count = 2 if name == "generate_video" else 0
                res.error = {"type": "tool_error", "tool": name, "message": err}
                break
            result = {"ok": True}
            if name == "plan_shots" and plan_err:
                result = {"ok": True, "warning": "planner dropped the subject and setting from the shot list"}
            if name == "generate_video":
                result = {"ok": True, "rendered": {k: v["rendered"] for k, v in content.items()}}
            res.tool_calls.append({"name": name, "args": args, "result": result, "status": "ok", "latency_s": dt})
            emit(name, "step", f"{name} ok", {"t": round(t + dt, 1), **({"warning": result["warning"]} if "warning" in result else {})})
            t += dt
        manifest = {"mock": True, "agent": self.key, "label": p["label"], "duration_s": out_d, "aspect_ratio": out_ar,
                    "size": [w, h], "content": content, "subtitles": has_subs, "audio": has_audio,
                    "planning_error": plan_err, "ambiguous": ambiguous,
                    "ambiguous_criterion": ["subject", "setting", "action", "style"][int(draw["amb_crit"] * 4)]}
        res.output = {"manifest": manifest}
        if res.status != "succeeded":
            return res

        # ---- render a real, playable MOCK clip (cached by content)
        workdir = Path(workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        ck = sha(json.dumps(manifest, sort_keys=True) + task["title"])[:20]
        mp4 = workdir / f"{p['label']}_{ck}.mp4"
        if not mp4.exists():
            _render(mp4, manifest, task, w, h, out_d, has_audio, int(ck[:6], 16))
        res.artifacts.append({"kind": "video", "label": f"Mock output ({p['label']})", "path": str(mp4), "meta": {"manifest": manifest}})
        mf = workdir / f"{p['label']}_{ck}.manifest.json"
        mf.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        res.artifacts.append({"kind": "json", "label": "Mock manifest", "path": str(mf), "meta": {}})
        if has_subs:
            srt = workdir / f"{p['label']}_{ck}.srt"
            srt.write_text(f"1\n00:00:00,300 --> 00:00:{min(59, int(out_d)):02d},000\n{task['title'][:60]}\n", encoding="utf-8")
            res.artifacts.append({"kind": "subtitle", "label": "Subtitles", "path": str(srt), "meta": {}})
        emit("deliver", "output", f"delivered {mp4.name}", {"duration_s": out_d, "aspect_ratio": out_ar})
        return res


def _render(out: Path, m: dict, task: dict, w: int, h: int, dur: float, audio: bool, seed: int) -> None:
    rnd = random.Random(seed)
    c1 = (rnd.randint(20, 70), rnd.randint(20, 60), rnd.randint(60, 120))
    c2 = (rnd.randint(120, 220), rnd.randint(60, 140), rnd.randint(40, 120))
    img = Image.new("RGB", (w * 2, h * 2), c1)
    d = ImageDraw.Draw(img)
    for y in range(h * 2):
        a = y / (h * 2)
        d.line([(0, y), (w * 2, y)], fill=tuple(int(c1[i] * (1 - a) + c2[i] * a) for i in range(3)))
    for _ in range(7):
        r = rnd.randint(20, max(30, min(w, h) // 3))
        x, y = rnd.randint(0, w * 2), rnd.randint(0, h * 2)
        d.ellipse([x - r, y - r, x + r, y + r], outline=(255, 255, 255), width=3)
    W = w * 2
    f1, f2, f3 = media.font(max(18, W // 14)), media.font(max(14, W // 34)), media.font(max(12, W // 44))
    pad = W // 24
    d.text((pad, pad), f"MOCK · {m['label']}", font=f1, fill=(255, 255, 255))
    y = pad + int(f1.size * 1.5)
    desc = ", ".join(f"{k}: {v['rendered']}" for k, v in m["content"].items()) or "no content constraints"
    for line in _wrap(d, f"Simulated content — {desc}", f2, W - 2 * pad)[:5]:
        d.text((pad, y), line, font=f2, fill=(240, 240, 250))
        y += int(f2.size * 1.4)
    d.text((pad, h * 2 - pad - f3.size * 2), _wrap(d, task["title"], f3, W - 2 * pad)[0], font=f3, fill=(230, 230, 240))
    d.text((pad, h * 2 - pad - f3.size), f"{m['duration_s']:g}s · {m['aspect_ratio']} · simulated by {m['agent']}", font=f3, fill=(220, 220, 230))
    png = out.with_suffix(".png")
    img.save(png)
    n = max(1, int(round(dur * 25)))
    args = ["-loop", "1", "-framerate", 25, "-i", png]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency={220 + seed % 200}:sample_rate=44100:duration={dur:.2f}"]
    args += ["-vf", f"zoompan=z='1+0.0012*on':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps=25,format=yuv420p",
             "-frames:v", n, "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p"]
    if audio:
        args += ["-c:a", "aac", "-b:a", "64k", "-shortest"]
    args += ["-movflags", "+faststart", out]
    media.run(args)
    png.unlink(missing_ok=True)


def _wrap(d, text, fnt, maxw):
    lines, cur = [], ""
    for ch in text:
        if d.textlength(cur + ch, font=fnt) > maxw and cur:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    return lines + ([cur] if cur else []) or [""]
