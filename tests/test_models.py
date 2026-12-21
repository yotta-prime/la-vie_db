import json
import sqlite3
from pathlib import Path

import pytest

from app.db import Database
from app.defaults import DEFAULT_SETTINGS, seed_settings
from app.migrations import LATEST
from app.models import LogEntry, Setting, YogaPose

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def db(tmp_path):
    d = Database(f"sqlite:///{tmp_path / 'test.db'}")
    d.create_all()
    yield d
    d.engine.dispose()


def test_seed_settings_is_idempotent(db):
    seed_settings(db)
    with db.session() as s:
        s.get(Setting, "quiet_hours").value = {"start": "22:00", "end": "07:00"}
    seed_settings(db)
    with db.session() as s:
        assert s.query(Setting).count() == len(DEFAULT_SETTINGS)
        assert s.get(Setting, "quiet_hours").value["start"] == "22:00"


def test_fresh_db_is_stamped_latest(db):
    (version,) = sqlite3.connect(db.engine.url.database).execute("SELECT version FROM schema_version").fetchone()
    assert version == LATEST == 6


def test_migrates_v0_database(tmp_path):
    """From the very first schema: v6 removes routines and /log entries (one with no prompt)."""
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript((FIXTURES / "schema_v0.sql").read_text())
    con.execute("INSERT INTO routine (id, name, duration_min, active) VALUES (1, 'Morning mobility', 10, 1)")
    con.execute(
        "INSERT INTO log_entry (id, created_at, area, routine_id, outcome, duration_min) "
        "VALUES (7, '2026-10-05 05:45:00', 'movement', 1, 'done', 10)"
    )
    con.commit()
    con.close()

    d = Database(f"sqlite:///{path}")
    d.create_all()
    with d.session() as s:
        assert s.get(LogEntry, 7) is None
    d.engine.dispose()
    assert "routine" not in {r[0] for r in sqlite3.connect(path).execute("SELECT name FROM sqlite_master")}

    assert (tmp_path / f"old.db.pre-v{LATEST}.bak").exists()
    (version,) = sqlite3.connect(path).execute("SELECT version FROM schema_version").fetchone()
    assert version == LATEST

    # Running again is a no-op.
    d = Database(f"sqlite:///{path}")
    d.create_all()
    d.engine.dispose()


def test_v6_keeps_movement_prompts_and_answers_only(tmp_path):
    path = tmp_path / "v5.db"
    con = sqlite3.connect(path)
    con.executescript((FIXTURES / "schema_v5.sql").read_text())
    con.executescript("""
        INSERT INTO schema_version VALUES (5);
        INSERT INTO routine (id, name, active, position) VALUES (1, 'My stretch', 1, 0);
        INSERT INTO routine (id, name, active, position, series, source_key) VALUES (2, 'Lesson 1', 1, 0, 'Fat-Burning', 'dom-1');
        INSERT INTO routine_step (id, routine_id, position, text) VALUES (1, 1, 0, 'Reach up'), (2, 2, 0, 'Squat');
        INSERT INTO learning_path (id, name, category, sequential, active) VALUES (1, 'Cloud', 'professional', 1, 1);
        INSERT INTO course (id, path_id, position, name, category, kind, active) VALUES (1, 1, 0, 'Net', 'professional', 'steps', 1);
        INSERT INTO hobby (id, name, active) VALUES (1, 'Sailing', 1);
        INSERT INTO micro_move (id, text, active) VALUES (1, 'Shoulder rolls', 1);
        INSERT INTO prompt (id, area, kind, scheduled_for, status, payload) VALUES
          (1, 'movement', 'routine', '2026-11-01 06:30:00', 'answered', '{"slot": "morning"}'),
          (2, 'movement', 'micro_move', '2026-11-01 10:00:00', 'sent', NULL),
          (3, 'focus', 'intention', '2026-11-01 08:00:00', 'answered', NULL),
          (4, 'learning', 'learning', '2026-11-01 18:00:00', 'sent', NULL);
        INSERT INTO log_entry (id, created_at, area, prompt_id, routine_id, outcome, rating, course_id) VALUES
          (1, '2026-11-01 06:40:00', 'movement', 1, 2, 'done', NULL, NULL),
          (2, '2026-11-01 07:00:00', 'movement', NULL, 1, 'done', NULL, NULL),
          (3, '2026-11-01 08:05:00', 'focus', 3, NULL, NULL, 4, NULL),
          (4, '2026-11-01 18:30:00', 'learning', 4, NULL, 'done', NULL, 1);
        INSERT INTO pause (id, area, until, created_at) VALUES (1, 'hobby', NULL, '2026-11-01 00:00:00'),
          (2, NULL, NULL, '2026-11-01 00:00:00');
        INSERT INTO movement_plan (id, day, slot) VALUES (1, '2026-11-01', 'morning');
    """)
    con.execute("INSERT INTO setting VALUES ('movement_slots', ?)", (json.dumps({
        "morning": {"time": "07:30", "source": "own"}, "evening": {"time": "18:00", "source": "rotation"},
        "night": {"time": "20:30", "source": "series:Fat-Burning"}}),))
    for key in ("prompt_times", "work_days", "learning_ratio", "weekly_summary", "quiet_hours"):
        con.execute("INSERT INTO setting VALUES (?, ?)", (key, json.dumps({"start": "21:00", "end": "06:00"})))
    con.commit()
    con.close()

    d = Database(f"sqlite:///{path}")
    d.create_all()
    d.engine.dispose()
    assert (tmp_path / "v5.db.pre-v6.bak").exists()

    con = sqlite3.connect(path)
    q = lambda sql: con.execute(sql).fetchall()  # noqa: E731
    tables = {r[0] for r in q("SELECT name FROM sqlite_master WHERE type='table'")}
    assert not tables & {"course", "course_step", "flashcard", "learning_path", "hobby", "hobby_project",
                         "schedule_rule", "micro_move", "routine", "routine_step"}
    assert "yoga_pose" in tables
    assert q("SELECT id FROM prompt") == [(1,)]
    assert q("SELECT id, outcome FROM log_entry ORDER BY id") == [(1, "done")]  # /log entry 2 gone too
    cols = {r[1] for r in q("PRAGMA table_info(log_entry)")}
    assert not cols & {"course_id", "course_step_id", "hobby_id", "hobby_project_id", "rating", "routine_id"}
    assert q("SELECT id, area FROM pause") == [(2, None)]
    assert q("SELECT count(*) FROM movement_plan") == [(1,)]
    settings = dict(q("SELECT key, value FROM setting"))
    assert set(settings) == {"movement_slots", "quiet_hours"}
    assert json.loads(settings["movement_slots"]) == {
        "morning": {"time": "07:30"}, "evening": {"time": "18:00"}, "night": {"time": "20:30"}}
    assert q("SELECT name FROM sqlite_master WHERE name='ix_log_entry_created_at'")
    con.close()

    with Database(f"sqlite:///{path}").session() as s:
        s.add(YogaPose(source_key="x", number=1, name="Mountain", position=0))
