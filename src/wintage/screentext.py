"""Text found on a graphics screen: its lines, where they are, and searching in them.

In a Windows font the Latin and the Cyrillic "a", "c" or "o" are the same picture, so the
screen cannot say which one it shows. Two things follow:
- a line is written with the alphabet of the word's other letters, then of the line's
  (the "C" of "Диск C:" may come out Cyrillic);
- a search takes either: a letter in the pattern also matches its twins.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field, replace
from functools import cached_property
from itertools import accumulate, groupby
from typing import TYPE_CHECKING

from wintage.image import Region
from wintage.matching import search, spans

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence


UNKNOWN = "\N{REPLACEMENT CHARACTER}"
_RUSSIAN = frozenset("абвгдеёжзийклмнопрстуфхцчшщъыьэюяАБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ")
# Parts of a regular expression that name something instead of standing for themselves:
# escapes, group headers and repeat counts.
_SYNTAX = re.compile(
    r"\\(?:x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|N\{[^}]*\}|.)"
    r"|\(\?(?:P<\w+>|P=\w+\)|\(\w+\)|#[^)]*\)|[aiLmsux-]+[:)]|<?[=!]|[:>])"
    r"|\{\d*,?\d*\}",
    re.DOTALL,
)


@dataclass(frozen=True)
class TextLine:
    """One piece of text and the rectangle its letters take."""

    text: str
    region: Region
    starts: tuple[int, ...]  # x of every character
    twins: Mapping[str, str] = field(default_factory=dict, repr=False, compare=False)
    """The characters that look the same in this line's font, by character."""
    on_page: bool = False  # told by the web page in the browser, not read off the screen
    moved: bool = False  # the page has said that it moves, and not yet where to

    def pieces(self, wanted: Callable[[int, int], bool]) -> Iterator[TextLine]:
        """Return the parts at wanted places: a line may go on into the window beside."""
        ends = (*self.starts[1:], self.region.x + self.region.width)
        y = self.region.center[1]
        letters = zip(self.starts, ends, strict=True)
        start = 0
        for good, group in groupby([wanted((left + right) // 2, y) for left, right in letters]):
            end = start + len(list(group))
            text = self.text[start:end]
            first = start + len(text) - len(text.lstrip())
            last = first + len(text.strip())
            if good and last > first:
                yield replace(
                    self,
                    text=text.strip(),
                    region=_part(self, first, last),
                    starts=self.starts[first:last],
                )
            start = end


@dataclass(frozen=True)
class Match:
    """Where a pattern was found."""

    text: str  # the matching part
    line: TextLine
    region: Region

    @property
    def center(self) -> tuple[int, int]:
        """The middle of the matching part: a place to click."""
        return self.region.center


@dataclass(frozen=True)
class ScreenText:
    """What a graphics screen says."""

    lines: tuple[TextLine, ...]

    def text(self) -> str:
        """Return the lines as plain text."""
        return "\n".join(line.text for line in self.lines)

    def listing(self) -> str:
        """Return the lines with their rectangles: ``x,y,w,h``, a tab, the text."""
        return "\n".join(f"{line.region}\t{line.text}" for line in self.lines)

    def contains(self, pattern: str) -> bool:
        """Tell whether a regular expression matches somewhere (also across lines)."""
        return any(True for _ in self.matching(pattern))

    def matching(self, pattern: str) -> Iterator[str]:
        """Return the texts a regular expression matches, one font after another.

        Lookalikes are those of the font of the matching lines, and of all the fonts on the
        screen for a match that spans lines of several.
        """
        text = self.text()
        if not self.lines:
            yield from (text[start:end] for start, end in spans(pattern, text))
            return
        keys, fonts = [*self._fonts], [*self._fonts.values()]
        if len(fonts) > 1:
            fonts.append(join_twins(fonts))
        for number, start, end in search(
            [(with_twins(pattern, twins), text) for twins in fonts], pattern
        ):
            used = self._fonts_of((start, end))
            if used == {keys[number]} if number < len(keys) else len(used) > 1:
                yield text[start:end]

    @cached_property
    def _fonts(self) -> dict[int, Mapping[str, str]]:
        """The lookalikes of each font on the screen, by a key of the font."""
        return {id(line.twins): line.twins for line in self.lines}

    @cached_property
    def _offsets(self) -> list[int]:
        """Where each line begins in :meth:`text`."""
        return list(accumulate((len(line.text) + 1 for line in self.lines[:-1]), initial=0))

    def _fonts_of(self, span: tuple[int, int]) -> set[int]:
        """Return the keys of the fonts a part of :meth:`text` is written in."""
        first = bisect_right(self._offsets, span[0]) - 1
        end = max(first + 1, bisect_left(self._offsets, span[1]))
        return {id(line.twins) for line in self.lines[first:end]}

    def find(self, pattern: str) -> list[Match]:
        """Return every place a regular expression matches at, each line searched on its own.

        A line where it matches no characters (``$``) is there once, as a whole.
        """
        found: dict[int, list[tuple[int, int]]] = {}
        patterns = {key: with_twins(pattern, twins) for key, twins in self._fonts.items()}
        for number, start, end in search(
            [(patterns[id(line.twins)], line.text) for line in self.lines], pattern
        ):
            found.setdefault(number, []).append((start, end))
        return [
            Match(line.text[start:end], line, _part(line, start, end))
            for number, line in enumerate(self.lines)
            for start, end in _letters(found.get(number, []))
        ]


def _letters(places: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Leave out the matches of no characters; one of them if there are no others."""
    return [(start, end) for start, end in places if end > start] or places[:1]


def _part(line: TextLine, start: int, end: int) -> Region:
    """Return the rectangle of some characters of a line; of the whole line for none."""
    if start == end:
        return line.region
    left = line.starts[start]
    right = (*line.starts, line.region.x + line.region.width)[end]
    return Region(left, line.region.y, right - left, line.region.height)


def join_twins(fonts: Iterable[Mapping[str, str]]) -> dict[str, str]:
    """Return the lookalikes of several fonts together."""
    result: dict[str, str] = {}
    for twins in fonts:
        for char, others in twins.items():
            result[char] = "".join(sorted({*result.get(char, ""), *others}))
    return result


def with_twins(pattern: str, twins: Mapping[str, str]) -> str:
    """Let every letter of a regular expression also match the letters that look the same.

    With ``(?i)`` for the whole pattern, those that look like its other case count too.
    """
    flags = re.compile(pattern).flags
    any_case = flags & re.IGNORECASE
    result: list[str] = []
    first = -1  # inside [...]: where its first member is
    dash = False  # the member before was the "-" of a range
    at = 0
    while at < len(pattern):
        syntax = _SYNTAX.match(pattern, at)
        if syntax and (first < 0 or syntax.group().startswith("\\")):
            result.append(syntax.group())
            at, dash = syntax.end(), False
            continue
        char = pattern[at]
        if char == "#" and first < 0 and flags & re.VERBOSE:  # a comment, up to the line's end
            end = pattern.find("\n", at) + 1 or len(pattern)
            result.append(pattern[at:end])
            at = end
            continue
        others = ""
        if char.isalnum():
            others = twins.get(char, "") + (twins.get(char.swapcase(), "") if any_case else "")
            others = re.escape(others)  # a "|" or a "\\" may look like a letter
        if first < 0:
            if char == "[":
                first = at + (2 if pattern[at + 1 : at + 2] == "^" else 1)
            result.append(f"[{char}{others}]" if others else char)
        elif char == "]" and at > first:
            first, dash = -1, False
            result.append(char)
        else:
            ranged = dash or (pattern[at + 1 : at + 2] == "-" and pattern[at + 2 : at + 3] != "]")
            result.append(char if ranged else char + others)
            dash = char == "-" and at > first and not dash
        at += 1
    return "".join(result)


@dataclass(frozen=True)
class _Alphabets:
    """How many letters of a stretch can only be Cyrillic, only Latin or only digits."""

    options: Sequence[str]

    @cached_property
    def main(self) -> str | None:
        """The alphabet most letters belong to; None without a sure letter."""
        counts = {"CYRILLIC": 0, "LATIN": 0, "DIGIT": 0}
        for chars in self.options:
            kinds = {_alphabet(char) for char in chars}
            if len(kinds) == 1 and (kind := kinds.pop()) in counts:
                counts[kind] += 1
        best = max(counts, key=lambda kind: counts[kind])
        return best if counts[best] else None


def _alphabet(char: str) -> str:
    return unicodedata.name(char, "?").split()[0]


def resolve(options: Sequence[str]) -> str:
    """Choose one character for each picture by the alphabet of its word, then of its line."""
    line = _Alphabets([chars for chars in options if _alphabet(chars[0]) != "DIGIT"]).main
    result: list[str] = []
    for is_word, group in groupby(options, key=lambda chars: chars[0].isalnum()):
        stretch = list(group)
        wanted = ""
        if is_word:
            russian = all(_RUSSIAN.intersection(chars) for chars in stretch)
            wanted = _Alphabets(stretch).main or (line if russian else None) or "LATIN"
        small = any(chars.islower() for chars in stretch)
        result += [_pick(chars, wanted, small=small) for chars in stretch]
    return "".join(result)


def _pick(chars: str, alphabet: str, *, small: bool) -> str:
    def rank(char: str) -> tuple[bool, bool, bool, int]:
        foreign = _alphabet(char) == "CYRILLIC" and char not in _RUSSIAN
        return _alphabet(char) != alphabet, foreign, char.islower() != small, ord(char)

    return min(chars, key=rank)
