"""A real QEMU: throwaway layers over a tiny disk, ready points, the pytest fixture.

The machine is ``bios-only`` with a small empty disk; ``qemu-io`` in the QEMU monitor plays
the guest that writes to it.
"""

from __future__ import annotations

import dataclasses
import hashlib
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from wintage.machine import Disk, Machine, load_machine
from wintage.qemu import LaunchError, MachinePaths, create_disk, machine_paths, running_pid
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
def base(machine: Machine, tmp_path: Path) -> MachinePaths:
    paths = machine_paths(tmp_path / "v", "m")
    paths.folder.mkdir(parents=True)
    create_disk(machine, paths)
    return paths


def digest(base: MachinePaths) -> str:
    return hashlib.sha256(base.disk("disk.qcow2").read_bytes()).hexdigest()


def write(vm: Vm, byte: int) -> None:
    vm.qmp.hmp(f'qemu-io ide0-hd0 "write -P {byte} 0 512"')
    assert holds(vm, byte)


def holds(vm: Vm, byte: int) -> bool:
    """Whether the first sector is full of this byte (qemu-io reports a mismatch as text)."""
    answer: str = vm.qmp.hmp(f'qemu-io ide0-hd0 "read -P {byte} 0 512"')
    return "failed" not in answer.lower() and "error" not in answer.lower()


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
    with throwaway(machine, base) as vm:
        assert holds(vm, 0)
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


def test_discard_stops_a_running_machine(machine: Machine, base: MachinePaths) -> None:
    paths = start_run(machine, base, "r")
    pid = running_pid(paths)
    assert discard(run_paths(base, "r"))
    assert not Path(f"/proc/{pid}").exists()


@pytest.fixture
def wintage_workspace(tmp_path: Path) -> Workspace:
    machines = tmp_path / "machines"
    machines.mkdir()
    shutil.copy(REPO_MACHINES / "bios-only.toml", machines)
    return Workspace(tmp_path)


@pytest.mark.usefixtures("machine")
def test_the_fixture_gives_running_machines(
    wintage_run: StartRun, wintage_workspace: Workspace
) -> None:
    first, second = wintage_run("bios-only"), wintage_run("bios-only")
    assert first.status() == second.status() == "running"
    assert len(run_names(wintage_workspace.paths(first.machine))) == 2
