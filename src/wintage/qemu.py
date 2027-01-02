"""Start and stop QEMU for a machine definition.

Each machine keeps its state in its own folder (``var/<name>/`` by default): the disk,
the QMP socket, the pid file and the parallel-port file. QEMU runs daemonized, so it
outlives the command that started it and is never a zombie of a long-lived test process.
"""

from __future__ import annotations

import contextlib
import os
import shlex
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.qmp import QmpClient, QmpClosedError, QmpError

if TYPE_CHECKING:
    from wintage.machine import Machine

# Translated code that QEMU keeps. Its own limit is 1 GB; more than this makes no Windows 98 faster.
CODE_CACHE_MB = 64
UNIX_SOCKET_PATH_MAX = 107  # sun_path is 108 bytes with the final zero
VNC_BASE_PORT = 5900
VNC_DISPLAYS = range(1, 100)  # for runs; display 0 belongs to a machine's definition
INCOMING_TIMEOUT = 60.0


class LaunchError(RuntimeError):
    """QEMU did not start, or a machine is in the wrong state for the request."""


@dataclass(frozen=True)
class MachinePaths:
    """Files of one machine's state folder."""

    folder: Path
    base: Path | None = None  # of a throwaway run: the folder of the machine it was made from

    @property
    def fonts(self) -> Path:
        """Bitmap fonts from the machine's own disk; a run reads its screen with them too."""
        return (self.base or self.folder) / "fonts"

    @property
    def faces(self) -> Path:
        """TrueType fonts, and the letters drawn of them to read the screen with."""
        return (self.base or self.folder) / "faces"

    @property
    def qmp_socket(self) -> Path:
        """QMP control socket."""
        return self.folder / "qmp.sock"

    @property
    def pidfile(self) -> Path:
        """Pid of the daemonized QEMU."""
        return self.folder / "qemu.pid"

    @property
    def parallel_file(self) -> Path:
        """Where LPT1 output goes (DOS Print Screen prints the text screen there)."""
        return self.folder / "lpt1.txt"

    @property
    def scratch(self) -> Path:
        """Temporary files QEMU writes for us (memory dumps, screen dumps)."""
        return self.folder / "tmp"

    def disk(self, file_name: str) -> Path:
        """Return the path of the hard disk image."""
        return self.folder / file_name


def machine_paths(var_dir: Path, name: str, base: Path | None = None) -> MachinePaths:
    """State folder of a machine under a ``var`` folder."""
    paths = MachinePaths(var_dir.resolve() / name, base)
    if len(str(paths.qmp_socket)) > UNIX_SOCKET_PATH_MAX:
        raise LaunchError(f"state folder path too long for a Unix socket: {paths.folder}")
    return paths


def _opt(value: Path | str) -> str:
    """Escape a value for QEMU's comma-separated options (a comma is written twice)."""
    return str(value).replace(",", ",,")


def _hardware_args(machine: Machine) -> list[str]:
    hw = machine.qemu
    args = ["-machine", hw.machine, "-accel", f"tcg,tb-size={CODE_CACHE_MB}"]
    args += ["-cpu", hw.cpu, "-m", str(hw.memory_mb)]
    args += ["-vga", hw.vga]
    args += ["-nic", "none" if hw.nic == "none" else f"user,model={hw.nic}"]
    if hw.sound != "none":
        args += ["-device", hw.sound]
    if hw.pointer == "usb-tablet":
        args += ["-usb", "-device", "usb-tablet"]
    if hw.rtc_localtime:
        args += ["-rtc", "base=localtime"]
    return args


def _media_args(
    machine: Machine, paths: MachinePaths, cdrom: Path | None, floppy: Path | None
) -> list[str]:
    args: list[str] = []
    if floppy is not None:
        args += ["-drive", f"file={_opt(floppy)},format=raw,if=floppy,index=0"]
    if machine.disk is not None:
        disk = paths.disk(machine.disk.file)
        args += ["-drive", f"file={_opt(disk)},format=qcow2,if=ide,index=0,media=disk"]
    if cdrom is not None:
        args += ["-drive", f"file={_opt(cdrom)},format=raw,if=ide,index=2,media=cdrom"]
    return args


def _parallel_args(machine: Machine, paths: MachinePaths) -> list[str]:
    if not machine.parallel_file:
        return ["-parallel", "none"]
    file = _opt(paths.parallel_file)
    if paths.base is None:
        return ["-parallel", f"file:{file}"]
    # A throwaway run that is started again keeps what it has printed.
    return ["-chardev", f"file,id=lpt1,path={file},append=on", "-parallel", "chardev:lpt1"]


def _boot_args(machine: Machine, boot_once: str | None) -> list[str]:
    boot = f"order={machine.boot_order}"
    if boot_once:
        boot += f",once={boot_once}"
    if machine.boot_menu_ms > 0:
        boot += f",menu=on,splash-time={machine.boot_menu_ms}"
    return ["-boot", boot]


