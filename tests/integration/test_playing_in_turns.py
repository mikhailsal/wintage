"""Turns with a real Windows 98: it stands still while its driver thinks, and takes the keys.

It needs the owner's Windows, so it runs only where there is a ready point ``desktop`` and
``wintage fonts win98se`` has been run.
"""

from __future__ import annotations

import re
import time
from dataclasses import replace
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


def test_the_mouse_plays_its_part_of_a_turn(vm: Vm) -> None:
    vm.wait(WaitSpec(stable=2))
    # With a look after each stretch the way took 0.8 s. The first turn of a run rests 0.5 s more.
    for x, y, most in ((431, 257, 1.3), (333, 142, 0.8)):
        # The menu of the desktop opens with its corner exactly at the pointer.
        opened = vm.turn(f"right-click@{x},{y}", ":0.7")
        assert opened.ok, opened.message
        assert opened.changed is not None, opened.message
        assert (opened.changed.x, opened.changed.y) == (x, y), opened.message
        told = re.match(
            r"([\d.]+) s of its time went by, ([\d.]+) s of them on the way", opened.message
        )
        assert told is not None, opened.message
        assert float(told[2]) < most, opened.message
        assert vm.status() == "paused"
        vm.turn("esc", ":0.5")
    vm.perform(Step(keys=("meta_l-r",), wait=WaitSpec(window="^Запуск программы$", stable=1)))
    active = vm.front().active
    assert active is not None
    assert active.region is not None
    before = active.region
    title = before.x + 60, before.y + 10
    moved = vm.turn(f"drag@{title[0]},{title[1]}..+150,-200:0.5", ":0.3")
    assert moved.ok, moved.message
    active = vm.front().active
    assert active is not None
    assert active.region == replace(before, x=before.x + 150, y=before.y - 200), moved.message


def test_a_turn_that_cannot_lead_the_pointer_leaves_the_machine_still(vm: Vm) -> None:
    broken = vm.turn("up", "shift-click@5000,20", go_on=True)
    assert not broken.ok
    assert "5000,20 is outside" in broken.message
    assert vm.status() == "paused"
    aimed = vm.turn("aim@+50,0:0.2")
    assert aimed.ok, aimed.message
