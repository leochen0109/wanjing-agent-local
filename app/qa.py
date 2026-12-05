"""V2 Automated Quality Assurance (QA) Engine, Diagnostic Retry Rewriter & Budget Guardrail.

Implements Spec §5 & §10.1:
  - 7 QA dimensions:
      [A] File & stream integrity (ffmpeg / media.probe)
      [B] Visual Quality (20%)
      [C] Prompt Adherence (20%)
      [D] Semantic & State-Transition Consistency across start/mid/end frames (25%)
      [E] Character & Object Consistency against anchor sheets via VLM (15%, or N/A)
      [F] Temporal Consistency via ffmpeg blackdetect/freezedetect + multi-frame VLM (10%)
      [G] Audio-Visual Consistency & speech verification via qwen3.5-omni-plus (10%, lip-sync marked Not Evaluated)
  - Hard-fail override (corrupt file, state contradiction such as lit lamp when narration says extinguished)
  - Diagnostic prompt rewriting per retry (never repeating identical requests)
  - Best-candidate selection across all attempts (including V1 baseline)
  - Per-project CNY budget circuit breaker (default ¥500)
"""
from __future__ import annotations

import base64
import json
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import requests
from PIL import Image

from . import llm, media, settings, store
from .providers.dashscope import redact_secrets

# Spec (third revision) §5.3: seven statuses whose names say what they mean
PENDING, GENERATING, CHECKING = "Pending", "Generating", "Checking"
PASSED, NEEDS_REVIEW, FAILED = "Passed", "Needs Review", "Failed"
APPROVED, REJECTED, SCRIPT_ISSUE = "Approved", "Rejected", "Script Issue"
STATUSES = (PENDING, GENERATING, CHECKING, PASSED, NEEDS_REVIEW, FAILED, APPROVED, REJECTED, SCRIPT_ISSUE)
HUMAN_STATUSES = (APPROVED, REJECTED, SCRIPT_ISSUE)
# old names (V2.0-V2.2) -> new names; migration rewrites status fields only, never QA records
LEGACY_STATUS = {"QA Passed": PASSED, "Manual Review": NEEDS_REVIEW, "QA Passed (Human)": APPROVED,
                 "Script Revision": SCRIPT_ISSUE, "QA Running": CHECKING, "Processing": GENERATING, "Completed": PASSED}
# kept as aliases so older call sites keep working
HUMAN_PASSED = APPROVED
SCRIPT_REVISION = SCRIPT_ISSUE

# Version of the QA rules, prompts and thresholds. Scores from different versions are never
# compared directly: older candidates are re-scored first.
QA_VERSION = "3.1.0"
SPEECH_MIN_SIMILARITY = 0.85

DEFAULT_WEIGHTS = {
    "visual_quality": 20.0,
    "prompt_adherence": 20.0,
    "semantic_consistency": 25.0,
    "character_consistency": 15.0,
    "temporal_consistency": 10.0,
    "audio_visual_consistency": 10.0,
}

# Estimated DashScope unit prices in CNY (for budget circuit breaker & reporting)
UNIT_COST_CNY = {
    "image": 0.20,
    "video_1080p_per_s": 0.70,
    "video_720p_per_s": 0.35,
    "kf2v_per_s": 0.25,
    "tts": 0.02,
    "vlm_qa": 0.03,
    "omni_qa": 0.04,
    "llm_rewrite": 0.02,
    "asr": 0.01,
    "music": 0.10,
    "lipsync": 0.60,
}


class BudgetExceededError(RuntimeError):
    """Raised when the next API call would exceed the project's CNY budget cap."""


# ====================================================================== cost & audit
def estimate_cost_cny(kind: str, *, duration_s: float = 5.0, resolution: str = "1080P", mode: str = "i2v") -> float:
    if kind == "image":
        return UNIT_COST_CNY["image"]
    if kind == "video":
        if mode == "kf2v":
            return round(duration_s * UNIT_COST_CNY["kf2v_per_s"], 3)
        rate = UNIT_COST_CNY["video_1080p_per_s"] if "1080" in (resolution or "").upper() else UNIT_COST_CNY["video_720p_per_s"]
        return round(duration_s * rate, 3)
    return UNIT_COST_CNY.get(kind, 0.02)


def get_budget_limit(pid: str, s: dict | None = None) -> float:
    s = s or settings.load()
    try:
        p = store.get(pid)
        proj_lim = (p.get("cost") or {}).get("limit_cny")
        if proj_lim is not None and float(proj_lim) > 0:
            return float(proj_lim)
    except Exception:
        pass
    return float(s.get("budget_limit_cny") or 500.0)


def check_budget(pid: str, next_cost_cny: float, s: dict | None = None) -> float:
    """Verify spending `next_cost_cny` stays within the project cap and, while a run is open,
    within that run's own cap (spec §5.4, R7). Returns current spent."""
    s = s or settings.load()
    limit = get_budget_limit(pid, s)
    p = store.get(pid)
    cost = p.get("cost") or {}
    spent = float(cost.get("spent_cny") or 0.0)
    if spent + next_cost_cny > limit:
        raise BudgetExceededError(
            f"触发项目预算熔断：当前已累计约 ¥{spent:.2f}，本次预计 ¥{next_cost_cny:.2f}，超出上限 ¥{limit:.2f}"
        )
    run = cost.get("run") or {}
    if run.get("cap_cny"):
        used = spent - float(run.get("start_spent") or 0.0)
        if used + next_cost_cny > float(run["cap_cny"]):
            raise BudgetExceededError(
                f"触发单次运行上限：本次运行（{run.get('label', '')}）已用约 ¥{used:.2f}，"
                f"本次预计 ¥{next_cost_cny:.2f}，超出运行上限 ¥{float(run['cap_cny']):.2f}"
            )
    return spent


@contextmanager
def budget_run(pid: str, cap_cny: float, label: str = ""):
    """Open a spending window with its own cap on top of the project cap (spec §5.4, R7).

    The run record (start/end spend) is kept in project.cost.runs so every batch run's
    cost can be audited afterwards."""
    with store.edit(pid) as p:
        cost = p.setdefault("cost", {"spent_cny": 0.0, "limit_cny": get_budget_limit(pid), "calls": 0})
        cost["run"] = {"label": label, "cap_cny": float(cap_cny), "start_spent": float(cost.get("spent_cny") or 0.0),
                       "started_at": time.time()}
    status = "finished"
    try:
        yield
    except BudgetExceededError:
        status = "stopped_by_cap"
        raise
    except Exception:
        status = "error"
        raise
    finally:
        with store.edit(pid) as p:
            cost = p.setdefault("cost", {})
            run = cost.pop("run", None) or {}
            end = float(cost.get("spent_cny") or 0.0)
            run.update({"ended_at": time.time(), "end_spent": end,
                        "used_cny": round(end - float(run.get("start_spent") or 0.0), 4), "status": status})
            cost.setdefault("runs", []).append(run)


def record_cost_and_call(pid: str, cost_cny: float, call_record: dict | None = None) -> dict:
    """Thread-safely accumulate estimated CNY cost and append sanitized API audit record."""
    with store.edit(pid) as p:
        cost = p.setdefault("cost", {"spent_cny": 0.0, "limit_cny": get_budget_limit(pid), "calls": 0})
        cost["spent_cny"] = round(float(cost.get("spent_cny") or 0.0) + max(0.0, float(cost_cny)), 4)
        cost["calls"] = int(cost.get("calls") or 0) + 1
        if call_record:
            clean = dict(call_record)
            if "error_reason" in clean:
                clean["error_reason"] = redact_secrets(str(clean["error_reason"]))[:300]
            clean["est_cost_cny"] = round(float(cost_cny), 4)
            p.setdefault("api_calls", []).append(clean)
        return dict(cost)


# ====================================================================== scoring math
def compute_weighted_score(dims: dict[str, float | None], *, hard_fail: bool = False,
                           threshold: float = 80.0, weights: dict[str, float] | None = None) -> dict:
    """Normalize weights over applicable (non-None) dimensions and apply hard-fail override."""
    wmap = weights or DEFAULT_WEIGHTS
    active_w = 0.0
    weighted_sum = 0.0
    normalized_dims: dict[str, float | None] = {}
    na_dims: list[str] = []

    for k, w in wmap.items():
        val = dims.get(k)
        if val is None:
            normalized_dims[k] = None
            na_dims.append(k)
        else:
            clamped = round(max(0.0, min(100.0, float(val))), 1)
            normalized_dims[k] = clamped
            active_w += w
            weighted_sum += clamped * w

    total = round(weighted_sum / active_w, 1) if active_w > 0 else 0.0
    passed = (not hard_fail) and (total >= float(threshold))
    return {
        "total_score": total,
        "threshold": float(threshold),
        "passed": passed,
        "hard_fail": bool(hard_fail),
        "dimensions": normalized_dims,
        "na_dimensions": na_dims,
    }


