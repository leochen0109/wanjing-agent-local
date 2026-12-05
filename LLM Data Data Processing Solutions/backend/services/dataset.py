"""Module 6: datasets, immutable versions, split-v2 leakage-safe splits (spec §5.9, v2 §4.6)."""
from __future__ import annotations

import math
import time

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core import config
from ..core.ids import bucket, new_id
from ..core.versions import RUBRIC_TEMPLATE, SPLIT_POLICY
from ..models import (AgentVersion, Annotation, BenchmarkRun, Dataset, DatasetSample, DatasetVersion, EvaluationResult,
                      Execution, Requirement, ReviewItem, Task)
from . import annotation, rubric as rubsvc, visibility

JACCARD = 0.6


class StateError(ValueError):
    """The action is not allowed in the version's current state."""


class FreezeBlocked(StateError):
    def __init__(self, message: str, problems: list[dict], gate: dict):
        super().__init__(message)
        self.problems, self.gate = problems, gate


def _grams(text: str) -> set[str]:
    t = "".join(text.lower().split())
    return {t[i:i + 3] for i in range(max(1, len(t) - 2))}


def jaccard(a: str, b: str) -> float:
    ga, gb = _grams(a), _grams(b)
    return len(ga & gb) / (len(ga | gb) or 1)


def leakage_groups(s: Session, tasks: list[Task]) -> dict[str, str]:
    """task_id -> canonical group key. Same requirement => same group; near-duplicate requirement texts
    (char 3-gram Jaccard >= 0.6) are unioned."""
    req_ids = sorted({t.requirement_id for t in tasks})
    texts = {r.id: r.text for r in s.scalars(select(Requirement).where(Requirement.id.in_(req_ids)))}
    parent = {r: r for r in req_ids}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, a in enumerate(req_ids):
        for b in req_ids[i + 1:]:
            if jaccard(texts.get(a, ""), texts.get(b, "")) >= JACCARD:
                ra, rb = find(a), find(b)
                if ra != rb:
                    parent[max(ra, rb)] = min(ra, rb)
    return {t.id: find(t.requirement_id) for t in tasks}


def split_for(group_key: str) -> str:
    b = bucket(group_key, 100)
    return "dev" if b < 60 else "val" if b < 80 else "hidden"


def create_dataset(s: Session, name: str, purpose: str) -> Dataset:
    ds = Dataset(id=new_id("ds"), name=name, purpose=purpose)
    s.add(ds)
    s.flush()
    return ds


def _history(s: Session, dataset_id: str) -> tuple[dict[str, str], dict[str, str], set[str]]:
    """From earlier versions of one dataset: requirement_id -> split, task_id -> reference execution, task ids."""
    splits: dict[str, str] = {}
    refs: dict[str, str] = {}
    members: set[str] = set()
    q = (select(DatasetSample, Task.requirement_id).join(Task, Task.id == DatasetSample.task_id)
         .join(DatasetVersion, DatasetVersion.id == DatasetSample.version_id)
         .where(DatasetVersion.dataset_id == dataset_id).order_by(DatasetVersion.version))
    for smp, req_id in s.execute(q):
        splits[req_id] = smp.split
        members.add(smp.task_id)
        if smp.reference_execution_id:
            refs[smp.task_id] = smp.reference_execution_id
    return splits, refs, members


def sample_type_of(s: Session, task: Task, reference_execution_id: str | None) -> str:
    """success / failure only from what actually happened to the reference run (spec v2 U6)."""
    final = annotation.final_verdict(s, reference_execution_id) if reference_execution_id else None
    if final:
        return "success" if final["success"] else "failure"
    return "edge" if task.source == "edge_case" else "difficult" if task.difficulty == "hard" else "unlabelled"


def refresh_sample_types(s: Session, v: DatasetVersion) -> None:
    """Re-label from the current verdicts. "regression" was chosen by a person and stays; frozen versions never change."""
    if v.status == "frozen":
        return
    for smp in s.scalars(select(DatasetSample).where(DatasetSample.version_id == v.id)):
        if smp.sample_type != "regression":
            smp.sample_type = sample_type_of(s, s.get(Task, smp.task_id), smp.reference_execution_id)
    s.flush()


