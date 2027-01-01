"""A TrueType font made here: some letters out of straight lines, and what a test adds to it.

Its design has 1000 units for the size, so at the size of 10 pixels 100 units are one pixel.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field, replace

EM = 1000
Contour = tuple[tuple[int, int], ...]
ON = 1  # the outline goes through a point

BOX: Contour = ((100, 0), (100, 700), (500, 700), (500, 0))
HOLE: Contour = ((200, 100), (400, 100), (400, 600), (200, 600))
STEM: Contour = ((100, 0), (100, 700), (200, 700), (200, 0))
FOOT: Contour = ((200, 0), (200, 100), (500, 100), (500, 0))
BAR: Contour = ((0, 600), (0, 700), (500, 700), (500, 600))
DOT: Contour = ((200, 800), (200, 900), (400, 900), (400, 800))


@dataclass(frozen=True)
class Shape:
    """A letter: contours, or a whole description in bytes."""

    contours: tuple[Contour, ...] = ()
    code: bytes = b""
    width: int = 600
    flags: tuple[int, ...] = ()  # of the points, if some pull the outline
    raw: bytes | None = None
    bearing: int | None = None

    def description(self) -> bytes:
        """Return the entry of the table ``glyf``."""
        if self.raw is not None:
            return self.raw
        points = [point for contour in self.contours for point in contour]
        if not points:
            return b""
        ends, count = [], 0
        for contour in self.contours:
            count += len(contour)
            ends.append(count - 1)
        columns, rows = zip(*points, strict=True)
        box = min(columns), min(rows), max(columns), max(rows)
        data = struct.pack(">5h", len(self.contours), *box)
        data += struct.pack(f">{len(ends)}H", *ends)
        data += struct.pack(">H", len(self.code)) + self.code
        data += bytes(self.flags or (ON for _ in points))
        for places in (columns, rows):
            steps = [b - a for a, b in zip((0, *places), places, strict=False)]
            data += struct.pack(f">{len(steps)}h", *steps)
        return data + b"\0" * (-len(data) % 4)

    @property
    def left(self) -> int:
        """Return the left edge, as the table of the widths has it."""
        if self.bearing is not None:
            return self.bearing
        return min((x for contour in self.contours for x, _y in contour), default=0)


def composite(*parts: tuple[int, int, int], code: bytes = b"") -> bytes:
    """Describe a letter that is made of others: their numbers, and how far each is moved."""
    data = struct.pack(">5h", -1, 0, 0, 0, 0)
    for index, (glyph, dx, dy) in enumerate(parts):
        more = 0x20 if index < len(parts) - 1 else 0x100 if code else 0
        data += struct.pack(">HHhh", 0x0003 | more, glyph, dx, dy)
    data += struct.pack(">H", len(code)) + code if code else b""
    return data + b"\0" * (-len(data) % 4)


SHAPES = {
    "missing": Shape((BOX,)),
    " ": Shape(width=400),
    "O": Shape((BOX, HOLE)),
    "L": Shape((STEM, FOOT)),
    "T": Shape((BAR, ((200, 0), (200, 600), (300, 600), (300, 0))), width=500),
    "l": Shape((STEM,), width=300),
}


@dataclass(frozen=True)
class TinyFont:
    """What a font file is made of."""

    shapes: dict[str, Shape] = field(default_factory=lambda: dict(SHAPES))
    name: str = "Tiny"
    programs: dict[str, bytes] = field(default_factory=dict)  # fpgm, prep, and any other table
    twilight: int = 4
    storage: int = 4
    functions: int = 4
    stack: int = 64
    above: int = 800
    below: int = 200
    encoding: int = 1

    def having(self, **shapes: Shape) -> TinyFont:
        """Return a font with other letters in the place of these or beside them."""
        return replace(self, shapes={**self.shapes, **shapes})

    def tables(self) -> dict[str, bytes]:
        """Return the tables of the file."""
        shapes = list(self.shapes.values())
        entries = [shape.description() for shape in shapes]
        offsets = [sum(map(len, entries[:index])) for index in range(len(entries) + 1)]
        limits = (0, 0, 0, 0, 2, self.twilight, self.storage, self.functions, 0, self.stack)
        return {
            "head": struct.pack(">18xH30xhh", EM, 1, 0),
            "maxp": struct.pack(">IH10H6x", 0x10000, len(shapes), *limits),
            "hhea": struct.pack(">4xhh26xH", self.above, -self.below, len(shapes)),
            "hmtx": b"".join(struct.pack(">Hh", shape.width, shape.left) for shape in shapes),
            "OS/2": struct.pack(">74xHH", self.above, self.below),
            "cmap": self._characters(),
            "loca": struct.pack(f">{len(offsets)}I", *offsets),
            "glyf": b"".join(entries),
            "name": _name(self.name),
            **self.programs,
        }

    def _characters(self) -> bytes:
        """Return the list of characters: a segment for each."""
        codes = sorted((ord(char), i) for i, char in enumerate(self.shapes) if len(char) == 1)
        segments = [(code, code, glyph - code & 0xFFFF) for code, glyph in codes]
        segments.append((0xFFFF, 0xFFFF, 1))
        count = len(segments)
        starts, ends, deltas = zip(*segments, strict=True)
        body = struct.pack(f">{count}H", *ends) + b"\0\0"
        body += struct.pack(f">{2 * count}H", *starts, *deltas) + b"\0\0" * count
        head = struct.pack(">7H", 4, 14 + len(body), 0, 2 * count, 0, 0, 0)
        return struct.pack(">4HI", 0, 1, 3, self.encoding, 12) + head + body

    def file(self) -> bytes:
        """Return the whole file."""
        tables = self.tables()
        at = 12 + 16 * len(tables)
        head, body = struct.pack(">IHHHH", 0x10000, len(tables), 0, 0, 0), b""
        for tag, data in tables.items():
            head += struct.pack(">4sIII", tag.encode(), 0, at + len(body), len(data))
            body += data + b"\0" * (-len(data) % 4)
        return head + body


def _name(text: str) -> bytes:
    data = text.encode("utf-16-be")
    return struct.pack(">3H6H", 0, 1, 18, 3, 1, 0x409, 4, len(data), 0) + data
