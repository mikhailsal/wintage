"""The TrueType instructions that measure distances and move points.

Written from the published TrueType specification; the names of its instructions stand at the
methods. :mod:`wintage.ttmachine` has the other half: the stack, arithmetic and the flow.
"""

from __future__ import annotations

from wintage.sfnt import FontError
from wintage.ttbudget import Budget
from wintage.ttpoints import (
    FAR,
    GENTLE,
    ONE,
    TOUCHED_X,
    TOUCHED_Y,
    X_AXIS,
    Y_AXIS,
    Graphics,
    Vector,
    Zone,
    along,
    ratio,
)

ROUNDED, AT_LEAST, NEW_REFERENCE = 4, 8, 16  # bits of MDRP and MIRP
# Work that a letter may make: instructions, and points that they go through. Those of Windows 98
# take up to 6,000 for one.
STEPS = 100_000
PHANTOMS = 4  # points after those of the letter: its origin, its width, and the same for columns


class Mover:
    """The points of a letter and how instructions move them."""

    def __init__(self, control_values: list[int], twilight: int) -> None:
        """Begin with the control values of a size, and its own points at the origin."""
        self.control_values = control_values
        self.twilight = Zone(twilight)
        self.letter = Zone(0)
        self.is_composite = False
        self.graphics = Graphics()
        self.stack: list[int] = []
        self.scale = (1, 1)  # design units -> 1/64 of a pixel: times the one, over the other
        self._steepness = ONE
        self.steps = 0
        self.budget = Budget()

    def count(self, work: int = 1) -> None:
        """Count the work that the instructions make, so that it comes to an end."""
        work = max(1, work)
        self.steps += work
        if self.steps > STEPS:
            raise FontError("its instructions do not come to an end")
        self.budget.spend(work)

    def scaled(self, units: int) -> int:
        """Turn units of the design into 1/64 of a pixel."""
        by, over = self.scale
        return (2 * units * by + over) // (2 * over)

    def pop(self) -> int:
        """Take a number off the stack."""
        if not self.stack:
            raise FontError("an instruction finds nothing on the stack")
        return self.stack.pop()

    def zone(self, pointer: int) -> Zone:
        """Return the points that a zone pointer leads to."""
        return self.letter if self.graphics.zones[pointer] else self.twilight

    def directions_changed(self) -> None:
        """Work out how far a point moves for each unit that it is measured to move."""
        (px, py), (fx, fy) = self.graphics.projection, self.graphics.freedom
        steepness = (px * fx + py * fy) >> 14
        self._steepness = ONE if abs(steepness) < GENTLE else steepness

    def measure(self, x: int, y: int, direction: Vector | None = None) -> int:
        """Measure a distance along the projection vector."""
        direction = direction or self.graphics.projection
        if direction == X_AXIS:
            return x
        if direction == Y_AXIS:
            return y
        return along(x, direction[0]) + along(y, direction[1])

    def place(self, zone: Zone, point: int) -> int:
        """Return where a point is now, along the projection vector."""
        x, y = zone.now[zone.check(point)]
        return self.measure(x, y)

    def between(self, first: tuple[Zone, int], second: tuple[Zone, int]) -> int:
        """Return the distance now from the second point to the first."""
        (ax, ay), (bx, by) = (zone.now[zone.check(point)] for zone, point in (first, second))
        return self.measure(ax - bx, ay - by)

    def between_scaled(self, first: tuple[Zone, int], second: tuple[Zone, int]) -> int:
        """Return the distance before any instruction, along the dual projection vector.

        It is measured in the design and then scaled: scaled points are rounded already.
        """
        (zone, point), (other, origin) = first, second
        zone.check(point)
        other.check(origin)
        original = self.graphics.original
        if zone is self.twilight or other is self.twilight or self.is_composite:
            (ax, ay), (bx, by) = zone.scaled[point], other.scaled[origin]
            return self.measure(ax - bx, ay - by, original)
        (ax, ay), (bx, by) = zone.design[point], other.design[origin]
        return self.scaled(self.measure(ax - bx, ay - by, original))

    def move(self, zone: Zone, point: int, distance: int) -> None:
        """Move a point along the freedom vector until it measures so much more."""
        fx, fy = self.graphics.freedom
        place = zone.now[zone.check(point)]
        if fx:
            place[0] += self._share(distance, fx)
            zone.touched[point] |= TOUCHED_X
        if fy:
            place[1] += self._share(distance, fy)
            zone.touched[point] |= TOUCHED_Y
        if abs(place[0]) > FAR or abs(place[1]) > FAR:
            raise FontError("an instruction moves a point out of reach")

    def _share(self, distance: int, direction: int) -> int:
        return (
            distance
            if direction == self._steepness
            else ratio(distance, direction, self._steepness)
        )

    def control_value(self, index: int) -> int:
        """Return an entry of the control values; fonts ask for some that are not there."""
        return self.control_values[index] if 0 <= index < len(self.control_values) else 0

    def _loop(self) -> range:
        times, self.graphics.loop = self.graphics.loop, 1
        self.count(times)
        return range(times)

    def _along_freedom(self, distance: int) -> Vector:
        fx, fy = self.graphics.freedom
        return along(distance, fx), along(distance, fy)

    # --- one point after another

    def touch_point(self, code: int) -> None:
        """MDAP: touch a point where it is, or round its place."""
        zone, point = self.zone(0), self.pop()
        place = self.place(zone, point)
        self.move(zone, point, self.graphics.rounding(place) - place if code & 1 else 0)
        self.graphics.reference[:2] = [point, point]

    def untouch(self, _code: int) -> None:
        """UTP: IUP may move the point again."""
        zone, point = self.zone(0), self.pop()
        fx, fy = self.graphics.freedom
        zone.touched[zone.check(point)] &= ~((TOUCHED_X if fx else 0) | (TOUCHED_Y if fy else 0))

    def to_control_value(self, code: int) -> None:
        """MIAP: move a point to a place out of the table."""
        graphics, zone = self.graphics, self.zone(0)
        target, point = self.control_value(self.pop()), self.pop()
        if zone is self.twilight:
            zone.scaled[zone.check(point)] = list(self._along_freedom(target))
            zone.now[point] = list(zone.scaled[point])
        place = self.place(zone, point)
        if code & 1:
            if abs(target - place) > graphics.cut_in:
                target = place
            target = graphics.rounding(target)
        self.move(zone, point, target - place)
        graphics.reference[:2] = [point, point]

    def to_coordinate(self, _code: int) -> None:
        """SCFS: move a point to a place from the stack."""
        target, point, zone = self.pop(), self.pop(), self.zone(2)
        self.move(zone, point, target - self.place(zone, point))
        if zone is self.twilight:
            zone.scaled[point] = list(zone.now[point])

    def from_reference(self, code: int) -> None:
        """MSIRP: put a point at a distance from rp0 that is on the stack."""
        graphics, zone, other = self.graphics, self.zone(1), self.zone(0)
        distance, point, origin = self.pop(), self.pop(), graphics.reference[0]
        if zone is self.twilight:
            self._beside(zone, point, other, origin, distance)
        self.move(zone, point, distance - self.between((zone, point), (other, origin)))
        graphics.reference = [point if code & 1 else origin, origin, point]

    def _beside(self, zone: Zone, point: int, other: Zone, origin: int, distance: int) -> None:
        """Give a twilight point its first place: beside the reference point."""
        (x, y), (dx, dy) = other.scaled[other.check(origin)], self._along_freedom(distance)
        zone.scaled[zone.check(point)] = [x + dx, y + dy]
        zone.now[point] = [x + dx, y + dy]

    def keep_distance(self, code: int) -> None:
        """MDRP: put a point as far from rp0 as it was in the design."""
        zone, other = self.zone(1), self.zone(0)
        point, origin = self.pop(), self.graphics.reference[0]
        original = self._or_single(self.between_scaled((zone, point), (other, origin)))
        target = self.graphics.rounding(original) if code & ROUNDED else original
        self._set_distance(code, point, original, target)

    def table_distance(self, code: int) -> None:
        """MIRP: put a point as far from rp0 as the table says, if that is about right."""
        graphics, zone, other = self.graphics, self.zone(1), self.zone(0)
        target, point, origin = self.pop(), self.pop(), graphics.reference[0]
        target = self._or_single(self.control_value(target))
        if zone is self.twilight:
            self._beside(zone, point, other, origin, target)
        (ax, ay), (bx, by) = zone.scaled[zone.check(point)], other.scaled[other.check(origin)]
        original = self.measure(ax - bx, ay - by, graphics.original)
        if graphics.flip and (original < 0) != (target < 0):
            target = -target
        if code & ROUNDED:
            if zone is other and abs(target - original) > graphics.cut_in:
                target = original
            target = graphics.rounding(target)
        self._set_distance(code, point, original, target)

    def _or_single(self, distance: int) -> int:
        """Take the single width instead of a distance that is close to it."""
        graphics = self.graphics
        if abs(abs(distance) - graphics.single_width) >= graphics.single_cut_in:
            return distance
        return graphics.single_width if distance >= 0 else -graphics.single_width

    def _set_distance(self, code: int, point: int, original: int, target: int) -> None:
        """Move a point so far from rp0, but not closer than the minimum, and make it rp2."""
        graphics, origin = self.graphics, self.graphics.reference[0]
        if code & AT_LEAST:
            least = graphics.minimum
            target = max(target, least) if original >= 0 else min(target, -least)
        zone, other = self.zone(1), self.zone(0)
        self.move(zone, point, target - self.between((zone, point), (other, origin)))
        graphics.reference = [point if code & NEW_REFERENCE else origin, origin, point]

    # --- several points at once

    def align_to_reference(self, _code: int) -> None:
        """ALIGNRP: move points until they measure the same as rp0."""
        zone, other, origin = self.zone(1), self.zone(0), self.graphics.reference[0]
        for _ in self._loop():
            point = self.pop()
            self.move(zone, point, -self.between((zone, point), (other, origin)))

    def align_points(self, _code: int) -> None:
        """ALIGNPTS: move two points to the middle between them."""
        first, second = self.pop(), self.pop()
        near, far = self.zone(1), self.zone(0)
        half = ratio(self.between((far, second), (near, first)), 1, 2)
        self.move(near, first, half)
        self.move(far, second, -half)

    def interpolate(self, _code: int) -> None:
        """IP: put points between rp1 and rp2 in the same proportion as in the design."""
        graphics = self.graphics
        zone, near, far = self.zone(2), self.zone(0), self.zone(1)
        first, last = (near, graphics.reference[1]), (far, graphics.reference[2])
        # The parts of a composite are scaled already: what it has for a design is no such units.
        in_design = self.letter is zone is near is far and not self.is_composite
        whole = self._before(last, first, in_design=in_design)
        now = self.between(last, first)
        for _ in self._loop():
            item = (zone, self.pop())
            part = self._before(item, first, in_design=in_design)
            unstretched = self.scaled(part) if in_design else part
            target = ratio(part, now, whole) if whole else unstretched
            self.move(*item, target - self.between(item, first))

    def _before(self, one: tuple[Zone, int], other: tuple[Zone, int], *, in_design: bool) -> int:
        """Return a distance in the design, or after scaling if a point is not of the letter."""
        places = []
        for zone, point in (one, other):
            zone.check(point)
            places.append(zone.design[point] if in_design else zone.scaled[point])
        (ax, ay), (bx, by) = places
        return self.measure(ax - bx, ay - by, self.graphics.original)

    def _shift_of(self, code: int) -> tuple[Vector, tuple[Zone, int]]:
        """Return how far a reference point has moved, and which one it is."""
        graphics = self.graphics
        pointer, reference = (0, 1) if code & 1 else (1, 2)
        zone, point = self.zone(pointer), graphics.reference[reference]
        (x, y), (x0, y0) = zone.now[zone.check(point)], zone.scaled[point]
        distance = self.measure(x - x0, y - y0)
        fx, fy = graphics.freedom
        steepness = self._steepness
        shift = ratio(distance, fx, steepness), ratio(distance, fy, steepness)
        return shift, (zone, point)

    def _shift(self, zone: Zone, point: int, shift: Vector, *, touch: bool) -> None:
        """Move a point by so much, in the directions in which it is free."""
        place = zone.now[zone.check(point)]
        for axis, mark in ((0, TOUCHED_X), (1, TOUCHED_Y)):
            if self.graphics.freedom[axis]:
                place[axis] += shift[axis]
                zone.touched[point] |= mark if touch else 0
        if abs(place[0]) > FAR or abs(place[1]) > FAR:
            raise FontError("an instruction moves a point out of reach")

    def shift_points(self, code: int) -> None:
        """SHP: move points as far as a reference point has moved."""
        shift, _source = self._shift_of(code)
        for _ in self._loop():
            self._shift(self.zone(2), self.pop(), shift, touch=True)

    def shift_contour(self, code: int) -> None:
        """SHC: the same for a whole contour."""
        contour, zone = self.pop(), self.zone(2)
        shift, source = self._shift_of(code)
        ends = zone.ends or [len(zone) - 1]
        if not 0 <= contour < len(ends):
            raise FontError(f"an instruction asks for contour {contour} of {len(ends)}")
        start = ends[contour - 1] + 1 if contour else 0
        self.count(ends[contour] - start)
        for point in range(start, ends[contour] + 1):
            if (zone, point) != source:
                self._shift(zone, point, shift, touch=True)

    def shift_zone(self, code: int) -> None:
        """SHZ: the same for all points of a zone, that on the stack and not that of a pointer."""
        number = self.pop()
        if number not in (0, 1):
            raise FontError(f"an instruction asks for zone {number}")
        shift, source = self._shift_of(code)
        zone = self.letter if number else self.twilight
        self.count(len(zone))
        for point in range(len(zone) - (0 if zone is self.twilight else PHANTOMS)):
            if (zone, point) != source:
                self._shift(zone, point, shift, touch=False)

    def shift_by_pixels(self, _code: int) -> None:
        """SHPIX: move points by a distance from the stack."""
        shift = self._along_freedom(self.pop())
        for _ in self._loop():
            self._shift(self.zone(2), self.pop(), shift, touch=True)

    def to_intersection(self, _code: int) -> None:
        """ISECT: put a point where two lines meet."""
        b_end, b_start, a_end, a_start, point = (self.pop() for _ in range(5))
        zone, lines = self.zone(2), ((self.zone(1), a_start, a_end), (self.zone(0), b_start, b_end))
        (ax, ay, adx, ady), (bx, by, bdx, bdy) = (_line(*line) for line in lines)
        across = adx * bdy - ady * bdx
        zone.check(point)
        if across:
            part = (bx - ax) * bdy - (by - ay) * bdx
            zone.now[point] = [ax + ratio(part, adx, across), ay + ratio(part, ady, across)]
        else:  # side by side: the middle of all four ends
            zone.now[point] = [
                (2 * ax + adx + 2 * bx + bdx) // 4,
                (2 * ay + ady + 2 * by + bdy) // 4,
            ]
        zone.touched[point] |= TOUCHED_X | TOUCHED_Y
        if max(map(abs, zone.now[point])) > FAR:
            raise FontError("an instruction moves a point out of reach")

    def interpolate_untouched(self, code: int) -> None:
        """IUP: move the points that no instruction has touched along with their neighbours."""
        axis, mark = (0, TOUCHED_X) if code & 1 else (1, TOUCHED_Y)
        zone, start = self.letter, 0
        self.count(len(zone))
        for end in zone.ends:
            contour = list(range(start, end + 1))
            touched = [point for point in contour if zone.touched[point] & mark]
            for index, point in enumerate(touched):
                after = touched[(index + 1) % len(touched)]
                begin, stop = point - start + 1, after - start
                between = contour[begin:stop] if after > point else contour[begin:] + contour[:stop]
                _follow(zone, axis, between, (point, after))
            start = end + 1


def _line(zone: Zone, start: int, end: int) -> tuple[int, int, int, int]:
    """Return the start of a line and the way to its end."""
    (x, y), (x1, y1) = zone.now[zone.check(start)], zone.now[zone.check(end)]
    return x, y, x1 - x, y1 - y


def _follow(zone: Zone, axis: int, points: list[int], ends: tuple[int, int]) -> None:
    """Put points between two others as in the design; those outside move with the nearer one."""
    low, high = sorted(ends, key=lambda point: zone.design[point][axis])
    (low_design, high_design), (low_old, high_old), (low_now, high_now) = (
        (places[low][axis], places[high][axis]) for places in (zone.design, zone.scaled, zone.now)
    )
    for point in points:
        old = zone.scaled[point][axis]
        if old <= low_old:
            new = old + low_now - low_old
        elif old >= high_old:
            new = old + high_now - high_old
        elif low_design == high_design:
            new = low_now
        else:
            part = zone.design[point][axis] - low_design
            new = low_now + ratio(part, high_now - low_now, high_design - low_design)
        zone.now[point][axis] = new
