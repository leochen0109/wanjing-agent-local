"""The specialist agents (编剧 / 主体设计师 / 导演 / 提示词工程师 / 质检).

Each one is a single structured LLM call that reads and writes the project JSON.
The orchestrator (制片人, see orchestrator.py) decides when to call which.
"""
from __future__ import annotations

import json
import re

from .. import llm
from ..providers.dashscope import VOICES
from . import skills as sk

NARRATIVE = {
    "dialogue": "对白演绎：人物之间用台词推进剧情，可少量旁白。",
    "narration": "旁白解说：由画外旁白（解说员）讲述，人物基本不开口，可偶尔一句关键台词。",
    "first_person": "第一人称解说：主角用'我'的口吻做画外独白讲述自己的故事。",
}


def _skill_guide(project: dict) -> str:
    s = sk.SKILL_MAP.get(project.get("skill") or "")
    return f"【技能：{s['name']}】{s['guide']}" if s else ""


def _style_line(project: dict) -> str:
    st = project["settings"]
    return st.get("style_name") or st.get("style_id") or "未指定（由你根据题材判断）"


def _compact(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


# =====================================================================  编剧 Screenwriter
SCREENWRITER_SYS = """你是「万镜」视频创作团队的编剧 Agent，擅长短视频、短剧、广告和电影短片剧本。
根据用户创意写出可以直接拍摄（生成）的分场剧本。要求：
- 画面化：每一行动作描述都应能变成一个画面，避免心理描写和无法拍出来的抽象句。
- 时长控制：中文台词/旁白约每秒 4 个字；全片总时长接近目标时长。
- 角色数量克制（一般不超过 4 个有名字的角色），场景数量克制（一般 1-4 个），便于保持一致性。
- 名字固定：同一角色/场景在全剧中只用一个名字。
- 不要出现真实存在的名人、品牌 logo 或受版权保护的角色。
只输出 JSON，结构：
{
 "title": "片名",
 "logline": "一句话梗概",
 "genre": "类型",
 "tone": "基调",
 "style_suggestion": "推荐的视觉风格（从给定风格列表中选 id）",
 "scenes": [
   {"id": "sc1", "heading": "1 场景名 时间 内/外", "location": "场景名", "time": "日/夜/黄昏…", "summary": "本场概要",
    "lines": [
      {"type": "action", "text": "动作/画面描述"},
      {"type": "dialogue", "speaker": "角色名", "emotion": "情绪", "text": "台词"},
      {"type": "narration", "speaker": "旁白", "text": "旁白内容"}
    ]}
 ]
}"""


def write_script(project: dict, brief: str, instruction: str = "") -> dict:
    st = project["settings"]
    style_ids = ", ".join(f"{s['id']}({s['name_zh']})" for s in sk.styles())
    parts = [
        f"用户创意 / 素材：\n{brief or project.get('brief', '')}",
        _skill_guide(project),
        f"叙事方式：{NARRATIVE.get(st.get('narrative_mode', 'dialogue'))}",
        f"目标时长：约 {st.get('target_duration', 60)} 秒；画幅 {st.get('aspect', '16:9')}。",
        f"当前视觉风格：{_style_line(project)}；可选风格 id：{style_ids}",
    ]
    if project.get("uploads"):
        parts.append("用户上传的素材：" + "；".join(f"{u['name']}（{u.get('note') or u['kind']}）" for u in project["uploads"]))
    if project.get("script") and instruction:
        parts.append(f"当前剧本：{_compact(project['script'])}\n\n修改要求：{instruction}\n请在当前剧本基础上修改，未提到的部分保持不变，输出完整剧本。")
    elif instruction:
        parts.append(f"补充要求：{instruction}")
    data = llm.chat_json(SCREENWRITER_SYS, "\n\n".join(p for p in parts if p), temperature=0.85)
    scenes = data.get("scenes") or []
    for i, sc in enumerate(scenes, 1):
        sc.setdefault("id", f"sc{i}")
        sc["lines"] = [l for l in (sc.get("lines") or []) if l.get("text")]
    data["scenes"] = scenes
    return data


# =====================================================================  主体设计师 Anchor designer
ANCHOR_SYS = """你是「万镜」视频创作团队的主体设计师（美术指导）Agent。
你的任务是从剧本中提取需要在多个镜头中保持一致的「主体锚点」：角色(character)、场景(scene)、道具(prop)。
每个锚点会先生成一张设定图，之后所有分镜都以它作为参考图，保证不崩脸、不穿帮。
规则：
- 角色：只描述长期固定的外观（性别、年龄感、脸型五官、发型发色、体型、标志性服装与配色、配饰），不要写表情和动作。
  同一角色若换装明显，拆成两个锚点，名字如「林夏(婚纱)」。
- 场景：描述空间结构、关键陈设、材质、光线时间、色调氛围，不含人物。
- 道具：只提取对剧情重要、会反复出现的物件（最多 4 个），描述形状、材质、颜色、细节。
- visual_prompt：用于文生图的详细中文描述（60-120字），把外观特征写全写具体，不写画风（画风另外统一加）。
- 为每个角色从音色列表中选择最贴合的 voice。
- 已锁定(locked)的锚点不要修改，原样保留其 name。
只输出 JSON：
{"anchors":[{"type":"character|scene|prop","name":"名称","description":"简短中文设定","visual_prompt":"详细外观描述",
  "gender":"male|female|","age":"年龄感","voice":"音色id（仅角色）"}],
 "remove":["需要删除的旧锚点名称（通常为空）"]}"""


def design_anchors(project: dict, instruction: str = "") -> dict:
    voices = "; ".join(f"{v['id']}={v['name']}({v['gender']})" for v in VOICES)
    existing = [{k: a.get(k) for k in ("type", "name", "description", "visual_prompt", "gender", "age", "voice", "locked")}
                for a in project.get("anchors", [])]
    parts = [
        f"剧本：{_compact(project.get('script') or {'brief': project.get('brief')})}",
        f"音色列表：{voices}",
        f"已有锚点：{_compact(existing)}" if existing else "",
        "用户上传素材：" + "；".join(f"{u['name']}：{u.get('note') or ''}" for u in project.get("uploads", [])) if project.get("uploads") else "",
        f"修改要求：{instruction}" if instruction else "",
    ]
    return llm.chat_json(ANCHOR_SYS, "\n\n".join(p for p in parts if p), temperature=0.6)


# =====================================================================  导演 Director (storyboard)
DIRECTOR_SYS = """你是「万镜」视频创作团队的导演 / 分镜师 Agent。把剧本拆成可逐个生成视频的分镜镜头。
规则：
1. 一个镜头 = 一个主要动作/一个视觉节拍；每个镜头 2-10 秒（最长不超过 15 秒）。
2. 一个镜头最多一个说话人；多人对话拆成正反打镜头。台词长度要和时长匹配（约每秒 4 个字，留 0.5 秒余量）。
3. 景别从：大远景/远景/全景/中景/近景/特写/大特写 中选；角度从：平视/俯视/仰视/鸟瞰/过肩/主观视角/荷兰角 中选；
   运镜从：固定/缓慢推进/拉远/左摇/右摇/跟拍/环绕/升降/手持 中选。景别要有节奏变化，开场常用建立镜头。
4. characters/scene/props 只能使用给定锚点中的名称，只列画面中可见的。
5. narration 填画外旁白（旁白解说或第一人称模式使用），dialogue+speaker 填画内台词。
6. transition 可选：切/淡入/淡出/叠化，默认切。
7. 所有镜头时长之和接近目标总时长。
8. 若是修改已有分镜：对没有改动的镜头，在 keep_id 中填写原镜头 id。
只输出 JSON：
{"shots":[{"keep_id":"","scene":"场景锚点名","characters":["角色名"],"props":["道具名"],"shot_size":"中景","angle":"平视",
 "movement":"缓慢推进","duration":5,"action":"画面中发生了什么（人物动作+神态+环境变化）","dialogue":"","speaker":"",
 "narration":"","transition":"切"}]}"""


def plan_storyboard(project: dict, instruction: str = "") -> dict:
    anchors = [{"type": a["type"], "name": a["name"]} for a in project.get("anchors", [])]
    st = project["settings"]
    parts = [
        f"剧本：{_compact(project.get('script'))}",
        f"锚点：{_compact(anchors)}",
        f"叙事方式：{NARRATIVE.get(st.get('narrative_mode', 'dialogue'))}；目标总时长约 {st.get('target_duration', 60)} 秒；画幅 {st.get('aspect')}",
        _skill_guide(project),
    ]
    if project.get("shots") and instruction:
        cur = [{k: s.get(k) for k in ("id", "scene", "characters", "props", "shot_size", "angle", "movement", "duration",
                                      "action", "dialogue", "speaker", "narration", "transition")} for s in project["shots"]]
        parts.append(f"当前分镜：{_compact(cur)}\n修改要求：{instruction}\n输出修改后的完整分镜列表。")
    elif instruction:
        parts.append(f"补充要求：{instruction}")
    return llm.chat_json(DIRECTOR_SYS, "\n\n".join(p for p in parts if p), temperature=0.6)


# =====================================================================  提示词工程师 Prompt engineer
PROMPT_SYS = """你是「万镜」视频创作团队的提示词工程师 Agent，负责把分镜翻译成图像/视频模型最容易理解的提示词。
对每个镜头输出：
- image_prompt：首帧画面的中文提示词（80-160字）。结构：景别+角度 → 主体（用【锚点名】指代角色/场景/道具，并点出其最关键的1-2个外观特征）
  → 动作与表情 → 环境与光线 → 构图。不要写画风（会统一追加），不要让画面出现字幕或文字（除非剧情要求的招牌等）。
  涉及手握道具、推门、涉水、火焰等物理交互时，明确写出自然接触位置与重心关系，避免悬浮与穿模。
- video_prompt：图生视频的运动提示词（40-90字），只描述这几秒内发生的运动：人物动作、表情变化、环境动态、镜头运动。
  动作幅度符合真实物理惯性，不引入新人物，不改变场景；仅当说话人面部清晰可见（近景/特写/中景正面或侧面）且有台词时，写「【角色名】开口说话，口型与神态自然」，远景或背影镜头不要强求张嘴特写。
只输出 JSON：{"prompts":[{"id":"S01","image_prompt":"…","video_prompt":"…"}]}"""


def engineer_prompts(project: dict, shots: list[dict]) -> dict[str, dict]:
    anchors = [{"type": a["type"], "name": a["name"], "look": a.get("visual_prompt") or a.get("description")} for a in project["anchors"]]
    out: dict[str, dict] = {}
    for i in range(0, len(shots), 12):
        batch = shots[i:i + 12]
        brief = [{k: s.get(k) for k in ("id", "scene", "characters", "props", "shot_size", "angle", "movement", "duration",
                                        "action", "dialogue", "speaker")} for s in batch]
        data = llm.chat_json(PROMPT_SYS, f"锚点：{_compact(anchors)}\n\n画幅：{project['settings'].get('aspect')}\n\n分镜：{_compact(brief)}", temperature=0.5)
        for p in data.get("prompts", []):
            if p.get("id"):
                out[p["id"]] = p
    return out


# =====================================================================  质检 QA (vision)
QA_PROMPT = """你是视频创作团队的质检 Agent。第1张图是待检查的分镜首帧，后面的图依次是参考锚点：{refs}。
分镜要求：{action}
检查：角色外观是否与参考一致（脸、发型、服装）、场景是否一致、画面是否符合分镜要求、是否有畸形手指/多余肢体/乱码文字。
只输出 JSON：{{"score": 1-10, "issues": ["问题"], "fix": "如果需要重画，给出一句修正提示词；否则空字符串"}}"""


def review_keyframe(keyframe_path: str, ref_paths: list[str], ref_names: list[str], action: str) -> dict:
    return llm.vision_json(QA_PROMPT.format(refs="、".join(ref_names) or "无", action=action), [keyframe_path] + ref_paths[:4])


def describe_upload(path: str, hint: str = "") -> dict:
    prompt = ("请描述这张图片中的主体，用于后续生成视频时保持外观一致。" + (f"用户说明：{hint}。" if hint else "") +
              '只输出 JSON：{"type":"character|prop|scene","name":"简短名称","description":"外观描述，60-120字，具体到颜色材质形状特征"}')
    return llm.vision_json(prompt, [path])


def slug(text: str) -> str:
    return re.sub(r"[^\w一-鿿]+", "_", text)[:24].strip("_") or "item"
