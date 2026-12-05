"""Module 5: AI annotation + review queue + human review. Annotations and reviews are append-only;
the final verdict is computed at read time (human review > latest annotation)."""
from __future__ import annotations

import statistics

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.ids import new_id
from ..core.versions import SCORING_VERSION
from ..evaluation import judges, scoring
from ..models import (Annotation, Artifact, DatasetSample, DatasetVersion, Execution, HumanReview, ReviewItem,
                      Rubric, RubricCriterion)
from . import rubric as rubsvc


def _split_of(s: Session, task_id: str) -> str | None:
    row = s.execute(select(DatasetSample.split).join(DatasetVersion, DatasetVersion.id == DatasetSample.version_id)
                    .where(DatasetSample.task_id == task_id).order_by(DatasetVersion.created_at.desc())).first()
    return row[0] if row else None


# evidence the VLM judge writes when it did not actually score a criterion
UNSCORED = ("VLM judge error:", "VLM judge unavailable", "judge returned no result")


def reusable(ann: Annotation) -> bool:
    """A cached annotation may stand in for a new one only if every judge really scored."""
    for row in ann.results or []:
        for e in [row, *row.get("all_judges", [])]:
            if str(e.get("evidence", "")).startswith(UNSCORED):
                return False
    return True


def ran_status(exe: Execution) -> str:
    """"needs_review" is a finished, successful run whose verdict is waiting for a human."""
    return "succeeded" if exe.status == "needs_review" else exe.status


def should_evaluate(exe: Execution) -> bool:
    """A run that a user cancelled says nothing about the agent. One stopped by the cost cap does."""
    if exe.status in ("pending", "running"):
        return False
    return exe.status != "cancelled" or (exe.error or {}).get("type") == "cost_cap"


def evaluate(s: Session, exe: Execution, rubric_id: str | None = None, use_vlm_on_mock: bool = False) -> Annotation:
    if not should_evaluate(exe):
        raise ValueError(f"nothing to score: this execution is {exe.status}")
    status = ran_status(exe)
    rb = s.get(Rubric, rubric_id) if rubric_id else rubsvc.latest_approved(s, exe.task_id)
    if rb is None or rb.task_id != exe.task_id:
        raise ValueError("no approved rubric for this task" if not rubric_id else "rubric does not belong to this task")
    if rb.status != "approved":
        raise ValueError(f"rubric v{rb.version} is a draft: approve it before scoring with it")
    crits = [c.to_dict() for c in s.scalars(select(RubricCriterion).where(RubricCriterion.rubric_id == rb.id).order_by(RubricCriterion.code))]
    arts = [a.to_dict() for a in s.scalars(select(Artifact).where(Artifact.execution_id == exe.id))]
    video = next((a["path"] for a in arts if a["kind"] == "video" and a["label"] in ("Final film",) ), None) \
        or next((a["path"] for a in arts if a["kind"] == "video"), None)
    manifest = (exe.output or {}).get("manifest")
    judged = [judges.rule_judge(crits, video, arts, status)]
    names = ["rule"]
    if exe.mode == "mock":
        judged.append(judges.heuristic_judge(crits, manifest, status))
        names.append("heuristic")
        if use_vlm_on_mock:
            judged.append(judges.vlm_judge(crits, video, status))
            names.append("vlm")
    else:
        judged.append(judges.vlm_judge(crits, video, status))
        names.append("vlm")
    rows, conflicts = scoring.merge(crits, judged)
    v = scoring.score(rows, status)
    cat, reason = scoring.classify_failure(rows, status, exe.error or {}, manifest) if not v["success"] else ("", "")
    split = _split_of(s, exe.task_id) if exe.context != "benchmark" else None
    reasons = scoring.review_reasons(exe.id, rows, v, conflicts, cat, status, split)
    ann = Annotation(id=new_id("ann"), execution_id=exe.id, rubric_id=rb.id, judge="+".join(names),
                     judge_version=judges.judge_version(exe.mode, use_vlm_on_mock),
                     scoring_version=SCORING_VERSION, results=rows,
                     weighted_score=v["weighted_score"], hard_pass=v["hard_pass"], success=v["success"], verdict=v["verdict"],
                     failure_category=cat, failure_reason=reason[:1000], confidence=v["confidence"],
                     review_reasons=reasons + ([f"conflict:{c['code']}" for c in conflicts]))
    s.add(ann)
    if status == "succeeded":          # the judges could not reach a verdict: the run waits for a human
        exe.status = "needs_review" if v["verdict"] == "needs_review" else "succeeded"
    s.flush()
    if reasons:
        open_item = s.scalar(select(ReviewItem).where(ReviewItem.execution_id == exe.id, ReviewItem.status == "open"))
        if open_item:
            open_item.reasons, open_item.annotation_id = reasons, ann.id
        else:
            pri = 1 if ("hidden_set_gate" in reasons or "judge_conflict" in reasons or "unknown_failure" in reasons) else 2
            s.add(ReviewItem(id=new_id("rev"), execution_id=exe.id, annotation_id=ann.id, reasons=reasons, priority=pri))
    s.flush()
    return ann


