import html
import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.admin import routes
from app.config import get_settings
from app.models import MovementPlan, Prompt, PromptStatus, Setting, YogaPose
from tests.conftest import yoga_files

PASSWORD = "correct horse battery staple"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("ADMIN_PASSWORD", PASSWORD)
    monkeypatch.chdir(tmp_path)  # ignore any local .env

    async def no_sleep(_):
        return None

    monkeypatch.setattr(routes.asyncio, "sleep", no_sleep)
    get_settings.cache_clear()

    from app.main import app

    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()


def login(client):
    r = client.post("/admin/login", data={"password": PASSWORD})
    assert r.status_code == 200 and "Today" in r.text
    return client


def db(client):
    return client.app.state.db


def test_requires_login(client):
    assert client.get("/admin/yoga").url.path == "/admin/login"
    r = client.post("/admin/login", data={"password": "nope"})
    assert "Wrong password" in r.text
    assert client.get("/admin").url.path == "/admin/login"
    with db(client).session() as s:
        pid = s.scalar(select(YogaPose.id).limit(1))
    assert client.get(f"/admin/yoga/{pid}/image").url.path == "/admin/login"


def test_locked_without_password(client, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "")
    get_settings.cache_clear()
    assert "locked" in client.get("/admin/login").text
    client.post("/admin/login", data={"password": ""})
    assert client.cookies.get(routes.COOKIE) is None
    assert client.get("/admin").url.path == "/admin/login"


def test_all_pages_render(client):
    login(client)
    for page in ["/admin", "/admin/movement/plan", "/admin/yoga", "/admin/settings", "/"]:
        r = client.get(page)
        assert r.status_code == 200, page
    for gone in ["/admin/learning", "/admin/hobbies", "/admin/oreilly", "/admin/movement", "/admin/answers",
                 "/admin/trends"]:
        assert client.get(gone).status_code == 404, gone


def test_yoga_page_shows_the_public_sequence(client):
    """At startup the public content/yoga.yaml loads the 15 workbook poses in the suggested order."""
    login(client)
    with db(client).session() as s:
        poses = s.scalars(select(YogaPose).order_by(YogaPose.position)).all()
        assert len(poses) == 15 and sorted(p.number for p in poses) == list(range(1, 16))
        assert poses[0].name.startswith("Easy Seated") and poses[-1].name.startswith("Corpse")
        assert all(len(p.warmup) >= 2 and p.hold for p in poses)
        assert not any(p.levels or p.image for p in poses)  # the workbook text is private
    page = client.get("/admin/yoga").text
    assert "15 poses in the sequence" in page and "private pose file isn" in page
    today = client.get("/admin").text
    assert "Next session" in today and "5 poses, each after its warm-up" in today  # default: 5 per session


def test_yoga_reorder_leave_out_and_image(client, tmp_path):
    login(client)
    from app.content import import_file

    # The test poses' keys differ from the real ones, so these are added after the 15.
    for f in yoga_files(tmp_path / "content-test"):
        import_file(db(client), f)
    with db(client).session() as s:
        seated = s.scalar(select(YogaPose).where(YogaPose.source_key == "p-seated"))
        sid, position = seated.id, seated.position
        assert seated.levels and seated.image.endswith("01.png")
    client.post(f"/admin/yoga/{sid}", data={"action": "up"})
    r = client.post(f"/admin/yoga/{sid}", data={"action": "toggle"})
    assert "left out of the daily sequence" in r.text
    with db(client).session() as s:
        seated = s.get(YogaPose, sid)
        assert seated.position == position - 1 and not seated.active
    img = client.get(f"/admin/yoga/{sid}/image")
    assert img.status_code == 200 and img.content.startswith(b"\x89PNG")
    page = client.get("/admin/yoga").text
    assert f'src="/admin/yoga/{sid}/image"' in page and "Sit tall and breathe." in page
    with db(client).session() as s:
        no_img = s.scalar(select(YogaPose.id).where(YogaPose.image.is_(None)).limit(1))
    assert client.get(f"/admin/yoga/{no_img}/image").status_code == 404


def test_movement_plan_page_ticks_and_slots(client):
    login(client)
    today = client.app.state.engine.today(datetime.now(timezone.utc))
    nxt = (today.replace(day=28) + timedelta(days=7)).replace(day=1)  # next month: all editable
    month = f"{nxt:%Y-%m}"
    page = client.get(f"/admin/movement/plan?month={month}").text
    assert "Movement plan" in page and f't-{nxt.isoformat()}-night' in page and "yoga session" in page
    r = client.post("/admin/movement/plan", data={"month": month, f"t-{nxt.isoformat()}-night": "on",
                                                  f"t-{nxt.isoformat()}-evening": "on"})
    assert "Plan saved (2 changes)" in r.text
    with db(client).session() as s:
        assert {(p.day, p.slot) for p in s.scalars(select(MovementPlan)).all() if p.day == nxt} == {
            (nxt, "night"), (nxt, "evening")}
    r = client.post("/admin/movement/slots", data={
        "month": month, "morning_time": "07:00", "evening_time": "18:30", "night_time": "20:15"})
    assert "Slots saved" in r.text
    with db(client).session() as s:
        slots = s.get(Setting, "movement_slots").value
    assert slots == {"morning": {"time": "07:00"}, "evening": {"time": "18:30"}, "night": {"time": "20:15"}}
    assert "HH:MM" in client.post("/admin/movement/slots", data={"month": month, "morning_time": "7am"}).text


