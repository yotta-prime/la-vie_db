"""Admin page: today's sessions, the Movement plan, the yoga sequence, settings.

Server-rendered forms (POST then redirect). LAN only; protected by ADMIN_PASSWORD with a
signed, SameSite=Strict cookie (which also blocks cross-site form posts).
"""

import asyncio
import hashlib
import hmac
import re
import time as _time
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select

from app import movement_plan
from app import selection as sel
from app.config import get_settings
from app.engine import LEVELS, Engine
from app.models import Prompt, Setting, YogaPose
from app.timeutil import local_day_bounds, parse_hhmm

COOKIE = "lavie_admin"
SESSION_SECONDS = 30 * 24 * 3600
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.globals.update(WEEKDAYS=WEEKDAYS)


# --- auth ---------------------------------------------------------------------


class NotAuthenticated(Exception):
    pass


def _secret() -> bytes:
    s = get_settings()
    # Changing the password (or bot token) signs everyone out.
    return hashlib.sha256(f"lavie-admin\0{s.admin_password}\0{s.telegram_bot_token}".encode()).digest()


def make_token(now: float | None = None) -> str:
    exp = str(int((now or _time.time()) + SESSION_SECONDS))
    return f"{exp}.{hmac.new(_secret(), exp.encode(), 'sha256').hexdigest()}"


def valid_token(token: str | None) -> bool:
    if not token or "." not in token or not get_settings().admin_password:
        return False
    exp, sig = token.split(".", 1)
    good = hmac.new(_secret(), exp.encode(), "sha256").hexdigest()
    return hmac.compare_digest(sig, good) and exp.isdigit() and int(exp) > _time.time()


async def require_admin(request: Request) -> None:
    if not valid_token(request.cookies.get(COOKIE)):
        raise NotAuthenticated


public = APIRouter(prefix="/admin")
router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])


def install(app: FastAPI) -> None:
    app.include_router(public)
    app.include_router(router)

    @app.exception_handler(NotAuthenticated)
    async def _to_login(request: Request, exc: NotAuthenticated):
        return RedirectResponse("/admin/login", status_code=303)

    @app.get("/", include_in_schema=False)
    async def _root():
        return RedirectResponse("/admin", status_code=303)


@public.get("/login")
async def login_form(request: Request):
    return render(request, "login.html", configured=bool(get_settings().admin_password))


@public.post("/login")
async def login(request: Request):
    form = await request.form()
    password = get_settings().admin_password
    if password and hmac.compare_digest(str(form.get("password", "")).encode(), password.encode()):
        resp = RedirectResponse("/admin", status_code=303)
        resp.set_cookie(COOKIE, make_token(), max_age=SESSION_SECONDS, httponly=True, samesite="strict")
        return resp
    await asyncio.sleep(1)  # slow down guessing
    return render(request, "login.html", configured=bool(password), error="Wrong password.")


@public.post("/logout")
async def logout():
    resp = RedirectResponse("/admin/login", status_code=303)
    resp.delete_cookie(COOKIE)
    return resp


# --- helpers ------------------------------------------------------------------


def render(request: Request, name: str, **ctx):
    return templates.TemplateResponse(request, name, {"msg": request.query_params.get("msg"), **ctx})


def back(url: str, msg: str | None = None) -> RedirectResponse:
    if msg:
        path, hash_, frag = url.partition("#")
        path += ("&" if "?" in path else "?") + "msg=" + quote(re.sub(r"<[^>]+>", "", msg))
        url = path + hash_ + frag
    return RedirectResponse(url, status_code=303)


def _db(request: Request):
    return request.app.state.db


def txt(form, key: str) -> str | None:
    v = form.get(key)
    v = str(v).strip() if v is not None else ""
    return v or None


def num(form, key: str) -> int | None:
    v = txt(form, key)
    return int(v) if v and v.lstrip("-").isdigit() else None


def flag(form, key: str) -> bool:
    return form.get(key) in ("on", "1", "true")


def move(items: list, item, direction: str) -> None:
    """Move item up/down among siblings and renumber positions 0..n."""
    items = list(items)
    i = items.index(item)
    j = i - 1 if direction == "up" else i + 1
    if 0 <= j < len(items):
        items[i], items[j] = items[j], items[i]
    for pos, it in enumerate(items):
        it.position = pos


