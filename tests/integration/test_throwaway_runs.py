"""A real QEMU: throwaway layers over a tiny disk, ready points, the pytest fixture.

The machine is ``bios-only`` with a small empty disk; ``qemu-io`` in the QEMU monitor plays
the guest that writes to it.
"""

from __future__ import annotations

import dataclasses
import hashlib
import shutil
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from wintage import cli
from wintage.again import start_again
from wintage.machine import Disk, Machine, load_machine
from wintage.qemu import (
    VNC_BASE_PORT,
    LaunchError,
    MachinePaths,
    create_disk,
    machine_paths,
    running_pid,
)
from wintage.qmp import QmpError
from wintage.throwaway import (
    RunOptions,
    discard,
    ready_names,
    run_names,
    run_paths,
    save_ready,
    start_run,
    throwaway,
)
from wintage.vm import connect
from wintage.workspace import Workspace

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.pytest_plugin import StartRun
    from wintage.vm import Vm

pytest_plugins = ["wintage.pytest_plugin"]
pytestmark = pytest.mark.integration
REPO_MACHINES = Path(__file__).resolve().parents[2] / "machines"
MENU = "Select boot device"


@pytest.fixture
def machine() -> Machine:
    if shutil.which("qemu-system-i386") is None or shutil.which("qemu-img") is None:
        pytest.skip("qemu-system-i386 or qemu-img is not installed")
    return dataclasses.replace(
        load_machine(REPO_MACHINES, "bios-only"), disk=Disk("disk.qcow2", "1M")
    )


@pytest.fixture
def base(machine: Machine, tmp_path: Path) -> Iterator[MachinePaths]:
    paths = machine_paths(tmp_path / "v", "m")
    paths.folder.mkdir(parents=True)
    create_disk(machine, paths)
    yield paths
    for run in run_names(paths):  # a failed test must not leave its QEMU behind
        discard(paths, run)


def digest(base: MachinePaths) -> str:
    return hashlib.sha256(base.disk("disk.qcow2").read_bytes()).hexdigest()


def write(vm: Vm, byte: int) -> None:
    vm.qmp.hmp(f'qemu-io ide0-hd0 "write -P {byte} 0 512"')
    assert holds(vm, byte)
    assert not holds(vm, byte ^ 1)  # so the reading does tell


def holds(vm: Vm, byte: int) -> bool:
    """Whether the first sector, as this QEMU has it, is full of this byte.

    Not by ``qemu-io "read -P"``: it prints a mismatch to QEMU's own output, and the monitor's
    answer is empty either way. So QEMU copies its disk, with all the layers that it has open.
    """
    copy = vm.paths.scratch / "copy.raw"
    job = {"job-id": "copy", "device": "ide0-hd0", "target": str(copy), "format": "raw"}
    vm.qmp.execute("drive-backup", {**job, "sync": "full", "auto-dismiss": False})
    for _ in range(200):
        (state,) = cast("list[dict[str, object]]", vm.qmp.execute("query-jobs"))
        if state["status"] == "concluded":
            break
        time.sleep(0.05)
    assert (state["status"], state.get("error")) == ("concluded", None)
    vm.qmp.execute("job-dismiss", {"id": "copy"})
    sector = copy.read_bytes()[:512]
    copy.unlink()
    return sector == bytes([byte]) * 512


def make_menu_point(machine: Machine, base: MachinePaths, tag: str = "menu") -> None:
    """Freeze a run with the BIOS boot menu open and byte 65 on its disk."""
    paths = start_run(machine, base, "prep")
    with connect(machine, paths) as vm:
        write(vm, 65)
        vm.wait_for_text("Press ESC for boot menu", timeout=60)
        vm.press("esc")
        vm.wait_for_text(MENU, timeout=30)
        save_ready(vm, base, tag)


def test_a_run_writes_to_its_layer_only_and_is_deleted(
    machine: Machine, base: MachinePaths
) -> None:
    before = digest(base)
    with throwaway(machine, base) as vm:
        pid = running_pid(vm.paths)
        write(vm, 66)
    with throwaway(dataclasses.replace(machine, vnc_display=61), base) as vm:
        assert holds(vm, 0)
        assert vm.machine.vnc_display is None  # the display belongs to the base machine
    assert digest(base) == before
    assert run_names(base) == []
    assert not Path(f"/proc/{pid}").exists()


