"""V2 spec (third revision): homepage covers, L1/L2 QA and statuses, calibration, blind V1/V2
comparison, AI music and mixing, persistent runs and task recovery, model routing, service status."""
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import ab, calibration, media, pipeline, qa, runs, settings, store, timing
from app.main import app
from app.tools import covers, model_compare, scan_secrets


def _moving(tmp_path, name="m.mp4", dur=3.0):
    out = tmp_path / name
    media.run(["-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=24:duration={dur}",
               "-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}", "-shortest", "-pix_fmt", "yuv420p", out])
    return out


def _project_with_video(tmp_path, n=2):
    p = store.new_project(title="spec3")
    pid = p["id"]
    d = store.project_dir(pid)
    shots = []
    for i in range(n):
        sid = f"S{i + 1:02d}"
        (d / "videos" / f"{sid}.mp4").write_bytes(_moving(tmp_path, f"{sid}.mp4").read_bytes())
        shots.append({"id": sid, "action": f"镜头{i}", "duration": 3, "video": f"videos/{sid}.mp4", "video_real": True})
    with store.edit(pid) as px:
        px["shots"] = shots
    return pid


# ------------------------------------------------------------------ §3 homepage covers
@pytest.fixture
def cover_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(covers, "COVERS_DIR", tmp_path / "covers")
    monkeypatch.setattr(covers, "MANIFEST", tmp_path / "covers" / "manifest.json")
    monkeypatch.setattr(covers, "CAND_DIR", tmp_path / "cand")
    monkeypatch.setattr(covers, "CAND_FILE", tmp_path / "cand" / "candidates.json")
    return tmp_path


def test_every_skill_has_a_text_free_prompt():
    from app.tools.cover_prompts import PROMPTS, prompt_for
    assert set(PROMPTS) == set(covers.skill_ids()) and len(PROMPTS) == 9
    for sid in PROMPTS:
        assert prompt_for(sid).startswith(PROMPTS[sid])
        assert "招牌" not in PROMPTS[sid].replace("没有任何招牌", "")      # scenes avoid signage


def test_covers_generate_select_and_serve(cover_dirs):
    out = covers.generate(["mv"], n=2)                         # mock mode: placeholders, no API
    assert len(out["made"]) == 2 and out["spent_cny"] == 0
    st = covers.status()
    mv = next(k for k in st["skills"] if k["id"] == "mv")
    assert len(mv["candidates"]) == 2 and mv["cover"] == ""
    entry = covers.select("mv", mv["candidates"][0]["file"], reviewer="Leo")
    f = covers.COVERS_DIR / "mv.webp"
    with Image.open(f) as im:
        assert im.size == (1280, 720) and im.format == "WEBP"
    assert f.stat().st_size <= covers.MAX_BYTES and entry["bytes"] == f.stat().st_size
    assert entry["selected_by"] == "Leo" and len(entry["sha256"]) == 64
    url = covers.cover_url("mv")
    assert url.startswith("/static/assets/covers/mv.webp?v=") and url.endswith(entry["sha256"][:8])
    assert covers.cover_url("news") == ""                      # missing -> card shows the neutral fallback
    with pytest.raises(ValueError):
        covers.select("mv", "nope.png")
    with pytest.raises(ValueError):
        covers.generate(["unknown"])


def test_webp_crop_keeps_16_9_and_size_cap(tmp_path):
    src = tmp_path / "tall.png"
    Image.effect_noise((900, 1400), 90).convert("RGB").save(src)      # noisy = hard to compress
    data, q = covers.to_webp(src)
    p = tmp_path / "o.webp"
    p.write_bytes(data)
    with Image.open(p) as im:
        assert im.size == (1280, 720)
    assert len(data) <= covers.MAX_BYTES or q == 52


