"""The pointer in a turn: brought to a pixel in as little of the guest's time as can be.

A `click` outside a turn leads the pointer as a hand does, with a look after each stretch, and that
takes half a second or more. Here the way is computed. What Windows 95 and 98 make of a move was
measured: for each axis alone, 1 or 2 units are as many pixels, and from 3 on twice as many, up to
127 units, the most that a mouse can report at once; what is more is lost. So 800 pixels are some
four reports. Each goes out when the guest has taken the one before (two that come together may
lose one). Then the place in the guest's memory tells whether the pointer is there.

If it is not, either a report got lost all the same, or the guest is set up otherwise. A way that is
too short looks alike in both. So the first report of a turn goes out alone: of a single one all
comes or nothing, and that tells what the guest makes of a unit. To take a loss for a setting would
send the pointer past its goal, and it may be seen there on its way.

Or the guest is only late: it has read the report and moves the pointer some time after. If another
one went out in its place, both would come, and the pointer would be at its goal for a moment
between them. So whenever the pointer is not where the reports should have brought it, nothing more
is sent until all of them were read and it has stood still for `LATE_S`. Then nothing is under way
any more, and a pointer that is at its goal stays there.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from itertools import zip_longest
from typing import TYPE_CHECKING

from wintage.cells import text_mode
from wintage.following import agreed
from wintage.pointer import WAY_S, NotClickedError, Pointer, check_inside
from wintage.uptake import READ_S, unread

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from contextlib import AbstractContextManager

    from wintage.following import Spot
    from wintage.png import RgbImage
    from wintage.pointer import Place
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
SIDES = (1, 1, -1, 1)  # towards the goal, for it may be at an edge; the other way if that was wrong
LOOK_S = 0.001
LATE_S = 0.5  # from when a report is read until the pointer moves; 0.05 is the most ever seen
SETTLES_S = 0.1  # the same, where an earlier move may pass for the last one: twice the most seen
REST_S = 2.0  # then it must have come to rest: a program may move it all the time
AGREES, AGREE_S = 25, 0.01  # looks for a copy that is late; 0.08 s was the most ever seen
LEAD_S = 20.0  # for one place, however busy the guest is
STAYS_S = 0.03  # to see a program put the pointer elsewhere while the button goes down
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
    _all: list[Spot] = field(default_factory=list)  # that are noted to hold the place, copies too
    _chosen: bool = False  # in this turn: nobody has noted yet which one is the quickest
    _sure: bool = False  # what the guest makes of a unit was seen in this turn
    _end: float = math.inf  # of the time for the place that it goes to now
    _still: set[Spot] = field(default_factory=set)  # has made none of the moves of `_choose`
    _unsure: bool = False  # a move of before may still be on its way, and pass for a later one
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
        self._know(Pointer(self.vm, self.sleep), frame)

    def _know(self, pointer: Pointer, frame: RgbImage) -> None:
        """Take what it knows, with what it could not write down."""
        self._all, quickest = pointer.spots((frame.width, frame.height))
        self._spots = [quickest] if quickest else self._all

    @property
    def knows(self) -> bool:
        """Tell whether it is known where in the memory the pointer's place is."""
        return bool(self._spots)

    def find(self, seconds: float) -> None:
        """Look for it: the pointer goes to two corners, which takes seconds."""
        self.searched = True
        frame = self.vm.frame()
        try:
            limit = min(WAY_S, seconds)
            pointer = Pointer(self.vm, self.sleep, seconds=limit, standing=self.standing)
            self._spots = self._all = pointer.find((frame.width, frame.height))
        except NotClickedError as error:
            raise NotClickedError(f"{error}. {HIDDEN}") from error

    def lead(self, place: Place, seconds: float = LEAD_S) -> None:
        """Bring the pointer to a pixel, exactly, or raise NotClickedError."""
        self.goal = place
        self._end = time.monotonic() + seconds
        if len(self._spots) > 1:
            self._choose(place)
        now, stuck = self.place(), 0
        # What a button has put something else over holds the place again after a move.
        self._follows = now == place and self._follows and self._all_say(place)
        for attempt in range(ROUNDS):
            if now == place and self._follows:
                break
            # It may lie there by chance, and be no pointer: one pixel aside, and back.
            way = (place[0] - now[0], place[1] - now[1]) if now != place else (_aside(place), 0)
            reports = _reports(way, self.gain if attempt < FAST_ROUNDS else 0)
            if alone := not self._sure and _is_fast(reports[0]):
                del reports[1:]
            came = self._go(now, reports)
            if came is None:
                self._unsure = True  # did it get lost, or is it just late?
                stuck += 1
                if stuck == TRIES:
                    if self._chosen or len(self._all) == 1:
                        raise NotClickedError(f"the pointer does not follow the mouse. {HELP}")
                    # An earlier turn may have chosen a copy, and it has stopped since.
                    self._spots = self._all
                    self._choose(place)
                    now, stuck = self.place(), 0
                continue
            self._follows, stuck = True, 0
            if alone:
                self._learn(now, reports[0], came)
            now = came
        if now != place:
            raise NotClickedError(
                f"the pointer is at {now[0]},{now[1]} and does not come to "
                f"{place[0]},{place[1]}. {HELP}"
            )
        self._prove(place)

    def _all_say(self, place: Place, looks: int = 1) -> bool:
        """Tell whether all that is noted says the place: the quickest alone may be a late copy."""
        for _ in range(looks):
            with self.standing():  # to read them all takes longer than the way
                if agreed(spot.read(self.vm) for spot in self._all) == place:
                    return True
            self.sleep(AGREE_S)
        return False

    def _prove(self, place: Place) -> None:
        """See that all agree, or else bring it there as a `click` does. That forgets the copies."""
        if self._all_say(place, AGREES):
            if not self._unsure:
                return
            # They may say so for a move of before, with the last one read and not done yet.
            self._unsure = False
            self.sleep(SETTLES_S)
            if self._all_say(place):
                return
        # A place that made none of three moves in a row, which another made, is no pointer.
        self._all = [s for s in self._all if s not in self._still or s.read(self.vm) == place]
        if self._all_say(place):
            return
        left = max(0.0, self._end - time.monotonic())
        pointer = Pointer(self.vm, self.sleep, search=False, seconds=left)
        self._note(pointer)
        try:
            pointer.move_to(place)
        except NotClickedError as error:
            raise NotClickedError(f"{error}. {HIDDEN}") from error
        self._know(pointer, self.vm.frame())

    def _note(self, pointer: Pointer) -> None:
        pointer.note(self._all, self._spots[0] if len(self._spots) == 1 else None)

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
        if self.goal is None or now == self.goal:
            return
        if self.goal not in (said := {spot: spot.read(self.vm) for spot in self._all}).values():
            raise NotClickedError(
                f"{what} the pointer is at {now[0]},{now[1]}, not at {self.goal[0]},{self.goal[1]}:"
                f" a move came late, or something has put it there. {HIDDEN}"
            )
        # The button has written over what was followed, it seems: the next way chooses another one.
        self._spots = self._all = sorted(said, key=lambda spot: said[spot] != self.goal)

    def move_by(self, way: Place) -> None:
        """Move the mouse by its own units, and look at nothing."""
        self.goal, self._end, self._unsure = None, math.inf, True
        for report in _together(*(_split(each, MOST) for each in way)):
            self._send(*report)
        self.taken()  # or a button that goes up at once might come together with it

    def taken(self) -> None:
        """Wait until the guest has read all that the keyboard and the mouse have sent."""
        end = time.monotonic() + READ_S
        while unread(self.vm):
            if time.monotonic() > end:
                raise NotClickedError(f"the guest has not read all of its mouse for {READ_S:g} s")
            self.sleep(LOOK_S)

    def settle(self) -> str:
        """Note what was learned, now that time is cheap; say so if the pointer has not stayed."""
        if self._chosen or self.searched or len(self._spots) > 1:
            self._note(Pointer(self.vm, self.sleep))
        if self.goal is None or self.goal in (spot.read(self.vm) for spot in self._all):
            return ""
        now = self.place()
        return (
            f"; the pointer has not stayed at {self.goal[0]},{self.goal[1]}, it is at "
            f"{now[0]},{now[1]}. {HIDDEN}"
        )

    def place(self) -> Place:
        """Return where the pointer is, once it was led somewhere."""
        return self._spots[0].read(self.vm)

    def _send(self, dx: int, dy: int) -> None:
        self.taken()
        self._check_time(self._end)
        self.vm.move_mouse(dx, dy)

    def _go(self, now: Place, reports: list[tuple[int, int]]) -> Place | None:
        """Send them, and return where the pointer comes to; None: it has not moved."""
        expected = self._leads_to(now, reports)
        for report in reports:
            self._send(*report)
        self.taken()  # what is seen after that is not a place on the way
        last, since = now, time.monotonic()
        end = since + REST_S
        while (at := self.place()) != expected:
            if at != last:
                last, since = at, time.monotonic()
            if time.monotonic() > since + LATE_S:
                return at if at != now else None
            self._check_time(end)
            self.sleep(LOOK_S)
        return at

    def _check_time(self, end: float) -> None:
        if time.monotonic() > end:
            x, y = self.place()
            raise NotClickedError(
                f"the pointer does not come to rest, it is at {x},{y} now: a program moves it, or "
                f"the guest is too busy. {HELP}"
            )

    def _leads_to(self, now: Place, reports: list[tuple[int, int]]) -> Place:
        x, y = (
            sum(_pixels(each, self.gain) for each in axis) for axis in zip(*reports, strict=True)
        )
        return now[0] + x, now[1] + y

    def _choose(self, place: Place) -> None:
        """Keep the one place that follows at once: the others are copies.

        Windows brings those up to date 0.2 s later and more, so they tell of where the pointer was.
        What they still have to catch up with must not pass for a move of now: so a rest first, once
        in a run. One of them may come just in time all the same: so the pointer goes some pixels
        aside, and back.
        """
        self.sleep(LATE_S)
        way = place[0] - self.place()[0]
        room = sum(PROBE[:2])  # on that side of the goal, if the pointer is there already
        side = 1 if way >= room or (abs(way) < room and place[0] < room) else -1
        for turned in SIDES:
            quick, self._still = self._spots, set(self._all)
            for way in PROBE:
                if quick:
                    quick = self._followers(quick, way * side * turned)
            if quick:
                self._spots, self._chosen, self._follows = quick[:1], True, True
                return
        raise NotClickedError(f"the pointer does not follow the mouse. {HELP}")

    def _followers(self, spots: list[Spot], way: int) -> list[Spot]:
        """Return the spots that are the first to go this way; none if nothing does."""
        stood = {spot: spot.read(self.vm) for spot in self._all}
        before = [stood[spot] for spot in spots]
        self._send(way, 0)
        self.taken()
        end = time.monotonic() + LATE_S
        while time.monotonic() < end:
            now = [spot.read(self.vm) for spot in spots]
            seen = zip(spots, before, now, strict=True)
            if quick := [spot for spot, old, at in seen if at == (old[0] + way, old[1])]:
                self._still = {spot for spot in self._still if spot.read(self.vm) == stood[spot]}
                return quick
            self.sleep(LOOK_S)
        return []

    def _learn(self, start: Place, report: tuple[int, int], came: Place) -> None:
        """See from a fast report that went out alone what the guest makes of a unit."""
        self._sure = came == self._leads_to(start, [report])
        if not self._sure:
            longer = max((0, 1), key=lambda axis: abs(report[axis]))
            self.gain = max(1, round(abs((came[longer] - start[longer]) / report[longer])))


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
