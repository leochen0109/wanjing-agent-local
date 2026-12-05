"""V3 Spec automated tests (M0–M4): quality-first defaults & capability probe, Wan 3.0 fallback,
smart lip-sync & face-visibility routing, TTS emotion instructions, physics guardrails & shot chaining,
QA 3.1 (6 frames, physics_artifact, S05 baseline protection, lipsync calibration), V3 project clone,
ZIP bundle export, and Agent Eval Studio JSONL export bridge."""
import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import calibration, eval_bridge, media, pipeline, qa, settings, store
from app.main import app
from app.providers import dashscope as ds
from app.tools import export_eval, model_compare, probe_models


def _clip(tmp_path: Path, name: str = "c.mp4", dur: float = 3.5) -> Path:
    out = tmp_path / name
    media.run(["-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=24:duration={dur}",
               "-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}", "-shortest", "-pix_fmt", "yuv420p", out])
    return out


# ------------------------------------------------------------------ §2 quality-first defaults & M0 probe
def test_v3_quality_first_defaults_and_probe_recommendation(tmp_path, monkeypatch):
    d = settings.DEFAULTS
    assert d["vl_model"] == "qwen3.6-plus"
    assert d["video_model"] == "wan3.0-video"
    assert d["video_resolution"] == "1080P"
    assert d["tts_model"] == "qwen3-tts-instruct-flash"
    assert d["state_confirm_models"][0] == "qwen3.6-plus"

    models = {
        "qwen3.7-plus": {"available": True},
        "qwen3.6-plus": {"available": True},
        "qwen3-vl-plus": {"available": True},
        "wan2.7-image-pro": {"available": True},
        "wan3.0-video-prime": {"available": True},
        "wan3.0-video": {"available": True},
        "qwen3-tts-instruct-flash": {"available": True},
        "videoretalk": {"available": False},
    }
    rec = probe_models.recommend(models)
    assert rec["video_model"] == "wan3.0-video-prime"
    assert rec["video_fallback_model"] == "wan3.0-video"
    assert rec["vl_model"] == "qwen3.6-plus"
    assert rec["video_resolution"] == "1080P"

    # Dynamic model_warnings reads CAPABILITIES_FILE
    cap_file = tmp_path / "caps.json"
    cap_file.write_text(json.dumps({"models": {"videoretalk": {"available": False}, "wan3.0-video": {"available": True}}}),
                        encoding="utf-8")
    monkeypatch.setattr(settings, "CAPABILITIES_FILE", cap_file)
    w = settings.model_warnings({**settings.DEFAULTS, "lipsync_model": "videoretalk"})
    assert any("videoretalk" in x for x in w)

    c = TestClient(app)
    r = c.get("/api/model_probe").json()
    assert r["report"]["models"]["wan3.0-video"]["available"] is True


# ------------------------------------------------------------------ §3 lip-sync, TTS emotion, physics & chaining
def test_speaker_face_visibility_and_dialogue_strategy():
    close = {"shot_size": "特写", "angle": "平视", "action": "小禾含泪微笑说话"}
    wide = {"shot_size": "大远景", "angle": "平视", "action": "海面远处的灯塔与小船"}
    back = {"shot_size": "中景", "angle": "平视", "action": "旅人背对镜头走向雪山"}
    assert pipeline.speaker_face_visible(close) is True
    assert pipeline.speaker_face_visible(wide) is False
    assert pipeline.speaker_face_visible(back) is False
    assert pipeline.resolve_dialogue_strategy(wide, {"lipsync_strategy": "wan3_drive"}) == "overlay"
    assert pipeline.resolve_dialogue_strategy(back, {"lipsync_strategy": "post_lipsync"}) == "overlay"
    assert pipeline.resolve_dialogue_strategy(close, {"lipsync_strategy": "post_lipsync"}) == "post_lipsync"


