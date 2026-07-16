"""The async resolution loop, and the agenda it feeds.

This is the tier that makes the whole thing worth doing: flags go privately to
the author, most get cleared 1:1, and only what survives reaches the room. The
meeting stops being the venue and becomes the escalation tier.

The one rule that keeps it honest: the author never holds the only key. Handing
the person with the most incentive to bury an inconvenient flag sole authority to
close it would quietly recreate the problem. So `respond` records the author's
reply and clears nothing; only the flagger's `accept` resolves a flag.
"""

import time

from . import store
from .escalate import agenda
from .model import BLOCKING, NIT, AgendaItem


class NotYours(Exception):
    """An action attempted against a flag on someone else's document."""


def author_inbox(db, doc_id: int) -> dict[str, list]:
    """The author's private view: blockers to work through, nits to just fix.

    Split because they demand different things. A blocker needs a conversation
    and the flagger's acceptance; a nit needs a keystroke and no reply at all.
    """
    flags = store.flags_for_author(db, doc_id)
    return {
        "blocking": [f for f in flags if f["severity"] == BLOCKING and f["accepted"] != 1],
        "resolved": [f for f in flags if f["severity"] == BLOCKING and f["accepted"] == 1],
        "nits": [f for f in flags if f["severity"] == NIT],
    }


def respond(db, doc_id: int, verdict_id: int, body: str) -> None:
    """Record the author's reply. Deliberately does not resolve the flag."""
    body = body.strip()
    if not body:
        raise ValueError("a response needs to say something")
    if not _belongs_to(db, verdict_id, doc_id):
        raise NotYours(f"flag {verdict_id} is not on document {doc_id}")
    store.respond(db, verdict_id, body)


def accept(db, reviewer_id: int, verdict_id: int, accepted: bool) -> None:
    """The flagger's second key. Rejecting escalates the block immediately."""
    store.accept(db, reviewer_id, verdict_id, accepted)


def current_agenda(db, doc_id: int, now: float | None = None) -> list[AgendaItem]:
    """What earns the room's time, recomputed from the record every single time.

    Never cached or stored: one source of truth, so an agenda can't go stale
    behind a late acceptance.
    """
    row = store.doc(db, doc_id)
    if row is None:
        raise NotYours(f"no document {doc_id}")
    verdicts, responses, acceptances = store.review_record(db, doc_id)
    return agenda(
        verdicts,
        responses,
        acceptances,
        now=time.time() if now is None else now,
        deadline=row["deadline"],
    )


def agenda_view(db, doc_id: int, now: float | None = None) -> list[dict]:
    """The agenda with its blocks attached, ready to render.

    Flaggers are named here and only here: private while resolving, owned in the
    room. If a block reached the agenda, the people who put it there speak to it.
    """
    by_id = {row["id"]: row for row in store.blocks(db, doc_id)}
    view = []
    for item in current_agenda(db, doc_id, now):
        block = by_id[item.block_id]
        view.append(
            {
                "ordinal": block["ordinal"],
                "title": block["title"],
                "kind": block["kind"],
                "content": block["content"],
                "reason": item.reason,
                "flaggers": list(item.flaggers),
                "concerns": _concerns(db, item.block_id),
            }
        )
    return view


def skipped_blocks(db, doc_id: int, now: float | None = None) -> list:
    """Everything the meeting doesn't have to touch. The actual product."""
    escalated = {item.block_id for item in current_agenda(db, doc_id, now)}
    return [row for row in store.blocks(db, doc_id) if row["id"] not in escalated]


def _concerns(db, block_id: int) -> list[dict]:
    """The unresolved blocking flags behind an agenda item, in the flaggers' words."""
    rows = db.execute(
        "SELECT v.body, r.name,"
        "  (SELECT accepted FROM acceptance WHERE verdict_id = v.id"
        "     ORDER BY created_at DESC LIMIT 1) AS accepted,"
        "  (SELECT body FROM response WHERE verdict_id = v.id"
        "     ORDER BY created_at DESC LIMIT 1) AS response"
        " FROM verdict v JOIN reviewer r ON r.id = v.reviewer_id"
        " WHERE v.block_id = ? AND v.kind = 'flag' AND v.severity = ?"
        " ORDER BY r.name",
        (block_id, BLOCKING),
    ).fetchall()
    return [
        {"name": r["name"], "body": r["body"], "response": r["response"]}
        for r in rows
        if r["accepted"] != 1
    ]


def _belongs_to(db, verdict_id: int, doc_id: int) -> bool:
    return bool(
        db.execute(
            "SELECT 1 FROM verdict v JOIN block b ON b.id = v.block_id"
            " WHERE v.id = ? AND b.doc_id = ?",
            (verdict_id, doc_id),
        ).fetchone()
    )
