"""The resolution loop wired to real storage, and the agenda it produces.

test_escalate.py proves the rule. This proves the wiring: that the record coming
out of SQLite means what the rule thinks it means.
"""

import pytest

from preread import resolve, review, store
from preread.blocks import Segment
from preread.model import BLOCKING, CONVERGENCE, DISAGREEMENT, FLAG, NEGLECT, NIT, PASS

PAST = 1_000
FUTURE = 9_999_999_999


@pytest.fixture
def db():
    conn = store.connect()
    yield conn
    conn.close()


def build(db, deadline=FUTURE, blocks=3):
    doc_id = store.create_doc(db, "Q3 Deck", "nick")
    block_ids = store.add_blocks(db, doc_id, [Segment(f"Block {i}", f"B{i}") for i in range(blocks)])
    people = {}
    for name in ("ada", "bea", "cy"):
        token = store.add_reviewer(db, doc_id, name)
        people[name] = store.reviewer_by_token(db, token)["id"]
    store.publish(db, doc_id, deadline=deadline)
    return doc_id, block_ids, people


class TestTwoKeys:
    def test_an_author_response_alone_leaves_the_flag_open(self, db):
        doc_id, blocks, people = build(db, deadline=PAST)
        vid = review.judge(db, people["ada"], blocks[0], FLAG, BLOCKING, "wrong number")
        resolve.respond(db, doc_id, vid, "I've checked it, it's right")

        assert [i.reason for i in resolve.current_agenda(db, doc_id)] == [NEGLECT]
        assert len(resolve.author_inbox(db, doc_id)["blocking"]) == 1

    def test_the_flaggers_acceptance_clears_it(self, db):
        doc_id, blocks, people = build(db, deadline=PAST)
        vid = review.judge(db, people["ada"], blocks[0], FLAG, BLOCKING, "wrong number")
        resolve.respond(db, doc_id, vid, "fixed")
        resolve.accept(db, people["ada"], vid, True)

        assert resolve.current_agenda(db, doc_id) == []
        assert resolve.author_inbox(db, doc_id)["blocking"] == []
        assert len(resolve.author_inbox(db, doc_id)["resolved"]) == 1

    def test_a_rejection_escalates_without_waiting_for_the_deadline(self, db):
        doc_id, blocks, people = build(db, deadline=FUTURE)
        vid = review.judge(db, people["ada"], blocks[0], FLAG, BLOCKING, "wrong number")
        resolve.respond(db, doc_id, vid, "trust me")
        resolve.accept(db, people["ada"], vid, False)

        assert [i.reason for i in resolve.current_agenda(db, doc_id)] == [DISAGREEMENT]

    def test_nobody_else_can_turn_the_flaggers_key(self, db):
        doc_id, blocks, people = build(db)
        vid = review.judge(db, people["ada"], blocks[0], FLAG, BLOCKING, "wrong number")
        with pytest.raises(PermissionError):
            resolve.accept(db, people["bea"], vid, True)

    def test_an_empty_response_is_refused(self, db):
        doc_id, blocks, people = build(db)
        vid = review.judge(db, people["ada"], blocks[0], FLAG, BLOCKING, "wrong number")
        with pytest.raises(ValueError):
            resolve.respond(db, doc_id, vid, "  ")

    def test_an_author_cannot_respond_to_a_flag_on_another_doc(self, db):
        doc_id, blocks, people = build(db)
        other_id, _, _ = build(db)
        vid = review.judge(db, people["ada"], blocks[0], FLAG, BLOCKING, "wrong number")
        with pytest.raises(resolve.NotYours):
            resolve.respond(db, other_id, vid, "not mine to answer")


