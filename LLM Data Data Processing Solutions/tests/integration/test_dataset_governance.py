"""Spec v2 F1 (hidden gate), F2 (publish only drafts), F3 (hidden content stays hidden), split-v2."""
import json

import pytest
from sqlalchemy import select

from backend.core import config
from backend.core.db import session
from backend.models import Artifact, DatasetSample, EvaluationResult, Execution, Rubric, Task
from backend.services import dataset as ds
from tests.helpers import bench, make_tasks, make_version


@pytest.fixture()
def no_minimum(monkeypatch):
    monkeypatch.setattr(config, "HIDDEN_MIN", 0)
    monkeypatch.setattr(config, "HIDDEN_MIN_FRACTION", 0.0)


def execution_of(task_id: str) -> str:
    with session() as s:
        return s.scalars(select(Execution.id).where(Execution.task_id == task_id)).first()


# ------------------------------------------------------------------ F1
def test_freeze_needs_reference_and_human_review_for_every_hidden_sample(client, no_minimum):
    a = make_tasks("Generate a 7-second 16:9 video of a girl walking in a forest, take f1a.")[0]
    b = make_tasks("Generate a 6-second 16:9 video of a boy swimming in a park, take f1b.")[0]
    c = make_tasks("Generate a 5-second 16:9 video of a car driving in the desert, take f1c.")[0]
    vid = make_version("gov-f1", [a, b, c], hidden=(a, b))

    r = client.post(f"/api/dataset-versions/{vid}/freeze", json={"approver": "alice"})
    assert r.status_code == 409
    problems = r.json()["detail"]["problems"]
    assert {p["task_id"] for p in problems} == {a, b}
    assert all(p["problem"] == "no_reference_execution" for p in problems)

    prep = client.post(f"/api/dataset-versions/{vid}/hidden-review/prepare", json={}).json()
    assert all(p["problem"] == "no_reference_execution" for p in prep["samples"])   # nothing has run yet
    bench(vid)
    prep = client.post(f"/api/dataset-versions/{vid}/hidden-review/prepare", json={}).json()
    refs = {p["task_id"]: p["reference_execution_id"] for p in prep["samples"]}
    assert set(refs) == {a, b} and all(refs.values())
    assert all(p["problem"] == "not_reviewed" for p in prep["samples"])
    queued = {i["execution_id"]: i for i in client.get("/api/reviews?status=open").json()}
    assert all("hidden_set_gate" in queued[e]["reasons"] for e in refs.values())
    assert client.post(f"/api/dataset-versions/{vid}/freeze", json={"approver": "alice"}).status_code == 409

    for eid in refs.values():
        body = {"reviewer": "alice", "decision": "confirm"}
        assert client.post(f"/api/reviews/{eid}", json=body).status_code == 403   # not opened yet
        assert client.get(f"/api/hidden-review/{eid}?reviewer=alice").status_code == 200
        assert client.post(f"/api/reviews/{eid}", json=body).status_code == 200
    r = client.post(f"/api/dataset-versions/{vid}/freeze", json={"approver": "alice"})
    assert r.status_code == 200 and r.json()["status"] == "frozen"
    log = client.get("/api/access-logs").json()
    assert {(x["actor"], x["action"]) for x in log} >= {("alice", "hidden_open"), ("alice", "hidden_review")}


def test_rejected_reference_blocks_freeze(client, no_minimum):
    a = make_tasks("Generate a 7-second 16:9 video of a robot dancing in an office, take f1r.")[0]
    vid = make_version("gov-f1r", [a], hidden=(a,))
    bench(vid)
    eid = client.post(f"/api/dataset-versions/{vid}/hidden-review/prepare", json={}).json()["samples"][0]["reference_execution_id"]
    client.get(f"/api/hidden-review/{eid}?reviewer=alice")
    client.post(f"/api/reviews/{eid}", json={"reviewer": "alice", "decision": "reject_sample"})
    r = client.post(f"/api/dataset-versions/{vid}/freeze", json={"approver": "alice"})
    assert r.status_code == 409 and r.json()["detail"]["problems"][0]["problem"] == "review_rejected"


