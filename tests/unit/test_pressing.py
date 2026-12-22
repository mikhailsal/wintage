"""Pressing and typing: what QEMU is told, and how long the keys stay down."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from wintage.machine import parse_machine
from wintage.qemu import machine_paths
from wintage.qmp import QmpClient, QmpError
from wintage.vm import COMBO_HOLD_S, COMBO_SEEN_S, PRESS_HOLD_S, TYPE_HOLD_S, Vm


class Keyboard:
    """Records key events and the time between them; refuses unknown keys, as QEMU does."""

    def __init__(self) -> None:
        self.log: list[str | float] = []
        self.interrupt = False
        self.blind = False
        self.looks = 0
        self.now = 0.0

    def execute(self, command: str, arguments: dict[str, list[dict[str, object]]]) -> object:
        if command == "pmemsave":
            return self.save_flags(cast("dict[str, object]", arguments))
        assert command == "input-send-event"
        for event in arguments["events"]:
            data = cast("dict[str, dict[str, str]]", event["data"])
            if data["key"]["data"] == "nokey":
                raise QmpError("invalid parameter")
            self.log.append(("+" if data["down"] else "-") + data["key"]["data"])
        return {}

    def save_flags(self, arguments: dict[str, object]) -> object:
        """The guest sees the keys at the third look, or never."""
        assert (arguments["val"], arguments["size"]) == (0x417, 1)
        self.looks += 1
        seen = self.looks >= 3 and not self.blind
        Path(str(arguments["filename"])).write_bytes(bytes([0b1100 if seen else 0]))
        return {}

    def sleep(self, seconds: float) -> None:
        self.log.append(round(seconds, 3))
        self.now += seconds
        if self.interrupt:
            raise KeyboardInterrupt


@pytest.fixture
def keyboard(monkeypatch: pytest.MonkeyPatch) -> Keyboard:
    keyboard = Keyboard()
    monkeypatch.setattr("wintage.vm.time.sleep", keyboard.sleep)
    monkeypatch.setattr("wintage.vm.time.monotonic", lambda: keyboard.now)
    return keyboard


@pytest.fixture
def vm(keyboard: Keyboard, tmp_path: Path) -> Vm:
    machine = parse_machine("m", {"qemu": {"memory_mb": 16}})
    return Vm(machine, machine_paths(tmp_path, "m"), cast("QmpClient", keyboard))


def test_a_combination_is_held_until_the_guest_has_seen_it(vm: Vm, keyboard: Keyboard) -> None:
    vm.press("ctrl-esc")
    looks = [0.02, 0.02]
    assert keyboard.log[:-1] == ["+ctrl", "+esc", *looks, COMBO_HOLD_S, "-esc", "-ctrl"]


def test_a_guest_that_keeps_no_flags_gets_the_keys_too(vm: Vm, keyboard: Keyboard) -> None:
    keyboard.blind = True
    vm.press("ctrl-esc")
    assert keyboard.log[-4:-1] == [COMBO_HOLD_S, "-esc", "-ctrl"]
    assert COMBO_SEEN_S <= keyboard.now < COMBO_SEEN_S + 1


def test_a_single_key_is_short(vm: Vm, keyboard: Keyboard) -> None:
    vm.press("ret")
    assert keyboard.log[:-1] == ["+ret", PRESS_HOLD_S, "-ret"]


def test_typing_gives_a_shifted_character_twice_the_time(vm: Vm, keyboard: Keyboard) -> None:
    vm.type_text("aB")
    hold = TYPE_HOLD_S
    plain = ["+a", hold, "-a", hold]
    assert keyboard.log == [*plain, "+shift", "+b", hold, "-b", "-shift", 3 * hold]


def test_nothing_is_typed_if_a_character_has_no_key(vm: Vm, keyboard: Keyboard) -> None:
    with pytest.raises(ValueError, match="no key"):
        vm.type_text("abж")
    assert keyboard.log == []


def test_an_unknown_key_leaves_nothing_down(vm: Vm, keyboard: Keyboard) -> None:
    with pytest.raises(QmpError):
        vm.press("nokey")
    assert keyboard.log == []


def test_an_interrupted_press_releases_the_keys(vm: Vm, keyboard: Keyboard) -> None:
    keyboard.interrupt = True
    with pytest.raises(KeyboardInterrupt):
        vm.press("alt-f4")
    assert keyboard.log == ["+alt", "+f4", 0.02, "-f4", "-alt"]
