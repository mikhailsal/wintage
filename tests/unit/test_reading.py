"""Reading a graphics screen painted with letters of our own, the way Windows paints them."""

from __future__ import annotations

from dataclasses import replace

import pytest
from letters import BLACK, GREY, HEIGHT, PAPER, WHITE, Canvas, make_font

from wintage.fonts import Font, Glyph
from wintage.image import Region
from wintage.reading import Reader

FONT = make_font()
BOLD = FONT.emboldened()


@pytest.fixture(scope="module")
def reader() -> Reader:
    return Reader([FONT, BOLD])


def read(reader: Reader, canvas: Canvas) -> list[str]:
    return [line.text for line in reader.read(canvas.image()).lines]


def with_a_blank_before(char: str) -> Font:
    """Return the font with this letter one column further in its cell, as Windows has its "I"."""
    old = next(glyph for glyph in FONT.glyphs if char in glyph.chars)
    new = replace(old, columns=(0, *old.columns[:-1]))
    return replace(FONT, glyphs=tuple(new if glyph is old else glyph for glyph in FONT.glyphs))


def test_lines_come_with_their_places_and_the_alphabet_of_the_word(reader: Reader) -> None:
    canvas = Canvas()
    end = canvas.write((7, 3), "ДОСКА PYO.", FONT)
    canvas.write((20, 20), "HYDPA", FONT, WHITE)
    canvas.write((90, 20), "ЖAPKO", FONT)
    first, second, third = reader.read(canvas.image()).lines
    assert (first.text, first.region) == ("ДОСКА PYO.", Region(7, 3, end - 7, HEIGHT))
    assert (second.text, second.region) == ("HYDPA", Region(20, 20, 30, HEIGHT))
    assert third.text == "ЖАРКО"  # painted with Latin twins: all Cyrillic, as the first letter


def test_menus_titles_and_disabled_buttons(reader: Reader) -> None:
    canvas = Canvas()
    canvas.write((5, 2), "ДОСКА", FONT, hot=1)
    canvas.box((70, 0, 60, 14), BLACK)
    canvas.write((75, 2), "ЖАРКО", BOLD, WHITE)
    canvas.write((6, 21), "HYDPA", FONT, WHITE)  # disabled: a white edge under grey letters
    canvas.write((5, 20), "HYDPA", FONT, GREY)
    assert read(reader, canvas) == ["ДОСКА", "ЖАРКО", "HYDPA"]


def test_a_text_that_two_fonts_can_read_comes_once() -> None:
    similar = Font("Other", FONT.height, FONT.ascent, bold=False, glyphs=FONT.glyphs[:-2])
    canvas = Canvas()
    canvas.write((5, 3), "ДОСКА", FONT)
    assert read(Reader([FONT, similar]), canvas) == ["ДОСКА"]


def test_fonts_that_draw_a_text_alike_all_count() -> None:
    latin = tuple(Glyph(g.chars[0], g.columns) for g in FONT.glyphs if g.chars[0] < "\x7f")
    russian = tuple(Glyph(g.chars[-1], g.columns) for g in FONT.glyphs if g.chars[-1] > "\x7f")
    fonts = [
        Font(name, FONT.height, FONT.ascent, bold=False, glyphs=glyphs)
        for name, glyphs in (("Latin", latin), ("Russian", russian))
    ]
    canvas = Canvas()
    canvas.write((5, 3), "СОНАР", FONT)
    canvas.write((5, 20), "ДОСКА", FONT)
    for order in (fonts, fonts[::-1]):
        screen = Reader(order).read(canvas.image())
        assert len(screen.lines) == 2
        for text in ("СОНАР", "COHAP"):  # Cyrillic, then Latin
            assert screen.contains(text)
            assert screen.find(text)


