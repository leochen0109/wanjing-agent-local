"""Module 1: requirement parsing (rule parser, optionally refined by Qwen) and task generation."""
from __future__ import annotations

import re
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core import config
from ..core.ids import new_id, sha
from ..core.versions import PARSER_LLM, PARSER_RULE, TASKGEN_LLM_VERSION, TASKGEN_VERSION
from ..models import Requirement, Task
from . import llm, visibility
from .dataset import JACCARD, StateError, jaccard

SUBJECTS = {
    "person": ["a person", "person", "someone", "runner", "people", "一个人", "人物", "有人"],
    "man": [" man ", "a man", "old man", "男人", "老人", "男子", "爷爷"],
    "woman": ["woman", "lady", "女人", "女子", "女士"],
    "girl": ["girl", "女孩", "小女孩", "孙女"],
    "boy": ["boy", "男孩", "小男孩"],
    "child": ["child", "kid", "children", "孩子", "小孩"],
    "dog": ["dog", "puppy", "狗", "小狗"],
    "cat": ["cat", "kitten", "猫", "小猫"],
    "car": ["car", "vehicle", "汽车", "跑车"],
    "robot": ["robot", "机器人"],
    "product": ["product", "bottle", "phone", "sneaker", "lipstick", "商品", "产品", "手机", "口红", "球鞋"],
    "bird": ["bird", "eagle", "鸟", "老鹰"],
    "drone shot of city": ["skyline", "城市天际线"],
}
SETTINGS = {
    "beach": ["beach", "seaside", "ocean", "sea shore", "shore", "海边", "海滩", "沙滩"],
    "city street": ["city", "street", "downtown", "城市", "街道", "街头"],
    "forest": ["forest", "woods", "森林", "树林"],
    "mountain": ["mountain", "peak", "山", "山顶"],
    "office": ["office", "办公室"],
    "kitchen": ["kitchen", "厨房"],
    "space": ["outer space", "space station", "太空"],
    "desert": ["desert", "沙漠"],
    "snowfield": ["snow", "雪地", "雪山"],
    "lighthouse": ["lighthouse", "灯塔"],
    "studio": ["studio", "white background", "棚拍", "白底"],
    "park": ["park", "公园"],
    "rooftop": ["rooftop", "天台", "屋顶"],
}
TIMES = {"sunset": ["sunset", "dusk", "日落", "黄昏", "夕阳"], "sunrise": ["sunrise", "dawn", "日出", "黎明"],
         "night": ["night", "夜", "晚上"], "rain": ["rain", "storm", "暴风雨", "雨"], "day": ["daytime", "noon", "白天", "正午"]}
ACTIONS = {
    "running": ["running", "runs", "jogging", "奔跑", "跑步", "跑"], "walking": ["walking", "walks", "strolling", "走路", "散步", "行走"],
    "dancing": ["dancing", "dance", "跳舞"], "flying": ["flying", "flies", "soaring", "飞", "飞翔"],
    "swimming": ["swimming", "游泳"], "jumping": ["jumping", "jumps", "跳跃"], "cooking": ["cooking", "做饭", "烹饪"],
    "talking": ["talking", "speaking", "says", "说话", "对白"], "driving": ["driving", "drives", "开车", "驾驶"],
    "rotating": ["rotating", "spinning", "360", "turntable", "旋转", "转动"], "skateboarding": ["skateboarding", "滑板"],
    "climbing": ["climbing", "climbs", "攀爬", "爬上"], "playing": ["playing", "玩耍"],
}
STYLES = {
    "cinematic": ["cinematic", "film look", "movie", "电影感", "电影级", "电影"], "anime": ["anime", "cartoon", "动漫", "卡通", "动画"],
    "realistic": ["realistic", "photorealistic", "写实", "真实感"], "watercolor": ["watercolor", "水彩"],
    "3d render": ["3d", "pixar", "三维", "3D"], "vintage": ["vintage", "retro", "film grain", "复古", "胶片"],
    "documentary": ["documentary", "纪录片"], "cyberpunk": ["cyberpunk", "neon", "赛博朋克", "霓虹"],
    "commercial": ["commercial", "advertisement", "ad ", "广告", "种草"], "ink painting": ["ink", "水墨", "国风"],
}


