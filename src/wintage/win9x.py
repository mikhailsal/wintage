"""Which window of a running Windows 95 or 98 is active, and what in it has the focus.

Windows itself tells, without anything installed in the guest: its lists of windows are read from
its memory. They are the same for all programs, because 16-bit ones shared them:

- the window records: fixed size, linked by offsets from the start of one heap (``heap``). The
  children of a window hang on it in the order they lie on the screen, the topmost first;
- their titles and the names of their classes: in two small 16-bit segments;
- a queue of messages for each thread, also a 16-bit segment. Only the queue of the thread in front
  has an active window and a focus.

The segments move, their selectors stay; the descriptor table (LDT) says where they are now. The
places are found once in a copy of the whole memory (about 3 s), by things that every Windows has:
the desktop's window is as large as the screen and has no parent, and one of its children has the
class "Progman" and the title "Program Manager". They are kept for the machine, and checked by the
same signs each time they are used.
"""

from __future__ import annotations

import codecs
import contextlib
import json
import re
import struct
import time
from dataclasses import astuple, dataclass
from functools import cached_property
from typing import TYPE_CHECKING, Protocol

from wintage.front import Front, Layer, Window
from wintage.image import Region
from wintage.layouts import is_code
from wintage.pagetables import LinearMemory, UnmappedError
from wintage.qmp import QmpClosedError, QmpError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.machine import Machine
    from wintage.qemu import MachinePaths

    Size = tuple[int, int]
    Corners = tuple[int, int, int, int]  # left, top, and the first ones outside: right, bottom

KNOWN = "windows.json"  # beside the machine's fonts: where in the memory the lists are
SHELL_CLASS, SHELL_TITLE = "Progman", "Program Manager"  # not translated in any language
SHELL_ENTRY = bytes([len(SHELL_CLASS)]) + SHELL_CLASS.encode()
TASKBAR = "Shell_TrayWnd"
SHELL_MENU = "BaseBar"  # the Start menu and what opens out of it
DOS_BOX, MENU = "tty", "menu"
SHARED = 0x80000000  # from here up the memory is the same for every program
PAGE = 0x1000
HEAP_SPAN = 0x400000  # the desktop is not farther than this from the start of the heap
SEGMENT = 0x10000
SELECTOR_INDEX = 0xFFF8
WINDOWS_MAX = 4096  # more in one list means that it changed while it was read
ATTEMPTS = 4  # Windows goes on while its lists are read, and may change them
TURNS, TURN_S = 20, 0.02  # looks at the CPU, and the time between them

RECORD = struct.Struct("<4I8h3H6x3I8xH")
STYLE_VISIBLE, STYLE_DISABLED = 0x10000000, 0x08000000
STYLE_CAPTION = 0x00C00000  # a title bar; a menu or an open list has none
CLASS_ATOM = 6  # in the record of a class
QUEUE_DATA = 0x10  # in the segment of a queue: where in the heap the rest is
QUEUE_WAITING = 6  # there: how many keys and mouse events wait for the program to take them
QUEUE_FOCUS = 0x1C  # there: the window with the focus, then the active one
QUEUE_TAKEN = 0x3C  # there: when the last event that it took had come, in ms
QUEUE_LAYOUT = 0x58  # in the segment: the keyboard layout of the thread
ATOM_NAMED = 0xC000  # smaller atoms are numbers
ANSI = {
    "cp737": "cp1253",
    "cp775": "cp1257",
    "cp852": "cp1250",
    "cp855": "cp1251",
    "cp857": "cp1254",
    "cp862": "cp1255",
    "cp864": "cp1256",
    "cp866": "cp1251",
    "cp869": "cp1253",
}
"""The code page of the windows by that of DOS in the same Windows; cp1252 for the others."""
NUMBERED = {0x8000: MENU, 0x8001: "desktop", 0x8002: "dialog"}

_CONTROL = re.compile(r"\bCR([03])=([0-9a-fA-F]+)")
_LDT = re.compile(r"^LDT=\s*[0-9a-fA-F]+ ([0-9a-fA-F]+) ([0-9a-fA-F]+)", re.MULTILINE)
_PAGING = 0x80000001  # CR0: protected mode with paging


