"""The escalation rule: which blocks earn the room's time.

This is the whole product. It is a pure function over the review record — no
database, no clock, no model — so it can be reasoned about and tested in
isolation, and so there is exactly one place where "does this deserve a meeting"
is decided.

Three triggers, in order of precedence:

  DISAGREEMENT  the flagger read the author's response and rejected it. A live
                disagreement is the one thing a room is better at than a thread,
                so it goes up immediately rather than waiting for the deadline.
  CONVERGENCE   two or more reviewers independently blocked the same block while
                blind to each other. Independent agreement is evidence the problem
                is real rather than one person's taste, and it fires immediately —
                no point spending the author's time on 1:1s the room plainly needs.
  NEGLECT       the review window closed with a blocking flag still unaccepted.

Nits never escalate; they are a fix-list for the author. Passes never escalate —
that is the point of the tool.

The asymmetry that shapes every default here: wrongly escalating wastes some
meeting time, but wrongly dropping kills a real concern silently, which is the
exact failure the tool exists to prevent. So anything unresolved fails toward the
room.
"""

from collections.abc import Iterable

from .model import (
    CONVERGENCE,
    DISAGREEMENT,
    NEGLECT,
    Acceptance,
    AgendaItem,
    Response,
    Verdict,
)


def agenda(
    verdicts: Iterable[Verdict],
    responses: Iterable[Response] = (),
    acceptances: Iterable[Acceptance] = (),
    *,
    now: float,
    deadline: float,
) -> list[AgendaItem]:
    """Compute the meeting agenda from the review record.

    Returns one item per escalated block, ordered by block. Blocks nobody
    blocked — or whose blocks were all accepted — do not appear at all.

    `responses` is accepted for interface completeness and deliberately unused:
    an author's reply has no bearing on whether a flag is resolved. Only the
    flagger's acceptance clears it. Removing the parameter would invite callers
    to think a response is worth something on its own.
    """
    del responses  # An author's reply never clears their own flag.

    settled = _settled(acceptances)
    live: dict[str, list[Verdict]] = {}
    rejected: set[str] = set()

    for verdict in verdicts:
        if not verdict.is_blocking:
            continue
        accepted = settled.get(verdict.id)
        if accepted is True:
            continue  # Two keys turned: author replied, flagger accepted.
        if accepted is False:
            rejected.add(verdict.block_id)
        live.setdefault(verdict.block_id, []).append(verdict)

    items = []
    for block_id, blockers in live.items():
        flaggers = tuple(sorted({v.reviewer_id for v in blockers}))
        reason = _reason(block_id in rejected, len(flaggers), now >= deadline)
        if reason is not None:
            items.append(AgendaItem(block_id, reason, flaggers))

    return sorted(items, key=lambda item: item.block_id)


def _settled(acceptances: Iterable[Acceptance]) -> dict[int, bool]:
    """Latest word per flag — a flagger may accept, then think again and reopen."""
    return {a.verdict_id: a.accepted for a in acceptances}


def _reason(is_rejected: bool, distinct_blockers: int, window_closed: bool) -> str | None:
    """Why this block earns the room, or None if it doesn't yet.

    Called only for blocks carrying at least one unresolved blocking flag.
    """
    if is_rejected:
        return DISAGREEMENT
    if distinct_blockers >= 2:
        return CONVERGENCE
    if window_closed:
        return NEGLECT
    return None  # Still live in the async loop. It has until the deadline.
