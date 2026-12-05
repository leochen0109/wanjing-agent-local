"""Spec v2 U1 (model-generated tasks), U2 (similarity hints), U3 (draft -> confirmed -> published),
U10 (what the filters and step-to-artifact links need from the API)."""
from sqlalchemy import select

from backend.core import config
from backend.core.db import session
from backend.models import Requirement, Task
from backend.services import llm
from tests.helpers import bench, make_tasks, make_version


def tasks_of(client, requirement_id):
    return client.get(f"/api/tasks?requirement_id={requirement_id}").json()


# ------------------------------------------------------------------ U3
def test_requirement_is_edited_confirmed_then_published(client):
    r = client.post("/api/requirements", json={"text": "Generate a video of a girl walking in a forest, take u3.",
                                               "draft": True, "use_llm": False}).json()
    req = r["requirement"]
    assert req["status"] == "draft" and r["tasks"] == [] and "duration" in req["missing_info"]
    assert client.post(f"/api/requirements/{req['id']}/generate-tasks", json={}).status_code == 409
    assert client.post(f"/api/requirements/{req['id']}/publish", json={}).status_code == 409

    edited = client.patch(f"/api/requirements/{req['id']}", json={"parsed": {"duration_s": 6, "aspect_ratio": "9:16"}}).json()
    assert edited["parsed"]["duration_s"] == 6 and "duration" not in edited["missing_info"]
    assert edited["provenance"]["edited"] == ["aspect_ratio", "duration_s"]
    assert client.patch(f"/api/requirements/{req['id']}", json={"parsed": {"duration_s": "soon"}}).status_code == 400
    assert client.patch(f"/api/requirements/{req['id']}", json={"parsed": {"nonsense": 1}}).status_code == 400

    out = client.post(f"/api/requirements/{req['id']}/confirm", json={"variants": False, "edge_cases": False}).json()
    assert out["requirement"]["status"] == "confirmed" and len(out["tasks"]) == 1
    task = out["tasks"][0]
    assert task["status"] == "draft" and task["constraints"] == {"duration_s": 6, "aspect_ratio": "9:16"}
    assert client.patch(f"/api/requirements/{req['id']}", json={"parsed": {"duration_s": 8}}).status_code == 409
    ds = client.post("/api/datasets", json={"name": "u3-ds"}).json()["id"]
    refused = client.post(f"/api/datasets/{ds}/versions", json={"task_ids": [task["id"]]})
    assert refused.status_code == 409 and "published" in refused.json()["detail"]

    assert client.post(f"/api/requirements/{req['id']}/publish", json={}).json()["status"] == "published"
    assert [t["status"] for t in tasks_of(client, req["id"])] == ["published"]
    assert client.post(f"/api/datasets/{ds}/versions", json={"task_ids": [task["id"]]}).status_code == 200


# ------------------------------------------------------------------ U1
def test_model_generated_tasks_wait_for_a_person(client, monkeypatch):
    r = client.post("/api/requirements", json={"text": "Generate a 7-second 16:9 video of a boy swimming in a park, take u1.",
                                               "use_llm": False, "generate_tasks": False}).json()["requirement"]
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "chat_json", lambda system, user, model=None: {"tasks": [
        {"prompt": "Generate a 7-second 16:9 video of a boy swimming in a lake at night, take u1.", "edge_case": False},
        {"prompt": "Generate a 0.5-second 21:9 video of a boy swimming underwater in heavy rain, take u1.", "edge_case": True},
        {"prompt": "", "edge_case": False}, {"nonsense": True}]})
    out = client.post(f"/api/requirements/{r['id']}/generate-tasks", json={"method": "llm"}).json()
    assert out["method_used"] == "llm"
    made = out["tasks"]
    assert len(made) == 2 and {t["generation_method"] for t in made} == {"llm"} and {t["status"] for t in made} == {"draft"}
    assert sorted(t["origin"] for t in made) == ["edge_case", "synthetic"]            # never counted as real demand
    keep, drop = made
    assert client.patch(f"/api/tasks/{keep['id']}", json={"status": "published"}).json()["status"] == "published"
    assert client.patch(f"/api/tasks/{drop['id']}", json={"status": "rejected"}).json()["status"] == "rejected"
    assert client.patch(f"/api/tasks/{drop['id']}", json={"status": "whatever"}).status_code == 400
    ds = client.post("/api/datasets", json={"name": "u1-ds"}).json()["id"]
    assert client.post(f"/api/datasets/{ds}/versions", json={"task_ids": [drop["id"]]}).status_code == 409


