"""``name`` and ``name@run``: what the command line and the MCP tools tell about, and refuse."""

# Value: protects=overview lists runs and ready points; take_down deletes a run, stops a base;
#   --ready/--vnc and freeze are refused for the wrong kind of target
# Value: fails_when=a run is missing from the list, down reports the wrong word, or a base
#   machine is started with run-only options or frozen
# Value: why_new=only bring_up of a run is tested (test_save_ready); overview, take_down and
#   the refusals have no test; seam=none; no_claim=real QEMU (stubbed start/stop)

from __future__ import annotations

import fcntl
import threading
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from wintage import targets
from wintage.qemu import machine_paths
from wintage.targets import StartOptions, UsageError
from wintage.throwaway import LOCK
from wintage.workspace import Workspace

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    (tmp_path / "machines").mkdir()
    (tmp_path / "machines" / "m.toml").write_text(
        'description = "test machine"\n[qemu]\nmemory_mb = 16\n', encoding="utf-8"
    )
    return Workspace(tmp_path)


def test_a_run_is_frozen_only_once_the_starts_are_over(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A start waits for the monitor connection, and lets nobody else take the lock."""
    order: list[str] = []

    @contextmanager
    def running(*_: object) -> Iterator[None]:
        order.append("connected")
        with (base.folder / LOCK).open("a") as own, pytest.raises(BlockingIOError):
            fcntl.flock(own, fcntl.LOCK_SH | fcntl.LOCK_NB)  # no start may come in between
        yield

    monkeypatch.setattr(targets, "running", running)
    monkeypatch.setattr(targets, "save_locked", lambda *_, **__: order.append("saved"))
    base = machine_paths(workspace.var_dir, "m")
    base.folder.mkdir(parents=True)
    with (base.folder / LOCK).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        freezing = threading.Thread(
            target=targets.freeze, args=(workspace, "m@r", "tag"), kwargs={"replace": False}
        )
        freezing.start()
        freezing.join(0.2)
        assert order == []
    freezing.join(5)
    assert order == ["connected", "saved"]


def test_overview_lists_runs_and_ready_points(workspace: Workspace) -> None:
    base = machine_paths(workspace.var_dir, "m")
    (base.folder / "runs" / "try1").mkdir(parents=True)
    (base.folder / "ready" / "desktop").mkdir(parents=True)
    lines = targets.overview(workspace).splitlines()
    assert lines[0].split()[:2] == ["m", "stopped"]
    assert "m@try1  stopped" in lines[1]
    assert "wintage down m@try1" in lines[1]
    assert lines[2].strip() == "ready points: desktop"


def test_overview_lists_recipes_and_a_broken_one_does_not_hide_the_rest(
    workspace: Workspace,
) -> None:
    folder = workspace.recipes_dir / "m"
    folder.mkdir(parents=True)
    (folder / "a.toml").write_text("about = 5", encoding="utf-8")
    (folder / "b.toml").write_text(
        'about = "Go"\nparams = ["x"]\n[[step]]\nuntil_text = "{x}"', encoding="utf-8"
    )
    broken, good = targets.overview(workspace).splitlines()[1:]
    assert broken.strip().startswith("recipe a: BROKEN: recipe a: about must be str")
    assert good.strip() == "recipe b x=…: Go"


def test_only_a_run_can_be_drafted(workspace: Workspace) -> None:
    with pytest.raises(UsageError, match="m@some-name"):
        targets.draft_of(workspace, "m")
    with pytest.raises(UsageError, match="there is no run m@r"):
        targets.draft_of(workspace, "m@r")
    machine_paths(workspace.var_dir, "m").folder.joinpath("runs", "r").mkdir(parents=True)
    with pytest.raises(ValueError, match="no step to write down in m@r"):
        targets.draft_of(workspace, "m@r")  # nothing was done yet


def test_down_deletes_a_run_and_stops_a_base(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = machine_paths(workspace.var_dir, "m")
    (base.folder / "runs" / "r").mkdir(parents=True)
    assert targets.take_down(workspace, "m@r") == "stopped and deleted"
    assert targets.take_down(workspace, "m@r") == "no such run"
    monkeypatch.setattr(targets, "stop", lambda _paths: False)
    assert targets.take_down(workspace, "m") == "was not running"
    monkeypatch.setattr(targets, "stop", lambda _paths: True)
    assert targets.take_down(workspace, "m") == "stopped"


@pytest.mark.parametrize("options", [StartOptions(ready="p"), StartOptions(vnc=1)])
def test_a_base_machine_takes_no_run_options(workspace: Workspace, options: StartOptions) -> None:
    with pytest.raises(UsageError, match="throwaway runs"):
        targets.bring_up(workspace, "m", options)
    with pytest.raises(UsageError, match="made from a throwaway run"):
        targets.freeze(workspace, "m", "tag", replace=False)


def test_wrong_options_are_told_before_the_media_are_looked_for(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_media(_self: Workspace, _machine: object) -> None:
        raise AssertionError("looked for the CD")

    monkeypatch.setattr(Workspace, "cdrom", no_media)
    with pytest.raises(UsageError, match="throwaway runs"):
        targets.bring_up(workspace, "m", StartOptions(vnc=7))
    for display in (0, -1, 100):  # 0 is the base machine's own
        with pytest.raises(UsageError, match="must be 1 to 99"):
            targets.bring_up(workspace, "m@r", StartOptions(vnc=display))


def test_a_connected_machine_plays_the_recipes_of_its_own_workspace(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    vm = SimpleNamespace(recipes=None)
    monkeypatch.setattr(targets, "running_pid", lambda _paths: 1)
    monkeypatch.setattr(targets, "connect", lambda _machine, _paths: nullcontext(vm))
    with targets.running(workspace, "m"):
        assert vm.recipes == workspace.recipes_dir
