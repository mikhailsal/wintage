"""The mouse in a real Windows 98: it hits a pixel, a text, and says when it cannot.

It needs the owner's Windows, so it runs only where there is a ready point ``desktop`` and
``wintage fonts win98se`` has been run.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from wintage.acting import Step, perform
from wintage.clicking import Click, Drop
from wintage.pointer import KNOWN, NotClickedError
from wintage.throwaway import ready_names
from wintage.waiting import WaitSpec
from wintage.workspace import Workspace, default_root

if TYPE_CHECKING:
    from wintage.image import Region
    from wintage.pytest_plugin import StartRun
    from wintage.vm import Vm

pytest_plugins = ["wintage.pytest_plugin"]
pytestmark = pytest.mark.integration


@pytest.fixture
def vm(wintage_run: StartRun) -> Vm:
    workspace = Workspace(default_root())
    base = workspace.paths(workspace.machine("win98se"))
    if "desktop" not in ready_names(base) or not base.fonts.is_dir():
        pytest.skip("needs win98se with a ready point `desktop` and its fonts")
    return wintage_run("win98se", ready="desktop")


def test_the_mouse_hits_what_it_is_aimed_at(vm: Vm) -> None:
    vm.wait(WaitSpec(stable=2))
    (vm.paths.folder / KNOWN).unlink(missing_ok=True)  # look for the place, as on a cold machine
    for x, y in ((431, 257), (333, 142)):
        # The menu of the desktop opens with its corner exactly at the pointer.
        at = Click(at=(x, y), button="right")
        opened = perform(vm, Step(click=at, wait=WaitSpec(change=True, stable=1)))
        assert opened.ok, opened.message
        assert opened.changed is not None
        assert (opened.changed.x, opened.changed.y) == (x, y)
        vm.press("esc")
        vm.wait(WaitSpec(stable=1))
    assert (vm.paths.folder / KNOWN).is_file()  # so the second click was quick
    with pytest.raises(NotClickedError, match="is not on the screen"):
        vm.click("нет такого текста")
    vm.click("Пуск")
    vm.wait_for_text("Завершение работы")
    vm.click("Программы")
    vm.wait_for_text("Стандартные")


def _window(vm: Vm) -> Region:
    active = vm.front().active
    assert active is not None
    assert active.region is not None
    return active.region


def test_the_mouse_drags(vm: Vm) -> None:
    vm.press("ctrl-esc")
    vm.wait_for_text("Выполнить")
    vm.wait(WaitSpec(stable=1))
    asked = Step(click=Click("Выполнить"), wait=WaitSpec(window="^Запуск", stable=1))
    assert perform(vm, asked).ok
    before = _window(vm)
    title = Click(at=(before.x + 60, before.y + 10), drop=Drop(by=(150, -200)))
    moved = perform(vm, Step(click=title, wait=WaitSpec(change=True, stable=1)))
    assert moved.ok, moved.message
    assert _window(vm) == replace(before, x=before.x + 150, y=before.y - 200)  # to the very pixel
    vm.press("esc")
    vm.wait(WaitSpec(stable=1))
    thrown = Click("^Outlook Express$", drop=Drop("^Корзина$"))
    asks = WaitSpec(window="^Подтверждение удаления", stable=1)
    dropped = perform(vm, Step(click=thrown, wait=asks))
    assert dropped.ok, dropped.message
