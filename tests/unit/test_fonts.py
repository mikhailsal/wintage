"""Reading ``.fon`` files, on a file built from letters of our own."""

from __future__ import annotations

import struct
from typing import TYPE_CHECKING

import pytest
from letters import ASCENT, HEIGHT, fnt, fon, make_font

from wintage.fontfiles import _belongs, _uses_large_fonts
from wintage.fonts import Font, Glyph, load_fonts, parse_fon

if TYPE_CHECKING:
    from pathlib import Path


def pictures(font: Font) -> dict[tuple[int, ...], set[str]]:
    return {glyph.columns: set(glyph.chars) for glyph in font.glyphs}


@pytest.mark.parametrize("version", [0x200, 0x300])
def test_a_font_file_gives_every_letter_and_its_twins(version: int) -> None:
    (font,) = parse_fon(fon(fnt(version)), "cp866")
    assert (font.name, font.height, font.ascent, font.bold) == ("Test", HEIGHT, ASCENT, False)
    assert pictures(font) == pictures(make_font())
    assert font.space == 4


def test_vector_and_symbol_fonts_are_left_out_and_dos_ones_use_the_dos_code_page() -> None:
    assert parse_fon(fon(fnt(kind=1), fnt(charset=2)), "cp866") == []
    windows, dos, terminal = parse_fon(fon(fnt(), fnt(charset=255), fnt(name="Terminal")), "cp866")
    # Byte 0xC0 is a letter in cp1251 and a piece of a frame in cp866, which is not text.
    assert any("А" in glyph.chars for glyph in windows.glyphs)
    for font in (dos, terminal):
        chars = "".join(glyph.chars for glyph in font.glyphs)
        assert "A" in chars
        assert not set("А└┴") & set(chars)


@pytest.mark.parametrize("data", [b"", b"MZ", b"GIF89a" * 30, fon(fnt())[:0x500]])
def test_a_damaged_file_is_an_error_that_names_it(tmp_path: Path, data: bytes) -> None:
    (tmp_path / "bad.fon").write_bytes(data)
    with pytest.raises(ValueError, match=r"bad\.fon"):
        load_fonts(tmp_path, "cp866")


def test_letters_outside_the_file_or_too_big_are_damage() -> None:
    outside, tall, empty = bytearray(fnt()), bytearray(fnt()), bytearray(fnt())
    struct.pack_into("<H", outside, 0x76 + (ord("A") - 0x20) * 4 + 2, 0xFFF0)
    struct.pack_into("<H", tall, 0x58, 300)
    for data in (outside, tall):
        with pytest.raises(ValueError, match=r"damaged font file: no .* letter at byte"):
            parse_fon(fon(bytes(data)), "cp866")
    empty[0x60] = 0x20  # the last character is the first one, a space
    assert parse_fon(fon(bytes(empty)), "cp866") == []


def test_a_folder_gives_each_font_once_and_its_bold_face(tmp_path: Path) -> None:
    for name in ("a.fon", "copy.fon"):
        (tmp_path / name).write_bytes(fon(fnt()))
    plain, bold = load_fonts(tmp_path, "cp866")
    assert (plain.bold, bold.bold) == (False, True)
    stroke = next(glyph for glyph in bold.glyphs if glyph.chars == "I")
    assert [bool(column) for column in stroke.columns] == [True, True, False, False]


def test_only_the_set_windows_draws_with_is_taken() -> None:
    assert not _uses_large_fonts("[boot]\r\nfonts.fon=vgasys.fon\r\n")
    assert _uses_large_fonts("[boot]\r\nFonts.fon = 8514sys.fon\r\n")
    files = ["sserife.fon", "vgasys.fon", "sseriff.fon", "8514sys.fon", "dosapp.fon"]
    assert [f for f in files if _belongs(f, large=False)] == [
        "sserife.fon", "vgasys.fon", "dosapp.fon",
    ]  # fmt: skip
    assert [f for f in files if _belongs(f, large=True)] == [
        "sseriff.fon", "8514sys.fon", "dosapp.fon",
    ]  # fmt: skip


def test_a_letter_that_is_a_filled_box_is_no_proof_of_text() -> None:
    assert not Glyph("Ш", (0x1FF,) * 7 + (0,)).distinct
    assert Glyph("Ш", (0x1FF, 0x100, 0x1FF, 0x100, 0x1FF, 0)).distinct
    assert Glyph("l", (0x1FF, 0x1FF, 0)).distinct  # bold
