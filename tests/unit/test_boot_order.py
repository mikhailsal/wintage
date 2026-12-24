"""``wintage boot``: which drives the machine boots from after its next reset."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import pytest

from wintage import cli
from wintage.cli_wait import EXIT_USAGE
from wintage.qmp import QmpClient, QmpError
from wintage.vm import Vm

if TYPE_CHECKING:
    from wintage.machine import Machine
    from wintage.qemu import MachinePaths


class Monitor:
    """QEMU's monitor with one answer to everything."""

    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.asked: list[str] = []

    def hmp(self, command: str) -> str:
        self.asked.append(command)
        return self.answer


def machine(monitor: Monitor) -> Vm:
    return Vm(cast("Machine", None), cast("MachinePaths", None), cast("QmpClient", monitor))


@pytest.mark.parametrize("drives", ["d", "c", "dc", "acd", "n"])
def test_the_order_goes_to_qemu(drives: str) -> None:
    monitor = Monitor(f"boot device list now set to {drives}\r\n")
    machine(monitor).set_boot_order(drives)
    assert monitor.asked == [f"boot_set {drives}"]


@pytest.mark.parametrize("drives", ["", "z", "dd", "dcd", "acdn", "d c", "d\n", "d\nquit"])
def test_other_words_never_reach_the_monitor(drives: str) -> None:
    monitor = Monitor("")
    with pytest.raises(ValueError, match="bad boot order"):
        machine(monitor).set_boot_order(drives)
    assert monitor.asked == []


def test_the_command_refuses_other_words_before_it_looks_for_the_machine() -> None:
    with pytest.raises(SystemExit) as told:
        cli.main(["boot", "no-such-machine", "dd"])
    assert told.value.code == EXIT_USAGE


@pytest.mark.parametrize("answer", ["", "Error: no function defined to set boot device list"])
def test_an_answer_that_confirms_nothing_is_an_error(answer: str) -> None:
    with pytest.raises(QmpError, match=r"boot_set d: (no answer|Error)"):
        machine(Monitor(answer)).set_boot_order("d")
