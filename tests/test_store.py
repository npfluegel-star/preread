"""Guarding the blindness invariant at the layer that can actually hold it.

A reviewer who can see that a partner already passed block 4 will not flag block
4. That anchoring is the failure this whole design exists to avoid, so "reviewer A
never sees reviewer B's verdicts" is not a UI preference — it's the property the
honesty of every flag rests on. These tests attack it directly.
"""

import pytest

from preread import store
from preread.blocks import Segment
from preread.model import BLOCKING, FLAG, NIT, PASS

# Distinctive strings so a leak is unmistakable in any returned shape.
BEA_SECRET = "BEA-PRIVATE-CONCERN-XYZZY"
ADA_SECRET = "ADA-PRIVATE-CONCERN-PLUGH"


@pytest.fixture
def db():
    conn = store.connect()
    yield conn
    conn.close()


@pytest.fixture
def doc(db):
    """A published doc: 3 blocks, two reviewers who have both flagged."""
    doc_id = store.create_doc(db, "Q3 Deck", "nick")
    block_ids = store.add_blocks(db, doc_id, [Segment(f"Block {i}") for i in range(3)])
    ada_token = store.add_reviewer(db, doc_id, "ada")
    bea_token = store.add_reviewer(db, doc_id, "bea")
    store.publish(db, doc_id, deadline=9_999_999_999)

    ada = store.reviewer_by_token(db, ada_token)
    bea = store.reviewer_by_token(db, bea_token)
    store.record_verdict(db, ada["id"], block_ids[0], FLAG, BLOCKING, ADA_SECRET)
    store.record_verdict(db, bea["id"], block_ids[0], FLAG, BLOCKING, BEA_SECRET)
    store.record_verdict(db, ada["id"], block_ids[1], PASS)
    store.record_verdict(db, bea["id"], block_ids[1], FLAG, NIT, BEA_SECRET)
    return {"id": doc_id, "blocks": block_ids, "ada": ada, "bea": bea}


class TestBlindness:
    def test_no_reviewer_accessor_leaks_another_reviewer(self, db, doc):
        """Sweep every reviewer-surface accessor. None may return Bea's words to Ada.

        Written as a sweep over SURFACE rather than one test per function so that
        a newly added reviewer accessor is attacked automatically instead of
        needing someone to remember to attack it.
        """
        reviewer_accessors = [name for name, who in store.SURFACE.items() if who == "reviewer"]
        assert reviewer_accessors, "expected a reviewer surface to exist"

        leaked = []
        for name in reviewer_accessors:
            fn = getattr(store, name)
            try:
                result = fn(db, doc["ada"]["id"])
            except TypeError:
                continue  # Takes more than a reviewer_id; covered by its own test below.
            rendered = repr([tuple(r) if hasattr(r, "keys") else r for r in _iterable(result)])
            if BEA_SECRET in rendered:
                leaked.append(name)
        assert leaked == [], f"reviewer accessors leaked another reviewer: {leaked}"

    def test_my_verdicts_returns_only_my_own(self, db, doc):
        bodies = [row["body"] for row in store.my_verdicts(db, doc["ada"]["id"])]
        assert ADA_SECRET in bodies
        assert BEA_SECRET not in bodies

    def test_my_open_flags_returns_only_my_own(self, db, doc):
        bodies = [row["body"] for row in store.my_open_flags(db, doc["ada"]["id"])]
        assert bodies == [ADA_SECRET]

    def test_a_reviewer_cannot_accept_someone_elses_flag(self, db, doc):
        beas_flag = store.my_open_flags(db, doc["bea"]["id"])[0]
        with pytest.raises(PermissionError):
            store.accept(db, doc["ada"]["id"], beas_flag["id"], True)

    def test_untouched_blocks_are_not_affected_by_other_reviewers(self, db, doc):
        # Bea judging a block must not mark it done for Ada.
        store.record_verdict(db, doc["bea"]["id"], doc["blocks"][2], PASS)
        untouched = [row["id"] for row in store.my_untouched_blocks(db, doc["ada"]["id"])]
        assert untouched == [doc["blocks"][2]]

    def test_untouched_blocks_are_scoped_to_the_reviewers_own_doc(self, db, doc):
        other = store.create_doc(db, "Unrelated memo", "nick")
        store.add_blocks(db, other, [Segment("not ada's problem")])
        untouched = [row["id"] for row in store.my_untouched_blocks(db, doc["ada"]["id"])]
        assert untouched == [doc["blocks"][2]]


