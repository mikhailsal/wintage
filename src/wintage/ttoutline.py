"""The outline of a letter of a TrueType font, fitted to the pixels of a size.

Written from the published TrueType specification. One thing it does not say, and the letters
that Windows 95 and 98 draw do: before its instructions run, a letter is moved sideways until its
origin lies between two pixels. Without that "H" or ")" of Arial get a stem one pixel further left
in some sizes.
"""

from __future__ import annotations

from itertools import pairwise
from typing import TYPE_CHECKING, NamedTuple

from wintage.sfnt import FontError
from wintage.ttmachine import Machine
from wintage.ttpoints import ONE, PIXEL, Zone, ratio, whole

if TYPE_CHECKING:
    from wintage.sfnt import Table, TrueTypeFile

MAX_POINTS = 4096  # of a letter; those of Windows' own fonts have some hundreds at most
MAX_PARTS = 32
MAX_DEPTH = 6  # parts that are made of parts
ON_CURVE, X_BYTE, Y_BYTE, REPEAT, X_SAME, Y_SAME = (1 << bit for bit in range(6))
# Flags of a part of a composite letter.
WORDS, OFFSETS, TO_GRID, ONE_SCALE = 1, 2, 4, 8
MORE, TWO_SCALES, MATRIX, INSTRUCTIONS, ITS_WIDTH = 0x20, 0x40, 0x80, 0x100, 0x200
PHANTOMS = 4

Point = tuple[int, int, bool]  # x and y in 1/64 of a pixel, and whether the curve goes through


class Outline(NamedTuple):
    """A letter, ready to be filled."""

    width: int  # pixels to the next letter
    contours: list[list[Point]]
    dropouts: bool  # parts that are too thin for a pixel are drawn all the same
    dropout_kind: int


class Part(NamedTuple):
    """One of the letters that a composite one is made of."""

    flags: int
    glyph: int
    first: int  # an offset, or a point of the letter so far
    second: int  # an offset, or a point of the part
    matrix: tuple[int, int, int, int]


class Sizer:
    """A font at one size."""

    def __init__(self, font: TrueTypeFile, size: int) -> None:
        """Run the programs that prepare the font for this size."""
        self._font = font
        self._machine = Machine(font, size)
        self.budget = self._machine.budget
        self._dropouts = (False, 0)
        self._parts = 0

    def outline(self, glyph: int) -> Outline:
        """Return an outline after its instructions."""
        self._parts = self._machine.steps = 0
        zone = self._fitted(glyph, 0)
        origin = zone.now[-PHANTOMS][0]
        contours, start = [], 0
        for end in zone.ends:
            points = range(start, end + 1)
            contours.append(
                [(zone.now[i][0] - origin, zone.now[i][1], zone.on_curve[i]) for i in points]
            )
            start = end + 1
        width = whole(zone.now[1 - PHANTOMS][0] - origin) // PIXEL
        return Outline(width, contours, *self._dropouts)

    def _fitted(self, glyph: int, depth: int) -> Zone:
        """Return the points of a letter after its instructions, and its four phantom points."""
        table = self._font.outline(glyph)
        width, bearing = self._font.width(glyph)
        if table is None:
            zone, code, is_composite = self._scaled([(0, 0), (width, 0)]), b"", False
        else:
            count, left = table.shorts(0, 2)
            origin = left - bearing
            edges = [(origin, 0), (origin + width, 0)]
            is_composite = count < 0
            if is_composite:
                zone, code = self._composite(table, edges, depth)
            else:
                zone, code = self._simple(table, count, edges)
        self._fit(zone, code, is_composite=is_composite)
        return zone

    def _fit(self, zone: Zone, code: bytes, *, is_composite: bool) -> None:
        """Put the origin between two pixels, round the width, and run the instructions."""
        origin = zone.scaled[-PHANTOMS][0]
        shift = whole(origin) - origin
        for places in (zone.scaled, zone.now):
            for place in places:
                place[0] += shift
        edge = zone.now[1 - PHANTOMS]
        edge[0] = whole(edge[0])
        self._dropouts = self._machine.fit(zone, code, is_composite=is_composite)

    def _scaled(self, places: list[tuple[int, int]]) -> Zone:
        """Return points of the design at this size; the last two are the phantom ones in x."""
        places = [*places, (0, 0), (0, 0)]
        self.budget.spend(len(places))
        zone, scaled = Zone(len(places)), self._machine.scaled
        zone.design = [list(place) for place in places]
        zone.scaled = [[scaled(x), scaled(y)] for x, y in places]
        zone.now = [list(place) for place in zone.scaled]
        return zone

    def _simple(
        self, table: Table, contours: int, edges: list[tuple[int, int]]
    ) -> tuple[Zone, bytes]:
        """Read a letter that has contours of its own."""
        ends = list(table.words(10, contours))
        if any(end <= before for before, end in pairwise(ends)):
            raise FontError("the contours of a letter are not in order")
        count = ends[-1] + 1 if ends else 0
        if count > MAX_POINTS:
            raise FontError(f"a letter has {count} points")
        at = 10 + 2 * contours
        length = table.word(at)
        code = bytes(table.part(at + 2, length))
        flags, at = _flags(table, at + 2 + length, count)
        across, at = _coordinates(table, at, flags, (X_BYTE, X_SAME))
        upwards, _at = _coordinates(table, at, flags, (Y_BYTE, Y_SAME))
        zone = self._scaled([*zip(across, upwards, strict=True), *edges])
        zone.on_curve[:count] = [bool(flag & ON_CURVE) for flag in flags]
        zone.ends = ends
        return zone, code

    def _composite(
        self, table: Table, edges: list[tuple[int, int]], depth: int
    ) -> tuple[Zone, bytes]:
        """Put a letter together from others, such as "Й" from "И" and the sign above it."""
        if depth >= MAX_DEPTH:
            raise FontError("a letter is made of parts without an end")
        letter, phantoms = Zone(0), self._scaled(edges).now
        parts, code = _parts(table)
        for part in parts:
            self._parts += 1
            if self._parts > MAX_PARTS:
                raise FontError("a letter is made of too many parts")
            zone = self._fitted(part.glyph, depth + 1)
            if part.flags & ITS_WIDTH:
                phantoms = [list(place) for place in zone.now[-PHANTOMS:]]
            self._add(letter, zone, part)
        letter.now += phantoms
        if len(letter.now) > MAX_POINTS:
            raise FontError(f"a letter has {len(letter.now)} points")
        letter.on_curve += [True] * PHANTOMS
        letter.touched = [0] * len(letter.now)
        # For the instructions of the whole letter, its parts as they are now are the design.
        letter.scaled = [list(place) for place in letter.now]
        letter.design = [list(place) for place in letter.now]
        return letter, code

    def _add(self, letter: Zone, zone: Zone, part: Part) -> None:
        """Put a part at its place."""
        points = len(zone) - PHANTOMS
        self.budget.spend(points)
        places = zone.now[:points]
        xx, xy, yx, yy = part.matrix
        if part.matrix != (ONE, 0, 0, ONE):
            places = [
                [ratio(x, xx, ONE) + ratio(y, yx, ONE), ratio(x, xy, ONE) + ratio(y, yy, ONE)]
                for x, y in places
            ]
        if part.flags & OFFSETS:
            dx, dy = (self._machine.scaled(units) for units in (part.first, part.second))
            if part.flags & TO_GRID:
                dx, dy = whole(dx), whole(dy)
        elif part.first < len(letter) and part.second < points:
            (ax, ay), (bx, by) = letter.now[part.first], places[part.second]
            dx, dy = ax - bx, ay - by
        else:
            raise FontError("a part of a letter is put at a point that is not there")
        before = len(letter.now)
        letter.now += [[x + dx, y + dy] for x, y in places]
        letter.on_curve += zone.on_curve[:points]
        letter.ends += [end + before for end in zone.ends]


