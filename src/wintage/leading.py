"""The pointer in a turn: brought to a pixel in as little of the guest's time as can be.

A `click` outside a turn leads the pointer as a hand does, with a look after each stretch, and that
takes half a second or more. Here the way is computed. What Windows 95 and 98 make of a move was
measured: for each axis alone, 1 or 2 units are as many pixels, and from 3 on twice as many, up to
127 units, the most that a mouse can report at once; what is more is lost. So 800 pixels are some
four reports. Each goes out when the guest has taken the one before (two that come together may
lose one). Then the place in the guest's memory tells whether the pointer is there.

If it is not, either a report got lost all the same, or the guest is set up otherwise. A way that is
too short looks alike in both. So the next report goes out alone, and the first one of a turn too:
of a single one all comes or nothing, and that tells what the guest makes of a unit. To take a loss
for a setting would send the pointer past its goal, and it may be seen there on its way.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from itertools import zip_longest
from typing import TYPE_CHECKING

from wintage.cells import text_mode
from wintage.pointer import NotClickedError, Pointer, check_inside
from wintage.uptake import READ_S, unread

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from contextlib import AbstractContextManager

    from wintage.png import RgbImage
    from wintage.pointer import Place, Spot
    from wintage.qemu import MachinePaths
    from wintage.uptake import Sleep
    from wintage.vm import Vm

MOST = 127  # units of one report of a PS/2 mouse
NEVER = (-86, 0)  # units of a report that Windows 98 does not take, see `_together`
SLOW = 2  # units that are taken as they are
GAIN = 2  # pixels for each unit of a faster move, as Windows is set up from the start
ROUNDS = 12
FAST_ROUNDS = 8  # then only slow moves: they are sure, but hundreds of them
PROBE = (1, 1, -2)  # pixels: no copy that is brought up to date now and then does these in time
TRIES = 3  # with nothing that moves: a report may get lost
LOOK_S = 0.001
FOLLOW_S = 0.25  # for the pointer to begin to move, once the guest has read of it
QUIET_S = 0.1  # it has come to where the moves have taken it
STAYS_S = 0.03  # a report was read, but the pointer moves only now: the longest that was seen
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
    _sure: bool = False  # what the guest makes of a unit was seen in this turn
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
        if len(self._spots) > 1:
            self._choose()
        now, stuck = self.place(), 0
        for attempt in range(ROUNDS):
            if now == place and self._follows:
                return
            # It may lie there by chance, and be no pointer: one pixel aside, and back.
            way = (place[0] - now[0], place[1] - now[1]) if now != place else (_aside(place), 0)
            reports = _reports(way, self.gain if attempt < FAST_ROUNDS else 0)
            if not self._sure and _is_fast(reports[0]):
                del reports[1:]
            came = self._go(now, reports)
            if came is None:
                stuck += 1
                if stuck == TRIES:
                    raise NotClickedError(f"the pointer does not follow the mouse. {HELP}")
                continue
            self._follows, stuck = True, 0
            self._learn(now, reports, came)
            now = came
        if now != place:
            raise NotClickedError(
                f"the pointer is at {now[0]},{now[1]} and does not come to "
                f"{place[0]},{place[1]}. {HELP}"
            )

    def check_pressed(self) -> None:
        """Raise NotClickedError if the button that has just gone down did so beside the goal.

        A button comes to the guest after the moves that were sent before it. So a move that was
        still on its way when the pointer was seen at its goal shows now.
        """
        self.taken()
        end = time.monotonic() + STAYS_S
        while True:
            self.check_there("the button went down, but")
            if time.monotonic() >= end:
                return
            self.sleep(LOOK_S)

    def check_there(self, what: str) -> None:
        """Raise NotClickedError if the pointer is not at its goal."""
        now = self.place()
        if self.goal is not None and now != self.goal:
            raise NotClickedError(
                f"{what} the pointer is at {now[0]},{now[1]}, not at {self.goal[0]},{self.goal[1]}:"
                f" a move came late, or something has put it there. {HIDDEN}"
            )

    def move_by(self, way: Place) -> None:
        """Move the mouse by its own units, and look at nothing."""
        self.goal = None
        for report in _together(*(_split(each, MOST) for each in way)):
            self._send(*report)

    def taken(self) -> None:
        """Wait until the guest has read all that the keyboard and the mouse have sent."""
        end = time.monotonic() + READ_S
        while unread(self.vm):
            if time.monotonic() > end:
                raise NotClickedError(f"the guest has not read its mouse for {READ_S:g} s")
            self.sleep(LOOK_S)

    def settle(self) -> str:
        """Note what was learned, now that time is cheap; say so if the pointer has not stayed."""
        if self._pruned:
            Pointer(self.vm, self.sleep).keep(self._spots)
        if self.goal is None or (now := self.place()) == self.goal:
            return ""
        return (
            f"; the pointer has not stayed at {self.goal[0]},{self.goal[1]}, it is at "
            f"{now[0]},{now[1]}. {HIDDEN}"
        )

    def place(self) -> Place:
        """Return where the pointer is, once it was led somewhere."""
        return self._spots[0].read(self.vm)

    def _send(self, dx: int, dy: int) -> None:
        self.taken()
        self.vm.move_mouse(dx, dy)

    def _go(self, now: Place, reports: list[tuple[int, int]]) -> Place | None:
        """Send them, and return where the pointer comes to; None: it has not moved."""
        expected = self._leads_to(now, reports)
        for report in reports:
            self._send(*report)
        last, since = now, time.monotonic()
        read = False
        while True:
            # In this order: what is seen after all was read is not a place on the way.
            if not read and not unread(self.vm):
                read, since = True, time.monotonic()
            at = self.place()
            if at != last:
                last, since = at, time.monotonic()
            quiet = time.monotonic() - since
            if read and at == expected != now:
                return at
            if read and quiet > (QUIET_S if at != now else FOLLOW_S):
                return at if at != now else None
            if not read and quiet > FOLLOW_S:  # a busy guest has not got to it yet
                self.taken()
            self.sleep(LOOK_S)

    def _leads_to(self, now: Place, reports: list[tuple[int, int]]) -> Place:
        x, y = (
            sum(_pixels(each, self.gain) for each in axis) for axis in zip(*reports, strict=True)
        )
        return now[0] + x, now[1] + y

    def _choose(self) -> None:
        """Keep the one place that follows at once: the others are copies.

        Windows brings those up to date 0.2 s later and more, so they tell of where the pointer was.
        One of them may do that just now: so the pointer goes some pixels aside, and back.
        """
        for attempt in range(TRIES):
            quick = self._spots
            for way in PROBE:
                if quick:  # the other way round next time: it may be at the edge
                    quick = self._followers(quick, -way if attempt % 2 else way)
            if quick:
                self._spots, self._pruned, self._follows = quick[:1], True, True
                return
        raise NotClickedError(f"the pointer does not follow the mouse. {HELP}")

    def _followers(self, spots: list[Spot], way: int) -> list[Spot]:
        """Return the spots that are the first to go this way; none if nothing does."""
        before = [spot.read(self.vm) for spot in spots]
        self._send(way, 0)
        self.taken()
        end = time.monotonic() + FOLLOW_S
        while time.monotonic() < end:
            now = [spot.read(self.vm) for spot in spots]
            seen = zip(spots, before, now, strict=True)
            if quick := [spot for spot, old, at in seen if at == (old[0] + way, old[1])]:
                return quick
            self.sleep(LOOK_S)
        return []

    def _learn(self, start: Place, reports: list[tuple[int, int]], came: Place) -> None:
        """See what the guest makes of a unit; of another gain only a report alone can tell."""
        first = reports[0]
        if not _is_fast(first):
            return
        self._sure = came == self._leads_to(start, reports)
        if not self._sure and len(reports) == 1:
            longer = max((0, 1), key=lambda axis: abs(first[axis]))
            self.gain = max(1, round(abs((came[longer] - start[longer]) / first[longer])))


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


def _aside(place: Place) -> int:
    return -1 if place[0] else 1


def _is_fast(report: tuple[int, int]) -> bool:
    return max(map(abs, report)) > SLOW


def _pixels(units: int, gain: int) -> int:
    return units * gain if abs(units) > SLOW else units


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
    """Make reports of the units for each axis.

    The bytes of one of them end in AA 00, as when a mouse says that it was just plugged in. Windows
    98 never moves the pointer for it, however often it is sent (Windows 95 does): so it goes out in
    two halves. All others with 0 up and down were tried, and were taken.
    """
    half = NEVER[0] // 2, 0
    reports = zip_longest(x, y, fillvalue=0)
    return [part for each in reports for part in ([half, half] if each == NEVER else [each])]


def _split(units: int, most: int) -> list[int]:
    """Split a number into as few parts as can be, all about as large: so all are fast, or none."""
    count = -(-abs(units) // most)
    sign = 1 if units > 0 else -1
    return [sign * ((abs(units) + part) // count) for part in range(count)]
