"""Spec v2 §7: a v1.1 database is upgraded in place; its records stay."""
import sqlite3

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from backend import migrate
from backend.core.db import Base
from backend.models import AccessLog, Annotation, Requirement


def v1_database(path):
    """The v1.1 shape: no access_logs table, requirements born "confirmed"."""
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    Base.metadata.create_all(engine, tables=[t for t in Base.metadata.sorted_tables if t.name != AccessLog.__tablename__])
    with Session(engine) as s:
        s.add(Requirement(id="req_old", text="old requirement", status="confirmed", provenance={"seed": 1}))
        s.add(Requirement(id="req_new", text="confirmed under v2", status="confirmed", provenance={"confirmed_at": 1.0}))
        s.commit()
    return engine


def upgrade(engine):
    if migrate.is_v1(engine):
        migrate.backup(engine)
    Base.metadata.create_all(engine)
    return migrate.upgrade(engine)


def status(engine, rid):
    with engine.connect() as c:
        return c.execute(text("SELECT status FROM requirements WHERE id = :i"), {"i": rid}).scalar()


def test_a_v1_database_is_upgraded_once_and_backed_up(tmp_path):
    db = tmp_path / "ldps.db"
    engine = v1_database(db)
    assert migrate.is_v1(engine)

    assert upgrade(engine)["requirements_published"] == 1
    assert status(engine, "req_old") == "published"
    assert status(engine, "req_new") == "confirmed"          # confirmed by a person under v2: still waiting to be published
    assert not migrate.is_v1(engine)
    assert upgrade(engine)["requirements_published"] == 0    # running it again changes nothing

    old = sqlite3.connect(str(db) + ".pre-v2.bak")
    try:
        assert old.execute("SELECT status FROM requirements WHERE id='req_old'").fetchone()[0] == "confirmed"
    finally:
        old.close()


def test_judge_versions_fit_the_column():
    from backend.evaluation import judges
    limit = Annotation.__table__.c.judge_version.type.length
    for mode in ("mock", "real"):
        assert len(judges.judge_version(mode, use_vlm_on_mock=True)) <= limit == migrate.WIDTH
