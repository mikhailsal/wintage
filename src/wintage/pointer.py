"""Bringing the mouse pointer to a place, for a guest that takes only relative moves (PS/2).

Windows speeds the moves up as it likes, and a busy guest loses some. So the pointer is driven as
by a hand: move, look where it is, correct. Where it is, the guest itself tells: it keeps the
place in its memory, and where in the memory is found once for each start, by going to corners of
the screen, where the place is certain. No driver is needed in the guest but its own.

Several places in the memory hold it. Windows itself keeps one that follows the mouse at once. The
others are copies, which a program makes when it gets to hear of a move. As long as all is quiet
they follow as well. But with another window in front, or a program that is busy, most of them stand
still, for seconds or for good, and then they are more than the right ones. So they are not
counted: what has stood still while another one followed the mouse is a copy, and is forgotten.
"""

from __future__ import annotations

import contextlib
import json
import struct
from collections import Counter
from dataclasses import dataclass, field
from time import monotonic
from typing import TYPE_CHECKING, Protocol

from wintage.uptake import READ_S, unread

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from wintage.png import RgbImage
    from wintage.qemu import MachinePaths

    Sleep = Callable[[float], None]
    Place = tuple[int, int]

KNOWN = "pointer.json"  # in the machine's folder: where in the memory the place is
FORMATS = ("<HH", "<II")  # Windows 9x keeps 16-bit coordinates, and 32-bit ones too
KEEP = 20  # places to ask, 3 ms each. One in Windows 95 and 98 is no copy, and must be among them
PACKET_S = 0.010  # a PS/2 mouse reports 100 times a second; faster moves run together
AHEAD = 3  # moves sent before the guest must have read them: QEMU keeps 4, and adds up the rest
SLAM = 60  # units of a move that only has to end in a corner
SLOW = 2  # units that Windows 98 takes as they are
FAST, FAST_GAIN = 4, 2  # units that it doubles, as it is set up from the start
NEAR = 24  # pixels from the target from where on the moves are slow
FAST_ROUNDS = 4  # then only slow moves: a guest set up otherwise would jump to and fro
ROUNDS = 12
TRIES = 3  # rounds with nothing that moves: a move may get lost
TELLS = 3  # small moves to tell the pointer's place from copies that say something else
HOLDS = 3
LOOK_S = 0.03
LOOKS = 20  # after so many without a move, the guest did not follow
CORNER_S = (0.4, 2.0)  # to get into a corner; the second for a guest slowed down by others
HELD = ": the guest reads its mouse, but a program holds the pointer or puts it elsewhere"
NOT_CLICKED = "NOT CLICKED"  # how the message about it begins, in results and in the journal


class NotClickedError(ValueError):
    """The mouse button was not pressed: there is no such place, or the pointer cannot get there."""


class Guest(Protocol):
    """What it takes to drive the pointer (:class:`wintage.vm.Vm` has it)."""

    @property
    def paths(self) -> MachinePaths:
        """The machine's files."""
        ...

    def frame(self) -> RgbImage:
        """Return the screen's pixels."""
        ...

    def read_memory(self, address: int, size: int) -> bytes:
        """Return bytes of the guest's memory."""
        ...

    def whole_memory(self) -> bytes:
        """Return all of the guest's memory."""
        ...

    def move_mouse(self, dx: int, dy: int) -> None:
        """Move the mouse by so many of its units."""
        ...

    def monitor(self, command: str) -> str:
        """Return the answer to a command of QEMU's monitor."""
        ...


@dataclass(frozen=True)
class Spot:
    """Where in the memory the pointer's place is, and how it is written."""

    address: int
    form: str

    def read(self, guest: Guest) -> Place:
        """Return the place."""
        x, y = struct.unpack(self.form, guest.read_memory(self.address, struct.calcsize(self.form)))
        return x, y