def _find(t: str, table: dict) -> list[str]:
    hits = []
    for k, words in table.items():
        for w in words:
            w = w.lower()
            if w.isascii():   # whole words only ("grain" must not match "rain"), plural allowed
                m = re.search(r"(?<![a-z])" + re.escape(w.strip()) + r"(?:s|es)?(?![a-z])", t)
                pos = m.start() if m else -1
            else:
                pos = t.find(w)
            if pos >= 0:
                hits.append((pos, k))
                break
    return [k for _, k in sorted(hits)]


def _num(s: str) -> float | None:
    zh = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "半": 0.5}
    try:
        return float(s)
    except ValueError:
        if s in zh:
            return float(zh[s])
        if s.startswith("十") and len(s) == 2 and s[1] in zh:
            return 10 + zh[s[1]]
        if s.endswith("十") and len(s) == 2 and s[0] in zh:
            return zh[s[0]] * 10
    return None


def rule_parse(text: str) -> dict:
    t = " " + text.lower().replace("：", ":") + " "
    p: dict = {"operation": "generate"}
    # ---- operation
    if re.search(r"\btrim\b|\bcut (the|out)|shorten|剪掉|截取|裁掉|只保留", t):
        p["operation"] = "trim"
    elif re.search(r"what (is|happens)|identify|recognize|describe the video|识别|发生了什么|描述这个视频", t):
        p["operation"] = "understand"
    elif re.search(r"(add|burn|generate)\b[^.。]{0,24}(subtitles|captions)|加字幕|添加字幕|配上字幕", t) and not re.search(r"generate (a|an)\b.*video|生成.*视频", t):
        p["operation"] = "add_subtitles"
    elif re.search(r"\bexport\b|convert|transcode|导出|转码|转成", t):
        p["operation"] = "export"
    elif re.search(r"replace the background|change the background|换背景|替换背景", t):
        p["operation"] = "edit_scene"
    p["input_image"] = bool(re.search(r"image-to-video|from (this|the|my) (image|photo|picture)|animate (this|the|my) (photo|image)|图生视频|这张图|照片动起来|让.*图片", t))
    p["reference"] = bool(re.search(r"reference|same character|consistent character|keep .* consistent|参考|同一个角色|角色一致|保持一致", t))
    # ---- duration
    durs = []
    for m in re.finditer(r"(\d+(?:\.\d+)?|[一二两三四五六七八九十半]{1,2})\s*(?:-|\s)?(second|sec|s\b|秒)", t):
        v = _num(m.group(1))
        if v is not None:
            durs.append(v)
    for m in re.finditer(r"(\d+(?:\.\d+)?|[一二两三四五六七八九十半]{1,2})\s*(?:-|\s)?(minute|min\b|分钟)", t):
        v = _num(m.group(1))
        if v is not None:
            durs.append(v * 60)
    if durs:
        p["duration_s"] = min(durs) if (p["operation"] == "trim" and len(durs) > 1) else durs[0]
        keep = re.search(r"(保留|留下|\bkeep(?: only)?(?: the)?)\D{0,8}?(\d+(?:\.\d+)?|[一二两三四五六七八九十半]{1,2})\s*(?:-|\s)?(second|sec|s\b|秒)", t)
        if p["operation"] == "trim" and keep and _num(keep.group(2)) is not None:
            p["duration_s"] = _num(keep.group(2))      # "cut the first 3 s, keep 20 s" -> deliverable is 20 s
        if re.search(r"(约|大约|左右|上下|about|around|approximately|roughly|~)\s*\d|\d\s*(秒|second|sec|s)?\s*(左右|上下)", t):
            p["duration_approx"] = True
    # ---- aspect ratio
    ars = [f"{a}:{b}" for a, b in re.findall(r"\b(16|9|1|4|3|21)\s*[:x×/]\s*(9|16|1|3|4)\b", t)
           if f"{a}:{b}" in ("16:9", "9:16", "1:1", "4:3", "3:4", "21:9")]
    if re.search(r"vertical|portrait|竖屏|竖版|抖音", t):
        ars.append("9:16")
    if re.search(r"widescreen|landscape|横屏|横版", t):
        ars.append("16:9")
    if re.search(r"square|方形|正方形", t):
        ars.append("1:1")
    if ars:
        p["aspect_ratio"] = ars[0]
    # ---- resolution
    rs = [2160 if v in ("4k", "2160p") else int(v.rstrip("p"))
          for v in re.findall(r"\b(4k|2160p|1440p|1080p|720p|480p)\b", text.lower())]
    if rs:   # "export this 4K clip as 720p" -> the target is the last one mentioned
        p["resolution"] = rs[-1] if p["operation"] == "export" else rs[0]
    # ---- content
    subj = _find(t, SUBJECTS)
    if subj:
        p["subjects"] = subj
        p["subject"] = subj[0]
    st = _find(t, SETTINGS)
    if st:
        p["setting"] = st[0]
    tm = _find(t, TIMES)
    if tm:
        p["time_of_day"] = tm[0]
    ac = _find(t, ACTIONS)
    if ac:
        p["action"] = ac[0]
    sy = _find(t, STYLES)
    if sy:
        p["style"] = sy[0]
    p["subtitles"] = bool(re.search(r"subtitle|caption|字幕", t))
    p["narration"] = bool(re.search(r"narrat|voice-?over|旁白|配音|解说", t))
    p["music"] = bool(re.search(r"\bmusic\b|\bbgm\b|soundtrack|配乐|音乐|背景音乐", t))
    fmt = re.search(r"\b(mp4|webm|gif|mov)\b", t)
    if fmt:
        p["format"] = fmt.group(1)
    # ---- ambiguity / missing info
    amb, miss = [], []
    if len(set(durs)) > 1 and p["operation"] != "trim":
        amb.append(f"多个时长：{sorted(set(durs))}")
    if len(set(ars)) > 1:
        amb.append(f"画幅冲突：{sorted(set(ars))}")
    if p["operation"] == "generate":
        for k, label in (("duration_s", "duration"), ("aspect_ratio", "aspect_ratio"), ("subject", "subject")):
            if not p.get(k):
                miss.append(label)
    if p.get("duration_s") is not None and (p["duration_s"] < 1 or p["duration_s"] > 600):
        amb.append(f"时长超出可交付范围：{p['duration_s']}s")
    p["_ambiguities"], p["_missing"] = amb, miss
    return p


