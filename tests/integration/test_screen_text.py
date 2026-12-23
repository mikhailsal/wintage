"""Fonts out of a real FAT disk, and reading a real Windows 98 desktop with them.

The desktop needs the owner's Windows, so that test runs only where there is a ready point
``desktop`` and ``wintage fonts win98se`` has been run.
"""

from __future__ import annotations

import dataclasses
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))
from letters import fnt, fon

from wintage.fontfiles import fetch_fonts
from wintage.machine import Disk, load_machine
from wintage.qemu import LaunchError, MachinePaths, machine_paths
from wintage.screentext import ScreenText
from wintage.throwaway import ready_names
from wintage.waiting import WaitSpec, WaitTimeoutError
from wintage.workspace import Workspace, default_root

if TYPE_CHECKING:
    from wintage.pytest_plugin import StartRun

pytest_plugins = ["wintage.pytest_plugin"]
pytestmark = pytest.mark.integration
REPO_MACHINES = Path(__file__).resolve().parents[2] / "machines"
START = 63 * 512  # where Windows 98 puts the first partition


def make_disk(paths: MachinePaths, files: dict[str, bytes], tmp_path: Path) -> None:
    """A partitioned FAT disk in qcow2 with these files in WINDOWS and WINDOWS/FONTS."""
    raw = tmp_path / "disk.raw"
    size = 8 * 1024 * 1024
    table = bytearray(512)
    table[446 + 4] = 0x06
    table[446 + 8 : 446 + 12] = (START // 512).to_bytes(4, "little")
    table[446 + 12 : 446 + 16] = ((size - START) // 512).to_bytes(4, "little")
    table[510:] = b"\x55\xaa"
    raw.write_bytes(bytes(table) + bytes(size - 512))
    image = f"{raw}@@{START}"
    sectors = str((size - START) // 512)
    commands = [
        ["mformat", "-i", image, "-T", sectors, "-h", "16", "-s", "63", "::"],
        ["mmd", "-i", image, "::WINDOWS", "::WINDOWS/FONTS"],
    ]
    for name, data in files.items():
        source = tmp_path / name.rpartition("/")[2]
        source.write_bytes(data)
        commands.append(["mcopy", "-i", image, str(source), f"::WINDOWS/{name}"])
    commands.append(["mattrib", "-i", image, "+h", "::WINDOWS/FONTS/SSERIFE.FON"])
    paths.folder.mkdir(parents=True, exist_ok=True)
    disk = str(paths.disk("disk.qcow2"))
    commands.append(["qemu-img", "convert", "-O", "qcow2", str(raw), disk])
    for command in commands:
        subprocess.run(command, check=True, capture_output=True)


def test_fonts_come_from_the_disk_and_the_disk_stays_as_it_was(tmp_path: Path) -> None:
    if shutil.which("mformat") is None or shutil.which("qemu-img") is None:
        pytest.skip("mtools or qemu-img is not installed")
    paths = machine_paths(tmp_path / "v", "m")
    definition = load_machine(REPO_MACHINES, "bios-only")
    machine = dataclasses.replace(definition, name="m", disk=Disk("disk.qcow2", "8M"))
    ini = b"[boot]\r\nfonts.fon=vgasys.fon\r\n"
    fonts = {f"FONTS/{name}.FON": fon(fnt()) for name in ("SSERIFE", "SSERIFF", "8514SYS")}
    make_disk(paths, {"SYSTEM.INI": ini, **fonts}, tmp_path)
    before = paths.disk("disk.qcow2").read_bytes()
    paths.fonts.mkdir()
    (paths.fonts / "old.fon").touch()

    assert fetch_fonts(machine, paths) == ["sserife.fon"]
    assert (paths.fonts / "sserife.fon").read_bytes() == fon(fnt())
    assert paths.disk("disk.qcow2").read_bytes() == before
    assert list(paths.scratch.iterdir()) == []

    make_disk(paths, {"SYSTEM.INI": ini, "FONTS/SSERIFE.FON": b"not a font"}, tmp_path)
    with pytest.raises(ValueError, match="not a 16-bit"):
        fetch_fonts(machine, paths)
    make_disk(paths, {"SYSTEM.INI": ini, "FONTS/SSERIFE.FON": fon(fnt(kind=1))}, tmp_path)
    with pytest.raises(LaunchError, match="no bitmap fonts"):
        fetch_fonts(machine, paths)
    assert (paths.fonts / "sserife.fon").read_bytes() == fon(fnt())  # the good ones stay


def test_a_windows_98_menu_is_found_by_its_words(wintage_run: StartRun) -> None:
    workspace = Workspace(default_root())
    base = workspace.paths(workspace.machine("win98se"))
    if "desktop" not in ready_names(base) or not base.fonts.is_dir():
        pytest.skip("needs win98se with a ready point `desktop` and its fonts")
    vm = wintage_run("win98se", ready="desktop")
    vm.wait(WaitSpec(stable=2))  # Windows can lose a key pressed right after a ready point
    vm.press("ctrl-esc")
    # The last item: Windows draws a menu from the top down, and a look may come half-way.
    try:
        screen = vm.wait_for_text("Завершение работы", timeout=15)
    except WaitTimeoutError:  # on a busy computer the 2 s are not enough: the keys were lost
        vm.press("ctrl-esc")
        screen = vm.wait_for_text("Завершение работы", timeout=60)
    assert isinstance(screen, ScreenText)
    assert screen.contains(r"Выполнить\.\.\.")
    (item,) = screen.find("Завершение работы")
    (start,) = screen.find("Пуск")
    assert item.center[1] < start.center[1]  # the menu is above the button
    vm.press("esc")