def shot_expects_darkness(shot: dict) -> bool:
    txt = " ".join(str(shot.get(k) or "") for k in ("action", "video_prompt", "narration", "transition"))
    return any(kw in txt for kw in ("熄灭", "灯塔熄", "彻底灭", "纯粹黑暗", "漆黑", "黑场", "渐暗", "淡入", "淡出"))


def shot_has_state_transition(shot: dict) -> bool:
    txt = " ".join(str(shot.get(k) or "") for k in ("action", "video_prompt", "narration"))
    return any(kw in txt for kw in ("熄灭", "灯塔熄", "点燃", "亮起", "撞开", "冲进", "滑倒", "跃出", "渐暗"))


# ====================================================================== [A] file checks
def check_image_file(path: str | Path) -> tuple[bool, dict, list[str]]:
    p = Path(path)
    if not p.exists():
        return False, {"exists": False}, ["图片文件不存在"]
    sz = p.stat().st_size
    if sz < 512:
        return False, {"exists": True, "bytes": sz}, [f"图片文件过小（{sz} bytes）"]
    try:
        with Image.open(p) as im:
            im.verify()
        with Image.open(p) as im2:
            w, h = im2.size
    except Exception as e:
        return False, {"exists": True, "bytes": sz}, [f"图片解码失败: {e}"]
    if w < 64 or h < 64:
        return False, {"exists": True, "bytes": sz, "width": w, "height": h}, [f"图片分辨率异常: {w}x{h}"]
    return True, {"exists": True, "bytes": sz, "width": w, "height": h}, []


def check_video_file(path: str | Path, expected_duration: float | None = None) -> tuple[bool, dict, list[str]]:
    p = Path(path)
    if not p.exists():
        return False, {"exists": False}, ["视频文件不存在"]
    sz = p.stat().st_size
    if sz < 4096:
        return False, {"exists": True, "bytes": sz}, [f"视频文件过小（{sz} bytes）"]
    info = media.probe(p)
    issues = []
    if info["duration"] <= 0.5 or info["width"] <= 0 or info["height"] <= 0:
        issues.append(f"视频流无法正常解码或元数据异常: {info}")
        return False, {"exists": True, "bytes": sz, **info}, issues
    if expected_duration and info["duration"] < max(1.5, expected_duration * 0.45):
        issues.append(f"视频时长（{info['duration']:.2f}s）明显短于预期（{expected_duration:.1f}s）")
        return False, {"exists": True, "bytes": sz, **info}, issues
    return True, {"exists": True, "bytes": sz, **info}, issues


# ====================================================================== keyframe QA
KEYFRAME_QA_PROMPT = """你是严谨的影视视觉质检评委（QA Judge）。
第 1 张图是当前分镜生成的【首帧静态图（t=0 初始瞬间）】；后续图片依次是该镜头关联的【主体设定参考锚点图】：{ref_names}。

【分镜信息】
- 镜头编号：{shot_id}（景别：{shot_size}，角度：{angle}）
- 分镜动作描述：{action}
- 首帧提示词：{image_prompt}
- 旁白：{narration}
- 台词：{dialogue}

【重要评判原则】
1. 首帧静态图代表镜头**第 0 秒的起始状态**！如果剧情描述的是“光束旋转两圈后熄灭”“火柴划燃后点亮煤油灯”等过程，首帧展示初始状态（如灯还亮着、刚拿火柴准备点）是完全正确合理的，不要误判为矛盾！
2. 对照参考锚点图核查角色（脸型、年龄感、发型、服装颜色款式）、场景结构、关键道具外观是否一致，以及人物姿态/空间关系是否符合分镜起始动作。
3. 检查清晰度、构图、是否有畸形手指/多余肢体、乱码文字或水印。

请严格只输出一个合法 JSON 对象（0-100 分制）：
{{
  "visual_quality": 0到100整数,
  "prompt_adherence": 0到100整数,
  "semantic_consistency": 0到100整数,
  "character_consistency": {char_field_hint},
  "severe_defect": true或false（仅当画面严重崩坏、严重乱码水印或主体完全错误时为true）,
  "issues": ["具体问题1", "具体问题2"],
  "fix_prompt": "若总分低于85或有问题，给出具体的中文首帧修改指令；否则填空字符串"
}}"""


def evaluate_keyframe(pid: str | None, project: dict, shot: dict, keyframe_path: str | Path,
                      ref_paths: list[str | Path] | None = None, ref_names: list[str] | None = None,
                      threshold: float | None = None) -> dict:
    s = settings.load()
    threshold = float(threshold if threshold is not None else s.get("qa_threshold", 80))
    ok_file, file_info, file_issues = check_image_file(keyframe_path)
    if not ok_file:
        scored = compute_weighted_score(
            {"visual_quality": 0, "prompt_adherence": 0, "semantic_consistency": 0,
             "character_consistency": None, "temporal_consistency": None, "audio_visual_consistency": None},
            hard_fail=True, threshold=threshold,
        )
        return {
            **scored,
            "stage": "keyframe",
            "file_check": {"passed": False, **file_info},
            "hard_fail_reasons": file_issues,
            "l1_failures": file_issues,
            "flags": [],
            "issues": file_issues,
            "fix_prompt": shot.get("image_prompt") or shot.get("action", ""),
            "not_evaluated": ["temporal_consistency", "audio_visual_consistency"],
            "ts": time.time(),
        }

    refs = [Path(r) for r in (ref_paths or []) if Path(r).exists()][:4]
    names = list(ref_names or [])[:len(refs)]
    has_refs = bool(refs)

    if pid:
        check_budget(pid, UNIT_COST_CNY["vlm_qa"], s)
    prompt = KEYFRAME_QA_PROMPT.format(
        ref_names="、".join(names) if names else "无参考锚点",
        shot_id=shot.get("id", ""),
        shot_size=shot.get("shot_size", ""),
        angle=shot.get("angle", ""),
        action=shot.get("action", ""),
        image_prompt=shot.get("image_prompt", ""),
        narration=shot.get("narration") or "无",
        dialogue=(f"{shot.get('speaker', '')}：{shot.get('dialogue')}" if shot.get("dialogue") else "无"),
        char_field_hint="0到100整数" if has_refs else "null",
    )
    res = llm.vision_json(prompt, [keyframe_path] + refs)
    if pid:
        record_cost_and_call(pid, UNIT_COST_CNY["vlm_qa"], {
            "ts": round(time.time(), 3), "request_type": "vlm_qa_keyframe",
            "model": s.get("vl_model", "qwen3-vl-plus"), "shot_id": shot.get("id"), "final_status": "succeeded",
        })

    severe = bool(res.get("severe_defect", False))
    dims = {
        "visual_quality": res.get("visual_quality", 75),
        "prompt_adherence": res.get("prompt_adherence", 75),
        "semantic_consistency": res.get("semantic_consistency", 75),
        "character_consistency": res.get("character_consistency") if has_refs else None,
        "temporal_consistency": None,
        "audio_visual_consistency": None,
    }
    scored = compute_weighted_score(dims, hard_fail=severe, threshold=threshold)
    issues = [str(x) for x in (res.get("issues") or []) if x]
    hard_reasons = ["存在严重视觉崩坏或主体完全错误"] if severe else []
    return {
        **scored,
        "stage": "keyframe",
        "score": max(1, min(10, round(scored["total_score"] / 10))),  # backward-compatible 1..10 field
        "file_check": {"passed": True, **file_info},
        "consistency_method": "vlm_reference_comparison" if has_refs else "N/A",
        "hard_fail_reasons": hard_reasons,
        "issues": issues,
        "fix": str(res.get("fix_prompt") or ""),
        "fix_prompt": str(res.get("fix_prompt") or ""),
        "not_evaluated": ["temporal_consistency", "audio_visual_consistency"],
        "ts": time.time(),
    }


