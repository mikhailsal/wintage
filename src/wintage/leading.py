"""The pointer in a turn: brought to a pixel in as little of the guest's time as can be.

A `click` outside a turn leads the pointer as a hand does, with a look after each stretch, and that
takes half a second or more. Here the way is computed. What Windows 95 and 98 make of a move was
measured: for each axis alone, 1 or 2 units are as many pixels, and from 3 on twice as many, up to
127 units, the most that a mouse can report at once; what is more is lost. So 800 pixels are some
four reports. Each goes out when the guest has taken the one before (two that come together may
lose one). Then the place in the guest's memory tells whether the pointer is there. Only if it is
not, as in a guest set up otherwise or after a report that got lost all the same, the rest of the
way is computed anew from what was seen.
"""

from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field
from itertools import zip_longest
from typing import TYPE_CHECKING

from wintage.cells import text_mode
from wintage.pointer import NotClickedError, Pointer, check_inside
from wintage.uptake import unread

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from contextlib import AbstractContextManager

    from wintage.png import RgbImage
    from wintage.pointer import Place, Spot
    from wintage.qemu import MachinePaths
    from wintage.uptake import Sleep
    from wintage.vm import Vm

MOST = 127  # units of one report of a PS/2 mouse
SLOW = 2  # units that are taken as they are
GAIN = 2  # pixels for each unit of a faster move, as Windows is set up from the start
ROUNDS = 8
FAST_ROUNDS = 4  # then only slow moves: they are sure, but hundreds of them
LOOK_S = 0.001
TAKEN_S = 2.0  # for the guest to take a report
FOLLOW_S = 0.5  # for the pointer to begin to move
QUIET_S = 0.1  # it has come to where the moves have taken it
HIDDEN = "If a game hides the pointer or puts it back, move the mouse itself: aim@+40,0"
HELP = (
    f"{HIDDEN}. If the guest was started anew, `click` once outside a turn: that looks for the "
    "pointer again"
)


