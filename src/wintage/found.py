"""Which of the texts found on a screen are texts: the best of those in one place, and no scraps."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, NamedTuple

from wintage.screentext import UNKNOWN

if TYPE_CHECKING:
    from wintage.image import Region

WORD_LETTERS = 4
LONE_LETTERS = 2  # one on each side of a letter that cannot be read
DOTTED_STROKES = "i\u0456"  # Latin and Cyrillic: alone it is a stroke in a picture


class Found(NamedTuple):
    """A text as one font reads it."""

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


def without_shadows(found: list[Found]) -> list[Found]:
    """Drop a text lying over a better one: read by a similar font, or a disabled one's edge.

    Of two fonts that explain the same pixels neither is better: one may have only the Latin
    letters. What each of them says is kept. Where their letters have other cells, a single "3" in
    two of them, it is of the font that writes more on this screen.
    """
    used: Counter[int] = Counter()
    for item in found:
        for font in item.fonts:
            used[font] += item.letters
    kept: list[Found] = []
    for item in sorted(found, key=lambda one: (one.ink, used[one.fonts[0]]), reverse=True):
        over = [i for i, other in enumerate(kept) if _overlap(item.region, other.region)]
        if not over:
            kept.append(item)
        elif _is_same(kept[over[0]], item):
            kept[over[0]] = _joined(kept[over[0]], item)
    return kept


def _is_same(one: Found, other: Found) -> bool:
    place = one.region.y, one.starts, one.ink
    return place == (other.region.y, other.starts, other.ink)


def _joined(one: Found, other: Found) -> Found:
    pairs = zip(one.options, other.options, strict=True)
    options = tuple("".join(dict.fromkeys(mine + others)) for mine, others in pairs)
    return one._replace(fonts=one.fonts + other.fonts, options=options)


def without_scraps(found: list[Found]) -> list[Found]:
    """Drop bits of icons that look like a letter or two.

    In a font that also writes a real word on this screen, two letters are enough, and one with
    nothing of its colour next to it. In another font a short text ("OK") must be whole and
    have nothing next to it.
    """
    found = [item for item in found if not _is_torn(item) and not _is_stroke(item)]
    fonts = {font for item in found if _is_word(item) for font in item.fonts}

    def is_text(item: Found) -> bool:
        if fonts.intersection(item.fonts):
            return item.letters > 1 or (item.letters == 1 and all(item.clear))
        return item.letters > 1 and all(item.clear) and UNKNOWN not in item.options

    return [item for item in found if is_text(item)]


def _is_word(item: Found) -> bool:
    """Tell a word, which shows that its font is in use, from four letters of a TrueType one.

    Such a piece ("eece" in "Greece") has the rest of its word next to it. A label in a narrow
    button may have the frame there, but it is whole and begins with a capital.
    """
    if item.letters != WORD_LETTERS or all(item.clear):
        return item.letters >= WORD_LETTERS
    return UNKNOWN not in item.options and not item.options[0][0].islower()


def _is_stroke(item: Found) -> bool:
    return item.letters == len(item.options) == 1 and item.options[0][0] in DOTTED_STROKES


def _is_torn(item: Found) -> bool:
    """Tell a line in a TrueType font, of which the fonts here know a letter now and then.

    What lies over a line covers one place of it, and leaves whole words beside it. A short label
    under the mouse pointer is told by its case: "Yes", "Нет".
    """
    parts = [""]
    for chars in item.options:
        if chars == UNKNOWN:
            parts.append("")
        elif chars[0].isalnum():
            parts[-1] += chars[0]
    holes, letters = len(parts) - 1, "".join(parts)
    if holes == 1 and len(letters) <= LONE_LETTERS:
        return not (letters[:1].isupper() and letters[1:].islower())
    return holes > 1 and max(map(len, parts)) < WORD_LETTERS


def _overlap(a: Region, b: Region) -> bool:
    """Tell whether half of the smaller region or more lies in the other one."""
    width = min(a.x + a.width, b.x + b.width) - max(a.x, b.x)
    height = min(a.y + a.height, b.y + b.height) - max(a.y, b.y)
    if width <= 0 or height <= 0:
        return False
    return 2 * width * height >= min(a.width * a.height, b.width * b.height)
