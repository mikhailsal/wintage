"""Whether a program of Windows has taken a combination: a scripted guest and its clock."""

from __future__ import annotations

import contextlib
import struct
from typing import TYPE_CHECKING

import pytest
from guest98 import HEAP, SIZE, TITLES, Drawn, Guest98

from wintage.health import TICKS_PER_DAY
from wintage.keys import BIOS_SHIFT_FLAGS
from wintage.pagetables import UnmappedError
from wintage.qemu import machine_paths
from wintage.uptake import COME_TICKS, SETTLED_TICKS, TAKEN_S, Uptake
from wintage.win9x import Inbox, WindowsUnreadError, find_inbox, read_front

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from wintage.front import Front

BOX = (100, 100, 300, 300)
CTRL_ESC = ("ctrl", "esc")
TICKS = 0x46C


class Typed(Guest98):
    """A guest with a clock; what is planned for a moment happens at that moment."""

    def __init__(self, folder: Path) -> None:
        paths = machine_paths(folder, "m")
        paths.folder.mkdir()
        self.fails = 0  # so many looks at its memory
        super().__init__(paths)
        self.now = 0.0
        self.stands = False  # the guest, and with it its clock
        self.first_tick = 0
        self.read_at = 0.0  # when it reads the keyboard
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

    def swap(self) -> None:
        """Let the second program come to the front."""
        self.bring_up(self.first, 0)
        self.bring_up(self.second, self.other, self.other)

    def end(self) -> None:
        """End the first program: nothing is where its queue was."""
        del self.pages[self.data(self.first) // 0x1000]

    def read_memory(self, address: int, size: int) -> bytes:
        assert address in (TICKS, BIOS_SHIFT_FLAGS)
        ticks = self.first_tick + (0 if self.stands else int(self.now * 18.2))
        return (ticks % TICKS_PER_DAY).to_bytes(4, "little")[:size]

    def read_linear(self, address: int, size: int) -> bytes:
        if self.fails:
            self.fails -= 1
            raise UnmappedError(f"no memory at {address:#x}")
        return super().read_linear(address, size)

    def monitor(self, _command: str) -> str:
        return f"portb[0x0064] = {0x1D if self.now < self.read_at else 0x1C:#x}\r\n"

    def front(self) -> Front:
        return read_front(self, SIZE)


@pytest.fixture
def guest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Typed:
    guest = Typed(tmp_path)
    monkeypatch.setattr("wintage.uptake.time.monotonic", lambda: guest.now)
    return guest


SETTLED_S = SETTLED_TICKS / 18.2
COME_S = COME_TICKS / 18.2


def test_a_key_is_taken_when_none_waits(guest: Typed) -> None:
    uptake = Uptake(guest, CTRL_ESC, guest.sleep)
    guest.at(1, guest.first, 1, 1500)  # something else was taken, a move of the mouse; it waits
    guest.at(3, guest.first, 0, 1700)
    uptake.wait()
    assert uptake.tells
    assert 3 <= guest.now < 3.1


# Value: protects=a combination stays down until the program has it, also where a cursor blinks
# Value: fails_when=the time of the last event alone counts as the key: a timer moves it too
# Value: why_new=no timer went on in the other tests; seam=none; no_claim=other timers of Windows
@pytest.mark.parametrize("quick", [False, True])
def test_a_blinking_cursor_does_not_pass_for_the_key(guest: Typed, *, quick: bool) -> None:
    uptake = Uptake(guest, CTRL_ESC, guest.sleep)
    guest.read_at = 1.5  # the keyboard; until then the cursor blinks twice
    guest.at(0.5, guest.first, 0, 1550)
    guest.at(1, guest.first, 0, 2100)
    if not quick:
        guest.at(1.52, guest.first, 1, 2100)
        guest.at(3, guest.first, 0, 2600)
    uptake.wait()
    assert uptake.tells
    taken = 1.5 + COME_S if quick else 3  # nobody saw it wait, or somebody did
    assert taken - 0.06 <= guest.now < taken + 0.1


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
    guest.first_tick = TICKS_PER_DAY - 1  # midnight comes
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


# Value: protects=ctrl stays down while the other key waits, whatever other programs do
# Value: fails_when=an event of the window that was in front before counts for the one there now
# Value: why_new=only one queue at a time was busy; seam=none; no_claim=how often Windows does so
def test_an_event_of_another_program_does_not_pass_for_the_key(guest: Typed) -> None:
    uptake = Uptake(guest, CTRL_ESC, guest.sleep)
    guest.plan.append((0.1, guest.swap))
    guest.at(0.6, guest.second, 0, 1600)
    uptake.wait()
    uptake.aim()
    start = guest.now
    guest.set(guest.second, 1, 1600)
    guest.at(start + 0.2, guest.first, 0, 1800)  # a timer of the first program
    guest.at(start + 2, guest.second, 0, 1700)
    uptake.wait()
    assert uptake.tells
    assert start + 1.94 <= guest.now < start + 2.1


def test_a_window_that_cannot_be_told_is_not_mistaken_for_the_last_one(guest: Typed) -> None:
    uptake = Uptake(guest, CTRL_ESC, guest.sleep)
    guest.bring_up(guest.first, 0)  # none has the focus
    uptake.aim()
    assert not uptake.tells


@pytest.mark.parametrize("before", [900, 1100])  # its last event: older, newer than the other's
def test_keys_may_go_to_a_window_that_came_up_meanwhile(guest: Typed, before: int) -> None:
    guest.set(guest.second, 0, before)
    uptake = Uptake(guest, CTRL_ESC, guest.sleep)
    guest.plan.append((0.2, guest.swap))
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


@pytest.mark.parametrize("why", ["dos", "nobody", "ctrl-alt-delete", "busy", "ended"])
def test_there_may_be_no_telling(guest: Typed, why: str) -> None:
    keys: tuple[str, ...] = CTRL_ESC
    if why == "dos":
        guest.bring_up(guest.first, guest.add("tty", "DOS", BOX, queue=guest.first))
    elif why == "nobody":
        guest.bring_up(guest.first, 0)
    elif why == "ctrl-alt-delete":
        keys = ("ctrl", "alt", "delete")
    elif why == "busy":
        guest.set(guest.first, 3, 1000)
    else:
        guest.set(guest.first, 1, 1000)
        guest.plan.append((0.1, guest.end))
    copies = guest.copies
    uptake = Uptake(guest, keys, guest.sleep)
    assert not uptake.tells
    before = guest.now
    uptake.wait()
    assert guest.now == before
    assert guest.copies == copies  # to look through all of the memory would take seconds


# Value: protects=the first combination on a machine whose windows were never looked at
# Value: fails_when=without the file of the last look the keys go down unwatched
# Value: why_new=that was the rule before; seam=none; no_claim=how long the search takes
@pytest.mark.parametrize("there", [True, False])
def test_windows_not_known_are_looked_for_before_the_keys(guest: Typed, *, there: bool) -> None:
    (guest.paths.folder / "windows.json").unlink()
    if not there:
        guest.segment(TITLES, 0x80560E40, 0x800)  # no titles: Windows has not come up yet
    copies = guest.copies
    uptake = Uptake(guest, CTRL_ESC, guest.sleep)
    assert (uptake.tells, guest.copies) == (there, copies + 1)
    with pytest.raises(WindowsUnreadError) if not there else contextlib.nullcontext():
        find_inbox(guest)


def test_known_lists_without_the_shell_are_unread(guest: Typed) -> None:
    guest.segment(TITLES, 0x80560E40, 0x800)
    with pytest.raises(WindowsUnreadError, match="last seen"):  # so they are looked for again
        find_inbox(guest)


def test_lists_that_change_while_they_are_read_are_read_again(guest: Typed) -> None:
    guest.fails = 2
    assert find_inbox(guest) == Inbox(guest.data(guest.first))


def test_a_program_that_ends_does_not_break_the_wait(guest: Typed) -> None:
    uptake = Uptake(guest, ("alt", "f4"), guest.sleep)
    guest.plan.append((1, guest.end))
    uptake.wait()
    assert not uptake.tells


def test_an_inbox_is_that_of_the_window_with_the_focus(guest: Typed) -> None:
    drawn = Drawn("Edit", "", BOX, queue=guest.second, parent=guest.note)
    guest.record(0x21000, drawn)
    guest.bring_up(guest.first, guest.note, 0x21000)
    assert find_inbox(guest) == Inbox(guest.data(guest.second))
    guest.bring_up(guest.first, guest.note, 0)
    assert find_inbox(guest) == Inbox(guest.data(guest.first))  # or that of the active one
    guest.set(guest.second, 4, 77)
    assert Inbox(guest.data(guest.second)).look(guest) == (4, 77)
