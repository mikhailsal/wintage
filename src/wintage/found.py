"""Which of the texts found on a screen are texts: the best of those in one place, and no scraps."""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, NamedTuple

from wintage.screentext import UNKNOWN

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from wintage.image import Region

WORD_LETTERS = 4
LONE_LETTERS = 2  # one on each side of a letter that cannot be read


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


def texts_among(found: list[Found], begun: Callable[[Found], Found]) -> list[Found]:
    """Return the texts of a screen; ``begun`` adds a first word that a text was read without.

    Of two fonts that explain the same pixels neither is better, and how much they write elsewhere
    does not tell which is meant. So the first one stays, unless it makes a scrap of them or leaves
    a hole, and the other one does not.
    """
    first = without_shadows(found)
    fonts = _fonts_with_words([begun(item) for item in first])
    alike: dict[object, list[Found]] = defaultdict(list)  # those with the same pixels, perhaps
    for item in found:
        alike[item.colour, item.ink].append(item)

    def fits(other: Found, item: Found) -> bool:
        lies_over = (one for one in first if _overlap(one.region, other.region))
        return _is_text(begun(other), fonts) and all(one is item for one in lies_over)

    result = []
    for item in first:
        text = begun(item)
        is_text, holes = _is_text(text, fonts), text.options.count(UNKNOWN)
        if holes or not is_text:
            same = (
                one for one in alike[item.colour, item.ink] if _overlap(one.region, item.region)
            )
            for other in without_twins(same):
                fewer = other.options.count(UNKNOWN) < holes
                if (fewer or not is_text) and fits(other, item):
                    text, is_text = begun(other), True
                    break
        if is_text:
            result.append(text)
    return result


def without_shadows(found: list[Found]) -> list[Found]:
    """Drop a text lying over a better one: read by a similar font, or a disabled one's edge.

    Of two fonts that explain the same pixels neither is better: one may have only the Latin
    letters. What each of them says is kept, if their letters stand in the same places.
    """
    kept: list[Found] = []
    for item in sorted(found, key=lambda one: one.ink, reverse=True):
        over = [i for i, other in enumerate(kept) if _overlap(item.region, other.region)]
        if not over:
            kept.append(item)
        elif _place(kept[over[0]]) == _place(item):
            kept[over[0]] = _joined(kept[over[0]], item)
    return kept


def without_twins(found: Iterable[Found]) -> list[Found]:
    """Join the texts whose letters stand in the same places."""
    places: dict[object, Found] = {}
    for item in found:
        place = _place(item)
        places[place] = _joined(places[place], item) if place in places else item
    return list(places.values())


def _place(item: Found) -> tuple[int, tuple[int, ...], int]:
    return item.region.y, item.starts, item.ink


def _joined(one: Found, other: Found) -> Found:
    pairs = zip(one.options, other.options, strict=True)
    options = tuple("".join(dict.fromkeys(mine + others)) for mine, others in pairs)
    clear = other.clear if all(other.clear) else one.clear  # a cell may have more blank columns
    return one._replace(fonts=one.fonts + other.fonts, options=options, clear=clear)


def without_scraps(found: list[Found]) -> list[Found]:
    """Drop bits of icons that look like a letter or two."""
    fonts = _fonts_with_words(found)
    return [item for item in found if _is_text(item, fonts)]


def _fonts_with_words(found: list[Found]) -> set[int]:
    words = [item for item in found if item.letters >= WORD_LETTERS and not _is_torn(item)]
    return {font for item in words for font in item.fonts}


def _is_text(item: Found, fonts: set[int]) -> bool:
    """Tell a text from a bit of an icon, by the fonts that write a real word on this screen.

    In such a font two letters are enough, and one with nothing of its colour next to it. In
    another font a short text ("OK") must be whole and have nothing next to it.
    """
    if _is_torn(item):
        return False
    if fonts.intersection(item.fonts):
        return item.letters > 1 or (item.letters == 1 and all(item.clear))
    return item.letters > 1 and all(item.clear) and UNKNOWN not in item.options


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