def get_or_404(s, model, id_: int):
    obj = s.get(model, id_)
    if obj is None:
        raise HTTPException(404)
    return obj


# --- dashboard ----------------------------------------------------------------

@router.get("")
async def dashboard(request: Request):
    eng = request.app.state.engine
    now = datetime.now(timezone.utc)
    today = eng.today(now)
    start, end = local_day_bounds(today, eng.tz)
    with _db(request).session() as s:
        prompts = s.scalars(
            select(Prompt).where(Prompt.scheduled_for >= start, Prompt.scheduled_for < end).order_by(Prompt.scheduled_for)
        ).all()
        rows = [(p.scheduled_for.astimezone(eng.tz).strftime("%H:%M"),
                 f"{(p.payload or {}).get('slot', '').capitalize()} yoga", p.status.value) for p in prompts]
        info = _session_info(s, eng)
    return render(request, "dashboard.html", prompts=rows, info=info, today=today)


def _session_info(s, eng) -> dict:
    """What the next session holds, for the Today and Yoga pages."""
    cfg = eng.settings(s)["yoga"]
    seq = sel.yoga_sequence(s)
    per = int(cfg["poses_per_session"] or 0)
    poses = sel.session_poses(s, per)
    return {"total": len(seq), "per": per, "level": cfg["level"], "next": poses,
            "minutes": Engine.yoga_minutes(poses), "all_minutes": Engine.yoga_minutes(seq)}


@router.post("/replan")
async def replan(request: Request):
    eng = request.app.state.engine
    now = datetime.now(timezone.utc)
    n = eng.plan_day(eng.today(now), replan_after=now)
    return back("/admin", f"Re-planned the rest of today: {n} prompts.")


# --- movement plan ------------------------------------------------------------

SLOT_LABELS = {"morning": "Morning", "evening": "Evening", "night": "Night"}


def _month_arg(value: str | None, today: date) -> tuple[int, int]:
    m = re.fullmatch(r"(\d{4})-(\d{2})", value or "")
    if m and 1 <= int(m.group(2)) <= 12:
        return int(m.group(1)), int(m.group(2))
    return today.year, today.month


def _shift(year: int, month: int, n: int) -> str:
    i = year * 12 + month - 1 + n
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


@router.get("/movement/plan")
async def movement_plan_page(request: Request, month: str = ""):
    eng = request.app.state.engine
    now = datetime.now(timezone.utc)
    today = eng.today(now)
    year, mon = _month_arg(month, today)
    with _db(request).session() as s:
        slots = eng.settings(s)["movement_slots"]
        days = movement_plan.month(s, year, mon, slots, now, eng.tz)
    counted = [c for d in days for c in d.cells.values() if c.state not in (movement_plan.OFF, movement_plan.PLANNED,
                                                                            movement_plan.AWAITING)]
    done = sum(c.state == movement_plan.DONE for c in counted)
    return render(
        request, "movement_plan.html", days=days, slots=slots, slot_labels=SLOT_LABELS,
        today=today, month=f"{year:04d}-{mon:02d}", title=date(year, mon, 1).strftime("%B %Y"),
        prev=_shift(year, mon, -1), next=_shift(year, mon, 1),
        planned=sum(c.ticked for d in days for c in d.cells.values() if c.editable),
        done=done, due=len(counted),
    )


@router.post("/movement/plan")
async def movement_plan_save(request: Request):
    form = await request.form()
    eng = request.app.state.engine
    now = datetime.now(timezone.utc)
    year, mon = _month_arg(txt(form, "month"), eng.today(now))
    ticks = set()
    for key in form.keys():
        m = re.fullmatch(r"t-(\d{4}-\d{2}-\d{2})-(morning|evening|night)", key)
        if m:
            ticks.add((date.fromisoformat(m.group(1)), m.group(2)))
    with _db(request).session() as s:
        slots = eng.settings(s)["movement_slots"]
        changed = movement_plan.save(s, year, mon, ticks, slots, now, eng.tz)
    n = eng.plan_day(eng.today(now), replan_after=now)
    return back(f"/admin/movement/plan?month={year:04d}-{mon:02d}",
                f"Plan saved ({changed} change{'s' if changed != 1 else ''}); rest of today re-planned ({n} prompts).")


