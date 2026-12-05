"""Live Evaluation Playground (spec §4.4): requirement → … → final report, stage by stage."""
from __future__ import annotations

import threading
import time
import traceback

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core import config
from ..core.db import session
from ..core.ids import new_id, sha
from ..models import (AgentVersion, Annotation, Dataset, DatasetSample, DatasetVersion, Execution, PipelineRun,
                      ReviewItem, Subtask, Task, TaxonomyNode)
from . import annotation, dataset as dssvc, execution, requirement as reqsvc, rubric as rubsvc, taxonomy, visibility

# live per-agent progress of running playground runs (kept in memory, merged into GET responses)
LIVE: dict[str, dict] = {}

STAGES = ["Requirement Parsing", "Taxonomy Classification", "Task Decomposition", "Rubric Generation",
          "Agent Execution", "Artifact Generation", "AI Evaluation", "Final Report"]


def start(s: Session, text: str, agent_keys: list[str], use_llm: bool = True) -> PipelineRun:
    run = PipelineRun(id=new_id("run"), text=text, agent_versions=agent_keys, status="running",
                      stages=[{"name": n, "status": "pending", "output": {}} for n in STAGES])
    s.add(run)
    s.commit()     # the worker opens its own session, so the run must be visible before it starts
    threading.Thread(target=_work, args=(run.id, use_llm), daemon=True).start()
    return run


def _stage(run_id: str, i: int, status: str, output: dict | None = None):
    with session() as s:
        r = s.get(PipelineRun, run_id)
        st = [dict(x) for x in r.stages]
        st[i]["status"] = status
        if status == "running":
            st[i].setdefault("started", time.time())
        else:
            st[i]["ended"] = time.time()
        if output is not None:
            st[i]["output"] = output
        r.stages = st


def _pause(sec: float):
    if not config.FAST:
        time.sleep(sec)


def _work(run_id: str, use_llm: bool):
    try:
        with session() as s:
            run = s.get(PipelineRun, run_id)
            text, keys = run.text, list(run.agent_versions)
        # 1 parse
        _stage(run_id, 0, "running")
        with session() as s:
            req = reqsvc.create_requirement(s, text, source="real", use_llm=use_llm, provenance={"entered_in": "playground", "run_id": run_id})
            out = {"requirement_id": req.id, "intent": req.intent, "scenario": req.scenario, "parsed": req.parsed,
                   "missing_info": req.missing_info, "ambiguities": req.ambiguities, "parser": req.parser_version}
            s.get(PipelineRun, run_id).requirement_id = req.id
        _pause(0.8)
        _stage(run_id, 0, "done", out)
        # 2 classify + 3 decompose + 4 rubric (make_task does all three; we surface them stage by stage)
        _stage(run_id, 1, "running")
        with session() as s:
            req = s.get(reqsvc.Requirement, out["requirement_id"])
            node, scores = taxonomy.classify(s, req.text, req.parsed)
            parent = s.get(TaxonomyNode, node.parent_id)
            fp = reqsvc.fingerprint(req.text)
            task = s.scalar(select(Task).where(Task.fingerprint == fp, Task.status == "published")
                            .order_by(Task.created_at.desc()).limit(1))
            hidden_ids = visibility.hidden_task_ids(s)
            if task and task.id in hidden_ids:
                task = None   # never expose a hidden-test task in the playground (spec §5.9.3)
            if not task:
                task = reqsvc.make_task(s, req, req.text, req.parsed, "real", "manual", sha(req.id)[:16])
            s.get(PipelineRun, run_id).task_id = task.id
            cls = {"parent": parent.name if parent else "", "subcategory": node.name, "scores": scores,
                   "capabilities": node.capabilities, "difficulty": task.difficulty, "taxonomy_version": node.taxonomy_version,
                   "task_id": task.id, "reused_existing_task": task.requirement_id != req.id}
            subs = [x.to_dict() for x in s.scalars(select(Subtask).where(Subtask.task_id == task.id).order_by(Subtask.order))]
            rb = rubsvc.latest_approved(s, task.id)
            s.get(PipelineRun, run_id).rubric_id = rb.id
            rbd = rubsvc.as_dict(s, rb)
            task_id = task.id
        _pause(0.7)
        _stage(run_id, 1, "done", cls)
        _stage(run_id, 2, "running")
        _pause(0.6)
        _stage(run_id, 2, "done", {"subtasks": subs})
        _stage(run_id, 3, "running")
        _pause(0.6)
        _stage(run_id, 3, "done", {"rubric": rbd})
        # 5 execute
        _stage(run_id, 4, "running", {"agents": {k: {"status": "pending", "events": []} for k in keys}})
        ex_ids = []
        live = {k: {"status": "pending", "events": []} for k in keys}
        for k in keys:
            live[k]["status"] = "running"
            _stage(run_id, 4, "running", {"agents": live})

            def on_event(stage, kind, msg, _k=k):
                live[_k]["events"] = (live[_k]["events"] + [f"{stage}: {msg}"])[-12:]
                LIVE[run_id] = {"agents": {a: dict(v) for a, v in live.items()}}

            with session() as s:
                av = s.scalar(select(AgentVersion).where(AgentVersion.key == k))
                task = s.get(Task, task_id)
                if av.kind == "mock":
                    _pause(0.9)
                def on_created(eid, _k=k):
                    live[_k]["execution_id"] = eid          # so the run can be cancelled while it is going
                    LIVE[run_id] = {"agents": {a: dict(v) for a, v in live.items()}}
                    _stage(run_id, 4, "running", {"agents": live})

                exe = execution.execute(s, task, av, context="playground", on_event=on_event, on_created=on_created)
                ex_ids.append(exe.id)
                live[k] = {"status": exe.status, "execution_id": exe.id, "latency_s": exe.latency_s, "mode": exe.mode,
                           "events": live[k]["events"]}
                s.get(PipelineRun, run_id).execution_ids = list(ex_ids)
            _stage(run_id, 4, "running", {"agents": live})
        LIVE.pop(run_id, None)
        _stage(run_id, 4, "done", {"agents": live})
        # 6 artifacts
        _stage(run_id, 5, "running")
        arts = {}
        with session() as s:
            for eid in ex_ids:
                d = execution.detail(s, s.get(Execution, eid))
                arts[d["agent"]["key"]] = [{k: a[k] for k in ("id", "kind", "label", "duration_s", "width", "height", "has_audio", "origin", "bytes")}
                                           for a in d["artifacts"]]
        _pause(0.5)
        _stage(run_id, 5, "done", {"artifacts": arts})
        # 7 evaluate
        _stage(run_id, 6, "running")
        evals = {}
        with session() as s:
            for eid in ex_ids:
                exe = s.get(Execution, eid)
                if not annotation.should_evaluate(exe):
                    continue
                ann = annotation.evaluate(s, exe)
                av = s.get(AgentVersion, exe.agent_version_id)
                evals[av.key] = ann.to_dict()
        _pause(0.8)
        _stage(run_id, 6, "done", {"evaluations": evals})
        # 8 report
        _stage(run_id, 7, "running")
        with session() as s:
            rep = report(s, run_id)
            s.get(PipelineRun, run_id).report = rep
            s.get(PipelineRun, run_id).status = "done"
        _stage(run_id, 7, "done", {"summary": rep["summary"]})
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        with session() as s:
            r = s.get(PipelineRun, run_id)
            r.status, r.error = "failed", str(e)[:800]
            st = [dict(x) for x in r.stages]
            for x in st:
                if x["status"] == "running":
                    x["status"] = "failed"
            r.stages = st


