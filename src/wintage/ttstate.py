"""The TrueType instructions that set how the others work, and those that read points.

Written from the published TrueType specification; the names of its instructions stand at the
methods.
"""

from __future__ import annotations

from wintage.sfnt import FontError
from wintage.ttmoves import Mover
from wintage.ttpoints import (
    DOWN_TO_GRID,
    NOT_ROUNDED,
    ONE,
    PIXEL,
    TO_DOUBLE_GRID,
    TO_GRID,
    TO_HALF_GRID,
    UP_TO_GRID,
    X_AXIS,
    Y_AXIS,
    Vector,
    fine_rounding,
    ratio,
    unit,
)

WORD = 1 << 16
DIAGONAL = 0x2D41  # of a pixel, in 1/16384: the square root of a half
ALWAYS = 0xFF  # of SCANCTRL
# Instructions that share a method with others and do something of their own in it.
SFVTCA, SPVTCA, SFVTL, SDPVTL, SRP0, SZP0, SZPS = 4, 2, 0x08, 0x86, 0x10, 0x13, 0x16
FLIPON, FLIPPT, FLIPRGON = 0x4D, 0x80, 0x81
NUMBERS = {
    0x17: "loop",
    0x1A: "minimum",
    0x1D: "cut_in",
    0x1E: "single_cut_in",
    0x5E: "delta_base",
    0x5F: "delta_shift",
}
ROUNDINGS = {
    0x18: TO_GRID,
    0x19: TO_HALF_GRID,
    0x3D: TO_DOUBLE_GRID,
    0x7A: NOT_ROUNDED,
    0x7C: UP_TO_GRID,
    0x7D: DOWN_TO_GRID,
}
DELTAS = {  # whether points are moved, and what is added to the size
    0x5D: (True, 0),
    0x71: (True, 16),
    0x72: (True, 32),
    0x73: (False, 0),
    0x74: (False, 16),
    0x75: (False, 32),
}


