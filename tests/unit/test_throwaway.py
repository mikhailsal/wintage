"""Throwaway runs without an emulator: names, refusals, stale ready points, the command line."""

from __future__ import annotations

import errno
import os
import shutil
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from wintage import cli, throwaway
from wintage.cli_wait import EXIT_USAGE
from wintage.machine import Machine, parse_machine
from wintage.qemu import LaunchError, MachinePaths, machine_paths
from wintage.throwaway import (
    Record,
    RunOptions,
    discard,
    ready_names,
    ready_point,
    run_names,
    run_paths,
    start_run,
)

if TYPE_CHECKING:
    from pathlib import Path

EMULATOR_VERSION = throwaway._emulator_version  # the fixture below replaces it
DEFINITION: dict[str, object] = {"qemu": {"memory_mb": 16}, "disk": {"size": "1M"}}


@pytest.fixture
def machine(monkeypatch: pytest.MonkeyPatch) -> Machine:
    monkeypatch.setattr(throwaway, "_emulator_version", lambda _machine: "QEMU 1")
    return parse_machine("m", DEFINITION)


@pytest.fixture
def base(tmp_path: Path) -> MachinePaths:
    paths = machine_paths(tmp_path / "var", "m")
    paths.folder.mkdir(parents=True)
    paths.disk("disk.qcow2").write_bytes(b"base")
    return paths


@pytest.fixture
def ready(machine: Machine, base: MachinePaths, tmp_path: Path) -> str:
    """Write a ready point by hand, as save_ready records it."""
    point = ready_point(base, "desktop")
    point.folder.mkdir(parents=True)
    cdrom = tmp_path / "cd"
    cdrom.write_bytes(b"cd")
    point.disk.write_bytes(b"layer")
    point.memory.write_bytes(b"memory")
    disks = [point.disk, base.disk("disk.qcow2")]
    Record(
        throwaway._hardware(machine),
        [throwaway._fingerprint(disk) for disk in disks],
        throwaway._fingerprint(cdrom),
    ).write(point.record)
    return "desktop"


def test_a_fitting_ready_point_loads_with_its_cd(
    machine: Machine, base: MachinePaths, ready: str, tmp_path: Path
) -> None:
    point, cdrom = throwaway._load_ready(machine, base, ready)
    assert point == ready_point(base, ready)
    assert cdrom == tmp_path / "cd"


def test_what_is_not_hardware_does_not_spoil_a_ready_point(
    machine: Machine, base: MachinePaths, ready: str
) -> None:
    renamed = replace(machine, description="new words", vnc_display=7, codepage="cp866")
    throwaway._load_ready(renamed, base, ready)


def test_a_ready_point_is_refused_when_the_hardware_changed(
    machine: Machine, base: MachinePaths, ready: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    bigger = replace(machine, qemu=replace(machine.qemu, memory_mb=32))
    with pytest.raises(LaunchError, match=r"changed since \(qemu\): make .* again"):
        start_run(bigger, base, "r", RunOptions(ready=ready))
    monkeypatch.setattr(throwaway, "_emulator_version", lambda _machine: "QEMU 2")
    with pytest.raises(LaunchError, match=r"changed since \(emulator\)"):
        start_run(machine, base, "r", RunOptions(ready=ready))
    assert run_names(base) == []


def test_a_ready_point_is_refused_when_its_base_disk_changed(
    machine: Machine, base: MachinePaths, ready: str
) -> None:
    disk = base.disk("disk.qcow2")
    disk.write_bytes(b"other bytes")
    with pytest.raises(LaunchError, match=r"disk\.qcow2 changed since or is gone"):
        start_run(machine, base, "r", RunOptions(ready=ready))
    disk.unlink()
    with pytest.raises(LaunchError, match=r"disk\.qcow2 changed since or is gone"):
        throwaway._load_ready(machine, base, ready)


def test_a_ready_point_is_refused_without_its_own_cd_and_layer(
    machine: Machine, base: MachinePaths, ready: str, tmp_path: Path
) -> None:
    for file in (tmp_path / "cd", ready_point(base, ready).disk):
        content = file.read_bytes()
        times = (file.stat().st_atime_ns, file.stat().st_mtime_ns)
        file.write_bytes(b"another disc or disk")
        with pytest.raises(LaunchError, match=rf"{file.name} changed since or is gone"):
            throwaway._load_ready(machine, base, ready)
        file.unlink()
        with pytest.raises(LaunchError, match=rf"{file.name} changed since or is gone"):
            throwaway._load_ready(machine, base, ready)
        file.write_bytes(content)
        os.utime(file, ns=times)
    throwaway._load_ready(machine, base, ready)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "{",
        "[]",
        '{"hardware": {}}',
        '{"hardware": 1, "disks": [], "cdrom": null}',
        '{"hardware": {}, "disks": [], "cdrom": "/a/cd.iso"}',
    ],
)
def test_a_damaged_record_is_an_error_with_advice(
    machine: Machine, base: MachinePaths, ready: str, text: str
) -> None:
    ready_point(base, ready).record.write_text(text, encoding="utf-8")
    with pytest.raises(LaunchError, match=r"cannot use .*make the ready point 'desktop' again"):
        throwaway._load_ready(machine, base, ready)