def report(s: Session, run_id: str) -> dict:
    run = s.get(PipelineRun, run_id)
    agents = []
    for eid in run.execution_ids:
        exe = s.get(Execution, eid)
        av = s.get(AgentVersion, exe.agent_version_id)
        ann = s.scalar(select(Annotation).where(Annotation.execution_id == eid).order_by(Annotation.created_at.desc()).limit(1))
        rv = s.scalar(select(ReviewItem).where(ReviewItem.execution_id == eid, ReviewItem.status == "open"))
        agents.append({"key": av.key, "label": av.label, "mode": exe.mode, "origin": exe.origin, "execution_id": eid,
                       "status": exe.status, "success": ann.success if ann else False, "verdict": ann.verdict if ann else "",
                       "score": ann.weighted_score if ann else 0, "hard_pass": ann.hard_pass if ann else False,
                       "failure_category": ann.failure_category if ann else "", "failure_reason": ann.failure_reason if ann else "",
                       "criteria": ann.results if ann else [], "latency_s": exe.latency_s, "cost_usd": exe.est_cost_usd,
                       "review_reasons": rv.reasons if rv else []})
    best = max(agents, key=lambda a: (a["success"], a["score"])) if agents else None
    lines = []
    for a in agents:
        lines.append(f"{a['label']}: {'成功' if a['success'] else '失败'} · 质量 {a['score']:.2f}" +
                     (f" · {a['failure_category']}" if a["failure_category"] else "") + (" · 待复核" if a["review_reasons"] else ""))
    return {"agents": agents, "best": best["key"] if best else None, "summary": lines, "task_id": run.task_id,
            "rubric_id": run.rubric_id, "requirement_id": run.requirement_id}


def add_to_dataset(s: Session, run_id: str, dataset_name: str = "Playground additions") -> dict:
    run = s.get(PipelineRun, run_id)
    ds = s.scalar(select(Dataset).where(Dataset.name == dataset_name)) or dssvc.create_dataset(
        s, dataset_name, "Tasks confirmed from the Live Evaluation Playground")
    latest = s.scalar(select(DatasetVersion).where(DatasetVersion.dataset_id == ds.id).order_by(DatasetVersion.version.desc()).limit(1))
    ids = [x.task_id for x in s.scalars(select(DatasetSample).where(DatasetSample.version_id == latest.id))] if latest else []
    if run.task_id in ids:
        return {"dataset_version_id": latest.id, "already_present": True}
    v = dssvc.create_version(s, ds, ids + [run.task_id], f"add task {run.task_id} from playground run {run_id}")
    best = (run.report or {}).get("agents") or []
    ref = max(best, key=lambda a: (a["success"], a["score"]))["execution_id"] if best else None
    smp = s.scalar(select(DatasetSample).where(DatasetSample.version_id == v.id, DatasetSample.task_id == run.task_id))
    smp.reference_execution_id = ref
    s.flush()
    dssvc.refresh_sample_types(s, v)
    if smp.split == "hidden" and ref:
        dssvc.prepare_hidden_review(s, v)          # queues the reference for a human, without duplicates
    return {"dataset_version_id": v.id, "version": v.version, "split": smp.split, "dataset_id": ds.id}
