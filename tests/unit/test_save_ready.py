"""Freezing a run into a ready point, with a stand-in for QEMU: nothing is lost on a failure."""

from __future__ import annotations

import threading
from dataclasses import replace
from typing import TYPE_CHECKING, cast

import pytest

from wintage import cli, targets, throwaway
from wintage.machine import Machine, parse_machine
from wintage.qemu import LaunchError, MachinePaths, machine_paths
from wintage.qmp import QmpError
from wintage.throwaway import (
    Record,
    RunOptions,
    discard,
    ready_names,
    ready_point,
    run_names,
    run_paths,
    save_ready,
    start_run,
)

if TYPE_CHECKING:
    from pathlib import Path

    from wintage.vm import Vm
    from wintage.workspace import Workspace


class FakeQmp:
    """Answers query-block: the drive holds this CD."""

    cdrom: str | None = None
    unanswered = False
    stopped = False

    def execute(self, command: str) -> object:
        if command == "stop":
            self.stopped = True
            return {}
        assert command == "query-block"
        inserted = {"inserted": {"file": self.cdrom}} if self.cdrom else {}
        return [{"device": "ide1-cd0", **inserted}]

    def close(self) -> None:
        """Nothing is open."""


class FakeVm:
    """A run whose memory is a few bytes."""

    def __init__(self, machine: Machine, paths: MachinePaths) -> None:
        self.machine, self.paths, self.qmp = machine, paths, FakeQmp()
        self.error: BaseException | None = None
        self.went_on = self.still = False

    def save_memory(self, out: Path) -> None:
        out.write_bytes(self.paths.folder.name.encode())
        if self.error:
            raise self.error

    def status(self) -> str:
        return "paused" if self.still else "running"

    def go_on(self) -> None:
        self.went_on = True


@pytest.fixture
def machine(monkeypatch: pytest.MonkeyPatch) -> Machine:
    def create(layer: Path, _under: Path) -> None:
        layer.write_bytes(layer.parent.name.encode())

    def under(layer: Path) -> list[Path]:
        return [layer.parents[2] / "disk.qcow2"]

    monkeypatch.setattr(throwaway, "_emulator_version", lambda _machine: "QEMU 1")
    monkeypatch.setattr(throwaway, "_create_layer", create)
    monkeypatch.setattr(throwaway, "_disks_under", under)
    monkeypatch.setattr(throwaway, "start", lambda *_args, **_options: 1)
    return parse_machine("m", {"qemu": {"memory_mb": 16}, "disk": {"size": "1M"}})


@pytest.fixture
def base(tmp_path: Path) -> MachinePaths:
    paths = machine_paths(tmp_path / "var", "m")
    paths.folder.mkdir(parents=True)
    paths.disk("disk.qcow2").write_bytes(b"base")
    return paths


def run(machine: Machine, base: MachinePaths, name: str, cdrom: Path | None = None) -> FakeVm:
    return FakeVm(machine, start_run(machine, base, name, RunOptions(cdrom=cdrom)))


def save(vm: FakeVm, base: MachinePaths, tag: str, *, replace: bool = False) -> None:
    save_ready(cast("Vm", vm), base, tag, replace=replace)


def contents(base: MachinePaths, tag: str) -> tuple[bytes, bytes]:
    point = ready_point(base, tag)
    return point.disk.read_bytes(), point.memory.read_bytes()


def test_a_point_replaces_another_as_a_whole(machine: Machine, base: MachinePaths) -> None:
    save(run(machine, base, "one"), base, "p")
    assert contents(base, "p") == (b"one", b"one")
    save(run(machine, base, "two"), base, "p", replace=True)
    assert contents(base, "p") == (b"two", b"two")
    assert [p.name for p in (base.folder / "ready").iterdir()] == ["p"]
    assert run_names(base) == []
    throwaway._load_ready(machine, base, "p")


def test_only_the_owner_can_read_a_guest(machine: Machine, base: MachinePaths) -> None:
    vm = run(machine, base, "r")
    assert vm.paths.folder.stat().st_mode & 0o777 == 0o700
    save(vm, base, "p")
    assert ready_point(base, "p").folder.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("name", ["pointer.json", "proxy.json"])
