"""Real Video Agent adapter: drives the local 「万镜 Agent 本地版」 over HTTP (spec §5.7), and imports
finished 万镜 projects (e.g. 《最后的灯》) as real executions."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import requests

from ..core import config
from ..core.ids import sha
from .base import AgentAdapter, ExecutionResult

# The key older records and the "REAL" choice use. A live run is registered under the version the agent reports.
KEY = "wanjing-video-agent@0.2"
PREFIX = "wanjing-video-agent@"
UNKNOWN = "unknown"
# Estimates only (USD); shown as "est." everywhere. Adjust in .env if your contract differs.
PRICE = {"image": 0.03, "video_per_s_1080p": 0.14, "video_per_s_720p": 0.07, "tts_line": 0.002, "llm_turn": 0.01}


def version_tag(info: dict | None) -> str:
    """Short name of one agent build: any change in code, models or behaviour settings gives a new one."""
    if not info or not info.get("app_version"):
        return UNKNOWN
    return f"{str(info['app_version'])[:7]}+{sha(json.dumps(info, sort_keys=True, ensure_ascii=False))[:8]}"


def health() -> dict:
    try:
        r = requests.get(f"{config.VIDEO_AGENT_URL}/api/meta", timeout=3)
        meta = r.json()
        s = meta.get("settings", {})
        info = meta.get("version") if isinstance(meta.get("version"), dict) else None
        return {"ok": r.status_code == 200, "url": config.VIDEO_AGENT_URL, "media_mode": s.get("_media_effective"),
                "llm_ready": s.get("_llm_ready"), "version": info, "version_tag": version_tag(info)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "url": config.VIDEO_AGENT_URL, "error": f"not reachable: {type(e).__name__}"}


def _versions(item: dict, current: str, history: str) -> int:
    """How many distinct renders a shot / anchor has had (history may or may not include the current one)."""
    return len({x for x in [*(item.get(history) or []), item.get(current)] if x})


def retries(project: dict) -> int:
    shots = project.get("shots", [])
    return sum(max(0, _versions(s, "keyframe", "history") - 1) + max(0, _versions(s, "video", "history_video") - 1)
               for s in shots)


def _cost(project: dict, mock_media: bool = False) -> float:
    turns = sum(1 for m in project.get("chat", []) if m.get("role") == "assistant")
    if mock_media:                         # the agent made placeholder media itself: only the language model was called
        return round(turns * PRICE["llm_turn"], 2)
    shots = project.get("shots", [])
    imgs = sum(_versions(a, "image", "history") for a in project.get("anchors", [])) \
        + sum(_versions(s, "keyframe", "history") for s in shots)
    vid_s = sum(s.get("duration", 5) * _versions(s, "video", "history_video") for s in shots if s.get("video_real"))
    res = (project.get("output") or {}).get("resolution", "")
    per_s = PRICE["video_per_s_1080p"] if "1080" in res else PRICE["video_per_s_720p"]
    tts = sum(1 for s in shots if s.get("audio")) + sum(1 for s in shots if s.get("narr_audio"))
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
        arts.append({"kind": kind, "label": label, "path": str(path), "meta": {"rel": rel, **(meta or {})}})

    add("video", "Final film", out.get("video", ""), {"duration": out.get("duration"), "resolution": out.get("resolution")})
    add("subtitle", "Subtitles", out.get("srt", ""))
    for s in project.get("shots", []):
        add("image", f"{s['id']} keyframe", s.get("keyframe", ""), {"shot": s["id"], "qa": (s.get("qa") or {}).get("score")})
    for s in project.get("shots", [])[:12]:
        add("video", f"{s['id']} clip", s.get("video", ""), {"shot": s["id"], "real": s.get("video_real")})
    for a in project.get("anchors", []):
        add("image", f"Anchor · {a['name']}", a.get("image", ""), {"type": a.get("type")})
    return arts


def cancel_project(project_id: str) -> bool:
    try:
        return requests.post(f"{config.VIDEO_AGENT_URL}/api/projects/{project_id}/cancel", timeout=10).status_code == 200
    except requests.RequestException:
        return False


POLL_ERRORS = 5          # consecutive failed polls before giving up (and asking the agent to stop)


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
        if self.expected_version and h["version_tag"] != self.expected_version:
            msg = f"video agent version changed: expected {self.expected_version}, it now reports {h['version_tag']}"
            res.status, res.error = "failed", {"type": "version_changed", "message": msg}
            emit("connect", "error", msg, {})
            return res
        res.config = {"agent_version": h["version"] or {}, "media_mode": h["media_mode"]}
        if h["media_mode"] == "mock":
            res.origin = "mock"                    # a live call, but the agent itself only produced mock media
        if self.cancelled():
            return self._cancelled_by_user(res)
        B = config.VIDEO_AGENT_URL
        cons = task.get("constraints", {})
        body = {"brief": task["prompt"], "skill": "movie", "aspect": cons.get("aspect_ratio") or "16:9",
                "target_duration": int(cons.get("duration_s") or 10)}
        t0 = time.time()
        pid = requests.post(f"{B}/api/projects", json=body, timeout=30).json()["id"]
        self.on_project(pid)                       # recorded at once, so a restart can still stop it
        emit("create_project", "step", f"video agent project {pid}", {"project_id": pid})
        text = task["prompt"] + "\n（评测任务：请严格遵守时长和画幅要求，直接一键成片，不需要等待我确认。）"
        timeout = float(cfg.get("timeout_s", 2400))
        seen, last = [0], [{}]

        def stop(status: str, error: dict) -> None:
            cancel_project(pid)
            res.status, res.error = status, error
            emit("cancel", "error", error["message"], {})
            # the agent only checks for a cancel between steps: wait until it has really stopped
            end, stopped = time.time() + config.REAL_STOP_WAIT_S, False
            while not stopped:
                try:
                    stopped = not fetch().get("running")
                except (requests.RequestException, ValueError):
                    pass
                if stopped or time.time() >= end:
                    break
                time.sleep(config.REAL_POLL_S)
            res.config["agent_stopped"] = stopped
            if not stopped:
                emit("cancel", "error", f"the video agent had not stopped after {config.REAL_STOP_WAIT_S:g} s: "
                                        "check it, it may still be generating", {})

        def fetch() -> dict:
            r = requests.get(f"{B}/api/projects/{pid}", timeout=60)
            r.raise_for_status()
            return r.json()

        def wait() -> dict:
            errors = 0
            while True:
                if self.cancelled():
                    stop("cancelled", {"type": "cancelled", "message": "cancelled by a user"})
                    break
                time.sleep(config.REAL_POLL_S)
                try:
                    pj = fetch()
                    errors = 0
                except (requests.RequestException, ValueError):
                    errors += 1
                    if errors >= POLL_ERRORS:
                        cancel_project(pid)
                        raise
                    continue
                last[0] = pj
                tools = [c for c in pj.get("chat", []) if c.get("role") == "tool" and c.get("status") != "running"]
                for c in tools[seen[0]:]:
                    # "live": shown while running; the stored trajectory comes from the transcript, once
                    emit(c.get("label", "tool"), "step" if c.get("status") == "done" else "error",
                         f"{c.get('label')} · {c.get('status')}", {"live": True})
                seen[0] = len(tools)
                spent = _cost(pj, h["media_mode"] == "mock")
                if spent > config.REAL_COST_CAP_USD and pj.get("running"):
                    stop("cancelled", {"type": "cost_cap", "message":
                                       f"estimated cost {spent:.2f} USD is above the cap of {config.REAL_COST_CAP_USD:g} USD"})
                    break
                if not pj.get("running"):
                    return pj
                if time.time() - t0 > timeout:
                    stop("timeout", {"type": "timeout", "message": f"exceeded {timeout:.0f}s"})
                    break
            try:                                   # after a stop: whatever exists now
                last[0] = fetch()
            except (requests.RequestException, ValueError):
                pass
            return last[0]

        requests.post(f"{B}/api/projects/{pid}/chat", json={"text": text}, timeout=30).raise_for_status()
        p = wait()
        if res.status == "running" and not (p.get("output") or {}).get("video") and p.get("shots"):
            spent = _cost(p, h["media_mode"] == "mock")
            if self.cancelled():
                stop("cancelled", {"type": "cancelled", "message": "cancelled by a user"})
            elif spent > config.REAL_COST_CAP_USD:           # planning alone passed the cap: do not start production
                stop("cancelled", {"type": "cost_cap", "message":
                                   f"estimated cost {spent:.2f} USD is above the cap of {config.REAL_COST_CAP_USD:g} USD"})
            else:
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
        self._collect(res, pid, p, Path(workdir), emit)
        res.output = {"project_id": pid, "agent_output": out, "title": p.get("title")}
        res.config["project_settings"] = p.get("settings") or {}
        res.est_cost_usd = _cost(p, h["media_mode"] == "mock")
        res.retry_count = retries(p)
        return res

    @staticmethod
    def _cancelled_by_user(res: ExecutionResult) -> ExecutionResult:
        res.status, res.error = "cancelled", {"type": "cancelled", "message": "cancelled by a user"}
        return res

    @staticmethod
    def _collect(res: ExecutionResult, pid: str, p: dict, workdir: Path, emit) -> None:
        """Download the film, subtitles and shot keyframes through the agent's own file API."""
        out = p.get("output") or {}
        wanted = [("video", "Final film", out.get("video"), {}), ("subtitle", "Subtitles", out.get("srt"), {})]
        wanted += [("image", f"{s['id']} keyframe", s.get("keyframe"), {"shot": s["id"]}) for s in p.get("shots", [])]
        workdir.mkdir(parents=True, exist_ok=True)
        for kind, label, rel, meta in wanted:
            if not rel:
                continue
            dst = workdir / f"{pid}_{meta['shot'] + '_' if meta else ''}{Path(rel).name}"
            try:
                with requests.get(f"{config.VIDEO_AGENT_URL}/files/{pid}/{rel}", stream=True, timeout=300) as r:
                    r.raise_for_status()
                    with open(dst, "wb") as fh:
                        for ch in r.iter_content(1 << 20):
                            fh.write(ch)
            except requests.RequestException as e:
                if label == "Final film" and res.status == "succeeded":
                    res.status, res.error = "failed", {"type": "no_output", "message": f"could not download the film: {e}"[:300]}
                emit("download", "error", f"could not download {label}: {type(e).__name__}", {})
                continue
            res.artifacts.append({"kind": kind, "label": label, "path": str(dst), "meta": {"project_id": pid, "rel": rel, **meta}})


def load_project(path: str) -> tuple[Path, dict]:
    d = Path(path)
    f = d / "project.json" if d.is_dir() else d
    return f.parent, json.loads(f.read_text(encoding="utf-8"))