def test_meta_and_cover_api(cover_dirs):
    c = TestClient(app)
    covers.generate(["news"], n=1)
    f = covers.candidates()["skills"]["news"][0]["file"]
    assert c.get(f"/covers/candidates/news/{f}").status_code == 200
    assert c.get("/covers/candidates/news/../../settings.json").status_code == 404
    r = c.post("/api/covers/select", json={"skill": "news", "file": f, "reviewer": "Leo"})
    assert r.status_code == 200
    skills = {s["id"]: s for s in c.get("/api/meta").json()["skills"]}
    assert skills["news"]["cover"].startswith("/static/assets/covers/news.webp") and skills["mv"]["cover"] == ""
    assert c.post("/api/covers/generate", json={"skills": ["bad"]}).status_code == 400


def test_home_cards_no_longer_use_gradients():
    js = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")
    assert "COVERS[" not in js and "linear-gradient(135deg" not in js
    assert 'data-skill-id="${s.id}"' in js and "nocover" in js


# ------------------------------------------------------------------ §5 L1 / L2 and statuses
FIRST_OK = {"visual_quality": 90, "prompt_adherence": 90, "semantic_consistency": 90, "temporal_consistency": 90,
            "state_contradiction": False, "severe_defect": False, "issues": []}


def test_clean_clip_passes(monkeypatch, tmp_path):
    monkeypatch.setattr(qa.llm, "vision_json", lambda p, i, model=None: dict(FIRST_OK))
    r = qa.evaluate_shot_video(None, {}, {"id": "S01", "action": "x", "duration": 3}, _moving(tmp_path), check_audio=False)
    assert r["l1_failures"] == [] and r["flags"] == [] and r["passed"] and qa.v2_status_for(r) == qa.PASSED


def test_black_screen_is_an_l1_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(qa.llm, "vision_json", lambda p, i, model=None: dict(FIRST_OK))
    a, b = _moving(tmp_path, "a.mp4", 1.5), tmp_path / "black.mp4"
    media.run(["-f", "lavfi", "-i", "color=black:size=640x360:rate=24:duration=1.2", "-pix_fmt", "yuv420p", b])
    out = tmp_path / "ab.mp4"
    media.run(["-i", a, "-i", b, "-i", a, "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]", "-map", "[v]",
               "-pix_fmt", "yuv420p", out])
    r = qa.evaluate_shot_video(None, {}, {"id": "S02", "action": "x", "duration": 4}, out, check_audio=False)
    assert r["hard_fail"] and any("黑屏" in x for x in r["l1_failures"]) and qa.v2_status_for(r) == qa.FAILED


def test_model_findings_are_flags_not_failures(monkeypatch, tmp_path):
    bad = {**FIRST_OK, "severe_defect": True, "has_text": True, "text_note": "右上角乱码", "issues": ["手指畸形"]}
    monkeypatch.setattr(qa.llm, "vision_json", lambda p, i, model=None: dict(bad))
    r = qa.evaluate_shot_video(None, {}, {"id": "S03", "action": "x", "duration": 3}, _moving(tmp_path), check_audio=False)
    checks = {f["check"] for f in r["flags"]}
    assert {"severe_defect", "text"} <= checks and not r["hard_fail"] and qa.v2_status_for(r) == qa.NEEDS_REVIEW
    monkeypatch.setattr(settings, "load", lambda: {**settings.DEFAULTS, "qa_autofail_checks": ["severe_defect"]})
    r = qa.evaluate_shot_video(None, {}, {"id": "S03", "action": "x", "duration": 3}, _moving(tmp_path, "b.mp4"), check_audio=False)
    assert r["hard_fail"] and qa.v2_status_for(r) == qa.FAILED            # gated in after calibration


def test_speech_similarity(monkeypatch, tmp_path):
    wav = media.silent_wav(tmp_path / "n.wav", 1.0)
    monkeypatch.setattr(timing, "asr_words", lambda *a, **k: {"ok": True, "text": "那晚风很大，爷爷的灯塔熄了。", "model": "m"})
    assert qa.speech_matches(None, wav, "那晚风很大，爷爷的灯塔熄了")["similarity"] == 1.0
    monkeypatch.setattr(timing, "asr_words", lambda *a, **k: {"ok": True, "text": "今天天气不错", "model": "m"})
    assert qa.speech_matches(None, wav, "那晚风很大，爷爷的灯塔熄了")["similarity"] < qa.SPEECH_MIN_SIMILARITY
    monkeypatch.setattr(timing, "asr_words", lambda *a, **k: {"ok": False, "reason": "no key"})
    assert qa.speech_matches(None, wav, "x")["evaluated"] is False


