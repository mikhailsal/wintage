"""Read text off a graphics screen by exact comparison with the letters of the system's fonts.

Old Windows draws a letter as the same pixels every time, so nothing is guessed:

1. For every colour on the screen, each pixel column becomes one integer (bit = this colour).
2. A letter is looked up by its first drawn column, then its whole cell must match: the drawn
   pixels have the colour, the others do not. An underlined letter (a menu's hot key) counts too.
   (:mod:`wintage.colours`, :mod:`wintage.glyphtree`)
3. Letters standing exactly side by side, or a space apart, form a line; the split that explains
   the most pixels wins (:mod:`wintage.words`). Loose dots and strokes, which icons are full of,
   are not text.
4. What is drawn between two letters but matches none shows as :data:`UNKNOWN`: a mouse pointer
   over a word leaves a hole, never a wrong letter.

A picture may stand for several characters (Latin and Cyrillic "a"); :mod:`wintage.screentext`
picks one by the word around it.
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from wintage.colours import colour_columns
from wintage.found import Found, texts_among
from wintage.glyphtree import Size, Starts
from wintage.image import Region
from wintage.screentext import UNKNOWN, ScreenText, TextLine, join_twins, resolve
from wintage.strokes import stroke_before, without_dotted_lines
from wintage.words import Chain, Hit, Words

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from wintage.fonts import Font, Glyph
    from wintage.png import RgbImage

HOLE_GAP = 3  # blank columns between a letter and what hides the next one
MAX_HOLE = 24
MARGIN = 5  # pixels


class Reader:
    """Reads screens drawn with the given fonts."""

    def __init__(self, fonts: Iterable[Font]) -> None:
        """Index the fonts; this takes a moment, so keep the reader."""
        self.fonts = tuple(fonts)
        sizes: dict[int, Size] = {}
        # Without the blank columns after it an "I" may be an "l": at the end of a line they are.
        self._last: list[dict[tuple[int, ...], str]] = []
        for index, font in enumerate(self.fonts):
            sizes.setdefault(font.height, Size(font.height)).add(index, font)
            last: dict[tuple[int, ...], str] = defaultdict(str)
            for glyph in font.glyphs:
                last[_without_margin(glyph)] += glyph.chars
            self._last.append(last)
        self._twins: dict[tuple[int, ...], dict[str, str]] = {}  # by the fonts of a line
        self._starts = Starts(sizes.values())

    def read(self, image: RgbImage) -> ScreenText:
        """Return the texts on the screen, top to bottom, then left to right."""
        return self.screen_text(self.texts(image))

    def texts(self, image: RgbImage) -> list[Found]:
        """Return the texts with what they were read from: the font, the colour, the pixels."""
        found: list[Found] = []
        for colour, whole in colour_columns(image):
            columns = without_dotted_lines(whole)
            for (font, y), chains in self._chains(columns, image.height).items():
                lines = _lines(columns, (font, self.fonts[font]), self._last[font], y, chains)
                found += [line._replace(colour=colour) for line in lines]
        return texts_among(found, lambda one: self._begun(image, one))

    def screen_text(self, found: Iterable[Found]) -> ScreenText:
        """Put texts that were found in order."""
        texts = [
            TextLine(resolve(item.options), item.region, item.starts, self._twins_in(item.fonts))
            for item in found
        ]
        texts.sort(key=lambda line: (line.region.y, line.region.x))
        return ScreenText(tuple(texts))

    def _begun(self, image: RgbImage, text: Found) -> Found:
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

    def _chains(self, columns: list[int], height: int) -> dict[tuple[int, int], list[Chain]]:
        """Read on from every place where a word can begin; grouped by font and top row."""
        result: dict[tuple[int, int], list[Chain]] = defaultdict(list)
        words: dict[tuple[int, int], Words] = {}
        for x, row, starts in self._starts.on(columns):
            for size, top in starts:
                y = row - top
                if y < 0 or y + size.height > height:
                    continue
                if columns[x] >> y & size.mask not in size.firsts:  # four times of five
                    continue
                leads = list(size.leads(columns, x, y))
                if leads and (size.height, y) not in words:
                    words[size.height, y] = Words(columns, size, y)
                if leads:
                    for font, chain in words[size.height, y].begin(x - lead for lead in leads):
                        result[font, y].append(chain)
        return result


def _without_margin(glyph: Glyph) -> tuple[int, ...]:
    columns = glyph.picture
    while columns and not columns[-1]:
        columns = columns[:-1]
    return columns


def _lines(
    columns: list[int],
    face: tuple[int, Font],
    last: Mapping[tuple[int, ...], str],
    y: int,
    chains: list[Chain],
) -> list[Found]:
    """Turn the texts of one font on one row into lines: a covered letter does not split one."""
    height = face[1].height
    result: list[Found] = []
    line: list[Hit] = []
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
    line: list[Hit],
    cells: list[tuple[int, str]],
    y: int,
) -> Found:
    index, font = face
    left, right = line[0].x, line[-1].x + line[-1].glyph.width
    mask = (1 << font.height) - 1
    first, last = left - len(line[0].glyph.before), right + len(line[-1].glyph.after)
    before, after = columns[max(0, first - MARGIN) : first], columns[last : last + MARGIN]
    clear = not any(c >> y & mask for c in before), not any(c >> y & mask for c in after)
    region = Region(left, y, right - left, font.height)
    starts, options = zip(*cells, strict=True)
    return Found((index,), sum(hit.glyph.ink for hit in line), options, starts, region, clear)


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
