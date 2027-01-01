"""Reading words: letters that reach out of their cells, signs before a word, narrow screens."""

from __future__ import annotations

from dataclasses import replace

import pytest
from letters import BLACK, HEIGHT, PAPER, Canvas, make_font, slanted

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
    return read_with([font], canvas)


def read_with(fonts: list[Font], canvas: Canvas) -> list[str]:
    return [line.text for line in Reader(fonts).read(canvas.image()).lines]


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


@pytest.mark.parametrize("order", [1, -1])
def test_so_it_is_if_both_fonts_begin_the_letter_in_the_same_place(order: int) -> None:
    wide = replace(
        FONT,
        name="Wide",
        glyphs=tuple(replace(glyph, columns=(*glyph.columns, 0)) for glyph in FONT.glyphs),
    )
    canvas = Canvas()
    canvas.write((7, 3), "HOCK", FONT)
    canvas.write((50, 20), "K", FONT)
    canvas.box((61, 16, 1, 18), BLACK)  # within the margin of the wide cell only
    assert read_with([FONT, wide][::order], canvas) == ["HOCK", "K"]


@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize("label", ["OK", "Ж", "HOK", "K CA"])
def test_a_text_elsewhere_does_not_decide_in_which_font_a_label_is_read(
    label: str, order: int
) -> None:
    other = {"O": "0", "Ж": "ж", "H": "h", "K": "k"}  # the same pictures, a dot further right
    shifted = [
        replace(g, columns=(0, *g.columns[:-1]), chars=other.get(g.chars[0], g.chars))
        for g in FONT.glyphs
    ]
    one = replace(FONT, glyphs=tuple(g for g in FONT.glyphs if g.chars != "D"))
    two = replace(FONT, glyphs=tuple(g for g in shifted if "P" not in g.chars))
    lines = []
    for font, text in ((one, "CAPCAPCAP"), (two, "CADCADCAD")):  # each only in this font
        canvas = Canvas()
        canvas.write((7, 3), "CACA", FONT)
        canvas.write((60, 3), text, font)
        canvas.write((7, 20), label, FONT)
        found = Reader([one, two][::order]).read(canvas.image()).lines
        lines.append([(line.text, line.region) for line in found if line.region.y == 20])
    assert len(lines[0]) == 1
    assert lines[0] == lines[1]


@pytest.mark.parametrize("drawing", [(5, 5, 2, 1), (6, 3, 1, 4)])
@pytest.mark.parametrize("sign", ["[", "I"])
def test_a_sign_whose_upper_end_touches_a_drawing_is_left_out(
    sign: str, drawing: tuple[int, int, int, int]
) -> None:
    edge, stroke = 0b100000100, 0b111111100
    serif = Glyph("I", (edge, stroke, edge, 0))
    plain = [glyph for glyph in SIGNS.glyphs if "I" not in glyph.chars]
    font = replace(SIGNS, glyphs=(*plain, serif))
    canvas = Canvas()
    canvas.write((7, 3), f"{sign} OK", font, hot=0)
    canvas.write((80, 3), "HOCK", font)
    canvas.box(drawing, BLACK)
    assert read(font, canvas) == ["OK", "HOCK"]


def test_a_letter_with_a_lost_dot_is_not_read_after_a_sign_either() -> None:
    bracket = next(glyph for glyph in SIGNS.glyphs if glyph.chars == "[")
    font = replace(SLANTED, glyphs=(*SLANTED.glyphs, bracket))
    canvas = Canvas()
    canvas.write((7, 3), "[ CODAC", font)
    assert read_with([FONT, font], canvas) == ["[ CODAC"]
    canvas.dot(44, 6, PAPER)  # out of the cell of the last letter
    assert read_with([FONT, font], canvas) == ["[ CODA"]


TALL = Glyph("Б", (0b111111111, 0b100010001, 0b111110001, 0))


def test_a_sign_is_read_with_a_word_whose_first_letter_something_touches() -> None:
    font = replace(SIGNS, glyphs=(*SIGNS.glyphs, TALL))
    canvas = Canvas()
    canvas.write((7, 3), "[ БОСК", font)
    canvas.box((12, 2, 9, 1), BLACK)
    assert read(font, canvas) == ["[ БОСК"]


def test_a_sign_right_under_a_line_is_left_out() -> None:
    bracket = Glyph("[", (0b111111111, 0b100010001, 0))
    font = replace(FONT, glyphs=(*FONT.glyphs, bracket, TALL))
    canvas = Canvas()
    canvas.write((7, 3), "[ DOCK", font)
    assert read(font, canvas) == ["[ DOCK"]
    canvas.box((3, 2, 60, 1), BLACK)
    assert read(font, canvas) == ["DOCK"]


def test_a_stroke_before_a_word_is_not_an_i_of_its_own() -> None:
    bar = 0b111111100
    strokes = (Glyph("l", (bar, bar, 0, 0)), Glyph("I", (0, bar, bar, 0, 0, 0)))
    font = replace(FONT, glyphs=(*(g for g in FONT.glyphs if g.chars not in ("I", "l")), *strokes))
    canvas = Canvas()
    canvas.write((7, 3), "I HOCK", font)
    assert read(font, canvas) == ["l", "HOCK"]  # so "^HOCK$" is this text