@dataclass
class Pointer:
    """The mouse pointer of a running guest. ``sleep`` may raise to give up."""

    guest: Guest
    sleep: Sleep
    search: bool = True  # for the place in the memory; not with a button down: it goes to corners
    sent: float = 0.0  # when the last move went out
    _ahead: int = 0  # moves that the guest may not have read yet
    _believed: list[Spot] = field(default_factory=list)  # they have followed up to now

    def move_to(self, place: Place) -> float:
        """Bring the pointer to a place of the screen, exactly, or raise NotClickedError.

        Return how many seconds ago the last move went out: to see that it has come takes 0.1 s,
        and more on a busy computer, while the guest reckons from the move.
        """
        frame = self.guest.frame()
        size = frame.width, frame.height
        check_inside(place, size)
        known = self._load()
        if known and self._come(known, known, place, size):
            return monotonic() - self.sent
        if not self.search:
            raise NotClickedError(f"the pointer does not come to {place[0]},{place[1]}{HELD}")
        found = self._locate(size)  # the first time, or the guest was started anew
        if not self._come(found, known, place, size):
            x, y = _where(self.guest, self._believed or found)
            raise NotClickedError(
                f"the pointer is at {x},{y} and does not come to {place[0]},{place[1]}{HELD}"
            )
        return monotonic() - self.sent

    def hold_at(self, place: Place, pause: float) -> None:
        """Bring the pointer to a place, and see that it is still there after a pause."""
        for _ in range(HOLDS):
            self.move_to(place)
            self.sleep(pause)
            now = self.place()
            self.sleep(0)  # the last moment to give up
            if now == place:  # else a move came late: the guest is busy
                return
        raise NotClickedError(f"the pointer does not stay at {place[0]},{place[1]}")

    def place(self) -> Place | None:
        """Return where the pointer is; None if it is not known where in the memory that is."""
        known = self._load()
        return _where(self.guest, known) if known else None

    def spots(self, size: Place) -> list[Spot]:
        """Return what is known to hold the place; none if that cannot be true now."""
        known = self._load()
        return known if known and _inside(_where(self.guest, known), size) else []

    def find(self, size: Place) -> list[Spot]:
        """Look for what holds the place, by going to corners of the screen, and note it."""
        found = self._locate(size)
        self._save(found)
        return found

    def keep(self, spots: list[Spot]) -> None:
        """Forget the other spots: these follow at once."""
        self._save(spots)

    def _come(self, spots: list[Spot], noted: list[Spot], place: Place, size: Place) -> bool:
        """Go there, and note which spots told the way if those are not the ones noted."""
        came = self._steer(spots, place, size)
        if came and self._believed != noted:
            self._save(self._believed)
        return came

    def _steer(self, spots: list[Spot], place: Place, size: Place) -> bool:
        """Go nearer and nearer. False if it does not come there, or nothing in ``spots`` moved.

        What was known of an earlier start may hold the right place by chance, and a copy may have
        stopped there: so a spot is believed only as long as it follows each move.
        """
        at = self._look(spots, size)
        moved, still, stuck, unlike = False, True, 0, 0
        for attempt in range(ROUNDS):
            self._believed, places = list(at), set(at.values())
            if not places or stuck == TRIES or unlike == TELLS:
                return False
            if still and places == {place} and moved:
                return True
            if still and len(places) == 1 and places != {place}:
                ((x, y),) = places
                self._approach(place[0] - x, place[1] - y, fast=attempt < FAST_ROUNDS)
            elif still:  # some are copies, or none has been seen to move: see which follow
                unlike += len(places) > 1
                self._send(*_aside(places, size))
            # else it is on its way: look again
            at, changed, still = self._settled(at, size)
            moved = moved or changed
            stuck = 0 if changed else stuck + 1
            if not moved and attempt:  # the first time the only move may have got lost
                return False
        return False

    def _approach(self, dx: int, dy: int, *, fast: bool) -> None:
        """Go most of a long way, or all of a short one."""
        if fast and max(abs(dx), abs(dy)) > NEAR:
            self._travel(_most(dx), _most(dy), FAST)
        else:
            self._travel(dx, dy, SLOW)

    def _travel(self, dx: int, dy: int, unit: int) -> None:
        while dx or dy:
            x, y = (max(-unit, min(unit, way)) for way in (dx, dy))
            self._send(x, y)
            dx, dy = dx - x, dy - y

    def _send(self, dx: int, dy: int) -> None:
        self.guest.move_mouse(dx, dy)
        self.sent = monotonic()
        self.sleep(PACKET_S)
        self._ahead += 1
        if self._ahead == AHEAD:
            self._taken()

    def _taken(self) -> None:
        """Wait until the guest has read all moves. What it does not read, it cannot follow."""
        end = monotonic() + READ_S
        while unread(self.guest):
            if monotonic() > end:
                raise NotClickedError(
                    f"the guest has not read its mouse for {READ_S:g} s: it is busy, or it hangs"
                )
            self.sleep(LOOK_S)
        self._ahead = 0

    def _look(self, spots: Iterable[Spot], size: Place) -> dict[Spot, Place]:
        """Read the spots, and leave out what is outside the screen: that is not the pointer."""
        now = {spot: spot.read(self.guest) for spot in spots}
        return {spot: place for spot, place in now.items() if _inside(place, size)}

    def _settled(
        self, before: dict[Spot, Place], size: Place
    ) -> tuple[dict[Spot, Place], bool, bool]:
        """Look until what has moved stands still, or for a while.

        Return the spots that have moved, or all if none has; whether any has; whether they stand
        still. One that has not moved while another has is a copy. Copies are late, never early: so
        once one has moved, the pointer itself has moved as well.
        """
        self._taken()
        last, moved, still = before, before, False
        for _ in range(LOOKS):
            self.sleep(LOOK_S)
            now = self._look(last, size)
            moved = {spot: place for spot, place in now.items() if place != before[spot]}
            still = all(place == last[spot] for spot, place in moved.items())
            last = now
            if not now or (moved and still):
                break
        return moved or last, bool(moved), still

    def _locate(self, size: Place) -> list[Spot]:
        """Find where the guest keeps the place, with more patience if it takes its time."""
        for pause in CORNER_S:
            spots = self._followers(size, pause)
            if spots:
                return spots[:KEEP]
        raise NotClickedError("no mouse pointer: the guest has none, or a program holds it")

    def _followers(self, size: Place, pause: float) -> list[Spot]:
        """Go to corners, and see what in the memory follows."""
        right, bottom = size[0] - 1, size[1] - 1
        self._slam(1, 1, size, pause)
        spots = list(_search(self.guest.whole_memory(), (right, bottom)))
        for corner in ((0, 0), (right, 0)):
            self._slam(1 if corner[0] else -1, -1, size, pause)
            spots = [spot for spot in spots if spot.read(self.guest) == corner]
        return spots

    def _slam(self, x: int, y: int, size: Place, pause: float) -> None:
        for _ in range(2 + max(size) // SLAM):
            self._send(x * SLAM, y * SLAM)
        self._taken()
        self.sleep(pause)

    def _load(self) -> list[Spot]:
        try:
            read = json.loads((self.guest.paths.folder / KNOWN).read_text(encoding="utf-8"))
            return [Spot(int(address), FORMATS[form]) for address, form in read]
        except (OSError, ValueError, TypeError, IndexError):  # none yet, or cut off
            return []

    def _save(self, spots: list[Spot]) -> None:
        known = [(spot.address, FORMATS.index(spot.form)) for spot in spots]
        with contextlib.suppress(OSError):  # it only makes the next click quicker
            (self.guest.paths.folder / KNOWN).write_text(json.dumps(known), encoding="utf-8")


def check_inside(place: Place, size: Place) -> None:
    """Refuse a place that the screen does not have."""
    if not _inside(place, size):
        raise NotClickedError(f"{place[0]},{place[1]} is outside the {size[0]}x{size[1]} screen")


def _inside(place: Place, size: Place) -> bool:
    return 0 <= place[0] < size[0] and 0 <= place[1] < size[1]


def _where(guest: Guest, known: list[Spot]) -> Place:
    """Return the place most of the spots agree on."""
    return Counter(spot.read(guest) for spot in known).most_common(1)[0][0]


def _aside(places: set[Place], size: Place) -> Place:
    """Return a small move that none of the places stands in the way of, at an edge."""
    dx, dy = (1 if max(place[axis] for place in places) < size[axis] - 1 else -1 for axis in (0, 1))
    return dx, dy


def _most(way: int) -> int:
    """Return the units for a long way that end a little before its end."""
    units = max(0, abs(way) - NEAR // 2) // FAST_GAIN
    return units if way > 0 else -units


def _search(memory: bytes, place: Place) -> Iterator[Spot]:
    for form in FORMATS:
        wanted = struct.pack(form, *place)
        at = memory.find(wanted)
        while at >= 0:
            yield Spot(at, form)
            at = memory.find(wanted, at + 1)
