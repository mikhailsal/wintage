"""How much work a TrueType font may make: its data could ask for hours of it.

One number for a face at a size, for everything that the font decides: instructions, points that
are read or moved, crossings of outlines with rows and columns, pixels. A letter has limits of its
own beside this one: if it goes beyond those, it is left out alone.
"""

from __future__ import annotations

from wintage.sfnt import FontError

# A unit takes some microseconds at most. The fonts of Windows 95 and 98 need up to 700,000 for all
# letters of a size from 8 to 96 pixels.
WORK = 2_000_000


class SpentError(FontError):
    """The font makes too much work. No letter of it is taken: the later ones would be missing."""


class Budget:
    """What is left of the work for a face at a size."""

    def __init__(self) -> None:
        """Begin with all of it."""
        self.left = WORK

    def spend(self, work: int) -> None:
        """Take so much of it, before it is done."""
        self.left -= work
        if self.left < 0:
            raise SpentError("its letters take too much work to draw")
