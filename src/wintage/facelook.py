"""Which face is a text on the screen written in? Tried out, with the letters of every font.

In two rounds, for to draw all letters of all fonts in all sizes would take minutes. First the
most frequent letters, by the shapes that they are made of. Then all letters of the few best
faces, and the text is read with each as any screen is.

A wrong face is the worst that can come of this: it would read wrong letters from then on. So what
counts is not how much of the text a face reads, but how little it leaves (:func:`winner`).
"""

from __future__ import annotations

from collections import Counter
from statistics import median
from typing import TYPE_CHECKING, NamedTuple

from wintage.faces import SIZES, Face, draw_faces
from wintage.fonts import MIN_LETTER_INK, Font
from wintage.reading import Reader
from wintage.textplace import shapes_in

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence
    from pathlib import Path

    from wintage.textplace import Shape, TextPlace

# Letters of the first round; the second part only where the first is not there: a text of capitals
# or digits. In Russian the Latin ones that look like Cyrillic ones are there too: a font may have
# no others.
FREQUENT = ("оеанитсрлвк oeacptnshrdu", "ОЕАНИТСРЛВКП OEAHTCPNSLDU 0123458")
FREQUENT_LATIN = ("oeaintsrhldu", "OEAINTSRHLDU 0123458")
BEST = 8  # faces that go on to the second round
# Of the pixels that stand in letter-like shapes: those letters are there. In words of small ones
# they make up half; in capitals the small "o" of a larger size may fit every "O", up to 0.29.
PART = 0.35
SMALLEST, LARGEST = 5, 72  # pixels: the height of a letter
# A letter is so high, in parts of the size that it is written in: a capital, or a small one.
CAPITAL, SMALL = 0.8, 0.42
ENOUGH = 5  # letters and digits: fewer may fit by chance
SURE = 0.95  # of the text's pixels: a face that leaves more of them is another one
LEAD = 0.9  # of what the best face explains: no other face may come so near


class Read(NamedTuple):
    """What some fonts read at a place."""

    text: str
    ink: dict[bytes, int]  # pixels explained, by colour
    letters: dict[bytes, int]  # and letters and digits

    @property
    def colour(self) -> bytes:
        """The colour that it explains the most of."""
        return max(self.ink, key=self.ink.__getitem__, default=b"")

    def share(self, place: TextPlace) -> float:
        """Return how much of the text is explained, of 1: the pixels of its colour."""
        return self.ink[self.colour] / place.ink[self.colour] if self.ink else 0


class Looked(NamedTuple):
    """A face that reads something there."""

    face: Face
    font: Font
    read: Read

    @property
    def name(self) -> str:
        """What to call it: another file may have the same name in it."""
        return f"{self.font.name} {self.face.size} ({self.face.file.name})"


def look(place: TextPlace, fonts: Iterable[Path], chars: str) -> tuple[list[Looked], int]:
    """Return the faces that read something there, the best one first, and how many were tried."""
    shapes = Counter(
        {shape: times for shape, times in place.shapes.items() if _ink(shape) >= MIN_LETTER_INK}
    )
    sizes = sizes_for(shapes)
    faces = [Face(file, size) for file in fonts for size in sizes]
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
            read = read_with([font], place)
            if read.ink:
                found.append(Looked(face, font, read))
    return sorted(found, key=lambda one: -max(one.read.ink.values())), len(faces)


def read_with(fonts: Iterable[Font], place: TextPlace) -> Read:
    """Read a place with these fonts alone."""
    reader = Reader(fonts)
    found = reader.texts(place.image)
    ink: Counter[bytes] = Counter()
    letters: Counter[bytes] = Counter()
    for text in found:
        ink[text.colour] += text.ink
        letters[text.colour] += text.letters
    return Read(reader.screen_text(found).text(), ink, letters)


def reads_all(read: Read, place: TextPlace) -> bool:
    """Tell whether next to nothing of the text is left: the pixels of its colour."""
    return read.share(place) >= SURE


def is_read_already(read: Read, place: TextPlace) -> bool:
    """Tell whether no other face is needed there.

    A few letters do not tell that, nor does a text beside which another colour has more that is
    not read: that is the text to look for. The holes of letters are no text, but of the ground.
    """
    best = read.colour
    if read.letters.get(best, 0) < ENOUGH or not reads_all(read, place):
        return False
    left = (
        ink - read.ink.get(colour, 0)
        for colour, ink in place.ink.items()
        if colour not in (best, place.ground)
    )
    return max(left, default=0) <= read.ink[best]


def winner(found: Sequence[Looked], place: TextPlace) -> Looked | None:
    """Return the best face if it is beyond doubt.

    It reads enough letters and leaves next to nothing of the text, and no other one comes near it.
    Not even one that reads the same: on another text it may not, and nothing tells here which of
    them it is. Only a font that has just the same letters, in another file, is as good.
    """
    if not found:
        return None
    best = found[0]
    if best.read.letters[best.read.colour] < ENOUGH or not reads_all(best.read, place):
        return None
    return best if all(_is_far(one, best) for one in found[1:]) else None


def _is_far(one: Looked, best: Looked) -> bool:
    if one.font.glyphs == best.font.glyphs:
        return True
    colour = best.read.colour
    return one.read.ink.get(colour, 0) < LEAD * best.read.ink[colour]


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
    known = {
        shape for glyph in font.glyphs for shape in shapes_in(_rows(glyph.picture, font.height))
    }
    return sum(_ink(shape) * shapes[shape] for shape in known if shape in shapes)


def _ink(shape: Shape) -> int:
    """Count the pixels; a plain box has none, for anything may be one."""
    if len({(start, end) for _row, start, end in shape}) == 1:
        return 0
    return sum(end - start for _row, start, end in shape)


def _width(shape: Shape) -> int:
    return max(end for _row, _start, end in shape)


def _rows(columns: tuple[int, ...], height: int) -> Iterator[list[bytes]]:
    for y in range(height):
        yield [b"#" if column >> y & 1 else b"" for column in columns]
