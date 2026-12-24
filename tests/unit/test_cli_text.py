"""``text``, ``find``, ``fonts`` and a machine that reads its own graphics screen."""

from __future__ import annotations

import dataclasses
import os
import re
import shutil
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from letters import WHITE, Canvas, fnt, fon, make_font

from wintage import cli
from wintage.cli_text import print_front, print_places, print_text
from wintage.fontfiles import (
    FontsMissingError,
    _partition_offset,
    _replace_folder,
    _run,
    fetch_fonts,
)
from wintage.front import Front, Layer, Window
from wintage.health import Probe, parse_registers
from wintage.image import Region
from wintage.machine import Disk, load_machine
from wintage.png import RgbImage
from wintage.qemu import LaunchError, MachinePaths, machine_paths
from wintage.targets import UsageError
from wintage.textscreen import TextScreen, VideoState
from wintage.throwaway import run_paths
from wintage.vm import Vm, _reader_for
from wintage.waiting import WaitSpec, WaitTimeoutError
from wintage.win9x import WindowsUnreadError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from wintage.qmp import QmpClient

FONT = make_font()
REPO_MACHINES = Path(__file__).resolve().parents[2] / "machines"
MACHINE = dataclasses.replace(load_machine(REPO_MACHINES, "bios-only"), name="m")
RUNNING = parse_registers(
    "SS =0000 0\nCS =f000 000f0000\nESP=00001000 EIP=0000b5a8 EFL=00000246 HLT=0 CR0=00000010\n"
)


class DesktopVm(Vm):
    """A machine in a graphics mode that shows a painted picture."""

    def __init__(self, paths: MachinePaths) -> None:
        super().__init__(MACHINE, paths, cast("QmpClient", None))
        self.canvas = Canvas()
        self.dos: TextScreen | None = None
        self.windows: Front | None = Front(None, None)
        self.stale = False  # Windows switched to graphics and did not tell the BIOS

    def text_screen(self) -> TextScreen | None:
        return self.dos

    def front(self, _frame: RgbImage | None = None, *, search: bool = True) -> Front:
        assert search
        if self.windows is None:
            raise WindowsUnreadError("this is not Windows 95 or 98")
        return self.windows

    def probe(self) -> Probe:
        return Probe(0, "running", 0, RUNNING)

    def frame(self) -> RgbImage:
        if self.dos and not self.stale:
            return RgbImage(720, 400, bytes(720 * 400 * 3))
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


def test_only_the_active_window_is_read_and_searched(
    paths: MachinePaths, capsys: pytest.CaptureFixture[str]
) -> None:
    vm = DesktopVm(paths)
    vm.canvas.write((5, 3), "ДОСКА", FONT)
    vm.canvas.box((3, 19, 60, 13), (0, 0, 128))
    vm.canvas.write((5, 20), "ЖАРКО", FONT, WHITE)
    lower = Region(0, 18, 160, 22)
    vm.windows = Front(Window("Notepad", "Кот", lower), None, (Layer(lower, lower, active=True),))
    assert print_text(vm, active=True) == 0
    assert capsys.readouterr().out.endswith("\tЖАРКО\n")
    assert print_places(vm, "ДОСКА", active=True) == 1
    assert "not in the active window" in capsys.readouterr().err
    assert print_front(vm) == 0
    active, highlighted = capsys.readouterr().out.splitlines()
    assert active == "active\t0,18,160,22\tNotepad\tКот"
    assert re.fullmatch(r"highlighted\t5,20,\d+,11\ttext\tЖАРКО", highlighted)