def test_wrong_narration_fails_l1(monkeypatch, tmp_path):
    pid = _project_with_video(tmp_path, 1)
    media.silent_wav(store.project_dir(pid) / "audio" / "n.wav", 1.0)
    with store.edit(pid) as px:
        px["shots"][0].update(narration="海浪拍打礁石", narr_audio="audio/n.wav")
    monkeypatch.setattr(qa.llm, "vision_json", lambda p, i, model=None: dict(FIRST_OK))
    monkeypatch.setattr(timing, "asr_words", lambda *a, **k: {"ok": True, "text": "完全不同的一句话", "model": "m"})
    sh = store.get(pid)["shots"][0]
    r = qa.evaluate_shot_video(pid, store.get(pid), sh, store.abspath(pid, sh["video"]))
    assert any("旁白语音与剧本不符" in x for x in r["l1_failures"]) and r["hard_fail"]


def test_status_migration(tmp_path):
    pid = _project_with_video(tmp_path, 3)
    with store.edit(pid) as px:
        px["shots"][0]["v2_status"] = "QA Passed"
        px["shots"][1]["v2_status"] = "Manual Review"
        px["shots"][2].update(v2_status="Failed", human_review={"decision": "fail"})
    assert pipeline.migrate_statuses(pid) == 3
    assert [s["v2_status"] for s in store.get(pid)["shots"]] == [qa.PASSED, qa.NEEDS_REVIEW, qa.REJECTED]
    assert pipeline.migrate_statuses(pid) == 0                         # idempotent


def test_pick_best_prefers_human_approval_over_score():
    q = lambda s: {"total_score": s, "qa_version": qa.QA_VERSION, "flags": [], "l1_failures": []}  # noqa: E731
    atts = [{"attempt": 1, "qa": q(95)}, {"attempt": 2, "qa": q(80), "human": "approved"}]
    assert qa.pick_best_attempt(atts)["attempt"] == 2
    atts = [{"attempt": 1, "qa": {**q(95), "l1_failures": ["黑屏"]}, "human": "approved"}, {"attempt": 2, "qa": q(70)}]
    assert qa.pick_best_attempt(atts)["attempt"] == 2                    # L1 still comes first


# ------------------------------------------------------------------ §5.5 calibration
@pytest.fixture
def labels_file(tmp_path, monkeypatch):
    monkeypatch.setattr(calibration, "LABELS", tmp_path / "labels.jsonl")
    return tmp_path / "labels.jsonl"


def test_calibration_precision_and_gate(labels_file):
    for i in range(20):
        calibration.add_label(pid="p", sid=f"S{i}", attempt=1, video=f"v{i}", source="review",
                              human="bad" if i < 17 else "ok", qa={"flags": [{"check": "severe_defect"}]})
    calibration.add_label(pid="p", sid="X", attempt=1, video="vx", source="review", human="bad", qa={"flags": []})
    rep = calibration.summarize()
    sd = rep["by_check"]["severe_defect"]
    assert sd["flagged"] == 20 and sd["precision"] == 0.85 and sd["may_autofail"]
    assert "severe_defect" in rep["autofail_recommended"]
    assert any(o["sid"] == "X" for o in rep["overturned"])


def test_latest_label_wins(labels_file):
    calibration.add_label(pid="p", sid="S1", attempt=1, video="v", source="review", human="bad", qa={})
    calibration.add_label(pid="p", sid="S1", attempt=1, video="v", source="review", human="ok", qa={})
    assert [r["human"] for r in calibration.load()] == ["ok"]


