"""The forcing function: every block gets a verdict, or you don't get to submit."""

import pytest

from preread import review, store
from preread.blocks import Segment
from preread.model import BLOCKING, FLAG, NIT, PASS


@pytest.fixture
def db():
    conn = store.connect()
    yield conn
    conn.close()


@pytest.fixture
def ada(db):
    doc_id = store.create_doc(db, "Q3 Deck", "nick")
    blocks = store.add_blocks(db, doc_id, [Segment(f"Block {i}") for i in range(3)])
    token = store.add_reviewer(db, doc_id, "ada")
    store.publish(db, doc_id, deadline=9_999_999_999)
    reviewer = store.reviewer_by_token(db, token)
    return {"id": reviewer["id"], "blocks": blocks, "doc_id": doc_id}


class TestTheGate:
    def test_submit_is_refused_while_any_block_is_untouched(self, db, ada):
        review.judge(db, ada["id"], ada["blocks"][0], PASS)
        review.judge(db, ada["id"], ada["blocks"][1], PASS)
        with pytest.raises(review.Incomplete):
            review.submit(db, ada["id"])

    def test_submit_is_refused_when_nothing_has_been_judged(self, db, ada):
        with pytest.raises(review.Incomplete):
            review.submit(db, ada["id"])

    def test_submit_succeeds_once_every_block_has_a_verdict(self, db, ada):
        for block in ada["blocks"]:
            review.judge(db, ada["id"], block, PASS)
        review.submit(db, ada["id"])
        rows = store.reviewer_progress(db, ada["doc_id"])
        assert rows[0]["submitted_at"] is not None

    def test_a_refused_submit_does_not_mark_the_reviewer_done(self, db, ada):
        with pytest.raises(review.Incomplete):
            review.submit(db, ada["id"])
        assert store.reviewer_progress(db, ada["doc_id"])[0]["submitted_at"] is None

    def test_the_refusal_names_the_blocks_still_owed(self, db, ada):
        review.judge(db, ada["id"], ada["blocks"][1], PASS)
        with pytest.raises(review.Incomplete) as caught:
            review.submit(db, ada["id"])
        assert "1, 3" in str(caught.value)  # 1-indexed for humans
        assert len(caught.value.untouched) == 2

    def test_flags_count_toward_completeness_just_like_passes(self, db, ada):
        review.judge(db, ada["id"], ada["blocks"][0], FLAG, BLOCKING, "the number is wrong")
        review.judge(db, ada["id"], ada["blocks"][1], FLAG, NIT, "typo")
        review.judge(db, ada["id"], ada["blocks"][2], PASS)
        review.submit(db, ada["id"])


class TestProgress:
    def test_progress_counts_up_as_blocks_are_judged(self, db, ada):
        assert review.progress(db, ada["id"]) == (0, 3)
        review.judge(db, ada["id"], ada["blocks"][0], PASS)
        assert review.progress(db, ada["id"]) == (1, 3)

    def test_changing_a_verdict_does_not_double_count(self, db, ada):
        review.judge(db, ada["id"], ada["blocks"][0], PASS)
        review.judge(db, ada["id"], ada["blocks"][0], FLAG, BLOCKING, "on reflection, no")
        assert review.progress(db, ada["id"]) == (1, 3)

    def test_next_block_walks_the_document_in_order(self, db, ada):
        assert review.next_block(db, ada["id"])["ordinal"] == 0
        review.judge(db, ada["id"], ada["blocks"][0], PASS)
        assert review.next_block(db, ada["id"])["ordinal"] == 1

    def test_next_block_is_none_once_the_pass_is_complete(self, db, ada):
        for block in ada["blocks"]:
            review.judge(db, ada["id"], block, PASS)
        assert review.next_block(db, ada["id"]) is None
        assert review.can_submit(db, ada["id"])


class TestVerdictValidity:
    def test_a_flag_must_say_what_is_wrong(self, db, ada):
        # A wordless flag is one the author can't respond to and the room can't
        # discuss. It would enter the resolution loop and never leave.
        with pytest.raises(review.InvalidVerdict, match="what's wrong"):
            review.judge(db, ada["id"], ada["blocks"][0], FLAG, BLOCKING, "   ")

    def test_a_flag_must_carry_a_severity(self, db, ada):
        with pytest.raises(review.InvalidVerdict, match="blocking"):
            review.judge(db, ada["id"], ada["blocks"][0], FLAG, None, "something")

    def test_an_unknown_severity_is_refused(self, db, ada):
        with pytest.raises(review.InvalidVerdict):
            review.judge(db, ada["id"], ada["blocks"][0], FLAG, "urgent", "something")

    def test_an_unknown_kind_is_refused(self, db, ada):
        with pytest.raises(review.InvalidVerdict, match="not 'maybe'"):
            review.judge(db, ada["id"], ada["blocks"][0], "maybe")

    def test_a_pass_carries_no_severity(self, db, ada):
        with pytest.raises(review.InvalidVerdict, match="no severity"):
            review.judge(db, ada["id"], ada["blocks"][0], PASS, BLOCKING)

    def test_an_invalid_verdict_records_nothing(self, db, ada):
        with pytest.raises(review.InvalidVerdict):
            review.judge(db, ada["id"], ada["blocks"][0], FLAG, BLOCKING, "")
        assert review.progress(db, ada["id"]) == (0, 3)

    def test_flag_bodies_are_stripped(self, db, ada):
        review.judge(db, ada["id"], ada["blocks"][0], FLAG, NIT, "  spacing  ")
        assert store.my_verdicts(db, ada["id"])[0]["body"] == "spacing"