def test_the_dotted_frame_of_a_focused_button_is_not_in_the_way(reader: Reader) -> None:
    canvas = Canvas()
    canvas.write((5, 20), "ЖАРКО", FONT)
    canvas.write((20, 3), "ДА", FONT)
    for x in range(10, 44, 2):
        canvas.dot(x, 3, BLACK)
        canvas.dot(x + 1, 13, BLACK)
    assert read(reader, canvas) == ["ДА", "ЖАРКО"]


def test_a_covered_letter_is_unknown_never_another_one(reader: Reader) -> None:
    canvas = Canvas()
    canvas.write((5, 20), "ДОСКА", FONT)
    canvas.write((5, 3), "ДОСКА", FONT)
    canvas.box((18, 5, 4, 3), BLACK)  # something lies over the third letter
    assert read(reader, canvas) == ["ДО\N{REPLACEMENT CHARACTER}КА", "ДОСКА"]


def test_a_short_or_a_covered_text_alone_on_the_screen(reader: Reader) -> None:
    canvas = Canvas()
    canvas.write((60, 20), "OK", FONT)
    canvas.write((5, 3), "ДОСКА", BOLD)  # a real word, but in another font
    assert read(reader, canvas) == ["ДОСКА", "OK"]
    canvas = Canvas()
    canvas.write((5, 3), "ДОСКА", FONT)
    canvas.box((18, 5, 4, 3), BLACK)
    assert read(reader, canvas) == ["ДО\N{REPLACEMENT CHARACTER}КА"]


def test_a_line_of_which_a_letter_is_known_now_and_then_is_not_text(reader: Reader) -> None:
    canvas = Canvas()
    canvas.write((5, 3), "ДОСКА ДОСКА", FONT)
    canvas.write((5, 20), "ДОСКА ДОСКА", FONT)
    (line, _under) = reader.read(canvas.image()).lines
    for letter in (1, 3, 7, 9):  # as another font has them that is much like this one
        canvas.box((line.starts[letter], 5, 4, 3), BLACK)
    assert read(reader, canvas) == ["ДОСКА ДОСКА"]
    twice = Canvas()
    twice.write((5, 3), "ДОСКА ДОСКАДОСКА", FONT)
    for letter in (1, 8):  # two things lie over it
        twice.box((line.starts[letter], 5, 4, 3), BLACK)
    assert read(reader, twice) == [
        "Д\N{REPLACEMENT CHARACTER}СКА ДО\N{REPLACEMENT CHARACTER}КАДОСКА"
    ]
    short = Canvas()
    short.write((60, 20), "ДОСКА", FONT)
    short.write((5, 3), "ДОС", FONT)
    short.box((line.starts[1], 5, 4, 3), BLACK)
    assert read(reader, short) == ["ДОСКА"]


def test_strokes_before_a_text_are_read_once(reader: Reader) -> None:
    canvas = Canvas()
    text = "HYDPA" + "l" * 13 + "OK"
    canvas.write((5, 3), text, FONT)
    (line,) = reader.read(canvas.image()).lines
    assert line.text == text
    assert list(line.starts) == sorted(set(line.starts))


def test_a_line_longer_than_pythons_stack() -> None:
    narrow = Font("Narrow", 11, 9, bold=False, glyphs=(Glyph("i", (0x1FC, 0x154)),))
    canvas = Canvas(width=2 * 1200, height=11)
    canvas.write((0, 0), "i" * 1200, narrow)
    assert read(Reader([narrow]), canvas) == ["i" * 1200]


def test_the_last_letter_is_told_by_its_word(reader: Reader) -> None:
    canvas = Canvas()
    canvas.write((5, 3), "HYDPA PCI", FONT)
    canvas.write((5, 20), "CIAO", FONT)
    screen = reader.read(canvas.image())
    assert [line.text for line in screen.lines] == ["HYDPA PCI", "CIAO"]
    assert screen.contains("PCl$|PCl\n")  # and a search takes either


def test_lines_right_under_each_other(reader: Reader) -> None:
    canvas = Canvas()
    canvas.write((5, 3), "ДОСКА", FONT)
    canvas.write((5, 3 + HEIGHT), "HYDPA", FONT)  # touches what is looked at to find the "Д"
    assert read(reader, canvas) == ["ДОСКА", "HYDPA"]


