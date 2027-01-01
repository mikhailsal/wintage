"""A throwaway run whose machine has stopped goes on: it boots again from its own disk.

QEMU ends when the guest switches itself off, but the run's folder stays until ``wintage down``, and
with it all that was written to the disk. What was only in the memory is gone, that of the ready
point the run came from too. So this is what switching a computer on again is: a boot, with the
same CD in the drive.

Nothing here deletes a run. One that cannot be started stays as it was.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import TYPE_CHECKING

from wintage.cddrive import NOW, is_ours, last_cd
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
    from pathlib import Path

    from wintage.machine import Machine
    from wintage.qemu import MachinePaths


@dataclass(frozen=True)
class CdDrive:
    """What is in the CD drive of a run that was started again."""

    cdrom: Path | None
    ours: bool = False  # the CD of a `put`
    lost: Path | None = None  # it was in the drive, and its file is gone

    def __str__(self) -> str:
        """Say it."""
        if self.lost:
            return f"nothing, for the CD that was there is gone: {self.lost}"
        return "the files of the last `put`" if self.ours else str(self.cdrom or "nothing")


def start_again(
    machine: Machine, base: MachinePaths, run: str, options: RunOptions | None = None
) -> CdDrive:
    """Boot a run that exists and is stopped; return what is in its CD drive.

    Other starts wait meanwhile: of two at once the second finds the run running.
    """
    options = options or RunOptions()
    paths, name = run_paths(base, run), f"{machine.name}@{run}"
    with no_starts(base):
        _check_stopped(name, paths, options)
        check_base_is_off(machine, base)
        if machine.disk and not paths.disk(machine.disk.file).is_file():
            raise LaunchError(f"{name} has no disk any more: `wintage down {name}` deletes it")
        advice = f"{name} is not started, and stays as it is; `wintage down {name}` deletes it"
        try:
            old = Record.read(paths.folder / RUN_RECORD)
        except LaunchError as error:  # an install that was cut off has none
            raise LaunchError(f"{error}: {advice}") from error
        drive = _drive(paths, old, options)
        record = old.booted_again(machine, None if drive.ours else drive.cdrom)
        record.check(machine, advice)
        _boot(
            dataclasses.replace(machine, vnc_display=options.vnc_display),
            paths,
            record,
            drive,
            options,
        )
    return drive


def _check_stopped(name: str, paths: MachinePaths, options: RunOptions) -> None:
    """Refuse a run that is not there, or is not ours to start, or is to begin anew."""
    if not paths.folder.is_dir():
        raise LaunchError(f"{name} was deleted just now: give the command again for a new one")
    if running_pid(paths) is not None:
        raise LaunchError(
            f"{name} runs already: go on with it, or delete it with `wintage down {name}` "
            "and start a new one"
        )
    if answers(paths):
        raise LaunchError(f"the QEMU of {name} runs, but {paths.pidfile} does not tell its pid")
    if is_owned(paths.folder):
        raise LaunchError(
            f"{name} belongs to a test or a build that still runs, and will delete it"
        )
    if options.ready is not None:
        raise LaunchError(
            f"{name} exists already, and its machine is stopped: `wintage up {name}` without a "
            f"ready point boots it again from its own disk; `wintage down {name}` deletes it, and "
            f"then it can start from {options.ready!r}"
        )


def _drive(paths: MachinePaths, record: Record, options: RunOptions) -> CdDrive:
    """Choose the CD: the one asked for, else the one that was in the drive at the end."""
    if options.cdrom is not None:
        return CdDrive(options.cdrom.resolve())
    cdrom = last_cd(paths, record.cd_file)
    if cdrom is not None and not cdrom.is_file():
        return CdDrive(None, lost=cdrom)
    return CdDrive(cdrom, ours=is_ours(paths, cdrom))


def _boot(
    machine: Machine, paths: MachinePaths, record: Record, drive: CdDrive, options: RunOptions
) -> None:
    """Start QEMU, then forget what was true of the last start only."""
    new = paths.folder / f"{RUN_RECORD}.new"  # a full disk must not cost the old one
    try:
        record.write(new)
        start(machine, paths, cdrom=drive.cdrom, boot_once=options.boot_once)
        new.replace(paths.folder / RUN_RECORD)
        (paths.folder / POINTER_SPOTS).unlink(missing_ok=True)
        # Not the proxy: the browser keeps that setting on the disk.
        if not drive.ours:
            (paths.scratch / NOW).unlink(missing_ok=True)
        # Left by a killed test, it is from now on a run of `wintage up`: nobody prunes it.
        (paths.folder / OWNER).unlink(missing_ok=True)
    except BaseException:
        stop(paths)
        new.unlink(missing_ok=True)
        raise
    note(paths, {"up": "again"})