def test_a_missing_emulator_is_a_launch_error(machine: Machine) -> None:
    gone = replace(machine, qemu=replace(machine.qemu, binary="no-such-qemu"))
    with pytest.raises(LaunchError, match="cannot ask no-such-qemu for its version"):
        EMULATOR_VERSION(gone)


def test_an_unknown_ready_point_names_the_known_ones(
    machine: Machine, base: MachinePaths, ready: str
) -> None:
    with pytest.raises(LaunchError, match=rf"no ready point 'nope' \(known: {ready}\)"):
        start_run(machine, base, "r", RunOptions(ready="nope"))


@pytest.mark.parametrize("name", ["", "..", "a/b", "UP", ".x", "x\n"])
def test_names_that_could_leave_the_folder_are_refused(base: MachinePaths, name: str) -> None:
    with pytest.raises(LaunchError, match="bad run name"):
        run_paths(base, name)
    with pytest.raises(LaunchError, match="bad ready point name"):
        ready_point(base, name)


def test_a_run_needs_an_installed_disk_and_a_free_name(
    machine: Machine, base: MachinePaths
) -> None:
    run_paths(base, "taken").folder.mkdir(parents=True)
    with pytest.raises(LaunchError, match="'taken' of m exists already"):
        start_run(machine, base, "taken")
    assert run_names(base) == ["taken"]
    base.disk("disk.qcow2").unlink()
    with pytest.raises(LaunchError, match="no disk yet"):
        start_run(machine, base, "r")


def test_a_run_is_refused_while_the_base_machine_runs(
    machine: Machine, base: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(throwaway, "running_pid", lambda _paths: 42)
    with pytest.raises(LaunchError, match="m itself runs"):
        start_run(machine, base, "r")


def test_a_run_that_does_not_start_leaves_nothing(
    machine: Machine, base: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: object) -> None:
        raise LaunchError("qemu-img create: no")

    monkeypatch.setattr(throwaway, "_create_layer", broken)
    with pytest.raises(LaunchError, match="qemu-img create"):
        start_run(machine, base, "r")
    assert run_names(base) == []


def test_the_last_words_of_another_command_do_not_stop_the_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = MachinePaths(tmp_path)
    journal = tmp_path / "runs" / "r" / "journal"
    journal.mkdir(parents=True)
    remove, tries = shutil.rmtree, []

    def busy(folder: Path) -> None:
        tries.append(folder)
        if len(tries) == 1:
            raise OSError(errno.ENOTEMPTY, "a file came meanwhile")
        remove(folder)

    monkeypatch.setattr("wintage.throwaway.shutil.rmtree", busy)
    assert discard(base, "r")
    assert not journal.parent.exists()


def test_discard_deletes_a_run_and_never_a_base_machine(tmp_path: Path) -> None:
    base = machine_paths(tmp_path / "runs", "m")  # a folder that looks like a run's
    base.folder.mkdir(parents=True)
    base.disk("disk.qcow2").write_bytes(b"base")
    assert not discard(base, "r")
    with pytest.raises(LaunchError, match="bad run name"):
        discard(base, "..")
    run_paths(base, "r").folder.mkdir(parents=True)
    assert discard(base, "r")
    assert run_names(base) == []
    assert base.disk("disk.qcow2").exists()


def test_unfinished_ready_points_are_not_listed(base: MachinePaths, ready: str) -> None:
    ready_point(base, ready).folder.with_name(".half.new").mkdir()
    assert ready_names(base) == [ready]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    machines = tmp_path / "machines"
    machines.mkdir()
    (machines / "m.toml").write_text("[qemu]\nmemory_mb = 16\n", encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["up", "m", "--ready", "desktop"], "throwaway runs: m@some-name"),
        (["up", "m", "--vnc", "3"], "throwaway runs: m@some-name"),
        (["up", "m@r", "--ready", "desktop", "--boot-once", "d"], "no CD or boot options"),
        (["ready", "m", "desktop"], "made from a throwaway run: m@some-name"),
    ],
)
def test_contradictory_commands_are_usage_errors(
    root: Path, argv: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--root", str(root), *argv]) == EXIT_USAGE
    assert message in capsys.readouterr().err


def test_the_command_line_lists_and_deletes_a_dead_run(
    root: Path, base: MachinePaths, ready: str, capsys: pytest.CaptureFixture[str]
) -> None:
    run_paths(base, "old").folder.mkdir(parents=True)
    assert cli.main(["--root", str(root), "machines"]) == 0
    listed = capsys.readouterr().out
    assert "m@old  stopped" in listed
    assert f"ready points: {ready}" in listed
    assert cli.main(["--root", str(root), "text", "m@old"]) == 1
    assert cli.main(["--root", str(root), "down", "m@old"]) == 0
    assert "stopped and deleted" in capsys.readouterr().out
    assert run_names(base) == []
    assert cli.main(["--root", str(root), "down", "m@old"]) == 0
    assert "no such run" in capsys.readouterr().out
