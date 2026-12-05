"""Checks the DashScope request bodies without network access (requests is monkeypatched)."""
import json

import pytest

from app.providers import dashscope as ds


class Resp:
    def __init__(self, status=200, body=None, content=b""):
        self.status_code, self._body, self.content = status, body or {}, content
        self.text = json.dumps(self._body)

    def json(self):
        return self._body

    def raise_for_status(self):
        pass

    def iter_content(self, n):
        yield b"data"

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


@pytest.fixture
def client(monkeypatch, tmp_path):
    calls = []

    def get(url, params=None, headers=None, timeout=None, stream=False):
        calls.append(("GET", url, params, headers, None))
        if "uploads" in url:
            return Resp(body={"data": {"upload_host": "https://oss.test", "upload_dir": "dir", "policy": "p",
                                       "signature": "s", "oss_access_key_id": "k"}})
        if "/tasks/" in url:
            return Resp(body={"output": {"task_status": "SUCCEEDED", "video_url": "https://x/v.mp4",
                                         "choices": [{"message": {"content": [{"image": "https://x/i.png"}]}}]}})
        return Resp()

    def post(url, headers=None, json=None, data=None, files=None, timeout=None):
        calls.append(("POST", url, None, headers, json))
        if url.startswith("https://oss.test"):
            return Resp(204)
        if "multimodal-generation" in url:
            return Resp(body={"output": {"audio": {"url": "https://x/a.wav"}}})
        return Resp(body={"output": {"task_id": "t1"}})

    monkeypatch.setattr(ds.requests, "get", get)
    monkeypatch.setattr(ds.requests, "post", post)
    monkeypatch.setattr(ds.time, "sleep", lambda s: None)
    c = ds.DashScope({"dashscope_api_key": "sk-x", "dashscope_region": "cn", "image_model": "wan2.7-image-pro",
                      "video_model": "wan2.7-i2v", "r2v_model": "wan2.7-r2v", "tts_model": "qwen3-tts-flash"})
    img = tmp_path / "ref.png"
    img.write_bytes(b"\x89PNG\r\n")
    return c, calls, img, tmp_path


def test_image_with_refs(client):
    c, calls, img, tmp = client
    c.image("画面", tmp / "o.png", size="1280*720", refs=[img, img], negative="bad")
    body = next(j for m, u, _, h, j in calls if m == "POST" and "image-generation" in u)
    content = body["input"]["messages"][0]["content"]
    assert body["model"] == "wan2.7-image-pro" and body["parameters"]["size"] == "1280*720"
    assert sum("image" in x for x in content) == 2 and content[-1] == {"text": "画面"}


def test_i2v_uses_media_protocol_with_resolve_header(client):
    c, calls, img, tmp = client
    c.video("动作", tmp / "o.mp4", mode="i2v", image=img, audio=img, duration=20, ratio="9:16")
    m, u, _, h, body = next(x for x in calls if x[0] == "POST" and "video-synthesis" in x[1])
    assert h["X-DashScope-OssResourceResolve"] == "enable" and h["X-DashScope-Async"] == "enable"
    media = body["input"]["media"]
    assert [x["type"] for x in media] == ["first_frame", "driving_audio"]
    assert all(x["url"].startswith("oss://") for x in media)
    assert body["parameters"]["duration"] == 15 and "ratio" not in body["parameters"]


def test_r2v(client):
    c, calls, img, tmp = client
    c.video("动作", tmp / "o.mp4", mode="r2v", refs=[img, img], duration=5)
    body = next(x[4] for x in calls if x[0] == "POST" and "video-synthesis" in x[1])
    assert body["model"] == "wan2.7-r2v"
    assert [x["type"] for x in body["input"]["media"]] == ["reference_image", "reference_image"]
    assert body["parameters"]["ratio"] == "16:9"


def test_tts(client):
    c, calls, img, tmp = client
    c.tts("你好", tmp / "a.wav", voice="Cherry")
    body = next(x[4] for x in calls if x[0] == "POST" and "multimodal-generation" in x[1])
    assert body == {"model": "qwen3-tts-flash", "input": {"text": "你好", "voice": "Cherry", "language_type": "Chinese"}}
