"""Reading the active window and the focus out of a memory built like that of Windows 98."""

from __future__ import annotations

import json
import struct
from typing import TYPE_CHECKING

import pytest
from guest98 import ATOMS, DESKTOP, DISABLED, HEAP, SIZE, TITLES, VISIBLE, Guest98

from wintage.image import Region
from wintage.pagetables import LinearMemory, UnmappedError
from wintage.qemu import machine_paths
from wintage.qmp import QmpClosedError
from wintage.throwaway import run_paths
from wintage.win9x import KNOWN, Front, Window, WindowsUnreadError, read_front

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def guest(tmp_path: Path) -> Guest98:
    """Return a guest with Notepad under a message box of its own, and the taskbar over all."""
    paths = machine_paths(tmp_path, "m")
    paths.folder.mkdir(parents=True)
    return Guest98(paths)


def notepad(guest: Guest98) -> tuple[int, int, int]:
    """Open Notepad and its question; return the queue, the question and its first button."""
    queue = guest.queue()
    guest.add("Notepad", "Безымянный - Блокнот", (100, 100, 700, 500), queue=queue)
    box = guest.add("#32770", "Блокнот", (200, 200, 500, 300), queue=queue)
    yes = guest.add("Button", "&Да", (210, 260, 300, 290), queue=queue, parent=box)
    guest.bring_up(queue, box, yes)
    return queue, box, yes


def test_the_active_window_and_the_focus_are_told_by_their_titles(guest: Guest98) -> None:
    notepad(guest)
    front = read_front(guest, SIZE)
    assert front.active == Window("dialog", "Блокнот", Region(200, 200, 300, 100))
    assert front.focus == Window("Button", "Да", Region(210, 260, 90, 30))
    assert front.lines() == [
        "active window: 'Блокнот' 200,200,300,100 (dialog)",
        "focus: 'Да' 210,260,90,30 (Button)",
    ]


def test_a_western_windows_has_western_titles(tmp_path: Path) -> None:
    guest = Guest98(machine_paths(tmp_path, "m"), codepage="cp850")
    queue = guest.queue()
    cafe = guest.add("Notepad", "Café & Bar", (0, 0, 9, 9), queue=queue, style=VISIBLE | DISABLED)
    guest.bring_up(queue, cafe)
    assert read_front(guest, SIZE).lines() == [
        "active window: 'Café & Bar' 0,0,9,9 (Notepad, disabled)"
    ]


def test_no_window_may_be_active_for_a_moment(guest: Guest98) -> None:
    front = read_front(guest, SIZE)
    assert front == Front(None, None, front.layers)
    assert front.lines() == ["active window: none"]
    assert not front.holds(5, 5)


# Value: protects=clicks and `--active` go to what is seen of the active window
# Value: fails_when=the order, the owner of a menu, or a window over the active one is ignored
# Value: why_new=no other test has windows that overlap; seam=none; no_claim=odd window shapes
def test_only_what_shows_of_the_active_window_is_its(guest: Guest98) -> None:
    queue = guest.queue()
    guest.add("Notepad", "older", (0, 0, 50, 50), queue=queue)  # the same program, behind
    active = guest.add(
        "Notepad", "", (100, 100, 700, 500), queue=queue, client=(104, 140, 696, 496)
    )
    guest.add("#32768", "", (650, 450, 790, 550), queue=queue)  # its menu, reaching out of it
    guest.add("Shell_TrayWnd", "", (-2, 540, 802, 602))
    guest.add("tooltip", "", (300, 300, 400, 320), style=0)  # hidden
    guest.bring_up(queue, active)
    front = read_front(guest, SIZE)
    places = {(110, 110): True, (350, 310): True, (780, 500): True, (780, 545): False}
    places |= {(5, 5): False, (90, 200): False}
    assert {place: front.holds(*place) for place in places} == places
    assert not front.holds(110, 110, inside=True)  # the title bar
    assert front.holds(110, 200, inside=True)
    assert front.layers[0].region == Region(0, 540, 800, 60)


def test_nothing_on_the_taskbar_is_a_line_of_a_list(guest: Guest98) -> None:
    queue = guest.queue()
    bar = guest.add("Shell_TrayWnd", "", (-2, 540, 802, 602), queue=queue)
    guest.add("BaseBar", "", (2, 234, 250, 574), queue=queue, client=(4, 236, 248, 572))
    guest.bring_up(queue, bar)
    front = read_front(guest, SIZE)
    assert front.holds(720, 580)
    assert not front.holds(720, 580, inside=True)
    assert front.holds(100, 550, inside=True)  # its Start menu


def test_a_minimised_window_is_not_on_the_screen(guest: Guest98) -> None:
    queue = guest.queue()
    guest.bring_up(queue, guest.add("tty", "DOS", (3000, 3000, 3160, 3024), queue=queue))
    front = read_front(guest, SIZE)
    assert front.lines() == ["active window: 'DOS' not on the screen (tty)"]
    assert front.active is not None
    assert front.active.row() == "-\ttty\tDOS"


