"""A throwaway run whose machine has stopped goes on: it boots again from its own disk.

QEMU ends when the guest switches itself off, but the run's folder stays until ``wintage down``, and
with it all that was written to the disk. What was only in the memory is gone, that of the ready
point the run came from too. So this is what switching a computer on again is: a boot, with the
same CD in the drive.

Nothing here deletes a run. One that cannot be started stays as it was.
"""

from __future__ import annotations

import dataclasses
import os
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from wintage.cddrive import NOW, is_ours, last_cd, note_cd
from wintage.journal import note
from wintage.pointer import KNOWN as POINTER_SPOTS
from wintage.pruning import OWNER, is_owned
from wintage.qemu import LaunchError, running_pid, start, stop
from wintage.throwaway import (
    RUN_RECORD,
    Record,
    RunOptions,
    answers,
    check_base_is_off,
    no_starts,
    run_paths,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from wintage.machine import Machine
    from wintage.qemu import MachinePaths


@dataclass(frozen=True)
class CdDrive:
    """What is in the CD drive of a run that was started again."""

    cdrom: Path | None
    ours: bool = False  # the CD of a `put`
    sure: bool = True  # else the change was cut off, and the CD from before may have been in
    lost: Path | None = None  # it was in the drive, and its file is gone

    def __str__(self) -> str:
        """Say it."""
        if self.lost:
            return f"nothing, for the CD that was there is gone: {self.lost}"
        if not self.ours:
            return str(self.cdrom or "nothing")
        files = "the files of the last `put`"
        if self.sure:
            return files
        return (
            f"{files}, as far as can be told (`wintage put ... --back` puts in the CD from before)"
        )


def start_again(
    machine: Machine, base: MachinePaths, run: str, options: RunOptions | None = None
) -> CdDrive:
    """Boot a run that exists and is stopped; return what is in its CD drive.

    Other starts wait meanwhile: of two at once the second finds the run running.
    """
    options = options or RunOptions()
    paths, name = run_paths(base, run), f"{machine.name}@{run}"
    with no_starts(base):
        _check_stopped(name, paths)
        old = check_can_start(machine, name, paths)
        if options.ready is not None:
            raise LaunchError(
                f"{name} exists already, and its machine is stopped: `wintage up {name}` without a "
                f"ready point boots it again from its own disk; `wintage down {name}` deletes it, "
                f"and then it can start from {options.ready!r}"
            )
        check_base_is_off(machine, base)
        drive = _drive(paths, old, options)
        # The CD of `put` goes with the next one: the record keeps that from before.
        record = old.booted_again(machine, old.cd_file if drive.ours else drive.cdrom)
        machine = dataclasses.replace(machine, vnc_display=options.vnc_display)
        _boot(machine, paths, record, drive, options)
    return drive


def _check_stopped(name: str, paths: MachinePaths) -> None:
    """Refuse a run that is not there, or that runs."""
    if not paths.folder.is_dir():
        raise LaunchError(f"{name} was deleted just now: give the command again for a new one")
    if running_pid(paths) is not None:
        raise LaunchError(
            f"{name} runs already: go on with it, or delete it with `wintage down {name}` "
            "and start a new one"
        )
    if answers(paths):
        raise LaunchError(f"the QEMU of {name} runs, but {paths.pidfile} does not tell its pid")


def check_can_start(machine: Machine, name: str, paths: MachinePaths) -> Record:
    """Return the record of a stopped run; a LaunchError says why it cannot boot again."""
    if is_owned(paths.folder):
        raise LaunchError(
            f"{name} belongs to a test or a build that still runs, and will delete it"
        )
    if machine.disk and not paths.disk(machine.disk.file).is_file():
        raise LaunchError(f"{name} has no disk any more: `wintage down {name}` deletes it")
    advice = f"{name} cannot start again, and stays as it is; `wintage down {name}` deletes it"
    try:
        record = Record.read(paths.folder / RUN_RECORD)
    except LaunchError as error:  # an install that was cut off has none
        raise LaunchError(f"{error}: {advice}") from error
    # A boot takes any CD and any QEMU, unlike the memory of a ready point.
    dataclasses.replace(record.booted_again(machine, None), cdrom=None).check(machine, advice)
    return record


def _drive(paths: MachinePaths, record: Record, options: RunOptions) -> CdDrive:
    """Choose the CD: the one asked for, else the one that was in the drive at the end."""
    if options.cdrom is not None:
        return CdDrive(options.cdrom.resolve())
    cdrom, sure = last_cd(paths, record.cd_file)
    if cdrom is not None and not cdrom.is_file():
        return CdDrive(None, lost=cdrom)
    return CdDrive(cdrom, ours=is_ours(paths, cdrom), sure=sure)


def _boot(
    machine: Machine, paths: MachinePaths, record: Record, drive: CdDrive, options: RunOptions
) -> None:
    """Forget what was true of the last start only, and start QEMU."""
    saved, pointer = paths.folder / RUN_RECORD, paths.folder / POINTER_SPOTS
    owner, cd = paths.folder / OWNER, paths.scratch / NOW
    new = paths.folder / f"{RUN_RECORD}.new"  # a full disk must not cost the old one
    with _all_or_nothing(paths, (saved, pointer, owner, cd)):
        try:
            record.write(new)
            new.replace(saved)
        finally:
            new.unlink(missing_ok=True)
        pointer.unlink(missing_ok=True)
        # Not the proxy: the browser keeps that setting on the disk.
        paths.scratch.mkdir(exist_ok=True)
        note_cd(paths, None if drive.cdrom is None else str(drive.cdrom))
        # Left by a killed test, it is from now on a run of `wintage up`: nobody prunes it.
        owner.unlink(missing_ok=True)
        # The last step: once QEMU is up, others may change the CD and write that down.
        start(machine, paths, cdrom=drive.cdrom, boot_once=options.boot_once)
    note(paths, {"up": "again"})


@contextmanager
def _all_or_nothing(paths: MachinePaths, files: Sequence[Path]) -> Iterator[None]:
    """If the start fails or is interrupted, stop QEMU and put these files back.

    The old ones wait under a second name: that needs no space on a full disk.
    """
    kept = {file: file.with_name(f"{file.name}.old") for file in files}
    for file, old in kept.items():
        old.unlink(missing_ok=True)  # of a command that was killed
        if file.exists():
            os.link(file, old)
    try:
        yield
    except BaseException:
        stop(paths)
        for file, old in kept.items():
            if old.exists():
                old.replace(file)  # does nothing if both are still the same file
                old.unlink(missing_ok=True)
            else:
                file.unlink(missing_ok=True)
        raise
    for old in kept.values():
        old.unlink(missing_ok=True)
