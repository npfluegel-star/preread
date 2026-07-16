"""Persistence, and the one place the blindness invariant is enforced.

Reviewers must never see each other's verdicts. That property is what keeps flags
honest — a reviewer who can see that a partner passed block 4 will not flag block
4 — and it is the difference between this tool and a comment thread. So it is
enforced here, at the data layer, rather than in routes: a route can forget to
filter, but a reviewer-facing accessor that structurally cannot return another
reviewer's rows has nothing to forget.

Every public function is classified in SURFACE. The test suite fails closed on any
unclassified addition, so a new accessor cannot quietly join the reviewer surface
without someone deciding it belongs there.
"""

import secrets
import sqlite3
import time
from collections.abc import Iterable
from pathlib import Path

from .blocks import Segment
from .model import Acceptance, Response, Verdict

DRAFTING = "drafting"
OPEN = "open"

# Who may call what. REVIEWER accessors are scoped to a single reviewer_id and
# must never return rows attributable to anyone else. AUTHOR accessors serve the
# doc owner, who may see flags raised at them but never how anyone voted overall.
SURFACE = {
    "connect": "setup",
    "create_doc": "author",
    "add_blocks": "author",
    "add_reviewer": "author",
    "publish": "author",
    "close": "author",
    "doc": "author",
    "blocks": "shared",
    "reviewer_by_token": "shared",
    "record_verdict": "reviewer",
    "my_verdicts": "reviewer",
    "my_untouched_blocks": "reviewer",
    "my_open_flags": "reviewer",
    "submit_review": "reviewer",
    "accept": "reviewer",
    "flags_for_author": "author",
    "respond": "author",
    "reviewer_progress": "author",
    "review_record": "author",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS doc (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    owner TEXT NOT NULL,
    deadline REAL,
    state TEXT NOT NULL DEFAULT 'drafting'
);
CREATE TABLE IF NOT EXISTS block (
    id INTEGER PRIMARY KEY,
    doc_id INTEGER NOT NULL REFERENCES doc(id),
    ordinal INTEGER NOT NULL,
    kind TEXT NOT NULL,
    title TEXT,
    content TEXT NOT NULL,
    UNIQUE (doc_id, ordinal)
);
CREATE TABLE IF NOT EXISTS reviewer (
    id INTEGER PRIMARY KEY,
    doc_id INTEGER NOT NULL REFERENCES doc(id),
    name TEXT NOT NULL,
    token TEXT NOT NULL UNIQUE,
    submitted_at REAL
);
CREATE TABLE IF NOT EXISTS verdict (
    id INTEGER PRIMARY KEY,
    block_id INTEGER NOT NULL REFERENCES block(id),
    reviewer_id INTEGER NOT NULL REFERENCES reviewer(id),
    kind TEXT NOT NULL,
    severity TEXT,
    body TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    UNIQUE (block_id, reviewer_id)
);
CREATE TABLE IF NOT EXISTS response (
    id INTEGER PRIMARY KEY,
    verdict_id INTEGER NOT NULL REFERENCES verdict(id),
    body TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS acceptance (
    id INTEGER PRIMARY KEY,
    verdict_id INTEGER NOT NULL REFERENCES verdict(id),
    accepted INTEGER NOT NULL,
    created_at REAL NOT NULL
);
"""


def connect(path: str | Path = ":memory:") -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA)
    return db


# --- author: building and publishing a doc ---------------------------------


def create_doc(db, title: str, owner: str) -> int:
    cur = db.execute("INSERT INTO doc (title, owner) VALUES (?, ?)", (title, owner))
    db.commit()
    return cur.lastrowid


def add_blocks(db, doc_id: int, segments: Iterable[Segment], kind: str = "prose") -> list[int]:
    ids = []
    for ordinal, seg in enumerate(segments):
        cur = db.execute(
            "INSERT INTO block (doc_id, ordinal, kind, title, content) VALUES (?, ?, ?, ?, ?)",
            (doc_id, ordinal, kind, seg.title, seg.text),
        )
        ids.append(cur.lastrowid)
    db.commit()
    return ids


def add_reviewer(db, doc_id: int, name: str) -> str:
    """Mint a reviewer's magic link. The token is the identity — there are no accounts."""
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO reviewer (doc_id, name, token) VALUES (?, ?, ?)", (doc_id, name, token))
    db.commit()
    return token


def publish(db, doc_id: int, deadline: float) -> None:
    db.execute("UPDATE doc SET state = ?, deadline = ? WHERE id = ?", (OPEN, deadline, doc_id))
    db.commit()


def close(db, doc_id: int) -> None:
    db.execute("UPDATE doc SET state = 'closed' WHERE id = ?", (doc_id,))
    db.commit()


def doc(db, doc_id: int) -> sqlite3.Row | None:
    return db.execute("SELECT * FROM doc WHERE id = ?", (doc_id,)).fetchone()


def blocks(db, doc_id: int) -> list[sqlite3.Row]:
    """The material itself. Not a verdict, so safe for everyone."""
    return db.execute("SELECT * FROM block WHERE doc_id = ? ORDER BY ordinal", (doc_id,)).fetchall()


def reviewer_by_token(db, token: str) -> sqlite3.Row | None:
    return db.execute("SELECT * FROM reviewer WHERE token = ?", (token,)).fetchone()


# --- reviewer: strictly scoped to one reviewer_id --------------------------


def record_verdict(db, reviewer_id: int, block_id: int, kind: str, severity=None, body="") -> int:
    """Record or replace this reviewer's verdict on one block."""
    db.execute(
        "INSERT INTO verdict (block_id, reviewer_id, kind, severity, body, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (block_id, reviewer_id) DO UPDATE SET"
        " kind = excluded.kind, severity = excluded.severity,"
        " body = excluded.body, created_at = excluded.created_at",
        (block_id, reviewer_id, kind, severity, body, time.time()),
    )
    db.commit()
    row = db.execute(
        "SELECT id FROM verdict WHERE block_id = ? AND reviewer_id = ?", (block_id, reviewer_id)
    ).fetchone()
    return row["id"]


def my_verdicts(db, reviewer_id: int) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT * FROM verdict WHERE reviewer_id = ? ORDER BY block_id", (reviewer_id,)
    ).fetchall()


def my_untouched_blocks(db, reviewer_id: int) -> list[sqlite3.Row]:
    """Blocks this reviewer hasn't judged yet. Drives the completeness gate."""
    return db.execute(
        "SELECT b.* FROM block b"
        " JOIN reviewer r ON r.doc_id = b.doc_id"
        " WHERE r.id = ?"
        "   AND NOT EXISTS (SELECT 1 FROM verdict v WHERE v.block_id = b.id AND v.reviewer_id = r.id)"
        " ORDER BY b.ordinal",
        (reviewer_id,),
    ).fetchall()


def my_open_flags(db, reviewer_id: int) -> list[sqlite3.Row]:
    """This reviewer's flags plus the author's latest reply, for the accept step."""
    return db.execute(
        "SELECT v.*, b.ordinal, b.title AS block_title,"
        "  (SELECT body FROM response WHERE verdict_id = v.id ORDER BY created_at DESC LIMIT 1)"
        "    AS author_response,"
        "  (SELECT accepted FROM acceptance WHERE verdict_id = v.id ORDER BY created_at DESC LIMIT 1)"
        "    AS accepted"
        " FROM verdict v JOIN block b ON b.id = v.block_id"
        " WHERE v.reviewer_id = ? AND v.kind = 'flag'"
        " ORDER BY b.ordinal",
        (reviewer_id,),
    ).fetchall()


def submit_review(db, reviewer_id: int) -> None:
    """Mark a reviewer done. The gate is enforced in review.py, not here."""
    db.execute("UPDATE reviewer SET submitted_at = ? WHERE id = ?", (time.time(), reviewer_id))
    db.commit()


def accept(db, reviewer_id: int, verdict_id: int, accepted: bool) -> None:
    """The flagger's second key. Scoped so nobody can resolve someone else's flag."""
    owns = db.execute(
        "SELECT 1 FROM verdict WHERE id = ? AND reviewer_id = ?", (verdict_id, reviewer_id)
    ).fetchone()
    if not owns:
        raise PermissionError("only the flagger may accept or reject a response")
    db.execute(
        "INSERT INTO acceptance (verdict_id, accepted, created_at) VALUES (?, ?, ?)",
        (verdict_id, 1 if accepted else 0, time.time()),
    )
    db.commit()


# --- author: the private flag inbox ----------------------------------------


def flags_for_author(db, doc_id: int) -> list[sqlite3.Row]:
    """Flags raised at the author, with who raised them — they need the 1:1 chat.

    Deliberately excludes pass verdicts: the author gets to see objections, not a
    tally of who waved everything through.
    """
    return db.execute(
        "SELECT v.*, r.name AS reviewer_name, b.ordinal, b.title AS block_title,"
        "  (SELECT accepted FROM acceptance WHERE verdict_id = v.id ORDER BY created_at DESC LIMIT 1)"
        "    AS accepted"
        " FROM verdict v"
        " JOIN reviewer r ON r.id = v.reviewer_id"
        " JOIN block b ON b.id = v.block_id"
        " WHERE b.doc_id = ? AND v.kind = 'flag'"
        " ORDER BY b.ordinal, v.id",
        (doc_id,),
    ).fetchall()


def respond(db, verdict_id: int, body: str) -> None:
    """The author's reply. Note what this does not do: clear the flag."""
    db.execute(
        "INSERT INTO response (verdict_id, body, created_at) VALUES (?, ?, ?)",
        (verdict_id, body, time.time()),
    )
    db.commit()


def reviewer_progress(db, doc_id: int) -> list[sqlite3.Row]:
    """Who has finished — counts only, never which way anyone voted."""
    return db.execute(
        "SELECT r.id, r.name, r.submitted_at,"
        "  (SELECT COUNT(*) FROM verdict v WHERE v.reviewer_id = r.id) AS judged,"
        "  (SELECT COUNT(*) FROM block b WHERE b.doc_id = r.doc_id) AS total"
        " FROM reviewer r WHERE r.doc_id = ? ORDER BY r.name",
        (doc_id,),
    ).fetchall()


def review_record(db, doc_id: int) -> tuple[list[Verdict], list[Response], list[Acceptance]]:
    """The whole record, shaped for escalate.agenda().

    This is the one accessor that sees across reviewers, and that is the design:
    the system counts what the people cannot see. It feeds the pure rule and the
    author's agenda — never a reviewer's screen.
    """
    verdicts = [
        Verdict(
            id=row["id"],
            block_id=row["block_id"],
            reviewer_id=row["reviewer_name"],
            kind=row["kind"],
            severity=row["severity"],
            body=row["body"],
        )
        for row in db.execute(
            "SELECT v.*, r.name AS reviewer_name FROM verdict v"
            " JOIN reviewer r ON r.id = v.reviewer_id"
            " JOIN block b ON b.id = v.block_id"
            " WHERE b.doc_id = ?",
            (doc_id,),
        )
    ]
    responses = [
        Response(row["verdict_id"], row["body"])
        for row in db.execute(
            "SELECT rs.* FROM response rs JOIN verdict v ON v.id = rs.verdict_id"
            " JOIN block b ON b.id = v.block_id WHERE b.doc_id = ?",
            (doc_id,),
        )
    ]
    acceptances = [
        Acceptance(row["verdict_id"], bool(row["accepted"]))
        for row in db.execute(
            "SELECT a.* FROM acceptance a JOIN verdict v ON v.id = a.verdict_id"
            " JOIN block b ON b.id = v.block_id WHERE b.doc_id = ? ORDER BY a.created_at, a.id",
            (doc_id,),
        )
    ]
    return verdicts, responses, acceptances
