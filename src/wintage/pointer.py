"""Bringing the mouse pointer to a place, for a guest that takes only relative moves (PS/2).

Windows speeds the moves up as it likes, and a busy guest loses some. So the pointer is driven as
by a hand: move, look where it is, correct. Where it is, the guest itself tells: it keeps the
place in its memory, and where in the memory is found once for each start, by going to corners of
the screen, where the place is certain. No driver is needed in the guest but its own.

Several places in the memory hold it. Windows itself keeps one that follows the mouse at once. The
others are copies, which a program makes when it gets to hear of a move. As long as all is quiet
they follow as well. But with another window in front, or a program that is busy, most of them stand
still, for seconds or for good, and then they are more than the right ones. So they are not
counted. The pointer's own is among those that are noted, so where all of these say the same, there
it is. Where they do not, small moves tell the copies (`following.py`), and they are forgotten.
"""

from __future__ import annotations

import contextlib
import json
import math
import struct
from dataclasses import dataclass, field
from time import monotonic
from typing import TYPE_CHECKING, NamedTuple, Protocol

from wintage.following import PROOF, Spot, Trails, agreed, most_named
from wintage.uptake import READ_S, unread

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from wintage.png import RgbImage
    from wintage.qemu import MachinePaths

    Sleep = Callable[[float], None]
    Place = tuple[int, int]

KNOWN = "pointer.json"  # in the machine's folder: where in the memory the place is
FORMATS = ("<HH", "<II")  # Windows 9x keeps 16-bit coordinates, and 32-bit ones too
PACKET_S = 0.010  # a PS/2 mouse reports 100 times a second; faster moves run together
AHEAD = 3  # moves sent before the guest must have read them: QEMU keeps 4, and adds up the rest
SLAM = 60  # units of a move that only has to end in a corner
SLOW = 2  # units that Windows takes as they are
FAST, FAST_GAIN = 4, 2  # units that it doubles, as it is set up from the start
NEAR = 24  # pixels of a way that is gone slowly
LEFT_OVER = 4  # pixels of a longer one that are left for the slow moves, at least
FAST_ROUNDS = 2  # that end elsewhere: a guest set up otherwise would jump to and fro
ROUNDS = 24
TRIES = 3  # rounds in which nothing follows: a move may get lost
SEEN = 2  # moves in a row that one must make to have come
THERE_AND_BACK = ((1, 2), (2, -1), (-3, -1))  # proof without leaving the place for good
HOLDS = 3
LOOK_S = 0.03
# So many looks in a row must show the same: once all are where the move brings them, once only some
# are, and if none is. That is 0.5 s; from a report read to the pointer moved, 0.05 s was the most.
ALL, SOME, NONE = 2, 4, 18
LOOKS = 70  # after so many it does not come to rest
CORNER_S = (0.4, 2.0)  # to get into a corner; the second for a guest slowed down by others
WAY_S = 30.0  # for a whole way, a search included, however busy the guest is
HELD = ": the guest reads its mouse, but a program holds the pointer or puts it elsewhere"
NOT_CLICKED = "NOT CLICKED"  # how the message about it begins, in results and in the journal


class NotClickedError(ValueError):
    """The mouse button was not pressed: there is no such place, or the pointer cannot get there."""


class BusyGuestError(NotClickedError):
    """The guest takes too long for its mouse. To try another place would take as long again."""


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


class Known(NamedTuple):
    """What is noted about the places in the memory."""

    spots: list[Spot]
    quickest: Spot | None = None  # of them, as a turn has found


