"""V2 fixes: a claimed state contradiction needs a second judge, lip-sync needs two agreeing judges,
one status mapping everywhere, and repair plans can fix a self-contradictory script or drop a
reference image that shows the opposite state."""
from app import media, pipeline, qa, store


def _clip(tmp_path, name="v.mp4"):
    out = tmp_path / name
    media.run(["-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=3", "-pix_fmt", "yuv420p", out])
    return out


def test_status_mapping():
    assert qa.v2_status_for({"passed": True, "flags": []}) == qa.PASSED
    assert qa.v2_status_for({"passed": False, "needs_review": True, "flags": [{"check": "score"}]}) == qa.NEEDS_REVIEW
    assert qa.v2_status_for({"passed": False, "hard_fail": True, "total_score": 90}) == qa.FAILED
    assert qa.v2_status_for({"passed": False, "hard_fail": True}, budget_stopped=True) == qa.NEEDS_REVIEW
    assert qa.v2_status_for({"passed": True}, budget_stopped=True) == qa.NEEDS_REVIEW
    assert qa.v2_status_for({"total_score": 70}) == qa.NEEDS_REVIEW          # pre-flag results fall back to the score
    assert qa.v2_status_for({"total_score": 50}) == qa.FAILED
    assert qa.normalize_status("Manual Review") == qa.NEEDS_REVIEW and qa.normalize_status("QA Passed (Human)") == qa.APPROVED


FIRST = {"visual_quality": 90, "prompt_adherence": 88, "semantic_consistency": 30, "character_consistency": None,
         "temporal_consistency": 90, "state_contradiction": True, "severe_defect": False,
         "frame_progression": "末帧灯仍亮", "issues": ["末帧灯仍亮"], "fix_suggestion": ""}


def _patch_judges(monkeypatch, second: dict):
    calls = []

    def fake_vision(prompt, images, model=None):
        calls.append(prompt)
        return dict(second) if "第二位质检评委" in prompt else dict(FIRST)
    monkeypatch.setattr(qa.llm, "vision_json", fake_vision)
    return calls


def test_second_judge_confirms_contradiction(monkeypatch, tmp_path):
    calls = _patch_judges(monkeypatch, {"verdict": "contradiction", "script_conflict": False})
    shot = {"id": "S01", "action": "光束旋转后熄灭", "narration": "灯塔熄了", "duration": 3}
    r = qa.evaluate_shot_video(None, {}, shot, _clip(tmp_path), check_audio=False)
    assert len(calls) == 3          # first judge + two confirming models (V2.2)
    assert r["hard_fail"] is True and r["state_contradiction"] is True
    assert qa.v2_status_for(r) == qa.FAILED


def test_second_judge_disagrees_goes_to_manual_review(monkeypatch, tmp_path):
    _patch_judges(monkeypatch, {"verdict": "consistent", "script_conflict": False})
    shot = {"id": "S08", "action": "光柱扫过渔船", "narration": "", "duration": 3}
    r = qa.evaluate_shot_video(None, {}, shot, _clip(tmp_path), check_audio=False)
    assert r["hard_fail"] is False and r["state_contradiction"] is False and r["needs_review"] is True
    assert qa.v2_status_for(r) == qa.NEEDS_REVIEW


def test_script_conflict_is_reported(monkeypatch, tmp_path):
    _patch_judges(monkeypatch, {"verdict": "contradiction", "script_conflict": True, "conflict_note": "黑暗 vs 闪电"})
    r = qa.evaluate_shot_video(None, {}, {"id": "S01", "action": "熄灭后纯粹黑暗，一道闪电劈开夜空", "duration": 3},
                               _clip(tmp_path), check_audio=False)
    assert r["script_conflict"] is True and any(f["check"] == "script_conflict" for f in r["flags"])


def test_lipsync_needs_two_agreeing_judges(monkeypatch, tmp_path):
    vid = _clip(tmp_path)
    monkeypatch.setattr(qa.settings, "llm_key", lambda s=None: "test-key")

    def run(answers):
        it = iter(answers)
        monkeypatch.setattr(qa, "_omni_video_json", lambda *a, **k: {"lip_sync": next(it)})
        return qa.evaluate_lipsync(None, vid, "我按您教的拧的")["lip_sync"]

    assert run(["good", "good"]) == "Pass"
    assert run(["no_mouth_motion", "poor"]) == "Fail"
    assert run(["no_mouth_motion", "good"]) == "Manual Review"   # the real S10 case: the two models disagreed


def test_plan_extras_revise_script_and_drop_reference(tmp_path):
    p = store.new_project(title="extras")
    pid = p["id"]
    with store.edit(pid) as px:
        px["shots"] = [{"id": "S04", "action": "她看向漆黑的塔顶，最后一道闪电劈下", "duration": 4}]
    anchors = [{"name": "灯塔", "image": "anchors/a.png"}, {"name": "小禾", "image": "anchors/b.png"}]
    refs = [store.abspath(pid, a["image"]) for a in anchors]
    plan = {"revised_action": "她看向漆黑的塔顶，闪电只在开头出现，最后1.5秒保持黑暗", "revision_reason": "黑暗与闪电冲突",
            "exclude_refs": ["灯塔"]}
    a2, r2, shot = pipeline._apply_plan_extras(pid, "S04", plan, anchors, refs)
    assert [a["name"] for a in a2] == ["小禾"] and len(r2) == 1
    assert shot["action"].startswith("她看向漆黑的塔顶，闪电只在开头")
    assert shot["action_v1"] == "她看向漆黑的塔顶，最后一道闪电劈下"
    assert shot["script_revisions"][0]["reason"] == "黑暗与闪电冲突"


def test_rewriter_never_edits_script_without_a_conflict_and_routes_kf2v():
    shot = {"id": "S01", "action": "熄灭", "image_prompt": "a", "video_prompt": "b", "dialogue": "", "_last_mode": "i2v_flf"}
    plan = qa.diagnose_and_rewrite(None, {"anchors": []}, shot, {"state_contradiction": True, "script_conflict": False,
                                                                  "issues": ["末帧仍亮"]}, 2)
    assert plan["revised_action"] == ""
    if plan.get("use_end_frame"):
        assert plan["video_mode"] == "kf2v"