LLM_SYS = """Extract the structured video requirement from the user's text. Output JSON only with keys:
operation (generate|trim|edit_scene|add_subtitles|understand|export), subject, subjects (list), setting, time_of_day,
action, style, duration_s (number or null), aspect_ratio ("16:9"|"9:16"|"1:1"|"4:3"|null), resolution (short side int or null),
subtitles (bool), narration (bool), music (bool), input_image (bool), reference (bool), intent (one sentence).
Use short lowercase English words for subject/setting/action/style. Never invent constraints that are not in the text."""


def parse(text: str, use_llm: bool = True) -> dict:
    p = rule_parse(text)
    engine, version, llm_err = "rule", PARSER_RULE, ""
    if use_llm and llm.available():
        try:
            q = llm.chat_json(LLM_SYS, text)
            filled = []
            for k in ("subject", "setting", "time_of_day", "action", "style", "duration_s", "aspect_ratio", "resolution"):
                if not p.get(k) and q.get(k) not in (None, "", "null"):
                    p[k] = q[k]
                    filled.append(k)
            for k in ("subtitles", "narration", "music", "input_image", "reference"):
                if q.get(k) is True and not p.get(k):
                    p[k] = True
                    filled.append(k)
            if q.get("intent"):
                p["intent"] = q["intent"]
            p["_missing"] = [m for m in p["_missing"] if not p.get({"duration": "duration_s", "aspect_ratio": "aspect_ratio", "subject": "subject"}[m])]
            engine, version = "rule+llm", f"{PARSER_RULE}+{PARSER_LLM}"
            p["_llm_filled"] = filled
        except Exception as e:  # noqa: BLE001
            llm_err = str(e)[:200]
    if not p.get("intent"):
        p["intent"] = describe_intent(p)
    p["_parser"], p["_parser_version"] = engine, version
    if llm_err:
        p["_llm_error"] = llm_err
    return p


def describe_intent(p: dict) -> str:
    op = p.get("operation", "generate")
    if op != "generate":
        return {"trim": "Trim an existing video", "export": "Export / convert a video", "understand": "Understand video content",
                "add_subtitles": "Add subtitles to a video", "edit_scene": "Edit a scene in a video"}.get(op, op)
    bits = [f"{p['duration_s']:g}s" if p.get("duration_s") else "", p.get("aspect_ratio", ""), p.get("style", ""),
            "video of", p.get("subject") or "a scene", p.get("action", ""), ("at " + p["setting"]) if p.get("setting") else "",
            f"({p['time_of_day']})" if p.get("time_of_day") else ""]
    return "Generate a " + " ".join(b for b in bits if b)


