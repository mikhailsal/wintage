"""PPM screen dumps converted to PNG."""

from __future__ import annotations

import struct
import tracemalloc
import zlib

import pytest

from wintage.png import PNG_SIGNATURE, RgbImage, decode_png, encode_png, parse_ppm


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


def png_chunk(kind: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(kind + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)


def png_header(width: int, height: int, colour: int) -> bytes:
    return png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, colour, 0, 0, 0))


def png_from_rows(width: int, height: int, colour: int, rows: list[bytes]) -> bytes:
    """A PNG whose rows (filter byte first) are given as they are stored."""
    data = png_chunk(b"IDAT", zlib.compress(b"".join(rows)))
    return PNG_SIGNATURE + png_header(width, height, colour) + data + png_chunk(b"IEND", b"")


def test_decodes_what_it_encodes() -> None:
    image = RgbImage(3, 2, bytes(range(18)))
    assert decode_png(encode_png(image)) == image


@pytest.mark.parametrize("kind", [1, 2, 3, 4])
def test_decodes_every_filter(kind: int) -> None:
    # Row 2 is stored filtered against row 1; the decoder must give back these pixels.
    first = bytes([10, 20, 30, 40, 50, 60])
    second = bytes([15, 25, 35, 90, 80, 70])

    def predictor(i: int) -> int:
        left = second[i - 3] if i >= 3 else 0
        corner = first[i - 3] if i >= 3 else 0
        up = first[i]
        if kind == 1:
            return left
        if kind == 2:
            return up
        if kind == 3:
            return (left + up) >> 1
        guess = left + up - corner
        options = sorted((abs(guess - v), n, v) for n, v in enumerate((left, up, corner)))
        return options[0][2]

    stored = bytes((second[i] - predictor(i)) & 0xFF for i in range(6))
    png = png_from_rows(2, 2, 2, [b"\x00" + first, bytes([kind]) + stored])
    assert decode_png(png) == RgbImage(2, 2, first + second)


def test_drops_alpha() -> None:
    png = png_from_rows(2, 1, 6, [b"\x00" + bytes([1, 2, 3, 255, 4, 5, 6, 0])])
    assert decode_png(png) == RgbImage(2, 1, bytes([1, 2, 3, 4, 5, 6]))


def flipped(data: bytes, at: int) -> bytes:
    """The data with one bit changed at the given byte."""
    return data[:at] + bytes([data[at] ^ 1]) + data[at + 1 :]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"GIF89a", "not a PNG"),
        (png_from_rows(1, 1, 0, [b"\x00\x00"]), "unsupported PNG"),
        (png_from_rows(100_000, 100_000, 2, [b"\x00"]), "too large"),
        (png_from_rows(1, 4097, 2, [bytes(4)] * 4097), "too large"),
        (png_from_rows(0, 1, 2, [b"\x00"]), "empty"),
        (png_from_rows(1, 0, 2, []), "empty"),
        (png_from_rows(1, 1, 2, [bytes(5)]), "more pixel data than pixels"),
        (png_from_rows(1, 1, 2, [b"\x07\x00\x00\x00"]), "unknown PNG filter"),
        (png_from_rows(2, 2, 2, [b"\x00" + bytes(6)]), "ends early"),
        (
            PNG_SIGNATURE + png_header(1, 1, 2) + png_chunk(b"IDAT", zlib.compress(bytes(4))[:-4]),
            "no checksum after it",
        ),
        (PNG_SIGNATURE + png_header(1, 1, 2), "without IHDR or IDAT"),
        (PNG_SIGNATURE + png_header(1, 1, 2) + png_chunk(b"IDAT", b"not zlib"), "damaged PNG"),
        (PNG_SIGNATURE + png_chunk(b"IHDR", bytes(4)) + png_chunk(b"IDAT", b""), "damaged PNG"),
        (png_from_rows(1, 1, 2, [b"\x00" + bytes(3)])[:-20], "runs past the end"),
        (flipped(png_from_rows(1, 1, 2, [b"\x00" + bytes(3)]), 24), "CRC"),
    ],
)
def test_refuses_a_png_it_cannot_read(data: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        decode_png(data)


def test_a_small_file_cannot_fill_the_memory() -> None:
    bomb = png_from_rows(1, 1, 2, [bytes(50_000_000)])
    tracemalloc.start()
    try:
        with pytest.raises(ValueError, match="more pixel data than pixels"):
            decode_png(bomb)
        assert tracemalloc.get_traced_memory()[1] < 5_000_000
    finally:
        tracemalloc.stop()