class WindowsUnreadError(ValueError):
    """The windows cannot be read: it is no Windows 95 or 98, or it has not come up yet."""


class TextModeError(WindowsUnreadError):
    """There are no windows on the screen: DOS has all of it."""


class Memory(Protocol):
    """Memory read by linear addresses: the guest's own, or a copy."""

    def read_linear(self, address: int, size: int) -> bytes:
        """Return bytes; QmpError or UnmappedError if there is no memory."""
        ...


class Guest(Memory, Protocol):
    """What it takes to read the windows (:class:`wintage.vm.Vm` has it)."""

    @property
    def machine(self) -> Machine:
        """Its definition."""
        ...

    @property
    def paths(self) -> MachinePaths:
        """The machine's files."""
        ...

    def registers(self) -> str:
        """Return the CPU registers as QEMU prints them."""
        ...

    def whole_memory(self) -> bytes:
        """Return all of the guest's physical memory."""
        ...


def read_front(guest: Guest, size: Size) -> Front:
    """Read the active window and the focus; ``size`` is that of the screen."""
    for known in _load(guest):
        with contextlib.suppress(WindowsUnreadError):
            return _look(guest, known, size)
    found = _locate(guest, size)  # the first time, or the guest has other places now
    front = _look(guest, found, size)
    _save(guest, found)
    return front


@dataclass(frozen=True)
class Inbox:
    """The keys and mouse events that Windows keeps for a program until it takes them."""

    at: int  # linear address

    def look(self, memory: Memory) -> tuple[int, int]:
        """Return how many wait, and the time of the last one taken."""
        raw = _read(memory, self.at, QUEUE_TAKEN + 4)
        (waiting,) = struct.unpack_from("<H", raw, QUEUE_WAITING)
        (taken,) = struct.unpack_from("<I", raw, QUEUE_TAKEN)
        return waiting, taken


def find_inbox(guest: Guest) -> Inbox | None:
    """Find the inbox of the program that listens to the keyboard; None if it is a DOS one, or none.

    A WindowsUnreadError tells that the lists are not where they were last seen. They are not
    looked for here: that takes seconds, too long while a key is down.
    """
    for places in _load(guest):
        for _ in range(ATTEMPTS):
            with contextlib.suppress(WindowsUnreadError):
                return _inbox(_Lists(guest, places), places.heap)
    raise WindowsUnreadError("the windows are not where they were last seen")


def _inbox(lists: _Lists, heap: int) -> Inbox | None:
    tops = list(lists.tops())
    active, focus = lists.in_front(tops)
    if not lists.is_windows(tops):
        raise WindowsUnreadError("the shell's window is not there")
    if not (focus or active):
        return None
    record = lists.record(focus or active)
    return None if lists.kind(record) == DOS_BOX else Inbox(heap + lists.data(record.queue))


@dataclass(frozen=True)
class Places:
    """Where the lists are."""

    heap: int  # linear address
    desktop: int  # offset in the heap
    table: int  # linear address of the descriptor table
    titles: int  # selector
    atoms: int  # selector


@dataclass(frozen=True)
class _Record:
    """A window as it is written in the heap; other windows are offsets there."""

    after: int
    child: int
    parent: int
    owner: int
    corners: Corners
    client: Corners  # without the title, the menu and the frame
    queue: int
    class_: int
    style: int
    title: int

    @classmethod
    def parse(cls, raw: bytes) -> _Record:
        fields = RECORD.unpack(raw)
        after, child, parent, owner = fields[:4]
        queue, class_, style, title = fields[12], fields[14], fields[16], fields[18]
        corners, client = fields[4:8], fields[8:12]
        return cls(after, child, parent, owner, corners, client, queue, class_, style, title)


