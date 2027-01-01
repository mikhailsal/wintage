"""Reading words whose letters reach out of their cells, and signs that stand before a word."""

from __future__ import annotations

from dataclasses import replace

import pytest
from letters import BLACK, GREY, HEIGHT, PAPER, Canvas, make_font, slanted

from wintage.fonts import Font, Glyph
from wintage.image import Region
from wintage.reading import Reader

FONT = make_font()
SLANTED = slanted(FONT)
HOLE = "\N{REPLACEMENT CHARACTER}"
COLON = Glyph(":", (0b100010000, 0))
STAR = Glyph("*", (0b1010100, 0b0111000, 0b1010100, 0))
SIGNS = replace(FONT, glyphs=(*FONT.glyphs, COLON, STAR))


def read(font: Font, canvas: Canvas) -> list[str]:
    return [line.text for line in Reader([font]).read(canvas.image()).lines]


def test_the_slanted_letters_do_reach_out() -> None:
    letter = next(glyph for glyph in SLANTED.glyphs if "H" in glyph.chars)
    assert letter.before
    assert letter.after
    upright = next(glyph for glyph in FONT.glyphs if "H" in glyph.chars)
    assert (letter.width, letter.ink) == (upright.width, upright.ink)


@pytest.mark.parametrize("text", ["HOCKPD", "ДОСКА", "HYDPA OK", "ДА НАРОД", "KlH.P ACID"])
def test_letters_that_draw_into_the_cells_of_their_neighbours(text: str) -> None:
    canvas = Canvas()
    end = canvas.write((7, 3), text, SLANTED)
    (line,) = Reader([FONT, SLANTED]).read(canvas.image()).lines
    assert (line.text, line.region) == (text, Region(7, 3, end - 7, HEIGHT))


def test_a_slanted_stroke_is_no_letter_by_itself() -> None:
    strokes = [glyph for glyph in SLANTED.glyphs if glyph.chars in ("I", "l")]
    assert len(strokes) == 2
    assert not any(glyph.distinct for glyph in strokes)


def test_such_letters_with_a_line_under_the_hot_key() -> None:
    canvas = Canvas()
    canvas.write((7, 3), "HOCKPD", SLANTED, hot=2)
    assert read(SLANTED, canvas) == ["HOCKPD"]


@pytest.mark.parametrize(
    ("place", "side", "left"),
    [
        (0, "before", ""),
        (3, "before", " HH"),  # the third one runs into ink that is not explained
        (6, "before", " HHHHH"),
        (0, "after", ""),
        (3, "after", " HHH"),
        (6, "after", " HHHHHH"),
    ],
)
def test_a_letter_counts_only_with_what_it_draws_out_of_its_cell(
    place: int, side: str, left: str
) -> None:
    canvas = Canvas()
    start = canvas.write((7, 3), "HOCKPD ", SLANTED)
    canvas.write((start, 3), "HHHHHHH", SLANTED)
    letter = next(glyph for glyph in SLANTED.glyphs if "H" in glyph.chars)
    x = start + place * letter.width + (-1 if side == "before" else letter.width)
    (column,) = getattr(letter, side)
    canvas.box((x, 3 + (column & -column).bit_length() - 1, 1, 1), PAPER)
    assert read(SLANTED, canvas) == ["HOCKPD" + left]


def test_ink_in_a_cell_that_no_letter_explains_hides_the_letter() -> None:
    canvas = Canvas()
    canvas.write((7, 3), "HOCKPD HOCKPD", SLANTED)
    canvas.dot(7 + 4 * 6 + 2, 3 + 6, BLACK)
    assert read(SLANTED, canvas) == [f"HOCK{HOLE}HOCKPD"]


@pytest.mark.parametrize("text", [".: HOCKPD :.", ":. HOCKPD", "* HOCKPD"])
def test_signs_a_space_before_a_word_belong_to_it(text: str) -> None:
    canvas = Canvas()
    end = canvas.write((7, 3), text, SIGNS)
    (line,) = Reader([SIGNS]).read(canvas.image()).lines
    assert line.text == text
    if text[-1] == "D":
        assert line.region == Region(7, 3, end - 7, HEIGHT)


@pytest.mark.parametrize("speck", [".", ":", "l"])
def test_a_speck_or_a_line_of_a_picture_before_a_word_does_not(speck: str) -> None:
    canvas = Canvas()
    canvas.write((7, 3), f"{speck} HOCKPD", SIGNS)
    assert read(SIGNS, canvas) == ["HOCKPD"]


def test_a_letter_of_two_columns_may_have_any_letter_after_it() -> None:
    narrow = Glyph("j", (0b110000000, 0b011111100))
    font = replace(FONT, glyphs=(*FONT.glyphs, narrow))
    for text in ("jHOCK", "jjOCK", "jACK"):
        canvas = Canvas()
        canvas.write((7, 3), text, font)
        assert read(font, canvas) == [text]


def test_a_letter_in_two_fonts_is_of_the_one_that_writes_more() -> None:
    wide = replace(
        FONT,
        name="Wide",
        glyphs=tuple(replace(glyph, columns=(0, *glyph.columns, 0)) for glyph in FONT.glyphs),
    )
    canvas = Canvas()
    canvas.write((7, 3), "HOCKPD", FONT)
    canvas.write((90, 20), "K", FONT, GREY)
    for fonts in ([FONT, wide], [wide, FONT]):
        lines = Reader(fonts).read(canvas.image()).lines
        assert [(line.text, line.region.x) for line in lines] == [("HOCKPD", 7), ("K", 90)]
