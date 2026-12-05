"""/api/meta says which build is running, so evaluation results can be told apart. No secrets in it."""
import json

from fastapi.testclient import TestClient

from app import settings, version
from app.main import app


def test_meta_reports_the_running_build():
    v = TestClient(app).get("/api/meta").json()["version"]
    assert v["app_version"] and len(v["code"]) == 12 and v["qa_version"]
    assert v["models"]["video_model"] == settings.load()["video_model"]


def test_version_follows_models_and_behaviour_but_holds_no_secrets(monkeypatch, tmp_path):
    # its own settings file: this test writes a fake key and must never touch a real one, however it is run
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")
    before = version.info()
    settings.save({"video_model": "some-other-model", "dashscope_api_key": "sk-test-not-a-real-key-123456",
                   "dashscope_base_url": "https://example.invalid"})
    after = version.info()
    assert after["models"]["video_model"] == "some-other-model" and after != before
    text = json.dumps(after)
    assert "sk-test" not in text and "example.invalid" not in text and "api_key" not in text
