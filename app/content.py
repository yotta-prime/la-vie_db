"""Load the yoga sequence from content/*.yaml and the private data folder at startup.

File format:

    yoga:
      poses:
        - key                                        # matches a pose across both files
          number?, name?, sanskrit?, hold?, minutes?, warmup?: [text, ...]     # public file
          summary?, levels?: [{level, text}], cues?: [text], image?            # private file

A pose is created the first time its key appears with a name (the public file), in the file's
order. After that every field a file gives is refreshed at each start, except the order and
whether the pose is in the sequence, which the admin Yoga page edits. `image` is a path relative
to the file that names it.

Files in content/ are public (the repo is). The workbook's text and pictures go in the data folder
instead (`<DATA_DIR>/content/`; on the NAS `/volume1/docker/lavie/data/content/`), which is
imported the same way but never committed. Other sections (e.g. an old `routines:` file) are
ignored.
"""

import logging
from pathlib import Path

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import Database
from app.models import YogaPose

log = logging.getLogger(__name__)

CONTENT_DIR = Path(__file__).resolve().parent.parent / "content"
POSE_FIELDS = ("number", "name", "sanskrit", "hold", "minutes", "warmup", "summary", "levels", "cues")


def _yoga(s: Session, data: dict, base: Path, counts: dict) -> None:
    for pose in data.get("poses", []):
        p = s.scalar(select(YogaPose).where(YogaPose.source_key == pose["key"]))
        new = p is None
        if new:
            if not pose.get("name"):
                log.warning("Yoga pose %s isn't in the public content/yoga.yaml; skipped", pose["key"])
                continue
            last = s.scalar(select(func.max(YogaPose.position)))
            p = YogaPose(source_key=pose["key"], name=pose["name"], position=0 if last is None else last + 1)
            s.add(p)
            counts["poses"] += 1
        changed = False
        for field in POSE_FIELDS:
            if field in pose and getattr(p, field) != pose[field]:
                setattr(p, field, pose[field])
                changed = True
        if pose.get("image"):
            image = str((base / pose["image"]).resolve())
            if p.image != image:
                p.image, changed = image, True
        if changed and not new:
            counts["texts"] += 1
        s.flush()


def import_file(db: Database, file: Path) -> dict:
    data = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
    counts = {"poses": 0, "texts": 0}
    if data.get("yoga"):
        with db.session() as s:
            _yoga(s, data["yoga"], file.parent, counts)
    return counts


def import_content(db: Database, *dirs: Path) -> None:
    """Import every *.yaml file in content/ (and any extra folders, e.g. the private one in the
    data folder), public files first. A broken file is logged and skipped, never fatal."""
    for content_dir in dirs or (CONTENT_DIR,):
        if not content_dir.is_dir():
            continue
        for file in sorted(content_dir.glob("*.yaml")):
            try:
                counts = import_file(db, file)
            except Exception:
                log.exception("Content import failed for %s; skipped", file.name)
                continue
            if any(counts.values()):
                log.info("Imported %s: %d yoga poses added, %d refreshed", file.name, counts["poses"], counts["texts"])
