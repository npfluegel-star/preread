"""HTML rendering. Kept apart from routing so each file has one job.

The reviewer screen is the only one that really matters. It shows exactly one
block and two buttons, because the whole ask is "render a verdict on this thing"
and anything else on screen is an invitation to skim.
"""

import html
from typing import Any

from .model import CONVERGENCE, DISAGREEMENT, NEGLECT

CSS = """
:root {
  --bg: #fbfbfa; --fg: #1a1a19; --dim: #6b6b66; --line: #e3e3df;
  --card: #ffffff; --accent: #1a1a19; --flag: #b4472e; --nit: #8a6d1f; --pass: #2d6a4f;
}
@media (prefers-color-scheme: dark) {
  :root { --bg: #16161a; --fg: #ececea; --dim: #9a9a94; --line: #2e2e34;
          --card: #1e1e23; --accent: #ececea; --flag: #e5836a; --nit: #d6b45c; --pass: #6ec49a; }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg);
  font: 16px/1.55 ui-sans-serif, -apple-system, "Segoe UI", system-ui, sans-serif; }
main { max-width: 62rem; margin: 0 auto; padding: 2rem 1.25rem 5rem; }
h1 { font-size: 1.5rem; margin: 0 0 .25rem; letter-spacing: -0.01em; }
h2 { font-size: 1.05rem; margin: 2rem 0 .75rem; }
a { color: inherit; }
.dim { color: var(--dim); font-size: .875rem; }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 10px;
  padding: 1.1rem 1.25rem; margin: .75rem 0; }
.block { min-height: 14rem; display: flex; align-items: center; justify-content: center;
  padding: 2rem; }
.block img { max-width: 100%; height: auto; border-radius: 4px; }
.block .prose { width: 100%; white-space: pre-wrap; font-size: 1.05rem; }
.bar { height: 4px; background: var(--line); border-radius: 2px; overflow: hidden; margin: .5rem 0 1.5rem; }
.bar > i { display: block; height: 100%; background: var(--accent); }
button, .btn { font: inherit; padding: .6rem 1.1rem; border-radius: 7px; cursor: pointer;
  border: 1px solid var(--line); background: var(--card); color: var(--fg); text-decoration: none;
  display: inline-block; }
button.primary { background: var(--accent); color: var(--bg); border-color: var(--accent); }
textarea, input[type=text], input[type=datetime-local] { font: inherit; width: 100%; padding: .55rem .7rem;
  border: 1px solid var(--line); border-radius: 7px; background: var(--bg); color: var(--fg); }
textarea { min-height: 5rem; resize: vertical; }
.row { display: flex; gap: .6rem; flex-wrap: wrap; align-items: center; }
.spread { display: flex; justify-content: space-between; align-items: baseline; gap: 1rem; }
.tag { font-size: .72rem; text-transform: uppercase; letter-spacing: .06em; padding: .15rem .45rem;
  border-radius: 4px; border: 1px solid currentColor; }
.flag { color: var(--flag); } .nit { color: var(--nit); } .pass { color: var(--pass); }
.err { color: var(--flag); }
table { width: 100%; border-collapse: collapse; font-size: .9rem; }
td, th { text-align: left; padding: .4rem .5rem; border-bottom: 1px solid var(--line); }
code { background: var(--bg); padding: .1rem .3rem; border-radius: 4px; font-size: .85em;
  word-break: break-all; }
.quiet { border-style: dashed; color: var(--dim); }
"""

REASON_COPY = {
    CONVERGENCE: "Two or more reviewers independently blocked this, without seeing each other.",
    DISAGREEMENT: "The author responded and the flagger did not accept it.",
    NEGLECT: "The review window closed with this still unaccepted.",
}