def test_the_places_are_looked_for_once_for_all_runs(guest: Guest98) -> None:
    base = guest.paths
    guest.paths = run_paths(base, "one")
    first = read_front(guest, SIZE)
    guest.paths = run_paths(base, "two")
    assert read_front(guest, SIZE) == first
    assert guest.copies == 1
    assert (base.folder / KNOWN).is_file()


@pytest.mark.parametrize("old", ["[1, 2, 3, 4, 5]", "[1", "{}", '["a", 2, 3, 4, 5]', "swapped"])
def test_places_that_are_wrong_now_are_looked_for_again(guest: Guest98, old: str) -> None:
    if old == "swapped":  # another start gave the segments other selectors
        read_front(guest, SIZE)
        known = json.loads((guest.paths.folder / KNOWN).read_text())
        assert known[3:] == [TITLES, ATOMS]
        old = json.dumps([*known[:3], ATOMS, TITLES])
        guest.copies = 0
    (guest.paths.folder / KNOWN).write_text(old)
    notepad(guest)
    assert read_front(guest, SIZE).active is not None
    assert guest.copies == 1
    read_front(guest, SIZE)
    assert guest.copies == 1


def test_a_list_that_changes_while_it_is_read_is_read_again(
    guest: Guest98, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, box, _ = notepad(guest)
    read_front(guest, SIZE)
    whole = guest.read_linear
    broken = [True, True]

    def changing(address: int, size: int) -> bytes:
        data = whole(address, size)
        at = HEAP + box + 8 - address  # the parent of the topmost window
        if broken and 0 <= at < size:
            broken.pop()
            return data[:at] + struct.pack("<I", DESKTOP + 4) + data[at + 4 :]
        return data

    monkeypatch.setattr(guest, "read_linear", changing)
    assert read_front(guest, SIZE).active is not None
    assert (broken, guest.copies) == ([], 1)


def test_a_list_without_an_end_is_given_up(guest: Guest98) -> None:
    window = guest.add("Notepad", "", (0, 0, 9, 9))
    read_front(guest, SIZE)
    guest.write(HEAP + window, struct.pack("<I", window))
    with pytest.raises(WindowsUnreadError):
        read_front(guest, SIZE)


def test_what_is_not_windows_costs_no_copy_of_the_memory(guest: Guest98) -> None:
    guest.paging = False
    with pytest.raises(WindowsUnreadError, match="not Windows 95 or 98"):
        read_front(guest, SIZE)
    assert guest.copies == 0


def test_a_busy_dos_program_does_not_hide_windows(
    guest: Guest98, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("wintage.win9x.TURN_S", 0)
    notepad(guest)
    guest.dos_turns = 3
    assert read_front(guest, SIZE).active is not None
    guest.dos_turns = 1000
    (guest.paths.folder / KNOWN).unlink()
    with pytest.raises(WindowsUnreadError, match="not Windows 95 or 98"):
        read_front(guest, SIZE)


def test_windows_without_its_shell_has_not_come_up(guest: Guest98) -> None:
    guest.write(HEAP + DESKTOP + 4, struct.pack("<I", 0))
    with pytest.raises(WindowsUnreadError, match="not come up yet"):
        read_front(guest, SIZE)
    assert not (guest.paths.folder / KNOWN).exists()


def test_a_lost_machine_is_not_taken_for_missing_windows(
    guest: Guest98, monkeypatch: pytest.MonkeyPatch
) -> None:
    read_front(guest, SIZE)

    def gone(_address: int, _size: int) -> bytes:
        raise QmpClosedError("gone")

    monkeypatch.setattr(guest, "read_linear", gone)
    with pytest.raises(QmpClosedError):
        read_front(guest, SIZE)


def test_pages_of_both_sizes_are_followed() -> None:
    memory = bytearray(0x800000 + 0x3000)
    memory[0x1000:0x1008] = struct.pack("<II", 0x400000 | 0x81, 0x2000 | 1)
    memory[0x2000:0x2008] = struct.pack("<II", 0x802000 | 1, 0x801000 | 1)
    memory[0x400000 + 0x12345 : 0x400000 + 0x1234A] = b"large"
    memory[0x802FFE:0x803000], memory[0x801000:0x801003] = b"sm", b"all"
    linear = LinearMemory(bytes(memory), 0x1000)
    assert linear.read_linear(0x12345, 5) == b"large"
    assert linear.read_linear(0x400FFE, 5) == b"small"
    assert list(linear.find(b"large")) == [0x12345]
    for nowhere in (0x402000, 0x900000):
        with pytest.raises(UnmappedError):
            linear.read_linear(nowhere, 1)
