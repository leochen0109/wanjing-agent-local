"""Homepage covers (spec §3): generate candidates, let a person pick, ship the pick as a static asset.

    python -m app.tools.covers generate [skill_id ...] [--n 3] [--budget 10]
    python -m app.tools.covers list
    python -m app.tools.covers select <skill_id> <candidate_file> [--by Leo]

Candidates live in data/cover_candidates/ (not committed). A selected cover is converted to a
1280x720 WebP of at most 200 KB in web/assets/covers/<skill_id>.webp and recorded in
web/assets/covers/manifest.json; both are committed, so a fresh clone shows the covers without a key.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import threading
import time
from pathlib import Path

from PIL import Image

from .. import llm, media, settings
from ..agents.skills import SKILLS
from .cover_prompts import NEGATIVE, prompt_for

ROOT = Path(__file__).resolve().parents[2]
COVERS_DIR = ROOT / "web" / "assets" / "covers"
MANIFEST = COVERS_DIR / "manifest.json"
CAND_DIR = settings.DATA_DIR / "cover_candidates"
CAND_FILE = CAND_DIR / "candidates.json"
SIZE = "1664*928"
OUT_W, OUT_H = 1280, 720
MAX_BYTES = 200_000
IMAGE_COST, CHECK_COST = 0.20, 0.03
_lock = threading.RLock()
STATE = {"running": False, "done": 0, "total": 0, "error": "", "skill": ""}

TEXT_CHECK_PROMPT = ("这是一张网站首页卡片的封面图。请检查画面中是否出现任何可读或乱码的文字、字母、数字、招牌字样、"
                     "Logo、商标或水印（模糊到无法辨认的纹理不算）。只输出合法 JSON："
                     '{"has_text": true或false, "note": "若有，写明位置与内容"}')


def skill_ids() -> list[str]:
    return [s["id"] for s in SKILLS]


def _read(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def candidates() -> dict:
    return _read(CAND_FILE, {"spent_cny": 0.0, "skills": {}})


def manifest() -> dict:
    return _read(MANIFEST, {"covers": {}})


def cover_url(skill_id: str) -> str:
    """Static URL with a content hash, or "" when the cover is missing (the card then shows its fallback)."""
    entry = manifest().get("covers", {}).get(skill_id)
    f = COVERS_DIR / f"{skill_id}.webp"
    if not entry or not f.exists():
        return ""
    return f"/static/assets/covers/{skill_id}.webp?v={entry.get('sha256', '')[:8]}"


def text_check(path: Path) -> dict:
    try:
        r = llm.vision_json(TEXT_CHECK_PROMPT, [path])
        return {"has_text": bool(r.get("has_text")), "note": str(r.get("note") or "")[:200], "checked": True}
    except Exception as e:  # noqa: BLE001
        return {"has_text": None, "note": f"检查失败: {str(e)[:120]}", "checked": False}


def _generate_one(skill_id: str, out: Path) -> dict:
    s = settings.load()
    prompt = prompt_for(skill_id)
    rec = {"file": out.name, "ts": time.time(), "prompt": prompt, "model": s.get("image_model", "wan2.7-image-pro")}
    if settings.media_mode(s) != "real":
        name = next((x["name"] for x in SKILLS if x["id"] == skill_id), skill_id)
        media.placeholder_image(out, name, "模拟模式下的占位候选（未调用模型）", (1664, 928))
        rec.update(model="mock", mock=True, cost_cny=0.0)
        return rec
    from ..providers.dashscope import DashScope
    audit: dict = {}
    ds = DashScope(s, audit_hook=lambda r: audit.update(r))
    ds.image(prompt, out, size=SIZE, negative=NEGATIVE)
    rec.update(task_id=audit.get("task_id", ""), cost_cny=IMAGE_COST)
    return rec


def generate(ids: list[str] | None = None, n: int = 3, budget_cny: float | None = None) -> dict:
    """Make n candidates per skill and run the text check on each. Stops at the budget."""
    ids = ids or skill_ids()
    unknown = [i for i in ids if i not in skill_ids()]
    if unknown:
        raise ValueError(f"未知技能: {unknown}")
    budget = float(budget_cny if budget_cny is not None else settings.load().get("cover_budget_cny", 10.0))
    real = settings.media_mode() == "real"
    with _lock:
        STATE.update(running=True, done=0, total=len(ids) * n, error="", skill="")
    made = []
    try:
        for sid in ids:
            for k in range(n):
                with _lock:
                    c = candidates()
                    if real and c["spent_cny"] + IMAGE_COST + CHECK_COST > budget:
                        raise RuntimeError(f"封面生成预算用尽：已用 ¥{c['spent_cny']:.2f}，上限 ¥{budget:.2f}")
                STATE["skill"] = sid
                out = CAND_DIR / sid / f"{sid}_{int(time.time() * 1000)}_{k}.png"
                out.parent.mkdir(parents=True, exist_ok=True)
                rec = _generate_one(sid, out)
                rec["text_check"] = text_check(out) if real else {"has_text": None, "note": "模拟模式未检查", "checked": False}
                if real:
                    rec["cost_cny"] = round(rec.get("cost_cny", 0) + CHECK_COST, 3)
                with _lock:
                    c = candidates()
                    c["skills"].setdefault(sid, []).append(rec)
                    c["spent_cny"] = round(c["spent_cny"] + rec.get("cost_cny", 0), 3)
                    _write(CAND_FILE, c)
                made.append(f"{sid}/{rec['file']}")
                STATE["done"] += 1
    except Exception as e:  # noqa: BLE001
        STATE["error"] = str(e)[:300]
        raise
    finally:
        STATE["running"] = False
    return {"made": made, "spent_cny": candidates()["spent_cny"]}


def generate_async(ids: list[str] | None = None, n: int = 3) -> bool:
    if STATE["running"]:
        return False
    STATE["running"] = True

    def work():
        try:
            generate(ids, n)
        except Exception:
            pass
    threading.Thread(target=work, daemon=True).start()
    return True


def to_webp(src: Path) -> tuple[bytes, int]:
    """Centre-crop to 16:9, resize to 1280x720, WebP at the highest quality that fits MAX_BYTES."""
    im = Image.open(src).convert("RGB")
    w, h = im.size
    target = OUT_W / OUT_H
    if w / h > target:
        nw = int(h * target)
        im = im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    else:
        nh = int(w / target)
        im = im.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
    im = im.resize((OUT_W, OUT_H), Image.LANCZOS)
    for q in (82, 76, 70, 64, 58, 52):
        buf = io.BytesIO()
        im.save(buf, "WEBP", quality=q, method=6)
        if buf.tell() <= MAX_BYTES:
            return buf.getvalue(), q
    return buf.getvalue(), q


def select(skill_id: str, file: str, reviewer: str = "") -> dict:
    """Ship one candidate as the skill's cover and record where it came from."""
    if skill_id not in skill_ids():
        raise ValueError(f"未知技能: {skill_id}")
    with _lock:
        c = candidates()
        rec = next((r for r in c["skills"].get(skill_id, []) if r["file"] == Path(file).name), None)
        if rec is None:
            raise ValueError(f"候选 {file} 不存在")
        src = CAND_DIR / skill_id / rec["file"]
        if not src.exists():
            raise ValueError(f"候选文件缺失: {rec['file']}")
        data, q = to_webp(src)
        COVERS_DIR.mkdir(parents=True, exist_ok=True)
        dst = COVERS_DIR / f"{skill_id}.webp"
        dst.write_bytes(data)
        with Image.open(src) as im:
            orig = list(im.size)
        m = manifest()
        entry = {"skill_id": skill_id, "file": dst.name, "prompt": rec["prompt"], "negative_prompt": NEGATIVE,
                 "model": rec.get("model"), "task_id": rec.get("task_id", ""), "mock": bool(rec.get("mock")),
                 "source_size": orig, "size": [OUT_W, OUT_H], "bytes": len(data), "webp_quality": q,
                 "sha256": hashlib.sha256(data).hexdigest(), "generated_at": rec.get("ts"),
                 "text_check": rec.get("text_check"), "candidate": rec["file"],
                 "selected_by": (reviewer or "").strip() or "reviewer", "selected_at": time.time()}
        m.setdefault("covers", {})[skill_id] = entry
        _write(MANIFEST, m)
        for r in c["skills"][skill_id]:
            r["selected"] = r["file"] == rec["file"]
        _write(CAND_FILE, c)
        return entry


