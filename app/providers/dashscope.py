"""Alibaba Cloud Model Studio (百炼 / DashScope) media generation.

Request formats follow alibaba/lumenx (MIT) src/models/wanx.py, image.py and
audio/tts.py, which track the official DashScope docs:
  - Wan 2.7 Image / Qwen-Image:  POST /api/v1/services/aigc/image-generation/generation (async)
  - Wan I2V / R2V / T2V / FLF:   POST /api/v1/services/aigc/video-generation/video-synthesis (async)
  - Wan 2.2 / 2.1 KF2V:          POST /api/v1/services/aigc/image2video/video-synthesis (async)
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
import re
import time
from pathlib import Path
from typing import Callable

import requests

from .. import settings

OSS_HEADER = "X-DashScope-OssResourceResolve"

ERROR_CATEGORIES = (
    "Authentication Error",
    "Invalid Endpoint",
    "Invalid Parameters",
    "Model Unavailable",
    "Rate Limit",
    "Timeout",
    "Network Error",
    "Response Parsing Error",
    "Asset Download Error",
    "File Storage Error",
)


def redact_secrets(text: str, extra_keys: list[str] | None = None) -> str:
    """Strip any sk-... tokens or configured keys from error messages / logs."""
    out = str(text or "")
    for k in (extra_keys or []):
        if k and len(k) >= 6:
            out = out.replace(k, "[REDACTED]")
    return re.sub(r"sk-[A-Za-z0-9\-_]{6,}", "[REDACTED_SK]", out)


def classify_error(status_code: int | None = None, api_code: str = "", message: str = "",
                   stage: str = "", exc: Exception | None = None) -> str:
    """Map HTTP status, DashScope error code/message, stage, or exception to the 10 V2 categories."""
    code_l = (api_code or "").lower()
    msg_l = (message or (str(exc) if exc else "")).lower()

    if stage == "storage" or isinstance(exc, OSError) and not isinstance(exc, requests.RequestException):
        return "File Storage Error"
    if stage == "download":
        if isinstance(exc, OSError) and not isinstance(exc, requests.RequestException):
            return "File Storage Error"
        return "Asset Download Error"
    if isinstance(exc, requests.Timeout) or "timeout" in code_l or "超时" in msg_l or "timed out" in msg_l:
        return "Timeout"
    if isinstance(exc, requests.RequestException):
        return "Network Error"
    if stage == "parse" or isinstance(exc, (ValueError, KeyError, TypeError)):
        return "Response Parsing Error"

    if status_code == 429 or any(k in code_l or k in msg_l for k in ("throttling", "ratelimit", "rate limit", "quota", "arrearage")):
        return "Rate Limit"
    if any(k in code_l or k in msg_l for k in ("modelnotfound", "model.notfound", "model_not_found", "model not found",
                                               "model.accessdenied", "modelnotopen", "unsupported model", "does not exist")):
        return "Model Unavailable"
    if status_code == 404 or "url error" in msg_l or "invalid endpoint" in msg_l or "endpoint.accessdenied" in code_l:
        return "Invalid Endpoint"
    if status_code in (401, 403) or any(k in code_l or k in msg_l for k in ("invalidapikey", "unauthorized", "accessdenied", "access denied", "authentication")):
        return "Authentication Error"
    if status_code == 400 or any(k in code_l or k in msg_l for k in ("invalidparameter", "datainspectionfailed", "badrequest", "field required")):
        return "Invalid Parameters"
    if any(k in msg_l for k in ("结果为空", "没有 task_id", "json")):
        return "Response Parsing Error"
    if status_code and status_code >= 500:
        return "Model Unavailable"
    return "Network Error"


class DashScopeError(RuntimeError):
    def __init__(self, message: str, *, category: str = "", status_code: int | None = None,
                 api_code: str = "", task_id: str = "", model: str = ""):
        clean = redact_secrets(message)
        super().__init__(clean)
        self.category = category or classify_error(status_code=status_code, api_code=api_code, message=clean)
        self.status_code = status_code
        self.api_code = api_code
        self.task_id = task_id
        self.model = model


class DashScope:
    def __init__(self, s: dict | None = None, audit_hook: Callable[[dict], None] | None = None,
                 task_hook: Callable[..., None] | None = None):
        self.s = s or settings.load()
        self.task_hook = task_hook      # task_hook(event, task_id=, kind=, model=, out=) for restart recovery
        self.key = self.s.get("dashscope_api_key") or ""
        if not self.key:
            raise DashScopeError("未配置 DashScope API Key", category="Authentication Error")
        self.base = settings.dashscope_base(self.s)
        self.audit_hook = audit_hook

    def _audit(self, request_type: str, model: str, *, task_id: str = "", http_status: int | None = None,
               error_category: str = "", error_reason: str = "", elapsed_s: float = 0.0, final_status: str = "succeeded") -> None:
        if not self.audit_hook:
            return
        try:
            self.audit_hook({
                "ts": round(time.time(), 3),
                "request_type": request_type,
                "model": model,
                "task_id": task_id,
                "http_status": http_status,
                "error_category": error_category,
                "error_reason": redact_secrets(error_reason, [self.key])[:300],
                "elapsed_s": round(elapsed_s, 2),
                "final_status": final_status,
            })
        except Exception:
            pass

    def _task(self, event: str, **kw) -> None:
        if self.task_hook:
            try:
                self.task_hook(event, **kw)
            except Exception:
                pass

    @staticmethod
    def _image_url(o: dict) -> str | None:
        for ch in o.get("choices") or []:
            for c in (ch.get("message") or {}).get("content") or []:
                if c.get("image"):
                    return c["image"]
        return (o.get("results") or [{}])[0].get("url")

    @staticmethod
    def _video_url(o: dict) -> str | None:
        url = o.get("video_url")
        if not url and isinstance(o.get("results"), dict):
            url = o["results"].get("video_url")
        return url

    def fetch_result(self, task_id: str, kind: str, out: str | Path, model: str = "") -> Path:
        """Finish a task submitted earlier (possibly by a process that has since restarted)."""
        o = self._wait(task_id, timeout=1200, interval=3, model=model)
        url = self._image_url(o) if kind == "image" else self._video_url(o)
        if not url:
            raise DashScopeError(f"结果为空: {str(o)[:200]}", category="Response Parsing Error", task_id=task_id, model=model)
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        return self.download(url, out)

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
        if not local_path.exists():
            raise DashScopeError(f"待上传文件不存在: {local_path}", category="File Storage Error", model=model)
        try:
            r = requests.get(f"{self.base}/api/v1/uploads", params={"action": "getPolicy", "model": model},
                             headers={"Authorization": f"Bearer {self.key}"}, timeout=30)
        except requests.RequestException as e:
            cat = classify_error(exc=e)
            raise DashScopeError(f"获取上传凭证网络错误: {e}", category=cat, model=model) from e
        if r.status_code != 200:
            code, msg = "", r.text[:300]
            try:
                jb = r.json()
                code = jb.get("code") or ""
                msg = jb.get("message") or msg
            except Exception:
                pass
            cat = classify_error(status_code=r.status_code, api_code=code, message=msg)
            raise DashScopeError(f"获取上传凭证失败 HTTP {r.status_code}: {msg}",
                                 category=cat, status_code=r.status_code, api_code=code, model=model)
        try:
            body = r.json()
        except Exception as e:
            raise DashScopeError(f"上传凭证响应解析失败: {e}", category="Response Parsing Error", model=model) from e
        d = body.get("output") or body.get("data") or body
        host = d.get("upload_host") or d.get("host")
        upload_dir = d.get("upload_dir") or d.get("dir") or ""
        if not host:
            raise DashScopeError("上传凭证缺少 upload_host", category="Response Parsing Error", model=model)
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
        form.setdefault("x-oss-forbid_overwrite" if False else "x-oss-forbid-overwrite", "true")
        try:
            with open(local_path, "rb") as fh:
                up = requests.post(host, data=form, files={"file": (key.rsplit("/", 1)[-1], fh)}, timeout=180)
        except requests.RequestException as e:
            raise DashScopeError(f"上传临时文件网络失败: {e}", category=classify_error(exc=e), model=model) from e
        except OSError as e:
            raise DashScopeError(f"读取本地文件失败: {e}", category="File Storage Error", model=model) from e
        if up.status_code not in (200, 201, 204):
            cat = classify_error(status_code=up.status_code, message=up.text[:300])
            raise DashScopeError(f"上传临时文件失败 HTTP {up.status_code}: {up.text[:300]}",
                                 category=cat, status_code=up.status_code, model=model)
        return f"oss://{key}"

    def _create(self, endpoint: str, payload: dict, extra_headers: dict | None = None) -> str:
        model = str(payload.get("model") or "")
        try:
            r = requests.post(f"{self.base}{endpoint}", headers=self._headers(True, extra_headers), json=payload, timeout=120)
        except requests.RequestException as e:
            raise DashScopeError(f"{model} 请求异常: {e}", category=classify_error(exc=e), model=model) from e
        if r.status_code != 200:
            code, msg = "", r.text
            try:
                jb = r.json()
                code = jb.get("code") or ""
                msg = jb.get("message") or r.text
            except Exception:
                pass
            cat = classify_error(status_code=r.status_code, api_code=code, message=msg)
            raise DashScopeError(f"{model} 创建任务失败: {str(msg)[:400]}",
                                 category=cat, status_code=r.status_code, api_code=code, model=model)
        try:
            jb = r.json()
        except Exception as e:
            raise DashScopeError(f"{model} 响应非 JSON: {r.text[:200]}",
                                 category="Response Parsing Error", status_code=200, model=model) from e
        tid = (jb.get("output") or {}).get("task_id")
        if not tid:
            raise DashScopeError(f"没有 task_id: {r.text[:300]}",
                                 category="Response Parsing Error", status_code=200, model=model)
        return tid

    def _wait(self, task_id: str, timeout: int = 900, interval: float = 5,
              cancelled: Callable[[], bool] | None = None, model: str = "") -> dict:
        t0 = time.time()
        while time.time() - t0 < timeout:
            if cancelled and cancelled():
                raise DashScopeError("已取消", category="Timeout", task_id=task_id, model=model)
            time.sleep(interval)
            try:
                r = requests.get(f"{self.base}/api/v1/tasks/{task_id}", headers={"Authorization": f"Bearer {self.key}"}, timeout=30)
            except requests.RequestException:
                continue
            if r.status_code != 200:
                continue
            try:
                out = r.json().get("output") or {}
            except Exception:
                continue
            st = out.get("task_status")
            if st == "SUCCEEDED":
                return out
            if st in ("FAILED", "CANCELED", "UNKNOWN"):
                code = out.get("code") or ""
                msg = out.get("message") or st
                cat = classify_error(api_code=code, message=msg)
                raise DashScopeError(f"任务失败 {code}: {msg}",
                                     category=cat, api_code=code, task_id=task_id, model=model)
            interval = min(interval * 1.3, 15)
        raise DashScopeError(f"任务超时（{timeout}s）", category="Timeout", task_id=task_id, model=model)

    @staticmethod
    def download(url: str, out: str | Path) -> Path:
        out = Path(out)
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise DashScopeError(f"创建目录失败: {e}", category="File Storage Error") from e
        tmp = out.with_suffix(out.suffix + ".part")
        try:
            with requests.get(url, stream=True, timeout=300) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(65536):
                        f.write(chunk)
        except requests.RequestException as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            raise DashScopeError(f"下载生成资产失败: {e}", category="Asset Download Error", status_code=status) from e
        except OSError as e:
            raise DashScopeError(f"保存资产文件失败: {e}", category="File Storage Error") from e
        try:
            tmp.replace(out)
        except OSError as e:
            raise DashScopeError(f"写入目标文件失败: {e}", category="File Storage Error") from e
        return out

    # ------------------------------------------------------------------ image
    def image(self, prompt: str, out: str | Path, size: str = "1280*1280", refs: list[str | Path] | None = None,
              negative: str = "", model: str | None = None, seed: int | None = None, cancelled=None) -> Path:
        model = model or self.s.get("image_model", "wan2.7-image-pro")
        t0 = time.time()
        tid = ""
        try:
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
            self._task("submitted", task_id=tid, kind="image", model=model, out=out)
            o = self._wait(tid, timeout=600, interval=3, cancelled=cancelled, model=model)
            url = self._image_url(o)
            if not url:
                raise DashScopeError(f"图片结果为空: {str(o)[:300]}", category="Response Parsing Error", task_id=tid, model=model)
            res_path = self.download(url, out)
            self._task("done", task_id=tid, kind="image", model=model, out=out)
            self._audit("image", model, task_id=tid, http_status=200, elapsed_s=time.time() - t0, final_status="succeeded")
            return res_path
        except DashScopeError as e:
            self._audit("image", model, task_id=tid or e.task_id, http_status=e.status_code,
                        error_category=e.category, error_reason=str(e), elapsed_s=time.time() - t0, final_status="failed")
            raise
        except Exception as e:
            cat = classify_error(exc=e)
            self._audit("image", model, task_id=tid, error_category=cat, error_reason=str(e),
                        elapsed_s=time.time() - t0, final_status="failed")
            raise DashScopeError(str(e), category=cat, task_id=tid, model=model) from e

    # ------------------------------------------------------------------ video
    def video(self, prompt: str, out: str | Path, *, mode: str = "i2v", image: str | Path | None = None,
              last_image: str | Path | None = None, refs: list[str | Path] | None = None,
              audio: str | Path | None = None, duration: int = 5, ratio: str = "16:9", negative: str = "",
              model: str | None = None, cancelled=None) -> Path:
        s = self.s
        if mode == "r2v":
            model = model or s.get("r2v_model", "wan2.7-r2v")
        elif mode == "t2v":
            model = model or "wan2.7-t2v"
        elif mode == "kf2v":
            model = model or "wan2.2-kf2v-flash"
        else:
            model = model or s.get("video_model", "wan2.7-i2v")
        headers: dict = {}
        t0 = time.time()
        tid = ""

        def up(p):
            u = self.upload_temp(p, model)
            headers[OSS_HEADER] = "enable"
            return u

        try:
            res = (s.get("video_resolution") or "720P").upper()
            duration = int(max(2, min(15, round(duration))))
            endpoint = "/api/v1/services/aigc/video-generation/video-synthesis"
            media_api = model.startswith(("wan2.7", "wan3", "happyhorse"))
            if mode == "kf2v":
                if not image or not last_image:
                    raise DashScopeError("首尾帧生视频需要首帧和尾帧图片", category="Invalid Parameters", model=model)
                endpoint = "/api/v1/services/aigc/image2video/video-synthesis"
                payload = {
                    "model": model,
                    "input": {"prompt": prompt, "first_frame_url": up(image), "last_frame_url": up(last_image)},
                    "parameters": {"resolution": res, "prompt_extend": True, "watermark": bool(s.get("watermark"))},
                }
                if negative:
                    payload["input"]["negative_prompt"] = negative[:500]
            elif media_api:
                # Wan 2.7+/HappyHorse "media" protocol (supports first_frame, optional last_frame or driving_audio)
                media: list[dict] = []
                if mode == "i2v":
                    if not image:
                        raise DashScopeError("图生视频需要首帧图片", category="Invalid Parameters", model=model)
                    media.append({"type": "first_frame", "url": up(image)})
                    if last_image:
                        media.append({"type": "last_frame", "url": up(last_image)})
                    elif audio:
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
                    raise DashScopeError("图生视频需要首帧图片", category="Invalid Parameters", model=model)
                payload = {"model": model, "input": {"prompt": prompt, "img_url": up(image)},
                           "parameters": {"duration": duration, "prompt_extend": True, "resolution": res,
                                          "watermark": bool(s.get("watermark"))}}
                if negative:
                    payload["input"]["negative_prompt"] = negative[:500]
                if audio:
                    payload["input"]["audio_url"] = up(audio)
            tid = self._create(endpoint, payload, headers)
            self._task("submitted", task_id=tid, kind="video", model=model, out=out)
            o = self._wait(tid, timeout=1200, interval=8, cancelled=cancelled, model=model)
            url = self._video_url(o)
            if not url:
                raise DashScopeError(f"视频结果为空: {str(o)[:300]}", category="Response Parsing Error", task_id=tid, model=model)
            res_path = self.download(url, out)
            self._task("done", task_id=tid, kind="video", model=model, out=out)
            self._audit("video", model, task_id=tid, http_status=200, elapsed_s=time.time() - t0, final_status="succeeded")
            return res_path
        except DashScopeError as e:
            self._audit("video", model, task_id=tid or e.task_id, http_status=e.status_code,
                        error_category=e.category, error_reason=str(e), elapsed_s=time.time() - t0, final_status="failed")
            raise
        except Exception as e:
            cat = classify_error(exc=e)
            self._audit("video", model, task_id=tid, error_category=cat, error_reason=str(e),
                        elapsed_s=time.time() - t0, final_status="failed")
            raise DashScopeError(str(e), category=cat, task_id=tid, model=model) from e

    # ------------------------------------------------------------------ TTS
    def tts(self, text: str, out: str | Path, voice: str = "Cherry", model: str | None = None,
            instructions: str = "") -> Path:
        model = model or self.s.get("tts_model", "qwen3-tts-flash")
        if instructions and "instruct" not in model and "qwen3-tts-instruct-flash" not in settings.probed_unavailable():
            model_used = "qwen3-tts-instruct-flash"
        else:
            model_used = model
        t0 = time.time()
        payload = {"model": model_used, "input": {"text": text, "voice": voice, "language_type": "Chinese"}}
        if instructions and "instruct" in model_used:
            payload["input"]["instructions"] = instructions
        try:
            r = requests.post(f"{self.base}/api/v1/services/aigc/multimodal-generation/generation",
                              headers=self._headers(False), json=payload, timeout=120)
            if r.status_code != 200 and model_used != model:
                model_used = model
                payload["model"] = model
                payload["input"].pop("instructions", None)
                r = requests.post(f"{self.base}/api/v1/services/aigc/multimodal-generation/generation",
                                  headers=self._headers(False), json=payload, timeout=120)
        except requests.RequestException as e:
            cat = classify_error(exc=e)
            self._audit("tts", model_used, error_category=cat, error_reason=str(e), elapsed_s=time.time() - t0, final_status="failed")
            raise DashScopeError(f"TTS 请求异常: {e}", category=cat, model=model_used) from e

        if r.status_code != 200:
            code, msg = "", r.text[:300]
            try:
                jb = r.json()
                code = jb.get("code") or ""
                msg = jb.get("message") or msg
            except Exception:
                pass
            cat = classify_error(status_code=r.status_code, api_code=code, message=msg)
            self._audit("tts", model_used, http_status=r.status_code, error_category=cat,
                        error_reason=msg, elapsed_s=time.time() - t0, final_status="failed")
            raise DashScopeError(f"TTS 失败: {msg}", category=cat, status_code=r.status_code, api_code=code, model=model_used)

        try:
            jb = r.json()
        except Exception as e:
            self._audit("tts", model_used, http_status=200, error_category="Response Parsing Error",
                        error_reason=str(e), elapsed_s=time.time() - t0, final_status="failed")
            raise DashScopeError(f"TTS 响应解析失败: {r.text[:200]}", category="Response Parsing Error", model=model_used) from e

        audio = ((jb.get("output") or {}).get("audio") or {})
        if audio.get("url"):
            p = self.download(audio["url"], out)
            self._audit("tts", model_used, http_status=200, elapsed_s=time.time() - t0, final_status="succeeded")
            return p
        if audio.get("data"):
            try:
                out_p = Path(out)
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_bytes(base64.b64decode(audio["data"]))
            except OSError as e:
                self._audit("tts", model_used, http_status=200, error_category="File Storage Error",
                            error_reason=str(e), elapsed_s=time.time() - t0, final_status="failed")
                raise DashScopeError(f"保存 TTS 文件失败: {e}", category="File Storage Error", model=model_used) from e
            self._audit("tts", model_used, http_status=200, elapsed_s=time.time() - t0, final_status="succeeded")
            return out_p
        self._audit("tts", model_used, http_status=200, error_category="Response Parsing Error",
                    error_reason="TTS 结果为空", elapsed_s=time.time() - t0, final_status="failed")
        raise DashScopeError(f"TTS 结果为空: {r.text[:300]}", category="Response Parsing Error", model=model_used)


    # ------------------------------------------------------------------ music (spec §7.1)
    def music(self, text_prompt: str, out: str | Path, model: str | None = None) -> Path:
        """Instrumental music from qwen-audio-3.1-tts-next. Synchronous: an async header makes it 403.

        Probed on this key (2026-12-05): 200 OK, 15 s of MP3 in about 21 s, duration follows the prompt."""
        model = model or self.s.get("music_model", "qwen-audio-3.1-tts-next")
        t0 = time.time()
        payload = {"model": model, "input": {"text_prompt": text_prompt},
                   "parameters": {"format": "mp3", "sample_rate": 24000}}
        try:
            r = requests.post(f"{self.base}/api/v1/services/audio/tts/SpeechSynthesizer",
                              headers=self._headers(False), json=payload, timeout=300)
        except requests.RequestException as e:
            cat = classify_error(exc=e)
            self._audit("music", model, error_category=cat, error_reason=str(e), elapsed_s=time.time() - t0, final_status="failed")
            raise DashScopeError(f"配乐请求异常: {e}", category=cat, model=model) from e
        if r.status_code != 200:
            code, msg = "", r.text[:300]
            try:
                jb = r.json()
                code, msg = jb.get("code") or "", jb.get("message") or msg
            except Exception:
                pass
            cat = classify_error(status_code=r.status_code, api_code=code, message=msg)
            self._audit("music", model, http_status=r.status_code, error_category=cat, error_reason=msg,
                        elapsed_s=time.time() - t0, final_status="failed")
            raise DashScopeError(f"配乐生成失败: {msg}", category=cat, status_code=r.status_code, api_code=code, model=model)
        audio = ((r.json().get("output") or {}).get("audio") or {})
        if audio.get("url"):
            p = self.download(audio["url"], out)
        elif audio.get("data"):
            p = Path(out)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(base64.b64decode(audio["data"]))
        else:
            self._audit("music", model, http_status=200, error_category="Response Parsing Error",
                        error_reason="配乐结果为空", elapsed_s=time.time() - t0, final_status="failed")
            raise DashScopeError(f"配乐结果为空: {r.text[:200]}", category="Response Parsing Error", model=model)
        self._audit("music", model, http_status=200, elapsed_s=time.time() - t0, final_status="succeeded")
        return p

    # ------------------------------------------------------------------ post lip-sync (V3 spec §3.2)
    def post_lipsync(self, video_path: str | Path, audio_path: str | Path, out: str | Path,
                     model: str | None = None, cancelled=None) -> Path:
        """Apply a Bailian talking-head / lip-sync model (e.g. videoretalk) to an existing clip + audio."""
        model = model or self.s.get("lipsync_model", "videoretalk")
        t0 = time.time()
        tid = ""
        try:
            v_oss = self.upload_temp(video_path, model)
            a_oss = self.upload_temp(audio_path, model)
            payload = {
                "model": model,
                "input": {"video_url": v_oss, "audio_url": a_oss},
                "parameters": {"video_extension": False},
            }
            tid = self._create("/api/v1/services/aigc/image2video/video-synthesis", payload, {OSS_HEADER: "enable"})
            self._task("submitted", task_id=tid, kind="video", model=model, out=out)
            o = self._wait(tid, timeout=900, interval=6, cancelled=cancelled, model=model)
            url = self._video_url(o)
            if not url:
                raise DashScopeError(f"口型合成结果为空: {str(o)[:300]}", category="Response Parsing Error", task_id=tid, model=model)
            res_path = self.download(url, out)
            self._task("done", task_id=tid, kind="video", model=model, out=out)
            self._audit("lipsync", model, task_id=tid, http_status=200, elapsed_s=time.time() - t0, final_status="succeeded")
            return res_path
        except DashScopeError as e:
            self._audit("lipsync", model, task_id=tid or e.task_id, http_status=e.status_code,
                        error_category=e.category, error_reason=str(e), elapsed_s=time.time() - t0, final_status="failed")
            raise
        except Exception as e:
            cat = classify_error(exc=e)
            self._audit("lipsync", model, task_id=tid, error_category=cat, error_reason=str(e),
                        elapsed_s=time.time() - t0, final_status="failed")
            raise DashScopeError(str(e), category=cat, task_id=tid, model=model) from e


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
