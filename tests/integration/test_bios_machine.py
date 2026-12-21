"""A real QEMU: the ``bios-only`` machine's boot menu, read as text and as a picture.

Needs ``qemu-system-i386``; run with ``make test-integration``.
"""

from __future__ import annotations

import shutil
import struct
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from wintage.machine import load_machine
from wintage.png import PNG_SIGNATURE
from wintage.qemu import LaunchError, machine_paths, running_pid, start, stop
from wintage.vm import WaitTimeoutError, connect

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.vm import Vm

pytestmark = pytest.mark.integration
REPO_MACHINES = Path(__file__).resolve().parents[2] / "machines"


@pytest.fixture
def vm(tmp_path: Path) -> Iterator[Vm]:
    if shutil.which("qemu-system-i386") is None:
        pytest.skip("qemu-system-i386 is not installed")
    machine = load_machine(REPO_MACHINES, "bios-only")
    paths = machine_paths(tmp_path / "var", machine.name)
    start(machine, paths)
    try:
        with connect(machine, paths) as running:
            yield running
    finally:
        stop(paths)
    assert running_pid(paths) is None


def test_boot_menu_appears_and_answers_keys(vm: Vm, tmp_path: Path) -> None:
    assert vm.status() == "running"
    vm.wait_for_text(r"Press ESC for boot menu", timeout=60)
    vm.press("esc")
    screen = vm.wait_for_text(r"Select boot device", timeout=30)
    assert screen.state.mode == 3
    assert (screen.state.columns, screen.state.rows) == (80, 25)

    out = tmp_path / "menu.png"
    assert vm.screenshot(out) == (720, 400)
    png = out.read_bytes()
    assert png.startswith(PNG_SIGNATURE)
    assert struct.unpack(">II", png[16:24]) == (720, 400)


def test_waiting_for_absent_text_times_out_with_the_screen(vm: Vm) -> None:
    vm.wait_for_text(r"Press ESC", timeout=60)
    with pytest.raises(WaitTimeoutError, match="Press ESC"):
        vm.wait_for_text(r"never on this screen", timeout=1, interval=0.2)


def test_starting_twice_is_refused(vm: Vm) -> None:
    with pytest.raises(LaunchError, match="already runs"):
        start(vm.machine, vm.paths)
