"""A copy of the guest's physical memory, read by the addresses its programs use.

An x86 processor maps linear addresses to physical ones by pages of 4 KB, through a directory and
the tables it names (32-bit paging, without PAE: Windows 9x has no other).
"""

from __future__ import annotations

import struct
from functools import cached_property
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

PAGE = 0x1000
BIG_PAGE = 0x400000
ENTRIES = 1024
PRESENT, BIG = 0x1, 0x80


class UnmappedError(ValueError):
    """There is no memory at a linear address."""


class LinearMemory:
    """Physical memory seen through a page directory."""

    def __init__(self, memory: bytes, directory: int) -> None:
        """Take a copy of the memory and the physical address of the directory (CR3)."""
        self._memory = memory
        self._directory = self._table(directory)

    def _table(self, address: int) -> tuple[int, ...]:
        start = address // PAGE * PAGE
        if start + PAGE > len(self._memory):
            return (0,) * ENTRIES
        return struct.unpack_from(f"<{ENTRIES}I", self._memory, start)

    @cached_property
    def _pages(self) -> dict[int, int]:
        """The number of the physical page for that of each linear one."""
        pages: dict[int, int] = {}
        for high, entry in enumerate(self._directory):
            first = high * ENTRIES
            if not entry & PRESENT:
                continue
            if entry & BIG:
                frame = entry // BIG_PAGE * ENTRIES
                pages.update((first + low, frame + low) for low in range(ENTRIES))
                continue
            for low, page in enumerate(self._table(entry)):
                if page & PRESENT:
                    pages[first + low] = page // PAGE
        return pages

    @cached_property
    def _linear(self) -> dict[int, list[int]]:
        """The numbers of the linear pages for that of each physical one."""
        linear: dict[int, list[int]] = {}
        for number, frame in self._pages.items():
            linear.setdefault(frame, []).append(number)
        return linear

    def read_linear(self, address: int, size: int) -> bytes:
        """Return bytes at a linear address."""
        parts = []
        while size > 0:
            frame, offset = self._pages.get(address // PAGE), address % PAGE
            count = min(size, PAGE - offset)
            start = (frame or 0) * PAGE + offset
            part = b"" if frame is None else self._memory[start : start + count]
            if len(part) != count:
                raise UnmappedError(f"no memory at {address:#x}")
            parts.append(part)
            address, size = address + count, size - count
        return b"".join(parts)

    def find(self, wanted: bytes) -> Iterator[int]:
        """Return the linear addresses of some bytes, no more than a page of them."""
        at = self._memory.find(wanted)
        while at >= 0:
            if at % PAGE + len(wanted) <= PAGE:
                for number in self._linear.get(at // PAGE, []):
                    yield number * PAGE + at % PAGE
            at = self._memory.find(wanted, at + 1)
        yield from self._across(wanted)

    def _across(self, wanted: bytes) -> Iterator[int]:
        """Return the addresses of bytes that go on in the next page: it may lie anywhere."""
        rest = len(wanted) - 1
        for number, frame in self._pages.items():
            following = self._pages.get(number + 1)
            if following is None:
                continue
            end, start = (frame + 1) * PAGE, following * PAGE
            seam = self._memory[end - rest : end] + self._memory[start : start + rest]
            at = seam.find(wanted)
            if at >= 0:
                yield (number + 1) * PAGE - rest + at
