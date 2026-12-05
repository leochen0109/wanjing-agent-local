"""review-policy-v1 (spec §5.8)."""
from backend.core.ids import bucket
from backend.evaluation import scoring


def row(conf=1.0, na=False):
    return {"code": "C1", "confidence": conf, "na": na, "type": "soft", "weight": 10, "score": None if na else 1.0}


V = {"na_weight": 0.0}


def eid_not_spot():
    return next(f"exe_{i}" for i in range(100) if bucket(f"exe_{i}", 10) != 0)


def test_low_confidence():
    assert "low_confidence" in scoring.review_reasons(eid_not_spot(), [row(0.55)], V, [], "", "succeeded")
    assert scoring.review_reasons(eid_not_spot(), [row(0.9)], V, [], "", "succeeded") == []


def test_conflict_hidden_unknown_insufficient():
    e = eid_not_spot()
    assert "judge_conflict" in scoring.review_reasons(e, [row()], V, [{"code": "C1"}], "", "succeeded")
    assert "hidden_set_gate" in scoring.review_reasons(e, [row()], V, [], "", "succeeded", split="hidden")
    assert "unknown_failure" in scoring.review_reasons(e, [row()], V, [], "", "failed")
    assert "insufficient_evidence" in scoring.review_reasons(e, [row()], {"na_weight": 0.4}, [], "", "succeeded")


def test_spot_check_is_deterministic_10_percent():
    ids = [f"exe_{i:04d}" for i in range(2000)]
    hits = [i for i in ids if "spot_check" in scoring.review_reasons(i, [row()], V, [], "", "succeeded")]
    assert 120 <= len(hits) <= 280
    assert hits == [i for i in ids if "spot_check" in scoring.review_reasons(i, [row()], V, [], "", "succeeded")]
