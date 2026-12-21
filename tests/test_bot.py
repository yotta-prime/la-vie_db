import asyncio
from types import SimpleNamespace

from app import bot as bot_module
from app.bot import POLL_RESTART_SECONDS, POLL_STALE_SECONDS, Bot, _PollRequest
from app.config import Settings


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def running_bot(monkeypatch, polling=True):
    clock = Clock()
    monkeypatch.setattr(bot_module.time, "monotonic", clock)
    bot = Bot(Settings(telegram_bot_token="x"))
    bot.app = SimpleNamespace(updater=SimpleNamespace(running=polling))
    bot._polled()
    return bot, clock


def test_not_running_is_never_stale_or_restarted():
    bot = Bot(Settings(telegram_bot_token=""))
    restarts = []
    bot.check_polling(lambda: restarts.append(1))
    assert bot.seconds_since_poll() is None and not bot.stale and not restarts


def test_stale_then_restart_when_polls_stop(monkeypatch):
    bot, clock = running_bot(monkeypatch)
    restarts = []

    clock.now += POLL_STALE_SECONDS - 1
    assert not bot.stale

    clock.now += 2
    assert bot.stale
    bot.check_polling(lambda: restarts.append(1))
    assert not restarts  # stale is reported first; restart waits longer

    clock.now += POLL_RESTART_SECONDS
    bot.check_polling(lambda: restarts.append(1))
    assert restarts == [1]


def test_successful_poll_resets_the_clock(monkeypatch):
    bot, clock = running_bot(monkeypatch)
    clock.now += POLL_RESTART_SECONDS + 1
    bot._polled()
    restarts = []
    bot.check_polling(lambda: restarts.append(1))
    assert bot.seconds_since_poll() == 0 and not bot.stale and not restarts


def test_restart_sooner_when_updater_has_stopped(monkeypatch):
    bot, clock = running_bot(monkeypatch, polling=False)
    restarts = []
    clock.now += POLL_STALE_SECONDS + 1
    assert bot.stale
    bot.check_polling(lambda: restarts.append(1))
    assert restarts == [1]


def test_poll_request_records_only_successful_answers(monkeypatch):
    calls = []
    req = _PollRequest(lambda: calls.append(1))
    answers = iter([(200, b"{}"), (409, b"{}"), (200, b"{}")])

    async def fake(self, *args, **kwargs):
        return next(answers)

    monkeypatch.setattr(bot_module.HTTPXRequest, "do_request", fake)
    for _ in range(3):
        asyncio.run(req.do_request("url", "POST"))
    assert calls == [1, 1]


def test_health_text(monkeypatch):
    monkeypatch.setenv("APP_VERSION", "abc1234")
    bot, clock = running_bot(monkeypatch)
    clock.now += 3
    assert bot.health_text() == "<b>ok</b>\nversion: <code>abc1234</code>\npolling: yes\nlast poll: 3s ago"
    clock.now += POLL_STALE_SECONDS
    assert bot.health_text().startswith("<b>stale</b>")


def test_announce_start_sends_version_and_survives_failure(monkeypatch):
    monkeypatch.setenv("APP_VERSION", "abc1234")
    bot = Bot(Settings(telegram_bot_token="x", telegram_owner_chat_id=5))
    sent = []

    async def ok(msg):
        sent.append(msg)

    async def broken(msg):
        raise RuntimeError("network down")

    bot.send = ok
    asyncio.run(bot.announce_start())
    assert sent == ["la-vie started, version <code>abc1234</code>"]

    bot.send = broken
    asyncio.run(bot.announce_start())  # logged, not raised


def test_send_photo_and_fallback_to_text(tmp_path):
    from app.engine import Outgoing

    calls = []

    class FakeTelegram:
        async def send_photo(self, chat, photo, caption, parse_mode, reply_markup):
            calls.append(("photo", caption, photo.read()))
            return SimpleNamespace(message_id=1)

        async def send_message(self, chat, text, parse_mode, reply_markup):
            calls.append(("text", text))
            return SimpleNamespace(message_id=2)

    bot = Bot(Settings(telegram_bot_token="x", telegram_owner_chat_id=5))
    bot.app = SimpleNamespace(bot=FakeTelegram())
    pic = tmp_path / "pose.png"
    pic.write_bytes(b"png")
    assert asyncio.run(bot.send(Outgoing("Mountain", photo=str(pic)))) == 1
    assert asyncio.run(bot.send(Outgoing("Missing", photo=str(tmp_path / "gone.png")))) == 2  # text instead
    assert asyncio.run(bot.send("plain")) == 2
    assert calls == [("photo", "Mountain", b"png"), ("text", "Missing"), ("text", "plain")]


def test_edit_card_swaps_picture_caption_or_text(tmp_path):
    from app.engine import Button, Outgoing

    calls = []

    class Query:
        def __init__(self, photo):
            self.message = SimpleNamespace(photo=photo)

        async def edit_message_media(self, media, reply_markup):
            calls.append(("media", media.caption, media.media is not None, len(reply_markup.inline_keyboard)))

        async def edit_message_caption(self, caption, parse_mode, reply_markup):
            calls.append(("caption", caption))

        async def edit_message_text(self, text, parse_mode, reply_markup):
            calls.append(("text", text))

    bot = Bot(Settings(telegram_bot_token="x", telegram_owner_chat_id=5))
    pic = tmp_path / "pose.png"
    pic.write_bytes(b"\x89PNG\r\n\x1a\n")
    card = Outgoing("Mountain", [[Button("Next", "p:1:y2")]], photo=str(pic))
    asyncio.run(bot.edit_card(Query(photo=[1]), card))
    asyncio.run(bot.edit_card(Query(photo=[1]), Outgoing("Same picture")))
    asyncio.run(bot.edit_card(Query(photo=[1]), Outgoing("Picture gone", photo=str(tmp_path / "gone.png"))))
    asyncio.run(bot.edit_card(Query(photo=None), Outgoing("Text card")))
    assert calls == [("media", "Mountain", True, 1), ("caption", "Same picture"), ("caption", "Picture gone"),
                     ("text", "Text card")]


def test_heartbeat_ping(monkeypatch):
    import httpx

    from app import heartbeat

    calls = []

    def fake_get(url, timeout):
        calls.append(url)
        if "down" in url:
            raise httpx.ConnectError("no route")
        return httpx.Response(200, request=httpx.Request("GET", url))

    monkeypatch.setattr(heartbeat.httpx, "get", fake_get)
    heartbeat.ping("")  # not configured: nothing sent
    heartbeat.ping("https://hc-ping.com/abc")
    heartbeat.ping("https://down.example/abc")  # logged, not raised
    assert calls == ["https://hc-ping.com/abc", "https://down.example/abc"]