def relabel_for(s: Session, execution_id: str) -> None:
    """A verdict changed: update the labels that depend on it."""
    ids = set(s.scalars(select(DatasetSample.version_id).where(DatasetSample.reference_execution_id == execution_id)))
    for vid in ids:
        refresh_sample_types(s, s.get(DatasetVersion, vid))


def latest_version(s: Session, dataset_id: str) -> DatasetVersion | None:
    return s.scalar(select(DatasetVersion).where(DatasetVersion.dataset_id == dataset_id)
                    .order_by(DatasetVersion.version.desc()).limit(1))


def tasks_of(s: Session, version_id: str, without_samples: tuple = ()) -> tuple[list[str], dict]:
    """Task ids of a version (and its hand-picked labels), so a new version can start from it
    without the caller having to see the hidden ones."""
    rows = [x for x in s.scalars(select(DatasetSample).where(DatasetSample.version_id == version_id))
            if x.id not in set(without_samples)]
    return [x.task_id for x in rows], {x.task_id: "regression" for x in rows if x.sample_type == "regression"}


def add_regressions(s: Session, run: BenchmarkRun, dataset_id: str | None = None, task_ids: list[str] | None = None) -> dict:
    """Spec v2 U11: failed benchmark tasks go back into a dataset as regression samples, in a new version."""
    results = {r.task_id: r for r in s.scalars(select(EvaluationResult).where(EvaluationResult.benchmark_run_id == run.id))}
    chosen = list(dict.fromkeys(task_ids)) if task_ids else [t for t, r in results.items() if not r.success]
    if not chosen:
        raise ValueError("this benchmark has no failed task to add")
    unknown = [t for t in chosen if t not in results]
    if unknown:
        raise ValueError(f"{len(unknown)} task(s) were not part of this benchmark")
    target = s.get(Dataset, dataset_id or s.get(DatasetVersion, run.dataset_version_id).dataset_id)
    if target is None:
        raise ValueError("unknown dataset")
    base = latest_version(s, target.id)
    ids, labels = tasks_of(s, base.id) if base else ([], {})
    ids = list(dict.fromkeys(ids + chosen))
    labels.update({t: "regression" for t in chosen})
    label = s.get(AgentVersion, run.agent_version_id).label
    v = create_version(s, target, ids, f"{len(chosen)} regression sample(s) from benchmark {run.name} ({label})", labels)
    added = 0
    for smp in s.scalars(select(DatasetSample).where(DatasetSample.version_id == v.id, DatasetSample.task_id.in_(chosen))):
        smp.sample_type = "regression"
        smp.reference_execution_id = smp.reference_execution_id or results[smp.task_id].execution_id
        added += 1
    s.flush()
    v.checks = checks(s, v)
    s.flush()
    return {"dataset_id": target.id, "dataset_version_id": v.id, "version": v.version, "added_as_regression": added}


def create_version(s: Session, ds: Dataset, task_ids: list[str], changelog: str, sample_types: dict | None = None) -> DatasetVersion:
    tasks = list(s.scalars(select(Task).where(Task.id.in_(task_ids))))
    prev_splits, prev_refs, members = _history(s, ds.id)
    unconfirmed = [t for t in tasks if t.status != "published" and t.id not in members]
    if unconfirmed:
        raise StateError(f"{len(unconfirmed)} task(s) are not published yet (draft or rejected): publish them first")
    n = (s.scalar(select(func.max(DatasetVersion.version)).where(DatasetVersion.dataset_id == ds.id)) or 0) + 1
    v = DatasetVersion(id=new_id("dsv"), dataset_id=ds.id, version=n, status="draft", split_policy=SPLIT_POLICY,
                       rubric_version=RUBRIC_TEMPLATE, changelog=changelog)
    s.add(v)
    s.flush()
    groups = leakage_groups(s, tasks)
    assigned: dict[str, set] = {}                      # group -> splits its members already have
    for t in tasks:
        if t.requirement_id in prev_splits:
            assigned.setdefault(groups[t.id], set()).add(prev_splits[t.requirement_id])
    hidden_elsewhere = visibility.hidden_task_ids(s)
    seen_fp = set()
    for t in tasks:
        if t.fingerprint in seen_fp:
            continue
        seen_fp.add(t.fingerprint)
        rb = rubsvc.latest_approved(s, t.id)
        # split-v2: a split that was assigned once never moves; new members follow their group
        have = assigned.get(groups[t.id], set())
        # ...and something hidden in any dataset stays hidden when it joins another one
        split = prev_splits.get(t.requirement_id) \
            or next((x for x in ("hidden", "val", "dev") if x in have), None) \
            or ("hidden" if t.id in hidden_elsewhere else split_for(groups[t.id]))
        ref = prev_refs.get(t.id)
        st = (sample_types or {}).get(t.id) or sample_type_of(s, t, ref)
        s.add(DatasetSample(id=new_id("smp"), version_id=v.id, task_id=t.id, split=split, sample_type=st,
                            rubric_id=rb.id if rb else None, reference_execution_id=ref))
    s.flush()
    v.sample_count = s.scalar(select(func.count()).select_from(DatasetSample).where(DatasetSample.version_id == v.id))
    v.checks = checks(s, v)
    s.flush()
    return v