def test_physics_negative_and_tts_emotion():
    calm = {"action": "桌上一杯安静的热茶", "movement": "固定"}
    storm = {"action": "小禾冒着暴雨冲进灯塔划燃火柴", "movement": "手持"}
    assert "穿模" not in pipeline.physics_negative(calm, "低清")
    assert "穿模" in pipeline.physics_negative(storm, "低清")

    proj = {"script": {"tone": "悬疑温暖", "scenes": [{"lines": [
        {"type": "dialogue", "speaker": "小禾", "emotion": "焦急哽咽", "text": "快亮起来！"}
    ]}]}}
    shot = {"dialogue": "快亮起来！", "narration": "那晚风很大", "action": "小禾点燃煤油灯"}
    assert "焦急哽咽" in pipeline._tts_instructions(proj, shot, narration=False)
    assert "悬疑温暖" in pipeline._tts_instructions(proj, shot, narration=True)


def test_last_frame_chaining_across_same_scene(tmp_path):
    p = store.new_project(title="chain")
    pid = p["id"]
    d = store.project_dir(pid)
    c1 = _clip(tmp_path, "s1.mp4", 2.0)
    (d / "videos" / "S01.mp4").write_bytes(c1.read_bytes())
    with store.edit(pid) as px:
        px["settings"]["chain_last_frame"] = True
        px["shots"] = [
            {"id": "S01", "scene": "灯塔", "action": "a", "duration": 2, "video": "videos/S01.mp4"},
            {"id": "S02", "scene": "灯塔", "action": "b", "duration": 2},
            {"id": "S03", "scene": "海面", "action": "c", "duration": 2},
        ]
    snap = store.get(pid)
    ref_s2 = pipeline._chained_prev_frame(pid, snap, snap["shots"][1])
    assert ref_s2 is not None and ref_s2.exists()
    assert pipeline._chained_prev_frame(pid, snap, snap["shots"][2]) is None  # different scene


def test_video_model_fallback_and_post_lipsync_payload(tmp_path, monkeypatch):
    # Verify post_lipsync request format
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
            yield b"mp4data"
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass

    def fake_get(url, params=None, headers=None, timeout=None, stream=False):
        if "uploads" in url:
            return Resp(body={"data": {"upload_host": "https://oss.test", "upload_dir": "d"}})
        if "/tasks/" in url:
            return Resp(body={"output": {"task_status": "SUCCEEDED", "video_url": "https://x/lip.mp4"}})
        return Resp()

    def fake_post(url, headers=None, json=None, data=None, files=None, timeout=None):
        calls.append((url, headers, json))
        if url.startswith("https://oss.test"):
            return Resp(204)
        return Resp(body={"output": {"task_id": "t_lip"}})

    monkeypatch.setattr(ds.requests, "get", fake_get)
    monkeypatch.setattr(ds.requests, "post", fake_post)
    monkeypatch.setattr(ds.time, "sleep", lambda s: None)
    v, a, out = tmp_path / "in.mp4", tmp_path / "in.wav", tmp_path / "out.mp4"
    v.write_bytes(b"v"); a.write_bytes(b"a")
    client = ds.DashScope({"dashscope_api_key": "sk-test123456"})
    client.post_lipsync(v, a, out, model="videoretalk")
    lip_call = next(x for x in calls if "image2video/video-synthesis" in x[0])
    assert lip_call[2]["model"] == "videoretalk"
    assert lip_call[2]["input"]["video_url"].startswith("oss://")
    assert lip_call[2]["input"]["audio_url"].startswith("oss://")

    # Verify Media.video falls back from wan3.0-video-prime -> wan3.0-video when prime fails
    p = store.new_project(title="fb")
    pid = p["id"]
    img = tmp_path / "kf.png"
    Image.new("RGB", (64, 64)).save(img)
    monkeypatch.setattr(settings, "load", lambda: {
        **settings.DEFAULTS, "dashscope_api_key": "sk-test123456", "media_mode": "real",
        "video_model": "wan3.0-video-prime", "video_fallback_model": "wan3.0-video",
    })
    tried = []

    def fake_ds_video(self, prompt, out_p, *, model=None, **kw):
        tried.append(model)
        if model == "wan3.0-video-prime":
            raise ds.DashScopeError("prime unavailable", category="Model Unavailable", model=model)
        Path(out_p).parent.mkdir(parents=True, exist_ok=True)
        Path(out_p).write_bytes(b"ok")
        return Path(out_p)

    monkeypatch.setattr(ds.DashScope, "video", fake_ds_video)
    m = pipeline.Media(pid)
    res_p, is_real = m.video("动", store.project_dir(pid) / "videos" / "v.mp4", mode="i2v", image=img,
                             refs=[], audio=None, duration=5, aspect="16:9", negative="", movement="固定")
    assert is_real and res_p.exists() and tried == ["wan3.0-video-prime", "wan3.0-video"]


