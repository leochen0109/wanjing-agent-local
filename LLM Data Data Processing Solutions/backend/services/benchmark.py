"""Module 7: benchmark runner, metrics, comparison and regression detection."""
from __future__ import annotations

import statistics
import threading
import time
import traceback

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core import config as settings
from ..core.db import session
from ..core.ids import new_id
from ..core.versions import RUBRIC_TEMPLATE, SCORING_VERSION
from ..evaluation import judges
from ..models import AgentVersion, BenchmarkRun, DatasetSample, DatasetVersion, EvaluationResult, Task
from . import annotation, execution, visibility


# runs with a live thread, and runs a user asked to cancel
ACTIVE: set[str] = set()
CANCEL: set[str] = set()


def samples_of(s: Session, dataset_version_id: str, splits: list[str] | None = None) -> list[DatasetSample]:
    return list(s.scalars(select(DatasetSample).where(DatasetSample.version_id == dataset_version_id,
                                                      DatasetSample.split.in_(splits or ["dev", "val", "hidden"]))))


def estimate(s: Session, dataset_version_id: str, av: AgentVersion, splits: list[str] | None = None,
             run_config: dict | None = None) -> dict:
    """What a real benchmark is likely to cost: only samples without a reusable execution cost anything."""
    new, seconds = 0, 0.0
    samples = samples_of(s, dataset_version_id, splits)
    for smp in samples:
        task = s.get(Task, smp.task_id)
        if execution.cached(s, av, task, run_config):
            continue
        new += 1
        seconds += float(str((task.constraints or {}).get("duration_s") or 10).rstrip("~"))
    return {"samples": len(samples), "new_executions": new, "video_seconds": seconds,
            "total_usd": round(min(seconds * settings.REAL_COST_PER_S_USD, new * settings.REAL_COST_CAP_USD), 2),
            "cap_per_execution_usd": settings.REAL_COST_CAP_USD, "max_usd": round(new * settings.REAL_COST_CAP_USD, 2),
            "basis": f"estimate: {settings.REAL_COST_PER_S_USD:g} USD per second of video; the agent's own bill is what counts"}


def create(s: Session, dataset_version_id: str, agent_version_id: str, splits: list[str] | None = None,
           baseline_run_id: str | None = None, name: str = "", config: dict | None = None) -> BenchmarkRun:
    av = s.get(AgentVersion, agent_version_id)
    dv = s.get(DatasetVersion, dataset_version_id)
    if dv.status == "draft":
        raise ValueError("benchmark needs a published or frozen dataset version")
    run = BenchmarkRun(id=new_id("bench"), name=name or f"{av.label} on v{dv.version}", dataset_version_id=dv.id,
                       agent_version_id=av.id, rubric_version=RUBRIC_TEMPLATE, judge_version=judges.judge_version(av.kind),
                       scoring_version=SCORING_VERSION, splits=splits or ["dev", "val", "hidden"], config=config or {},
                       status="pending", baseline_run_id=baseline_run_id, progress={"done": 0, "total": 0})
    s.add(run)
    s.flush()
    return run


def execute_run(run_id: str) -> None:
    ACTIVE.add(run_id)
    try:
        _execute_run(run_id)
    finally:
        ACTIVE.discard(run_id)
        CANCEL.discard(run_id)


def _close(run_id: str, status: str, error: str = "", skipped: list | None = None) -> None:
    with session() as s:
        r = s.get(BenchmarkRun, run_id)
        m = metrics(s, run_id)
        if error:
            m["error"] = error
        if skipped:
            m["skipped_tasks"] = skipped
        r.metrics, r.status, r.ended_at = m, status, time.time()


def _execute_run(run_id: str) -> None:
    with session() as s:
        run = s.get(BenchmarkRun, run_id)
        if run.status != "pending":
            return
        run.status, run.started_at = "running", time.time()
        samples = samples_of(s, run.dataset_version_id, run.splits)
        run.progress = {"done": 0, "total": len(samples)}

    def cancelled() -> bool:
        return run_id in CANCEL

    skipped: list[str] = []
    try:
        for i, smp in enumerate(samples, 1):
            if cancelled():
                break
            with session() as s:
                task = s.get(Task, smp.task_id)
                av = s.get(AgentVersion, run.agent_version_id)
                exe = execution.execute(s, task, av, context="benchmark", cfg=dict(run.config), reuse_cache=True,
                                        should_cancel=cancelled)
                if (exe.error or {}).get("type") == "version_changed":
                    raise RuntimeError(exe.error["message"])
                if not annotation.should_evaluate(exe):
                    if cancelled():
                        break
                    skipped.append(task.id)                # this one run was cancelled by hand
                else:
                    _record(s, run_id, smp, task, exe)
                r = s.get(BenchmarkRun, run_id)
                r.progress = {"done": i, "total": len(samples)}
        _close(run_id, "cancelled" if cancelled() else "done", skipped=skipped)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        _close(run_id, "failed", str(e)[:500], skipped)


