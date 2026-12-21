"""Which poses a yoga session offers.

The sequence is the active poses in the order set on the admin Yoga page. With a number of
poses per session, each session takes the next poses, carrying on after the last pose done in
an earlier session (setting `yoga_next`, the id of the pose to start from) and wrapping round
to the start. With 0, every session is the whole sequence.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Setting, YogaPose


def yoga_sequence(s: Session) -> list[YogaPose]:
    """The poses of the sequence, in order."""
    return list(s.scalars(select(YogaPose).where(YogaPose.active).order_by(YogaPose.position, YogaPose.id)))


def _start(seq: list[YogaPose], s: Session) -> int:
    row = s.get(Setting, "yoga_next")
    ids = [p.id for p in seq]
    return ids.index(row.value) if row and row.value in ids else 0


def session_poses(s: Session, per_session: int) -> list[YogaPose]:
    seq = yoga_sequence(s)
    if per_session <= 0 or per_session >= len(seq):
        return seq
    start = _start(seq, s)
    return [seq[(start + i) % len(seq)] for i in range(per_session)]


def next_start(s: Session) -> YogaPose | None:
    seq = yoga_sequence(s)
    return seq[_start(seq, s)] if seq else None


def set_next_start(s: Session, pose_id: int | None) -> None:
    row = s.get(Setting, "yoga_next")
    if row:
        row.value = pose_id
    else:
        s.add(Setting(key="yoga_next", value=pose_id))


def advance(s: Session, done: list[int]) -> None:
    """After a session: the next one starts after the last pose done (none done: unchanged)."""
    seq = yoga_sequence(s)
    ids = [p.id for p in seq]
    if not done or done[-1] not in ids:
        return
    set_next_start(s, ids[(ids.index(done[-1]) + 1) % len(ids)])
