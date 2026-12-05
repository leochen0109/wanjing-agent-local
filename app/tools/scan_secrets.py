"""Look for API keys where they must never be (spec §10.4 REL-4).

    python -m app.tools.scan_secrets [paths ...]

Scans logs, reports, project data, run records and the web folder for the configured keys and for
anything shaped like a DashScope key. Exit code 1 when something is found. APIKEY.txt and the
settings file (where the key legitimately lives) are skipped."""
from __future__ import annotations

import re
import sys
from pathlib import Path

from .. import settings

ROOT = Path(__file__).resolve().parents[2]
PATTERN = re.compile(r"sk-[A-Za-z0-9]{20,}")
SKIP_NAMES = {"APIKEY.txt", "settings.json"}
TEXT_SUFFIX = {".json", ".jsonl", ".md", ".txt", ".log", ".out", ".js", ".html", ".css", ".srt", ".py", ".csv", ".yaml", ".yml"}
DEFAULT_PATHS = ["data", "reports", "web", "_run", "docs"]


def scan(paths: list[Path]) -> list[dict]:
    s = settings.load()
    keys = [k for k in (s.get("dashscope_api_key"), s.get("llm_api_key")) if k and len(k) >= 12]
    hits = []
    for base in paths:
        files = [base] if base.is_file() else [f for f in base.rglob("*") if f.is_file()]
        for f in files:
            if f.name in SKIP_NAMES or f.suffix.lower() not in TEXT_SUFFIX or f.stat().st_size > 50_000_000:
                continue
            try:
                txt = f.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            for k in keys:
                if k in txt:
                    hits.append({"file": str(f), "kind": "configured key"})
            for m in PATTERN.finditer(txt):
                if not any(m.group(0) in k or k in m.group(0) for k in keys):
                    hits.append({"file": str(f), "kind": "key-shaped string", "sample": m.group(0)[:6] + "…"})
    return hits


def main(argv=None):
    args = argv if argv is not None else sys.argv[1:]
    paths = [Path(a) for a in args] or [ROOT / p for p in DEFAULT_PATHS if (ROOT / p).exists()]
    hits = scan(paths)
    for h in hits:
        print(h)
    print(f"{len(hits)} finding(s) in {len(paths)} location(s)")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
