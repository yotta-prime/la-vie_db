# la-vie: yoga service spec

First captured from the requirements interview, 2026-10-04 (v1: movement, focus, learning paths, hobbies). **Rewritten 2026-12-21 for v2: yoga only**; see *History* at the end. **Implementation status** at the end lists what's built.

## Overview

A personal service on a Synology NAS that sends a **yoga session** to Telegram at the times you tick on a monthly plan. Sessions work through a 15-pose sequence, a short warm-up before each pose, and carry on where the last session stopped. Each session is **one Telegram card** that changes as you tap, with the workbook's picture and instructions for each pose. Everything is rule-based (no AI). Configuration is edited on a small web admin page on the home network.

## Architecture

| Part | Choice |
|---|---|
| Host | Synology DS220+ (x86), Container Manager (Docker) |
| Backend | Python: FastAPI + APScheduler in one container |
| Storage | SQLite on a mounted NAS volume |
| Messaging | Telegram bot, long polling (no inbound ports needed) |
| Admin UI | Server-rendered pages from the same FastAPI app, LAN only |
| AI | None: fixed rules and templates |

## Movement plan (when sessions come)

- Three daily slots, **morning / evening / night** (default 06:30 / 18:00 / 20:30, setting `movement_slots`), ticked per date on a month grid (`/admin/movement/plan`). Only ticked slots get a session; a new month starts unticked (a new install ticks the mornings to the end of the current month, once).
- Past slots show their outcome (done green, partly yellow, skipped or missed orange; red is kept for time-bound items, not yet grey) and the month's completion rate. Saving re-plans the rest of today. Table `movement_plan` (day, slot). Code: `app/movement_plan.py`.
- **Quiet hours** (default 21:00–06:00): nothing is sent inside them. A session not sent within 30 minutes of its time expires (shows as missed).

## The yoga sequence

- **Source**: the 15 basic poses of the yoga workbook (`docs/DF_workbook_Final_en-GB.pdf`, git-ignored). Suggested order, building from seated to standing and back down:
  Easy Seated (1) → Mountain (2) → Forward Fold (3) → Low and High Lunge (5) → High Plank (6) → Low Plank (7) → Cobra (8) → Upward Dog (9) → Downward Dog (4) → Warrior 1 and 2 (11) → Side Angle (10) → Triangle (12) → Revolved Triangle (13) → Staff (14) → Corpse (15). (Workbook numbers in brackets.)
- **Warm-ups**: before each pose, three short moves that prepare the body parts that pose uses (e.g. wrist circles and cat-cow before the planks). Original to la-vie, in the public `content/yoga.yaml` with each pose's hold and minutes.
- **Workbook text and pictures** (copyrighted): summary, **beginner / intermediate / advanced** instructions, cues and the illustration, in the private `data/content/yoga_poses.yaml` plus `data/content/yoga/*.png` on the NAS. Built from the PDF by `tools/yoga_to_yaml.py` (PyMuPDF): text by font and position per page half, pictures rendered at 150 dpi with the body text removed and the labels kept. Without the private file, sessions still give the warm-ups and holds.
- Table `yoga_pose` (source_key, number, name, sanskrit, summary, levels, cues, image, warmup, hold, minutes, position, active). Code: `app/content.py`, `app/selection.py`.

## Sessions

- **Poses per session** (admin Yoga page; default 5, setting `yoga.poses_per_session`): each session takes the next poses of the sequence, carrying on after the last pose done in the previous session (setting `yoga_next`) and wrapping round to the start. Stopping part way carries on from the next pose; Not today doesn't move on. **0** = the whole sequence every time.
- The admin Yoga page can also set where the next session starts, reorder the sequence (↑ ↓) and leave poses out.
- **Level** (setting `yoga.level`, default Beginner): the instructions shown first. The level buttons in Telegram switch it and it's remembered for later poses and sessions. A pose the workbook writes for fewer levels ("Intermediate & Advanced", "All levels") shows that text whatever the level, without level buttons.

## In Telegram: one live card

A session is a single message, edited in place as you tap (`editMessageMedia` / `editMessageCaption`), so the chat holds one card per session:

