"""Content files: the public yoga sequence (content/yoga.yaml) and the private pose text and pictures."""

from pathlib import Path

import pytest
import yaml
from sqlalchemy import select

from app.content import import_content, import_file
from app.db import Database
from app.models import YogaPose
from tests.conftest import yoga_files

CONTENT = Path(__file__).parent.parent / "content"


@pytest.fixture
def db(tmp_path):
    d = Database(f"sqlite:///{tmp_path / 'test.db'}")
    d.create_all()
    yield d
    d.engine.dispose()


def poses(db):
    with db.session() as s:
        return s.scalars(select(YogaPose).order_by(YogaPose.position)).all()


def test_public_sequence_has_the_15_workbook_poses_with_warmups(db):
    data = yaml.safe_load((CONTENT / "yoga.yaml").read_text(encoding="utf-8"))
    entries = data["yoga"]["poses"]
    assert sorted(p["number"] for p in entries) == list(range(1, 16))
    assert len({p["key"] for p in entries}) == 15
    for p in entries:
        assert p["name"] and p["hold"] and p["minutes"] >= 1 and len(p["warmup"]) >= 2, p["key"]
        assert not {"summary", "levels", "cues", "image"} & set(p), "workbook text belongs in the private file"
    assert import_file(db, CONTENT / "yoga.yaml")["poses"] == 15
    assert [p.number for p in poses(db)] == [p["number"] for p in entries]


def test_private_file_adds_text_and_pictures_and_reimport_keeps_admin_order(db, tmp_path):
    public, private = yoga_files(tmp_path / "c")
    assert import_file(db, public)["poses"] == 3
    assert import_file(db, private)["texts"] == 3
    seated = poses(db)[0]
    assert seated.levels[0] == {"level": "Beginner", "text": "Sit tall and breathe."}
    assert seated.cues == ["Relax your jaw"] and seated.summary == "About Easy Seated Pose."
    assert Path(seated.image).is_absolute() and Path(seated.image).is_file()

    with db.session() as s:  # edited in the admin page
        rows = s.scalars(select(YogaPose).order_by(YogaPose.position)).all()
        rows[0].position, rows[2].position = 2, 0
        rows[1].active = False
    assert import_file(db, public) == {"poses": 0, "texts": 0}
    assert import_file(db, private)["texts"] == 0
    assert [p.name for p in poses(db)] == ["Corpse Pose", "Mountain Pose", "Easy Seated Pose"]
    assert not poses(db)[1].active


def test_old_course_lesson_files_are_ignored(db, tmp_path):
    f = tmp_path / "dailyom.yaml"
    f.write_text(yaml.safe_dump({"routines": [{"key": "c1", "name": "Hips", "lessons": [{"key": "l1", "title": "x"}]}]}))
    assert import_file(db, f) == {"poses": 0, "texts": 0}


def test_private_entry_without_a_public_one_is_skipped(db, tmp_path):
    folder = tmp_path / "c"
    folder.mkdir()
    (folder / "yoga_poses.yaml").write_text(yaml.safe_dump({"yoga": {"poses": [{"key": "nope", "summary": "x"}]}}))
    import_file(db, folder / "yoga_poses.yaml")
    assert poses(db) == []


def test_import_content_reads_public_then_private_folder(db, tmp_path):
    public, private = yoga_files(tmp_path / "data")
    (tmp_path / "pub").mkdir()
    public.rename(tmp_path / "pub" / "yoga.yaml")
    import_content(db, tmp_path / "pub", tmp_path / "data", tmp_path / "missing")
    (seated, *_), = [poses(db)]
    assert len(poses(db)) == 3 and seated.levels and Path(seated.image).is_file()
