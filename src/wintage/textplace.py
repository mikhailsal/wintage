"""One place of a screen, cut down to what stands in it: the letters of a text, by their shapes.

A shape is the pixels of one colour that touch each other. Those that go on beyond the edge of the
place are left out: the ground, the lines above and below, half of a letter. So the place may be as
tight as the letters are, though the line that they are written in is higher.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from itertools import pairwise
from typing import TYPE_CHECKING, NamedTuple

from wintage.png import RgbImage

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from wintage.image import Region

ROOM = 48  # pixels around the place: a line has blank rows over its letters and under them
LONGEST = 96  # pixels side by side, or from top to bottom: what has more is a line or a frame

Run = tuple[int, int, int]  # row, first column, the one after the last
Shape = tuple[Run, ...]


class TextPlace(NamedTuple):
    """What stands in a place of the screen."""

    image: RgbImage  # the shapes alone, with room around them
    shapes: Counter[Shape]  # moved to 0, 0
    ink: Counter[bytes]  # pixels by their colour; in that of the ground, the holes of letters
    ground: bytes  # the colour that most of the place has


def place_of(frame: RgbImage, place: Region) -> TextPlace:
    """Take what stands in a place, and nothing that only reaches into it."""
    area = place.clip(frame.width, frame.height)
    # A pixel more on each side shows what goes on there.
    left, top = max(0, area.x - 1), max(0, area.y - 1)
    right, bottom = area.x + area.width, area.y + area.height
    rows = [
        [frame.pixels[at : at + 3] for at in _places(frame, y, left, min(frame.width, right + 1))]
        for y in range(top, min(frame.height, bottom + 1))
    ]
    shapes: Counter[Shape] = Counter()
    ink: Counter[bytes] = Counter()
    inside = []
    for runs in touching(rows):
        rows_of_it, starts, ends = zip(*runs, strict=True)
        first, last, before, after = min(rows_of_it), max(rows_of_it), min(starts), max(ends)
        if top + first < area.y or top + last >= bottom:
            continue
        if left + before < area.x or left + after > right:
            continue
        if last - first >= LONGEST or any(end - start > LONGEST for _y, start, end in runs):
            continue
        colour = rows[runs[0][0]][runs[0][1]]
        shapes[_moved(runs)] += 1
        ink[colour] += sum(end - start for _y, start, end in runs)
        inside.append((colour, runs))
    ground = Counter(pixel for row in rows for pixel in row).most_common(1)[0][0]
    return TextPlace(_painted(len(rows[0]), len(rows), inside), shapes, ink, ground)


def _places(frame: RgbImage, y: int, start: int, end: int) -> range:
    return range(3 * (y * frame.width + start), 3 * (y * frame.width + end), 3)


def _painted(width: int, height: int, inside: list[tuple[bytes, list[Run]]]) -> RgbImage:
    """Return a picture of these shapes with room around them, on a colour that none of them has."""
    used = {colour for colour, _runs in inside}
    numbers = (number.to_bytes(3, "big") for number in range(len(used) + 1))
    ground = next(colour for colour in numbers if colour not in used)
    width, height = width + 2 * ROOM, height + 2 * ROOM
    pixels = bytearray(ground * (width * height))
    for colour, runs in inside:
        for y, start, end in runs:
            at = 3 * ((y + ROOM) * width + start + ROOM)
            pixels[at : at + 3 * (end - start)] = colour * (end - start)
    return RgbImage(width, height, bytes(pixels))


def shapes_in(rows: Iterable[Sequence[bytes]]) -> Iterator[Shape]:
    """Yield the shapes of a picture, moved to 0, 0; ``b""`` is no pixel."""
    yield from map(_moved, touching(rows))


def _moved(runs: list[Run]) -> Shape:
    top, left = runs[0][0], min(start for _row, start, _end in runs)
    return tuple((y - top, start - left, end - left) for y, start, end in runs)


def touching(rows: Iterable[Sequence[bytes]]) -> Iterable[list[Run]]:
    """Return the pixels of one colour that touch each other, at a corner too, by rows."""
    above: list[int] = []  # the runs of the last row, by their numbers
    first_of: list[int] = []  # of each run: an earlier one of the same shape, or itself
    runs: list[tuple[Run, bytes]] = []

    def root(number: int) -> int:
        while first_of[number] != number:
            first_of[number] = number = first_of[first_of[number]]
        return number

    for y, row in enumerate(rows):
        line = []
        waiting = 0
        for start, end in _runs(row):
            number = len(runs)
            line.append(number)
            first_of.append(number)
            runs.append(((y, start, end), row[start]))
            while waiting < len(above) and runs[above[waiting]][0][2] < start:
                waiting += 1
            for other in above[waiting:]:
                (_row, left, _right), colour = runs[other]
                if left > end:
                    break
                if colour == row[start]:
                    one, two = sorted((root(other), root(number)))
                    first_of[two] = one
        above = line
    joined: dict[int, list[Run]] = defaultdict(list)
    for number, (run, _colour) in enumerate(runs):
        joined[root(number)].append(run)
    return joined.values()


def _runs(row: Sequence[bytes]) -> Iterator[tuple[int, int]]:
    """Yield where a row has pixels of one colour side by side; ``b""`` is no pixel."""
    changes = (x for x, (one, other) in enumerate(pairwise(row), 1) if one != other)
    for start, end in pairwise((0, *changes, len(row))):
        if start < end and row[start]:
            yield start, end
