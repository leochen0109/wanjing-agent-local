"""Spec v2 F4 (drafts never score), F5 (new judge version re-scores), F7 / §4.1 (version is derived)."""
from sqlalchemy import select

from backend.core import config
from backend.core.db import session
from backend.evaluation import judges
from backend.models import Annotation, BenchmarkRun, DatasetSample, EvaluationResult
from backend.services import annotation
from tests.helpers import bench, make_tasks, make_version


def anns(execution_id):
    with session() as s:
        return [(a.rubric_id, a.judge_version) for a in annotation.annotations(s, execution_id)]


# ------------------------------------------------------------------ F4
def test_draft_rubric_is_not_used_until_approved(client):
    tid = make_tasks("Generate a 6-second 16:9 video of a woman cooking in a kitchen, take r4.")[0]
    v1 = client.get(f"/api/tasks/{tid}/rubric").json()
    crit = [dict(v1["criteria"][0], description="only one criterion", weight=100)]
    draft = client.put(f"/api/rubrics/{v1['id']}", json={"criteria": crit, "editor": "e"}).json()
    assert draft["status"] == "draft" and draft["version"] == 2

    eid = client.post(f"/api/tasks/{tid}/execute", json={"agent": "mock-video-agent@2.0"}).json()["execution_id"]
    assert anns(eid)[-1][0] == v1["id"]
    assert client.post(f"/api/executions/{eid}/evaluate", json={"rubric_id": draft["id"]}).status_code == 409
    vid = make_version("jv-r4", [tid])
    with session() as s:
        assert s.scalars(select(DatasetSample.rubric_id).where(DatasetSample.version_id == vid)).one() == v1["id"]

    client.post(f"/api/rubrics/{draft['id']}/approve", json={"approver": "a"})
    client.post(f"/api/executions/{eid}/evaluate", json={})
    assert anns(eid)[-1][0] == draft["id"]


# ------------------------------------------------------------------ F7 / §4.1
def test_vlm_version_follows_model_prompt_and_sampling(monkeypatch):
    base = judges.judge_version("real")
    assert base == judges.judge_version("real") and len(base) <= 120
    monkeypatch.setattr(config, "VLM_MODEL", "some-other-vl-model")
    other_model = judges.judge_version("real")
    monkeypatch.setattr(judges, "VLM_PROMPT", judges.VLM_PROMPT + " extra rule")
    other_prompt = judges.judge_version("real")
    monkeypatch.setattr(judges, "SAMPLING", {**judges.SAMPLING, "width": 720})
    other_sampling = judges.judge_version("real")
    assert len({base, other_model, other_prompt, other_sampling}) == 4
    assert judges.judge_version("mock") != base


# ------------------------------------------------------------------ F5
def test_new_judge_version_rescores_and_keeps_old_annotations(client, monkeypatch):
    ids = make_tasks("Generate a 7-second 16:9 video of a man climbing a mountain, take j5.")
    vid = make_version("jv-f5", ids)
    r1 = bench(vid)
    with session() as s:
        eid = s.scalars(select(EvaluationResult.execution_id).where(EvaluationResult.benchmark_run_id == r1)).first()
        v1 = s.get(BenchmarkRun, r1).judge_version
    assert anns(eid) == [(anns(eid)[0][0], v1)]

    r_same = bench(vid)                                           # same versions: annotation reused
    assert len(anns(eid)) == 1

    monkeypatch.setattr(judges, "JUDGE_HEURISTIC", "heuristic-judge-v99")
    r2 = bench(vid)
    with session() as s:
        v2 = s.get(BenchmarkRun, r2).judge_version
    assert v2 != v1 and [a[1] for a in anns(eid)] == [v1, v2]

    cmp = client.get(f"/api/benchmarks/compare?ids={r1},{r2}").json()
    assert any(w["type"] == "judge_version" for w in cmp["warnings"])
    assert client.get(f"/api/benchmarks/compare?ids={r1},{r_same}").json()["warnings"] == []


def test_failed_vlm_scores_are_not_reused():
    ok = Annotation(results=[{"code": "C1", "evidence": "a dog runs"}])
    bad = Annotation(results=[{"code": "C1", "evidence": "VLM judge error: HTTP 500"}])
    assert annotation.reusable(ok) and not annotation.reusable(bad)
