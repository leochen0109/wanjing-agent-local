"""Blind V1 / V2 comparison (spec §8.3).

For a V2 project copied from a V1 project (``source_project`` or ``v1_source_id``), every shot that
has a video in both versions is shown as two clips, left and right in a random order that is fixed
per shot, without saying which is which. Choices are saved in the project, exported to
``ab_review.json`` and fed into the calibration set.
"""
from __future__ import annotations

import json
import random
import time
from pathlib import Path

from . import calibration, store

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "reports" / "V2" / "ab_review.json"


def source_of(p: dict) -> str:
    return p.get("source_project") or p.get("v1_source_id") or ""


def _pairs(pid: str) -> tuple[dict, dict, list[tuple[dict, dict]]]:
    p = store.get(pid)
    src = source_of(p)
    if not src:
        raise ValueError("该项目没有来源项目（source_project），无法做 V1/V2 对比")
    try:
        p1 = store.get(src)
    except KeyError:
        raise ValueError(f"来源项目 {src} 不存在")
    v1 = {s["id"]: s for s in p1.get("shots", [])}
    pairs = [(v1[s["id"]], s) for s in p.get("shots", [])
             if s.get("video") and s["id"] in v1 and v1[s["id"]].get("video")]
    return p, p1, pairs


def state(pid: str) -> dict:
    p, p1, pairs = _pairs(pid)
    ab = p.get("ab") or {}
    sides = dict(ab.get("sides") or {})
    changed = False
    for _, s2 in pairs:
        if s2["id"] not in sides:
            sides[s2["id"]] = random.choice(["v1_left", "v2_left"])
            changed = True
    if changed:
        with store.edit(pid) as px:
            px.setdefault("ab", {})["sides"] = sides
    choices = ab.get("choices") or {}
    items = []
    for s1, s2 in pairs:
        v1u = f"/files/{p1['id']}/{s1['video']}"
        v2u = f"/files/{pid}/{s2['video']}"
        left, right = (v1u, v2u) if sides[s2["id"]] == "v1_left" else (v2u, v1u)
        c = choices.get(s2["id"])
        items.append({"sid": s2["id"], "left": left, "right": right, "narration": s2.get("narration", ""),
                      "action": s2.get("action", ""), "choice": (c or {}).get("choice"),
                      "reason": (c or {}).get("reason", "")})
    return {"source_project": p1["id"], "items": items, "summary": summary(pid)}


def choose(pid: str, sid: str, choice: str, reason: str = "", reviewer: str = "") -> dict:
    if choice not in ("left", "right", "same"):
        raise ValueError("choice 必须是 left / right / same")
    p, p1, pairs = _pairs(pid)
    pair = next(((a, b) for a, b in pairs if b["id"] == sid), None)
    if pair is None:
        raise KeyError(sid)
    side = (p.get("ab") or {}).get("sides", {}).get(sid)
    if not side:
        state(pid)
        side = (store.get(pid).get("ab") or {}).get("sides", {}).get(sid)
    if choice == "same":
        winner = "same"
    else:
        winner = ("v1" if choice == "left" else "v2") if side == "v1_left" else ("v2" if choice == "left" else "v1")
    rec = {"choice": choice, "winner": winner, "reason": reason.strip(), "reviewer": (reviewer or "").strip() or "reviewer",
           "ts": time.time(), "v1_video": pair[0]["video"], "v2_video": pair[1]["video"], "side": side}
    with store.edit(pid) as px:
        px.setdefault("ab", {}).setdefault("choices", {})[sid] = rec
    s2 = pair[1]
    calibration.add_label(pid=pid, sid=sid, attempt=None, video=s2["video"], source="ab",
                          human="bad" if winner == "v1" else "ok", qa=s2.get("qa_video") or {},
                          reason=f"V1/V2 盲选：{winner} 更好" + (f"；{reason}" if reason else ""), reviewer=rec["reviewer"])
    out = summary(pid)
    if out["complete"]:
        export(pid)
    return {"record": rec, "summary": out}


def summary(pid: str) -> dict:
    p = store.get(pid)
    choices = (p.get("ab") or {}).get("choices") or {}
    try:
        total = len(_pairs(pid)[2])
    except ValueError:
        total = 0
    w = [c["winner"] for c in choices.values()]
    v2, same, v1 = w.count("v2"), w.count("same"), w.count("v1")
    return {"total": total, "answered": len(w), "v2_better": v2, "same": same, "v1_better": v1,
            "complete": total > 0 and len(w) >= total,
            "target_met": total > 0 and len(w) >= total and (v2 + same) >= min(8, total) and v1 == 0}


def export(pid: str, path: Path | None = None) -> Path:
    """Write the comparison to the project folder and to reports/V2/ab_review.json."""
    p = store.get(pid)
    data = {"project": pid, "source_project": source_of(p), "exported_at": time.time(),
            "summary": summary(pid), "choices": (p.get("ab") or {}).get("choices") or {}}
    txt = json.dumps(data, ensure_ascii=False, indent=1)
    (store.project_dir(pid) / "ab_review.json").write_text(txt, encoding="utf-8")
    out = path or REPORT
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(txt, encoding="utf-8")
    return out