def scenario(p: dict) -> str:
    if p.get("style") == "commercial" or p.get("subject") == "product":
        return "Product marketing"
    if p.get("aspect_ratio") == "9:16":
        return "Short-form vertical"
    if p.get("operation") != "generate":
        return "Post-production"
    if p.get("style") == "cinematic" or (p.get("duration_s") or 0) >= 30:
        return "Cinematic short"
    return "General creative"


def create_requirement(s: Session, text: str, source: str = "expert", use_llm: bool = True, provenance: dict | None = None,
                       status: str = "published") -> Requirement:
    p = parse(text, use_llm=use_llm)
    origin = {"real": "real", "expert": "expert", "synthetic": "synthetic", "edge_case": "edge_case"}.get(source, "expert")
    r = Requirement(id=new_id("req"), text=text, language="zh" if re.search(r"[一-鿿]", text) else "en",
                    source=source, origin=origin, intent=p["intent"], scenario=scenario(p),
                    parsed={k: v for k, v in p.items() if not k.startswith("_")},
                    missing_info=p["_missing"], ambiguities=p["_ambiguities"], parser=p["_parser"],
                    parser_version=p["_parser_version"],
                    provenance={**(provenance or {}), **({"llm_filled": p["_llm_filled"]} if p.get("_llm_filled") else {}),
                                **({"llm_error": p["_llm_error"]} if p.get("_llm_error") else {})},
                    status=status)
    s.add(r)
    s.flush()
    return r


def fingerprint(text: str) -> str:
    return sha(re.sub(r"\s+", " ", text.strip().lower()))


def make_task(s: Session, req: Requirement, prompt: str, parsed: dict, source: str, method: str,
              group_key: str, title: str | None = None) -> Task:
    from . import decomposition, rubric, taxonomy
    node, _scores = taxonomy.classify(s, prompt, parsed)
    parent = s.get(type(node), node.parent_id) if node.parent_id else None
    constraints = {k: parsed[k] for k in ("duration_s", "aspect_ratio", "resolution", "format") if parsed.get(k) is not None}
    deliver = {"type": "video", **constraints, "subtitles": bool(parsed.get("subtitles")),
               "narration": bool(parsed.get("narration")), "music": bool(parsed.get("music"))}
    origin = {"real": "real", "expert": "expert", "synthetic": "synthetic", "edge_case": "edge_case"}.get(source, "expert")
    t = Task(id=new_id("task"), requirement_id=req.id, title=title or describe_intent(parsed)[:180], prompt=prompt,
             taxonomy_node_id=node.id, parent_category=parent.name if parent else "", subcategory=node.name,
             scenario=scenario(parsed), required_capabilities=node.capabilities,
             difficulty=taxonomy.difficulty(parsed, constraints),
             input_requirements={"input_image": parsed.get("input_image", False), "reference": parsed.get("reference", False),
                                 "parsed": parsed},
             expected_deliverables=deliver, constraints=constraints, dependencies=[], source=source, origin=origin,
             generation_method=method, fingerprint=fingerprint(prompt), group_key=group_key)
    s.add(t)
    s.flush()
    decomposition.decompose(s, t)
    rubric.generate(s, t)
    return t


VARIANTS = [  # deterministic task synthesis (taskgen-template-v1)
    ("aspect", "9:16", "vertical 9:16 version"),
    ("duration", 5, "shorter 5-second cut"),
    ("style", "anime", "anime-style variant"),
]
EDGE_CASES = [
    ("duration", 0.5, "edge: sub-second duration"),
    ("aspect_conflict", None, "edge: conflicting aspect ratios"),
]


def _rewrite(prompt: str, parsed: dict, kind: str, value) -> tuple[str, dict]:
    p = dict(parsed)
    if kind == "aspect":
        p["aspect_ratio"] = value
        return re.sub(r"\b16\s*:\s*9\b|widescreen|横屏", value, prompt) if re.search(r"16\s*:\s*9|widescreen|横屏", prompt) \
            else prompt.rstrip(". ") + f", in {value} aspect ratio.", p
    if kind == "duration":
        p["duration_s"] = value
        new = re.sub(r"\d+(\.\d+)?\s*(-|\s)?(second|sec|秒)", f"{value:g}-second", prompt, count=1)
        return (new if new != prompt else prompt.rstrip(". ") + f", {value:g} seconds long."), p
    if kind == "style":
        p["style"] = value
        return re.sub(r"cinematic|电影感", value, prompt) if re.search(r"cinematic|电影感", prompt) \
            else prompt.rstrip(". ") + f", {value} style.", p
    if kind == "aspect_conflict":
        p["aspect_ratio"] = "16:9"
        return prompt.rstrip(". ") + ", vertical 9:16 for TikTok but also 16:9 widescreen.", p
    return prompt, p


