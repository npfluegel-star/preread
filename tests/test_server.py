"""Routing, and the invariants as seen from the outside.

These drive `dispatch` directly rather than a socket: same handlers, same
guards, no port. The full HTTP path is exercised end-to-end in test_e2e.py.
"""

import pytest

from preread import review, server, store
from preread.blocks import Segment
from preread.model import BLOCKING, FLAG, PASS

FUTURE = 9_999_999_999


@pytest.fixture
def db():
    conn = store.connect()
    yield conn
    conn.close()


@pytest.fixture
def media(tmp_path):
    root = tmp_path / "media"
    (root / "deck").mkdir(parents=True)
    (root / "deck" / "page-001.png").write_bytes(b"\x89PNG\r\n\x1a\n fake")
    (tmp_path / "secrets.txt").write_text("PRIVATE KEY MATERIAL")
    return root


def go(db, media, method, path, form=None, query=None):
    return server.dispatch(db, media, "http://x", method, path, query or {}, form or {})


@pytest.fixture
def published(db):
    doc_id = store.create_doc(db, "Q3 Deck", "nick")
    blocks = store.add_blocks(db, doc_id, [Segment(f"Block {i}", f"B{i}") for i in range(3)])
    tokens = {n: store.add_reviewer(db, doc_id, n) for n in ("ada", "bea")}
    store.publish(db, doc_id, deadline=FUTURE)
    ids = {n: store.reviewer_by_token(db, t)["id"] for n, t in tokens.items()}
    return {"id": doc_id, "blocks": blocks, "tokens": tokens, "ids": ids}


class TestMediaContainment:
    """A path-traversal hole here would serve the whole machine over the network."""

    @pytest.mark.parametrize(
        "attack",
        [
            "../secrets.txt",
            "deck/../../secrets.txt",
            "..%2Fsecrets.txt",
            "....//secrets.txt",
            "/etc/passwd",
            "deck/../../../../../../etc/passwd",
        ],
    )
    def test_traversal_out_of_the_media_root_is_refused(self, db, media, attack):
        status, _, body = go(db, media, "GET", f"/media/{attack}")
        assert status == 404
        assert b"PRIVATE KEY MATERIAL" not in body

    def test_a_real_slide_is_served(self, db, media):
        status, content_type, body = go(db, media, "GET", "/media/deck/page-001.png")
        assert (status, content_type) == (200, "image/png")
        assert body.startswith(b"\x89PNG")

    def test_non_image_files_inside_the_root_are_still_refused(self, db, media):
        (media / "notes.txt").write_text("internal")
        status, _, body = go(db, media, "GET", "/media/notes.txt")
        assert status == 404
        assert b"internal" not in body

    def test_a_missing_image_is_a_plain_404(self, db, media):
        assert go(db, media, "GET", "/media/deck/page-999.png")[0] == 404


class TestReviewerLinks:
    def test_an_unknown_token_gets_nothing(self, db, media, published):
        status, _, _ = go(db, media, "GET", "/r/not-a-real-token")
        assert status == 404

    def test_a_valid_token_starts_at_the_first_block(self, db, media, published):
        status, location, _ = go(db, media, "GET", f"/r/{published['tokens']['ada']}")
        assert (status, location) == (303, f"/r/{published['tokens']['ada']}/b/0")

    def test_an_unpublished_doc_refuses_its_own_links(self, db, media):
        doc_id = store.create_doc(db, "Draft", "nick")
        store.add_blocks(db, doc_id, [Segment("one")])
        token = store.add_reviewer(db, doc_id, "ada")
        assert go(db, media, "GET", f"/r/{token}")[0] == 409

    def test_judging_advances_to_the_next_block(self, db, media, published):
        token = published["tokens"]["ada"]
        status, location, _ = go(db, media, "POST", f"/r/{token}/b/0", {"kind": ["pass"]})
        assert (status, location) == (303, f"/r/{token}/b/1")

    def test_the_last_block_leads_to_the_finish_screen(self, db, media, published):
        token = published["tokens"]["ada"]
        status, location, _ = go(db, media, "POST", f"/r/{token}/b/2", {"kind": ["pass"]})
        assert location == f"/r/{token}/done"

    def test_a_wordless_flag_is_sent_back_with_the_reason(self, db, media, published):
        token = published["tokens"]["ada"]
        status, location, _ = go(db, media, "POST", f"/r/{token}/b/0", {"kind": ["blocking"], "body": [" "]})
        assert status == 303
        assert location.startswith(f"/r/{token}/b/0?error=")
        assert review.progress(db, published["ids"]["ada"]) == (0, 3)

    def test_an_unknown_verdict_is_refused(self, db, media, published):
        token = published["tokens"]["ada"]
        assert go(db, media, "POST", f"/r/{token}/b/0", {"kind": ["maybe"]})[0] == 400


