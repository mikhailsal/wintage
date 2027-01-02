"""The instructions of TrueType fonts: what they work out, and that none goes on for ever."""

from __future__ import annotations

import contextlib
import random
import struct
import time

import pytest
from tinyfont import BAR, STEM, Shape, TinyFont, composite
from ttcode import code

from wintage.sfnt import FontError, TrueTypeFile
from wintage.ttmachine import Machine
from wintage.ttoutline import Sizer

SIZE = 13  # the stem of "l" goes from 83 to 166, in 1/64 of a pixel, and from 0 to 582
LEFT, RIGHT, TOP = 83, 166, 582
CONTROL = struct.pack(">3h", 100, 90, 300)  # 83, 75 and 250 at this size
STEM_GLYPH, BOTH_GLYPH = 5, 6


def stack_after(program: bytes, functions: bytes = b"") -> list[int]:
    """Run a program for a size and return what it leaves."""
    font = TinyFont(programs={"prep": program, "fpgm": functions, "cvt ": CONTROL})
    return Machine(TrueTypeFile(font.file()), SIZE).stack


def moved(program: bytes, glyph: int = STEM_GLYPH, prep: bytes = b"") -> list[tuple[int, int]]:
    """Return where the points of a letter are after its instructions.

    "l" is a stem: bottom left, top left, top right, bottom right. The other one has a bar too.
    """
    both = {"l": Shape((STEM,), program, 300), "7": Shape((STEM, BAR), program)}
    font = TinyFont(programs={"cvt ": CONTROL, "prep": prep}).having(**both)
    outline = Sizer(TrueTypeFile(font.file()), SIZE).outline(glyph)
    return [(x, y) for contour in outline.contours for x, y, _on_curve in contour]


@pytest.mark.parametrize(
    ("program", "expected"),
    [
        ((7, 5, "ADD", 2, "SUB"), [10]),
        ((96, 32, "MUL", -7, 64, "MUL"), [48, -7]),
        ((-7, 2, "DIV", 7, -2, "DIV"), [-224, -224]),
        ((100, "FLOOR", 100, "CEILING", -100, "FLOOR"), [64, 128, -128]),
        ((-5, "ABS", 5, "NEG", 3, 9, "MAX", 3, 9, "MIN"), [5, -5, 9, 3]),
        ((1, 2, "LT", 2, 2, "LTEQ", 1, 2, "GT", 2, 2, "GTEQ"), [1, 1, 0, 1]),
        ((1, 2, "EQ", 1, 2, "NEQ", 1, 0, "AND", 1, 0, "OR", 5, "NOT"), [0, 1, 0, 1, 0]),
        ((64, "ODD", 64, "EVEN", 100, "ODD", 100, "EVEN"), [1, 0, 0, 1]),
        ((1, 2, "DUP", 3, "SWAP"), [1, 2, 3, 2]),
        ((7, 8, 9, "ROLL", "DEPTH"), [8, 9, 7, 3]),
        ((7, 8, 9, 3, "CINDEX", 2, "MINDEX", "POP"), [7, 8, 7]),
        ((7, "CLEAR", 2, 9, "WS", 2, "RS", 1, "RS"), [9, 0]),
        ((0, "RCVT", 0, 64, "WCVTP", 0, "RCVT", 1, 100, "WCVTF", 1, "RCVT"), [83, 64, 83]),
        ((99, "RCVT"), [0]),  # some fonts ask for more than there is
        (("MPPEM", 1, "GETINFO", 2, "GETINFO"), [13, 35, 0]),
        (("GPV", "SVTCA_Y", "GPV", "GFV"), [0x4000, 0, 0, 0x4000, 0, 0x4000]),
        ((3, 4, "SPVFS", "GPV"), [9830, 13107]),
        ((0, "IF", 1, "IF", 1, "ELSE", 2, "EIF", "ELSE", 3, "EIF"), [3]),
        ((1, "IF", 0, "IF", 1, "ELSE", 2, "EIF", "ELSE", 3, "EIF"), [2]),
        ((4, "JMPR", 1, 2), [2]),
        ((4, 1, "JROT", 5, 4, 1, "JROF", 6), [6]),
    ],
)
def test_arithmetic_and_flow(program: tuple[str | int, ...], expected: list[int]) -> None:
    assert stack_after(code(*program)) == expected


