"""Strokes and dots beside the letters: which of them are text, and which are only in the way.

A first word may be a single stroke, as in "I agree" and "- a list". Alone it is nothing: icons and
frames are full of them. So it counts only a space before a text, with the text's own colours, and
with nothing around it but the background and, a pixel away or more, the edge of a field.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from wintage.image import Region, crop

if TYPE_CHECKING:
    from wintage.fonts import Font, Glyph
    from wintage.png import RgbImage

STROKES = "I-"
CLEAR = 5  # pixels to the left of it that are looked at
DOTS = 8  # columns that four dots of a dotted line take


def stroke_before(image: RgbImage, text: Region, font: Font) -> tuple[int, str] | None:
    """Return the place of the stroke a space before a text, and what it may stand for."""
    fits = [
        (left, glyph.chars)
        for glyph in font.glyphs
        if any(char in glyph.chars for char in STROKES) and not glyph.distinct
        if (left := text.x - font.space - glyph.width) >= 0
        if _is_drawn(image, Region(left, text.y, text.x - left, text.height), glyph, font)
    ]
    return max(fits, default=None)


def _is_drawn(image: RgbImage, cell: Region, glyph: Glyph, font: Font) -> bool:
    """Tell whether this part of the screen shows the stroke, a space after it and no more."""
    seen = _dots(image, cell)
    ground = seen[cell.width - 1]  # the last column of the space
    inks = set(seen) - {ground}
    letter = Region(cell.x + cell.width, cell.y, CLEAR, cell.height)
    if len(inks) != 1 or not inks & set(_dots(image, letter)):
        return False
    if not _is_clear(image, cell, None if glyph.columns[0] == 0 else ground):
        return False
    drawn = {(at % cell.width, at // cell.width) for at, dot in enumerate(seen) if dot != ground}
    stroke = {
        (x, y)
        for x, column in enumerate(glyph.columns)
        for y in range(font.height)
        if column >> y & 1
    }
    line = {(x, font.ascent + 1) for x in range(glyph.width)}  # under a hot key
    return drawn in (stroke, stroke | line)


def _is_clear(image: RgbImage, cell: Region, next_to: bytes | None) -> bool:
    """Tell whether left of the cell there is only background, or a frame that does not touch it.

    A frame's edge has one colour all the way down; anything else may be a part of a picture.
    A stroke in the first column of its cell needs the background ``next_to`` it.
    """
    width = min(CLEAR, cell.x)
    if not width:
        return True
    seen = _dots(image, Region(cell.x - width, cell.y, width, cell.height))
    columns = [set(seen[x::width]) for x in range(width)]
    touched = next_to is not None and columns[-1] != {next_to}
    return not touched and all(len(column) == 1 for column in columns)


def _dots(image: RgbImage, area: Region) -> list[bytes]:
    pixels = crop(image, area).pixels
    return [pixels[at : at + 3] for at in range(0, len(pixels), 3)]


def without_dotted_lines(columns: list[int]) -> list[int]:
    """Erase the dotted frame of the focused control: it runs through the letters' cells.

    A dot stands alone, with the next ones two columns away; four in a row make a line.
    """
    count = len(columns)
    padded = [0, *columns, *[0] * DOTS]
    dots = [
        c & ~(c << 1 | c >> 1 | padded[x] | padded[x + 2])
        for x, c in enumerate(padded[1 : count + 1])
    ]
    dots += [0] * DOTS
    result = columns[:]
    for x in range(count):
        line = dots[x] & dots[x + 2] & dots[x + 4] & dots[x + 6]
        if line:
            for step in range(x, min(x + DOTS, count), 2):
                result[step] &= ~line
    return result
