"""V2.2: the second judge looks where the claimed problem is, narration timing for state-change
shots, QA versions and re-scoring before picking, per-run spending caps, and the manual review loop."""
import pytest
from fastapi.testclient import TestClient

from app import media, pipeline, qa, store, timing
from app.main import app


def _clip(tmp_path, name="v.mp4", dur=4.0):
    """A moving test clip (a still image would correctly fail the L1 freeze check)."""
    out = tmp_path / name
    media.run(["-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=24:duration={dur}", "-pix_fmt", "yuv420p", out])
    return out


# ------------------------------------------------------------------ R2: second judge sampling
def test_claim_scope():
    assert qa.claim_scope("末帧灯仍亮") == "end"
    assert qa.claim_scope("塔顶前半段一直有光，应全程漆黑") == "persistent"
    assert qa.claim_scope("anything", "persistent") == "persistent"
    assert qa.claim_scope("始终亮着", "end") == "end"          # the first judge's own label wins


def test_sample_times_follow_scope():
    end = qa.confirm_sample_times(5.0, "end")
    assert sum(1 for t in end if t >= 5.0 - 1.5) >= 3
    assert end == sorted(end)
    per = qa.confirm_sample_times(5.0, "persistent")
    assert len(per) >= 8 and per[0] < 0.5 and per[-1] > 4.5
    gaps = [b - a for a, b in zip(per, per[1:])]
    assert max(gaps) - min(gaps) < 0.02                       # evenly spread over the clip


def test_persistent_claim_gets_whole_clip_look(monkeypatch, tmp_path):
    seen = {}

    def fake_vision(prompt, images, model=None):
        seen["prompt"], seen["n"] = prompt, len(images)
        return {"verdict": "contradiction", "problem_frames": [1, 2, 3, 99], "script_conflict": False}
    monkeypatch.setattr(qa.llm, "vision_json", fake_vision)
    r = qa.confirm_state_contradiction(None, {"id": "S04", "action": "塔顶漆黑"}, _clip(tmp_path),
                                       "前半段塔顶一直有光", tmp_path / "c", scope="persistent")
    assert r["scope"] == "persistent" and seen["n"] >= 8 and "全程" in seen["prompt"]
    assert r["problem_frames"] == [1, 2, 3] and len(r["problem_times"]) == 3 and r["problem_times"][0] < 1.0


def test_first_judge_scope_is_passed_to_second(monkeypatch, tmp_path):
    first = {"visual_quality": 90, "prompt_adherence": 88, "semantic_consistency": 30, "temporal_consistency": 90,
             "state_contradiction": True, "contradiction_scope": "persistent",
             "contradiction_claim": "前半段灯一直亮", "severe_defect": False, "issues": []}
    prompts = []

    def fake_vision(prompt, images, model=None):
        prompts.append((prompt, len(images)))
        return {"verdict": "contradiction"} if "第二位质检评委" in prompt else dict(first)
    monkeypatch.setattr(qa.llm, "vision_json", fake_vision)
    r = qa.evaluate_shot_video(None, {}, {"id": "S04", "action": "x", "duration": 4}, _clip(tmp_path), check_audio=False)
    assert r["state_confirmation"]["scope"] == "persistent" and prompts[1][1] >= 8
    assert r["hard_fail"] is True and r["qa_version"] == qa.QA_VERSION


# ------------------------------------------------------------------ R3: narration timing
def test_state_word_and_onset():
    assert timing.state_word("那晚风很大，爷爷的灯塔熄了。") == ("熄", "off")
    assert timing.state_word("她点亮了煤油灯") == ("点亮", "on")
    assert timing.state_word("海浪拍打礁石") is None
    words = [{"text": "爷爷", "begin_time": 1320}, {"text": "灯塔", "begin_time": 1680}, {"text": "熄", "begin_time": 2040}]
    assert timing.word_onset(words, "熄") == 2.04
    assert timing.word_onset([{"text": "熄灭", "begin_time": 900}], "灭") == 0.9