class TestTheGateAtTheDoor:
    def test_the_finish_screen_bounces_you_back_to_unjudged_work(self, db, media, published):
        # Typing /done directly must not get you past the forcing function.
        token = published["tokens"]["ada"]
        go(db, media, "POST", f"/r/{token}/b/0", {"kind": ["pass"]})
        status, location, _ = go(db, media, "GET", f"/r/{token}/done")
        assert (status, location) == (303, f"/r/{token}/b/1")

    def test_posting_submit_early_is_refused(self, db, media, published):
        token = published["tokens"]["ada"]
        status, _, body = go(db, media, "POST", f"/r/{token}/submit")
        assert status == 400
        assert b"still need a verdict" in body

    def test_submit_works_once_the_pass_is_complete(self, db, media, published):
        token = published["tokens"]["ada"]
        for ordinal in range(3):
            go(db, media, "POST", f"/r/{token}/b/{ordinal}", {"kind": ["pass"]})
        status, location, _ = go(db, media, "POST", f"/r/{token}/submit")
        assert (status, location) == (303, f"/r/{token}/done")


class TestBlindnessOverHttp:
    def test_a_reviewers_screens_never_render_another_reviewers_words(self, db, media, published):
        go(db, media, "POST", f"/r/{published['tokens']['bea']}/b/0",
           {"kind": ["blocking"], "body": ["BEA-SECRET-CONCERN"]})
        for path in ("", "/b/0", "/b/1", "/b/2", "/done"):
            _, _, body = go(db, media, "GET", f"/r/{published['tokens']['ada']}{path}")
            assert b"BEA-SECRET-CONCERN" not in body

    def test_a_reviewer_cannot_close_another_reviewers_flag(self, db, media, published):
        vid = review.judge(db, published["ids"]["bea"], published["blocks"][0], FLAG, BLOCKING, "no")
        status, _, _ = go(db, media, "POST", f"/r/{published['tokens']['ada']}/accept",
                          {"verdict_id": [str(vid)], "accepted": ["1"]})
        assert status == 403


class TestAuthorRoutes:
    def test_publishing_needs_a_reviewer(self, db, media):
        doc_id = store.create_doc(db, "Draft", "nick")
        store.add_blocks(db, doc_id, [Segment("one")])
        status, location, _ = go(db, media, "POST", f"/doc/{doc_id}/publish",
                                 {"deadline": ["2026-08-01T09:00"]})
        assert "error=Add+a+reviewer+first" in location

    def test_an_unparseable_deadline_is_rejected(self, db, media):
        doc_id = store.create_doc(db, "Draft", "nick")
        store.add_blocks(db, doc_id, [Segment("one")])
        store.add_reviewer(db, doc_id, "ada")
        status, location, _ = go(db, media, "POST", f"/doc/{doc_id}/publish", {"deadline": ["soon"]})
        assert "error=" in location
        assert store.doc(db, doc_id)["state"] == store.DRAFTING

    def test_blocks_cannot_be_reshaped_after_publishing(self, db, media, published):
        # Merging blocks under reviewers who have already judged them would make
        # their verdicts refer to material that no longer exists.
        status, _, _ = go(db, media, "POST", f"/doc/{published['id']}/merge", {"index": ["0"]})
        assert status == 409

    def test_reviewers_cannot_be_added_after_publishing(self, db, media, published):
        assert go(db, media, "POST", f"/doc/{published['id']}/reviewers", {"name": ["cy"]})[0] == 409

    def test_the_inbox_shows_flags_raised_at_the_author(self, db, media, published):
        go(db, media, "POST", f"/r/{published['tokens']['bea']}/b/0",
           {"kind": ["blocking"], "body": ["the TAM is invented"]})
        _, _, body = go(db, media, "GET", f"/doc/{published['id']}/inbox")
        assert b"the TAM is invented" in body
        assert b"bea" in body

    def test_a_draft_redirects_to_its_inbox_once_published(self, db, media, published):
        status, location, _ = go(db, media, "GET", f"/doc/{published['id']}")
        assert (status, location) == (303, f"/doc/{published['id']}/inbox")

    def test_unknown_documents_and_pages_are_404(self, db, media):
        assert go(db, media, "GET", "/doc/4242/inbox")[0] == 404
        assert go(db, media, "GET", "/nope")[0] == 404

    def test_a_get_on_a_post_route_is_405(self, db, media, published):
        assert go(db, media, "GET", f"/doc/{published['id']}/respond")[0] == 405