# ------------------------------------------------------------------ split-v2 (§4.6)
def test_hidden_minimum_blocks_freeze_and_says_how_many_are_missing(client, monkeypatch):
    monkeypatch.setattr(config, "HIDDEN_MIN", 10)
    monkeypatch.setattr(config, "HIDDEN_MIN_FRACTION", 0.15)
    ids = make_tasks("Generate a 8-second 16:9 video of a cat playing in a kitchen, take m1.")
    vid = make_version("gov-min", ids)
    r = client.post(f"/api/dataset-versions/{vid}/freeze", json={"approver": "alice"})
    assert r.status_code == 409
    gate = r.json()["detail"]["gate"]
    assert gate["hidden"] == 0 and gate["need_more"] == 10 and gate["ok"] is False
    assert client.get(f"/api/dataset-versions/{vid}").json()["hidden_gate"]["ok"] is False


def test_need_more_counts_the_fraction_too(monkeypatch):
    monkeypatch.setattr(config, "HIDDEN_MIN", 10)
    monkeypatch.setattr(config, "HIDDEN_MIN_FRACTION", 0.15)
    assert ds.need_more_hidden(hidden=1, total=34) == 9          # the minimum count dominates
    assert ds.need_more_hidden(hidden=10, total=100) == 6        # (10+6)/(100+6) >= 15%
    assert ds.need_more_hidden(hidden=10, total=40) == 0


def test_new_version_never_moves_an_assigned_split():
    a = make_tasks("Generate a 9-second 16:9 video of a horse galloping across a desert at sunrise, take s1.")[0]
    b = make_tasks("Make a 3-second 1:1 product video of a lipstick rotating in a studio, take s2.")[0]
    vid = make_version("gov-stable", [a], hidden=(a,), publish=False)
    with session() as s:
        from backend.models import Dataset, DatasetVersion
        d = s.get(Dataset, s.get(DatasetVersion, vid).dataset_id)
        v2 = ds.create_version(s, d, [a, b], "add b")
        splits = {x.task_id: x.split for x in s.scalars(select(DatasetSample).where(DatasetSample.version_id == v2.id))}
    assert splits[a] == "hidden"


# ------------------------------------------------------------------ F2
def test_publish_only_accepts_drafts(client, no_minimum):
    ids = make_tasks("Generate a 4-second 16:9 video of a bird flying over a mountain, take f2.")
    vid = make_version("gov-f2", ids, publish=False)
    assert client.post(f"/api/dataset-versions/{vid}/publish").status_code == 200
    assert client.post(f"/api/dataset-versions/{vid}/publish").status_code == 409
    assert client.post(f"/api/dataset-versions/{vid}/freeze", json={"approver": "alice"}).status_code == 200
    assert client.post(f"/api/dataset-versions/{vid}/freeze", json={"approver": "alice"}).status_code == 409
    assert client.post(f"/api/dataset-versions/{vid}/publish").status_code == 409
    assert client.get(f"/api/dataset-versions/{vid}").json()["status"] == "frozen"
    assert client.post(f"/api/dataset-versions/{vid}/freeze", json={"approver": "", "unfreeze": True}).status_code == 400
    r = client.post(f"/api/dataset-versions/{vid}/freeze", json={"approver": "bob", "unfreeze": True})
    assert r.status_code == 200 and r.json()["status"] == "published"


