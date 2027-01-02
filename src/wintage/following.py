"""Which of several places in the guest's memory is the pointer's own, and which are copies.

Windows keeps the pointer's place, and so do programs that hear of its moves. A copy may be as quick
as the right one, come late, stand still for a while or for good, or keep a place that the pointer
was taken back from. It tells of where the pointer has been, and never knows a move earlier.

So nothing is believed of a single move: a copy that catches up with an earlier one looks as if it
had made the move of now, while the right one stands still because the report got lost. Only what
makes several moves one after another, each another way, exactly and from where it stood itself, is
in step with the mouse. To do that a copy must have been told of the pointer at each of these places
in time, so the pointer was there as well. What has made none of the same moves is then no pointer,
and is forgotten. Everything else stays in doubt, and as long as anything in doubt says another
place, it is not known where the pointer is.
"""

from __future__ import annotations

import struct
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Iterable

    Place = tuple[int, int]

PROOF = 3  # moves in a row that one has made and another has not: then the other is a copy
# Pixels, by reports of 1 or 2 units, which Windows takes as they are. Each goes another way than
# the ones before it, and no sum of some in a row is the next one: what lags behind never fits.
# The first four go to all four sides, for the pointer may be in a corner.
PROBES = ((3, 1), (-1, -4), (4, -2), (-3, 3), (1, 4), (-4, -1), (2, -3), (-2, 4))


class Memory(Protocol):
    """What it takes to read a spot."""

    def read_memory(self, address: int, size: int) -> bytes:
        """Return bytes of the guest's memory."""
        ...


@dataclass(frozen=True)
class Spot:
    """Where in the memory the pointer's place is, and how it is written."""

    address: int
    form: str

    def read(self, guest: Memory) -> Place:
        """Return the place."""
        x, y = struct.unpack(self.form, guest.read_memory(self.address, struct.calcsize(self.form)))
        return x, y


@dataclass
class Trail:
    """What one spot has done."""

    at: Place
    made: int = 0  # moves in a row that it has made exactly
    missed: int = 0  # moves in a row that another one has made, and it has not


@dataclass
class Trails:
    """What all spots have done since they were first looked at."""

    size: Place  # of the screen
    of: dict[Spot, Trail] = field(default_factory=dict)
    last: Place = (0, 0)  # the last move
    followed: bool = False  # by any of them, at any time
    _next: int = 0  # of the probes

    @classmethod
    def begin(cls, now: dict[Spot, Place], size: Place) -> Trails:
        """Begin where they stand."""
        return cls(size, {spot: Trail(place) for spot, place in now.items()})

    @property
    def agreed(self) -> Place | None:
        """The place that all of them say; None if they do not."""
        return agreed(trail.at for trail in self.of.values())

    @property
    def made(self) -> int:
        """How many moves in a row the best of them has made."""
        return max((trail.made for trail in self.of.values()), default=0)

    def due(self, way: Place) -> dict[Spot, Place]:
        """Return where each would be after a move, if it were the pointer's own."""
        return {spot: self._after(trail.at, way) for spot, trail in self.of.items()}

    def judge(self, way: Place, now: dict[Spot, Place]) -> bool | None:
        """Note who has made a move. True if any has, None if only an edge was in the way of it.

        If nobody has, what they did before tells nothing either: the report got lost, or something
        else moves the pointer. At an edge a move is not seen in full, and proves nothing.
        """
        due, self.last = self.due(way), way
        self.of = {spot: trail for spot, trail in self.of.items() if spot in now}
        came = {spot for spot in self.of if now[spot] == due[spot]}
        free = {spot for spot in came if self._has_room(self.of[spot].at, way)}
        for spot, trail in self.of.items():
            if spot in free:
                trail.made, trail.missed = trail.made + 1, 0
            elif not free:
                trail.made = trail.missed = 0
            elif spot not in came:
                trail.made, trail.missed = 0, trail.missed + 1
            trail.at = now[spot]
        self.followed = self.followed or bool(free)
        return True if free else None if came else False

    def join(self, spots: Iterable[Spot], at: Place) -> None:
        """Look at these too from now on, which say the same place. All begin anew."""
        self.of = {spot: Trail(at) for spot in (*self.of, *spots)}

    def forget(self, now: dict[Spot, Place]) -> bool:
        """Begin anew where they are now: something moves them all the time. Nobody has followed."""
        self.of = {spot: Trail(place) for spot, place in now.items()}
        return False

    def drop_copies(self) -> None:
        """Forget what is proven to be a copy."""
        if self.made >= PROOF:
            self.of = {spot: trail for spot, trail in self.of.items() if trail.missed < PROOF}

    def probe(self) -> Place:
        """Return a small way that the one that is followed can go, or any of them if none is."""
        made = self.made
        whose = [trail.at for trail in self.of.values() if trail.made == made]
        turns = [(self._next + more) % len(PROBES) for more in range(len(PROBES))]
        turn = next((t for t in turns if any(self._has_room(at, PROBES[t]) for at in whose)), 0)
        self._next = turn + 1
        return PROBES[turn]

    def way(self, place: Place, proof: int) -> Place:
        """Return the next move, so that the last one to ``place`` is the ``proof``-th in a row.

        The one before it ends beside the place, where that lies best on the way.
        """
        at, made = self.agreed, self.made
        if at is None or made < proof - 2:
            return self.probe()
        whole = place[0] - at[0], place[1] - at[1]
        if made >= proof - 1 and whole not in ((0, 0), self.last):
            return whole
        beside = [
            way
            for last in PROBES
            if self._has_room(place, (-last[0], -last[1]))
            and (way := (whole[0] - last[0], whole[1] - last[1])) not in ((0, 0), self.last, last)
        ]
        return min(beside, key=lambda way: max(map(abs, way))) if beside else self.probe()

    def _after(self, at: Place, way: Place) -> Place:
        x, y = (max(0, min(self.size[axis] - 1, at[axis] + way[axis])) for axis in (0, 1))
        return x, y

    def _has_room(self, at: Place, way: Place) -> bool:
        return self._after(at, way) == (at[0] + way[0], at[1] + way[1])


def agreed(places: Iterable[Place]) -> Place | None:
    """Return the place that all of them say; None if they do not, or if there is none."""
    said = set(places)
    return said.pop() if len(said) == 1 else None


def most_named(places: Iterable[Place]) -> Place:
    """Return the place that most of them say: a guess, and nothing for a button to rely on."""
    return Counter(places).most_common(1)[0][0]
