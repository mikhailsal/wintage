"""Letters of a TrueType font, drawn from one that is made here."""

from __future__ import annotations

import contextlib
import random
import struct
import time
from dataclasses import replace

import pytest
from tinyfont import BAR, DOT, HOLE, STEM, Shape, TinyFont, composite
from ttcode import code

from wintage import ttbudget
from wintage.sfnt import FontError, TrueTypeFile
from wintage.truetype import draw
from wintage.ttbudget import SpentError


def saving(kind: int) -> bytes:
    """Return the instructions that draw thin parts at all sizes, in one of the ways there are."""
    return bytes([0xB8, 1, 0xFF, 0x85, 0xB0, kind, 0x8D])  # PUSHW SCANCTRL, PUSHB SCANTYPE


def picture(font: TinyFont, char: str, size: int = 10) -> list[str]:
    """Return the rows of a letter that are not empty, with what reaches out of its cell."""
    drawn = draw(TrueTypeFile(font.file()), size, "O" + char)
    glyph = next(glyph for glyph in drawn.glyphs if char in glyph.chars)
    rows = [
        "".join("#" if column >> y & 1 else "." for column in glyph.picture)
        for y in range(drawn.height)
    ]
    return [row for row in rows if "#" in row]


def one(*contours: tuple[tuple[int, int], ...], **rest: object) -> TinyFont:
    """Return a font whose "l" is another letter."""
    return TinyFont().having(l=Shape(contours, **rest))  # type: ignore[arg-type]


def test_a_font_has_a_line_height_and_a_picture_for_each_letter() -> None:
    font = draw(TrueTypeFile(TinyFont().file()), 10, "OLTl Ж")
    assert (font.name, font.height, font.ascent, font.bold) == ("Tiny", 10, 8, False)
    assert {glyph.chars for glyph in font.glyphs} == {"O", "L", "T", "l", " "}  # no "Ж" in it
    assert font.space == 4
    widths = {glyph.chars: glyph.width for glyph in font.glyphs}
    assert widths == {"O": 6, "L": 6, "T": 5, "l": 3, " ": 4}


def test_a_pixel_is_drawn_where_its_centre_is_in_the_outline() -> None:
    assert picture(TinyFont(), "O") == [".####."] + [".#..#."] * 5 + [".####."]
    assert picture(TinyFont(), "L") == [".#...."] * 6 + [".####."]


def test_a_centre_on_the_outline_is_drawn_at_all_four_sides() -> None:
    edge = ((50, 50), (50, 350), (250, 350), (250, 50))
    assert picture(one(edge), "l") == ["###..."] * 4


def test_letters_of_the_same_picture_are_one() -> None:
    font = TinyFont()
    font = font.having(О=font.shapes["O"])
    drawn = draw(TrueTypeFile(font.file()), 10, "OО")
    assert [glyph.chars for glyph in drawn.glyphs] == ["OО"]


def test_a_curve_is_followed() -> None:
    corners = ((0, 0), (0, 700), (700, 700), (700, 0))  # none of them on the outline
    assert picture(one(corners, flags=(0, 0, 0, 0), width=800), "l") == [
        ".#####..",
        *["#######."] * 5,
        ".#####..",
    ]


def test_an_overlap_is_drawn_and_a_hole_is_not() -> None:
    # Both contours of a cross go the same way round; the hole of an "O" goes the other.
    cross = one(
        ((0, 300), (0, 400), (500, 400), (500, 300)),
        ((200, 100), (200, 600), (300, 600), (300, 100)),
    )
    assert picture(cross, "l")[2] == "#####."


def test_a_part_thinner_than_a_pixel_is_drawn_only_if_the_font_wants_it() -> None:
    thin = (
        ((160, 0), (160, 700), (190, 700), (190, 0)),
        ((100, 0), (100, 100), (400, 100), (400, 0)),
    )
    assert picture(one(*thin), "l") == [".###.."]
    assert picture(one(*thin, code=saving(0)), "l") == [".#...."] * 6 + [".###.."]
    # The other kind leaves out the tip, where the part ends before the next row.
    assert picture(one(*thin, code=saving(1)), "l") == [".#...."] * 5 + [".###.."]


