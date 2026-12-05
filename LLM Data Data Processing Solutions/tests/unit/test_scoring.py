"""scoring-v1 and the rule judge (spec §5.5)."""
from backend.evaluation import judges, scoring


def crit(code, dim, typ, w, ver, expected="", th=None):
    return {"code": code, "dimension": dim, "description": dim, "type": typ, "weight": w,
            "threshold": th if th is not None else (1.0 if typ == "hard" else 0.6), "verification": ver, "expected": expected}


HARD = [crit("C1", "Duration", "hard", 15, "rule:duration", "10"), crit("C2", "Aspect ratio", "hard", 10, "rule:aspect_ratio", "16:9"),
        crit("C3", "Playable file", "hard", 20, "rule:playable", "True")]


def by_code(rs):
    return {r["code"]: r["score"] for r in rs}


def test_duration_tolerance(clip_factory):
    ok = judges.rule_judge(HARD, clip_factory(10.3, 320, 180), [], "succeeded")
    assert by_code(ok) == {"C1": 1.0, "C2": 1.0, "C3": 1.0}
    short = judges.rule_judge(HARD, clip_factory(6, 320, 180), [], "succeeded")
    assert by_code(short)["C1"] == 0.0


def test_approximate_duration_allows_15_percent(clip_factory):
    c = [crit("C1", "Duration", "hard", 15, "rule:duration", "10~")]
    assert by_code(judges.rule_judge(c, clip_factory(11.2, 320, 180), [], "succeeded"))["C1"] == 1.0
    c2 = [crit("C1", "Duration", "hard", 15, "rule:duration", "10")]
    assert by_code(judges.rule_judge(c2, clip_factory(11.2, 320, 180), [], "succeeded"))["C1"] == 0.0


def test_aspect_and_resolution(clip_factory):
    v = clip_factory(2, 360, 640)
    c = [crit("C1", "Aspect ratio", "hard", 10, "rule:aspect_ratio", "9:16"), crit("C2", "Resolution", "hard", 5, "rule:resolution", "720")]
    assert by_code(judges.rule_judge(c, v, [], "succeeded")) == {"C1": 1.0, "C2": 0.0}


def test_audio_and_subtitles(clip_factory):
    c = [crit("C1", "Audio / narration", "hard", 5, "rule:audio", "True"), crit("C2", "Subtitles", "hard", 5, "rule:subtitles", "True")]
    assert by_code(judges.rule_judge(c, clip_factory(2, audio=True), [{"kind": "subtitle"}], "succeeded")) == {"C1": 1.0, "C2": 1.0}
    assert by_code(judges.rule_judge(c, clip_factory(2), [], "succeeded")) == {"C1": 0.0, "C2": 0.0}


def test_failed_execution_scores_zero():
    r = judges.rule_judge(HARD, None, [], "failed")
    assert all(x["score"] == 0.0 for x in r)


def rows(scores, conf=1.0):
    cs = HARD + [crit("C4", "Subject", "soft", 15, "vlm:subject"), crit("C5", "Style", "soft", 10, "vlm:style")]
    judged = [[{"code": c["code"], "score": s, "evidence": "", "confidence": conf, "judge": "t", "judge_version": "t"}
               for c, s in zip(cs, scores)]]
    return scoring.merge(cs, judged)[0]


def test_success_needs_all_hard_and_threshold():
    assert scoring.score(rows([1, 1, 1, 1, 1]), "succeeded")["success"] is True
    v = scoring.score(rows([0, 1, 1, 1, 1]), "succeeded")
    assert v["success"] is False and v["hard_pass"] is False and v["weighted_score"] > 0.7
    low = scoring.score(rows([1, 1, 1, 0, 0]), "succeeded")
    assert low["hard_pass"] is True and low["weighted_score"] < 0.75
    assert scoring.score(rows([1, 1, 1, 1, 1]), "failed")["success"] is False


def test_na_weight_routes_to_review_and_confidence_is_min():
    v = scoring.score(rows([1, 1, 1, None, None]), "succeeded")
    assert v["na_weight"] == round(25 / 70, 3) and v["verdict"] == "needs_review"
    assert scoring.score(rows([1, 1, 1, 1, 1], conf=0.55), "succeeded")["confidence"] == 0.55


def test_failure_classification():
    r = rows([0, 1, 1, 1, 1])
    assert scoring.classify_failure(r, "succeeded", {}, None)[0] == "Constraint Violation"
    assert scoring.classify_failure(r, "failed", {"type": "tool_error", "tool": "x", "message": "503"}, None)[0] == "Tool Usage"
    assert scoring.classify_failure(rows([1, 1, 0, 1, 1]), "succeeded", {}, None)[0] == "Delivery"
    assert scoring.classify_failure(rows([1, 1, 1, 0, 1]), "succeeded", {}, None)[0] == "Intent Understanding"
    assert scoring.classify_failure(rows([1, 1, 1, 1, 0]), "succeeded", {}, None)[0] == "Quality"


def test_judge_conflict_detected():
    cs = [crit("C1", "Subject", "soft", 10, "vlm:subject")]
    _, conflicts = scoring.merge(cs, [[{"code": "C1", "score": 1.0, "evidence": "", "confidence": 0.9, "judge": "a", "judge_version": ""}],
                                      [{"code": "C1", "score": 0.25, "evidence": "", "confidence": 0.9, "judge": "b", "judge_version": ""}]])
    assert conflicts and conflicts[0]["code"] == "C1"
