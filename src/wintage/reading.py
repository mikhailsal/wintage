"""Read text off a graphics screen by exact comparison with the system's bitmap fonts.

Old Windows draws a letter as the same pixels every time, so nothing is guessed:

1. For every colour on the screen, each pixel column becomes one integer (bit = this colour).
2. A letter is looked up by its first drawn column, then its whole cell must match: the drawn
   pixels have the colour, the others do not. An underlined letter (a menu's hot key) counts too.
3. Letters standing exactly side by side, or a space apart, form a line; the split that explains
   the most pixels wins. Loose dots and strokes, which icons are full of, are not text.
4. What is drawn between two letters but matches none shows as :data:`UNKNOWN`: a mouse pointer
   over a word leaves a hole, never a wrong letter.

A picture may stand for several characters (Latin and Cyrillic "a"); :mod:`wintage.screentext`
picks one by the word around it.
"""

from __future__ import annotations

import sys
from collections import Counter, defaultdict
from itertools import compress
from operator import ne
from typing import TYPE_CHECKING, NamedTuple

from wintage.image import Region
from wintage.screentext import UNKNOWN, ScreenText, TextLine, join_twins, resolve
from wintage.strokes import stroke_before, without_dotted_lines

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping

    from wintage.fonts import Font, Glyph
    from wintage.png import RgbImage

MAX_COLOURS = 32  # those that begin most often; a photo has thousands
MIN_COLOUR_EDGES = 5  # a lone small "E": a stroke a row
MAX_WEAK = 12  # dots or dashes in a row; a longer row is a line of the picture
MAX_SPACES = 3  # more than this between two words makes them separate texts
MAX_GLYPH_WIDTH = 48
PEEK = 7  # rows of a word's first drawn column looked at before anything else
PEEK_NEXT = 4  # and of the column after it
HOLE_GAP = 3  # blank columns between a letter and what hides the next one
MAX_HOLE = 24
WORD_LETTERS = 4
MARGIN = 5  # pixels


class _Node:
    """A step in the tree of glyphs: the next column's pixels lead to the next node."""

    __slots__ = ("ends", "next")

    def __init__(self) -> None:
        self.next: dict[int, _Node] = {}
        self.ends: list[tuple[int, Glyph]] = []  # (font, glyph) whose last column this is


class _Hit(NamedTuple):
    x: int
    glyph: Glyph


class _Chain(NamedTuple):
    """Letters side by side, with the score that chose them."""

    ink: int
    hits: tuple[_Hit, ...]


_NOTHING = _Chain(0, ())


class _Start(NamedTuple):
    """A way a word can begin: the first pixel of its first drawn column is ``top`` rows down."""

    size: _Size
    top: int


class _Size:
    """Every glyph of one height, as a tree of pixel columns from left to right."""

    def __init__(self, height: int) -> None:
        self.height = height
        self.mask = (1 << height) - 1
        self.root = _Node()
        # First drawn column -> the column after it -> how many blank ones come before them.
        self.firsts: dict[int, dict[int, set[int]]] = defaultdict(lambda: defaultdict(set))
        self.weak: dict[int, list[tuple[tuple[int, ...], Glyph]]] = defaultdict(list)  # by font

    def add(self, font_index: int, font: Font, glyph: Glyph) -> None:
        """Index a glyph and its underlined form."""
        underline = 1 << (font.ascent + 1)
        forms = [glyph.columns]
        if glyph.ink and underline < 1 << font.height:
            forms.append(tuple(column | underline for column in glyph.columns))
        for columns in dict.fromkeys(forms):
            node = self.root
            for column in columns:
                node = node.next.setdefault(column, _Node())
            node.ends.append((font_index, glyph))
            if glyph.ink and not glyph.distinct:
                self.weak[font_index].append((columns, glyph))
            elif glyph.ink:
                lead = next(i for i, column in enumerate(columns) if column)
                self.firsts[columns[lead]][columns[lead + 1]].add(lead)

    def starts(self) -> Iterator[tuple[int, _Start]]:
        """Yield the ways to begin a word by what :func:`_peek` sees there."""
        found = set()
        for column, seconds in self.firsts.items():
            top = (column & -column).bit_length() - 1
            for second in seconds:
                for low in _with_any_rows_below(column >> top, self.height - top, PEEK):
                    for high in _with_any_rows_below(second >> top, self.height - top, PEEK_NEXT):
                        found.add((low | high << PEEK, top))
        for peek, top in found:
            yield peek, _Start(self, top)


