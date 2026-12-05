"""Upgrade a database made by v1.1 to v2 in place. No record is deleted or rewritten except as listed here.

    python -m backend.migrate        # also runs by itself every time the app, or the seed script, starts

1. (SQLite) before the first change, the old file is copied to <name>.pre-v2.bak.
2. New table access_logs (created by SQLAlchemy).
3. (PostgreSQL) the judge_version columns are widened: v2 versions are longer than v1.1 allowed.
4. Requirements that v1.1 stored as "confirmed" were usable at once, which v2 calls "published".
Old annotations and benchmark runs keep their judge version ("judges-v1"); they are never re-labelled.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

WIDEN = (("annotations", "judge_version"), ("benchmark_runs", "judge_version"))
WIDTH = 200


def is_v1(engine: Engine) -> bool:
    tables = set(inspect(engine).get_table_names())
    return "requirements" in tables and "access_logs" not in tables


def backup(engine: Engine) -> Path | None:
    """A consistent copy of a SQLite database (WAL included), made once."""
    name = engine.url.database
    if engine.dialect.name != "sqlite" or not name or name == ":memory:":
        return None
    target = Path(name + ".pre-v2.bak")
    if target.exists():
        return target
    src, dst = sqlite3.connect(name), sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return target


def upgrade(engine: Engine) -> dict:
    """Idempotent; call after the tables exist."""
    done = {"widened": [], "requirements_published": 0}
    insp = inspect(engine)
    with engine.begin() as c:
        if engine.dialect.name == "postgresql":
            for table, column in WIDEN:
                length = next((col["type"].length for col in insp.get_columns(table) if col["name"] == column), None)
                if length and length < WIDTH:
                    c.execute(text(f"ALTER TABLE {table} ALTER COLUMN {column} TYPE VARCHAR({WIDTH})"))
                    done["widened"].append(f"{table}.{column}")
        # v2 records when a person confirms; a "confirmed" row without that stamp is a v1.1 row
        rows = c.execute(text("SELECT id, provenance FROM requirements WHERE status = 'confirmed'")).fetchall()
        for rid, provenance in rows:
            if "confirmed_at" not in str(provenance or ""):
                c.execute(text("UPDATE requirements SET status = 'published' WHERE id = :id"), {"id": rid})
                done["requirements_published"] += 1
    return done


def main() -> int:
    from .core.db import engine, init_db
    was_v1 = is_v1(engine)
    init_db()
    print(f"[migrate] {'upgraded a v1.1 database' if was_v1 else 'nothing to upgrade'}: {engine.url.render_as_string(hide_password=True)}")
    if was_v1 and engine.dialect.name == "sqlite":
        print(f"[migrate] the old file was kept as {engine.url.database}.pre-v2.bak")
    return 0


if __name__ == "__main__":
    sys.exit(main())
