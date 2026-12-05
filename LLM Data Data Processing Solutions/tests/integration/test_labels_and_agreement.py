"""Spec v2 U5 (judges can disagree on real files), U6 (success / failure labels), U11 (failures flow back,
AI vs human agreement §4.5)."""
import pytest
from sqlalchemy import select

from backend.core import config, media
from backend.core.db import session
from backend.evaluation import judges, scoring
from backend.models import Annotation, DatasetSample, DatasetVersion, EvaluationResult, Execution, HumanReview, Rubric
from backend.services import annotation, dataset as ds, llm
from tests.helpers import bench, make_tasks, make_version


@pytest.fixture()
def no_minimum(monkeypatch):
    monkeypatch.setattr(config, "HIDDEN_MIN", 0)
    monkeypatch.setattr(config, "HIDDEN_MIN_FRACTION", 0.0)


def samples(version_id):
    with session() as s:
        return {x.task_id: (x.split, x.sample_type, x.reference_execution_id)
                for x in s.scalars(select(DatasetSample).where(DatasetSample.version_id == version_id))}


def failed_and_passed(run_id):
    with session() as s:
        rs = list(s.scalars(select(EvaluationResult).where(EvaluationResult.benchmark_run_id == run_id)))
        return [r for r in rs if not r.success], [r for r in rs if r.success]


# ------------------------------------------------------------------ U5
CRITERIA = [{"code": "C1", "type": "hard", "verification": "rule:playable", "expected": "", "description": "plays",
             "dimension": "Playable file", "weight": 50, "threshold": 1.0},
            {"code": "C2", "type": "soft", "verification": "vlm:subject", "expected": "a dog", "description": "dog",
             "dimension": "Subject", "weight": 50, "threshold": 0.6}]


def test_vlm_also_checks_the_picture_and_can_conflict_with_the_rule(monkeypatch, clip_factory):
    video = clip_factory(3)
    asked = []

    def vision(prompt, images):
        asked.append(prompt)
        return {"results": [{"code": "C1", "score": 0.0, "confidence": 0.9, "evidence": "frames are corrupted noise"},
                            {"code": "C2", "score": 1.0, "confidence": 0.9, "evidence": "a dog"}]}
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "vision_json", vision)
    vlm = judges.vlm_judge(CRITERIA, video, "succeeded")
    assert {r["code"] for r in vlm} == {"C1", "C2"} and '"C1"' in asked[0]
    rule = judges.rule_judge(CRITERIA, video, [], "succeeded")
    rows, conflicts = scoring.merge(CRITERIA, [rule, vlm])
    assert [c["code"] for c in conflicts] == ["C1"]
    assert rows[0]["judge"] == "rule" and rows[0]["score"] == 1.0             # the rule stays in charge of the score
    assert "judge_conflict" in scoring.review_reasons("exe_x", rows, scoring.score(rows, "succeeded"), conflicts, "", "succeeded")


def test_vlm_is_not_asked_about_other_hard_criteria(monkeypatch, clip_factory):
    crits = [{**CRITERIA[0], "code": "C1", "verification": "rule:duration", "expected": "3"}, CRITERIA[1]]
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "vision_json", lambda p, i: {"results": [{"code": "C2", "score": 1.0, "evidence": "ok"}]})
    assert [r["code"] for r in judges.vlm_judge(crits, clip_factory(3), "succeeded")] == ["C2"]