def test_review_writes_labels_and_use_candidate(labels_file, tmp_path):
    pid = _project_with_video(tmp_path, 1)
    d = store.project_dir(pid)
    (d / "videos" / "alt.mp4").write_bytes(_moving(tmp_path, "alt.mp4").read_bytes())
    qok = {"total_score": 88, "qa_version": qa.QA_VERSION, "flags": [], "l1_failures": [], "passed": True}
    with store.edit(pid) as px:
        px["shots"][0].update(v2_status=qa.NEEDS_REVIEW, attempts_video=[
            {"attempt": 1, "path": "videos/S01.mp4", "qa": {"total_score": 70, "flags": [{"check": "score"}]}},
            {"attempt": 2, "path": "videos/alt.mp4", "qa": qok}])
    rec = pipeline.use_candidate(pid, "S01", 2, "Leo")
    s = store.get(pid)["shots"][0]
    assert s["video"] == "videos/alt.mp4" and s["v2_status"] == qa.PASSED and rec["decision"] == "select"
    pipeline.human_review(pid, "S01", "fail", reason="嘴不动")
    s = store.get(pid)["shots"][0]
    assert s["attempts_video"][1]["human"] == "rejected" and s["v2_status"] == qa.REJECTED
    assert calibration.load()[-1]["human"] == "bad"
    pipeline.use_candidate(pid, "S01", 1)
    pipeline.use_candidate(pid, "S01", 2)
    assert store.get(pid)["shots"][0]["v2_status"] == qa.REJECTED       # the human verdict sticks to that candidate


# ------------------------------------------------------------------ §8.3 blind comparison
def test_blind_ab(tmp_path, labels_file, monkeypatch):
    monkeypatch.setattr(ab, "REPORT", tmp_path / "report_ab.json")      # never touch the real report
    v1 = _project_with_video(tmp_path, 2)
    v2 = _project_with_video(tmp_path, 2)
    with store.edit(v2) as px:
        px["v1_source_id"] = v1
    st = ab.state(v2)
    assert st["source_project"] == v1 and len(st["items"]) == 2
    it = st["items"][0]
    sides = store.get(v2)["ab"]["sides"]
    assert {it["left"], it["right"]} == {f"/files/{v1}/videos/{it['sid']}.mp4", f"/files/{v2}/videos/{it['sid']}.mp4"}
    v1_is_left = sides[it["sid"]] == "v1_left"
    r = ab.choose(v2, it["sid"], "left", "更清晰")
    assert r["record"]["winner"] == ("v1" if v1_is_left else "v2")
    assert ab.state(v2)["items"][0]["left"] == it["left"]              # sides stay fixed
    rep = tmp_path / "ab_review.json"
    ab.choose(v2, st["items"][1]["sid"], "same")
    ab.export(v2, rep)
    data = json.loads(rep.read_text(encoding="utf-8"))
    assert data["summary"]["complete"] and data["summary"]["answered"] == 2
    with pytest.raises(ValueError):
        ab.choose(v2, it["sid"], "both")
    with pytest.raises(ValueError):
        ab.state(v1)                                                     # no source project


# ------------------------------------------------------------------ §7 music and mixing
def test_duck_expression():
    assert media.duck_expr([]) == "1"
    e = media.duck_expr([(1.0, 2.0), (2.2, 3.0), (10, 11)], duck_db=10)
    assert e.count("clip((t-") == 2 and e.startswith("1-0.6838*")     # first two windows merged


def test_loudnorm_hits_target(tmp_path):
    v = tmp_path / "quiet.mp4"
    media.run(["-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=6", "-f", "lavfi",
               "-i", "sine=frequency=330:duration=6", "-af", "volume=0.05", "-shortest", "-pix_fmt", "yuv420p", v])
    before = media.loudness(v)
    out = media.loudnorm(v, tmp_path / "norm.mp4")
    after = media.loudness(out)
    assert before["lufs"] < -30 and abs(after["lufs"] + 16) <= 1.5 and after["true_peak_db"] <= -0.5
    assert abs(media.stream_duration(out, "v") - media.stream_duration(out, "a")) <= 0.1


