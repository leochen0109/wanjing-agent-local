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
from ..evaluation import judges
from ..models import (AccessLog, AgentVersion, Artifact, BenchmarkRun, Dataset, DatasetVersion, Execution,
                      ImprovementRecord, PipelineRun, Requirement, ReviewItem, Rubric, Subtask, Task, TaxonomyNode)
from ..services import (analysis, annotation, benchmark, dataset as dssvc, execution, llm, playground,
                        requirement as reqsvc, rubric as rubsvc, taxonomy, visibility)


def _agent(s, key: str) -> AgentVersion:
    try:
        av = execution.resolve_agent(s, key or "")
    except execution.AgentUnavailable as e:
        raise HTTPException(409, str(e))
    if av is None:
        raise HTTPException(404, "unknown agent")
    return av

api = APIRouter(prefix="/api")


def _404(x, what="not found"):
    if x is None:
        raise HTTPException(404, what)
    return x


def _visible(s, task_id: str) -> None:
    """403 for anything that would show or change a hidden test sample."""
    if task_id in visibility.hidden_task_ids(s):
        raise HTTPException(403, "hidden test sample: only accessible through benchmarks and hidden review")


# ------------------------------------------------------------------ meta / overview
@api.get("/meta")
def meta():
    with session() as s:
        return {"versions": {k: v for k, v in vars(versions).items() if k.isupper()},
                "judge_versions": {"mock": judges.judge_version("mock"), "real": judges.judge_version("real")},
                "llm_available": llm.available(), "offline": config.OFFLINE,
                "limits": {"repeat_n": config.REPEAT_N, "real_cost_cap_usd": config.REAL_COST_CAP_USD}, "video_agent": wanjing.health(),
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
        real = wanjing.health()
        current = f"{wanjing.PREFIX}{real.get('version_tag')}" if real["ok"] else ""
        for a in s.scalars(select(AgentVersion).order_by(AgentVersion.released_at)):
            d = a.to_dict()
            d["health"] = real if a.kind == "real" else {"ok": True}
            # to run something, pick a mock version or the "REAL" entry (= whatever build is running now)
            d["selectable"] = a.kind == "mock" or a.key == wanjing.KEY
            d["current"] = a.key == current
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
        keys = list(dict.fromkeys(_agent(s, k).key for k in keys))
        run = playground.start(s, text, keys, use_llm=bool(body.get("use_llm", True)))
        return {"id": run.id}


@api.get("/playground/runs")
def pg_list():
    with session() as s:
        hidden = visibility.hidden_task_ids(s)
        rows = s.scalars(select(PipelineRun).order_by(PipelineRun.created_at.desc()).limit(20))
        return [visibility.mask_pipeline_run(r.to_dict()) if r.task_id in hidden else r.to_dict() for r in rows]


@api.get("/playground/runs/{rid}")
def pg_get(rid: str):
    with session() as s:
        d = _404(s.get(PipelineRun, rid)).to_dict()
        if d["task_id"] in visibility.hidden_task_ids(s):
            return visibility.mask_pipeline_run(d)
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
        hidden = visibility.hidden_requirement_ids(s)
        for r in s.scalars(select(Requirement).order_by(Requirement.created_at.desc())):
            d = visibility.mask_requirement(r.to_dict()) if r.id in hidden else r.to_dict()
            d["task_count"] = s.scalar(select(func.count()).select_from(Task).where(Task.requirement_id == r.id))
            out.append(d)
        return out


@api.post("/requirements/parse")
def req_parse(body: dict = Body(...)):
    p = reqsvc.parse(body.get("text", ""), use_llm=bool(body.get("use_llm", True)))
    with session() as s:
        similar = reqsvc.similar_tasks(s, body.get("text", "")) if (body.get("text") or "").strip() else []
    return {"parsed": {k: v for k, v in p.items() if not k.startswith("_")}, "missing_info": p["_missing"],
            "ambiguities": p["_ambiguities"], "parser": p["_parser_version"], "scenario": reqsvc.scenario(p),
            "similar": similar}


@api.post("/requirements")
def req_create(body: dict = Body(...)):
    text = (body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "requirement text is empty")
    draft = bool(body.get("draft"))
    with session() as s:
        r = reqsvc.create_requirement(s, text, source=body.get("source", "real"), use_llm=bool(body.get("use_llm", True)),
                                      provenance={"entered_in": "requirements page"}, status="draft" if draft else "published")
        tasks = reqsvc.generate_tasks(s, r, variants=bool(body.get("variants", True)), edge_cases=bool(body.get("edge_cases", False))) \
            if not draft and body.get("generate_tasks", True) else []
        return {"requirement": r.to_dict(), "tasks": [t.to_dict() for t in tasks],
                "similar": reqsvc.similar_tasks(s, text, exclude_requirement_id=r.id)}


def _requirement(s, rid: str) -> Requirement:
    r = _404(s.get(Requirement, rid))
    if r.id in visibility.hidden_requirement_ids(s):
        raise HTTPException(403, "this requirement is part of the hidden test set")
    return r


@api.patch("/requirements/{rid}")
def req_patch(rid: str, body: dict = Body(...)):
    with session() as s:
        r = _requirement(s, rid)
        try:
            return reqsvc.edit_requirement(s, r, body).to_dict()
        except dssvc.StateError as e:
            raise HTTPException(409, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))