def generate_tasks(s: Session, req: Requirement, variants: bool = True, edge_cases: bool = True,
                   status: str | None = None) -> list[Task]:
    """Main task + template variants (synthetic) + edge cases, deduplicated by fingerprint."""
    out = []
    group = sha(req.id)[:16]
    existing = {t.fingerprint for t in s.scalars(select(Task)).all()}
    main_fp = fingerprint(req.text)
    if main_fp not in existing:
        out.append(make_task(s, req, req.text, req.parsed, req.source, "manual" if req.source != "synthetic" else "llm", group))
        existing.add(main_fp)
    if req.parsed.get("operation", "generate") == "generate":
        plan = (VARIANTS if variants else []) + (EDGE_CASES if edge_cases else [])
        for kind, value, label in plan:
            prompt, p = _rewrite(req.text, req.parsed, kind, value)
            if fingerprint(prompt) in existing:
                continue
            src = "edge_case" if label.startswith("edge") else "synthetic"
            reparsed = {**rule_parse(prompt), **{k: v for k, v in p.items() if k in ("subject", "setting", "action", "style")}}
            reparsed = {k: v for k, v in reparsed.items() if not k.startswith("_")}
            t = make_task(s, req, prompt, reparsed, src, "edge_case" if src == "edge_case" else "template_variant", group,
                          title=f"{describe_intent(reparsed)[:150]} · {label}")
            t.input_requirements = {**t.input_requirements, "provenance": {"from_requirement": req.id, "method": TASKGEN_VERSION, "variant": label}}
            out.append(t)
            existing.add(fingerprint(prompt))
    # a requirement that is only confirmed has not been published yet: neither have its tasks
    for task in out:
        task.status = status or ("draft" if req.status != "published" else "published")
    s.flush()
    return out


# ------------------------------------------------------------------ editing (draft -> confirmed -> published)
ASPECTS = ("16:9", "9:16", "1:1", "4:3", "3:4", "21:9")
TEXT_FIELDS = ("operation", "subject", "setting", "time_of_day", "action", "style", "format")
FLAG_FIELDS = ("subtitles", "narration", "music", "input_image", "reference")


def _checked(key: str, value):
    if value in (None, ""):
        return None
    if key in FLAG_FIELDS and isinstance(value, bool):
        return value
    if key in TEXT_FIELDS and isinstance(value, str) and len(value) <= 80:
        return value.strip()
    if key == "aspect_ratio" and value in ASPECTS:
        return value
    if key in ("duration_s", "resolution") and isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return value
    raise ValueError(f"not a valid value for {key!r}" if key in (*FLAG_FIELDS, *TEXT_FIELDS, "aspect_ratio", "duration_s", "resolution")
                     else f"unknown field {key!r}")


def edit_requirement(s: Session, req: Requirement, changes: dict) -> Requirement:
    """A person corrects the text or what the parser read from it. Only while the requirement is a draft."""
    if req.status != "draft":
        raise StateError(f"only a draft can be edited (this requirement is {req.status})")
    parsed, ambiguities, edited = dict(req.parsed), list(req.ambiguities), set((req.provenance or {}).get("edited", []))
    text = (changes.get("text") or "").strip()
    if text and text != req.text:
        fresh = parse(text, use_llm=False)
        req.text, req.language = text, "zh" if re.search(r"[一-鿿]", text) else "en"
        parsed, ambiguities = {k: v for k, v in fresh.items() if not k.startswith("_")}, fresh["_ambiguities"]
        req.parser, req.parser_version = fresh["_parser"], fresh["_parser_version"]
        edited = {"text"}
    for key, value in (changes.get("parsed") or {}).items():
        value = _checked(key, value)
        if value is None:
            parsed.pop(key, None)
        else:
            parsed[key] = value
        edited.add(key)
        if key == "duration_s":
            ambiguities = [a for a in ambiguities if "时长" not in a]
        if key == "aspect_ratio":
            ambiguities = [a for a in ambiguities if "画幅" not in a]
    if "intent" not in parsed or changes.get("parsed"):
        parsed["intent"] = describe_intent({k: v for k, v in parsed.items() if k != "intent"})
    req.parsed = parsed
    req.intent = (changes.get("intent") or "").strip() or parsed["intent"]
    req.scenario = (changes.get("scenario") or "").strip() or scenario(parsed)
    req.ambiguities = ambiguities
    req.missing_info = [label for key, label in (("duration_s", "duration"), ("aspect_ratio", "aspect_ratio"), ("subject", "subject"))
                        if parsed.get("operation", "generate") == "generate" and not parsed.get(key)]
    req.provenance = {**(req.provenance or {}), "edited": sorted(edited)}
    s.flush()
    return req


