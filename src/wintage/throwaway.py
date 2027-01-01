"""Throwaway runs: a machine on a temporary layer over its base disk, deleted afterwards.

A run keeps its state in ``var/<machine>/runs/<run>/``. Its disk is a qcow2 overlay, so the
base disk is only read; several runs can share it at the same time.

A ready point (``var/<machine>/ready/<tag>/``) is a run frozen at a useful moment, such as an
idle desktop: its disk layer plus the machine's memory (a QEMU migration to a file). A run
started from it goes on from that moment and skips the boot. Memory fits only the disks, the CD
and the hardware it was made with: a run records them when it starts, a ready point keeps the
record in ``ready.json``, and memory whose files or definition have changed since is refused.
If the run was clicked in, its ``pointer.json`` goes along, and the next runs click at once.
"""

from __future__ import annotations

import contextlib
import dataclasses
import fcntl
import json
import secrets
import shutil
import socket
import subprocess
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.cddrive import cd_in_drive, is_ours
from wintage.machine import NAME_PATTERN
from wintage.pagelink import PROXY
from wintage.pointer import KNOWN as POINTER_SPOTS
from wintage.pruning import is_left, owned
from wintage.qemu import LaunchError, MachinePaths, machine_paths, running_pid, start, stop
from wintage.turns import stand_still, stands_still
from wintage.vm import connect

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from wintage.machine import Machine
    from wintage.vm import Vm

RUNS = "runs"
READY = "ready"
LAYER = "disk.qcow2"
RUN_RECORD = "run.json"
PRIVATE = 0o700  # a guest's memory and disk can hold passwords and cookies
LOCK = "throwaway.lock"
DELETE_TRIES = 5
# Fields of a definition that do not change the emulated computer.
NOT_HARDWARE = ("name", "description", "codepage", "vnc_display", "cdrom_media")


@dataclass(frozen=True)
class RunOptions:
    """How to start a run. A ready point brings its own CD and does not boot."""

    ready: str | None = None
    cdrom: Path | None = None
    boot_once: str | None = None
    vnc_display: int | None = None  # never the definition's: that one belongs to the base

    def __post_init__(self) -> None:
        """Refuse options that a ready point would silently ignore."""
        if self.ready is not None and (self.cdrom is not None or self.boot_once is not None):
            raise ValueError("a ready point goes on from saved memory: no CD or boot options")


@dataclass(frozen=True)
class ReadyPoint:
    """Files of a ready point."""

    folder: Path

    @property
    def disk(self) -> Path:
        """The disk layer, over the base disk."""
        return self.folder / LAYER

    @property
    def memory(self) -> Path:
        """The machine's memory and devices, as QEMU migrates them."""
        return self.folder / "memory"

    @property
    def record(self) -> Path:
        """What the memory fits."""
        return self.folder / "ready.json"


@dataclass(frozen=True)
class Record:
    """What a machine's memory fits: the hardware, every disk (the top one first), the CD."""

    hardware: dict[str, object]
    disks: list[dict[str, object]]
    cdrom: dict[str, object] | None

    def write(self, file: Path) -> None:
        """Save the record as JSON."""
        text = json.dumps(dataclasses.asdict(self), indent=2)
        file.write_text(text + "\n", encoding="utf-8")

    @classmethod
    def read(cls, file: Path) -> Record:
        """Load a record; a damaged one, or one of an older wintage, is a LaunchError."""
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
            return cls(*_checked_record(data["hardware"], data["disks"], data["cdrom"]))
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise LaunchError(f"cannot use {file} ({error!r})") from error

    @property
    def cd_file(self) -> Path | None:
        """The CD's file."""
        return Path(str(self.cdrom["file"])) if self.cdrom else None

    def booted_again(self, machine: Machine, cdrom: Path | None) -> Record:
        """Return the record of a new boot from the same disks: any CD and any QEMU will do.

        The CD may be out of the drive for one of ``put``. If its file is gone, what was known of it
        stays: another file that comes in its place is not to be taken for it.
        """
        hardware = {**self.hardware, "emulator": _emulator_version(machine)}
        known = self.cdrom if cdrom == self.cd_file else None
        if cdrom is not None and cdrom.is_file():
            known = _fingerprint(cdrom)
        return Record(hardware, self.disks, known)

    def check(self, machine: Machine, advice: str) -> None:
        """Refuse when the hardware or a file has changed since."""
        now = _hardware(machine)
        keys = now.keys() | self.hardware.keys()
        if changed := sorted(key for key in keys if now.get(key) != self.hardware.get(key)):
            raise LaunchError(f"{machine.name} changed since ({', '.join(changed)}): {advice}")
        for saved in [*self.disks, *([self.cdrom] if self.cdrom else [])]:
            file = Path(str(saved.get("file")))
            if not file.is_file() or _fingerprint(file) != saved:
                raise LaunchError(f"{file} changed since or is gone: {advice}")