@router.post("/movement/slots")
async def movement_slots_save(request: Request):
    form = await request.form()
    eng = request.app.state.engine
    month = txt(form, "month") or ""
    slots = {}
    for slot in SLOT_LABELS:
        t = str(form.get(f"{slot}_time"))
        try:
            parse_hhmm(t)
        except (ValueError, TypeError):
            return back(f"/admin/movement/plan?month={month}", "Times must be HH:MM.")
        slots[slot] = {"time": t}
    with _db(request).session() as s:
        row = s.get(Setting, "movement_slots")
        if row:
            row.value = slots
        else:
            s.add(Setting(key="movement_slots", value=slots))
    now = datetime.now(timezone.utc)
    n = eng.plan_day(eng.today(now), replan_after=now)
    return back(f"/admin/movement/plan?month={month}", f"Slots saved; rest of today re-planned ({n} prompts).")


# --- yoga sequence ------------------------------------------------------------


@router.get("/yoga")
async def yoga_page(request: Request):
    eng = request.app.state.engine
    with _db(request).session() as s:
        poses = s.scalars(select(YogaPose).order_by(YogaPose.position, YogaPose.id)).all()
        info = _session_info(s, eng)
        nxt = sel.next_start(s)
        return render(request, "yoga.html", poses=poses, info=info, levels=LEVELS, next_id=nxt.id if nxt else None,
                      next_ids=[p.id for p in info["next"]], private=any(p.levels for p in poses))


@router.post("/yoga/session")
async def yoga_session_save(request: Request):
    """Poses per session, the level shown first, and where the next session starts."""
    form = await request.form()
    eng = request.app.state.engine
    per = num(form, "poses_per_session")
    level = txt(form, "level")
    with _db(request).session() as s:
        total = len(sel.yoga_sequence(s))
        if per is None or not 0 <= per <= max(total, 1) or level not in LEVELS:
            return back("/admin/yoga", f"Poses per session must be 0 (all) to {total}.")
        value = {**eng.settings(s)["yoga"], "poses_per_session": per, "level": level}
        row = s.get(Setting, "yoga")
        if row:
            row.value = value
        else:
            s.add(Setting(key="yoga", value=value))
        start = num(form, "next_start")
        if start is not None and s.get(YogaPose, start) is not None:
            sel.set_next_start(s, start)
    return back("/admin/yoga", "Session settings saved.")


@router.post("/yoga/{pid}")
async def yoga_update(request: Request, pid: int):
    form = await request.form()
    action = form.get("action")
    with _db(request).session() as s:
        pose = get_or_404(s, YogaPose, pid)
        if action in ("up", "down"):
            move(s.scalars(select(YogaPose).order_by(YogaPose.position, YogaPose.id)).all(), pose, action)
        elif action == "toggle":
            pose.active = not pose.active
        name, active = pose.name, pose.active
    msg = None if action in ("up", "down") else f"{name}: {'in' if active else 'left out of'} the daily sequence."
    return back(f"/admin/yoga#pose-{pid}", msg)


@router.get("/yoga/{pid}/image")
async def yoga_image(request: Request, pid: int):
    with _db(request).session() as s:
        image = get_or_404(s, YogaPose, pid).image
    if not image or not Path(image).is_file():
        raise HTTPException(404)
    return FileResponse(image)


# --- settings -----------------------------------------------------------------


@router.get("/settings")
async def settings_form(request: Request):
    eng = request.app.state.engine
    with _db(request).session() as s:
        return render(request, "settings.html", cfg=eng.settings(s))


@router.post("/settings")
async def settings_save(request: Request):
    form = await request.form()
    eng = request.app.state.engine
    try:
        for key in ("quiet_start", "quiet_end", "backup_time"):
            parse_hhmm(str(form.get(key)))
    except (ValueError, TypeError):
        return back("/admin/settings", "Times must be HH:MM.")
    values = {
        "quiet_hours": {"start": str(form.get("quiet_start")), "end": str(form.get("quiet_end"))},
        "backup_time": str(form.get("backup_time")),
    }
    with _db(request).session() as s:
        for key, value in values.items():
            row = s.get(Setting, key)
            if row:
                row.value = value
            else:
                s.add(Setting(key=key, value=value))
    msg = "Settings saved; they apply from tomorrow."
    if flag(form, "replan"):
        now = datetime.now(timezone.utc)
        n = eng.plan_day(eng.today(now), replan_after=now)
        msg = f"Settings saved; rest of today re-planned ({n} prompts)."
    return back("/admin/settings", msg)
