"""Calibration report (spec §5.5).

    python -m app.tools.calibrate            # print precision / recall per check, model agreement
    python -m app.tools.calibrate --apply    # put checks that pass the gate into settings.qa_autofail_checks
"""
from __future__ import annotations

import argparse
import json

from .. import calibration, settings


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m app.tools.calibrate")
    ap.add_argument("--apply", action="store_true", help="enable automatic failing for checks that pass the gate")
    a = ap.parse_args(argv)
    rep = calibration.summarize()
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    if a.apply:
        cur = set(settings.load().get("qa_autofail_checks") or [])
        new = sorted(cur | set(rep["autofail_recommended"]))
        settings.save({"qa_autofail_checks": new})
        print("qa_autofail_checks =", new)
    return rep


if __name__ == "__main__":
    main()
