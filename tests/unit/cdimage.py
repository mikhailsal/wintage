"""A small CD image for tests: ISO 9660, with a boot floppy if asked."""

from __future__ import annotations

import struct
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

SECTOR = 2048
CATALOG_SECTOR = 19
FLOPPY_SECTOR = 20


def _record(name: bytes, sector: int, size: int, *, folder: bool) -> bytes:
    body = struct.pack("<BI4xI4x7xB6xB", 0, sector, size, 2 * folder, len(name)) + name
    body += b"\0" * (len(body) % 2 == 0)  # with the length in front, an even number of bytes
    return bytes([len(body) + 1]) + body


def _folder(records: list[bytes]) -> bytes:
    data = b""
    for record in records:
        if len(data) % SECTOR + len(record) > SECTOR:
            data += b"\0" * (-len(data) % SECTOR)
        data += record
    return data + b"\0" * (-len(data) % SECTOR)


class _Cd:
    def __init__(self, first: int) -> None:
        self.data = b""
        self.first = first

    def add(self, data: bytes) -> int:
        """Put data on the CD; returns its sector."""
        sector = self.first + len(self.data) // SECTOR
        self.data += data + b"\0" * (-len(data) % SECTOR)
        return sector

    def add_folder(self, files: Mapping[str, bytes]) -> tuple[int, int]:
        """Put a folder on the CD, what is in it first."""
        inside: dict[str, dict[str, bytes]] = {}
        records = [_record(b"\0", 0, SECTOR, folder=True), _record(b"\1", 0, SECTOR, folder=True)]
        for path, data in files.items():
            name, slash, rest = path.partition("/")
            if slash:
                inside.setdefault(name, {})[rest] = data
            else:
                sector = self.add(data)
                records.append(_record(f"{name};1".encode(), sector, len(data), folder=False))
        for name, below in inside.items():
            sector, size = self.add_folder(below)
            records.append(_record(name.encode(), sector, size, folder=True))
        data = _folder(records)
        return self.add(data), len(data)


def make_cd(files: Mapping[str, bytes], floppy: bytes = b"") -> bytes:
    """Return a CD image with these files (``WIN98/SETUP.EXE``) that boots from this floppy."""
    cd = _Cd(FLOPPY_SECTOR + -(-len(floppy) // SECTOR))
    sector, size = cd.add_folder(files)
    volume = b"\1CD001\1".ljust(156, b"\0") + _record(b"\0", sector, size, folder=True)
    boot, catalog = b"", b""
    if floppy:
        boot = b"\0CD001\1EL TORITO SPECIFICATION".ljust(0x47, b"\0") + bytes([CATALOG_SECTOR])
        catalog = b"\1".ljust(30, b"\0") + b"\x55\xaa" + b"\x88\x02".ljust(8, b"\0")
        catalog += struct.pack("<I", FLOPPY_SECTOR)
    head = [volume, boot, b"\xffCD001\1", catalog]
    start = b"\0" * 16 * SECTOR + b"".join(part.ljust(SECTOR, b"\0") for part in head)
    return start + floppy + b"\0" * (-len(floppy) % SECTOR) + cd.data
