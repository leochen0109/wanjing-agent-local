"""Taxonomy tax-v1 (spec §3 Module 2) and rule-based classification."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.versions import TAXONOMY_VERSION
from ..models import Task, TaxonomyNode

TREE = [
    ("Video Generation", "视频生成", [
        ("Text-to-Video", ["Prompt understanding", "Video generation"],
         ["generate", "create", "make", "生成", "制作", "做一个", "拍"]),
        ("Image-to-Video", ["Image understanding", "Motion generation"],
         ["image-to-video", "from this image", "from the image", "animate", "photo", "图生视频", "这张图", "图片动起来", "让照片"]),
        ("Reference-based Generation", ["Reference understanding", "Consistency"],
         ["reference", "consistent", "same character", "keep the character", "参考", "一致", "同一个角色", "保持角色", "storyboard", "分镜"]),
    ]),
    ("Video Editing", "视频剪辑", [
        ("Video Trimming", ["Timeline operations", "Clip operations"],
         ["trim", "cut", "clip the", "shorten", "remove the first", "剪掉", "裁剪", "截取", "剪辑"]),
        ("Scene Editing", ["Scene modification", "Content preservation"],
         ["replace the background", "change the background", "remove the", "edit the scene", "换背景", "替换", "去掉画面", "修改场景"]),
        ("Subtitle & Audio", ["Subtitles", "Audio", "Sync"],
         ["subtitle", "caption", "voiceover", "narration", "music", "bgm", "字幕", "配音", "旁白", "配乐", "背景音乐"]),
    ]),
    ("Video Understanding", "视频理解", [
        ("Scene Recognition", ["Scene recognition", "Object recognition"],
         ["what is in", "identify", "recognize", "detect", "识别", "画面里有什么", "检测"]),
        ("Temporal Understanding", ["Temporal reasoning", "Action understanding"],
         ["when does", "what happens", "timeline of", "sequence of actions", "什么时候", "发生了什么", "动作顺序"]),
    ]),
    ("Video Delivery", "视频交付", [
        ("Export & Format", ["Format", "Resolution", "File delivery"],
         ["export", "convert", "transcode", "mp4", "webm", "gif", "导出", "转码", "格式转换"]),
        ("Storage & Sharing", ["Storage", "Links", "Delivery"],
         ["share", "upload", "link", "save to", "分享", "上传", "链接", "保存到"]),
    ]),
]


def seed(s: Session) -> None:
    if s.scalar(select(TaxonomyNode).limit(1)):
        return
    for i, (parent, zh, children) in enumerate(TREE, 1):
        pid = f"tx_{i}"
        s.add(TaxonomyNode(id=pid, parent_id=None, name=parent, level=1, description=zh,
                           capabilities=[], keywords=[], taxonomy_version=TAXONOMY_VERSION))
        for j, (name, caps, kws) in enumerate(children, 1):
            s.add(TaxonomyNode(id=f"tx_{i}_{j}", parent_id=pid, name=name, level=2, capabilities=caps,
                               keywords=kws, taxonomy_version=TAXONOMY_VERSION))
    s.flush()


def classify(s: Session, text: str, parsed: dict) -> tuple[TaxonomyNode, dict]:
    """Highest keyword score wins; generation tasks default to Text-to-Video.
    Returns (node, {node_name: score}) so the UI can show why."""
    t = text.lower()
    scores: dict[str, float] = {}
    leaves = s.scalars(select(TaxonomyNode).where(TaxonomyNode.level == 2)).all()
    for n in leaves:
        sc = sum(1.0 for k in n.keywords if k in t)
        scores[n.name] = sc
    # structured signals from the parser outweigh loose keywords
    if parsed.get("input_image"):
        scores["Image-to-Video"] = scores.get("Image-to-Video", 0) + 3
    if parsed.get("reference"):
        scores["Reference-based Generation"] = scores.get("Reference-based Generation", 0) + 2
    if parsed.get("operation") == "trim":
        scores["Video Trimming"] = scores.get("Video Trimming", 0) + 3
    if parsed.get("operation") == "export":
        scores["Export & Format"] = scores.get("Export & Format", 0) + 3
    if parsed.get("operation") == "understand":
        scores["Scene Recognition"] = scores.get("Scene Recognition", 0) + 2
    if parsed.get("operation") == "add_subtitles":
        scores["Subtitle & Audio"] = scores.get("Subtitle & Audio", 0) + 3
    if parsed.get("operation", "generate") == "generate" and not parsed.get("input_image") and not parsed.get("reference"):
        scores["Text-to-Video"] = scores.get("Text-to-Video", 0) + 1.5
        # audio words inside a generation request are a requirement, not the task type
        scores["Subtitle & Audio"] = min(scores.get("Subtitle & Audio", 0), 1.0)
    best = max(leaves, key=lambda n: (scores.get(n.name, 0), n.name == "Text-to-Video"))
    return best, {k: v for k, v in sorted(scores.items(), key=lambda kv: -kv[1]) if v > 0}


def difficulty(parsed: dict, constraints: dict) -> str:
    pts = 0
    pts += sum(1 for k in ("duration_s", "aspect_ratio", "resolution") if constraints.get(k))
    pts += 1 if parsed.get("style") else 0
    pts += 2 if parsed.get("subtitles") or parsed.get("narration") else 0
    pts += 2 if (parsed.get("duration_s") or 0) > 30 else 0
    pts += 2 if len(parsed.get("subjects") or []) > 1 else 0
    pts += 1 if parsed.get("action") in ("dancing", "fighting", "juggling", "skateboarding", "跳舞", "打斗") else 0
    pts += 2 if parsed.get("reference") or parsed.get("input_image") else 0
    return "easy" if pts <= 2 else "medium" if pts <= 5 else "hard"


def coverage(s: Session) -> list[dict]:
    nodes = s.scalars(select(TaxonomyNode)).all()
    tasks = s.scalars(select(Task)).all()
    out = []
    for n in nodes:
        if n.level == 1:
            kids = [c.id for c in nodes if c.parent_id == n.id]
            cnt = sum(1 for t in tasks if t.taxonomy_node_id in kids)
        else:
            cnt = sum(1 for t in tasks if t.taxonomy_node_id == n.id)
        d = n.to_dict()
        d["task_count"] = cnt
        d["by_origin"] = {}
        for t in tasks:
            if (n.level == 2 and t.taxonomy_node_id == n.id) or (n.level == 1 and t.parent_category == n.name):
                d["by_origin"][t.origin] = d["by_origin"].get(t.origin, 0) + 1
        out.append(d)
    return out