# ====================================================================== [G] Omni audio check
def evaluate_audio_omni(pid: str | None, audio_source: str | Path, *, expected_speech: str = "",
                        action: str = "", pure_non_vocal: bool = False) -> dict:
    """Inspect an audio/video file's sound track with qwen3.5-omni-plus via streaming compatible API."""
    s = settings.load()
    key = settings.llm_key(s)
    if not key:
        return {"evaluated": False, "score": None, "issues": ["未配置密钥，音频理解未执行"], "lip_sync": "Not Evaluated"}

    src = Path(audio_source)
    if not src.exists():
        return {"evaluated": False, "score": 0.0, "issues": ["待检音频文件不存在"], "lip_sync": "Not Evaluated"}

    # Convert to compact 16kHz mono mp3 snippet in temp/qa dir so video files upload fast
    tmp_mp3 = src.parent / f"_qa_aud_{src.stem}.mp3"
    try:
        media.run(["-i", src, "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", "-t", "25", tmp_mp3])
        b64 = base64.b64encode(tmp_mp3.read_bytes()).decode()
    except Exception as e:
        return {"evaluated": False, "score": None, "issues": [f"提取音轨失败: {e}"], "lip_sync": "Not Evaluated"}
    finally:
        try:
            tmp_mp3.unlink(missing_ok=True)
        except Exception:
            pass

    if pure_non_vocal:
        ask = (
            "请仔细听这段背景配乐或纯音效音频，只输出合法 JSON："
            '{"has_speech": true或false（是否有人开口说话/朗读文字）, "transcript": "若有人声请转写，否则空字符串", '
            '"description": "简述听到的乐器或音效", "score": 0到100整数（纯正自然无人声给高分，混入人声念词给0分）, "issues": []}'
        )
    else:
        ask = (
            f"当前镜头画面动作：{action}\n"
            f"预期台词或旁白文本：{expected_speech or '（无台词，仅环境音）'}\n"
            "请听这段音频并只输出合法 JSON："
            '{"has_speech": true或false, "transcript": "实际听到的说话内容（无则空）", '
            '"speech_matches": true或false（有预期文本时语义/字面是否基本一致且未被截断；无预期文本时填true）, '
            '"truncated": true或false（语音是否在句子中途突兀截断）, '
            '"sound_description": "简述听到的声音/环境音", "score": 0到100整数, "issues": ["发现的问题"]}'
        )

    models = [s.get("omni_model", "qwen3.5-omni-plus")] + list(s.get("omni_fallback_models") or ["qwen3.8-omni-flash"])
    base = settings.llm_base(s)
    if pid:
        check_budget(pid, UNIT_COST_CNY["omni_qa"], s)

    for m in dict.fromkeys(x for x in models if x):
        payload = {
            "model": m,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "input_audio", "input_audio": {"data": f"data:;base64,{b64}", "format": "mp3"}},
                    {"type": "text", "text": ask},
                ],
            }],
            "stream": True,
        }
        try:
            r = requests.post(
                f"{base}/chat/completions",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json=payload,
                timeout=90,
                stream=True,
            )
            if r.status_code != 200:
                continue
            chunks = []
            for line in r.iter_lines(decode_unicode=True):
                if not line or not line.startswith("data:"):
                    continue
                d = line[5:].strip()
                if d == "[DONE]":
                    break
                try:
                    obj = json.loads(d)
                    delta = ((obj.get("choices") or [{}])[0].get("delta") or {}).get("content")
                    if delta:
                        chunks.append(delta)
                except Exception:
                    pass
            raw_txt = "".join(chunks)
            parsed = llm.parse_json(raw_txt)
            if pid:
                record_cost_and_call(pid, UNIT_COST_CNY["omni_qa"], {
                    "ts": round(time.time(), 3), "request_type": "omni_audio_qa", "model": m, "final_status": "succeeded",
                })
            parsed["evaluated"] = True
            parsed["model"] = m
            parsed["lip_sync"] = "Not Evaluated"
            return parsed
        except Exception:
            continue

    return {"evaluated": False, "score": None, "issues": ["Omni 音频评委暂不可用"], "lip_sync": "Not Evaluated"}


# ====================================================================== V2 status mapping
def v2_status_for(q: dict | None, *, budget_stopped: bool = False) -> str:
    """One place that turns a QA result into a status (spec §5.3).

    Failed: an L1 check failed, or a gated model check confirmed a failure.
    Needs Review: L1 passed but a model raised a flag, or the run stopped at the budget cap.
    Passed: L1 passed and no flags."""
    q = q or {}
    if q.get("hard_fail"):
        return NEEDS_REVIEW if budget_stopped else FAILED
    if q.get("needs_review") or q.get("flags") or budget_stopped:
        return NEEDS_REVIEW
    if q.get("passed"):
        return PASSED
    # results from before the flag model (no "flags" key): fall back to the score
    return NEEDS_REVIEW if float(q.get("total_score") or 0) >= 65 else FAILED


def normalize_status(st: str | None) -> str | None:
    return LEGACY_STATUS.get(st, st) if st else st


def _syllables(text: str) -> list[str]:
    """Toned pinyin per Chinese character, so homophones compare equal; other characters unchanged."""
    try:
        from pypinyin import Style, lazy_pinyin
    except ImportError:
        return list(text)
    return lazy_pinyin(text, style=Style.TONE3, neutral_tone_with_five=True, errors=lambda x: list(x))


def speech_similarity(expected: str, heard: str) -> float:
    """Best of character and pinyin similarity. ASR cannot tell homophones apart (壑 / 鹤),
    so a transcript that sounds identical must not count as a wrong line."""
    import difflib
    import re as _re
    norm = lambda t: _re.sub(r"[\s\W_]+", "", t or "").lower()  # noqa: E731
    a, b = norm(expected), norm(heard)
    if not a:
        return 1.0
    return max(difflib.SequenceMatcher(None, a, b).ratio(),
               difflib.SequenceMatcher(None, _syllables(a), _syllables(b), autojunk=False).ratio())


def speech_matches(pid: str | None, audio: Path, expected: str) -> dict:
    """L1 speech check: ASR text vs the script line, character or pinyin similarity (spec §5.2)."""
    from . import timing
    try:
        asr = timing.asr_words(pid, audio)
    except BudgetExceededError:
        raise
    except Exception as e:  # noqa: BLE001
        return {"evaluated": False, "reason": f"ASR 失败: {str(e)[:120]}"}
    if not asr.get("ok"):
        return {"evaluated": False, "reason": asr.get("reason", "ASR 不可用")}
    heard = asr.get("text") or "".join(w.get("text", "") for w in asr.get("words") or [])
    sim = speech_similarity(expected, heard)
    return {"evaluated": True, "similarity": round(sim, 3), "heard": heard, "expected": expected,
            "model": asr.get("model", "")}


def _rel(pid: str | None, path: Path) -> str:
    if pid:
        try:
            return store.rel(pid, path)
        except Exception:
            pass
    return str(path)


# ====================================================================== second look at a claimed contradiction
# Spec §5.2 D (V2.2): the second judge looks where the claimed problem is.
#   end state claim        -> at least 3 frames from the last 1.5 s (plus start/middle for context)
#   persistent state claim -> at least 8 frames evenly over the whole clip, and it must say which frames show it
STATE_CONFIRM_PROMPT = """你是独立的第二位质检评委，只负责核实一个具体问题。
这 {n} 张图按时间顺序取自同一个分镜视频，每张图对应的时间：{stamps}。其中最后 {k_end} 张取自视频最后 1.5 秒。
【剧本动作】{action}
【旁白/台词】{speech}
【待核实的说法】{claim}

请独立判断，不要附和这个说法：
0. 先判断这个说法是否涉及离散状态。离散状态指：灯或光源的亮/灭、物体在场/消失、门的开/关、人物进入/离开、白天/黑夜。表情、动作幅度、方向与航向、距离远近、运镜、构图、光线强弱程度都不是离散状态。如果不涉及（例如表情、动作幅度、方向、远近、运镜、构图），verdict 直接填 "not_state"，其余字段照常填写。
1. 用一句话写出剧本要求的镜头结束状态（required_end_state）。只写剧本明确要求的，不要脑补；剧本没有写明的状态不能判为矛盾。
2. 再写出最后几帧里实际看到的状态（observed_end_state）。
3. 判断 verdict：
   - "contradiction"：末态明显没有达成，或与要求直接相反（例如要求灯熄灭，最后几帧灯仍明亮发光）。
   - "consistent"：末态基本达成，或只是程度、构图、速度上的小偏差（这类不算直接矛盾）。
   - "unclear"：画面无法判断（太暗、太糊、主体不可见）。
4. 若剧本自身对结束状态有互相冲突的要求（例如既要求“四周陷入纯粹黑暗”又要求“最后一道闪电劈开夜空”），把 script_conflict 设为 true，并在 conflict_note 里写明冲突点。

只输出合法 JSON：
{{"required_end_state": "...", "requirement_explicit": true或false（剧本动作或旁白里是否逐字写明了这个状态；靠语境、隐喻或常识推断出来的填 false）,
  "observed_end_state": "...", "verdict": "contradiction|consistent|unclear|not_state",
  "problem_frames": [出现问题的图序号], "script_conflict": true或false, "conflict_note": "...",
  "evidence": "引用具体第几帧看到了什么"}}"""

