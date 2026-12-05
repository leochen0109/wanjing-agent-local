"""Module 4: run an agent on a task and record the full trajectory (append-only)."""
from __future__ import annotations

import json
import time
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..adapters import wanjing
from ..adapters.mock_agent import PROFILES, MockVideoAgent
from ..core import config, media
from ..core.ids import new_id, sha
from ..models import (Agent, AgentVersion, Artifact, Execution, ExecutionEvent, Requirement, Rubric, Task,
                      ToolCall)


# in-flight trajectories (execution_id -> events), so viewers can follow a run before it is written
LIVE: dict[str, list[dict]] = {}


def seed_agents(s: Session) -> None:
    if s.scalar(select(Agent).limit(1)):
        return
    s.add(Agent(id="agt_mock", name="Mock Video Agent", kind="mock",
                description="Deterministic simulated agent for evaluation demos. All outputs are labelled MOCK."))
    s.add(Agent(id="agt_wanjing", name="万镜 Agent 本地版", kind="real",
                description="Real multi-agent video pipeline (Qwen + Wan 2.7 + Qwen3-TTS) running locally."))
    for i, (key, prof) in enumerate(PROFILES.items()):
        s.add(AgentVersion(id=f"av_{prof['label'].lower()}", agent_id="agt_mock", key=key, label=prof["label"],
                           version=key.split("@")[1], kind="mock", profile=prof, description=prof["summary"],
                           released_at=time.time() - (3 - i) * 86400 * 14))
    s.add(AgentVersion(id="av_real", agent_id="agt_wanjing", key=wanjing.KEY, label="REAL", version="0.2", kind="real",
                       profile={"url": config.VIDEO_AGENT_URL, "price_estimates_usd": wanjing.PRICE},
                       description="Calls the local 万镜 Agent over HTTP. Needs the agent running and a DashScope key."))
    s.flush()


def adapter_for(av: AgentVersion):
    return wanjing.WanjingAgent() if av.kind == "real" else MockVideoAgent(av.key)


def task_payload(s: Session, task: Task) -> dict:
    parsed = (task.input_requirements or {}).get("parsed", {})
    return {"id": task.id, "title": task.title, "prompt": task.prompt, "fingerprint": task.fingerprint,
            "constraints": task.constraints, "deliverables": task.expected_deliverables, "difficulty": task.difficulty,
            "parsed": parsed, "category": task.subcategory}


def config_hash(cfg: dict) -> str:
    return sha(json.dumps({k: v for k, v in sorted(cfg.items()) if k not in ("timeout_s",)}, sort_keys=True))[:16]


def register_artifact(s: Session, exe: Execution, a: dict) -> Artifact:
    path = a["path"]
    info = media.probe(path) if a["kind"] == "video" else {}
    try:
        size = Path(path).stat().st_size
    except OSError:
        size = 0
    art = Artifact(id=new_id("art"), execution_id=exe.id, kind=a["kind"], label=a.get("label", ""), path=str(path),
                   bytes=size, sha256=media.sha256_file(path) if size and size < 300_000_000 else "",
                   duration_s=info.get("duration_s"), width=info.get("width"), height=info.get("height"),
                   has_audio=bool(info.get("has_audio")), origin=exe.origin, meta=a.get("meta", {}))
    s.add(art)
    return art


def execute(s: Session, task: Task, av: AgentVersion, context: str = "playground", cfg: dict | None = None,
            reuse_cache: bool = False, on_event=None) -> Execution:
    cfg = dict(cfg or {})
    ch = config_hash(cfg)
    cfg["config_hash"] = ch
    cache_key = sha(f"{av.key}|{task.fingerprint}|{ch}")[:32]
    if reuse_cache:
        hit = s.scalar(select(Execution).where(Execution.cache_key == cache_key, Execution.status.in_(["succeeded", "failed", "timeout"]))
                       .order_by(Execution.created_at).limit(1))
        if hit:
            return hit
    payload = task_payload(s, task)
    exe = Execution(id=new_id("exe"), task_id=task.id, agent_version_id=av.id, mode=av.kind,
                    origin="real" if av.kind == "real" else "mock", status="running", input=payload,
                    config=cfg, config_hash=ch, cache_key=cache_key, started_at=time.time(), context=context)
    s.add(exe)
    # commit now: the run may take minutes (real agent) and must not hold the SQLite write lock meanwhile
    s.commit()
    seq = [0]
    buf: list[dict] = []
    LIVE[exe.id] = buf

    def emit(stage, kind, message, data):
        seq[0] += 1
        buf.append({"seq": seq[0], "stage": stage, "kind": kind, "message": message, "data": data or {}, "created_at": time.time()})
        if on_event:
            on_event(stage, kind, message)

    emit("start", "step", f"{av.label} ({av.key}) started", {"mode": av.kind})
    try:
        res = adapter_for(av).run(payload, cfg, config.ARTIFACT_DIR / av.label.lower(), emit)
    except Exception as e:  # noqa: BLE001
        from ..adapters.base import ExecutionResult
        res = ExecutionResult(status="failed", error={"type": "adapter_exception", "message": str(e)[:500]})
        emit("adapter", "error", str(e)[:500], {})
    if av.kind == "real" and res.events:
        for ev in res.events:              # full transcript from the real agent
            emit(ev["stage"], ev["kind"], ev["message"], ev.get("data", {}))
    for i, tc in enumerate(res.tool_calls, 1):
        s.add(ToolCall(id=new_id("tc"), execution_id=exe.id, seq=i, name=str(tc["name"])[:60], args=tc.get("args", {}),
                       result=tc.get("result", {}), status=tc.get("status", ""), latency_s=float(tc.get("latency_s") or 0)))
    for a in res.artifacts:
        register_artifact(s, exe, a)
    exe.status, exe.error, exe.output = res.status, res.error, res.output
    exe.latency_s, exe.est_cost_usd, exe.retry_count = res.latency_s, res.est_cost_usd, res.retry_count
    exe.ended_at = time.time()
    emit("end", "step" if res.status == "succeeded" else "error", f"status={res.status}", {"latency_s": res.latency_s})
    for e in buf:
        s.add(ExecutionEvent(id=new_id("evt"), execution_id=exe.id, seq=e["seq"], stage=str(e["stage"])[:40], kind=e["kind"],
                             message=e["message"], data=e["data"]))
    s.flush()
    LIVE.pop(exe.id, None)
    return exe


