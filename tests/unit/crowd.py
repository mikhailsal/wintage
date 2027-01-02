"""A guest with the pointer's own place in its memory and copies of it, each late in its own way."""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from wintage.png import RgbImage

if TYPE_CHECKING:
    from random import Random

    from wintage.qemu import MachinePaths
    from wintage.textscreen import TextScreen

    Place = tuple[int, int]

WIDTH, HEIGHT = 800, 600
OWN = 1000  # the address of the pointer's own place; the copies lie around it
COPIES = (200, 404, 608, 1400, 1804, 2008)
KEPT = 4  # reports that QEMU keeps; what comes then is added to the last one
JUNK = ((0, 0), (272, 0), (2, 0), (63644, 89))  # as seen in Windows, where it kept a place before
STEP_S = 0.0001  # two things that happen one after another are as far apart
ASK_S = 0.001  # a command takes time, and the guest runs on
BUTTON_S = 0.05  # from a button read to the program told: the most that was ever seen
READ_S = 0.008  # from one report read to the next


@dataclass
class Copy:
    """A place that a program keeps. ``late`` in s; it hears of nothing from ``deaf`` on."""

    at: Place
    late: float = 0.0
    deaf: bool = False
    scratch: bool = False  # written at each move only: a button puts something else there
    wakes: float = float("inf")  # then it hears again, and catches up at once
    coming: list[tuple[float, Place]] = field(default_factory=list)


@dataclass
class Button:
    """A button that went down or up."""

    what: str
    sent: float  # when
    said: dict[int, Place]  # by each place in the memory, when it was sent
    still: float  # so long they had said so
    done: float = float("inf")
    at: Place | None = None  # where the pointer was when it was done


