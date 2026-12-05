"""Overview KPIs, failure analysis (Module 8 input) and improvement records."""
from __future__ import annotations

import time

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core import config
from ..core.ids import new_id
from ..evaluation.scoring import FAILURE_TAXONOMY
from ..models import (AgentVersion, Annotation, BenchmarkRun, DatasetVersion, Execution, HumanReview,
                      ImprovementRecord, ReviewItem, Task)
from . import annotation, llm, visibility


def _final_rows(s: Session, context: str | None = None) -> list[dict]:
    q = select(Execution)
    if context:
        q = q.where(Execution.context == context)
    rows = []
    avs = {a.id: a for a in s.scalars(select(AgentVersion))}
    tasks = {t.id: t for t in s.scalars(select(Task))}
    hidden = visibility.hidden_task_ids(s)
    for e in s.scalars(q):
        fin = annotation.final_verdict(s, e.id)
        if not fin:
            continue
        t = tasks.get(e.task_id)
        rows.append({"execution_id": e.id, "agent": avs[e.agent_version_id].label, "mode": e.mode, "origin": e.origin,
                     "status": e.status, "success": fin["success"], "score": fin["weighted_score"],
                     "failure_category": fin.get("failure_category") or "", "category": t.subcategory if t else "",
                     "parent": t.parent_category if t else "", "difficulty": t.difficulty if t else "",
                     "task_id": e.task_id, "title": visibility.MASK if e.task_id in hidden else (t.title if t else ""),
                     "hidden": e.task_id in hidden, "created_at": e.created_at,
                     "latency_s": e.latency_s, "cost": e.est_cost_usd, "verified": fin["source"] == "human_review"})
    return rows


def overview(s: Session) -> dict:
    rows = _final_rows(s)
    runs = list(s.scalars(select(BenchmarkRun).where(BenchmarkRun.status == "done").order_by(BenchmarkRun.created_at)))
    avs = {a.id: a for a in s.scalars(select(AgentVersion))}
    trend = []
    for r in runs:
        trend.append({"run_id": r.id, "label": avs[r.agent_version_id].label, "name": r.name, "created_at": r.created_at,
                      "success_rate": r.metrics.get("success_rate"), "avg_quality": r.metrics.get("avg_quality")})
    cats: dict = {}
    for t in s.scalars(select(Task)):
        cats.setdefault(t.parent_category or "Other", {}).setdefault(t.subcategory, 0)
        cats[t.parent_category or "Other"][t.subcategory] += 1
    fails: dict = {}
    for r in rows:
        if not r["success"]:
            k = r["failure_category"] or "Unclassified"
            fails[k] = fails.get(k, 0) + 1
    n = len(rows) or 1
    recent = sorted(rows, key=lambda r: -r["created_at"])[:12]
    return {
        "kpi": {
            "total_tasks": s.scalar(select(func.count()).select_from(Task)),
            "total_executions": s.scalar(select(func.count()).select_from(Execution)),
            "real_executions": s.scalar(select(func.count()).select_from(Execution).where(Execution.mode == "real")),
            "task_success_rate": round(sum(r["success"] for r in rows) / n, 4),
            "avg_quality": round(sum(r["score"] for r in rows) / n, 4),
            "pending_reviews": s.scalar(select(func.count()).select_from(ReviewItem).where(ReviewItem.status == "open")),
            "active_dataset_versions": s.scalar(select(func.count()).select_from(DatasetVersion).where(DatasetVersion.status.in_(["published", "frozen"]))),
            "latest_benchmark": trend[-1] if trend else None,
        },
        "trend": trend,
        "categories": cats,
        "failures": fails,
        "recent": recent,
        "by_origin": {o: sum(1 for r in rows if r["origin"] == o) for o in sorted({r["origin"] for r in rows})},
    }


def same_agent(label: str, wanted: str) -> bool:
    """Every real build has its own label (REAL·1a2b3c); asking for "REAL" means all of them."""
    return label == wanted or label.split("·")[0] == wanted


