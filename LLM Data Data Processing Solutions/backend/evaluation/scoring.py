"""scoring-v1 (spec §5.5), failure taxonomy (Module 5) and review-policy-v1 (spec §5.8). Pure functions."""
from __future__ import annotations

from ..core.ids import bucket

SUCCESS_THRESHOLD = 0.70
NA_LIMIT = 0.30
LOW_CONF = 0.70
CONFLICT = 0.5

FAILURE_TAXONOMY = {
    "Intent Understanding": "未理解用户目标",
    "Planning": "任务拆解或执行计划错误",
    "Tool Usage": "工具调用失败",
    "Execution": "执行中断、异常或超时",
    "Quality": "最终视频质量不达标",
    "Constraint Violation": "时长、比例等要求不满足",
    "Delivery": "文件损坏、保存或交付失败",
}


def merge(criteria: list[dict], judged: list[list[dict]]) -> tuple[list[dict], list[dict]]:
    """Combine judges per criterion. Primary = first judge with a non-N/A score.
    Returns (rows, conflicts)."""
    by_code: dict[str, list[dict]] = {}
    for results in judged:
        for r in results:
            by_code.setdefault(r["code"], []).append(r)
    rows, conflicts = [], []
    for c in criteria:
        rs = by_code.get(c["code"], [])
        scored = [r for r in rs if r["score"] is not None]
        main = scored[0] if scored else (rs[0] if rs else {"score": None, "evidence": "not evaluated", "confidence": 0.0,
                                                          "judge": "none", "judge_version": ""})
        if len(scored) >= 2 and max(r["score"] for r in scored) - min(r["score"] for r in scored) >= CONFLICT:
            conflicts.append({"code": c["code"], "judges": [(r["judge"], r["score"]) for r in scored]})
        score = main["score"]
        if score is None:
            passed = None
        elif c["type"] == "hard":
            passed = score >= 1.0
        else:
            passed = score >= c["threshold"]
        rows.append({"code": c["code"], "dimension": c["dimension"], "description": c["description"], "type": c["type"],
                     "weight": c["weight"], "threshold": c["threshold"], "verification": c["verification"],
                     "score": score, "na": score is None, "passed": passed, "evidence": main["evidence"],
                     "confidence": main["confidence"], "judge": main["judge"], "judge_version": main["judge_version"],
                     "all_judges": [{k: r[k] for k in ("judge", "score", "confidence", "evidence")} for r in rs]})
    return rows, conflicts


def score(rows: list[dict], exec_status: str) -> dict:
    applicable = [r for r in rows if not r["na"]]
    wsum = sum(r["weight"] for r in applicable)
    weighted = sum(r["weight"] * r["score"] for r in applicable) / wsum if wsum else 0.0
    na_weight = sum(r["weight"] for r in rows if r["na"]) / (sum(r["weight"] for r in rows) or 1)
    hard = [r for r in rows if r["type"] == "hard"]
    hard_pass = all(r["passed"] for r in hard if not r["na"]) and not any(r["na"] for r in hard)
    success = exec_status == "succeeded" and hard_pass and weighted >= SUCCESS_THRESHOLD
    verdict = "pass" if success else "fail"
    if na_weight > NA_LIMIT:
        verdict = "needs_review"
    conf = min([r["confidence"] for r in applicable], default=0.0)
    return {"weighted_score": round(weighted, 4), "hard_pass": hard_pass, "success": success, "verdict": verdict,
            "na_weight": round(na_weight, 3), "confidence": round(conf, 3)}


def classify_failure(rows: list[dict], exec_status: str, error: dict, manifest: dict | None) -> tuple[str, str]:
    if exec_status == "timeout":
        return "Execution", error.get("message", "timeout")
    if exec_status in ("failed", "cancelled"):
        et = (error or {}).get("type", "")
        if et == "tool_error":
            return "Tool Usage", f"{error.get('tool')}: {error.get('message')}"
        if et in ("unavailable", "no_output", "cost_cap", "interrupted", "version_changed"):
            return "Execution", error.get("message", et)
        return "", (error or {}).get("message", "unknown failure")
    failed = [r for r in rows if r["passed"] is False]
    if not failed:
        return "", ""
    by_dim = {r["dimension"] for r in failed}
    if "Playable file" in by_dim:
        return "Delivery", next(r["evidence"] for r in failed if r["dimension"] == "Playable file")
    hard_fail = [r for r in failed if r["type"] == "hard"]
    if hard_fail:
        return "Constraint Violation", "；".join(f"{r['dimension']}：{r['evidence']}" for r in hard_fail)
    if manifest and manifest.get("planning_error"):
        return "Planning", "规划阶段遗漏了主体与场景（见 plan_shots 工具调用警告）"
    if by_dim & {"Subject", "Setting"}:
        return "Intent Understanding", "；".join(f"{r['dimension']}：{r['evidence']}" for r in failed if r["dimension"] in ("Subject", "Setting"))
    return "Quality", "；".join(f"{r['dimension']}：{r['evidence']}" for r in failed)


def review_reasons(execution_id: str, rows: list[dict], verdict: dict, conflicts: list, category: str,
                   exec_status: str, split: str | None = None) -> list[str]:
    reasons = []
    if any((r["confidence"] < LOW_CONF) and not r["na"] for r in rows):
        reasons.append("low_confidence")
    if conflicts:
        reasons.append("judge_conflict")
    if split == "hidden":
        reasons.append("hidden_set_gate")
    if exec_status not in ("succeeded",) and not category:
        reasons.append("unknown_failure")
    if verdict["na_weight"] > NA_LIMIT:
        reasons.append("insufficient_evidence")
    if bucket(execution_id, 10) == 0:
        reasons.append("spot_check")
    return reasons
