"""Spec §8 demo through the real API: V1 fails with Constraint Violation, V2 succeeds."""
import time

BEACH = "Generate a 10-second cinematic video of a person running on a beach at sunset, with a 16:9 aspect ratio."


def wait(client, rid, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        d = client.get(f"/api/playground/runs/{rid}").json()
        if d["status"] != "running":
            return d
        time.sleep(0.2)
    raise AssertionError("playground run did not finish")


def test_beach_demo(client):
    r = client.post("/api/playground/runs", json={"text": BEACH, "agents": ["mock-video-agent@1.0", "mock-video-agent@2.0"], "use_llm": False})
    assert r.status_code == 200
    d = wait(client, r.json()["id"])
    assert d["status"] == "done" and all(s["status"] == "done" for s in d["stages"])
    parsed = d["stages"][0]["output"]["parsed"]
    assert parsed["duration_s"] == 10 and parsed["aspect_ratio"] == "16:9"
    assert d["stages"][1]["output"]["subcategory"] == "Text-to-Video"
    assert len(d["stages"][3]["output"]["rubric"]["criteria"]) == 7
    rep = {a["label"]: a for a in d["report"]["agents"]}
    assert rep["V1"]["success"] is False and rep["V1"]["failure_category"] == "Constraint Violation"
    assert "Duration" in rep["V1"]["failure_reason"]
    assert rep["V2"]["success"] is True and rep["V2"]["score"] >= 0.70
    assert rep["V1"]["origin"] == rep["V2"]["origin"] == "mock"

    # the trace, the artifact file and the add-to-dataset action all work
    ex = client.get(f"/api/executions/{rep['V2']['execution_id']}").json()
    assert ex["events"] and ex["tool_calls"] and ex["final"]["success"] is True
    vid = next(a for a in ex["artifacts"] if a["kind"] == "video")
    f = client.get(f"/api/artifacts/{vid['id']}/file")
    assert f.status_code == 200 and len(f.content) == vid["bytes"]
    add = client.post(f"/api/playground/runs/{d['id']}/add-to-dataset", json={}).json()
    assert add["dataset_version_id"]


def test_rejects_offline_real_agent_and_empty_text(client):
    assert client.post("/api/playground/runs", json={"text": "", "agents": ["mock-video-agent@1.0"]}).status_code == 400
    r = client.post("/api/playground/runs", json={"text": BEACH, "agents": ["wanjing-video-agent@0.2"]})
    assert r.status_code == 409   # 万镜 Agent is not running in the test environment


def test_requirements_api(client):
    p = client.post("/api/requirements/parse", json={"text": "Make a video of a dog swimming.", "use_llm": False}).json()
    assert set(p["missing_info"]) == {"duration", "aspect_ratio"}
    r = client.post("/api/requirements", json={"text": "Make a 9-second 16:9 video of a robot cooking in a kitchen.", "use_llm": False,
                                                "source": "real", "variants": True}).json()
    assert r["requirement"]["origin"] == "real" and len(r["tasks"]) >= 2
    tid = r["tasks"][0]["id"]
    t = client.get(f"/api/tasks/{tid}").json()
    assert t["rubric"]["criteria"] and t["subtasks"]
    e = client.post(f"/api/tasks/{tid}/execute", json={"agent": "mock-video-agent@2.0"}).json()
    assert client.get(f"/api/executions/{e['execution_id']}").json()["annotations"]