def test_music_order_and_fallback(tmp_path, monkeypatch):
    pid = _project_with_video(tmp_path, 1)
    d = store.project_dir(pid) / "render"
    p, kind, note = pipeline._choose_bgm(pid, 10, d, "t1")          # mock mode: never calls the model
    assert kind.startswith("ambient") and "模拟模式" in note and p.exists()

    monkeypatch.setattr(settings, "media_mode", lambda s=None: "real")
    calls = []

    def fake_music(self, prompt, out):
        calls.append(prompt)
        media.run(["-f", "lavfi", "-i", "sine=frequency=220:duration=5", out])
        return out
    monkeypatch.setattr(pipeline.Media, "__init__", lambda self, pid_: (setattr(self, "pid", pid_), setattr(self, "s", settings.load()),
                                                                         setattr(self, "ds", None)) and None)
    monkeypatch.setattr(pipeline.Media, "music", fake_music)
    heard = iter(["", ""])
    monkeypatch.setattr(timing, "asr_words", lambda *a, **k: {"ok": True, "text": next(heard), "model": "asr"})
    p, kind, note = pipeline._choose_bgm(pid, 10, d, "t2")
    assert kind == "ai" and note == "" and len(calls) == 1 and "纯音乐" in calls[0]
    assert store.get(pid)["ai_bgm"]["vocal_check"][0]["ok"] is True
    p2, kind2, _ = pipeline._choose_bgm(pid, 8, d, "t3")              # cached, no new call
    assert kind2 == "ai" and len(calls) == 1

    with store.edit(pid) as px:
        px.pop("ai_bgm")
    monkeypatch.setattr(timing, "asr_words", lambda *a, **k: {"ok": True, "text": "这是一段念出来的提示词", "model": "asr"})
    p, kind, note = pipeline._choose_bgm(pid, 10, d, "t4")
    assert kind.startswith("ambient") and "人声" in note and len(calls) == 3   # retried once, then fell back


def test_uploaded_bgm_wins(tmp_path):
    pid = _project_with_video(tmp_path, 1)
    up = store.project_dir(pid) / "uploads" / "m.wav"
    media.silent_wav(up, 3)
    with store.edit(pid) as px:
        px["bgm"] = "uploads/m.wav"
    _, kind, _ = pipeline._choose_bgm(pid, 10, store.project_dir(pid) / "render", "x")
    assert kind == "uploaded"


# ------------------------------------------------------------------ §10 runs and recovery
def test_run_lifecycle_and_interrupt(tmp_path):
    pid = _project_with_video(tmp_path, 1)
    run = runs.start(pid, "review_shots", "质检", {"ids": None})
    runs.progress(pid, 3, 12, "全量分镜质检")
    runs.mark_done(pid, "review:S01")
    assert runs.get(pid, run["id"])["progress"]["done"] == 3
    assert runs.done_items(pid) == {"review:S01"}
    hit = runs.mark_interrupted_all()
    assert (pid, run["id"]) in hit and runs.get(pid, run["id"])["status"] == runs.INTERRUPTED
    again = runs.start(pid, "review_shots", "质检（继续）", resume_of=run["id"])
    assert again["done_items"] == ["review:S01"]
    runs.finish(pid, again["id"], runs.DONE, result={"ok": 1})
    assert runs.list_runs(pid)[0]["status"] == runs.DONE


