"""Project storage: one folder per project under data/projects/<id>/ with project.json
and all generated media. Everything is plain JSON so it is easy to inspect or edit."""
from __future__ import annotations

import json
import shutil
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .settings import PROJECTS_DIR, LIBRARY_DIR

_cache: dict[str, dict] = {}
_locks: dict[str, threading.RLock] = {}
_global = threading.Lock()
_runtime: dict[str, dict] = {}   # non-persisted flags: running, cancel


def _lock(pid: str) -> threading.RLock:
    with _global:
        if pid not in _locks:
            _locks[pid] = threading.RLock()
        return _locks[pid]


def project_dir(pid: str) -> Path:
    return PROJECTS_DIR / pid


def runtime(pid: str) -> dict:
    with _global:
        return _runtime.setdefault(pid, {"running": False, "cancel": False, "busy": 0})


def new_project(brief: str = "", skill: str = "", title: str = "") -> dict:
    pid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    d = project_dir(pid)
    for sub in ("anchors", "keyframes", "audio", "videos", "uploads", "render", "quick"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    p = {
        "id": pid,
        "title": title or (brief[:18] if brief else "未命名项目"),
        "created_at": time.time(),
        "updated_at": time.time(),
        "rev": 0,
        "brief": brief,
        "skill": skill,
        "settings": {
            "aspect": "16:9",
            "style_id": "",
            "style_name": "",
            "style_prompt": "",
            "negative_prompt": "",
            "target_duration": 60,
            "narrative_mode": "dialogue",   # dialogue | narration | first_person
            "language": "zh",
        },
        "script": None,
        "anchors": [],
        "shots": [],
        "uploads": [],
        "quick": [],
        "bgm": "",
        "output": {},
        "chat": [],            # display transcript
        "llm_messages": [],    # raw conversation for the orchestrator
    }
    _cache[pid] = p
    save(p)
    return p


def get(pid: str) -> dict:
    if pid in _cache:
        return _cache[pid]
    f = project_dir(pid) / "project.json"
    if not f.exists():
        raise KeyError(pid)
    p = json.loads(f.read_text(encoding="utf-8"))
    _cache[pid] = p
    return p


def snapshot(pid: str) -> dict:
    """Deep copy taken under the project lock (safe to serialise while workers write)."""
    import copy
    with _lock(pid):
        return copy.deepcopy(get(pid))


def save(p: dict) -> None:
    with _lock(p["id"]):
        p["updated_at"] = time.time()
        p["rev"] = p.get("rev", 0) + 1
        f = project_dir(p["id"]) / "project.json"
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(f)


@contextmanager
def edit(pid: str):
    """with store.edit(pid) as p: ...  -> saved on exit, thread-safe."""
    with _lock(pid):
        p = get(pid)
        yield p
        save(p)


def list_projects() -> list[dict]:
    out = []
    for f in sorted(PROJECTS_DIR.glob("*/project.json"), reverse=True):
        try:
            p = get(f.parent.name)
        except Exception:
            continue
        out.append({
            "id": p["id"], "title": p.get("title"), "updated_at": p.get("updated_at"),
            "cover": (p.get("output") or {}).get("cover") or next((s.get("keyframe") for s in p.get("shots", []) if s.get("keyframe")), "")
            or next((a.get("image") for a in p.get("anchors", []) if a.get("image")), ""),
            "shots": len(p.get("shots", [])), "has_video": bool((p.get("output") or {}).get("video")),
        })
    return out


def delete_project(pid: str) -> None:
    _cache.pop(pid, None)
    d = project_dir(pid)
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)


def rel(pid: str, path: Path | str) -> str:
    """Path relative to the project folder, with forward slashes (used in JSON + URLs)."""
    return Path(path).resolve().relative_to(project_dir(pid).resolve()).as_posix()


def abspath(pid: str, relpath: str) -> Path:
    if relpath.startswith("lib:"):
        return LIBRARY_DIR / relpath[4:]
    return project_dir(pid) / relpath


# ---------------- chat transcript helpers ----------------

def chat_add(pid: str, entry: dict) -> str:
    entry.setdefault("id", uuid.uuid4().hex[:8])
    entry.setdefault("ts", time.time())
    with edit(pid) as p:
        p["chat"].append(entry)
    return entry["id"]


def chat_update(pid: str, entry_id: str, **fields) -> None:
    with edit(pid) as p:
        for e in reversed(p["chat"]):
            if e.get("id") == entry_id:
                e.update(fields)
                break


# ---------------- global asset library (资产库) ----------------

LIB_FILE = LIBRARY_DIR / "library.json"


def library() -> list[dict]:
    if LIB_FILE.exists():
        try:
            return json.loads(LIB_FILE.read_text(encoding="utf-8"))
        except Exception:
            return []
    return []


def library_save(items: list[dict]) -> None:
    LIB_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
