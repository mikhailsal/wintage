"""A small bitmap font drawn for the tests, a ``.fon`` file made of it, and painting with it.

Real fonts belong to Microsoft and never go into git, so these letters are our own.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from wintage.fonts import Font, Glyph
from wintage.png import RgbImage

HEIGHT, ASCENT, TOP = 11, 9, 2  # letters take rows 2 to 8, a hot key's underline is row 10
SPACE = 4
Colour = tuple[int, int, int]
BLACK, WHITE, GREY = (0, 0, 0), (248, 248, 248), (120, 120, 120)
PAPER = (184, 184, 184)

# The characters a picture stands for (Latin first, then Cyrillic) and its rows; blank columns
# to the right are a part of the letter: "I" and "l" differ in nothing else.
ART: dict[str, str] = {
    "AА": ".###.. #...#. #...#. #####. #...#. #...#. #...#.",
    "CС": ".###.. #...#. #..... #..... #..... #...#. .###..",
    "HН": "#...#. #...#. #...#. #####. #...#. #...#. #...#.",
    "KК": "#...#. #..#.. #.#... ##.... #.#... #..#.. #...#.",
    "OО": ".###.. #...#. #...#. #...#. #...#. #...#. .###..",
    "PР": "####.. #...#. #...#. ####.. #..... #..... #.....",
    "D": "####.. #...#. #...#. #...#. #...#. #...#. ####..",
    "Y": "#...#. #...#. .#.#.. ..#... ..#... ..#... ..#...",
    "Д": "..##.. .#.#.. .#.#.. .#.#.. .#.#.. #####. #...#.",
    "Ж": "#.#.#. #.#.#. .###.. ..#... .###.. #.#.#. #.#.#.",
    "I": "#.. #.. #.. #.. #.. #.. #..",
    "l": "#. #. #. #. #. #. #.",
    ".": ".. .. .. .. .. .. #.",
}


def _columns(art: str) -> tuple[int, ...]:
    rows = art.split()
    return tuple(
        sum(1 << TOP + y for y, row in enumerate(rows) if row[x] == "#")
        for x in range(len(rows[0]))
    )


def make_font() -> Font:
    glyphs = [Glyph(chars, _columns(art)) for chars, art in ART.items()]
    return Font("Test", HEIGHT, ASCENT, bold=False, glyphs=(*glyphs, Glyph(" ", (0,) * SPACE)))


def slanted(font: Font) -> Font:
    """Return the font leaning to the right: its letters reach out of their cells at both sides."""
    glyphs = []
    for glyph in font.glyphs:
        drawn: dict[int, int] = {}
        for x, column in enumerate(glyph.columns):
            for y in range(font.height):
                if column >> y & 1:
                    at = x + (ASCENT - 1 - y + 1) // 2 - 1
                    drawn[at] = drawn.get(at, 0) | 1 << y
        first, last = min([0, *drawn]), max([glyph.width - 1, *drawn])
        columns = tuple(drawn.get(x, 0) for x in range(first, last + 1))
        end = glyph.width - first
        glyphs.append(Glyph(glyph.chars, columns[-first:end], columns[:-first], columns[end:]))
    return Font("Slanted", font.height, font.ascent, font.bold, tuple(glyphs))


@dataclass
class Canvas:
    """A picture to paint letters on."""

    width: int = 160
    height: int = 40
    paper: Colour = PAPER
    pixels: bytearray = field(init=False)

    def __post_init__(self) -> None:
        self.pixels = bytearray(bytes(self.paper) * (self.width * self.height))

    def dot(self, x: int, y: int, colour: Colour) -> None:
        at = (y * self.width + x) * 3
        self.pixels[at : at + 3] = bytes(colour)

    def box(self, place: tuple[int, int, int, int], colour: Colour) -> None:
        left, top, width, height = place
        for y in range(top, top + height):
            for x in range(left, left + width):
                self.dot(x, y, colour)

    def write(
        self, place: tuple[int, int], text: str, font: Font, colour: Colour = BLACK, hot: int = -1
    ) -> int:
        """Paint a text and return the x after it; ``hot`` is the underlined character."""
        x, top = place
        for index, char in enumerate(text):
            glyph = next(glyph for glyph in font.glyphs if char in glyph.chars)
            for at, column in enumerate(glyph.picture, x - len(glyph.before)):
                inside = x <= at < x + glyph.width
                bits = column | (1 << ASCENT + 1 if index == hot and inside else 0)
                for y in range(font.height):
                    if bits >> y & 1:
                        self.dot(at, top + y, colour)
            x += glyph.width
        return x

    def image(self) -> RgbImage:
        return RgbImage(self.width, self.height, bytes(self.pixels))


def fnt(version: int = 0x200, charset: int = 204, kind: int = 0, name: str = "Test") -> bytes:
    """Return a font resource with the letters above, in code page 1251."""
    header, entry = {0x200: (0x76, "<HH"), 0x300: (0x94, "<HI")}[version]
    first, last = 0x20, 0xFF
    codes = {bytes([code]).decode("cp1251", "replace"): code for code in range(first, last + 1)}
    columns = {codes[char]: glyph.columns for glyph in make_font().glyphs for char in glyph.chars}
    offset = header + (last - first + 2) * struct.calcsize(entry)
    table, pictures = b"", b""
    for code in range(first, last + 1):
        drawn = columns.get(code, ())
        table += struct.pack(entry, len(drawn), offset + len(pictures))
        for start in range(0, len(drawn), 8):
            part = drawn[start : start + 8]
            pictures += bytes(
                sum(0x80 >> x for x, column in enumerate(part) if column >> y & 1)
                for y in range(HEIGHT)
            )
    table += bytes(struct.calcsize(entry))
    data = bytearray(bytes(header) + table + pictures + name.encode() + b"\0")
    struct.pack_into("<H", data, 0x00, version)
    struct.pack_into("<H", data, 0x42, kind)
    struct.pack_into("<H", data, 0x4A, ASCENT)
    struct.pack_into("<H", data, 0x53, 400)
    data[0x55] = charset
    struct.pack_into("<H", data, 0x58, HEIGHT)
    data[0x5F], data[0x60] = first, last
    struct.pack_into("<I", data, 0x69, len(data) - len(name) - 1)
    return bytes(data)


def fon(*resources: bytes) -> bytes:
    """Return a 16-bit Windows library with these font resources."""
    ne, table, shift = 0x40, 0x40, 4
    data = bytearray(0x400)
    data[:2], data[ne : ne + 2] = b"MZ", b"NE"
    struct.pack_into("<H", data, 0x3C, ne)
    struct.pack_into("<H", data, ne + 0x24, table)
    at = ne + table
    struct.pack_into("<HHHI", data, at, shift, 0x8008, len(resources), 0)
    at += 10
    for resource in resources:
        padded = resource + bytes(-len(resource) % (1 << shift))
        struct.pack_into("<HH", data, at, len(data) >> shift, len(padded) >> shift)
        data += padded
        at += 12
    return bytes(data)
