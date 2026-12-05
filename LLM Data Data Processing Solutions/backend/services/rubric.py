"""Module 3: rubric generation from subtasks (rubric-template-v1), versioned edits, approval.
Weights come from the template (spec §5.5.8), never from the judge model."""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core.ids import new_id
from ..core.versions import RUBRIC_TEMPLATE
from ..models import Rubric, RubricCriterion, Subtask, Task

TEMPLATE = {
    #  aspect        dimension            type   weight verification        evidence
    "duration":     ("Duration",          "hard", 15, "rule:duration",     "容器元数据与解码时长"),
    "aspect_ratio": ("Aspect ratio",      "hard", 10, "rule:aspect_ratio", "视频宽高"),
    "playable":     ("Playable file",     "hard", 20, "rule:playable",     "成功解码首帧、文件完整"),
    "resolution":   ("Resolution",        "hard",  5, "rule:resolution",   "视频短边像素"),
    "subtitles":    ("Subtitles",         "hard",  5, "rule:subtitles",    "字幕轨或 SRT 产物"),
    "narration":    ("Audio / narration", "hard",  5, "rule:audio",        "音频轨"),
    "subject":      ("Subject",           "soft", 15, "vlm:subject",       "抽帧画面中的主体"),
    "setting":      ("Setting",           "soft", 15, "vlm:setting",       "抽帧画面中的场景"),
    "action":       ("Action",            "soft", 15, "vlm:action",        "多帧时序变化"),
    "style":        ("Style",             "soft", 10, "vlm:style",         "整体视觉风格"),
}


def generate(s: Session, task: Task, note: str = "") -> Rubric:
    subs = s.scalars(select(Subtask).where(Subtask.task_id == task.id).order_by(Subtask.order)).all()
    version = (s.scalar(select(func.max(Rubric.version)).where(Rubric.task_id == task.id)) or 0) + 1
    rb = Rubric(id=new_id("rub"), task_id=task.id, version=version, status="approved", generator=RUBRIC_TEMPLATE,
                approved_by="template", note=note)
    s.add(rb)
    s.flush()
    rows = [(st, TEMPLATE[st.aspect]) for st in subs if st.aspect in TEMPLATE]
    total = sum(t[2] for _, t in rows) or 1
    for i, (st, (dim, typ, w, ver, ev)) in enumerate(rows, 1):
        c = RubricCriterion(id=new_id("crit"), rubric_id=rb.id, code=f"C{i}", dimension=dim, description=st.description,
                            expected=st.expected, verification=ver, weight=round(w * 100.0 / total, 2),
                            threshold=1.0 if typ == "hard" else 0.6, evidence_required=ev, type=typ)
        s.add(c)
    rb.total_weight = 100.0
    s.flush()
    return rb


def latest(s: Session, task_id: str) -> Rubric | None:
    return s.scalar(select(Rubric).where(Rubric.task_id == task_id).order_by(Rubric.version.desc()).limit(1))


def latest_approved(s: Session, task_id: str) -> Rubric | None:
    """The only rubric new scores and new dataset versions may use (spec v2 F4)."""
    return s.scalar(select(Rubric).where(Rubric.task_id == task_id, Rubric.status == "approved")
                    .order_by(Rubric.version.desc()).limit(1))


def criteria(s: Session, rubric_id: str) -> list[RubricCriterion]:
    return list(s.scalars(select(RubricCriterion).where(RubricCriterion.rubric_id == rubric_id).order_by(RubricCriterion.code)))


def as_dict(s: Session, rb: Rubric) -> dict:
    d = rb.to_dict()
    d["criteria"] = [c.to_dict() for c in criteria(s, rb.id)]
    d["versions"] = [r.version for r in s.scalars(select(Rubric).where(Rubric.task_id == rb.task_id).order_by(Rubric.version))]
    return d


def save_new_version(s: Session, rb: Rubric, items: list[dict], editor: str, note: str) -> Rubric:
    """Editing never mutates a rubric that results may already reference: it creates version n+1 (draft)."""
    version = (s.scalar(select(func.max(Rubric.version)).where(Rubric.task_id == rb.task_id)) or 0) + 1
    new = Rubric(id=new_id("rub"), task_id=rb.task_id, version=version, status="draft", generator=f"edited:{editor}",
                 note=note)
    s.add(new)
    s.flush()
    total = sum(float(it.get("weight", 0)) for it in items) or 1.0
    for i, it in enumerate(items, 1):
        typ = it.get("type", "soft")
        s.add(RubricCriterion(id=new_id("crit"), rubric_id=new.id, code=f"C{i}", dimension=it.get("dimension", "Custom"),
                              description=it.get("description", ""), expected=str(it.get("expected", "")),
                              verification=it.get("verification", "vlm:custom"),
                              weight=round(float(it.get("weight", 0)) * 100.0 / total, 2),
                              threshold=float(it.get("threshold", 1.0 if typ == "hard" else 0.6)),
                              evidence_required=it.get("evidence_required", ""), type=typ))
    s.flush()
    return new


def approve(s: Session, rb: Rubric, who: str) -> Rubric:
    rb.status, rb.approved_by = "approved", who
    s.flush()
    return rb
