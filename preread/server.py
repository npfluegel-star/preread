"""HTTP routing over the rest of the package.

Identity is the link: a reviewer's token is their whole credential, so reviewer
routes resolve a token to exactly one reviewer and then only ever call
reviewer-scoped accessors. There is no session and nothing to log into.

Author routes are unauthenticated on purpose — this binds to loopback and the
author is whoever is at the machine. That is a v1 decision, not an oversight, and
it is the thing to revisit before this is ever reachable from anywhere else.
"""

import re
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import ingest, resolve, review, store, views
from .blocks import Segment, merge
from .model import BLOCKING, FLAG, NIT, PASS

# 8765 is Ambient's brain and 8780 is the italiano trainer. Neither is ours.
PORT = 8790
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}

ROUTES = []


def route(method, pattern):
    compiled = re.compile(f"^{pattern}$")

    def register(fn):
        ROUTES.append((method, compiled, fn))
        return fn

    return register


class Redirect(Exception):
    def __init__(self, location):
        self.location = location


class Fault(Exception):
    def __init__(self, message, code=400):
        self.message, self.code = message, code


# --- author -----------------------------------------------------------------


@route("GET", "/")
def home(ctx):
    docs = ctx.db.execute("SELECT * FROM doc ORDER BY id DESC").fetchall()
    return views.home(docs, ctx.query.get("error", [""])[0])


@route("POST", "/new")
def create(ctx):
    title = ctx.form.get("title", [""])[0].strip()
    path = ctx.form.get("path", [""])[0].strip()
    if not title or not path:
        raise Redirect("/?error=Give+it+a+title+and+a+path")
    try:
        kind, segments = ingest.ingest(Path(path).expanduser(), ctx.media)
    except ingest.Unsupported as exc:
        raise Redirect("/?error=" + urllib.parse.quote(str(exc))) from exc
    if not segments:
        raise Redirect("/?error=" + urllib.parse.quote(f"{path} has nothing to review"))

    doc_id = store.create_doc(ctx.db, title, "author")
    store.add_blocks(ctx.db, doc_id, segments, kind)
    raise Redirect(f"/doc/{doc_id}")


@route("GET", r"/doc/(\d+)")
def draft(ctx, doc_id):
    doc = _doc(ctx, doc_id)
    if doc["state"] != store.DRAFTING:
        raise Redirect(f"/doc/{doc_id}/inbox")
    return views.draft(doc, store.blocks(ctx.db, doc["id"]), _reviewers(ctx, doc["id"]),
                       ctx.query.get("error", [""])[0])


@route("POST", r"/doc/(\d+)/merge")
def merge_blocks(ctx, doc_id):
    doc = _drafting(ctx, doc_id)
    index = int(ctx.form.get("index", ["-1"])[0])
    rows = store.blocks(ctx.db, doc["id"])
    segments = [Segment(r["content"], r["title"]) for r in rows]
    try:
        merged = merge(segments, index, index + 1)
    except ValueError as exc:
        raise Redirect(f"/doc/{doc_id}?error=" + urllib.parse.quote(str(exc))) from exc

    ctx.db.execute("DELETE FROM block WHERE doc_id = ?", (doc["id"],))
    store.add_blocks(ctx.db, doc["id"], merged, rows[0]["kind"])
    raise Redirect(f"/doc/{doc_id}")


@route("POST", r"/doc/(\d+)/reviewers")
def add_reviewer(ctx, doc_id):
    doc = _drafting(ctx, doc_id)
    name = ctx.form.get("name", [""])[0].strip()
    if not name:
        raise Redirect(f"/doc/{doc_id}?error=Reviewers+need+a+name")
    store.add_reviewer(ctx.db, doc["id"], name)
    raise Redirect(f"/doc/{doc_id}")


@route("POST", r"/doc/(\d+)/publish")
def publish(ctx, doc_id):
    doc = _drafting(ctx, doc_id)
    raw = ctx.form.get("deadline", [""])[0]
    try:
        deadline = datetime.fromisoformat(raw).timestamp()
    except ValueError as exc:
        raise Redirect(f"/doc/{doc_id}?error=That+deadline+didn%27t+parse") from exc
    if not _reviewers(ctx, doc["id"]):
        raise Redirect(f"/doc/{doc_id}?error=Add+a+reviewer+first")
    store.publish(ctx.db, doc["id"], deadline)
    return views.links(doc, _reviewers(ctx, doc["id"]))


