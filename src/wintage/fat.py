"""FAT disks and floppies as files on this computer, read and written with mtools.

Making the hard disk of a new machine here takes seconds. The same in its DOS, with FDISK, FORMAT
and COPY from the CD, takes minutes, and FDISK wants a reboot in between.
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
from typing import TYPE_CHECKING

from wintage.qemu import LaunchError

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

SECTOR = 512
TABLE = 446  # where the partition table starts in the first sector
SIGNATURE = b"\x55\xaa"
FAT_TYPES = (0x01, 0x04, 0x06, 0x0B, 0x0C, 0x0E)
FAT32_LBA = 0x0C
ACTIVE = 0x80
# As the BIOS of QEMU sees a disk of 2 GB, and as FDISK of Windows 98 lays it out.
HEADS = 128
TRACK = 63  # sectors, and the first track stays free
MAX_CYLINDERS = 1023  # what the table of a DOS disk can tell
CLUSTER = 8  # sectors: 4 KB, as FORMAT chooses it up to 8 GB
BACKUP = 6  # the copy of the boot sector is so many sectors after it
DRIVE = 0x40  # where the boot sector keeps the BIOS number of its drive. Setup leaves it alone, the
FIRST_DISK = 0x80  # boot code reads from that drive, and mformat writes 0 there: the floppy
MIN_BYTES = 512 * 1024 * 1024  # a smaller disk has too few of these clusters to be FAT32


def run(command: Sequence[str]) -> None:
    """Run mtools or qemu-img; a failure is a LaunchError with its message."""
    if shutil.which(command[0]) is None:
        package = "mtools" if command[0].startswith("m") else "qemu-utils"
        raise LaunchError(f"{command[0]} not found: install {package}")
    done = _run(command)
    if done.returncode != 0:
        raise LaunchError(f"{command[0]}: {done.stderr.strip()}")


def copy_all(image: str, pattern: str, to: Path) -> None:
    """Copy all files of this pattern from a disk to a folder here; that there are none is fine."""
    done = _run(["mcopy", "-n", "-i", image, pattern, str(to)])
    if done.returncode != 0 and not done.stderr.strip().endswith("not found"):
        raise LaunchError(f"mcopy: {done.stderr.strip()}")


def _run(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    environment = {**os.environ, "MTOOLS_SKIP_CHECK": "1"}  # Windows 98 geometry looks odd to it
    nobody = subprocess.DEVNULL  # mtools ask what to do with a name that is there: nobody answers
    return subprocess.run(
        command, stdin=nobody, capture_output=True, text=True, check=False, env=environment
    )


def first_partition(raw: Path) -> str:
    """Return the first partition of a raw disk, as mtools want it: ``file@@offset``."""
    with raw.open("rb") as disk:
        sector = disk.read(SECTOR)
    if sector[-2:] != SIGNATURE or sector[TABLE + 4] not in FAT_TYPES:
        raise LaunchError("the first partition of the disk is not FAT")
    (start,) = struct.unpack_from("<I", sector, TABLE + 8)
    return f"{raw}@@{SECTOR * start}"


def make_disk(raw: Path, size: str) -> str:
    """Make a raw disk with one empty FAT32 partition, active; return the partition.

    There is no boot code in it: the guest's own ``fdisk /mbr`` and setup write that.
    """
    run(["qemu-img", "create", "-q", "-f", "raw", str(raw), size])
    cylinders = min(raw.stat().st_size // (HEADS * TRACK * SECTOR), MAX_CYLINDERS)
    if raw.stat().st_size < MIN_BYTES:
        raise LaunchError(f"a disk of {size} is too small: 512M is the least")
    sectors = cylinders * HEADS * TRACK - TRACK
    last = cylinders - 1
    entry = struct.pack(
        "<8BII",
        *(ACTIVE, 1, 1, 0),  # from head 1, sector 1 of cylinder 0
        *(FAT32_LBA, HEADS - 1, TRACK | (last >> 8) << 6, last & 0xFF),
        *(TRACK, sectors),
    )
    with raw.open("r+b") as disk:
        disk.write((b"\0" * TABLE + entry).ljust(SECTOR - 2, b"\0") + SIGNATURE)
    partition = first_partition(raw)
    shape = ["-h", str(HEADS), "-s", str(TRACK), "-H", str(TRACK), "-T", str(sectors)]
    run(["mformat", "-i", partition, "-F", *shape, "-c", str(CLUSTER), "::"])
    with raw.open("r+b") as disk:
        for boot in (TRACK, TRACK + BACKUP):
            disk.seek(boot * SECTOR + DRIVE)
            disk.write(bytes([FIRST_DISK]))
    return partition


def make_folders(image: str, path: str) -> None:
    """Make a folder such as ``WINDOWS/OPTIONS`` and those above it, where they are missing."""
    parts = path.strip("/").split("/")
    for depth in range(1, len(parts) + 1):
        folder = "::" + "/".join(parts[:depth])
        if _run(["mdir", "-b", "-i", image, folder]).returncode != 0:
            run(["mmd", "-i", image, folder])


def put(image: str, files: Sequence[Path], to: str) -> None:
    """Copy files to a folder of a disk, or one file to a name; what is there is replaced."""
    run(["mcopy", "-o", "-i", image, *map(str, files), f"::{to}"])


def delete(image: str, names: Sequence[str]) -> None:
    """Delete files from the root folder of a disk; a name that is not there is an error."""
    run(["mdel", "-i", image, *(f"::{name}" for name in names)])