@pytest.mark.parametrize(
    ("rounding", "expected"),
    [
        ("RTG", [64, 128, -64]),
        ("RTHG", [96, 96, -96]),
        ("RTDG", [64, 96, -64]),
        ("RUTG", [128, 128, -128]),
        ("RDTG", [64, 64, -64]),
        ("ROFF", [70, 105, -70]),
    ],
)
def test_distances_are_rounded_as_the_font_wants(rounding: str, expected: list[int]) -> None:
    steps = (70, "ROUND", 105, "ROUND", -70, "ROUND")
    assert stack_after(code(rounding, *steps)) == expected


def test_a_rounding_may_have_any_period() -> None:
    # Period a pixel, phase a quarter of it, threshold a half.
    assert stack_after(code(0x58, "SROUND", 70, "ROUND", 60, "ROUND")) == [80, 80]


def test_numbers_have_32_bits() -> None:
    squares = ("DUP", "MUL") * 5
    (result,) = stack_after(code(32767, *squares))
    assert -(1 << 31) <= result < 1 << 31


def test_functions_are_called_and_repeated() -> None:
    functions = code(1, "FDEF", 5, "ADD", "ENDF")
    assert stack_after(code(0, 1, "CALL", 3, 1, "LOOPCALL"), functions) == [20]


def test_a_font_may_make_instructions_of_its_own() -> None:
    functions = code(0x8F, "IDEF", 5, "ADD", "ENDF")
    assert stack_after(code(1) + b"\x8f\x8f", functions) == [11]


def test_a_stem_is_fitted_to_the_pixels() -> None:
    # Its left edge is rounded, the right one is put a whole number of pixels from there, and the
    # points that were not touched follow.
    program = code("SVTCA_X", 0, "MDAP_R", 2, "MDRP_MIN_RND", "IUP_X")
    assert moved(program) == [(64, 0), (64, TOP), (128, TOP), (128, 0)]


@pytest.mark.parametrize(
    ("program", "expected"),
    [
        (("SVTCA_X", 0, 2, "MIAP"), [250, LEFT, RIGHT, RIGHT]),
        ((0, 1, "MIAP_R"), [64, LEFT, RIGHT, RIGHT]),
        ((0, 2, "MIAP_R"), [64, LEFT, RIGHT, RIGHT]),  # the table is too far off: not taken
        ((0, "MDAP_R", 2, 0, "MIRP_RP0_MIN_RND"), [64, LEFT, 128, RIGHT]),
        ((0, "MDAP", 2, 100, "MSIRP"), [LEFT, LEFT, LEFT + 100, RIGHT]),
        ((0, "MDAP", 2, "ALIGNRP"), [LEFT, LEFT, LEFT, RIGHT]),
        ((0, 20, "SCFS", 2, 1, "GC", "SCFS"), [20, LEFT, LEFT, RIGHT]),
        ((0, "MDAP_R", 1, "SHP_RP1"), [64, 64, RIGHT, RIGHT]),
        ((2, "SLOOP", 0, 1, 64, "SHPIX"), [LEFT + 64, LEFT + 64, RIGHT, RIGHT]),
        ((0, 2, "ALIGNPTS"), [125, LEFT, 124, RIGHT]),
        ((0, 0, "MDAP_R", 2, 0, "MIRP_RP0_MIN_RND", "UTP", "IUP_X"), [45, 45, 128, 128]),
        # Exceptions: at 13 pixels point 1 goes by 1/8 of a pixel and the first value by 3/8.
        ((0x48, 1, 1, "DELTAP1"), [LEFT, LEFT + 8, RIGHT, RIGHT]),
        ((0x4A, 0, 1, "DELTAC1", 0, 0, "MIAP"), [LEFT + 24, LEFT, RIGHT, RIGHT]),
        ((0x58, 1, 1, "DELTAP1"), [LEFT, LEFT, RIGHT, RIGHT]),  # those of another size
    ],
)
def test_points_move_to_the_side(program: tuple[str | int, ...], expected: list[int]) -> None:
    assert [x for x, _y in moved(code(*program))] == expected


def test_a_point_between_two_others_keeps_its_proportion() -> None:
    # The bar (points 4 to 7) goes from 0 to 416, the stem from 83 to 166.
    program = code(4, 0, "SCFS", 7, 832, "SCFS", 4, "SRP1", 7, "SRP2", 0, "IP")
    assert moved(program, BOTH_GLYPH)[0] == (166, 0)


