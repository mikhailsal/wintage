"""Text-mode screens (BIOS, DOS, setup programs) decoded from the guest's video memory.

In the PC text modes the screen is an array of two-byte cells, character then attribute,
at 0xB8000 (colour modes) or 0xB0000 (monochrome). The BIOS data area at 0x400 records the
mode, the columns and rows, the page on screen and the cursor. Reading memory needs no help
from the guest: it works in any text-mode program, also one that took the Print Screen key.

Caveat: a graphical driver (Windows) switches modes without updating the BIOS data area,
which may then still claim a text mode. The screenshot's size tells the truth in that case
(QEMU draws the 80x25 text mode as 720x400 pixels): see :meth:`VideoState.draws`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from wintage.matching import spans

if TYPE_CHECKING:
    from collections.abc import Iterator

BIOS_DATA_AREA = 0x400
BIOS_DATA_AREA_SIZE = 0x100

# Offsets inside the BIOS data area.
_MODE = 0x49  # byte: current video mode
_COLUMNS = 0x4A  # word: characters per row
_PAGE_OFFSET = 0x4E  # word: start of the page on screen, in bytes from the buffer's start
_CURSORS = 0x50  # 8 x (column byte, row byte), one per page
_ACTIVE_PAGE = 0x62  # byte
_ROWS_MINUS_ONE = 0x84  # byte: EGA and later; 0 on older adapters, which always have 25

COLOR_TEXT_BUFFER = 0xB8000
MONO_TEXT_BUFFER = 0xB0000
_TEXT_MODES = {
    0: COLOR_TEXT_BUFFER,  # 40x25, grey
    1: COLOR_TEXT_BUFFER,  # 40x25
    2: COLOR_TEXT_BUFFER,  # 80x25, grey
    3: COLOR_TEXT_BUFFER,  # 80x25, the usual one
    7: MONO_TEXT_BUFFER,  # 80x25, monochrome adapter
}
NARROW_COLUMNS = 40  # so few are drawn twice as wide

# The PC shows pictures for bytes 0x00-0x1F and 0x7F; codecs return control characters there.
_LOW_GLYPHS = " ☺☻♥♦♣♠•◘○◙♂♀♪♫☼►◄↕‼¶§▬↨↑↓→←∟↔▲▼"
_GLYPH_TABLE = dict(enumerate(_LOW_GLYPHS)) | {0x7F: "⌂"}


@dataclass(frozen=True)
class VideoState:
    """What the BIOS data area says about the screen."""

    mode: int
    columns: int
    rows: int
    page_offset: int
    cursor_row: int
    cursor_column: int

    @property
    def buffer_address(self) -> int | None:
        """Physical address of the page on screen, or None in a graphics mode."""
        base = _TEXT_MODES.get(self.mode)
        return None if base is None else base + self.page_offset

    @property
    def buffer_size(self) -> int:
        """Bytes in one page: two per cell."""
        return self.columns * self.rows * 2

    def draws(self, width: int, height: int) -> bool:
        """Tell whether QEMU draws this text mode in so many pixels.

        A cell is 8 or 9 pixels wide, or twice that with 40 columns, and up to 32 high.
        """
        cell = width / self.columns, height / self.rows
        widths = (8, 9, 16, 18) if self.columns <= NARROW_COLUMNS else (8, 9)
        return cell[0] in widths and cell[1] in range(1, 33)


@dataclass(frozen=True)
class TextScreen:
    """A decoded text screen: one string and one attribute row per screen row."""

    state: VideoState
    lines: tuple[str, ...]
    attributes: tuple[bytes, ...]

    def text(self) -> str:
        """Return the screen as plain text, without trailing spaces and empty rows."""
        return "\n".join(line.rstrip() for line in self.lines).rstrip("\n")

    def contains(self, pattern: str) -> bool:
        """Tell whether a regular expression matches somewhere on the screen."""
        return any(True for _ in self.matching(pattern))

    def matching(self, pattern: str) -> Iterator[str]:
        """Return the texts a regular expression matches, one after another."""
        text = self.text()
        return (text[start:end] for start, end in spans(pattern, text))


def _word(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 2], "little")


def parse_bios_data_area(bda: bytes) -> VideoState:
    """Read the video fields of the BIOS data area (bytes from 0x400 on)."""
    if len(bda) <= _ROWS_MINUS_ONE:
        raise ValueError(f"BIOS data area too short: {len(bda)} bytes")
    page = bda[_ACTIVE_PAGE] & 0x07
    cursor = _CURSORS + 2 * page
    rows_minus_one = bda[_ROWS_MINUS_ONE]
    return VideoState(
        mode=bda[_MODE] & 0x7F,  # bit 7 only asks the BIOS not to clear the screen
        columns=_word(bda, _COLUMNS) or 80,
        rows=rows_minus_one + 1 if rows_minus_one else 25,
        page_offset=_word(bda, _PAGE_OFFSET),
        cursor_row=bda[cursor + 1],
        cursor_column=bda[cursor],
    )


def decode_text_buffer(buffer: bytes, state: VideoState, codepage: str) -> TextScreen:
    """Turn the cells of one page into lines of text in the given DOS code page."""
    if len(buffer) < state.buffer_size:
        raise ValueError(f"text buffer too short: {len(buffer)} < {state.buffer_size} bytes")
    characters = buffer[0 : state.buffer_size : 2]
    attributes = buffer[1 : state.buffer_size : 2]
    lines: list[str] = []
    attribute_rows: list[bytes] = []
    for row in range(state.rows):
        start = row * state.columns
        raw = characters[start : start + state.columns]
        lines.append(raw.decode(codepage, errors="replace").translate(_GLYPH_TABLE))
        attribute_rows.append(bytes(attributes[start : start + state.columns]))
    return TextScreen(state=state, lines=tuple(lines), attributes=tuple(attribute_rows))
