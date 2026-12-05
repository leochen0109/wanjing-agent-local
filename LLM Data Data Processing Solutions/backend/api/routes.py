"""REST API (spec §5.10)."""
from __future__ import annotations

import threading
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy import func, select

from ..adapters import wanjing
from ..core import config
from ..core.db import session
from ..core import versions
from ..models import (AgentVersion, Artifact, BenchmarkRun, Dataset, DatasetSample, DatasetVersion, Execution,
                      ImprovementRecord, PipelineRun, Requirement, ReviewItem, Rubric, Subtask, Task, TaxonomyNode)
from ..services import (analysis, annotation, benchmark, dataset as dssvc, execution, llm, playground,
                        requirement as reqsvc, rubric as rubsvc, taxonomy)

api = APIRouter(prefix="/api")


def _404(x, what="not found"):
    if x is None:
        raise HTTPException(404, what)
    return x


# ------------------------------------------------------------------ meta / overview
@api.get("/meta")
def meta():
    with session() as s:
        return {"versions": {k: v for k, v in vars(versions).items() if k.isupper()},
                "llm_available": llm.available(), "offline": config.OFFLINE, "video_agent": wanjing.health(),
                "agents": [a.to_dict() for a in s.scalars(select(AgentVersion).order_by(AgentVersion.id))],
                "database": config.DATABASE_URL.split(":")[0]}


@api.get("/overview")
def overview():
    with session() as s:
        return analysis.overview(s)


@api.get("/agents")
def agents():
    with session() as s:
        out = []
        for a in s.scalars(select(AgentVersion).order_by(AgentVersion.released_at)):
            d = a.to_dict()
            d["health"] = wanjing.health() if a.kind == "real" else {"ok": True}
            d["executions"] = s.scalar(select(func.count()).select_from(Execution).where(Execution.agent_version_id == a.id))
            out.append(d)
        return out


# ------------------------------------------------------------------ playground
@api.post("/playground/runs")
def pg_start(body: dict = Body(...)):
    text = (body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "requirement text is empty")
    keys = body.get("agents") or ["mock-video-agent@1.0", "mock-video-agent@2.0"]
    with session() as s:
        valid = {a.key: a for a in s.scalars(select(AgentVersion))}
        bad = [k for k in keys if k not in valid]
        if bad:
            raise HTTPException(400, f"unknown agents {bad}")
        if any(valid[k].kind == "real" for k in keys) and not wanjing.health()["ok"]:
            raise HTTPException(409, "real video agent is not reachable; start 万镜 Agent (../start.bat) or untick it")
        run = playground.start(s, text, keys, use_llm=bool(body.get("use_llm", True)))
        return {"id": run.id}


@api.get("/playground/runs")
def pg_list():
    with session() as s:
        return [r.to_dict() for r in s.scalars(select(PipelineRun).order_by(PipelineRun.created_at.desc()).limit(20))]


@api.get("/playground/runs/{rid}")
def pg_get(rid: str):
    with session() as s:
        d = _404(s.get(PipelineRun, rid)).to_dict()
    live = playground.LIVE.get(rid)
    if live and d["status"] == "running":
        d["stages"][4] = {**d["stages"][4], "output": live}
    return d


@api.post("/playground/runs/{rid}/add-to-dataset")
def pg_add(rid: str, body: dict = Body(default={})):
    with session() as s:
        run = _404(s.get(PipelineRun, rid))
        if run.status != "done":
            raise HTTPException(409, "run not finished")
        return playground.add_to_dataset(s, rid, body.get("dataset") or "Playground additions")


# ------------------------------------------------------------------ requirements & tasks
@api.get("/requirements")
def req_list():
    with session() as s:
        out = []
        for r in s.scalars(select(Requirement).order_by(Requirement.created_at.desc())):
            d = r.to_dict()
            d["task_count"] = s.scalar(select(func.count()).select_from(Task).where(Task.requirement_id == r.id))
            out.append(d)
        return out


@api.post("/requirements/parse")
def req_parse(body: dict = Body(...)):
    p = reqsvc.parse(body.get("text", ""), use_llm=bool(body.get("use_llm", True)))
    return {"parsed": {k: v for k, v in p.items() if not k.startswith("_")}, "missing_info": p["_missing"],
            "ambiguities": p["_ambiguities"], "parser": p["_parser_version"], "scenario": reqsvc.scenario(p)}


