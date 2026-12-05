"""Judges (spec D6). Each returns per-criterion results:
{code, score (0..1 or None for N/A), passed, evidence, confidence, judge, judge_version}."""
from __future__ import annotations

from ..core import media
from ..core.versions import JUDGE_HEURISTIC, JUDGE_RULE, JUDGE_VLM
from ..services import llm

AR = {"16:9": 16 / 9, "9:16": 9 / 16, "1:1": 1.0, "4:3": 4 / 3, "3:4": 3 / 4, "21:9": 21 / 9}


def _r(code, score, evidence, conf, judge, ver):
    return {"code": code, "score": score, "evidence": evidence, "confidence": conf, "judge": judge, "judge_version": ver}


# ------------------------------------------------------------------ rule judge
def rule_judge(criteria: list, video_path: str | None, artifacts: list[dict], status: str) -> list[dict]:
    out = []
    info = media.probe(video_path) if video_path else {}
    ok_decode, why = media.decodable(video_path) if video_path else (False, "no video artifact")
    for c in criteria:
        if c["type"] != "hard":
            continue
        v = c["verification"]
        if status != "succeeded" or not video_path:
            out.append(_r(c["code"], 0.0, f"no deliverable (execution {status})", 1.0, "rule", JUDGE_RULE))
            continue
        if v == "rule:playable":
            out.append(_r(c["code"], 1.0 if ok_decode else 0.0, why, 1.0, "rule", JUDGE_RULE))
        elif v == "rule:duration":
            approx = str(c["expected"]).endswith("~")
            want = float(str(c["expected"]).rstrip("~"))
            got = info.get("duration_s") or 0.0
            tol = max(0.5, (0.15 if approx else 0.05) * want)
            out.append(_r(c["code"], 1.0 if abs(got - want) <= tol else 0.0, f"实际 {got:.2f}s，目标 {want:g}s（容差 ±{tol:.2f}s）", 1.0, "rule", JUDGE_RULE))
        elif v == "rule:aspect_ratio":
            want = AR.get(c["expected"], 16 / 9)
            w, h = info.get("width") or 0, info.get("height") or 1
            got = w / h if h else 0
            ok = abs(got - want) / want <= 0.02
            out.append(_r(c["code"], 1.0 if ok else 0.0, f"实际 {w}x{h}（{got:.3f}），目标 {c['expected']}（{want:.3f}）", 1.0, "rule", JUDGE_RULE))
        elif v == "rule:resolution":
            short = min(info.get("width") or 0, info.get("height") or 0)
            want = int(float(c["expected"]))
            out.append(_r(c["code"], 1.0 if short >= want else 0.0, f"短边 {short}px，要求 ≥ {want}px", 1.0, "rule", JUDGE_RULE))
        elif v == "rule:subtitles":
            has = info.get("has_subtitle_stream") or any(a["kind"] == "subtitle" for a in artifacts)
            out.append(_r(c["code"], 1.0 if has else 0.0, "找到字幕轨 / SRT" if has else "未找到字幕轨或 SRT", 1.0, "rule", JUDGE_RULE))
        elif v == "rule:audio":
            has = bool(info.get("has_audio"))
            out.append(_r(c["code"], 1.0 if has else 0.0, "存在音频轨" if has else "没有音频轨", 1.0, "rule", JUDGE_RULE))
        else:
            out.append(_r(c["code"], None, f"未知规则 {v}", 0.0, "rule", JUDGE_RULE))
    return out


# ------------------------------------------------------------------ heuristic judge (mock manifests only)
def heuristic_judge(criteria: list, manifest: dict | None, status: str) -> list[dict]:
    out = []
    for c in criteria:
        if c["type"] != "soft":
            continue
        aspect = c["verification"].split(":", 1)[1]
        if status != "succeeded" or not manifest:
            out.append(_r(c["code"], 0.0 if status != "succeeded" else None,
                          "no deliverable" if status != "succeeded" else "no mock manifest", 1.0 if status != "succeeded" else 0.0,
                          "heuristic", JUDGE_HEURISTIC))
            continue
        item = (manifest.get("content") or {}).get(aspect)
        if not item:
            out.append(_r(c["code"], None, f"manifest has no '{aspect}'", 0.0, "heuristic", JUDGE_HEURISTIC))
            continue
        conf = 0.55 if (manifest.get("ambiguous") and manifest.get("ambiguous_criterion") == aspect) else 0.9
        score = 1.0 if item["correct"] else 0.0
        if aspect == "style" and not item["correct"]:
            score = 0.25
        out.append(_r(c["code"], score, f"想要「{item['wanted']}」，模拟产物呈现「{item['rendered']}」", conf, "heuristic", JUDGE_HEURISTIC))
    return out


# ------------------------------------------------------------------ VLM judge (qwen3-vl-plus)
VLM_PROMPT = """You are a strict video QA judge. The images are {n} frames sampled evenly across one video, in order.
The video may contain several shots; judge each criterion against the video as a whole (it is met if the shots,
taken together, satisfy it), not against a single frame.
Grade each criterion with a score in {{0, 0.25, 0.5, 0.75, 1}}, short evidence describing what you see, and confidence 0..1.
Criteria (JSON): {crit}
Return JSON only: {{"results":[{{"code":"C1","score":1,"evidence":"...","confidence":0.9}}]}}"""


def vlm_judge(criteria: list, video_path: str | None, status: str) -> list[dict]:
    soft = [c for c in criteria if c["type"] == "soft"]
    if not soft:
        return []
    if status != "succeeded" or not video_path:
        return [_r(c["code"], 0.0, "no deliverable", 1.0, "vlm", JUDGE_VLM) for c in soft]
    if not llm.available():
        return [_r(c["code"], None, "VLM judge unavailable (no DashScope key / offline)", 0.0, "vlm", JUDGE_VLM) for c in soft]
    try:
        d = media.probe(video_path).get("duration_s") or 6.0
        n = max(3, min(10, round(d / 6)))      # ~1 frame per 6 s, 3..10 frames
        imgs = media.frames(video_path, tuple((i + 0.5) / n for i in range(n)), width=480)
        crit = [{"code": c["code"], "dimension": c["dimension"], "expected": c["description"]} for c in soft]
        import json as _j
        res = llm.vision_json(VLM_PROMPT.format(n=len(imgs), crit=_j.dumps(crit, ensure_ascii=False)), imgs)
        by = {r.get("code"): r for r in res.get("results", [])}
        out = []
        for c in soft:
            r = by.get(c["code"])
            if not r:
                out.append(_r(c["code"], None, "judge returned no result", 0.0, "vlm", JUDGE_VLM))
            else:
                sc = max(0.0, min(1.0, float(r.get("score", 0))))
                out.append(_r(c["code"], round(sc * 4) / 4, str(r.get("evidence", ""))[:400], float(r.get("confidence", 0.7)), "vlm", JUDGE_VLM))
        return out
    except Exception as e:  # noqa: BLE001
        return [_r(c["code"], None, f"VLM judge error: {str(e)[:200]}", 0.0, "vlm", JUDGE_VLM) for c in soft]