def _flags(table: Table, at: int, count: int) -> tuple[list[int], int]:
    """Read what kind each point is of; returns where the coordinates begin."""
    flags: list[int] = []
    while len(flags) < count:
        flag = table.part(at, 1)[0]
        times = table.part(at + 1, 1)[0] if flag & REPEAT else 0
        flags += [flag] * (times + 1)
        at += 2 if flag & REPEAT else 1
    return flags[:count], at


def _coordinates(
    table: Table, at: int, flags: list[int], bits: tuple[int, int]
) -> tuple[list[int], int]:
    """Read one coordinate of all points: each one is given as the way from the last."""
    short, same = bits
    value, result = 0, []
    for flag in flags:
        if flag & short:
            step = table.part(at, 1)[0]
            value += step if flag & same else -step
            at += 1
        elif not flag & same:
            value += table.short(at)
            at += 2
        result.append(value)
    return result, at


def _parts(table: Table) -> tuple[list[Part], bytes]:
    """Read what a composite letter is made of, and its instructions."""
    parts: list[Part] = []
    at, flags = 10, MORE
    while flags & MORE:
        if len(parts) >= MAX_PARTS:
            raise FontError("a letter is made of too many parts")
        flags, glyph = table.words(at, 2)
        if flags & WORDS:
            first, second = (table.shorts if flags & OFFSETS else table.words)(at + 4, 2)
        else:
            pair = table.part(at + 4, 2)
            signed = flags & OFFSETS != 0
            first, second = (int.from_bytes(pair[i : i + 1], "big", signed=signed) for i in (0, 1))
        at += 8 if flags & WORDS else 6
        matrix = (ONE, 0, 0, ONE)
        if flags & ONE_SCALE:
            scale = table.short(at)
            matrix, at = (scale, 0, 0, scale), at + 2
        elif flags & TWO_SCALES:
            across, upwards = table.shorts(at, 2)
            matrix, at = (across, 0, 0, upwards), at + 4
        elif flags & MATRIX:
            xx, xy, yx, yy = table.shorts(at, 4)
            matrix, at = (xx, xy, yx, yy), at + 8
        parts.append(Part(flags, glyph, first, second, matrix))
    length = table.word(at) if flags & INSTRUCTIONS else 0
    return parts, bytes(table.part(at + 2, length)) if length else b""
