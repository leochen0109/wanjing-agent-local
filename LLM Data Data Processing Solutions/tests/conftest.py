"""Every test run uses a throw-away data dir, fast stage timing and no model APIs (deterministic)."""
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="ldps_test_")
os.environ["LDPS_DATA_DIR"] = _TMP
os.environ["LDPS_FAST"] = "1"
os.environ["LDPS_OFFLINE"] = "1"
os.environ.pop("DATABASE_URL", None)
os.environ["VIDEO_AGENT_URL"] = "http://127.0.0.1:9"   # tests never reach a real agent, even if one is running
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from backend.core import media  # noqa: E402
from backend.core.db import init_db, session  # noqa: E402

init_db()
with session() as _s:
    from backend.services import execution, taxonomy
    taxonomy.seed(_s)
    execution.seed_agents(_s)


@pytest.fixture(scope="session")
def clip_factory():
    """Make small real MP4 files with ffmpeg: clip(seconds, w, h, audio=False)."""
    made = {}

    def make(seconds: float, w: int = 320, h: int = 180, audio: bool = False) -> str:
        key = (seconds, w, h, audio)
        if key not in made:
            out = Path(_TMP) / f"clip_{seconds}_{w}x{h}_{int(audio)}.mp4"
            args = ["-f", "lavfi", "-i", f"color=c=blue:s={w}x{h}:d={seconds}:r=25"]
            if audio:
                args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
            args += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
            if audio:
                args += ["-c:a", "aac", "-shortest"]
            media.run(args + [out])
            made[key] = str(out)
        return made[key]
    return make


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient
    from backend.main import app
    return TestClient(app)