def test_texts_far_apart_are_two_lines(reader: Reader) -> None:
    canvas = Canvas()
    end = canvas.write((5, 3), "ДОСКА   ЖАР", FONT)
    canvas.write((end + 20, 3), "HYDPA", FONT)
    assert read(reader, canvas) == ["ДОСКА   ЖАР", "HYDPA"]


def test_scraps_of_icons_are_not_text(reader: Reader) -> None:
    icon = Canvas()
    icon.write((5, 3), "Д", FONT)
    assert read(reader, icon) == []  # nothing on this screen is written in the font
    icon.write((60, 3), "ДОСКА", FONT)
    icon.write((60, 20), "Ж", FONT)  # a letter with nothing around it: a drive, a key
    icon.write((5, 20), "Д", FONT)
    icon.box((14, 20, 2, 9), BLACK)  # a letter-like piece of a picture
    assert read(reader, icon) == ["Д", "ДОСКА", "Ж"]


def test_a_text_on_a_shaded_ground(reader: Reader) -> None:
    canvas = Canvas(height=120)  # a setup program: each stripe is larger than all the letters
    for stripe in range(60):
        canvas.box((0, 2 * stripe, canvas.width, 2), (0, 0, 4 * stripe))
    canvas.write((20, 50), "ДОСКА", FONT, WHITE)
    canvas.write((60, 80), "OK", FONT, BLACK)
    assert read(reader, canvas) == ["ДОСКА", "OK"]


def test_a_text_at_the_edge_and_an_empty_screen(reader: Reader) -> None:
    canvas = Canvas(width=31, height=HEIGHT)
    assert read(reader, canvas) == []
    canvas.write((1, 0), "ДОСКА", FONT)
    assert read(reader, canvas) == ["ДОСКА"]


@pytest.mark.parametrize("hot", [-1, 0])
@pytest.mark.parametrize("x", [0, 2, 30])
def test_a_first_word_of_one_stroke_belongs_to_the_text(reader: Reader, x: int, hot: int) -> None:
    canvas = Canvas()
    end = canvas.write((x, 3), "I HOCKPD", FONT, hot=hot)
    (line,) = reader.read(canvas.image()).lines
    assert (line.text, line.region) == ("I HOCKPD", Region(x, 3, end - x, HEIGHT))
    assert line.starts[:3] == (x, x + 3, x + 7)


@pytest.mark.parametrize(
    "spoil",
    [
        (30, 4, 1, 9),  # a longer line
        (29, 4, 1, 1),  # something to the left of it, or right after it
        (32, 4, 1, 1),
        (29, 0, 1, 30),  # a frame that touches it
        (30, 7, 1, 1),  # its middle in another colour
    ],
)
def test_the_edge_of_a_picture_before_a_text_is_no_word(
    reader: Reader, spoil: tuple[int, int, int, int]
) -> None:
    canvas = Canvas()
    canvas.write((30, 3), "I HOCKPD", FONT)
    canvas.box(spoil, BLACK if spoil[3] > 1 else GREY)
    assert read(reader, canvas) == ["HOCKPD"]


@pytest.mark.parametrize("gap", [1, 2])
def test_a_first_word_of_one_stroke_may_stand_at_the_edge_of_a_field(
    reader: Reader, gap: int
) -> None:
    canvas = Canvas()
    canvas.box((28 - gap, 0, 1, 40), GREY)
    canvas.box((29 - gap, 0, 1, 40), BLACK)
    canvas.write((30, 3), "I HOCKPD", FONT)
    assert read(reader, canvas) == ["I HOCKPD"]


def test_a_chosen_text_may_begin_with_a_stroke_right_at_the_edge() -> None:
    font = with_a_blank_before("I")
    canvas = Canvas(paper=WHITE)
    canvas.box((30, 3, 60, HEIGHT), BLACK)
    canvas.write((30, 3), "I HOCKPD", font, WHITE)
    assert read(Reader([font]), canvas) == ["I HOCKPD"]


