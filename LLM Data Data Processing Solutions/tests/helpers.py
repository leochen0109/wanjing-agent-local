"""Shared builders for the v2 tests. All data is mock and local; nothing here costs money."""
from sqlalchemy import select

from backend.core.db import session
from backend.models import DatasetSample
from backend.services import benchmark, dataset as ds, requirement as req


def make_tasks(text: str, variants: bool = False) -> list[str]:
    with session() as s:
        r = req.create_requirement(s, text, "expert", False)
        return [t.id for t in req.generate_tasks(s, r, variants=variants, edge_cases=False)]


def make_version(name: str, task_ids: list[str], hidden: tuple = (), publish: bool = True) -> str:
    """A dataset version whose split is set explicitly (split-v1 hashes random ids)."""
    with session() as s:
        v = ds.create_version(s, ds.create_dataset(s, name, ""), task_ids, "t")
        for smp in s.scalars(select(DatasetSample).where(DatasetSample.version_id == v.id)):
            smp.split = "hidden" if smp.task_id in hidden else "dev"
        s.flush()
        if publish:
            ds.publish(s, v)
        return v.id


def bench(version_id: str, agent_version_id: str = "av_v2", **kw) -> str:
    with session() as s:
        rid = benchmark.create(s, version_id, agent_version_id, **kw).id
    benchmark.start(rid, background=False)
    return rid
