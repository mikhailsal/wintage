"""Reading words: letters that reach out of their cells, signs before a word, narrow screens."""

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
SIGNS = replace(
    FONT,
    glyphs=(
        *FONT.glyphs,
        Glyph("*", (0b1010100, 0b0111000, 0b1010100, 0)),
        Glyph("<", (0b000100000, 0b001010000, 0b010001000, 0)),
        Glyph("-", (0b000100000, 0b000100000, 0b000100000, 0)),
        Glyph("[", (0b111111100, 0b100000100, 0)),
        Glyph("]", (0b100000100, 0b111111100, 0)),
    ),
)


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


@pytest.mark.parametrize(
    ("painted", "seen"),
    [
        ("< COD", "COD"),  # so "^COD$" is this button
        (".. COD", "COD"),  # specks
        (". COD", "COD"),
        ("l COD", "COD"),
        ("* COD", "COD"),
        ("- COD", "- COD"),  # right before the word, but for a blank column
        ("[ ] COD", "[ ] COD"),  # "[" begins as an "H" does
    ],
)
def test_a_sign_a_space_before_a_word_is_read_if_it_begins_as_a_letter(
    painted: str, seen: str
) -> None:
    canvas = Canvas()
    canvas.write((7, 3), painted, SIGNS)
    assert read(SIGNS, canvas) == [seen]


@pytest.mark.parametrize("before", ["", "J "])
def test_a_letter_whose_left_edge_is_another_letter(before: str) -> None:
    edge, stroke = 0b100000100, 0b111111100
    wide = Glyph("Ц", (0, edge, stroke, edge, edge, stroke, edge, 0))  # a blank column first
    font = replace(FONT, glyphs=(*FONT.glyphs, Glyph("J", (edge, stroke, edge)), wide))
    canvas = Canvas()
    canvas.write((7, 3), before + "ЦДА", font)
    assert read(font, canvas) == [before + "ЦДА"]


def test_a_letter_of_two_columns_may_have_any_letter_after_it() -> None:
    narrow = Glyph("j", (0b110000000, 0b011111100))
    font = replace(FONT, glyphs=(*FONT.glyphs, narrow))
    for text in ("jHOCK", "jjOCK", "jACK"):
        canvas = Canvas()
        canvas.write((7, 3), text, font)
        assert read(font, canvas) == [text]


def test_such_a_letter_with_one_after_it_that_reaches_into_it() -> None:
    narrow = Glyph("j", (0b110000000, 0b011111100))
    font = replace(SLANTED, glyphs=(*SLANTED.glyphs, narrow))
    for text in ("jHOCK", "jOCK"):
        canvas = Canvas()
        canvas.write((7, 3), text, font)
        assert read(font, canvas) == [text]


def test_a_slanted_stroke_before_a_text_is_not_guessed() -> None:
    canvas = Canvas()
    canvas.write((8, 3), "I CCCC", SLANTED)
    canvas.dot(7, 11, PAPER)  # the "I" has lost a dot that lies out of its cell
    assert read(SLANTED, canvas) == ["CCCC"]


@pytest.mark.parametrize("width", [1, 2, 3])
def test_a_screen_narrower_than_a_letter(width: int) -> None:
    canvas = Canvas(width=width, height=12)
    for y in range(0, 12, 2):
        canvas.dot(0, y, BLACK)
    assert read(FONT, canvas) == []


def test_of_two_fonts_that_know_as_much_the_one_with_the_longer_text_is_meant() -> None:
    low = replace(
        FONT,
        name="Low",
        glyphs=tuple(replace(g, columns=tuple(c << 1 for c in g.columns)) for g in FONT.glyphs),
        height=HEIGHT + 1,
    )
    canvas = Canvas()
    canvas.write((7, 3), "HOCKPD", FONT)
    canvas.write((90, 20), "OK", FONT, GREY)
    canvas.box((5, 2, 40, 1), BLACK)  # in the cells of the other font only
    for fonts in ([FONT, low], [low, FONT]):
        lines = Reader(fonts).read(canvas.image()).lines
        assert ("OK", 20) in [(line.text, line.region.y) for line in lines]


def test_a_lone_letter_in_a_frame_is_read_in_the_font_whose_cell_fits_there() -> None:
    wide = replace(
        FONT,
        name="Wide",
        glyphs=tuple(replace(glyph, columns=(0, *glyph.columns, 0)) for glyph in FONT.glyphs),
    )
    few = replace(FONT, glyphs=tuple(glyph for glyph in FONT.glyphs if glyph.chars[0] in "HOCK"))
    canvas = Canvas()
    canvas.write((7, 3), "HOCK", FONT)
    canvas.write((60, 3), "HOCKPD", wide)
    canvas.write((50, 20), "K", FONT)
    canvas.box((44, 16, 1, 18), BLACK)  # too near to the cell of the wide font only
    for fonts in ([few, wide], [wide, few]):
        assert "K" in [line.text for line in Reader(fonts).read(canvas.image()).lines]
