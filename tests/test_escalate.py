"""The eval that guards the escalation rule.

Every scenario here answers one question: does this block earn the room's time?
Getting it wrong in one direction wastes a meeting; getting it wrong in the other
kills a real concern silently. The second is worse, so every ambiguous case below
must resolve toward escalating.
"""

import pytest

from preread.escalate import agenda
from preread.model import (
    BLOCKING,
    CONVERGENCE,
    DISAGREEMENT,
    FLAG,
    NEGLECT,
    NIT,
    PASS,
    Acceptance,
    Response,
    Verdict,
)

BEFORE = 100
DEADLINE = 200
AFTER = 300

_next_id = iter(range(1, 10_000))


def blocking(block_id, reviewer_id, body="concern"):
    return Verdict(next(_next_id), block_id, reviewer_id, FLAG, BLOCKING, body)


def nit(block_id, reviewer_id, body="typo"):
    return Verdict(next(_next_id), block_id, reviewer_id, FLAG, NIT, body)


def passed(block_id, reviewer_id):
    return Verdict(next(_next_id), block_id, reviewer_id, PASS)


def run(verdicts, responses=(), acceptances=(), now=BEFORE):
    return agenda(verdicts, responses, acceptances, now=now, deadline=DEADLINE)


def blocks_on(items):
    return {item.block_id for item in items}


class TestQuietBlocks:
    """The product thesis: material nobody objected to costs zero meeting time."""

    def test_all_pass_produces_empty_agenda(self):
        verdicts = [passed(f"b{i}", r) for i in range(1, 11) for r in "abc"]
        assert run(verdicts, now=AFTER) == []

    def test_nits_never_escalate_even_at_deadline(self):
        verdicts = [nit("b1", "a"), nit("b1", "b"), nit("b1", "c")]
        assert run(verdicts, now=AFTER) == []

    def test_nits_never_escalate_even_when_ignored_by_the_author(self):
        # No response, no acceptance, deadline blown. A nit is still a fix-list
        # item, not an agenda item.
        assert run([nit("b1", "a")], now=AFTER) == []


class TestConvergence:
    """Independent agreement is evidence the problem is real, not one person's taste."""

    def test_two_independent_blockers_escalate_immediately(self):
        items = run([blocking("b1", "a"), blocking("b1", "b")], now=BEFORE)
        assert [i.block_id for i in items] == ["b1"]
        assert items[0].reason == CONVERGENCE

    def test_convergence_does_not_wait_for_the_deadline(self):
        # The whole point: don't spend the author's time on 1:1s for something
        # the room plainly needs.
        assert blocks_on(run([blocking("b1", "a"), blocking("b1", "b")], now=BEFORE)) == {"b1"}

    def test_same_reviewer_blocking_twice_is_not_convergence(self):
        # One person flagging twice is one opinion. This is the difference between
        # counting flags and counting independent minds.
        verdicts = [blocking("b1", "a", "first"), blocking("b1", "a", "second")]
        assert run(verdicts, now=BEFORE) == []

    def test_same_reviewer_twice_still_escalates_at_deadline_as_neglect(self):
        verdicts = [blocking("b1", "a", "first"), blocking("b1", "a", "second")]
        items = run(verdicts, now=AFTER)
        assert [i.reason for i in items] == [NEGLECT]

    def test_convergence_needs_two_blockers_not_a_blocker_and_a_nit(self):
        assert run([blocking("b1", "a"), nit("b1", "b")], now=BEFORE) == []

    def test_convergence_drops_once_every_blocker_accepts(self):
        v1, v2 = blocking("b1", "a"), blocking("b1", "b")
        acceptances = [Acceptance(v1.id, True), Acceptance(v2.id, True)]
        assert run([v1, v2], acceptances=acceptances, now=AFTER) == []

    def test_convergence_holds_while_one_blocker_is_unresolved(self):
        v1, v2, v3 = blocking("b1", "a"), blocking("b1", "b"), blocking("b1", "c")
        items = run([v1, v2, v3], acceptances=[Acceptance(v1.id, True)], now=BEFORE)
        assert [i.reason for i in items] == [CONVERGENCE]
        assert items[0].flaggers == ("b", "c")


class TestResolution:
    """Two keys. The author responds; the flagger accepts. Never one alone."""

    def test_accepted_blocker_drops_off_the_agenda(self):
        v = blocking("b1", "a")
        items = run([v], responses=[Response(v.id, "fixed")], acceptances=[Acceptance(v.id, True)], now=AFTER)
        assert items == []

    def test_author_response_alone_does_not_clear_a_flag(self):
        # The hole in private-to-author: the person with the most incentive to bury
        # an inconvenient flag must not hold the only key.
        v = blocking("b1", "a")
        items = run([v], responses=[Response(v.id, "it's fine, trust me")], now=AFTER)
        assert [i.reason for i in items] == [NEGLECT]

    def test_explicit_rejection_escalates_immediately_as_disagreement(self):
        # Unresolved disagreement is the one thing a room is genuinely better at
        # than a thread. Don't make it wait for the deadline.
        v = blocking("b1", "a")
        items = run([v], responses=[Response(v.id, "no")], acceptances=[Acceptance(v.id, False)], now=BEFORE)
        assert [i.reason for i in items] == [DISAGREEMENT]

    def test_rejection_then_acceptance_uses_the_latest_word(self):
        v = blocking("b1", "a")
        acceptances = [Acceptance(v.id, False), Acceptance(v.id, True)]
        assert run([v], acceptances=acceptances, now=AFTER) == []

    def test_acceptance_then_rejection_reopens(self):
        v = blocking("b1", "a")
        acceptances = [Acceptance(v.id, True), Acceptance(v.id, False)]
        assert [i.reason for i in run([v], acceptances=acceptances, now=BEFORE)] == [DISAGREEMENT]

    def test_a_nit_rejection_still_never_escalates(self):
        v = nit("b1", "a")
        assert run([v], acceptances=[Acceptance(v.id, False)], now=AFTER) == []


