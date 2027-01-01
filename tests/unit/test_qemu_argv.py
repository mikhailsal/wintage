"""The QEMU command line built from a machine definition."""

from __future__ import annotations

from pathlib import Path

import pytest

from wintage.machine import load_machine, parse_machine
from wintage.qemu import LaunchError, build_argv, machine_paths, running_pid

REPO_MACHINES = Path(__file__).resolve().parents[2] / "machines"


def option(argv: list[str], name: str) -> list[str]:
    """Every value given to an option, in order."""
    return [argv[i + 1] for i, arg in enumerate(argv) if arg == name]


def test_win98se_command_line(tmp_path: Path) -> None:
    machine = load_machine(REPO_MACHINES, "win98se")
    paths = machine_paths(tmp_path, "win98se")
    iso = tmp_path / "cd.iso"
    argv = build_argv(machine, paths, cdrom=iso, boot_once="d")
    assert argv[0] == "qemu-system-i386"
    assert "-daemonize" in argv
    assert option(argv, "-qmp") == [f"unix:{paths.qmp_socket},server=on,wait=off"]
    assert option(argv, "-vnc") == ["127.0.0.1:0"]
    assert option(argv, "-parallel") == [f"file:{paths.parallel_file}"]
    assert option(argv, "-accel") == ["tcg,tb-size=64"]  # else up to 1 GB of translated code
    assert option(argv, "-vga") == ["cirrus"]
    assert option(argv, "-nic") == ["user,model=pcnet"]
    assert option(argv, "-device") == ["sb16"]
    assert option(argv, "-rtc") == ["base=localtime"]
    assert option(argv, "-drive") == [
        f"file={paths.folder / 'disk.qcow2'},format=qcow2,if=ide,index=0,media=disk",
        f"file={iso},format=raw,if=ide,index=2,media=cdrom",
    ]
    assert option(argv, "-boot") == ["order=c,once=d"]


def test_a_run_goes_on_with_what_it_has_printed(tmp_path: Path) -> None:
    machine = load_machine(REPO_MACHINES, "win98se")
    paths = machine_paths(tmp_path, "r", base=tmp_path)
    argv = build_argv(machine, paths)
    assert option(argv, "-parallel") == ["chardev:lpt1"]
    assert option(argv, "-chardev") == [f"file,id=lpt1,path={paths.parallel_file},append=on"]


def test_bios_only_command_line(tmp_path: Path) -> None:
    machine = load_machine(REPO_MACHINES, "bios-only")
    argv = build_argv(machine, machine_paths(tmp_path, machine.name))
    assert option(argv, "-vnc") == []
    assert option(argv, "-parallel") == ["none"]
    assert option(argv, "-nic") == ["none"]
    assert option(argv, "-drive") == []
    assert option(argv, "-boot") == ["order=c,menu=on,splash-time=30000"]


def test_usb_tablet_pointer(tmp_path: Path) -> None:
    machine = parse_machine("m", {"qemu": {"pointer": "usb-tablet"}})
    argv = build_argv(machine, machine_paths(tmp_path, "m"))
    assert "-usb" in argv
    assert option(argv, "-device") == ["usb-tablet"]


def test_commas_in_paths_are_escaped(tmp_path: Path) -> None:
    folder = tmp_path / "a,b"
    machine = parse_machine("m", {"qemu": {}})
    paths = machine_paths(folder, "m")
    argv = build_argv(machine, paths, cdrom=folder / "x,y.iso", floppy=folder / "c,d")
    escaped_folder = str(folder).replace(",", ",,")
    assert option(argv, "-drive") == [
        f"file={escaped_folder}/c,,d,format=raw,if=floppy,index=0",
        f"file={escaped_folder}/x,,y.iso,format=raw,if=ide,index=2,media=cdrom",
    ]


def test_too_long_state_path_is_refused(tmp_path: Path) -> None:
    with pytest.raises(LaunchError, match="too long"):
        machine_paths(tmp_path / ("x" * 120), "m")


def test_stale_pid_file_means_not_running(tmp_path: Path) -> None:
    paths = machine_paths(tmp_path, "m")
    paths.folder.mkdir(parents=True)
    paths.pidfile.write_text("1\n", encoding="ascii")  # pid 1 is init, not this machine's QEMU
    assert running_pid(paths) is None
    paths.pidfile.write_text("garbage", encoding="ascii")
    assert running_pid(paths) is None
