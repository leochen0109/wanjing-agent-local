"""Module 7: benchmark runner, metrics, comparison and regression detection."""
from __future__ import annotations

import statistics
import threading
import time
import traceback

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.db import session
from ..core.ids import new_id
from ..core.versions import JUDGE_BUNDLE, RUBRIC_TEMPLATE, SCORING_VERSION
from ..models import AgentVersion, BenchmarkRun, DatasetSample, DatasetVersion, EvaluationResult, Task
from . import annotation, execution


def create(s: Session, dataset_version_id: str, agent_version_id: str, splits: list[str] | None = None,
           baseline_run_id: str | None = None, name: str = "", config: dict | None = None) -> BenchmarkRun:
    av = s.get(AgentVersion, agent_version_id)
    dv = s.get(DatasetVersion, dataset_version_id)
    if dv.status == "draft":
        raise ValueError("benchmark needs a published or frozen dataset version")
    run = BenchmarkRun(id=new_id("bench"), name=name or f"{av.label} on v{dv.version}", dataset_version_id=dv.id,
                       agent_version_id=av.id, rubric_version=RUBRIC_TEMPLATE, judge_version=JUDGE_BUNDLE,
                       scoring_version=SCORING_VERSION, splits=splits or ["dev", "val", "hidden"], config=config or {},
                       status="pending", baseline_run_id=baseline_run_id, progress={"done": 0, "total": 0})
    s.add(run)
    s.flush()
    return run


def execute_run(run_id: str) -> None:
    with session() as s:
        run = s.get(BenchmarkRun, run_id)
        run.status, run.started_at = "running", time.time()
        samples = list(s.scalars(select(DatasetSample).where(DatasetSample.version_id == run.dataset_version_id,
                                                            DatasetSample.split.in_(run.splits))))
        run.progress = {"done": 0, "total": len(samples)}
        av = s.get(AgentVersion, run.agent_version_id)
    try:
        for i, smp in enumerate(samples, 1):
            with session() as s:
                task = s.get(Task, smp.task_id)
                av = s.get(AgentVersion, run.agent_version_id)
                exe = execution.execute(s, task, av, context="benchmark", cfg=dict(run.config), reuse_cache=True)
                # score against the rubric version frozen into the dataset sample (reproducible)
                last = next((a for a in annotation.annotations(s, exe.id) if a.rubric_id == smp.rubric_id), None) \
                    or annotation.evaluate(s, exe, rubric_id=smp.rubric_id)
                fin = annotation.final_verdict(s, exe.id)
                if fin.get("source") == "ai_annotation" or fin.get("annotation_id") != last.id:
                    fin = {"success": last.success, "weighted_score": last.weighted_score, "failure_category": last.failure_category} \
                        if fin.get("source") == "ai_annotation" else fin
                s.add(EvaluationResult(id=new_id("er"), benchmark_run_id=run_id, task_id=task.id, execution_id=exe.id,
                                       split=smp.split, success=bool(fin["success"]), weighted_score=float(fin["weighted_score"]),
                                       hard_pass=bool(last.hard_pass), failure_category=fin.get("failure_category") or "",
                                       latency_s=exe.latency_s, cost_usd=exe.est_cost_usd, retry_count=exe.retry_count))
                r = s.get(BenchmarkRun, run_id)
                r.progress = {"done": i, "total": len(samples)}
        with session() as s:
            r = s.get(BenchmarkRun, run_id)
            r.metrics = metrics(s, run_id)
            r.status, r.ended_at = "done", time.time()
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        with session() as s:
            r = s.get(BenchmarkRun, run_id)
            r.status, r.metrics = "failed", {"error": str(e)[:500]}


def start(run_id: str, background: bool = True) -> None:
    if background:
        threading.Thread(target=execute_run, args=(run_id,), daemon=True).start()
    else:
        execute_run(run_id)


def results(s: Session, run_id: str) -> list[EvaluationResult]:
    return list(s.scalars(select(EvaluationResult).where(EvaluationResult.benchmark_run_id == run_id)))