1. **Intro**: the first pose's picture; the list of poses, the time estimate (each pose's minutes plus a minute of warm-up) and the level. **▶ Start** / **Not today**.
2. **Warm-up** for each pose (`Step k of 2N · Warm-up i/N · before <pose>`): the three moves, with the picture of the pose it prepares for. **◀ Back** / **Next: <pose> ▶**.
3. **Pose**: its picture; name and Sanskrit name, hold, the instructions at the current level, cues. **Beginner / Intermediate / Advanced** (✓ on the current one), **◀ Back** / **Next: warm-up ▶** (or **✓ Finished** after the last pose).
4. **Stop here** on every step. A double tap can't skip a step; Back is free.
5. **End**: the card keeps its last picture and says what was logged and which pose the next session starts with; no buttons.

The card is a photo caption, so it is kept within Telegram's 1,024 visible characters: the instructions get the room first; a pose's cues are left out when the instructions need the space (Upward Dog; Triangle at Beginner); nothing in the workbook text is cut today. If the private pictures are missing, the card is a plain text message.

**Logging**: Finished = done ("Yoga: 5 of 5 poses"); Stop here = partly done with the number of poses reached (skipped if none); Not today = skipped. The Movement plan shows these as its coloured dots.

## Telegram controls

- `/status`: what's left today, pauses, and where the next session starts. `/pause [duration]` and `/resume`. `/health`: version and connection check. `/help`, `/ping`. Other text gets a pointer to the buttons.
- On every start the bot sends **"la-vie started, version …"**. The bot only answers the owner's chat ID.

## Reliability and monitoring

- **`/health`** (HTTP, LAN): `status`, deployed `version` (commit), `polling`, `last_poll_seconds_ago`, scheduled jobs. **503 "stale"** after 2 minutes without a successful Telegram poll; Docker's health check then marks the container unhealthy.
- **Watchdog**: after 10 minutes without a successful poll, the app restarts itself.
- **Outside heartbeat** (optional, `HEARTBEAT_URL`): a check-in every minute while polling is healthy.
- **Deploys**: the NAS pulls `main` every 15 minutes and deploys commits whose CI passed. Schema changes back up the database first (`lavie.db.pre-v<N>.bak`).
- **Backups**: nightly SQLite online backup at 03:00 to `backups/`, keeping 14.

## Admin page (LAN only)

At **http://192.168.0.198:8080/admin**, protected by `ADMIN_PASSWORD`, "Industry" theme, checked against WCAG 2.2 AA. Pages: **Today** (the day's sessions, the next session, re-plan), **Plan** (Movement plan), **Yoga** (session settings and the sequence), **Settings** (quiet hours, backup time).

## Data model

`yoga_pose`, `movement_plan` (day, slot), `prompt` (kind `routine`; payload: slot, the session's pose ids, the step shown, the furthest step reached, the picture on the card), `log_entry` (outcome, label "Yoga: n of N poses"), `pause`, `setting`, `schema_version` (currently **6**: v1 courses/projects, v2 source keys, v3 live-event fields, v4 event time, v5 course lessons as routines, v6 yoga only).

## History

- **v1 (Oct 2026)**: four areas: movement (own routines, DailyOM course lessons, desk-break micro-moves, streaks), focus (morning intention, distraction check-ins, evening rating, `/focus` timer), learning paths and courses (incl. O'Reilly live events, `/oreilly`), hobbies with projects and dependencies, weekly summary, `/log`, Answers and Trends pages.
- **v2 (21 Dec 2026)**: yoga only. Schema v6 removed the focus, learning and hobby data, the desk breaks, the movement routines and DailyOM lessons, and `/log` entries; the Movement plan and its answered prompts stay. The database before the change is kept as `lavie.db.pre-v6.bak` on the NAS, and in the nightly backups for two weeks. The Telegram design (one live card vs a message per step) was chosen on a mock-up canvas.

## Implementation status (2026-12-21)

| Feature | Status |
|---|---|
| Movement plan: month grid of morning/evening/night slots, outcomes and completion rate | Built |
| Yoga sequence: 15 poses, original warm-ups (public), workbook text and pictures (private) | Built |
| Sessions through the sequence, poses per session, level, next start: admin Yoga page | Built |
| One live card in Telegram (picture, Back/Next, level buttons, Stop, Finished) | Built |
| Pause, quiet hours, `/status`, `/health` | Built |
| Watchdog, `/health` stale detection, startup message | Built |
| Outside heartbeat (healthchecks.io) | Built; not yet configured on the NAS |
| CI: tests on every push; NAS deploys only passing commits; Telegram alerts for failed tests/deploys | Built |
| Reproducible builds: exact dependency versions, base image pinned by digest, Dependabot | Built |
| Admin site checked against WCAG 2.2 AA (20 Oct) | Done (Yoga page added since: alt text, labelled fields) |
