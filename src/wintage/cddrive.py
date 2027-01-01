"""The CD drive of a running machine: files of this computer for the guest, and its own CD back.

``put`` makes a CD image of the files and changes the CD, as a person would: the files are on the
drive (D: with one hard disk) at once, and nothing in the guest has to download or unpack anything.
They are read only there: a program that writes next to itself has to be copied to the hard disk
first. A window of the drive that was open closes, or shows the old files until it is refreshed.
"""

from __future__ import annotations

import contextlib
import json
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.discmaking import make_disc, name_of
from wintage.qemu import LaunchError
from wintage.qmp import QmpError

if TYPE_CHECKING:
    from collections.abc import Sequence

    from wintage.pointer import Sleep
    from wintage.qemu import MachinePaths
    from wintage.vm import Vm

CD_DEVICE = "ide1-cd0"  # QEMU's name for the drive qemu.py puts the CD into
OURS = "put-*.iso"
BEFORE = "cd-before.json"  # which CD was in the drive before the files
NOW = "cd-now.json"  # which one is in it: QEMU cannot tell once it has ended. None if unknown
LOCKED_S = 10.0  # QEMU asks the guest to open the tray; a guest at work takes its time
SEEN_S = 4.0  # Windows 98 looks every 2-3 s, but not before the drive was first used
LOOK_S = 0.25
TAKEN_OUT = (
    "; the CD of the last `put` is out: a program started from it may stop with a read error, "
    "start it anew"
)


class NoCdError(LaunchError):
    """The CD in the drive cannot be changed as asked."""


@dataclass(frozen=True)
class Put:
    """What is in the drive now."""

    names: tuple[str, ...]  # in the root of the CD
    size: int
    seen: bool  # the guest has read of the CD since
    replaced: bool = False  # another CD of `put` was in the drive, and is out now

    def __str__(self) -> str:
        """Say it, with what to do if the guest has not looked."""
        said = f"in the CD drive: {', '.join(self.names)} ({self.size >> 10} KB in all); the guest "
        said += "has seen the new CD" if self.seen else "will read it when the drive is opened"
        return said + TAKEN_OUT if self.replaced else said


def cd_in_drive(vm: Vm) -> str | None:
    """Return the file that is the CD in the drive; None if there is none."""
    devices = vm.qmp.execute("query-block")
    for device in devices if isinstance(devices, list) else []:
        if device.get("device") == CD_DEVICE and "inserted" in device:
            return str(device["inserted"]["file"])
    return None


def last_cd(paths: MachinePaths, first: Path | None) -> tuple[Path | None, bool]:
    """Return the CD that was in the drive when the machine stopped, and whether that is sure.

    It started with ``first``. Nobody wrote it down if a change was cut off, or was made by an older
    wintage. Then a CD of ``put`` that is still there is the better guess: ``put --back`` mends it.
    """
    for name in (NOW, BEFORE):
        try:
            cdrom = json.loads((paths.scratch / name).read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):  # the latter: cut off by a full disk
            continue
        if name == BEFORE and (discs := list(paths.scratch.resolve().glob(OURS))):
            return max(discs, key=lambda disc: disc.stat().st_mtime_ns), False
        return None if cdrom is None else Path(cdrom), True
    return first, True


def note_cd(paths: MachinePaths, cdrom: str | None) -> None:
    """Write down which CD is in the drive."""
    (paths.scratch / NOW).unlink(missing_ok=True)
    (paths.scratch / NOW).write_text(json.dumps(cdrom), encoding="utf-8")


def is_ours(paths: MachinePaths, cdrom: str | Path | None) -> bool:
    """Tell whether it is a CD made by ``put``: it is deleted with the run."""
    if cdrom is None:
        return False
    file = Path(cdrom)
    return file.match(OURS) and file.parent == paths.scratch.resolve()


def put(vm: Vm, files: Sequence[Path], sleep: Sleep = time.sleep) -> Put:
    """Give the guest these files and folders on a CD; what ``put`` gave before is gone."""
    if not files:
        raise ValueError("put: which files?")
    now = cd_in_drive(vm)
    vm.paths.scratch.mkdir(exist_ok=True)
    disc = vm.paths.scratch.resolve() / OURS.replace("*", secrets.token_hex(4))
    try:
        size = make_disc(files, disc)
        if not is_ours(vm.paths, now):
            (vm.paths.scratch / BEFORE).write_text(json.dumps(now), encoding="utf-8")
        reads = _reads(vm)
        _change(vm, disc, sleep)
    finally:
        _delete_others(vm)
    end = time.monotonic() + SEEN_S
    while not (seen := _reads(vm) > reads) and time.monotonic() < end:
        sleep(LOOK_S)
    return Put(tuple(name_of(file) for file in files), size, seen, is_ours(vm.paths, now))


def put_back(vm: Vm, sleep: Sleep = time.sleep) -> str | None:
    """Take the CD with files out, and put in the one that was there before; return its file."""
    if not is_ours(vm.paths, now := cd_in_drive(vm)):
        raise NoCdError(f"no CD of `put` is in the drive, but {now or 'nothing'}")
    before = json.loads((vm.paths.scratch / BEFORE).read_text(encoding="utf-8"))
    cdrom = None if before is None else Path(before)
    if cdrom is not None and not cdrom.is_file():
        raise NoCdError(f"the CD that was in the drive is gone: {cdrom}")
    _change(vm, cdrom, sleep)
    _delete_others(vm)
    return before if cdrom else None


def _change(vm: Vm, disc: Path | None, sleep: Sleep) -> None:
    """Change the CD, and write down what is in the drive then.

    Meanwhile nothing is written there: whoever is killed here must not leave a wrong word.
    """
    (vm.paths.scratch / NOW).unlink(missing_ok=True)
    try:
        _ask_to_change(vm, disc, sleep)
    finally:
        if not vm.qmp.unanswered:  # else see _delete_others
            with contextlib.suppress(OSError, QmpError):  # then it stays unknown
                note_cd(vm.paths, cd_in_drive(vm))


def _ask_to_change(vm: Vm, disc: Path | None, sleep: Sleep) -> None:
    """Change the CD; a guest that has locked the tray is asked to open it, and may refuse."""
    end = time.monotonic() + LOCKED_S
    while True:
        try:
            if disc is None:
                vm.qmp.execute("eject", {"device": CD_DEVICE})
            else:
                change = {"device": CD_DEVICE, "filename": str(disc), "format": "raw"}
                vm.qmp.execute("blockdev-change-medium", change)
        except QmpError as error:
            if "locked" not in str(error):
                raise
            if time.monotonic() > end:
                raise NoCdError(f"a program in the guest holds the CD: {error}") from error
            sleep(LOOK_S)
        else:
            return


def _delete_others(vm: Vm) -> None:
    """Delete the CDs of ``put`` that are not in the drive any more.

    After an interrupt the answer to an old command may be on its way, and would be taken for that
    to the question what is in the drive. So nobody asks, and they stay until the next change.
    """
    if vm.qmp.unanswered:
        return
    now = cd_in_drive(vm)
    for disc in vm.paths.scratch.resolve().glob(OURS):
        if str(disc) != now:
            disc.unlink(missing_ok=True)


def _reads(vm: Vm) -> int:
    """Return how often the guest has read of the CD drive."""
    devices = vm.qmp.execute("query-blockstats")
    for device in devices if isinstance(devices, list) else []:
        if device.get("device") == CD_DEVICE:
            return int(device["stats"]["rd_operations"])
    return 0
