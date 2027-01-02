"""The letters of the fonts by their columns of pixels: which ones can begin or stand at a place.

A screen has a hundred thousand places where a stroke begins, most of them in pictures, and there
are dozens of fonts. So a place is looked up once for all fonts, by the few pixels around it
(:class:`Starts`); only what is left of the letters is then compared column by column.
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from wintage.fonts import Font, Glyph

ABOVE = 3  # the highest row that is looked at, over the place where a stroke begins
# What is looked at around that place, by column: the first row, counted from ABOVE, and how many.
# The place itself and the blank dot over it are the same everywhere, and cost nothing.
WINDOWS = ((0, 9), (2, 5), (3, 2))
DOWN, BESIDE = 0b1111111, 0b1111  # as much of a stroke, and of the column after it, tells it


Sides = tuple[int | None, int | None]
Alone = tuple[int | None, ...]  # columns; None: with ink of a neighbour, perhaps


class Node:
    """A step in the tree of glyphs: the next column's pixels lead to the next node."""

    __slots__ = ("ends", "next")

    def __init__(self) -> None:
        """Make a step that leads nowhere yet."""
        self.next: dict[int, Node] = {}
        self.ends: list[tuple[int, Glyph]] = []  # (font, glyph) whose last column this is


class Start(NamedTuple):
    """A way a word can begin: the first pixel of its first drawn column is ``top`` rows down."""

    size: Size
    top: int


class Size:
    """Every glyph of one height, as a tree of pixel columns from left to right."""

    def __init__(self, height: int) -> None:
        """Make an empty tree."""
        self.height = height
        self.mask = (1 << height) - 1
        self.root = Node()
        self.widest = 0  # columns of a letter, with what it draws before its cell
        self.reach = 0  # columns that the next letter may draw into a cell
        self.spills: set[int] = set()  # and what they can be
        # First drawn column of a letter -> the one after it -> how far the cell may begin before
        # them (less than 0: after them) -> the columns on both sides of these two. None for one
        # that is not this letter's alone.
        self.firsts: dict[int, dict[int | None, dict[int, set[Sides]]]] = defaultdict(
            lambda: defaultdict(lambda: defaultdict(set))
        )
        # The row where the uppermost stroke of a letter begins -> how it goes down from there.
        self.tops: dict[int, set[tuple[int, int | None]]] = defaultdict(set)
        self._cells: dict[tuple[int, Alone], None] = {}  # letters: where the cell begins, ink
        # By font: every cell and how wide they are; the dots and strokes, where something follows.
        self.known: dict[int, dict[tuple[int, ...], Glyph]] = defaultdict(dict)
        self.widths: dict[int, set[int]] = defaultdict(set)
        self.weak: dict[int, list[tuple[tuple[int, ...], Glyph]]] = defaultdict(list)

    def add(self, font_index: int, font: Font) -> None:
        """Index the glyphs of a font and their underlined forms."""
        underline = 1 << (font.ascent + 1)
        reach = max((len(glyph.before) for glyph in font.glyphs), default=0)
        self.reach = max(self.reach, reach)
        for glyph in font.glyphs:
            self.spills.update(glyph.before)
            self.widest = max(self.widest, len(glyph.before) + len(glyph.columns))
            forms = [glyph.columns]
            if glyph.ink and underline < 1 << font.height:
                forms.append(tuple(column | underline for column in glyph.columns))
            for columns in dict.fromkeys(forms):
                self._leaf(columns).ends.append((font_index, glyph))
                if columns and not glyph.before and not glyph.after:
                    self.known[font_index].setdefault(columns, glyph)
                    self.widths[font_index].add(len(columns))
                if glyph.distinct:
                    self._add_first(glyph, columns, len(columns) - reach)
                elif glyph.ink and not glyph.after:
                    self.weak[font_index].append(((*glyph.before, *columns), glyph))

    def _leaf(self, columns: tuple[int, ...]) -> Node:
        """Return the node that these columns lead to."""
        node = self.root
        for column in columns:
            after = node.next.get(column)
            if after is None:
                after = node.next[column] = Node()
            node = after
        return node

    def _add_first(self, glyph: Glyph, columns: tuple[int, ...], own: int) -> None:
        """Note how a word with this letter first begins; ``own``: columns no other one touches."""
        start = len(glyph.before)
        whole = glyph.before + columns + glyph.after
        alone = whole[: start + own] + (None,) * (len(whole) - start - own + 2)
        self._cells[start, alone] = None
        lead = next(x for x, column in enumerate(whole) if column)
        self.firsts[whole[lead]][alone[lead + 1]][lead - start].add((None, alone[lead + 2]))
        top, second = (whole[lead] & -whole[lead]).bit_length() - 1, alone[lead + 1]
        beside = None if second is None else second >> top & BESIDE
        self.tops[top].add((whole[lead] >> top & DOWN, beside))

    def begins(self, column: int, after: int, top: int) -> bool:
        """Tell whether a letter's uppermost stroke can be the one that begins in this row."""
        down, beside = column >> top & DOWN, after >> top & BESIDE
        return not self.tops[top].isdisjoint({(down, beside), (down, None)})

    def add_parts(self) -> None:
        """Note, once all are there, which letters look further on as a letter begins.

        Such a one is found by that part when its edge is covered.
        """
        every = (leads for seconds in self.firsts.values() for leads in seconds.values())
        reach = 3 + max(map(max, every), default=0)  # further on no letter begins
        for start, cell in self._cells:
            before = None
            columns = cell[: start + reach]
            threes = zip(columns, columns[1:], columns[2:], strict=False)
            for x, (first, second, third) in enumerate(threes):
                seconds = self.firsts.get(first) if first else None
                for known in (seconds or ()) if second is None else (second,):
                    if seconds and x - start in seconds.get(known, ()):
                        seconds[known][x - start].add((before, third))
                before = first

    def leads(self, columns: list[int], x: int, y: int) -> Iterator[int]:
        """Yield how far before this drawn column a cell may begin, with its top on row ``y``.

        The column must be one of :attr:`firsts`.
        """
        seconds = self.firsts[columns[x] >> y & self.mask]
        before, second, third = (
            columns[place] >> y & self.mask if 0 <= place < len(columns) else 0
            for place in (x - 1, x + 1, x + 2)
        )
        sides = {(None, None), (None, third), (before, None), (before, third)}
        for leads in (seconds.get(second), seconds.get(None)):
            for lead, known in sorted(leads.items()) if leads else ():
                if not known.isdisjoint(sides):
                    yield lead