@dataclass
class Leader:
    """Leads the pointer of a guest whose time is dear.

    ``standing`` lets the guest stand still for what takes long. ``sleep`` may raise to give up.
    """

    vm: Vm
    sleep: Sleep
    standing: Callable[[], AbstractContextManager[None]]
    gain: int = GAIN
    goal: Place | None = None  # where it was brought to last
    searched: bool = False  # it was not known where in the memory the place is
    _spots: list[Spot] = field(default_factory=list)
    _pruned: bool = False  # fewer than are in the file
    _follows: bool = False  # it has followed a move of this turn: the place is the pointer's

    def prepare(self, places: Sequence[Place]) -> None:
        """Refuse what cannot be done, and see where the pointer is, before the guest runs."""
        frame = self.vm.frame()
        size = frame.width, frame.height
        if text_mode(self.vm, frame) is not None:
            raise NotClickedError(
                "the screen is in a text mode: no pointer can be led there in a turn, only "
                "`click` and aim@+40,0 work"
            )
        for place in places:
            check_inside(place, size)
        self._spots = Pointer(self.vm, self.sleep).spots(size)

    @property
    def knows(self) -> bool:
        """Tell whether it is known where in the memory the pointer's place is."""
        return bool(self._spots)

    def find(self) -> None:
        """Look for it: the pointer goes to three corners, which takes seconds."""
        self.searched = True
        frame = self.vm.frame()
        guest = _Standing(self.vm, self.standing)
        try:
            self._spots = Pointer(guest, self.sleep).find((frame.width, frame.height))
        except NotClickedError as error:
            raise NotClickedError(f"{error}. {HIDDEN}") from error

    def lead(self, place: Place) -> None:
        """Bring the pointer to a pixel, exactly, or raise NotClickedError."""
        self.goal = place
        now, stuck = self.place(), False
        for attempt in range(ROUNDS):
            if now == place and self._follows:
                return
            # It may lie there by chance, and be no pointer: one pixel aside, and back.
            way = (place[0] - now[0], place[1] - now[1]) if now != place else (_aside(place), 0)
            fast = attempt < FAST_ROUNDS
            before = self._read()
            for report in _reports(way, self.gain if fast else 0):
                self._send(*report)
            came = self._come(before, (now[0] + way[0], now[1] + way[1]))
            self._follows = self._follows or came is not None
            if came is None and (stuck or not self._follows):
                raise NotClickedError(f"the pointer does not follow the mouse. {HELP}")
            stuck = came is None
            if came is not None:
                if fast and came != place:
                    self._learn(way, (came[0] - now[0], came[1] - now[1]))
                now = came
        if now != place:
            raise NotClickedError(
                f"the pointer is at {now[0]},{now[1]} and does not come to "
                f"{place[0]},{place[1]}. {HELP}"
            )

    def move_by(self, way: Place) -> None:
        """Move the mouse by its own units, and look at nothing."""
        self.goal = None
        for report in _together(*(_split(each, MOST) for each in way)):
            self._send(*report)

    def taken(self) -> None:
        """Wait until the guest has read all that the keyboard and the mouse have sent."""
        end = time.monotonic() + TAKEN_S
        while unread(self.vm):
            if time.monotonic() > end:
                raise NotClickedError(f"the guest has not read its mouse for {TAKEN_S:g} s")
            self.sleep(LOOK_S)

    def settle(self) -> str:
        """Note what was learned, now that time is cheap; say so if the pointer has not stayed."""
        if self._pruned:
            Pointer(self.vm, self.sleep).keep(self._spots)
        if self.goal is None or self.goal in self._read():
            return ""
        now = self.place()
        return (
            f"; the pointer has not stayed at {self.goal[0]},{self.goal[1]}: something has put it "
            f"to {now[0]},{now[1]}. {HIDDEN}"
        )

    def place(self) -> Place:
        """Return where the pointer is."""
        return _usual(self._read())

    def _read(self) -> list[Place]:
        return [spot.read(self.vm) for spot in self._spots]

    def _send(self, dx: int, dy: int) -> None:
        self.taken()
        self.vm.move_mouse(dx, dy)

    def _come(self, before: list[Place], expected: Place) -> Place | None:
        """Look until the pointer is where it should come to, or moves no more; None: it has not.

        Of the spots that hold its place some are copies that Windows brings up to date only later,
        0.2 s and more: what counts is the first one that is there.
        """
        last, since = before, time.monotonic()
        while True:
            now = self._read()
            moved = [at for at, old in zip(now, before, strict=True) if at != old]
            if expected in moved:
                self._drop_late(before, expected)
                return expected
            at = time.monotonic()
            if now != last:
                last, since = now, at
            elif at - since > (QUIET_S if moved else FOLLOW_S):
                if not unread(self.vm):
                    return _usual(moved) if moved else None
                self.taken()  # a busy guest has not got to it yet
                since = time.monotonic()
            self.sleep(LOOK_S)

    def _drop_late(self, before: list[Place], expected: Place) -> None:
        """Keep the spots that are there as soon as the first one: the next look is quicker."""
        if len(self._spots) == 1:
            return
        known = list(zip(self._spots, before, strict=True))
        quick = [spot for spot, old in known if old != expected == spot.read(self.vm)]
        if quick and len(quick) < len(known):
            self._spots, self._pruned = quick, True

    def _learn(self, way: Place, came: Place) -> None:
        """See what the guest makes of a fast unit, on the longer one of the two ways."""
        longer = max((0, 1), key=lambda axis: abs(way[axis]))
        units = abs(way[longer]) // self.gain
        if units > SLOW:
            self.gain = max(1, round(abs(came[longer]) / units))


@dataclass(frozen=True)
class _Standing:
    """The guest for a search: it stands still while its whole memory is copied."""

    vm: Vm
    standing: Callable[[], AbstractContextManager[None]]

    @property
    def paths(self) -> MachinePaths:
        return self.vm.paths

    def frame(self) -> RgbImage:
        return self.vm.frame()

    def read_memory(self, address: int, size: int) -> bytes:
        return self.vm.read_memory(address, size)

    def whole_memory(self) -> bytes:
        with self.standing():
            return self.vm.whole_memory()

    def move_mouse(self, dx: int, dy: int) -> None:
        self.vm.move_mouse(dx, dy)


def _usual(places: list[Place]) -> Place:
    return Counter(places).most_common(1)[0][0]


def _aside(place: Place) -> int:
    return -1 if place[0] else 1


def _reports(way: Place, gain: int) -> list[tuple[int, int]]:
    """Return the moves that make up a way: the fast ones first, then what they leave.

    Not a fast one on one axis with a slow one on the other: a guest may judge the two together.
    """
    fast, slow = [], []
    for each in way:
        units = abs(each) // gain if gain else 0
        units = units if units > SLOW else 0
        sign = 1 if each > 0 else -1
        fast.append(_split(sign * units, MOST))
        slow.append(_split(sign * (abs(each) - units * gain), SLOW))
    return [*_together(*fast), *_together(*slow)]


def _together(x: list[int], y: list[int]) -> list[tuple[int, int]]:
    return list(zip_longest(x, y, fillvalue=0))


def _split(units: int, most: int) -> list[int]:
    """Split a number into as few parts as can be, all about as large: so all are fast, or none."""
    count = -(-abs(units) // most)
    sign = 1 if units > 0 else -1
    return [sign * ((abs(units) + part) // count) for part in range(count)]
