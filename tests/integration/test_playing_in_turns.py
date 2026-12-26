"""Turns with a real Windows 98: it stands still while its driver thinks, and takes the keys.

It needs the owner's Windows, so it runs only where there is a ready point ``desktop`` and
``wintage fonts win98se`` has been run.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

import pytest
from startmenu import LAST, open_start
from windows import start_windows

from wintage.acting import Step
from wintage.clicking import Click
from wintage.waiting import WaitSpec

if TYPE_CHECKING:
    from pathlib import Path

    from wintage.pytest_plugin import StartRun
    from wintage.vm import Vm

pytest_plugins = ["wintage.pytest_plugin"]
pytestmark = pytest.mark.integration


@pytest.fixture
def vm(wintage_run: StartRun) -> Vm:
    return start_windows(wintage_run, "desktop")


def chosen(vm: Vm, line: str) -> bool:
    return vm.perform(Step(wait=WaitSpec(highlighted=line, timeout=5))).ok


def test_windows_takes_the_keys_of_a_turn_and_then_stands_still(vm: Vm) -> None:
    open_start(vm)
    vm.turn()
    frame = vm.frame()
    time.sleep(1)
    assert vm.frame() == frame
    moved = vm.turn("up", ":0.4")  # the last line of the menu
    assert moved.changed is not None, moved.message
    frame = vm.frame()
    assert frame == moved.frame
    assert chosen(vm, LAST)
    assert vm.status() == "paused"
    held = vm.turn("up:0.9", ":0.3", frames=4)  # from a keyboard it would come again too
    assert len({picture.pixels for picture in held.frames}) > 2
    assert not chosen(vm, LAST)


def test_what_needs_the_guest_to_run_works_between_turns(vm: Vm, tmp_path: Path) -> None:
    vm.turn(":0.1")
    opened = vm.perform(Step(click=Click("^Пуск$"), wait=WaitSpec(LAST, timeout=60)))
    assert opened.ok, opened.message
    assert opened.message.endswith("the machine stands still again")
    vm.perform(Step(keys=("esc", "esc"), wait=WaitSpec(stable=1)))
    file = tmp_path / "game.txt"
    file.write_text("a game")
    assert file.name in str(vm.put(file))
    assert vm.status() == "paused"
    vm.save_state("here")
    vm.turn(":0.2")
    vm.load_state("here")
    assert vm.status() == "paused"
    vm.turn("ctrl", go_on=True)
    assert vm.status() == "running"
