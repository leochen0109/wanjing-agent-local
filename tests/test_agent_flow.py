"""Full Agent-mode run through the REST API with the offline demo brain + mock media."""
import time

from fastapi.testclient import TestClient

from app import store
from app.main import app

c = TestClient(app)


def wait_idle(pid, timeout=120):
    t0 = time.time()
    time.sleep(0.3)
    while c.get(f"/api/projects/{pid}").json()["running"]:
        assert time.time() - t0 < timeout
        time.sleep(0.3)
    return c.get(f"/api/projects/{pid}").json()


def test_one_click_film_and_edit():
    pid = c.post("/api/projects", json={"brief": "雨夜狐仙借伞", "skill": "short_drama"}).json()["id"]
    p = c.get(f"/api/projects/{pid}").json()
    assert p["settings"]["aspect"] == "9:16"           # skill defaults applied
    assert c.post(f"/api/projects/{pid}/chat", json={"text": "雨夜狐仙借伞"}).json()["ok"]
    p = wait_idle(pid)
    tools = [e for e in p["chat"] if e["role"] == "tool"]
    assert [t["status"] for t in tools] == ["done", "done", "done"]
    assert p["script"]["scenes"] and len(p["anchors"]) == 4 and len(p["shots"]) == 3
    assert all(a["image"] for a in p["anchors"])
    assert all(s["keyframe"] and s["video"] for s in p["shots"])
    assert p["output"]["video"] and (store.project_dir(pid) / p["output"]["video"]).exists()
    srt = (store.project_dir(pid) / p["output"]["srt"]).read_text(encoding="utf-8")
    assert "公子，借你一把伞可好？" in srt

    # second turn: conversational edit only re-renders the affected shot, then re-assembles
    c.post(f"/api/projects/{pid}/chat", json={"text": "把第2个镜头改成特写"})
    p = wait_idle(pid)
    s2 = next(s for s in p["shots"] if s["id"] == "S02")
    assert s2["shot_size"] == "特写" and len(s2["history"]) == 2
    assert not p["output"]["stale"]


def test_direct_actions_library_and_shots():
    pid = c.post("/api/projects", json={"brief": "x"}).json()["id"]
    c.post(f"/api/projects/{pid}/chat", json={"text": "x"})
    p = wait_idle(pid)
    aid = p["anchors"][0]["id"]
    # card buttons
    assert c.post(f"/api/projects/{pid}/action", json={"action": "render_keyframes", "ids": ["S01"], "force": True}).json()["ok"]
    p = wait_idle(pid)
    assert p["chat"][-1]["status"] == "done"
    # edit a shot -> output becomes stale
    c.patch(f"/api/projects/{pid}/shots/S01", json={"dialogue": "新台词"})
    assert c.get(f"/api/projects/{pid}").json()["output"]["stale"]
    # insert + delete shots keep ids contiguous
    c.post(f"/api/projects/{pid}/shots", json={"after": "S01", "action": "插入"})
    assert [s["id"] for s in c.get(f"/api/projects/{pid}").json()["shots"]] == ["S01", "S02", "S03", "S04"]
    c.delete(f"/api/projects/{pid}/shots/S02")
    assert len(c.get(f"/api/projects/{pid}").json()["shots"]) == 3
    # asset library round trip (same name -> adopts library look, no duplicate)
    lib = c.post(f"/api/projects/{pid}/anchors/{aid}/library").json()
    a = c.post(f"/api/projects/{pid}/library_import", json={"lib_id": lib["lib_id"]}).json()
    assert a["id"] == aid and a["locked"]
    names = [x["name"] for x in c.get(f"/api/projects/{pid}").json()["anchors"]]
    assert len(names) == len(set(names))


def test_upload_and_meta():
    pid = c.post("/api/projects", json={}).json()["id"]
    r = c.post(f"/api/projects/{pid}/upload", files={"file": ("剧本.txt", "第一场 雨夜".encode("utf-8"), "text/plain")}).json()
    assert r["kind"] == "text" and "雨夜" in r["text"]
    meta = c.get("/api/meta").json()
    assert len(meta["skills"]) >= 9 and len(meta["styles"]) >= 10 and meta["voices"]
    s = c.get("/api/settings").json()
    assert s["_media_effective"] == "mock"
