"""PPM (what QEMU's ``screendump`` writes) to PNG with the standard library only."""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PPM_HEADER_FIELDS = 4  # magic, width, height, maximum sample value
_RGBA = 4
_PNG_BYTES_PER_PIXEL = {2: 3, 6: _RGBA}  # colour type: RGB, RGBA
_PNG_LAST_FILTER = 4  # Paeth
_PNG_DEPTH = 8  # bits per channel: the only depth decode_png reads
_MAX_SIDE = 4096  # no emulated screen comes near; a small file can claim to be huge
MAX_FILE = 64 * 1024 * 1024  # bytes: more than a picture of _MAX_SIDE in both directions


@dataclass(frozen=True)
class RgbImage:
    """Pixels as packed 8-bit RGB rows, top row first."""

    width: int
    height: int
    pixels: bytes

    def __post_init__(self) -> None:
        """Refuse pixel data of the wrong length."""
        expected = self.width * self.height * 3
        if len(self.pixels) != expected:
            raise ValueError(f"{len(self.pixels)} bytes of pixels, expected {expected}")


def _ppm_header_fields(data: bytes) -> tuple[list[bytes], int]:
    """Return the four header fields of a binary PPM and the offset of the pixels."""
    fields: list[bytes] = []
    pos = 0
    while len(fields) < _PPM_HEADER_FIELDS:
        if pos >= len(data):
            raise ValueError("PPM header ends early")
        byte = data[pos : pos + 1]
        if byte.isspace():
            pos += 1
        elif byte == b"#":
            end = data.find(b"\n", pos)
            pos = len(data) if end < 0 else end + 1
        else:
            start = pos
            while pos < len(data) and not data[pos : pos + 1].isspace():
                pos += 1
            fields.append(data[start:pos])
    return fields, pos + 1  # exactly one whitespace byte ends the header


def parse_ppm(data: bytes) -> RgbImage:
    """Read a binary (P6) PPM with 8-bit samples."""
    fields, offset = _ppm_header_fields(data)
    magic, width, height, maxval = fields[0], int(fields[1]), int(fields[2]), int(fields[3])
    if magic != b"P6":
        raise ValueError(f"not a binary PPM: {magic!r}")
    if maxval != 255:  # noqa: PLR2004 - the only depth QEMU writes
        raise ValueError(f"unsupported PPM depth: {maxval}")
    return RgbImage(width, height, data[offset : offset + width * height * 3])


def _paeth(left: int, up: int, corner: int) -> int:
    guess = left + up - corner
    distances = (abs(guess - left), abs(guess - up), abs(guess - corner))
    if distances[0] <= distances[1] and distances[0] <= distances[2]:
        return left
    return up if distances[1] <= distances[2] else corner


def _unfilter(kind: int, line: bytearray, prior: bytes, bpp: int) -> None:
    """Undo one row's PNG filter in place (the five filters of the PNG standard)."""
    if kind == 0:
        return
    if kind > _PNG_LAST_FILTER:
        raise ValueError(f"unknown PNG filter {kind}")
    for i in range(len(line)):
        left = line[i - bpp] if i >= bpp else 0
        corner = prior[i - bpp] if i >= bpp else 0
        predictor = (
            left,
            prior[i],
            (left + prior[i]) >> 1,
            _paeth(left, prior[i], corner),
        )[kind - 1]
        line[i] = (line[i] + predictor) & 0xFF


def _png_chunks(data: bytes) -> dict[bytes, list[bytes]]:
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError("not a PNG file")
    chunks: dict[bytes, list[bytes]] = {}
    pos = len(PNG_SIGNATURE)
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos : pos + 8])
        end = pos + 8 + length
        if end + 4 > len(data):
            raise ValueError(f"PNG chunk {kind!r} runs past the end of the file")
        payload = data[pos + 8 : end]
        if zlib.crc32(kind + payload) & 0xFFFFFFFF != int.from_bytes(data[end : end + 4], "big"):
            raise ValueError(f"PNG chunk {kind!r} fails its CRC check")
        chunks.setdefault(kind, []).append(payload)
        pos = end + 4
        if kind == b"IEND":
            break
    if b"IHDR" not in chunks or b"IDAT" not in chunks:
        raise ValueError("PNG file without IHDR or IDAT")
    return chunks


def decode_png(data: bytes) -> RgbImage:
    """Read an 8-bit RGB or RGBA PNG without interlacing (alpha is dropped).

    Enough for templates cut from screenshots by wintage or by an image editor.
    """
    chunks = _png_chunks(data)
    try:
        header = struct.unpack(">IIBBBBB", chunks[b"IHDR"][0])
    except struct.error as error:
        raise ValueError(f"damaged PNG: {error}") from error
    width, height, depth, colour, _, _, interlace = header
    if depth != _PNG_DEPTH or colour not in _PNG_BYTES_PER_PIXEL or interlace:
        raise ValueError(f"unsupported PNG: depth {depth}, colour type {colour}, interlace")
    if not (0 < width <= _MAX_SIDE and 0 < height <= _MAX_SIDE):
        raise ValueError(f"PNG empty or too large: {width}x{height}")
    bpp = _PNG_BYTES_PER_PIXEL[colour]
    stride = width * bpp
    inflater = zlib.decompressobj()
    try:  # one byte more than there should be: enough to come to the checksum at the end
        raw = inflater.decompress(b"".join(chunks[b"IDAT"]), height * (stride + 1) + 1)
    except zlib.error as error:
        raise ValueError(f"damaged PNG: {error}") from error
    if len(raw) < height * (stride + 1):
        raise ValueError("PNG pixel data ends early")
    if len(raw) > height * (stride + 1) or not inflater.eof:
        raise ValueError("damaged PNG: more pixel data than pixels, or no checksum after it")
    rows: list[bytes] = []
    prior = bytes(stride)
    for row in range(height):
        start = row * (stride + 1)
        line = bytearray(raw[start + 1 : start + 1 + stride])
        _unfilter(raw[start], line, prior, bpp)
        prior = bytes(line)
        rows.append(prior)
    pixels = b"".join(rows)
    if bpp == _RGBA:
        rgb = bytearray(width * height * 3)
        for channel in range(3):
            rgb[channel::3] = pixels[channel::4]
        pixels = bytes(rgb)
    return RgbImage(width, height, pixels)


def read_png(file: Path) -> RgbImage:
    """Read a PNG file, but no pipe or device, which may never end, and nothing huge."""
    if not file.is_file():
        raise ValueError(f"no picture at {file}")
    if file.stat().st_size > MAX_FILE:
        raise ValueError(f"{file} is too large for a picture of a screen")
    return decode_png(file.read_bytes())


def _chunk(kind: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(kind + payload) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)


def encode_png(image: RgbImage) -> bytes:
    """Encode as an 8-bit RGB PNG, no filtering (screens compress well without it)."""
    stride = image.width * 3
    rows = b"".join(
        b"\x00" + image.pixels[row * stride : (row + 1) * stride] for row in range(image.height)
    )
    header = struct.pack(">IIBBBBB", image.width, image.height, 8, 2, 0, 0, 0)
    return (
        PNG_SIGNATURE
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(rows, 6))
        + _chunk(b"IEND", b"")
    )


def save_png(image: RgbImage, out: Path) -> tuple[int, int]:
    """Write the image as PNG; returns (width, height)."""
    out.write_bytes(encode_png(image))
    return image.width, image.height
