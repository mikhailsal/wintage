"""Turns: the machine stands still while its driver thinks, and runs only for the keys of a move.

A person plays a game at its own speed. An agent looks at a picture for seconds, and by then the
monster has fired. So between two turns QEMU is paused: the guest's clock stands still with it, and
a program cannot tell. A turn is a list of moves: ``up:0.5`` keeps a key down for half a second of
the guest's time, ``left-up:0.2`` two of them, ``:0.3`` lets the time pass with nothing pressed.

That QEMU is paused is the whole mark of it, nothing else is kept. What needs the guest to run (a
click, a wait) lets it run for as long as that takes (:func:`awake`).
"""

from __future__ import annotations

import contextlib
import math
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from wintage.holding import REPEAT_AFTER_S, REPEAT_S, held_down
from wintage.keys import key_events, parse_combo
from wintage.qmp import QmpError
from wintage.uptake import unread
from wintage.waiting import MachineStateError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.png import RgbImage
    from wintage.qmp import QmpClient
    from wintage.uptake import Sleep
    from wintage.vm import Vm

STILL = "paused"  # QEMU's own word for it
PRESS_S = 0.1  # of a move that names only keys
LONGEST_TURN_S = 60.0
MOST_FRAMES = 9
_NOW_S = 1e-4  # what is due so soon is due: no sleep is that short


@dataclass(frozen=True)
class Move:
    """Keys that are down together, and for how long; none: the time only passes."""

    keys: tuple[str, ...]
    seconds: float

    @classmethod
    def parse(cls, written: str) -> Move:
        """Read ``up:0.5``, ``left-up:0.2``, ``spc`` or ``:0.3``."""
        combo, colon, after = written.strip().partition(":")
        try:
            seconds = float(after) if colon else PRESS_S
        except ValueError:
            seconds = math.nan
        if not 0 < seconds <= LONGEST_TURN_S:  # so nan is refused too
            raise ValueError(
                f"bad move {written!r}: keys:seconds, such as up:0.5, left-up:0.2, or :0.3 with "
                "nothing pressed"
            )
        if not combo.isascii():
            raise ValueError(f"bad move {written!r}: a turn does not change the keyboard layout")
        return cls(parse_combo(combo) if combo else (), seconds)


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
        """Return how much of the guest's time it takes."""
        return sum(move.seconds for move in self.parsed)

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


def take(vm: Vm, turn: Turn, sleep: Sleep) -> list[RgbImage]:
    """Make the moves; return the pictures, the last one of the machine as it stands then.

    However it ends, the machine stands still afterwards, unless the turn was to go on.
    """
    if (status := vm.status()) not in ("running", STILL):
        raise MachineStateError(f"no turn: the machine is not running ({status})")
    clock = _Clock(vm, sleep, turn)
    if turn.moves:
        with awake(vm, still=True):
            clock.start()
            for move in turn.parsed:
                clock.make(move)
    else:  # not for a moment does it run
        vm.qmp.execute("stop")
    last = vm.frame()
    late = turn.frames - 1 - len(clock.pictures)  # on a busy computer their time may be over
    pictures = [*clock.pictures, *[last] * late, last]
    if turn.go_on:
        vm.qmp.execute("cont")
    return pictures


@dataclass
class _Clock:
    """The guest's time in a turn. It stands still while a picture is taken."""

    vm: Vm
    sleep: Sleep
    turn: Turn
    pictures: list[RgbImage] = field(default_factory=list)
    _planned: float = 0.0  # when the move ends; a move that took longer shortens the next one
    _before: float = 0.0
    _since: float = 0.0

    def start(self) -> None:
        self._since = time.monotonic()

    def _ran(self) -> float:
        return self._before + time.monotonic() - self._since

    def make(self, move: Move) -> None:
        """Keep the keys of a move down for its time."""
        self._planned += move.seconds
        if not move.keys:
            self._pass(())
            return
        down, up = key_events(move.keys, down=True), key_events(move.keys[::-1], down=False)
        with held_down(self.vm.qmp, down, up):
            self._pass(move.keys[-1:])

    def _pass(self, key: tuple[str, ...]) -> None:
        """Let the time of the move pass; a key that is down comes again, as from a keyboard."""
        repeat = self._ran() + REPEAT_AFTER_S if key else math.inf
        while (left := self._planned - self._ran()) > _NOW_S:
            self.sleep(
                max(0.0, min(left, repeat - self._ran(), self._next_picture() - self._ran()))
            )
            if self._next_picture() - self._ran() < _NOW_S:
                self._take_picture()
            if repeat - self._ran() < _NOW_S:
                if not unread(self.vm):  # see keep_down
                    self.vm.qmp.execute("input-send-event", key_events(key, down=True))
                repeat = self._ran() + REPEAT_S

    def _next_picture(self) -> float:
        """Return when the next picture is due; the last one is taken after the end."""
        number = len(self.pictures) + 1
        frames = self.turn.frames
        return self.turn.seconds * number / frames if number < frames else math.inf

    def _take_picture(self) -> None:
        self.vm.qmp.execute("stop")
        self._before = self._ran()
        try:
            self.pictures.append(self.vm.frame())
        finally:  # the keys can go up only while the machine runs
            _run_on(self.vm.qmp)
            self._since = time.monotonic()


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
