"""Turns: the machine stands still while its driver thinks, and runs only for its moves.

A person plays a game at its own speed. An agent looks at a picture for seconds, and by then the
monster has fired. So between two turns QEMU is paused: the guest's clock stands still with it, and
a program cannot tell. A turn is a list of moves: ``up:0.5`` keeps a key down for half a second of
the guest's time, ``left-up:0.2`` two of them, ``:0.3`` lets the time pass with nothing pressed,
``click@300,200`` is one of the mouse (:mod:`wintage.moves` has them all).

That QEMU is paused is the whole mark of it, nothing else is kept. What needs the guest to run (a
click, a wait) lets it run for as long as that takes (:func:`awake`).
"""

from __future__ import annotations

import contextlib
import math
import time
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING

from wintage.holding import REPEAT_AFTER_S, REPEAT_S, held_down
from wintage.keys import button_events, call_off_events, key_events
from wintage.leading import LEAD_S, Leader
from wintage.moves import LONGEST_TURN_S, Move
from wintage.pointer import NotClickedError
from wintage.qmp import QmpError
from wintage.typist import NOTHING_DONE
from wintage.uptake import unread
from wintage.waiting import MachineStateError

if TYPE_CHECKING:
    from collections.abc import Iterator
    from contextlib import AbstractContextManager

    from wintage.moves import Mouse
    from wintage.png import RgbImage
    from wintage.pointer import Place
    from wintage.qmp import QmpClient
    from wintage.uptake import Sleep
    from wintage.vm import Vm

STILL = "paused"  # QEMU's own word for it
MOST_FRAMES = 9
_NOW_S = 1e-4  # what is due so soon is due: no sleep is that short


@dataclass(frozen=True)
class Turn:
    """Moves, one after another; then the machine stands still, unless it is to go on."""

    moves: tuple[str, ...] = ()
    frames: int = 1  # pictures to take, evenly over the turn; the last one is of its end
    go_on: bool = False

    def __post_init__(self) -> None:
        """Refuse what cannot be done before the machine is touched."""
        if self.seconds > LONGEST_TURN_S:
            raise ValueError(f"a turn takes {LONGEST_TURN_S:g} s at most, not {self.seconds:g}")
        if not 1 <= self.frames <= MOST_FRAMES:
            raise ValueError(f"1 to {MOST_FRAMES} frames, not {self.frames}")
        if self.frames > 1 and not self.moves:
            raise ValueError("several frames of what? Give the turn some moves")

    @property
    def parsed(self) -> list[Move]:
        """Return the moves as what they mean."""
        return [Move.parse(move) for move in self.moves]

    @property
    def seconds(self) -> float:
        """Return how much of the guest's time it takes, without the way of the pointer."""
        return sum(move.lasts for move in self.parsed)

    def describe(self) -> str:
        """Return it in words, for messages."""
        words = " ".join(["turn", *self.moves])
        return f"{words}, then go on" if self.go_on else words


def stands_still(vm: Vm) -> bool:
    """Tell whether the machine waits for its next turn."""
    return vm.status() == STILL


@contextlib.contextmanager
def awake(vm: Vm, *, still: bool) -> Iterator[None]:
    """Let a machine that stands still run for as long as something is done with it."""
    if not still:
        yield
        return
    try:
        vm.qmp.execute("cont")
        yield
    finally:
        stand_still(vm.qmp)


def stand_still(qmp: QmpClient) -> None:
    """Pause the machine whatever has happened. If it is gone, others will tell."""
    with contextlib.suppress(OSError, QmpError):
        if qmp.unanswered:  # the answer to an old command may be on its way: begin anew
            qmp.close()
            qmp.connect()
        qmp.execute("stop")


def runs_on(vm: Vm) -> str:
    """Say so if a machine that should stand still again does not; "" if it does.

    ``stand_still`` passes over a refused ``stop``, and a game would go on with nobody looking.
    """
    try:
        state = vm.status()
    except (OSError, QmpError) as error:
        return f"NOT KNOWN if the machine stands still again: {error}"
    if state == STILL:
        return ""
    return f"THE MACHINE DOES NOT STAND STILL ({state}): a `turn` with no moves stops it"


class BrokenOffError(Exception):
    """The mouse could not do its part of a turn: the moves after it were not made."""


@dataclass(frozen=True)
class Taken:
    """What came of a turn."""

    pictures: tuple[RgbImage, ...]  # the last one is of the machine as it stands then
    told: str  # how much of the guest's time went by, and what became of the pointer