@route("GET", r"/doc/(\d+)/inbox")
def inbox(ctx, doc_id):
    doc = _doc(ctx, doc_id)
    return views.inbox(
        doc,
        resolve.author_inbox(ctx.db, doc["id"]),
        store.reviewer_progress(ctx.db, doc["id"]),
        len(resolve.current_agenda(ctx.db, doc["id"])),
    )


@route("POST", r"/doc/(\d+)/respond")
def respond(ctx, doc_id):
    doc = _doc(ctx, doc_id)
    try:
        resolve.respond(ctx.db, doc["id"], int(ctx.form["verdict_id"][0]), ctx.form.get("body", [""])[0])
    except (ValueError, KeyError) as exc:
        raise Fault(f"that reply didn't go through: {exc}") from exc
    raise Redirect(f"/doc/{doc_id}/inbox")


@route("GET", r"/doc/(\d+)/agenda")
def agenda(ctx, doc_id):
    doc = _doc(ctx, doc_id)
    return views.agenda(
        doc, resolve.agenda_view(ctx.db, doc["id"]), resolve.skipped_blocks(ctx.db, doc["id"])
    )


# --- reviewer ---------------------------------------------------------------


@route("GET", r"/r/([\w-]+)")
def review_start(ctx, token):
    reviewer, doc = _reviewer(ctx, token)
    block = review.next_block(ctx.db, reviewer["id"])
    if block is None:
        raise Redirect(f"/r/{token}/done")
    raise Redirect(f"/r/{token}/b/{block['ordinal']}")


@route("GET", r"/r/([\w-]+)/b/(\d+)")
def review_show(ctx, token, ordinal):
    reviewer, doc = _reviewer(ctx, token)
    block = _block(ctx, doc, int(ordinal))
    judged, total = review.progress(ctx.db, reviewer["id"])
    existing = next(
        (v for v in store.my_verdicts(ctx.db, reviewer["id"]) if v["block_id"] == block["id"]), None
    )
    return views.review_block(
        doc, block, judged, total, token, existing, ctx.query.get("error", [""])[0]
    )


@route("POST", r"/r/([\w-]+)/b/(\d+)")
def review_judge(ctx, token, ordinal):
    reviewer, doc = _reviewer(ctx, token)
    block = _block(ctx, doc, int(ordinal))
    choice = ctx.form.get("kind", [""])[0]
    body = ctx.form.get("body", [""])[0]

    kind, severity = (PASS, None) if choice == PASS else (FLAG, choice)
    if choice not in (PASS, BLOCKING, NIT):
        raise Fault(f"unknown verdict {choice!r}")
    try:
        review.judge(ctx.db, reviewer["id"], block["id"], kind, severity, body)
    except review.InvalidVerdict as exc:
        raise Redirect(f"/r/{token}/b/{ordinal}?error=" + urllib.parse.quote(str(exc))) from exc

    following = _block_after(ctx, doc, int(ordinal))
    raise Redirect(f"/r/{token}/b/{following}" if following is not None else f"/r/{token}/done")


@route("GET", r"/r/([\w-]+)/done")
def review_finish(ctx, token):
    reviewer, doc = _reviewer(ctx, token)
    untouched = store.my_untouched_blocks(ctx.db, reviewer["id"])
    if untouched:
        # The gate, at the door: you don't get the finish screen while any block
        # is unjudged, however you arrived here.
        raise Redirect(f"/r/{token}/b/{untouched[0]['ordinal']}")
    return views.review_done(
        doc, token, store.my_open_flags(ctx.db, reviewer["id"]), reviewer["submitted_at"]
    )


@route("POST", r"/r/([\w-]+)/submit")
def review_submit(ctx, token):
    reviewer, doc = _reviewer(ctx, token)
    try:
        review.submit(ctx.db, reviewer["id"])
    except review.Incomplete as exc:
        raise Fault(str(exc)) from exc
    raise Redirect(f"/r/{token}/done")


@route("POST", r"/r/([\w-]+)/accept")
def review_accept(ctx, token):
    reviewer, doc = _reviewer(ctx, token)
    try:
        resolve.accept(
            ctx.db, reviewer["id"], int(ctx.form["verdict_id"][0]), ctx.form["accepted"][0] == "1"
        )
    except PermissionError as exc:
        raise Fault("that isn't your flag to close", 403) from exc
    except (KeyError, ValueError) as exc:
        raise Fault(f"that didn't go through: {exc}") from exc
    raise Redirect(f"/r/{token}/done")


