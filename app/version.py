"""What produced a video: reported by /api/meta so an evaluation platform can tell builds apart
(LLM Data Processing Solution, spec v2 §4.2). Holds no keys, endpoints or paths."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from . import qa, settings

APP = Path(__file__).resolve().parent

# settings that change what comes out (not budgets, worker counts or anything secret)
BEHAVIOUR_KEYS = ("video_mode", "video_resolution", "dialogue_audio", "lipsync_strategy", "chain_last_frame",
                  "keyframe_review", "video_review", "qa_threshold", "max_retries", "qa_autofail_checks",
                  "llm_fallback_models", "vl_fallback_models", "omni_fallback_models", "state_confirm_models",
                  "video_model_routes", "narrator_voice", "render_height", "render_crf", "burn_subtitles",
                  "auto_bgm", "bgm_source", "duck_db", "target_lufs", "target_true_peak",
                  "watermark")


def _code_hash() -> str:
    h = hashlib.sha256()
    for f in sorted([*APP.rglob("*.py"), *APP.rglob("data/*.json")]):
        h.update(f.relative_to(APP).as_posix().encode())
        h.update(f.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()[:12]


def _app_version() -> str:
    try:
        m = re.search(r'^version\s*=\s*"([^"]+)"', (APP.parent / "pyproject.toml").read_text(encoding="utf-8"), re.M)
    except OSError:
        m = None
    return m.group(1) if m else "0"


# read once at import: this describes the code that is running, not what has been edited since
CODE = _code_hash()
APP_VERSION = _app_version()


def info() -> dict:
    s = settings.load()
    return {"app_version": APP_VERSION, "code": CODE, "qa_version": qa.QA_VERSION,
            "media_mode": settings.media_mode(s),
            "models": {k: s.get(k) for k in settings.MODEL_KEYS},
            "settings": {k: s.get(k) for k in BEHAVIOUR_KEYS}}