@api.post("/requirements")
def req_create(body: dict = Body(...)):
    with session() as s:
        r = reqsvc.create_requirement(s, body["text"], source=body.get("source", "real"), use_llm=bool(body.get("use_llm", True)),
                                      provenance={"entered_in": "requirements page"})
        tasks = reqsvc.generate_tasks(s, r, variants=bool(body.get("variants", True)), edge_cases=bool(body.get("edge_cases", False))) \
            if body.get("generate_tasks", True) else []
        return {"requirement": r.to_dict(), "tasks": [t.to_dict() for t in tasks]}


@api.post("/requirements/{rid}/generate-tasks")
def req_gen(rid: str, body: dict = Body(default={})):
    with session() as s:
        r = _404(s.get(Requirement, rid))
        return [t.to_dict() for t in reqsvc.generate_tasks(s, r, bool(body.get("variants", True)), bool(body.get("edge_cases", True)))]


def _hidden_task_ids(s) -> set:
    return {x.task_id for x in s.scalars(select(DatasetSample).where(DatasetSample.split == "hidden"))}


@api.get("/tasks")
def task_list(category: str | None = None, difficulty: str | None = None, source: str | None = None, origin: str | None = None,
              q: str | None = None, include_hidden: bool = False, requirement_id: str | None = None):
    with session() as s:
        hidden = _hidden_task_ids(s)
        rows = []
        for t in s.scalars(select(Task).order_by(Task.created_at.desc())):
            if category and category not in (t.subcategory, t.parent_category):
                continue
            if difficulty and t.difficulty != difficulty or source and t.source != source or origin and t.origin != origin:
                continue
            if q and q.lower() not in (t.title + t.prompt).lower():
                continue
            if requirement_id and t.requirement_id != requirement_id:
                continue
            d = {k: getattr(t, k) for k in ("id", "title", "prompt", "parent_category", "subcategory", "difficulty", "source", "origin",
                                            "generation_method", "constraints", "scenario", "created_at", "requirement_id")}
            d["hidden"] = t.id in hidden
            if d["hidden"] and not include_hidden:
                d.update(title="🔒 hidden test sample", prompt="")
            d["executions"] = s.scalar(select(func.count()).select_from(Execution).where(Execution.task_id == t.id))
            rows.append(d)
        return rows


@api.get("/tasks/{tid}")
def task_get(tid: str):
    with session() as s:
        t = _404(s.get(Task, tid))
        if t.id in _hidden_task_ids(s):
            raise HTTPException(403, "hidden test sample: only accessible through benchmarks")
        d = t.to_dict()
        d["requirement"] = s.get(Requirement, t.requirement_id).to_dict()
        d["subtasks"] = [x.to_dict() for x in s.scalars(select(Subtask).where(Subtask.task_id == tid).order_by(Subtask.order))]
        rb = rubsvc.latest(s, tid)
        d["rubric"] = rubsvc.as_dict(s, rb) if rb else None
        d["executions"] = []
        for e in s.scalars(select(Execution).where(Execution.task_id == tid).order_by(Execution.created_at.desc())):
            fin = annotation.final_verdict(s, e.id)
            d["executions"].append({"id": e.id, "agent": s.get(AgentVersion, e.agent_version_id).label, "status": e.status,
                                    "mode": e.mode, "context": e.context, "created_at": e.created_at, "final": fin})
        return d


@api.patch("/tasks/{tid}")
def task_patch(tid: str, body: dict = Body(...)):
    with session() as s:
        t = _404(s.get(Task, tid))
        for k in ("title", "difficulty", "status", "scenario"):
            if k in body:
                setattr(t, k, body[k])
        return t.to_dict()


# ------------------------------------------------------------------ taxonomy
@api.get("/taxonomy")
def tax():
    with session() as s:
        return taxonomy.coverage(s)


