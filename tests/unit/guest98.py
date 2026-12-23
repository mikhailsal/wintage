"""A guest whose memory holds the window lists of a Windows 98, built for the tests.

Only the fields that are read are filled in. Pages lie in the physical memory in the reverse order
of their addresses, as nothing there is in order in a real one either.
"""

from __future__ import annotations

import dataclasses
import struct
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict, Unpack

from wintage.machine import load_machine
from wintage.qmp import QmpError

if TYPE_CHECKING:
    from wintage.qemu import MachinePaths

REPO_MACHINES = Path(__file__).resolve().parents[2] / "machines"
PAGE = 0x1000
DIRECTORY = 0x1000
HEAP, TABLE = 0x82166000, 0x80003000
DESKTOP = 0x2050C
TITLES, ATOMS = 0x2060, 0x2058  # selectors
SIZE = (800, 600)
VISIBLE, DISABLED, CAPTION = 0x10000000, 0x08000000, 0x00C00000
Corners = tuple[int, int, int, int]


class Rest(TypedDict, total=False):
    """What a window may have besides its kind, title and place."""

    queue: int
    parent: int
    style: int
    client: Corners


@dataclasses.dataclass(frozen=True)
class Drawn:
    """A window; without a client area of its own it is all client area."""

    kind: str
    title: str
    corners: Corners
    queue: int = 0
    parent: int = DESKTOP
    style: int = VISIBLE
    client: Corners | None = None


