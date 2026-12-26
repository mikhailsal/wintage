"""Screen frames: regions, comparison and finding a small picture (a template) on the screen.

Old systems draw their user interface the same way every time (bitmap fonts, no
anti-aliasing), so a template cut from one screenshot matches the same control on a later
one pixel for pixel. Matching is exact; ``bytes.find`` does the scanning at C speed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from wintage.png import RgbImage

if TYPE_CHECKING:
    from collections.abc import Sequence

_FIELDS = 4
# A blinking cursor: the DOS underline or block (9x2 to 9x16 pixels in QEMU's text modes) or
# the Windows caret (1-2 x 13-16 pixels). A change that fits in this box may be just a blink.
CURSOR_WIDTH = 16
CURSOR_HEIGHT = 20
GAP = 4  # pixels between the pictures of a sheet


@dataclass(frozen=True)
class Region:
    """A rectangle of the screen in pixels: left, top, width, height."""

    x: int
    y: int
    width: int
    height: int

    @classmethod
    def parse(cls, text: str) -> Region:
        """Read ``x,y,width,height`` (four non-negative integers, positive sizes)."""
        parts = text.replace(" ", "").split(",")
        if len(parts) != _FIELDS or not all(part.isdigit() for part in parts):
            raise ValueError(f"not a region (x,y,width,height): {text!r}")
        x, y, width, height = (int(part) for part in parts)
        if width == 0 or height == 0:
            raise ValueError(f"empty region: {text!r}")
        return cls(x, y, width, height)

    @property
    def center(self) -> tuple[int, int]:
        """The pixel in the middle."""
        return self.x + self.width // 2, self.y + self.height // 2

    def within(self, width: int, height: int) -> Region | None:
        """Return the part of the region inside a screen of this size, or None if none is."""
        right = min(self.x + self.width, width)
        bottom = min(self.y + self.height, height)
        if right <= self.x or bottom <= self.y:
            return None
        return Region(self.x, self.y, right - self.x, bottom - self.y)

    def clip(self, width: int, height: int) -> Region:
        """Return the part of the region inside a screen of this size; refuse one outside it."""
        area = self.within(width, height)
        if area is None:
            raise ValueError(f"region {self} is outside the {width}x{height} screen")
        return area

    def contains(self, other: Region) -> bool:
        """Tell whether the other region lies inside this one."""
        return (
            self.x <= other.x
            and self.y <= other.y
            and other.x + other.width <= self.x + self.width
            and other.y + other.height <= self.y + self.height
        )

    @property
    def cursor_sized(self) -> bool:
        """Tell whether a change of this size could be a blinking cursor."""
        return self.width <= CURSOR_WIDTH and self.height <= CURSOR_HEIGHT

    def __str__(self) -> str:
        """Return the form :meth:`parse` reads."""
        return f"{self.x},{self.y},{self.width},{self.height}"


def crop(image: RgbImage, region: Region | None) -> RgbImage:
    """Return the region's pixels as an image of their own (the whole image for None)."""
    if region is None:
        return image
    area = region.clip(image.width, image.height)
    stride = image.width * 3
    left = area.x * 3
    right = left + area.width * 3
    rows = (
        image.pixels[row * stride + left : row * stride + right]
        for row in range(area.y, area.y + area.height)
    )
    return RgbImage(area.width, area.height, b"".join(rows))


def sheet(pictures: Sequence[RgbImage]) -> RgbImage:
    """Put pictures on one, in rows from left to right, with white lines between them."""
    if len(pictures) == 1:
        return pictures[0]
    columns = math.ceil(math.sqrt(len(pictures)))
    width = max(picture.width for picture in pictures)
    height = max(picture.height for picture in pictures)
    gap = b"\xff" * GAP * 3
    rows = []
    for first in range(0, len(pictures), columns):
        row = pictures[first : first + columns]
        for y in range(height):
            parts = [_line(picture, y).ljust(width * 3, b"\0") for picture in row]
            parts += [bytes(width * 3)] * (columns - len(row))
            rows.append(gap.join(parts))
        rows.append(b"\xff" * len(rows[-1]) * GAP)
    rows.pop()
    whole = b"".join(rows)
    across = columns * (width + GAP) - GAP
    return RgbImage(across, len(whole) // (across * 3), whole)


def _line(picture: RgbImage, y: int) -> bytes:
    stride = picture.width * 3
    return picture.pixels[y * stride : (y + 1) * stride]


def diff_box(first: RgbImage, second: RgbImage, region: Region | None = None) -> Region | None:
    """Return the smallest rectangle holding every changed pixel, or None if none changed.

    A size change (a new video mode) returns the whole new screen; a region this screen does not
    reach shows no change.
    """
    if (first.width, first.height) != (second.width, second.height):
        return Region(0, 0, second.width, second.height)
    area = (region or Region(0, 0, first.width, first.height)).within(first.width, first.height)
    if area is None:
        return None
    stride = first.width * 3
    left = area.x * 3
    span = area.width * 3
    rows: list[int] = []
    low, high = span, -1
    for y in range(area.y, area.y + area.height):
        start = y * stride + left
        a, b = first.pixels[start : start + span], second.pixels[start : start + span]
        if a == b:
            continue
        rows.append(y)
        # XOR as one big-endian integer: its highest and lowest set bits give the first and
        # the last changed byte of the row, at C speed.
        bits = int.from_bytes(a, "big") ^ int.from_bytes(b, "big")
        low = min(low, span - 1 - (bits.bit_length() - 1) // 8)
        high = max(high, span - 1 - ((bits & -bits).bit_length() - 1) // 8)
    if not rows:
        return None
    x = area.x + low // 3
    return Region(x, rows[0], area.x + high // 3 - x + 1, rows[-1] - rows[0] + 1)


def find(
    image: RgbImage, template: RgbImage, region: Region | None = None
) -> tuple[int, int] | None:
    """Return the top left corner of the first exact copy of the template, or None.

    The search goes row by row, top to bottom, inside the region if one is given (a region
    this screen does not reach holds no copy).
    """
    area = (region or Region(0, 0, image.width, image.height)).within(image.width, image.height)
    if area is None or template.width > area.width or template.height > area.height:
        return None
    stride = image.width * 3
    width = template.width * 3
    rows = [template.pixels[row * width : (row + 1) * width] for row in range(template.height)]
    left = area.x * 3
    right = left + area.width * 3
    for y in range(area.y, area.y + area.height - template.height + 1):
        line = image.pixels[y * stride + left : y * stride + right]
        start = line.find(rows[0])
        while start >= 0:
            x = area.x + start // 3
            if start % 3 == 0 and _rows_match(image, rows, x, y):
                return x, y
            start = line.find(rows[0], start + 1)
    return None


def _rows_match(image: RgbImage, rows: list[bytes], x: int, y: int) -> bool:
    stride = image.width * 3
    width = len(rows[0])
    return all(
        image.pixels[(y + k) * stride + x * 3 : (y + k) * stride + x * 3 + width] == rows[k]
        for k in range(1, len(rows))
    )
