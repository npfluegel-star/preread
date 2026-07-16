"""The reviewer's pass through a document, and the gate at the end of it.

The gate is the forcing function the whole tool rests on. If a reviewer could
submit while leaving blocks untouched, "unflagged" would go back to meaning
either "I read it and it's fine" or "I skimmed it at 11pm" — and the meeting
could no longer safely skip anything, which is the entire point.

So: every block gets an explicit Pass or Flag, and submit refuses until they all
do.
"""

from . import store
from .model import BLOCKING, FLAG, NIT, PASS


class Incomplete(Exception):
    """Submit attempted with blocks still unjudged."""

    def __init__(self, untouched):
        self.untouched = list(untouched)
        count = len(self.untouched)
        super().__init__(
            f"{count} block{'' if count == 1 else 's'} still need a verdict: "
            + ", ".join(str(b["ordinal"] + 1) for b in self.untouched)
        )


class InvalidVerdict(Exception):
    """A verdict that doesn't mean anything the rule can act on."""


def judge(db, reviewer_id: int, block_id: int, kind: str, severity=None, body="") -> int:
    """Record this reviewer's verdict on one block. Replaces any earlier one."""
    body = body.strip()
    if kind == PASS:
        if severity is not None:
            raise InvalidVerdict("a pass has no severity")
        return store.record_verdict(db, reviewer_id, block_id, PASS, None, "")
    if kind != FLAG:
        raise InvalidVerdict(f"a verdict is {PASS} or {FLAG}, not {kind!r}")
    if severity not in (BLOCKING, NIT):
        raise InvalidVerdict(f"a flag is {BLOCKING} or {NIT}, not {severity!r}")
    if not body:
        # The author has to be able to respond to it, and the room has to be able
        # to discuss it. A flag with no words is neither.
        raise InvalidVerdict("a flag needs to say what's wrong")
    return store.record_verdict(db, reviewer_id, block_id, FLAG, severity, body)


def progress(db, reviewer_id: int) -> tuple[int, int]:
    """(judged, total) for this reviewer."""
    untouched = len(store.my_untouched_blocks(db, reviewer_id))
    reviewer = db.execute("SELECT doc_id FROM reviewer WHERE id = ?", (reviewer_id,)).fetchone()
    total = len(store.blocks(db, reviewer["doc_id"]))
    return total - untouched, total


def next_block(db, reviewer_id: int):
    """The next block awaiting a verdict, or None when the pass is complete."""
    untouched = store.my_untouched_blocks(db, reviewer_id)
    return untouched[0] if untouched else None


def can_submit(db, reviewer_id: int) -> bool:
    return not store.my_untouched_blocks(db, reviewer_id)


def submit(db, reviewer_id: int) -> None:
    """Close this reviewer's pass. Refuses while any block is unjudged."""
    untouched = store.my_untouched_blocks(db, reviewer_id)
    if untouched:
        raise Incomplete(untouched)
    store.submit_review(db, reviewer_id)
