"""Reading the active window and the focus out of a memory built like that of Windows 98."""

from __future__ import annotations

import dataclasses
import json
import struct
from contextlib import nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from guest98 import (
    ATOMS,
    CAPTION,
    DESKTOP,
    DISABLED,
    HEAP,
    SIZE,
    TABLE,
    TITLES,
    VISIBLE,
    Guest98,
)

from wintage.front import Front, Window
from wintage.image import Region
from wintage.pagetables import LinearMemory, UnmappedError
from wintage.png import RgbImage
from wintage.qemu import machine_paths
from wintage.qmp import QmpClosedError, QmpError
from wintage.throwaway import run_paths
from wintage.vm import Vm
from wintage.win9x import KNOWN, TextModeError, WindowsUnreadError, read_front

if TYPE_CHECKING:
    from wintage.qmp import QmpClient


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


# Value: protects=text is typed in the layout of the window that gets it
# Value: fails_when=the layout of another thread with the same focus is taken, or DOS's is told
# Value: why_new=no other test reads a layout out of the memory; seam=none; no_claim=its change
def test_the_layout_is_that_of_the_window_with_the_focus(guest: Guest98) -> None:
    other, queue = guest.queue(layout=0x04090409), guest.queue(layout=0x04190419)
    box = guest.add("#32770", "Запуск программы", (0, 0, 99, 99), queue=queue)
    edit = guest.add("Edit", "", (1, 1, 9, 9), queue=queue, parent=box)
    guest.add("Progman", "behind", (0, 0, 99, 99), queue=other)
    for one in (other, queue):  # threads that share their input
        guest.bring_up(one, box, edit)
    front = read_front(guest, SIZE)
    assert (front.layout, front.menu, front.thread) == (0x04190419, False, queue)
    assert front.handle == box  # not the control in it: one more dialog of the thread is told
    assert front.lines()[-1] == "keyboard layout: Russian"
    guest.add("#32768", "", (0, 20, 50, 90), queue=queue, style=0)  # hidden
    guest.add("BaseBar", "", (0, 20, 50, 90), queue=other)  # a toolbar of the shell
    assert not read_front(guest, SIZE).menu
    guest.add("#32768", "", (0, 20, 50, 90), queue=queue)
    assert read_front(guest, SIZE).menu
    guest.bring_up(other, box)  # no focus: the window's own thread
    guest.bring_up(queue, box)
    assert read_front(guest, SIZE).layout == 0x04190419
    foreign = guest.add("Edit", "", (1, 1, 9, 9), queue=other, parent=box)
    guest.bring_up(queue, box, foreign)
    guest.bring_up(other, box, foreign)
    front = read_front(guest, SIZE)
    assert (front.layout, front.thread) == (0x04090409, other)


# Value: protects=a change of the layout does not close the Start menu, and lose the letter
# Value: fails_when=only the menus of programs count as open ones
# Value: why_new=seen in a real Windows 98: its class is another; seam=none; no_claim=the change
def test_the_start_menu_is_an_open_menu(guest: Guest98) -> None:
    queue = guest.queue(layout=0x04090409)
    bar = guest.add("Shell_TrayWnd", "", (-2, 540, 802, 602), queue=queue)
    guest.bring_up(queue, bar)
    assert not read_front(guest, SIZE).menu
    guest.add("BaseBar", "", (2, 234, 250, 574), queue=queue)
    assert read_front(guest, SIZE).menu


def test_a_segment_too_short_for_a_layout_has_none(guest: Guest98) -> None:
    queue = guest.queue(layout=0x04090409)
    guest.bring_up(queue, guest.add("Notepad", "", (0, 0, 99, 99), queue=queue))
    start = 0x80700000 + ((queue & ~7) - 0x1000) // 8 * 0x100
    guest.write(TABLE + (queue & ~7), struct.pack("<II", (start & 0xFFFF) << 16 | 0x59, 0x8000F370))
    assert read_front(guest, SIZE).layout is None


