"""Datasets + benchmarks + regression + improvement loop on a small fixed set."""
import time

from backend.core.db import session
from backend.services import benchmark, dataset as ds, requirement as req

TEXTS = [
    "Generate a 10-second cinematic video of a person running on a beach at sunset, with a 16:9 aspect ratio.",
    "生成一段 8 秒的竖屏 9:16 短视频：一只小狗在公园草地上奔跑，写实风格，配上字幕。",
    "Make a 6-second 1:1 product video of a sneaker rotating on a white background, commercial style, 1080p.",
    "Create a 12-second anime style video of a girl dancing on a rooftop at night, 9:16 vertical, with subtitles.",
    "Make a 4-second vertical 9:16 vintage film grain clip of a cat jumping onto a sofa.",
    "生成 6 秒 9:16 竖屏广告：一支口红在棚拍白底上旋转，带字幕。",
]


def build_version():
    with session() as s:
        ids = []
        for i, t in enumerate(TEXTS):
            ids += [x.id for x in req.generate_tasks(s, req.create_requirement(s, t, "expert", False), variants=i < 3, edge_cases=False)]
        d = ds.create_dataset(s, "bench-test", "")
        v = ds.create_version(s, d, ids, "t")
        ds.publish(s, v)
        return v.id


def run_bench(client, vid, agent, baseline=None):
    r = client.post("/api/benchmarks", json={"dataset_version_id": vid, "agent": agent, "baseline_run_id": baseline})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    for _ in range(600):
        d = client.get(f"/api/benchmarks/{rid}").json()
        if d["status"] in ("done", "failed"):
            break
        time.sleep(0.3)
    assert d["status"] == "done"
    return d


def test_v1_v2_v3_and_regression(client):
    vid = build_version()
    b1 = run_bench(client, vid, "mock-video-agent@1.0")
    b2 = run_bench(client, vid, "mock-video-agent@2.0", b1["id"])
    b3 = run_bench(client, vid, "mock-video-agent@2.1", b2["id"])
    m1, m2, m3 = b1["metrics"], b2["metrics"], b3["metrics"]
    assert m2["success_rate"] > m1["success_rate"] + 0.3
    assert m1["failure_categories"].get("Constraint Violation", 0) >= m1["tasks"] // 2
    # reproducible: re-running the same version on the same dataset reuses cached executions -> identical metrics
    again = run_bench(client, vid, "mock-video-agent@2.0", b1["id"])
    assert again["metrics"]["success_rate"] == m2["success_rate"] and again["metrics"]["avg_quality"] == m2["avg_quality"]
    # compare endpoint lines tasks up across versions
    cmp = client.get(f"/api/benchmarks/compare?ids={b1['id']},{b2['id']},{b3['id']}").json()
    assert cmp["labels"] == ["V1", "V2", "V3"] and len(cmp["tasks"]) == m1["tasks"]
    # improvement loop
    recs = client.post("/api/improvements/suggest", json={"benchmark_run_id": b2["id"]}).json()
    if recs:
        v = client.patch(f"/api/improvements/{recs[0]['id']}", json={"after_run_id": b3["id"]}).json()
        assert v["status"] == "verified" and "success_rate" in v["outcome"]
    assert "regression_rate" in m3


def test_v3_regresses_on_vertical_tasks():
    """Across many 9:16 tasks, V3 turns some V2 successes into failures (spec §8)."""
    with session() as s:
        ids = []
        for i in range(14):
            t = f"Generate a {4 + i}-second 9:16 vertical realistic video of a dog running in a park, take {i}."
            ids += [x.id for x in req.generate_tasks(s, req.create_requirement(s, t, "expert", False), False, False)]
        d = ds.create_dataset(s, "vertical", "")
        v = ds.create_version(s, d, ids, "t")
        ds.publish(s, v)
        from backend.models import AgentVersion
        r2 = benchmark.create(s, v.id, "av_v2", name="v2")
        r2id = r2.id
    benchmark.start(r2id, background=False)
    with session() as s:
        r3 = benchmark.create(s, v.id, "av_v3", baseline_run_id=r2id, name="v3")
        r3id = r3.id
    benchmark.start(r3id, background=False)
    with session() as s:
        from backend.models import BenchmarkRun
        m = s.get(BenchmarkRun, r3id).metrics
    assert m["regression_rate"] > 0 and m["regressed_tasks"]


def test_draft_dataset_cannot_be_benchmarked(client):
    with session() as s:
        t = req.generate_tasks(s, req.create_requirement(s, "Make a 3-second 16:9 video of a car driving at night.", "expert", False), False, False)
        v = ds.create_version(s, ds.create_dataset(s, "draft-only", ""), [x.id for x in t], "t")
        vid = v.id
    assert client.post("/api/benchmarks", json={"dataset_version_id": vid, "agent": "mock-video-agent@1.0"}).status_code == 409