def test_request_key_and_recovered_reuse(tmp_path):
    pid = _project_with_video(tmp_path, 1)
    img = store.project_dir(pid) / "keyframes" / "k.png"
    Image.new("RGB", (8, 8)).save(img)
    k1 = runs.request_key(kind="video", prompt="a", image=img, duration=5)
    assert k1 == runs.request_key(kind="video", prompt="a", image=img, duration=5)
    assert k1 != runs.request_key(kind="video", prompt="b", image=img, duration=5)
    out = store.project_dir(pid) / "videos" / "rec.mp4"
    runs.task_submitted(pid, task_id="t1", kind="video", model="wan2.7-i2v", out=out, key=k1, est_cost=1.75)

    class FakeDS:
        def fetch_result(self, tid, kind, path, model=""):
            Path(path).write_bytes(b"x" * 5000)
            return Path(path)
    res = runs.recover_tasks(pid, ds_factory=FakeDS)
    assert res[0]["status"] == "recovered" and not store.get(pid).get("pending_tasks")
    assert store.get(pid)["cost"]["spent_cny"] == pytest.approx(1.75)
    assert runs.take_recovered(pid, k1) == out and runs.take_recovered(pid, k1) is None


def test_lost_task_is_recorded(tmp_path):
    pid = _project_with_video(tmp_path, 1)
    runs.task_submitted(pid, task_id="t2", kind="image", model="m", out=store.project_dir(pid) / "x.png", key="k", est_cost=0.2)

    class Boom:
        def fetch_result(self, *a, **k):
            raise RuntimeError("expired")
    assert runs.recover_tasks(pid, ds_factory=Boom)[0]["status"] == "lost"
    assert store.get(pid)["lost_tasks"][0]["task_id"] == "t2"


def test_resume_review_only_does_what_is_left(tmp_path, monkeypatch):
    pid = _project_with_video(tmp_path, 3)
    run = runs.start(pid, "review_shots", "质检", {})
    runs.mark_done(pid, "review:S01")
    runs.finish(pid, run["id"], runs.INTERRUPTED)
    seen = {}
    monkeypatch.setattr(pipeline, "review_all_shots", lambda p, ids=None, **k: seen.setdefault("ids", ids) and {"checked": len(ids)})
    c = TestClient(app)
    r = c.post(f"/api/projects/{pid}/runs/{run['id']}/resume")
    assert r.status_code == 200
    for _ in range(50):
        if "ids" in seen and not store.runtime(pid).get("running"):
            break
        time.sleep(0.1)
    assert seen["ids"] == ["S02", "S03"]
    new = runs.list_runs(pid)[0]
    assert new["resume_of"] == run["id"] and new["kind"] == "review_shots"
    assert c.post(f"/api/projects/{pid}/runs/{new['id']}/resume").status_code == 400


# ------------------------------------------------------------------ §11 routing and comparison
def test_shot_types_and_routes(monkeypatch):
    portrait = {"shot_size": "特写", "characters": ["小禾"], "action": "她微笑"}
    scenic = {"shot_size": "大远景", "characters": [], "action": "海面"}
    state = {"shot_size": "远景", "action": "灯塔骤然熄灭", "narration": "灯塔熄了"}
    assert pipeline.shot_type(portrait) == "portrait" and pipeline.shot_type(scenic) == "scenic"
    assert pipeline.shot_type(state) == "state_change"
    s = {**settings.DEFAULTS, "video_model_routes": {"scenic": "wan3.0-video"}}
    assert pipeline.route_model(scenic, mode="i2v", s=s) == "wan3.0-video"
    assert pipeline.route_model(portrait, mode="i2v", s=s) is None
    assert pipeline.route_model(scenic, mode="i2v", audio="a.wav", s=s) is None          # lip-sync keeps wan2.7
    assert pipeline.route_model(scenic, mode="i2v", last_image="e.png", s=s) is None


