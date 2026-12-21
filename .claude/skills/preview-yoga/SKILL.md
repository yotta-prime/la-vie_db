---
name: preview-yoga
description: Send a preview of the next la-vie yoga session to the user's Telegram without changing anything on the NAS (no slot times, plan ticks, logs or sequence position). Use when the user wants to see a session on their phone now, check the card formatting after a change, or try a different slot.
---

# Preview the next yoga session

Run from the repo root (the PC must reach the NAS share `\\192.168.0.198\docker\lavie`):

```powershell
.\.venv\Scripts\python tools\preview_session.py --dry-run          # print the cards first
.\.venv\Scripts\python tools\preview_session.py                    # send them (slot "morning")
.\.venv\Scripts\python tools\preview_session.py --slot night
```

- It copies the live database (with `-wal`/`-shm`) and `data/content/` to a temp folder, renders the next
  session there exactly as the NAS would, and sends every step as its own message: intro, each warm-up and
  pose, end card. The buttons are shown but inert (tapping says the session no longer exists).
- The bot token and chat ID are read from the NAS secrets file at run time. Never print them or paste them
  into chat. The local `.env` is not used.
- Nothing on the NAS changes. Don't change slot times or ticks for a test; the user asked not to.
- After sending, tell the user how many messages went out, that the real session is one live card, and that
  the preview buttons do nothing.
- For the real, tappable card, a session has to come from the NAS (a ticked slot).
