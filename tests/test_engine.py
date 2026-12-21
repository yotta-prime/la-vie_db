import random
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app import selection as sel
from app.db import Database
from app.defaults import seed_settings
from app.engine import CARD_MAX, Engine, visible_len
from app.models import LogEntry, Outcome, Prompt, PromptStatus, Setting, YogaPose
from app.timeutil import in_window, parse_duration
from tests.conftest import load_yoga, tick_mornings

TZ = ZoneInfo("Europe/London")
MONDAY = date(2026, 10, 5)


def at(day: date, hhmm: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime.combine(day, time(h, m), tzinfo=TZ).astimezone(timezone.utc)


@pytest.fixture
def db(tmp_path):
    d = Database(f"sqlite:///{tmp_path / 'test.db'}")
    d.create_all()
    seed_settings(d)
    tick_mornings(d)
    yield d
    d.engine.dispose()


@pytest.fixture
def engine(db):
    return Engine(db, TZ, random.Random(1))


def set_yoga(db, **kw):
    with db.session() as s:
        row = s.get(Setting, "yoga")
        row.value = {**row.value, **kw}


@pytest.fixture
def yoga(db, tmp_path):
    """The three test poses, all in one session."""
    load_yoga(db, tmp_path / "content")
    set_yoga(db, poses_per_session=0)
    return db


def prompts(db):
    with db.session() as s:
        return s.scalars(select(Prompt).order_by(Prompt.scheduled_for)).all()


def logs(db):
    with db.session() as s:
        return s.scalars(select(LogEntry).order_by(LogEntry.id)).all()


def start(engine, day=MONDAY):
    engine.plan_day(day)
    (pid, msg), = engine.due(at(day, "06:30"))
    engine.mark_sent(pid, 1000 + pid, at(day, "06:30"))
    return pid, msg


def data(msg):
    return [[b.data for b in row] for row in msg.buttons]


def labels(msg):
    return [[b.label for b in row] for row in msg.buttons]


# --- helpers ------------------------------------------------------------------


def test_time_helpers():
    assert parse_duration("1h30m") == timedelta(hours=1, minutes=30)
    assert parse_duration("2d") == timedelta(days=2)
    assert parse_duration("guitar") is None
    assert in_window(time(23), time(21), time(6))
    assert not in_window(time(6), time(21), time(6))


# --- planning -----------------------------------------------------------------


def test_plan_has_only_ticked_slots(engine, db):
    assert engine.plan_day(MONDAY) == 1
    assert engine.plan_day(MONDAY) == 0  # idempotent
    (p,) = prompts(db)
    assert (p.payload, p.scheduled_for) == ({"slot": "morning"}, at(MONDAY, "06:30"))


def test_plan_skips_quiet_hours(engine, db):
    with db.session() as s:
        s.get(Setting, "quiet_hours").value = {"start": "21:00", "end": "07:00"}
    assert engine.plan_day(MONDAY) == 0


def test_plan_across_dst_change(engine, db):
    engine.plan_day(date(2026, 10, 26))  # clocks went back on 25 Oct
    assert prompts(db)[0].scheduled_for == datetime(2026, 10, 26, 6, 30, tzinfo=timezone.utc)


def test_missed_sessions_expire_and_pauses_skip(engine, yoga):
    engine.plan_day(MONDAY)
    assert engine.due(at(MONDAY, "07:10")) == []
    assert prompts(yoga)[0].status == PromptStatus.EXPIRED
    engine.plan_day(MONDAY + timedelta(1))
    assert engine.pause(["2d"], at(MONDAY, "08:00")) == "Paused until Wed 08:00."
    assert engine.due(at(MONDAY + timedelta(1), "06:31")) == []
    assert prompts(yoga)[1].status == PromptStatus.SKIPPED
    assert engine.resume([], at(MONDAY, "09:00")) == "Resumed."
    assert engine.pause(["hobby"], at(MONDAY, "09:01")).startswith("Usage")


def test_no_poses_loaded_sends_nothing(engine, db):
    engine.plan_day(MONDAY)
    assert engine.due(at(MONDAY, "06:30")) == []
    assert prompts(db)[0].status == PromptStatus.SKIPPED


# --- the live card ------------------------------------------------------------


def test_intro_card_with_the_first_picture(engine, yoga):
    pid, msg = start(engine)
    assert msg.text.startswith("<b>Yoga (morning)</b>\n3 poses, each after a short warm-up · about 9 min")
    assert "1. Easy Seated Pose\n2. Mountain Pose\n3. Corpse Pose" in msg.text
    assert "Instructions: Beginner" in msg.text
    assert msg.photo.endswith("01.png")
    assert data(msg) == [[f"p:{pid}:y1", f"p:{pid}:skip"]]


def test_warmup_then_pose_on_the_same_card(engine, yoga):
    pid, _ = start(engine)
    warm = engine.handle_action(pid, "y1", at(MONDAY, "06:31")).edit
    assert warm.text.startswith("<i>Step 1 of 6</i>\n<b>Warm-up 1/3</b> · before Easy Seated Pose")
    assert "• Warm-up A for Easy Seated Pose\n• Warm-up B for Easy Seated Pose" in warm.text
    assert warm.photo is None  # the intro already shows pose 1's picture
    assert data(warm) == [[f"p:{pid}:y2"], [f"p:{pid}:stop"]]  # no Back on the first step

    pose = engine.handle_action(pid, "y2", at(MONDAY, "06:32")).edit
    assert pose.photo is None
    assert "<b>1/3 · Easy Seated Pose</b> <i>(Easy Seated Pose (Sanskrit))</i>\nHold: 5 breaths" in pose.text
    assert "<b>Beginner</b>\nSit tall and breathe." in pose.text and "Lengthen more." not in pose.text
    assert "• Relax your jaw" in pose.text
    assert labels(pose) == [["✓ Beginner", "Intermediate", "Advanced"], ["◀ Back", "Next: warm-up ▶"], ["Stop here"]]

    warm2 = engine.handle_action(pid, "y3", at(MONDAY, "06:34")).edit
    assert warm2.photo.endswith("02.png")  # the next pose's picture comes with its warm-up
    assert labels(warm2)[0] == ["◀ Back", "Next: Mountain Pose ▶"]


def test_level_buttons_switch_and_are_remembered(engine, yoga):
    pid, _ = start(engine)
    engine.handle_action(pid, "y1", at(MONDAY, "06:31"))
    engine.handle_action(pid, "y2", at(MONDAY, "06:31"))
    card = engine.handle_action(pid, "L1", at(MONDAY, "06:32")).edit
    assert "<b>Intermediate</b>\nLengthen more." in card.text and card.photo is None
    assert labels(card)[0] == ["Beginner", "✓ Intermediate", "Advanced"]
    assert engine.handle_action(pid, "L1", at(MONDAY, "06:32")).toast == "Showing Intermediate."
    with yoga.session() as s:
        assert s.get(Setting, "yoga").value["level"] == "Intermediate"
    engine.handle_action(pid, "y3", at(MONDAY, "06:35"))
    nxt = engine.handle_action(pid, "y4", at(MONDAY, "06:35")).edit  # Mountain, same level
    assert "<b>Intermediate</b>" in nxt.text


def test_back_double_taps_and_finish(engine, yoga):
    pid, _ = start(engine)
    for step in (1, 2, 3, 4):
        engine.handle_action(pid, f"y{step}", at(MONDAY, "06:35"))
    assert engine.handle_action(pid, "y4", at(MONDAY, "06:36")).toast == "Already here."
    back = engine.handle_action(pid, "y3", at(MONDAY, "06:36")).edit
    assert "Warm-up 2/3" in back.text
    assert engine.handle_action(pid, "y9", at(MONDAY, "06:36")).toast == "Unknown step."
    for step in (4, 5):
        engine.handle_action(pid, f"y{step}", at(MONDAY, "06:40"))
    last = engine.handle_action(pid, "y6", at(MONDAY, "06:45")).edit
    assert labels(last)[-2] == ["◀ Back", "✓ Finished"]

    end = engine.handle_action(pid, "done", at(MONDAY, "06:50")).edit
    assert end.text == "<b>Yoga (morning)</b>\n✓ Done: all 3 poses. Logged." and end.buttons == []
    (entry,) = logs(yoga)
    assert (entry.outcome, entry.label, entry.prompt_id) == (Outcome.DONE, "Yoga: 3 of 3 poses", pid)
    assert engine.handle_action(pid, "y1", at(MONDAY, "06:51")).toast == "Already logged."


def test_stop_counts_poses_reached_even_after_going_back(engine, yoga):
    pid, _ = start(engine)
    for step in (1, 2, 3, 4, 3):
        engine.handle_action(pid, f"y{step}", at(MONDAY, "06:35"))
    end = engine.handle_action(pid, "stop", at(MONDAY, "06:40")).edit
    assert "Stopped after 2 of 3 poses" in end.text
    assert (logs(yoga)[0].outcome, logs(yoga)[0].label) == (Outcome.PARTIAL, "Yoga: 2 of 3 poses")


def test_stop_before_any_pose_and_not_today_are_skips(engine, yoga):
    pid, _ = start(engine)
    engine.handle_action(pid, "y1", at(MONDAY, "06:31"))
    assert "before the first pose" in engine.handle_action(pid, "stop", at(MONDAY, "06:32")).edit.text
    pid2, _ = start(engine, MONDAY + timedelta(1))
    assert "Not today" in engine.handle_action(pid2, "skip", at(MONDAY + timedelta(1), "06:31")).edit.text
    assert [e.outcome for e in logs(yoga)] == [Outcome.SKIP, Outcome.SKIP]


def test_card_without_private_file_is_text_only(engine, db, tmp_path):
    load_yoga(db, tmp_path / "public-only", private=False)
    set_yoga(db, poses_per_session=0)
    pid, msg = start(engine)
    assert msg.photo is None
    engine.handle_action(pid, "y1", at(MONDAY, "06:31"))
    card = engine.handle_action(pid, "y2", at(MONDAY, "06:32")).edit
    assert card.photo is None and "instructions aren't loaded" in card.text and "Hold: 5 breaths" in card.text
    assert labels(card)[0] == ["◀ Back", "Next: warm-up ▶"]  # no level buttons without levels


def test_long_instructions_fit_a_caption(engine, db, tmp_path):
    load_yoga(db, tmp_path / "long", level_text="word " * 600)
    set_yoga(db, poses_per_session=0)
    pid, _ = start(engine)
    engine.handle_action(pid, "y1", at(MONDAY, "06:31"))
    card = engine.handle_action(pid, "y2", at(MONDAY, "06:32")).edit
    assert visible_len(card.text) <= CARD_MAX and card.text.count("<b>") == card.text.count("</b>")


# --- sessions through the sequence --------------------------------------------


def test_sessions_carry_on_through_the_sequence(engine, db, tmp_path):
    load_yoga(db, tmp_path / "c")
    set_yoga(db, poses_per_session=2)
    names = lambda msg: [ln.split(". ", 1)[1] for ln in msg.text.split("\n") if re.match(r"\d+\. ", ln)]  # noqa: E731

    pid, msg = start(engine)
    assert names(msg) == ["Easy Seated Pose", "Mountain Pose"] and "part of the 3-pose sequence" in msg.text
    for step in (1, 2, 3):  # pose 1 done, then stop
        engine.handle_action(pid, f"y{step}", at(MONDAY, "06:35"))
    assert "Next session starts with Mountain Pose" in engine.handle_action(pid, "stop", at(MONDAY, "06:40")).edit.text

    day2 = MONDAY + timedelta(1)
    pid, msg = start(engine, day2)
    assert names(msg) == ["Mountain Pose", "Corpse Pose"]
    engine.handle_action(pid, "done", at(day2, "06:50"))
    assert "Next session starts with Easy Seated Pose" in engine.status(at(day2, "07:00"))

    pid, msg = start(engine, day2 + timedelta(1))  # wrapped round
    assert names(msg) == ["Easy Seated Pose", "Mountain Pose"]
    engine.handle_action(pid, "skip", at(day2 + timedelta(1), "06:40"))
    pid, msg = start(engine, day2 + timedelta(2))  # skipping doesn't move on
    assert names(msg)[0] == "Easy Seated Pose"


def test_left_out_poses_are_not_in_sessions(engine, yoga):
    with yoga.session() as s:
        s.scalar(select(YogaPose).where(YogaPose.name == "Mountain Pose")).active = False
        assert [p.name for p in sel.session_poses(s, 0)] == ["Easy Seated Pose", "Corpse Pose"]
    _, msg = start(engine)
    assert "2 poses" in msg.text and "Mountain" not in msg.text


# --- text and /status ---------------------------------------------------------


def test_text_and_status(engine, yoga):
    assert "buttons" in engine.handle_text("hello?", None, at(MONDAY, "13:00"))
    engine.plan_day(MONDAY + timedelta(1))
    assert "06:30 morning yoga" in engine.status(at(MONDAY + timedelta(1), "05:00"))
    assert engine.status(at(MONDAY + timedelta(1), "07:00")) == "No more yoga today."