def test_runs_go_on_from_a_ready_point_side_by_side(machine: Machine, base: MachinePaths) -> None:
    before = digest(base)
    make_menu_point(machine, base)
    assert run_names(base) == []
    options = RunOptions(ready="menu")

    def visit(byte: int) -> tuple[bool, bool, str]:
        with throwaway(machine, base, options) as vm:
            screen = vm.text_screen()
            from_the_point = holds(vm, 65)
            write(vm, byte)
            return screen is not None and MENU in screen.text(), from_the_point, vm.status()

    with ThreadPoolExecutor() as pool:
        assert list(pool.map(visit, (1, 2))) == [(True, True, "running")] * 2
    assert visit(3) == (True, True, "running")  # the first two left no trace in the point
    assert digest(base) == before


def test_a_ready_point_can_stand_on_another_but_not_on_itself(
    machine: Machine, base: MachinePaths
) -> None:
    make_menu_point(machine, base)
    paths = start_run(machine, base, "more", RunOptions(ready="menu"))
    with connect(machine, paths) as vm:
        write(vm, 67)
        with pytest.raises(LaunchError, match="exists already"):
            save_ready(vm, base, "menu")
        with pytest.raises(LaunchError, match="stands on ready point 'menu'"):
            save_ready(vm, base, "menu", replace=True)
        save_ready(vm, base, "second")
    assert ready_names(base) == ["menu", "second"]
    with throwaway(machine, base, RunOptions(ready="second")) as vm:
        assert holds(vm, 67)


def test_a_replaced_point_is_not_mixed_into_the_next_one(
    machine: Machine, base: MachinePaths
) -> None:
    make_menu_point(machine, base)
    paths = start_run(machine, base, "old", RunOptions(ready="menu"))
    other = start_run(machine, base, "new")
    with connect(machine, other) as vm:
        write(vm, 68)
        save_ready(vm, base, "menu", replace=True)
    assert ready_names(base) == ["menu"]
    with connect(machine, paths) as vm:
        assert holds(vm, 65)  # it still reads the old point's disk
        with pytest.raises(LaunchError, match=r"disk\.qcow2 changed since .* start a new run"):
            save_ready(vm, base, "mixed")
        assert vm.status() == "running"
    with throwaway(machine, base, RunOptions(ready="menu")) as vm:
        assert holds(vm, 68)


