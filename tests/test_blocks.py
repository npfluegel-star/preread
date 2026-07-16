"""Segmentation is the unit of review, so the boundary matters.

Cut too coarse and a reviewer flags a whole page; too fine and they flag a
sentence. These rules are deterministic on purpose — the author sees the result
and fixes the 10% we get wrong, which is only possible if the split is
predictable enough to be worth correcting.
"""

from preread.blocks import merge, segment, split_at


def texts(segments):
    return [s.text for s in segments]


def titles(segments):
    return [s.title for s in segments]


class TestHeadings:
    """Headings win when present — they're the author's own structure."""

    def test_splits_at_markdown_headings(self):
        doc = "# Thesis\nWe should buy.\n\n# Risks\nThey have no moat.\n"
        assert titles(segment(doc)) == ["Thesis", "Risks"]
        assert texts(segment(doc)) == ["We should buy.", "They have no moat."]

    def test_heading_levels_all_count_as_boundaries(self):
        doc = "# A\none\n\n## B\ntwo\n\n### C\nthree\n"
        assert titles(segment(doc)) == ["A", "B", "C"]

    def test_preamble_before_the_first_heading_is_its_own_block(self):
        doc = "Some framing.\n\n# Thesis\nWe should buy.\n"
        assert titles(segment(doc)) == [None, "Thesis"]
        assert texts(segment(doc)) == ["Some framing.", "We should buy."]

    def test_a_heading_with_no_body_still_becomes_a_block(self):
        # An empty section is exactly the kind of thing worth flagging.
        doc = "# Thesis\n\n# Risks\nThey have no moat.\n"
        assert titles(segment(doc)) == ["Thesis", "Risks"]
        assert texts(segment(doc)) == ["", "They have no moat."]

    def test_paragraphs_within_a_section_stay_together(self):
        doc = "# Thesis\nOne.\n\nTwo.\n\nThree.\n"
        assert len(segment(doc)) == 1
        assert texts(segment(doc)) == ["One.\n\nTwo.\n\nThree."]

    def test_a_hash_inside_prose_is_not_a_heading(self):
        doc = "# Thesis\nWe rank #1 in the category.\n"
        assert len(segment(doc)) == 1


class TestListItems:
    """An agenda is a list, and each item is a thing to review."""

    def test_splits_a_bare_list_at_top_level_items(self):
        doc = "- Approve budget\n- Hire two engineers\n- Kill the Q3 project\n"
        assert texts(segment(doc)) == [
            "Approve budget",
            "Hire two engineers",
            "Kill the Q3 project",
        ]

    def test_numbered_lists_split_the_same_way(self):
        doc = "1. Approve budget\n2. Hire two engineers\n"
        assert texts(segment(doc)) == ["Approve budget", "Hire two engineers"]

    def test_nested_bullets_stay_with_their_parent(self):
        doc = "- Approve budget\n  - engineering\n  - marketing\n- Hire two engineers\n"
        assert texts(segment(doc)) == [
            "Approve budget\n  - engineering\n  - marketing",
            "Hire two engineers",
        ]

    def test_headings_beat_lists_when_both_are_present(self):
        doc = "# Agenda\n- one\n- two\n\n# Notes\n- three\n"
        assert titles(segment(doc)) == ["Agenda", "Notes"]

    def test_prose_with_an_incidental_list_splits_as_paragraphs(self):
        # One list buried in prose doesn't make the doc an agenda.
        doc = "We looked at three things.\n\n- a\n- b\n\nAnd concluded nothing.\n"
        assert len(segment(doc)) == 3


class TestParagraphs:
    def test_falls_back_to_blank_line_paragraphs(self):
        doc = "First point.\n\nSecond point.\n\nThird point.\n"
        assert texts(segment(doc)) == ["First point.", "Second point.", "Third point."]

    def test_single_paragraph_is_one_block(self):
        assert texts(segment("Just one thought.")) == ["Just one thought."]

    def test_runs_of_blank_lines_do_not_create_empty_blocks(self):
        doc = "First.\n\n\n\nSecond.\n"
        assert texts(segment(doc)) == ["First.", "Second."]

    def test_empty_document_yields_no_blocks(self):
        assert segment("") == []
        assert segment("   \n\n  \n") == []


class TestAuthorAdjustments:
    """The author fixes what the rules get wrong. That's the whole safety valve."""

    def test_merge_joins_adjacent_segments(self):
        segments = segment("One.\n\nTwo.\n\nThree.\n")
        merged = merge(segments, 0, 1)
        assert texts(merged) == ["One.\n\nTwo.", "Three."]

    def test_merge_keeps_the_first_title(self):
        segments = segment("# A\none\n\n# B\ntwo\n")
        assert titles(merge(segments, 0, 1)) == ["A"]

    def test_merge_refuses_non_adjacent_segments(self):
        # Reordering a doc is not a merge. Blocks must stay in document order.
        segments = segment("One.\n\nTwo.\n\nThree.\n")
        try:
            merge(segments, 0, 2)
        except ValueError:
            return
        raise AssertionError("expected merge of non-adjacent segments to be refused")

    def test_split_at_breaks_one_segment_into_two(self):
        segments = segment("One. Two.")
        assert texts(split_at(segments, 0, 5)) == ["One.", "Two."]

    def test_split_at_refuses_a_cut_that_would_make_an_empty_block(self):
        segments = segment("One.")
        for offset in (0, 4):
            try:
                split_at(segments, 0, offset)
            except ValueError:
                continue
            raise AssertionError(f"expected empty-block split at {offset} to be refused")

    def test_adjustments_do_not_mutate_the_original(self):
        segments = segment("One.\n\nTwo.\n")
        before = list(segments)
        merge(segments, 0, 1)
        split_at(segments, 0, 2)
        assert segments == before
