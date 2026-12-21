"""Schema migrations for an existing SQLite database.

A fresh database is created straight from the models and stamped with the latest version.
An existing one gets each pending migration in order, inside one transaction, after a
copy of the file is saved next to it (`<db>.pre-v<N>.bak`).
"""

import json
import logging
import sqlite3
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import inspect
from sqlalchemy.engine import Engine
from sqlalchemy.schema import CreateIndex, CreateTable

from app.db import Base

log = logging.getLogger(__name__)


def _create_table_sql(engine: Engine, name: str) -> list[str]:
    table = Base.metadata.tables[name]
    stmts = [str(CreateTable(table).compile(engine))]
    stmts += [str(CreateIndex(ix).compile(engine)) for ix in table.indexes]
    return stmts


def _tables(cur: sqlite3.Cursor) -> set[str]:
    return {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _columns(cur: sqlite3.Cursor, table: str) -> list[str]:
    return [row[1] for row in cur.execute(f"PRAGMA table_info({table})")]


def _rebuild(cur: sqlite3.Cursor, engine: Engine, table: str) -> None:
    """Recreate a table from the current model, keeping the rows and the columns both share."""
    keep = [c for c in _columns(cur, table) if c in Base.metadata.tables[table].columns]
    for (ix,) in cur.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL",
                             (table,)).fetchall():
        cur.execute(f"DROP INDEX {ix}")
    cur.execute(f"ALTER TABLE {table} RENAME TO {table}_old")
    for sql in _create_table_sql(engine, table):
        cur.execute(sql)
    cols = ", ".join(keep)
    cur.execute(f"INSERT INTO {table} ({cols}) SELECT {cols} FROM {table}_old")
    cur.execute(f"DROP TABLE {table}_old")


def _m001_courses(cur: sqlite3.Cursor, engine: Engine) -> None:
    """Paths contain courses; hobby elements become projects; links on routines."""
    for table in ("learning_path", "path_step", "flashcard", "hobby_element", "schedule_rule"):
        (n,) = cur.execute(f"SELECT count(*) FROM {table}").fetchone()
        if n:
            raise RuntimeError(f"migration 1 expects {table} to be empty (found {n} rows)")
    for table in ("flashcard", "path_step", "hobby_element", "schedule_rule", "learning_path"):
        cur.execute(f"DROP TABLE {table}")

    cur.execute("ALTER TABLE routine ADD COLUMN url VARCHAR(500)")
    cur.execute("ALTER TABLE routine ADD COLUMN notes TEXT")
    cur.execute("ALTER TABLE routine_step ADD COLUMN url VARCHAR(500)")

    # log_entry drops its path/element columns: rebuild, keeping rows. (It's rebuilt from the
    # current model, which since v6 has no course or hobby columns either.)
    _rebuild(cur, engine, "log_entry")


def _m002_source_keys(cur: sqlite3.Cursor, engine: Engine) -> None:
    """Stable keys for paths, courses and lessons loaded from content/*.yaml."""
    for table in ("learning_path", "course", "course_step"):
        exists = cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        if not exists:  # coming from v0: migration 1 left it for create_all, which adds the column
            continue
        cur.execute(f"ALTER TABLE {table} ADD COLUMN source_key VARCHAR(100)")
        cur.execute(f"CREATE UNIQUE INDEX ix_{table}_source_key ON {table} (source_key)")


def _m003_events(cur: sqlite3.Cursor, engine: Engine) -> None:
    """Live-event fields on lessons: date, presenters, attendance, confirmation timestamps."""
    if not cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='course_step'").fetchone():
        return  # coming from v0: create_all builds course_step with these columns
    for col, typ in [
        ("event_date", "DATE"),
        ("presenters", "TEXT"),
        ("attendance", "VARCHAR(32)"),
        ("attendance_asked_at", "DATETIME"),
        ("recording_notified_at", "DATETIME"),
    ]:
        cur.execute(f"ALTER TABLE course_step ADD COLUMN {col} {typ}")
    # Links already present are known; only links added from now on announce a recording.
    cur.execute("UPDATE course_step SET recording_notified_at = CURRENT_TIMESTAMP WHERE url IS NOT NULL")


def _m004_event_time(cur: sqlite3.Cursor, engine: Engine) -> None:
    """Start time for live events ("HH:MM", UK local)."""
    if not cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='course_step'").fetchone():
        return
    cols = {row[1] for row in cur.execute("PRAGMA table_info(course_step)")}
    if "event_time" not in cols:  # absent when coming from v3; create_all adds it from v0
        cur.execute("ALTER TABLE course_step ADD COLUMN event_time VARCHAR(5)")