def take(vm: Vm, turn: Turn, sleep: Sleep) -> Taken:
    """Make the moves.

    However it ends, the machine stands still afterwards, unless the turn was to go on.
    """
    if (status := vm.status()) not in ("running", STILL):
        raise MachineStateError(f"no turn: the machine is not running ({status})")
    clock = _Clock(vm, sleep, turn)
    try:
        clock.play()
    except NotClickedError as error:
        raise BrokenOffError(clock.blame(error)) from error
    last = vm.frame()
    late = turn.frames - 1 - len(clock.pictures)  # on a busy computer their time may be over
    pictures = (*clock.pictures, *[last] * late, last)
    told = clock.tell()
    if turn.go_on:
        vm.qmp.execute("cont")
    return Taken(pictures, told)


@dataclass
class _Clock:
    """The guest's time in a turn. It stands still while a picture is taken.

    The way of the pointer is counted for itself: the moves and the pictures keep their times.
    """

    vm: Vm
    sleep: Sleep
    turn: Turn
    pictures: list[RgbImage] = field(default_factory=list)
    spent: float = 0.0  # in all, once it is over
    led: float = 0.0  # on the way of the pointer
    _number: int = 0  # of the move that is being made
    _planned: float = 0.0  # when the move ends; a move that took longer shortens the next one
    _before: float = 0.0
    _since: float = 0.0

    @cached_property
    def leader(self) -> Leader:
        """What leads the pointer."""
        return Leader(self.vm, self.sleep, self._standing)

    def play(self) -> None:
        """Make all the moves."""
        moves = self.turn.parsed
        places = [place for move in moves if move.mouse for place in move.mouse.path]
        if places or not moves:  # with no moves it does not run for a moment
            self.vm.qmp.execute("stop")
        if places:
            self.leader.prepare(places)
        if not moves:
            return
        with awake(self.vm, still=True):
            self._since = time.monotonic()
            try:
                if places and not self.leader.knows:
                    with self._leading():
                        self.leader.find(LONGEST_TURN_S - self.led)
                for move in moves:
                    self._number += 1
                    self._make(move)
            finally:
                self.spent = self._ran() + self.led

    def tell(self) -> str:
        """Say how much time went by: as planned for keys, as measured with the mouse."""
        if not any(move.mouse for move in self.turn.parsed):
            return f"{self.turn.seconds:g} s of its time went by"
        told = f"{self.spent:.2f} s of its time went by"
        if self.led:
            found = ", which had to be found first" if self.leader.searched else ""
            told += f", {self.led:.2f} s of them on the way of the pointer{found}"
        return f"{told}{self.leader.settle()}"

    def blame(self, error: NotClickedError) -> str:
        """Say which move could not be made."""
        moves = self.turn.moves
        if not self._number:  # a search has moved the pointer and taken time
            undone = "" if self.spent else NOTHING_DONE
            return f"before its first move: {error}{self._cost()}{undone}"
        which = f"at move {self._number} of {len(moves)}, {moves[self._number - 1]}"
        return f"{which}: {error}{self._cost()}"

    def _cost(self) -> str:
        return f"; {self.spent:.2f} s of its time went by" if self.spent else ""

    def _ran(self) -> float:
        return self._before + time.monotonic() - self._since

    def _make(self, move: Move) -> None:
        """Keep the keys of a move down for its time, and do what the mouse does meanwhile."""
        with self._keys_down(move.keys):
            if move.mouse is None:
                self._planned += move.lasts
                self._pass(move.keys, self._planned)
            else:
                self._use_mouse(move, move.mouse)

    def _keys_down(self, keys: tuple[str, ...]) -> AbstractContextManager[None]:
        if not keys:
            return contextlib.nullcontext()
        down, up = key_events(keys, down=True), key_events(keys[::-1], down=False)
        return held_down(self.vm.qmp, down, up)

    def _use_mouse(self, move: Move, mouse: Mouse) -> None:
        """Bring the pointer there first: the time of the move begins then."""
        if mouse.path:
            self._lead(mouse.path[0])
        begin = max(self._planned, self._ran())
        end, self._planned = begin + move.seconds, begin + move.lasts
        drag = len(mouse.path) > 1
        if mouse.double:
            with self._button_down(mouse, move.keys):
                self._check_pressed(mouse)
                self._pass(move.keys, begin + move.seconds / 3)
            self._pass(move.keys, begin + move.seconds * 2 / 3)
        with self._button_down(mouse, move.keys, drag=drag):
            self._check_pressed(mouse)
            if mouse.way:
                self.leader.move_by(mouse.way)
            if drag:
                self._drag(move, mouse.path, begin)
            self._pass(move.keys, end)
            if drag:
                with _called_off():
                    self.leader.check_there("before the button went up")
        self._pass(move.keys, self._planned)

    def _check_pressed(self, mouse: Mouse) -> None:
        """Look whether it was the right place: that goes off the time the button stays down."""
        if mouse.button and not mouse.path:
            self.leader.taken()  # down and up must not come together
        elif mouse.button:
            with _called_off() if len(mouse.path) > 1 else contextlib.nullcontext():
                self.leader.check_pressed()

    def _button_down(
        self, mouse: Mouse, keys: tuple[str, ...], *, drag: bool = False
    ) -> AbstractContextManager[None]:
        """Hold the button, if there is one. A drag that fails is called off: nothing is dropped."""
        if mouse.button is None:
            return contextlib.nullcontext()
        self.leader.taken()  # the keys too: the program is to hear of them before the button
        down, up = (button_events(mouse.button, down=each) for each in (True, False))
        off = call_off_events(mouse.button, keys) if drag else None
        self.sleep(0)  # the last chance to give it up
        return held_down(self.vm.qmp, down, up, off)

    def _drag(self, move: Move, path: tuple[Place, ...], begin: float) -> None:
        """Go from place to place, and rest at each: a program may look only now and then.

        A way of one stretch has a stop in its middle: many a program takes the first move only for
        the sign that something is dragged.
        """
        start, *stops = path
        if len(stops) == 1:
            stops.insert(0, ((start[0] + stops[0][0]) // 2, (start[1] + stops[0][1]) // 2))
        rest = move.seconds / (len(stops) + 1)
        for number, stop in enumerate(stops, 1):
            self._pass(move.keys, begin + rest * number)
            with _called_off():
                self._lead(stop)

    def _lead(self, place: Place) -> None:
        with self._leading():  # all ways of a turn together have the limit that its moves have
            self.leader.lead(place, min(LEAD_S, LONGEST_TURN_S - self.led))

    @contextlib.contextmanager
    def _leading(self) -> Iterator[None]:
        """Count this time for itself."""
        start = self._ran()
        try:
            yield
        finally:
            took = self._ran() - start
            self.led += took
            self._before -= took

    def _pass(self, keys: tuple[str, ...], end: float) -> None:
        """Let the time pass; the last key that is down comes again, as from a keyboard."""
        repeat = self._ran() + REPEAT_AFTER_S if keys else math.inf
        while (left := end - self._ran()) > _NOW_S:
            self.sleep(
                max(0.0, min(left, repeat - self._ran(), self._next_picture() - self._ran()))
            )
            if self._next_picture() - self._ran() < _NOW_S:
                self._take_picture()
            if repeat - self._ran() < _NOW_S:
                if not unread(self.vm):  # see keep_down
                    self.vm.qmp.execute("input-send-event", key_events(keys[-1:], down=True))
                repeat = self._ran() + REPEAT_S

    def _next_picture(self) -> float:
        """Return when the next picture is due; the last one is taken after the end."""
        number = len(self.pictures) + 1
        frames = self.turn.frames
        return self.turn.seconds * number / frames if number < frames else math.inf

    def _take_picture(self) -> None:
        with self._standing():
            self.pictures.append(self.vm.frame())

    @contextlib.contextmanager
    def _standing(self) -> Iterator[None]:
        """Let the guest stand still for something, and its time too."""
        self.vm.qmp.execute("stop")
        self._before = self._ran()
        try:
            yield
        finally:  # the keys can go up only while the machine runs
            _run_on(self.vm.qmp)
            self._since = time.monotonic()


@contextlib.contextmanager
def _called_off() -> Iterator[None]:
    """Say what becomes of a drag that fails; `held_down` does it."""
    try:
        yield
    except NotClickedError as error:
        raise NotClickedError(f"the drag was called off with esc: {error}") from error


def _run_on(qmp: QmpClient) -> None:
    """Let the machine run, over a new connection if the old one is lost; that is still told."""
    try:
        qmp.execute("cont")
    except (OSError, QmpError):
        with contextlib.suppress(OSError, QmpError):
            qmp.close()
            qmp.connect()
            qmp.execute("cont")
        raise