class Starts:
    """Where words can begin on a screen, in any of the sizes."""

    def __init__(self, sizes: Iterable[Size]) -> None:
        """Work out what can be seen around the first dot of a word."""
        self._by_key: dict[int, list[Start]] = defaultdict(list)
        for size in sizes:
            size.add_parts()
            for key, top in dict.fromkeys(_keys(size)):
                self._by_key[key].append(Start(size, top))

    def on(self, columns: list[int]) -> Iterator[tuple[int, int, list[Start]]]:
        """Yield the places where a stroke begins with nothing to its left: x, row, what may be."""
        by_key = self._by_key
        (_, rows), (second, rows2), (third, rows3) = WINDOWS
        mask, mask2, mask3 = (1 << rows) - 1, (1 << rows2) - 1, (1 << rows3) - 1
        padded = [column << ABOVE for column in columns]
        before = 0
        beside = zip(padded, [*padded[1:], 0], [*padded[2:], 0, 0], strict=False)
        for x, (column, after, later) in enumerate(beside):
            runs = column & ~(column << 1) & ~before
            before = column
            while runs:
                low = runs & -runs
                runs ^= low
                row = low.bit_length() - 1 - ABOVE
                key = (
                    column >> row & mask
                    | (after >> row + second & mask2) << rows
                    | (later >> row + third & mask3) << rows + rows2
                )
                if key in by_key:
                    yield x, row, by_key[key]


def _keys(size: Size) -> Iterator[tuple[int, int]]:
    """Yield what can be seen around a dot where a word of this size begins, and that dot's row.

    That is the top of every stroke in the first column: something may touch the upper one.
    """
    found: set[tuple[tuple[int, int], int]] = set()  # many letters begin alike
    for first, seconds in size.firsts.items():
        runs = first & ~(first << 1)
        tops = [row for row in range(size.height) if runs >> row & 1]
        for second, leads in seconds.items():
            thirds = {third for sides in leads.values() for _before, third in sides}
            for third in {None} if None in thirds else thirds:
                found.update((_seen((first, second, third), top, size.height), top) for top in tops)
    for (fixed, free), top in found:
        bits = [1 << bit for bit in range(free.bit_length()) if free >> bit & 1]
        keys = [fixed]
        for bit in bits:
            keys += [key | bit for key in keys]
        for key in keys:
            yield key, top


def _seen(columns: tuple[int | None, ...], top: int, height: int) -> tuple[int, int]:
    """Return what a word's first columns show in the windows, and the bits that may be anything.

    Those are the rows out of the letter's cell, and all rows of a column that is not known.
    """
    fixed = free = shift = 0
    cell = (1 << height) - 1 << ABOVE
    for column, (start, rows) in zip(columns, WINDOWS, strict=True):
        window = (1 << rows) - 1
        own = 0 if column is None else cell >> top + start & window
        fixed |= ((column or 0) << ABOVE >> top + start & own) << shift
        free |= (window & ~own) << shift
        shift += rows
    return fixed, free
