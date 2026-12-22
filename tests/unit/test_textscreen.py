"""Text screens decoded from the BIOS data area and video memory."""

from __future__ import annotations

import pytest

from wintage.textscreen import (
    COLOR_TEXT_BUFFER,
    MONO_TEXT_BUFFER,
    VideoState,
    decode_text_buffer,
    parse_bios_data_area,
)


def bda(*, mode: int = 3, columns: int = 80, rows_minus_one: int = 24, page: int = 0) -> bytes:
    data = bytearray(0x100)
    data[0x49] = mode
    data[0x4A:0x4C] = columns.to_bytes(2, "little")
    data[0x4E:0x50] = (page * 4096).to_bytes(2, "little")
    data[0x62] = page
    data[0x84] = rows_minus_one
    data[0x50 + 2 * page] = 7  # cursor column
    data[0x51 + 2 * page] = 2  # cursor row
    return bytes(data)


def cells(rows: list[bytes], columns: int, attribute: int = 0x1F) -> bytes:
    out = bytearray()
    for row in rows:
        for byte in row.ljust(columns, b" "):
            out += bytes([byte, attribute])
    return bytes(out)


def test_reads_mode_size_page_and_cursor() -> None:
    state = parse_bios_data_area(bda(page=1))
    assert state == VideoState(
        mode=3, columns=80, rows=25, page_offset=4096, cursor_row=2, cursor_column=7
    )
    assert state.buffer_address == COLOR_TEXT_BUFFER + 4096
    assert state.buffer_size == 80 * 25 * 2


def test_old_adapters_without_a_row_count_have_25_rows() -> None:
    assert parse_bios_data_area(bda(rows_minus_one=0)).rows == 25


def test_monochrome_text_lives_at_b0000() -> None:
    assert parse_bios_data_area(bda(mode=7)).buffer_address == MONO_TEXT_BUFFER


def test_graphics_modes_have_no_text_buffer() -> None:
    assert parse_bios_data_area(bda(mode=0x12)).buffer_address is None
    assert parse_bios_data_area(bda(mode=0x13)).buffer_address is None


def test_the_size_of_the_picture_tells_a_text_mode_from_an_old_record() -> None:
    state = parse_bios_data_area(bda())
    for size in ((720, 400), (640, 400), (640, 350)):
        assert state.draws(*size)
    for size in ((640, 480), (800, 600), (1024, 768), (1280, 800), (1280, 1024), (320, 200)):
        assert not state.draws(*size)
    narrow = parse_bios_data_area(bda(columns=40))
    assert narrow.draws(360, 400)
    assert narrow.draws(720, 400)


def test_the_no_clear_flag_does_not_change_the_mode() -> None:
    assert parse_bios_data_area(bda(mode=0x83)).mode == 3


def test_short_bios_data_area_is_refused() -> None:
    with pytest.raises(ValueError, match="too short"):
        parse_bios_data_area(b"\x00" * 0x40)


def test_decodes_russian_screens_in_cp866() -> None:
    state = parse_bios_data_area(bda(columns=40, rows_minus_one=2))
    rows = ["Установка Windows 98".encode("cp866"), b"", b"  ENTER=Continue"]
    screen = decode_text_buffer(cells(rows, 40), state, "cp866")
    assert screen.lines[0].rstrip() == "Установка Windows 98"
    assert screen.text() == "Установка Windows 98\n\n  ENTER=Continue"
    assert screen.attributes[0] == bytes([0x1F]) * 40


def test_low_bytes_show_as_the_pc_glyphs() -> None:
    state = parse_bios_data_area(bda(columns=8, rows_minus_one=0))
    raw = bytes([0x00, 0x10, 0x11, 0x18, 0x19, 0x7F, 0xC9, 0xBB])
    screen = decode_text_buffer(cells([raw], 8) + cells([b""] * 24, 8), state, "cp437")
    assert screen.lines[0] == " ►◄↑↓⌂╔╗"


def test_trailing_empty_rows_and_spaces_are_dropped_from_text() -> None:
    state = parse_bios_data_area(bda(columns=10, rows_minus_one=3))
    screen = decode_text_buffer(cells([b"A  ", b"", b"B", b""], 10), state, "cp437")
    assert screen.text() == "A\n\nB"


def test_short_buffer_is_refused() -> None:
    state = parse_bios_data_area(bda())
    with pytest.raises(ValueError, match="too short"):
        decode_text_buffer(b"\x00" * 100, state, "cp437")