STATE_PERSIST_PROMPT = """你是独立的第二位质检评委，只负责核实一个具体问题。
这 {n} 张图按时间顺序、均匀取自同一个分镜视频的全程，每张图对应的时间：{stamps}。
【剧本动作】{action}
【旁白/台词】{speech}
【待核实的说法】镜头里某个应当持续保持的状态没有保持（或出现了不该出现的状态）：{claim}

请独立判断，不要附和这个说法：
0. 先判断这个说法是否涉及离散状态。离散状态指：灯或光源的亮/灭、物体在场/消失、门的开/关、人物进入/离开、白天/黑夜。表情、动作幅度、方向与航向、距离远近、运镜、构图、光线强弱程度都不是离散状态。如果不涉及，verdict 直接填 "not_state"，其余字段照常填写。
1. 用一句话写出剧本要求在整个镜头中保持的状态（required_state）。只写剧本明确要求的，不要脑补；剧本没有写明的状态不能判为矛盾。
2. 逐张检查，列出违反这个要求的图序号（problem_frames）以及对应时间段（problem_span，例如 "0.2s–2.0s"）。
3. 判断 verdict：
   - "contradiction"：有连续多帧（或关键时段）明显违反要求，观众会看出矛盾。
   - "consistent"：要求基本一直保持，只有一两帧的轻微偏差，或只是程度上的差别。
   - "unclear"：画面无法判断（太暗、太糊、主体不可见）。
4. 若剧本自身前后要求互相冲突，把 script_conflict 设为 true，并在 conflict_note 写明。

只输出合法 JSON：
{{"required_state": "...", "requirement_explicit": true或false（剧本动作或旁白里是否逐字写明了这个状态；靠语境、隐喻或常识推断出来的填 false）,
  "observed_state": "...", "verdict": "contradiction|consistent|unclear|not_state",
  "problem_frames": [出现问题的图序号], "problem_span": "...", "script_conflict": true或false,
  "conflict_note": "...", "evidence": "引用具体第几帧看到了什么"}}"""

_PERSIST_WORDS = ("始终", "一直", "全程", "持续", "整段", "整个镜头", "前半", "开头", "前段", "中段", "开场", "全片",
                  "从头到尾", "不应出现", "不该出现", "persist", "throughout", "whole clip", "first half")
_END_WORDS = ("末尾", "末帧", "最后", "结尾", "结束", "末态", "终态", "最终", "end state", "last frame", "ending")


def claim_scope(claim: str, hint: str | None = None) -> str:
    """Decide where the claimed problem lives: "end" (the final state) or "persistent" (a state that
    should hold over the whole shot). The first judge's own label wins; otherwise the claim's wording."""
    h = (hint or "").strip().lower()
    if h in ("end", "persistent"):
        return h
    c = (claim or "").lower()
    if any(w in c for w in _PERSIST_WORDS) and not any(w in c for w in _END_WORDS):
        return "persistent"
    return "end"


def confirm_sample_times(dur: float, scope: str) -> list[float]:
    """Frame times for the second look (spec §5.2 D)."""
    dur = max(float(dur or 0), 1.0)
    last = max(0.1, dur - 0.12)
    if scope == "persistent":
        n = 10
        first = 0.1
        return [round(first + (last - first) * i / (n - 1), 2) for i in range(n)]
    tail = [max(0.1, dur - 1.45), max(0.1, dur - 1.0), max(0.1, dur - 0.55), last]
    head = [0.15, round(dur * 0.5, 2)]
    out: list[float] = []
    for t in head + tail:
        t = round(t, 2)
        if not out or t > out[-1] + 0.05:
            out.append(t)
    return out


def combine_confirm_votes(votes: list[dict]) -> dict:
    """Two independent models must both confirm a contradiction before it can hard-fail a shot.

    Measured on the V2 project: one confirming judge flipped between runs on the same clip
    (S05, S11), and sometimes confirmed a requirement it had inferred rather than read."""
    vs = [v["verdict"] for v in votes]
    usable = [v for v in votes if not v.get("error")]
    if len(usable) >= 2 and all(v["verdict"] == "contradiction" for v in usable):
        verdict = "contradiction"
    elif usable and all(v["verdict"] in ("not_state", "not_explicit") for v in usable):
        verdict = "not_state"
    elif any(v == "contradiction" for v in vs):
        verdict = "split"
    elif "consistent" in vs:
        verdict = "consistent"
    else:
        verdict = "unclear"
    lead = next((v for v in usable if v["verdict"] == verdict), usable[0] if usable else (votes[0] if votes else {}))
    out = {k: lead.get(k) for k in ("required_end_state", "required_state", "observed_end_state", "observed_state",
                                    "problem_frames", "problem_span", "conflict_note", "evidence")}
    out["verdict"] = verdict
    out["script_conflict"] = any(bool(v.get("script_conflict")) for v in usable)
    out["votes"] = [{"model": v.get("model"), "verdict": v.get("verdict"), "evidence": str(v.get("evidence") or "")[:300]}
                    for v in votes]
    return out


def confirm_state_contradiction(pid: str | None, shot: dict, video_path: str | Path, claim: str,
                                frames_dir: Path, scope: str | None = None) -> dict:
    """Independent second look before a state contradiction may hard-fail a shot.

    The frames it gets depend on what the first judge claimed: the end of the clip for an
    end-state claim, the whole clip for a state that should hold throughout (R2: S04's problem
    was in the first half, which an end-only look could never confirm)."""
    s = settings.load()
    vpath = Path(video_path)
    dur = media.probe(vpath)["duration"] or 4.0
    scope = claim_scope(claim, scope)
    frames_dir.mkdir(parents=True, exist_ok=True)
    frames: list[Path] = []
    used: list[float] = []
    for i, t in enumerate(confirm_sample_times(dur, scope)):
        fp = frames_dir / f"confirm_{scope}_{i:02d}_{int(t * 100):04d}.jpg"
        try:
            media.extract_frame(vpath, fp, at=t, last=False)
            if fp.exists() and fp.stat().st_size > 0:
                frames.append(fp)
                used.append(t)
        except Exception:
            continue
    need = 8 if scope == "persistent" else 3
    if len(frames) < need:
        return {"verdict": "unclear", "scope": scope, "evidence": "无法抽取足够的复核帧", "evaluated": False}
    speech = " / ".join(x for x in ((shot.get("narration") or "").strip(), (shot.get("dialogue") or "").strip()) if x) or "无"
    stamps = "，".join(f"图{i + 1}={t:.2f}s" for i, t in enumerate(used))
    k_end = sum(1 for t in used if t >= dur - 1.5)
    tmpl = STATE_PERSIST_PROMPT if scope == "persistent" else STATE_CONFIRM_PROMPT
    prompt = tmpl.format(n=len(frames), stamps=stamps, k_end=k_end, action=shot.get("action", ""),
                         speech=speech, claim=claim or "状态与剧本不符")
    models = list(dict.fromkeys(s.get("state_confirm_models") or [s.get("vl_model", "qwen3-vl-plus")]))[:2]
    votes: list[dict] = []
    for m in models:
        if pid:
            check_budget(pid, UNIT_COST_CNY["vlm_qa"], s)
        try:
            v = llm.vision_json(prompt, frames, model=m)
        except Exception as e:  # noqa: BLE001
            v = {"verdict": "unclear", "evidence": f"评委不可用: {str(e)[:120]}", "error": True}
        if pid:
            record_cost_and_call(pid, UNIT_COST_CNY["vlm_qa"], {
                "ts": round(time.time(), 3), "request_type": f"vlm_qa_confirm_{scope}", "model": m,
                "shot_id": shot.get("id"), "final_status": "failed" if v.get("error") else "succeeded"})
        vd = str(v.get("verdict") or "unclear").strip().lower()
        vd = vd if vd in ("contradiction", "consistent", "unclear", "not_state") else "unclear"
        if vd == "contradiction" and v.get("requirement_explicit") is False:
            vd = "not_explicit"          # the "requirement" was inferred, not written in the script
        v["verdict"], v["model"] = vd, m
        votes.append(v)
    res = combine_confirm_votes(votes)
    pf = []
    for x in res.get("problem_frames") or []:
        try:
            k = int(x)
            if 1 <= k <= len(used):
                pf.append(k)
        except (TypeError, ValueError):
            continue
    res["problem_frames"] = pf
    res["problem_times"] = [used[k - 1] for k in pf]
    res["scope"] = scope
    res["evaluated"] = True
    res["frame_times"] = used
    res["frames"] = [_rel(pid, f) for f in frames]
    return res


