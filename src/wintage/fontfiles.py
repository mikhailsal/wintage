"""Get the bitmap fonts out of a machine's own disk, to read its screen with.

The fonts are a part of the owner's Windows, so they stay on this computer: in
``var/<machine>/fonts/``, which git ignores. The disk is only read, and only while the machine
is off. FAT is read with mtools.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.fonts import load_fonts
from wintage.pruning import owned
from wintage.qemu import LaunchError, running_pid

if TYPE_CHECKING:
    from wintage.machine import Machine
    from wintage.qemu import MachinePaths

SECTOR = 512
_PARTITION_TYPE = 446 + 4  # in the first entry of the partition table
_PARTITION_START = 446 + 8
_FAT_TYPES = (0x01, 0x04, 0x06, 0x0B, 0x0C, 0x0E)
WINDOWS = "::WINDOWS"
COPY_PREFIX = "fonts-"  # of the folder in the scratch one that holds a copy of the whole disk


class FontsMissingError(LaunchError):
    """The screen is in a graphics mode and there are no fonts to read it with."""


def fetch_fonts(machine: Machine, paths: MachinePaths) -> list[str]:
    """Copy the screen fonts from the machine's disk; returns the file names."""
    if machine.disk is None or not paths.disk(machine.disk.file).is_file():
        raise LaunchError(f"{machine.name} has no disk to take fonts from")
    if running_pid(paths) is not None:
        raise LaunchError(f"{machine.name} runs and may write to its disk: stop it first")
    if shutil.which("mcopy") is None:
        raise LaunchError("mcopy not found: install mtools")
    paths.scratch.mkdir(parents=True, exist_ok=True)
    with (
        tempfile.TemporaryDirectory(dir=paths.scratch, prefix=COPY_PREFIX) as folder,
        owned(Path(folder)),
    ):
        raw, files = Path(folder, "disk.raw"), Path(folder, "files")
        files.mkdir()
        disk = paths.disk(machine.disk.file)
        _run(["qemu-img", "convert", "-f", "qcow2", "-O", "raw", str(disk), str(raw)])
        image = f"{raw}@@{_partition_offset(raw)}"
        _run(["mcopy", "-n", "-i", image, f"{WINDOWS}/SYSTEM.INI", f"{files}/system.ini"])
        _run(["mcopy", "-n", "-i", image, f"{WINDOWS}/FONTS/*.FON", str(files)])
        large = _uses_large_fonts((files / "system.ini").read_text("latin-1"))
        chosen = Path(folder, "fonts")
        chosen.mkdir()
        for file in files.iterdir():
            name = file.name.lower()
            if name.endswith(".fon") and _belongs(name, large=large):
                file.rename(chosen / name)
        if not load_fonts(chosen, machine.codepage):
            raise LaunchError(f"no bitmap fonts in WINDOWS\\FONTS on {disk}")
        _replace_folder(paths.fonts, chosen)
    return sorted(file.name for file in paths.fonts.iterdir())


def _replace_folder(target: Path, source: Path) -> None:
    """Put a copy of a folder in place of the old fonts, which stay if anything fails.

    The old ones are deleted file by file, never as a tree: whatever else gets in there stays.
    """
    if os.path.lexists(target):
        _check_only_fonts(target, target)
    folder = Path(tempfile.mkdtemp(dir=target.parent, prefix="fonts-"))
    new, old = folder / "new", folder / "old"
    try:
        shutil.copytree(source, new)  # `source` may be on another file system: no rename from it
        if os.path.lexists(target):
            target.rename(old)
            _check_only_fonts(old, target)  # again: it may have changed during the copy
        new.rename(target)
    except BaseException:
        if os.path.lexists(old) and not os.path.lexists(target):
            old.rename(target)
        shutil.rmtree(new, ignore_errors=True)
        with contextlib.suppress(OSError):
            folder.rmdir()  # stays if what was moved aside is still in it
        raise
    if old.exists():
        for file in filter(_is_font, old.iterdir()):
            file.unlink()
        old.rmdir()  # fails, and says where, if there is something else by now
    folder.rmdir()


def _check_only_fonts(folder: Path, name: Path) -> None:
    """Refuse a folder `wintage fonts` did not make: even a disk may lie there."""
    if folder.is_symlink() or not folder.is_dir():
        raise LaunchError(f"{name} is not a folder: move it away first")
    others = sorted(file.name for file in folder.iterdir() if not _is_font(file))
    if others:
        raise LaunchError(f"{name} holds more than fonts: move {', '.join(others)} away first")


def _is_font(file: Path) -> bool:
    return file.suffix == ".fon" and file.is_file() and not file.is_symlink()


def _run(command: list[str]) -> None:
    environment = {**os.environ, "MTOOLS_SKIP_CHECK": "1"}  # Windows 98 geometry looks odd to it
    done = subprocess.run(command, capture_output=True, text=True, check=False, env=environment)
    if done.returncode != 0:
        raise LaunchError(f"{command[0]}: {done.stderr.strip()}")


def _partition_offset(raw: Path) -> int:
    """Return where the first partition starts, in bytes."""
    with raw.open("rb") as disk:
        table = disk.read(SECTOR)
    if table[-2:] != b"\x55\xaa" or table[_PARTITION_TYPE] not in _FAT_TYPES:
        raise LaunchError("the first partition of the disk is not FAT")
    return SECTOR * int.from_bytes(table[_PARTITION_START : _PARTITION_START + 4], "little")


def _uses_large_fonts(system_ini: str) -> bool:
    """Tell which set Windows draws with: "Large fonts" (120 dpi) or the usual one (96 dpi)."""
    lines = (line.replace(" ", "").lower() for line in system_ini.splitlines())
    return any(line.startswith("fonts.fon=8514") for line in lines)


def _belongs(name: str, *, large: bool) -> bool:
    """Leave out the other set: its letters are never on the screen and only cost time."""
    if large:
        return not (name.startswith("vga") or name.endswith("e.fon"))
    return not (name.startswith("8514") or name.endswith("f.fon"))