def test_model_compare_blind_and_apply(tmp_path, monkeypatch):
    monkeypatch.setattr(model_compare, "BASE", tmp_path / "mc")
    saved = {}
    monkeypatch.setattr(settings, "save", lambda patch: saved.update(patch))
    r = {"run_id": "r1", "items": [
        {"type": "scenic", "shot": "S12", "left_model": "wan3.0-video",
         "clips": {"wan3.0-video": {"ok": True, "file": "a.mp4"}, "wan2.7-i2v": {"ok": True, "file": "b.mp4"}}},
        {"type": "portrait", "shot": "S10", "left_model": "wan2.7-i2v",
         "clips": {"wan3.0-video": {"ok": False}, "wan2.7-i2v": {"ok": True, "file": "c.mp4"}}}], "choices": {}}
    model_compare._write(tmp_path / "mc" / "r1" / "results.json", r)
    view = model_compare.blind_view(r)
    assert "wan" not in json.dumps(view) and view[1]["right"] == ""
    assert model_compare.choose("r1", "scenic", "left")["winner"] == "wan3.0-video"
    assert model_compare.choose("r1", "portrait", "left")["winner"] == "wan2.7-i2v"
    assert model_compare.apply_routes("r1") == {"scenic": "wan3.0-video"}
    assert saved["video_model_routes"] == {"scenic": "wan3.0-video"}


# ------------------------------------------------------------------ §10 config, secrets, service
def test_model_warnings_and_defaults():
    assert "qwen-vl-max" not in settings.DEFAULTS["vl_fallback_models"]
    assert settings.model_warnings({**settings.DEFAULTS}) == []
    w = settings.model_warnings({**settings.DEFAULTS, "vl_model": "qwen-vl-max"})
    assert w and "qwen-vl-max" in w[0]


def test_secret_scan(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "load", lambda: {**settings.DEFAULTS, "dashscope_api_key": "sk-abcdefghijklmnopqrstuvwxyz123456"})
    clean = tmp_path / "clean.json"
    clean.write_text('{"a": "****3456"}')
    assert scan_secrets.scan([clean]) == []
    leak = tmp_path / "log.txt"
    leak.write_text("error with sk-abcdefghijklmnopqrstuvwxyz123456 inside")
    other = tmp_path / "r.md"
    other.write_text("token sk-ZZZZZZZZZZZZZZZZZZZZZZZZZ")
    kinds = {h["kind"] for h in scan_secrets.scan([tmp_path])}
    assert kinds == {"configured key", "key-shaped string"}
    assert "abcdef" not in json.dumps(scan_secrets.scan([tmp_path]))   # findings never echo the key


def test_service_status_and_stop_guard(tmp_path, monkeypatch):
    c = TestClient(app)
    st = c.get("/api/service").json()
    assert st["uptime_s"] >= 0 and "today_spend_cny" in st and isinstance(st["active"], list)
    assert c.post("/api/service/stop", json={"dry_run": True}).json()["dry_run"] is True
    pid = _project_with_video(tmp_path, 1)
    store.runtime(pid)["running"] = True
    try:
        assert c.post("/api/service/stop", json={}).status_code == 409
    finally:
        store.runtime(pid)["running"] = False


def test_project_api_includes_runs_and_candidates(tmp_path):
    pid = _project_with_video(tmp_path, 1)
    runs.start(pid, "assemble", "合成")
    c = TestClient(app)
    body = c.get(f"/api/projects/{pid}").json()
    assert body["runs"][0]["kind"] == "assemble"
    assert c.post(f"/api/projects/{pid}/shots/S01/use_candidate", json={"attempt": 9}).status_code == 400
    assert c.patch(f"/api/projects/{pid}/meta", json={"source_project": "nope"}).status_code == 404


def test_meta_includes_cover_alt(cover_dirs):
    c = TestClient(app)
    skills = c.get("/api/meta").json()["skills"]
    assert len(skills) == 9
    assert all(s.get("cover_alt") and s["name"] in s["cover_alt"] for s in skills)


