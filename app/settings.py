"""Global settings, stored in data/settings.json next to the app.

Values can also come from environment variables (DASHSCOPE_API_KEY, LLM_API_KEY,
LLM_BASE_URL, LLM_MODEL). Anything saved from the web UI wins over defaults;
environment variables only fill keys that are still empty.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """Minimal .env support (KEY=VALUE lines) without extra dependencies."""
    f = ROOT / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()
DATA_DIR = Path(os.getenv("WANJING_DATA_DIR") or (ROOT / "data")).resolve()
PROJECTS_DIR = DATA_DIR / "projects"
LIBRARY_DIR = DATA_DIR / "library"
SETTINGS_FILE = DATA_DIR / "settings.json"

for _d in (DATA_DIR, PROJECTS_DIR, LIBRARY_DIR):
    _d.mkdir(parents=True, exist_ok=True)

DEFAULTS: dict = {
    # ---- Alibaba Cloud Model Studio (百炼 / DashScope) ----
    "dashscope_api_key": "",
    "dashscope_region": "cn",          # cn = 北京 dashscope.aliyuncs.com, intl = 新加坡
    "dashscope_base_url": "",          # optional override

    # ---- LLM (any OpenAI-compatible endpoint; default = DashScope compatible mode) ----
    "llm_base_url": "",                # empty -> {dashscope}/compatible-mode/v1
    "llm_api_key": "",                 # empty -> dashscope_api_key
    "llm_model": "qwen3.7-plus",
    "llm_fallback_models": ["qwen3.6-plus", "qwen-max", "qwen-plus"],
    # V3 (§2.1, §4.1): qwen3.6-plus promoted to primary VL judge (77.8% vs 55.6% human agreement in V2)
    "vl_model": "qwen3.6-plus",
    "vl_fallback_models": ["qwen3-vl-plus"],

    # ---- generation models (V3 quality-first defaults, §2.1 & §3.1) ----
    "image_model": "wan2.7-image-pro",     # t2i + i2i (up to 9 reference images)
    "video_model": "wan3.0-video",         # upgraded from wan2.7-i2v; probe_models --apply promotes wan3.0-video-prime if available
    "video_fallback_model": "wan2.7-i2v",  # automatic fallback when primary rejects a mode (e.g. driving_audio / FLF)
    "r2v_model": "wan2.7-r2v",             # reference images -> video
    "video_resolution": "1080P",           # V3 quality-first: 1080P default
    "tts_model": "qwen3-tts-instruct-flash",  # V3 emotion-aware TTS (auto-falls back to qwen3-tts-flash)
    "narrator_voice": "Ethan",

    # ---- behaviour ----
    "media_mode": "auto",        # auto: real if a DashScope key exists, else mock; real; mock
    "video_mode": "i2v",         # i2v | r2v | animatic (Ken-Burns from keyframes, free)
    "dialogue_audio": "tts_drive",  # tts_drive: TTS drives lip-sync | overlay | native (model speaks)
    "lipsync_strategy": "auto",  # V3 (§3.2): auto | wan3_drive | wan3_native | post_lipsync | tts_drive | overlay
    "lipsync_model": "videoretalk",
    "chain_last_frame": False,   # V3 (§3.3): optional last-frame continuity reference across same-scene shots
    "keyframe_review": True,     # QA agent checks keyframes against anchors with a VL model
    "video_review": True,        # V2/V3 multi-frame + ffmpeg + audio-visual QA on generated videos
    "qa_threshold": 80,          # 0..100 pass mark for QA engine
    "max_retries": 3,            # max total generation attempts per shot asset (configurable)
    "budget_limit_cny": 500.0,   # per-project CNY budget circuit breaker
    "run_cap_cny": 80.0,         # cap for one QA / repair / 1080P production run, on top of the project cap
    # a claimed state contradiction is checked by two independent models; both must confirm it
    "state_confirm_models": ["qwen3.6-plus", "qwen3-vl-plus"],
    # model checks allowed to fail a shot on their own; only add one after calibration (spec §5.5)
    "qa_autofail_checks": [],
    "asr_model": "qwen-audio-3.1-asr-flash",  # V2.2: word timestamps for the narration timing check
    "omni_model": "qwen3.5-omni-plus",
    "omni_fallback_models": ["qwen3.8-omni-flash", "qwen3-omni-flash"],
    "image_workers": 3,
    "video_workers": 2,
    "watermark": False,
    "burn_subtitles": True,
    "render_height": 1080,       # final film short side: 720 or 1080
    "render_crf": 18,            # x264 quality for the final film (lower = better)
    "auto_bgm": True,            # add a score when no BGM was uploaded
    "bgm_source": "ai",          # ai (qwen-audio-3.1-tts-next, falls back to procedural) | ambient | none
    "music_model": "qwen-audio-3.1-tts-next",
    "duck_db": 10.0,             # music drop while someone speaks (spec §7.2)
    "target_lufs": -16.0,
    "target_true_peak": -1.5,    # -1.5 dBTP pre-AAC keeps encoded AAC true peak <= -1.0 dBTP (spec §7.2)
    "cover_budget_cny": 10.0,    # homepage cover candidates (spec §3)
    # shot type -> video model, set only after a blind comparison (spec §11); lip-sync shots stay on wan2.7-i2v
    "video_model_routes": {},
}

SECRET_KEYS = ("dashscope_api_key", "llm_api_key")
# probed on the project key (2026-12-05): these names return 404 / 403
KNOWN_UNAVAILABLE = {"qwen-vl-max", "qwen3-vl-max", "qwen-vl-max-latest", "fun-music-v1", "fun-music-preview"}
MODEL_KEYS = ("llm_model", "vl_model", "image_model", "video_model", "video_fallback_model", "r2v_model",
              "tts_model", "omni_model", "asr_model", "music_model", "lipsync_model")
CAPABILITIES_FILE = DATA_DIR / "model_capabilities.json"
DEMO = False   # set by `python run.py --demo`
_lock = threading.Lock()


def load() -> dict:
    data = dict(DEFAULTS)
    if SETTINGS_FILE.exists():
        try:
            data.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
        except Exception:
            pass
    env_map = {
        "dashscope_api_key": "DASHSCOPE_API_KEY",
        "llm_api_key": "LLM_API_KEY",
        "llm_base_url": "LLM_BASE_URL",
        "llm_model": "LLM_MODEL",
    }
    for key, env in env_map.items():
        if not data.get(key) and os.getenv(env):
            data[key] = os.getenv(env)
    return data


def save(patch: dict) -> dict:
    with _lock:
        current = {}
        if SETTINGS_FILE.exists():
            try:
                current = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            except Exception:
                current = {}
        for k, v in patch.items():
            if k not in DEFAULTS:
                continue
            # The UI sends masked secrets back unchanged; ignore those.
            if k in SECRET_KEYS and isinstance(v, str) and v.startswith("****"):
                continue
            current[k] = v
        SETTINGS_FILE.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    return load()


def public_view() -> dict:
    s = load()
    out = dict(s)
    for k in SECRET_KEYS:
        v = s.get(k) or ""
        out[k] = ("****" + v[-4:]) if v else ""
    out["_media_effective"] = media_mode(s)
    out["_llm_ready"] = bool(llm_key(s)) or DEMO
    out["_demo"] = DEMO
    return out


def dashscope_base(s: dict | None = None) -> str:
    s = s or load()
    if s.get("dashscope_base_url"):
        return s["dashscope_base_url"].rstrip("/")
    return "https://dashscope-intl.aliyuncs.com" if s.get("dashscope_region") == "intl" else "https://dashscope.aliyuncs.com"


def llm_base(s: dict | None = None) -> str:
    s = s or load()
    return (s.get("llm_base_url") or f"{dashscope_base(s)}/compatible-mode/v1").rstrip("/")


def llm_key(s: dict | None = None) -> str:
    s = s or load()
    return s.get("llm_api_key") or s.get("dashscope_api_key") or ""


def media_mode(s: dict | None = None) -> str:
    s = s or load()
    if DEMO:
        return "mock"
    m = s.get("media_mode", "auto")
    if m == "auto":
        return "real" if s.get("dashscope_api_key") else "mock"
    return m


def probed_unavailable() -> set[str]:
    """Model names recorded as unavailable by `python -m app.tools.probe_models` (V3 §2.2)."""
    if not CAPABILITIES_FILE.exists():
        return set()
    try:
        caps = json.loads(CAPABILITIES_FILE.read_text(encoding="utf-8"))
        return {m for m, info in (caps.get("models") or {}).items() if info.get("available") is False}
    except Exception:
        return set()


def model_warnings(s: dict | None = None) -> list[str]:
    """Configured model names that are known not to work on this key (spec §10.3, V3 §2.2)."""
    s = s or load()
    bad = KNOWN_UNAVAILABLE | probed_unavailable()
    out = []
    for k in MODEL_KEYS:
        if s.get(k) in bad:
            out.append(f"{k} = {s[k]} 在当前 Key 上不可用")
    for k in ("llm_fallback_models", "vl_fallback_models", "omni_fallback_models", "state_confirm_models"):
        for m in s.get(k) or []:
            if m in bad:
                out.append(f"{k} 中的 {m} 在当前 Key 上不可用")
    return out