# ====================================================================== lip-sync (two omni judges must agree)
LIPSYNC_PROMPT = ('这段视频里的角色应当说出台词：「{text}」。请同时看画面、听声音，判断说话角色的口型。只输出合法 JSON：'
                  '{{"speaker_visible": true或false, "mouth_moves_while_speaking": true或false, '
                  '"lip_sync": "good|poor|no_mouth_motion|not_visible", "evidence": "具体看到/听到了什么"}}')


def _omni_video_json(key: str, base: str, model: str, b64_video: str, prompt: str) -> dict:
    payload = {"model": model, "stream": True, "messages": [{"role": "user", "content": [
        {"type": "video_url", "video_url": {"url": f"data:;base64,{b64_video}"}},
        {"type": "text", "text": prompt}]}]}
    r = requests.post(f"{base}/chat/completions", headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                      json=payload, timeout=150, stream=True)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    chunks = []
    for line in r.iter_lines(decode_unicode=True):
        if not line or not line.startswith("data:"):
            continue
        d = line[5:].strip()
        if d == "[DONE]":
            break
        try:
            delta = ((json.loads(d).get("choices") or [{}])[0].get("delta") or {}).get("content")
            if delta:
                chunks.append(delta)
        except Exception:
            pass
    return llm.parse_json("".join(chunks))


def evaluate_lipsync(pid: str | None, video_path: str | Path, text: str) -> dict:
    """Lip-sync check for shots whose voice drives the video (Wan driving_audio).

    Two omni models watch the clip with its audio. One model alone is not trusted (in testing,
    two models gave opposite answers on the same clip), so:
      both say the mouth moves in sync    -> "Pass"
      both say no mouth motion / poor     -> "Fail"
      they disagree, or one is unusable   -> "Manual Review"
      no key / no model reachable         -> "Not Evaluated"
    """
    s = settings.load()
    key = settings.llm_key(s)
    if not key:
        return {"lip_sync": "Not Evaluated", "reason": "未配置密钥"}
    src = Path(video_path)
    small = src.parent / f"_lip_{src.stem}.mp4"
    try:
        media.run(["-i", src, "-vf", "scale=-2:360", "-c:v", "libx264", "-preset", "veryfast", "-crf", "30",
                   "-c:a", "aac", "-b:a", "64k", "-t", "20", small])
        b64 = base64.b64encode(small.read_bytes()).decode()
    except Exception as e:
        return {"lip_sync": "Not Evaluated", "reason": f"压缩视频失败: {e}"}
    finally:
        try:
            small.unlink(missing_ok=True)
        except Exception:
            pass
    models = list(dict.fromkeys([s.get("omni_model", "qwen3.5-omni-plus"), *(s.get("lipsync_judges") or ["qwen3.8-omni-flash"])]))[:2]
    base = settings.llm_base(s)
    votes: list[dict] = []
    for m in models:
        if pid:
            check_budget(pid, UNIT_COST_CNY["omni_qa"], s)
        try:
            res = _omni_video_json(key, base, m, b64, LIPSYNC_PROMPT.format(text=text))
            res["model"] = m
            votes.append(res)
            if pid:
                record_cost_and_call(pid, UNIT_COST_CNY["omni_qa"], {
                    "ts": round(time.time(), 3), "request_type": "omni_lipsync_qa", "model": m, "final_status": "succeeded"})
        except Exception as e:  # noqa: BLE001
            votes.append({"model": m, "error": str(e)[:200]})
    labels = [str(v.get("lip_sync") or "").lower() for v in votes if "error" not in v]
    if not labels:
        return {"lip_sync": "Not Evaluated", "reason": "口型评委不可用", "votes": votes}
    good = [lb == "good" for lb in labels]
    bad = [lb in ("poor", "no_mouth_motion") for lb in labels]
    if len(labels) == 2 and all(good):
        verdict = "Pass"
    elif len(labels) == 2 and all(bad):
        verdict = "Fail"
    else:
        verdict = "Manual Review"
    return {"lip_sync": verdict, "votes": votes, "method": "two_omni_judges_video_with_audio"}


# ====================================================================== full 7-dim video QA
VIDEO_QA_PROMPT = """你是严格的电影成片分镜质检评委（Multi-Frame Video QA Judge）。
输入图像说明：
- 前 {n_frames} 张图是按时间顺序从同一个分镜视频中均匀截取的关键帧：**图1=首帧（约0.15s） → 中间过程帧 → 图{n_frames}=视频最后一帧（末尾结束态）**。
- 第 {ref_start} 张起（如有）是该镜头绑定的【角色/场景/道具设定参考图】：{ref_names}。

【分镜剧本与任务要求】
- 镜头编号：{shot_id}（景别：{shot_size}，角度：{angle}，运镜：{movement}，目标时长：{duration}s）
- 剧本动作要求（action）：{action}
- 视频运动提示词（video_prompt）：{video_prompt}
- 旁白（narration）：{narration}
- 角色台词（dialogue）：{dialogue}

【六大核心核查指令（极其重要，禁止放水）】
1. **首尾状态变化与语义一致性（semantic_consistency & state_contradiction）**：
   - 仔细对比【图1（首帧）】到【图{n_frames}（末尾帧）】的状态演变！
   - 如果剧本动作或旁白明确描述了状态转变——例如：**“光束旋转后骤然熄灭、四周陷入纯粹黑暗 / 爷爷的灯塔熄了”**、**“划燃火柴点燃煤油灯亮起暖光”**、**“红日跃出后画面缓慢渐暗至黑场”**、**“推门冲入暴雨”**：
     你必须检查**末尾帧（图{n_frames}）是否真正完成了目标末态**！
     例如：若旁白说“灯塔熄了/光束骤然熄灭”，但图{n_frames}（末尾帧）里灯塔顶端依然射出明亮光束或灯室依然通明，属于**直接语义矛盾**，必须将 `state_contradiction` 设为 `true`，并将 `semantic_consistency` 打 `<= 30` 分！
   - `state_contradiction` 只用于离散状态。离散状态指：灯或光源的亮/灭、物体在场/消失、门的开/关、人物进入/离开、白天/黑夜。表情、动作幅度、方向与航向、距离远近、运镜、构图、光线强弱程度都不是离散状态。非离散状态的问题（例如表情不对、船的方向偏了、离得不够远、光束没有照到远处）不要标 state_contradiction，在 prompt_adherence / semantic_consistency 中扣分即可。
2. **画面质量（visual_quality）**：清晰度、光影质感、构图美感、是否存在肢体/手指畸形、五官崩坏、乱码文字或异常伪影。
3. **提示词遵循度（prompt_adherence）**：主体动作、情绪神态（如流泪微笑、痛苦捂胸滑倒、咬牙推透镜、船身急转避礁）、景别角度是否真正拍出来了，还是人物站着不动/动作缺失。
4. **角色与道具一致性（character_consistency）**：对照后面的设定参考图检查角色脸部年龄、发型、标志性服装（如小禾明黄雨衣、陈伯深蓝水手外套）、场景与道具（红色小渔船、老式煤油灯）是否一致。（若无参考图则填 null）
5. **时间连续性与物理规律（temporal_consistency & physics_artifact）**：从图1到图{n_frames}之间主体是否连贯自然，有无无故瞬移、人物突然换脸变形、道具凭空消失、**穿模（身体或道具互相穿透）、多余肢体/手部严重变形、违背重力的悬浮或违反物理规律的扭曲运动**。

请严格只输出一个合法 JSON 对象：
{{
  "visual_quality": 0到100整数,
  "prompt_adherence": 0到100整数,
  "semantic_consistency": 0到100整数,
  "character_consistency": {char_field_hint},
  "temporal_consistency": 0到100整数,
  "state_contradiction": true或false（存在画面与旁白/剧本目标末态直接矛盾时必须为true）,
  "contradiction_scope": "end|persistent|none"（state_contradiction 为 true 时填写：问题在结束状态填 end；问题是某个应当全程保持的状态没有保持（例如前半段就出现了不该出现的东西）填 persistent；无矛盾填 none）,
  "contradiction_claim": "state_contradiction 为 true 时，用一句话写出具体是什么状态、在哪一段画面与剧本矛盾；否则填空字符串",
  "physics_artifact": true或false（出现穿模、物体互相穿透、肢体/手部严重畸形、悬浮瞬移等明显违反自然物理规律时为 true）,
  "physics_note": "physics_artifact 为 true 时写明在哪几帧、具体是什么物理/穿模问题；否则空字符串",
  "severe_defect": true或false（严重画面崩坏/严重穿帮时为true）,
  "has_text": true或false（画面中出现可读或乱码的文字、字幕以外的字样、Logo 或水印时为 true）,
  "text_note": "has_text 为 true 时写明在哪一帧、什么位置",
  "frame_progression": "一句话客观描述图1首帧到图{n_frames}末帧实际看到的变化（特别是灯光/动作/表情状态）",
  "issues": ["具体问题1", "具体问题2"],
  "fix_suggestion": "若未达85分或存在矛盾，给出具体可执行的改进方案（如首帧怎么改、尾帧应是什么画面、视频动态怎么写）；达标则填空字符串"
}}"""