@api.post("/taxonomy/nodes")
def tax_add(body: dict = Body(...)):
    with session() as s:
        parent = _404(s.get(TaxonomyNode, body["parent_id"]), "parent not found")
        n = s.scalar(select(func.count()).select_from(TaxonomyNode).where(TaxonomyNode.parent_id == parent.id)) + 1
        node = TaxonomyNode(id=f"{parent.id}_{n}", parent_id=parent.id, name=body["name"], level=2,
                            capabilities=body.get("capabilities", []), keywords=body.get("keywords", []),
                            description=body.get("description", ""), taxonomy_version=parent.taxonomy_version)
        s.add(node)
        return node.to_dict()


@api.patch("/taxonomy/nodes/{nid}")
def tax_patch(nid: str, body: dict = Body(...)):
    with session() as s:
        n = _404(s.get(TaxonomyNode, nid))
        for k in ("name", "capabilities", "keywords", "description"):
            if k in body:
                setattr(n, k, body[k])
        return n.to_dict()


# ------------------------------------------------------------------ rubrics
@api.get("/rubrics/{rid}")
def rub_get(rid: str):
    with session() as s:
        return rubsvc.as_dict(s, _404(s.get(Rubric, rid)))


@api.get("/tasks/{tid}/rubric")
def rub_for_task(tid: str, version: int | None = None):
    with session() as s:
        q = select(Rubric).where(Rubric.task_id == tid)
        rb = s.scalar(q.where(Rubric.version == version)) if version else rubsvc.latest(s, tid)
        return rubsvc.as_dict(s, _404(rb))


@api.post("/tasks/{tid}/rubric")
def rub_generate(tid: str):
    with session() as s:
        return rubsvc.as_dict(s, rubsvc.generate(s, _404(s.get(Task, tid)), note="regenerated from template"))


@api.put("/rubrics/{rid}")
def rub_save(rid: str, body: dict = Body(...)):
    with session() as s:
        rb = _404(s.get(Rubric, rid))
        new = rubsvc.save_new_version(s, rb, body["criteria"], body.get("editor", "editor"), body.get("note", ""))
        return rubsvc.as_dict(s, new)


@api.post("/rubrics/{rid}/approve")
def rub_approve(rid: str, body: dict = Body(default={})):
    with session() as s:
        return rubsvc.as_dict(s, rubsvc.approve(s, _404(s.get(Rubric, rid)), body.get("approver", "reviewer")))


# ------------------------------------------------------------------ executions
@api.post("/tasks/{tid}/execute")
def exe_run(tid: str, body: dict = Body(...)):
    key = body.get("agent")
    with session() as s:
        t = _404(s.get(Task, tid))
        av = _404(s.scalar(select(AgentVersion).where(AgentVersion.key == key)), "unknown agent")
        if av.kind == "real":
            if not wanjing.health()["ok"]:
                raise HTTPException(409, "real video agent not reachable")
            tid_, avid = t.id, av.id

            def bg():
                with session() as s2:
                    e = execution.execute(s2, s2.get(Task, tid_), s2.get(AgentVersion, avid), context="manual")
                    annotation.evaluate(s2, e)
            threading.Thread(target=bg, daemon=True).start()
            return {"started": True, "async": True}
        e = execution.execute(s, t, av, context="manual")
        annotation.evaluate(s, e)
        return {"execution_id": e.id}


@api.get("/executions")
def exe_list(agent: str | None = None, status: str | None = None, mode: str | None = None, task_id: str | None = None,
             failure: str | None = None, limit: int = 200):
    with session() as s:
        hidden = _hidden_task_ids(s)
        avs = {a.id: a for a in s.scalars(select(AgentVersion))}
        rows = []
        q = select(Execution).order_by(Execution.created_at.desc())
        for e in s.scalars(q):
            av = avs[e.agent_version_id]
            if agent and av.label != agent or status and e.status != status or mode and e.mode != mode or task_id and e.task_id != task_id:
                continue
            fin = annotation.final_verdict(s, e.id)
            if failure and (not fin or (fin.get("failure_category") or "Unclassified") != failure or fin.get("success")):
                continue
            t = s.get(Task, e.task_id)
            rows.append({"id": e.id, "agent": av.label, "agent_key": av.key, "mode": e.mode, "origin": e.origin, "status": e.status,
                         "context": e.context, "task_id": e.task_id,
                         "title": "🔒 hidden test sample" if e.task_id in hidden else (t.title if t else ""),
                         "subcategory": t.subcategory if t else "", "latency_s": e.latency_s, "cost": e.est_cost_usd,
                         "created_at": e.created_at, "final": fin})
            if len(rows) >= limit:
                break
        return rows


