"""The product thesis, driven over real HTTP against a real deck.

Everything else in the suite tests a part. This drives the whole thing the way
three people and an author would: a real PDF read off disk, a real socket, a real
SQLite file, real form posts. Nothing stubbed.

The assertion that matters is the last one — that eight blocks nobody objected to
cost the meeting nothing. That is the entire reason this tool exists.
"""

import socket
import threading
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar

import pytest

from preread import server, store

BLOCKS = 10
CONVERGED = 3  # 0-indexed block two reviewers will independently block
NEGLECTED = 6  # 0-indexed block with one blocking flag nobody ever accepts


@pytest.fixture
def deck(tmp_path):
    import pymupdf

    path = tmp_path / "q3-board-deck.pdf"
    doc = pymupdf.open()
    for i in range(1, BLOCKS + 1):
        page = doc.new_page()
        page.insert_text((72, 100), f"Slide {i}", fontsize=28)
        page.insert_text((72, 150), "Revenue is up and to the right.", fontsize=14)
    doc.save(path)
    doc.close()
    return path


@pytest.fixture
def live(tmp_path):
    """A real server on a real port, torn down after the test."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    handler = server.handler_class(str(tmp_path / "preread.db"), tmp_path / "media")
    httpd = server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}"
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=5)


class Client:
    """A browser, roughly. Follows redirects, remembers nothing else."""

    def __init__(self, base):
        self.base = base
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def get(self, path, /):
        with self.opener.open(self.base + path) as r:
            return r.status, r.url, r.read().decode()

    def get_raw(self, path, /):
        """For slide images, which are not text."""
        with self.opener.open(self.base + path) as r:
            return r.status, r.headers.get("Content-Type"), r.read()

    def post(self, path, /, **fields):
        data = urllib.parse.urlencode(fields).encode()
        with self.opener.open(self.base + path, data=data) as r:
            return r.status, r.url, r.read().decode()

    def post_raw(self, path, /, **fields):
        """POST without following redirects, so the raw status is visible."""
        data = urllib.parse.urlencode(fields).encode()
        request = urllib.request.Request(self.base + path, data=data)
        try:
            with urllib.request.build_opener(_NoRedirect).open(request) as r:
                return r.status, r.headers.get("Location"), r.read().decode()
        except urllib.error.HTTPError as err:
            return err.code, None, err.read().decode()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def links_from(html):
    """Pull the reviewer magic links off the publish screen, as the author would."""
    import re

    return re.findall(r"<code>(http://[^<]+/r/[\w-]+)</code>", html)


@pytest.fixture
def session(live, deck, tmp_path):
    """Author reads in a 10-slide deck, adds three reviewers, publishes."""
    client = Client(live)
    client.post("/new", title="Q3 Board Deck", path=str(deck))

    db = store.connect(str(tmp_path / "preread.db"))
    doc_id = db.execute("SELECT id FROM doc").fetchone()["id"]
    db.close()

    for name in ("ada", "bea", "cy"):
        client.post(f"/doc/{doc_id}/reviewers", name=name)
    _, _, html = client.post(f"/doc/{doc_id}/publish", deadline="2099-01-01T09:00")

    urls = links_from(html)
    assert len(urls) == 3, f"expected three magic links, got {urls}"
    paths = [urllib.parse.urlparse(u).path for u in urls]
    return {
        "client": client,
        "doc_id": doc_id,
        "db": str(tmp_path / "preread.db"),
        "r": dict(zip(("ada", "bea", "cy"), paths)),
    }


def walk(client, token_path, verdicts):
    """Step one reviewer through every block, exactly as the UI makes them."""
    for ordinal in range(BLOCKS):
        kind, body = verdicts.get(ordinal, ("pass", ""))
        client.post(f"{token_path}/b/{ordinal}", kind=kind, body=body)
    client.post(f"{token_path}/submit")


def close_window(session):
    """Let the review deadline pass.

    Moving the deadline into the past is precisely what the passage of time does
    to it, and it beats sleeping through a real one.
    """
    db = store.connect(session["db"])
    db.execute("UPDATE doc SET deadline = 1000 WHERE id = ?", (session["doc_id"],))
    db.commit()
    db.close()


class TestTheWholeThing:
    def test_the_deck_is_read_in_as_ten_slides(self, session):
        client = session["client"]
        _, _, html = client.get(f"{session['r']['ada']}/b/0")
        assert "1 of 10 judged" in html or "0 of 10 judged" in html

    def test_slides_render_as_real_images_over_http(self, session):
        client = session["client"]
        _, _, html = client.get(f"{session['r']['ada']}/b/0")
        import re

        src = re.search(r'<img src="(/media/[^"]+)"', html)
        assert src, "expected the slide to render as an image"
        status, content_type, body = client.get_raw(src.group(1))
        assert (status, content_type) == (200, "image/png")
        assert body.startswith(b"\x89PNG"), "the slide should be a real rendered page"

    def test_exactly_the_planted_blocks_reach_the_room(self, session):
        client, r = session["client"], session["r"]

        # Planted convergence: two reviewers independently block the same slide.
        walk(client, r["ada"], {CONVERGED: ("blocking", "this TAM is invented")})
        walk(client, r["bea"], {CONVERGED: ("blocking", "I don't believe the TAM either")})
        # Planted neglect: one blocking flag nobody ever accepts. Plus noise that
        # must not reach the room — a nit, and a blocker that gets resolved.
        walk(
            client,
            r["cy"],
            {
                NEGLECTED: ("blocking", "the churn number contradicts slide 2"),
                1: ("nit", "typo in the header"),
                8: ("blocking", "minor, will settle offline"),
            },
        )

        # The author works the inbox: resolves one blocker, ignores the other.
        db = store.connect(session["db"])
        settled = db.execute(
            "SELECT v.id FROM verdict v JOIN block b ON b.id = v.block_id"
            " WHERE b.ordinal = 8 AND v.severity = 'blocking'"
        ).fetchone()["id"]
        db.close()
        client.post(f"/doc/{session['doc_id']}/respond", verdict_id=settled, body="fixed in v2")
        client.post(f"{r['cy']}/accept", verdict_id=settled, accepted="1")

        # Before the window closes, the lone unaccepted blocker is still live in
        # the async loop — only the converged block has earned the room so far.
        _, _, html = client.get(f"/doc/{session['doc_id']}/agenda")
        assert "1 of 10 blocks earned time" in html
        assert f"Block {NEGLECTED + 1}" not in html

        close_window(session)
        _, _, html = client.get(f"/doc/{session['doc_id']}/agenda")
        assert f"Block {CONVERGED + 1}" in html
        assert f"Block {NEGLECTED + 1}" in html
        assert "2 of 10 blocks earned time" in html

    def test_the_eight_quiet_blocks_cost_the_meeting_nothing(self, session):
        """The whole product, in one assertion."""
        from preread import resolve

        client, r = session["client"], session["r"]
        walk(client, r["ada"], {CONVERGED: ("blocking", "this TAM is invented")})
        walk(client, r["bea"], {CONVERGED: ("blocking", "I don't believe the TAM either")})
        walk(client, r["cy"], {NEGLECTED: ("blocking", "the churn number is wrong")})
        close_window(session)

        db = store.connect(session["db"])
        agenda = resolve.current_agenda(db, session["doc_id"])
        skipped = resolve.skipped_blocks(db, session["doc_id"])
        db.close()

        assert len(agenda) == 2
        assert [b["ordinal"] for b in skipped] == [0, 1, 2, 4, 5, 7, 8, 9]
        assert len(skipped) == 8

    def test_the_resolved_blocker_never_reaches_the_room(self, session):
        client, r = session["client"], session["r"]
        walk(client, r["ada"], {2: ("blocking", "is this number right?")})
        walk(client, r["bea"], {})
        walk(client, r["cy"], {})

        db = store.connect(session["db"])
        vid = db.execute("SELECT id FROM verdict WHERE severity = 'blocking'").fetchone()["id"]
        db.close()

        client.post(f"/doc/{session['doc_id']}/respond", verdict_id=vid, body="recomputed, it's right")
        client.post(f"{r['ada']}/accept", verdict_id=vid, accepted="1")

        _, _, html = client.get(f"/doc/{session['doc_id']}/agenda")
        assert "Nothing needs the room" in html

    def test_a_rejected_response_puts_it_straight_on_the_agenda(self, session):
        client, r = session["client"], session["r"]
        walk(client, r["ada"], {2: ("blocking", "is this number right?")})
        walk(client, r["bea"], {})
        walk(client, r["cy"], {})

        db = store.connect(session["db"])
        vid = db.execute("SELECT id FROM verdict WHERE severity = 'blocking'").fetchone()["id"]
        db.close()

        client.post(f"/doc/{session['doc_id']}/respond", verdict_id=vid, body="trust me")
        client.post(f"{r['ada']}/accept", verdict_id=vid, accepted="0")

        _, _, html = client.get(f"/doc/{session['doc_id']}/agenda")
        assert "disagreement" in html
        assert "1 of 10 blocks earned time" in html


class TestTheGateOverHttp:
    def test_a_partial_review_cannot_be_submitted(self, session):
        client, r = session["client"], session["r"]
        for ordinal in range(BLOCKS - 1):
            client.post(f"{r['ada']}/b/{ordinal}", kind="pass")
        status, _, body = client.post_raw(f"{r['ada']}/submit")
        assert status == 400
        assert "still need a verdict: 10" in body

    def test_skipping_to_the_finish_screen_bounces_back(self, session):
        client, r = session["client"], session["r"]
        client.post(f"{r['ada']}/b/0", kind="pass")
        _, url, _ = client.get(f"{r['ada']}/done")
        assert url.endswith("/b/1")


class TestBlindnessOverHttp:
    def test_no_reviewer_screen_ever_shows_another_reviewers_words(self, session):
        client, r = session["client"], session["r"]
        walk(client, r["bea"], {CONVERGED: ("blocking", "BEA-PRIVATE-WORDS-XYZZY")})

        for ordinal in range(BLOCKS):
            _, _, html = client.get(f"{r['ada']}/b/{ordinal}")
            assert "BEA-PRIVATE-WORDS-XYZZY" not in html
        walk(client, r["ada"], {})
        _, _, html = client.get(f"{r['ada']}/done")
        assert "BEA-PRIVATE-WORDS-XYZZY" not in html

    def test_convergence_fires_although_neither_reviewer_saw_the_other(self, session):
        """Blind reviewers, seeing system. Both at once — that's the design."""
        from preread import resolve

        client, r = session["client"], session["r"]
        walk(client, r["ada"], {CONVERGED: ("blocking", "the TAM is invented")})
        walk(client, r["bea"], {CONVERGED: ("blocking", "I don't buy the TAM")})
        walk(client, r["cy"], {})

        db = store.connect(session["db"])
        agenda = resolve.current_agenda(db, session["doc_id"])
        db.close()
        assert len(agenda) == 1
        assert agenda[0].reason == "convergence"
        assert agenda[0].flaggers == ("ada", "bea")
