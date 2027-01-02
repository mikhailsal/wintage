"""TrueType files (``.ttf``): the tables that letters are drawn from, read with care.

Written from the published TrueType specification. A font comes off a disk that we do not
control, so every offset is checked against the end of its table, and whatever is wrong with a
file is a :class:`FontError` that says so.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

NEEDED = ("cmap", "glyf", "head", "hhea", "hmtx", "loca", "maxp")
MAX_TABLES = 64
MAX_TWILIGHT = 4096  # points that a font may keep beside those of the letter
MAX_STACK = 8192
# Bytes of the tables that are taken as a whole for a size, before any work is counted. Real fonts
# have up to 7,400 of distances and 5,000 of a program.
LONGEST = {"cvt ": 1 << 15, "fpgm": 1 << 16, "prep": 1 << 16}
MAX_NAMES = 4096  # real fonts have up to 200: some texts in each of many languages
WINDOWS, UNICODE = 3, 1  # platform and encoding of the tables Windows reads
SYMBOLS = 0
ENGLISH = 0x409  # US English: the names that programs ask for a font by
FULL_NAME = 4
SEGMENTS = 4  # the format of a cmap that Windows 95 and 98 know
SIZES = 256  # the most that hdmx can list: a byte each
HEIGHTS_FOR_ANSI = 1  # of a group in VDMX
ENTRY = struct.Struct(">4sIII")


class FontError(ValueError):
    """The file is not a font that can be drawn."""


class Table:
    """One table: numbers out of it, and never from beyond its end."""

    def __init__(self, tag: str, data: bytes | memoryview) -> None:
        """Take the bytes of a table, or a view of them; its name is for messages."""
        self.tag = tag
        self.data = memoryview(data)  # parts of it are no copies

    def part(self, at: int, length: int) -> memoryview:
        """Return so many bytes."""
        if at < 0 or length < 0 or at + length > len(self.data):
            raise FontError(f"table {self.tag!r} ends too early")
        return self.data[at : at + length]

    def words(self, at: int, count: int) -> tuple[int, ...]:
        """Return unsigned 16-bit numbers."""
        return struct.unpack(f">{count}H", self.part(at, 2 * count))

    def shorts(self, at: int, count: int) -> tuple[int, ...]:
        """Return signed 16-bit numbers."""
        return struct.unpack(f">{count}h", self.part(at, 2 * count))

    def word(self, at: int) -> int:
        """Return one unsigned 16-bit number."""
        return self.words(at, 1)[0]

    def short(self, at: int) -> int:
        """Return one signed 16-bit number."""
        return self.shorts(at, 1)[0]

    def long(self, at: int) -> int:
        """Return one unsigned 32-bit number."""
        return int.from_bytes(self.part(at, 4), "big")


@dataclass(frozen=True)
class Limits:
    """How much memory the font says that its instructions want."""

    twilight: int
    storage: int
    stack: int


class TrueTypeFile:
    """A font: what its tables say, in the units of its design."""

    def __init__(self, data: bytes) -> None:
        """Find the tables and read those that every letter needs."""
        self._tables = _tables(data)
        missing = [tag for tag in NEEDED if tag not in self._tables]
        if missing:
            raise FontError(f"no table {', '.join(missing)}: not a TrueType font")
        for tag, most in LONGEST.items():
            length = len(self._tables[tag].data) if tag in self._tables else 0
            if length > most:
                raise FontError(f"table {tag!r} is too long: {length} bytes")
        head, limits = self._tables["head"], self._tables["maxp"]
        self.em = head.word(18)
        if not self.em:
            raise FontError("its letters have no size")
        self.glyph_count = limits.word(4)
        twilight, storage = limits.words(16, 2)
        if twilight > MAX_TWILIGHT:
            raise FontError(f"it wants {twilight} points beside its letters")
        self.limits = Limits(twilight, storage, min(limits.word(24) + 32, MAX_STACK))
        self._long_offsets = head.short(50) != 0
        self._metrics = self._tables["hhea"].word(34)
        if not self._metrics:
            raise FontError("its letters have no width")
        self._codes, self._is_symbol = self._code_table()
        self.name = self._name()

    def program(self, tag: str) -> bytes:
        """Return the instructions of a table: ``fpgm`` or ``prep``."""
        return bytes(self._tables[tag].data) if tag in self._tables else b""

    def control_values(self) -> tuple[int, ...]:
        """Return the distances that the instructions take from a table."""
        table = self._tables.get("cvt ")
        return table.shorts(0, len(table.data) // 2) if table else ()

    def glyph_of(self, char: str) -> int | None:
        """Return the number of a character's outline, None if the font has none."""
        code, table = ord(char), self._codes
        if self._is_symbol or code > 0xFFFF:  # noqa: PLR2004 - the last one the table can have
            return None
        half = table.word(6) // 2
        ends = table.words(14, half)
        index = next((i for i, end in enumerate(ends) if end >= code), None)
        if index is None:
            return None
        starts, deltas, offsets = (16 + 2 * half * n + 2 * index for n in (1, 2, 3))
        first, offset = table.word(starts), table.word(offsets)
        if code < first:
            return None
        glyph = code if not offset else table.word(offsets + offset + 2 * (code - first))
        if glyph or not offset:
            glyph = (glyph + table.word(deltas)) & 0xFFFF
        return glyph if 0 < glyph < self.glyph_count else None

    def outline(self, glyph: int) -> Table | None:
        """Return the description of an outline, None for an empty one (a space)."""
        offsets = self._tables["loca"]
        if not 0 <= glyph < self.glyph_count:
            raise FontError(f"there is no outline {glyph}")
        if self._long_offsets:
            start, end = offsets.long(4 * glyph), offsets.long(4 * glyph + 4)
        else:
            start, end = (2 * word for word in offsets.words(2 * glyph, 2))
        description = self._tables["glyf"].part(start, end - start)
        return Table("glyf", description) if start < end else None

    def width(self, glyph: int) -> tuple[int, int]:
        """Return the distance to the next letter, and that to the left edge of this one."""
        table, last = self._tables["hmtx"], self._metrics - 1
        if glyph <= last:
            return table.word(4 * glyph), table.short(4 * glyph + 2)
        return table.word(4 * last), table.short(4 * last + 4 + 2 * (glyph - last - 1))

    def width_at(self, glyph: int, size: int) -> int | None:
        """Return the width in pixels that the font lists for a size, if it does."""
        table = self._tables.get("hdmx")
        if table is None:
            return None
        count, length = min(table.word(2), SIZES), table.long(4)
        for index in range(count):
            row = 8 + index * length
            if table.part(row, 1)[0] == size:
                if 2 + glyph >= length:  # the next row, of another size
                    raise FontError(f"table 'hdmx' has no width for outline {glyph}")
                return table.part(row + 2 + glyph, 1)[0]
        return None

    def cell(self, size: int) -> tuple[int, int]:
        """Return how many rows of pixels a line of text has above its baseline, and below it.

        Windows takes them from a list in the font, if that is one for its own character set, or
        else scales what the font gives for all sizes.
        """
        listed = self._listed_cell(size)
        if listed:
            return listed
        if "OS/2" in self._tables:
            above, below = self._tables["OS/2"].words(74, 2)
        else:
            above, below = self._tables["hhea"].short(4), -self._tables["hhea"].short(6)
        scaled = [(2 * units * size + self.em) // (2 * self.em) for units in (above, below)]
        return scaled[0], scaled[1]

    def _listed_cell(self, size: int) -> tuple[int, int] | None:
        table = self._tables.get("VDMX")
        if table is None:
            return None
        ratios = table.word(4)
        for index in range(ratios):
            charset, across, low, high = table.part(6 + 4 * index, 4)
            if charset != HEIGHTS_FOR_ANSI or (across and not low <= across <= high):
                continue  # this one is for pixels that are not square
            group = table.word(6 + 4 * ratios + 2 * index)
            for row in range(table.word(group)):
                height, above, below = table.shorts(group + 4 + 6 * row, 3)
                if height == size:
                    return above, -below
            return None
        return None

    def _code_table(self) -> tuple[Table, bool]:
        """Return the list of characters, and whether they are symbols."""
        table = self._tables["cmap"]
        entries = [4 + 8 * index for index in range(table.word(2))]
        starts = sorted(table.long(entry + 4) for entry in entries)
        for entry in entries:
            platform, encoding = table.words(entry, 2)
            start = table.long(entry + 4)
            if platform != WINDOWS or encoding not in (UNICODE, SYMBOLS):
                continue
            if table.word(start) == SEGMENTS:
                # Some fonts give a length that is too short. So it goes on to the next one.
                end = next((other for other in starts if other > start), len(table.data))
                return Table("cmap", table.part(start, end - start)), encoding == SYMBOLS
        raise FontError("it has no list of characters for Windows")

    def _name(self) -> str:
        table = self._tables.get("name")
        if table is None:
            raise FontError("it has no name")
        count, strings = table.words(2, 2)
        if count > MAX_NAMES:
            raise FontError(f"it says that it has {count} names")
        entries = [table.words(6 + 12 * index, 6) for index in range(count)]
        for entry in sorted(entries, key=lambda entry: entry[2] != ENGLISH):  # else any language
            if entry[0] == WINDOWS and entry[3] == FULL_NAME:
                text = bytes(table.part(strings + entry[5], entry[4]))
                try:
                    name = text.decode("utf-16-be")
                except UnicodeDecodeError:
                    continue
                if name.strip() and name.isprintable():
                    return name.strip()
        raise FontError("it has no name")


def _tables(data: bytes) -> dict[str, Table]:
    head = Table("directory", data)
    if data[:4] not in (b"\0\1\0\0", b"true"):
        raise FontError("not a TrueType font")
    count = head.word(4)
    if count > MAX_TABLES:
        raise FontError(f"it says that it has {count} tables")
    result = {}
    for index in range(count):
        tag, _sum, start, length = ENTRY.unpack(head.part(12 + 16 * index, 16))
        name = tag.decode("latin-1")
        # A table that goes on after the end of the file is an error only once it is read there.
        result[name] = Table(name, head.data[start : start + length])
    return result
