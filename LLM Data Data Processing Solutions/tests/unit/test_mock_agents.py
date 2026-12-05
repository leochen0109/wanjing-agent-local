"""Mock Video Agent V1/V2/V3 (spec §5.6): deterministic, labelled, real playable output."""
from pathlib import Path

from backend.adapters.mock_agent import MockVideoAgent
from backend.core import media

TASK = {"id": "t", "title": "beach", "prompt": "beach", "fingerprint": "fp-beach", "difficulty": "medium",
        "parsed": {"subject": "person", "setting": "beach", "action": "running", "style": "cinematic"},
        "constraints": {"duration_s": 10.0, "aspect_ratio": "16:9"}, "deliverables": {}}
VERT = {**TASK, "fingerprint": "fp-vert", "constraints": {"duration_s": 8.0, "aspect_ratio": "9:16"}}


def run(key, task, tmp):
    return MockVideoAgent(key).run(task, {"config_hash": "x"}, Path(tmp), lambda *a: None)


def test_deterministic(tmp_path):
    a, b = run("mock-video-agent@2.0", TASK, tmp_path / "a"), run("mock-video-agent@2.0", TASK, tmp_path / "b")
    assert a.output == b.output and [t["name"] for t in a.tool_calls] == [t["name"] for t in b.tool_calls]
    if a.artifacts:
        assert media.sha256_file(a.artifacts[0]["path"]) == media.sha256_file(b.artifacts[0]["path"])


def test_v1_ignores_duration_v2_follows(tmp_path):
    v1 = run("mock-video-agent@1.0", TASK, tmp_path)
    assert v1.output["manifest"]["duration_s"] == 6.0 and v1.output["manifest"]["mock"] is True
    v2 = run("mock-video-agent@2.0", TASK, tmp_path)
    assert v2.output["manifest"]["duration_s"] == 10.0 and v2.output["manifest"]["aspect_ratio"] == "16:9"


def test_output_is_real_and_watermarked(tmp_path):
    r = run("mock-video-agent@2.0", TASK, tmp_path)
    vid = next(a for a in r.artifacts if a["kind"] == "video")
    info = media.probe(vid["path"])
    assert abs(info["duration_s"] - 10) < 0.2 and (info["width"], info["height"]) == (640, 360)
    assert media.decodable(vid["path"])[0]
    assert vid["label"].startswith("Mock output")


def test_v3_vertical_crop_regression_over_many_tasks(tmp_path):
    wrong = 0
    for i in range(40):
        r = MockVideoAgent("mock-video-agent@2.1").run({**VERT, "fingerprint": f"v{i}"}, {"config_hash": "x"}, tmp_path, lambda *a: None)
        wrong += r.output["manifest"]["aspect_ratio"] == "1:1"
    assert 5 <= wrong <= 25        # ~35% by profile, never 0
