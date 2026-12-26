"""A real QEMU: the ``bios-only`` machine's boot menu, read as text and as a picture.

Needs ``qemu-system-i386``; run with ``make test-integration``.
"""

from __future__ import annotations

import dataclasses
import shutil
import struct
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from wintage.acting import Step
from wintage.image import Region, crop
from wintage.machine import Disk, load_machine
from wintage.png import PNG_SIGNATURE
from wintage.qemu import LaunchError, machine_paths, running_pid, start, stop
from wintage.textscreen import TextScreen
from wintage.vm import connect
from wintage.waiting import MachineStateError, WaitSpec, WaitTimeoutError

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
    assert isinstance(screen, TextScreen)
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


def test_waits_for_the_change_a_key_makes_then_for_stillness(vm: Vm) -> None:
    vm.wait_for_text(r"Press ESC for boot menu", timeout=60)
    before = vm.frame()
    vm.press("esc")
    result = vm.wait(WaitSpec(change=True, stable=1, timeout=20), reference=before)
    # A blink counted as motion would restart the stillness clock until the 20 s timeout.
    # gstack-timing-ok: the bound is the contract; 1.3-1.6 s measured here and in CI
    assert result.elapsed < 5  # the blinking cursor neither counts as a change nor as motion
    screen = vm.text_screen()
    assert screen is not None
    assert "Select boot device" in screen.text()


def test_finds_a_picture_cut_from_the_screen(vm: Vm) -> None:
    vm.wait_for_text(r"Press ESC for boot menu", timeout=60)
    template = crop(vm.frame(), Region(0, 0, 200, 16))  # "SeaBIOS (version ...", row 1
    result = vm.wait(WaitSpec(image=template, region=Region(0, 0, 720, 100), timeout=5))
    assert result.found_at == (0, 0)


def test_a_machine_whose_timer_stopped_fails_the_wait_fast(vm: Vm) -> None:
    vm.wait_for_text(r"Press ESC for boot menu", timeout=60)
    probe = vm.probe()
    assert probe.registers.real_mode
    assert vm.read_linear(0x400, 256)[:0x60] == vm.read_memory(0x400, 256)[:0x60]
    vm.qmp.hmp("o /b 0x21 0xff")  # mask every IRQ on the first PIC: the BIOS timer stops
    with pytest.raises(MachineStateError, match="hung: the BIOS timer stood still"):
        vm.wait(WaitSpec(change=True, timeout=60, hang_after=3))


def test_a_processor_that_tries_one_instruction_for_ever_is_hung(tmp_path: Path) -> None:
    """As a Windows 98 that restarted itself without the computer: the timer goes on."""
    if shutil.which("qemu-system-i386") is None or shutil.which("qemu-img") is None:
        pytest.skip("qemu-system-i386 or qemu-img is not installed")
    machine = load_machine(REPO_MACHINES, "bios-only")
    machine = dataclasses.replace(machine, name="loop", disk=Disk("disk.qcow2", "1M"))
    machine = dataclasses.replace(machine, boot_menu_ms=0)  # else it stays there for 30 s
    paths = machine_paths(tmp_path / "var", machine.name)
    paths.folder.mkdir(parents=True)
    # sti; mov eax, cr0; or al, 8 (TS); mov cr0, eax; fninit; jmp $
    code = bytes.fromhex("fb 0f20c0 0c08 0f22c0 dbe3 ebfe")
    raw = tmp_path / "disk.raw"
    raw.write_bytes(code.ljust(510, b"\0") + b"\x55\xaa" + bytes((1 << 20) - 512))
    disk = str(paths.disk("disk.qcow2"))
    command = ["qemu-img", "convert", "-O", "qcow2", str(raw), disk]
    subprocess.run(command, check=True, capture_output=True)
    start(machine, paths)
    try:
        with connect(machine, paths) as vm:
            said = "hung: the instruction of the numeric processor at 0000:7c09"
            with pytest.raises(MachineStateError, match=said):
                vm.wait(WaitSpec(text="never", timeout=60, hang_after=3))
            ticks = vm.probe().ticks
            time.sleep(0.5)
            assert vm.probe().ticks != ticks
    finally:
        stop(paths)


def test_a_paused_machine_fails_the_wait_at_once(vm: Vm) -> None:
    vm.qmp.execute("stop")
    with pytest.raises(MachineStateError, match="paused"):
        vm.wait(WaitSpec(stable=1, timeout=30))


def boot_drive(vm: Vm) -> int:
    """Read the first drive to boot from out of the CMOS: 2 disk, 3 CD, 4 network."""
    vm.qmp.hmp("o /b 0x70 0x3d")
    return int(vm.qmp.hmp("i /b 0x71").split("=")[1], 16) & 0xF


def reset(vm: Vm) -> None:
    """Reset the machine; the BIOS opens the interrupts again that are masked here before."""
    vm.qmp.hmp("o /b 0x21 0xff")
    vm.qmp.execute("system_reset")
    deadline = time.monotonic() + 30
    while vm.qmp.hmp("i /b 0x21").split("=")[1].strip() == "0xff":
        assert time.monotonic() < deadline, "the BIOS did not start again"
        time.sleep(0.05)
    vm.wait_for_text(r"Press ESC for boot menu", timeout=60)


def test_the_boot_order_holds_over_resets(vm: Vm) -> None:
    vm.wait_for_text(r"Press ESC for boot menu", timeout=60)
    assert boot_drive(vm) == 2
    vm.set_boot_order("d")
    for _ in range(2):
        reset(vm)
        assert boot_drive(vm) == 3
    vm.set_boot_order("c")
    reset(vm)
    assert boot_drive(vm) == 2


def test_the_first_reset_after_boot_once_undoes_the_order(tmp_path: Path) -> None:
    """QEMU does so; the command and the manual say it, and this tells when it changes."""
    if shutil.which("qemu-system-i386") is None:
        pytest.skip("qemu-system-i386 is not installed")
    machine = load_machine(REPO_MACHINES, "bios-only")
    paths = machine_paths(tmp_path / "var", machine.name)
    start(machine, paths, boot_once="d")
    try:
        with connect(machine, paths) as vm:
            vm.wait_for_text(r"Press ESC for boot menu", timeout=60)
            assert boot_drive(vm) == 3
            vm.set_boot_order("n")
            reset(vm)
            assert boot_drive(vm) == 2
            vm.set_boot_order("n")
            reset(vm)
            assert boot_drive(vm) == 4
    finally:
        stop(paths)


def test_between_turns_the_machine_stands_still(vm: Vm) -> None:
    vm.wait_for_text(r"Press ESC for boot menu", timeout=60)
    assert "stands still until the next turn" in vm.turn("esc", ":0.5").message
    before, frame = vm.probe(), vm.frame()
    assert before.status == "paused"
    time.sleep(0.5)  # its driver thinks
    assert vm.probe().ticks == before.ticks
    assert vm.frame() == frame
    outcome = vm.turn(":0.4", ":0.6", frames=3)
    assert len(outcome.frames) == 3
    assert 15 <= vm.probe().ticks - before.ticks <= 24  # 18.2 a second, whatever the pictures took
    seen = vm.perform(Step(wait=WaitSpec("Select boot device", timeout=30)))  # it runs meanwhile
    assert seen.ok, seen.message
    assert vm.status() == "paused"
    vm.turn(go_on=True)
    assert vm.status() == "running"