@pytest.mark.parametrize(("kind", "layout"), [("tty", 0x04190419), ("Notepad", 0x51480904)])
def test_a_layout_that_is_none_is_not_told(guest: Guest98, kind: str, layout: int) -> None:
    queue = guest.queue(layout=layout)
    guest.bring_up(queue, guest.add(kind, "MS-DOS", (0, 0, 99, 99), queue=queue))
    assert read_front(guest, SIZE).layout is None


def test_a_western_windows_has_western_titles(tmp_path: Path) -> None:
    guest = Guest98(machine_paths(tmp_path, "m"), codepage="cp850")
    queue = guest.queue()
    cafe = guest.add("Notepad", "Café & Bar", (0, 0, 9, 9), queue=queue, style=VISIBLE | DISABLED)
    guest.bring_up(queue, cafe)
    assert read_front(guest, SIZE).lines() == [
        "active window: 'Café & Bar' 0,0,9,9 (Notepad, disabled)"
    ]


def test_a_long_title_is_read_whole_and_told_short(guest: Guest98) -> None:
    queue = guest.queue()
    title = "x" * 260 + " - Notepad"
    guest.bring_up(queue, guest.add("Notepad", title, (0, 0, 9, 9), queue=queue))
    active = read_front(guest, SIZE).active
    assert active is not None
    assert active.title == title
    assert active.describe() == f"'{'x' * 255}...' 0,0,9,9 (Notepad)"


def test_a_codepage_may_have_another_spelling(tmp_path: Path) -> None:
    guest = Guest98(machine_paths(tmp_path, "m"))
    guest.machine = dataclasses.replace(guest.machine, codepage="IBM866")
    notepad(guest)
    assert read_front(guest, SIZE).lines()[0].startswith("active window: 'Блокнот'")


def test_a_caption_of_several_lines_is_told_in_one() -> None:
    assert Window("Button", "Yes\r\nto\tall", None).row() == "-\tButton\tYes to all"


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
    guest.add("#32770", "Find", (120, 420, 200, 480), queue=queue, style=VISIBLE | CAPTION)
    guest.add("Shell_TrayWnd", "", (-2, 540, 802, 602))
    guest.add("tooltip", "", (300, 300, 400, 320), style=0)  # hidden
    guest.bring_up(queue, active)
    front = read_front(guest, SIZE)
    places = {(110, 110): True, (350, 310): True, (780, 500): True, (780, 545): False}
    places |= {(5, 5): False, (90, 200): False, (150, 450): False}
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
    guest.bring_up(queue, guest.shell)  # another window of the same thread
    assert not read_front(guest, SIZE).holds(720, 580, inside=True)


def test_the_topmost_thread_with_an_active_window_answers(guest: Guest98) -> None:
    queues = guest.queue(), guest.queue(), guest.queue()
    lower, upper = (
        guest.add("Notepad", title, (0, 0, 9, 9), queue=queue)
        for title, queue in zip(("lower", "upper"), queues, strict=False)
    )
    hidden = guest.add("Notepad", "hidden", (0, 0, 9, 9), queue=queues[2], style=0)

    def active() -> str:
        window = read_front(guest, SIZE).active
        return window.title if window else ""

    guest.bring_up(queues[2], hidden)
    assert active() == "hidden"  # nothing else has one
    guest.bring_up(queues[0], lower)
    assert active() == "lower"
    guest.bring_up(queues[1], upper)
    assert active() == "upper"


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


