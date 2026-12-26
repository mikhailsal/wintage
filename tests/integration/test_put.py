"""Files of this computer in a real Windows 98: on the CD that ``put`` makes.

It needs the owner's Windows, so it runs only where there is a ready point ``desktop`` and
``wintage fonts win98se`` has been run.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from wintage.cddrive import put_back
from wintage.throwaway import ready_names
from wintage.waiting import WaitSpec
from wintage.workspace import Workspace, default_root

if TYPE_CHECKING:
    from pathlib import Path

    from wintage.pytest_plugin import StartRun
    from wintage.vm import Vm

pytest_plugins = ["wintage.pytest_plugin"]
pytestmark = pytest.mark.integration


def run_program(vm: Vm, command: str, window: str) -> None:
    vm.press("meta_l-r")
    vm.wait(WaitSpec(window="^Запуск программы$", stable=1))
    vm.type_text(f"{command}\n")
    vm.wait(WaitSpec(window=window, stable=1))


def test_windows_reads_the_files_that_are_put(wintage_run: StartRun, tmp_path: Path) -> None:
    workspace = Workspace(default_root())
    base = workspace.paths(workspace.machine("win98se"))
    if "desktop" not in ready_names(base) or not base.fonts.is_dir():
        pytest.skip("needs win98se with a ready point `desktop` and its fonts")
    folder = tmp_path / "Папка с игрой"
    folder.mkdir()
    (folder / "Прочти меня.txt").write_bytes("Привет из файла".encode("cp1251"))
    later = tmp_path / "second.txt"
    later.write_text("written later")

    vm = wintage_run("win98se", ready="desktop")
    vm.put(folder)
    run_program(vm, r"d:\Папка с игрой", r"Папка с игрой$")
    vm.wait(WaitSpec(text="^Прочти меня"))
    run_program(vm, r'notepad "d:\Папка с игрой\Прочти меня.txt"', "Блокнот$")
    vm.wait(WaitSpec(text="^Привет из файла$"))
    vm.press("alt-f4")

    assert vm.put(later).seen  # Windows looks by itself, now that the drive has been used
    run_program(vm, r"notepad d:\second.txt", "Блокнот$")
    vm.wait(WaitSpec(text="^written later$"))
    put_back(vm)