@dataclass
class Pointer:
    """The mouse pointer of a running guest. ``sleep`` may raise to give up."""

    guest: Guest
    sleep: Sleep
    search: bool = True  # for the place in the memory; not with a button down: it goes to corners
    seconds: float = WAY_S  # for all of a way
    sent: float = 0.0  # when the last move went out
    _ahead: int = 0  # moves that the guest may not have read yet
    _end: float = math.inf  # of the time for this way
    _trails: Trails = field(default_factory=lambda: Trails((0, 0)))
    _doubted: set[Spot] = field(default_factory=set)  # said another place while a button was used

    def move_to(self, place: Place) -> float:
        """Bring the pointer to a place of the screen, exactly, or raise NotClickedError.

        Return how many seconds ago the last move went out: to see that it has come takes 0.1 s,
        and more on a busy computer, while the guest reckons from the move.
        """
        frame = self.guest.frame()
        size = frame.width, frame.height
        check_inside(place, size)
        with self._limited(f"did not come to {place[0]},{place[1]}"):
            known = self._load()
            self._trails = self._begin(known.spots, size)
            if self._come(place, known):
                return monotonic() - self.sent
            lives = self._trails.followed and self._trails.agreed is not None
            if not self.search or lives:  # it is known well, and still does not come
                raise NotClickedError(self._blame(place))
            self._locate(size)  # the first time, or the guest was started anew
            if not self._come(place, known):
                raise NotClickedError(self._blame(place))
        return monotonic() - self.sent

    def hold_at(self, place: Place, pause: float) -> None:
        """Bring the pointer to a place, and see that it is still there after a pause."""
        with self._limited(f"did not come to {place[0]},{place[1]}"):
            for _ in range(HOLDS):
                self.move_to(place)
                self.sleep(pause)
                self.sleep(0)  # the last moment to give up
                if self.is_at(place):  # else a move came late: the guest is busy
                    return
        raise NotClickedError(f"the pointer does not stay at {place[0]},{place[1]}")

    def is_at(self, place: Place) -> bool:
        """Tell whether the pointer is there for sure, or nothing is known of it at all."""
        known = self._load().spots
        return not known or agreed(spot.read(self.guest) for spot in known) == place

    def watch(self, place: Place) -> None:
        """Note who says another place now, while a button is down or has just come up."""
        self._doubted |= {s for s in self._load().spots if s.read(self.guest) != place}

    def stayed(self, place: Place) -> bool:
        """Tell whether the pointer has been there for sure, each time that it was watched.

        Those that said another place may be right, or scratch memory: Windows writes the place
        there at each move, and a button puts something else over it. So the pointer is moved a
        little and back. If one that never said another place makes all these moves exactly, they
        began at this place, and what said otherwise is forgotten. The others need not agree: what
        the button has opened may have stopped them.
        """
        if not self._doubted:
            return True
        frame = self.guest.frame()
        size = frame.width, frame.height
        sure = [spot for spot in self._load().spots if spot not in self._doubted]
        with self._limited(f"was not seen to stay at {place[0]},{place[1]}"):
            self._trails = self._begin(sure, size)
            x, y = (1 if at < length // 2 else -1 for at, length in zip(place, size, strict=True))
            for way in THERE_AND_BACK:
                self._make((way[0] * x, way[1] * y))
        if self._trails.made < len(THERE_AND_BACK):
            return False
        self._doubted = set()
        self.note([spot for spot in sure if spot in self._trails.of])
        return True

    def place(self) -> Place | None:
        """Return where the pointer is, as most say, for what is no matter of a button.

        None if it is not known where in the memory that is.
        """
        known = self._load().spots
        return most_named(spot.read(self.guest) for spot in known) if known else None

    def spots(self, size: Place) -> Known:
        """Return what is known, without what says a place outside of the screen now."""
        known = self._load()
        inside = list(self._look(known.spots, size))
        quickest = known.quickest if known.quickest in inside else None
        return Known(inside, quickest)

    def find(self, size: Place) -> list[Spot]:
        """Look for what holds the place, by going to corners of the screen. It is not noted yet."""
        with self._limited("was not found"):
            self._locate(size)
        return list(self._trails.of)

    def note(self, spots: list[Spot], quickest: Spot | None = None) -> None:
        """Keep what holds the place, for the next ways: the pointer's own must be among them."""
        known = {
            "spots": [(spot.address, FORMATS.index(spot.form)) for spot in spots],
            "quickest": spots.index(quickest) if quickest else None,
        }
        with contextlib.suppress(OSError):  # it only makes the next click quicker
            (self.guest.paths.folder / KNOWN).write_text(json.dumps(known), encoding="utf-8")

    @contextlib.contextmanager
    def _limited(self, what: str) -> Iterator[None]:
        """Give all that is done inside one limit of time, and a longer one around it its due."""
        outer, self._end = self._end, min(self._end, monotonic() + self.seconds)
        try:
            yield
        except _OverError as error:
            if outer != math.inf:
                raise
            raise BusyGuestError(
                f"the pointer {what} within {self.seconds:g} s: the guest is too busy, or "
                "a program moves it"
            ) from error
        finally:
            self._end = outer

    def _check_time(self) -> None:
        if monotonic() > self._end:
            raise _OverError

    def _begin(self, spots: list[Spot], size: Place) -> Trails:
        return Trails.begin(self._look(spots, size), size)

    def _come(self, place: Place, known: Known) -> bool:
        """Go there, and note which spots are left if that is not noted yet."""
        came = self._steer(place, SEEN)
        if came and (left := list(self._trails.of)) != known.spots:
            self.note(left, known.quickest if known.quickest in left else None)
        return came

    def _steer(self, place: Place, proof: int) -> bool:
        """Go there, in moves that tell the pointer from copies. False if it does not come.

        What was known of an earlier start may hold the right place by chance, a copy may have
        stopped there, and a program may have put the pointer back: so it is there only when all
        say so and one of them has made each of the last moves, ``proof`` of them.
        """
        trails, failed, inexact = self._trails, 0, 0
        for _ in range(ROUNDS):
            if not trails.of or failed == TRIES:
                return False
            before = trails.agreed
            followed = self._step(place, proof, fast=inexact < FAST_ROUNDS)
            if trails.agreed == place and trails.made >= proof:
                return True
            if followed is None:  # only an edge was in the way
                continue
            # Nearer all the same: a report got lost, or a unit is worth more or less here.
            nearer = _distance(trails.agreed, place) < _distance(before, place)
            inexact += not followed
            failed = 0 if followed or nearer else failed + 1
        return False

    def _step(self, place: Place, proof: int, *, fast: bool = False) -> bool | None:
        """Make one of these moves, and tell whether it was followed."""
        return self._make(self._trails.way(place, proof), fast=fast)

    def _make(self, way: Place, *, fast: bool = False) -> bool | None:
        """Move, wait until all is at rest, and judge who has followed (see `Trails.judge`)."""
        trails = self._trails
        self._travel(*way, fast=fast)
        now, rests = self._settled(trails.due(way))
        followed = trails.judge(way, now) if rests else trails.forget(now)
        trails.drop_copies()
        return followed

    def _blame(self, place: Place) -> str:
        """Say why it does not come."""
        at = self._trails.agreed
        if at == place:  # a mere message that it is there and does not come there would puzzle
            return (
                f"the pointer seems to be at {place[0]},{place[1]}, but it does not follow the "
                f"moves that would prove it{HELD}"
            )
        where = f"is at {at[0]},{at[1]} and does" if at else "is not known to be anywhere, and does"
        return f"the pointer {where} not come to {place[0]},{place[1]}{HELD}"

    def _travel(self, dx: int, dy: int, *, fast: bool) -> None:
        """Go a way. All of its moves end at a pixel that is known if Windows is set up as usual.

        Not a fast one on one axis with a slow one on the other: it may judge the two together.
        """
        if fast and max(abs(dx), abs(dy)) > NEAR:
            step = FAST * FAST_GAIN
            x, y = (max(0, abs(way) - LEFT_OVER) // step * step for way in (dx, dy))
            x, y = x if dx > 0 else -x, y if dy > 0 else -y
            self._go(x // FAST_GAIN, y // FAST_GAIN, FAST)
            dx, dy = dx - x, dy - y
        self._go(dx, dy, SLOW)

    def _go(self, dx: int, dy: int, unit: int) -> None:
        while dx or dy:
            x, y = (max(-unit, min(unit, way)) for way in (dx, dy))
            self._send(x, y)
            dx, dy = dx - x, dy - y

    def _send(self, dx: int, dy: int) -> None:
        self._check_time()
        self.guest.move_mouse(dx, dy)
        self.sent = monotonic()
        self.sleep(PACKET_S)
        self._ahead += 1
        if self._ahead == AHEAD:
            self.wait_read()

    def wait_read(self) -> None:
        """Wait until the guest has read all of the mouse: else it cannot have followed."""
        end = monotonic() + READ_S
        while unread(self.guest):
            if monotonic() > end:
                raise BusyGuestError(
                    f"the guest has not read its mouse for {READ_S:g} s: it is busy, or it hangs"
                )
            self._check_time()
            self.sleep(LOOK_S)
        self._ahead = 0

    def _look(self, spots: Iterable[Spot], size: Place) -> dict[Spot, Place]:
        """Read the spots, and leave out what is outside the screen: that is not the pointer."""
        now = {spot: spot.read(self.guest) for spot in spots}
        return {spot: place for spot, place in now.items() if _inside(place, size)}

    def _settled(self, due: dict[Spot, Place]) -> tuple[dict[Spot, Place], bool]:
        """Look until nothing moves any more; tell where all are, and whether they are at rest.

        If nobody has come to where the move should bring it, it may still be on its way: nothing
        more may be sent before that is out of question, or the two would be taken for one.
        """
        self.wait_read()
        last: dict[Spot, Place] = {}
        same = 0
        for _ in range(LOOKS):
            self._check_time()
            self.sleep(LOOK_S)
            now = self._look(due, self._trails.size)
            same = same + 1 if now == last else 1
            last = now
            came = sum(place == due[spot] for spot, place in now.items())
            if same >= (ALL if came == len(now) else SOME if came else NONE):
                return now, True
        return last, False

    def _locate(self, size: Place) -> None:
        """Find where the guest keeps the place, with more patience if it takes its time."""
        found = False
        for pause in CORNER_S:
            spots = self._in_corners(size, pause)
            self._trails = self._begin(spots, size)
            if spots and self._complete(size):
                return
            found = found or bool(spots)
        if found:
            raise NotClickedError(f"the pointer does not follow the mouse for sure{HELD}")
        raise NotClickedError("no mouse pointer: the guest has none, or a program holds it")

    def _complete(self, size: Place) -> bool:
        """Add what the corners have missed, for the pointer's own place may be missing.

        A program may have put the pointer back just before one of the looks, and only copies said
        the corner then. They tell where it is all the same: what makes the moves exactly has been
        told of it at each place. So it is where they say, and all that says so in the memory is
        taken. If the next move is made exactly too, the pointer was still there meanwhile, and its
        own place is among these.
        """
        x, y = (length * 5 // 8 + 1 for length in size)  # a place that no other numbers look like
        for _ in range(TRIES):  # the move that decides may get lost
            if not self._steer((x, y), PROOF - 1):
                return False
            self.sleep(CORNER_S[0])  # most of what was written by the way only is gone then
            self._trails.join(_search(self.guest.whole_memory(), (x, y)), (x, y))
            if self._step((x, y), PROOF):  # the last of the proof
                return self._steer((x, y), PROOF)  # what said so by chance does not follow
        return False

    def _in_corners(self, size: Place, pause: float) -> list[Spot]:
        """Go to corners, and see what in the memory follows."""
        spots = self._in_corner((1, 1), size, pause)
        for corner in ((-1, -1), (1, -1)):
            spots = self._in_corner(corner, size, pause, spots)
        return spots

    def _in_corner(
        self, to: Place, size: Place, pause: float, among: Iterable[Spot] | None = None
    ) -> list[Spot]:
        """Go to a corner; return what says that place then, in the whole memory or ``among``."""
        for _ in range(2 + max(size) // SLAM):
            self._send(to[0] * SLAM, to[1] * SLAM)
        self.wait_read()
        self.sleep(pause)
        x, y = (size[axis] - 1 if to[axis] > 0 else 0 for axis in (0, 1))
        if among is None:
            return list(_search(self.guest.whole_memory(), (x, y)))
        return [spot for spot in among if spot.read(self.guest) == (x, y)]

    def _load(self) -> Known:
        """Return what is noted.

        A mere list is from before copies were told for sure. A turn may have left a single one of
        it, and that may be a copy: then nothing is known.
        """
        try:
            read = json.loads((self.guest.paths.folder / KNOWN).read_text(encoding="utf-8"))
            old = isinstance(read, list)
            listed, best = (read, None) if old else (read["spots"], read["quickest"])
            spots = [Spot(int(address), FORMATS[form]) for address, form in listed]
            quickest = None if best is None else spots[best]
        except (OSError, ValueError, TypeError, LookupError):  # none yet, or cut off
            return Known([])
        return Known([]) if old and len(spots) == 1 else Known(spots, quickest)


class _OverError(Exception):
    """The time for a way is over."""


def check_inside(place: Place, size: Place) -> None:
    """Refuse a place that the screen does not have."""
    if not _inside(place, size):
        raise NotClickedError(f"{place[0]},{place[1]} is outside the {size[0]}x{size[1]} screen")


def _inside(place: Place, size: Place) -> bool:
    return 0 <= place[0] < size[0] and 0 <= place[1] < size[1]


def _distance(at: Place | None, place: Place) -> float:
    return math.inf if at is None else max(abs(at[0] - place[0]), abs(at[1] - place[1]))


def _search(memory: bytes, place: Place) -> Iterator[Spot]:
    for form in FORMATS:
        wanted = struct.pack(form, *place)
        at = memory.find(wanted)
        while at >= 0:
            yield Spot(at, form)
            at = memory.find(wanted, at + 1)
