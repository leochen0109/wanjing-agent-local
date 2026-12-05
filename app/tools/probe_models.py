"""Capability probe for DashScope / Bailian models (V3 Spec §2.2, M0).

    python -m app.tools.probe_models            # probe & write data/model_capabilities.json
    python -m app.tools.probe_models --apply    # also apply highest-tier verified models to settings.json

Async image/video/lipsync models are probed at zero generation cost via `uploads?action=getPolicy`
plus a parameter-validation check (400 InvalidParameter = model exists and is open on this key;
401/403/404 ModelNotFound/AccessDenied = unavailable). LLM, VL and TTS models run a tiny 2-token call.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import threading
import time
from pathlib import Path

import requests
from PIL import Image

from .. import settings
from ..providers.dashscope import redact_secrets

STATE = {"running": False, "done": 0, "total": 0, "error": ""}

LLM_CANDIDATES = ["qwen3.7-plus", "qwen3.6-plus", "qwen-max", "qwen-plus"]
VL_CANDIDATES = ["qwen3.6-plus", "qwen3-vl-plus"]
IMAGE_CANDIDATES = ["wan2.7-image-pro", "wan2.7-image"]
VIDEO_CANDIDATES = [
    ("wan3.0-video-prime", "/api/v1/services/aigc/video-generation/video-synthesis"),
    ("wan3.0-video", "/api/v1/services/aigc/video-generation/video-synthesis"),
    ("wan2.7-i2v", "/api/v1/services/aigc/video-generation/video-synthesis"),
    ("wan2.7-r2v", "/api/v1/services/aigc/video-generation/video-synthesis"),
    ("wan2.2-kf2v-flash", "/api/v1/services/aigc/image2video/video-synthesis"),
]
LIPSYNC_CANDIDATES = [
    ("videoretalk", "/api/v1/services/aigc/image2video/video-synthesis"),
    ("liveportrait", "/api/v1/services/aigc/image2video/video-synthesis"),
    ("emo-v1", "/api/v1/services/aigc/image2video/video-synthesis"),
]
TTS_CANDIDATES = ["qwen3-tts-instruct-flash", "qwen3-tts-flash"]


def _tiny_png_data_uri() -> str:
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), (80, 120, 180)).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _probe_chat(base: str, key: str, model: str, vision: bool = False) -> dict:
    t0 = time.time()
    content = ([{"type": "image_url", "image_url": {"url": _tiny_png_data_uri()}},
                {"type": "text", "text": 'Reply JSON: {"ok":true}'}]
               if vision else 'Reply JSON: {"ok":true}')
    payload = {"model": model, "messages": [{"role": "user", "content": content}],
               "temperature": 0, "max_tokens": 20}
    try:
        r = requests.post(f"{base}/chat/completions",
                          headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                          json=payload, timeout=30)
        elapsed = round(time.time() - t0, 2)
        if r.status_code == 200:
            return {"available": True, "kind": "vl" if vision else "llm", "http_status": 200, "elapsed_s": elapsed}
        return {"available": False, "kind": "vl" if vision else "llm", "http_status": r.status_code,
                "elapsed_s": elapsed, "detail": redact_secrets(r.text[:180], [key])}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "kind": "vl" if vision else "llm", "error": redact_secrets(str(e)[:180], [key])}


def _probe_async_model(ds_base: str, key: str, model: str, endpoint: str, kind: str) -> dict:
    """Zero-cost probe: getPolicy + empty-input validation POST (never creates a billable task)."""
    t0 = time.time()
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "X-DashScope-Async": "enable"}
    try:
        pol = requests.get(f"{ds_base}/api/v1/uploads", params={"action": "getPolicy", "model": model},
                           headers={"Authorization": f"Bearer {key}"}, timeout=20)
        r = requests.post(f"{ds_base}{endpoint}", headers=headers, json={"model": model, "input": {}}, timeout=20)
        elapsed = round(time.time() - t0, 2)
        code, msg = "", r.text[:200]
        try:
            jb = r.json()
            code = (jb.get("code") or "").lower()
            msg = jb.get("message") or msg
        except Exception:
            pass
        unavail_tokens = ("modelnotfound", "model.notfound", "model_not_found", "model.accessdenied",
                          "modelnotopen", "unsupported model", "does not exist", "accessdenied")
        if r.status_code in (401, 403, 404) or any(tok in code or tok in msg.lower() for tok in unavail_tokens):
            return {"available": False, "kind": kind, "http_status": r.status_code,
                    "policy_ok": pol.status_code == 200, "elapsed_s": elapsed,
                    "detail": redact_secrets(f"{code}: {msg}"[:180], [key])}
        # 400 InvalidParameter on empty input proves the model endpoint exists and accepts this key
        ok = r.status_code in (200, 400) and ("invalidparameter" in code or "required" in msg.lower()
                                              or "parameter" in msg.lower() or pol.status_code == 200)
        return {"available": bool(ok), "kind": kind, "http_status": r.status_code,
                "policy_ok": pol.status_code == 200, "elapsed_s": elapsed,
                "detail": redact_secrets(f"{code}: {msg}"[:180], [key])}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "kind": kind, "error": redact_secrets(str(e)[:180], [key])}


def _probe_tts(ds_base: str, key: str, model: str) -> dict:
    t0 = time.time()
    payload = {"model": model, "input": {"text": "好", "voice": "Cherry", "language_type": "Chinese"}}
    if "instruct" in model:
        payload["input"]["instructions"] = "温柔自然"
    try:
        r = requests.post(f"{ds_base}/api/v1/services/aigc/multimodal-generation/generation",
                          headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                          json=payload, timeout=30)
        elapsed = round(time.time() - t0, 2)
        if r.status_code == 200:
            return {"available": True, "kind": "tts", "http_status": 200, "elapsed_s": elapsed}
        return {"available": False, "kind": "tts", "http_status": r.status_code, "elapsed_s": elapsed,
                "detail": redact_secrets(r.text[:180], [key])}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "kind": "tts", "error": redact_secrets(str(e)[:180], [key])}


def recommend(models: dict[str, dict]) -> dict:
    """Pick the highest-tier verified model for each pipeline slot (V3 quality-first policy)."""
    ok = lambda m: bool((models.get(m) or {}).get("available"))  # noqa: E731
    patch: dict = {"video_resolution": "1080P"}

    llms = [m for m in LLM_CANDIDATES if ok(m)]
    if llms:
        patch["llm_model"] = llms[0]
        if len(llms) > 1:
            patch["llm_fallback_models"] = llms[1:]

    vls = [m for m in VL_CANDIDATES if ok(m)]
    if vls:
        patch["vl_model"] = vls[0]
        patch["vl_fallback_models"] = vls[1:] or [vls[0]]
        patch["state_confirm_models"] = vls[:2] if len(vls) >= 2 else vls

    imgs = [m for m in IMAGE_CANDIDATES if ok(m)]
    if imgs:
        patch["image_model"] = imgs[0]

    for vm in ("wan3.0-video-prime", "wan3.0-video", "wan2.7-i2v"):
        if ok(vm):
            patch["video_model"] = vm
            break
    if ok("wan3.0-video") and patch.get("video_model") == "wan3.0-video-prime":
        patch["video_fallback_model"] = "wan3.0-video"
    elif ok("wan2.7-i2v"):
        patch["video_fallback_model"] = "wan2.7-i2v"

    for tm in TTS_CANDIDATES:
        if ok(tm):
            patch["tts_model"] = tm
            break

    for lm, _ in LIPSYNC_CANDIDATES:
        if ok(lm):
            patch["lipsync_model"] = lm
            break
    return patch


def load_cached() -> dict | None:
    if not settings.CAPABILITIES_FILE.exists():
        return None
    try:
        return json.loads(settings.CAPABILITIES_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None


def probe_all(apply: bool = False) -> dict:
    s = settings.load()
    ds_key = s.get("dashscope_api_key") or ""
    llm_k = settings.llm_key(s)
    if not ds_key and not llm_k:
        raise RuntimeError("未配置 DashScope / LLM API Key，无法执行模型能力探测")
    ds_base = settings.dashscope_base(s)
    l_base = settings.llm_base(s)

    tasks = (
        [("llm", m, None) for m in LLM_CANDIDATES]
        + [("vl", m, None) for m in VL_CANDIDATES]
        + [("image", m, "/api/v1/services/aigc/image-generation/generation") for m in IMAGE_CANDIDATES]
        + [("video", m, ep) for m, ep in VIDEO_CANDIDATES]
        + [("lipsync", m, ep) for m, ep in LIPSYNC_CANDIDATES]
        + [("tts", m, None) for m in TTS_CANDIDATES]
    )
    STATE.update(running=True, done=0, total=len(tasks), error="")
    results: dict[str, dict] = {}
    try:
        for kind, m, ep in tasks:
            if kind == "llm" and llm_k:
                res = _probe_chat(l_base, llm_k, m, vision=False)
            elif kind == "vl" and llm_k:
                res = _probe_chat(l_base, llm_k, m, vision=True)
            elif kind in ("image", "video", "lipsync") and ds_key:
                res = _probe_async_model(ds_base, ds_key, m, ep or "", kind)
            elif kind == "tts" and ds_key:
                res = _probe_tts(ds_base, ds_key, m)
            else:
                res = {"available": False, "kind": kind, "detail": "未配置对应密钥"}
            # Keep available=True if a model appeared in both LLM and VL probes and succeeded in either
            if m in results and results[m].get("available") and not res.get("available"):
                results[m][f"{kind}_available"] = False
            else:
                prev = results.get(m) or {}
                results[m] = {**prev, **res, f"{kind}_available": res.get("available")}
            STATE["done"] += 1

        rec = recommend(results)
        report = {
            "probed_at": time.time(),
            "models": results,
            "recommended": rec,
            "applied": False,
        }
        if apply and rec:
            settings.save(rec)
            report["applied"] = True
        settings.CAPABILITIES_FILE.parent.mkdir(parents=True, exist_ok=True)
        settings.CAPABILITIES_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report
    except Exception as e:  # noqa: BLE001
        STATE["error"] = redact_secrets(str(e)[:200], [ds_key, llm_k])
        raise
    finally:
        STATE["running"] = False


def probe_async(apply: bool = False) -> bool:
    if STATE["running"]:
        return False
    STATE["running"] = True
    threading.Thread(target=lambda: _safe(apply), daemon=True).start()
    return True


def _safe(apply: bool) -> None:
    try:
        probe_all(apply=apply)
    except Exception:
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m app.tools.probe_models")
    ap.add_argument("--apply", action="store_true", help="write recommended quality-first models to settings.json")
    a = ap.parse_args(argv)
    rep = probe_all(apply=a.apply)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
