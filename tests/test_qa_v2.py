"""Unit tests for V2 Phase 2: 10 error categories, secret redaction, first+last frame
DashScope payloads, 7-dimension QA scoring/hard-fail/N/A normalization, best-candidate
selection, diagnostic prompt mutation, and CNY budget circuit breaker."""
import json
from pathlib import Path
from PIL import Image
import pytest
import requests

from app import media, pipeline, qa, settings, store
from app.providers import dashscope as ds


# ------------------------------------------------------------------ 1. Error taxonomy & secret redaction
def test_ten_error_categories_and_secret_redaction():
    assert len(ds.ERROR_CATEGORIES) == 10
    assert ds.classify_error(status_code=401, api_code="InvalidApiKey") == "Authentication Error"
    assert ds.classify_error(status_code=403, api_code="AccessDenied") == "Authentication Error"
    assert ds.classify_error(status_code=404, message="url error, please check url") == "Invalid Endpoint"
    assert ds.classify_error(status_code=400, api_code="InvalidParameter") == "Invalid Parameters"
    assert ds.classify_error(status_code=403, api_code="Model.AccessDenied", message="Model not open") == "Model Unavailable"
    assert ds.classify_error(status_code=429, api_code="Throttling.RateQuota") == "Rate Limit"
    assert ds.classify_error(exc=requests.Timeout("read timed out")) == "Timeout"
    assert ds.classify_error(exc=requests.ConnectionError("connection reset")) == "Network Error"
    assert ds.classify_error(stage="parse", exc=ValueError("bad json")) == "Response Parsing Error"
    assert ds.classify_error(stage="download", exc=requests.HTTPError("403 expired")) == "Asset Download Error"
    assert ds.classify_error(stage="storage", exc=OSError("disk full")) == "File Storage Error"

    err = ds.DashScopeError("Auth failed for key sk-ws-ABCDEF1234567890secret!", status_code=401)
    assert "sk-ws-" not in str(err)
    assert "[REDACTED_SK]" in str(err)
    assert err.category == "Authentication Error"


# ------------------------------------------------------------------ 2. First+Last frame (FLF) & KF2V payloads
def test_flf_and_kf2v_video_payloads(monkeypatch, tmp_path):
    calls = []

    class Resp:
        def __init__(self, status=200, body=None):
            self.status_code, self._body = status, body or {}
            self.text = json.dumps(self._body)

        def json(self):
            return self._body

        def raise_for_status(self):
            pass

        def iter_content(self, n):
            yield b"mp4bytes"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    def fake_get(url, params=None, headers=None, timeout=None, stream=False):
        if "uploads" in url:
            return Resp(body={"data": {"upload_host": "https://oss.test", "upload_dir": "d"}})
        if "/tasks/" in url:
            return Resp(body={"output": {"task_status": "SUCCEEDED", "video_url": "https://x/v.mp4"}})
        return Resp()

    def fake_post(url, headers=None, json=None, data=None, files=None, timeout=None):
        calls.append((url, headers, json))
        if url.startswith("https://oss.test"):
            return Resp(204)
        return Resp(body={"output": {"task_id": "t_flf"}})

    monkeypatch.setattr(ds.requests, "get", fake_get)
    monkeypatch.setattr(ds.requests, "post", fake_post)
    monkeypatch.setattr(ds.time, "sleep", lambda s: None)

    audit_log = []
    client = ds.DashScope(
        {"dashscope_api_key": "sk-testkey123456", "dashscope_region": "cn", "video_model": "wan2.7-i2v", "video_resolution": "1080P"},
        audit_hook=audit_log.append,
    )
    f1 = tmp_path / "first.png"
    f2 = tmp_path / "last.png"
    Image.new("RGB", (128, 72), (255, 255, 200)).save(f1)
    Image.new("RGB", (128, 72), (10, 10, 15)).save(f2)

    client.video("灯塔光束旋转后熄灭", tmp_path / "s01.mp4", mode="i2v", image=f1, last_image=f2, duration=5)
    url, headers, body = next(c for c in calls if "video-generation/video-synthesis" in c[0])
    assert [m["type"] for m in body["input"]["media"]] == ["first_frame", "last_frame"]
    assert audit_log[-1]["final_status"] == "succeeded" and audit_log[-1]["task_id"] == "t_flf"

    calls.clear()
    client.video("首尾帧回退", tmp_path / "s01_kf.mp4", mode="kf2v", image=f1, last_image=f2, duration=5)
    url2, _, body2 = next(c for c in calls if "image2video/video-synthesis" in c[0])
    assert body2["model"] == "wan2.2-kf2v-flash"
    assert body2["input"]["first_frame_url"].startswith("oss://")
    assert body2["input"]["last_frame_url"].startswith("oss://")


