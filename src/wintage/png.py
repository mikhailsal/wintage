"""PPM (what QEMU's ``screendump`` writes) to PNG with the standard library only."""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PPM_HEADER_FIELDS = 4  # magic, width, height, maximum sample value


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