def import_wanjing(s: Session, path: str, copy_media: bool = False) -> Execution:
    """Register a finished 万镜 project as a REAL requirement + task + execution (+ artifacts)."""
    from . import annotation, requirement as reqsvc
    pdir, p = wanjing.load_project(path)
    brief = p.get("brief") or (p.get("chat") or [{}])[0].get("text", "")
    existing = next((e for e in s.scalars(select(Execution).where(Execution.mode == "real"))
                     if (e.output or {}).get("project_id") == p["id"]), None)
    if existing:
        return existing
    req = reqsvc.create_requirement(s, brief, source="real", use_llm=False,
                                    provenance={"imported_from": str(pdir), "project_id": p["id"], "title": p.get("title")})
    parsed = dict(req.parsed)
    # 万镜 project settings are the user's confirmed constraints for this request
    st = p.get("settings", {})
    parsed.setdefault("aspect_ratio", st.get("aspect"))
    if not parsed.get("duration_s"):
        parsed["duration_s"] = float(st.get("target_duration") or 0) or None
    req.parsed = parsed
    task = reqsvc.make_task(s, req, brief, parsed, "real", "manual", sha(req.id)[:16], title=f"《{p.get('title')}》 · real request")
    av = s.get(AgentVersion, "av_real")
    ev, calls = wanjing.trajectory(p)
    out = p.get("output") or {}
    started = min((c.get("ts") for c in p.get("chat", []) if c.get("ts")), default=p.get("created_at"))
    exe = Execution(id=new_id("exe"), task_id=task.id, agent_version_id=av.id, mode="real", origin="real",
                    status="succeeded" if out.get("video") else "failed", input=task_payload(s, task),
                    config={"imported": True, "settings": st}, config_hash="import", cache_key=sha(p["id"])[:32],
                    started_at=started, ended_at=out.get("made_at") or p.get("updated_at"),
                    latency_s=round((out.get("made_at") or p.get("updated_at", 0)) - (started or 0), 1),
                    est_cost_usd=wanjing._cost(p), output={"project_id": p["id"], "title": p.get("title"), "agent_output": out},
                    context="import")
    s.add(exe)
    s.flush()
    for i, e in enumerate(ev, 1):
        s.add(ExecutionEvent(id=new_id("evt"), execution_id=exe.id, seq=i, stage=e["stage"][:40], kind=e["kind"],
                             message=e["message"], data=e.get("data", {})))
    for i, tc in enumerate(calls, 1):
        s.add(ToolCall(id=new_id("tc"), execution_id=exe.id, seq=i, name=str(tc["name"])[:60], args=tc["args"],
                       result=tc["result"], status=tc["status"], latency_s=float(tc["latency_s"] or 0)))
    for a in wanjing.project_artifacts(pdir, p, config.ARTIFACT_DIR / "real" / p["id"], copy_media):
        register_artifact(s, exe, a)
    s.flush()
    annotation.evaluate(s, exe)
    return exe


def detail(s: Session, exe: Execution) -> dict:
    from . import annotation
    d = exe.to_dict()
    task = s.get(Task, exe.task_id)
    av = s.get(AgentVersion, exe.agent_version_id)
    d["task"] = task.to_dict() if task else None
    d["requirement"] = s.get(Requirement, task.requirement_id).to_dict() if task else None
    d["agent"] = av.to_dict() if av else None
    d["events"] = [e.to_dict() for e in s.scalars(select(ExecutionEvent).where(ExecutionEvent.execution_id == exe.id).order_by(ExecutionEvent.seq))]
    if not d["events"] and exe.id in LIVE:
        d["events"] = [dict(e, id=f"live{e['seq']}") for e in list(LIVE[exe.id])]
    d["tool_calls"] = [t.to_dict() for t in s.scalars(select(ToolCall).where(ToolCall.execution_id == exe.id).order_by(ToolCall.seq))]
    d["artifacts"] = [a.to_dict() for a in s.scalars(select(Artifact).where(Artifact.execution_id == exe.id))]
    d["annotations"] = [a.to_dict() for a in annotation.annotations(s, exe.id)]
    d["reviews"] = [r.to_dict() for r in annotation.reviews(s, exe.id)]
    d["final"] = annotation.final_verdict(s, exe.id)
    rb = s.scalar(select(Rubric).where(Rubric.id == d["annotations"][-1]["rubric_id"])) if d["annotations"] else None
    d["rubric"] = {"id": rb.id, "version": rb.version} if rb else None
    return d