def e(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def page(title: str, body: str) -> bytes:
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title><style>{CSS}</style></head><body><main>{body}</main></body></html>""".encode()


def block_body(block, media_prefix="/media/") -> str:
    if block["kind"] == "image":
        return f'<div class="card block"><img src="{media_prefix}{e(block["content"])}" alt=""></div>'
    title = f"<h2>{e(block['title'])}</h2>" if block["title"] else ""
    return f'<div class="card block"><div class="prose">{title}{e(block["content"])}</div></div>'


# --- reviewer ---------------------------------------------------------------


def review_block(doc, block, judged, total, token, existing, error="") -> bytes:
    """One block, two buttons. Deliberately nothing else to look at."""
    pct = int(100 * judged / total) if total else 0
    prior = ""
    if existing:
        kind = existing["severity"] or "pass"
        prior = f'<p class="dim">You already marked this <span class="tag {e(kind)}">{e(kind)}</span>. Answering again replaces it.</p>'
    err = f'<p class="err">{e(error)}</p>' if error else ""
    return page(
        f"{doc['title']} — block {block['ordinal'] + 1}",
        f"""
<div class="spread"><h1>{e(doc['title'])}</h1>
<span class="dim">{judged} of {total} judged</span></div>
<div class="bar"><i style="width:{pct}%"></i></div>
{block_body(block)}
{prior}{err}
<form method="post" class="card">
  <div class="row"><button class="primary" name="kind" value="pass">Pass</button>
  <span class="dim">No problem here — this costs the meeting nothing.</span></div>
  <hr style="border:0;border-top:1px solid var(--line);margin:1.1rem 0">
  <label class="dim" for="body">Or say what's wrong:</label>
  <textarea id="body" name="body" placeholder="What's the problem?"></textarea>
  <div class="row" style="margin-top:.7rem">
    <button name="kind" value="blocking" class="flag">Flag — blocking</button>
    <button name="kind" value="nit" class="nit">Flag — nit</button>
  </div>
  <p class="dim" style="margin-bottom:0"><b>Blocking</b> means you can't sign off; it goes to the author
  privately, and reaches the meeting only if it isn't resolved. <b>Nit</b> goes on the author's fix-list
  and never takes meeting time.</p>
</form>
<p class="dim">Nobody else can see your verdicts, and you can't see theirs.</p>
""",
    )


def review_done(doc, token, flags, submitted) -> bytes:
    if flags:
        rows = "".join(
            f"""<div class="card"><div class="spread">
<span><span class="tag {e(f['severity'])}">{e(f['severity'])}</span>
&nbsp;Block {f['ordinal'] + 1}{' — ' + e(f['block_title']) if f['block_title'] else ''}</span></div>
<p style="margin:.5rem 0">{e(f['body'])}</p>
{_response_block(f, token)}</div>"""
            for f in flags
        )
        flag_section = f"<h2>Your flags</h2>{rows}"
    else:
        flag_section = '<p class="dim">You flagged nothing. Nothing here needs your time again.</p>'

    banner = (
        '<p class="card" style="border-color:var(--pass)">Submitted. The author has your flags.</p>'
        if submitted
        else f"""<form method="post" action="/r/{e(token)}/submit" class="card">
<button class="primary">Submit review</button>
<span class="dim">You've judged every block.</span></form>"""
    )
    return page(
        f"{doc['title']} — done",
        f"""<h1>{e(doc['title'])}</h1>
<p class="dim">Every block has your verdict.</p>{banner}{flag_section}
<p class="dim">A blocking flag you leave unanswered goes on the agenda by default —
silence sends it to the room rather than dropping it.</p>""",
    )


def _response_block(flag, token) -> str:
    if flag["severity"] == "nit":
        return '<p class="dim">On the author\'s fix-list. Nothing more for you to do.</p>'
    if flag["accepted"] == 1:
        return '<p class="dim pass">You accepted the author\'s response. Closed.</p>'
    if flag["author_response"] is None:
        return '<p class="dim">Waiting on the author.</p>'
    accepted_before = flag["accepted"] == 0
    note = (
        '<p class="dim err">You rejected this. It\'s on the agenda.</p>' if accepted_before else ""
    )
    return f"""<div class="card" style="margin:.6rem 0 0">
<p class="dim" style="margin-top:0">The author replied:</p>
<p style="margin:.3rem 0">{e(flag['author_response'])}</p>
{note}
<form method="post" action="/r/{e(token)}/accept" class="row">
  <input type="hidden" name="verdict_id" value="{flag['id']}">
  <button name="accepted" value="1" class="pass">That settles it</button>
  <button name="accepted" value="0" class="flag">It doesn't — discuss it</button>
</form></div>"""