def _peek(column: int, following: int, row: int) -> int:
    """Join the first rows of a column from this row down with fewer rows of the next column."""
    low = column >> row & ((1 << PEEK) - 1)
    return low | (following >> row & ((1 << PEEK_NEXT) - 1)) << PEEK


def _with_any_rows_below(rows: int, known: int, wanted: int) -> Iterator[int]:
    """Yield the wanted number of rows; those under the letter may hold anything."""
    known = min(known, wanted)
    for below in range(1 << (wanted - known)):
        yield rows & ((1 << known) - 1) | below << known


class Reader:
    """Reads screens drawn with the given fonts."""

    def __init__(self, fonts: Iterable[Font]) -> None:
        """Index the fonts; this takes a moment, so keep the reader."""
        self.fonts = tuple(fonts)
        sizes: dict[int, _Size] = {}
        # Without the blank columns after it an "I" may be an "l": at the end of a line they are.
        self._last: list[dict[tuple[int, ...], str]] = []
        for index, font in enumerate(self.fonts):
            size = sizes.setdefault(font.height, _Size(font.height))
            last: dict[tuple[int, ...], str] = defaultdict(str)
            for glyph in font.glyphs:
                size.add(index, font, glyph)
                last[_without_margin(glyph)] += glyph.chars
            self._last.append(last)
        self._twins: dict[tuple[int, ...], dict[str, str]] = {}  # by the fonts of a line
        self._starts: list[list[_Start]] = [[] for _ in range(1 << (PEEK + PEEK_NEXT))]
        for size in sizes.values():
            for peek, start in size.starts():
                self._starts[peek].append(start)

    def read(self, image: RgbImage) -> ScreenText:
        """Return the texts on the screen, top to bottom, then left to right."""
        found: list[_Found] = []
        for colour, whole in _colour_columns(image):
            columns = without_dotted_lines(whole)
            for (font, y), chains in self._chains(columns, image.height).items():
                lines = _lines(columns, (font, self.fonts[font]), self._last[font], y, chains)
                found += [line._replace(colour=colour) for line in lines]
        clear = _without_scraps([self._begun(image, one) for one in _without_shadows(found)])
        texts = [
            TextLine(resolve(item.options), item.region, item.starts, self._twins_in(item.fonts))
            for item in clear
        ]
        texts.sort(key=lambda line: (line.region.y, line.region.x))
        return ScreenText(tuple(texts))

    def _begun(self, image: RgbImage, text: _Found) -> _Found:
        """Add a first word of one stroke, which the text was read without."""
        if not text.letters or (text.letters == 1 and not all(text.clear)):
            return text  # it may be a part of a picture itself
        stroke = stroke_before(image, text.region, self.fonts[text.fonts[0]], text.colour)
        if stroke is None:
            return text
        x, chars = stroke
        first, region = text.region.x, text.region
        return text._replace(
            options=(chars, " ", *text.options),
            starts=(x, first - self.fonts[text.fonts[0]].space, *text.starts),
            region=Region(x, region.y, region.width + first - x, region.height),
            clear=(True, text.clear[1]),
        )

    def _twins_in(self, fonts: tuple[int, ...]) -> dict[str, str]:
        """Return the characters that look the same in these fonts, by character."""
        if fonts not in self._twins:
            pictures: dict[tuple[int, ...], str] = defaultdict(str)
            for font in fonts:
                for picture, chars in self._last[font].items():
                    pictures[picture] += chars
            same = [chars for chars in pictures.values() if len(set(chars)) > 1]
            twins = join_twins({char: chars.replace(char, "") for char in chars} for chars in same)
            self._twins.setdefault(fonts, twins)  # threads may share a reader
        return self._twins[fonts]

    def _chains(self, columns: list[int], height: int) -> dict[tuple[int, int], list[_Chain]]:
        """Read on from every place where a word can begin; grouped by font and top row."""
        result: dict[tuple[int, int], list[_Chain]] = defaultdict(list)
        words: dict[tuple[int, int], _Words] = {}
        before = 0
        after = [*columns[1:], 0]
        for x, column in enumerate(columns):
            runs = column & ~(column << 1) & ~before  # vertical runs with nothing to the left
            before = column
            while runs:
                low = runs & -runs
                runs ^= low
                row = low.bit_length() - 1
                for size, top in self._starts[_peek(column, after[x], row)]:
                    y = row - top
                    if y < 0 or y + size.height > height:
                        continue
                    seconds = size.firsts.get(column >> y & size.mask)
                    if seconds is None:
                        continue
                    for lead in seconds.get(after[x] >> y & size.mask, ()):
                        if (size.height, y) not in words:
                            words[size.height, y] = _Words(columns, size, y)
                        for font, chain in words[size.height, y].begin(x - lead):
                            result[font, y].append(chain)
        return result