def test_a_font_may_take_back_that_thin_parts_are_drawn() -> None:
    thin = ((160, 0), (160, 700), (190, 700), (190, 0))
    font = one(thin, BAR)
    assert len(picture(replace(font, programs={"prep": saving(0)}), "l")) == 7
    taken_back = saving(0) + code(2, 2, "INSTCTRL")
    assert len(picture(replace(font, programs={"prep": taken_back}), "l")) == 1


def test_a_letter_that_reaches_out_of_its_cell_says_so() -> None:
    wide = ((-200, 0), (-200, 700), (500, 700), (500, 0))
    font = draw(TrueTypeFile(one(wide, HOLE, width=300).file()), 10, "l")
    (glyph,) = font.glyphs
    assert (len(glyph.before), glyph.width, len(glyph.after)) == (2, 3, 2)


def test_what_is_higher_than_the_line_is_cut_off() -> None:
    tall = ((100, -300), (100, 1200), (200, 1200), (200, -300)), BAR
    font = draw(TrueTypeFile(one(*tall, width=600).file()), 10, "l")
    assert font.glyphs[0].columns[1] == (1 << 10) - 1


def test_a_letter_is_made_of_others() -> None:
    font = TinyFont().having(
        **{".": Shape((DOT,)), "Ó": Shape(raw=composite((2, 0, 0), (6, 0, -100)))}
    )
    assert picture(font, "Ó") == ["..##..", *picture(TinyFont(), "O")]


def test_the_origin_of_a_letter_is_put_between_two_pixels_first() -> None:
    # The table of the widths has the origin of this letter at 0.4 of a pixel. So all of it goes
    # so much to the left, and its edges are at 0.2 and 4.2 and not at 0.6 and 4.6.
    box = ((60, 0), (60, 700), (460, 700), (460, 0))
    assert picture(one(box, width=600), "l") == [".####."] * 7
    assert picture(one(box, width=600, bearing=20), "l") == ["####.."] * 7


def test_a_font_may_list_the_widths_and_the_height_of_a_line() -> None:
    widths = struct.pack(">HHI", 0, 1, 12) + bytes([10, 9, 6, 4, 9, 6, 5, 3, 0, 0, 0, 0])
    heights = struct.pack(">3H4BH", 0, 1, 1, 1, 0, 0, 0, 12) + struct.pack(
        ">HBBHhh", 1, 10, 10, 10, 9, -4
    )
    font = TinyFont(programs={"hdmx": widths, "VDMX": heights})
    drawn = draw(TrueTypeFile(font.file()), 10, "O")
    assert (drawn.height, drawn.ascent, drawn.glyphs[0].width) == (13, 9, 9)
    other = draw(TrueTypeFile(font.file()), 11, "O")  # which the lists do not have
    assert (other.height, other.ascent, other.glyphs[0].width) == (11, 9, 7)
    symbols = replace(font, programs={"VDMX": heights[:6] + bytes(1) + heights[7:]})
    assert draw(TrueTypeFile(symbols.file()), 10, "O").height == 10


def test_a_damaged_letter_is_left_out_and_the_others_are_drawn() -> None:
    for damage in (
        b"\0\1",
        struct.pack(">5hH", 1, 0, 0, 9, 9, 5000),
        composite((9, 0, 0)),
        composite((5, 0, 0)),
    ):
        font = TinyFont().having(l=Shape(raw=damage))
        drawn = draw(TrueTypeFile(font.file()), 10, "OLl")
        assert {glyph.chars for glyph in drawn.glyphs} == {"O", "L"}
        with pytest.raises(FontError):
            draw(TrueTypeFile(font.file()), 10, "l")