def _m005_routine_series(cur: sqlite3.Cursor, engine: Engine) -> None:
    """Routines from outside courses: course/section names and links, text around the video."""
    cols = {row[1] for row in cur.execute("PRAGMA table_info(routine)")}
    for col, typ in [
        ("series", "VARCHAR(160)"),
        ("series_url", "VARCHAR(500)"),
        ("section", "VARCHAR(200)"),
        ("section_url", "VARCHAR(500)"),
        ("position", "INTEGER NOT NULL DEFAULT 0"),
        ("intro", "TEXT"),
        ("outro", "TEXT"),
        ("source_key", "VARCHAR(100)"),
    ]:
        if col not in cols:
            cur.execute(f"ALTER TABLE routine ADD COLUMN {col} {typ}")
    cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_routine_source_key ON routine (source_key)")


REMOVED_TABLES = ("schedule_rule", "flashcard", "hobby_project", "hobby", "course_step", "course",
                  "learning_path", "micro_move", "routine_step", "routine")
REMOVED_SETTINGS = ("work_days", "work_hours", "prompt_times", "micro_move_interval_min",
                    "distraction_checks_per_day", "learning_ratio", "focus_block_default_min", "weekly_summary")


def _m006_yoga_only(cur: sqlite3.Cursor, engine: Engine) -> None:
    """la-vie becomes a yoga service: learning paths, courses, O'Reilly events, hobbies, focus
    prompts, desk breaks, movement routines and course lessons (DailyOM) and the weekly summary
    go, with their prompts and answers. Movement prompts and their answers (the Movement plan's
    history) stay. The yoga_pose table is created by create_all afterwards."""
    tables = _tables(cur)
    if {"prompt", "log_entry"} <= tables:
        gone = "SELECT id FROM prompt WHERE area != 'movement' OR kind = 'micro_move'"
        cur.execute(f"DELETE FROM log_entry WHERE area != 'movement' OR prompt_id IN ({gone})")
        cur.execute(f"DELETE FROM prompt WHERE id IN ({gone})")
        # /log entries: no longer shown or made anywhere.
        cur.execute("DELETE FROM log_entry WHERE prompt_id IS NULL")
    if "pause" in tables:
        cur.execute("DELETE FROM pause WHERE area IS NOT NULL AND area != 'movement'")
        cur.execute("UPDATE pause SET area = NULL")
    for table in REMOVED_TABLES:
        cur.execute(f"DROP TABLE IF EXISTS {table}")
    if "log_entry" in tables and set(_columns(cur, "log_entry")) - set(Base.metadata.tables["log_entry"].columns.keys()):
        _rebuild(cur, engine, "log_entry")
    if "setting" in tables:
        cur.execute(f"DELETE FROM setting WHERE key IN ({', '.join('?' * len(REMOVED_SETTINGS))})", REMOVED_SETTINGS)
        row = cur.execute("SELECT value FROM setting WHERE key = 'movement_slots'").fetchone()
        if row:
            # Every slot now offers yoga: keep only the times.
            slots = {name: {"time": slot["time"]} for name, slot in json.loads(row[0]).items()}
            cur.execute("UPDATE setting SET value = ? WHERE key = 'movement_slots'", (json.dumps(slots),))


MIGRATIONS: list[tuple[int, Callable[[sqlite3.Cursor, Engine], None]]] = [
    (1, _m001_courses),
    (2, _m002_source_keys),
    (3, _m003_events),
    (4, _m004_event_time),
    (5, _m005_routine_series),
    (6, _m006_yoga_only),
]
LATEST = MIGRATIONS[-1][0]


def _version(cur: sqlite3.Cursor) -> int:
    cur.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
    row = cur.execute("SELECT version FROM schema_version").fetchone()
    return row[0] if row else 0


def _stamp(cur: sqlite3.Cursor, version: int) -> None:
    cur.execute("DELETE FROM schema_version")
    cur.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))


def migrate(engine: Engine) -> None:
    from app import models  # noqa: F401  (register tables)

    fresh = "prompt" not in inspect(engine).get_table_names()  # in every schema since v0
    db_file = Path(engine.url.database)

    raw = sqlite3.connect(db_file, isolation_level=None)
    try:
        cur = raw.cursor()
        current = LATEST if fresh else _version(cur)
        pending = [(v, fn) for v, fn in MIGRATIONS if v > current]
        if pending:
            backup = db_file.with_name(f"{db_file.name}.pre-v{pending[-1][0]}.bak")
            with sqlite3.connect(backup) as dst:
                raw.backup(dst)
            log.info("Migrating schema v%d -> v%d (backup: %s)", current, LATEST, backup.name)

            cur.execute("PRAGMA foreign_keys=OFF")
            cur.execute("BEGIN")
            try:
                for version, fn in pending:
                    fn(cur, engine)
                    _stamp(cur, version)
                cur.execute("COMMIT")
            except Exception:
                cur.execute("ROLLBACK")
                raise
            finally:
                cur.execute("PRAGMA foreign_keys=ON")
    finally:
        raw.close()

    Base.metadata.create_all(engine)

    if fresh:
        raw = sqlite3.connect(db_file, isolation_level=None)
        try:
            cur = raw.cursor()
            _version(cur)
            _stamp(cur, LATEST)
        finally:
            raw.close()