class Crowd:
    """The guest, its clock, and what was pressed where. It is its own QMP client."""

    def __init__(self, paths: MachinePaths, rnd: Random) -> None:
        self.paths = paths
        self.rnd = rnd
        self.now = 0.0
        self.state, self.stood = "running", 0.0  # so long: time that went by for us alone
        self.pointer = (400, 300)
        self.copies = [Copy(self.pointer) for _ in COPIES]
        self.sent: list[tuple[int, int] | str] = []  # by the mouse, and not read yet
        self.read: list[tuple[float, tuple[int, int] | str]] = []  # not done yet, and when it is
        self.next_read = 0.0
        self.loses = 0.0  # of all reports
        self.skips = 0  # so many of the next ones get lost
        self.read_s = READ_S
        self.does_s = 0.005  # from a report read to the pointer moved, at most
        self.home: Place | None = None  # a program puts the pointer back there
        self.every_s, self.next_back = 0.05, 0.0
        self.copies_hear_of_it = False  # when the pointer is put back
        self.jumps = 0.0  # how often a program moves the pointer when a button goes down or up
        self.jump_s = 0.0  # so long after it; 0: just before the button has its effect
        self.jump_at = float("inf")
        self.meddled: list[float] = []  # when a program moved it
        self.changed = 0.0  # when anything in the memory last did
        self.buttons: list[tuple[str, Place]] = []
        self.events: list[Button] = []  # the same in full
        self.searches = self.reports = 0
        self.dos: TextScreen | None = None
        self.unanswered, self.holds, self.owed = False, 0, []  # type: ignore[var-annotated]

    @property
    def qmp(self) -> Crowd:
        return self

    def status(self) -> str:
        return self.state

    def monotonic(self) -> float:
        return self.now + self.stood

    def sleep(self, seconds: float) -> None:
        if self.state == "paused":
            self.stood += seconds
            return
        end = self.now + seconds
        while self.now < end:
            self.now = min(end, max(self.now + STEP_S, self._next()))
            self._live()

    def _next(self) -> float:
        """Return when something happens next."""
        times = [copy.wakes for copy in self.copies if copy.deaf]
        times += [copy.coming[0][0] for copy in self.copies if copy.coming]
        times += [self.next_read] if self.sent else []
        times += [self.read[0][0]] if self.read else []
        times += [self.next_back] if self.home else []
        times += [self.jump_at]
        return min(times, default=float("inf"))

    def rest(self) -> None:
        """Let it do all that was sent: the end of a button may still wait to be read."""
        while self.sent or self.read:
            self.sleep(0.01)

    def _live(self) -> None:
        if self.sent and self.now >= self.next_read:
            report = self.sent.pop(0)
            most = min(self.does_s, BUTTON_S) if isinstance(report, str) else self.does_s
            done = self.now + self.rnd.uniform(0, most)
            self.read.append((max(done, self.read[-1][0] if self.read else 0), report))
            self.next_read = self.now + self.read_s
        while self.read and self.read[0][0] <= self.now:
            self._do(self.read.pop(0)[1])
        if self.home and self.now >= self.next_back:
            self.next_back = self.now + self.every_s
            if self.pointer != self.home:
                self.meddle(self.home)
        if self.now >= self.jump_at:
            self.jump_at = float("inf")
            self.meddle((self.rnd.randrange(WIDTH), self.rnd.randrange(HEIGHT)))
        for copy in self.copies:
            if copy.deaf and self.now >= copy.wakes:
                copy.deaf, copy.at, copy.coming = False, self.pointer, []
                self.changed = self.now
            while copy.coming and copy.coming[0][0] <= self.now:
                copy.at = copy.coming.pop(0)[1]
                self.changed = self.now

    def meddle(self, place: Place) -> None:
        """Let a program put the pointer somewhere."""
        self.pointer = place
        self.meddled.append(self.now)
        self.changed = self.now
        if self.copies_hear_of_it:
            self._tell()

    def _do(self, report: tuple[int, int] | str) -> None:
        if isinstance(report, str):
            if before := self.rnd.random() < self.jumps and self.jump_s == 0:
                self.meddle((self.rnd.randrange(WIDTH), self.rnd.randrange(HEIGHT)))
            self.buttons.append((report, self.pointer))
            if report != "esc":
                event = next(each for each in self.events if each.at is None)
                event.done, event.at = self.now, self.pointer
            if not before and self.rnd.random() < self.jumps:
                self.jump_at = self.now + self.jump_s
            self.changed = self.now
            for copy in self.copies:
                if copy.scratch:
                    copy.at, copy.coming = self.rnd.choice(JUNK), []
        elif self.skips:
            self.skips -= 1
        elif self.rnd.random() >= self.loses:
            x, y = (self._pixels(units) for units in report)
            self.pointer = (
                max(0, min(WIDTH - 1, self.pointer[0] + x)),
                max(0, min(HEIGHT - 1, self.pointer[1] + y)),
            )
            self._tell()
            self.changed = self.now

    def _tell(self) -> None:
        for copy in self.copies:
            if not copy.deaf and copy.late:
                copy.coming.append((self.now + copy.late, self.pointer))
            elif not copy.deaf:
                copy.at = self.pointer

    def _pixels(self, units: int) -> int:
        return units if abs(units) < 3 else 2 * max(-127, min(127, units))

    def execute(
        self, command: str, arguments: dict[str, list[dict[str, Any]]] | None = None
    ) -> object:
        self.sleep(ASK_S)
        if arguments is None:
            self.state = "running" if command == "cont" else "paused"
            return {}
        for event in arguments["events"]:
            if event["type"] == "btn":
                what = "down" if event["data"]["down"] else "up"
                said = {OWN: self.pointer} | {
                    a: c.at for a, c in zip(COPIES, self.copies, strict=True)
                }
                self.events.append(Button(what, self.now, said, self.now - self.changed))
                self.sent.append(what)
            elif event["type"] == "key":
                self.sent.append("esc")
        return {}

    def move_mouse(self, dx: int, dy: int) -> None:
        self.sleep(ASK_S)
        self.reports += 1
        last = self.sent[-1] if len(self.sent) > KEPT else ""
        if isinstance(last, str):
            self.sent.append((dx, dy))
        else:
            self.sent[-1] = last[0] + dx, last[1] + dy

    def monitor(self, _command: str) -> str:
        self.sleep(ASK_S)
        return f"portb[0x0064] = 0x{0x1D if self.sent else 0x1C:x}"

    def frame(self) -> RgbImage:
        return RgbImage(WIDTH, HEIGHT, bytes(3 * WIDTH * HEIGHT))

    def text_screen(self) -> TextScreen | None:
        return self.dos

    def _memory(self) -> bytearray:
        memory = bytearray(4096)
        struct.pack_into("<HH", memory, OWN, *self.pointer)
        for address, copy in zip(COPIES, self.copies, strict=False):
            struct.pack_into("<HH", memory, address, *copy.at)
        return memory

    def read_memory(self, address: int, size: int) -> bytes:
        self.sleep(ASK_S)
        return bytes(self._memory()[address : address + size])

    def whole_memory(self) -> bytes:
        self.searches += 1
        self.sleep(1)
        return bytes(self._memory())
