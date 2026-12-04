"""Every test session runs against a throw-away data dir, the offline demo LLM and mock media."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["WANJING_DATA_DIR"] = tempfile.mkdtemp(prefix="wanjing_test_")
os.environ.pop("DASHSCOPE_API_KEY", None)

import pytest  # noqa: E402

from app import llm, settings  # noqa: E402
from app.demo_llm import DemoLLM  # noqa: E402


@pytest.fixture(autouse=True)
def offline():
    llm.set_backend(DemoLLM())
    settings.save({"media_mode": "mock", "dashscope_api_key": "", "dashscope_base_url": ""})
    yield
    llm.set_backend(None)
