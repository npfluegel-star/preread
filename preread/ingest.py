"""Turning a file into reviewable blocks.

Decks come in as PDF, where a page is already a block and no segmentation
judgement is needed. Prose goes through blocks.segment().

We do not parse PPTX or Keynote. Every one of those tools exports PDF in one
click, and Office XML parsing is a large amount of work that would buy this tool
nothing it doesn't already have.
"""

from collections.abc import Iterable
from pathlib import Path

from .blocks import Segment, segment

IMAGE = "image"
PROSE = "prose"

PROSE_SUFFIXES = frozenset({".md", ".markdown", ".txt", ".text"})
# Rasterizing at 2x keeps slide small print legible, which matters when we're
# asking someone to render a real verdict on what's there.
SLIDE_SCALE = 2.0


class Unsupported(Exception):
    """A file we deliberately decline, with a way forward in the message."""


def ingest(path: str | Path, media_dir: str | Path) -> tuple[str, list[Segment]]:
    """Read a document into (kind, blocks). Slide images land under media_dir."""
    path = Path(path)
    if not path.is_file():
        raise Unsupported(f"no such file: {path}")

    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return IMAGE, _slides(path, Path(media_dir))
    if suffix in PROSE_SUFFIXES:
        return PROSE, segment(path.read_text(encoding="utf-8"))
    if suffix in {".pptx", ".ppt", ".key"}:
        raise Unsupported(
            f"{suffix} isn't supported — export the deck to PDF first "
            "(Keynote, PowerPoint and Google Slides all do this in one step)"
        )
    raise Unsupported(f"don't know how to read {suffix or path.name}")


def _slides(pdf: Path, media_dir: Path) -> list[Segment]:
    import pymupdf

    out = media_dir / pdf.stem
    out.mkdir(parents=True, exist_ok=True)
    matrix = pymupdf.Matrix(SLIDE_SCALE, SLIDE_SCALE)

    try:
        document = pymupdf.open(pdf)
    except Exception as exc:  # pymupdf raises its own error types for bad files
        raise Unsupported(f"{pdf.name} isn't a readable PDF: {exc}") from exc

    segments = []
    with document:
        if document.page_count == 0:
            raise Unsupported(f"{pdf.name} has no pages")
        for index, page in enumerate(document, start=1):
            image = out / f"page-{index:03d}.png"
            page.get_pixmap(matrix=matrix).save(image)
            # content is the image path; the block IS the slide, not its text.
            segments.append(Segment(str(image.relative_to(media_dir)), f"Slide {index}"))
    return segments


def describe(kind: str, segments: Iterable[Segment]) -> str:
    """One line for the author's publish screen."""
    count = len(list(segments))
    noun = "slide" if kind == IMAGE else "block"
    return f"{count} {noun}{'' if count == 1 else 's'}"
