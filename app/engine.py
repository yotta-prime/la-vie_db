"""The prompt loop, independent of Telegram.

- plan_day() writes the day's Prompt rows: one per slot ticked on the Movement plan.
- due() picks up prompts whose time has come, applies quiet hours / pauses / expiry, and
  renders each as a yoga session card.
- A session is ONE Telegram message (a "live card") that changes as you tap: the intro, then for
  each pose its warm-up and the pose itself (picture, hold, one level's instructions, cues), with
  Back / Next, level buttons and Stop here. handle_action() returns the card's next state.
- Commands (/pause, /resume, /status) are handled here too.
"""

import html
import random
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app import selection as sel
from app.db import Database
from app.defaults import DEFAULT_SETTINGS
from app.models import Area, LogEntry, MovementPlan, Outcome, Pause, Prompt, PromptStatus, Setting, YogaPose
from app.timeutil import in_quiet_hours, local_day_bounds, local_dt, parse_duration

EXPIRE_AFTER = timedelta(minutes=30)
MOVEMENT_SLOTS = ("morning", "evening", "night")
LEVELS = ("Beginner", "Intermediate", "Advanced")

# Telegram allows 1024 characters in a photo caption (4096 in a text message), counted on the
# visible text (tags and entities don't count); the card must fit a caption.
CARD_MAX = 1020
WARMUP_MIN = 1  # rough time for each warm-up, for the session estimate


@dataclass
class Button:
    label: str
    data: str = ""
    url: str | None = None  # a link button (opens the URL) instead of a callback


@dataclass
class Outgoing:
    text: str
    buttons: list[list[Button]] = field(default_factory=list)
    # A picture file. On a new message: send it as a photo with `text` as its caption. On an edit:
    # swap the card's picture (None keeps the picture it has).
    photo: str | None = None


@dataclass
class ActionResult:
    toast: str | None = None
    edit: Outgoing | None = None  # the pressed message's new content


def trim(text: str, n: int, more: str = " …") -> str:
    if len(text) <= n:
        return text
    return text[: max(n - len(more), 0)].rsplit(" ", 1)[0] + more


def esc(text: str | None) -> str:
    return html.escape(text or "", quote=False)


def visible_len(markup: str) -> int:
    """Length of an HTML caption as Telegram counts it: without tags, entities as one character."""
    return len(html.unescape(re.sub(r"<[^>]+>", "", markup)))


def pose_level(pose: YogaPose, level: str) -> dict | None:
    """The pose's instructions for a level; a pose written for fewer levels (e.g. "All levels")
    gives the one that covers it, else its first."""
    levels = pose.levels or []
    return next((lv for lv in levels if level.lower() in lv["level"].lower()), levels[0] if levels else None)


