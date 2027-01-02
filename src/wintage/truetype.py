"""Letters of a TrueType font, drawn to the pixel as Windows 95 and 98 draw them."""

from __future__ import annotations

from typing import TYPE_CHECKING

from wintage.fonts import MAX_SIZE, MIN_HEIGHT, Font, Glyph
from wintage.sfnt import FontError
from wintage.ttbudget import SpentError
from wintage.ttfill import fill
from wintage.ttoutline import Sizer

if TYPE_CHECKING:
    from collections.abc import Iterable

    from wintage.sfnt import TrueTypeFile
    from wintage.ttfill import Pixel

REACH = 3  # a letter stays within so many times its size

Picture = tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...]]  # before the cell, in it, after


def draw(font: TrueTypeFile, size: int, chars: Iterable[str]) -> Font:
    """Draw letters at a size in pixels; those that the font does not have are left out.

    A letter whose own description is damaged is left out too: the others may be good. A font that
    makes too much work is refused as a whole.
    """
    if not 0 < size <= MAX_SIZE:
        raise FontError(f"letters are drawn at up to {MAX_SIZE} pixels, not at {size}")
    above, below = font.cell(size)
    height = above + below
    if not MIN_HEIGHT <= height <= MAX_SIZE or above < 0 or below < 0:
        raise FontError(f"its lines are {height} pixels high at the size {size}")
    sizer = Sizer(font, size)
    rows = range(-below, above)
    pictures: dict[Picture, str] = {}
    damage: FontError | None = None
    for char in chars:
        glyph = font.glyph_of(char)
        if glyph is None:
            continue
        try:
            outline = sizer.outline(glyph)
            listed = font.width_at(glyph, size)
            width = outline.width if listed is None else listed
            if not 0 < width <= MAX_SIZE:
                continue
            picture = _picture(
                fill(outline, REACH * size, rows, sizer.budget), width, above, height
            )
        except SpentError:
            raise
        except FontError as error:
            damage = error
            continue
        pictures[picture] = pictures.get(picture, "") + char
    glyphs = tuple(
        Glyph(chars, columns, before, after) for (before, columns, after), chars in pictures.items()
    )
    if not any(glyph.distinct for glyph in glyphs):
        raise damage or FontError("it has no letters")
    return Font(font.name, height, above, bold=False, glyphs=glyphs)


def _picture(pixels: set[Pixel], width: int, above: int, height: int) -> Picture:
    """Turn pixels into columns; what is out of the line's height is cut off, as Windows does."""
    columns: dict[int, int] = {}
    for x, y in pixels:
        row = above - 1 - y
        if 0 <= row < height:
            columns[x] = columns.get(x, 0) | 1 << row
    first, last = min(0, *columns, 0), max(width - 1, *columns, 0)
    return (
        tuple(columns.get(x, 0) for x in range(first, 0)),
        tuple(columns.get(x, 0) for x in range(width)),
        tuple(columns.get(x, 0) for x in range(width, last + 1)),
    )