def test_movement_plan_ignores_past_slots_and_replans_today(client):
    login(client)
    eng = client.app.state.engine
    now = datetime.now(timezone.utc)
    today = eng.today(now)
    past = today - timedelta(days=1)
    with db(client).session() as s:
        s.add(MovementPlan(day=past, slot="morning"))
        # A slot time comfortably later today, so it's still editable whatever time the test runs.
        later = (now.astimezone(eng.tz) + timedelta(minutes=30)).strftime("%H:%M")
        if later < now.astimezone(eng.tz).strftime("%H:%M"):  # past midnight: nothing left to plan today
            pytest.skip("too close to midnight")
        slots = dict(s.get(Setting, "movement_slots").value)
        slots["night"] = {"time": later}
        s.get(Setting, "movement_slots").value = slots
        s.get(Setting, "quiet_hours").value = {"start": "00:00", "end": "00:00"}  # whatever time the test runs
    month = f"{today:%Y-%m}"
    # Bypassing the page: tick a past slot, and leave out yesterday's tick (which would untick it).
    form = {"month": month, f"t-{past.isoformat()}-evening": "on", f"t-{today.isoformat()}-night": "on"}
    r = client.post("/admin/movement/plan", data=form)
    assert "Plan saved" in r.text
    with db(client).session() as s:
        cells = {(p.day, p.slot) for p in s.scalars(select(MovementPlan))}
        assert (past, "morning") in cells and (past, "evening") not in cells
        assert (today, "night") in cells
        planned = [p for p in s.scalars(select(Prompt).where(Prompt.kind == "routine"))
                   if (p.payload or {}).get("slot") == "night" and p.status == PromptStatus.SCHEDULED]
        assert len(planned) == 1


def test_movement_plan_page_accessibility_basics(client):
    login(client)
    page = client.get("/admin/movement/plan").text
    assert 'aria-current="date"' in page and ">Today<" in page
    for label in ("Morning time", "Tick or untick every remaining night this month"):
        assert f'aria-label="{label}' in page
    # Status keys carry a symbol and a text label, not colour alone.
    assert 'role="img" aria-label="Done"' in page and ">✓<" in page


def test_every_page_has_its_own_title_and_named_fields(client):
    """WCAG checks that are cheap to keep: a distinct <title> per page, and no form field without a name."""
    login(client)
    pages = ["/admin", "/admin/movement/plan", "/admin/yoga", "/admin/settings"]
    titles = set()
    for page in pages:
        html = client.get(page).text
        title = re.search(r"<title>(.*?)</title>", html, re.S).group(1).strip()
        assert title != "la-vie admin", page
        titles.add(title)
        for field in re.findall(r"<(?:input|select|textarea)\b[^>]*>", html):
            if re.search(r'type="(hidden|checkbox|submit)"', field):
                continue
            assert re.search(r'aria-label="[^"]+"|aria-labelledby=|\bid="', field), (page, field[:90])
        for img in re.findall(r"<img\b[^>]*>", html):
            assert re.search(r'alt="[^"]+"', img), (page, img[:90])
    assert len(titles) == len(pages)
    assert 'role="status"' in client.get("/admin/settings?msg=Saved").text


def test_yoga_session_settings(client):
    login(client)
    with db(client).session() as s:
        seq = s.scalars(select(YogaPose).order_by(YogaPose.position)).all()
        third = seq[2]
        tid, tname = third.id, third.name
    r = client.post("/admin/yoga/session", data={"poses_per_session": "3", "level": "Advanced", "next_start": str(tid)})
    assert "Session settings saved" in r.text
    with db(client).session() as s:
        assert s.get(Setting, "yoga").value == {"poses_per_session": 3, "level": "Advanced"}
        assert s.get(Setting, "yoga_next").value == tid
    page = client.get("/admin/yoga").text
    assert f"Next session</b> (3 poses" in page and f"{html.escape(tname, quote=False)} → " in page and page.count(">next session<") == 3
    assert "must be 0 (all) to 15" in client.post("/admin/yoga/session",
                                                  data={"poses_per_session": "99", "level": "Advanced"}).text


def test_settings_save_and_replan(client):
    login(client)
    form = {"quiet_start": "22:00", "quiet_end": "06:30", "backup_time": "03:30", "replan": "on"}
    r = client.post("/admin/settings", data=form)
    assert "re-planned" in r.text
    with db(client).session() as s:
        assert s.get(Setting, "quiet_hours").value == {"start": "22:00", "end": "06:30"}
        assert s.get(Setting, "backup_time").value == "03:30"
    assert "HH:MM" in client.post("/admin/settings", data=dict(form, quiet_start="10pm")).text
