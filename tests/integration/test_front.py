"""The active window, the focus and the highlighted line of a real Windows 98.

It needs the owner's Windows, so it runs only where there is a ready point ``desktop`` and
``wintage fonts win98se`` has been run.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from wintage.cli_text import print_front
from wintage.throwaway import ready_names
from wintage.waiting import WaitSpec, WaitTimeoutError
from wintage.workspace import Workspace, default_root

if TYPE_CHECKING:
    from wintage.front import Window
    from wintage.pytest_plugin import StartRun
    from wintage.vm import Vm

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
    vm.wait(WaitSpec(highlighted="^Завершение работы"))
    assert highlighted(vm, capsys) == ["Завершение работы..."]
    vm.press("up")
    vm.wait(WaitSpec(stable=1))
    (chosen,) = highlighted(vm, capsys)
    assert chosen != "Завершение работы..."
    for _ in range(3):  # "Завершение сеанса" may be between them
        if chosen.startswith("Выполнить"):
            break
        vm.press("up")
        vm.wait(WaitSpec(stable=1))
        (chosen,) = highlighted(vm, capsys)
    assert chosen.startswith("Выполнить")
    vm.press("ret")
    vm.wait(WaitSpec(window="^Запуск программы$", text="Открыть:"))
    front = vm.front()
    assert named(front.active) == ("dialog", "Запуск программы")
    assert named(front.focus)[0] == "Edit"

    vm.type_text("notepad\n")
    vm.wait(WaitSpec(window="Блокнот$", stable=1))
    assert named(vm.front().active) == ("Notepad", "Безымянный - Блокнот")
    vm.press("f10")
    vm.press("down")
    vm.wait(WaitSpec(window="Блокнот$", highlighted="^Создать$"))
    assert highlighted(vm, capsys) == ["Создать"]
    with pytest.raises(WaitTimeoutError, match="active window: 'Безымянный - Блокнот'"):
        vm.wait(WaitSpec(window="Запуск программы", timeout=1))