def test_without_a_model_generation_falls_back_to_templates(client):
    r = client.post("/api/requirements", json={"text": "Generate a 9-second 16:9 video of a robot dancing in an office, take u1b.",
                                               "use_llm": False, "generate_tasks": False}).json()["requirement"]
    out = client.post(f"/api/requirements/{r['id']}/generate-tasks", json={"method": "llm"}).json()
    assert out["method_used"] == "template" and out["note"]
    assert out["tasks"] and "llm" not in {t["generation_method"] for t in out["tasks"][1:]}


# ------------------------------------------------------------------ U2
def test_near_duplicates_are_pointed_out_but_hidden_ones_are_not_named(client, monkeypatch):
    monkeypatch.setattr(config, "HIDDEN_MIN", 0)
    monkeypatch.setattr(config, "HIDDEN_MIN_FRACTION", 0.0)
    base = "Generate a 12-second 16:9 documentary video of a red fox crossing a frozen river at dawn, take u2."
    first = make_tasks(base)[0]
    near = base.replace("at dawn", "at dusk")
    parsed = client.post("/api/requirements/parse", json={"text": near, "use_llm": False}).json()
    assert [x["task_id"] for x in parsed["similar"]] == [first] and parsed["similar"][0]["similarity"] >= 0.6
    made = client.post("/api/requirements", json={"text": near, "use_llm": False, "variants": False}).json()
    assert any(x["task_id"] == first for x in made["similar"])
    # once both are in the hidden set, a probe text learns nothing about them
    second = made["tasks"][0]["id"]
    make_version("u2-hidden", [first, second], hidden=(first, second))
    again = client.post("/api/requirements/parse", json={"text": base.replace("at dawn", "at noon"), "use_llm": False}).json()
    assert again["similar"] == []


# ------------------------------------------------------------------ U10
def test_compare_rows_carry_the_filter_fields(client):
    ids = make_tasks("Generate a 6-second 16:9 video of a woman cooking in a kitchen, take u10.")
    rid = bench(make_version("u10", ids))
    row = client.get(f"/api/benchmarks/compare?ids={rid}").json()["tasks"][0]
    assert {"subcategory", "parent_category", "difficulty", "origin"} <= set(row)


def test_trajectory_steps_link_to_the_artifacts_they_produced(client):
    tid = make_tasks("Generate a 5-second 16:9 video of a car driving in the desert, take u10b.")[0]
    eid = client.post(f"/api/tasks/{tid}/execute", json={"agent": "mock-video-agent@2.0"}).json()["execution_id"]
    d = client.get(f"/api/executions/{eid}").json()
    if d["status"] == "succeeded":
        video = next(a["id"] for a in d["artifacts"] if a["kind"] == "video")
        linked = {c["name"]: c["artifact_ids"] for c in d["tool_calls"]}
        assert video in linked["generate_video"] and linked["parse_request"] == []


def test_real_style_steps_link_by_file_and_shot(client, clip_factory):
    from backend.models import AgentVersion, Execution, ToolCall
    from backend.services import execution
    tid = make_tasks("Generate a 4-second 16:9 video of a bird flying over a mountain, take u10c.")[0]
    clip = clip_factory(3)
    with session() as s:
        s.add(Execution(id="exe_link", task_id=tid, agent_version_id="av_real", mode="real", origin="real", status="succeeded"))
        s.flush()
        exe = s.get(Execution, "exe_link")
        film = execution.register_artifact(s, exe, {"kind": "video", "label": "Final film", "path": clip,
                                                    "meta": {"rel": "render/final_01.mp4"}}).id
        kf = execution.register_artifact(s, exe, {"kind": "image", "label": "S02 keyframe", "path": clip + ".png",
                                                  "meta": {"shot": "S02", "rel": "kf/S02_v1.png"}}).id
        s.add(ToolCall(id="tc_a", execution_id="exe_link", seq=1, name="run_production", args={},
                       result={"film": {"video": "render/final_01.mp4"}}, status="ok"))
        s.add(ToolCall(id="tc_b", execution_id="exe_link", seq=2, name="regenerate_shot", args={"shot_id": "S02"},
                       result={"ok": True}, status="ok"))
        s.add(ToolCall(id="tc_c", execution_id="exe_link", seq=3, name="write_script", args={"note": "S020 is not a shot"},
                       result={}, status="ok"))
    calls = {c["id"]: c["artifact_ids"] for c in client.get("/api/executions/exe_link").json()["tool_calls"]}
    assert calls == {"tc_a": [film], "tc_b": [kf], "tc_c": []}
