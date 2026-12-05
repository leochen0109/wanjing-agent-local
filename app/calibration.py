"""Calibration set (spec §5.5): every human verdict becomes a label next to what QA said at the time.

Labels live in data/calibration/labels.jsonl (one JSON object per line, append-only), across all
projects. `summarize()` measures, per model check, how often a flag or failure agreed with people,
and which checks are trustworthy enough to fail a shot on their own (precision >= 0.8 on >= 20 labels).
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from .settings import DATA_DIR

LABELS = DATA_DIR / "calibration" / "labels.jsonl"
GATE_MIN_LABELS = 20
GATE_MIN_PRECISION = 0.8
_lock = threading.Lock()


def _checks_of(q: dict) -> dict:
    """What the QA result claimed: model flags by check name, and whether L1 failed."""
    flagged = sorted({f.get("check", "") for f in (q.get("flags") or []) if f.get("check")})
    if q.get("state_contradiction"):
        flagged.append("state_confirmed")
    if q.get("lip_sync") == "Fail":
        flagged.append("lip_sync_fail")
    if q.get("severe_defect"):
        flagged.append("severe_defect_raw")
    if q.get("physics_artifact"):
        flagged.append("physics_artifact")
    return {"flags": sorted(set(flagged)), "l1": list(q.get("l1_failures") or []),
            "hard_fail": bool(q.get("hard_fail")), "score": q.get("total_score"), "qa_version": q.get("qa_version")}


def add_label(*, pid: str, sid: str, attempt, video: str, human: str, source: str, qa: dict | None,
              reason: str = "", reviewer: str = "") -> dict:
    """human: "ok" (acceptable), "bad" (has a real problem) or "script" (script problem)."""
    rec = {"ts": round(time.time(), 3), "pid": pid, "sid": sid, "attempt": attempt, "video": video, "human": human,
           "source": source, "reason": reason, "reviewer": reviewer, **_checks_of(qa or {})}
    sc = (qa or {}).get("state_confirmation") or {}
    if sc.get("votes"):
        rec["state_votes"] = [{"model": v.get("model"), "verdict": v.get("verdict")} for v in sc["votes"]]
    lv = ((qa or {}).get("audio_check") or {}).get("lip_sync_votes") or []
    if lv:
        rec["lipsync_votes"] = [{"model": v.get("model"), "lip_sync": v.get("lip_sync")} for v in lv if "error" not in v]
    with _lock:
        LABELS.parent.mkdir(parents=True, exist_ok=True)
        with LABELS.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def load(path: Path | None = None) -> list[dict]:
    p = path or LABELS
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    # the latest verdict on the same (project, shot, video) wins
    latest: dict = {}
    for r in out:
        latest[(r.get("pid"), r.get("sid"), r.get("video"))] = r
    return list(latest.values())


def summarize(labels: list[dict] | None = None) -> dict:
    labels = load() if labels is None else labels
    rows = [r for r in labels if r.get("human") in ("ok", "bad")]
    checks = sorted({c for r in rows for c in r.get("flags", [])} | {"l1"})
    per = {}
    for c in checks:
        tp = fp = fn = 0
        for r in rows:
            pred = bool(r.get("l1")) if c == "l1" else c in (r.get("flags") or [])
            bad = r["human"] == "bad"
            tp += pred and bad
            fp += pred and not bad
            fn += (not pred) and bad
        n_pred = tp + fp
        prec = round(tp / n_pred, 3) if n_pred else None
        rec_ = round(tp / (tp + fn), 3) if (tp + fn) else None
        per[c] = {"flagged": n_pred, "true_positive": tp, "false_positive": fp, "missed": fn,
                  "precision": prec, "recall": rec_,
                  "may_autofail": bool(n_pred >= GATE_MIN_LABELS and prec is not None and prec >= GATE_MIN_PRECISION)}
    # each confirming model vs people, on shots where a state contradiction was claimed
    ordered = sorted(rows, key=lambda r: r.get("ts") or 0)
    models: dict = {}
    for r in ordered:
        for v in r.get("state_votes") or []:
            m = models.setdefault(v.get("model"), {"n": 0, "agree": 0})
            says_bad = v.get("verdict") == "contradiction"
            m["n"] += 1
            m["agree"] += says_bad == (r["human"] == "bad")
            m.setdefault("trend", []).append(round(m["agree"] / m["n"], 3))
    for m in models.values():
        m["agreement"] = round(m["agree"] / m["n"], 3) if m["n"] else None
    lip_models: dict = {}
    for r in ordered:
        for v in r.get("lipsync_votes") or []:
            m = lip_models.setdefault(v.get("model"), {"n": 0, "agree": 0})
            says_bad = str(v.get("lip_sync") or "").lower() in ("poor", "no_mouth_motion")
            m["n"] += 1
            m["agree"] += says_bad == (r["human"] == "bad")
            m.setdefault("trend", []).append(round(m["agree"] / m["n"], 3))
    for m in lip_models.values():
        m["agreement"] = round(m["agree"] / m["n"], 3) if m["n"] else None
    overturned = [{"pid": r["pid"], "sid": r["sid"], "attempt": r.get("attempt"), "human": r["human"],
                   "qa_said": "fail" if r.get("hard_fail") else ("flag" if r.get("flags") else "pass")}
                  for r in rows
                  if (r["human"] == "ok" and r.get("hard_fail")) or (r["human"] == "bad" and not r.get("hard_fail") and not r.get("flags"))]
    return {"labels": len(rows), "by_check": per, "state_models": models, "lipsync_models": lip_models,
            "overturned": overturned, "gate": {"min_labels": GATE_MIN_LABELS, "min_precision": GATE_MIN_PRECISION},
            "autofail_recommended": sorted(c for c, v in per.items()
                                           if v["may_autofail"] and c in ("lip_sync_fail", "severe_defect", "physics_artifact"))}