def checks(s: Session, v: DatasetVersion) -> dict:
    samples = list(s.scalars(select(DatasetSample).where(DatasetSample.version_id == v.id)))
    tasks = {t.id: t for t in s.scalars(select(Task).where(Task.id.in_([x.task_id for x in samples])))}
    groups = leakage_groups(s, list(tasks.values()))
    by_group: dict[str, set] = {}
    for x in samples:
        by_group.setdefault(groups[x.task_id], set()).add(x.split)
    leaks = [g for g, sp in by_group.items() if len(sp) > 1]
    fps = [tasks[x.task_id].fingerprint for x in samples]
    dist = {"split": {}, "category": {}, "difficulty": {}, "origin": {}}
    for x in samples:
        t = tasks[x.task_id]
        for k, val in (("split", x.split), ("category", t.subcategory), ("difficulty", t.difficulty), ("origin", t.origin)):
            dist[k][val] = dist[k].get(val, 0) + 1
    return {"leaking_groups": len(leaks), "duplicates": len(fps) - len(set(fps)), "distribution": dist,
            "groups": len(by_group), "ok": not leaks and len(fps) == len(set(fps)), "checked_at": time.time()}


def publish(s: Session, v: DatasetVersion) -> DatasetVersion:
    if v.status != "draft":
        raise StateError(f"only a draft can be published (this version is {v.status}); a frozen version needs unfreeze")
    v.checks = checks(s, v)
    if not v.checks["ok"]:
        raise ValueError(f"publish blocked: {v.checks['leaking_groups']} leaking groups, {v.checks['duplicates']} duplicates")
    refresh_sample_types(s, v)
    v.status = "published"
    s.flush()
    return v


# ------------------------------------------------------------------ hidden gate (§4.6) and review (§5.8-3)
def need_more_hidden(hidden: int, total: int) -> int:
    """How many NEW hidden samples would be needed (existing samples are never moved)."""
    minimum, share = config.HIDDEN_MIN, config.HIDDEN_MIN_FRACTION
    k = max(minimum - hidden, 0)
    if 0 < share < 1:
        k = max(k, math.ceil((share * total - hidden) / (1 - share) - 1e-9))
    return k


def hidden_gate(s: Session, v: DatasetVersion) -> dict:
    splits = list(s.scalars(select(DatasetSample.split).where(DatasetSample.version_id == v.id)))
    hidden, total = splits.count("hidden"), len(splits)
    more = need_more_hidden(hidden, total)
    return {"hidden": hidden, "total": total, "min": config.HIDDEN_MIN, "min_fraction": config.HIDDEN_MIN_FRACTION,
            "need_more": more, "ok": more == 0}


def hidden_review_status(s: Session, v: DatasetVersion) -> list[dict]:
    out = []
    q = select(DatasetSample).where(DatasetSample.version_id == v.id, DatasetSample.split == "hidden").order_by(DatasetSample.id)
    for smp in s.scalars(q):
        exe = s.get(Execution, smp.reference_execution_id) if smp.reference_execution_id else None
        if not exe or exe.task_id != smp.task_id:
            problem, ref = "no_reference_execution", None
        else:
            ref = exe.id
            revs = annotation.reviews(s, exe.id)
            problem = "not_reviewed" if not revs else "review_rejected" if revs[-1].decision == "reject_sample" else ""
        out.append({"sample_id": smp.id, "task_id": smp.task_id, "reference_execution_id": ref, "problem": problem})
    return out