def test_an_active_window_that_is_not_in_the_list_is_looked_for_again(
    guest: Guest98, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It opened after the list was read: its record is not there yet."""
    queue, box, _ = notepad(guest)
    guest.bring_up(queue, 0x20F00)
    whole = guest.read_linear
    looks: list[int] = []

    def opening(address: int, size: int) -> bytes:
        if address == HEAP + 0x20000 // 0x1000 * 0x1000:  # the page of the desktop: a new look
            looks.append(address)
            if len(looks) == 2:
                guest.bring_up(queue, box)
        return whole(address, size)

    monkeypatch.setattr(guest, "read_linear", opening)
    active = read_front(guest, SIZE).active
    assert active is not None
    assert active.title == "Блокнот"
    assert len(looks) == 2


def test_a_record_may_lie_on_two_pages(guest: Guest98) -> None:
    queue = guest.queue()
    guest.put_next(0x20FE0)
    guest.bring_up(queue, guest.add("Notepad", "Two pages", (1, 2, 30, 40), queue=queue))
    assert read_front(guest, SIZE).lines() == [
        "active window: 'Two pages' 1,2,29,38 (Notepad)",
    ]


def test_what_only_looks_like_the_desktop_is_passed_over(guest: Guest98) -> None:
    notepad(guest)
    size = struct.pack("<8h", 0, 0, *SIZE, 0, 0, *SIZE)
    decoy = 0x90000000  # mapped last, so it comes first in the physical memory
    guest.write(decoy, struct.pack("<4I", 0, 0x200, 0, 0) + size + bytes(0x40))
    guest.write(decoy + 0x200, struct.pack("<4I", 0x300, 0, 0, 0))
    guest.write(decoy + 0x300, struct.pack("<4I", 0, 0, 0x77, 0))  # a child of another window
    memory = bytes(guest.memory)
    assert memory.find(size) < memory.rfind(size)
    assert read_front(guest, SIZE).active is not None


def test_a_list_without_an_end_is_given_up(guest: Guest98) -> None:
    window = guest.add("Notepad", "", (0, 0, 9, 9))
    read_front(guest, SIZE)
    guest.write(HEAP + window, struct.pack("<I", window))
    with pytest.raises(WindowsUnreadError):
        read_front(guest, SIZE)


def test_a_list_may_be_as_long_as_the_limit(
    guest: Guest98, monkeypatch: pytest.MonkeyPatch
) -> None:
    read_front(guest, SIZE)
    for _ in range(7):  # the shell's window is there already
        guest.add("SomeApp", "x", (0, 0, 9, 9))
    for limit in (8, 7):
        monkeypatch.setattr("wintage.win9x.WINDOWS_MAX", limit)
        with nullcontext() if limit == 8 else pytest.raises(WindowsUnreadError):
            read_front(guest, SIZE, search=False)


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


def test_without_a_search_only_the_known_places_are_read(guest: Guest98) -> None:
    (guest.paths.folder / KNOWN).unlink(missing_ok=True)
    with pytest.raises(WindowsUnreadError, match="last seen"):
        read_front(guest, SIZE, search=False)
    found = read_front(guest, SIZE)
    assert read_front(guest, SIZE, search=False) == found


def test_a_lost_machine_is_not_taken_for_missing_windows(
    guest: Guest98, monkeypatch: pytest.MonkeyPatch
) -> None:
    read_front(guest, SIZE)

    def gone(_address: int, _size: int) -> bytes:
        raise QmpClosedError("gone")

    monkeypatch.setattr(guest, "read_linear", gone)
    with pytest.raises(QmpClosedError):
        read_front(guest, SIZE)


@pytest.mark.parametrize("part", ["whole_memory", "registers"])
def test_a_refusal_of_qemu_is_unread_windows(
    guest: Guest98, monkeypatch: pytest.MonkeyPatch, part: str
) -> None:
    error: Exception = QmpError("cannot save")

    def refuse() -> bytes:
        raise error

    monkeypatch.setattr(guest, part, refuse)
    with pytest.raises(WindowsUnreadError, match="cannot save"):
        read_front(guest, SIZE)
    error = OSError(28, "No space left on device")
    with pytest.raises(WindowsUnreadError, match="No space left"):
        read_front(guest, SIZE)
    error = TimeoutError("silent")
    with pytest.raises(TimeoutError):
        read_front(guest, SIZE)


class GuestQmp:
    """QEMU's side of a guest: it saves memory to files."""

    def __init__(self, guest: Guest98) -> None:
        self.guest = guest

    def execute(self, command: str, arguments: dict[str, object]) -> None:
        address, size = cast("int", arguments["val"]), cast("int", arguments["size"])
        if command == "memsave":
            data = self.guest.read_linear(address, size)
        else:
            assert command == "pmemsave"
            data = self.guest.whole_memory()[address : address + size]
        Path(str(arguments["filename"])).write_bytes(data.ljust(size, b"\0"))

    def hmp(self, command: str) -> str:
        assert command == "info registers"
        return self.guest.registers()


def test_memory_cut_off_by_a_full_disk_is_an_error(guest: Guest98) -> None:
    class Full(GuestQmp):
        def execute(self, command: str, arguments: dict[str, object]) -> None:
            assert command in {"memsave", "pmemsave"}
            Path(str(arguments["filename"])).write_bytes(b"12")

    vm = Vm(guest.machine, guest.paths, cast("QmpClient", Full(guest)))
    for read in (vm.read_linear, vm.read_memory):
        with pytest.raises(QmpError, match="2 of 4 bytes"):
            read(0, 4)


def test_a_machine_reads_its_windows_through_qemu(guest: Guest98) -> None:
    notepad(guest)
    guest.memory[0x449] = 0x12  # the BIOS: a graphics mode
    vm = Vm(guest.machine, guest.paths, cast("QmpClient", GuestQmp(guest)))
    front = vm.front(RgbImage(*SIZE, bytes(SIZE[0] * SIZE[1] * 3)))
    assert front == read_front(guest, SIZE)
    assert front.active is not None


def test_a_text_mode_shows_no_windows_though_the_memory_has_them(guest: Guest98) -> None:
    notepad(guest)
    guest.memory[0x449:0x44C] = bytes([3, 80, 0])
    guest.memory[0x484] = 24
    vm = Vm(guest.machine, guest.paths, cast("QmpClient", GuestQmp(guest)))
    with pytest.raises(TextModeError, match="text mode"):
        vm.front(RgbImage(720, 400, bytes(720 * 400 * 3)))
    assert vm.front(RgbImage(*SIZE, bytes(SIZE[0] * SIZE[1] * 3))).active is not None


def test_pages_of_both_sizes_are_followed() -> None:
    memory = bytearray(0x800000 + 0x3000)
    memory[0x1000:0x1008] = struct.pack("<II", 0x400000 | 0x81, 0x2000 | 1)
    memory[0x2000:0x2008] = struct.pack("<II", 0x802000 | 1, 0x801000 | 1)
    memory[0x400000 + 0x12345 : 0x400000 + 0x1234A] = b"large"
    memory[0x802FFE:0x803000], memory[0x801000:0x801003] = b"sm", b"all"
    linear = LinearMemory(bytes(memory), 0x1000)
    assert linear.read_linear(0x12345, 5) == b"large"
    assert linear.read_linear(0x400FFE, 5) == b"small"
    memory[0x400000 + 0x54321 : 0x400000 + 0x54326] = b"large"
    memory[0x2008:0x200C] = struct.pack("<I", 0x801000 | 1)  # one page at two addresses
    linear = LinearMemory(bytes(memory), 0x1000)
    assert list(linear.find(b"large")) == [0x12345, 0x54321]
    assert list(linear.find(b"all")) == [0x401000, 0x402000]
    assert list(linear.find(b"small")) == [0x400FFE]  # on two pages that lie apart
    memory[0x801FFE:0x802001] = b"not"  # these two lie together, but are 0x401 and 0x400
    assert list(LinearMemory(bytes(memory), 0x1000).find(b"not")) == []
    for nowhere in (0x403000, 0x900000):
        with pytest.raises(UnmappedError):
            linear.read_linear(nowhere, 1)