def test_what_is_known_of_the_memory_goes_from_run_to_point_to_run(
    machine: Machine, base: MachinePaths, name: str
) -> None:
    clicked = run(machine, base, "clicked")
    (clicked.paths.folder / name).write_text("[[4096, 0]]", encoding="ascii")
    save(clicked, base, "p")
    later = start_run(machine, base, "later", RunOptions(ready="p"))
    assert (later.folder / name).read_text(encoding="ascii") == "[[4096, 0]]"
    booted = run(machine, base, "booted")  # another memory: nothing is known of it
    assert not (booted.paths.folder / name).exists()
    save(booted, base, "p", replace=True)
    assert not (ready_point(base, "p").folder / name).exists()


def test_the_base_machine_cannot_be_frozen(machine: Machine, base: MachinePaths) -> None:
    with pytest.raises(LaunchError, match="not from the base machine"):
        save(FakeVm(machine, base), base, "p")
    assert base.disk("disk.qcow2").read_bytes() == b"base"


@pytest.mark.parametrize("still", [False, True])
@pytest.mark.parametrize("error", [QmpError("disk full"), KeyboardInterrupt(), TimeoutError()])
def test_a_failed_save_keeps_the_run_and_the_old_point(
    machine: Machine,
    base: MachinePaths,
    error: BaseException,
    still: bool,  # noqa: FBT001
) -> None:
    save(run(machine, base, "one"), base, "p")
    vm = run(machine, base, "two")
    vm.error, vm.still = error, still
    with pytest.raises(type(error)):
        save(vm, base, "p", replace=True)
    assert vm.went_on
    assert vm.qmp.stopped == still  # between two turns it stands still again
    assert vm.paths.disk("disk.qcow2").read_bytes() == b"two"
    assert contents(base, "p") == (b"one", b"one")
    assert [p.name for p in (base.folder / "ready").iterdir()] == ["p"]


