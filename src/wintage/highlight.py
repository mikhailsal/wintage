"""The highlighted line: the chosen item of a menu or a list, or selected text.

- In a text mode the cells tell their colours: a highlighted item is a strip one row high whose
  background is not that of the cells above it and below it.
- In a graphics mode Windows paints it on a background of one colour. It paints the title of the
  active window in that colour too, so only what is inside the active window counts.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from itertools import groupby
from typing import TYPE_CHECKING

from wintage.image import Region, crop
from wintage.matching import spans_in
from wintage.screentext import ScreenText

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.front import Front
    from wintage.png import RgbImage
    from wintage.screentext import TextLine
    from wintage.textscreen import TextScreen

SELECTION = (0, 0, 128)  # as Windows 95 and 98 are set up
NEARLY = 8  # with 65536 colours it is (0, 0, 120)
SHADOW = 0x08  # dark grey on black: the text under the shadow of a window
BAR_STRIPS = 3  # so many in one row are a bar: the names of the function keys


@dataclass(frozen=True)
class Highlight:
    """A highlighted text, and where it is; a text mode has no pixels."""

    text: str
    region: Region | None = None

    def describe(self) -> str:
        """Return it in words."""
        where = "" if self.region is None else f" {self.region}"
        return f"highlighted: {self.text!r}{where}"

    def row(self) -> str:
        """Return its place, what it is and the text with tabs between."""
        return f"{self.region or '-'}\ttext\t{self.text}"


def highlighted(
    screen: ScreenText | TextScreen, front: Front | None, frame: RgbImage
) -> list[Highlight]:
    """Return the highlighted lines in any mode; without a known active window, only in text."""
    if not isinstance(screen, ScreenText):
        return in_text(screen)
    return in_windows(screen, front, frame) if front else []


def is_highlighted(
    pattern: str, screen: ScreenText | TextScreen, front: Front | None, frame: RgbImage
) -> bool:
    """Tell whether a regular expression matches a highlighted line, each taken on its own."""
    if not isinstance(screen, ScreenText):
        return any(True for _ in spans_in(pattern, [line.text for line in in_text(screen)]))
    lines = _selected(screen, front, frame) if front else []
    return any(ScreenText((line,)).contains(pattern) for line in lines)


def in_windows(screen: ScreenText, front: Front, frame: RgbImage) -> list[Highlight]:
    """Return the highlighted lines of the active window and its menus."""
    return [Highlight(line.text, line.region) for line in _selected(screen, front, frame)]


def _selected(screen: ScreenText, front: Front, frame: RgbImage) -> list[TextLine]:
    lines = front.part_of(screen, inside=True).lines
    # what a web page draws in such colours is no choice
    return [line for line in lines if not line.on_page and _is_selection(frame, line.region)]


def _is_selection(frame: RgbImage, region: Region) -> bool:
    part = region.within(frame.width, frame.height)
    if part is None:
        return False
    pixels = crop(frame, part).pixels
    colours = Counter(zip(pixels[::3], pixels[1::3], pixels[2::3], strict=True))
    paper = colours.most_common(1)[0][0]
    return all(abs(have - want) <= NEARLY for have, want in zip(paper, SELECTION, strict=True))


def in_text(screen: TextScreen) -> list[Highlight]:
    """Return the highlighted items of a text mode."""
    papers = [bytes(cell >> 4 for cell in row) for row in screen.attributes]
    found = []
    for number, line in enumerate(screen.lines):
        beside = papers[max(0, number - 1) : number] + papers[number + 1 : number + 2]
        strips = [
            line[start:end].strip()
            for start, end in _runs(papers[number])
            if _stands_out(papers[number], beside, start, end)
            and set(screen.attributes[number][start:end]) != {SHADOW}
        ]
        texts = [Highlight(text) for text in strips if any(map(str.isalnum, text))]
        found += texts if len(texts) < BAR_STRIPS else []
    return found


def _runs(paper: bytes) -> Iterator[tuple[int, int]]:
    """Return where each run of one background begins and ends in a row."""
    start = 0
    for _, cells in groupby(paper):
        end = start + len(list(cells))
        yield start, end
        start = end


def _stands_out(paper: bytes, beside: list[bytes], start: int, end: int) -> bool:
    if end - start == len(paper):  # a title or a line of help, as wide as the screen
        return False
    return all(paper[start] not in row[start:end] for row in beside)