def confirm(s: Session, req: Requirement, variants: bool = True, edge_cases: bool = False) -> list[Task]:
    if req.status != "draft":
        raise StateError(f"only a draft can be confirmed (this requirement is {req.status})")
    req.status = "confirmed"
    req.provenance = {**(req.provenance or {}), "confirmed_at": time.time()}
    return generate_tasks(s, req, variants, edge_cases)


def publish(s: Session, req: Requirement) -> Requirement:
    if req.status != "confirmed":
        raise StateError(f"confirm the requirement before publishing it (it is {req.status})")
    req.status = "published"
    # model-written tasks are accepted one by one; publishing the requirement does not accept them
    for task in s.scalars(select(Task).where(Task.requirement_id == req.id, Task.status == "draft", Task.generation_method != "llm")):
        task.status = "published"
    s.flush()
    return req


# ------------------------------------------------------------------ similarity (a hint; a person decides)
def similar_tasks(s: Session, text: str, exclude_requirement_id: str | None = None, limit: int = 5) -> list[dict]:
    hidden = visibility.hidden_task_ids(s)            # hidden tasks are not even named: a probe text must learn nothing
    found = []
    for task in s.scalars(select(Task).where(Task.status != "rejected")):
        if task.id in hidden or task.requirement_id == exclude_requirement_id:
            continue
        sim = jaccard(text, task.prompt)
        if sim >= JACCARD:
            found.append({"task_id": task.id, "title": task.title, "similarity": round(sim, 3)})
    return sorted(found, key=lambda x: -x["similarity"])[:limit]


# ------------------------------------------------------------------ model-written candidates (spec v2 U1)
TASKGEN_SYS = """You write test tasks for a video generation agent. Starting from the user's requirement, write {n} further
requests that real users might send: change one or two things at a time (subject, setting, action, style, duration,
aspect ratio, audio, subtitles), in the same language as the requirement. Make at most two of them edge cases
(contradictory, extreme or underspecified requests). Reply with JSON only:
{{"tasks":[{{"prompt":"...","edge_case":false}}]}}"""


def generate_tasks_llm(s: Session, req: Requirement, n: int = 4) -> tuple[list[Task], str, str]:
    """(tasks, method used, note). Model-written tasks are drafts until a person accepts each one."""
    why = "no model key (or offline mode): used the fixed templates instead"
    if llm.available():
        try:
            answer = llm.chat_json(TASKGEN_SYS.format(n=n), req.text)
            existing = {t.fingerprint for t in s.scalars(select(Task))}
            out = []
            for item in (answer.get("tasks") or [])[:n]:
                prompt = item.get("prompt").strip() if isinstance(item, dict) and isinstance(item.get("prompt"), str) else ""
                if not prompt or len(prompt) > 2000 or fingerprint(prompt) in existing:
                    continue
                parsed = {k: v for k, v in rule_parse(prompt).items() if not k.startswith("_")}
                edge = item.get("edge_case") is True
                task = make_task(s, req, prompt, parsed, "edge_case" if edge else "synthetic", "llm", sha(req.id)[:16],
                                 title=describe_intent(parsed)[:180])
                task.status = "draft"
                task.input_requirements = {**task.input_requirements, "provenance": {
                    "from_requirement": req.id, "method": TASKGEN_LLM_VERSION, "model": config.LLM_MODEL}}
                existing.add(task.fingerprint)
                out.append(task)
            if out:
                s.flush()
                return out, "llm", ""
            why = "the model returned no usable task: used the fixed templates instead"
        except Exception as e:  # noqa: BLE001
            why = f"the model call failed ({str(e)[:160]}): used the fixed templates instead"
    return generate_tasks(s, req, True, True), "template", why