class TestInbox:
    def test_nits_are_a_fix_list_separate_from_the_blocking_queue(self, db):
        doc_id, blocks, people = build(db, deadline=PAST)
        review.judge(db, people["ada"], blocks[0], FLAG, NIT, "typo in the header")
        review.judge(db, people["bea"], blocks[1], FLAG, BLOCKING, "this number is wrong")

        inbox = resolve.author_inbox(db, doc_id)
        assert [n["body"] for n in inbox["nits"]] == ["typo in the header"]
        assert len(inbox["blocking"]) == 1

    def test_nits_never_reach_the_agenda_however_many_pile_up(self, db):
        doc_id, blocks, people = build(db, deadline=PAST)
        for name in people:
            review.judge(db, people[name], blocks[0], FLAG, NIT, f"{name} spotted a typo")
        assert resolve.current_agenda(db, doc_id) == []
        assert len(resolve.author_inbox(db, doc_id)["nits"]) == 3


class TestAgendaView:
    def test_convergence_names_the_flaggers_and_quotes_them(self, db):
        doc_id, blocks, people = build(db)
        review.judge(db, people["ada"], blocks[1], FLAG, BLOCKING, "the TAM is made up")
        review.judge(db, people["bea"], blocks[1], FLAG, BLOCKING, "I don't believe the TAM")

        view = resolve.agenda_view(db, doc_id)
        assert len(view) == 1
        assert view[0]["reason"] == CONVERGENCE
        assert view[0]["flaggers"] == ["ada", "bea"]
        assert view[0]["title"] == "B1"
        assert [c["body"] for c in view[0]["concerns"]] == [
            "the TAM is made up",
            "I don't believe the TAM",
        ]

    def test_a_resolved_concern_is_dropped_from_a_still_live_item(self, db):
        doc_id, blocks, people = build(db, deadline=PAST)
        vid = review.judge(db, people["ada"], blocks[0], FLAG, BLOCKING, "settled offline")
        review.judge(db, people["bea"], blocks[0], FLAG, BLOCKING, "still bothers me")
        resolve.accept(db, people["ada"], vid, True)

        view = resolve.agenda_view(db, doc_id)
        assert view[0]["flaggers"] == ["bea"]
        assert [c["body"] for c in view[0]["concerns"]] == ["still bothers me"]

    def test_the_agenda_carries_the_authors_response_into_the_room(self, db):
        doc_id, blocks, people = build(db, deadline=PAST)
        vid = review.judge(db, people["ada"], blocks[0], FLAG, BLOCKING, "wrong number")
        resolve.respond(db, doc_id, vid, "recomputed, see appendix")
        view = resolve.agenda_view(db, doc_id)
        assert view[0]["concerns"][0]["response"] == "recomputed, see appendix"

    def test_the_agenda_is_never_stored_so_it_cannot_go_stale(self, db):
        doc_id, blocks, people = build(db, deadline=PAST)
        vid = review.judge(db, people["ada"], blocks[0], FLAG, BLOCKING, "wrong number")
        assert len(resolve.current_agenda(db, doc_id)) == 1
        resolve.accept(db, people["ada"], vid, True)
        assert resolve.current_agenda(db, doc_id) == []

    def test_an_unknown_document_is_refused(self, db):
        with pytest.raises(resolve.NotYours):
            resolve.current_agenda(db, 4242)


class TestSkippedBlocks:
    def test_quiet_blocks_are_reported_as_skipped(self, db):
        doc_id, blocks, people = build(db, deadline=PAST, blocks=5)
        for name in people:
            for block in blocks:
                review.judge(db, people[name], block, PASS)
        review.judge(db, people["ada"], blocks[2], FLAG, BLOCKING, "this one is wrong")

        skipped = resolve.skipped_blocks(db, doc_id)
        assert [b["ordinal"] for b in skipped] == [0, 1, 3, 4]

    def test_everything_is_skipped_when_nobody_blocked_anything(self, db):
        doc_id, blocks, people = build(db, deadline=PAST, blocks=5)
        for name in people:
            for block in blocks:
                review.judge(db, people[name], block, PASS)
        assert len(resolve.skipped_blocks(db, doc_id)) == 5
        assert resolve.current_agenda(db, doc_id) == []