def status() -> dict:
    c, m = candidates(), manifest().get("covers", {})
    names = {s["id"]: s["name"] for s in SKILLS}
    return {"spent_cny": c.get("spent_cny", 0.0), "job": dict(STATE),
            "skills": [{"id": sid, "name": names[sid], "cover": cover_url(sid), "selected": m.get(sid),
                        "candidates": [{**r, "url": f"/covers/candidates/{sid}/{r['file']}"} for r in c["skills"].get(sid, [])]}
                       for sid in skill_ids()]}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m app.tools.covers")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("skills", nargs="*")
    g.add_argument("--n", type=int, default=3)
    g.add_argument("--budget", type=float, default=None)
    sub.add_parser("list")
    sl = sub.add_parser("select")
    sl.add_argument("skill")
    sl.add_argument("file")
    sl.add_argument("--by", default="")
    a = ap.parse_args(argv)
    if a.cmd == "generate":
        print(json.dumps(generate(a.skills or None, a.n, a.budget), ensure_ascii=False, indent=1))
    elif a.cmd == "list":
        for sk in status()["skills"]:
            print(sk["id"], "cover:", "yes" if sk["cover"] else "no", "candidates:", len(sk["candidates"]))
    else:
        print(json.dumps(select(a.skill, a.file, a.by), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
