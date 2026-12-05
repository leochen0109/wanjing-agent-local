"""Persistent runs and remote-task recovery (spec §10.1).

A run is one background job (production, QA, repair, re-score, agent turn). It is written to
data/projects/<pid>/runs/<run_id>.json as it goes, so a page refresh or a server restart does not
lose it. Items finished inside a run ("review:S03", "video:S05", ...) are recorded, so "continue"
only does what is left.

Remote tasks: as soon as DashScope returns a task_id the request is recorded in the project's
``pending_tasks``. If the server restarts before the result is downloaded, ``recover_tasks``
polls those task ids, downloads the results and files them under ``recovered_tasks`` keyed by the
request fingerprint; the next identical request (same model, prompt, inputs) reuses the file
instead of paying for it again.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from pathlib import Path

from . import store

ACTIVE, DONE, FAILED, CANCELLED, INTERRUPTED = "running", "done", "failed", "cancelled", "interrupted"
_lock = threading.RLock()


def _dir(pid: str) -> Path:
    d = store.project_dir(pid) / "runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _path(pid: str, run_id: str) -> Path:
    return _dir(pid) / f"{run_id}.json"


def _write(pid: str, run: dict) -> None:
    p = _path(pid, run["id"])
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(run, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    tmp.replace(p)


def get(pid: str, run_id: str) -> dict | None:
    p = _path(pid, run_id)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def start(pid: str, kind: str, label: str, params: dict | None = None, resume_of: str = "") -> dict:
    p = store.get(pid)
    run = {"id": time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4], "kind": kind, "label": label,
           "params": params or {}, "status": ACTIVE, "started": time.time(), "updated": time.time(), "ended": None,
           "progress": None, "done_items": [], "resume_of": resume_of,
           "cost_start": float((p.get("cost") or {}).get("spent_cny") or 0.0), "cost_used": 0.0,
           "result": None, "error": ""}
    if resume_of:
        prev = get(pid, resume_of)
        if prev:
            run["done_items"] = list(prev.get("done_items") or [])
    with _lock:
        _write(pid, run)
    store.runtime(pid)["run_id"] = run["id"]
    return run


def _update(pid: str, run_id: str, **fields) -> dict | None:
    with _lock:
        run = get(pid, run_id)
        if not run:
            return None
        run.update(fields)
        run["updated"] = time.time()
        try:
            spent = float((store.get(pid).get("cost") or {}).get("spent_cny") or 0.0)
            run["cost_used"] = round(spent - float(run.get("cost_start") or 0.0), 4)
        except Exception:
            pass
        _write(pid, run)
        return run


_last_progress: dict = {}


def progress(pid: str, done: int, total: int, label: str) -> None:
    rid = store.runtime(pid).get("run_id")
    if not rid:
        return
    now = time.time()
    if now - _last_progress.get(rid, 0) < 1.0 and done < total:      # throttle file writes
        return
    _last_progress[rid] = now
    _update(pid, rid, progress={"done": done, "total": total, "label": label})


def mark_done(pid: str, item: str) -> None:
    """Record that one item of the current run finished (used to resume only what is left)."""
    rid = store.runtime(pid).get("run_id")
    if not rid:
        return
    with _lock:
        run = get(pid, rid)
        if run and item not in run["done_items"]:
            run["done_items"].append(item)
            run["updated"] = time.time()
            _write(pid, run)


def done_items(pid: str, run_id: str | None = None) -> set[str]:
    rid = run_id or store.runtime(pid).get("run_id")
    run = get(pid, rid) if rid else None
    return set((run or {}).get("done_items") or [])


def finish(pid: str, run_id: str, status: str, result=None, error: str = "") -> None:
    _update(pid, run_id, status=status, ended=time.time(), result=result, error=error[:500])
    if store.runtime(pid).get("run_id") == run_id:
        store.runtime(pid)["run_id"] = None


def list_runs(pid: str, limit: int = 20) -> list[dict]:
    out = []
    for f in _dir(pid).glob("*.json"):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            continue
    out.sort(key=lambda r: r.get("started") or 0, reverse=True)
    return out[:limit]


def mark_interrupted_all() -> list[tuple[str, str]]:
    """At start-up: runs still marked running belonged to a process that is gone.
    Also clear any anchor/shot statuses left stuck in 'running'/'Generating'/'Checking'."""
    from . import qa
    hit = []
    for pdir in store.PROJECTS_DIR.glob("*"):
        rd = pdir / "runs"
        if rd.is_dir():
            for f in rd.glob("*.json"):
                try:
                    run = json.loads(f.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if run.get("status") == ACTIVE:
                    run.update(status=INTERRUPTED, ended=time.time(), error="服务重启时该运行仍在进行，已中断，可继续")
                    f.write_text(json.dumps(run, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
                    hit.append((pdir.name, run["id"]))
        if (pdir / "project.json").exists():
            try:
                reset_stuck_items(pdir.name, qa)
            except Exception:
                continue
    return hit


def reset_stuck_items(pid: str, qa_mod=None) -> int:
    """Clear anchor/shot statuses left in-flight when a previous process died, so resume picks them up."""
    if qa_mod is None:
        from . import qa as qa_mod
    changed = 0
    with store.edit(pid) as px:
        for msg in px.get("chat") or []:
            if msg.get("role") == "tool" and msg.get("status") == "running":
                msg["status"] = "failed"
                msg["result"] = {"error": "服务重启时中断"}
                changed += 1
        for a in px.get("anchors") or []:
            if (a.get("status") or {}).get("image") == "running":
                a["status"]["image"] = "stale" if a.get("image") else "pending"
                changed += 1
        for s in px.get("shots") or []:
            st = s.get("status") or {}
            for k, asset in (("keyframe", "keyframe"), ("video", "video")):
                if st.get(k) == "running":
                    st[k] = "stale" if s.get(asset) else "pending"
                    changed += 1
            if s.get("v2_status") in (qa_mod.GENERATING, qa_mod.CHECKING):
                s["v2_status"] = qa_mod.v2_status_for(s.get("qa_video")) if s.get("qa_video") else qa_mod.PENDING
                changed += 1
    return changed


# ---------------------------------------------------------------- remote tasks
def request_key(**parts) -> str:
    """Fingerprint of a generation request: same key = same request (files hashed by name and size)."""
    norm = {}
    for k, v in sorted(parts.items()):
        if isinstance(v, (list, tuple)):
            v = [_file_sig(x) for x in v]
        elif isinstance(v, Path) or (isinstance(v, str) and k in ("image", "last_image", "audio")):
            v = _file_sig(v)
        norm[k] = v
    return hashlib.sha1(json.dumps(norm, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:20]


def _file_sig(p) -> str:
    try:
        pp = Path(p)
        return f"{pp.name}:{pp.stat().st_size}" if pp.exists() else str(p)
    except Exception:
        return str(p)


def task_submitted(pid: str, *, task_id: str, kind: str, model: str, out: Path, key: str, est_cost: float) -> None:
    with store.edit(pid) as p:
        p.setdefault("pending_tasks", {})[task_id] = {
            "kind": kind, "model": model, "out": store.rel(pid, out) if _inside(pid, out) else str(out),
            "key": key, "submitted": time.time(), "est_cost": est_cost}


def task_finished(pid: str, task_id: str) -> None:
    with store.edit(pid) as p:
        (p.get("pending_tasks") or {}).pop(task_id, None)


def _inside(pid: str, path: Path) -> bool:
    try:
        Path(path).resolve().relative_to(store.project_dir(pid).resolve())
        return True
    except Exception:
        return False


def take_recovered(pid: str, key: str) -> Path | None:
    """Reuse a result recovered after a restart for an identical request."""
    with store.edit(pid) as p:
        rec = (p.get("recovered_tasks") or {}).get(key)
        if not rec:
            return None
        f = store.project_dir(pid) / rec["out"]
        if not f.exists():
            p["recovered_tasks"].pop(key, None)
            return None
        rec["reused"] = time.time()
        p["recovered_tasks"].pop(key, None)
        p.setdefault("reused_tasks", []).append({**rec, "key": key})
        return f


def recover_tasks(pid: str, ds_factory=None) -> list[dict]:
    """Poll tasks submitted before a restart, download what finished, file it for reuse."""
    from . import qa
    p = store.get(pid)
    pend = dict(p.get("pending_tasks") or {})
    if not pend:
        return []
    if ds_factory is None:
        from .providers.dashscope import DashScope
        from . import settings
        ds_factory = lambda: DashScope(settings.load())  # noqa: E731
    ds = ds_factory()
    out = []
    for tid, t in pend.items():
        res = {"task_id": tid, **t}
        try:
            path = store.project_dir(pid) / t["out"]
            ds.fetch_result(tid, t["kind"], path, model=t.get("model", ""))
            qa.record_cost_and_call(pid, float(t.get("est_cost") or 0.0), {
                "ts": round(time.time(), 3), "request_type": f"{t['kind']}_recovered", "model": t.get("model", ""),
                "task_id": tid, "final_status": "succeeded"})
            with store.edit(pid) as px:
                px.setdefault("recovered_tasks", {})[t["key"]] = {"out": t["out"], "task_id": tid, "kind": t["kind"],
                                                                 "recovered": time.time()}
                (px.get("pending_tasks") or {}).pop(tid, None)
            res["status"] = "recovered"
        except Exception as e:  # noqa: BLE001
            with store.edit(pid) as px:
                (px.get("pending_tasks") or {}).pop(tid, None)
                px.setdefault("lost_tasks", []).append({**t, "task_id": tid, "error": str(e)[:200], "ts": time.time()})
            res.update(status="lost", error=str(e)[:200])
        out.append(res)
    return out


def recover_all_async() -> None:
    def work():
        for pdir in store.PROJECTS_DIR.glob("*"):
            pf = pdir / "project.json"
            if not pf.exists():
                continue
            try:
                if json.loads(pf.read_text(encoding="utf-8")).get("pending_tasks"):
                    recover_tasks(pdir.name)
            except Exception:
                continue
    threading.Thread(target=work, daemon=True).start()
