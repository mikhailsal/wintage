"""A screen with a text in the font that is made here, and that font with enough letters for it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from letters import Canvas
from tinyfont import BAR, BOX, DOT, FOOT, HOLE, STEM, Shape, TinyFont

from wintage.faces import letters_for
from wintage.sfnt import TrueTypeFile
from wintage.truetype import draw

if TYPE_CHECKING:
    from wintage.png import RgbImage

LATIN = letters_for("cp1252")
TINY = TinyFont().having(
    N=Shape((BAR, STEM, ((400, 0), (400, 600), (500, 600), (500, 0)))),
    S=Shape((BAR, ((0, 300), (0, 400), (500, 400), (500, 300)), FOOT)),
    D=Shape((BOX, HOLE, ((600, 200), (600, 500), (700, 500), (700, 200))), width=800),
    U=Shape((STEM, FOOT, ((500, 0), (500, 700), (600, 700), (600, 0))), width=700),
    E=Shape((STEM, FOOT, BAR, DOT)),
)
WORDS = "LOUD NODES UNTOLD"


def painted(size: int, text: str = WORDS, tiny: TinyFont = TINY, left: int = 8) -> RgbImage:
    """Return a screen with a text, its cells 8 and 9 pixels from the corner."""
    font = draw(TrueTypeFile(tiny.file()), size, LATIN)
    width = sum(glyph.width for char in text for glyph in font.glyphs if char in glyph.chars)
    canvas = Canvas(max(400, left + width + 8), max(60, size + 20))
    canvas.write((left, 9), text, font)
    return canvas.image()
