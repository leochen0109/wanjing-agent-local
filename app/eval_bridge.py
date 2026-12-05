"""Unidirectional JSONL export bridge for Agent Eval Studio (V3 Spec §6).

Agent Eval Studio lives in its own independent project folder; this module exports a project's
shot candidates, L1/L2 QA flags, judge votes, human verdicts, and blind A/B outcomes into a
self-contained `eval_export.jsonl` file without any runtime or database coupling.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import ab, qa, store


def build_records(pid: str) -> list[dict]:
    p = store.snapshot(pid)
    pdir = store.project_dir(pid)
    ab_choices = ((p.get("ab") or {}).get("choices") or {})
    src_pid = ab.source_of(p)
    rows: list[dict] = []

    for s in p.get("shots") or []:
        sid = s.get("id", "")
        ab_rec = ab_choices.get(sid)
        hr = s.get("human_review")
        atts = list(s.get("attempts_video") or [])
        if not atts and s.get("video"):
            atts = [{
                "attempt": 1,
                "source": s.get("selected_source") or "current",
                "model": "",
                "mode": "i2v",
                "path": s["video"],
                "image_prompt": s.get("image_prompt", ""),
                "video_prompt": s.get("video_prompt", ""),
                "qa": s.get("qa_video") or {},
            }]
        for a in atts:
            q = a.get("qa") or {}
            rel_v = a.get("path") or ""
            in_use = bool(rel_v and rel_v == s.get("video"))
            rows.append({
                "schema_version": "wanjing.eval_export.v1",
                "exported_at": round(time.time(), 3),
                "project_id": pid,
                "project_title": p.get("title", ""),
                "source_project": src_pid,
                "shot_id": sid,
                "attempt": a.get("attempt"),
                "candidate_source": a.get("source", ""),
                "in_use": in_use,
                "model": a.get("model", ""),
                "mode": a.get("mode", ""),
                "shot_meta": {
                    "shot_size": s.get("shot_size", ""),
                    "angle": s.get("angle", ""),
                    "movement": s.get("movement", ""),
                    "duration": s.get("duration"),
                    "action": s.get("action", ""),
                    "dialogue": s.get("dialogue", ""),
                    "speaker": s.get("speaker", ""),
                    "narration": s.get("narration", ""),
                },
                "prompts": {
                    "image_prompt": a.get("image_prompt") or s.get("image_prompt", ""),
                    "video_prompt": a.get("video_prompt") or s.get("video_prompt", ""),
                },
                "assets": {
                    "video_rel": rel_v,
                    "video_abs": str((pdir / rel_v).resolve()) if rel_v else "",
                    "keyframe_rel": a.get("keyframe") or s.get("keyframe", ""),
                },
                "qa": {
                    "qa_version": q.get("qa_version"),
                    "status": qa.normalize_status(s.get("v2_status")) if in_use else qa.v2_status_for(q),
                    "total_score": q.get("total_score"),
                    "dimensions": q.get("dimensions"),
                    "l1_failures": q.get("l1_failures") or [],
                    "flags": q.get("flags") or [],
                    "physics_artifact": bool(q.get("physics_artifact")),
                    "lip_sync": q.get("lip_sync"),
                    "state_confirmation": q.get("state_confirmation"),
                },
                "human": {
                    "candidate_verdict": a.get("human"),
                    "shot_review": hr if in_use else None,
                    "ab_comparison": ab_rec if in_use else None,
                },
            })
    return rows


def export_jsonl(pid: str, out_path: Path | str | None = None) -> dict:
    rows = build_records(pid)
    dst = Path(out_path) if out_path else (store.project_dir(pid) / "eval_export.jsonl")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + ("\n" if rows else ""),
                   encoding="utf-8")
    return {"project": pid, "records": len(rows), "path": str(dst)}
