"""The mouse in a turn: where the pointer comes to, what is pressed there, and for how long."""

from __future__ import annotations

import json
import struct
import time
import tomllib
from contextlib import nullcontext
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from random import Random
from typing import TYPE_CHECKING, cast

import pytest

from wintage import cli, cli_turn, mcp_tools
from wintage.acting import Outcome, Step, perform
from wintage.draft import write_draft
from wintage.journal import Entry, Shown, step_fields
from wintage.leading import MOST, _reports
from wintage.mcp_server import Cancel, CancelledCallError
from wintage.mcp_tools import Toolbox
from wintage.png import RgbImage
from wintage.pointer import KNOWN
from wintage.qemu import MachinePaths
from wintage.qmp import QmpClosedError
from wintage.recipe import parse_recipe
from wintage.shownwords import Words
from wintage.turns import Turn
from wintage.typist import NOTHING_DONE
from wintage.workspace import Workspace

if TYPE_CHECKING:
    from typing import Any

    from wintage.textscreen import TextScreen
    from wintage.vm import Vm

WIDTH, HEIGHT = 800, 600
PLACE, STALE, LATE = 4096, 8192, 1024  # addresses
LATE_S = 0.2  # a copy of the place that Windows brings up to date now and then
QMP_S = 0.001  # each command takes time, and the guest runs on
READ_S, SEEN_S = 0.002, 0.002  # a report of the mouse is read; then the pointer moves


@dataclass(frozen=True)
class Report:
    """What the mouse or the keyboard has sent, and when the guest reads it and does it."""

    read_at: float
    done_at: float
    way: tuple[int, int] = (0, 0)
    press: str = ""  # of a button or a key, or its end


