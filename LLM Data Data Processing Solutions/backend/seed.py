"""Sample data + preset benchmarks (spec §8, §11).

    python -m backend.seed            # seed once (no-op if already seeded)
    python -m backend.seed --reset    # wipe data/ldps.db + artifacts and reseed

Everything here is deterministic: the rule parser is used (no LLM), mock agents are seeded by
task fingerprint, so two fresh seeds produce identical metrics.
"""
from __future__ import annotations

import argparse
import shutil
import sys
import time

from sqlalchemy import select

from .core import config
from .core.db import init_db, session
from .models import AgentVersion, BenchmarkRun, Dataset, DatasetVersion, Execution, Requirement, Task
from .services import analysis, benchmark, dataset as dssvc, execution, requirement as reqsvc, taxonomy

# (text, source, variants?)  source: real = typed by a real user, expert = written by the team
REQUIREMENTS = [
    ("Generate a 10-second cinematic video of a person running on a beach at sunset, with a 16:9 aspect ratio.", "expert", True),
    ("生成一段 8 秒的竖屏 9:16 短视频：一只小狗在公园草地上奔跑，写实风格，配上字幕。", "real", True),
    ("Make a 6-second 1:1 product video of a sneaker rotating on a white background, commercial style, 1080p.", "expert", True),
    ("做一个 15 秒的赛博朋克风格城市夜景视频，16:9，一辆跑车在街道上驾驶，配背景音乐。", "real", False),
    ("Create a 12-second anime style video of a girl dancing on a rooftop at night, 9:16 vertical, with subtitles.", "expert", False),
    ("Image-to-video: animate this photo of my grandmother's kitchen so steam rises from the pot, 5 seconds, 16:9.", "real", False),
    ("Using the same character as the reference image, make a 10-second 16:9 video of the robot walking through a forest, keep the character consistent.", "expert", False),
    ("把这段视频剪掉前 3 秒，只保留 20 秒中间部分，导出 mp4。", "real", False),
    ("Add English subtitles to this 30-second interview video and export as mp4.", "expert", False),
    ("Replace the background of this clip with a snowy mountain, keep the person unchanged, 16:9.", "expert", False),
    ("What happens in this video? Describe the sequence of actions with timestamps.", "real", False),
    ("Export this 4K clip as a 720p webm for the web.", "expert", False),
    ("生成一段约 20 秒的水墨国风视频：一只老鹰在山顶飞翔，16:9，配旁白。", "real", True),
    ("Make a 4-second vertical 9:16 vintage film grain clip of a cat jumping onto a sofa.", "expert", False),
    ("Generate a 30-second documentary style video of a lighthouse during a storm, 16:9, 1080p, with narration.", "expert", False),
    ("生成 6 秒 9:16 竖屏广告：一支口红在棚拍白底上旋转，带字幕。", "real", False),
    ("Create a 3D render style 8-second 16:9 video of a child playing with a robot in a park.", "expert", False),
    ("Make a video of a dog swimming.", "real", False),   # under-specified on purpose: missing duration / aspect
]
# near-duplicate of #1, written independently: the split policy must keep it in the same split (leakage demo)
NEAR_DUP = "Generate a 10-second cinematic video of a person running on the beach at sunset, 16:9 aspect ratio."


def reset() -> None:
    db = config.DATA_DIR / "ldps.db"
    for f in (db, db.with_suffix(".db-wal"), db.with_suffix(".db-shm")):
        f.unlink(missing_ok=True)
    shutil.rmtree(config.ARTIFACT_DIR, ignore_errors=True)
    config.ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)


def find_wanjing_projects() -> list[str]:
    root = config.ROOT.parent / "data" / "projects"
    if not root.exists():
        return []
    out = []
    for pj in sorted(root.glob("*/project.json")):
        txt = pj.read_text(encoding="utf-8", errors="ignore")
        if '"video"' in txt and '"output"' in txt:
            out.append(str(pj.parent))
    return out


