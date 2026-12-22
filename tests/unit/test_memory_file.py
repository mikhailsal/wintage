"""Writing a machine's memory and going on from it, against a scripted QEMU."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from wintage import qemu
from wintage.machine import parse_machine
from wintage.qemu import LaunchError, build_argv, machine_paths
from wintage.qmp import QmpClient, QmpClosedError, QmpError
from wintage.vm import PRESS_HOLD_MS, Vm

COMPLETED = {"status": "completed"}


class FakeQmp:
    """Gives the scripted answers to the query commands; an exception is raised."""

    def __init__(self, *answers: object, writes: Path | None = None) -> None:
        self.answers = list(answers)
        self.writes = writes
        self.sent: list[str] = []
        self.arguments: list[object] = []

    def execute(self, command: str, arguments: object = None) -> object:
        self.sent.append(command)
        self.arguments.append(arguments)
        if command == "migrate" and self.writes:
            self.writes.write_bytes(b"memory")
        if not command.startswith("query-"):
            return {}
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def close(self) -> None:
        self.sent.append("(close)")

    def connect(self) -> None:
        self.sent.append("(connect)")


def vm_on(qmp: FakeQmp, tmp_path: Path) -> Vm:
    machine = parse_machine("m", {"qemu": {"memory_mb": 16}})
    return Vm(machine, machine_paths(tmp_path, "m"), cast("QmpClient", qmp))


def test_the_machine_stays_paused_after_a_save(tmp_path: Path) -> None:
    out = tmp_path / "memory"
    qmp = FakeQmp({"status": "active"}, COMPLETED, writes=out)
    vm_on(qmp, tmp_path).save_memory(out)
    assert qmp.sent == ["stop", "migrate", "query-migrate", "query-migrate"]


def test_a_memory_file_cut_off_by_a_full_disk_is_an_error(tmp_path: Path) -> None:
    out = tmp_path / "memory"
    out.write_bytes(b"an older one")
    qmp = FakeQmp(COMPLETED)  # QEMU says so also when `cat` could not write the end
    with pytest.raises(QmpError, match="not all of it was written"):
        vm_on(qmp, tmp_path).save_memory(out)
    assert qmp.sent[-4:] == ["(close)", "(connect)", "migrate_cancel", "cont"]


@pytest.mark.parametrize(
    "error", [QmpError("no"), QmpClosedError("gone"), TimeoutError("slow"), KeyboardInterrupt()]
)
def test_an_interrupted_save_goes_on_over_a_new_connection(
    tmp_path: Path, error: BaseException
) -> None:
    qmp = FakeQmp(error)
    with pytest.raises(type(error)):
        vm_on(qmp, tmp_path).save_memory(tmp_path / "memory")
    assert qmp.sent[-4:] == ["(close)", "(connect)", "migrate_cancel", "cont"]


def test_a_save_that_takes_too_long_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("wintage.vm.SAVE_MEMORY_TIMEOUT", -1.0)
    qmp = FakeQmp({"status": "active"})
    with pytest.raises(QmpError, match=r"saving the memory to .*: active"):
        vm_on(qmp, tmp_path).save_memory(tmp_path / "memory")
    assert qmp.sent[-1] == "cont"


def test_going_on_waits_until_the_memory_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    loading = {"status": "inmigrate"}
    qmp = FakeQmp(loading, loading, {"status": "paused"})
    qemu._go_on(cast("QmpClient", qmp))
    assert qmp.sent == ["query-status"] * 3 + ["cont"]
    monkeypatch.setattr(qemu, "INCOMING_TIMEOUT", -1.0)
    stuck = FakeQmp(loading)
    with pytest.raises(LaunchError, match="not done in"):
        qemu._go_on(cast("QmpClient", stuck))
    assert "cont" not in stuck.sent


def test_the_memory_path_is_quoted_for_the_shell(tmp_path: Path) -> None:
    machine = parse_machine("m", {"qemu": {"memory_mb": 16}})
    argv = build_argv(machine, machine_paths(tmp_path, "m"), incoming=Path("/a b/it's"))
    assert argv[argv.index("-incoming") + 1] == "exec:cat '/a b/it'\"'\"'s'"


def test_a_press_is_long_enough_for_a_loaded_host(tmp_path: Path) -> None:
    qmp = FakeQmp()
    vm_on(qmp, tmp_path).press("ctrl-esc")
    arguments = qmp.arguments[0]
    assert isinstance(arguments, dict)
    assert arguments["hold-time"] == PRESS_HOLD_MS == 100
