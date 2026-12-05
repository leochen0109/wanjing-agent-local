"""Alibaba Cloud Model Studio (百炼 / DashScope) media generation.

Request formats follow alibaba/lumenx (MIT) src/models/wanx.py, image.py and
audio/tts.py, which track the official DashScope docs:
  - Wan 2.7 Image / Qwen-Image:  POST /api/v1/services/aigc/image-generation/generation (async)
  - Wan I2V / R2V / T2V:         POST /api/v1/services/aigc/video-generation/video-synthesis (async)
  - HappyHorse:                  same endpoint, input.media = [{type, url}]
  - Qwen3-TTS:                   POST /api/v1/services/aigc/multimodal-generation/generation
  - Local files for video models are uploaded to DashScope temporary storage
    (GET /api/v1/uploads?action=getPolicy) and passed as oss://... with the
    X-DashScope-OssResourceResolve: enable header.
"""
from __future__ import annotations

import base64
import mimetypes
import os
import time
from pathlib import Path
from typing import Callable

import requests

from .. import settings

OSS_HEADER = "X-DashScope-OssResourceResolve"


class DashScopeError(RuntimeError):
    pass


class DashScope:
    def __init__(self, s: dict | None = None):
        self.s = s or settings.load()
        self.key = self.s.get("dashscope_api_key") or ""
        if not self.key:
            raise DashScopeError("未配置 DashScope API Key")
        self.base = settings.dashscope_base(self.s)

    # ------------------------------------------------------------------ utils
    def _headers(self, async_: bool = True, extra: dict | None = None) -> dict:
        h = {"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"}
        if async_:
            h["X-DashScope-Async"] = "enable"
        if extra:
            h.update(extra)
        return h

    @staticmethod
    def data_uri(path: str | Path) -> str:
        mime = mimetypes.guess_type(str(path))[0] or "image/png"
        return f"data:{mime};base64," + base64.b64encode(Path(path).read_bytes()).decode()

    def upload_temp(self, local_path: str | Path, model: str) -> str:
        """Upload a local file to DashScope temporary OSS (valid ~48h). Returns oss://key."""
        local_path = Path(local_path)
        r = requests.get(f"{self.base}/api/v1/uploads", params={"action": "getPolicy", "model": model},
                         headers={"Authorization": f"Bearer {self.key}"}, timeout=30)
        if r.status_code != 200:
            raise DashScopeError(f"获取上传凭证失败 HTTP {r.status_code}: {r.text[:300]}")
        body = r.json()
        d = body.get("output") or body.get("data") or body
        host = d.get("upload_host") or d.get("host")
        upload_dir = d.get("upload_dir") or d.get("dir") or ""
        # ASCII-only object name (Windows paths may contain Chinese)
        ext = local_path.suffix.lower() or ".bin"
        key = f"{upload_dir.rstrip('/')}/{int(time.time()*1000)}_{os.getpid()}{ext}" if upload_dir else local_path.name
        form = {"key": key}
        fmap = {"policy": "policy", "signature": "Signature", "oss_access_key_id": "OSSAccessKeyId",
                "x_oss_security_token": "x-oss-security-token", "x_oss_signature_version": "x-oss-signature-version",
                "x_oss_credential": "x-oss-credential", "x_oss_date": "x-oss-date", "x_oss_signature": "x-oss-signature",
                "x_oss_object_acl": "x-oss-object-acl", "x_oss_forbid_overwrite": "x-oss-forbid-overwrite"}
        for src, dst in fmap.items():
            if d.get(src):
                form[dst] = str(d[src])
        form.setdefault("x-oss-object-acl", "private")
        form.setdefault("x-oss-forbid-overwrite", "true")
        with open(local_path, "rb") as fh:
            up = requests.post(host, data=form, files={"file": (key.rsplit("/", 1)[-1], fh)}, timeout=180)
        if up.status_code not in (200, 201, 204):
            raise DashScopeError(f"上传临时文件失败 HTTP {up.status_code}: {up.text[:300]}")
        return f"oss://{key}"

    def _create(self, endpoint: str, payload: dict, extra_headers: dict | None = None) -> str:
        r = requests.post(f"{self.base}{endpoint}", headers=self._headers(True, extra_headers), json=payload, timeout=120)
        if r.status_code != 200:
            try:
                msg = r.json().get("message") or r.text
            except Exception:
                msg = r.text
            raise DashScopeError(f"{payload.get('model')} 创建任务失败: {msg[:400]}")
        tid = (r.json().get("output") or {}).get("task_id")
        if not tid:
            raise DashScopeError(f"没有 task_id: {r.text[:300]}")
        return tid

    def _wait(self, task_id: str, timeout: int = 900, interval: float = 5,
              cancelled: Callable[[], bool] | None = None) -> dict:
        t0 = time.time()
        while time.time() - t0 < timeout:
            if cancelled and cancelled():
                raise DashScopeError("已取消")
            time.sleep(interval)
            try:
                r = requests.get(f"{self.base}/api/v1/tasks/{task_id}", headers={"Authorization": f"Bearer {self.key}"}, timeout=30)
            except requests.RequestException:
                continue
            if r.status_code != 200:
                continue
            out = r.json().get("output") or {}
            st = out.get("task_status")
            if st == "SUCCEEDED":
                return out
            if st in ("FAILED", "CANCELED", "UNKNOWN"):
                raise DashScopeError(f"任务失败 {out.get('code', '')}: {out.get('message', st)}")
            interval = min(interval * 1.3, 15)
        raise DashScopeError(f"任务超时（{timeout}s）")

    @staticmethod
    def download(url: str, out: str | Path) -> Path:
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(out.suffix + ".part")
        with requests.get(url, stream=True, timeout=300) as r:
            r.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(65536):
                    f.write(chunk)
        tmp.replace(out)
        return out

    # ------------------------------------------------------------------ image
    def image(self, prompt: str, out: str | Path, size: str = "1280*1280", refs: list[str | Path] | None = None,
              negative: str = "", model: str | None = None, seed: int | None = None, cancelled=None) -> Path:
        model = model or self.s.get("image_model", "wan2.7-image-pro")
        content = [{"image": self.data_uri(p)} for p in (refs or [])[:9]]
        content.append({"text": prompt})
        payload = {
            "model": model,
            "input": {"messages": [{"role": "user", "content": content}]},
            "parameters": {"prompt_extend": True, "watermark": bool(self.s.get("watermark")), "n": 1, "size": size},
        }
        if negative:
            payload["parameters"]["negative_prompt"] = negative[:500]
        if seed:
            payload["parameters"]["seed"] = seed
        tid = self._create("/api/v1/services/aigc/image-generation/generation", payload)
        o = self._wait(tid, timeout=600, interval=3, cancelled=cancelled)
        url = None
        for ch in o.get("choices") or []:
            for c in (ch.get("message") or {}).get("content") or []:
                if c.get("image"):
                    url = c["image"]
                    break
            if url:
                break
        url = url or ((o.get("results") or [{}])[0].get("url"))
        if not url:
            raise DashScopeError(f"图片结果为空: {str(o)[:300]}")
        return self.download(url, out)

    # ------------------------------------------------------------------ video
    def video(self, prompt: str, out: str | Path, *, mode: str = "i2v", image: str | Path | None = None,
              refs: list[str | Path] | None = None, audio: str | Path | None = None, duration: int = 5,
              ratio: str = "16:9", negative: str = "", model: str | None = None, cancelled=None) -> Path:
        s = self.s
        if mode == "r2v":
            model = model or s.get("r2v_model", "wan2.7-r2v")
        elif mode == "t2v":
            model = model or "wan2.7-t2v"
        else:
            model = model or s.get("video_model", "wan2.7-i2v")
        headers: dict = {}

        def up(p):
            u = self.upload_temp(p, model)
            headers[OSS_HEADER] = "enable"
            return u

        res = (s.get("video_resolution") or "720P").upper()
        duration = int(max(2, min(15, round(duration))))
        media_api = model.startswith(("wan2.7", "wan3", "happyhorse"))
        if media_api:
            # Wan 2.7+/HappyHorse "media" protocol (help.aliyun.com/zh/model-studio/image-to-video-general-api-reference)
            media: list[dict] = []
            if mode == "i2v":
                if not image:
                    raise DashScopeError("图生视频需要首帧图片")
                media.append({"type": "first_frame", "url": up(image)})
                if audio:
                    media.append({"type": "driving_audio", "url": up(audio)})
            elif mode == "r2v":
                for r in (refs or [])[:9]:
                    media.append({"type": "reference_image", "url": up(r)})
            payload = {"model": model, "input": {"prompt": prompt},
                       "parameters": {"resolution": res, "duration": duration, "prompt_extend": True,
                                      "watermark": bool(s.get("watermark"))}}
            if media:
                payload["input"]["media"] = media
            if negative:
                payload["input"]["negative_prompt"] = negative[:500]
            if mode != "i2v":
                payload["parameters"]["ratio"] = ratio
        elif mode == "r2v":
            payload = {"model": model, "input": {"prompt": prompt, "reference_video_urls": [up(r) for r in (refs or [])[:3]]},
                       "parameters": {"duration": duration, "size": "1280*720" if ratio == "16:9" else "720*1280"}}
        elif mode == "t2v":
            payload = {"model": model, "input": {"prompt": prompt},
                       "parameters": {"duration": duration, "size": "1920*1080" if ratio == "16:9" else "1080*1920"}}
        else:  # legacy i2v (wan2.6 and earlier)
            if not image:
                raise DashScopeError("图生视频需要首帧图片")
            payload = {"model": model, "input": {"prompt": prompt, "img_url": up(image)},
                       "parameters": {"duration": duration, "prompt_extend": True, "resolution": res,
                                      "watermark": bool(s.get("watermark"))}}
            if negative:
                payload["input"]["negative_prompt"] = negative[:500]
            if audio:
                payload["input"]["audio_url"] = up(audio)
        tid = self._create("/api/v1/services/aigc/video-generation/video-synthesis", payload, headers)
        o = self._wait(tid, timeout=1200, interval=8, cancelled=cancelled)
        url = o.get("video_url")
        if not url and isinstance(o.get("results"), dict):
            url = o["results"].get("video_url")
        if not url:
            raise DashScopeError(f"视频结果为空: {str(o)[:300]}")
        return self.download(url, out)

    # ------------------------------------------------------------------ TTS
    def tts(self, text: str, out: str | Path, voice: str = "Cherry", model: str | None = None,
            instructions: str = "") -> Path:
        model = model or self.s.get("tts_model", "qwen3-tts-flash")
        if instructions and "instruct" not in model:
            model_used = "qwen3-tts-instruct-flash"
        else:
            model_used = model
        payload = {"model": model_used, "input": {"text": text, "voice": voice, "language_type": "Chinese"}}
        if instructions and "instruct" in model_used:
            payload["input"]["instructions"] = instructions
        r = requests.post(f"{self.base}/api/v1/services/aigc/multimodal-generation/generation",
                          headers=self._headers(False), json=payload, timeout=120)
        if r.status_code != 200 and model_used != model:
            payload["model"] = model
            payload["input"].pop("instructions", None)
            r = requests.post(f"{self.base}/api/v1/services/aigc/multimodal-generation/generation",
                              headers=self._headers(False), json=payload, timeout=120)
        if r.status_code != 200:
            raise DashScopeError(f"TTS 失败: {r.text[:300]}")
        audio = ((r.json().get("output") or {}).get("audio") or {})
        if audio.get("url"):
            return self.download(audio["url"], out)
        if audio.get("data"):
            Path(out).write_bytes(base64.b64decode(audio["data"]))
            return Path(out)
        raise DashScopeError(f"TTS 结果为空: {r.text[:300]}")


