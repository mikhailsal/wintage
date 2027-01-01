"""The colours that the texts of a screen may have, and the screen as columns of each of them."""

from __future__ import annotations

import sys
from collections import Counter
from itertools import compress, product, repeat
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.png import RgbImage

MAX_COLOURS = 32  # of those that begin most often; a photo has thousands
MIN_COLOUR_EDGES = 5  # a lone small "E": a stroke a row
MORE_COLOURS = 32  # of those with the most upright strokes, beside the others
MIN_STROKES = 3  # an "H" has two
STROKE = 5  # rows: the upright stroke of a small letter
DOT = 32  # bits for each dot: its colour in 24, and 8 that are free
_HALF, _FULL = (0, 128), (0, 255)
# The 20 that Windows always has: of its own texts, and of most programs.
SYSTEM = frozenset(
    [bytes(dot) for dot in (*product(_HALF, repeat=3), *product(_FULL, repeat=3))]
    + [bytes(dot) for dot in ((192,) * 3, (192, 220, 192), (166, 202, 240))]
    + [bytes(dot) for dot in ((255, 251, 240), (160, 160, 164))]
)


def colour_columns(image: RgbImage) -> Iterator[tuple[bytes, list[int]]]:
    """Yield the likely colours and the screen's columns as integers (bit 0 is the top row)."""
    count = image.width * image.height
    packed = bytearray(count * 4)
    for channel in range(3):
        packed[channel::4] = image.pixels[channel::3]
    dots = memoryview(packed).cast("I")
    colours = _likely_colours(dots, image.width)
    numbers = {colour: number for number, colour in enumerate(colours, 1)}
    screen = bytes(map(numbers.get, dots, repeat(0)))
    bottom = count - image.width
    for colour, number in numbers.items():
        digits = screen.translate(b"0" * number + b"1" + b"0" * (255 - number))
        columns = [int(digits[bottom + x :: -image.width], 2) for x in range(image.width)]
        yield _rgb(colour), columns


def _rgb(dot: int) -> bytes:
    return dot.to_bytes(4, sys.byteorder)[:3]


def _likely_colours(dots: memoryview[int], width: int) -> list[int]:
    """Return the colours to look for letters in, those that begin most often first.

    What counts is how often a colour begins from left to right, not its pixels: the stripes of a
    shaded ground, as setup programs have it, are large, but begin once a row; letters do it often.
    The grass and the stone of a game do it more often still, in more colours than can be looked at.
    So where there are more, those with upright strokes come in too: letters have them, speckles
    do not. They take the place of no other: a few short words have less than a striped picture.
    """
    count = len(dots)
    screen = int.from_bytes(dots, "little")
    begins = _differs(screen, screen << DOT | screen & (1 << DOT) - 1, count)  # from the left one
    edges = Counter(compress(dots, _selected(begins, count))).most_common()
    likely = [colour for colour, times in edges if times >= MIN_COLOUR_EDGES]
    if len(likely) <= MAX_COLOURS:
        return likely
    strokes = Counter(compress(dots, _selected(_strokes(screen, begins, width, count), count)))
    chosen = {*likely[:MAX_COLOURS], *(colour for colour in likely if _rgb(colour) in SYSTEM)}
    more = [dot for dot, times in strokes.most_common() if times >= MIN_STROKES]
    chosen.update([dot for dot in more if dot not in chosen][:MORE_COLOURS])
    return [dot for dot in likely if dot in chosen]


def _strokes(screen: int, begins: int, width: int, count: int) -> int:
    """Return a bit over the top of each upright stroke: another colour to its left all along."""
    row = DOT * width
    last = (1 << row * (count // width - 1)) - 1  # nothing goes on below the last row
    joined = begins & begins >> row & ~_differs(screen, screen >> row, count) & last
    strokes = begins
    for step in range(STROKE - 1):
        strokes &= joined >> row * step
    return strokes & ~(joined << row)


def _differs(screen: int, other: int, count: int) -> int:
    """Compare two screens, all dots at once: a bit over each dot that is not the same in both."""
    colours = int.from_bytes(b"\xff\xff\xff\0" * count, "little")
    return ((screen ^ other) & colours) + colours & ~colours


def _selected(bits: int, count: int) -> memoryview[int]:
    """Return a number for each dot, which is not 0 where its bit is set."""
    size = count * DOT // 8
    return memoryview((bits & (1 << size * 8) - 1).to_bytes(size, "little")).cast("I")