class _Lists:
    """One reading of the lists. What is read is kept, so it is as if all were read at once."""

    def __init__(self, memory: Memory, places: Places, codepage: str = "cp1252") -> None:
        self._memory = memory
        self._places = places
        self._codepage = codepage
        self._pages: dict[int, bytes] = {}

    def heap(self, offset: int, size: int) -> bytes:
        """Return bytes of the heap."""
        if offset >= HEAP_SPAN:
            raise WindowsUnreadError("a broken link in the list of windows")
        start = self._places.heap + offset
        pages = range(start // PAGE, (start + size - 1) // PAGE + 1)
        data = b"".join(self._page(number) for number in pages)
        return data[start % PAGE :][:size]

    def _page(self, number: int) -> bytes:
        if number not in self._pages:
            self._pages[number] = _read(self._memory, number * PAGE, PAGE)
        return self._pages[number]

    def segment(self, selector: int) -> tuple[int, int]:
        """Return where a segment is, and its size."""
        at = self._places.table + (selector & SELECTOR_INDEX)
        page = self._page(at // PAGE)
        return _descriptor(page[at % PAGE :][:8])

    @cached_property
    def _titles(self) -> bytes:
        return _read(self._memory, *self.segment(self._places.titles))

    @cached_property
    def _atoms(self) -> bytes:
        return _read(self._memory, *self.segment(self._places.atoms))

    def record(self, offset: int) -> _Record:
        """Return the record of a window."""
        return _Record.parse(self.heap(offset, RECORD.size))

    def tops(self) -> Iterator[tuple[int, _Record]]:
        """Return the windows that lie on the desktop, the topmost first."""
        desktop = self.record(self._places.desktop)
        if desktop.after or desktop.parent or desktop.owner or not desktop.child:
            raise WindowsUnreadError("the desktop is not where it was")
        offset = desktop.child
        for _ in range(WINDOWS_MAX):
            record = self.record(offset)
            if record.parent != self._places.desktop:
                raise WindowsUnreadError("a broken link in the list of windows")
            yield offset, record
            offset = record.after
            if not offset:
                return
        raise WindowsUnreadError("the list of windows has no end")

    def title(self, record: _Record) -> str:
        """Return the title of a window."""
        start = record.title
        raw = self._titles[start:].split(b"\0", 1)[0] if start else b""
        return raw.decode(self._codepage, "replace")

    def kind(self, record: _Record) -> str:
        """Return the name of a window's class."""
        (atom,) = struct.unpack("<H", self.heap(record.class_ + CLASS_ATOM, 2))
        if atom < ATOM_NAMED:
            return NUMBERED.get(atom, f"#{atom}")
        return _atom(self._atoms, atom).decode("latin-1")

    def data(self, queue: int) -> int:
        """Return where in the heap the data of a queue are."""
        start, _size = self.segment(queue)
        (data,) = struct.unpack("<H", _read(self._memory, start + QUEUE_DATA, 2))
        return int(data)

    def front(self, queue: int) -> tuple[int, int]:
        """Return the active window and the focus of a queue; 0 for none."""
        focus, active = struct.unpack("<2I", self.heap(self.data(queue) + QUEUE_FOCUS, 8))
        return active, focus

    def in_front(self, tops: list[tuple[int, _Record]]) -> tuple[int, int]:
        """Return the active window and the focus; 0 for none."""
        shown = [record for _, record in tops if record.style & STYLE_VISIBLE]
        rest = [record for _, record in tops]
        queues = dict.fromkeys(record.queue for record in [*shown, *rest] if record.queue)
        return next((front for queue in queues if any(front := self.front(queue))), (0, 0))

    def layout(self, queue: int) -> int | None:
        """Return the keyboard layout of a thread; None if there is something else."""
        start, size = self.segment(queue)
        if size < QUEUE_LAYOUT + 4:
            return None
        (code,) = struct.unpack("<I", _read(self._memory, start + QUEUE_LAYOUT, 4))
        return code if is_code(code) else None

    def is_windows(self, tops: list[tuple[int, _Record]]) -> bool:
        """Tell whether one of the windows is the shell's: then the titles and names are right."""
        return any(
            self.title(record) == SHELL_TITLE and self.kind(record) == SHELL_CLASS
            for _, record in tops
        )


def _look(guest: Guest, places: Places, size: Size) -> Front:
    """Read the front, again if Windows has changed its lists meanwhile."""
    codepage = ANSI.get(codecs.lookup(guest.machine.codepage).name, "cp1252")
    for _ in range(ATTEMPTS - 1):
        with contextlib.suppress(WindowsUnreadError):
            return _front(_Lists(guest, places, codepage), size)
    return _front(_Lists(guest, places, codepage), size)


def _front(lists: _Lists, size: Size) -> Front:
    tops = list(lists.tops())
    if not lists.is_windows(tops):
        raise WindowsUnreadError("the shell's window is not there")
    shown = [(offset, record) for offset, record in tops if record.style & STYLE_VISIBLE]
    active, focus = lists.in_front(tops)
    if active and active not in dict(tops):  # it opened after the list was read
        raise WindowsUnreadError("the active window is not in the list")
    above = True  # only what lies over the active window can be its menu
    layers = []
    front_queue = lists.record(active).queue if active else 0
    for offset, record in shown:
        region = _on_screen(record.corners, size)
        if region is not None:
            opened = above and record.queue == front_queue
            mine = offset == active or (opened and record.style & STYLE_CAPTION != STYLE_CAPTION)
            inside = _on_screen(record.client, size)
            if lists.kind(record) == TASKBAR:
                inside = None  # the letters of the keyboard's language look highlighted there
            layers.append(Layer(region, inside, mine))
        above = above and offset != active
    listens = lists.record(focus or active) if focus or active else None
    in_dos = listens is None or lists.kind(listens) == DOS_BOX
    return Front(
        _window(lists, active, size),
        _window(lists, focus, size),
        tuple(layers),
        # threads may share the focus, and each has a layout: that of the window's own counts
        None if listens is None or in_dos else lists.layout(listens.queue),
        # the menus of the Start button are windows of the taskbar's thread
        any(
            kind == MENU or (kind == SHELL_MENU and record.queue == front_queue)
            for kind, record in ((lists.kind(record), record) for _, record in shown)
        ),
        0 if listens is None else listens.queue,
        active,
    )


def _window(lists: _Lists, offset: int, size: Size) -> Window | None:
    if not offset:
        return None
    record = lists.record(offset)
    kind, title = lists.kind(record), lists.title(record)
    if kind == "Button":  # "&Yes" is drawn with the Y underlined
        title = re.sub("&(.)", r"\1", title)
    region = _on_screen(record.corners, size)
    return Window(kind, title, region, enabled=not record.style & STYLE_DISABLED)


def _on_screen(corners: Corners, size: Size) -> Region | None:
    left, top = max(corners[0], 0), max(corners[1], 0)
    right, bottom = min(corners[2], size[0]), min(corners[3], size[1])
    return Region(left, top, right - left, bottom - top) if right > left and bottom > top else None


@contextlib.contextmanager
def _asking(what: str) -> Iterator[None]:
    """Tell a refusal of QEMU, or a full disk, as unread windows; a lost machine stays that."""
    try:
        yield
    except (QmpClosedError, ConnectionError, TimeoutError):
        raise
    except (QmpError, UnmappedError, OSError) as error:
        raise WindowsUnreadError(f"no {what}: {error}") from error


def _read(memory: Memory, address: int, size: int) -> bytes:
    return _asking(f"memory at {address:#x}")(memory.read_linear)(address, size)


def _descriptor(raw: bytes) -> tuple[int, int]:
    """Return the start and the size of a segment."""
    low, high = struct.unpack("<II", raw)
    limit = low & 0xFFFF | high & 0xF0000
    if not high & 0x8000 or limit >= SEGMENT:  # not present, or not a 16-bit one
        raise WindowsUnreadError("a segment is not there")
    return low >> 16 | (high & 0xFF) << 16 | high & 0xFF000000, limit + 1


def _entry(atom: int) -> int:
    """Return where in its segment the name of an atom is: its length, then its letters."""
    return (atom - ATOM_NAMED) * 4 + 4


def _atom(table: bytes, atom: int) -> bytes:
    at = _entry(atom)
    return table[at + 1 :][: table[at]] if at < len(table) else b""


def _locate(guest: Guest, size: Size) -> Places:
    """Find the lists in a copy of the whole memory."""
    directory, table, count = _tables(guest)
    with _asking("copy of the memory"):
        memory = LinearMemory(guest.whole_memory(), directory)
    segments = list(_segments(memory, table, count))
    for heap, desktop in _desktops(memory, size):
        with contextlib.suppress(WindowsUnreadError):
            lists = _Lists(memory, Places(heap, desktop, table, 0, 0))
            for _, record in lists.tops():
                (atom,) = struct.unpack("<H", lists.heap(record.class_ + CLASS_ATOM, 2))
                titles = _holding(memory, segments, record.title, SHELL_TITLE.encode() + b"\0")
                atoms = _holding(memory, segments, _entry(atom), SHELL_ENTRY) if titles else None
                if titles and atoms:
                    return Places(heap, desktop, table, titles, atoms)
    raise WindowsUnreadError("no windows found: Windows has not come up yet, or is not 95 or 98")


def _tables(guest: Guest) -> tuple[int, int, int]:
    """Return where the page directory and the descriptor table are, and the size of that.

    While a DOS program has its turn the CPU has no table: look again a little later.
    """
    for turn in range(TURNS):
        if turn:
            time.sleep(TURN_S)
        with _asking("CPU registers"):
            dump = guest.registers()
        control = {number: int(value, 16) for number, value in _CONTROL.findall(dump)}
        if control.get("0", 0) & _PAGING != _PAGING:
            break
        ldt = _LDT.search(dump)
        if ldt and int(ldt[1], 16) >= SHARED:
            return control.get("3", 0), int(ldt[1], 16), int(ldt[2], 16) + 1
    raise WindowsUnreadError("this is not Windows 95 or 98")


def _segments(memory: LinearMemory, table: int, size: int) -> Iterator[tuple[int, Size]]:
    for selector in range(0, min(size, SEGMENT) - 7, 8):
        with contextlib.suppress(WindowsUnreadError):
            yield selector, _descriptor(_read(memory, table + selector, 8))


def _holding(
    memory: LinearMemory, segments: list[tuple[int, Size]], offset: int, wanted: bytes
) -> int | None:
    """Return the selector of the segment that has these bytes there."""
    for selector, (start, size) in segments:
        if 0 < offset <= size - len(wanted):
            with contextlib.suppress(UnmappedError):
                if memory.read_linear(start + offset, len(wanted)) == wanted:
                    return selector
    return None


def _desktops(memory: LinearMemory, size: Size) -> Iterator[tuple[int, int]]:
    """Return every heap and window in it that may be the desktop."""
    corners = struct.pack("<8h", 0, 0, *size, 0, 0, *size)
    for place in memory.find(corners):
        address = place - 16
        if address < SHARED:
            continue
        with contextlib.suppress(UnmappedError):
            record = _Record.parse(memory.read_linear(address, RECORD.size))
            if record.after or record.parent or record.owner or not record.child:
                continue
            first = address // PAGE * PAGE
            for heap in range(first, max(first - HEAP_SPAN, SHARED), -PAGE):
                with contextlib.suppress(UnmappedError):
                    parent = memory.read_linear(heap + record.child + 8, 4)
                    if heap + int.from_bytes(parent, "little") == address:
                        yield heap, address - heap


def _load(guest: Guest) -> list[Places]:
    try:
        read = json.loads((guest.paths.fonts.parent / KNOWN).read_text(encoding="utf-8"))
        return [Places(*(int(value) for value in read))]
    except (OSError, ValueError, TypeError):  # none yet, or cut off
        return []


def _save(guest: Guest, places: Places) -> None:
    with contextlib.suppress(OSError):  # it only makes the next look quicker
        path = guest.paths.fonts.parent / KNOWN
        path.write_text(json.dumps(astuple(places)), encoding="utf-8")