def test_find_state_time():
    off = [(i * 0.25, 200.0 if i < 12 else 30.0) for i in range(20)]
    assert timing.find_state_time(off, "off") == 3.0
    flicker = [(i * 0.25, 200.0 if i % 2 else 30.0) for i in range(20)]
    assert timing.find_state_time(flicker, "off") is None          # must stay changed to the end
    lit = [(i * 0.25, 200.0) for i in range(20)]
    assert timing.find_state_time(lit, "off") is None
    on = [(i * 0.25, 20.0 if i < 8 else 180.0) for i in range(20)]
    assert timing.find_state_time(on, "on") == 2.0


def test_plan_fix_cheapest_first():
    p = timing.plan_fix(t_state=3.5, t_speech=2.24, delay=0.2, narr_len=2.3, video_len=5.0, next_shot={"id": "S02"})
    assert p["option"] == "delay_narration" and p["narr_delay"] > 1.4
    p = timing.plan_fix(t_state=4.6, t_speech=1.0, delay=0.2, narr_len=4.0, video_len=5.0, next_shot={"id": "S02"})
    assert p["option"] == "move_to_next" and p["target"] == "S02"
    p = timing.plan_fix(t_state=4.6, t_speech=1.0, delay=0.2, narr_len=4.0, video_len=5.0, next_shot={"id": "S02", "narration": "有"})
    assert p["option"] == "regenerate"


def test_narr_delay_matches_assembler():
    assert timing.default_narr_delay({}) == 0.2
    assert timing.default_narr_delay({"audio": "a.wav", "audio_len": 1.5}) == pytest.approx(1.9)
    assert timing.default_narr_delay({"narr_delay": 1.6}) == 1.6
    assert timing.default_narr_delay({"audio": "a.wav", "audio_len": 2.0, "narr_delay": 0.5}) == pytest.approx(2.4)


def _timing_project(tmp_path, monkeypatch, t_state_box_dark_after=None):
    p = store.new_project(title="timing")
    pid = p["id"]
    pdir = store.project_dir(pid)
    (pdir / "videos").mkdir(exist_ok=True)
    (pdir / "audio").mkdir(exist_ok=True)
    v = _clip(tmp_path, "s01.mp4", 5.0)
    (pdir / "videos" / "S01.mp4").write_bytes(v.read_bytes())
    media.silent_wav(pdir / "audio" / "S01_n.wav", 2.4)
    with store.edit(pid) as px:
        px["shots"] = [
            {"id": "S01", "action": "光束旋转两圈后熄灭", "narration": "那晚风很大，爷爷的灯塔熄了。", "duration": 5,
             "video": "videos/S01.mp4", "narr_audio": "audio/S01_n.wav", "narr_audio_len": 2.4},
            {"id": "S02", "action": "小禾奔跑", "duration": 5},
        ]
    monkeypatch.setattr(timing, "locate_region", lambda *a, **k: {"box": [0.4, 0.0, 0.6, 0.3], "method": "vlm_region"})
    monkeypatch.setattr(timing, "asr_words", lambda *a, **k: {"ok": True, "model": "qwen-audio-3.1-asr-flash",
                                                              "text": "那晚风很大，爷爷的灯塔熄了。",
                                                              "words": [{"text": "那晚风很大爷爷的灯塔", "begin_time": 120},
                                                                        {"text": "熄", "begin_time": 2040}]})
    monkeypatch.setattr(timing, "brightness_series",
                        lambda *a, **k: [(i * 0.25, 200.0 if i < 14 else 20.0) for i in range(20)])   # dark from 3.5 s
    return pid


def test_timing_check_and_delay_fix(tmp_path, monkeypatch):
    pid = _timing_project(tmp_path, monkeypatch)
    out = pipeline.fix_narration_timing(pid, "S01")
    b = out["before"]
    assert b["t_state"] == 3.5 and b["t_speech"] == pytest.approx(2.24) and b["verdict"] == "too_early"
    assert out["applied"]["option"] == "delay_narration"
    a = out["after"]
    assert a["verdict"] == "consistent" and a["t_speech"] >= a["t_state"] - timing.TOLERANCE_S
    s01 = store.get(pid)["shots"][0]
    assert s01["narr_delay"] > 1.4 and s01["timing_fixes"][0]["option"] == "delay_narration"