def log(msg: str) -> None:
    print(f"[seed] {msg}", flush=True)


def seed(force: bool = False, benchmarks: bool = True) -> dict:
    init_db()
    with session() as s:
        if s.scalar(select(Dataset).limit(1)) and not force:
            log("already seeded (use --reset to rebuild)")
            return {"skipped": True}
        taxonomy.seed(s)
        execution.seed_agents(s)

    t0 = time.time()
    task_ids: list[str] = []
    with session() as s:
        for i, (text, src, variants) in enumerate(REQUIREMENTS, 1):
            r = reqsvc.create_requirement(s, text, source=src, use_llm=False, provenance={"seed": i})
            tasks = reqsvc.generate_tasks(s, r, variants=variants, edge_cases=(i == 1))
            task_ids += [t.id for t in tasks]
        r = reqsvc.create_requirement(s, NEAR_DUP, source="synthetic", use_llm=False,
                                      provenance={"seed": "near-duplicate of #1 (leakage demo)"})
        task_ids += [t.id for t in reqsvc.generate_tasks(s, r, variants=False, edge_cases=False)]
        log(f"{len(REQUIREMENTS) + 1} requirements -> {len(task_ids)} tasks")

    real_ids = []
    for path in find_wanjing_projects():
        try:
            with session() as s:
                e = execution.import_wanjing(s, path, copy_media=False)
                real_ids.append(e.id)
                task_ids.append(e.task_id)
            log(f"imported real 万镜 execution from {path}")
        except Exception as ex:  # a broken sibling project must not stop the seed
            log(f"skip real import {path}: {ex}")

    with session() as s:
        ds = dssvc.create_dataset(s, "Video Agent Core", "Fixed regression set for the video agent: generation, editing, understanding and delivery tasks.")
        v = dssvc.create_version(s, ds, task_ids, "v1: seed requirements + template variants + edge cases" + (" + real import" if real_ids else ""))
        dssvc.publish(s, v)
        # not frozen: freezing needs hidden samples that a human has reviewed (v2 F1), and seeding has no human
        vid = v.id
        log(f"dataset v1: {v.sample_count} samples, checks={v.checks.get('ok')}")

    out = {"dataset_version_id": vid, "real_executions": real_ids, "runs": {}}
    if not benchmarks:
        return out
    with session() as s:
        avs = {a.label: a.id for a in s.scalars(select(AgentVersion))}
    prev = None
    for label in ("V1", "V2", "V3"):
        with session() as s:
            run = benchmark.create(s, vid, avs[label], baseline_run_id=prev, name=f"{label} · Video Agent Core v1")
            rid = run.id
        benchmark.start(rid, background=False)
        with session() as s:
            m = s.get(BenchmarkRun, rid).metrics
        log(f"benchmark {label}: success={m.get('success_rate')} quality={m.get('avg_quality')} regression={m.get('regression_rate')}")
        out["runs"][label] = rid
        prev = rid

    # continuous improvement loop: V1 problems -> fixed in V2; V2 problems -> V3 (fixes subtitles, regresses 9:16)
    with session() as s:
        recs1 = analysis.suggest(s, out["runs"]["V1"])
        for r in recs1:
            r.status = "accepted"
        if recs1:
            analysis.verify(s, recs1[0], out["runs"]["V2"], "seed-reviewer")
        recs2 = analysis.suggest(s, out["runs"]["V2"])
        for r in recs2:
            r.status = "accepted"
        if recs2:
            analysis.verify(s, recs2[0], out["runs"]["V3"], "seed-reviewer")
    log(f"done in {time.time() - t0:.1f}s")
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--no-benchmarks", action="store_true")
    a = ap.parse_args(argv)
    if a.reset:
        reset()
    seed(force=a.reset, benchmarks=not a.no_benchmarks)


if __name__ == "__main__":
    sys.exit(main())