@api.get("/executions/{eid}")
def exe_get(eid: str):
    with session() as s:
        e = _404(s.get(Execution, eid))
        d = execution.detail(s, e)
        if e.task_id in _hidden_task_ids(s):
            # hidden test samples: scores and trajectory stay visible, the prompt does not (anti-overfitting)
            d["hidden"] = True
            note = "🔒 hidden test sample"
            for k in ("title", "prompt"):
                if d.get("task"):
                    d["task"][k] = note
                if d.get("input"):
                    d["input"][k] = note
            if d.get("input"):
                d["input"]["parsed"] = {}
            if d.get("task"):
                d["task"]["input_requirements"] = {}
            d["requirement"] = None
            for tc in d.get("tool_calls", []):
                if "text" in (tc.get("args") or {}):
                    tc["args"] = {**tc["args"], "text": note}
        return d


@api.post("/executions/import-wanjing")
def exe_import(body: dict = Body(default={})):
    path = body.get("path")
    if not path:
        cands = sorted((config.ROOT.parent / "data" / "projects").glob("*/project.json"))
        cands = [c for c in cands if '"video"' in c.read_text(encoding="utf-8", errors="ignore")]
        if not cands:
            raise HTTPException(404, "no finished 万镜 project found next to this folder")
        path = str(cands[-1].parent)
    with session() as s:
        e = execution.import_wanjing(s, path, copy_media=bool(body.get("copy_media", False)))
        return {"execution_id": e.id}


@api.post("/executions/{eid}/evaluate")
def exe_eval(eid: str, body: dict = Body(default={})):
    with session() as s:
        e = _404(s.get(Execution, eid))
        return annotation.evaluate(s, e, rubric_id=body.get("rubric_id"), use_vlm_on_mock=bool(body.get("use_vlm", False))).to_dict()


@api.get("/artifacts/{aid}/file")
def art_file(aid: str):
    with session() as s:
        a = _404(s.get(Artifact, aid))
        p = Path(a.path)
        if not p.exists():
            raise HTTPException(404, "artifact file missing on disk")
        return FileResponse(p)


# ------------------------------------------------------------------ reviews
@api.get("/reviews")
def rev_list(status: str = "open"):
    with session() as s:
        avs = {a.id: a for a in s.scalars(select(AgentVersion))}
        out = []
        for it in s.scalars(select(ReviewItem).where(ReviewItem.status == status).order_by(ReviewItem.priority, ReviewItem.created_at.desc())):
            e = s.get(Execution, it.execution_id)
            t = s.get(Task, e.task_id)
            out.append({**it.to_dict(), "agent": avs[e.agent_version_id].label, "mode": e.mode, "title": t.title,
                        "subcategory": t.subcategory, "final": annotation.final_verdict(s, e.id)})
        return out


@api.post("/reviews/{eid}")
def rev_submit(eid: str, body: dict = Body(...)):
    with session() as s:
        _404(s.get(Execution, eid))
        hr = annotation.submit_review(s, eid, body.get("reviewer", "reviewer"), body.get("decision", "confirm"),
                                      body.get("overrides", []), body.get("notes", ""), body.get("failure_category"))
        return hr.to_dict()


# ------------------------------------------------------------------ datasets
@api.get("/datasets")
def ds_list():
    with session() as s:
        out = []
        for d in s.scalars(select(Dataset).order_by(Dataset.created_at)):
            vs = list(s.scalars(select(DatasetVersion).where(DatasetVersion.dataset_id == d.id).order_by(DatasetVersion.version)))
            out.append({**d.to_dict(), "versions": [v.to_dict() for v in vs]})
        return out


@api.post("/datasets")
def ds_create(body: dict = Body(...)):
    with session() as s:
        ds = dssvc.create_dataset(s, body["name"], body.get("purpose", ""))
        if body.get("task_ids"):
            dssvc.create_version(s, ds, body["task_ids"], body.get("changelog", "initial version"))
        return ds.to_dict()


@api.post("/datasets/{did}/versions")
def ds_version(did: str, body: dict = Body(...)):
    with session() as s:
        ds = _404(s.get(Dataset, did))
        return dssvc.create_version(s, ds, body["task_ids"], body.get("changelog", "")).to_dict()


