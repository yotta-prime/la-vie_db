"""Tests never read a local .env: only what each test sets (or the defaults) applies."""

from datetime import date, timedelta
from pathlib import Path

import yaml

from app.config import Settings, get_settings

Settings.model_config["env_file"] = None
get_settings.cache_clear()


def tick_mornings(db, first=date(2026, 1, 1), last=date(2027, 12, 31)) -> None:
    """Plan the morning movement slot on every day in range."""
    from app.models import MovementPlan

    with db.session() as s:
        d = first
        while d <= last:
            s.add(MovementPlan(day=d, slot="morning"))
            d += timedelta(days=1)


POSES = [("p-seated", 1, "Easy Seated Pose"), ("p-mountain", 2, "Mountain Pose"), ("p-corpse", 15, "Corpse Pose")]


def yoga_files(folder: Path, private: bool = True, level_text: str = "Sit tall and breathe.") -> list[Path]:
    """A small yoga sequence as content files: the public part (names, warm-ups, holds) and, if
    asked, the private part (instructions, cues, pictures) with real picture files."""
    folder.mkdir(parents=True, exist_ok=True)
    public = {"yoga": {"poses": [
        {"key": k, "number": n, "name": name, "sanskrit": f"{name} (Sanskrit)", "hold": "5 breaths", "minutes": 2,
         "warmup": [f"Warm-up A for {name}", f"Warm-up B for {name}"]} for k, n, name in POSES]}}
    files = [folder / "yoga.yaml"]
    files[0].write_text(yaml.safe_dump(public), encoding="utf-8")
    if private:
        (folder / "yoga").mkdir(exist_ok=True)
        poses = []
        for k, n, name in POSES:
            (folder / "yoga" / f"{n:02d}.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            poses.append({"key": k, "summary": f"About {name}.", "image": f"yoga/{n:02d}.png", "cues": ["Relax your jaw"],
                          "levels": [{"level": "Beginner", "text": level_text},
                                     {"level": "Intermediate", "text": "Lengthen more."},
                                     {"level": "Advanced", "text": "Hold longer."}]})
        files.append(folder / "yoga_poses.yaml")
        files[1].write_text(yaml.safe_dump({"yoga": {"poses": poses}}), encoding="utf-8")
    return files


def load_yoga(db, folder: Path, **kw) -> None:
    from app.content import import_file

    for f in yoga_files(folder, **kw):
        import_file(db, f)