class Engine:
    def __init__(self, db: Database, tz: ZoneInfo, rng: random.Random | None = None):
        self.db = db
        self.tz = tz
        self.rng = rng or random.Random()

    # --- settings -------------------------------------------------------------

    def settings(self, s) -> dict:
        merged = dict(DEFAULT_SETTINGS)
        merged.update({row.key: row.value for row in s.scalars(select(Setting))})
        merged["yoga"] = {**DEFAULT_SETTINGS["yoga"], **(merged.get("yoga") or {})}
        return merged

    def today(self, now: datetime) -> date:
        return now.astimezone(self.tz).date()

    # --- planning -------------------------------------------------------------

    def plan_day(self, day: date, replan_after: datetime | None = None) -> int:
        """Create the day's prompts unless already planned. Returns how many were created.

        With replan_after, still-scheduled prompts after that time are replaced using the
        current settings and plan (used after editing them in the admin page).
        """
        start, end = local_day_bounds(day, self.tz)
        with self.db.session() as s:
            day_prompts = select(Prompt).where(Prompt.scheduled_for >= start, Prompt.scheduled_for < end)
            if replan_after is not None:
                for p in s.scalars(day_prompts.where(Prompt.status == PromptStatus.SCHEDULED)):
                    s.delete(p)
                # Slots already handled earlier today shouldn't come round again.
                done_slots = {(p.payload or {}).get("slot", "morning") for p in s.scalars(day_prompts)}
            elif s.scalar(day_prompts.limit(1)):
                return 0
            else:
                done_slots = set()

            cfg = self.settings(s)
            slots = cfg["movement_slots"]
            ticked = set(s.scalars(select(MovementPlan.slot).where(MovementPlan.day == day)))
            created = 0
            for slot in MOVEMENT_SLOTS:
                if slot not in ticked or slot not in slots:
                    continue
                when = local_dt(day, slots[slot]["time"], self.tz)
                if in_quiet_hours(when, cfg["quiet_hours"], self.tz):
                    continue
                if replan_after is not None and (when <= replan_after or slot in done_slots):
                    continue
                s.add(Prompt(area=Area.MOVEMENT, kind="routine", scheduled_for=when, payload={"slot": slot}))
                created += 1
            return created

    # --- dispatch -------------------------------------------------------------

    def due(self, now: datetime) -> list[tuple[int, Outgoing]]:
        """Prompts to send now, rendered. Call mark_sent() for each one delivered."""
        out = []
        with self.db.session() as s:
            cfg = self.settings(s)
            prompts = s.scalars(
                select(Prompt)
                .where(Prompt.status == PromptStatus.SCHEDULED, Prompt.scheduled_for <= now)
                .order_by(Prompt.scheduled_for)
            ).all()
            for p in prompts:
                if now - p.scheduled_for > EXPIRE_AFTER:
                    p.status = PromptStatus.EXPIRED
                    continue
                if in_quiet_hours(now, cfg["quiet_hours"], self.tz) or self._paused(s, now):
                    p.status = PromptStatus.SKIPPED
                    continue
                poses = sel.session_poses(s, int(cfg["yoga"]["poses_per_session"] or 0))
                if not poses:
                    p.status = PromptStatus.SKIPPED  # no sequence loaded
                    continue
                payload = {**(p.payload or {}), "yoga": True, "poses": [x.id for x in poses], "step": 0,
                           "max_step": 0}
                msg = self._card(p.id, payload, poses, cfg["yoga"]["level"], len(sel.yoga_sequence(s)))
                payload["image"] = msg.photo
                p.payload = payload
                out.append((p.id, msg))
        return out

    def mark_sent(self, prompt_id: int, message_id: int | None, now: datetime) -> None:
        with self.db.session() as s:
            p = s.get(Prompt, prompt_id)
            p.status = PromptStatus.SENT
            p.sent_at = now
            p.telegram_message_id = message_id

    def _paused(self, s, now: datetime) -> bool:
        return any(p.until is None or p.until > now for p in s.scalars(select(Pause)))

    # --- the session card -----------------------------------------------------

    @staticmethod
    def yoga_minutes(poses: list[YogaPose]) -> int:
        return sum((p.minutes or 1) + WARMUP_MIN for p in poses)

    @staticmethod
    def _image(pose: YogaPose) -> str | None:
        return pose.image if pose.image and Path(pose.image).is_file() else None

    def _card(self, pid: int, payload: dict, poses: list[YogaPose], level: str, total: int) -> Outgoing:
        """The card for the payload's step: 0 = intro, 2i-1 = pose i's warm-up, 2i = pose i."""
        step, n = payload["step"], len(poses)
        slot = payload.get("slot")
        when = f" ({slot})" if slot else ""
        stop = Button("Stop here", f"p:{pid}:stop")

        if step == 0:
            of = f" (part of the {total}-pose sequence)" if n < total else ""
            lines = [f"<b>Yoga{when}</b>",
                     f"{n} pose{'s' if n != 1 else ''}{of}, each after a short warm-up · about "
                     f"{self.yoga_minutes(poses)} min", ""]
            lines += [f"{i}. {esc(p.name)}" for i, p in enumerate(poses, 1)]
            lines += ["", f"<i>Instructions: {esc(level)} (switch on each pose). Ease off anything that hurts.</i>"]
            return Outgoing("\n".join(lines),
                            [[Button("▶ Start", f"p:{pid}:y1"), Button("Not today", f"p:{pid}:skip")]],
                            photo=self._image(poses[0]))

        i = (step - 1) // 2
        pose = poses[i]
        name = esc(pose.name)
        head = f"<i>Step {step} of {2 * n}</i>\n"
        back = Button("◀ Back", f"p:{pid}:y{step - 1}")

        if step % 2:  # warm-up
            moves = pose.warmup or ["Move gently for a minute: circle your joints and breathe."]
            text = (head + f"<b>Warm-up {i + 1}/{n}</b> · before {name} (about {WARMUP_MIN} min)\n"
                    + "\n".join(f"• {esc(m)}" for m in moves))
            nav = [back] if step > 1 else []
            nav.append(Button(f"Next: {pose.name} ▶", f"p:{pid}:y{step + 1}"))
            return Outgoing(text, [nav, [stop]], photo=self._image(pose))

        title = f"<b>{i + 1}/{n} · {name}</b>" + (f" <i>({esc(pose.sanskrit)})</i>" if pose.sanskrit else "")
        hold = f"Hold: {esc(pose.hold)}" if pose.hold else ""
        lv = pose_level(pose, level)
        cues = "\n".join(f"• {esc(c)}" for c in pose.cues or [])
        top = head + title + ("\n" + hold if hold else "")
        if lv:
            body_head = f"<b>{esc(lv['level'])}</b>\n"
            fixed = visible_len(top + body_head + cues) + 4  # + the blank lines between the parts
            if fixed + len(lv["text"]) > CARD_MAX and cues:  # room for the instructions first
                cues = ""
                fixed = visible_len(top + body_head) + 2
            body = body_head + esc(trim(lv["text"], CARD_MAX - fixed))
        else:
            body = "<i>The pose instructions aren't loaded (private file missing).</i>"
        text = "\n\n".join(x for x in (top, body, cues) if x)

        buttons = []
        if len(pose.levels or []) > 1:
            current = lv["level"] if lv else ""
            buttons.append([Button(("✓ " if lvl.lower() in current.lower() else "") + lvl, f"p:{pid}:L{k}")
                            for k, lvl in enumerate(LEVELS)])
        nxt = (Button("Next: warm-up ▶", f"p:{pid}:y{step + 1}") if i + 1 < n
               else Button("✓ Finished", f"p:{pid}:done"))
        buttons += [[back, nxt], [stop]]
        return Outgoing(text, buttons, photo=self._image(pose))

    def _end_card(self, payload: dict, line: str, s) -> Outgoing:
        nxt = sel.next_start(s)
        cfg = self.settings(s)
        more = ""
        if nxt and 0 < int(cfg["yoga"]["poses_per_session"] or 0) < len(sel.yoga_sequence(s)):
            more = f"\nNext session starts with {esc(nxt.name)}."
        slot = payload.get("slot")
        return Outgoing(f"<b>Yoga{f' ({slot})' if slot else ''}</b>\n{line}{more}")

    # --- button presses -------------------------------------------------------

    def handle_action(self, prompt_id: int, action: str, now: datetime) -> ActionResult:
        with self.db.session() as s:
            p = s.get(Prompt, prompt_id)
            if p is None:
                return ActionResult(toast="That session no longer exists.")
            payload = dict(p.payload or {})
            if p.status == PromptStatus.ANSWERED or not payload.get("yoga"):
                return ActionResult(toast="Already logged.")
            poses = [x for x in (s.get(YogaPose, pid) for pid in payload.get("poses", [])) if x is not None]
            if not poses:
                return ActionResult(toast="The poses of this session are gone.")
            n, step = len(poses), payload.get("step", 0)
            cfg = self.settings(s)
            level = cfg["yoga"]["level"]

            def finish(outcome: Outcome, done: int, line: str) -> ActionResult:
                s.add(LogEntry(area=Area.MOVEMENT, prompt_id=p.id, outcome=outcome, created_at=now,
                               label=f"Yoga: {done} of {n} poses"))
                p.status = PromptStatus.ANSWERED
                sel.advance(s, [x.id for x in poses[:done]])
                s.flush()
                return ActionResult(edit=self._end_card(payload, line, s))

            if action == "skip":
                return finish(Outcome.SKIP, 0, "✗ Not today. Logged as skipped.")
            if action == "done":
                return finish(Outcome.DONE, n, f"✓ Done: all {n} poses. Logged.")
            if action == "stop":
                did = max(payload.get("max_step", 0), step) // 2
                if did:
                    return finish(Outcome.PARTIAL, did, f"◐ Stopped after {did} of {n} poses. Logged as partly done.")
                return finish(Outcome.SKIP, 0, "Stopped before the first pose. Logged as skipped.")

            if action.startswith("L") and action[1:].isdigit() and int(action[1:]) < len(LEVELS):
                level = LEVELS[int(action[1:])]
                if level == cfg["yoga"]["level"]:
                    return ActionResult(toast=f"Showing {level}.")
                row = s.get(Setting, "yoga")
                value = {**cfg["yoga"], "level": level}
                if row:
                    row.value = value
                else:
                    s.add(Setting(key="yoga", value=value))
                target = step  # same step, other level
            elif action.startswith("y") and action[1:].isdigit():
                target = int(action[1:])
                if target == step:
                    return ActionResult(toast="Already here.")  # e.g. Next tapped twice
                if not 0 <= target <= 2 * n:
                    return ActionResult(toast="Unknown step.")
            else:
                return ActionResult(toast="Unknown action.")

            payload["step"] = target
            payload["max_step"] = max(payload.get("max_step", 0), target)
            card = self._card(p.id, payload, poses, level, len(sel.yoga_sequence(s)))
            if card.photo == payload.get("image"):
                card.photo = None  # same picture: only the caption and buttons change
            elif card.photo:
                payload["image"] = card.photo
            p.payload = payload
            return ActionResult(edit=card)

    # --- text messages --------------------------------------------------------

    def handle_text(self, text: str, reply_to_message_id: int | None, now: datetime) -> str:
        return "Use the buttons on the yoga card, or /help."

    # --- commands -------------------------------------------------------------

    def pause(self, args: list[str], now: datetime) -> str:
        until, rest = None, []
        for a in args:
            if a.lower() in ("all", "movement", "yoga"):
                continue
            if (d := parse_duration(a)) is not None:
                until = now + d
            else:
                rest.append(a)
        if rest:
            return "Usage: /pause [duration like 3h or 2d]"
        with self.db.session() as s:
            s.add(Pause(until=until, created_at=now))
        when = f"until {until.astimezone(self.tz):%a %H:%M}" if until else "until /resume"
        return f"Paused {when}."

    def resume(self, args: list[str], now: datetime) -> str:
        with self.db.session() as s:
            pauses = s.scalars(select(Pause)).all()
            for p in pauses:
                s.delete(p)
        return "Resumed." if pauses else "Nothing was paused."

    def status(self, now: datetime) -> str:
        today = self.today(now)
        _, end = local_day_bounds(today, self.tz)
        with self.db.session() as s:
            lines = []
            for p in s.scalars(select(Pause)):
                if p.until is None or p.until > now:
                    when = f"until {p.until.astimezone(self.tz):%a %H:%M}" if p.until else "until /resume"
                    lines.append(f"Paused {when}")
            upcoming = s.scalars(
                select(Prompt)
                .where(Prompt.status == PromptStatus.SCHEDULED, Prompt.scheduled_for > now, Prompt.scheduled_for < end)
                .order_by(Prompt.scheduled_for)
            ).all()
            if upcoming:
                lines.append("<b>Still to come today</b>")
                lines += [f"{p.scheduled_for.astimezone(self.tz):%H:%M} {(p.payload or {}).get('slot', '')} yoga"
                          for p in upcoming]
            else:
                lines.append("No more yoga today.")
            nxt = sel.next_start(s)
            if nxt and 0 < int(self.settings(s)["yoga"]["poses_per_session"] or 0) < len(sel.yoga_sequence(s)):
                lines.append(f"Next session starts with {esc(nxt.name)}.")
        return "\n".join(lines)
