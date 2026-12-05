"""Spec v2 F6 (agent version), U7 (states), U8 (cancel, cost cap), U9 (what is captured), §4.3 (repeat scoring).
Everything runs against tests/fake_wanjing.py: no video agent, no model calls, no cost."""
import time

import pytest
from sqlalchemy import select

from backend.adapters import wanjing
from backend.core import config
from backend.core.db import session
from backend.evaluation import judges
from backend.models import AgentVersion, Annotation, BenchmarkRun, EvaluationResult, Execution, ExecutionEvent
from backend.services import annotation, llm, recovery
from tests.fake_wanjing import FakeWanjing
from tests.helpers import make_tasks, make_version

LIVE_STATES = ("pending", "running")


@pytest.fixture()
def fake(monkeypatch, clip_factory):
    f = FakeWanjing(clip_factory(10, 320, 180, True)).start()
    monkeypatch.setattr(config, "VIDEO_AGENT_URL", f.url)
    monkeypatch.setattr(config, "REAL_POLL_S", 0.05)
    yield f
    f.polls_to_finish = 1          # let anything still running finish before the server goes away
    time.sleep(0.3)
    f.stop()


def wait_for(fn, seconds: float = 20.0):
    end = time.time() + seconds
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError("timed out")


def get(eid: str) -> Execution:
    with session() as s:
        return s.get(Execution, eid)


def task(tag: str) -> str:
    return make_tasks(f"Generate a 10-second 16:9 video of a girl walking in a forest, take {tag}.")[0]


def run_real(client, tid: str, key: str = "wanjing-video-agent@0.2") -> str:
    r = client.post(f"/api/tasks/{tid}/execute", json={"agent": key})
    assert r.status_code == 200, r.text
    return r.json()["execution_id"]               # returned at once, so the run can be followed and cancelled


def finished(eid: str) -> Execution:
    return wait_for(lambda: (e := get(eid)).status not in LIVE_STATES and e)


def evaluated(eid: str) -> list[Annotation]:
    def anns():
        with session() as s:
            return annotation.annotations(s, eid)
    return wait_for(anns)


def agent_key(e: Execution) -> str:
    with session() as s:
        return s.get(AgentVersion, e.agent_version_id).key


# ------------------------------------------------------------------ F6
def test_each_agent_build_gets_its_own_version_and_cache(client, fake):
    tid = task("v1")
    first = finished(run_real(client, tid))
    key1 = agent_key(first)
    assert key1.startswith("wanjing-video-agent@0.1.0+")
    assert first.config["agent_version"]["models"]["video_model"] == "wan3.0-video"

    vid = make_version("ra-f6", [tid])
    body = {"dataset_version_id": vid, "agent": "wanjing-video-agent@0.2", "confirm_real": True}
    r1 = client.post("/api/benchmarks", json=body).json()["id"]
    done = lambda rid: wait_for(lambda: client.get(f"/api/benchmarks/{rid}").json()["status"] == "done")
    done(r1)
    created = fake.created
    r2 = client.post("/api/benchmarks", json=body).json()["id"]
    done(r2)
    assert fake.created == created                       # same build: the execution is reused

    fake.version["models"]["video_model"] = "wan9-video"
    r3 = client.post("/api/benchmarks", json=body).json()["id"]
    done(r3)
    assert fake.created == created + 1                   # new build: runs again
    a, b = (client.get(f"/api/benchmarks/{x}").json()["agent"] for x in (r1, r3))
    assert a["key"] != b["key"] and a["label"] != b["label"]


def test_unknown_version_allows_a_single_run_but_no_benchmark(client, fake):
    fake.version = None
    tid = task("unk")
    e = finished(run_real(client, tid))
    assert agent_key(e) == "wanjing-video-agent@unknown" and e.status in ("succeeded", "needs_review")
    vid = make_version("ra-unk", [tid])
    r = client.post("/api/benchmarks", json={"dataset_version_id": vid, "agent": "wanjing-video-agent@0.2", "confirm_real": True})
    assert r.status_code == 409 and "version" in r.json()["detail"]


def test_real_benchmark_shows_an_estimate_and_needs_confirmation(client, fake):
    vid = make_version("ra-est", [task("est1"), task("est2")])
    r = client.post("/api/benchmarks", json={"dataset_version_id": vid, "agent": "wanjing-video-agent@0.2"})
    assert r.status_code == 400
    est = r.json()["detail"]["estimate"]
    assert est["new_executions"] == 2 and est["total_usd"] > 0 and est["cap_per_execution_usd"] == config.REAL_COST_CAP_USD
    q = f"dataset_version_id={vid}&agent=wanjing-video-agent@0.2"
    assert client.get(f"/api/benchmarks/estimate?{q}").json()["new_executions"] == 2
    assert fake.created == 0