@api.get("/dataset-versions/{vid}")
def dsv_get(vid: str, include_hidden: bool = False):
    with session() as s:
        return dssvc.version_detail(s, _404(s.get(DatasetVersion, vid)), include_hidden)


@api.post("/dataset-versions/{vid}/publish")
def dsv_publish(vid: str):
    with session() as s:
        try:
            return dssvc.publish(s, _404(s.get(DatasetVersion, vid))).to_dict()
        except ValueError as e:
            raise HTTPException(409, str(e))


@api.post("/dataset-versions/{vid}/freeze")
def dsv_freeze(vid: str, body: dict = Body(...)):
    with session() as s:
        v = _404(s.get(DatasetVersion, vid))
        if v.status == "draft":
            raise HTTPException(409, "publish before freezing")
        try:
            return dssvc.freeze(s, v, body.get("approver", ""), unfreeze=bool(body.get("unfreeze"))).to_dict()
        except ValueError as e:
            raise HTTPException(400, str(e))


# ------------------------------------------------------------------ benchmarks
@api.post("/benchmarks")
def bench_create(body: dict = Body(...)):
    with session() as s:
        av = _404(s.scalar(select(AgentVersion).where(AgentVersion.key == body["agent"])), "unknown agent")
        if av.kind == "real" and not body.get("confirm_real"):
            raise HTTPException(400, "real-agent benchmarks call paid APIs for every task; pass confirm_real=true")
        try:
            run = benchmark.create(s, body["dataset_version_id"], av.id, body.get("splits"), body.get("baseline_run_id"), body.get("name", ""))
        except ValueError as e:
            raise HTTPException(409, str(e))
        rid = run.id
    benchmark.start(rid, background=True)
    return {"id": rid}


@api.get("/benchmarks")
def bench_list():
    with session() as s:
        avs = {a.id: a for a in s.scalars(select(AgentVersion))}
        return [{**r.to_dict(), "label": avs[r.agent_version_id].label, "agent_key": avs[r.agent_version_id].key}
                for r in s.scalars(select(BenchmarkRun).order_by(BenchmarkRun.created_at.desc()))]


@api.get("/benchmarks/compare")
def bench_compare(ids: str = Query(...)):
    with session() as s:
        return benchmark.compare(s, [i for i in ids.split(",") if i])


@api.get("/benchmarks/{bid}")
def bench_get(bid: str):
    with session() as s:
        return benchmark.detail(s, _404(s.get(BenchmarkRun, bid)))


# ------------------------------------------------------------------ failures & improvements
@api.get("/failures")
def fail(agent: str | None = None, runs: str | None = None):
    with session() as s:
        return analysis.failures(s, agent, [r for r in (runs or "").split(",") if r] or None)


@api.get("/improvements")
def imp_list():
    with session() as s:
        return [i.to_dict() for i in s.scalars(select(ImprovementRecord).order_by(ImprovementRecord.created_at.desc()))]


@api.post("/improvements/suggest")
def imp_suggest(body: dict = Body(...)):
    with session() as s:
        _404(s.get(BenchmarkRun, body["benchmark_run_id"]))
        return [r.to_dict() for r in analysis.suggest(s, body["benchmark_run_id"])]


@api.post("/improvements")
def imp_create(body: dict = Body(...)):
    from ..core.ids import new_id
    with session() as s:
        r = ImprovementRecord(id=new_id("imp"), title=body["title"], problem=body.get("problem", ""), proposal=body.get("proposal", ""),
                              proposed_by="human", status="proposed", evidence=body.get("evidence", {}),
                              before_agent_version=body.get("before_agent_version", ""), before_run_id=body.get("before_run_id"))
        s.add(r)
        return r.to_dict()


@api.patch("/improvements/{iid}")
def imp_patch(iid: str, body: dict = Body(...)):
    with session() as s:
        r = _404(s.get(ImprovementRecord, iid))
        if body.get("after_run_id"):
            return analysis.verify(s, r, body["after_run_id"], body.get("decided_by", "reviewer")).to_dict()
        for k in ("status", "proposal", "title", "decided_by", "after_agent_version"):
            if k in body:
                setattr(r, k, body[k])
        return r.to_dict()