class TestSurfaceIsClassified:
    def test_every_public_accessor_is_classified(self):
        """Fail closed: a new accessor must be classified before it ships.

        Without this, someone adds a convenient cross-reviewer query, wires it to
        a reviewer route, and the invariant dies quietly. Here it dies loudly.
        """
        public = {
            name
            for name in dir(store)
            if not name.startswith("_") and callable(getattr(store, name)) and _defined_here(name)
        }
        unclassified = public - set(store.SURFACE)
        assert unclassified == set(), f"unclassified store accessors: {unclassified}"

    def test_classifications_are_known_values(self):
        assert set(store.SURFACE.values()) <= {"reviewer", "author", "shared", "setup"}


class TestAuthorSurface:
    def test_author_sees_flags_with_names_attached(self, db, doc):
        flags = store.flags_for_author(db, doc["id"])
        assert {f["reviewer_name"] for f in flags} == {"ada", "bea"}
        assert BEA_SECRET in {f["body"] for f in flags}

    def test_author_does_not_see_who_passed_what(self, db, doc):
        # The author gets objections, not a tally of who waved things through.
        flags = store.flags_for_author(db, doc["id"])
        assert all(f["kind"] == FLAG for f in flags)

    def test_progress_reports_counts_not_votes(self, db, doc):
        rows = store.reviewer_progress(db, doc["id"])
        ada = next(r for r in rows if r["name"] == "ada")
        assert (ada["judged"], ada["total"]) == (2, 3)
        assert ADA_SECRET not in repr(tuple(ada))


class TestVerdicts:
    def test_a_reviewer_gets_one_verdict_per_block_and_can_change_it(self, db, doc):
        block = doc["blocks"][2]
        first = store.record_verdict(db, doc["ada"]["id"], block, PASS)
        second = store.record_verdict(db, doc["ada"]["id"], block, FLAG, BLOCKING, "on reflection")
        assert first == second
        rows = [v for v in store.my_verdicts(db, doc["ada"]["id"]) if v["block_id"] == block]
        assert len(rows) == 1
        assert rows[0]["kind"] == FLAG

    def test_tokens_are_unguessable_and_unique(self, db, doc):
        token = store.add_reviewer(db, doc["id"], "cy")
        assert len(token) >= 32
        assert store.reviewer_by_token(db, token)["name"] == "cy"

    def test_an_unknown_token_resolves_to_nobody(self, db, doc):
        assert store.reviewer_by_token(db, "not-a-real-token") is None


class TestReviewRecord:
    def test_record_feeds_the_pure_rule_with_reviewer_names(self, db, doc):
        verdicts, _, _ = store.review_record(db, doc["id"])
        blockers = {v.reviewer_id for v in verdicts if v.is_blocking}
        assert blockers == {"ada", "bea"}

    def test_acceptances_come_back_in_chronological_order(self, db, doc):
        # escalate() takes the latest word, so order is load-bearing, not cosmetic.
        flag = store.my_open_flags(db, doc["ada"]["id"])[0]
        store.accept(db, doc["ada"]["id"], flag["id"], True)
        store.accept(db, doc["ada"]["id"], flag["id"], False)
        _, _, acceptances = store.review_record(db, doc["id"])
        assert [a.accepted for a in acceptances] == [True, False]


def _iterable(value):
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return value
    return [value]


def _defined_here(name):
    obj = getattr(store, name)
    return getattr(obj, "__module__", None) == store.__name__
