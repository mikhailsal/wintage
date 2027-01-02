"""Fill the outline of a letter with pixels, by the rules of the TrueType specification.

1. A pixel is drawn if its centre is in the outline or on it.
2. Where a thin part goes between two centres of a row, the left pixel of the two is drawn; the
   lower one in a column. Not, though, if one of the two is there already, or, if the font wants
   it so, at the tip of a part that ends there.

The specification leaves open which one is drawn at the edge of a letter: there it is the one in
the box around the outline, as the letters that Windows 95 and 98 draw show.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from itertools import pairwise
from typing import TYPE_CHECKING, NamedTuple

from wintage.sfnt import FontError
from wintage.ttpoints import PIXEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from wintage.ttbudget import Budget
    from wintage.ttoutline import Outline, Point

CENTRE = PIXEL // 2
CLOSE = 1e-6  # of 1/64 of a pixel: the same place, for numbers that were divided
NO_DROPOUTS = (2, 3, 6, 7)  # kinds of SCANTYPE
WITH_TIPS = (0, 4)
IN_THE_MIDDLE = (4, 5)
CROSSINGS = 200_000  # of one letter with rows or columns; real ones have some hundreds
A_CROSSING = 3  # units of work: found, sorted, and looked at again for thin parts
PIXELS_A_UNIT = 8  # of a row, for a unit of work
ALL_SIDES = 2  # an outline that goes on crosses the sides of a square so often

Pixel = tuple[int, int]
Place = tuple[float, float]
Piece = tuple[Place, ...]  # a line, or a curve: start, the point that pulls it, end


class Crossing(NamedTuple):
    """Where the outline crosses a row or a column of centres."""

    at: float
    upwards: int  # 1 or -1


def fill(outline: Outline, reach: int, rows: range, budget: Budget) -> set[Pixel]:
    """Return the pixels of a letter: x from its origin, y up from the baseline.

    Only those in ``rows`` are made, and a few beside them. A letter that goes further than
    ``reach`` pixels is refused.
    """
    if any(max(abs(x), abs(y)) > reach * PIXEL for line in outline.contours for x, y, _ in line):
        raise FontError("a letter is many times larger than its size")
    pieces = [piece for contour in outline.contours for piece in _pieces(contour)]
    if not pieces:
        return set()
    grid = _Grid(pieces, budget)
    drawn: set[Pixel] = set()
    for row in grid.lines(1):
        if not rows.start - 1 <= row <= rows.stop:  # the thin parts look at the row next to them
            continue
        for touching in (False, True):
            for start, end in grid.spans(1, row, touching=touching):
                columns = range(_after(start), _before(end) + 1)
                budget.spend(len(columns) // PIXELS_A_UNIT)
                drawn.update((x, row) for x in columns)
    if outline.dropouts and outline.dropout_kind not in NO_DROPOUTS:
        for axis in (1, 0):
            _save_thin_parts(grid, axis, outline.dropout_kind, drawn)
    return drawn


def _save_thin_parts(grid: _Grid, axis: int, kind: int, drawn: set[Pixel]) -> None:
    """Draw a pixel where a part of the letter goes between two centres."""
    pixel: Callable[[int, int], Pixel] = (
        (lambda along, line: (along, line)) if axis else (lambda along, line: (line, along))
    )
    first, last = grid.box[1 - axis]
    for line in grid.lines(axis):
        for start, end in grid.spans(axis, line):
            before = _after(start) - 1
            if _before(end) != before:
                continue  # there is a centre in it
            if pixel(before, line) in drawn or pixel(before + 1, line) in drawn:
                continue
            if kind not in WITH_TIPS and grid.is_tip(axis, line, before):
                continue
            chosen = before
            if kind in IN_THE_MIDDLE and (start + end) / 2 > (before + 1) * PIXEL:
                chosen += 1
            drawn.add(pixel(max(first, min(last, chosen)), line))


class _Grid:
    """An outline on the grid of pixel centres. Axis 1 stands for rows, 0 for columns."""

    def __init__(self, pieces: list[Piece], budget: Budget) -> None:
        self._pieces = pieces
        self._budget = budget
        self.box = []  # the first and the last column and row that a pixel may be drawn in
        for axis in (0, 1):
            places = [place[axis] for piece in pieces for place in piece]
            first = _after(min(places))
            self.box.append((first, max(first, _before(max(places)))))
        self._crossings = {
            (axis, touching): self._all_crossings(axis, touching=touching)
            for axis, touching in ((1, False), (1, True), (0, False))
        }

    def _all_crossings(self, axis: int, *, touching: bool) -> dict[int, list[Crossing]]:
        """Return the crossings of each row or column, in order."""
        found: dict[int, list[Crossing]] = {}
        work = 0
        for piece in self._pieces:
            places = [place[axis] for place in piece]
            lines = range(_after(min(places)), _before(max(places)) + 1)
            work += len(lines)
            if work > CROSSINGS:
                raise FontError("the outline of a letter goes up and down too often")
            self._budget.spend(1 + A_CROSSING * len(lines))
            for line in lines:
                level = line * PIXEL + CENTRE
                found.setdefault(line, []).extend(_crossings(piece, axis, level, touching=touching))
        for crossings in found.values():
            crossings.sort()
        return found

    def lines(self, axis: int) -> range:
        """Return the rows or columns that the outline may cross."""
        first, last = self.box[axis]
        return range(first, last + 1)

    def crossings(self, axis: int, line: int, *, touching: bool = False) -> list[Crossing]:
        """Return the crossings of a row or column, in order.

        A line that only touches the centres from below does not cross them, but does with
        ``touching``.
        """
        return self._crossings[axis, touching].get(line, [])

    def spans(
        self, axis: int, line: int, *, touching: bool = False
    ) -> Iterator[tuple[float, float]]:
        """Return the stretches of a row or column that lie in the outline."""
        depth, start = 0, 0.0
        for crossing in self.crossings(axis, line, touching=touching):
            if not depth:
                start = crossing.at
            depth += crossing.upwards
            if not depth:
                yield start, crossing.at

    def is_tip(self, axis: int, line: int, before: int) -> bool:
        """Tell whether a part that goes between two centres ends before the next row.

        Then the outline crosses the other three sides of the square above, or of the one below,
        fewer than two times.
        """
        for far, side in ((line + 1, line), (line - 1, line - 1)):
            sides = self._between(axis, far, before)
            sides += self._between(1 - axis, before, side)
            sides += self._between(1 - axis, before + 1, side)
            if sides < ALL_SIDES:
                return True
        return False

    def _between(self, axis: int, line: int, before: int) -> int:
        """Count the crossings of a row or column between two neighbouring centres."""
        start = float(before * PIXEL + CENTRE)
        crossings = self.crossings(axis, line)
        first = bisect_right(crossings, start, key=_place)
        return bisect_right(crossings, start + PIXEL, first, key=_place) - first


def _place(crossing: Crossing) -> float:
    return crossing.at


def _after(place: float) -> int:
    """Return the first pixel whose centre is not before a place."""
    return math.ceil((place - CENTRE - CLOSE) / PIXEL)


def _before(place: float) -> int:
    """Return the last pixel whose centre is not after a place."""
    return math.floor((place - CENTRE + CLOSE) / PIXEL)


def _pieces(contour: list[Point]) -> Iterator[Piece]:
    """Return the lines and curves of a contour: between two pulling points it goes through."""
    points: list[Point] = []
    for (x, y, on_curve), (next_x, next_y, next_on) in pairwise([*contour, *contour[:1]]):
        points.append((x, y, on_curve))
        if not on_curve and not next_on:
            points.append(((x + next_x + 1) >> 1, (y + next_y + 1) >> 1, True))
    start = next((index for index, point in enumerate(points) if point[2]), None)
    if start is None:
        return  # a single point, which pulls nothing
    points = [*points[start:], *points[: start + 1]]
    piece: list[Place] = []
    for x, y, on_curve in points:
        piece.append((x, y))
        if on_curve and len(piece) > 1:
            yield tuple(piece)
            piece = [(x, y)]


def _crossings(piece: Piece, axis: int, level: int, *, touching: bool) -> Iterator[Crossing]:
    """Return where a line or a curve crosses a row (axis 1) or column of centres."""
    heights = [place[axis] - level for place in piece]

    def above(height: float) -> bool:
        return height >= 0 if touching else height > 0

    for start, end in _monotonous(heights):
        low, high = _height(heights, start), _height(heights, end)
        if above(low) != above(high):
            where = _solve(heights, start, end)
            across = _height([place[1 - axis] for place in piece], where)
            yield Crossing(across, 1 if above(high) else -1)


def _monotonous(heights: list[float]) -> Iterator[tuple[float, float]]:
    """Return the parts of a curve that only go up or only go down, from 0 to 1."""
    cuts = [0.0, 1.0]
    if len(heights) == 3:  # noqa: PLR2004 - a curve
        first, pull, last = heights
        bend = first - 2 * pull + last
        if bend and 0 < (first - pull) / bend < 1:
            cuts.insert(1, (first - pull) / bend)
    yield from pairwise(cuts)


def _height(heights: list[float], where: float) -> float:
    """Return a coordinate of a line or a curve at a place between 0 and 1."""
    if where in (0, 1):
        return heights[-1] if where else heights[0]
    rest = 1 - where
    if len(heights) == 2:  # noqa: PLR2004 - a line
        return rest * heights[0] + where * heights[1]
    first, pull, last = heights
    return rest * rest * first + 2 * rest * where * pull + where * where * last


def _solve(heights: list[float], start: float, end: float) -> float:
    """Return where a part that goes only up or only down has the height 0."""
    if len(heights) == 2:  # noqa: PLR2004 - a line
        return heights[0] / (heights[0] - heights[1])
    first, pull, last = heights
    bend, slope = first - 2 * pull + last, 2 * (pull - first)
    if not bend:
        return -first / slope
    root = math.sqrt(max(0.0, slope * slope - 4 * bend * first))
    both = ((-slope - root) / (2 * bend), (-slope + root) / (2 * bend))
    middle = (start + end) / 2
    return max(start, min(end, min(both, key=lambda where: abs(where - middle))))
