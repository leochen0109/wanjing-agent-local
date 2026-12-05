"""Human review overrides the AI verdict and keeps history (spec §9.2)."""
from backend.core.db import session
from backend.models import AgentVersion
from backend.services import annotation, execution, requirement as req


def make_execution(agent="av_v1", secs=10):
    with session() as s:
        text = f"Generate a {secs}-second 16:9 video of a person walking on a beach."
        t = req.generate_tasks(s, req.create_requirement(s, text, "expert", False), False, False)[0]
        e = execution.execute(s, t, s.get(AgentVersion, agent), context="manual")
        annotation.evaluate(s, e)
        return e.id


def test_override_becomes_final(client):
    eid = make_execution("av_v1")
    before = client.get(f"/api/executions/{eid}").json()
    ann = before["annotations"][-1]
    assert before["final"]["source"] == "ai_annotation"
    overrides = [{"code": r["code"], "score": 1.0} for r in ann["results"]]
    hr = client.post(f"/api/reviews/{eid}", json={"reviewer": "alice", "decision": "override", "overrides": overrides, "notes": "looks right"}).json()
    after = client.get(f"/api/executions/{eid}").json()
    assert after["final"]["source"] == "human_review" and after["final"]["reviewer"] == "alice"
    assert after["final"]["success"] is True and hr["final_score"] == 1.0
    assert len(after["annotations"]) == 1 and after["annotations"][0]["id"] == ann["id"]   # AI annotation kept
    assert client.get("/api/reviews?status=open").json() is not None
    assert all(i["execution_id"] != eid for i in client.get("/api/reviews?status=open").json())


def test_reject_sample_and_confirm(client):
    eid = make_execution("av_v2", secs=7)
    client.post(f"/api/reviews/{eid}", json={"reviewer": "bob", "decision": "confirm"})
    assert client.get(f"/api/executions/{eid}").json()["final"]["decision"] == "confirm"
    client.post(f"/api/reviews/{eid}", json={"reviewer": "bob", "decision": "reject_sample"})
    fin = client.get(f"/api/executions/{eid}").json()
    assert fin["final"]["success"] is False and len(fin["reviews"]) == 2