# ------------------------------------------------------------------ 3. QA math, N/A normalization & Hard-Fail override
def test_qa_weighted_score_na_and_hard_fail():
    # Character consistency N/A -> remaining 85% weights renormalized to 100%
    res = qa.compute_weighted_score({
        "visual_quality": 90,
        "prompt_adherence": 85,
        "semantic_consistency": 92,
        "character_consistency": None,
        "temporal_consistency": 88,
        "audio_visual_consistency": 80,
    }, hard_fail=False, threshold=80)
    assert res["passed"] is True
    assert "character_consistency" in res["na_dimensions"]
    assert 87.0 <= res["total_score"] <= 89.5

    # Hard-fail (e.g. S01 lamp still lit when narration says lamp went out) overrides high score!
    res_hard = qa.compute_weighted_score({
        "visual_quality": 95,
        "prompt_adherence": 90,
        "semantic_consistency": 85,
        "character_consistency": 90,
        "temporal_consistency": 90,
        "audio_visual_consistency": 90,
    }, hard_fail=True, threshold=80)
    assert res_hard["total_score"] >= 85
    assert res_hard["passed"] is False and res_hard["hard_fail"] is True


# ------------------------------------------------------------------ 4. Best-candidate selection & retry mutation
def test_pick_best_attempt_prefers_quality_not_latest(tmp_path):
    for name in ("v1.mp4", "c1.mp4", "c2.mp4"):
        (tmp_path / name).write_bytes(b"0" * 5000)

    attempts = [
        {"attempt": 0, "source": "V1", "path": "v1.mp4", "qa": {"total_score": 91.0, "passed": False, "hard_fail": True}},
        {"attempt": 1, "source": "V2-cand-1", "path": "c1.mp4", "qa": {"total_score": 89.5, "passed": True, "hard_fail": False}},
        {"attempt": 2, "source": "V2-cand-2", "path": "c2.mp4", "qa": {"total_score": 76.0, "passed": False, "hard_fail": False}},
    ]
    best = qa.pick_best_attempt(attempts, tmp_path)
    # Must beat V1 (which had hard_fail=True) AND beat c2 (latest, lower score 76.0)
    assert best["source"] == "V2-cand-1"


def test_diagnose_and_rewrite_mutates_prompt_and_respects_dialogue():
    shot_s01 = {"id": "S01", "scene": "灯塔", "action": "光束旋转后熄灭", "image_prompt": "原首帧", "video_prompt": "原视频", "dialogue": ""}
    qa_fail = {"total_score": 62.0, "state_contradiction": True, "issues": ["末尾帧灯仍亮着"], "fix_suggestion": "末帧灯塔熄灭全黑"}
    plan = qa.diagnose_and_rewrite(None, {"anchors": []}, shot_s01, qa_fail, attempt_num=1)
    assert plan["image_prompt"] != "原首帧" or plan["video_prompt"] != "原视频"

    # Shot with dialogue must NEVER enable end_frame (preserves driving_audio lip-sync)
    shot_s10 = {"id": "S10", "scene": "楼梯", "action": "微笑说话", "image_prompt": "p1", "video_prompt": "p2", "dialogue": "我按您教的拧的。"}
    plan_dlg = qa.diagnose_and_rewrite(None, {"anchors": []}, shot_s10, qa_fail, attempt_num=1)
    assert plan_dlg["use_end_frame"] is False and plan_dlg["end_image_prompt"] == ""


# ------------------------------------------------------------------ 5. Budget circuit breaker & multi-frame sampling
def test_budget_circuit_breaker_and_frame_sampling(tmp_path):
    p = store.new_project(title="预算测试")
    pid = p["id"]
    with store.edit(pid) as px:
        px["cost"] = {"spent_cny": 499.0, "limit_cny": 500.0, "calls": 10}

    # 0.5 CNY fits under 500
    qa.check_budget(pid, 0.5)
    qa.record_cost_and_call(pid, 0.5, {"request_type": "image", "error_reason": "leak sk-abc123456789"})
    saved = store.get(pid)
    assert saved["cost"]["spent_cny"] == 499.5
    assert "[REDACTED_SK]" in saved["api_calls"][-1]["error_reason"]

    # Next 3.5 CNY video call must trip BudgetExceededError
    with pytest.raises(qa.BudgetExceededError):
        qa.check_budget(pid, 3.5)

    # Verify sample_frames + detect_glitches work on real generated clip
    img = media.placeholder_image(tmp_path / "f.jpg", "T", "body", (640, 360))
    vid = media.animatic(img, tmp_path / "v.mp4", 3.0, (640, 360), "push")
    frames = media.sample_frames(vid, tmp_path / "frames", count=4)
    assert len(frames) == 4 and all(f.exists() for f in frames)
    gl = media.detect_glitches(vid)
    assert gl["duration"] >= 2.8 and isinstance(gl["black_intervals"], list)