class Settings(Mover):
    """What the instructions before have set for those after them."""

    size = 0  # pixels

    def push(self, value: int) -> None:
        """Put a number on the stack."""
        self.stack.append(value)

    def axes(self, code: int) -> None:
        """SVTCA, SPVTCA, SFVTCA."""
        axis = X_AXIS if code & 1 else Y_AXIS
        if code < SFVTCA:
            self.graphics.projection = self.graphics.original = axis
        if not SPVTCA <= code < SFVTCA:
            self.graphics.freedom = axis
        self.directions_changed()

    def direction(self, code: int) -> None:
        """SPVTL, SFVTL, SDPVTL: along a line between two points, or across it."""
        near, far = self.pop(), self.pop()
        zone, other = self.zone(2), self.zone(1)
        zone.check(near)
        other.check(far)
        now = _between(other.now[far], zone.now[near], across=bool(code & 1))
        if code & -2 == SFVTL:
            self.graphics.freedom = now
        else:
            self.graphics.projection = self.graphics.original = now
        if code & -2 == SDPVTL:
            places = other.scaled[far], zone.scaled[near]
            self.graphics.original = _between(*places, across=bool(code & 1))
        self.directions_changed()

    def direction_from_stack(self, code: int) -> None:
        """SPVFS, SFVFS."""
        y, x = (signed(self.pop(), WORD) for _ in range(2))
        if code & 1:
            self.graphics.freedom = unit(x, y)
        else:
            self.graphics.projection = self.graphics.original = unit(x, y)
        self.directions_changed()

    def push_direction(self, code: int) -> None:
        """GPV, GFV."""
        for part in self.graphics.freedom if code & 1 else self.graphics.projection:
            self.push(part)

    def freedom_as_projection(self, _code: int) -> None:
        """SFVTPV: points move in the direction in which they are measured."""
        self.graphics.freedom = self.graphics.projection
        self.directions_changed()

    def reference(self, code: int) -> None:
        """SRP0, SRP1, SRP2: choose a reference point."""
        self.graphics.reference[code - SRP0] = self.pop()

    def zones(self, code: int) -> None:
        """SZP0, SZP1, SZP2, SZPS."""
        zone = self.pop()
        if zone not in (0, 1):
            raise FontError(f"an instruction asks for zone {zone}")
        if code == SZPS:
            self.graphics.zones = [zone] * 3
        else:
            self.graphics.zones[code - SZP0] = zone

    def set_rounding(self, code: int) -> None:
        """RTG, RTHG, RTDG, ROFF, RUTG, RDTG: how places are rounded."""
        self.graphics.rounding = ROUNDINGS[code]

    def set_fine_rounding(self, code: int) -> None:
        """SROUND, S45ROUND."""
        self.graphics.rounding = fine_rounding(self.pop(), DIAGONAL if code & 1 else ONE)

    def set_number(self, code: int) -> None:
        """SLOOP, SMD, SCVTCI, SSWCI, SDB, SDS: numbers that others use."""
        setattr(self.graphics, NUMBERS[code], self.pop())

    def single_width(self, _code: int) -> None:
        """SSW: a width that all distances close to it get."""
        self.graphics.single_width = self.scaled(self.pop())

    def flip(self, code: int) -> None:
        """FLIPON, FLIPOFF: whether a distance out of the table takes the sign of the design's."""
        self.graphics.flip = code == FLIPON

    def dropout_control(self, _code: int) -> None:
        """SCANCTRL: at which sizes parts that are too thin for a pixel are drawn all the same."""
        value = self.pop()
        size = value & 0xFF
        if size == ALWAYS:
            self.graphics.dropouts = True
        elif not size:
            self.graphics.dropouts = False
        else:
            if value & 0x100 and self.size <= size:
                self.graphics.dropouts = True
            if value & 0x800 and self.size > size:
                self.graphics.dropouts = False

    def set_dropout_kind(self, _code: int) -> None:
        """SCANTYPE: how such parts are found."""
        self.graphics.dropout_kind = self.pop()

    def instruction_control(self, _code: int) -> None:
        """INSTCTRL: letters without instructions, or without what ``prep`` has set."""
        selector, value = self.pop(), self.pop()
        if selector == 1:
            self.graphics.instruct = not value
        elif selector == 2:  # noqa: PLR2004 - later ones are for letters with smoothed edges
            self.graphics.from_prep = not value

    def coordinate(self, code: int) -> None:
        """GC: where a point is."""
        point, zone = self.pop(), self.zone(2)
        zone.check(point)
        if code & 1:
            x, y = zone.scaled[point]
            self.push(self.measure(x, y, self.graphics.original))
        else:
            self.push(self.place(zone, point))

    def distance(self, code: int) -> None:
        """MD: how far two points are from each other."""
        near, far = self.pop(), self.pop()
        pair = (self.zone(0), far), (self.zone(1), near)
        self.push(self.between(*pair) if code & 1 else self.between_scaled(*pair))

    def delta(self, code: int) -> None:
        """DELTAP, DELTAC: exceptions for single sizes."""
        for _ in range(self.pop()):
            self.count()
            target, argument = self.pop(), self.pop()
            steps = (argument & 15) - 8
            steps += steps >= 0  # there is no exception of nothing
            size = (argument >> 4 & 15) + self.graphics.delta_base + DELTAS[code][1]
            if size != self.size:
                continue
            distance = ratio(steps * PIXEL, 1, 1 << max(0, min(6, self.graphics.delta_shift)))
            if DELTAS[code][0]:
                self.move(self.zone(0), target, distance)
            elif 0 <= target < len(self.control_values):
                self.control_values[target] += distance

    def on_curve(self, code: int) -> None:
        """FLIPPT, FLIPRGON, FLIPRGOFF."""
        zone = self.letter
        if code == FLIPPT:
            for _ in self._loop():
                point = zone.check(self.pop())
                zone.on_curve[point] = not zone.on_curve[point]
            return
        last, first = zone.check(self.pop()), zone.check(self.pop())
        self.count(last - first)
        for point in range(first, last + 1):
            zone.on_curve[point] = code == FLIPRGON


def signed(value: int, size: int) -> int:
    """Return a number as it is in so many bits."""
    return (value + size // 2) % size - size // 2


def _between(first: list[int], second: list[int], *, across: bool) -> Vector:
    x, y = first[0] - second[0], first[1] - second[1]
    if not x and not y:
        return X_AXIS
    return unit(-y, x) if across else unit(x, y)