class _Place(NamedTuple):
    """Where to read on: how many spaces, and dots or strokes, came just before."""

    font: int
    x: int
    spaces: int = 0
    weak: int = 0


class _Words:
    """Reads the words whose letters have their top on one row."""

    def __init__(self, columns: list[int], size: _Size, y: int) -> None:
        self._columns = columns
        self._size = size
        self._y = y
        self._memo: dict[_Place, _Chain] = {}
        self._seen: dict[int, list[tuple[int, Glyph]]] = {}
        self._read_to: dict[int, int] = {}  # font -> where its last text ends

    def begin(self, x: int) -> Iterator[tuple[int, _Chain]]:
        """Yield, per font, the text that begins here, unless it is a part of one already read."""
        if x < 0:
            return
        for font in {font for font, _glyph in self._glyphs(x)}:
            read_to = self._read_to.get(font, 0)
            if x < read_to:
                continue
            chain = self._read(font, x)
            if any(hit.glyph.distinct for hit in chain.hits):  # not the dots of an icon
                last = chain.hits[-1]
                self._read_to[font] = last.x + last.glyph.width
                yield font, self._with_weak(font, chain, read_to)

    def _with_weak(self, font: int, chain: _Chain, start: int) -> _Chain:
        """Add the dots, dashes and strokes ("I", "l") just before a text, from ``start`` on."""
        y, mask = self._y, self._size.mask
        while True:
            end = chain.hits[0].x
            before = tuple(
                column >> y & mask
                for column in self._columns[max(start, end - MAX_GLYPH_WIDTH) : end]
            )
            fits = [
                glyph
                for columns, glyph in self._size.weak[font]
                if before[-len(columns) :] == columns
            ]
            if not fits:
                return chain
            best = max(fits, key=lambda glyph: glyph.ink)
            hit = _Hit(end - best.width, best)
            chain = _Chain(chain.ink + best.ink, (hit, *chain.hits))

    def _glyphs(self, x: int) -> list[tuple[int, Glyph]]:
        """Return every glyph whose cell matches the screen exactly from this column on."""
        if x in self._seen:
            return self._seen[x]
        found = self._seen[x] = []
        node: _Node | None = self._size.root
        y, mask = self._y, self._size.mask
        for column in self._columns[x : x + MAX_GLYPH_WIDTH]:
            node = node.next.get(column >> y & mask) if node else None
            if node is None:
                break
            found += node.ends
        return found

    def _read(self, font: int, x: int) -> _Chain:
        """Return the split into letters that explains the most pixels, from here to the right.

        What follows a place is worked out before the place itself; a stack and not recursion,
        for a line may be longer than Python's stack is deep.
        """
        start = _Place(font, x)
        todo = [start]
        while todo:
            place = todo[-1]
            steps = [] if place in self._memo else self._steps(place)
            if ahead := [after for _glyph, after in steps if after not in self._memo]:
                todo += ahead
                continue
            todo.pop()
            if place not in self._memo:
                self._memo[place] = self._best(place.x, steps)
        return self._memo[start]

    def _steps(self, place: _Place) -> list[tuple[Glyph, _Place]]:
        """Return the letters that can stand here, each with the place after it."""
        steps = []
        for font, glyph in self._glyphs(place.x):
            spaces = 0 if glyph.ink else place.spaces + 1
            weak = 0 if glyph.distinct else place.weak + 1
            if font == place.font and spaces <= MAX_SPACES and weak <= MAX_WEAK:
                steps.append((glyph, _Place(font, place.x + glyph.width, spaces, weak)))
        return steps

    def _best(self, x: int, steps: list[tuple[Glyph, _Place]]) -> _Chain:
        best = _NOTHING
        for glyph, after in steps:
            rest = self._memo[after]
            if glyph.ink or rest.hits:  # no spaces at the end
                chain = _Chain(glyph.ink + rest.ink, (_Hit(x, glyph), *rest.hits))
                best = max(best, chain, key=_score)
        return best