# ------------------------------------------------------------------ §4 QA 3.1 (6 frames, physics_artifact, S05 guard)
def test_qa_v31_six_frames_physics_flag_and_s05_guard(tmp_path, monkeypatch):
    assert qa.QA_VERSION == "3.1.0"
    vlm_resp = {
        "visual_quality": 88, "prompt_adherence": 88, "semantic_consistency": 90, "temporal_consistency": 82,
        "state_contradiction": False, "physics_artifact": True, "physics_note": "图3手部穿过桌面",
        "severe_defect": False, "issues": ["手部穿模"],
    }
    seen_imgs = []
    monkeypatch.setattr(qa.llm, "vision_json", lambda p, imgs, model=None: seen_imgs.append(len(imgs)) or dict(vlm_resp))
    r = qa.evaluate_shot_video(None, {}, {"id": "S04", "action": "拍桌子", "duration": 4}, _clip(tmp_path), check_audio=False)
    assert seen_imgs == [6] and len(r["sampled_frames"]) == 6
    assert any(f["check"] == "physics_artifact" for f in r["flags"]) and not r["hard_fail"]
    assert qa.v2_status_for(r) == qa.NEEDS_REVIEW

    # Once calibrated into qa_autofail_checks, physics_artifact autofails
    monkeypatch.setattr(settings, "load", lambda: {**settings.DEFAULTS, "qa_autofail_checks": ["physics_artifact"]})
    r2 = qa.evaluate_shot_video(None, {}, {"id": "S04", "action": "拍桌子", "duration": 4}, _clip(tmp_path, "c2.mp4"), check_audio=False)
    assert r2["hard_fail"] is True and qa.v2_status_for(r2) == qa.FAILED

    # S05 regression protection: clean baseline (85) beats marginal retry (87), loses to clear upgrade (90)
    qb = lambda s: {"total_score": s, "qa_version": qa.QA_VERSION, "flags": [], "l1_failures": []}  # noqa: E731
    assert qa.pick_best_attempt([
        {"attempt": 0, "source": "V1", "qa": qb(85)},
        {"attempt": 1, "source": "V2", "qa": qb(87)},
    ])["attempt"] == 0
    assert qa.pick_best_attempt([
        {"attempt": 0, "source": "V1", "qa": qb(85)},
        {"attempt": 1, "source": "V2", "qa": qb(90)},
    ])["attempt"] == 1


def test_calibration_physics_and_lipsync_models(tmp_path, monkeypatch):
    monkeypatch.setattr(calibration, "LABELS", tmp_path / "labels.jsonl")
    for i in range(20):
        calibration.add_label(
            pid="p", sid=f"S{i}", attempt=1, video=f"v{i}", source="review",
            human="bad" if i < 18 else "ok",
            qa={"physics_artifact": True, "flags": [{"check": "physics_artifact"}],
                "audio_check": {"lip_sync_votes": [{"model": "qwen3.5-omni-plus", "lip_sync": "poor" if i < 18 else "good"}]}},
        )
    rep = calibration.summarize()
    assert rep["by_check"]["physics_artifact"]["precision"] == 0.9
    assert "physics_artifact" in rep["autofail_recommended"]
    assert rep["lipsync_models"]["qwen3.5-omni-plus"]["agreement"] == 1.0


