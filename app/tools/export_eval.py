"""Export a project's QA & human review records as JSONL for Agent Eval Studio (V3 Spec §6).

    python -m app.tools.export_eval <project_id> [--out path/to/eval_export.jsonl]
"""
from __future__ import annotations

import argparse
import json

from .. import eval_bridge


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.tools.export_eval")
    ap.add_argument("project", help="project ID under data/projects/")
    ap.add_argument("--out", default="", help="optional output .jsonl file path")
    a = ap.parse_args(argv)
    res = eval_bridge.export_jsonl(a.project, a.out or None)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