def _record(s: Session, run_id: str, smp: DatasetSample, task: Task, exe) -> None:
    # score against the rubric version frozen into the dataset sample (reproducible)
    # a cached annotation counts only if rubric, judges and scoring all match (spec v2 §4.1)
    r = s.get(BenchmarkRun, run_id)
    last = next((a for a in reversed(annotation.annotations(s, exe.id))
                 if (smp.rubric_id is None or a.rubric_id == smp.rubric_id)
                 and a.judge_version == r.judge_version and a.scoring_version == r.scoring_version
                 and annotation.reusable(a)), None) \
        or annotation.evaluate(s, exe, rubric_id=smp.rubric_id)
    fin = annotation.final_verdict(s, exe.id)
    if fin.get("source") == "ai_annotation" or fin.get("annotation_id") != last.id:
        fin = {"success": last.success, "weighted_score": last.weighted_score, "failure_category": last.failure_category} \
            if fin.get("source") == "ai_annotation" else fin
    s.add(EvaluationResult(id=new_id("er"), benchmark_run_id=run_id, task_id=task.id, execution_id=exe.id,
                           split=smp.split, success=bool(fin["success"]), weighted_score=float(fin["weighted_score"]),
                           hard_pass=bool(last.hard_pass), failure_category=fin.get("failure_category") or "",
                           latency_s=exe.latency_s, cost_usd=exe.est_cost_usd, retry_count=exe.retry_count))


def start(run_id: str, background: bool = True) -> None:
    if background:
        ACTIVE.add(run_id)
        threading.Thread(target=execute_run, args=(run_id,), daemon=True).start()
    else:
        execute_run(run_id)


def request_cancel(s: Session, run: BenchmarkRun) -> str:
    if run.status not in ("pending", "running"):
        raise ValueError(f"this benchmark already finished ({run.status})")
    if run.id in ACTIVE:
        CANCEL.add(run.id)
        return "cancel_requested"
    run.status, run.ended_at, run.metrics = "cancelled", time.time(), metrics(s, run.id)
    s.flush()
    return "cancelled"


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
    hidden = visibility.hidden_task_ids(s)
    rows = []
    for r in results(s, run.id):
        t = s.get(Task, r.task_id)
        locked = r.split == "hidden" or r.task_id in hidden
        rows.append({**r.to_dict(), "title": visibility.MASK if locked else t.title,
                     "subcategory": t.subcategory, "parent_category": t.parent_category, "difficulty": t.difficulty,
                     "origin": t.origin})
    d["results"] = rows
    return d


def comparability(runs: list[BenchmarkRun]) -> list[dict]:
    """Reasons why score differences between these runs may not be caused by the agent."""
    out = []
    for kind, field, text in (("judge_version", "judge_version", "These runs were scored by different judge versions."),
                              ("scoring_version", "scoring_version", "These runs used different scoring rules."),
                              ("dataset_version", "dataset_version_id", "These runs used different dataset versions.")):
        values = sorted({getattr(r, field) for r in runs})
        if len(values) > 1:
            out.append({"type": kind, "message": text, "values": values})
    return out


def compare(s: Session, ids: list[str]) -> dict:
    runs = [s.get(BenchmarkRun, i) for i in ids]
    runs = [r for r in runs if r]
    labels: list[str] = []
    for r in runs:
        base = label = s.get(AgentVersion, r.agent_version_id).label
        n = 2
        while label in labels:
            label, n = f"{base} #{n}", n + 1
        labels.append(label)
    by_task: dict[str, dict] = {}
    hidden = visibility.hidden_task_ids(s)
    for r, label in zip(runs, labels):
        for e in results(s, r.id):
            t = s.get(Task, e.task_id)
            locked = e.split == "hidden" or e.task_id in hidden
            row = by_task.setdefault(e.task_id, {"task_id": e.task_id, "title": visibility.MASK if locked else t.title,
                                                 "subcategory": t.subcategory, "parent_category": t.parent_category,
                                                 "difficulty": t.difficulty, "origin": t.origin, "split": e.split, "scores": {}})
            row["scores"][label] = {"success": e.success, "score": e.weighted_score, "execution_id": e.execution_id,
                                    "failure_category": e.failure_category}
    return {"runs": [{**r.to_dict(), "label": l} for r, l in zip(runs, labels)], "labels": labels,
            "warnings": comparability(runs),
            "tasks": sorted(by_task.values(), key=lambda x: (x["subcategory"], x["title"]))}
