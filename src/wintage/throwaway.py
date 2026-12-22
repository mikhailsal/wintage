"""Throwaway runs: a machine on a temporary layer over its base disk, deleted afterwards.

A run keeps its state in ``var/<machine>/runs/<run>/``. Its disk is a qcow2 overlay, so the
base disk is only read; several runs can share it at the same time.

A ready point (``var/<machine>/ready/<tag>/``) is a run frozen at a useful moment, such as an
idle desktop: its disk layer plus the machine's memory (a QEMU migration to a file). A run
started from it goes on from that moment and skips the boot. Memory fits only the disk and
the hardware it was saved with, so ``ready.json`` records both, and a ready point whose base
disk or definition has changed since is refused.
"""

from __future__ import annotations

import dataclasses
import json
import secrets
import shutil
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.machine import NAME_PATTERN
from wintage.qemu import LaunchError, MachinePaths, machine_paths, running_pid, start, stop
from wintage.vm import connect

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.machine import Machine
    from wintage.vm import Vm

RUNS = "runs"
READY = "ready"
LAYER = "disk.qcow2"
CD_DEVICE = "ide1-cd0"  # QEMU's name for the drive qemu.py puts the CD into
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
        """What the memory fits: hardware, CD, disks underneath."""
        return self.folder / "ready.json"


def _checked_name(name: str, what: str) -> str:
    if not NAME_PATTERN.match(name):
        raise LaunchError(f"bad {what} name {name!r}: lowercase letters, digits, dashes")
    return name


def run_paths(base: MachinePaths, run: str) -> MachinePaths:
    """State folder of a run."""
    return machine_paths(base.folder / RUNS, _checked_name(run, "run"))


def ready_point(base: MachinePaths, tag: str) -> ReadyPoint:
    """Files of a ready point, whether it exists or not."""
    return ReadyPoint(base.folder / READY / _checked_name(tag, "ready point"))


def _names(folder: Path) -> list[str]:
    if not folder.is_dir():
        return []
    return sorted(p.name for p in folder.iterdir() if p.is_dir() and NAME_PATTERN.match(p.name))


def run_names(base: MachinePaths) -> list[str]:
    """List the runs that exist, also those whose QEMU is gone."""
    return _names(base.folder / RUNS)


def ready_names(base: MachinePaths) -> list[str]:
    """List the ready points of a machine."""
    return _names(base.folder / READY)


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


def _fingerprint(disk: Path) -> dict[str, object]:
    """Tell a disk that changed since; hashing gigabytes at every start would be slow."""
    stat = disk.stat()
    return {"file": str(disk), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def _emulator_version(machine: Machine) -> str:
    done = subprocess.run(
        [machine.qemu.binary, "--version"], capture_output=True, text=True, check=True
    )
    return done.stdout.splitlines()[0]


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
    record = json.loads(point.record.read_text(encoding="utf-8"))
    again = f"make the ready point {tag!r} again"
    hardware = _hardware(machine)
    changed = sorted(
        key
        for key in hardware.keys() | record["hardware"].keys()
        if hardware.get(key) != record["hardware"].get(key)
    )
    if changed:
        raise LaunchError(f"{machine.name} changed since ({', '.join(changed)}): {again}")
    for saved in record["disks"]:
        disk = Path(saved["file"])
        if not disk.is_file() or _fingerprint(disk) != saved:
            raise LaunchError(f"{disk} changed since or is gone: {again}")
    cdrom = Path(record["cdrom"]) if record["cdrom"] else None
    if cdrom is not None and not cdrom.is_file():
        raise LaunchError(f"the CD of ready point {tag!r} is gone: {cdrom}")
    return point, cdrom


def start_run(
    machine: Machine, base: MachinePaths, run: str, options: RunOptions | None = None
) -> MachinePaths:
    """Start a throwaway run and return its state folder. Nothing is left if it fails."""
    options = options or RunOptions()
    paths = run_paths(base, run)
    if running_pid(base) is not None:
        raise LaunchError(f"{machine.name} itself runs and may write to its disk: stop it first")
    point, cdrom = None, options.cdrom
    under = base.disk(machine.disk.file) if machine.disk else None
    if options.ready is not None:
        point, cdrom = _load_ready(machine, base, options.ready)
        under = point.disk if machine.disk else None
    if under is not None and not under.is_file():
        raise LaunchError(f"{machine.name} has no disk yet ({under}): install it first")
    try:
        paths.folder.mkdir(parents=True)
    except FileExistsError as error:
        raise LaunchError(f"run {run!r} of {machine.name} exists already") from error
    machine = dataclasses.replace(machine, vnc_display=options.vnc_display)
    try:
        if under is not None and machine.disk is not None:
            _create_layer(paths.disk(machine.disk.file), under)
        memory = point.memory if point else None
        start(machine, paths, cdrom=cdrom, boot_once=options.boot_once, incoming=memory)
    except BaseException:
        discard(paths)
        raise
    return paths


def discard(paths: MachinePaths) -> bool:
    """Stop a run and delete everything it wrote. False if there was no such run."""
    if paths.folder.parent.name != RUNS:
        raise LaunchError(f"{paths.folder} is not a throwaway run: not deleting it")
    if not paths.folder.is_dir():
        return False
    stop(paths)
    shutil.rmtree(paths.folder)
    return True


def _cd_in_drive(vm: Vm) -> str | None:
    devices = vm.qmp.execute("query-block")
    for device in devices if isinstance(devices, list) else []:
        if device.get("device") == CD_DEVICE and "inserted" in device:
            return str(device["inserted"]["file"])
    return None


def save_ready(vm: Vm, base: MachinePaths, tag: str, *, replace: bool = False) -> ReadyPoint:
    """Turn a run into a ready point. The run ends: its disk becomes the point's layer."""
    if vm.paths.folder.parent != base.folder / RUNS:
        raise LaunchError("a ready point is made from a throwaway run, not from the base machine")
    point = ready_point(base, tag)
    if point.folder.exists() and not replace:
        raise LaunchError(f"ready point {tag!r} exists already")
    layer = vm.paths.disk(vm.machine.disk.file) if vm.machine.disk else None
    disks = _disks_under(layer) if layer else []
    if point.disk in disks:
        raise LaunchError(f"this run stands on ready point {tag!r}: give the new one another name")
    record = {
        "hardware": _hardware(vm.machine),
        "cdrom": _cd_in_drive(vm),
        "disks": [_fingerprint(disk) for disk in disks],
    }
    new = ReadyPoint(point.folder.with_name(f".{tag}.new"))
    shutil.rmtree(new.folder, ignore_errors=True)
    new.folder.mkdir(parents=True)
    try:
        vm.save_memory(new.memory)
    except BaseException:
        shutil.rmtree(new.folder)
        raise
    vm.qmp.close()  # QEMU serves one client, and stop() needs the socket
    stop(vm.paths)
    if layer is not None:
        layer.rename(new.disk)
    new.record.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    if point.folder.exists():
        shutil.rmtree(point.folder)
    new.folder.rename(point.folder)
    discard(vm.paths)
    return point


@contextmanager
def throwaway(
    machine: Machine, base: MachinePaths, options: RunOptions | None = None
) -> Iterator[Vm]:
    """Run a machine on a throwaway layer for the length of a ``with`` block."""
    paths = start_run(machine, base, f"t{secrets.token_hex(4)}", options)
    try:
        with connect(machine, paths) as vm:
            yield vm
    finally:
        discard(paths)