class TestNeglect:
    """Silence escalates. A real concern must never die of neglect."""

    def test_lone_unaccepted_blocker_is_pending_before_the_deadline(self):
        assert run([blocking("b1", "a")], now=BEFORE) == []

    def test_lone_unaccepted_blocker_escalates_at_the_deadline(self):
        items = run([blocking("b1", "a")], now=AFTER)
        assert [i.reason for i in items] == [NEGLECT]

    def test_deadline_is_inclusive(self):
        # now == deadline means the window has closed. Fail toward discussing it.
        assert [i.reason for i in run([blocking("b1", "a")], now=DEADLINE)] == [NEGLECT]

    def test_author_responded_but_flagger_stayed_silent_escalates(self):
        v = blocking("b1", "a")
        items = run([v], responses=[Response(v.id, "does this address it?")], now=AFTER)
        assert [i.reason for i in items] == [NEGLECT]


class TestPrecedence:
    def test_disagreement_outranks_convergence(self):
        v1, v2 = blocking("b1", "a"), blocking("b1", "b")
        items = run([v1, v2], acceptances=[Acceptance(v1.id, False)], now=BEFORE)
        assert [i.reason for i in items] == [DISAGREEMENT]

    def test_convergence_outranks_neglect(self):
        items = run([blocking("b1", "a"), blocking("b1", "b")], now=AFTER)
        assert [i.reason for i in items] == [CONVERGENCE]


class TestAgendaShape:
    def test_flaggers_are_named_and_deduplicated_in_reviewer_order(self):
        verdicts = [blocking("b1", "c"), blocking("b1", "a"), blocking("b1", "a")]
        items = run(verdicts, now=AFTER)
        assert items[0].flaggers == ("a", "c")

    def test_flaggers_exclude_reviewers_who_resolved(self):
        v1, v2 = blocking("b1", "a"), blocking("b1", "b")
        items = run([v1, v2], acceptances=[Acceptance(v1.id, True)], now=AFTER)
        assert items[0].flaggers == ("b",)

    def test_agenda_is_ordered_by_block(self):
        verdicts = [blocking("b3", "a"), blocking("b1", "a"), blocking("b2", "a")]
        assert [i.block_id for i in run(verdicts, now=AFTER)] == ["b1", "b2", "b3"]

    def test_each_block_appears_at_most_once(self):
        verdicts = [blocking("b1", "a"), blocking("b1", "b"), blocking("b1", "c")]
        assert len(run(verdicts, now=AFTER)) == 1

    def test_empty_input_is_an_empty_agenda(self):
        assert run([], now=AFTER) == []


class TestTenBlockDogfood:
    """The end-to-end shape from the plan, as pure logic.

    Ten blocks, three reviewers, one planted convergence and one planted neglect.
    Exactly two blocks should reach the room; the other eight cost nothing.
    """

    def build(self):
        verdicts = []
        for i in range(1, 11):
            for r in "abc":
                verdicts.append(passed(f"b{i:02d}", r))
        # Planted convergence: two reviewers independently block the same block.
        verdicts += [blocking("b04", "a"), blocking("b04", "b")]
        # Planted neglect: one blocking flag nobody ever accepts.
        neglected = blocking("b07", "c")
        verdicts.append(neglected)
        # Noise that must not reach the room: nits, and a resolved blocker.
        verdicts += [nit("b02", "a"), nit("b09", "b")]
        resolved = blocking("b05", "a")
        verdicts.append(resolved)
        return verdicts, [Acceptance(resolved.id, True)]

    def test_exactly_the_planted_blocks_reach_the_room(self):
        verdicts, acceptances = self.build()
        items = run(verdicts, acceptances=acceptances, now=AFTER)
        assert [(i.block_id, i.reason) for i in items] == [
            ("b04", CONVERGENCE),
            ("b07", NEGLECT),
        ]

    def test_the_eight_quiet_blocks_cost_zero_meeting_time(self):
        verdicts, acceptances = self.build()
        escalated = blocks_on(run(verdicts, acceptances=acceptances, now=AFTER))
        quiet = {f"b{i:02d}" for i in range(1, 11)} - {"b04", "b07"}
        assert escalated & quiet == set()
        assert len(quiet) == 8


class TestPurity:
    def test_rule_does_not_mutate_its_inputs(self):
        verdicts = [blocking("b1", "a"), blocking("b1", "b")]
        acceptances = [Acceptance(verdicts[0].id, True)]
        snapshot = (list(verdicts), list(acceptances))
        run(verdicts, acceptances=acceptances, now=AFTER)
        assert (verdicts, acceptances) == snapshot

    def test_rule_accepts_any_iterable(self):
        verdicts = iter([blocking("b1", "a"), blocking("b1", "b")])
        assert blocks_on(run(verdicts, now=BEFORE)) == {"b1"}
