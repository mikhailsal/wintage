"""PPM screen dumps converted to PNG."""

from __future__ import annotations

import struct
import zlib

import pytest

from wintage.png import PNG_SIGNATURE, RgbImage, encode_png, parse_ppm


def chunks(png: bytes) -> list[tuple[bytes, bytes]]:
    assert png.startswith(PNG_SIGNATURE)
    out = []
    pos = len(PNG_SIGNATURE)
    while pos < len(png):
        (length,) = struct.unpack(">I", png[pos : pos + 4])
        kind = png[pos + 4 : pos + 8]
        payload = png[pos + 8 : pos + 8 + length]
        (crc,) = struct.unpack(">I", png[pos + 8 + length : pos + 12 + length])
        assert crc == zlib.crc32(kind + payload) & 0xFFFFFFFF
        out.append((kind, payload))
        pos += 12 + length
    return out


def test_reads_qemu_style_ppm() -> None:
    pixels = bytes(range(2 * 3 * 3))
    image = parse_ppm(b"P6\n2 3\n255\n" + pixels)
    assert (image.width, image.height, image.pixels) == (2, 3, pixels)


def test_reads_ppm_with_comments_and_odd_spacing() -> None:
    image = parse_ppm(b"P6 # made by hand\n1\t1 # one pixel\n255 \xff\x00\x10")
    assert image.pixels == b"\xff\x00\x10"


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"P3\n1 1\n255\n0 0 0", "not a binary PPM"),
        (b"P6\n1 1\n65535\n" + b"\x00" * 6, "unsupported PPM depth"),
        (b"P6\n1 1", "header ends early"),
        (b"P6\n2 2\n255\n\x00\x00\x00", "bytes of pixels"),
    ],
)
def test_refuses_what_it_cannot_read(data: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_ppm(data)


def test_png_holds_the_same_pixels() -> None:
    pixels = bytes([10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120])
    png = encode_png(RgbImage(2, 2, pixels))
    kinds = [kind for kind, _ in chunks(png)]
    assert kinds == [b"IHDR", b"IDAT", b"IEND"]
    header = dict(chunks(png))[b"IHDR"]
    assert struct.unpack(">IIBBBBB", header) == (2, 2, 8, 2, 0, 0, 0)
    raw = zlib.decompress(dict(chunks(png))[b"IDAT"])
    assert raw == b"\x00" + pixels[:6] + b"\x00" + pixels[6:]
