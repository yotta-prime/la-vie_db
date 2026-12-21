"""Default settings seeded on first run (spec: "Defaults"). Editable later in the admin page."""

DEFAULT_SETTINGS: dict[str, object] = {
    "quiet_hours": {"start": "21:00", "end": "06:00"},
    # Yoga sessions go out only in the slots ticked on the admin Movement plan.
    "movement_slots": {
        "morning": {"time": "06:30"},
        "evening": {"time": "18:00"},
        "night": {"time": "20:30"},
    },
    # Edited on the admin Yoga page. poses_per_session: each session takes the next poses of the
    # sequence, carrying on where the last one stopped (0 = the whole sequence every time).
    # level: the instructions shown first (switchable in Telegram, which updates it).
    "yoga": {"poses_per_session": 5, "level": "Beginner"},
    "backup_time": "03:00",
}


def seed_movement_plan(db, today) -> None:
    """Once, on a new install: tick the mornings from today to the end of the month, so the
    daily yoga starts without a visit to the Movement plan."""
    import calendar
    from datetime import timedelta

    from app.models import MovementPlan, Setting

    with db.session() as s:
        if s.get(Setting, "movement_plan_seeded"):
            return
        last = today.replace(day=calendar.monthrange(today.year, today.month)[1])
        day = today
        while day <= last:
            s.add(MovementPlan(day=day, slot="morning"))
            day += timedelta(days=1)
        s.add(Setting(key="movement_plan_seeded", value=True))


def seed_settings(db) -> None:
    from app.models import Setting

    with db.session() as s:
        existing = {k for (k,) in s.query(Setting.key)}
        for key, value in DEFAULT_SETTINGS.items():
            if key not in existing:
                s.add(Setting(key=key, value=value))