def test_timing_move_to_next_shot(tmp_path, monkeypatch):
    pid = _timing_project(tmp_path, monkeypatch)
    monkeypatch.setattr(timing, "brightness_series",
                        lambda *a, **k: [(i * 0.25, 200.0 if i < 19 else 20.0) for i in range(20)])   # dark only at 4.75 s
    with store.edit(pid) as px:
        px["shots"][0]["narr_audio_len"] = 4.5
    out = pipeline.fix_narration_timing(pid, "S01")
    assert out["applied"]["option"] == "move_to_next"
    s01, s02 = store.get(pid)["shots"]
    assert not s01.get("narration") and s01["narration_v1"].startswith("那晚")
    assert s02["narration"].startswith("那晚") and s02["narr_audio"] == "audio/S01_n.wav"
    assert s02["script_revisions"][0]["reason"].startswith("从 S01")


def test_timing_conflict_needs_second_look(tmp_path, monkeypatch):
    pid = _timing_project(tmp_path, monkeypatch)
    first = {"visual_quality": 90, "prompt_adherence": 90, "semantic_consistency": 90, "temporal_consistency": 90,
             "state_contradiction": False, "severe_defect": False, "issues": []}

    def fake_vision(prompt, images, model=None):
        if "旁白在" in prompt:
            return {"state_at_speech": "on"}
        return dict(first)
    monkeypatch.setattr(qa.llm, "vision_json", fake_vision)
    shot = store.get(pid)["shots"][0]
    r = qa.evaluate_shot_video(pid, store.get(pid), shot, store.abspath(pid, shot["video"]), check_audio=True)
    assert r["narration_timing"]["verdict"] == "too_early" and r["hard_fail"] is True
    assert any("旁白" in h for h in r["hard_fail_reasons"])
    monkeypatch.setattr(qa.llm, "vision_json", lambda p, i, model=None: {"state_at_speech": "unclear"} if "旁白在" in p else dict(first))
    r = qa.evaluate_shot_video(pid, store.get(pid), shot, store.abspath(pid, shot["video"]), check_audio=True)
    assert r["hard_fail"] is False and r["needs_review"] is True


# ------------------------------------------------------------------ R5: versions and re-scoring
def _q(score, version=qa.QA_VERSION, hard=False, passed=False):
    return {"total_score": score, "qa_version": version, "hard_fail": hard, "passed": passed}


def test_pick_best_compares_current_version_only():
    atts = [{"attempt": 0, "qa": _q(86.5, "old", hard=True)}, {"attempt": 1, "qa": _q(74.2)}, {"attempt": 2, "qa": _q(70)}]
    assert qa.pick_best_attempt(atts)["attempt"] == 1
    legacy = [{"attempt": 0, "qa": {"total_score": 60}}, {"attempt": 1, "qa": {"total_score": 70}}]
    assert qa.pick_best_attempt(legacy)["attempt"] == 1                    # no versions at all: unchanged behaviour


def test_rescore_before_pick(tmp_path, monkeypatch):
    p = store.new_project(title="rescore")
    pid = p["id"]
    pdir = store.project_dir(pid)
    (pdir / "videos").mkdir(exist_ok=True)
    for n in ("a0", "a1"):
        (pdir / "videos" / f"{n}.mp4").write_bytes(_clip(tmp_path, f"{n}.mp4").read_bytes())
    atts = [{"attempt": 0, "source": "V1", "path": "videos/a0.mp4", "qa": {**_q(86.5, "2.1"), "hard_fail": True}},
            {"attempt": 1, "source": "V2-cand-1", "path": "videos/a1.mp4", "qa": _q(74.2)}]
    with store.edit(pid) as px:
        px["shots"] = [{"id": "S08", "action": "x", "duration": 4, "video": "videos/a1.mp4", "attempts_video": atts}]
    monkeypatch.setattr(qa, "evaluate_shot_video", lambda *a, **k: {**_q(86.0, passed=True), "ts": 1})
    out = pipeline.rescore_shot(pid, "S08")
    assert out["rescored"] == [0] and out["selected_source"] == "V1"
    s = store.get(pid)["shots"][0]
    a0 = s["attempts_video"][0]
    assert a0["qa"]["qa_version"] == qa.QA_VERSION and a0["qa_history"][0]["total_score"] == 86.5
    assert s["video"] == "videos/a0.mp4" and s["v2_status"] == qa.PASSED


