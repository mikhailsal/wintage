"""The screen from look to look: whether it has changed, how long it has stood still, and where not.

A cursor blinks; that is neither a change nor an end of the stillness.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from wintage.image import Region, crop, diff_box

if TYPE_CHECKING:
    from wintage.png import RgbImage

BLINK_PERSIST_S = 1.0  # a cursor-sized change must last this long to count (a blink does not)


@dataclass
class Change:
    """What is not as it was on a frame from before."""

    reference: RgbImage
    region: Region | None = None
    small_since: float | None = None  # when a cursor-sized one began

    def where(self, frame: RgbImage) -> Region | None:
        """Return the rectangle around it, whatever its size."""
        return diff_box(self.reference, frame, self.region)

    def counts(self, frame: RgbImage, at: float) -> bool:
        """Tell whether there is one on a frame taken at this time, and it is no cursor."""
        box = self.where(frame)
        if box is None:
            self.small_since = None
            return False
        if not box.cursor_sized:
            return True
        if self.small_since is None:
            self.small_since = at
        return at - self.small_since >= BLINK_PERSIST_S


@dataclass
class Stillness:
    """One look at the screen after another, or at a region of it."""

    frame: RgbImage  # the last one
    since: float  # when it began to stand still, in seconds of whoever looks
    region: Region | None = None
    _blink: Region | None = None  # where a cursor may blink; its toggling is not a change
    _looks: tuple[RgbImage, ...] = ()  # the blink box before and after: cursor on and off
    _changes: list[tuple[float, Region]] = field(default_factory=list)

    def look(self, frame: RgbImage, at: float) -> None:
        """Compare the next frame, taken at this time, with the one before."""
        before, self.frame = self.frame, frame
        box = diff_box(before, frame, self.region)
        if box is None or self._blinked(box):
            return
        self.since = at
        self._changes.append((at, box))
        self._blink = box if box.cursor_sized else None
        self._looks = (crop(before, box), crop(frame, box)) if box.cursor_sized else ()

    def _blinked(self, box: Region) -> bool:
        """Tell a cursor: it only toggles between two looks; a digit or a spinner shows new ones."""
        blink = self._blink
        return blink is not None and blink.contains(box) and crop(self.frame, blink) in self._looks

    def moved(self, since: float) -> Region | None:
        """Return the rectangle around all that has changed from this time on, if anything has."""
        boxes = [box for at, box in self._changes if at >= since]
        if not boxes:
            return None
        x, y = min(box.x for box in boxes), min(box.y for box in boxes)
        right = max(box.x + box.width for box in boxes)
        bottom = max(box.y + box.height for box in boxes)
        return Region(x, y, right - x, bottom - y)