def metrics(s: Session, run_id: str) -> dict:
    rs = results(s, run_id)
    if not rs:
        return {}
    tasks = {t.id: t for t in s.scalars(select(Task).where(Task.id.in_([r.task_id for r in rs])))}
    n = len(rs)
    cat: dict[str, list] = {}
    diff: dict[str, list] = {}
    fails: dict[str, int] = {}
    for r in rs:
        t = tasks[r.task_id]
        cat.setdefault(t.subcategory, []).append(r.success)
        diff.setdefault(t.difficulty, []).append(r.success)
        if not r.success:
            fails[r.failure_category or "Unclassified"] = fails.get(r.failure_category or "Unclassified", 0) + 1
    m = {
        "tasks": n,
        "success_rate": round(sum(r.success for r in rs) / n, 4),
        "hard_pass_rate": round(sum(r.hard_pass for r in rs) / n, 4),
        "avg_quality": round(statistics.mean(r.weighted_score for r in rs), 4),
        "failure_rate": round(1 - sum(r.success for r in rs) / n, 4),
        "avg_latency_s": round(statistics.mean(r.latency_s for r in rs), 1),
        "cost_per_task_usd": round(statistics.mean(r.cost_usd for r in rs), 3),
        "retry_rate": round(sum(1 for r in rs if r.retry_count) / n, 4),
        "category_success": {k: round(sum(v) / len(v), 4) for k, v in sorted(cat.items())},
        "category_counts": {k: len(v) for k, v in sorted(cat.items())},
        "difficulty_success": {k: round(sum(v) / len(v), 4) for k, v in diff.items()},
        "failure_categories": dict(sorted(fails.items(), key=lambda kv: -kv[1])),
        "by_split": {sp: round(sum(r.success for r in rs if r.split == sp) / max(1, sum(1 for r in rs if r.split == sp)), 4)
                     for sp in sorted({r.split for r in rs})},
    }
    run = s.get(BenchmarkRun, run_id)
    if run.baseline_run_id:
        base = {r.task_id: r for r in results(s, run.baseline_run_id)}
        common = [r for r in rs if r.task_id in base]
        regressed = [r.task_id for r in common if base[r.task_id].success and not r.success]
        improved = [r.task_id for r in common if not base[r.task_id].success and r.success]
        m["regression_rate"] = round(len(regressed) / max(1, len(common)), 4)
        m["regressed_tasks"] = regressed
        m["improved_tasks"] = improved
        m["baseline_run_id"] = run.baseline_run_id
    return m


def detail(s: Session, run: BenchmarkRun) -> dict:
    d = run.to_dict()
    d["agent"] = s.get(AgentVersion, run.agent_version_id).to_dict()
    dv = s.get(DatasetVersion, run.dataset_version_id)
    d["dataset_version"] = {"id": dv.id, "version": dv.version, "status": dv.status, "dataset_id": dv.dataset_id}
    rows = []
    for r in results(s, run.id):
        t = s.get(Task, r.task_id)
        rows.append({**r.to_dict(), "title": t.title if r.split != "hidden" else "🔒 hidden test sample",
                     "subcategory": t.subcategory, "difficulty": t.difficulty, "origin": t.origin})
    d["results"] = rows
    return d


def compare(s: Session, ids: list[str]) -> dict:
    runs = [s.get(BenchmarkRun, i) for i in ids]
    runs = [r for r in runs if r]
    by_task: dict[str, dict] = {}
    for r in runs:
        label = s.get(AgentVersion, r.agent_version_id).label
        for e in results(s, r.id):
            t = s.get(Task, e.task_id)
            row = by_task.setdefault(e.task_id, {"task_id": e.task_id, "title": t.title if e.split != "hidden" else "🔒 hidden",
                                                 "subcategory": t.subcategory, "split": e.split, "scores": {}})
            row["scores"][label] = {"success": e.success, "score": e.weighted_score, "execution_id": e.execution_id,
                                    "failure_category": e.failure_category}
    labels = [s.get(AgentVersion, r.agent_version_id).label for r in runs]
    return {"runs": [{**r.to_dict(), "label": l} for r, l in zip(runs, labels)], "labels": labels,
            "tasks": sorted(by_task.values(), key=lambda x: (x["subcategory"], x["title"]))}