class Desk:
    """A Windows with a clock of its own and a pointer, which is also its QMP client.

    What it makes of the mouse was measured with Windows 95 and 98. Moves and buttons come to it one
    after another, as from a PS/2 mouse: a button goes down where the moves before it have led to.
    """

    def __init__(self, folder: Path, *, known: bool = True) -> None:
        self.paths = MachinePaths(folder)
        self.state = "paused"
        self.now = self.lived = 0.0  # our time, and the guest's
        self.log: list[str] = []
        self.pointer = (400, 300)
        self.gain = 2
        self.coming: list[Report] = []  # what it has not done yet
        self.slowness = Random(0)  # noqa: S311 - no secret
        self.read_s = READ_S
        self.slow_s = 0.0  # so much longer, at most, until it does what it has read
        self.slams = False  # moves only go to corners: then it is no matter if one gets lost
        self.follows = True
        self.reads = True  # the mouse's reports
        self.pulls_to: tuple[int, int] | None = None  # a game puts the pointer back there
        self.wanders = False  # a program moves the pointer all the time
        self.presses_to: tuple[float, tuple[int, int]] | None = None  # so long after a press, there
        self.crowded = 0  # times that a button went up before the guest had read that it was down
        self.copy = self.pointer
        self.copied = 0.0
        self.loses: set[int] = set()  # the numbers of moves that get lost
        self.reports = self.searches = self.calls = 0
        self.gives_up_at = 10**9  # calls of sleep
        self.dies_at = 10**9  # reports of the mouse
        self.text: TextScreen | None = None
        self.unanswered = False
        self.holds = 0
        self.owed: list[object] = []
        if known:
            knows(self, PLACE)

    @property
    def qmp(self) -> Desk:
        return self

    def status(self) -> str:
        return self.state

    def monotonic(self) -> float:
        return self.now

    def live(self, seconds: float) -> None:
        self.now += seconds
        if self.state != "running":
            return
        self.lived += seconds
        while self.reads and self.coming and self.coming[0].done_at <= self.lived:
            self._do(self.coming.pop(0))
        if self.lived - self.copied >= LATE_S:
            self.copy, self.copied = self.pointer, self.lived
        if self.pulls_to and self.lived * 20 % 1 < seconds * 20:  # 20 pictures a second
            self.pointer = self.pulls_to
        if self.wanders:
            self.pointer = 300 + int(self.lived * 20) % 100, 7
        if self.presses_to and self.lived >= self.presses_to[0]:
            self.pointer = self.presses_to[1]

    def _do(self, report: Report) -> None:
        if report.press:
            at = max(self.lived, report.done_at)
            self.log.append(f"{report.press} at {self.pointer[0]},{self.pointer[1]} {at:.3f}")
        elif self.follows:
            x, y = (
                at + self._pixels(way) for at, way in zip(self.pointer, report.way, strict=True)
            )
            self.pointer = max(0, min(WIDTH - 1, x)), max(0, min(HEIGHT - 1, y))

    def _pixels(self, units: int) -> int:
        units = max(-MOST, min(MOST, units))
        return units if abs(units) < 3 else units * self.gain

    def sleep(self, seconds: float) -> None:
        self.calls += 1
        if self.calls > self.gives_up_at:
            raise CancelledCallError("cancelled")
        while seconds > 0:
            self.live(min(seconds, QMP_S))
            seconds -= QMP_S

    def execute(
        self, command: str, events: dict[str, list[dict[str, Any]]] | None = None
    ) -> object:
        self.live(QMP_S)
        if command in ("cont", "stop"):
            self.state = "running" if command == "cont" else "paused"
            self.log.append(command)
            return {}
        assert self.state == "running", "QEMU refuses input to a machine that is paused"
        assert events is not None
        ways = {}
        for event in events["events"]:
            data = event["data"]
            if event["type"] == "rel":
                ways[data["axis"]] = data["value"]
                continue
            sign = "+" if data["down"] else "-"
            if event["type"] == "btn":
                assert sign == "-" or not self._unread(), "the keys and moves are to be known first"
                self.crowded += self._unread()
                self._comes(press=f"{sign}{data['button']}")
            else:
                self._comes(press=f"{sign}{data['key']['data']}")
        if ways:
            self._report(ways["x"], ways["y"])
        return {}

    def _comes(self, way: tuple[int, int] = (0, 0), press: str = "") -> None:
        last = self.coming[-1] if self.coming else Report(0, 0)
        read_at = max(self.lived, last.read_at) + self.read_s
        slow = self.slowness.uniform(0, self.slow_s)
        done_at = max(read_at + SEEN_S + slow, last.done_at)
        self.coming.append(Report(read_at, done_at, way, press))

    def _report(self, dx: int, dy: int) -> None:
        self.reports += 1
        if self.reports >= self.dies_at:
            self.dies_at = 10**9
            raise QmpClosedError("gone")
        assert self.slams or not self._unread(), "two reports that come together may lose one"
        lost = self.reports in self.loses or (dx, dy) == (-86, 0)  # Windows 98 never takes that one
        self._comes((0, 0) if lost else (dx, dy))

    def _unread(self) -> bool:
        return any(not self.reads or self.lived < each.read_at for each in self.coming)

    def move_mouse(self, dx: int, dy: int) -> None:
        ways = [{"type": "rel", "data": {"axis": a, "value": v}} for a, v in (("x", dx), ("y", dy))]
        self.execute("input-send-event", {"events": ways})

    def monitor(self, _command: str) -> str:
        self.live(QMP_S)
        return f"portb[0x0064] = 0x{0x1D if self._unread() else 0x1C:x}\r\n"

    def close(self) -> None:
        pass

    def connect(self) -> None:
        self.unanswered = False

    def frame(self) -> RgbImage:
        return RgbImage(WIDTH, HEIGHT, bytes(3 * WIDTH * HEIGHT))

    def text_screen(self) -> TextScreen | None:
        return self.text

    def read_memory(self, address: int, size: int) -> bytes:
        self.live(QMP_S)
        if address == PLACE:
            return struct.pack("<HH", *self.pointer)[:size]
        if address == LATE:
            return struct.pack("<HH", *self.copy)[:size]
        return struct.pack("<HH", WIDTH - 1, HEIGHT - 1)[:size]

    def whole_memory(self) -> bytes:
        self.searches += 1
        self.live(1)
        memory = bytearray(2 * STALE)
        memory[PLACE : PLACE + 4] = struct.pack("<HH", *self.pointer)
        memory[STALE : STALE + 4] = struct.pack("<HH", WIDTH - 1, HEIGHT - 1)
        return bytes(memory)

    @property
    def pressed(self) -> list[str]:
        """What went down and up, and where the pointer was.

        A button that went up at the end of a turn is noted by the guest as soon as it runs again.
        """
        while self.coming:
            self._do(self.coming.pop(0))
        return [each.rpartition(" ")[0] for each in self.log if each[0] in "+-"]

    def times(self) -> list[float]:
        assert self.pressed
        return [float(each.rpartition(" ")[2]) for each in self.log if each[0] in "+-"]


