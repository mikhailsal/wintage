"""Windows bitmap fonts (``.fon`` files): the pictures of the letters old Windows draws.

A ``.fon`` file is a 16-bit Windows library ("NE") whose resources are fonts in the FNT 2.0 or
3.0 format: a header, a table of glyph widths and offsets, and one-bit pictures stored column
of bytes by column of bytes. Windows makes the bold face itself: it draws every letter twice,
the second time one pixel to the right.

The files belong to Microsoft, so they are read from the owner's own copy of Windows
(:mod:`wintage.fontfiles`) and never go into git.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

_NE_OFFSET = 0x3C
_RESOURCE_TABLE = 0x24
_FONT_RESOURCE = 0x8008
_VECTOR = 1  # bit 0 of the type: strokes, not pictures
# Header size (where the glyph table starts) and the table's entry, by FNT version.
_TABLES = {0x200: (0x76, "<HH"), 0x300: (0x94, "<HI")}
_OEM = 255
_SEMIBOLD = 600  # weights from here on are bold faces already
# Windows character set -> Python codec.
_CODECS = {
    0: "cp1252",
    161: "cp1253",
    162: "cp1254",
    177: "cp1255",
    178: "cp1256",
    186: "cp1257",
    204: "cp1251",
    238: "cp1250",
}
MAX_SIZE = 255  # pixels, either way; a bigger letter means a damaged file
MIN_HEIGHT = 8  # smaller faces are for page previews: their letters are not legible
MIN_LETTER_INK = 7  # pixels
MIN_LETTER_COLUMNS = 2  # an "l" is any short vertical stroke
STROKE = 2  # pixels: that of a bold letter


@dataclass(frozen=True)
class Glyph:
    """One picture of a font and every character it stands for (Latin and Cyrillic "a").

    A letter may reach out of its cell, as the tail of a slanted "f" does: ``before`` are its
    columns to the left of the cell and ``after`` those to the right. Bitmap fonts have none.
    """

    chars: str
    columns: tuple[int, ...]  # one integer per pixel column; bit 0 is the top row
    before: tuple[int, ...] = ()  # the first one is drawn
    after: tuple[int, ...] = ()  # the last one is
    ink: int = field(init=False)  # how many pixels are drawn
    distinct: bool = field(init=False)  # a letter or digit that no stray stroke looks like

    def __post_init__(self) -> None:
        """Work these out once: reading a screen asks for them all the time."""
        drawn = [column for column in self.picture if column]
        ink = sum(column.bit_count() for column in drawn)
        box = len(set(drawn)) == 1 and len(drawn) > STROKE  # a bold "Ш" may be one: any background
        leaning = len(self.picture) > self.width and sum(drawn).bit_count() == ink  # a slanted "l"
        letter = any(char.isalnum() for char in self.chars)
        object.__setattr__(self, "ink", ink)
        object.__setattr__(
            self,
            "distinct",
            letter
            and ink >= MIN_LETTER_INK
            and len(drawn) >= MIN_LETTER_COLUMNS
            and not (box or leaning),
        )

    @property
    def picture(self) -> tuple[int, ...]:
        """All the columns, with those out of the cell."""
        return (*self.before, *self.columns, *self.after)

    @property
    def width(self) -> int:
        """Pixels from this letter to the next one."""
        return len(self.columns)


@dataclass(frozen=True)
class Font:
    """One face at one size."""

    name: str
    height: int
    ascent: int  # rows above the baseline
    bold: bool
    glyphs: tuple[Glyph, ...]

    @property
    def space(self) -> int:
        """Width of a space, 0 if the font has none."""
        return next((glyph.width for glyph in self.glyphs if " " in glyph.chars), 0)

    def emboldened(self) -> Font:
        """Return the bold face Windows makes of this one."""
        glyphs = []
        for glyph in self.glyphs:
            shifted = (0, *glyph.columns)
            columns = tuple(a | b for a, b in zip((*glyph.columns, 0), shifted, strict=True))
            glyphs.append(Glyph(glyph.chars, columns))
        return Font(self.name, self.height, self.ascent, bold=True, glyphs=tuple(glyphs))


def _resources(data: bytes) -> Iterator[bytes]:
    is_program = data[:2] == b"MZ" and len(data) > _NE_OFFSET + 1
    header = int(struct.unpack_from("<H", data, _NE_OFFSET)[0]) if is_program else 0
    if data[header : header + 2] != b"NE":
        raise ValueError("not a 16-bit Windows font library")
    at = header + int(struct.unpack_from("<H", data, header + _RESOURCE_TABLE)[0])
    shift = int(struct.unpack_from("<H", data, at)[0])
    at += 2
    while True:
        kind, count = struct.unpack_from("<HH", data, at)
        if kind == 0:
            return
        at += 8
        for _ in range(count):
            offset, length = struct.unpack_from("<HH", data, at)
            at += 12
            if kind == _FONT_RESOURCE:
                yield data[offset << shift : (offset + length) << shift]


def _columns(data: bytes, offset: int, width: int, height: int) -> tuple[int, ...]:
    """Turn a glyph (byte columns, top to bottom) into one integer per pixel column."""
    if width > MAX_SIZE or height > MAX_SIZE or offset + (width + 7) // 8 * height > len(data):
        raise ValueError(f"damaged font file: no {width}x{height} letter at byte {offset}")
    result = []
    for x in range(width):
        start, bit = offset + x // 8 * height, 0x80 >> x % 8
        rows = data[start : start + height]
        result.append(sum(1 << y for y, byte in enumerate(rows) if byte & bit))
    return tuple(result)


def _parse_font(data: bytes, oem_codepage: str) -> Font | None:
    """Read one FNT resource; None for a vector or a symbol font, or one without letters."""
    version, kind = struct.unpack_from("<H", data, 0)[0], struct.unpack_from("<H", data, 0x42)[0]
    charset = data[0x55]
    face = int(struct.unpack_from("<I", data, 0x69)[0])
    name = data[face : data.index(0, face)].decode("cp1251", errors="replace")
    # 8514oem.fon claims the Windows character set, but Terminal is always in DOS order.
    codec = oem_codepage if charset == _OEM or name == "Terminal" else _CODECS.get(charset)
    if version not in _TABLES or kind & _VECTOR or codec is None:
        return None
    ascent = int(struct.unpack_from("<H", data, 0x4A)[0])
    weight = int(struct.unpack_from("<H", data, 0x53)[0])
    height = int(struct.unpack_from("<H", data, 0x58)[0])
    first, last = data[0x5F], data[0x60]
    table, entry = _TABLES[version]
    pictures: dict[tuple[int, ...], str] = {}
    for index, code in enumerate(range(first, last + 1)):
        width, offset = struct.unpack_from(entry, data, table + index * struct.calcsize(entry))
        char = bytes([code]).decode(codec, errors="ignore")
        if (
            width and char and char.isprintable() and not "\u2500" <= char <= "\u259f"
        ):  # frames, shades
            columns = _columns(data, offset, width, height)
            pictures[columns] = pictures.get(columns, "") + char
    glyphs = tuple(Glyph(chars, columns) for columns, chars in pictures.items())
    if not any(glyph.distinct for glyph in glyphs):
        return None
    return Font(name, height, ascent, bold=weight >= _SEMIBOLD, glyphs=glyphs)


def parse_fon(data: bytes, oem_codepage: str) -> list[Font]:
    """Read the bitmap fonts of a ``.fon`` file (DOS fonts are in the given code page)."""
    try:
        fonts = [_parse_font(resource, oem_codepage) for resource in _resources(data)]
    except (struct.error, IndexError) as error:
        raise ValueError(f"damaged font file: {error}") from error
    return [font for font in fonts if font is not None and font.height >= MIN_HEIGHT]


def load_fonts(folder: Path, oem_codepage: str) -> list[Font]:
    """Read every ``.fon`` file of a folder, without copies, and add the bold faces."""
    fonts: dict[tuple[Glyph, ...], Font] = {}
    for path in sorted(folder.glob("*.fon")):
        try:
            found = parse_fon(path.read_bytes(), oem_codepage)
        except ValueError as error:
            raise ValueError(f"{path}: {error}") from error
        for font in found:
            fonts.setdefault(font.glyphs, font)
    return [*fonts.values(), *(font.emboldened() for font in fonts.values() if not font.bold)]
