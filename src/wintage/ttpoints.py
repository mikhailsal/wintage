"""What TrueType instructions work on: points, the state they are moved in, and the arithmetic.

Distances are in 1/64 of a pixel, directions in 1/16384. Written from the published TrueType
specification. It leaves open how a result is rounded; there the letters that Windows 95 and 98
draw decided, compared pixel for pixel:

- a distance along a slanted direction is the sum of two products, each rounded by itself;
- a half is rounded up, also when it is negative.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

from wintage.sfnt import FontError

PIXEL = 64
ONE = 0x4000  # of a direction
FAR = 1 << 24  # no point of a letter gets there
GENTLE = 0x400  # directions nearly at right angles would move a point to nowhere
X_AXIS, Y_AXIS = (ONE, 0), (0, ONE)
TOUCHED_X, TOUCHED_Y = 1, 2

Vector = tuple[int, int]


def whole(value: int) -> int:
    """Round to whole pixels."""
    return (value + PIXEL // 2) & -PIXEL


def ratio(value: int, by: int, over: int) -> int:
    """Return value x by / over, rounded; halves go away from zero."""
    product = value * by
    share = (2 * abs(product) + abs(over)) // (2 * abs(over))
    return share if (product >= 0) == (over > 0) else -share


def along(value: int, direction: int) -> int:
    """Return the part of a distance that one half of a direction takes."""
    return (value * direction + ONE // 2) >> 14


def unit(x: int, y: int) -> Vector:
    """Return the direction of a line; that of no line at all is to the right."""
    length = math.hypot(x, y)
    return (round(x / length * ONE), round(y / length * ONE)) if length else X_AXIS


class Zone:
    """Points: where the design has them, where scaling put them, and where they are now."""

    def __init__(self, count: int) -> None:
        """Put so many points at the origin."""
        self.design = [[0, 0] for _ in range(count)]
        self.scaled = [[0, 0] for _ in range(count)]
        self.now = [[0, 0] for _ in range(count)]
        self.touched = [0] * count
        self.on_curve = [True] * count
        self.ends: list[int] = []  # the last point of each contour

    def __len__(self) -> int:
        """Return the number of points."""
        return len(self.now)

    def copy(self) -> Zone:
        """Return the same points, to be moved without these."""
        other = Zone(0)
        for name in ("design", "scaled", "now"):
            setattr(other, name, [list(place) for place in getattr(self, name)])
        other.touched, other.on_curve = list(self.touched), list(self.on_curve)
        other.ends = list(self.ends)
        return other

    def check(self, point: int) -> int:
        """Return the number of a point, if there is such a one."""
        if not 0 <= point < len(self.now):
            raise FontError(f"an instruction asks for point {point} of {len(self.now)}")
        return point


@dataclass(frozen=True)
class Rounding:
    """How distances are rounded: to ``period``, ``phase`` beyond; None leaves them alone."""

    period: int | None = PIXEL
    phase: int = 0
    threshold: int = PIXEL // 2

    def __call__(self, distance: int) -> int:
        """Round a distance; it keeps its sign."""
        if self.period is None:
            return distance
        size = abs(distance) - self.phase + self.threshold
        size = size // self.period * self.period + self.phase
        if size < 0:
            size = self.phase
        return size if distance >= 0 else -size


TO_GRID = Rounding()
TO_HALF_GRID = Rounding(PIXEL, PIXEL // 2, PIXEL // 2)
TO_DOUBLE_GRID = Rounding(PIXEL // 2, 0, PIXEL // 4)
DOWN_TO_GRID = Rounding(PIXEL, 0, 0)
UP_TO_GRID = Rounding(PIXEL, 0, PIXEL - 1)
NOT_ROUNDED = Rounding(None)


def fine_rounding(code: int, grid: int) -> Rounding:
    """Return the rounding that SROUND describes; ``grid`` is in 1/16384 of a pixel."""
    period = {0: grid // 2, 1: grid, 2: grid * 2}.get(code >> 6 & 3)
    if period is None:
        raise FontError("an instruction asks for a rounding that is not defined")
    phase = period * (code >> 4 & 3) // 4
    threshold = period - 1 if not code & 15 else ((code & 15) - 4) * period // 8
    return Rounding(max(1, period >> 8), phase >> 8, threshold >> 8)


@dataclass
class Graphics:
    """What instructions set for those after them; each letter begins with that of ``prep``."""

    projection: Vector = X_AXIS  # distances are measured along this one
    original: Vector = X_AXIS  # the same for the distances of the scaled outline
    freedom: Vector = X_AXIS  # and points move along this one
    reference: list[int] = field(default_factory=lambda: [0, 0, 0])
    zones: list[int] = field(default_factory=lambda: [1, 1, 1])
    loop: int = 1
    rounding: Rounding = TO_GRID
    minimum: int = PIXEL
    cut_in: int = 68  # 17/16 of a pixel: from here on a distance is not taken from the table
    single_cut_in: int = 0
    single_width: int = 0
    flip: bool = True
    delta_base: int = 9
    delta_shift: int = 3
    instruct: bool = True
    from_prep: bool = True
    dropouts: bool = False
    dropout_kind: int = 0

    def for_letter(self) -> Graphics:
        """Return the state a letter begins with: vectors, zones and the loop start afresh.

        If ``prep`` says that what it has set does not count, that goes for thin parts too, as the
        specification has it. No font of Windows 95 or 98 says so: it was not compared.
        """
        source = self if self.from_prep else Graphics()
        return replace(
            source,
            projection=X_AXIS,
            original=X_AXIS,
            freedom=X_AXIS,
            reference=[0, 0, 0],
            zones=[1, 1, 1],
            loop=1,
            instruct=self.instruct,
        )