def _score(chain: _Chain) -> tuple[int, int]:
    return chain.ink, -len(chain.hits)


class _Found(NamedTuple):
    fonts: tuple[int, ...]  # several if they draw this text alike
    ink: int
    options: tuple[str, ...]  # per character: what it may be
    starts: tuple[int, ...]  # per character: its x
    region: Region
    clear: tuple[bool, bool]  # are there blank columns to the left, to the right
    colour: bytes = b""

    @property
    def letters(self) -> int:
        """How many letters and digits were read."""
        return sum(1 for chars in self.options if chars[0].isalnum())


def _colour_columns(image: RgbImage) -> Iterator[tuple[bytes, list[int]]]:
    """Yield the commonest colours and the screen's columns as integers (bit 0 is the top row).

    What counts is how often a colour begins from left to right, not its pixels: the stripes of a
    shaded ground, as setup programs have it, are large, but begin once a row; letters do it often.
    """
    count = image.width * image.height
    packed = bytearray(count * 4)
    for channel in range(3):
        packed[channel::4] = image.pixels[channel::3]
    dots = memoryview(packed).cast("I")
    colours = Counter(compress(dots[1:], map(ne, dots, dots[1:]))).most_common(MAX_COLOURS)
    planes = [image.pixels[channel::3] for channel in range(3)]
    for colour, edges in colours:
        if edges < MIN_COLOUR_EDGES:
            return
        mask = -1
        dot = colour.to_bytes(4, sys.byteorder)[:3]
        for plane, value in zip(planes, dot, strict=True):
            table = bytes(0xFF if byte == value else 0 for byte in range(256))
            mask &= int.from_bytes(plane.translate(table), "little")
        digits = (mask & int.from_bytes(b"\x01" * count, "little")).to_bytes(count, "little")
        digits = digits.translate(bytes(range(48, 256)) + bytes(48))  # 0, 1 -> "0", "1"
        bottom = count - image.width
        yield dot, [int(digits[bottom + x :: -image.width], 2) for x in range(image.width)]


def _without_margin(glyph: Glyph) -> tuple[int, ...]:
    columns = glyph.columns
    while columns and not columns[-1]:
        columns = columns[:-1]
    return columns