# ------------------------------------------------------------------ U6
def test_success_and_failure_labels_come_from_the_reference_verdict(client, no_minimum):
    ids = make_tasks("Generate a 7-second 16:9 video of a girl walking in a forest, take u6a.") \
        + make_tasks("Generate a 9-second 9:16 vertical video of a boy swimming in a park, take u6b.")
    vid = make_version("lab-u6", ids)
    assert {t[1] for t in samples(vid).values()} <= {"unlabelled", "difficult", "edge"}    # nothing has run yet
    rid = bench(vid, "av_v1")                       # V1 ignores duration and aspect ratio
    failed, passed = failed_and_passed(rid)
    assert failed
    v2 = client.post(f"/api/benchmarks/{rid}/regressions", json={}).json()
    new = samples(v2["dataset_version_id"])
    assert {new[r.task_id][1] for r in failed} == {"regression"}
    # a human overrules one verdict: the label of a plain reference sample follows the final verdict
    with session() as s:
        d = s.get(DatasetVersion, vid).dataset_id
    r = client.post(f"/api/datasets/{d}/versions", json={"base_version_id": vid, "changelog": "refs"}).json()
    with session() as s:
        smp = s.scalar(select(DatasetSample).where(DatasetSample.version_id == r["id"], DatasetSample.task_id == failed[0].task_id))
        smp.reference_execution_id, smp.sample_type = failed[0].execution_id, "unlabelled"
        s.flush()
        ds.refresh_sample_types(s, s.get(DatasetVersion, r["id"]))
        assert smp.sample_type == "failure"
    client.post(f"/api/reviews/{failed[0].execution_id}",
                json={"reviewer": "alice", "decision": "override", "overrides": [
                    {"code": c["code"], "score": 1.0, "reason": "checked"}
                    for c in client.get(f"/api/executions/{failed[0].execution_id}").json()["annotations"][-1]["results"]]})
    assert samples(r["id"])[failed[0].task_id][1] == "success"


# ------------------------------------------------------------------ U11: failures flow back
def test_failed_benchmark_tasks_become_regression_samples_in_a_new_version(client, no_minimum):
    ids = make_tasks("Generate a 9-second 9:16 vertical video of a cat playing in a kitchen, take reg1.") \
        + make_tasks("Generate a 8-second 9:16 vertical video of a horse running in a desert, take reg2.")
    vid = make_version("lab-reg", ids, hidden=(ids[1],))
    rid = bench(vid, "av_v1")
    failed, _ = failed_and_passed(rid)
    assert len(failed) == 2
    before = samples(vid)
    out = client.post(f"/api/benchmarks/{rid}/regressions", json={}).json()
    assert out["added_as_regression"] == 2 and out["version"] == 2
    after = samples(out["dataset_version_id"])
    assert {t[1] for t in after.values()} == {"regression"} and all(t[2] for t in after.values())
    assert {k: v[0] for k, v in after.items()} == {k: v[0] for k, v in before.items()}       # splits never move
    assert samples(vid) == before                                                             # old version untouched

    other = client.post("/api/datasets", json={"name": "lab-reg-other"}).json()["id"]
    out2 = client.post(f"/api/benchmarks/{rid}/regressions", json={"dataset_id": other, "task_ids": [ids[1]]}).json()
    assert samples(out2["dataset_version_id"])[ids[1]][0] == "hidden"          # hidden here means hidden everywhere
    assert client.post(f"/api/benchmarks/{rid}/regressions", json={"task_ids": ["nope"]}).status_code == 400


def test_new_version_from_a_base_keeps_hidden_samples_without_naming_them(client, no_minimum):
    ids = make_tasks("Generate a 6-second 16:9 video of a robot dancing in an office, take base1.") \
        + make_tasks("Generate a 5-second 16:9 video of a bird flying over a mountain, take base2.")
    vid = make_version("lab-base", [ids[0]], hidden=(ids[0],))
    with session() as s:
        d = s.get(DatasetVersion, vid).dataset_id
    r = client.post(f"/api/datasets/{d}/versions", json={"base_version_id": vid, "add_task_ids": [ids[1]]}).json()
    assert samples(r["id"])[ids[0]][0] == "hidden" and ids[1] in samples(r["id"])
    # the added task can land in the hidden split too, so pick the sample by task in the database, not "the locked one"
    with session() as s:
        sample_id = s.scalar(select(DatasetSample.id).where(DatasetSample.version_id == r["id"],
                                                            DatasetSample.task_id == ids[0]))
    shown = next(x for x in client.get(f"/api/dataset-versions/{r['id']}").json()["samples"] if x["id"] == sample_id)
    assert shown["locked"] and shown["task"]["id"] is None
    r2 = client.post(f"/api/datasets/{d}/versions", json={"base_version_id": r["id"], "remove_sample_ids": [sample_id]}).json()
    assert ids[0] not in samples(r2["id"]) and ids[1] in samples(r2["id"])


