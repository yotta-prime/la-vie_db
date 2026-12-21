# la-vie: future features and open items (TBD)

The running to-do list between sessions. Newest decisions first; tick items off (or delete them) as they're done.
Design review and the original top-ten: [REVIEW-2026-10.md](REVIEW-2026-10.md).

_Last updated 21 Dec 2026. la-vie is now **yoga only** (sessions through the 15-pose sequence, one live Telegram card);
focus, learning, hobbies, O'Reilly, DailyOM lessons, `/log`, Answers and Trends were removed, and items about them are
gone from this list._

## Next up

### Yoga: first week of use

- **Done 21 Dec**: Movement plan ticked to 31 Dec (morning, evening and night; night from 21 Dec, first live session
  21 Dec 20:30). Three 5-pose sessions a day go through all 15 poses daily; reduce on the Yoga page or untick a
  column if that's too much.
- Card formatting checked on the user's phone (21 Dec) with `tools/preview_session.py` (skill `preview-yoga`):
  sends the next session as separate messages without changing anything on the NAS.
- **Poses per session**: default 5 (about 13–15 min); change on the Yoga page.
- Possible: a "Send a test session" button on the Yoga page for a real, tappable card that isn't logged and
  doesn't move the sequence (the preview's buttons are inert).
- Local `.env`: `TELEGRAM_OWNER_CHAT_ID` holds the bot's name instead of the numeric chat ID; only matters when
  running la-vie on the PC (copy the number from the NAS secrets file).
- **Feedback** after a few sessions on the warm-ups, the order and the card (all in `content/yoga.yaml` / the engine).
- Possible next: a "skip this pose" button; a pose's cues on a separate button when the instructions fill the card
  (Upward Dog; Triangle at Beginner); a simple history page of sessions done, if missed.
- The old `dailyom.yaml` in the NAS data folder is no longer read: delete it, or keep it as a record.

### Nightly backups to Google Drive (TBD: user to set up in DSM)

Copy every nightly database backup, including the 14 already on the NAS, to Google Drive (dbarbour@gmail.com),
keeping all of them there. The NAS keeps its rolling 14 for quick restores.

Approach: Synology **Cloud Sync** (runs on the NAS, so it works with the PC off). Steps (the user signs in to Google;
Claude never handles the password):

1. DSM → **Package Center** → install **Cloud Sync**.
2. Cloud Sync → **+** → **Google Drive** → sign in as dbarbour@gmail.com → review and Allow.
3. Local path `docker/lavie/data/backups` · remote folder e.g. `la-vie backups` · sync direction
   **Upload local changes only** · tick **Don't remove files in the destination folder when they are removed in the
   source folder** (this keeps every backup in Drive) · data encryption **off** (files stay usable from Drive).
4. No schedule (continuous) → **Apply**.

Then Claude: check the 14 files arrived in Drive (Drive connector), check the next 03:00 backup arrives by itself,
and document it in DEPLOY.md.

Open choices: **copy** (recommended) vs **move** (would need a change to la-vie's backup job; a failed upload would
lose a backup); whether the private `data/content/` files (yoga text and pictures) should go to the
same folder (the secrets file should not).

### Small fixes

- Backup filenames use UTC (container has no time zone), so BST backups read `…-020000`. Set the container's time
  zone or name files in UK time.

## Waiting on the user

- Change the DailyOM password (it was pasted into the chat on 20 Oct; the chat export redacts it).
- DSM → Control Panel → Network → General: add a second DNS server (e.g. `1.1.1.1`); the NAS occasionally fails to
  reach GitHub.
- healthchecks.io account and `HEARTBEAT_URL` in the NAS secrets file (top-ten #3, remaining half).
- Hyper Backup / restore drill (top-ten #4): partly covered by the Google Drive copy above; a restore drill is still
  worth doing once.
## Feature backlog (from the top ten, still relevant after v2)

- **#5** Build images in CI (GHCR); the NAS pulls a tag instead of building.
- **#6 remainder:** a calendar heatmap of yoga days.
- **#8** Private calendar feed (ICS) of planned yoga sessions.
- **#9** Adaptive nudges: answer rate by slot and time, with suggested changes.
- **#10** Tighten the trust boundary: tested-branch deploy plus read-only deploy key before making the repo private.
- Honourable mentions: Tailscale remote access, `/undo`, PWA shortcut.
- Dropped with v2: weekly summary, streaks, FSRS flashcards, O'Reilly email importer and Radar summary, DailyOM.
