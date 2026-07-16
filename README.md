# preread

The meeting is the escalation tier, not the venue.

Meetings burn their most expensive minutes walking a room through material nobody
had a problem with. Pre-reads are supposed to fix that and mostly don't, because
"no comments" is ambiguous — it means both *I read this and it's fine* and *I
skimmed it at 11pm*. Nobody can safely skip a slide on that signal, so the room
walks every slide anyway.

preread makes every reviewer render an explicit verdict on every block, sends the
flags privately to the author, and puts only what survives on the agenda.

## How it works

**Every block gets a verdict.** Pass or Flag, on every slide, section, or agenda
item. You can't submit while anything is untouched. So "unflagged" means a person
actually signed off — which is what makes skipping it in the room defensible.

**Reviewers are blind to each other; the system sees everything.** Nobody can see
that a partner passed block 4 before deciding whether to flag it. But the system
counts across all reviewers, so three people independently hitting block 7
escalates it without any of them knowing the others existed. Independent
agreement is evidence a problem is real rather than one person's taste.

**Flags go to the author, privately.** Most get cleared 1:1 and never reach the
room. Nits go on a fix-list and never reach it at all.

**The author never holds the only key.** Private-to-author has an obvious hole: it
hands the person with the most incentive to bury an inconvenient flag sole
authority to close it. So resolution takes two keys — the author responds, the
*flagger* accepts.

**A block earns the room's time three ways:**

| | |
|---|---|
| **Disagreement** | The flagger read the author's response and rejected it. Escalates immediately. |
| **Convergence** | 2+ reviewers independently blocked it while blind to each other. Escalates immediately. |
| **Neglect** | The window closed with a blocking flag still unaccepted. |

Anything unresolved fails toward the room. Wrongly escalating wastes some meeting
time; wrongly dropping kills a real concern silently, which is the failure this
tool exists to prevent.

## Running it

```bash
python3 -m preread.server        # http://127.0.0.1:8790
python3 -m pytest tests/ -q      # 154 tests
```

Author flow: give it a title and a path (PDF, Markdown, or text) → check the
block boundaries → add reviewers → publish. You get one unguessable link per
person; send them out. The link *is* the identity — there are no accounts.

Decks come in as PDF. Keynote, PowerPoint, and Google Slides all export it in one
click, and parsing Office XML would buy this nothing.

## Shape of it

- `escalate.py` — the rule. A pure function, `(verdicts, responses, acceptances, now) → agenda`.
  No I/O, no clock, no model. This is the whole product and it was built first.
- `store.py` — persistence, and the sole enforcement point for the blindness
  invariant. Every accessor is classified in `SURFACE`; the tests fail closed on
  anything unclassified.
- `blocks.py` — deterministic prose segmentation (headings → list items →
  paragraphs), with author merge/split.
- `ingest.py` — PDF pages → PNGs; prose → segments.
- `review.py` — verdicts and the completeness gate.
- `resolve.py` — the two-key loop, and the agenda (recomputed every time, never
  stored, so it can't go stale behind a late acceptance).
- `views.py` / `server.py` — rendering and routing, kept apart.

## Known gaps

**Rubber-stamping is the real risk and v1 doesn't solve it.** A forced verdict on
40 blocks invites clicking Pass forty times, which would make "unflagged"
ambiguous again by a different route. Dwell-time instrumentation is the obvious
lever, but building it before we know the problem is real is speculation — the
dogfood is what tells us.

**Severity gaming.** People will mislabel nits as Blocking to buy airtime.
Accepted for v1; visible in a dogfood if it's real.

**Author routes are unauthenticated.** This binds to loopback and the author is
whoever's at the machine. Fine locally and over Tailscale; the thing to fix
before it's reachable from anywhere else.