def test_upload_shot_video_and_qa5_black_screen(tmp_path, monkeypatch):
    pid = _project_with_video(tmp_path, 1)
    a, b = _moving(tmp_path, "qa5_a.mp4", 1.2), tmp_path / "qa5_black.mp4"
    media.run(["-f", "lavfi", "-i", "color=black:size=640x360:rate=24:duration=1.2", "-pix_fmt", "yuv420p", b])
    black = tmp_path / "black_mid.mp4"
    media.run(["-i", a, "-i", b, "-i", a, "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]", "-map", "[v]",
               "-pix_fmt", "yuv420p", black])
    c = TestClient(app)
    r = c.post(f"/api/projects/{pid}/shots/S01/video", files={"file": ("black.mp4", black.read_bytes(), "video/mp4")})
    assert r.status_code == 200
    shot = r.json()
    assert shot["selected_source"] == "upload" and shot["v2_status"] == qa.PENDING
    assert c.post(f"/api/projects/{pid}/shots/S99/video", files={"file": ("b.mp4", b"x", "video/mp4")}).status_code == 404

    monkeypatch.setattr(qa.llm, "vision_json", lambda p, i, model=None: dict(FIRST_OK))
    pipeline.review_all_shots(pid, ["S01"], check_audio=False)
    s_after = store.get(pid)["shots"][0]
    assert s_after["v2_status"] == qa.FAILED
    assert any("黑屏" in x for x in s_after["qa_video"]["l1_failures"])
    q = pipeline.review_queue(pid)
    assert any(it["id"] == "S01" and it["status"] == qa.FAILED for it in q["items"])


def test_assemble_blocks_failed_and_rejected_shots(tmp_path):
    pid = _project_with_video(tmp_path, 2)
    with store.edit(pid) as px:
        px["shots"][0]["v2_status"] = qa.PASSED
        px["shots"][1]["v2_status"] = qa.FAILED
    with pytest.raises(RuntimeError, match="S02"):
        pipeline.assemble(pid)
    with store.edit(pid) as px:
        px["shots"][1]["v2_status"] = qa.REJECTED
    with pytest.raises(RuntimeError, match="S02"):
        pipeline.assemble(pid)


def test_restart_resets_stuck_items_and_resume_skips_done_videos(tmp_path, monkeypatch):
    pid = _project_with_video(tmp_path, 3)
    with store.edit(pid) as px:
        px["shots"][1].update(status={"video": "running"}, v2_status=qa.GENERATING)
    run = runs.start(pid, "render_videos", "生成镜头视频", {"force": True})
    runs.mark_done(pid, "video:S01")
    runs.mark_interrupted_all()
    s1 = store.get(pid)["shots"][1]
    assert s1["status"]["video"] == "stale" and s1["v2_status"] == qa.PENDING
    seen = {}
    monkeypatch.setattr(pipeline, "render_videos", lambda p, ids=None, *a, **k: seen.setdefault("ids", ids) and {"rendered": len(ids)})
    c = TestClient(app)
    r = c.post(f"/api/projects/{pid}/runs/{run['id']}/resume")
    assert r.status_code == 200
    for _ in range(50):
        if "ids" in seen and not store.runtime(pid).get("running"):
            break
        time.sleep(0.1)
    assert seen["ids"] == ["S02", "S03"]


def test_run_production_records_cost_run(tmp_path):
    from app.agents.orchestrator import Runner
    pid = _project_with_video(tmp_path, 1)
    with store.edit(pid) as px:
        px["shots"][0]["v2_status"] = qa.PASSED
    Runner(pid).run_production(from_step="assemble")
    cost_runs = store.get(pid).get("cost", {}).get("runs") or []
    assert len(cost_runs) == 1 and cost_runs[0]["label"] == "一键成片" and cost_runs[0]["status"] == "finished"


def test_asr_no_words_means_vocal_free(tmp_path, monkeypatch):
    wav = media.silent_wav(tmp_path / "inst.wav", 1.0)

    class _Resp:
        status_code = 400
        text = '{"code":"CLIENT_ERROR","message":"ASR_RESPONSE_HAVE_NO_WORDS"}'

    monkeypatch.setattr(settings, "load", lambda: {**settings.DEFAULTS, "dashscope_api_key": "sk-testkey1234567890"})
    monkeypatch.setattr(timing.requests, "post", lambda *a, **k: _Resp())
    r = timing.asr_words(None, wav)
    assert r["ok"] is True and r["text"] == "" and r.get("no_speech") is True
