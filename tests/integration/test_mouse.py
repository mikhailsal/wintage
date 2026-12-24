"""The mouse in a real Windows 98: it hits a pixel, a text, and says when it cannot.

It needs the owner's Windows, so it runs only where there is a ready point ``desktop`` and
``wintage fonts win98se`` has been run.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from wintage.acting import Step, perform
from wintage.clicking import Click
from wintage.pointer import KNOWN, NotClickedError
from wintage.throwaway import ready_names
from wintage.waiting import WaitSpec
from wintage.workspace import Workspace, default_root

if TYPE_CHECKING:
    from wintage.pytest_plugin import StartRun

pytest_plugins = ["wintage.pytest_plugin"]
pytestmark = pytest.mark.integration


def test_the_mouse_hits_what_it_is_aimed_at(wintage_run: StartRun) -> None:
    workspace = Workspace(default_root())
    base = workspace.paths(workspace.machine("win98se"))
    if "desktop" not in ready_names(base) or not base.fonts.is_dir():
        pytest.skip("needs win98se with a ready point `desktop` and its fonts")
    vm = wintage_run("win98se", ready="desktop")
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