@api.post("/requirements/{rid}/confirm")
def req_confirm(rid: str, body: dict = Body(default={})):
    with session() as s:
        r = _requirement(s, rid)
        try:
            tasks = reqsvc.confirm(s, r, bool(body.get("variants", True)), bool(body.get("edge_cases", False)))
        except dssvc.StateError as e:
            raise HTTPException(409, str(e))
        return {"requirement": r.to_dict(), "tasks": [t.to_dict() for t in tasks],
                "similar": reqsvc.similar_tasks(s, r.text, exclude_requirement_id=r.id)}


@api.post("/requirements/{rid}/publish")
def req_publish(rid: str):
    with session() as s:
        r = _requirement(s, rid)
        try:
            return reqsvc.publish(s, r).to_dict()
        except dssvc.StateError as e:
            raise HTTPException(409, str(e))


@api.post("/requirements/{rid}/generate-tasks")
def req_gen(rid: str, body: dict = Body(default={})):
    with session() as s:
        r = _requirement(s, rid)
        if r.status == "draft":
            raise HTTPException(409, "confirm the requirement before generating tasks")
        if body.get("method") == "llm":
            tasks, used, note = reqsvc.generate_tasks_llm(s, r, max(1, min(8, int(body.get("n") or 4))))
            return {"tasks": [t.to_dict() for t in tasks], "method_used": used, "note": note}
        return [t.to_dict() for t in reqsvc.generate_tasks(s, r, bool(body.get("variants", True)), bool(body.get("edge_cases", True)))]


# ------------------------------------------------------------------ tasks
@api.get("/tasks")
def task_list(category: str | None = None, difficulty: str | None = None, source: str | None = None, origin: str | None = None,
              q: str | None = None, requirement_id: str | None = None):
    with session() as s:
        hidden = visibility.hidden_task_ids(s)
        rows = []
        for t in s.scalars(select(Task).order_by(Task.created_at.desc())):
            if category and category not in (t.subcategory, t.parent_category):
                continue
            if difficulty and t.difficulty != difficulty or source and t.source != source or origin and t.origin != origin:
                continue
            if q and (t.id in hidden or q.lower() not in (t.title + t.prompt).lower()):
                continue
            if requirement_id and t.requirement_id != requirement_id:
                continue
            d = {k: getattr(t, k) for k in ("id", "title", "prompt", "parent_category", "subcategory", "difficulty", "source", "origin",
                                            "generation_method", "constraints", "scenario", "created_at", "requirement_id", "status")}
            d["hidden"] = t.id in hidden
            if d["hidden"]:
                d.update(title=visibility.MASK, prompt="", constraints={}, scenario="")
            d["executions"] = s.scalar(select(func.count()).select_from(Execution).where(Execution.task_id == t.id))
            rows.append(d)
        return rows


@api.get("/tasks/{tid}")
def task_get(tid: str):
    with session() as s:
        t = _404(s.get(Task, tid))
        _visible(s, t.id)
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
        _visible(s, t.id)
        if "status" in body and body["status"] not in ("draft", "published", "rejected"):
            raise HTTPException(400, "status must be draft, published or rejected")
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
        rb = _404(s.get(Rubric, rid))
        _visible(s, rb.task_id)
        return rubsvc.as_dict(s, rb)


