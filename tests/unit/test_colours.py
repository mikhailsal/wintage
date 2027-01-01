"""Which colours of a screen are looked at for text."""

from __future__ import annotations

import random

from letters import BLACK, GREY, PAPER, WHITE, Canvas, make_font

from wintage.colours import MAX_COLOURS, colour_columns
from wintage.reading import Reader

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
    assert len(found) == MAX_COLOURS
    assert {bytes(WHITE), bytes(BLACK)} == set(found[:2])
    lines = Reader([FONT]).read(canvas.image()).lines
    assert [line.text for line in lines] == ["ДОСКА", "HOCKPD"]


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