# Qwen3-TTS voices (subset of the official list, as catalogued in lumenx/src/audio/tts.py)
VOICES = [
    {"id": "Cherry", "name": "芊悦 · 阳光积极女", "gender": "female"},
    {"id": "Serena", "name": "苏瑶 · 温柔小姐姐", "gender": "female"},
    {"id": "Chelsie", "name": "千雪 · 二次元少女", "gender": "female"},
    {"id": "Maia", "name": "四月 · 知性温柔女", "gender": "female"},
    {"id": "Vivian", "name": "十三 · 拽拽小暴躁", "gender": "female"},
    {"id": "Momo", "name": "茉兔 · 撒娇搞怪", "gender": "female"},
    {"id": "Bellona", "name": "燕铮莺 · 声音洪亮", "gender": "female"},
    {"id": "Elias", "name": "墨讲师 · 知识讲解女", "gender": "female"},
    {"id": "Bella", "name": "萌宝 · 小萝莉", "gender": "female"},
    {"id": "Kiki", "name": "阿清 · 粤语港妹", "gender": "female"},
    {"id": "Sunny", "name": "晴儿 · 四川妹子", "gender": "female"},
    {"id": "Ethan", "name": "晨煦 · 阳光温暖男", "gender": "male"},
    {"id": "Moon", "name": "月白 · 率性帅气男", "gender": "male"},
    {"id": "Kai", "name": "凯 · 磁性男声", "gender": "male"},
    {"id": "Ryan", "name": "甜茶 · 戏感男", "gender": "male"},
    {"id": "Vincent", "name": "田叔 · 烟嗓江湖", "gender": "male"},
    {"id": "Neil", "name": "阿闻 · 新闻主持人", "gender": "male"},
    {"id": "Eldric Sage", "name": "沧明子 · 沉稳老者", "gender": "male"},
    {"id": "Arthur", "name": "徐大爷 · 旱烟嗓", "gender": "male"},
    {"id": "Mochi", "name": "沙小弥 · 童声男", "gender": "male"},
    {"id": "Dylan", "name": "晓东 · 北京胡同少年", "gender": "male"},
    {"id": "Rocky", "name": "阿强 · 粤语幽默男", "gender": "male"},
]
