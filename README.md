# la-vie_db

Personal yoga service: Telegram yoga sessions at the times ticked on a monthly plan, working through a 15-pose sequence with a short warm-up before each pose, running in Docker on a Synology NAS. Each session is one Telegram card that changes as you tap, with the workbook's picture and instructions for each pose. (Until December 2026 la-vie also covered focus, learning paths, hobbies and movement courses; those were removed.) What it does: [docs/SPEC.md](docs/SPEC.md). How it's deployed and run: [docs/DEPLOY.md](docs/DEPLOY.md). Design review and recommended improvements: [docs/REVIEW-2026-10.md](docs/REVIEW-2026-10.md). Open items and future features: [docs/FUTURE-FEATURES.md](docs/FUTURE-FEATURES.md).

## Setup

1. **Create the bot**: in Telegram, message `@BotFather`, send `/newbot`, and copy the token.
2. **Configure**: copy `.env.example` to `.env` and set `TELEGRAM_BOT_TOKEN`.
3. **Start** (locally or on the NAS, see below).
4. **Claim the bot**: send `/start` to your bot. It replies with your chat ID, a number. Put it in `.env` as `TELEGRAM_OWNER_CHAT_ID` and restart. After that, the bot only answers you. `/ping` should reply `pong`.

## Admin page

**http://192.168.0.198:8080/admin** (on the NAS; generally `http://<nas-ip>:8080/admin`)

Direct links (home network only):

| Page | Link |
|---|---|
| Today (the day's sessions, the next session) | http://192.168.0.198:8080/admin |
| Plan (Movement plan, month grid) | http://192.168.0.198:8080/admin/movement/plan |
| Yoga (sequence and session settings) | http://192.168.0.198:8080/admin/yoga |
| Settings (quiet hours, backup time) | http://192.168.0.198:8080/admin/settings |
| Health check (no sign-in) | http://192.168.0.198:8080/health |

- **Plan** (`/admin/movement/plan`): a month grid of dates with **Morning / Evening / Night** checkboxes. Tick a slot and that day gets a yoga session in Telegram at the slot's time (06:30 / 18:00 / 20:30 by default); a new month starts with nothing ticked, and an **All** button per column ticks the rest of the month. Past slots turn into coloured dots (done green, partly done yellow, missed or skipped orange) with the month's completion rate. Saving re-plans the rest of today.
- **Yoga** (`/admin/yoga`): **session settings** (poses per session, default 5, or 0 for the whole sequence every time; the instruction level shown first; which pose the next session starts with) and the 15-pose **sequence** in order, each with its picture, warm-up, hold and the beginner / intermediate / advanced instructions. Move poses up or down, or leave some out. The poses of the next session are marked.
- The **Today** page shows the day's sessions, what the next session holds, and can re-plan the rest of the day after a change.
- Reachable from your home network only: keep port 8080 closed on the router.
- Sign in with `ADMIN_PASSWORD` from the NAS secrets file (`/volume1/docker/lavie/secrets/.env`); the admin page stays locked until it's set. Sign-in lasts 30 days per browser. To set or change the password, see [docs/DEPLOY.md](docs/DEPLOY.md) step 7.
- Running locally, it's at http://localhost:8000/admin, using `ADMIN_PASSWORD` from your local `.env`.
- Styling: the "Industry" theme, inlined in `app/admin/templates/base.html`; reference stylesheets in [docs/design/industry](docs/design/industry).

## Content from files

The app loads `content/*.yaml` and then the private `data/content/*.yaml` every time it starts (so after every deploy). The repo is public, so anything in `content/` is published; paid or private material goes only in the NAS data folder (`\\192.168.0.198\docker\lavie\data\content\`), never in git.

- **Yoga sequence.** `content/yoga.yaml` (public) lists the 15 basic poses of the yoga workbook (`docs/DF_workbook_Final_en-GB.pdf`, kept locally) in the suggested daily order, with an original three-move **warm-up** before each pose, the hold and the minutes. The workbook's own text and pictures (summary, beginner / intermediate / advanced instructions, cues, illustration) are copyrighted, so they go in the private `data/content/yoga_poses.yaml` plus `data/content/yoga/*.png`, made from the PDF by `tools/yoga_to_yaml.py` (needs PyMuPDF; the PDF itself is git-ignored). Re-importing refreshes a pose's text from the files but keeps the order and the in/out choices made on the admin Yoga page. Without the private file, sessions still give the warm-ups and holds.
- The old DailyOM lesson file in the data folder (`dailyom.yaml`) is no longer read and can be deleted.

## Telegram commands

`/status` (what's left today, pauses, where the next session starts) · `/pause [duration]` · `/resume` · `/health` (version and connection check) · `/help` · `/ping`

**A session** arrives as one card with the first pose's picture, the list of poses and **▶ Start** / **Not today**. The same card then changes as you tap: each pose's **warm-up**, then the **pose** (its picture, hold, the instructions at your level and its cues), with **◀ Back** / **Next ▶**, **Beginner / Intermediate / Advanced** buttons (your choice is remembered) and **Stop here**. **✓ Finished** after the last pose, or Stop here at any point, logs how many poses you did; the next session carries on from there.

The bot also sends **"la-vie started, version …"** whenever it starts, e.g. after each deploy.

**Preview on your phone** without changing anything on the NAS: `.\.venv\Scripts\python tools\preview_session.py` (`--slot night`, `--dry-run`) sends the next session to Telegram as separate messages, one per step, with inert buttons. It reads the bot token from the NAS secrets file; Claude Code runs it via the `preview-yoga` skill.

## Run locally

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements-dev.txt
.\.venv\Scripts\uvicorn app.main:app --reload
.\.venv\Scripts\pytest
```

Health check: http://localhost:8000/health

The tests ignore your local `.env`. GitHub runs them on every push (`.github/workflows/test.yml`), and the NAS deploys a commit only after they pass.

**Dependencies**: list top-level packages in `requirements.in`; `requirements.txt` holds the exact versions the image installs. After changing `requirements.in`, regenerate it:

```powershell
.\.venv\Scripts\python -m pip install uv
.\.venv\Scripts\python -m uv pip compile requirements.in --universal --python-version 3.12 -o requirements.txt
```

Dependabot opens monthly pull requests for Python packages, the base image and GitHub Actions; CI tests each one before you merge.

## Working sessions with Claude Code

Each working session ends with a close-out: docs brought up to date, the chat history exported to [docs/chat-history](docs/chat-history) by `tools/export_chat.py` (secrets redacted), committed and pushed, and the NAS checked to be running the same commit. The steps are in [CLAUDE.md](CLAUDE.md); type `/close-out` to run them. If a session ends without one (timed out or closed), the next session finishes it first.

## Deploy on Synology

The NAS pulls `main` from GitHub every 15 minutes and redeploys on changes once GitHub's tests have passed (failures are sent to Telegram); secrets live outside the repo, readable only by root. `http://192.168.0.198:8080/health` shows the deployed commit (`version`) and whether the bot is talking to Telegram (`polling`, `last_poll_seconds_ago`). Full steps, monitoring and troubleshooting: [docs/DEPLOY.md](docs/DEPLOY.md).
