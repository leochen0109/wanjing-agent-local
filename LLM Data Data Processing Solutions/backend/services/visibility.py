"""Hidden test samples stay hidden (spec §5.9.3, v2 F3).

Every endpoint except the dedicated, logged hidden-review entry shows hidden content masked: scores and
the shape of a run stay visible, the text and the media that would let someone tune against it do not.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.ids import new_id
from ..models import AccessLog, DatasetSample, Requirement, Task

MASK = "🔒 hidden test sample"
_SECRET = os.urandom(32)          # artifact tokens die with the process
TOKEN_TTL_S = 3600


def _norm(text: str) -> str:
    return " ".join((text or "").lower().split())


def _hidden(s: Session) -> tuple[set[str], set[str]]:
    """(task ids, requirement ids) to mask.

    A split is assigned per requirement family, so one hidden sample hides every task of its requirement
    (the variants quote the same text). A copy of that requirement which produced no task of its own
    (Playground re-use, duplicate entry) is the same text and is masked too."""
    direct = set(s.scalars(select(DatasetSample.task_id).where(DatasetSample.split == "hidden")))
    if not direct:
        return set(), set()
    reqs = set(s.scalars(select(Task.requirement_id).where(Task.id.in_(direct))))
    tasks = set(s.scalars(select(Task.id).where(Task.requirement_id.in_(reqs))))
    texts = {_norm(t) for t in s.scalars(select(Requirement.text).where(Requirement.id.in_(reqs)))}
    with_tasks = set(s.scalars(select(Task.requirement_id)))
    copies = {r.id for r in s.scalars(select(Requirement)) if r.id not in with_tasks and _norm(r.text) in texts}
    return tasks, reqs | copies


def hidden_task_ids(s: Session) -> set[str]:
    return _hidden(s)[0]


def hidden_requirement_ids(s: Session) -> set[str]:
    return _hidden(s)[1]


# ------------------------------------------------------------------ masking
def _masked_text(v) -> str:
    return MASK if v else ""


def mask_requirement(d: dict) -> dict:
    return {**d, "text": MASK, "intent": MASK, "scenario": "", "parsed": {}, "missing_info": [], "ambiguities": [],
            "provenance": {}, "hidden": True}


def mask_annotation(a: dict) -> dict:
    rows = []
    for r in a.get("results") or []:
        rows.append({**r, "description": MASK, "evidence": MASK,
                     "all_judges": [{**j, "evidence": MASK} for j in r.get("all_judges", [])]})
    return {**a, "results": rows, "failure_reason": _masked_text(a.get("failure_reason"))}


def mask_review(r: dict) -> dict:
    return {**r, "notes": _masked_text(r.get("notes")),
            "overrides": [{**o, "reason": _masked_text(o.get("reason"))} for o in r.get("overrides") or []]}


def mask_execution(d: dict) -> dict:
    task = d.get("task") or {}
    inp = d.get("input") or {}
    d = {**d, "hidden": True, "requirement": None, "output": {}, "config": {}}
    d["task"] = {**{k: task.get(k) for k in ("id", "subcategory", "parent_category", "difficulty", "origin", "source")},
                 "title": MASK, "prompt": MASK, "constraints": {}, "input_requirements": {}, "expected_deliverables": {}}
    d["input"] = {"id": inp.get("id"), "title": MASK, "prompt": MASK, "category": inp.get("category"),
                  "difficulty": inp.get("difficulty"), "parsed": {}, "constraints": {}, "deliverables": {}}
    err = d.get("error") or {}
    d["error"] = {**{k: v for k, v in err.items() if k in ("type", "tool")}, **({"message": MASK} if err.get("message") else {})}
    d["events"] = [{**e, "message": MASK, "data": {}} for e in d.get("events", [])]
    d["tool_calls"] = [{**c, "args": {}, "result": {}, "artifact_ids": []} for c in d.get("tool_calls", [])]
    d["artifacts"] = [{**a, "label": a.get("kind"), "meta": {}, "path": ""} for a in d.get("artifacts", [])]
    d["annotations"] = [mask_annotation(a) for a in d.get("annotations", [])]
    d["reviews"] = [mask_review(r) for r in d.get("reviews", [])]
    return d


def mask_pipeline_run(d: dict) -> dict:
    return {**d, "hidden": True, "text": MASK, "report": {}, "error": _masked_text(d.get("error")),
            "stages": [{**{k: v for k, v in st.items() if k != "output"}, "output": {}} for st in d.get("stages", [])]}


# ------------------------------------------------------------------ the logged entry
def log_access(s: Session, actor: str, action: str, execution_id: str | None = None, task_id: str | None = None) -> None:
    s.add(AccessLog(id=new_id("log"), actor=actor[:60], action=action, execution_id=execution_id, task_id=task_id))
    s.flush()


def has_opened(s: Session, actor: str, execution_id: str) -> bool:
    return s.scalar(select(AccessLog.id).where(AccessLog.actor == actor[:60], AccessLog.action == "hidden_open",
                                              AccessLog.execution_id == execution_id).limit(1)) is not None


def artifact_token(artifact_id: str) -> str:
    exp = int(time.time()) + TOKEN_TTL_S
    sig = hmac.new(_SECRET, f"{artifact_id}.{exp}".encode(), hashlib.sha256).hexdigest()[:32]
    return f"{exp}.{sig}"


def check_token(artifact_id: str, token: str) -> bool:
    try:
        exp, sig = token.split(".", 1)
        good = hmac.new(_SECRET, f"{artifact_id}.{int(exp)}".encode(), hashlib.sha256).hexdigest()[:32]
        return int(exp) >= time.time() and hmac.compare_digest(sig, good)
    except (ValueError, TypeError):
        return False
