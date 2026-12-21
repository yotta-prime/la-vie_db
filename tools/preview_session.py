"""Send a preview of the next yoga session to your Telegram, without changing anything on the NAS.

Copies the live database (with its WAL) and the private content from the NAS share to a temporary
folder, renders the next session there exactly as the NAS would (same sequence position, poses per
session and level), and sends every step as its own message: the intro, each warm-up and pose, and
the end card. The buttons are shown but do nothing (tapping says the session no longer exists).

The bot token and chat ID are read at run time from the NAS secrets file and never printed.

    .\\.venv\\Scripts\\python tools\\preview_session.py            # next session, slot "morning"
    .\\.venv\\Scripts\\python tools\\preview_session.py --slot night
    .\\.venv\\Scripts\\python tools\\preview_session.py --dry-run  # print the cards, send nothing
"""

import argparse
import asyncio
import logging
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAS = Path(r"\\192.168.0.198\docker\lavie")


def render(data_dir: Path, slot: str, tz: str) -> list:
    os.environ.update(DATA_DIR=str(data_dir), TELEGRAM_BOT_TOKEN="", TIMEZONE=tz)
    os.chdir(data_dir)
    sys.path.insert(0, str(ROOT))
    logging.disable(logging.WARNING)
    from fastapi.testclient import TestClient

    from app.config import get_settings
    get_settings.cache_clear()
    from app.main import app
    from app.models import Area, Prompt

    cards = []
    with TestClient(app):
        eng, db = app.state.engine, app.state.db
        now = datetime.now(timezone.utc)
        with db.session() as s:
            p = Prompt(area=Area.MOVEMENT, kind="routine", scheduled_for=now, payload={"slot": slot})
            s.add(p)
            s.flush()
            pid = p.id
        intro = next(card for i, card in eng.due(now) if i == pid)
        cards.append(intro)
        with db.session() as s:
            steps = 2 * len(s.get(Prompt, pid).payload.get("poses", []))
        photo = intro.photo
        for step in range(1, steps + 1):
            card = eng.handle_action(pid, f"y{step}", now).edit
            photo = card.photo or photo  # the live card keeps its picture until it changes
            card.photo = photo
            cards.append(card)
        end = eng.handle_action(pid, "done", now).edit
        end.photo = None
        cards.append(end)
    return cards


async def send(cards: list, token: str, chat: int) -> None:
    from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup
    from telegram.constants import ParseMode

    def keyboard(card):
        if not card.buttons:
            return None
        return InlineKeyboardMarkup([[InlineKeyboardButton(b.label, callback_data="p:0:preview")
                                      for b in row] for row in card.buttons])

    async with Bot(token) as bot:
        await bot.send_message(chat, (
            f"<b>PREVIEW</b> of the next yoga session ({len(cards)} messages). The real session is ONE "
            "card that changes as you tap; here each step is a separate message. Buttons here do nothing."),
            parse_mode=ParseMode.HTML)
        for card in cards:
            if card.photo:
                with open(card.photo, "rb") as f:
                    await bot.send_photo(chat, f, caption=card.text, parse_mode=ParseMode.HTML,
                                         reply_markup=keyboard(card))
            else:
                await bot.send_message(chat, card.text, parse_mode=ParseMode.HTML, reply_markup=keyboard(card))
            await asyncio.sleep(0.5)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--slot", default="morning", choices=["morning", "evening", "night"])
    ap.add_argument("--nas", type=Path, default=NAS, help="the NAS lavie folder (default: the share)")
    ap.add_argument("--dry-run", action="store_true", help="print the cards instead of sending them")
    args = ap.parse_args()

    from dotenv import dotenv_values
    secrets = dotenv_values(args.nas / "secrets" / ".env")
    tmp = Path(tempfile.mkdtemp(prefix="lavie-preview-"))
    try:
        for name in ("lavie.db", "lavie.db-wal", "lavie.db-shm"):
            if (args.nas / "data" / name).exists():
                shutil.copy2(args.nas / "data" / name, tmp / name)
        shutil.copytree(args.nas / "data" / "content", tmp / "content")
        cards = render(tmp, args.slot, secrets.get("TIMEZONE") or "Europe/London")
        if args.dry_run:
            for card in cards:
                print("=" * 60, Path(card.photo).name if card.photo else "(no picture)")
                print(card.text)
            return
        asyncio.run(send(cards, secrets["TELEGRAM_BOT_TOKEN"], int(secrets["TELEGRAM_OWNER_CHAT_ID"])))
        print(f"Sent {len(cards) + 1} messages.")
    finally:
        os.chdir(ROOT)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
