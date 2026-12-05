"""Real Video Agent adapter: drives the local 「万镜 Agent 本地版」 over HTTP (spec §5.7), and imports
finished 万镜 projects (e.g. 《最后的灯》) as real executions."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import requests

from ..core import config
from .base import AgentAdapter, ExecutionResult

KEY = "wanjing-video-agent@0.2"
# Estimates only (USD); shown as "est." everywhere. Adjust in .env if your contract differs.
PRICE = {"image": 0.03, "video_per_s_1080p": 0.14, "video_per_s_720p": 0.07, "tts_line": 0.002, "llm_turn": 0.01}


def health() -> dict:
    try:
        r = requests.get(f"{config.VIDEO_AGENT_URL}/api/meta", timeout=3)
        s = r.json().get("settings", {})
        return {"ok": r.status_code == 200, "url": config.VIDEO_AGENT_URL, "media_mode": s.get("_media_effective"),
                "llm_ready": s.get("_llm_ready")}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "url": config.VIDEO_AGENT_URL, "error": f"not reachable: {type(e).__name__}"}


def _cost(project: dict) -> float:
    shots = project.get("shots", [])
    imgs = sum(len(a.get("history", [])) for a in project.get("anchors", [])) + sum(len(s.get("history", [])) for s in shots)
    vid_s = sum(s.get("duration", 5) * len(s.get("history_video", [])) for s in shots if s.get("video_real"))
    res = (project.get("output") or {}).get("resolution", "")
    per_s = PRICE["video_per_s_1080p"] if "1080" in res else PRICE["video_per_s_720p"]
    tts = sum(1 for s in shots if s.get("audio")) + sum(1 for s in shots if s.get("narr_audio"))
    turns = sum(1 for m in project.get("chat", []) if m.get("role") == "assistant")
    return round(imgs * PRICE["image"] + vid_s * per_s + tts * PRICE["tts_line"] + turns * PRICE["llm_turn"], 2)


def trajectory(project: dict) -> tuple[list[dict], list[dict]]:
    """Map the 万镜 chat transcript to (events, tool_calls)."""
    events, calls = [], []
    t0 = min((c.get("ts", 0) for c in project.get("chat", []) if c.get("ts")), default=0)
    for c in project.get("chat", []):
        rel = round((c.get("ts", t0) or t0) - t0, 1)
        if c.get("role") == "user":
            events.append({"stage": "user", "kind": "log", "message": c.get("text", "")[:2000], "data": {"t": rel}})
        elif c.get("role") == "assistant":
            events.append({"stage": "agent", "kind": "error" if c.get("error") else "log", "message": c.get("text", "")[:2000], "data": {"t": rel}})
        elif c.get("role") == "tool":
            res = c.get("result") or {}
            st = {"done": "ok", "failed": "error", "cancelled": "cancelled"}.get(c.get("status"), c.get("status", ""))
            calls.append({"name": c.get("name") or c.get("label"), "args": {**(c.get("args") or {}), "label": c.get("label")},
                          "result": res if isinstance(res, dict) else {"value": res}, "status": st, "latency_s": c.get("elapsed") or 0})
            events.append({"stage": c.get("label", "tool"), "kind": "error" if st == "error" else "step",
                           "message": f"{c.get('label')} · {c.get('status')}", "data": {"t": rel, "elapsed": c.get("elapsed")}})
    return events, calls


def project_artifacts(project_dir: Path, project: dict, dest: Path, copy: bool) -> list[dict]:
    arts = []
    out = project.get("output") or {}

    def add(kind, label, rel, meta=None):
        src = project_dir / rel
        if not rel or not src.exists():
            return
        path = src
        if copy:
            dest.mkdir(parents=True, exist_ok=True)
            path = dest / src.name
            if not path.exists():
                shutil.copy2(src, path)
        arts.append({"kind": kind, "label": label, "path": str(path), "meta": meta or {}})

    add("video", "Final film", out.get("video", ""), {"duration": out.get("duration"), "resolution": out.get("resolution")})
    add("subtitle", "Subtitles", out.get("srt", ""))
    for s in project.get("shots", []):
        add("image", f"{s['id']} keyframe", s.get("keyframe", ""), {"shot": s["id"], "qa": (s.get("qa") or {}).get("score")})
    for s in project.get("shots", [])[:12]:
        add("video", f"{s['id']} clip", s.get("video", ""), {"shot": s["id"], "real": s.get("video_real")})
    for a in project.get("anchors", []):
        add("image", f"Anchor · {a['name']}", a.get("image", ""), {"type": a.get("type")})
    return arts


class WanjingAgent(AgentAdapter):
    key = KEY
    mode = "real"

    def health(self) -> dict:
        return health()

    def run(self, task: dict, cfg: dict, workdir: Path, emit) -> ExecutionResult:
        res = ExecutionResult(status="running")
        h = health()
        if not h["ok"]:
            res.status, res.error = "failed", {"type": "unavailable", "message": h.get("error", "video agent not reachable")}
            emit("connect", "error", res.error["message"], {})
            return res
        B = config.VIDEO_AGENT_URL
        cons = task.get("constraints", {})
        body = {"brief": task["prompt"], "skill": "movie", "aspect": cons.get("aspect_ratio") or "16:9",
                "target_duration": int(cons.get("duration_s") or 10)}
        t0 = time.time()
        pid = requests.post(f"{B}/api/projects", json=body, timeout=30).json()["id"]
        emit("create_project", "step", f"video agent project {pid}", {"project_id": pid})
        text = task["prompt"] + "\n（评测任务：请严格遵守时长和画幅要求，直接一键成片，不需要等待我确认。）"
        timeout = float(cfg.get("timeout_s", 2400))
        seen = [0]

        def wait() -> dict:
            while True:
                time.sleep(5)
                pj = requests.get(f"{B}/api/projects/{pid}", timeout=60).json()
                tools = [c for c in pj.get("chat", []) if c.get("role") == "tool" and c.get("status") != "running"]
                for c in tools[seen[0]:]:
                    emit(c.get("label", "tool"), "step" if c.get("status") == "done" else "error", f"{c.get('label')} · {c.get('status')}", {})
                seen[0] = len(tools)
                if not pj.get("running"):
                    return pj
                if time.time() - t0 > timeout:
                    requests.post(f"{B}/api/projects/{pid}/cancel", timeout=10)
                    res.status, res.error = "timeout", {"type": "timeout", "message": f"exceeded {timeout:.0f}s"}
                    return pj

        requests.post(f"{B}/api/projects/{pid}/chat", json={"text": text}, timeout=30).raise_for_status()
        p = wait()
        if res.status == "running" and not (p.get("output") or {}).get("video") and p.get("shots"):
            # the agent stopped after planning (it normally asks for confirmation): run the production step it proposed
            emit("run_production", "step", "agent stopped after planning; starting 制片 · 一键成片", {})
            requests.post(f"{B}/api/projects/{pid}/action", json={"action": "run_production"}, timeout=30).raise_for_status()
            p = wait()
        res.latency_s = round(time.time() - t0, 1)
        res.events, res.tool_calls = trajectory(p)
        out = p.get("output") or {}
        if res.status == "running":
            res.status = "succeeded" if out.get("video") else "failed"
            if res.status == "failed":
                errs = [c.get("result", {}).get("error") for c in p.get("chat", []) if c.get("role") == "tool" and c.get("status") == "failed"]
                res.error = {"type": "no_output", "message": (errs[-1] if errs else "agent finished without a film")}
        # download the deliverables through the agent's own file API
        workdir = Path(workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        for kind, label, rel in (("video", "Final film", out.get("video")), ("subtitle", "Subtitles", out.get("srt"))):
            if rel:
                dst = workdir / f"{pid}_{Path(rel).name}"
                with requests.get(f"{B}/files/{pid}/{rel}", stream=True, timeout=300) as r:
                    r.raise_for_status()
                    with open(dst, "wb") as fh:
                        for ch in r.iter_content(1 << 20):
                            fh.write(ch)
                res.artifacts.append({"kind": kind, "label": label, "path": str(dst), "meta": {"project_id": pid}})
        res.output = {"project_id": pid, "agent_output": out, "title": p.get("title")}
        res.est_cost_usd = _cost(p)
        return res


def load_project(path: str) -> tuple[Path, dict]:
    d = Path(path)
    f = d / "project.json" if d.is_dir() else d
    return f.parent, json.loads(f.read_text(encoding="utf-8"))