def evaluate_shot_video(pid: str | None, project: dict, shot: dict, video_path: str | Path,
                        ref_paths: list[str | Path] | None = None, ref_names: list[str] | None = None,
                        threshold: float | None = None, check_audio: bool = True) -> dict:
    """Run the full 7-dimension QA check on one shot's video."""
    s = settings.load()
    threshold = float(threshold if threshold is not None else s.get("qa_threshold", 80))
    sid = shot.get("id", "S00")
    vpath = Path(video_path)

    # [A] File check
    ok_file, file_info, file_issues = check_video_file(vpath, expected_duration=float(shot.get("duration") or 4))
    if not ok_file:
        scored = compute_weighted_score(
            {k: 0.0 for k in DEFAULT_WEIGHTS}, hard_fail=True, threshold=threshold
        )
        return {
            **scored,
            "stage": "video",
            "file_check": {"passed": False, **file_info},
            "state_contradiction": False,
            "hard_fail_reasons": file_issues,
            "l1_failures": file_issues,
            "flags": [],
            "issues": file_issues,
            "fix_suggestion": "重新生成视频文件",
            "qa_version": QA_VERSION,
            "not_evaluated": ["lip_sync"],
            "ts": time.time(),
        }

    # [F-tech] FFmpeg blackdetect / freezedetect scan
    glitches = media.detect_glitches(vpath)
    dur = glitches["duration"] or file_info["duration"]
    allows_dark = shot_expects_darkness(shot)
    unexpected_blacks = []
    for b in glitches["black_intervals"]:
        if allows_dark and (b["start"] <= 0.8 or b["end"] >= dur - 2.2):
            continue
        if b["duration"] >= 0.5:
            unexpected_blacks.append(b)
    severe_freezes = [
        f for f in glitches["freeze_intervals"]
        if f["duration"] >= max(2.4, dur * 0.72) and "固定" not in (shot.get("movement") or "")
    ]

    # Sample 6 chronological frames (V3 §4.2: finer temporal & physics inspection)
    frames_dir = (store.project_dir(pid) / "qa_frames" / f"{sid}_{vpath.stem}") if pid else (vpath.parent / f"_qa_{sid}")
    frames = media.sample_frames(vpath, frames_dir, prefix=sid, count=6)
    if len(frames) < 2:
        scored = compute_weighted_score(
            {k: 0.0 for k in DEFAULT_WEIGHTS}, hard_fail=True, threshold=threshold
        )
        return {
            **scored,
            "stage": "video",
            "file_check": {"passed": False, **file_info},
            "state_contradiction": False,
            "hard_fail_reasons": ["无法从视频抽取有效首尾关键帧"],
            "l1_failures": ["无法从视频抽取有效首尾关键帧"],
            "flags": [],
            "issues": ["无法从视频抽取有效首尾关键帧"],
            "fix_suggestion": "重新生成视频",
            "qa_version": QA_VERSION,
            "not_evaluated": ["lip_sync"],
            "ts": time.time(),
        }

    refs = [Path(r) for r in (ref_paths or []) if Path(r).exists()][:4]
    names = list(ref_names or [])[:len(refs)]
    has_refs = bool(refs)

    if pid:
        check_budget(pid, UNIT_COST_CNY["vlm_qa"], s)

    vlm_prompt = VIDEO_QA_PROMPT.format(
        n_frames=len(frames),
        ref_start=len(frames) + 1,
        ref_names="、".join(names) if names else "无",
        shot_id=sid,
        shot_size=shot.get("shot_size", ""),
        angle=shot.get("angle", ""),
        movement=shot.get("movement", ""),
        duration=shot.get("duration", 5),
        action=shot.get("action", ""),
        video_prompt=shot.get("video_prompt", ""),
        narration=shot.get("narration") or "无",
        dialogue=(f"{shot.get('speaker', '')}：{shot.get('dialogue')}" if shot.get("dialogue") else "无"),
        char_field_hint="0到100整数" if has_refs else "null",
    )
    vlm_res = llm.vision_json(vlm_prompt, list(frames) + refs)
    if pid:
        record_cost_and_call(pid, UNIT_COST_CNY["vlm_qa"], {
            "ts": round(time.time(), 3), "request_type": "vlm_qa_video",
            "model": s.get("vl_model", "qwen3-vl-plus"), "shot_id": sid, "final_status": "succeeded",
        })

    issues = [str(x) for x in (vlm_res.get("issues") or []) if x]
    l1: list[str] = []                 # deterministic failures (spec §5.2 L1): the shot fails
    flags: list[dict] = []             # model findings (L2): a person looks, unless the check is gated in
    lip_mark = media.lipsync_failure_marker(vpath)
    if lip_mark.exists():
        l1.append("口型后处理失败，画面口型未与台词同步：" + lip_mark.read_text(encoding="utf-8")[:120])
    autofail = set(s.get("qa_autofail_checks") or [])

    def flag(check: str, message: str, times: list | None = None) -> None:
        flags.append({"check": check, "message": message, "times": list(times or [])})

    temp_score = float(vlm_res.get("temporal_consistency", 80))
    if unexpected_blacks:
        temp_score = max(0.0, temp_score - 35.0)
        l1.append("非预期黑屏：" + "，".join(f"{b['start']:.2f}–{b['end']:.2f}s" for b in unexpected_blacks))
    if severe_freezes:
        temp_score = max(0.0, temp_score - 25.0)
        l1.append("画面长时间冻结：" + "，".join(f"{f['start']:.2f}–{f['end']:.2f}s" for f in severe_freezes))
    exp_dur = float(shot.get("duration") or 0)
    if exp_dur and not shot.get("video_has_voice") and abs(dur - exp_dur) > max(0.5, exp_dur * 0.5):
        l1.append(f"视频时长 {dur:.2f}s 与配置 {exp_dur:.1f}s 相差过大")

    # [G] speech: ASR text vs script (L1), loudness sanity
    av_score: float | None = None
    audio_detail: dict[str, Any] = {"lip_sync": "Not Evaluated"}
    not_evaluated = ["lip_sync"]
    dlg_text = (shot.get("dialogue") or "").strip()
    narr_text = (shot.get("narration") or "").strip()
    if (dlg_text or narr_text) and check_audio and pid:
        av_score = 90.0
        checks = []
        if dlg_text and shot.get("video_has_voice") and glitches["has_audio"]:
            checks.append(("台词", vpath, dlg_text))
        elif dlg_text and shot.get("audio"):
            checks.append(("台词", store.abspath(pid, shot["audio"]), dlg_text))
        if narr_text and shot.get("narr_audio"):
            checks.append(("旁白", store.abspath(pid, shot["narr_audio"]), narr_text))
        speech = []
        for kind, src, want in checks:
            if not Path(src).exists():
                continue
            r = speech_matches(pid, Path(src), want)
            r["kind"] = kind
            speech.append(r)
            if r.get("evaluated") and r["similarity"] < SPEECH_MIN_SIMILARITY:
                av_score = min(av_score, 50.0)
                l1.append(f"{kind}语音与剧本不符（相似度 {r['similarity']:.2f}）：识别为「{r['heard'][:40]}」")
        audio_detail = {"speech": speech, "lip_sync": "Not Evaluated"}
    elif glitches["has_audio"]:
        mv = glitches.get("mean_volume_db")
        av_score = 85.0 if (mv is None or mv > -55.0) else 72.0
        audio_detail = {"evaluated": True, "mode": "ffmpeg_volume_check", "mean_volume_db": mv, "lip_sync": "N/A"}
        not_evaluated = []
    else:
        not_evaluated.append("audio_visual_consistency")
    if shot.get("video_has_voice") and glitches["has_audio"] and (glitches.get("mean_volume_db") or 0) < -60:
        l1.append("口型驱动镜头的音轨几乎无声")
    if (glitches.get("max_volume_db") is not None) and glitches["max_volume_db"] >= 0.0:
        flag("clipping", f"音频峰值 {glitches['max_volume_db']} dB，可能削波")

    # Lip-sync (L2): two omni models; gated before it may fail a shot on its own (spec §5.5)
    lip: dict[str, Any] = {"lip_sync": "N/A"}
    lip_failed = False
    if dlg_text and shot.get("video_has_voice") and glitches["has_audio"] and check_audio:
        lip = evaluate_lipsync(pid, vpath, dlg_text)
        audio_detail = {**audio_detail, "lip_sync": lip["lip_sync"], "lip_sync_votes": lip.get("votes")}
        if lip["lip_sync"] == "Fail":
            av_score = min(av_score if av_score is not None else 100.0, 40.0)
            if "lip_sync_fail" in autofail:
                lip_failed = True
            else:
                flag("lip_sync_fail", "两位口型评委都认为说话时口型不动或明显不同步")
        elif lip["lip_sync"] == "Manual Review":
            flag("lip_sync", "口型评委意见不一致")
        if lip["lip_sync"] in ("Pass", "Fail", "Manual Review"):
            not_evaluated = [x for x in not_evaluated if x != "lip_sync"]

    # [D] discrete state contradiction: two confirming models (spec §5.2)
    state_contradiction = bool(vlm_res.get("state_contradiction", False))
    confirm: dict | None = None
    if state_contradiction:
        try:
            claim = str(vlm_res.get("contradiction_claim") or vlm_res.get("frame_progression") or "")
            confirm = confirm_state_contradiction(pid, shot, vpath, claim, frames_dir / "confirm",
                                                  scope=str(vlm_res.get("contradiction_scope") or ""))
        except BudgetExceededError:
            raise
        except Exception as e:  # noqa: BLE001
            confirm = {"verdict": "unclear", "evidence": f"复核失败: {e}", "evaluated": False}
        if confirm["verdict"] == "not_state":
            state_contradiction = False
            issues.append("复核认为所指问题不属于离散状态矛盾，按普通扣分处理")
        elif confirm["verdict"] != "contradiction":
            state_contradiction = False
            flag("state", f"状态是否矛盾意见不一致（复核结论：{confirm['verdict']}）：{claim[:80]}",
                 confirm.get("problem_times"))
        if confirm.get("script_conflict"):
            flag("script_conflict", f"剧本自身对状态的要求互相冲突：{confirm.get('conflict_note', '')}")

    # Narration timing for state-change shots (spec §4.1.1 of V2.2; L1 when confirmed)
    timing_res: dict | None = None
    if pid and narr_text and shot.get("narr_audio") and check_audio:
        from . import timing
        if timing.state_word(narr_text):
            try:
                timing_res = timing.check_narration_timing(pid, shot, vpath)
                if timing_res.get("verdict") == "too_early":
                    tc = timing.confirm_timing(pid, shot, vpath, timing_res)
                    timing_res["confirmation"] = tc
                    msg = (f"旁白在 {timing_res['t_speech']:.2f}s 说出“{timing_res['word']}”，"
                           f"画面状态在 {timing_res['t_state']:.2f}s 才变化")
                    if tc.get("confirmed"):
                        l1.append(msg)
                    else:
                        flag("timing", msg + f"（复核看到的状态：{tc.get('state_at_speech')}）",
                             [timing_res["t_speech"], timing_res["t_state"]])
            except BudgetExceededError:
                raise
            except Exception as e:  # noqa: BLE001
                timing_res = {"applicable": True, "evaluated": False, "reason": f"时序检查失败: {e}"}
    if (state_contradiction and confirm and confirm.get("scope") == "end" and timing_res
            and timing_res.get("t_state") is not None and timing_res.get("kind") == "off"):
        state_contradiction = False
        flag("state", f"评委认为末态未达成，但亮度测量显示光源在 {timing_res['t_state']:.2f}s 后已熄灭并保持到结尾")

    # Other model findings: flags only (unless gated in by calibration)
    severe_defect = bool(vlm_res.get("severe_defect", False))
    if severe_defect and "severe_defect" not in autofail:
        flag("severe_defect", "画面评委认为存在严重崩坏或穿帮：" + "；".join(issues[:2]))
    physics_artifact = bool(vlm_res.get("physics_artifact", False))
    if physics_artifact and "physics_artifact" not in autofail:
        flag("physics_artifact", f"疑似穿模/物理规律异常：{vlm_res.get('physics_note') or '；'.join(issues[:2])}")
    if vlm_res.get("has_text"):
        flag("text", f"画面中出现文字/水印/Logo：{vlm_res.get('text_note') or ''}")

    dims = {
        "visual_quality": vlm_res.get("visual_quality", 75),
        "prompt_adherence": vlm_res.get("prompt_adherence", 75),
        "semantic_consistency": vlm_res.get("semantic_consistency", 75),
        "character_consistency": vlm_res.get("character_consistency") if has_refs else None,
        "temporal_consistency": temp_score,
        "audio_visual_consistency": av_score,
    }
    hard_fail = (bool(l1) or state_contradiction or lip_failed
                 or (severe_defect and "severe_defect" in autofail)
                 or (physics_artifact and "physics_artifact" in autofail))
    scored = compute_weighted_score(dims, hard_fail=hard_fail, threshold=threshold)
    if not hard_fail and scored["total_score"] < threshold:
        flag("score", f"模型综合评分 {scored['total_score']} 低于 {threshold:.0f}")
    hard_reasons = list(l1)
    if state_contradiction:
        hard_reasons.append("画面状态与剧本/旁白直接矛盾（两个复核模型一致确认）")
    if lip_failed:
        hard_reasons.append("口型驱动镜头说话时口型不动或明显不同步（两位评委一致）")
    if severe_defect and "severe_defect" in autofail:
        hard_reasons.append("严重画面崩坏（已通过校准门槛的自动判定）")
    if physics_artifact and "physics_artifact" in autofail:
        hard_reasons.append("穿模或严重违反物理规律（已通过校准门槛的自动判定）")
    passed = not hard_fail and not flags
    sampled_rel = [_rel(pid, fp) for fp in frames]
    return {
        **scored,
        "passed": passed,
        "stage": "video",
        "score": max(1, min(10, round(scored["total_score"] / 10))),
        "qa_version": QA_VERSION,
        "l1_failures": l1,
        "flags": flags,
        "state_contradiction": state_contradiction,
        "state_confirmation": confirm,
        "narration_timing": timing_res,
        "script_conflict": bool(confirm and confirm.get("script_conflict")),
        "lip_sync": lip.get("lip_sync"),
        "needs_review": bool(flags) and not hard_fail,
        "review_reasons": [f["message"] for f in flags],
        "severe_defect": severe_defect,
        "physics_artifact": physics_artifact,
        "physics_note": str(vlm_res.get("physics_note") or ""),
        "hard_fail_reasons": hard_reasons,
        "file_check": {"passed": True, **file_info},
        "glitches": glitches,
        "audio_check": audio_detail,
        "consistency_method": "vlm_reference_comparison" if has_refs else "N/A",
        "not_evaluated": not_evaluated,
        "sampled_frames": sampled_rel,
        "frame_progression": str(vlm_res.get("frame_progression") or ""),
        "issues": issues,
        "fix_suggestion": str(vlm_res.get("fix_suggestion") or ""),
        "ts": time.time(),
    }