def test_a_point_of_a_letter_made_of_others_stays_between_points_that_did_not_move() -> None:
    # The two points of reference stand one above the other: nothing to take a proportion from.
    program = code(0, "SRP1", 1, "SRP2", 2, "IP")
    font = TinyFont().having(i=Shape(raw=composite((STEM_GLYPH, 0, 0), code=program), width=300))
    (contour,) = Sizer(TrueTypeFile(font.file()), SIZE).outline(BOTH_GLYPH).contours
    assert contour[2] == (RIGHT, TOP, True)


def test_a_contour_and_a_whole_letter_follow_a_point() -> None:
    before = moved(b"", BOTH_GLYPH)
    shift = code(0, "SRP2", 0, 64, "SHPIX")
    contour = moved(shift + code(0, "SHC"), BOTH_GLYPH)
    assert contour == [(x + 64, y) for x, y in before[:4]] + before[4:]
    everything = moved(shift + code(1, "SHZ"), BOTH_GLYPH)
    assert everything == [(x + 64, y) for x, y in before]


def test_a_zone_follows_a_point_by_its_number() -> None:
    # The zone pointers still lead to the letter: only the point of reference has moved.
    before = moved(b"")
    program = code(0, "SRP2", 0, 64, "SHPIX", 0, "SHZ")
    assert moved(program) == [(before[0][0] + 64, before[0][1]), *before[1:]]


def test_a_point_is_put_where_two_lines_meet() -> None:
    # The left side of the stem and the lower side of the bar.
    program = code(2, 0, 1, 4, 7, "ISECT")
    assert moved(program, BOTH_GLYPH)[2] == (LEFT, 499)


def test_points_move_along_a_slanted_line() -> None:
    # Measured upwards, moved along the diagonal: as far to the side as up.
    program = code(3, 4, "SFVFS", "SPVTCA_Y", 0, 64, "MSIRP") + code("SVTCA_X")
    x, y = moved(program)[0]
    assert (x - LEFT, y) == (48, 64)


def test_a_font_may_have_points_of_its_own() -> None:
    # Point 1 of zone 0 is put at the value of the table, and the stem is aligned with it.
    program = code(0, "SZP0", 1, 2, "MIAP", 0, "ALIGNRP")
    assert moved(program)[0][0] == 250


def test_a_curve_may_become_a_corner() -> None:
    program = Shape((STEM,), code(1, "FLIPPT", 2, 3, "FLIPRGOFF"), 300)
    font = TinyFont().having(l=program)
    (contour,) = Sizer(TrueTypeFile(font.file()), SIZE).outline(STEM_GLYPH).contours
    assert [on_curve for _x, _y, on_curve in contour] == [True, False, False, False]


def test_a_font_may_switch_its_instructions_off() -> None:
    program = code("SVTCA_X", 0, "MDAP_R")
    assert moved(program)[0][0] == 64
    assert moved(program, prep=code(1, 1, "INSTCTRL"))[0][0] == LEFT


@pytest.mark.parametrize(("selector", "width"), [(1, 83), (2, 64), (3, 128), (0, 128)])
def test_a_font_may_take_back_what_it_has_set_for_its_letters(selector: int, width: int) -> None:
    # It wants nothing thinner than two pixels. Selector 1 is for letters with no instructions.
    prep = code(128, "SMD", selector, selector, "INSTCTRL")
    points = moved(code("SVTCA_X", 0, "MDAP_R", 2, "MDRP_MIN_RND"), prep=prep)
    assert points[2][0] - points[0][0] == width


def test_a_letter_does_not_change_the_values_for_the_next_one() -> None:
    spoil = Shape((STEM,), code(0, 999, "WCVTP", 0, 999, "WS"), 300)
    reads = Shape((STEM,), code(0, 0, "MIAP", 1, 0, "RS", "SCFS"), 300)
    font = TinyFont(programs={"cvt ": CONTROL}).having(l=spoil, i=reads)
    sizer = Sizer(TrueTypeFile(font.file()), SIZE)
    sizer.outline(STEM_GLYPH)
    first, second, *_others = sizer.outline(STEM_GLYPH + 1).contours[0]
    assert (first[0], second[0]) == (LEFT, 0)


