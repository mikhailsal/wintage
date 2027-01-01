"""Which colours of a screen are looked at for text."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

import pytest
from letters import BLACK, GREY, PAPER, WHITE, Canvas, make_font

from wintage.colours import MAX_COLOURS, colour_columns
from wintage.reading import Reader

if TYPE_CHECKING:
    from collections.abc import Callable

FONT = make_font()


def grass(shades: int, width: int = 200, height: int = 120) -> Canvas:
    """Return a ground of speckles, as games have it."""
    chance = random.Random(7)  # noqa: S311
    canvas = Canvas(width, height)
    for y in range(height):
        for x in range(width):
            canvas.dot(x, y, (0, 40 + 2 * chance.randrange(shades), 8))
    return canvas


def test_a_text_on_a_ground_of_many_more_colours() -> None:
    canvas = grass(3 * MAX_COLOURS)
    canvas.write((20, 50), "ДОСКА", FONT, WHITE)
    canvas.write((60, 80), "HOCKPD", FONT, BLACK)
    found = [colour for colour, _columns in colour_columns(canvas.image())]
    assert {bytes(WHITE), bytes(BLACK)} <= set(found)
    assert len(found) <= MAX_COLOURS + 2
    lines = Reader([FONT]).read(canvas.image()).lines
    assert [line.text for line in lines] == ["ДОСКА", "HOCKPD"]


BLUE, GREEN, RED = (16, 40, 200), (10, 120, 30), (200, 30, 30)


def one_dot_bands() -> Canvas:
    canvas = Canvas(160, 70)
    for n in range(MAX_COLOURS):
        canvas.box((4 + 4 * n, 40, 1, 10), (7 * n, 250 - 7 * n, 90))
    return canvas


def tall_bands() -> Canvas:
    canvas = Canvas(420, 70)
    for n in range(MAX_COLOURS * 3):
        canvas.box((4 + 4 * n, 30, 2, 40), (2 * n, 250 - 2 * n, 90))
    return canvas


def shaded_bar() -> Canvas:
    """Return a title bar as Windows 98 draws it in 24 bits: a new shade every few pixels."""
    canvas = Canvas(520, 70)
    for x in range(500):
        canvas.box((10 + x, 30, 1, 18), (10 + x // 3, 36 + x // 3, 106 + x // 4))
    return canvas


@pytest.mark.parametrize("colour", [WHITE, BLUE, GREEN, RED, (255, 255, 255)])
@pytest.mark.parametrize("text", ["OK", "HOP", "ДОСКА"])
@pytest.mark.parametrize("ground", [one_dot_bands, tall_bands, shaded_bar])
def test_a_short_text_beside_stripes_of_more_colours(
    ground: Callable[[], Canvas], text: str, colour: tuple[int, int, int]
) -> None:
    canvas = ground()
    canvas.write((8, 5), text, FONT, colour)
    assert [line.text for line in Reader([FONT]).read(canvas.image()).lines] == [text]


def test_a_long_line_is_one_stroke_of_its_colour() -> None:
    canvas = Canvas(420, 120)
    for n in range(MAX_COLOURS * 2):
        for y in range(0, 80, 2):  # dashes: no strokes, but they begin often
            canvas.box((4 + 6 * n, y, 2, 1), (3 * n, 200, 90))
    canvas.box((400, 0, 1, 30), BLUE)
    canvas.write((8, 100), "HHH", FONT, RED)
    found = [colour for colour, _ in colour_columns(canvas.image())]
    assert bytes(RED) in found
    assert bytes(BLUE) not in found


def test_with_few_colours_a_text_needs_no_upright_strokes() -> None:
    canvas = Canvas()
    for x in range(5, 45, 4):
        canvas.box((x, 5, 2, 1), GREY)  # dashes
    assert [colour for colour, _ in colour_columns(canvas.image())] == [bytes(GREY), bytes(PAPER)]


def test_columns_have_the_top_row_in_the_lowest_bit() -> None:
    canvas = Canvas(width=12, height=9)
    canvas.box((3, 1, 2, 6), BLACK)
    columns = dict(colour_columns(canvas.image()))[bytes(BLACK)]
    assert columns == [0, 0, 0, 0b1111110, 0b1111110, 0, 0, 0, 0, 0, 0, 0]