def _lines(
    columns: list[int],
    face: tuple[int, Font],
    last: Mapping[tuple[int, ...], str],
    y: int,
    chains: list[_Chain],
) -> list[_Found]:
    """Turn the texts of one font on one row into lines: a covered letter does not split one."""
    height = face[1].height
    result: list[_Found] = []
    line: list[_Hit] = []
    cells: list[tuple[int, str]] = []  # x of a character and what it may be
    for chain in chains:
        if line:
            end = line[-1].x + line[-1].glyph.width
            start = chain.hits[0].x
            if start > end and _is_hole(columns, end, start, y, height):
                cells.append((end, UNKNOWN))
            elif start > end:
                result.append(_found(columns, face, line, cells, y))
                line, cells = [], []
        line += chain.hits
        cells += [(hit.x, hit.glyph.chars) for hit in chain.hits[:-1]]
        cells.append((chain.hits[-1].x, last[_without_margin(chain.hits[-1].glyph)]))
    if line:
        result.append(_found(columns, face, line, cells, y))
    return result


def _found(
    columns: list[int],
    face: tuple[int, Font],
    line: list[_Hit],
    cells: list[tuple[int, str]],
    y: int,
) -> _Found:
    index, font = face
    left, right = line[0].x, line[-1].x + line[-1].glyph.width
    mask = (1 << font.height) - 1
    before, after = columns[max(0, left - MARGIN) : left], columns[right : right + MARGIN]
    clear = not any(c >> y & mask for c in before), not any(c >> y & mask for c in after)
    region = Region(left, y, right - left, font.height)
    starts, options = zip(*cells, strict=True)
    return _Found((index,), sum(hit.glyph.ink for hit in line), options, starts, region, clear)


def _is_hole(columns: list[int], start: int, end: int, y: int, height: int) -> bool:
    """Tell a covered letter (ink close to both neighbours) from the space between two texts."""
    if end - start > MAX_HOLE:
        return False
    mask = (1 << height) - 1
    blank = 0
    for x in range(start, end):
        blank = 0 if columns[x] >> y & mask else blank + 1
        if blank > HOLE_GAP:
            return False
    return True


def _without_shadows(found: list[_Found]) -> list[_Found]:
    """Drop a text lying over a better one: read by a similar font, or a disabled one's edge.

    Of two fonts that explain the same pixels neither is better: one may have only the Latin
    letters. What each of them says is kept.
    """
    kept: list[_Found] = []
    for item in sorted(found, key=lambda one: one.ink, reverse=True):
        over = [i for i, other in enumerate(kept) if _overlap(item.region, other.region)]
        if not over:
            kept.append(item)
        elif _is_same(kept[over[0]], item):
            kept[over[0]] = _joined(kept[over[0]], item)
    return kept


def _is_same(one: _Found, other: _Found) -> bool:
    place = one.region.y, one.starts, one.ink
    return place == (other.region.y, other.starts, other.ink)


def _joined(one: _Found, other: _Found) -> _Found:
    pairs = zip(one.options, other.options, strict=True)
    options = tuple("".join(dict.fromkeys(mine + others)) for mine, others in pairs)
    return one._replace(fonts=one.fonts + other.fonts, options=options)


def _without_scraps(found: list[_Found]) -> list[_Found]:
    """Drop bits of icons that look like a letter or two.

    In a font that also writes a real word on this screen, two letters are enough, and one with
    nothing of its colour next to it. In another font a short text ("OK") must be whole and
    have nothing next to it.
    """
    fonts = {font for item in found if item.letters >= WORD_LETTERS for font in item.fonts}

    def is_text(item: _Found) -> bool:
        if fonts.intersection(item.fonts):
            return item.letters > 1 or (item.letters == 1 and all(item.clear))
        return item.letters > 1 and all(item.clear) and UNKNOWN not in item.options

    return [item for item in found if is_text(item)]


def _overlap(a: Region, b: Region) -> bool:
    """Tell whether half of the smaller region or more lies in the other one."""
    width = min(a.x + a.width, b.x + b.width) - max(a.x, b.x)
    height = min(a.y + a.height, b.y + b.height) - max(a.y, b.y)
    if width <= 0 or height <= 0:
        return False
    return 2 * width * height >= min(a.width * a.height, b.width * b.height)
