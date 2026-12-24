"""Whether a program of Windows has taken a combination: a scripted guest and its clock."""

from __future__ import annotations

import struct
from typing import TYPE_CHECKING

import pytest
from guest98 import HEAP, SIZE, TITLES, Drawn, Guest98

from wintage.keys import BIOS_SHIFT_FLAGS
from wintage.qemu import machine_paths
from wintage.uptake import SETTLED_TICKS, TAKEN_S, Uptake
from wintage.win9x import Inbox, find_inbox, read_front

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

BOX = (100, 100, 300, 300)
CTRL_ESC = ("ctrl", "esc")
TICKS = 0x46C


class Typed(Guest98):
    """A guest with a clock; what is planned for a moment happens at that moment."""

    def __init__(self, folder: Path) -> None:
        paths = machine_paths(folder, "m")
        paths.folder.mkdir()
        super().__init__(paths)
        self.now = 0.0
        self.stands = False  # the guest, and with it its clock
        self.plan: list[tuple[float, Callable[[], None]]] = []
        self.first, self.second = self.queue(), self.queue()
        self.note = self.add("Notepad", "a", BOX, queue=self.first)
        self.other = self.add("Notepad", "b", BOX, queue=self.second)
        self.bring_up(self.first, self.note, self.note)
        read_front(self, SIZE)  # so the lists are known
        self.set(self.first, 0, 1000)
        self.set(self.second, 0, 900)

    def data(self, queue: int) -> int:
        return HEAP + 0x8000 + ((queue & ~7) - 0x1000) // 8 * 0x40

    def set(self, queue: int, waiting: int, taken: int) -> None:
        """Let so many events wait, and the last one taken be of this time."""
        self.write(self.data(queue) + 6, struct.pack("<H", waiting))
        self.write(self.data(queue) + 0x3C, struct.pack("<I", taken % (1 << 32)))

    def at(self, moment: float, queue: int, waiting: int, taken: int) -> None:
        self.plan.append((moment, lambda: self.set(queue, waiting, taken)))

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        while self.plan and self.plan[0][0] <= self.now:
            self.plan.pop(0)[1]()

    def read_memory(self, address: int, size: int) -> bytes:
        assert address in (TICKS, BIOS_SHIFT_FLAGS)
        ticks = 0 if self.stands else int(self.now * 18.2)
        return ticks.to_bytes(4, "little")[:size]

    def monitor(self, _command: str) -> str:
        raise AssertionError


@pytest.fixture
def guest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Typed:
    guest = Typed(tmp_path)
    monkeypatch.setattr("wintage.uptake.time.monotonic", lambda: guest.now)
    return guest


SETTLED_S = SETTLED_TICKS / 18.2


def test_a_key_is_taken_when_none_waits(guest: Typed) -> None:
    uptake = Uptake(guest, CTRL_ESC, guest.sleep)
    guest.at(1, guest.first, 1, 1500)  # something else was taken, a move of the mouse; it waits
    guest.at(3, guest.first, 0, 1700)
    uptake.wait()
    assert uptake.tells
    assert 3 <= guest.now < 3.1


def test_the_next_key_has_to_be_taken_too(guest: Typed) -> None:
    """Between the two the queue is empty, and the time is that of the first."""
    uptake = Uptake(guest, CTRL_ESC, guest.sleep)
    guest.at(1, guest.first, 0, 1700)
    uptake.wait()
    guest.at(4, guest.first, 0, 1701)
    uptake.wait()
    assert uptake.tells
    assert 4 <= guest.now < 4.1


def test_windows_gets_time_by_its_own_clock(guest: Typed) -> None:
    uptake = Uptake(guest, CTRL_ESC, guest.sleep)
    uptake.settle()
    assert SETTLED_S - 0.06 <= guest.now < SETTLED_S + 0.1
    guest.stands = True
    before = guest.now
    uptake.settle()
    assert TAKEN_S <= guest.now - before < TAKEN_S + 0.1  # it is not waited for without end


def test_a_key_that_nobody_takes_ends_the_telling(guest: Typed) -> None:
    uptake = Uptake(guest, CTRL_ESC, guest.sleep)
    uptake.wait()
    assert not uptake.tells
    assert TAKEN_S <= guest.now < TAKEN_S + 0.2


def test_what_came_before_does_not_pass_for_the_keys(guest: Typed) -> None:
    guest.set(guest.first, 1, 1000)  # an earlier key
    guest.at(0.5, guest.first, 0, 1100)
    uptake = Uptake(guest, CTRL_ESC, guest.sleep)
    assert guest.now >= 0.5
    guest.at(2, guest.first, 0, 1900)
    uptake.wait()
    assert uptake.tells
    assert guest.now >= 2


def test_keys_may_go_to_a_window_that_came_up_meanwhile(guest: Typed) -> None:
    uptake = Uptake(guest, CTRL_ESC, guest.sleep)

    def come() -> None:
        guest.bring_up(guest.first, 0)
        guest.bring_up(guest.second, guest.other, guest.other)

    guest.plan.append((0.2, come))
    guest.at(2, guest.second, 0, 1800)
    uptake.wait()
    assert uptake.tells
    assert 2 <= guest.now < 2.2


def test_the_time_of_events_begins_anew_after_seven_weeks(guest: Typed) -> None:
    guest.set(guest.first, 0, -5)
    uptake = Uptake(guest, CTRL_ESC, guest.sleep)
    guest.at(1, guest.first, 0, 20)
    uptake.wait()
    assert uptake.tells


@pytest.mark.parametrize("why", ["dos", "nobody", "unknown", "ctrl-alt-delete", "busy", "moved"])
def test_there_may_be_no_telling(guest: Typed, why: str) -> None:
    keys: tuple[str, ...] = CTRL_ESC
    if why == "dos":
        guest.bring_up(guest.first, guest.add("tty", "DOS", BOX, queue=guest.first))
    elif why == "nobody":
        guest.bring_up(guest.first, 0)
    elif why == "unknown":
        (guest.paths.folder / "windows.json").unlink()
    elif why == "ctrl-alt-delete":
        keys = ("ctrl", "alt", "delete")
    elif why == "busy":
        guest.set(guest.first, 3, 1000)
    else:
        guest.segment(TITLES, 0x80560E40, 0x800)  # no titles any more
    copies = guest.copies
    uptake = Uptake(guest, keys, guest.sleep)
    assert not uptake.tells
    before = guest.now
    uptake.wait()
    assert guest.now == before
    assert guest.copies == copies  # to look through all of the memory would take seconds


def test_a_program_that_ends_does_not_break_the_wait(guest: Typed) -> None:
    uptake = Uptake(guest, ("alt", "f4"), guest.sleep)
    page = guest.data(guest.first) // 0x1000

    def end() -> None:
        del guest.pages[page]

    guest.plan.append((1, end))
    uptake.wait()
    assert not uptake.tells


def test_an_inbox_is_that_of_the_window_with_the_focus(guest: Typed) -> None:
    drawn = Drawn("Edit", "", BOX, queue=guest.second, parent=guest.note)
    guest.record(0x21000, drawn)
    guest.bring_up(guest.first, guest.note, 0x21000)
    assert find_inbox(guest) == Inbox(guest.data(guest.second))
    guest.set(guest.second, 4, 77)
    assert Inbox(guest.data(guest.second)).look(guest) == (4, 77)