@api.get("/tasks/{tid}/rubric")
def rub_for_task(tid: str, version: int | None = None):
    with session() as s:
        _visible(s, tid)
        q = select(Rubric).where(Rubric.task_id == tid)
        rb = s.scalar(q.where(Rubric.version == version)) if version else rubsvc.latest(s, tid)
        return rubsvc.as_dict(s, _404(rb))


@api.post("/tasks/{tid}/rubric")
def rub_generate(tid: str):
    with session() as s:
        t = _404(s.get(Task, tid))
        _visible(s, t.id)
        return rubsvc.as_dict(s, rubsvc.generate(s, t, note="regenerated from template"))


@api.put("/rubrics/{rid}")
def rub_save(rid: str, body: dict = Body(...)):
    with session() as s:
        rb = _404(s.get(Rubric, rid))
        _visible(s, rb.task_id)
        new = rubsvc.save_new_version(s, rb, body["criteria"], body.get("editor", "editor"), body.get("note", ""))
        return rubsvc.as_dict(s, new)


@api.post("/rubrics/{rid}/approve")
def rub_approve(rid: str, body: dict = Body(default={})):
    with session() as s:
        rb = _404(s.get(Rubric, rid))
        _visible(s, rb.task_id)
        return rubsvc.as_dict(s, rubsvc.approve(s, rb, body.get("approver", "reviewer")))


# ------------------------------------------------------------------ executions
def _run_in_background(execution_id: str) -> None:
    def work():
        with session() as s:
            exe = execution.run(s, s.get(Execution, execution_id))
            if annotation.should_evaluate(exe):
                annotation.evaluate(s, exe)
    threading.Thread(target=work, daemon=True).start()


@api.post("/tasks/{tid}/execute")
def exe_run(tid: str, body: dict = Body(...)):
    with session() as s:
        t = _404(s.get(Task, tid))
        _visible(s, t.id)
        av = _agent(s, body.get("agent"))
        if av.kind == "real":
            eid = execution.prepare(s, t, av, context="manual").id
            _run_in_background(eid)
            return {"execution_id": eid, "started": True, "async": True}
        e = execution.execute(s, t, av, context="manual")
        annotation.evaluate(s, e)
        return {"execution_id": e.id}


@api.post("/executions/{eid}/cancel")
def exe_cancel(eid: str):
    with session() as s:
        try:
            return {"status": execution.request_cancel(s, _404(s.get(Execution, eid)))}
        except ValueError as e:
            raise HTTPException(409, str(e))


@api.post("/executions/{eid}/rescore")
def exe_rescore(eid: str, body: dict = Body(default={})):
    n = int(body.get("n") or config.REPEAT_N)
    if not 2 <= n <= 10:
        raise HTTPException(400, "n must be between 2 and 10")
    with session() as s:
        e = _404(s.get(Execution, eid))
        if e.mode != "real":
            raise HTTPException(409, "repeat scoring is for real executions: mock scoring is deterministic")
        if not llm.available():
            raise HTTPException(409, "the VLM judge is not available (no key or offline mode): there is nothing to repeat")
        if not body.get("confirm_paid"):
            raise HTTPException(400, f"this calls the paid VLM judge {n} times; pass confirm_paid=true")
        try:
            return annotation.rescore(s, e, n)
        except ValueError as err:
            raise HTTPException(409, str(err))


