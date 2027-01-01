"""Words: letters that stand exactly side by side, or a space apart, in the glyphs of one font.

A cell belongs to its letter alone, but for the ink that its neighbours draw into it where the
font has such letters (:attr:`wintage.fonts.Glyph.before`, ``after``). That ink is not ignored:
it must be just that of the letter that is read next to it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from wintage.glyphtree import MAX_GLYPH_WIDTH, Node

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from wintage.fonts import Glyph
from wintage.glyphtree import Size

MAX_WEAK = 12  # dots or dashes in a row; a longer row is a line of the picture
MAX_SPACES = 3  # more than this between two words makes them separate texts

Ink = tuple[int, ...]  # columns of pixels


class Hit(NamedTuple):
    """A letter and the column where its cell begins."""

    x: int
    glyph: Glyph


class Chain(NamedTuple):
    """Letters side by side, with the score that chose them."""

    ink: int
    hits: tuple[Hit, ...]
    is_whole: bool = True  # no ink at its end is left that none of its letters explains


_NOTHING = Chain(0, ())


class _Place(NamedTuple):
    """Where to read on: how many spaces, and dots or strokes, came just before."""

    font: int
    x: int
    spaces: int = 0
    weak: int = 0
    spilt: Ink = ()  # what the letter before has drawn from here on
    owed: Ink | None = None  # what the next one must have drawn before this; None: nothing was read


class Words:
    """Reads the words whose letters have their top on one row."""

    def __init__(self, columns: list[int], size: Size, y: int) -> None:
        """Take a screen's columns in one colour, the glyphs of one height and the row."""
        self._columns = columns
        self._size = size
        self._y = y
        self._memo: dict[_Place, Chain] = {}
        self._seen: dict[tuple[int, Ink], list[tuple[int, Glyph, Ink]]] = {}
        self._read_to: dict[int, int] = {}  # font -> where its last text ends

    def begin(self, starts: Iterable[int]) -> Iterator[tuple[int, Chain]]:
        """Yield, per font, the text that begins at one of these places with the same ink.

        The one that explains the most of it: the left edge of a "Ц" may look like an "l". Nothing
        is told of a part of a text that was read already.
        """
        best: dict[int, Chain] = {}
        for x in starts:
            for font in {font for font, _glyph, _owed in self._glyphs(x)} if x >= 0 else ():
                if x < self._read_to.get(font, 0):
                    continue
                chain = _without_doubt(self._read(font, x))
                if not any(hit.glyph.distinct for hit in chain.hits):  # the dots of an icon
                    continue
                if font not in best or chain.ink > best[font].ink:
                    best[font] = chain
        for font, chain in best.items():
            read_to, last = self._read_to.get(font, 0), chain.hits[-1]
            self._read_to[font] = last.x + last.glyph.width
            yield font, self._with_weak(font, self._with_sign(font, chain, read_to), read_to)

    def _with_sign(self, font: int, chain: Chain, start: int) -> Chain:
        """Begin a text with a sign some spaces before it that looks as a letter does: "[ ] On".

        Any other sign there is left out: specks are like that, and "Back" is enough for "< Back".
        """
        seen = {(chain.hits[0].x, 0, 0)}  # a place, and how many spaces and weak ones follow it
        todo = [*seen]
        signs: set[int] = set()
        while todo:
            end, spaces, weak = todo.pop()
            if weak == MAX_WEAK:
                continue
            before = self._cells(max(start, end - MAX_GLYPH_WIDTH), end)
            steps = {
                (end - len(columns), 0, weak + 1)
                for columns, _glyph in self._size.weak[font]
                if before[-len(columns) :] == columns
            }
            signs.update(x for x, _spaces, _weak in steps if self._looks_like_a_letter(x, end))
            if spaces < MAX_SPACES:
                steps |= {
                    (end - width, spaces + 1, weak + 1)
                    for width in self._size.blanks[font]
                    if width <= len(before) and not any(before[-width:])
                }
            todo += steps - seen
            seen |= steps
        for x in sorted(signs):
            longer = self._read(font, x)
            if any(hit.glyph.distinct for hit in longer.hits):
                return longer
        return chain

    def _looks_like_a_letter(self, start: int, end: int) -> bool:
        """Tell whether a letter of this height begins with the same two columns in its cell."""
        outside = self._cells(max(0, start - 1), start) or (0,)
        cells = (*outside, *self._cells(start, end + 1), 0)
        for lead, (before, first, second) in enumerate(
            zip(cells, cells[1:], cells[2:], strict=False)
        ):
            new = first & ~(first << 1) & ~before  # a stroke that begins here
            if new and lead in self._size.firsts.get(first, {}).get(second, ()):
                return True
        return False

    def _with_weak(self, font: int, chain: Chain, start: int) -> Chain:
        """Add the dots, dashes and strokes ("I", "l") just before a text, from ``start`` on."""
        while True:
            end = chain.hits[0].x
            before = self._cells(max(start, end - MAX_GLYPH_WIDTH), end)
            fits = [
                glyph
                for columns, glyph in self._size.weak[font]
                if before[-len(columns) :] == columns
            ]
            if not fits:
                return chain
            best = max(fits, key=lambda glyph: glyph.ink)
            hit = Hit(end - best.width, best)
            chain = Chain(chain.ink + best.ink, (hit, *chain.hits))

    def _cells(self, start: int, end: int) -> Ink:
        """Return the columns from one place to another, in the rows of these letters."""
        return tuple(column >> self._y & self._size.mask for column in self._columns[start:end])

    def _glyphs(self, x: int, spilt: Ink = ()) -> list[tuple[int, Glyph, Ink]]:
        """Return every glyph whose cell matches the screen exactly from this column on.

        With each comes the ink in its cell that is not its own, but of the letter after it.
        """
        if (x, spilt) in self._seen:
            return self._seen[x, spilt]
        found = self._seen[x, spilt] = []
        y, mask = self._y, self._size.mask
        nodes: list[tuple[Node, Ink]] = [(self._size.root, ())]
        for i, column in enumerate(self._columns[x : x + MAX_GLYPH_WIDTH]):
            seen, known = column >> y & mask, spilt[i] if i < len(spilt) else 0
            if known or self._size.spills:
                nodes = [step for node in nodes for step in self._shared(node, seen, known)]
            else:
                nodes = [(node.next[seen], ()) for node, _ink in nodes if seen in node.next]
            if not nodes:
                break
            found += [(font, glyph, ink) for node, ink in nodes for font, glyph in node.ends]
        return found

    def _shared(self, step: tuple[Node, Ink], seen: int, known: int) -> Iterator[tuple[Node, Ink]]:
        """Yield the next steps where a column may hold the ink of several letters."""
        node, ink = step
        if not ink and not known and seen in node.next:
            yield node.next[seen], ()
        if len(ink) == self._size.reach and not known:
            return
        spills = [spill for spill in self._size.spills if spill & ~seen == 0]
        for column, after in node.next.items():
            if column & ~seen:
                continue
            if known and not ink and column | known == seen:
                yield after, ()
            if len(ink) < self._size.reach:
                for spill in spills:
                    if (spill or ink) and column | known | spill == seen:
                        yield after, (*ink, spill)

    def _read(self, font: int, x: int) -> Chain:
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
        for font, glyph, owed in self._glyphs(place.x, place.spilt):
            if font != place.font:
                continue
            spaces = 0 if glyph.ink else place.spaces + 1
            weak = 0 if glyph.distinct else place.weak + 1
            if spaces <= MAX_SPACES and weak <= MAX_WEAK and self._has_ink_before(glyph, place):
                after = place.x + glyph.width
                steps.append((glyph, _Place(font, after, spaces, weak, glyph.after, owed)))
        return steps

    def _has_ink_before(self, glyph: Glyph, place: _Place) -> bool:
        """Tell whether what a letter draws to the left of its cell is there, and nothing more."""
        if place.owed is not None:
            return glyph.before == place.owed
        seen = self._cells(max(0, place.x - len(glyph.before)), place.x)
        return len(seen) == len(glyph.before) and all(map(_holds, seen, glyph.before))

    def _is_end(self, place: _Place) -> bool:
        """Tell whether a text may end here: no ink of its letters is left unexplained."""
        return not place.owed and self._cells(place.x, place.x + len(place.spilt)) == place.spilt

    def _best(self, x: int, steps: list[tuple[Glyph, _Place]]) -> Chain:
        best = _NOTHING
        for glyph, after in steps:
            rest = self._memo[after]
            if glyph.ink or rest.hits:  # no spaces at the end
                is_whole = rest.is_whole if rest.hits else self._is_end(after)
                chain = Chain(glyph.ink + rest.ink, (Hit(x, glyph), *rest.hits), is_whole)
                best = max(best, chain, key=_score)
        return best


def _without_doubt(chain: Chain) -> Chain:
    """Drop a last letter that runs into ink of something unknown: it may be a part of that.

    In a slanted font the left leg of an "H" is a whole "l" but for the bar that goes on from it.
    """
    if chain.is_whole:
        return chain
    hits = chain.hits[:-1]
    while hits and not hits[-1].glyph.ink:
        hits = hits[:-1]
    return Chain(sum(hit.glyph.ink for hit in hits), hits)


def _holds(seen: int, ink: int) -> bool:
    return ink & ~seen == 0


def _score(chain: Chain) -> tuple[int, int]:
    return chain.ink, -len(chain.hits)