# ------------------------------------------------------------------ §5 & §6 V3 clone, ZIP bundle, custom compare & Eval bridge
def test_v3_clone_bundle_zip_and_eval_export(tmp_path, monkeypatch):
    p = store.new_project(brief="故事", skill="warm_story", title="原片")
    pid = p["id"]
    pdir = store.project_dir(pid)
    kf = pdir / "keyframes" / "S01.png"
    Image.new("RGB", (64, 36)).save(kf)
    vid = _clip(tmp_path, "final.mp4", 2.0)
    (pdir / "videos" / "S01.mp4").write_bytes(vid.read_bytes())
    (pdir / "render" / "final.mp4").write_bytes(vid.read_bytes())
    (pdir / "render" / "final.srt").write_text("1\n00:00:00,000 --> 00:00:02,000\n你好\n", encoding="utf-8")
    with store.edit(pid) as px:
        px["script"] = {"title": "原片", "logline": "梗概", "scenes": []}
        px["anchors"] = [{"id": "char_1", "type": "character", "name": "阿婆", "image": ""}]
        px["shots"] = [{
            "id": "S01", "scene": "老屋", "action": "微笑", "duration": 3,
            "keyframe": "keyframes/S01.png", "video": "videos/S01.mp4", "video_real": True,
            "v2_status": qa.PASSED,
            "qa_video": {"qa_version": qa.QA_VERSION, "total_score": 91.0, "l1_failures": [], "flags": []},
            "attempts_video": [{"attempt": 1, "source": "V3", "model": "wan3.0-video", "mode": "i2v",
                                "path": "videos/S01.mp4", "qa": {"qa_version": qa.QA_VERSION, "total_score": 91.0}}],
        }]
        px["output"] = {"video": "render/final.mp4", "srt": "render/final.srt", "duration": 2.0, "stale": False}

    c = TestClient(app)
    # 1. Clone V3
    rc = c.post(f"/api/projects/{pid}/clone", json={"keep_keyframes": True})
    assert rc.status_code == 200
    cid = rc.json()["id"]
    cloned = store.get(cid)
    assert cloned["source_project"] == pid
    assert cloned["shots"][0]["keyframe"] == "keyframes/S01.png"
    assert (store.project_dir(cid) / "keyframes" / "S01.png").exists()
    assert not cloned["shots"][0].get("video") and cloned["shots"][0]["v2_status"] == qa.PENDING

    # 2. Bundle ZIP
    rz = c.get(f"/api/projects/{pid}/bundle.zip")
    assert rz.status_code == 200 and rz.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(rz.content)) as zf:
        names = set(zf.namelist())
        assert {"原片.mp4", "原片.srt", "script.json", "qa_summary.json", "cost_summary.json"} <= names

    # 3. Eval Studio JSONL export (API + CLI)
    rexp = c.post(f"/api/projects/{pid}/export_eval")
    assert rexp.status_code == 200 and rexp.json()["records"] == 1
    dl = c.get(f"/api/projects/{pid}/export_eval.jsonl")
    assert dl.status_code == 200
    row = json.loads(dl.text.strip().splitlines()[0])
    assert row["schema_version"] == "wanjing.eval_export.v1" and row["model"] == "wan3.0-video" and row["in_use"] is True
    cli_out = tmp_path / "custom_eval.jsonl"
    assert export_eval.main([pid, "--out", str(cli_out)]) == 0 and cli_out.exists()

    # 4. Custom model_compare pair (wan3.0-video vs wan3.0-video-prime)
    monkeypatch.setattr(model_compare, "BASE", tmp_path / "mc3")
    saved = {}
    monkeypatch.setattr(settings, "save", lambda patch: saved.update(patch))
    r_mc = {"run_id": "r_prime", "models": ["wan3.0-video", "wan3.0-video-prime"], "resolution": "1080P", "items": [
        {"type": "portrait", "shot": "S07", "left_model": "wan3.0-video-prime",
         "clips": {"wan3.0-video-prime": {"ok": True, "file": "p1.mp4"}, "wan3.0-video": {"ok": True, "file": "p2.mp4"}}},
    ], "choices": {}}
    model_compare._write(tmp_path / "mc3" / "r_prime" / "results.json", r_mc)
    assert model_compare.choose("r_prime", "portrait", "left")["winner"] == "wan3.0-video-prime"
    assert model_compare.apply_routes("r_prime") == {"portrait": "wan3.0-video-prime"}