def _checked_name(name: str, what: str) -> str:
    if not NAME_PATTERN.match(name):
        raise LaunchError(f"bad {what} name {name!r}: lowercase letters, digits, dashes")
    return name


def run_paths(base: MachinePaths, run: str) -> MachinePaths:
    """State folder of a run."""
    return machine_paths(base.folder / RUNS, _checked_name(run, "run"), base.folder)


def ready_point(base: MachinePaths, tag: str) -> ReadyPoint:
    """Files of a ready point, whether it exists or not."""
    return ReadyPoint(base.folder / READY / _checked_name(tag, "ready point"))


@contextmanager
def _locked(base: MachinePaths, how: int) -> Iterator[None]:
    """Let one command at a time change runs and ready points; starts share the lock.

    So a ready point is not replaced, and a run is not deleted, in the middle of a start.
    """
    base.folder.mkdir(parents=True, exist_ok=True)
    with (base.folder / LOCK).open("a") as lock:
        fcntl.flock(lock, how)
        yield


@contextmanager
def no_starts(base: MachinePaths) -> Iterator[None]:
    """Wait until the runs that are starting are up, and hold back others.

    A start holds the lock and then wants its run's monitor connection, so whoever needs both
    takes them in this order too.
    """
    with _locked(base, fcntl.LOCK_EX):
        yield


def subfolders(folder: Path) -> list[str]:
    """List the folders in a folder whose names could be of a machine, a run or a ready point."""
    if not folder.is_dir():
        return []
    return sorted(p.name for p in folder.iterdir() if p.is_dir() and NAME_PATTERN.match(p.name))


def run_names(base: MachinePaths) -> list[str]:
    """List the runs that exist, also those whose QEMU is gone."""
    return subfolders(base.folder / RUNS)


def ready_names(base: MachinePaths) -> list[str]:
    """List the ready points of a machine."""
    return subfolders(base.folder / READY)


