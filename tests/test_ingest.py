"""Reading real files into blocks.

The PDF path is exercised against actual rendered pages rather than a mock,
because the thing that breaks here is real files, not our idea of them.
"""

import pytest

from preread.ingest import IMAGE, PROSE, Unsupported, describe, ingest


@pytest.fixture
def deck(tmp_path):
    """A real 3-page PDF, built the way a deck export would arrive."""
    import pymupdf

    path = tmp_path / "q3-deck.pdf"
    doc = pymupdf.open()
    for i in range(1, 4):
        page = doc.new_page()
        page.insert_text((72, 72), f"Slide {i}: the thesis", fontsize=24)
    doc.save(path)
    doc.close()
    return path


class TestDecks:
    def test_each_pdf_page_becomes_one_block(self, deck, tmp_path):
        kind, segments = ingest(deck, tmp_path / "media")
        assert kind == IMAGE
        assert len(segments) == 3

    def test_slides_are_titled_in_document_order(self, deck, tmp_path):
        _, segments = ingest(deck, tmp_path / "media")
        assert [s.title for s in segments] == ["Slide 1", "Slide 2", "Slide 3"]

    def test_pages_are_rendered_to_real_images(self, deck, tmp_path):
        media = tmp_path / "media"
        _, segments = ingest(deck, media)
        for s in segments:
            image = media / s.text
            assert image.exists()
            assert image.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    def test_block_content_is_a_path_relative_to_the_media_root(self, deck, tmp_path):
        # Absolute paths would leak this machine's layout into the database and
        # break the moment the media directory moves.
        _, segments = ingest(deck, tmp_path / "media")
        assert segments[0].text == "q3-deck/page-001.png"

    def test_an_empty_pdf_is_refused(self, tmp_path):
        # Hand-written rather than built with pymupdf, which refuses to *save* a
        # zero-page document but will happily open one.
        path = tmp_path / "empty.pdf"
        path.write_bytes(
            b"%PDF-1.4\n"
            b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
            b"2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\n"
            b"trailer<</Root 1 0 R>>\n"
        )
        with pytest.raises(Unsupported, match="no pages"):
            ingest(path, tmp_path / "media")

    def test_a_corrupt_pdf_is_refused_rather_than_crashing(self, tmp_path):
        path = tmp_path / "truncated.pdf"
        path.write_bytes(b"not a pdf at all")
        with pytest.raises(Unsupported, match="isn't a readable PDF"):
            ingest(path, tmp_path / "media")


class TestProse:
    def test_a_memo_is_segmented_by_its_headings(self, tmp_path):
        path = tmp_path / "memo.md"
        path.write_text("# Thesis\nBuy.\n\n# Risks\nNo moat.\n")
        kind, segments = ingest(path, tmp_path / "media")
        assert kind == PROSE
        assert [s.title for s in segments] == ["Thesis", "Risks"]

    def test_a_plain_text_agenda_splits_at_its_items(self, tmp_path):
        path = tmp_path / "agenda.txt"
        path.write_text("- Approve budget\n- Hire two\n")
        _, segments = ingest(path, tmp_path / "media")
        assert [s.text for s in segments] == ["Approve budget", "Hire two"]


class TestRefusals:
    @pytest.mark.parametrize("suffix", [".pptx", ".ppt", ".key"])
    def test_native_deck_formats_point_at_the_pdf_export(self, tmp_path, suffix):
        path = tmp_path / f"deck{suffix}"
        path.write_bytes(b"whatever")
        with pytest.raises(Unsupported, match="export the deck to PDF"):
            ingest(path, tmp_path / "media")

    def test_an_unknown_format_is_refused_by_name(self, tmp_path):
        path = tmp_path / "sheet.xlsx"
        path.write_bytes(b"whatever")
        with pytest.raises(Unsupported, match=".xlsx"):
            ingest(path, tmp_path / "media")

    def test_a_missing_file_is_refused(self, tmp_path):
        with pytest.raises(Unsupported, match="no such file"):
            ingest(tmp_path / "ghost.pdf", tmp_path / "media")


class TestDescribe:
    def test_counts_slides_for_decks(self, deck, tmp_path):
        kind, segments = ingest(deck, tmp_path / "media")
        assert describe(kind, segments) == "3 slides"

    def test_singular_reads_correctly(self, tmp_path):
        path = tmp_path / "memo.md"
        path.write_text("One thought.")
        assert describe(*ingest(path, tmp_path / "media")) == "1 block"