# --- author -----------------------------------------------------------------


def home(docs, error="") -> bytes:
    rows = (
        "".join(
            f"""<tr><td><a href="/doc/{d['id']}">{e(d['title'])}</a></td>
<td class="dim">{e(d['state'])}</td></tr>"""
            for d in docs
        )
        or '<tr><td class="dim" colspan="2">Nothing yet.</td></tr>'
    )
    err = f'<p class="err">{e(error)}</p>' if error else ""
    return page(
        "preread",
        f"""<h1>preread</h1>
<p class="dim">Everyone renders a verdict on every block. The meeting only gets what survives.</p>
{err}
<form method="post" action="/new" class="card">
  <h2 style="margin-top:0">New document</h2>
  <p><input type="text" name="title" placeholder="Title" required></p>
  <p><input type="text" name="path" placeholder="/path/to/deck.pdf or memo.md" required></p>
  <p class="dim">PDF, Markdown or text. Export Keynote/PowerPoint/Slides to PDF first.</p>
  <button class="primary">Read it in</button>
</form>
<h2>Documents</h2><table>{rows}</table>""",
    )


def draft(doc, blocks, reviewers, error="") -> bytes:
    items = "".join(
        f"""<div class="card"><div class="spread">
<b>{i + 1}. {e(b['title'] or 'Untitled block')}</b>
<span class="row">
<form method="post" action="/doc/{doc['id']}/merge"><input type="hidden" name="index" value="{i}">
<button {'disabled' if i == len(blocks) - 1 else ''}>Merge with next</button></form>
</span></div>
<p class="dim" style="margin:.4rem 0 0">{e(_preview(b))}</p></div>"""
        for i, b in enumerate(blocks)
    )
    people = "".join(f"<li>{e(r['name'])} — <code>{e(r['link'])}</code></li>" for r in reviewers)
    err = f'<p class="err">{e(error)}</p>' if error else ""
    return page(
        f"{doc['title']} — setup",
        f"""<h1>{e(doc['title'])}</h1>
<p class="dim">Check the blocks before you send it out — this is the unit people flag.</p>
{err}
<h2>Blocks ({len(blocks)})</h2>{items}
<h2>Reviewers</h2>
<ul>{people or '<li class="dim">Nobody yet.</li>'}</ul>
<form method="post" action="/doc/{doc['id']}/reviewers" class="card row">
  <input type="text" name="name" placeholder="Name" required style="flex:1">
  <button>Add reviewer</button>
</form>
<h2>Publish</h2>
<form method="post" action="/doc/{doc['id']}/publish" class="card">
  <label class="dim" for="deadline">Review deadline — unaccepted blocking flags go to the agenda at this time.</label>
  <p><input type="datetime-local" id="deadline" name="deadline" required></p>
  <button class="primary" {'disabled' if not reviewers else ''}>Publish and send links</button>
  {'<span class="dim">Add a reviewer first.</span>' if not reviewers else ''}
</form>""",
    )


def inbox(doc, box, progress, agenda_count) -> bytes:
    blocking = "".join(_inbox_flag(doc, f) for f in box["blocking"]) or (
        '<p class="dim">Nothing open.</p>'
    )
    nits = "".join(
        f'<li>Block {f["ordinal"] + 1} — {e(f["body"])} <span class="dim">({e(f["reviewer_name"])})</span></li>'
        for f in box["nits"]
    )
    who = "".join(
        f"""<tr><td>{e(p['name'])}</td><td class="dim">{p['judged']}/{p['total']}</td>
<td class="dim">{'submitted' if p['submitted_at'] else 'in progress'}</td></tr>"""
        for p in progress
    )
    return page(
        f"{doc['title']} — inbox",
        f"""<div class="spread"><h1>{e(doc['title'])}</h1>
<a class="btn" href="/doc/{doc['id']}/agenda">Agenda ({agenda_count})</a></div>
<p class="dim">Flags raised at you, privately. Clear them here and they never reach the room.</p>
<h2>Blocking ({len(box['blocking'])})</h2>{blocking}
<h2>Resolved ({len(box['resolved'])})</h2>
<p class="dim">{len(box['resolved'])} cleared without a meeting.</p>
<h2>Fix-list ({len(box['nits'])})</h2>
<ul>{nits or '<li class="dim">Nothing.</li>'}</ul>
<h2>Reviewers</h2><table>{who}</table>""",
    )


