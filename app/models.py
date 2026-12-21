"""Database tables. See docs/SPEC.md for the domain.

la-vie is a yoga prompt service: the yoga sequence (YogaPose) and the Movement plan that
decides which slots of which days get a yoga session.
"""

import enum
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import JSON, Date, DateTime, Enum, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """Stores datetimes as UTC and returns them timezone-aware (SQLite drops tzinfo)."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime; use timezone-aware values")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        return None if value is None else value.replace(tzinfo=timezone.utc)


def _enum(cls: type[enum.Enum]) -> Enum:
    # Store enum values as plain strings so the DB stays readable and easy to migrate.
    return Enum(cls, native_enum=False, values_callable=lambda e: [m.value for m in e], length=32)


class Area(str, enum.Enum):
    MOVEMENT = "movement"


class PromptStatus(str, enum.Enum):
    SCHEDULED = "scheduled"
    SENT = "sent"
    ANSWERED = "answered"
    SKIPPED = "skipped"  # dropped by pause, quiet hours, or nothing to suggest
    EXPIRED = "expired"


class Outcome(str, enum.Enum):
    DONE = "done"
    PARTIAL = "partial"
    SKIP = "skip"


# --- Settings -----------------------------------------------------------------


class Setting(Base):
    """Key/value settings edited in the admin page (slot times, quiet hours, backup time)."""

    __tablename__ = "setting"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)


# --- Movement -----------------------------------------------------------------


class YogaPose(Base):
    """One pose of the daily yoga sequence, done after its own short warm-up.

    Loaded from content files (app/content.py): the name, warm-up and hold from the public
    content/yoga.yaml; the description, level instructions, cues and picture from the private
    file in the data folder. Only the order (`position`) and `active` (in the sequence or not)
    are edited in the admin page; everything else is refreshed from the files at each start.
    """

    __tablename__ = "yoga_pose"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_key: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    number: Mapped[int] = mapped_column(default=0)  # the pose's number in the workbook
    name: Mapped[str] = mapped_column(String(120))
    sanskrit: Mapped[str | None] = mapped_column(String(160))
    summary: Mapped[str | None] = mapped_column(Text)
    # [{"level": "Beginner", "text": "..."}, ...] in workbook order.
    levels: Mapped[list | None] = mapped_column(JSON)
    cues: Mapped[list | None] = mapped_column(JSON)
    image: Mapped[str | None] = mapped_column(String(500))  # absolute path of the picture file
    warmup: Mapped[list | None] = mapped_column(JSON)  # warm-up moves, in order
    hold: Mapped[str | None] = mapped_column(String(200))  # how long to stay in the pose
    minutes: Mapped[int] = mapped_column(default=1)  # rough time for the pose (warm-up excluded)
    position: Mapped[int] = mapped_column(default=0)  # place in the daily sequence
    active: Mapped[bool] = mapped_column(default=True)  # part of the daily sequence


class MovementPlan(Base):
    """A ticked movement slot on a date: that day gets a movement prompt at the slot's time.

    Slots are "morning", "evening" and "night"; their times are in the `movement_slots` setting. A day with no rows gets no movement prompt.
    """

    __tablename__ = "movement_plan"
    __table_args__ = (UniqueConstraint("day", "slot", name="uq_movement_plan_day_slot"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    slot: Mapped[str] = mapped_column(String(10))


class Pause(Base):
    """An active pause of all prompts."""

    __tablename__ = "pause"

    id: Mapped[int] = mapped_column(primary_key=True)
    area: Mapped[Area | None] = mapped_column(_enum(Area))  # unused since la-vie is movement only
    until: Mapped[datetime | None] = mapped_column(UTCDateTime)  # NULL = until /resume
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


# --- Prompts and logs ---------------------------------------------------------


class Prompt(Base):
    __tablename__ = "prompt"

    id: Mapped[int] = mapped_column(primary_key=True)
    area: Mapped[Area] = mapped_column(_enum(Area))
    kind: Mapped[str] = mapped_column(String(40))  # "routine": a Movement plan slot
    payload: Mapped[dict | None] = mapped_column(JSON)  # slot; the session's poses, step and level
    scheduled_for: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    telegram_message_id: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[PromptStatus] = mapped_column(
        _enum(PromptStatus), default=PromptStatus.SCHEDULED
    )


class LogEntry(Base):
    __tablename__ = "log_entry"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    area: Mapped[Area] = mapped_column(_enum(Area))
    prompt_id: Mapped[int | None] = mapped_column(ForeignKey("prompt.id", ondelete="SET NULL"))

    label: Mapped[str | None] = mapped_column(String(200))  # e.g. "Yoga: 5 of 5 poses"

    outcome: Mapped[Outcome | None] = mapped_column(_enum(Outcome))
    duration_min: Mapped[int | None]
    note: Mapped[str | None] = mapped_column(Text)