def _qemu_img(*args: str) -> str:
    done = subprocess.run(["qemu-img", *args], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise LaunchError(f"qemu-img {args[0]}: {done.stderr.strip()}")
    return done.stdout


def _create_layer(layer: Path, under: Path) -> None:
    _qemu_img("create", "-q", "-f", "qcow2", "-b", str(under), "-F", "qcow2", str(layer))


def _disks_under(layer: Path) -> list[Path]:
    """Every disk a layer stands on, the nearest first. Works while QEMU has it open."""
    chain = json.loads(_qemu_img("info", "-U", "--backing-chain", "--output=json", str(layer)))
    return [Path(image["filename"]) for image in chain[1:]]


def _fingerprint(file: Path) -> dict[str, object]:
    """Tell a file that changed since; hashing gigabytes at every start would be slow."""
    stat = file.stat()
    return {"file": str(file), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def _checked_record(
    hardware: object, disks: object, cdrom: object
) -> tuple[dict[str, object], list[dict[str, object]], dict[str, object] | None]:
    """Return the parts of a record; a TypeError if they are none that wintage wrote."""
    if not isinstance(hardware, dict) or not isinstance(disks, list):
        raise TypeError("hardware or disks")
    cd = None if cdrom is None else _checked_fingerprint(cdrom)
    return hardware, [_checked_fingerprint(disk) for disk in disks], cd


def _checked_fingerprint(known: object) -> dict[str, object]:
    kinds = {"file": str, "size": int, "mtime_ns": int}
    if not isinstance(known, dict) or any(
        not isinstance(known.get(name), kind) for name, kind in kinds.items()
    ):
        raise TypeError(f"no fingerprint of a file: {known!r}")
    return known


def _emulator_version(machine: Machine) -> str:
    command = [machine.qemu.binary, "--version"]
    try:
        done = subprocess.run(command, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError) as error:
        raise LaunchError(f"cannot ask {machine.qemu.binary} for its version: {error}") from error
    return done.stdout.partition("\n")[0]


def _hardware(machine: Machine) -> dict[str, object]:
    fields = dataclasses.asdict(machine)
    hardware = {key: value for key, value in fields.items() if key not in NOT_HARDWARE}
    return {**hardware, "emulator": _emulator_version(machine)}


def _load_ready(machine: Machine, base: MachinePaths, tag: str) -> tuple[ReadyPoint, Path | None]:
    """Return a ready point and its CD, after checking that its memory still fits."""
    point = ready_point(base, tag)
    if not point.record.is_file():
        known = ", ".join(ready_names(base)) or "none"
        raise LaunchError(f"{machine.name} has no ready point {tag!r} (known: {known})")
    advice = f"make the ready point {tag!r} again"
    try:
        record = Record.read(point.record)
    except LaunchError as error:
        raise LaunchError(f"{error}: {advice}") from error
    record.check(machine, advice)
    return point, record.cd_file


def check_base_is_off(machine: Machine, base: MachinePaths) -> None:
    """Refuse to start a run while the disk under it may change."""
    if running_pid(base) is not None:
        raise LaunchError(f"{machine.name} itself runs and may write to its disk: stop it first")


def start_run(
    machine: Machine,
    base: MachinePaths,
    run: str,
    options: RunOptions | None = None,
    *,
    claim: Callable[[Path], object] | None = None,
) -> MachinePaths:
    """Start a new throwaway run and return its state folder. Nothing is left if it fails.

    One that exists and has stopped goes on with :func:`wintage.again.start_again`.

    ``claim`` is called with the run's folder before anything runs in it.
    """
    options = options or RunOptions()
    check_base_is_off(machine, base)
    paths = run_paths(base, run)
    with _locked(base, fcntl.LOCK_SH):
        # Absolute: the ready point made from this run is used from other folders too.
        point, cdrom = None, options.cdrom.resolve() if options.cdrom else None
        under = base.disk(machine.disk.file) if machine.disk else None
        if options.ready is not None:
            point, cdrom = _load_ready(machine, base, options.ready)
            under = point.disk if machine.disk else None
        if under is not None and not under.is_file():
            raise LaunchError(f"{machine.name} has no disk yet ({under}): install it first")
        try:
            paths.folder.parent.mkdir(exist_ok=True)
            paths.folder.mkdir(mode=PRIVATE)
        except FileExistsError as error:
            raise LaunchError(f"run {run!r} of {machine.name} exists already") from error
        machine = dataclasses.replace(machine, vnc_display=options.vnc_display)
        try:
            if claim:
                claim(paths.folder)
            _prepare(machine, paths, under, cdrom)
            if point:
                _hand_on(point.folder, paths.folder)
            memory = point.memory if point else None
            start(machine, paths, cdrom=cdrom, boot_once=options.boot_once, incoming=memory)
        except BaseException:
            _delete(paths)
            raise
    return paths


def _prepare(machine: Machine, paths: MachinePaths, under: Path | None, cdrom: Path | None) -> None:
    """Create a run's disk layer and record what the run is made of, for ``save_ready``."""
    disks: list[Path] = []
    if under is not None and machine.disk is not None:
        layer = paths.disk(machine.disk.file)
        _create_layer(layer, under)
        disks = _disks_under(layer)
    Record(
        hardware=_hardware(machine),
        disks=[_fingerprint(disk) for disk in disks],
        cdrom=_fingerprint(cdrom) if cdrom else None,
    ).write(paths.folder / RUN_RECORD)


def _hand_on(old: Path, new: Path) -> None:
    """Copy what is known of the memory that goes on.

    That is where the pointer's place is, and which proxy the browser has been told.
    """
    for name in (POINTER_SPOTS, PROXY):
        with contextlib.suppress(FileNotFoundError):  # nobody has clicked yet, or there is no proxy
            shutil.copyfile(old / name, new / name)


def discard(base: MachinePaths, run: str) -> bool:
    """Stop a run and delete everything it wrote. False if there was no such run."""
    paths = run_paths(base, run)
    if not paths.folder.is_dir():
        return False
    with _locked(base, fcntl.LOCK_EX):
        if not paths.folder.is_dir():  # another command deleted it meanwhile
            return False
        _delete(paths)
    return True


def discard_left(base: MachinePaths, run: str) -> bool:
    """Delete a run whose program is gone. False if it is not such a run, or not any more."""
    paths = run_paths(base, run)
    if not is_left(paths.folder):
        return False
    with _locked(base, fcntl.LOCK_EX):
        if not is_left(paths.folder):  # another one of this name may have come meanwhile
            return False
        if running_pid(paths) is None and answers(paths):
            raise LaunchError(f"its QEMU runs, but {paths.pidfile} does not tell the pid")
        _delete(paths)
    return True


def answers(paths: MachinePaths) -> bool:
    """Tell whether a QEMU listens there, also one whose pid file is gone."""
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(1)
        try:
            client.connect(str(paths.qmp_socket))
        except (FileNotFoundError, ConnectionRefusedError):
            return False
        except OSError:  # too busy to tell
            return True
    return True


def _delete(paths: MachinePaths) -> None:
    stop(paths)
    for left in reversed(range(DELETE_TRIES)):
        try:
            shutil.rmtree(paths.folder)
        except OSError:  # another command may be writing its last words about the run
            if not left:
                raise
            time.sleep(0.05)
        else:
            return


def save_ready(vm: Vm, base: MachinePaths, tag: str, *, replace: bool = False) -> ReadyPoint:
    """Turn a run into a ready point. The run ends: its disk becomes the point's layer.

    If it cannot be done, the run goes on and an older point of this name stays.
    """
    with no_starts(base):
        return save_locked(vm, base, tag, replace=replace)


def save_locked(vm: Vm, base: MachinePaths, tag: str, *, replace: bool) -> ReadyPoint:
    """Do the same for a caller that is in :func:`no_starts` already."""
    if vm.paths.folder.parent != base.folder / RUNS:
        raise LaunchError("a ready point is made from a throwaway run, not from the base machine")
    point = ready_point(base, tag)
    old = point.folder.with_name(f".{tag}.old")
    if old.exists() and not point.folder.exists():
        old.rename(point.folder)  # an earlier replacement was cut off half-way
    if point.folder.exists() and not replace:
        raise LaunchError(f"ready point {tag!r} exists already")
    record = Record.read(vm.paths.folder / RUN_RECORD)
    if str(point.disk) in [disk["file"] for disk in record.disks]:
        message = f"this run stands on ready point {tag!r}: give the new one another name"
        raise LaunchError(message)
    record.check(vm.machine, "its memory fits no disk any more, start a new run")
    new = ReadyPoint(point.folder.with_name(f".{tag}.new"))
    layer = _freeze(vm, record, point, new)
    if layer is not None:
        layer.rename(new.disk)
    shutil.rmtree(old, ignore_errors=True)
    if point.folder.exists():
        point.folder.rename(old)
    new.folder.rename(point.folder)
    shutil.rmtree(old, ignore_errors=True)
    _delete(vm.paths)
    return point


def _freeze(vm: Vm, record: Record, point: ReadyPoint, new: ReadyPoint) -> Path | None:
    """Write a run's memory and record, stop it, return its disk layer. On failure it goes on."""
    layer = vm.paths.disk(vm.machine.disk.file) if vm.machine.disk else None
    cdrom = cd_in_drive(vm)
    if is_ours(vm.paths, cdrom):  # it goes with the run
        raise LaunchError("the CD in the drive is one of `put`: first `wintage put ... --back`")
    still = stands_still(vm)
    shutil.rmtree(new.folder, ignore_errors=True)
    new.folder.parent.mkdir(exist_ok=True)
    new.folder.mkdir(mode=PRIVATE)
    try:
        vm.save_memory(new.memory)
        _hand_on(vm.paths.folder, new.folder)
        # From here on QEMU does not write to the layer, so its size and time are final.
        top = [{**_fingerprint(layer), "file": str(point.disk)}] if layer else []
        # The run's own record of its CD: the file may have been replaced since the check.
        cd = record.cdrom if record.cdrom and record.cdrom["file"] == cdrom else None
        if cdrom and cd is None:
            cd = _fingerprint(Path(cdrom))
        Record(record.hardware, [*top, *record.disks], cd).write(new.record)
        vm.qmp.close()  # QEMU serves one client, and stop() needs the socket
        stop(vm.paths)
    except BaseException:
        shutil.rmtree(new.folder)
        vm.go_on()
        if still:  # between two turns
            stand_still(vm.qmp)
        raise
    return layer


@contextmanager
def throwaway(
    machine: Machine, base: MachinePaths, options: RunOptions | None = None
) -> Iterator[Vm]:
    """Run a machine on a throwaway layer for the length of a ``with`` block."""
    options = options or RunOptions()
    run = f"t{secrets.token_hex(4)}"
    with contextlib.ExitStack() as held:
        paths = start_run(
            machine, base, run, options, claim=lambda folder: held.enter_context(owned(folder))
        )
        try:
            # The base's VNC display is not this run's.
            own = dataclasses.replace(machine, vnc_display=options.vnc_display)
            with connect(own, paths) as vm:
                yield vm
        finally:
            discard(base, run)