# ====================================================================== diagnostic prompt rewriter
REWRITE_SYS = """你是「万镜」AI 视频团队的高级修复导演（Diagnostic Prompt Rewriter）。
一个分镜在自动化 QA 质检中未达标。请根据【原始分镜要求】、【质检发现的具体缺陷】和【修复建议】，针对性地重写提示词，确保下一次生成彻底解决这些问题！

重写铁律：
1. 角色、场景、道具必须使用中文书名号或方括号如【陈伯】【小禾】【暴风雨夜海边悬崖灯塔外景】精准指代锚点，并写明关键外观特征（不要用泛化的英文提示词丢失锚点绑定！）。
2. `image_prompt`（80-160字中文）：清晰描述镜头第 0 秒的**起始构图、人物准确姿态/表情/视线方向、光影与道具位置**，直接修正之前首帧缺失的元素（例如手指清晰自然、清晰的泪珠、准确的跪姿/滑倒动势等）。
3. `video_prompt`（50-100字中文）：清晰描述镜头在这几秒内的动作演变；若有角色画内台词，末尾保留「【角色名】开口说话，口型自然」。
4. **首尾帧受控模式判断（`use_end_frame`）**：
   - 当且仅当该镜头**没有画内角色口型台词（dialogue 为空）**，且剧情存在强烈的首尾状态翻转（例如：**灯塔光束旋转后骤然熄灭陷入黑暗**、**红日升起后渐暗至黑场**），而普通图生视频未能完成末态切换时，将 `use_end_frame` 设为 `true`，并给出详细的 `end_image_prompt`（100字中文，保持与首帧完全相同的机位角度与建筑主体结构，但呈现目标结束状态，如灯塔顶灯室完全熄灭漆黑无光束、仅闪电映出悬崖海浪轮廓）！
   - 若镜头有角色对白（需要口型驱动 `driving_audio`），`use_end_frame` 必须为 `false`。
5. 补充针对性的 `negative_prompt`（不超过80字，针对畸形手指、错误光源、多余人物、文字水印等）。
6. **剧本自相矛盾时修剧本（`revised_action`）**：若质检指出“剧本自身对结束状态的要求互相冲突”（例如既要求“四周陷入纯粹黑暗”又要求“最后一道闪电劈开夜空”），不要再让模型去同时满足两者。给出 `revised_action`：保留旁白含义，把冲突事件移到镜头前半段，并明确“最后 1.5 秒保持XX状态不变”；同时在 `revision_reason` 写明改了什么、为什么。没有冲突时这两项填空字符串。
7. **参考图与目标状态相反时排除它（`exclude_refs`）**：若某个场景/道具锚点的参考图本身呈现与本镜头要求相反的状态（例如参考图里灯塔亮着，而本镜头要求灯塔漆黑无光），模型会被参考图拉回错误状态。把这些锚点名称放进 `exclude_refs`，并在 image_prompt 里用文字写清正确状态。没有则填 []。

只输出合法 JSON：
{
  "diagnosis": "一句话总结失败根因与本次调整策略",
  "rerender_keyframe": true或false（若首帧构图/姿态/人物本身有问题则true；若首帧很好仅视频动态或末态不对则false）,
  "image_prompt": "重写后的中文首帧提示词",
  "video_prompt": "重写后的中文视频动态提示词",
  "use_end_frame": true或false,
  "end_image_prompt": "当use_end_frame为true时填写末帧画面提示词，否则填空字符串",
  "negative_prompt": "针对性负向提示词",
  "revised_action": "仅当剧本自相矛盾时填写，否则空字符串",
  "revision_reason": "仅当填写 revised_action 时说明原因",
  "exclude_refs": ["参考图状态与本镜头要求相反的锚点名称"]
}"""


