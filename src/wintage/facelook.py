"""Which face is a text on the screen written in? Tried out, with the letters of every font.

In two rounds, for to draw all letters of all fonts in all sizes would take minutes. First the
most frequent letters, by the shapes that they are made of: joined pixels of one colour. Then all
letters of the few best faces, and the text is read with each as any screen is.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from itertools import pairwise
from statistics import median
from typing import TYPE_CHECKING, NamedTuple

from wintage.faces import SIZES, Face, draw_faces
from wintage.fonts import MIN_LETTER_INK, Font
from wintage.reading import Reader
from wintage.screentext import UNKNOWN

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence
    from pathlib import Path

    from wintage.png import RgbImage

# Letters of the first round; the second part only where the first is not there: a text of capitals
# or digits. In Russian and English, where a Cyrillic "o" stands for the Latin one too.
FREQUENT = ("оеанитсрлвк tnshrdu", "ОЕАНИТСРЛВКП NSLDU 0123458")
FREQUENT_LATIN = ("oeaintsrhldu", "OEAINTSRHLDU 0123458")
BEST = 8  # faces that go on to the second round
PART = 0.15  # of the pixels that stand in letter-like shapes: those letters are there
SMALLEST, LARGEST = 5, 72  # pixels: the height of a letter
# A letter is so high, in parts of the size that it is written in: a capital, or a small one.
CAPITAL, SMALL = 0.8, 0.42
ENOUGH = 5  # letters and digits: fewer may fit by chance
LEAD = 0.7  # of the best face's letters: another one must read fewer, or the same text

Run = tuple[int, int, int]  # row, first column, the one after the last
Shape = tuple[Run, ...]


class Looked(NamedTuple):
    """A face, the text that it reads and how many letters and digits that has."""

    face: Face
    font: Font
    text: str
    letters: int


def look(image: RgbImage, fonts: Mapping[str, Path], chars: str) -> tuple[list[Looked], int]:
    """Return the faces that read something of a picture, the best one first, and how many tried."""
    shapes = Counter(shape for shape in _shapes(_rows_of(image)) if _ink(shape) >= MIN_LETTER_INK)
    sizes = sizes_for(shapes)
    faces = [Face(file, size) for file in fonts.values() for size in sizes]
    scores: dict[Face, int] = {}
    for letters in FREQUENT if FREQUENT[0][0] in chars else FREQUENT_LATIN:
        drawn = draw_faces(faces, "".join(char for char in letters if char in chars))
        for face, font in zip(faces, drawn, strict=True):
            if isinstance(font, Font):
                scores[face] = scores.get(face, 0) + _explained(shapes, font)
        whole = sum(_ink(shape) * times for shape, times in shapes.items())
        if max(scores.values(), default=0) > PART * whole:
            break
    best = sorted((face for face in scores if scores[face]), key=lambda face: -scores[face])[:BEST]
    found = []
    for face, font in zip(best, draw_faces(best, chars), strict=True):
        if isinstance(font, Font):
            text, count = read_with([font], image)
            if count > 0:
                found.append(Looked(face, font, text, count))
    return sorted(found, key=lambda one: -one.letters), len(faces)


def read_with(fonts: Iterable[Font], image: RgbImage) -> tuple[str, int]:
    """Read a picture with these fonts alone; return the text and its letters and digits.

    What cannot be read costs one: a face that fits everywhere goes before a similar one.
    """
    text = Reader(fonts).read(image).text()
    return text, sum(char.isalnum() - (char == UNKNOWN) for char in text)


def winner(found: Sequence[Looked]) -> Looked | None:
    """Return the best face if it is beyond doubt: enough letters, and no other one near it."""
    if not found or found[0].letters < ENOUGH:
        return None
    best = found[0]
    near = [one for one in found[1:] if one.letters > LEAD * best.letters]
    return best if all(one.text == best.text for one in near) else None


def sizes_for(shapes: Mapping[Shape, int]) -> list[int]:
    """Return the sizes that a text of these shapes may be written in."""
    heights = [
        height
        for shape, times in shapes.items()
        for height in [shape[-1][0] + 1] * times
        if SMALLEST <= height <= LARGEST and _width(shape) <= 2 * height
    ]
    if not heights:
        return []
    middle = median(heights)
    return [size for size in SIZES if middle / CAPITAL <= size <= middle / SMALL]


def _explained(shapes: Mapping[Shape, int], font: Font) -> int:
    """Count the pixels of the shapes that letters of this font are made of."""
    known = {shape for glyph in font.glyphs for shape in _shapes(_rows(glyph.picture, font.height))}
    return sum(_ink(shape) * shapes[shape] for shape in known if shape in shapes)


def _ink(shape: Shape) -> int:
    """Count the pixels; a plain box has none, for anything may be one."""
    if len({(start, end) for _row, start, end in shape}) == 1:
        return 0
    return sum(end - start for _row, start, end in shape)


def _width(shape: Shape) -> int:
    return max(end for _row, _start, end in shape)


def _rows_of(image: RgbImage) -> Iterator[list[bytes]]:
    for y in range(image.height):
        row = image.pixels[3 * y * image.width : 3 * (y + 1) * image.width]
        yield [row[x : x + 3] for x in range(0, len(row), 3)]


def _rows(columns: tuple[int, ...], height: int) -> Iterator[list[bytes]]:
    for y in range(height):
        yield [b"#" if column >> y & 1 else b"" for column in columns]


def _shapes(rows: Iterable[Sequence[bytes]]) -> Iterator[Shape]:
    """Yield the pixels of one colour that touch each other, at a corner too, moved to 0, 0."""
    for shape in _touching(rows):
        top, left = shape[0][0], min(start for _row, start, _end in shape)
        yield tuple((y - top, start - left, end - left) for y, start, end in shape)


def _touching(rows: Iterable[Sequence[bytes]]) -> Iterable[list[Run]]:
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
