"""Reading a graphics screen painted with letters of our own, the way Windows paints them."""

from __future__ import annotations

import pytest
from letters import BLACK, GREY, HEIGHT, WHITE, Canvas, make_font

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


def test_a_text_at_the_edge_and_an_empty_screen(reader: Reader) -> None:
    canvas = Canvas(width=31, height=HEIGHT)
    assert read(reader, canvas) == []
    canvas.write((1, 0), "ДОСКА", FONT)
    assert read(reader, canvas) == ["ДОСКА"]