def test_a_full_disk_does_not_make_a_cut_off_memory(
    machine: Machine, base: MachinePaths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("wintage.memoryfile.WRITER_TIMEOUT", 0.5)
    (tmp_path / "memory.part").symlink_to("/dev/full")
    with throwaway(machine, base) as vm:
        with pytest.raises(QmpError, match="saving the memory"):
            vm.save_memory(tmp_path / "memory")
        assert vm.status() == "running"


def test_a_run_goes_on_when_its_memory_cannot_be_saved(
    machine: Machine, base: MachinePaths, tmp_path: Path
) -> None:
    with throwaway(machine, base) as vm:
        with pytest.raises(QmpError, match="saving the memory"):
            vm.save_memory(tmp_path / "no-such-folder" / "memory")
        assert vm.status() == "running"


def test_a_broken_memory_file_fails_the_start_and_leaves_nothing(
    machine: Machine, base: MachinePaths
) -> None:
    make_menu_point(machine, base)
    (base.folder / "ready" / "menu" / "memory").write_bytes(b"not a migration stream")
    with pytest.raises(LaunchError, match="could not load"):
        start_run(machine, base, "r", RunOptions(ready="menu"))
    assert run_names(base) == []


def power_off(machine: Machine, paths: MachinePaths) -> None:
    """End QEMU as a guest that switches itself off does: nobody tidies up after it."""
    pid = running_pid(paths)
    with connect(machine, paths) as vm:
        vm.qmp.execute("quit")
    for _ in range(100):
        if not Path(f"/proc/{pid}").exists():
            return
        time.sleep(0.1)
    raise AssertionError("QEMU did not end")


def test_a_stopped_run_boots_again_from_its_own_disk(machine: Machine, base: MachinePaths) -> None:
    make_menu_point(machine, base)
    paths = start_run(machine, base, "r", RunOptions(ready="menu"))
    with connect(machine, paths) as vm:
        write(vm, 70)
    power_off(machine, paths)
    start_again(machine, base, "r")
    with connect(machine, paths) as vm:
        vm.wait_for_text("Press ESC for boot menu", timeout=60)  # a boot, not the point's memory
        assert holds(vm, 70)
        vm.press("esc")
        vm.wait_for_text(MENU, timeout=30)
        save_ready(vm, base, "later")  # its record is that of the new start
    with throwaway(machine, base, RunOptions(ready="later")) as vm:
        assert holds(vm, 70)


def test_a_start_that_fails_keeps_the_disk_of_a_stopped_run(
    machine: Machine, base: MachinePaths
) -> None:
    machine = dataclasses.replace(machine, parallel_file=True)
    paths = start_run(machine, base, "r")
    with connect(machine, paths) as vm:
        write(vm, 71)
    power_off(machine, paths)
    paths.parallel_file.write_text("printed")
    with socket.create_server(("127.0.0.1", 0)) as taken:  # so QEMU itself does not start
        display = taken.getsockname()[1] - VNC_BASE_PORT
        with pytest.raises(LaunchError, match="QEMU did not start"):
            start_again(machine, base, "r", RunOptions(vnc_display=display))
    assert run_names(base) == ["r"]
    start_again(machine, base, "r")
    with connect(machine, paths) as vm:
        assert holds(vm, 71)
    assert paths.parallel_file.read_text() == "printed"


def test_discard_stops_a_running_machine(machine: Machine, base: MachinePaths) -> None:
    paths = start_run(machine, base, "r")
    pid = running_pid(paths)
    assert discard(base, "r")
    assert not Path(f"/proc/{pid}").exists()


@pytest.fixture
def wintage_workspace(tmp_path: Path) -> Workspace:
    machines = tmp_path / "machines"
    machines.mkdir()
    shutil.copy(REPO_MACHINES / "bios-only.toml", machines)
    return Workspace(tmp_path)


@pytest.fixture
def wintage_host() -> None:
    """Keep the machines here: the workspace above is on this computer."""


@pytest.mark.usefixtures("machine")
def test_the_fixture_gives_running_machines(
    wintage_run: StartRun, wintage_workspace: Workspace
) -> None:
    first, second = wintage_run("bios-only"), wintage_run("bios-only")
    assert first.status() == second.status() == "running"
    base = wintage_workspace.paths(first.machine)
    assert len(run_names(base)) == 2
    save_ready(first, base, "point")
    assert wintage_run("bios-only", ready="point").status() == "running"


SESSION = """
import sys, time
from pathlib import Path
from wintage.throwaway import throwaway
from wintage.workspace import Workspace
workspace = Workspace(Path(sys.argv[1]))
machine = workspace.machine("bios-only")
with throwaway(machine, workspace.paths(machine)):
    print("up", flush=True)
    time.sleep(60)
"""


def test_the_run_of_a_killed_session_is_pruned(
    machine: Machine, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def wintage(*words: str) -> str:
        assert cli.main(["--root", str(tmp_path), *words]) == 0
        return capsys.readouterr().out

    shutil.copytree(REPO_MACHINES, tmp_path / "machines")
    base = Workspace(tmp_path).paths(machine)
    command = [sys.executable, "-c", SESSION, str(tmp_path)]
    try:
        with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as session:
            assert session.stdout is not None
            assert session.stdout.readline() == "up\n"
            assert "nothing was left" in wintage("prune")
            session.kill()
        (run,) = run_names(base)
        assert "CR0=" in wintage("monitor", f"bios-only@{run}", "info", "registers")
        pid = running_pid(run_paths(base, run))
        assert pid is not None
        assert "its test session is gone" in wintage("prune")
        assert run_names(base) == []
        assert not Path(f"/proc/{pid}/cmdline").exists()
    finally:
        for left in run_names(base):
            discard(base, left)