def _inbox_flag(doc, f) -> str:
    state = (
        '<p class="dim err">Rejected — this is on the agenda.</p>'
        if f["accepted"] == 0
        else '<p class="dim">Waiting on the flagger to accept.</p>'
    )
    return f"""<div class="card"><div class="spread">
<b>Block {f['ordinal'] + 1}{' — ' + e(f['block_title']) if f['block_title'] else ''}</b>
<span class="dim">{e(f['reviewer_name'])}</span></div>
<p style="margin:.5rem 0">{e(f['body'])}</p>{state}
<form method="post" action="/doc/{doc['id']}/respond">
  <input type="hidden" name="verdict_id" value="{f['id']}">
  <textarea name="body" placeholder="Reply to {e(f['reviewer_name'])}…"></textarea>
  <div class="row" style="margin-top:.5rem"><button>Send reply</button>
  <span class="dim">Only {e(f['reviewer_name'])} can close this.</span></div>
</form></div>"""


def agenda(doc, items, skipped) -> bytes:
    if items:
        body = "".join(
            f"""<div class="card"><div class="spread">
<b>Block {i['ordinal'] + 1}{' — ' + e(i['title']) if i['title'] else ''}</b>
<span class="tag flag">{e(i['reason'])}</span></div>
<p class="dim">{e(REASON_COPY[i['reason']])} Raised by {e(', '.join(i['flaggers']))}.</p>
{''.join(_concern(c) for c in i['concerns'])}</div>"""
            for i in items
        )
    else:
        body = '<div class="card"><b>Nothing needs the room.</b><p class="dim">Every flag was resolved. Cancel the meeting.</p></div>'
    return page(
        f"{doc['title']} — agenda",
        f"""<h1>Agenda — {e(doc['title'])}</h1>
<p class="dim">{len(items)} of {len(items) + len(skipped)} blocks earned time.
The other {len(skipped)} are signed off and don't get discussed.</p>
{body}
<h2>Skipped ({len(skipped)})</h2>
<div class="card quiet">{e(', '.join(str(b['ordinal'] + 1) for b in skipped)) or 'None'}</div>""",
    )


def _concern(c) -> str:
    reply = (
        f'<p class="dim" style="margin:.2rem 0 0">Author: {e(c["response"])}</p>'
        if c["response"]
        else '<p class="dim" style="margin:.2rem 0 0">No response.</p>'
    )
    return f"""<div class="card" style="margin:.5rem 0 0">
<p style="margin:0"><b>{e(c['name'])}:</b> {e(c['body'])}</p>{reply}</div>"""


def links(doc, reviewers) -> bytes:
    rows = "".join(f"<li>{e(r['name'])} — <code>{e(r['link'])}</code></li>" for r in reviewers)
    return page(
        f"{doc['title']} — links",
        f"""<h1>Published</h1>
<p class="dim">Send each person their own link. The link is their identity — there are no accounts.</p>
<ul>{rows}</ul>
<p><a class="btn" href="/doc/{doc['id']}/inbox">Go to your inbox</a></p>""",
    )


def error(message, code=400) -> bytes:
    return page("preread", f'<h1>{code}</h1><p class="err">{e(message)}</p><p><a href="/">Home</a></p>')


def _preview(block) -> str:
    if block["kind"] == "image":
        return block["content"]
    text = block["content"].strip().replace("\n", " ")
    return text[:140] + ("…" if len(text) > 140 else "") or "(empty)"
