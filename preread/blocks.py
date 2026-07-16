"""Cutting a document into blocks — the unit a reviewer renders a verdict on.

Deterministic and structural on purpose. A model could cut prose more cleverly,
but then reviewers would be flagging against chunks nobody chose and nobody can
explain. Instead: follow the author's own structure, show them the result, and
let them fix what we got wrong with `merge` and `split_at`.

Precedence is headings, then list items, then paragraphs. Headings win because
they are the author stating where their argument turns. Slides never come through
here — a slide is already a block.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_TOP_LEVEL_ITEM = re.compile(r"^(?:[-*+]|\d+[.)])\s+(.*)$")

# A document is an agenda only if most of it is list items. At or below half, a
# document with a list in it is still prose with a list in it.
_LIST_DOMINANCE = 0.5


@dataclass(frozen=True)
class Segment:
    """A candidate block. Gets an ordinal only once the author publishes."""

    text: str
    title: str | None = None


def segment(document: str) -> list[Segment]:
    """Cut a prose document into candidate blocks."""
    lines = document.splitlines()
    if any(_HEADING.match(line) for line in lines):
        return _by_headings(lines)
    if _is_mostly_a_list(lines):
        return _by_list_items(lines)
    return _by_paragraphs(document)


def merge(segments: Sequence[Segment], first: int, second: int) -> list[Segment]:
    """Join two adjacent blocks, keeping the first one's title."""
    if second != first + 1:
        raise ValueError(f"can only merge adjacent blocks, got {first} and {second}")
    if not 0 <= first and second < len(segments):
        raise ValueError(f"blocks {first} and {second} out of range")

    a, b = segments[first], segments[second]
    joined = "\n\n".join(part for part in (a.text, b.text) if part)
    out = list(segments)
    out[first : second + 1] = [replace(a, text=joined)]
    return out


def split_at(segments: Sequence[Segment], index: int, offset: int) -> list[Segment]:
    """Cut one block in two at a character offset. The tail loses the title."""
    if not 0 <= index < len(segments):
        raise ValueError(f"block {index} out of range")

    target = segments[index]
    head, tail = target.text[:offset].strip(), target.text[offset:].strip()
    if not head or not tail:
        raise ValueError("split would leave an empty block")

    out = list(segments)
    out[index : index + 1] = [replace(target, text=head), Segment(tail)]
    return out


def _by_headings(lines: list[str]) -> list[Segment]:
    segments: list[Segment] = []
    title: str | None = None
    body: list[str] = []

    def flush():
        text = "\n".join(body).strip()
        # A heading with no body still becomes a block: an empty section is
        # exactly the sort of thing a reviewer should get to flag.
        if title is not None or text:
            segments.append(Segment(text, title))

    for line in lines:
        heading = _HEADING.match(line)
        if heading:
            flush()
            title, body = heading.group(2).strip(), []
        else:
            body.append(line)
    flush()
    return segments


def _by_list_items(lines: list[str]) -> list[Segment]:
    segments: list[Segment] = []
    current: list[str] | None = None

    def flush():
        if current:
            segments.append(Segment("\n".join(current).rstrip()))

    for line in lines:
        item = _TOP_LEVEL_ITEM.match(line)
        if item:
            flush()
            current = [item.group(1)]
        elif not line.strip():
            continue
        elif line[0].isspace():
            # Indented: a nested bullet or a wrapped line. Rides along with its item.
            if current is not None:
                current.append(line)
        else:
            # Flush-left prose ends the list. It stands as its own block rather
            # than getting absorbed into whichever item happened to precede it.
            flush()
            current = None
            segments.append(Segment(line.strip()))

    flush()
    return segments


def _by_paragraphs(document: str) -> list[Segment]:
    chunks = re.split(r"\n\s*\n", document)
    return [Segment(text) for chunk in chunks if (text := chunk.strip())]


def _is_mostly_a_list(lines: list[str]) -> bool:
    # Only flush-left lines get a vote. Indented lines are nested bullets or
    # wrapped text, which belong to an item and shouldn't count against it.
    voters = [line for line in lines if line.strip() and not line[0].isspace()]
    if not voters:
        return False
    items = sum(1 for line in voters if _TOP_LEVEL_ITEM.match(line))
    return items / len(voters) > _LIST_DOMINANCE
