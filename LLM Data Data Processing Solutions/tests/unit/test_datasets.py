"""split-v1 (spec §5.9): leakage groups, publish gate, immutability, freeze approver."""
import pytest
from sqlalchemy import select

from backend.core import config
from backend.core.db import session
from backend.models import DatasetSample
from backend.services import dataset as ds, requirement as req

A = "Generate a 7-second cinematic video of a horse galloping across a desert at sunrise, 16:9."
B = "Generate a 7-second cinematic video of a horse galloping across the desert at sunrise, 16:9 aspect ratio."


def test_near_duplicates_share_a_split():
    assert ds.jaccard(A, B) >= 0.6
    with session() as s:
        ta = req.generate_tasks(s, req.create_requirement(s, A, "expert", False), variants=False, edge_cases=False)[0]
        tb = req.generate_tasks(s, req.create_requirement(s, B, "synthetic", False), variants=False, edge_cases=False)[0]
        assert ta.group_key != tb.group_key
        d = ds.create_dataset(s, "leak-test", "")
        v = ds.create_version(s, d, [ta.id, tb.id], "t")
        splits = {x.split for x in s.scalars(select(DatasetSample).where(DatasetSample.version_id == v.id))}
        assert len(splits) == 1 and v.checks["leaking_groups"] == 0


def test_publish_freeze_rules(monkeypatch):
    # v2: freezing also needs a big enough, human-reviewed hidden set (tests/integration/test_dataset_governance.py).
    # This test is about the state rules only, so it keeps every sample out of the hidden split.
    monkeypatch.setattr(config, "HIDDEN_MIN", 0)
    monkeypatch.setattr(config, "HIDDEN_MIN_FRACTION", 0.0)
    with session() as s:
        t = req.generate_tasks(s, req.create_requirement(s, "Make a 5-second 1:1 video of a bird flying over a forest.", "expert", False),
                               variants=True, edge_cases=False)
        d = ds.create_dataset(s, "rules", "")
        v = ds.create_version(s, d, [x.id for x in t], "t")
        assert v.status == "draft"
        for smp in s.scalars(select(DatasetSample).where(DatasetSample.version_id == v.id)):
            smp.split = "dev"
        ds.publish(s, v)
        assert v.status == "published"
        with pytest.raises(ValueError):
            ds.freeze(s, v, "")                       # approver required
        ds.freeze(s, v, "alice")
        assert v.status == "frozen" and v.frozen_by == "alice"
        v2 = ds.create_version(s, d, [x.id for x in t][:1], "smaller")
        assert v2.version == 2 and v.sample_count == len(t)   # v1 unchanged


def test_hidden_samples_are_masked():
    with session() as s:
        texts = [f"Generate a {n}-second 16:9 video of a {w} walking in a city street." for n, w in
                 [(3, "robot"), (4, "dog"), (5, "cat"), (6, "child"), (7, "girl"), (8, "boy"), (9, "car"), (11, "bird"), (12, "person"), (13, "product")]]
        ids = []
        for x in texts:
            ids += [t.id for t in req.generate_tasks(s, req.create_requirement(s, x, "expert", False), False, False)]
        v = ds.create_version(s, ds.create_dataset(s, "mask", ""), ids, "t")
        det = ds.version_detail(s, v)
        hidden = [x for x in det["samples"] if x["split"] == "hidden"]
        assert all(x["task"]["title"].startswith("🔒") and x["locked"] for x in hidden)