# ------------------------------------------------------------------ R7: per-run cap
def test_run_cap_on_top_of_project_cap():
    p = store.new_project(title="cap")
    pid = p["id"]
    with store.edit(pid) as px:
        px["cost"] = {"spent_cny": 50.0, "limit_cny": 1000.0, "calls": 0}
    with pytest.raises(qa.BudgetExceededError, match="单次运行上限"):
        with qa.budget_run(pid, 1.0, "test run"):
            qa.record_cost_and_call(pid, 0.9)
            qa.check_budget(pid, 0.2)
    cost = store.get(pid)["cost"]
    assert "run" not in cost and cost["runs"][-1]["status"] == "stopped_by_cap"
    assert cost["runs"][-1]["used_cny"] == pytest.approx(0.9)
    qa.check_budget(pid, 0.2)                    # outside the run only the project cap applies
    with pytest.raises(qa.BudgetExceededError, match="项目预算"):
        qa.check_budget(pid, 1000.0)


# ------------------------------------------------------------------ R6: manual review
def _review_project(tmp_path):
    p = store.new_project(title="review")
    pid = p["id"]
    pdir = store.project_dir(pid)
    (pdir / "videos").mkdir(exist_ok=True)
    for n in ("c0", "c1"):
        (pdir / "videos" / f"{n}.mp4").write_bytes(_clip(tmp_path, f"{n}.mp4").read_bytes())
    atts = [{"attempt": 0, "source": "V1", "path": "videos/c0.mp4", "qa": _q(78)},
            {"attempt": 1, "source": "V2-cand-1", "path": "videos/c1.mp4", "qa": {**_q(76), "needs_review": True,
                                                                                   "review_reasons": ["口型评委意见不一致"]}}]
    with store.edit(pid) as px:
        px["shots"] = [{"id": "S10", "action": "x", "duration": 4, "video": "videos/c1.mp4", "attempts_video": atts,
                        "qa_video": atts[1]["qa"], "v2_status": "Needs Review"},
                       {"id": "S11", "action": "y", "duration": 4, "v2_status": "Passed"}]
    return pid


def test_human_review_pass_keeps_ai_scores(tmp_path):
    pid = _review_project(tmp_path)
    q = pipeline.review_queue(pid)
    assert [i["id"] for i in q["items"]] == ["S10"] and q["items"][0]["reasons"] == ["口型评委意见不一致"]
    with pytest.raises(ValueError):
        pipeline.human_review(pid, "S10", "pass", reason="")
    rec = pipeline.human_review(pid, "S10", "pass", attempt=0, reason="V1 口型自然", reviewer="Leo")
    s = store.get(pid)["shots"][0]
    assert s["v2_status"] == qa.APPROVED and s["video"] == "videos/c0.mp4" and rec["status_before"] == qa.NEEDS_REVIEW
    assert s["attempts_video"][1]["qa"]["total_score"] == 76 and s["review_log"][0]["reviewer"] == "Leo"
    c = pipeline.review_queue(pid)["counts"]
    assert c["approved"] == 1 and c["passed"] == 1 and c["needs_review"] == 0 and c["accepted"] == 2
    assert pipeline._human_locked(s)


def test_human_fail_and_script_issue(tmp_path):
    pid = _review_project(tmp_path)
    pipeline.human_review(pid, "S10", "fail", reason="嘴不动", fix_request="让小禾正对镜头说话")
    s = store.get(pid)["shots"][0]
    assert s["v2_status"] == qa.REJECTED and s["human_fix_request"] == "让小禾正对镜头说话"
    assert pipeline._with_human_request(s, {"issues": ["a"]})["issues"][0].startswith("人工审核要求")
    pipeline.human_review(pid, "S10", "script_issue", reason="剧本要求自相矛盾")
    s = store.get(pid)["shots"][0]
    assert s["v2_status"] == qa.SCRIPT_REVISION and len(s["review_log"]) == 2


