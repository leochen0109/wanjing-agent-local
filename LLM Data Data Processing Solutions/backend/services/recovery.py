"""After a restart nothing is running any more: close what the database still shows as open (spec v2 U7)."""
from __future__ import annotations

import os
import time
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..adapters import wanjing
from ..models import BenchmarkRun, Execution, PipelineRun
from . import benchmark

MESSAGE = "the server was restarted while this was running"


_locks: list = []          # kept open for the life of the process


def claim_data_dir(path: Path) -> bool:
    """True if this process is the only server on this data directory. uvicorn runs start-up code before it
    binds the port, so without this a second start would "recover" (and cancel) the first one's live runs."""
    f = open(path, "a+")
    try:
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return False
    _locks.append(f)
    return True


def recover(s: Session) -> dict:
    """Call once at server start, before anything new is started."""
    n = {"executions": 0, "benchmarks": 0, "playground": 0}
    for e in s.scalars(select(Execution).where(Execution.status.in_(["pending", "running"]))):
        project = (e.config or {}).get("project_id")
        if e.mode == "real" and project:
            wanjing.cancel_project(project)          # best effort: it may still be spending money
        e.status, e.error, e.ended_at = "failed", {"type": "interrupted", "message": MESSAGE}, time.time()
        n["executions"] += 1
    for r in s.scalars(select(BenchmarkRun).where(BenchmarkRun.status.in_(["pending", "running"]))):
        r.metrics, r.status, r.ended_at = {**benchmark.metrics(s, r.id), "error": MESSAGE}, "failed", time.time()
        n["benchmarks"] += 1
    for p in s.scalars(select(PipelineRun).where(PipelineRun.status == "running")):
        p.status, p.error = "failed", MESSAGE
        p.stages = [{**x, "status": "failed"} if x.get("status") == "running" else x for x in p.stages]
        n["playground"] += 1
    s.flush()
    return n