def failures(s: Session, agent: str | None = None, run_ids: list[str] | None = None) -> dict:
    rows = _final_rows(s)
    if run_ids:
        from ..models import EvaluationResult
        ex_ids = {e.execution_id for e in s.scalars(select(EvaluationResult).where(EvaluationResult.benchmark_run_id.in_(run_ids)))}
        rows = [r for r in rows if r["execution_id"] in ex_ids]
    if agent:
        rows = [r for r in rows if same_agent(r["agent"], agent)]
    failed = [r for r in rows if not r["success"]]
    agents = sorted({r["agent"] for r in rows})
    cats = sorted({r["category"] for r in rows})
    heat = []
    for i, c in enumerate(cats):
        for j, a in enumerate(agents):
            sub = [r for r in rows if r["category"] == c and r["agent"] == a]
            if sub:
                heat.append([j, i, round(1 - sum(x["success"] for x in sub) / len(sub), 3), len(sub)])
    by_fc: dict = {}
    for r in failed:
        by_fc.setdefault(r["failure_category"] or "Unclassified", []).append(r)
    return {
        "taxonomy": FAILURE_TAXONOMY,
        "total": len(rows), "failed": len(failed),
        "by_category": {k: len(v) for k, v in sorted(by_fc.items(), key=lambda kv: -len(kv[1]))},
        "by_agent": {a: {k: sum(1 for r in failed if r["agent"] == a and (r["failure_category"] or "Unclassified") == k)
                         for k in by_fc} for a in agents},
        "by_task_type": {c: round(sum(1 for r in rows if r["category"] == c and not r["success"]) / max(1, sum(1 for r in rows if r["category"] == c)), 3) for c in cats},
        "by_difficulty": {d: round(sum(1 for r in rows if r["difficulty"] == d and not r["success"]) / max(1, sum(1 for r in rows if r["difficulty"] == d)), 3)
                          for d in ("easy", "medium", "hard") if any(r["difficulty"] == d for r in rows)},
        "heatmap": {"agents": agents, "categories": cats, "cells": heat},
        "examples": {k: sorted(v, key=lambda r: r["score"])[:5] for k, v in by_fc.items()},
    }


SUGGEST = {
    "Constraint Violation": "让生成参数直接继承解析出的时长 / 画幅，并在导出前用规则 Judge 自检；不满足时自动重渲染。",
    "Tool Usage": "为渲染与导出工具增加指数退避重试和幂等任务 ID，失败时保留中间结果以便断点续跑。",
    "Planning": "在分镜规划后增加一致性检查：主体 / 场景必须覆盖需求中的全部实体，否则重新规划。",
    "Intent Understanding": "在需求解析阶段输出结构化槽位并回显给用户确认；缺失主体或场景时先澄清再执行。",
    "Quality": "对动作和风格类失败样本加入提示词模板与参考图；对困难动作启用多候选生成 + VLM 选优。",
    "Delivery": "导出后校验文件可解码与 moov 位置，失败自动重新封装。",
    "Execution": "为长任务增加超时预算与进度心跳，超时自动降级为分段生成。",
}


def suggest(s: Session, run_id: str) -> list[ImprovementRecord]:
    run = s.get(BenchmarkRun, run_id)
    av = s.get(AgentVersion, run.agent_version_id)
    m = run.metrics or {}
    out = []
    worst_cat = ", ".join(f"{c} {v:.0%}" for c, v in sorted(m.get("category_success", {}).items(), key=lambda kv: kv[1])[:2])
    for fc, cnt in list(m.get("failure_categories", {}).items())[:3]:
        if fc in ("Unclassified",) or cnt < 1:
            continue
        from ..models import EvaluationResult
        ex = [e.execution_id for e in s.scalars(select(EvaluationResult).where(EvaluationResult.benchmark_run_id == run_id,
                                                                              EvaluationResult.failure_category == fc)).all()][:6]
        proposal = SUGGEST.get(fc, "人工分析代表性样本后制定方案。")
        by = "ai-template"
        if llm.available():
            try:
                q = llm.chat_json("You are a video-agent product engineer. Reply JSON {\"proposal\": \"...\"} in Chinese, 1-2 sentences, concrete.",
                                  f"Agent {av.key}. Failure category {fc} occurs {cnt} times. Weakest task categories: {worst_cat}. Suggest a fix.")
                proposal, by = q.get("proposal") or proposal, "ai-llm"
            except Exception:
                pass
        rec = ImprovementRecord(id=new_id("imp"), title=f"{av.label} · {fc}（{cnt} 例）",
                                problem=f"{av.key} 在基准 {run.name} 中有 {cnt} 个任务失败于 {fc}：{FAILURE_TAXONOMY.get(fc, '')}。最弱类别：{worst_cat}",
                                evidence={"benchmark_run_id": run_id, "execution_ids": ex}, proposal=proposal, proposed_by=by,
                                status="proposed", before_agent_version=av.key, before_run_id=run_id)
        s.add(rec)
        out.append(rec)
    s.flush()
    return out