def annotations(s: Session, execution_id: str) -> list[Annotation]:
    return list(s.scalars(select(Annotation).where(Annotation.execution_id == execution_id).order_by(Annotation.created_at)))


def reviews(s: Session, execution_id: str) -> list[HumanReview]:
    return list(s.scalars(select(HumanReview).where(HumanReview.execution_id == execution_id).order_by(HumanReview.created_at)))


def final_verdict(s: Session, execution_id: str) -> dict | None:
    hr = s.scalar(select(HumanReview).where(HumanReview.execution_id == execution_id).order_by(HumanReview.created_at.desc()).limit(1))
    ann = s.scalar(select(Annotation).where(Annotation.execution_id == execution_id).order_by(Annotation.created_at.desc()).limit(1))
    if hr:
        return {"source": "human_review", "origin": "human_verified", "success": hr.final_success, "weighted_score": hr.final_score,
                "failure_category": hr.final_failure_category, "review_id": hr.id, "annotation_id": hr.annotation_id,
                "reviewer": hr.reviewer, "decision": hr.decision}
    if ann:
        return {"source": "ai_annotation", "origin": "ai", "success": ann.success, "weighted_score": ann.weighted_score,
                "failure_category": ann.failure_category, "verdict": ann.verdict, "annotation_id": ann.id,
                "hard_pass": ann.hard_pass, "confidence": ann.confidence}
    return None


def submit_review(s: Session, execution_id: str, reviewer: str, decision: str, overrides: list[dict], notes: str,
                  failure_category: str | None = None) -> HumanReview:
    exe = s.get(Execution, execution_id)
    ann = annotations(s, execution_id)[-1]
    rows = [dict(r) for r in ann.results]
    applied = []
    for o in overrides or []:
        for r in rows:
            if r["code"] == o["code"]:
                applied.append({"code": r["code"], "from": r["score"], "to": o["score"], "reason": o.get("reason", "")})
                r["score"], r["na"] = o["score"], o["score"] is None
                r["passed"] = None if r["score"] is None else (r["score"] >= 1.0 if r["type"] == "hard" else r["score"] >= r["threshold"])
                r["judge"], r["confidence"] = "human", 1.0
    status = ran_status(exe)
    v = scoring.score(rows, status)
    success = v["success"] if decision != "reject_sample" else False
    cat = failure_category if failure_category is not None else (
        "" if success else scoring.classify_failure(rows, status, exe.error or {}, (exe.output or {}).get("manifest"))[0])
    hr = HumanReview(id=new_id("hr"), execution_id=execution_id, annotation_id=ann.id, reviewer=reviewer or "reviewer",
                     decision=decision, overrides=applied, final_success=success, final_score=v["weighted_score"],
                     final_failure_category=cat, notes=notes or "")
    s.add(hr)
    if exe.status == "needs_review":
        exe.status = "succeeded"
    for it in s.scalars(select(ReviewItem).where(ReviewItem.execution_id == execution_id, ReviewItem.status == "open")):
        it.status = "done"
    s.flush()
    return hr


def rescore(s: Session, exe: Execution, n: int) -> dict:
    """Score the same artifact n times with the same rubric and judges (spec v2 §4.3). Each pass is kept."""
    earlier = annotations(s, exe.id)
    rubric_id = earlier[-1].rubric_id if earlier else None
    made = [evaluate(s, exe, rubric_id=rubric_id) for _ in range(n)]
    ok = [a for a in made if reusable(a)]
    verdicts = [a.verdict for a in ok]
    scores = [a.weighted_score for a in ok]
    agreement = max(verdicts.count(v) for v in set(verdicts)) / len(verdicts) if verdicts else None
    unstable = len(set(verdicts)) > 1
    if unstable:
        item = s.scalar(select(ReviewItem).where(ReviewItem.execution_id == exe.id, ReviewItem.status == "open"))
        if item:
            item.reasons, item.priority = [*[r for r in item.reasons if r != "unstable_verdict"], "unstable_verdict"], 1
        else:
            s.add(ReviewItem(id=new_id("rev"), execution_id=exe.id, annotation_id=made[-1].id,
                             reasons=["unstable_verdict"], priority=1))
        s.flush()
    return {"n": n, "scored": len(ok), "verdicts": verdicts, "scores": scores,
            "agreement": round(agreement, 4) if agreement is not None else None,
            "score_mean": round(statistics.fmean(scores), 4) if scores else None,
            "score_std": round(statistics.pstdev(scores), 4) if scores else None, "unstable": unstable,
            "judge_version": made[-1].judge_version if made else "", "annotation_ids": [a.id for a in made]}