# ------------------------------------------------------------------ F3
def test_hidden_content_cannot_be_read_outside_the_review_entry(client, no_minimum):
    mark = "quokka7"
    ids = make_tasks(f"Generate a 10-second cinematic 16:9 video of a person running past the zzqx-lighthouse beach at sunset, codename {mark}.",
                     variants=True)
    main, sibling = ids[0], ids[1]
    vid = make_version("gov-f3", [main], hidden=(main,))     # siblings share the leakage group, so they hide too
    rid = bench(vid, "av_v1")
    eid = execution_of(main)
    with session() as s:
        req_id = s.get(Task, main).requirement_id
        rub = s.scalars(select(Rubric.id).where(Rubric.task_id == main)).first()
        art = s.scalars(select(Artifact.id).where(Artifact.execution_id == eid)).first()

    reads = ["/api/requirements", "/api/tasks", "/api/tasks?include_hidden=true", f"/api/dataset-versions/{vid}",
             f"/api/dataset-versions/{vid}?include_hidden=true", "/api/reviews", "/api/executions", f"/api/executions/{eid}",
             "/api/overview", "/api/failures", "/api/improvements", f"/api/benchmarks/{rid}",
             f"/api/benchmarks/compare?ids={rid}", "/api/taxonomy", "/api/datasets", "/api/access-logs",
             "/api/playground/runs"]
    for url in reads:
        r = client.get(url)
        assert r.status_code == 200, url
        assert mark not in r.text.lower(), url
        assert "zzqx-lighthouse" not in r.text.lower(), url
    assert client.get(f"/api/tasks?q={mark}").json() == []        # search must not confirm hidden text either

    ev = client.post(f"/api/executions/{eid}/evaluate", json={})
    assert ev.status_code == 200 and "beach" not in ev.text.lower()
    detail = client.get(f"/api/executions/{eid}").json()
    assert detail["hidden"] and detail["output"] == {} and detail["annotations"][-1]["results"][0]["score"] is not None
    assert all(c["args"] == {} and c["result"] == {} for c in detail["tool_calls"])

    for t in (main, sibling):
        assert client.get(f"/api/tasks/{t}").status_code == 403
        assert client.patch(f"/api/tasks/{t}", json={"title": "x"}).status_code == 403
        assert client.get(f"/api/tasks/{t}/rubric").status_code == 403
        assert client.post(f"/api/tasks/{t}/rubric").status_code == 403
        assert client.post(f"/api/tasks/{t}/execute", json={"agent": "mock-video-agent@2.0"}).status_code == 403
    assert client.get(f"/api/rubrics/{rub}").status_code == 403
    assert client.post(f"/api/rubrics/{rub}/approve", json={}).status_code == 403
    assert client.post(f"/api/requirements/{req_id}/generate-tasks", json={}).status_code == 403
    assert client.get(f"/api/artifacts/{art}/file").status_code == 403
    assert client.get(f"/api/artifacts/{art}/file?token=forged").status_code == 403

    # the dedicated entry shows everything, needs a name, and is recorded
    assert client.get(f"/api/hidden-review/{eid}").status_code in (400, 422)
    full = client.get(f"/api/hidden-review/{eid}?reviewer=carol").json()
    assert mark in json.dumps(full, ensure_ascii=False).lower()
    a = next(x for x in full["artifacts"] if x["id"] == art)
    assert client.get(f"/api/artifacts/{art}/file?token={a['access_token']}").status_code == 200
    assert any(x["actor"] == "carol" and x["execution_id"] == eid for x in client.get("/api/access-logs").json())


def test_playground_run_is_masked_once_its_task_is_hidden(client, no_minimum):
    import time
    text = "Generate a 5-second 16:9 video of a dog jumping in a park, codename wombat9."
    run = client.post("/api/playground/runs", json={"text": text, "agents": ["mock-video-agent@2.0"], "use_llm": False}).json()
    for _ in range(300):
        d = client.get(f"/api/playground/runs/{run['id']}").json()
        if d["status"] != "running":
            break
        time.sleep(0.2)
    assert d["status"] == "done"
    make_version("gov-pg", [d["task_id"]], hidden=(d["task_id"],))
    for url in ("/api/playground/runs", f"/api/playground/runs/{run['id']}"):
        assert "wombat9" not in client.get(url).text.lower(), url