def verify(s: Session, rec: ImprovementRecord, after_run_id: str, who: str) -> ImprovementRecord:
    before, after = s.get(BenchmarkRun, rec.before_run_id), s.get(BenchmarkRun, after_run_id)
    mb, ma = before.metrics, after.metrics
    cats = sorted(set(mb.get("category_success", {})) | set(ma.get("category_success", {})))
    delta = {c: round(ma.get("category_success", {}).get(c, 0) - mb.get("category_success", {}).get(c, 0), 4) for c in cats}
    rec.after_run_id = after_run_id
    rec.after_agent_version = s.get(AgentVersion, after.agent_version_id).key
    rec.outcome = {"success_rate": [mb.get("success_rate"), ma.get("success_rate")],
                   "avg_quality": [mb.get("avg_quality"), ma.get("avg_quality")],
                   "improved_categories": {c: d for c, d in delta.items() if d > 0.001},
                   "regressed_categories": {c: d for c, d in delta.items() if d < -0.001},
                   "regression_rate": ma.get("regression_rate"), "regressed_tasks": ma.get("regressed_tasks", []),
                   "verified_at": time.time()}
    rec.status, rec.decided_by = "verified", who
    s.flush()
    return rec


def agreement(s: Session) -> dict:
    """AI vs human on the same runs, per judge version (spec v2 §4.5). The human review is the reference.

    Only each run's latest review counts; rejected samples have no verdict to compare; reviews written by the
    seed script are not human judgement. A review of a run the AI could not judge (verdict needs_review, or a judge
    that did not run) has nothing to agree with: it is counted apart. Mock runs are shown separately and never
    decide anything."""
    latest: dict[str, HumanReview] = {}
    for hr in s.scalars(select(HumanReview).order_by(HumanReview.created_at)):
        if not hr.reviewer.startswith("seed-"):
            latest[hr.execution_id] = hr
    groups: dict[tuple, list] = {}
    no_verdict: dict[tuple, int] = {}
    for eid, hr in latest.items():
        ann, exe = s.get(Annotation, hr.annotation_id), s.get(Execution, eid)
        if hr.decision == "reject_sample" or not ann or not exe:
            continue
        key = (ann.judge_version, "real" if exe.mode == "real" and exe.origin == "real" else "mock")
        groups.setdefault(key, [])
        if ann.verdict == "needs_review" or not annotation.reusable(ann):
            no_verdict[key] = no_verdict.get(key, 0) + 1
            continue
        changed = {o["code"]: o["to"] for o in hr.overrides or []}
        diffs = []
        for r in ann.results or []:
            if r.get("score") is None:
                continue
            human = changed.get(r["code"], r["score"])
            if human is not None:
                diffs.append((r.get("dimension") or r["code"], abs(human - r["score"])))
        groups[key].append((ann.success == hr.final_success, diffs))
    rows = []
    for (judge_version, origin), items in sorted(groups.items()):
        n = len(items)
        by_dim: dict[str, list] = {}
        for _, diffs in items:
            for dim, d in diffs:
                by_dim.setdefault(dim, []).append(d)
        rate = sum(same for same, _ in items) / n if n else None
        conclusive = origin == "real" and n >= config.AGREEMENT_MIN_SAMPLES
        rows.append({"judge_version": judge_version, "origin": origin, "n": n,
                     "agreement": round(rate, 4) if n else None, "no_verdict": no_verdict.get((judge_version, origin), 0),
                     "score_diff": {k: round(sum(v) / len(v), 4) for k, v in sorted(by_dim.items())},
                     "conclusive": conclusive, "meets_target": rate >= config.AGREEMENT_TARGET if conclusive else None})
    return {"target": config.AGREEMENT_TARGET, "min_samples": config.AGREEMENT_MIN_SAMPLES, "rows": rows}