def test_review_api(tmp_path):
    pid = _review_project(tmp_path)
    c = TestClient(app)
    r = c.get(f"/api/projects/{pid}/review")
    assert r.status_code == 200 and r.json()["counts"]["needs_review"] == 1
    assert c.post(f"/api/projects/{pid}/shots/S10/review", json={"decision": "pass"}).status_code == 400
    assert c.post(f"/api/projects/{pid}/shots/S99/review", json={"decision": "pass", "reason": "x"}).status_code == 404
    r = c.post(f"/api/projects/{pid}/shots/S10/review", json={"decision": "pass", "attempt": 1, "reason": "可接受", "reviewer": "Leo"})
    assert r.status_code == 200 and r.json()["record"]["status_after"] == qa.HUMAN_PASSED


def test_not_a_state_issue_is_scored_not_hard_failed(monkeypatch, tmp_path):
    first = {"visual_quality": 90, "prompt_adherence": 70, "semantic_consistency": 60, "temporal_consistency": 90,
             "state_contradiction": True, "contradiction_scope": "end", "contradiction_claim": "船的航向偏了",
             "severe_defect": False, "issues": []}
    monkeypatch.setattr(qa.llm, "vision_json",
                        lambda p, i, model=None: {"verdict": "not_state"} if "第二位质检评委" in p else dict(first))
    r = qa.evaluate_shot_video(None, {}, {"id": "S03", "action": "渔船冲向暗礁", "duration": 4}, _clip(tmp_path), check_audio=False)
    assert r["hard_fail"] is False and r["state_confirmation"]["verdict"] == "not_state"
    assert not [f for f in r["flags"] if f["check"] == "state"]          # only the low score is flagged


def test_brightness_measurement_overrides_end_state_judge(tmp_path, monkeypatch):
    pid = _timing_project(tmp_path, monkeypatch)
    with store.edit(pid) as px:
        px["shots"][0]["narr_delay"] = 3.6                      # timing already repaired
    first = {"visual_quality": 90, "prompt_adherence": 90, "semantic_consistency": 30, "temporal_consistency": 90,
             "state_contradiction": True, "contradiction_scope": "end", "contradiction_claim": "末帧灯仍亮",
             "severe_defect": False, "issues": []}
    monkeypatch.setattr(qa.llm, "vision_json",
                        lambda p, i, model=None: {"verdict": "contradiction"} if "第二位质检评委" in p else dict(first))
    shot = store.get(pid)["shots"][0]
    r = qa.evaluate_shot_video(pid, store.get(pid), shot, store.abspath(pid, shot["video"]), check_audio=True)
    assert r["narration_timing"]["verdict"] == "consistent"
    assert r["hard_fail"] is False and r["needs_review"] is True
    assert any("亮度测量" in x for x in r["review_reasons"])


def test_two_confirming_models_must_agree():
    c = qa.combine_confirm_votes
    assert c([{"verdict": "contradiction"}, {"verdict": "contradiction"}])["verdict"] == "contradiction"
    assert c([{"verdict": "contradiction"}, {"verdict": "consistent"}])["verdict"] == "split"
    assert c([{"verdict": "contradiction"}, {"verdict": "unclear", "error": True}])["verdict"] == "split"
    assert c([{"verdict": "not_state"}, {"verdict": "not_explicit"}])["verdict"] == "not_state"
    assert c([{"verdict": "consistent"}, {"verdict": "not_state"}])["verdict"] == "consistent"


def test_inferred_requirement_cannot_confirm(monkeypatch, tmp_path):
    monkeypatch.setattr(qa.llm, "vision_json", lambda p, i, model=None: {"verdict": "contradiction", "requirement_explicit": False})
    r = qa.confirm_state_contradiction(None, {"id": "S11", "action": "晨光洒在灯塔顶部"}, _clip(tmp_path),
                                       "末帧灯仍亮", tmp_path / "c", scope="end")
    assert r["verdict"] == "not_state" and {v["verdict"] for v in r["votes"]} == {"not_explicit"}