def test_an_interrupted_stop_keeps_the_run_and_the_old_point(
    machine: Machine, base: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    save(run(machine, base, "one"), base, "p")
    vm = run(machine, base, "two")

    def interrupted(_paths: MachinePaths) -> bool:
        raise KeyboardInterrupt

    monkeypatch.setattr(throwaway, "stop", interrupted)
    with pytest.raises(KeyboardInterrupt):
        save(vm, base, "p", replace=True)
    assert vm.went_on
    assert vm.paths.disk("disk.qcow2").read_bytes() == b"two"
    assert contents(base, "p") == (b"one", b"one")


def test_a_replacement_cut_off_half_way_does_not_lose_the_old_point(
    machine: Machine, base: MachinePaths
) -> None:
    save(run(machine, base, "one"), base, "p")
    point = ready_point(base, "p").folder
    point.rename(point.with_name(".p.old"))  # killed between the two renames
    with pytest.raises(LaunchError, match="exists already"):
        save(run(machine, base, "two"), base, "p")
    assert contents(base, "p") == (b"one", b"one")


def test_a_cd_replaced_during_the_save_is_not_taken_for_the_runs_own(
    machine: Machine, base: MachinePaths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cd = tmp_path / "cd.iso"
    cd.write_bytes(b"cd")
    vm = run(machine, base, "r", cd)
    vm.qmp.cdrom = str(cd)
    save_memory = vm.save_memory

    def replaced_meanwhile(out: Path) -> None:
        save_memory(out)
        cd.write_bytes(b"another disc")

    monkeypatch.setattr(vm, "save_memory", replaced_meanwhile)
    save(vm, base, "p")
    with pytest.raises(LaunchError, match=r"cd\.iso changed since"):
        throwaway._load_ready(machine, base, "p")


def test_a_record_that_cannot_be_written_keeps_the_run(
    machine: Machine, base: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    vm = run(machine, base, "r")

    def full(_record: Record, _file: Path) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr(Record, "write", full)
    with pytest.raises(OSError, match="No space left"):
        save(vm, base, "p")
    assert vm.went_on
    assert vm.paths.disk("disk.qcow2").exists()
    assert ready_names(base) == []


def test_a_definition_changed_under_a_run_is_refused(machine: Machine, base: MachinePaths) -> None:
    vm = run(machine, base, "r")
    vm.machine = replace(machine, disk=None)
    with pytest.raises(LaunchError, match=r"m changed since \(disk\): .* start a new run"):
        save(vm, base, "p")
    assert vm.paths.disk("disk.qcow2").exists()


def test_a_cd_is_recorded_by_its_full_path(
    machine: Machine, base: MachinePaths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "cd.iso").write_bytes(b"cd")
    monkeypatch.chdir(tmp_path)
    vm = run(machine, base, "r", type(tmp_path)("cd.iso"))
    record = Record.read(vm.paths.folder / "run.json")
    assert record.cdrom is not None
    assert record.cdrom["file"] == str(tmp_path / "cd.iso")
    vm.qmp.cdrom = str(tmp_path / "cd.iso")
    save(vm, base, "p")
    monkeypatch.chdir("/")
    assert throwaway._load_ready(machine, base, "p")[1] == tmp_path / "cd.iso"


def test_a_cd_of_put_is_refused_since_it_goes_with_the_run(
    machine: Machine, base: MachinePaths
) -> None:
    vm = run(machine, base, "a")
    vm.qmp.cdrom = str(vm.paths.scratch.resolve() / "put-1234.iso")
    with pytest.raises(LaunchError, match="--back"):
        save(vm, base, "desktop")
    assert run_names(base) == ["a"]
    assert not ready_names(base)


def test_a_machine_without_a_disk_can_be_frozen(machine: Machine, base: MachinePaths) -> None:
    diskless = replace(machine, disk=None)
    save(run(diskless, base, "r"), base, "p")
    assert Record.read(ready_point(base, "p").record).disks == []
    assert start_run(diskless, base, "again", RunOptions(ready="p")).folder.is_dir()


def test_two_saves_of_one_name_do_not_mix(machine: Machine, base: MachinePaths) -> None:
    vms = [run(machine, base, name) for name in ("one", "two")]
    refused: list[str] = []

    def freeze(vm: FakeVm) -> None:
        try:
            save(vm, base, "p")
        except LaunchError as error:
            refused.append(str(error))

    threads = [threading.Thread(target=freeze, args=(vm,)) for vm in vms]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert refused == ["ready point 'p' exists already"]
    disk, memory = contents(base, "p")
    assert disk == memory
    assert len(run_names(base)) == 1  # the one that was refused is still there


def test_down_waits_for_a_start(
    machine: Machine, base: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    down: list[threading.Thread] = []
    waited: list[bool] = []

    def start(*_args: object, **_options: object) -> int:
        down.append(threading.Thread(target=discard, args=(base, "r")))
        down[0].start()
        down[0].join(0.2)
        waited.append(down[0].is_alive() and run_paths(base, "r").disk("disk.qcow2").exists())
        return 1

    monkeypatch.setattr(throwaway, "start", start)
    start_run(machine, base, "r")
    down[0].join()
    assert waited == [True]
    assert run_names(base) == []


def test_the_command_line_starts_and_freezes_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "machines").mkdir()
    (tmp_path / "machines" / "m.toml").write_text("[qemu]\nmemory_mb = 16\n", encoding="utf-8")
    seen: list[tuple[str, RunOptions]] = []

    def fake_start(
        _machine: Machine, base: MachinePaths, name: str, options: RunOptions
    ) -> MachinePaths:
        seen.append((name, options))
        return run_paths(base, name)

    monkeypatch.setattr(targets, "start_run", fake_start)
    root = ["--root", str(tmp_path)]
    cd = tmp_path / "cd.iso"
    assert cli.main([*root, "up", "m@a", "--cdrom", str(cd), "--vnc", "7"]) == 0
    assert "VNC on 127.0.0.1:5907" in capsys.readouterr().out
    assert cli.main([*root, "up", "m@b", "--ready", "p"]) == 0
    assert seen == [
        ("a", RunOptions(cdrom=cd, vnc_display=7)),
        ("b", RunOptions(ready="p")),
    ]
    assert cli.main([*root, "ready", "m@a", "p"]) == 1
    assert "m@a is not running" in capsys.readouterr().err


def test_starting_from_a_ready_point_does_not_look_up_a_cd(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, machine: Machine
) -> None:
    class NoCd:
        def machine(self, _name: str) -> Machine:
            return machine

        def cdrom(self, _machine: Machine) -> Path:
            raise AssertionError("the ready point brings its own")

        def paths(self, _machine: Machine) -> MachinePaths:
            return machine_paths(tmp_path, "m")

    monkeypatch.setattr(targets, "start_run", lambda *_args: machine_paths(tmp_path, "m"))
    workspace = cast("Workspace", NoCd())
    said = targets.bring_up(workspace, "m@r", targets.StartOptions(ready="p"))
    assert said.startswith("m@r runs")
