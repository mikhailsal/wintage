"""Bringing the pointer to a place, with a guest that treats the moves as Windows does."""

from __future__ import annotations

import json
import struct
from typing import TYPE_CHECKING

import pytest

from wintage.png import RgbImage
from wintage.pointer import AHEAD, KNOWN, LOOK_S, PACKET_S, SLAM, NotClickedError, Pointer
from wintage.qemu import MachinePaths, machine_paths
from wintage.uptake import READ_S

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

WIDTH, HEIGHT = 320, 200
PLACE, WIDE, STALE = 100, 203, 300  # addresses: the place twice, and what only looks like it


class Guest:
    """Keeps the pointer's place in its memory; doubles fast moves, and may lose some."""

    def __init__(self, paths: MachinePaths, *, gain: int = 2, loses: int = 0) -> None:
        self.paths = paths
        self.gain = gain
        self.loses = loses  # every so many-th move
        self.moves = 0
        self.looked = 0  # through the whole memory
        self.dead = False
        self.hole = -1  # a column it jumps over
        self.unread = False  # what the mouse has sent
        self.memory = bytearray(400)
        self.memory[STALE : STALE + 4] = struct.pack("<HH", WIDTH - 1, HEIGHT - 1)
        self.put(WIDTH // 2, HEIGHT // 2)

    @property
    def searches(self) -> int:
        """A search looks through the memory twice, or once if nothing follows."""
        return (self.looked + 1) // 2

    @property
    def place(self) -> tuple[int, int]:
        x, y = struct.unpack_from("<HH", self.memory, PLACE)
        return x, y

    def put(self, x: int, y: int) -> None:
        x += x == self.hole
        struct.pack_into("<HH", self.memory, PLACE, x, y)
        struct.pack_into("<II", self.memory, WIDE, x, y)

    def frame(self) -> RgbImage:
        return RgbImage(WIDTH, HEIGHT, bytes(3 * WIDTH * HEIGHT))

    def read_memory(self, address: int, size: int) -> bytes:
        return bytes(self.memory[address : address + size])

    def whole_memory(self) -> bytes:
        self.looked += 1
        return bytes(self.memory)

    def monitor(self, command: str) -> str:
        assert command == "i /1bx 0x64"
        return f"portb[0x0064] = 0x{0x1C | self.unread:02x}"

    def move_mouse(self, dx: int, dy: int) -> None:
        self.moves += 1
        if self.dead or (self.loses and self.moves % self.loses == 0):
            return
        gain = self.gain if max(abs(dx), abs(dy)) > 3 else 1
        x, y = self.place
        self.put(
            max(0, min(WIDTH - 1, x + dx * gain)),
            max(0, min(HEIGHT - 1, y + dy * gain)),
        )


@pytest.fixture
def paths(tmp_path: Path) -> MachinePaths:
    paths = machine_paths(tmp_path, "m")
    paths.folder.mkdir()
    return paths


def note(address: int, form: int) -> str:
    return json.dumps({"spots": [[address, form]], "quickest": None})


def go(guest: Guest, x: int, y: int) -> None:
    Pointer(guest, lambda _seconds: None).move_to((x, y))


@pytest.mark.parametrize("gain", [1, 2, 8])
@pytest.mark.parametrize("loses", [0, 7])
def test_the_pointer_comes_exactly_whatever_the_guest_makes_of_the_moves(
    paths: MachinePaths, gain: int, loses: int
) -> None:
    guest = Guest(paths, gain=gain, loses=loses)
    for place in ((300, 180), (3, 5), (150, 100), (151, 100), (0, 0), (WIDTH - 1, HEIGHT - 1)):
        go(guest, *place)
        assert guest.place == place
    # The memory is searched once; the move that ends this may get lost, and is made again.
    assert guest.looked <= (3 if loses else 2)


def test_it_tells_how_long_ago_the_last_move_was(
    paths: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    """To see that the pointer has come takes looks, each after a pause."""
    guest, clock = Guest(paths), [0.0]
    monkeypatch.setattr("wintage.pointer.monotonic", lambda: clock[0])

    def sleep(seconds: float) -> None:
        clock[0] += seconds

    for place in ((300, 180), (40, 50)):  # found in the memory first, then known
        rested = Pointer(guest, sleep).move_to(place)
        assert rested == pytest.approx(PACKET_S + 2 * LOOK_S)


def test_a_guest_started_anew_is_searched_again(paths: MachinePaths) -> None:
    """The old address holds just the place that is asked for: it must not be believed."""
    guest = Guest(paths)
    (paths.folder / KNOWN).write_text(note(STALE, 0), encoding="utf-8")
    guest.memory[STALE : STALE + 4] = struct.pack("<HH", 40, 50)
    go(guest, 40, 50)
    assert guest.place == (40, 50)
    assert guest.searches == 1


@pytest.mark.parametrize("known", ["", "[[1", "{}", "[[1, 9]]", "[]", '[["x", 0]]'])
def test_a_damaged_note_of_the_address_is_no_obstacle(paths: MachinePaths, known: str) -> None:
    guest = Guest(paths)
    (paths.folder / KNOWN).write_text(known, encoding="utf-8")
    go(guest, 10, 20)
    assert guest.place == (10, 20)


def test_a_guest_without_a_mouse_is_said_so(paths: MachinePaths) -> None:
    guest = Guest(paths)
    guest.dead = True
    with pytest.raises(NotClickedError, match="no mouse pointer"):
        go(guest, 10, 20)
    assert not (paths.folder / KNOWN).exists()


def test_a_guest_too_slow_for_the_first_search_is_searched_once_more(paths: MachinePaths) -> None:
    guest = Guest(paths)
    guest.dead = True

    def sleep(_seconds: float) -> None:
        guest.dead = guest.searches == 0

    Pointer(guest, sleep).move_to((10, 20))
    assert guest.place == (10, 20)
    assert guest.searches == 2


def test_a_place_outside_the_screen_moves_nothing(paths: MachinePaths) -> None:
    guest = Guest(paths)
    with pytest.raises(NotClickedError, match="320,10 is outside the 320x200 screen"):
        go(guest, WIDTH, 10)
    assert guest.moves == 0


def test_a_pointer_that_cannot_get_there_is_said_so(paths: MachinePaths) -> None:
    guest = Guest(paths)
    guest.hole = 300
    with pytest.raises(NotClickedError, match=r"is at \d+,\d+ and does not come to 300,10"):
        go(guest, 300, 10)
    assert not (paths.folder / KNOWN).exists()


@pytest.mark.parametrize("x", [10, WIDTH - 1])
def test_a_pointer_that_is_there_already_is_moved_and_brought_back(
    paths: MachinePaths, x: int
) -> None:
    """Only a place that follows a move is believed."""
    guest = Guest(paths)
    go(guest, x, 10)
    moves = guest.moves
    go(guest, x, 10)
    assert guest.place == (x, 10)
    assert guest.moves > moves
    assert guest.searches == 1


@pytest.mark.parametrize("later", [0xFFFFFFFF, 0])  # it stays nonsense, or only passes by
def test_a_known_address_that_turns_into_nonsense_is_not_followed(
    paths: MachinePaths, later: int
) -> None:
    """Else the way to it is billions of moves long, or it is taken for the pointer at 0,0."""
    readings = iter([10, 0xFFFFFFFF])

    class Misled(Guest):
        def read_memory(self, address: int, size: int) -> bytes:
            if address == STALE:
                return struct.pack("<II", *[next(readings, later)] * 2)[:size]
            return super().read_memory(address, size)

    guest = Misled(paths)
    (paths.folder / KNOWN).write_text(note(STALE, 1), encoding="utf-8")
    go(guest, 0, 0)
    assert guest.place == (0, 0)
    assert guest.moves < 500


def test_a_pointer_that_does_not_stand_still_has_not_arrived(paths: MachinePaths) -> None:
    guest = Guest(paths)
    go(guest, 10, 10)

    def drift(_seconds: float) -> None:
        guest.put((guest.place[0] + 1) % WIDTH, 10)

    for x in range(100, 150):  # at some of these it passes by just when it is looked at
        with pytest.raises(NotClickedError):
            Pointer(guest, drift).move_to((x, 10))


def test_with_a_button_down_the_corners_are_left_alone(paths: MachinePaths) -> None:
    guest = Guest(paths)
    go(guest, 50, 50)
    drag = Pointer(guest, lambda _seconds: None, search=False)
    drag.move_to((90, 60))
    assert guest.place == (90, 60)
    guest.dead = True
    with pytest.raises(NotClickedError, match="does not come to 10,20"):
        drag.move_to((10, 20))
    assert guest.searches == 1


def test_a_pointer_that_moves_on_late_is_brought_back(paths: MachinePaths) -> None:
    """A thing would be dropped where a move that came late has taken it."""
    guest = Guest(paths)
    go(guest, 50, 50)
    late = [(19, 39)]

    def sleep(seconds: float) -> None:
        if seconds == 0.3 and late:
            guest.put(*late.pop())

    drag = Pointer(guest, sleep, search=False)
    drag.hold_at((90, 60), 0.3)
    assert (guest.place, late) == ((90, 60), [])
    late = [(19, 39)] * 9
    with pytest.raises(NotClickedError, match="does not stay at 50,50"):
        drag.hold_at((50, 50), 0.3)


def test_the_place_is_told_only_when_it_is_known(paths: MachinePaths) -> None:
    guest = Guest(paths)
    pointer = Pointer(guest, lambda _seconds: None)
    assert pointer.place() is None
    go(guest, 50, 60)
    assert pointer.place() == (50, 60)


def test_a_drag_can_be_given_up_up_to_the_last_look(paths: MachinePaths) -> None:
    guest = Guest(paths)
    go(guest, 50, 50)
    rested = False

    def sleep(seconds: float) -> None:
        nonlocal rested
        if rested and seconds == 0:
            raise KeyboardInterrupt
        rested = rested or seconds == 0.3

    with pytest.raises(KeyboardInterrupt):
        Pointer(guest, sleep, search=False).hold_at((90, 60), 0.3)


COPIES = (60, 64, 120, 340, 344)  # before and after the right places, and more of them


class Copying(Guest):
    """A program keeps the place too, but hears of a move only while ``hears`` says so."""

    def __init__(self, paths: MachinePaths, hears: Callable[[int], bool]) -> None:
        self.hears = hears  # by the number of the move
        super().__init__(paths)

    def put(self, x: int, y: int) -> None:
        super().put(x, y)
        if self.hears(self.moves):
            for copy in COPIES:
                struct.pack_into("<HH", self.memory, copy, x, y)


def noted(paths: MachinePaths) -> set[int]:
    known = json.loads((paths.folder / KNOWN).read_text("utf-8"))
    return {address for address, _ in known["spots"]}


def test_copies_that_stand_still_do_not_outvote_the_pointer(paths: MachinePaths) -> None:
    """Windows 95 with a control panel sheet in front: 5 of 9 places stood still, for good."""
    quiet = True
    guest = Copying(paths, lambda _move: quiet)
    go(guest, 150, 100)
    assert noted(paths) == {PLACE, WIDE, *COPIES}  # nothing tells them apart
    quiet = False
    for place in ((300, 180), (3, 5), (0, 0), (WIDTH - 1, HEIGHT - 1)):
        go(guest, *place)
        assert guest.place == place
    assert guest.searches == 1
    assert noted(paths) == {PLACE, WIDE}


def test_copies_found_in_the_search_may_stop_right_after_it(paths: MachinePaths) -> None:
    corners = 3 * (2 + WIDTH // SLAM)
    guest = Copying(paths, lambda move: move <= corners + 2)
    go(guest, 150, 100)
    assert guest.place == (150, 100)
    assert guest.searches == 1
    assert noted(paths) == {PLACE, WIDE}


@pytest.mark.parametrize("last", range(60))
def test_a_copy_that_stops_on_the_way_is_left_behind(paths: MachinePaths, last: int) -> None:
    heard = 10**6
    guest = Copying(paths, lambda move: move <= heard)
    go(guest, 20, 20)
    heard = guest.moves + last
    go(guest, 150, 100)
    assert guest.place == (150, 100)
    assert guest.searches == 1


@pytest.mark.parametrize("each", range(2, 12))
def test_a_copy_that_comes_late_each_time_does_no_harm(paths: MachinePaths, each: int) -> None:
    guest = Copying(paths, lambda move: move % each == 0 or not (paths.folder / KNOWN).exists())
    for place in ((20, 20), (150, 100), (151, 100), (151, 101), (0, 0), (WIDTH - 1, 0)):
        go(guest, *place)
        assert guest.place == place
    assert guest.searches == 1


def test_a_first_move_that_gets_lost_sends_nobody_to_the_corners(paths: MachinePaths) -> None:
    """Where the places disagree, or it is there already, the first move is a single one."""
    quiet = True
    guest = Copying(paths, lambda _move: quiet)
    go(guest, 150, 100)
    quiet = False
    guest.put(200, 90)
    for place in ((300, 180), (300, 180)):
        guest.loses = guest.moves + 1  # the next one, and none after it
        go(guest, *place)
        assert guest.place == place
    assert guest.searches == 1


def test_a_copy_that_has_stopped_at_the_very_place_is_not_believed(paths: MachinePaths) -> None:
    """It may be all that is known, if it was noted in another way."""
    guest = Copying(paths, lambda _move: False)
    guest.memory[COPIES[0] : COPIES[0] + 4] = struct.pack("<HH", 40, 50)
    (paths.folder / KNOWN).write_text(note(COPIES[0], 0), encoding="utf-8")
    go(guest, 40, 50)
    assert guest.place == (40, 50)
    assert guest.searches == 1


def test_a_thing_is_dragged_while_the_copies_stand_still(paths: MachinePaths) -> None:
    quiet = True
    guest = Copying(paths, lambda _move: quiet)
    go(guest, 50, 50)
    quiet = False
    Pointer(guest, lambda _seconds: None, search=False).hold_at((90, 60), 0.3)
    assert guest.place == (90, 60)


class Busy(Guest):
    """Reads its mouse at times only. Meanwhile QEMU keeps 4 reports, and adds up the rest."""

    def __init__(self, paths: MachinePaths, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(paths)
        self.clock = 0.0
        self.until = 0.0  # when it reads again
        self.waiting: list[tuple[int, int]] = []
        self.most = 0
        monkeypatch.setattr("wintage.pointer.monotonic", lambda: self.clock)

    def sleep(self, seconds: float) -> None:
        self.clock += seconds
        if self.clock >= self.until:
            reports, self.waiting, self.unread = self.waiting, [], False
            for report in reports:
                super().move_mouse(*report)

    def move_mouse(self, dx: int, dy: int) -> None:
        self.unread = True
        if len(self.waiting) > 4:
            x, y = self.waiting.pop()
            dx, dy = x + dx, y + dy
        self.waiting.append((dx, dy))
        self.most = max(self.most, len(self.waiting))


@pytest.mark.parametrize("busy", [0.5, 2, READ_S - 1])
def test_a_guest_that_is_busy_is_waited_for(
    paths: MachinePaths, monkeypatch: pytest.MonkeyPatch, busy: float
) -> None:
    guest = Busy(paths, monkeypatch)
    Pointer(guest, guest.sleep).move_to((20, 20))
    start, guest.most = guest.clock, 0
    guest.until = start + busy
    Pointer(guest, guest.sleep).move_to((300, 180))
    assert guest.place == (300, 180)
    assert guest.searches == 1  # it is not taken for one that was started anew
    assert guest.most <= AHEAD  # so none are added up: Windows would make a longer way of them
    assert guest.clock < start + busy + 3


def test_a_guest_that_reads_no_mouse_for_long_is_told(
    paths: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    guest = Busy(paths, monkeypatch)
    Pointer(guest, guest.sleep).move_to((20, 20))
    start = guest.clock
    guest.until = start + 100
    with pytest.raises(NotClickedError, match="has not read all of its mouse for 10 s: it is busy"):
        Pointer(guest, guest.sleep).move_to((300, 180))
    assert guest.clock < start + READ_S + 1
    assert noted(paths) == {PLACE, WIDE}  # nothing is forgotten for it
    guest.until = 0
    Pointer(guest, guest.sleep).move_to((300, 180))
    assert (guest.place, guest.searches) == ((300, 180), 1)


def test_a_program_that_holds_the_pointer_is_told_from_a_busy_guest(
    paths: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Held(Busy):
        """A game lets it go to the corners, and then no further than so far."""

        wall = WIDTH

        def put(self, x: int, y: int) -> None:
            super().put(min(x, self.wall), y)

    guest = Held(paths, monkeypatch)
    Pointer(guest, guest.sleep).move_to((20, 20))
    start, guest.wall = guest.clock, 200
    with pytest.raises(NotClickedError, match=r"no mouse pointer: .*or a program holds it"):
        Pointer(guest, guest.sleep).move_to((300, 180))
    assert guest.clock < start + 15
    guest.wall = WIDTH
    guest.hole = 300
    with pytest.raises(NotClickedError, match=r"does not come to 300,180: the guest reads its "):
        Pointer(guest, guest.sleep).move_to((300, 180))
