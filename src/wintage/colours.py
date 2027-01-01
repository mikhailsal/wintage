"""The colours that the texts of a screen may have, and the screen as columns of each of them."""

from __future__ import annotations

import sys
from collections import Counter
from itertools import compress
from operator import eq, ne
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.png import RgbImage

MAX_COLOURS = 32  # a photo has thousands
MIN_COLOUR_EDGES = 5  # a lone small "E": a stroke a row
STEM = 5  # rows: the upright stroke of a small letter


def colour_columns(image: RgbImage) -> Iterator[tuple[bytes, list[int]]]:
    """Yield the likely colours and the screen's columns as integers (bit 0 is the top row)."""
    count = image.width * image.height
    planes = [image.pixels[channel::3] for channel in range(3)]
    for dot in _likely_colours(image):
        mask = -1
        for plane, value in zip(planes, dot, strict=True):
            table = bytes(0xFF if byte == value else 0 for byte in range(256))
            mask &= int.from_bytes(plane.translate(table), "little")
        digits = (mask & int.from_bytes(b"\x01" * count, "little")).to_bytes(count, "little")
        digits = digits.translate(bytes(range(48, 256)) + bytes(48))  # 0, 1 -> "0", "1"
        bottom = count - image.width
        yield dot, [int(digits[bottom + x :: -image.width], 2) for x in range(image.width)]


def _likely_colours(image: RgbImage) -> list[bytes]:
    """Return the colours to look for letters in, the likeliest first.

    What counts is how often a colour begins from left to right, not its pixels: the stripes of a
    shaded ground, as setup programs have it, are large, but begin once a row; letters do it often.
    The grass and the stone of a game do it more often still, in more colours than can be looked at.
    Then those go first that begin with an upright stroke: letters have them, speckles do not.
    """
    count = image.width * image.height
    packed = bytearray(count * 4)
    for channel in range(3):
        packed[channel::4] = image.pixels[channel::3]
    dots = memoryview(packed).cast("I")
    edges = Counter(compress(dots[1:], map(ne, dots, dots[1:]))).most_common()
    likely = [colour for colour, times in edges if times >= MIN_COLOUR_EDGES]
    if len(likely) > MAX_COLOURS:
        stems = _stems(dots, image.width)
        likely.sort(key=lambda colour: stems[colour], reverse=True)  # equal ones stay in order
    return [colour.to_bytes(4, sys.byteorder)[:3] for colour in likely[:MAX_COLOURS]]


def _stems(dots: memoryview[int], width: int) -> Counter[int]:
    """Count, by colour, the upright strokes: another colour to the left, the same one below."""
    begins = int.from_bytes(bytes(map(ne, dots[1:], dots)), "little") << 8  # a byte for each dot
    below = int.from_bytes(bytes(map(eq, dots, dots[width:])), "little")
    for row in range(STEM - 1):
        begins &= below >> 8 * width * row
    return Counter(compress(dots, begins.to_bytes(len(dots), "little")))