def test_a_line_that_goes_on_in_another_window_is_cut(
    paths: MachinePaths, capsys: pytest.CaptureFixture[str]
) -> None:
    vm = DesktopVm(paths)
    vm.canvas.write((5, 3), "ДОСКА PYO", FONT)
    left = Region(0, 0, 42, 30)
    vm.windows = Front(None, None, (Layer(left, left, active=True),))
    assert print_text(vm, active=True) == 0
    assert capsys.readouterr().out == "5,3,30,11\tДОСКА\n"
    assert print_places(vm, "PYO", active=True) == 1
    right = Region(42, 0, 80, 30)
    vm.windows = Front(None, None, (Layer(right, right, active=True),))
    assert print_places(vm, "PYO", active=True) == 0
    assert capsys.readouterr().out == "48,8\tPYO\n"


def test_the_commands_look_at_the_active_window(
    paths: MachinePaths, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    vm = DesktopVm(paths)
    vm.canvas.write((5, 3), "ДОСКА", FONT)
    vm.canvas.write((5, 20), "ЖАРКО", FONT)
    lower = Region(0, 18, 160, 22)
    vm.windows = Front(Window("Notepad", "Кот", lower), None, (Layer(lower, lower, active=True),))

    @contextmanager
    def running(_workspace: object, name: str) -> Iterator[Vm]:
        assert name == "m"
        yield vm

    monkeypatch.setattr(cli, "running", running)

    def run(*command: str) -> tuple[int, str, str]:
        code = cli.main(["--root", str(paths.folder), *command])
        return code, *capsys.readouterr()

    assert run("text", "m")[1].count("\n") == 2
    code, said, _ = run("text", "m", "--active")
    assert (code, said.count("\n"), "ДОСКА" in said) == (0, 1, False)
    assert run("find", "m", "ДОСКА")[0] == 0
    assert run("find", "m", "ДОСКА", "--active")[0] == 1
    assert run("front", "m")[:2] == (0, "active\t0,18,160,22\tNotepad\tКот\n")
    vm.windows = None
    for command in (("front", "m"), ("text", "m", "--active"), ("find", "m", "Д", "--active")):
        code, said, why = run(*command)
        assert (code, said) == (1, "")
        assert "not Windows 95 or 98" in why


def test_windows_is_asked_though_the_bios_still_says_text(
    paths: MachinePaths, capsys: pytest.CaptureFixture[str]
) -> None:
    vm = DesktopVm(paths)
    rows, cells = ("Setup".ljust(80), "Exit".ljust(80)), (b"\7" * 80, b"\x70" * 9 + b"\7" * 71)
    vm.dos, vm.stale = TextScreen(VideoState(3, 80, 25, 0, 0, 0), rows, cells), True
    vm.windows = Front(Window("Notepad", "Кот", None), None, layout=0x04190419)
    assert print_front(vm) == 0
    said = capsys.readouterr().out
    assert said == "active\t-\tNotepad\tКот\nlayout\t-\tkeyboard\tRussian\n"


def test_what_is_in_front_without_fonts_and_in_a_text_mode(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    vm = DesktopVm(machine_paths(tmp_path, "m"))  # no fonts
    vm.windows = Front(None, Window("Button", "Да", None))
    assert print_front(vm) == 0
    said = capsys.readouterr()
    assert said.out == "focus\t-\tButton\tДа\n"
    assert "wintage fonts m" in said.err
    rows = ("Setup", "Exit", "Help")
    lines, colours = tuple(row.ljust(80) for row in rows), (0x07, 0x70, 0x07)
    cells = tuple(bytes([colour] * 9 + [0x07] * 71) for colour in colours)
    vm.dos = TextScreen(VideoState(3, 80, 25, 0, 0, 0), lines, cells)
    assert print_front(vm) == 0
    assert capsys.readouterr().out == "highlighted\t-\ttext\tExit\n"
    assert print_text(vm, active=True) == 0  # a full-screen program is all there is
    assert "Setup" in capsys.readouterr().out
    vm.dos = TextScreen(VideoState(3, 80, 25, 0, 0, 0), lines[:1], cells[:1])
    assert print_front(vm) == 1
    assert "nothing is highlighted" in capsys.readouterr().err


def test_a_picture_is_read_again_only_when_it_changes(paths: MachinePaths) -> None:
    vm = DesktopVm(paths)
    vm.canvas.write((5, 3), "ДОСКА", FONT)
    first = vm.read_screen()
    assert vm.read_screen() is first
    vm.canvas.write((5, 20), "ЖАРКО", FONT)
    assert vm.read_screen().text() == "ДОСКА\nЖАРКО"


# Value: protects=a long-lived server reads with new fonts once `wintage fonts` replaced them
# Value: fails_when=the stamp is dropped from the cache's key, or every connection reads the
#   fonts anew (a second each)
# Value: why_new=the other tests use one connection; seam=none; no_claim=a real font folder
def test_fonts_are_kept_between_connections_until_they_change(paths: MachinePaths) -> None:
    def places() -> int:
        vm = DesktopVm(paths)
        vm.canvas.write((5, 3), "ДОСКА", FONT)
        return len(vm.read_screen().text())

    before = _reader_for.cache_info()
    assert (places(), places()) == (5, 5)
    after = _reader_for.cache_info()
    assert (after.misses - before.misses, after.hits - before.hits) == (1, 1)
    (paths.fonts / "test.fon").unlink()
    os.utime(paths.fonts, ns=(1, 1))
    with pytest.raises(FontsMissingError):
        places()


def test_a_text_mode_needs_no_fonts_and_has_no_places(tmp_path: Path) -> None:
    vm = DesktopVm(machine_paths(tmp_path, "m"))
    vm.dos = TextScreen(VideoState(3, 80, 25, 0, 0, 0), ("C:\\>",), ())
    assert vm.wait(WaitSpec(text="C:", timeout=5)).screen is vm.dos
    with pytest.raises(UsageError, match="text mode"):
        print_places(vm, "C:")


def test_an_old_text_screen_under_a_graphics_mode_is_not_read(paths: MachinePaths) -> None:
    vm = DesktopVm(paths)
    vm.dos, vm.stale = TextScreen(VideoState(3, 80, 25, 0, 0, 0), ("C:\\>",), ()), True
    vm.canvas.write((5, 3), "ДОСКА", FONT)
    assert vm.read_screen().text() == "ДОСКА"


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
    monkeypatch.undo()
    monkeypatch.setattr("wintage.fontfiles.shutil.which", lambda _name: None)
    with pytest.raises(LaunchError, match="install mtools"):
        fetch_fonts(machine, paths)
    with pytest.raises(LaunchError, match=r"ls: .*no-such-file"):
        _run(["ls", str(paths.folder / "no-such-file")])


def test_fonts_of_a_run_are_those_of_its_machine(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--root", str(REPO_MACHINES.parent), "fonts", "bios-only@try"]) == 2
    assert "wintage fonts bios-only" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("kind", "signature", "offset"),
    [(0x0B, b"\x55\xaa", 63 * 512), (0x07, b"\x55\xaa", None), (0x0B, b"\0\0", None)],
)
def test_only_a_fat_partition_is_read(
    tmp_path: Path, kind: int, signature: bytes, offset: int | None
) -> None:
    table = bytearray(512)
    table[450], table[454], table[510:] = kind, 63, signature
    disk = tmp_path / "disk.raw"
    disk.write_bytes(table)
    if offset is None:
        with pytest.raises(LaunchError, match="not FAT"):
            _partition_offset(disk)
    else:
        assert _partition_offset(disk) == offset


def test_old_fonts_stay_when_new_ones_cannot_take_their_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, source = tmp_path / "fonts", tmp_path / "new"
    for folder, name in ((target, "old.fon"), (source, "new.fon")):
        folder.mkdir()
        (folder / name).touch()
    rename = Path.rename

    def fail_for_new(path: Path, to: Path) -> Path:
        if path.name == "new":
            raise OSError("disk full")
        return rename(path, to)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", fail_for_new)
        with pytest.raises(OSError, match="disk full"):
            _replace_folder(target, source)
    assert [file.name for file in target.iterdir()] == ["old.fon"]
    _replace_folder(target, source)
    assert [file.name for file in target.iterdir()] == ["new.fon"]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["fonts", "new"]


def test_old_fonts_are_not_deleted_when_they_cannot_be_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target, source = tmp_path / "fonts", tmp_path / "source"
    target.mkdir()
    source.mkdir()
    (target / "old.fon").touch()
    rename = Path.rename

    def fail_into_place(path: Path, to: Path) -> Path:
        if to == target:
            raise OSError("disk full")
        return rename(path, to)

    monkeypatch.setattr(Path, "rename", fail_into_place)
    with pytest.raises(OSError, match="disk full"):
        _replace_folder(target, source)
    assert [path.name for path in tmp_path.glob("fonts-*/old/*")] == ["old.fon"]


def test_a_file_in_the_place_of_the_fonts_is_left_alone(tmp_path: Path) -> None:
    target, source = tmp_path / "fonts", tmp_path / "source"
    target.write_bytes(b"a disk")
    source.mkdir()
    with pytest.raises(LaunchError, match="not a folder"):
        _replace_folder(target, source)
    assert target.read_bytes() == b"a disk"


@pytest.mark.parametrize("name", ["actual.qcow2", "backup.fon/actual.qcow2"])
def test_a_folder_of_fonts_with_something_else_in_it_is_left_alone(
    tmp_path: Path, name: str
) -> None:
    """A machine's disk may be a link to a file in there."""
    target, source = tmp_path / "fonts", tmp_path / "source"
    source.mkdir()
    (target / name).parent.mkdir(parents=True)
    (target / name).write_bytes(b"a disk")
    (target / "old.fon").touch()
    with pytest.raises(LaunchError, match=rf"move {name.partition('/')[0]} away first"):
        _replace_folder(target, source)
    assert (target / name).read_bytes() == b"a disk"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["fonts", "source"]


@pytest.mark.parametrize("kind", ["file", "link", "folder"])
def test_what_appears_during_the_copy_is_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    target, source, other = tmp_path / "fonts", tmp_path / "source", tmp_path / "other"
    source.mkdir()
    other.mkdir()
    copytree = shutil.copytree

    def copy_and_get_in_the_way(old: Path, new: Path) -> None:
        if kind == "file":
            target.touch()
        elif kind == "link":
            target.symlink_to("other")
        else:
            (target / "disk").mkdir(parents=True)
        copytree(old, new)

    monkeypatch.setattr("wintage.fontfiles.shutil.copytree", copy_and_get_in_the_way)
    with pytest.raises(LaunchError, match="away first"):
        _replace_folder(target, source)
    assert {"file": target.is_file, "link": target.is_symlink, "folder": target.is_dir}[kind]()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["fonts", "other", "source"]


@pytest.mark.parametrize("refused", [True, False])
def test_a_file_that_comes_too_late_for_the_check_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, refused: bool
) -> None:
    target, source = tmp_path / "fonts", tmp_path / "source"
    target.mkdir()
    source.mkdir()
    (target / "old.fon").touch()
    (source / "new.fon").touch()
    rename = Path.rename

    def add_a_file(path: Path, to: Path) -> Path:
        result = rename(path, to)
        if path == target and refused:  # seen by the check, but the place is taken again
            (to / "disk").touch()
            target.mkdir()
        elif to == target:  # after the check
            (path.parent / "old" / "disk").touch()
        return result

    monkeypatch.setattr(Path, "rename", add_a_file)
    with pytest.raises(LaunchError if refused else OSError, match=r"away first|not empty"):
        _replace_folder(target, source)
    assert len(list(tmp_path.glob("fonts-*/old/disk"))) == 1
    assert [path.name for path in target.iterdir()] == ([] if refused else ["new.fon"])