def test_a_first_word_of_one_stroke_in_a_focused_control(reader: Reader) -> None:
    for left, top in ((29, 2), (28, 3), (26, 3)):  # around the text, or in its cells
        canvas = Canvas()
        for x in range(left, 90, 2):
            canvas.dot(x, top, BLACK)
        for y in range(top, 20, 2):
            canvas.dot(left, y, BLACK)
        canvas.write((30, 3), "I HOCKPD", FONT)
        assert read(reader, canvas) == ["I HOCKPD"]


@pytest.mark.parametrize(("left", "top"), [(30, 3), (29, 3), (29, 4)])
def test_the_frame_of_the_focus_may_run_through_the_cell_of_the_stroke(left: int, top: int) -> None:
    font = with_a_blank_before("I")
    canvas = Canvas()
    for x in range(left + 1, 90, 2):
        canvas.dot(x, top, GREY)
    for y in range(top + 1, 20, 2):
        canvas.dot(left, y, GREY)
    canvas.write((30, 3), "I HOCKPD", font)
    assert read(Reader([font]), canvas) == ["I HOCKPD"]


@pytest.mark.parametrize("top", [3, 4])
def test_the_frame_of_the_focus_may_cross_the_line_under_the_stroke(top: int) -> None:
    font = with_a_blank_before("I")
    canvas = Canvas()
    canvas.write((30, 3), "I DO", font, hot=0)
    for y in range(top, 20, 2):
        canvas.dot(30, y, GREY)
    assert read(Reader([font]), canvas) == ["I DO"]


def test_a_single_letter_keeps_its_first_word_of_one_stroke(reader: Reader) -> None:
    canvas = Canvas()
    canvas.write((30, 3), "I D", FONT)
    canvas.write((30, 17), "HOCKPD", FONT)
    assert read(reader, canvas) == ["I D", "HOCKPD"]


def test_a_stroke_in_the_colour_of_the_ground_is_no_word() -> None:
    font = with_a_blank_before("H")
    canvas = Canvas()
    stroke = next(glyph for glyph in font.glyphs if "I" in glyph.chars)
    canvas.box((20, 0, 20, 20), BLACK)
    canvas.write((40 - font.space - stroke.width, 3), "I", font, PAPER)
    canvas.write((40, 3), "HOCKPD", font)
    assert read(Reader([font]), canvas) == ["HOCKPD"]


def test_a_first_word_of_one_stroke_beside_a_radio_button(reader: Reader) -> None:
    canvas = Canvas()
    for y, x in enumerate((20, 23, 25, 26, 26, 26, 26, 26, 25, 23, 20)):
        canvas.dot(x, 3 + y, BLACK)
    canvas.write((30, 3), "I HOCKPD", FONT)
    assert read(reader, canvas)[-1] == "I HOCKPD"


def test_a_first_word_of_one_stroke_in_a_disabled_text(reader: Reader) -> None:
    canvas = Canvas()
    canvas.write((31, 4), "I HOCKPD", FONT, WHITE)
    canvas.write((30, 3), "I HOCKPD", FONT, GREY)
    assert read(reader, canvas) == ["I HOCKPD"]
    canvas.dot(33, 9, WHITE)
    assert read(reader, canvas) == ["HOCKPD"]


def test_a_short_text_is_whole_with_its_first_word(reader: Reader) -> None:
    canvas = Canvas()
    canvas.write((30, 3), "I DO", FONT, hot=0)
    assert read(reader, canvas) == ["I DO"]


def test_a_stroke_of_another_colour_is_no_word(reader: Reader) -> None:
    canvas = Canvas()
    canvas.write((30, 3), "I", FONT, WHITE)
    canvas.write((37, 3), "HOCKPD", FONT)
    assert read(reader, canvas) == ["HOCKPD"]
