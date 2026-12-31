"""Read files off a CD image: ISO 9660, and the boot floppy of a bootable CD (El Torito).

Only what installation CDs of the nineties need: the plain 8.3 names (not those of Joliet or Rock
Ridge), and files in one piece. Nothing is mounted and no other program is needed.
"""

from __future__ import annotations

import struct
from contextlib import contextmanager
from dataclasses import dataclass
from io import SEEK_END
from typing import TYPE_CHECKING, BinaryIO

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

SECTOR = 2048
MAGIC = b"CD001"
_VOLUME = 16  # the sector of the primary volume descriptor
_BOOT_RECORD = 17
_ROOT = 156  # the record of the root folder in the volume descriptor
_RECORD = 34  # the shortest record: a name of one letter
_FOLDER = 0x02
_CONTINUED = 0x80
_EL_TORITO = b"EL TORITO SPECIFICATION"
_CATALOG = 0x47  # in the boot record: the sector of the boot catalog
_BOOTABLE = 0x88
FLOPPIES = {1: 1200 * 1024, 2: 1440 * 1024, 3: 2880 * 1024}  # media type -> size


class IsoError(ValueError):
    """Not a CD image, or not a file that is on it."""


@dataclass(frozen=True)
class Entry:
    """A file or a folder on the CD."""

    name: str
    sector: int
    size: int
    is_folder: bool
    in_pieces: bool = False


class IsoImage:
    """An open CD image."""

    def __init__(self, file: BinaryIO) -> None:
        """Take an open file and find the root folder."""
        self._file = file
        self._size = file.seek(0, SEEK_END)
        volume = self._read(_VOLUME, SECTOR)
        if volume[0] != 1 or volume[1:6] != MAGIC:
            raise IsoError("not a CD image (no ISO 9660 volume)")
        self._root = _entry(volume[_ROOT : _ROOT + _RECORD])

    def _read(self, sector: int, size: int) -> bytes:
        if sector * SECTOR + size > self._size:  # before the reading: a size may be any number
            raise IsoError("the CD image is cut off")
        self._file.seek(sector * SECTOR)
        return self._file.read(size)

    def _list(self, folder: Entry) -> Iterator[Entry]:
        data = self._read(folder.sector, folder.size)
        at = 0
        while at < len(data):
            length = data[at]
            if length == 0:  # records do not cross sectors: the rest of this one is empty
                at = (at // SECTOR + 1) * SECTOR
                continue
            if length < _RECORD or at + length > len(data):
                raise IsoError("a damaged folder in the CD image")
            entry = _entry(data[at : at + length])
            if entry.name not in {"\0", "\1"}:  # the folder itself and the one above
                yield entry
            at += length

    def find(self, path: str) -> Entry:
        """Return a file or a folder by its path (``WIN98/SETUP.EXE``, in any case; ``/``)."""
        entry = self._root
        if path == "/":
            return entry
        for part in path.upper().strip("/").split("/"):
            inside = self._list(entry) if entry.is_folder else iter(())
            found = next((each for each in inside if each.name.upper() == part), None)
            if found is None:
                raise IsoError(f"no {path} on the CD")
            entry = found
        return entry

    def files(self, folder: str) -> list[Entry]:
        """List the files of a folder, without its subfolders."""
        entry = self.find(folder)
        if not entry.is_folder:
            raise IsoError(f"{folder} on the CD is not a folder")
        return [each for each in self._list(entry) if not each.is_folder]

    def read(self, entry: Entry) -> bytes:
        """Return what is in a file."""
        if entry.in_pieces:
            raise IsoError(f"{entry.name} lies on the CD in several pieces")
        return self._read(entry.sector, entry.size)

    def boot_floppy(self) -> bytes:
        """Return the picture of a floppy that a computer boots from this CD."""
        record = self._read(_BOOT_RECORD, SECTOR)
        if record[0] != 0 or record[1:6] != MAGIC or not record[7:].startswith(_EL_TORITO):
            raise IsoError("the CD is not bootable")
        (catalog,) = struct.unpack_from("<I", record, _CATALOG)
        entry = self._read(catalog, SECTOR)[32:64]  # after the one that only tells it is a catalog
        size = FLOPPIES.get(entry[1] & 0x0F)
        if entry[0] != _BOOTABLE or size is None:
            raise IsoError("the CD does not boot from a floppy in it")
        (sector,) = struct.unpack_from("<I", entry, 8)
        return self._read(sector, size)


def _entry(record: bytes) -> Entry:
    sector, size = struct.unpack_from("<I4xI", record, 2)
    flags, length = record[25], record[32]
    name = record[33 : 33 + length].decode("latin-1")
    return Entry(
        name=name.partition(";")[0].rstrip("."),  # README.;1 is README
        sector=sector,
        size=size,
        is_folder=bool(flags & _FOLDER),
        in_pieces=bool(flags & _CONTINUED),
    )


@contextmanager
def open_iso(path: Path) -> Iterator[IsoImage]:
    """Open a CD image for the length of a ``with`` block."""
    with path.open("rb") as file:
        try:
            yield IsoImage(file)
        except IsoError as error:
            raise IsoError(f"{path}: {error}") from error