# --- media ------------------------------------------------------------------


@route("GET", r"/media/(.+)")
def media(ctx, rest):
    root = ctx.media.resolve()
    try:
        path = (root / urllib.parse.unquote(rest)).resolve()
    except OSError as exc:
        raise Fault("no such file", 404) from exc
    # Containment check against the resolved path: without it, ../ walks out of
    # the media root and this route serves the whole filesystem.
    if not path.is_relative_to(root) or not path.is_file():
        raise Fault("no such file", 404)
    if path.suffix.lower() not in MIME:
        raise Fault("no such file", 404)
    return path.read_bytes(), MIME[path.suffix.lower()]


# --- plumbing ---------------------------------------------------------------


def _doc(ctx, doc_id):
    doc = store.doc(ctx.db, int(doc_id))
    if doc is None:
        raise Fault("no such document", 404)
    return doc


def _drafting(ctx, doc_id):
    doc = _doc(ctx, doc_id)
    if doc["state"] != store.DRAFTING:
        raise Fault("this document is already published", 409)
    return doc


def _reviewer(ctx, token):
    reviewer = store.reviewer_by_token(ctx.db, token)
    if reviewer is None:
        raise Fault("that link isn't valid", 404)
    doc = store.doc(ctx.db, reviewer["doc_id"])
    if doc["state"] == store.DRAFTING:
        raise Fault("this document hasn't been published yet", 409)
    return reviewer, doc


def _block(ctx, doc, ordinal):
    row = ctx.db.execute(
        "SELECT * FROM block WHERE doc_id = ? AND ordinal = ?", (doc["id"], ordinal)
    ).fetchone()
    if row is None:
        raise Fault("no such block", 404)
    return row


def _block_after(ctx, doc, ordinal):
    row = ctx.db.execute(
        "SELECT ordinal FROM block WHERE doc_id = ? AND ordinal > ? ORDER BY ordinal LIMIT 1",
        (doc["id"], ordinal),
    ).fetchone()
    return row["ordinal"] if row else None


def _reviewers(ctx, doc_id):
    rows = ctx.db.execute(
        "SELECT * FROM reviewer WHERE doc_id = ? ORDER BY name", (doc_id,)
    ).fetchall()
    return [{"name": r["name"], "link": f"{ctx.base}/r/{r['token']}"} for r in rows]


class Context:
    def __init__(self, db, media, base, query, form):
        self.db, self.media, self.base = db, media, base
        self.query, self.form = query, form


def dispatch(db, media, base, method, path, query, form):
    """Route one request. Returns (status, content_type, body)."""
    path_matched = False
    for verb, pattern, handler in ROUTES:
        match = pattern.match(path)
        if not match:
            continue
        path_matched = True
        if verb != method:
            continue  # A GET and a POST commonly share a path; keep looking.
        ctx = Context(db, media, base, query, form)
        try:
            result = handler(ctx, *match.groups())
        except Redirect as r:
            return 303, r.location, b""
        except Fault as f:
            return f.code, "text/html", views.error(f.message, f.code)
        if isinstance(result, tuple):
            body, content_type = result
            return 200, content_type, body
        return 200, "text/html", result
    if path_matched:
        return 405, "text/html", views.error("method not allowed", 405)
    return 404, "text/html", views.error("no such page", 404)


def handler_class(db_path, media):
    media = Path(media)
    media.mkdir(parents=True, exist_ok=True)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def _handle(self, method):
            parsed = urllib.parse.urlparse(self.path)
            form = {}
            if method == "POST":
                length = int(self.headers.get("Content-Length") or 0)
                form = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8"))
            # One connection per request keeps this dead simple and honest about
            # what it is: a local tool for a handful of people, not a service.
            db = store.connect(db_path)
            try:
                status, content_type, body = dispatch(
                    db,
                    media,
                    f"http://{self.headers.get('Host', f'127.0.0.1:{PORT}')}",
                    method,
                    parsed.path,
                    urllib.parse.parse_qs(parsed.query),
                    form,
                )
            finally:
                db.close()

            self.send_response(status)
            if status == 303:
                self.send_header("Location", content_type)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


def serve(db_path="preread.db", media="media", port=PORT):
    server = ThreadingHTTPServer(("127.0.0.1", port), handler_class(db_path, media))
    print(f"preread on http://127.0.0.1:{port}")
    server.serve_forever()


if __name__ == "__main__":
    serve()
