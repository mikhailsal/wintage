"""``text``, ``find``, ``fonts`` and a machine that reads its own graphics screen."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from letters import Canvas, fnt, fon, make_font

from wintage import cli
from wintage.cli_text import print_places, print_text
from wintage.cli_wait import UsageError
from wintage.fontfiles import FontsMissingError, fetch_fonts
from wintage.health import Probe, parse_registers
from wintage.machine import Disk, load_machine
from wintage.qemu import LaunchError, MachinePaths, machine_paths
from wintage.textscreen import TextScreen, VideoState
from wintage.throwaway import run_paths
from wintage.vm import Vm
from wintage.waiting import WaitSpec, WaitTimeoutError

if TYPE_CHECKING:
    from wintage.png import RgbImage
    from wintage.qmp import QmpClient

FONT = make_font()
REPO_MACHINES = Path(__file__).resolve().parents[2] / "machines"
MACHINE = dataclasses.replace(load_machine(REPO_MACHINES, "bios-only"), name="m")
RUNNING = parse_registers("EIP=0000b5a8 EFL=00000246 HLT=0\nCS =f000 000f0000\nCR0=00000010\n")


class DesktopVm(Vm):
    """A machine in a graphics mode that shows a painted picture."""

    def __init__(self, paths: MachinePaths) -> None:
        super().__init__(MACHINE, paths, cast("QmpClient", None))
        self.canvas = Canvas()
        self.dos: TextScreen | None = None

    def text_screen(self) -> TextScreen | None:
        return self.dos

    def probe(self) -> Probe:
        return Probe(0, "running", 0, RUNNING)

    def frame(self) -> RgbImage:
        return self.canvas.image()


@pytest.fixture
def paths(tmp_path: Path) -> MachinePaths:
    base = machine_paths(tmp_path, "m")
    base.fonts.mkdir(parents=True)
    (base.fonts / "test.fon").write_bytes(fon(fnt()))
    return base


def test_text_and_find_on_a_graphics_screen(
    paths: MachinePaths, capsys: pytest.CaptureFixture[str]
) -> None:
    vm = DesktopVm(run_paths(paths, "try"))  # a run reads with its machine's fonts
    vm.canvas.write((5, 3), "ДОСКА PYO", FONT)
    assert print_text(vm) == 0
    assert capsys.readouterr().out == "5,3,52,11\tДОСКА PYO\n"
    assert print_places(vm, "PYO") == 0
    assert capsys.readouterr().out == "48,8\tДОСКА PYO\n"
    assert print_places(vm, "HYDPA") == 1
    assert "not on the screen" in capsys.readouterr().err


def test_a_picture_is_read_again_only_when_it_changes(paths: MachinePaths) -> None:
    vm = DesktopVm(paths)
    vm.canvas.write((5, 3), "ДОСКА", FONT)
    first = vm.read_screen()
    assert vm.read_screen() is first
    vm.canvas.write((5, 20), "ЖАРКО", FONT)
    assert vm.read_screen().text() == "ДОСКА\nЖАРКО"


def test_a_text_mode_needs_no_fonts_and_has_no_places(tmp_path: Path) -> None:
    vm = DesktopVm(machine_paths(tmp_path, "m"))
    vm.dos = TextScreen(VideoState(3, 80, 25, 0, 0, 0), ("C:\\>",), ())
    assert vm.wait(WaitSpec(text="C:")).screen is vm.dos
    with pytest.raises(UsageError, match="text mode"):
        print_places(vm, "C:")


def test_without_fonts_the_command_that_gets_them_is_named(tmp_path: Path) -> None:
    vm = DesktopVm(machine_paths(tmp_path, "m"))
    with pytest.raises(FontsMissingError, match="wintage fonts m"):
        vm.read_screen()


def test_a_wait_sees_text_in_a_window_and_a_timeout_says_what_is_there(paths: MachinePaths) -> None:
    vm = DesktopVm(paths)
    vm.canvas.write((5, 3), "ДОСКА", FONT)
    assert vm.wait(WaitSpec(text="ДОСК")).screen is vm.read_screen()
    with pytest.raises(WaitTimeoutError, match="screen:\nДОСКА"):
        vm.wait(WaitSpec(text="ЖАРКО", timeout=0))


def test_a_bad_pattern_fails_before_the_machine_is_touched(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--root", str(tmp_path), "find", "m", "("]) == 2
    assert "bad regular expression" in capsys.readouterr().err


def test_fonts_are_not_taken_without_a_disk_or_from_a_running_machine(
    paths: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine = dataclasses.replace(MACHINE, disk=Disk("disk.qcow2", "1M"))
    with pytest.raises(LaunchError, match="no disk"):
        fetch_fonts(machine, paths)
    paths.disk("disk.qcow2").touch()
    monkeypatch.setattr("wintage.fontfiles.running_pid", lambda _paths: 1)
    with pytest.raises(LaunchError, match="stop it first"):
        fetch_fonts(machine, paths)
    assert (paths.fonts / "test.fon").is_file()