@api.get("/executions")
def exe_list(agent: str | None = None, status: str | None = None, mode: str | None = None, task_id: str | None = None,
             failure: str | None = None, limit: int = 200):
    with session() as s:
        hidden = visibility.hidden_task_ids(s)
        avs = {a.id: a for a in s.scalars(select(AgentVersion))}
        rows = []
        q = select(Execution).order_by(Execution.created_at.desc())
        for e in s.scalars(q):
            av = avs[e.agent_version_id]
            if agent and not analysis.same_agent(av.label, agent) or status and e.status != status or mode and e.mode != mode or task_id and e.task_id != task_id:
                continue
            fin = annotation.final_verdict(s, e.id)
            if failure and (not fin or (fin.get("failure_category") or "Unclassified") != failure or fin.get("success")):
                continue
            t = s.get(Task, e.task_id)
            rows.append({"id": e.id, "agent": av.label, "agent_key": av.key, "mode": e.mode, "origin": e.origin, "status": e.status,
                         "context": e.context, "task_id": e.task_id,
                         "title": visibility.MASK if e.task_id in hidden else (t.title if t else ""),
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
        # hidden test samples: scores and the shape of the run stay visible, the content does not
        return visibility.mask_execution(d) if e.task_id in visibility.hidden_task_ids(s) else d


# ------------------------------------------------------------------ hidden review: the only way to see hidden content
@api.get("/hidden-review/{eid}")
def hidden_open(eid: str, reviewer: str = ""):
    who = reviewer.strip()
    if not who:
        raise HTTPException(400, "a reviewer name is required to open a hidden test sample")
    with session() as s:
        e = _404(s.get(Execution, eid))
        if e.task_id not in visibility.hidden_task_ids(s):
            raise HTTPException(409, "not a hidden test sample")
        visibility.log_access(s, who, "hidden_open", eid, e.task_id)
        d = execution.detail(s, e)
        d["hidden"], d["opened_by"] = True, who
        for a in d["artifacts"]:
            a["access_token"] = visibility.artifact_token(a["id"])
        return d


@api.get("/access-logs")
def access_logs(limit: int = 200):
    with session() as s:
        return [r.to_dict() for r in s.scalars(select(AccessLog).order_by(AccessLog.created_at.desc()).limit(limit))]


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
        try:
            ann = annotation.evaluate(s, e, rubric_id=body.get("rubric_id"), use_vlm_on_mock=bool(body.get("use_vlm", False)))
        except ValueError as err:
            raise HTTPException(409, str(err))
        d = ann.to_dict()
        return visibility.mask_annotation(d) if e.task_id in visibility.hidden_task_ids(s) else d


@api.get("/artifacts/{aid}/file")
def art_file(aid: str, token: str = ""):
    with session() as s:
        a = _404(s.get(Artifact, aid))
        e = s.get(Execution, a.execution_id)
        if e.task_id in visibility.hidden_task_ids(s) and not visibility.check_token(aid, token):
            raise HTTPException(403, "hidden test sample: open it through hidden review")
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
        hidden = visibility.hidden_task_ids(s)
        for it in s.scalars(select(ReviewItem).where(ReviewItem.status == status).order_by(ReviewItem.priority, ReviewItem.created_at.desc())):
            e = s.get(Execution, it.execution_id)
            t = s.get(Task, e.task_id)
            out.append({**it.to_dict(), "agent": avs[e.agent_version_id].label, "mode": e.mode,
                        "hidden": t.id in hidden, "title": visibility.MASK if t.id in hidden else t.title,
                        "subcategory": t.subcategory, "final": annotation.final_verdict(s, e.id)})
        return out


@api.post("/reviews/{eid}")
def rev_submit(eid: str, body: dict = Body(...)):
    with session() as s:
        e = _404(s.get(Execution, eid))
        hidden = e.task_id in visibility.hidden_task_ids(s)
        who = (body.get("reviewer") or "").strip()
        if hidden:
            if not who or not visibility.has_opened(s, who, eid):
                raise HTTPException(403, "open this hidden sample through hidden review (with your name) before reviewing it")
            visibility.log_access(s, who, "hidden_review", eid, e.task_id)
        if not annotation.annotations(s, eid):
            raise HTTPException(409, "this execution has not been evaluated yet")
        hr = annotation.submit_review(s, eid, who or "reviewer", body.get("decision", "confirm"),
                                      body.get("overrides", []), body.get("notes", ""), body.get("failure_category"))
        dssvc.relabel_for(s, eid)
        return visibility.mask_review(hr.to_dict()) if hidden else hr.to_dict()


# ------------------------------------------------------------------ datasets
@api.get("/datasets")
def ds_list():
    with session() as s:
        out = []
        for d in s.scalars(select(Dataset).order_by(Dataset.created_at)):
            vs = list(s.scalars(select(DatasetVersion).where(DatasetVersion.dataset_id == d.id).order_by(DatasetVersion.version)))
            out.append({**d.to_dict(), "versions": [{**v.to_dict(), "hidden_gate": dssvc.hidden_gate(s, v)} for v in vs]})
        return out


@api.post("/datasets")
def ds_create(body: dict = Body(...)):
    with session() as s:
        ds = dssvc.create_dataset(s, body["name"], body.get("purpose", ""))
        if body.get("task_ids"):
            try:
                dssvc.create_version(s, ds, body["task_ids"], body.get("changelog", "initial version"))
            except dssvc.StateError as e:
                raise HTTPException(409, str(e))
        return ds.to_dict()


@api.post("/datasets/{did}/versions")
def ds_version(did: str, body: dict = Body(...)):
    with session() as s:
        ds = _404(s.get(Dataset, did))
        ids, labels = list(body.get("task_ids") or []), {}
        if body.get("base_version_id"):
            base = _404(s.get(DatasetVersion, body["base_version_id"]))
            if base.dataset_id != ds.id:
                raise HTTPException(400, "the base version belongs to another dataset")
            kept, labels = dssvc.tasks_of(s, base.id, tuple(body.get("remove_sample_ids") or []))
            ids = list(dict.fromkeys(kept + list(body.get("add_task_ids") or [])))
        if not ids:
            raise HTTPException(400, "a version needs at least one task")
        try:
            return dssvc.create_version(s, ds, ids, body.get("changelog", ""), labels).to_dict()
        except dssvc.StateError as e:
            raise HTTPException(409, str(e))


@api.get("/dataset-versions/{vid}")
def dsv_get(vid: str):
    with session() as s:
        return dssvc.version_detail(s, _404(s.get(DatasetVersion, vid)))


@api.post("/dataset-versions/{vid}/publish")
def dsv_publish(vid: str):
    with session() as s:
        try:
            return dssvc.publish(s, _404(s.get(DatasetVersion, vid))).to_dict()
        except ValueError as e:
            raise HTTPException(409, str(e))


@api.post("/dataset-versions/{vid}/hidden-review/prepare")
def dsv_prepare_hidden(vid: str):
    with session() as s:
        try:
            return {"samples": dssvc.prepare_hidden_review(s, _404(s.get(DatasetVersion, vid)))}
        except ValueError as e:
            raise HTTPException(409, str(e))


@api.post("/dataset-versions/{vid}/freeze")
def dsv_freeze(vid: str, body: dict = Body(...)):
    with session() as s:
        v = _404(s.get(DatasetVersion, vid))
        try:
            return dssvc.freeze(s, v, (body.get("approver") or "").strip(), unfreeze=bool(body.get("unfreeze"))).to_dict()
        except dssvc.FreezeBlocked as e:
            raise HTTPException(409, {"message": str(e), "problems": e.problems, "gate": e.gate})
        except dssvc.StateError as e:
            raise HTTPException(409, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))


# ------------------------------------------------------------------ benchmarks
@api.post("/benchmarks")
def bench_create(body: dict = Body(...)):
    with session() as s:
        av = _agent(s, body["agent"])
        if not execution.version_known(av):
            raise HTTPException(409, "the video agent does not report its version, so results could not be told apart "
                                     "later; restart it with the current code")
        if av.kind == "real" and not body.get("confirm_real"):
            _404(s.get(DatasetVersion, body["dataset_version_id"]))
            est = benchmark.estimate(s, body["dataset_version_id"], av, body.get("splits"))
            raise HTTPException(400, {"message": "real-agent benchmarks call paid APIs; check the estimate and pass confirm_real=true",
                                      "estimate": est})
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


@api.get("/benchmarks/estimate")
def bench_estimate(dataset_version_id: str, agent: str, splits: str = ""):
    with session() as s:
        _404(s.get(DatasetVersion, dataset_version_id))
        return benchmark.estimate(s, dataset_version_id, _agent(s, agent), [x for x in splits.split(",") if x] or None)


@api.post("/benchmarks/{bid}/regressions")
def bench_regressions(bid: str, body: dict = Body(default={})):
    with session() as s:
        run = _404(s.get(BenchmarkRun, bid))
        try:
            return dssvc.add_regressions(s, run, body.get("dataset_id"), body.get("task_ids"))
        except dssvc.StateError as e:
            raise HTTPException(409, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))


@api.get("/judge-agreement")
def judge_agreement():
    with session() as s:
        return analysis.agreement(s)


@api.post("/benchmarks/{bid}/cancel")
def bench_cancel(bid: str):
    with session() as s:
        try:
            return {"status": benchmark.request_cancel(s, _404(s.get(BenchmarkRun, bid)))}
        except ValueError as e:
            raise HTTPException(409, str(e))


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
