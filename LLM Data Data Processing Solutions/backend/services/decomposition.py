"""Module 2: task decomposition into independently checkable subtasks (decomp-v1)."""
from __future__ import annotations

from sqlalchemy import delete
from sqlalchemy.orm import Session

from ..core.ids import new_id
from ..models import Subtask, Task

# aspect -> (check type, description template)
ASPECTS = [
    ("subject", "vlm", "正确理解主体：{v}"),
    ("setting", "vlm", "正确理解场景：{v}"),
    ("action", "vlm", "正确理解动作：{v}"),
    ("style", "vlm", "正确理解风格：{v}"),
    ("duration", "rule", "正确生成时长：{v} 秒"),
    ("aspect_ratio", "rule", "正确输出比例：{v}"),
    ("resolution", "rule", "分辨率不低于：{v}p"),
    ("subtitles", "rule", "包含字幕"),
    ("narration", "rule", "包含旁白 / 音轨"),
    ("playable", "rule", "文件正常生成并可播放"),
]


def decompose(s: Session, task: Task) -> list[Subtask]:
    p = (task.input_requirements or {}).get("parsed", {})
    s.execute(delete(Subtask).where(Subtask.task_id == task.id))
    values = {
        "subject": p.get("subject"), "setting": " · ".join(x for x in (p.get("setting"), p.get("time_of_day")) if x) or None,
        "action": p.get("action"), "style": p.get("style"), "duration": p.get("duration_s"),
        "aspect_ratio": p.get("aspect_ratio"), "resolution": p.get("resolution"),
        "subtitles": True if p.get("subtitles") else None, "narration": True if p.get("narration") else None,
        "playable": True,
    }
    out = []
    order = 1
    for aspect, check, tpl in ASPECTS:
        v = values.get(aspect)
        if v in (None, "", False):
            continue
        desc = tpl.format(v=f"{v:g}" if isinstance(v, float) else v)
        expected = f"{v:g}" if isinstance(v, float) else str(v)
        if aspect == "duration" and p.get("duration_approx"):
            desc += "（约，容差 ±15%）"
            expected += "~"
        st = Subtask(id=new_id("sub"), task_id=task.id, order=order, aspect=aspect, check_type=check,
                     description=desc, expected=expected)
        s.add(st)
        out.append(st)
        order += 1
    s.flush()
    return out