def prepare_hidden_review(s: Session, v: DatasetVersion) -> list[dict]:
    """Give every hidden sample a reference execution (from runs that already exist) and queue it for a human."""
    if v.status == "frozen":
        raise StateError("this version is frozen")
    for smp in s.scalars(select(DatasetSample).where(DatasetSample.version_id == v.id, DatasetSample.split == "hidden")):
        if not smp.reference_execution_id:
            runs = [e for e in s.scalars(select(Execution).where(
                Execution.task_id == smp.task_id, Execution.status.notin_(["pending", "running", "cancelled"]))
                .order_by(Execution.created_at.desc())) if annotation.annotations(s, e.id)]
            runs.sort(key=lambda e: e.mode != "real")          # stable: newest real run first, else newest mock
            if runs:
                smp.reference_execution_id = runs[0].id
        eid = smp.reference_execution_id
        if eid and smp.sample_type != "regression":
            smp.sample_type = sample_type_of(s, s.get(Task, smp.task_id), eid)
        if eid and not annotation.reviews(s, eid):
            item = s.scalar(select(ReviewItem).where(ReviewItem.execution_id == eid, ReviewItem.status == "open"))
            if not item:
                ann = s.scalar(select(Annotation).where(Annotation.execution_id == eid)
                               .order_by(Annotation.created_at.desc()).limit(1))
                s.add(ReviewItem(id=new_id("rev"), execution_id=eid, annotation_id=ann.id if ann else "",
                                 reasons=["hidden_set_gate"], priority=1))
            elif "hidden_set_gate" not in item.reasons:
                item.reasons, item.priority = [*item.reasons, "hidden_set_gate"], 1
    s.flush()
    return hidden_review_status(s, v)


def freeze(s: Session, v: DatasetVersion, who: str, unfreeze: bool = False) -> DatasetVersion:
    if not who:
        raise ValueError("freeze / unfreeze needs an approver name")
    stamp = time.strftime("%Y-%m-%d %H:%M")
    if unfreeze:
        if v.status != "frozen":
            raise StateError(f"only a frozen version can be unfrozen (this version is {v.status})")
        v.status, v.frozen_at = "published", None
        v.changelog += f"\n[unfrozen by {who} at {stamp}]"
    else:
        if v.status != "published":
            raise StateError("publish before freezing" if v.status == "draft" else "this version is already frozen")
        gate = hidden_gate(s, v)
        problems = [p for p in hidden_review_status(s, v) if p["problem"]]
        reasons = []
        if not gate["ok"]:
            reasons.append(f"hidden set too small: {gate['hidden']} of {gate['total']} samples, needs at least "
                           f"{gate['need_more']} more hidden sample(s) (minimum {gate['min']} and {gate['min_fraction']:.0%})")
        if problems:
            reasons.append(f"{len(problems)} hidden sample(s) lack a reference execution that a human has reviewed and accepted")
        if reasons:
            raise FreezeBlocked("freeze blocked: " + "; ".join(reasons), problems, gate)
        refresh_sample_types(s, v)
        v.status, v.frozen_at, v.frozen_by = "frozen", time.time(), who
        v.changelog += f"\n[frozen by {who} at {stamp}]"
    s.flush()
    return v


def version_detail(s: Session, v: DatasetVersion) -> dict:
    d = v.to_dict()
    ds = s.get(Dataset, v.dataset_id)
    d["dataset"] = ds.to_dict()
    d["hidden_gate"] = hidden_gate(s, v)
    masked = visibility.hidden_task_ids(s)
    rows = []
    for x in s.scalars(select(DatasetSample).where(DatasetSample.version_id == v.id)):
        t = s.get(Task, x.task_id)
        r = {**x.to_dict(), "task": {k: getattr(t, k) for k in ("id", "title", "subcategory", "parent_category", "difficulty", "origin", "source")}}
        if x.split == "hidden" or x.task_id in masked:
            r["task"] = {**r["task"], "title": visibility.MASK, "id": None}
            r["locked"] = True
        rows.append(r)
    d["samples"] = rows
    return d
