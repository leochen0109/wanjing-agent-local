"""Module 6: datasets, immutable versions, split-v1 leakage-safe splits (spec §5.9)."""
from __future__ import annotations

import time

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core.ids import bucket, new_id
from ..core.versions import RUBRIC_TEMPLATE, SPLIT_POLICY
from ..models import Dataset, DatasetSample, DatasetVersion, Requirement, Task
from . import annotation, rubric as rubsvc

JACCARD = 0.6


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


def create_version(s: Session, ds: Dataset, task_ids: list[str], changelog: str, sample_types: dict | None = None) -> DatasetVersion:
    tasks = list(s.scalars(select(Task).where(Task.id.in_(task_ids))))
    n = (s.scalar(select(func.max(DatasetVersion.version)).where(DatasetVersion.dataset_id == ds.id)) or 0) + 1
    v = DatasetVersion(id=new_id("dsv"), dataset_id=ds.id, version=n, status="draft", split_policy=SPLIT_POLICY,
                       rubric_version=RUBRIC_TEMPLATE, changelog=changelog)
    s.add(v)
    s.flush()
    groups = leakage_groups(s, tasks)
    seen_fp = set()
    for t in tasks:
        if t.fingerprint in seen_fp:
            continue
        seen_fp.add(t.fingerprint)
        rb = rubsvc.latest(s, t.id)
        st = (sample_types or {}).get(t.id) or ("edge" if t.source == "edge_case" else "difficult" if t.difficulty == "hard" else "reference" if t.origin == "real" else "regression" if t.generation_method == "template_variant" else "success")
        s.add(DatasetSample(id=new_id("smp"), version_id=v.id, task_id=t.id, split=split_for(groups[t.id]), sample_type=st,
                            rubric_id=rb.id if rb else None))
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
    v.checks = checks(s, v)
    if not v.checks["ok"]:
        raise ValueError(f"publish blocked: {v.checks['leaking_groups']} leaking groups, {v.checks['duplicates']} duplicates")
    v.status = "published"
    s.flush()
    return v


def freeze(s: Session, v: DatasetVersion, who: str, unfreeze: bool = False) -> DatasetVersion:
    if not who:
        raise ValueError("freeze / unfreeze needs an approver name")
    if unfreeze:
        v.status, v.frozen_at = "published", None
        v.changelog += f"\n[unfrozen by {who} at {time.strftime('%Y-%m-%d %H:%M')}]"
    else:
        hidden = list(s.scalars(select(DatasetSample).where(DatasetSample.version_id == v.id, DatasetSample.split == "hidden")))
        unreviewed = [x.task_id for x in hidden if x.reference_execution_id and not annotation.reviews(s, x.reference_execution_id)]
        v.status, v.frozen_at, v.frozen_by = "frozen", time.time(), who
        v.changelog += f"\n[frozen by {who} at {time.strftime('%Y-%m-%d %H:%M')}; hidden samples pending review: {len(unreviewed)}]"
    s.flush()
    return v


def version_detail(s: Session, v: DatasetVersion, include_hidden: bool = False) -> dict:
    d = v.to_dict()
    ds = s.get(Dataset, v.dataset_id)
    d["dataset"] = ds.to_dict()
    rows = []
    for x in s.scalars(select(DatasetSample).where(DatasetSample.version_id == v.id)):
        t = s.get(Task, x.task_id)
        r = {**x.to_dict(), "task": {k: getattr(t, k) for k in ("id", "title", "subcategory", "parent_category", "difficulty", "origin", "source")}}
        if x.split == "hidden" and not include_hidden:
            r["task"] = {**r["task"], "title": "🔒 hidden test sample", "id": None}
            r["locked"] = True
        rows.append(r)
    d["samples"] = rows
    return d
