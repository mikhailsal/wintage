"""The tables of a TrueType file, whole and damaged."""

from __future__ import annotations

import struct
import time
from dataclasses import replace

import pytest
from tinyfont import BOX, Shape, TinyFont

from wintage.sfnt import FontError, TrueTypeFile


def test_a_font_says_its_name_and_has_numbers_for_its_characters() -> None:
    font = TrueTypeFile(TinyFont(name="Tiny Полужирный").file())
    assert (font.name, font.em, font.glyph_count) == ("Tiny Полужирный", 1000, 6)
    assert [font.glyph_of(char) for char in " OLTl"] == [1, 2, 3, 4, 5]
    assert [font.glyph_of(char) for char in "AЖ\uffff😀"] == [None] * 4
    assert font.width(2) == (600, 100)
    assert font.outline(1) is None  # a space


def test_an_english_name_goes_before_others() -> None:
    def entry(language: int, length: int, at: int) -> bytes:
        return struct.pack(">6H", 3, 1, language, 4, length, at)

    texts = "Жирный".encode("utf-16-be"), "Bold".encode("utf-16-be")
    names = struct.pack(">3H", 0, 2, 30) + entry(0x419, 12, 0) + entry(0x409, 8, 12)
    font = TinyFont(programs={"name": names + b"".join(texts)})
    assert TrueTypeFile(font.file()).name == "Bold"


def test_a_symbol_font_has_no_letters() -> None:
    assert TrueTypeFile(TinyFont(encoding=0).file()).glyph_of("O") is None


def test_offsets_may_be_short() -> None:
    font = TinyFont()
    tables = font.tables()
    offsets = struct.unpack(">7I", tables["loca"])
    head = tables["head"][:50] + bytes(4)
    short = replace(
        font, programs={"head": head, "loca": struct.pack(">7H", *(at // 2 for at in offsets))}
    )
    table = TrueTypeFile(short.file()).outline(5)
    assert table is not None
    assert table.data == font.shapes["l"].description()


def test_characters_may_be_listed_one_by_one() -> None:
    # Two characters in one segment, whose letters are in a list of their own.
    letters = struct.pack(">2H", 5, 0)
    segments = struct.pack(">2HH2H2H2H", 0x42, 0xFFFF, 0, 0x41, 0xFFFF, 0, 1, 4, 0) + letters
    table = struct.pack(">7H", 4, 14 + len(segments), 0, 4, 0, 0, 0) + segments
    font = TinyFont(programs={"cmap": struct.pack(">4HI", 0, 1, 3, 1, 12) + table})
    found = TrueTypeFile(font.file())
    assert (found.glyph_of("A"), found.glyph_of("B")) == (5, None)


def without(tag: str) -> TinyFont:
    return TinyFont(programs={tag: b""})


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "not a TrueType font"),
        (b"MZ" + bytes(100), "not a TrueType font"),
        (b"\0\1\0\0\xff\xff" + bytes(100), "says that it has 65535 tables"),
        (b"\0\1\0\0\0\0" + bytes(6), "no table cmap, glyf, head"),
        (without("head").file(), "table 'head' ends too early"),
        (without("cmap").file(), "table 'cmap' ends too early"),
        (TinyFont(programs={"cmap": bytes(4)}).file(), "no list of characters"),
        (TinyFont(programs={"head": bytes(54)}).file(), "letters have no size"),
        (TinyFont(programs={"hhea": bytes(36)}).file(), "letters have no width"),
        (TinyFont(programs={"name": bytes(6)}).file(), "has no name"),
        (TinyFont(name="a\nb").file(), "has no name"),
        (TinyFont(twilight=60000).file(), "wants 60000 points"),
        (TinyFont().file()[:300], "ends too early"),
    ],
)
def test_a_damaged_file_is_told(data: bytes, message: str) -> None:
    with pytest.raises(FontError, match=message):
        TrueTypeFile(data)


def test_a_letter_that_is_not_in_the_file_is_told() -> None:
    font = TinyFont().having(l=Shape((BOX,)))
    offsets = struct.pack(">7I", 0, 0, 0, 0, 0, 0, 9999)
    short = TrueTypeFile(replace(font, programs={"loca": offsets}).file())
    with pytest.raises(FontError, match="'glyf' ends too early"):
        short.outline(5)
    with pytest.raises(FontError, match="no outline 77"):
        short.outline(77)


def test_a_list_of_widths_that_says_it_is_endless_is_not_read_to_its_end() -> None:
    table = struct.pack(">HHI", 0, 0xFFFF, 0) + bytes(8)  # rows of no length: always the same one
    font = TrueTypeFile(TinyFont(programs={"hdmx": table}).file())
    began = time.process_time()
    assert all(font.width_at(2, 10) is None for _ in range(200))
    assert time.process_time() - began < 1
