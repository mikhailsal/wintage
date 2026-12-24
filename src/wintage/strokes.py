"""Strokes and dots beside the letters: which of them are text, and which are only in the way.

A first word may be a single stroke, as in "I agree" and "- a list". Alone it is nothing: icons and
frames are full of them. So it counts only a space before a text, with the text's own colours, and
with nothing right before it but the background or a frame that does not touch it.
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from wintage.image import Region, crop

if TYPE_CHECKING:
    from wintage.fonts import Font, Glyph
    from wintage.png import RgbImage

    Dots = dict[tuple[int, int], bytes]  # the colours by place, without the background

STROKES = "I-"
CLEAR = 2  # columns to the left of its cell: the circle of a radio button is 3 away
FIRST = 5  # columns of the text's first letter: enough to see its colours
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
    margin = min(CLEAR, cell.x)
    end = min(image.width, cell.x + cell.width + DOTS)
    area = Region(cell.x - margin, cell.y, end - cell.x + margin, cell.height)
    pixels = crop(image, area).pixels
    seen = [pixels[at : at + 3] for at in range(0, len(pixels), 3)]
    space = seen[margin + cell.width - 1 :: area.width]  # its last column
    ground = Counter(space).most_common(1)[0][0]
    whole = [
        sum(1 << y for y, dot in enumerate(seen[x :: area.width]) if dot != ground)
        for x in range(area.width)
    ]
    columns = without_dotted_lines(whole)  # the frame of the focused control may run through it
    before = [*zip(whole, columns, strict=True)][:margin]
    if not _is_clear(before, cell.height, touched=glyph.columns[0] != 0):
        return False
    drawn = {
        (x, y): seen[y * area.width + margin + x]
        for x, column in enumerate(columns[margin : margin + cell.width])
        for y in range(cell.height)
        if column >> y & 1
    }
    letter = {
        dot
        for x in range(margin + cell.width, min(area.width, margin + cell.width + FIRST))
        for dot in seen[x :: area.width]
    }
    return any(_is_stroke(drawn, ink, glyph, font) for ink in letter - {ground})


def _is_clear(columns: list[tuple[int, int]], height: int, *, touched: bool) -> bool:
    """Tell whether these columns before a cell hold only background, or the side of a frame.

    Each comes with and without its dotted lines. A frame goes all the way down, a dotted one with
    every other pixel. A stroke in the first column of its cell is ``touched`` by the last of them.
    """
    full = (1 << height) - 1
    odd = sum(1 << y for y in range(0, height, 2))
    frames = {0, full, odd, full & ~odd}
    if touched and columns and columns[-1][0] == full:
        return False
    return all(frames.intersection(forms) for forms in columns)


def _is_stroke(drawn: Dots, ink: bytes, glyph: Glyph, font: Font) -> bool:
    """Tell whether just this glyph is drawn in this colour; a disabled one has a light edge."""
    stroke = {
        (x, y)
        for x, column in enumerate(glyph.columns)
        for y in range(font.height)
        if column >> y & 1
    }
    line = {(x, font.ascent + 1) for x in range(glyph.width)}  # under a hot key
    main = {place for place, dot in drawn.items() if dot == ink}
    if main not in (stroke, stroke | line):
        return False
    rest = {place: dot for place, dot in drawn.items() if dot != ink}
    edge = {(x + 1, y + 1) for x, y in main if y + 1 < font.height} - main
    return not rest or (rest.keys() == edge and len(set(rest.values())) == 1)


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
