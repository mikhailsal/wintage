"""The active window, the focus and the highlighted line of a real Windows 98.

It needs the owner's Windows, so it runs only where there is a ready point ``desktop`` and
``wintage fonts win98se`` has been run.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from wintage.cli_text import print_front
from wintage.throwaway import ready_names
from wintage.waiting import WaitSpec
from wintage.workspace import Workspace, default_root

if TYPE_CHECKING:
    from wintage.pytest_plugin import StartRun
    from wintage.vm import Vm
    from wintage.win9x import Window

pytest_plugins = ["wintage.pytest_plugin"]
pytestmark = pytest.mark.integration


def named(window: Window | None) -> tuple[str, str]:
    assert window is not None
    return window.kind, window.title


def highlighted(vm: Vm, capsys: pytest.CaptureFixture[str]) -> list[str]:
    capsys.readouterr()
    assert print_front(vm) == 0
    rows = [line.split("\t") for line in capsys.readouterr().out.splitlines()]
    return [row[-1] for row in rows if row[0] == "highlighted"]


def test_windows_tells_what_is_in_front(
    wintage_run: StartRun, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace = Workspace(default_root())
    base = workspace.paths(workspace.machine("win98se"))
    if "desktop" not in ready_names(base) or not base.fonts.is_dir():
        pytest.skip("needs win98se with a ready point `desktop` and its fonts")
    vm = wintage_run("win98se", ready="desktop")
    vm.wait(WaitSpec(stable=2))
    assert named(vm.front().active) == ("Progman", "Program Manager")
    assert highlighted(vm, capsys) == []

    vm.press("ctrl-esc")
    vm.wait_for_text("Завершение работы")
    vm.press("up")
    vm.wait(WaitSpec(stable=1))
    assert highlighted(vm, capsys) == ["Завершение работы..."]
    vm.press("up")
    vm.wait(WaitSpec(stable=1))
    seen = highlighted(vm, capsys)
    assert seen != ["Завершение работы..."]
    for _ in range(3):  # "Завершение сеанса" may be between them
        if seen[-1].startswith("Выполнить"):
            break
        vm.press("up")
        vm.wait(WaitSpec(stable=1))
        seen += highlighted(vm, capsys)
    assert seen[-1].startswith("Выполнить"), seen
    vm.press("ret")
    vm.wait_for_text("Открыть:")
    vm.wait(WaitSpec(stable=1))
    front = vm.front()
    assert named(front.active) == ("dialog", "Запуск программы")
    assert named(front.focus)[0] == "Edit"

    vm.type_text("notepad\n")
    vm.wait_for_text("Безымянный - Блокнот")
    vm.wait(WaitSpec(stable=1))
    assert named(vm.front().active) == ("Notepad", "Безымянный - Блокнот")
    vm.press("f10")
    vm.press("down")
    vm.wait_for_text("Открыть")
    vm.wait(WaitSpec(stable=1))
    assert highlighted(vm, capsys) == ["Создать"]