def diagnose_and_rewrite(pid: str | None, project: dict, shot: dict, qa_result: dict, attempt_num: int) -> dict:
    """Produce a mutated, targeted set of prompts/params based on QA failure reasons."""
    s = settings.load()
    anchors = [
        {"type": a["type"], "name": a["name"], "look": a.get("visual_prompt") or a.get("description", "")}
        for a in project.get("anchors", [])
        if a["name"] in (shot.get("characters") or []) + [shot.get("scene")] + (shot.get("props") or [])
    ]
    prev_img_p = shot.get("image_prompt") or shot.get("action", "")
    prev_vid_p = shot.get("video_prompt") or shot.get("action", "")
    has_dialogue = bool((shot.get("dialogue") or "").strip())

    user_msg = json.dumps({
        "attempt_num": attempt_num,
        "shot": {
            "id": shot.get("id"),
            "shot_size": shot.get("shot_size"),
            "angle": shot.get("angle"),
            "movement": shot.get("movement"),
            "duration": shot.get("duration"),
            "action": shot.get("action"),
            "narration": shot.get("narration"),
            "dialogue": shot.get("dialogue"),
            "speaker": shot.get("speaker"),
            "current_image_prompt": prev_img_p,
            "current_video_prompt": prev_vid_p,
        },
        "anchors": anchors,
        "qa_failure": {
            "script_conflict": qa_result.get("script_conflict"),
            "state_confirmation": {k: (qa_result.get("state_confirmation") or {}).get(k)
                                   for k in ("required_end_state", "observed_end_state", "verdict", "conflict_note")},
            "total_score": qa_result.get("total_score"),
            "dimensions": qa_result.get("dimensions"),
            "state_contradiction": qa_result.get("state_contradiction"),
            "frame_progression": qa_result.get("frame_progression"),
            "issues": qa_result.get("issues"),
            "fix_suggestion": qa_result.get("fix_suggestion") or qa_result.get("fix"),
        },
    }, ensure_ascii=False)

    plan: dict[str, Any] = {}
    try:
        if pid:
            check_budget(pid, UNIT_COST_CNY["llm_rewrite"], s)
        plan = llm.chat_json(REWRITE_SYS, user_msg, temperature=0.4 + 0.1 * attempt_num)
        if pid:
            record_cost_and_call(pid, UNIT_COST_CNY["llm_rewrite"], {
                "ts": round(time.time(), 3), "request_type": "llm_qa_rewrite",
                "model": s.get("llm_model", ""), "shot_id": shot.get("id"), "final_status": "succeeded",
            })
    except BudgetExceededError:
        raise
    except Exception:
        fix_txt = qa_result.get("fix_suggestion") or qa_result.get("fix") or "；".join(qa_result.get("issues") or [])
        plan = {
            "diagnosis": f"规则回退改写（第{attempt_num}次重试）",
            "rerender_keyframe": True,
            "image_prompt": f"{shot.get('action', '')}。重点修正：{fix_txt}",
            "video_prompt": f"{prev_vid_p} 严格表现：{fix_txt}",
            "use_end_frame": bool(qa_result.get("state_contradiction") and not has_dialogue),
            "end_image_prompt": f"与首帧同机位同场景【{shot.get('scene','')}】，呈现动作结束后的最终状态：{shot.get('action','')}" if (qa_result.get("state_contradiction") and not has_dialogue) else "",
            "negative_prompt": "畸形手指，多余肢体，画面静止，乱码文字，水印，模糊失真",
        }

    if has_dialogue:
        plan["use_end_frame"] = False
        plan["end_image_prompt"] = ""

    # Spec §5.4: Never submit an identical prompt on retry
    new_img_p = (plan.get("image_prompt") or prev_img_p).strip()
    new_vid_p = (plan.get("video_prompt") or prev_vid_p).strip()
    fix_hint = (qa_result.get("fix_suggestion") or "；".join((qa_result.get("issues") or [])[:2]))[:80]
    if new_img_p == prev_img_p:
        new_img_p = f"{new_img_p}（第{attempt_num}次细节强化：{fix_hint or '主体清晰、动作精准'}）"
    if new_vid_p == prev_vid_p:
        new_vid_p = f"{new_vid_p}（第{attempt_num}次动态强化：{fix_hint or '动作自然连贯到底'}）"

    plan["image_prompt"] = new_img_p
    plan["video_prompt"] = new_vid_p
    plan["exclude_refs"] = [str(x) for x in (plan.get("exclude_refs") or []) if str(x).strip()]
    if not qa_result.get("script_conflict"):
        plan["revised_action"] = ""          # only repair the script when a judge found it self-contradictory
    plan["revised_action"] = str(plan.get("revised_action") or "").strip()
    plan["revision_reason"] = str(plan.get("revision_reason") or "").strip()
    # A first+last-frame attempt that still failed its end state goes to the dedicated kf2v model next
    plan["video_mode"] = "kf2v" if (plan.get("use_end_frame") and qa_result.get("state_contradiction")
                                    and (shot.get("_last_mode") == "i2v_flf")) else "i2v"
    plan.setdefault("rerender_keyframe", True)
    plan.setdefault("negative_prompt", "")
    return plan


# ====================================================================== best candidate selector
def pick_best_attempt(attempts: list[dict], project_dir: Path | None = None) -> dict | None:
    """Choose the highest-quality valid candidate (non-hard-fail strictly beats hard-fail; never blindly pick latest)."""
    valid = []
    for a in attempts:
        rel_p = a.get("path") or ""
        if project_dir and rel_p:
            if not (project_dir / rel_p).exists():
                continue
        valid.append(a)
    if not valid:
        return None
    # Scores from different QA versions are not comparable (spec §5.4): when some candidates were
    # judged under the current rules, only those compete. Callers re-score older ones first.
    current = [a for a in valid if (a.get("qa") or {}).get("qa_version") == QA_VERSION]
    if current:
        valid = current

    def rank_key(item: dict) -> tuple:
        # spec §5.4 & V3 §4.3: human approval > L1 passed > no model flags > baseline tie-break > model score
        q = item.get("qa") or {}
        l1_ok = 0 if (q.get("l1_failures") or q.get("hard_fail", False)) else 1
        human = {"approved": 2, None: 1, "": 1, "rejected": 0}.get(item.get("human"), 1)
        clean = 0 if (q.get("flags") or q.get("needs_review")) else 1
        # S05 regression protection (V3 §4.3): a clean baseline requires a >= 3-point gain (or human approval) to be replaced
        score = float(q.get("total_score", 0.0))
        eff_score = score + (3.0 if (item.get("source") in ("V1", "existing") and clean and l1_ok) else 0.0)
        return (l1_ok, 1 if human == 2 else 0, clean, human, eff_score, score, -int(item.get("attempt", 0)))

    return max(valid, key=rank_key)