class Guest98:
    """The desktop with the shell's window; ``add`` puts more windows on top of what is there."""

    def __init__(self, paths: MachinePaths, codepage: str = "cp866") -> None:
        base = load_machine(REPO_MACHINES, "bios-only")
        self.machine = dataclasses.replace(base, name="m", codepage=codepage)
        self.paths = paths
        self.ansi = {"cp866": "cp1251"}.get(codepage, "cp1252")
        self.memory = bytearray(0x100000)
        self.pages: dict[int, int] = {}
        self.copies = 0  # of the whole memory
        self.reads = 0
        self.paging = True
        self.dos_turns = 0  # so many looks at the CPU find a DOS program at work
        self._free = len(self.memory)
        self._next = {"window": 0x20600, "class": 0x21A0, "title": 4, "atom": 0xC010}
        self._classes: dict[str, int] = {}
        self._queues = 0
        self.segment(TITLES, 0x80560E40, 0x800)
        self.segment(ATOMS, 0x80555AE0, 0xA00)
        self.record(DESKTOP, Drawn("desktop", "", (0, 0, *SIZE), parent=0))
        self.shell = self.add("Progman", "Program Manager", (0, 0, *SIZE))

    # the memory

    def put_next(self, at: int) -> None:
        """Choose where in the heap the next window is written."""
        self._next["window"] = at

    def write(self, address: int, data: bytes) -> None:
        """Write at a linear address, and map the pages it needs."""
        for at, byte in enumerate(data, address):
            page = at // PAGE
            if page not in self.pages:
                self._map(page)
            self.memory[self.pages[page] * PAGE + at % PAGE] = byte

    def _map(self, page: int) -> None:
        entry = DIRECTORY + page // 1024 * 4
        table = int.from_bytes(self.memory[entry : entry + 4], "little") // PAGE * PAGE
        if not table:
            table = self._page()
            self.memory[entry : entry + 4] = struct.pack("<I", table | 1)
        self.pages[page] = self._page() // PAGE
        at = table + page % 1024 * 4
        self.memory[at : at + 4] = struct.pack("<I", self.pages[page] * PAGE | 1)

    def _page(self) -> int:
        self._free -= PAGE
        return self._free

    def registers(self) -> str:
        """Return what QEMU says of the registers that matter."""
        cr0 = "80000013" if self.paging else "00000010"
        self.dos_turns -= 1
        ldt = "0000 00000000 00000000" if self.dos_turns >= 0 else f"00b8 {TABLE:08x} 00002fff"
        return (
            f"LDT={ldt} 00008200 DPL=0 LDT\n"
            f"CR0={cr0} CR2=00000000 CR3={DIRECTORY:08x} CR4=00000000\n"
        )

    def read_linear(self, address: int, size: int) -> bytes:
        """Return bytes at a linear address."""
        self.reads += 1
        parts = []
        for at in range(address, address + size):
            if at // PAGE not in self.pages:
                raise QmpError(f"Invalid addr {at:#x}")
            parts.append(self.memory[self.pages[at // PAGE] * PAGE + at % PAGE])
        return bytes(parts)

    def whole_memory(self) -> bytes:
        """Return the physical memory."""
        self.copies += 1
        return bytes(self.memory)

    # what Windows keeps in it

    def segment(self, selector: int, start: int, size: int) -> None:
        """Describe a 16-bit segment, and fill it with zeros."""
        low = (start & 0xFFFF) << 16 | size - 1
        high = start & 0xFF000000 | start >> 16 & 0xFF | 0xF300
        self.write(TABLE + selector, struct.pack("<II", low, high))
        self.write(start, bytes(size))

    def queue(self, active: int = 0, focus: int = 0, layout: int = 0) -> int:
        """Make the queue of a thread; return its selector."""
        self._queues += 1
        selector, data = 0x1000 + self._queues * 8, 0x8000 + self._queues * 0x40
        self.segment(selector, 0x80700000 + self._queues * 0x100, 0x80)
        self.write(0x80700000 + self._queues * 0x100 + 0x10, struct.pack("<H", data))
        self.write(0x80700000 + self._queues * 0x100 + 0x58, struct.pack("<I", layout))
        self.write(HEAP + data + 0x1C, struct.pack("<2I", focus, active))
        return selector | 7

    def bring_up(self, queue: int, active: int, focus: int = 0) -> None:
        """Let this queue have the active window."""
        data = 0x8000 + ((queue & ~7) - 0x1000) // 8 * 0x40
        self.write(HEAP + data + 0x1C, struct.pack("<2I", focus, active))

    def class_(self, name: str) -> int:
        """Return the record of a window class; ``#32770`` is a numbered one."""
        if name not in self._classes:
            at, self._next["class"] = self._next["class"], self._next["class"] + 0x10
            if name.startswith("#"):
                atom = int(name[1:])
            else:
                atom = self._next["atom"]
                self._next["atom"] += (len(name) + 9) // 4
                entry = bytes(4) + bytes([len(name)]) + name.encode() + b"\0"
                self.write(0x80555AE0 + (atom - 0xC000) * 4, entry)
            self.write(HEAP + at, struct.pack("<6xH", atom))
            self._classes[name] = at
        return self._classes[name]

    def record(self, at: int, window: Drawn, after: int = 0) -> None:
        """Write the record of a window."""
        name = 0
        if window.title:
            name, raw = self._next["title"], window.title.encode(self.ansi) + b"\0"
            self.write(0x80560E40 + name, raw)
            self._next["title"] += len(raw)
        links = struct.pack("<4I", after, 0, window.parent, 0)
        places = struct.pack("<8h", *window.corners, *(window.client or window.corners))
        looks = window.queue, 0, self.class_(window.kind), 0, window.style, 0, name
        self.write(HEAP + at, links + places + struct.pack("<3H6x3I8xH", *looks))

    def add(self, kind: str, title: str, corners: Corners, **rest: Unpack[Rest]) -> int:
        """Put a window on top of the others of its parent; return its place in the heap."""
        window = Drawn(kind, title, corners, **rest)
        if not window.queue:
            window = dataclasses.replace(window, queue=self.queue())
        at = self._next["window"]
        self._next["window"] += 0x60
        first = HEAP + window.parent + 4
        (after,) = struct.unpack("<I", self.read_linear(first, 4))
        self.record(at, window, after)
        self.write(first, struct.pack("<I", at))
        return at
