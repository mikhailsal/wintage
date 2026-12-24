"""What killed programs left is found and deleted; what somebody still uses is not."""

from __future__ import annotations

import socket
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from wintage import cli, throwaway
from wintage.pruning import OWNER, is_left, owned
from wintage.qemu import MachinePaths, machine_paths

if TYPE_CHECKING:
    from pathlib import Path

HOLD = """
import sys
from pathlib import Path
from wintage.pruning import owned
with owned(Path(sys.argv[1])):
    print("held", flush=True)
    sys.stdin.read()
"""


@pytest.fixture
def base(tmp_path: Path) -> MachinePaths:
    return machine_paths(tmp_path / "var", "m")


def make_run(base: MachinePaths, name: str, *, left: bool) -> Path:
    folder = base.folder / "runs" / name
    folder.mkdir(parents=True)
    if left:
        (folder / OWNER).touch()
    return folder


def prune(root: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = cli.main(["--root", str(root), "prune"])
    return code, capsys.readouterr().out


def test_only_the_runs_of_dead_owners_are_deleted(
    base: MachinePaths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dead = make_run(base, "dead", left=True)
    mine = make_run(base, "mine", left=False)
    by_hand = make_run(base, "by-hand", left=False)
    with owned(mine):
        code, told = prune(tmp_path, capsys)
    assert [each.exists() for each in (dead, mine, by_hand)] == [False, True, True]
    assert (code, told.count("\n")) == (0, 1)
    assert "m@dead: stopped and deleted" in told
    (mine / OWNER).unlink()
    assert prune(tmp_path, capsys) == (0, "nothing was left behind\n")


def test_a_folder_is_left_as_soon_as_its_owner_is_killed(tmp_path: Path) -> None:
    command = [sys.executable, "-c", HOLD, str(tmp_path)]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as owner:
        assert owner.stdout is not None
        assert owner.stdout.readline() == b"held\n"
        assert not is_left(tmp_path)
        owner.kill()
        owner.wait()
        assert is_left(tmp_path)


def test_a_new_run_of_the_same_name_is_not_deleted_for_the_old_one(
    base: MachinePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = make_run(base, "a", left=True)
    lock = throwaway._locked

    def after_another_command(paths: MachinePaths, how: int) -> object:
        (folder / OWNER).unlink(missing_ok=True)  # the run is now one of `wintage up`
        return lock(paths, how)

    monkeypatch.setattr(throwaway, "_locked", after_another_command)
    assert not throwaway.discard_left(base, "a")
    assert folder.is_dir()


def test_what_cannot_be_deleted_is_told_and_the_rest_goes(
    base: MachinePaths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (base.folder.parent / "a-file").mkdir(parents=True)
    (base.folder.parent / "a-file" / "runs").touch()
    alive, dead = make_run(base, "a", left=True), make_run(base, "b", left=True)
    with socket.socket(socket.AF_UNIX) as qemu:  # it runs, but its pid file is gone
        qemu.bind(str(alive / "qmp.sock"))
        qemu.listen()
        code, told = prune(tmp_path, capsys)
    assert [code, alive.is_dir(), dead.exists()] == [1, True, False]
    assert "m@b: stopped and deleted" in told
    assert "m@a: NOT deleted: its QEMU runs" in told


def test_left_copies_of_a_disk_go_and_other_folders_stay(
    base: MachinePaths, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    left, used, others = (base.scratch / name for name in ("fonts-1", "fonts-2", "fonts-backup"))
    for folder in (left, used, others):
        folder.mkdir(parents=True)
        (folder / "disk.raw").write_bytes(b"x")
    (left / OWNER).touch()
    with owned(used):
        code, told = prune(tmp_path, capsys)
    assert [left.exists(), used.exists(), others.exists()] == [False, True, True]
    assert code == 0
    assert "fonts-1: deleted" in told