def test_an_endless_outline_is_refused() -> None:
    zigzag = tuple((x % 2 * 400, 700 * (x % 2)) for x in range(4000))
    with pytest.raises(FontError, match="up and down too often"):
        draw(TrueTypeFile(one(zigzag).file()), 200, "l")
    far = ((0, 0), (0, 30000), (30000, 30000), (30000, 0))
    with pytest.raises(FontError, match="larger than its size"):
        draw(TrueTypeFile(one(far).file()), 20, "l")


ZIGZAG = tuple((x % 2 * 400, x % 2 * 1400) for x in range(200))


@pytest.mark.parametrize(
    "shape",
    [
        Shape((STEM,), code(5000, 0, "LOOPCALL")),  # instructions
        Shape((ZIGZAG,)),  # crossings
        Shape((tuple((x % 2, x % 3) for x in range(3000)),)),  # points
        Shape(raw=composite(*[(5, 0, 0)] * 32)),  # parts
    ],
)
def test_a_font_that_makes_too_much_work_is_refused_and_loses_no_letters(
    shape: Shape, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ttbudget, "WORK", 250_000)
    chars = [chr(ord("А") + number) for number in range(64)]
    font = TinyFont(programs={"fpgm": code(0, "FDEF", "ENDF")})
    one_more = replace(font, shapes={**font.shapes, "А": shape})
    drawn = draw(TrueTypeFile(one_more.file()), 32, "OLА")
    assert {char for glyph in drawn.glyphs for char in glyph.chars} == set("OLА")
    many = replace(font, shapes={**font.shapes, **dict.fromkeys(chars, shape)})
    with pytest.raises(SpentError, match="too much work"):
        draw(TrueTypeFile(many.file()), 32, ["O", "L", *chars])


def test_letters_of_a_size_that_no_screen_has_are_refused() -> None:
    low = TinyFont(above=1, below=0)  # a cell of 16 rows, and letters of 11,200
    with pytest.raises(FontError, match="up to 255 pixels, not at 16000"):
        draw(TrueTypeFile(low.file()), 16000, "l")


def test_rows_that_are_cut_off_are_not_filled_first(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ttbudget, "WORK", 100_000)  # a third of what all of its pixels would take
    block = ((-2900, -2900), (-2900, 2900), (2900, 2900), (2900, -2900))
    small = ((100, 0), (100, 40), (200, 40), (200, 10), (500, 10), (500, 0))
    low = TinyFont(above=40, below=0).having(l=Shape((block,)), L=Shape((small,)))
    font = draw(TrueTypeFile(low.file()), 250, "Ll")
    block_glyph = next(glyph for glyph in font.glyphs if glyph.chars == "l")
    assert set(block_glyph.columns) == {(1 << 10) - 1}


def test_many_thin_parts_side_by_side_do_not_take_long() -> None:
    # A stem between any two centres of 173 rows: a look at all of a row for each takes minutes.
    places = [round(1000 * column / 96) for column in range(-280, 280)]
    stems = tuple(((x - 2, 0), (x - 2, 1800), (x + 2, 1800), (x + 2, 0)) for x in places)
    font = TinyFont(programs={"prep": saving(1)}).having(l=Shape(stems))
    start = time.process_time()
    draw(TrueTypeFile(font.file()), 96, "Ll")
    assert time.process_time() - start < 15


def test_damage_anywhere_is_told_as_such() -> None:
    chance = random.Random(1)  # noqa: S311 - to damage a file, not to keep a secret
    whole = TinyFont(programs={"prep": saving(1)}).file()
    for _ in range(2000):
        data = bytearray(whole[: chance.choice((len(whole), chance.randrange(len(whole))))])
        for _ in range(chance.choice((0, 1, 5))):
            if data:
                data[chance.randrange(len(data))] = chance.randrange(256)
        with contextlib.suppress(FontError):
            draw(TrueTypeFile(bytes(data)), 10, "OLTl ")
