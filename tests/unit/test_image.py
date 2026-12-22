"""Regions, changed areas and template search on screen frames."""

from __future__ import annotations

import pytest

from wintage.image import Region, crop, diff_box, find
from wintage.png import RgbImage


def canvas(width: int, height: int, spots: dict[tuple[int, int], bytes] | None = None) -> RgbImage:
    """A black frame with some coloured pixels."""
    pixels = bytearray(width * height * 3)
    for (x, y), rgb in (spots or {}).items():
        pixels[(y * width + x) * 3 : (y * width + x) * 3 + 3] = rgb
    return RgbImage(width, height, bytes(pixels))


RED, GREEN, BLUE = b"\xff\x00\x00", b"\x00\xff\x00", b"\x00\x00\xff"


def test_region_parse_and_print() -> None:
    region = Region.parse("10, 20,30,40")
    assert region == Region(10, 20, 30, 40)
    assert str(region) == "10,20,30,40"


@pytest.mark.parametrize("text", ["1,2,3", "1,2,3,4,5", "a,2,3,4", "-1,2,3,4", "1,2,0,4"])
def test_region_parse_refuses(text: str) -> None:
    with pytest.raises(ValueError, match="region"):
        Region.parse(text)


def test_region_clip_and_contains() -> None:
    assert Region(5, 5, 100, 100).clip(20, 10) == Region(5, 5, 15, 5)
    with pytest.raises(ValueError, match="outside"):
        Region(30, 0, 5, 5).clip(20, 10)
    assert Region(0, 0, 10, 10).contains(Region(2, 2, 8, 8))
    assert not Region(0, 0, 10, 10).contains(Region(2, 2, 9, 8))
    assert Region(0, 0, 9, 2).cursor_sized
    assert Region(0, 0, 2, 16).cursor_sized
    assert not Region(0, 0, 17, 2).cursor_sized


def test_crop() -> None:
    image = canvas(4, 3, {(1, 1): RED, (2, 1): GREEN, (2, 2): BLUE})
    assert crop(image, None) is image
    assert crop(image, Region(1, 1, 2, 2)) == RgbImage(2, 2, RED + GREEN + bytes(3) + BLUE)


def test_diff_box() -> None:
    before = canvas(20, 10)
    assert diff_box(before, before) is None
    after = canvas(20, 10, {(3, 2): RED, (7, 5): GREEN})
    assert diff_box(before, after) == Region(3, 2, 5, 4)
    assert diff_box(before, after, Region(5, 0, 15, 10)) == Region(7, 5, 1, 1)
    assert diff_box(before, after, Region(10, 0, 10, 10)) is None
    assert diff_box(before, after, Region(30, 0, 5, 5)) is None  # off this screen: nothing there
    # one byte of one channel is enough, at both ends of a row
    edges = canvas(20, 10, {(0, 0): b"\x00\x00\x01", (19, 0): b"\x01\x00\x00"})
    assert diff_box(before, edges) == Region(0, 0, 20, 1)
    assert diff_box(before, canvas(10, 10)) == Region(0, 0, 10, 10)


def test_find() -> None:
    template = RgbImage(2, 2, RED + GREEN + BLUE + RED)
    image = canvas(
        10, 8, {(5, 3): RED, (6, 3): GREEN, (5, 4): BLUE, (6, 4): RED, (1, 1): RED, (2, 1): GREEN}
    )
    assert find(image, template) == (5, 3)
    assert find(image, template, Region(0, 0, 6, 8)) is None
    assert find(image, template, Region(4, 2, 4, 4)) == (5, 3)
    assert find(image, RgbImage(11, 1, bytes(33))) is None
    assert find(image, template, Region(20, 0, 4, 4)) is None  # off this screen: not shown


def test_find_ignores_matches_across_pixel_boundaries() -> None:
    # The template's bytes occur shifted by one byte; only a whole-pixel match counts.
    template = RgbImage(1, 1, b"\x00\xff\x00")
    image = canvas(3, 1, {(0, 0): b"\x00\x00\xff", (1, 0): b"\x00\x00\x00"})
    assert find(image, template) is None