def build_argv(
    machine: Machine,
    paths: MachinePaths,
    *,
    cdrom: Path | None = None,
    floppy: Path | None = None,
    boot_once: str | None = None,
    incoming: Path | None = None,
) -> list[str]:
    """Build the full QEMU command line; ``incoming`` is a memory file to go on from."""
    argv = [machine.qemu.binary, "-name", machine.name, "-daemonize"]
    argv += ["-pidfile", str(paths.pidfile)]
    argv += ["-qmp", f"unix:{_opt(paths.qmp_socket)},server=on,wait=off"]
    argv += ["-display", "none", "-monitor", "none", "-serial", "none"]
    if machine.vnc_display is not None:
        argv += ["-vnc", f"127.0.0.1:{machine.vnc_display}"]
    argv += _parallel_args(machine, paths)
    if incoming is not None:
        argv += ["-incoming", f"exec:cat {shlex.quote(str(incoming))}"]
    return (
        argv
        + _hardware_args(machine)
        + _media_args(machine, paths, cdrom, floppy)
        + _boot_args(machine, boot_once)
    )


def running_pid(paths: MachinePaths) -> int | None:
    """Pid of the machine's QEMU if it runs, else None (a stale pid file is ignored)."""
    try:
        pid = int(paths.pidfile.read_text(encoding="ascii").strip())
    except (FileNotFoundError, ValueError):
        return None
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return None
    return pid if b"qemu" in cmdline and str(paths.pidfile).encode() in cmdline else None


def create_disk(machine: Machine, paths: MachinePaths) -> Path | None:
    """Create the machine's empty qcow2 disk if it does not exist yet."""
    if machine.disk is None:
        return None
    disk = paths.disk(machine.disk.file)
    if not disk.exists():
        with tempfile.TemporaryDirectory(dir=paths.folder) as folder:
            new = Path(folder, disk.name)
            command = ["qemu-img", "create", "-q", "-f", "qcow2", str(new), machine.disk.size]
            subprocess.run(command, check=True)
            with contextlib.suppress(FileExistsError):  # `wintage build` has just put one there
                os.link(new, disk)
    return disk


def start(
    machine: Machine,
    paths: MachinePaths,
    *,
    cdrom: Path | None = None,
    floppy: Path | None = None,
    boot_once: str | None = None,
    incoming: Path | None = None,
) -> int:
    """Start QEMU in the background and return its pid once the machine runs."""
    if running_pid(paths) is not None:
        raise LaunchError(f"{machine.name} already runs")
    paths.folder.mkdir(parents=True, exist_ok=True)
    paths.scratch.mkdir(exist_ok=True)
    paths.qmp_socket.unlink(missing_ok=True)
    create_disk(machine, paths)
    argv = build_argv(
        machine, paths, cdrom=cdrom, floppy=floppy, boot_once=boot_once, incoming=incoming
    )
    done = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=120)
    if done.returncode != 0:
        raise LaunchError(f"QEMU did not start ({done.returncode}): {done.stderr.strip()}")
    pid = running_pid(paths)
    if pid is None:
        reason = f"could not load the saved memory {incoming}" if incoming else "wrote no pid file"
        raise LaunchError(f"QEMU started but {reason}")
    try:
        with QmpClient(paths.qmp_socket) as qmp:
            if incoming is None:
                qmp.execute("query-status")
            else:
                _go_on(qmp)
    except (LaunchError, QmpClosedError, ConnectionError, FileNotFoundError) as error:
        if incoming is None:
            raise
        raise LaunchError(f"QEMU could not load the saved memory {incoming}: {error}") from error
    return pid


def _go_on(qmp: QmpClient) -> None:
    """Wait until QEMU has read the saved memory, then let the machine run."""
    deadline = time.monotonic() + INCOMING_TIMEOUT
    while _is_loading(qmp.execute("query-status")):
        if time.monotonic() > deadline:
            raise LaunchError(f"not done in {INCOMING_TIMEOUT:g} s")
        time.sleep(0.02)
    qmp.execute("cont")


def _is_loading(status: object) -> bool:
    return isinstance(status, dict) and status.get("status") == "inmigrate"


def _wait_gone(pid: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not Path(f"/proc/{pid}").exists():
            return True
        time.sleep(0.1)
    return False


def stop(paths: MachinePaths, timeout: float = 15.0) -> bool:
    """Power the machine off (like pulling the plug). False if it was not running."""
    pid = running_pid(paths)
    if pid is None:
        return False
    try:
        with QmpClient(paths.qmp_socket, timeout=5.0) as qmp:
            qmp.execute("quit")
    except (OSError, QmpError):
        os.kill(pid, signal.SIGTERM)
    if not _wait_gone(pid, timeout):
        os.kill(pid, signal.SIGKILL)
        _wait_gone(pid, 5.0)
    paths.qmp_socket.unlink(missing_ok=True)
    paths.pidfile.unlink(missing_ok=True)
    return True