# ------------------------------------------------------------------ U9
def test_real_run_records_artifacts_settings_and_each_event_once(client, fake):
    fake.video_versions = 3
    e = finished(run_real(client, task("u9")))
    d = client.get(f"/api/executions/{e.id}").json()
    kinds = [(a["kind"], a["label"]) for a in d["artifacts"]]
    assert ("video", "Final film") in kinds and ("subtitle", "Subtitles") in kinds
    assert {a["meta"].get("shot") for a in d["artifacts"] if a["kind"] == "image"} == {"S1", "S2"}
    messages = [ev["message"] for ev in d["events"]]
    assert sum("分镜规划" in m for m in messages) == 1 and sum("成片合成" in m for m in messages) == 1
    assert d["config"]["agent_version"]["qa_version"] == "3.1.0" and d["config"]["project_settings"]["aspect"] == "16:9"
    assert d["config"]["project_id"] == d["output"]["project_id"]
    assert d["retry_count"] == 4                     # two shots, two regenerations each


def test_mock_media_inside_the_agent_is_not_counted_as_real_output(client, fake):
    fake.media_mode = "mock"
    e = finished(run_real(client, task("mm")))
    assert e.mode == "real" and e.origin == "mock"


# ------------------------------------------------------------------ U7 / U8
def test_cancel_stops_the_agent_and_the_run_is_not_scored(client, fake):
    fake.polls_to_finish = None
    eid = run_real(client, task("cancel"))
    assert get(eid).status in LIVE_STATES
    wait_for(lambda: (get(eid).config or {}).get("project_id"))
    assert client.post(f"/api/executions/{eid}/evaluate", json={}).status_code == 409
    assert client.post(f"/api/executions/{eid}/cancel").status_code == 200
    e = finished(eid)
    assert e.status == "cancelled" and fake.cancelled == [e.config["project_id"]]
    assert e.config["agent_stopped"] is True
    time.sleep(0.2)
    with session() as s:
        assert annotation.annotations(s, eid) == []
    assert client.post(f"/api/executions/{eid}/cancel").status_code == 409


def test_cost_cap_cancels_and_counts_as_a_failure(client, fake, monkeypatch):
    monkeypatch.setattr(config, "REAL_COST_CAP_USD", 0.5)
    fake.polls_to_finish, fake.video_versions = None, 3
    eid = run_real(client, task("cap"))
    e = finished(eid)
    assert e.status == "cancelled" and e.error["type"] == "cost_cap" and len(fake.cancelled) == 1
    ann = evaluated(eid)[-1]
    assert ann.success is False and ann.failure_category == "Execution"


def test_benchmark_can_be_cancelled_and_keeps_finished_results(client, fake):
    ids = [task("bc1"), task("bc2"), task("bc3")]
    vid = make_version("ra-bc", ids)
    fake.polls_to_finish = 1
    rid = client.post("/api/benchmarks", json={"dataset_version_id": vid, "agent": "wanjing-video-agent@0.2",
                                               "confirm_real": True}).json()["id"]

    def one_done():
        with session() as s:
            n = len(list(s.scalars(select(EvaluationResult).where(EvaluationResult.benchmark_run_id == rid))))
        if n >= 1:
            fake.polls_to_finish = None
        return n >= 1 and fake.created >= 2
    wait_for(one_done)
    assert client.post(f"/api/benchmarks/{rid}/cancel").status_code == 200
    wait_for(lambda: client.get(f"/api/benchmarks/{rid}").json()["status"] == "cancelled")
    d = client.get(f"/api/benchmarks/{rid}").json()
    assert 1 <= len(d["results"]) < 3 and d["metrics"]["tasks"] == len(d["results"])
    assert client.post(f"/api/benchmarks/{rid}/cancel").status_code == 409


def test_agent_upgraded_during_a_benchmark_stops_it(client, fake):
    vid = make_version("ra-up", [task("up1"), task("up2")])
    real_create = fake.create

    def create_then_upgrade(body):
        out = real_create(body)
        fake.version["code"] = "bbbbbbbbbbbb"
        return out
    fake.create = create_then_upgrade
    rid = client.post("/api/benchmarks", json={"dataset_version_id": vid, "agent": "wanjing-video-agent@0.2",
                                               "confirm_real": True}).json()["id"]
    d = wait_for(lambda: (x := client.get(f"/api/benchmarks/{rid}").json())["status"] == "failed" and x)
    assert "version" in d["metrics"]["error"] and fake.created == 1 and len(d["results"]) == 1


def test_needs_review_state_is_set_and_cleared_by_the_human(client, fake):
    eid = run_real(client, task("nr"))
    evaluated(eid)                                      # offline: no VLM, most weight is N/A
    assert get(eid).status == "needs_review"
    assert client.post(f"/api/reviews/{eid}", json={"reviewer": "alice", "decision": "confirm"}).status_code == 200
    assert get(eid).status == "succeeded"