def note(*places: int, quickest: int | None = None) -> dict[str, object]:
    return {"spots": [[each, 0] for each in places], "quickest": quickest}


def knows(desk: Desk, *places: int) -> None:
    (desk.paths.folder / KNOWN).write_text(json.dumps(note(*places)))


def clicks_at(*places: tuple[int, int]) -> list[str]:
    return [f"{sign}left at {x},{y}" for x, y in places for sign in "+-"]


@pytest.fixture
def desk(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Desk:
    desk = Desk(tmp_path)
    monkeypatch.setattr(time, "monotonic", desk.monotonic)
    monkeypatch.setattr("wintage.pointer.monotonic", desk.monotonic)
    return desk


def play(desk: Desk, *moves: str, frames: int = 1, go_on: bool = False) -> Outcome:
    return perform(cast("Vm", desk), Step(turn=Turn(moves, frames, go_on)), desk.sleep)


def nothing_is_down(desk: Desk) -> bool:
    last = {each.split()[0][1:]: each[0] for each in desk.pressed}
    return "+" not in last.values()


def test_a_click_there_a_right_click_there_and_half_a_second(desk: Desk) -> None:
    outcome = play(desk, "click@10,20", "right-click@799,599", ":0.5")
    assert outcome.ok, outcome.message
    assert desk.pressed == [
        "+left at 10,20",
        "-left at 10,20",
        "+right at 799,599",
        "-right at 799,599",
    ]
    down, up, second, end = desk.times()
    assert up - down == pytest.approx(0.1, abs=0.015)
    assert end - second == pytest.approx(0.1, abs=0.015)
    assert (desk.log[0], desk.log[-1], desk.state) == ("stop", "stop", "paused")
    # 0.7 s of its own and the way of the pointer, which is short, for it is computed.
    assert 0.7 < desk.lived < 0.78
    assert f"{desk.lived:.2f} s of its time went by, 0.0" in outcome.message
    assert "s of them on the way of the pointer; " in outcome.message
    assert outcome.message.endswith("the machine stands still until the next turn")


def test_the_way_is_made_of_few_reports() -> None:
    for way in ((799, -599), (-3, 5), (127, 1), (0, 255), (-256, 0), (1, 0)):
        for gain in (1, 2, 4):
            reports = _reports(way, gain)
            came = [0, 0]
            for report in reports:
                for axis, units in enumerate(report):
                    assert abs(units) <= MOST
                    came[axis] += units * (gain if abs(units) > 2 else 1)
            assert tuple(came) == way
    assert len(_reports((799, -599), 2)) == 5
    assert len(_reports((40, 0), 0)) == 20  # slow ones, which every guest takes as they are


def test_a_report_that_windows_98_never_takes_is_not_sent(desk: Desk) -> None:
    """Its bytes look like those of a mouse that was just plugged in, each time it is sent."""
    outcome = play(desk, "click@228,300", "move@400,300", "aim@-86,0", "aim@-172,0")
    assert outcome.ok, outcome.message
    assert desk.pressed == clicks_at((228, 300))
    assert desk.pointer == (0, 300)
    assert play(desk, "move@400,300", "aim@-86,0").ok
    assert desk.pointer == (228, 300)


@pytest.mark.parametrize("gain", [1, 4, 7])
def test_a_guest_set_up_otherwise_is_learned(desk: Desk, gain: int) -> None:
    desk.gain = gain
    outcome = play(desk, "click@700,30", "click@33,555")
    assert outcome.ok, outcome.message
    assert desk.pressed == clicks_at((700, 30), (33, 555))
    assert desk.reports < 30  # without that: some hundred slow ones
    assert desk.lived < 2  # one wait for the first report, which went elsewhere


def test_what_is_known_of_the_guest_is_not_asked_again(desk: Desk) -> None:
    """Only the first report goes out alone; a loss later on is no reason to doubt."""
    desk.loses = {6}
    desk.slow_s = 0.05
    reports: list[float] = []
    move = desk.move_mouse

    def noted(dx: int, dy: int) -> None:
        reports.append(desk.lived)
        move(dx, dy)

    desk.move_mouse = noted  # type: ignore[method-assign]
    outcome = play(desk, "move@10,300", "move@790,300", "move@10,300")
    assert outcome.ok, outcome.message
    waits = [b - a for a, b in pairwise(reports)]
    assert sum(each > 0.45 for each in waits) == 1
    assert sum(each > 0.01 for each in waits) == 4


def test_the_first_report_goes_out_alone(desk: Desk) -> None:
    """A loss among several looks like a guest that makes less of a unit."""
    for lost in range(1, 5):
        desk.loses = {desk.reports + lost}
        seen: list[tuple[int, int]] = []

        def watched(seconds: float, seen: list[tuple[int, int]] = seen) -> None:
            desk.sleep(seconds)
            seen.append(desk.pointer)

        x = 790 if desk.pointer[0] < 400 else 10
        turn = Step(turn=Turn((f"move@{x},300",)))
        assert perform(cast("Vm", desk), turn, watched).ok
        assert desk.pointer == (x, 300)
        assert all(10 <= at[0] <= 790 for at in seen), "past its goal"


def test_at_the_edge_it_goes_aside_to_the_other_side(desk: Desk) -> None:
    for corner in ((0, 300), (799, 599), (0, 0)):
        desk.pointer = corner
        outcome = play(desk, "click@{},{}".format(*corner))
        assert outcome.ok, outcome.message


def test_a_pointer_that_is_there_already_must_follow_once(desk: Desk) -> None:
    """Else any four bytes that hold the place by chance would pass for it."""
    assert play(desk, "click@400,300").ok
    assert desk.reports == 2
    assert desk.pressed[0] == "+left at 400,300"
    desk.follows = False
    assert not play(desk, "click@400,300").ok
    assert len(desk.pressed) == 2


def test_late_copies_of_the_place_mislead_nobody(desk: Desk) -> None:
    knows(desk, LATE, LATE, PLACE, STALE)
    places = [(700, 30), (33, 555), (400, 300), (799, 0), (400, 300)]
    for x, y in places:
        outcome = play(desk, f"click@{x},{y}")
        assert outcome.ok, outcome.message
        assert "not stayed" not in outcome.message
    assert desk.pressed == clicks_at(*places)
    known = json.loads((desk.paths.folder / KNOWN).read_text())
    # The next turns are led by that one. What never followed is proven to be no pointer, once.
    assert known == note(LATE, PLACE, quickest=1)
    lived = desk.lived
    assert play(desk, *(f"click@{x},{y}" for x, y in places)).ok
    assert desk.lived - lived < 5 * (0.14 + LATE_S)  # before a button the late one has to agree


def test_a_copy_that_an_earlier_turn_has_chosen_may_stand_still_now(desk: Desk) -> None:
    (desk.paths.folder / KNOWN).write_text(json.dumps(note(STALE, PLACE, quickest=0)))
    outcome = play(desk, "click@700,30", "click@33,555")
    assert outcome.ok, outcome.message
    assert desk.pressed == clicks_at((700, 30), (33, 555))
    assert json.loads((desk.paths.folder / KNOWN).read_text()) == note(PLACE, quickest=0)
    assert desk.searches == 0


def test_a_copy_that_still_catches_up_is_not_taken_for_the_pointer(desk: Desk) -> None:
    """It makes the last step of an earlier turn just when the first report gets lost."""
    knows(desk, LATE, PLACE)
    desk.pointer, desk.copy = (401, 300), (400, 300)
    desk.loses = {1}
    assert play(desk, "click@700,30").ok
    assert json.loads((desk.paths.folder / KNOWN).read_text()) == note(LATE, PLACE, quickest=1)


@pytest.mark.parametrize("loses", [{1}, {2}, {3}, {1, 2}, {2, 3}, {1, 4}])
def test_a_report_that_is_lost_is_made_good(desk: Desk, loses: set[int]) -> None:
    desk.loses = loses
    outcome = play(desk, "click@10,20", "click@700,501")
    assert outcome.ok, outcome.message
    assert desk.pressed == clicks_at((10, 20), (700, 501))


@pytest.mark.parametrize("known", [(PLACE,), (LATE, LATE, PLACE), (LATE, PLACE, STALE)])
@pytest.mark.parametrize("gain", [1, 2, 4])
@pytest.mark.parametrize("slow_s", [0.0, 0.03, 0.12, 0.25, 0.48])
def test_whatever_gets_lost_nothing_is_pressed_beside_its_place(
    desk: Desk, known: tuple[int, ...], gain: int, slow_s: float
) -> None:
    """Each time a new turn that knows nothing but the file, as another command.

    The guest may be late with each report by all of the 0.5 s that the docs promise. Then a
    place that stands still in a corner may not be proven to be a copy: no button goes down.
    """
    chance = Random(f"{known} {gain} {slow_s}")  # noqa: S311 - no secret
    desk.gain, desk.slow_s = gain, slow_s
    for number in range(60 if slow_s < 0.1 else 24):
        start, end = ((chance.randrange(WIDTH), chance.randrange(HEIGHT)) for _ in range(2))
        desk.loses = {desk.reports + chance.randint(1, 6) for _ in range(number % 3)}
        knows(desk, *known)
        desk.log.clear()
        if number % 2:
            outcome = play(desk, "click@{},{}".format(*start), "click@{},{}".format(*end))
            expected = clicks_at(start, end)
        else:
            outcome = play(desk, "drag@{},{}..{},{}".format(*start, *end))
            expected = [clicks_at(start)[0], clicks_at(end)[1]]
        if slow_s > 0.25 and STALE in known and not outcome.ok:
            assert "is not known to be anywhere" in outcome.message
            assert desk.pressed == []
            continue
        assert outcome.ok, outcome.message
        assert desk.pressed == expected, number
        assert "not stayed" not in outcome.message
        assert not desk.crowded


def test_a_double_click_a_hold_and_a_mere_move(desk: Desk) -> None:
    assert play(desk, "double-click@5,5").ok
    times = desk.times()
    assert len(times) == 4
    assert times[3] - times[0] == pytest.approx(0.3, abs=0.02)
    desk.log.clear()
    assert play(desk, "right-click:0.5").ok  # where the pointer is
    assert desk.pressed == ["+right at 5,5", "-right at 5,5"]
    assert desk.times()[1] - desk.times()[0] == pytest.approx(0.5, abs=0.015)
    desk.log.clear()
    lived = desk.lived
    assert play(desk, "move@799,300:1").ok
    assert (desk.pointer, desk.pressed) == ((799, 300), [])
    assert 1 < desk.lived - lived < 1.08


def test_shift_is_known_before_the_button_and_stays_a_little_longer(desk: Desk) -> None:
    assert play(desk, "ctrl-shift-click@50,60").ok
    assert [each.split()[0] for each in desk.pressed] == [
        "+ctrl", "+shift", "+left", "-left", "-shift", "-ctrl",
    ]  # fmt: skip
    times = desk.times()
    assert times[4] - times[3] == pytest.approx(0.1, abs=0.015)


def test_a_drag_rests_at_its_places(desk: Desk) -> None:
    seen: list[tuple[int, int]] = []
    sleep = desk.sleep

    def watched(seconds: float) -> None:
        sleep(seconds)
        if seconds > 0.05:
            seen.append(desk.pointer)

    turn = Step(turn=Turn(("shift-drag@100,100..+200,+150:0.6",)))
    assert perform(cast("Vm", desk), turn, watched).ok
    assert desk.pressed[1:3] == ["+left at 100,100", "-left at 300,250"]
    assert seen[:3] == [(100, 100), (200, 175), (300, 250)]
    assert desk.times()[2] - desk.times()[1] == pytest.approx(0.6, abs=0.06)
    desk.log.clear()
    assert play(desk, "right-drag@1,2..9,90..90,9").ok
    assert desk.pressed == ["+right at 1,2", "-right at 90,9"]


def test_to_aim_the_mouse_moves_at_once_with_no_look(desk: Desk) -> None:
    (desk.paths.folder / KNOWN).unlink()  # it need not be known where the pointer is
    outcome = play(desk, "aim@+300,-4", "w-right-click-aim@-1,0:0.3")
    assert outcome.ok, outcome.message
    assert desk.pointer == (400 + 2 * 300 - 1 - 201, 300 - 2 * 4)  # the edge took 201
    assert desk.searches == 0
    assert "on the way of the pointer" not in outcome.message
    assert [each.split()[0] for each in desk.pressed] == ["+w", "+right", "-right", "-w"]
    assert 0.5 <= desk.lived < 0.53


def test_pictures_keep_their_times(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[int, int]] = []
    frame = desk.frame

    def look() -> RgbImage:
        seen.append(desk.pointer)
        return frame()

    monkeypatch.setattr(desk, "frame", look)
    outcome = play(desk, "move@10,10:0.2", "move@90,90:0.2", frames=4)
    assert len(outcome.frames) == 4
    assert seen[-4:] == [(10, 10), (10, 10), (90, 90), (90, 90)]


def test_a_pointer_not_known_yet_is_found_first(desk: Desk) -> None:
    (desk.paths.folder / KNOWN).unlink()
    outcome = play(desk, "click@10,20")
    assert outcome.ok, outcome.message
    assert "which had to be found first" in outcome.message
    assert desk.searches == 2  # once for what a program might have moved away the first time
    assert desk.lived < 2.5  # it stood still while its memory was copied
    assert "found first" not in play(desk, "click@30,20").message


def test_a_guest_that_reads_slowly_does_not_stretch_the_search(desk: Desk) -> None:
    """A report every 2 s is no silence of 10 s, and the corners take some hundred of them."""
    (desk.paths.folder / KNOWN).unlink()
    desk.read_s, desk.slams = 2, True
    outcome = play(desk, "click@10,20")
    assert outcome.message.startswith("TURN BROKEN OFF before its first move: the pointer was not ")
    assert "found within 30 s: the guest is too busy" in outcome.message
    assert desk.lived < 32
    assert desk.pressed == []


@pytest.mark.parametrize("known", [True, False])
def test_a_pointer_that_does_not_follow_is_said_so(desk: Desk, known: bool) -> None:  # noqa: FBT001
    if not known:
        (desk.paths.folder / KNOWN).unlink()
    desk.follows = False
    outcome = play(desk, "up:0.2", "shift-click@10,20", "ret", go_on=True)
    assert not outcome.ok
    where = "at move 2 of 3, shift-click@10,20: the pointer does not follow the mouse"
    start = where if known else "before its first move: no mouse pointer"
    assert outcome.message.startswith(f"TURN BROKEN OFF {start}")
    assert "aim@+40,0" in outcome.message
    assert outcome.message.endswith("the machine stands still, nothing is pressed")
    assert outcome.frame is not None
    assert desk.state == "paused"
    assert not any("left" in each or "ret" in each for each in desk.pressed)
    assert nothing_is_down(desk)
    if known:
        assert desk.searches == 0  # corners scroll the map of a game, and the search takes seconds
        assert desk.lived < 1.8


def test_a_game_that_puts_the_pointer_back_is_told(desk: Desk) -> None:
    desk.pulls_to = (400, 300)
    outcome = play(desk, "move@100,100")
    assert outcome.ok
    assert "has not stayed at 100,100, it is at 400,300" in outcome.message
    assert "aim@+40,0" in outcome.message
    assert desk.state == "paused"
    assert "not stayed" not in play(desk, "move@100,100", "aim@+5,0").message


def test_what_cannot_be_done_is_refused_before_the_guest_runs(desk: Desk) -> None:
    desk.state = "running"
    outside = play(desk, "click@1,1", "click@800,5")
    assert "before its first move: 800,5 is outside the 800x600 screen" in outside.message
    assert NOTHING_DONE in outside.message  # so a draft leaves it out
    assert (desk.log, desk.state) == (["stop"], "paused")

    class State:
        def draws(self, _width: int, _height: int) -> bool:
            return True

    class Dos:
        state = State()

    desk.text = cast("TextScreen", Dos())
    assert "text mode" in play(desk, "click@1,1").message
    assert play(desk, "click", "aim@+3,0").ok


@pytest.mark.parametrize("calls", range(1, 17))
def test_given_up_at_any_moment_nothing_stays_pressed(desk: Desk, calls: int) -> None:
    desk.gives_up_at = calls
    with pytest.raises(CancelledCallError):
        play(desk, "shift-click@10,10", "ctrl-drag@100,100..300,300", "w-click-aim@+9,+9")
    assert desk.state == "paused"
    assert nothing_is_down(desk)


def test_a_drag_that_fails_drops_nothing(desk: Desk) -> None:
    desk.sleep(0.1)

    def stuck(seconds: float) -> None:
        desk.follows = not any("+left" in each for each in desk.log)
        desk.sleep(seconds)

    turn = Step(turn=Turn(("shift-drag@100,100..300,300",)))
    outcome = perform(cast("Vm", desk), turn, stuck)
    assert "the drag was called off with esc" in outcome.message
    done = [each.split()[0] for each in desk.pressed]
    assert done[:5] == ["+shift", "+left", "-shift", "+esc", "-esc"]
    assert nothing_is_down(desk)


@pytest.mark.parametrize("reports", [1, 3, 5])
def test_a_lost_connection_leaves_nothing_pressed(desk: Desk, reports: int) -> None:
    desk.dies_at = reports
    outcome = play(desk, "shift-click@10,10", "drag@100,100..300,300")
    assert outcome.message.startswith("MACHINE STOPPED OR HUNG")
    assert desk.state == "paused"
    assert nothing_is_down(desk)


def test_a_guest_that_does_not_read_its_mouse_is_waited_for_as_with_keys(desk: Desk) -> None:
    desk.reads = False

    def busy(seconds: float) -> None:
        desk.reads = desk.lived > 4  # so long it was seen not to read its keyboard
        desk.sleep(seconds)

    assert perform(cast("Vm", desk), Step(turn=Turn(("click@10,10",))), busy).ok
    assert desk.pressed == clicks_at((10, 10))
    desk.reads, lived = False, desk.lived
    outcome = play(desk, "click@90,10")
    assert "has not read all of its mouse for 10 s" in outcome.message
    assert desk.lived - lived < 10.3
    assert nothing_is_down(desk)


@pytest.mark.parametrize("move", ["click@90,20", "shift-double-click@90,20", "drag@9,9..90,20"])
def test_a_program_that_moves_the_pointer_all_the_time_ends_the_turn(desk: Desk, move: str) -> None:
    """Or the place in the memory is an old one, where something else changes now."""
    desk.wanders = True
    outcome = play(desk, "up:0.2", move, "ret")
    assert outcome.message.startswith(f"TURN BROKEN OFF at move 2 of 3, {move}: the pointer does ")
    assert "not come to rest, it is at 3" in outcome.message
    assert f"; {desk.lived:.2f} s of its time went by" in outcome.message
    assert desk.lived < 2.5
    assert desk.state == "paused"
    assert nothing_is_down(desk)
    assert not any("left" in each or "ret" in each for each in desk.pressed)


def test_however_busy_the_guest_is_a_turn_has_an_end(desk: Desk) -> None:
    desk.read_s, desk.gain = 9, 1
    outcome = play(desk, "move@799,599")
    assert "the guest is too busy" in outcome.message
    assert desk.lived < 20 + 9 + 1
    desk.read_s, lived = 2.5, desk.lived
    moves = [f"move@{x},{x}" for x in (10, 590) * 6]
    outcome = play(desk, *moves)  # each way is short enough, but not all together
    assert "the guest is too busy" in outcome.message
    assert 55 < desk.lived - lived < 60 + 6
    desk.read_s = READ_S
    assert play(desk, "move@10,10:25", "aim@+4,0").ok  # the limit is only for the ways


@pytest.mark.parametrize(("read_s", "after"), [(READ_S, 0.02), (0.06, 0.0)])
def test_a_program_that_moves_the_pointer_when_the_button_goes_down_is_told(
    desk: Desk, read_s: float, after: float
) -> None:
    do = desk._do

    def pressed(report: Report) -> None:
        do(report)
        if report.press == "+left":
            desk.presses_to = desk.lived + after, (7, 7)

    desk._do = pressed  # type: ignore[method-assign]
    desk.read_s = read_s
    outcome = play(desk, "click@10,20")
    assert "the button went down, but the pointer is at 7,7, not at 10,20" in outcome.message


@pytest.mark.parametrize(
    "move", ["click", "ctrl-click", "double-click", "click@9,9", "click-aim@+5,0"]
)
def test_the_guest_has_read_that_the_button_is_down_before_it_goes_up(
    desk: Desk, move: str
) -> None:
    desk.read_s = 0.15  # longer than a click
    assert play(desk, move).ok
    assert not desk.crowded


@pytest.mark.parametrize("move", ["click@10,20", "double-click@10,20", "drag@10,20..90,90"])
def test_what_was_pressed_beside_its_place_is_never_told_as_done(desk: Desk, move: str) -> None:
    """The guest does a move only after the pointer was seen at its goal."""
    button_events = desk.execute

    def late(command: str, events: dict[str, list[dict[str, Any]]] | None = None) -> object:
        if events and events["events"][0]["type"] == "btn" and not desk.pressed:
            desk.pointer = (7, 7)
        return button_events(command, events)

    desk.execute = late  # type: ignore[method-assign]
    outcome = play(desk, move, ":0.3")
    assert not outcome.ok
    assert f"at move 1 of 2, {move}: " in outcome.message
    assert "the button went down, but the pointer is at 7,7, not at 10,20" in outcome.message
    assert ("called off with esc" in outcome.message) == ("drag" in move)
    assert NOTHING_DONE not in outcome.message
    assert nothing_is_down(desk)


def test_a_drag_is_not_dropped_beside_its_end(desk: Desk) -> None:
    def pulled(seconds: float) -> None:
        if desk.pointer == (90, 90) and seconds > 0.05:
            desk.pointer = (400, 300)
        desk.sleep(seconds)

    outcome = perform(cast("Vm", desk), Step(turn=Turn(("drag@10,20..90,90",))), pulled)
    assert "called off with esc: before the button went up the pointer is at" in outcome.message
    assert [each.split()[0] for each in desk.pressed] == ["+left", "+esc", "-esc", "-left"]


def test_a_search_that_fails_has_done_something(desk: Desk) -> None:
    """So a draft keeps the step: the pointer went to the corners, and the guest ran."""
    (desk.paths.folder / KNOWN).unlink()
    desk.follows = False
    outcome = play(desk, "click@10,20")
    assert "before its first move: no mouse pointer" in outcome.message
    assert "s of its time went by" in outcome.message
    assert NOTHING_DONE not in outcome.message


def test_the_command_tells_a_broken_turn_by_its_exit_code(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Nothing:
        def take(self, _outcome: object) -> None:
            pass

    monkeypatch.setattr(cli_turn, "running", lambda _workspace, _name: nullcontext(desk))
    monkeypatch.setattr(cli_turn, "recording", lambda _vm, _fields: nullcontext(Nothing()))
    monkeypatch.setattr(cli_turn, "perform", lambda vm, step: perform(vm, step, desk.sleep))
    shot = tmp_path / "s.png"
    words = ["--root", str(tmp_path), "turn", "m", "--shot", str(shot)]
    assert cli.main([*words, "click@10,10"]) == 0
    assert cli.main([*words, "click@900,10"]) == 1
    assert shot.is_file()
    assert "TURN BROKEN OFF" in capsys.readouterr().out
    assert cli.main([*words, "right@10,10"]) == 2
    assert "right-click@10,10" in capsys.readouterr().err


def test_the_tool_shows_the_picture_of_a_broken_turn(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class Quick(Cancel):
        def sleep(self, seconds: float) -> None:
            desk.sleep(seconds)

    monkeypatch.setattr(mcp_tools, "running", lambda _workspace, _name: nullcontext(desk))
    toolbox = Toolbox(Workspace(tmp_path))
    told = toolbox.turn({"machine": "m", "moves": ["click@900,10", "up"]}, Quick())
    assert [each["type"] for each in told] == ["text", "image"]
    assert str(told[0]["text"]).startswith("TURN BROKEN OFF before its first move: 900,10")


def test_a_turn_by_mouse_becomes_a_step_of_a_recipe() -> None:
    def entry(*moves: str, message: str = "") -> Entry:
        step = Step(turn=Turn(moves))
        return Entry(step_fields(step), not message, message, Shown("a"), Shown("b"))

    nothing = Words((), lambda _pattern: False, (), (), lambda _pattern: False)
    refused = entry("click@800,2", message=f"TURN BROKEN OFF before it began{NOTHING_DONE}")
    entries = [entry("click@1,2"), refused, entry("shift-drag@1,2..+3,+4:0.5", "aim@+4,0")]
    written = write_draft("m@r", entries, lambda _shown: nothing)
    recipe = parse_recipe("draft", tomllib.loads(written), Path())
    moves = ("click@1,2", "shift-drag@1,2..+3,+4:0.5", "aim@+4,0")
    assert recipe.steps == (Step(turn=Turn(moves)),)
