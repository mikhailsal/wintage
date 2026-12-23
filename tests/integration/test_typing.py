"""Latin and Russian text typed in a real Windows 98: in its windows and in DOS.

It needs the owner's Windows, so it runs only where there is a ready point ``desktop`` and
``wintage fonts win98se`` has been run.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest
from startmenu import open_start

from wintage.layouts import RUSSIAN, US
from wintage.throwaway import ready_names
from wintage.typist import NotTypedError
from wintage.waiting import WaitSpec
from wintage.workspace import Workspace, default_root

if TYPE_CHECKING:
    from wintage.pytest_plugin import StartRun

pytest_plugins = ["wintage.pytest_plugin"]
pytestmark = pytest.mark.integration

FIRST, SECOND = 'Привет, "World"! Счёт №5: [a/b]; ёж.', "Цена 10% & JKLMN ОПРСТ"


def test_text_comes_out_as_given_in_windows_and_in_dos(wintage_run: StartRun) -> None:
    workspace = Workspace(default_root())
    base = workspace.paths(workspace.machine("win98se"))
    if "desktop" not in ready_names(base) or not base.fonts.is_dir():
        pytest.skip("needs win98se with a ready point `desktop` and its fonts")
    vm = wintage_run("win98se", ready="desktop")
    vm.wait(WaitSpec(stable=2))  # Windows can lose a key pressed right after a ready point
    vm.press("meta_l-r")
    vm.wait(WaitSpec(window="^Запуск программы$", stable=1))
    vm.type_text("notepad\n")
    vm.wait(WaitSpec(window="Блокнот$", stable=1))
    vm.type_text(f"{FIRST}\n{SECOND}")
    vm.wait(WaitSpec(text=f"(?m)^{re.escape(FIRST)}$"))
    vm.wait(WaitSpec(text=f"(?m)^{re.escape(SECOND)}$"))
    assert vm.front().layout == RUSSIAN.code

    vm.press("alt-ф")
    vm.wait(WaitSpec(highlighted="^Создать$", stable=1))
    with pytest.raises(NotTypedError, match="would close the open menu"):
        vm.type_text("x")
    vm.wait(WaitSpec(highlighted="^Создать$"))
    vm.press("esc")
    vm.press("esc")
    vm.wait(WaitSpec(stable=1))

    open_start(vm)
    with pytest.raises(NotTypedError, match="would close the open menu"):
        vm.type_text("в")
    assert vm.front().menu
    vm.press("esc")
    vm.wait(WaitSpec(stable=1))

    vm.press("meta_l-r")  # another program, with a layout of its own
    vm.wait(WaitSpec(window="^Запуск программы$", stable=1))
    assert vm.front().layout == US.code
    vm.type_text("command\n")
    vm.wait(WaitSpec(window="MS-DOS", stable=2))
    vm.type_text("rem Мир, World №5\n")
    vm.press("alt-ret")
    vm.wait(WaitSpec(text="(?m)>rem Мир, World №5$"))
    vm.type_text("echo Ёж dir/w\n")
    vm.wait(WaitSpec(text="(?m)^Ёж dir/w$"))
    vm.type_text("rem Ж")
    vm.type_text("x\n")  # Latin again, though DOS does not tell its layout
    vm.wait(WaitSpec(text="(?m)>rem Жx$"))