def test_restart_closes_runs_left_open(client, fake):
    fake.polls_to_finish = None
    pid = fake.create({})["id"]
    fake.chat(pid, "x")
    tid = task("restart")
    with session() as s:
        av = s.get(AgentVersion, "av_real")
        s.add(Execution(id="exe_stale_real", task_id=tid, agent_version_id=av.id, mode="real", origin="real",
                        status="running", config={"project_id": pid}))
        s.add(Execution(id="exe_stale_pending", task_id=tid, agent_version_id=av.id, mode="real", origin="real",
                        status="pending"))
    vid = make_version("ra-restart", [tid])
    with session() as s:
        s.add(BenchmarkRun(id="bench_stale", dataset_version_id=vid, agent_version_id="av_v2", rubric_version="r",
                           judge_version="j", status="running"))
    with session() as s:
        recovery.recover(s)
    for eid in ("exe_stale_real", "exe_stale_pending"):
        e = get(eid)
        assert e.status == "failed" and e.error["type"] == "interrupted"
    assert pid in fake.cancelled                         # it must not keep spending money
    with session() as s:
        assert s.get(BenchmarkRun, "bench_stale").status == "failed"


# ------------------------------------------------------------------ §4.3
def test_repeat_scoring_reports_agreement_and_queues_unstable_verdicts(client, fake, monkeypatch):
    eid = run_real(client, task("rs"))
    evaluated(eid)
    assert client.post(f"/api/executions/{eid}/rescore", json={"confirm_paid": True}).status_code == 409   # no VLM offline

    scores = iter([1.0, 1.0, 0.0, 1.0, 1.0])

    def flaky(criteria, video, status):
        s = next(scores)
        return [judges._r(c["code"], s, f"run {s}", 0.9, "vlm", judges.vlm_version()) for c in criteria if c["type"] == "soft"]
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(judges, "vlm_judge", flaky)
    assert client.post(f"/api/executions/{eid}/rescore", json={}).status_code == 400           # costs money: confirm
    before = len(client.get(f"/api/executions/{eid}").json()["annotations"])
    r = client.post(f"/api/executions/{eid}/rescore", json={"confirm_paid": True}).json()
    assert r["n"] == 5 and r["scored"] == 5 and r["agreement"] == 0.8 and r["unstable"] and r["score_std"] > 0
    assert len(client.get(f"/api/executions/{eid}").json()["annotations"]) == before + 5
    item = next(i for i in client.get("/api/reviews?status=open").json() if i["execution_id"] == eid)
    assert "unstable_verdict" in item["reasons"]


def test_live_events_are_visible_while_running(client, fake):
    fake.polls_to_finish = None
    eid = run_real(client, task("live"))
    wait_for(lambda: any("分镜规划" in ev["message"] for ev in client.get(f"/api/executions/{eid}").json()["events"]))
    client.post(f"/api/executions/{eid}/cancel")
    finished(eid)
    with session() as s:
        stored = [x.message for x in s.scalars(select(ExecutionEvent).where(ExecutionEvent.execution_id == eid))]
    assert sum("分镜规划" in m for m in stored) == 1


def test_a_second_server_does_not_recover_over_the_first(tmp_path):
    assert recovery.claim_data_dir(tmp_path / "server.lock") is True
    assert recovery.claim_data_dir(tmp_path / "server.lock") is False


def test_a_cancel_the_agent_ignores_is_reported(client, fake, monkeypatch):
    monkeypatch.setattr(config, "REAL_STOP_WAIT_S", 0.3)
    fake.polls_to_finish = None
    fake.cancel = lambda pid: fake.cancelled.append(pid)          # acknowledges, keeps running
    eid = run_real(client, task("ignore"))
    wait_for(lambda: (get(eid).config or {}).get("project_id"))
    client.post(f"/api/executions/{eid}/cancel")
    e = finished(eid)
    assert e.status == "cancelled" and e.config["agent_stopped"] is False
    assert any("had not stopped" in ev["message"] for ev in client.get(f"/api/executions/{eid}").json()["events"])


def test_production_is_not_started_when_planning_already_passed_the_cap(client, fake, monkeypatch):
    fake.plan_only = True
    monkeypatch.setattr(config, "REAL_COST_CAP_USD", 0.01)
    e = finished(run_real(client, task("plancap")))
    assert e.status == "cancelled" and e.error["type"] == "cost_cap" and fake.actions == []
    fake.actions.clear()
    monkeypatch.setattr(config, "REAL_COST_CAP_USD", 15.0)      # control: under the cap it does start production
    e = finished(run_real(client, task("plancap ok")))
    assert e.status in ("succeeded", "needs_review") and fake.actions == ["run_production"]


def test_real_runs_are_found_by_the_family_name_and_their_steps_link_to_artifacts(client, fake):
    """The build has its own label (REAL·xxxxxx), "REAL" still means all of them; steps link by artifact (U10)."""
    fake.plan_only = False
    e = finished(run_real(client, task("family")))
    d = client.get(f"/api/executions/{e.id}").json()
    label = d["agent"]["label"]
    assert label.startswith("REAL·")
    for wanted in ("REAL", label):
        assert e.id in [r["id"] for r in client.get("/api/executions", params={"agent": wanted}).json()]
    assert e.id not in [r["id"] for r in client.get("/api/executions", params={"agent": "V2"}).json()]
    ids = {a["id"] for a in d["artifacts"]}
    assert d["tool_calls"] and all(set(c["artifact_ids"]) <= ids for c in d["tool_calls"])
    assert any(c["artifact_ids"] for c in d["tool_calls"]), [(c["name"], c["args"], c["result"]) for c in d["tool_calls"]]