# ------------------------------------------------------------------ §4.5
def add_reviewed(tag, mode, ai_success, human_success, reviewer="alice", judge="jv-agree", verdict=None):
    from backend.core.ids import new_id
    tid = make_tasks(f"Generate a 4-second 16:9 video of a dog jumping in a park, take {tag}.")[0]
    with session() as s:
        eid = new_id("exe")
        s.add(Execution(id=eid, task_id=tid, agent_version_id="av_real" if mode == "real" else "av_v2", mode=mode,
                        origin=mode, status="succeeded"))
        rows = [{"code": "C1", "dimension": "Subject", "score": 1.0 if ai_success else 0.0}]
        aid = new_id("ann")
        s.add(Annotation(id=aid, execution_id=eid, rubric_id=s.scalar(select(Rubric.id).where(Rubric.task_id == tid)), judge="x",
                         judge_version=judge, scoring_version="scoring-v1", results=rows, weighted_score=1.0 if ai_success else 0.0,
                         hard_pass=True, success=ai_success, verdict=verdict or ("pass" if ai_success else "fail"), confidence=1.0))
        overrides = [] if ai_success == human_success else [
            {"code": "C1", "from": rows[0]["score"], "to": 1.0 if human_success else 0.0, "reason": "r"}]
        s.add(HumanReview(id=new_id("hr"), execution_id=eid, annotation_id=aid, reviewer=reviewer,
                          decision="override" if overrides else "confirm", overrides=overrides,
                          final_success=human_success, final_score=1.0 if human_success else 0.0))


def test_agreement_is_reported_per_judge_version_and_real_data_only_counts(client, monkeypatch):
    for i, (ai, human) in enumerate([(True, True), (True, True), (True, False), (False, False)]):
        add_reviewed(f"ag{i}", "real", ai, human)
    add_reviewed("ag-seed", "real", True, False, reviewer="seed-reviewer")      # scripts are not human judgement
    add_reviewed("ag-mock", "mock", True, False)
    out = client.get("/api/judge-agreement").json()
    assert out["target"] == config.AGREEMENT_TARGET and out["min_samples"] == config.AGREEMENT_MIN_SAMPLES
    real = next(r for r in out["rows"] if r["judge_version"] == "jv-agree" and r["origin"] == "real")
    assert real["n"] == 4 and real["agreement"] == 0.75 and real["score_diff"]["Subject"] == 0.25
    assert real["conclusive"] is False and real["meets_target"] is None          # fewer than 30: shown, not concluded
    mock = next(r for r in out["rows"] if r["judge_version"] == "jv-agree" and r["origin"] == "mock")
    assert mock["n"] == 1 and mock["conclusive"] is False
    # the AI reached no verdict on this one, so there is nothing for the human to agree or disagree with
    add_reviewed("ag-noverdict", "real", False, True, judge="jv-agree", verdict="needs_review")
    real = next(r for r in client.get("/api/judge-agreement").json()["rows"]
                if r["judge_version"] == "jv-agree" and r["origin"] == "real")
    assert real["n"] == 4 and real["agreement"] == 0.75 and real["no_verdict"] == 1
    monkeypatch.setattr(config, "AGREEMENT_MIN_SAMPLES", 4)
    real = next(r for r in client.get("/api/judge-agreement").json()["rows"]
                if r["judge_version"] == "jv-agree" and r["origin"] == "real")
    assert real["conclusive"] is True and real["meets_target"] is False