def test_a_letter_does_not_change_the_functions_of_the_next_one() -> None:
    spoil = Shape((STEM,), code(1, "FDEF", "POP", "ENDF"), 300)
    calls = Shape((STEM,), code(1, "CALL", 0, 20, "SCFS"), 300)
    font = TinyFont(programs={"fpgm": code(1, "FDEF", "ENDF")}).having(l=spoil, i=calls)
    sizer = Sizer(TrueTypeFile(font.file()), SIZE)
    with pytest.raises(FontError, match="a letter defines a function"):
        sizer.outline(STEM_GLYPH)
    assert sizer.outline(STEM_GLYPH + 1).contours[0][0][0] == 20


@pytest.mark.parametrize(
    ("program", "message"),
    [
        (code(-3, "JMPR"), "do not come to an end"),
        (code(1, "CALL"), "call each other"),
        (code(*(32767, 2, "LOOPCALL") * 4), "do not come to an end"),
        (code(32767, 3, "LOOPCALL"), "do not come to an end"),
        (code(9, "CALL"), "calls function 9"),
        (code("DUP"), "nothing on the stack"),
        (code(9, "CINDEX"), "nothing on the stack"),
        (code(1, "DUP", -4, "JMPR"), "more on the stack than it said"),
        (code(1, 0, "DIV"), "divides by zero"),
        (code(-9, "JMPR"), "jumps out of itself"),
        (code(1, "IF"), None),  # an IF that holds needs no end
        (code(0, "IF"), "an IF has no end"),
        (code(1, "FDEF"), "a function has no end"),
        (code(-1, 5, "WS"), "writes to place -1"),
        (code(-1, "MDAP"), "asks for point -1"),
        (code(2, "SZP0"), "asks for zone 2"),
        (code(2, "SHZ"), "asks for zone 2"),
        (code(0xFF, "SROUND"), "rounding that is not defined"),
        (b"\x41\x09\x00", "in the middle of an instruction"),
        (b"\x40", "in the middle of an instruction"),
        (b"\x8f", "no instruction: 0x8f"),
    ],
)
def test_a_bad_program_is_told(program: bytes, message: str | None) -> None:
    functions = code(1, "FDEF", 1, "CALL", "ENDF", 2, "FDEF", "ENDF")
    functions += code(3, "FDEF", *(1, "SZPS") * 9, "ENDF")
    start = time.monotonic()
    if message is None:
        stack_after(program, functions)
    else:
        with pytest.raises(FontError, match=message):
            stack_after(program, functions)
    assert time.monotonic() - start < 5


def test_a_point_cannot_go_out_of_reach() -> None:
    with pytest.raises(FontError, match="out of reach"):
        moved(code(*(0, 32767, "SHPIX") * 600))


def test_loops_over_all_points_do_not_go_on_for_ever() -> None:
    many = Shape((tuple((x, x % 2) for x in range(4000)),), code("IUP_X", -4, "JMPR"))
    font = TinyFont().having(l=many)
    start = time.monotonic()
    with pytest.raises(FontError, match="do not come to an end"):
        Sizer(TrueTypeFile(font.file()), SIZE).outline(STEM_GLYPH)
    assert time.monotonic() - start < 5


@pytest.mark.parametrize("instruction", ["IP", "SHP", "ALIGNRP", "SHPIX"])
def test_points_that_one_instruction_moves_are_counted_one_by_one(instruction: str) -> None:
    distance = (0,) if instruction == "SHPIX" else ()
    points = (0,) * 200
    once = code(*points, 200, "SLOOP", *distance, instruction)
    font = TinyFont(stack=1000, programs={"fpgm": code(1, "FDEF") + once + code("ENDF")})
    font = font.having(l=Shape((STEM,), code(260, 1, "LOOPCALL"), 300))
    sizer = Sizer(TrueTypeFile(font.file()), SIZE)
    # 260 times 200 points, each put on the stack, and moved.
    with pytest.raises(FontError, match="do not come to an end"):
        sizer.outline(STEM_GLYPH)


def test_programs_of_any_bytes_end_soon() -> None:
    chance = random.Random(2)  # noqa: S311 - not to keep a secret
    for _ in range(300):
        program = code(*(chance.randrange(6) for _ in range(20))) + chance.randbytes(60)
        font = TinyFont(programs={"cvt ": CONTROL}).having(l=Shape((STEM,), program))
        start = time.monotonic()
        with contextlib.suppress(FontError):
            Sizer(TrueTypeFile(font.file()), SIZE).outline(STEM_GLYPH)
        assert time.monotonic() - start < 5
