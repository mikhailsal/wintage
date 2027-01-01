"""Files for the guest in the CD drive, with a stand-in for QEMU."""

from __future__ import annotations

import contextlib
import json
import socket
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest

from wintage import cddrive, cli, targets
from wintage.cddrive import NoCdError, last_cd, note_cd, put, put_back
from wintage.iso9660 import open_iso
from wintage.mcp_server import Cancel
from wintage.mcp_tools import Toolbox
from wintage.qemu import LaunchError, MachinePaths, machine_paths
from wintage.qmp import QmpClient, QmpError
from wintage.workspace import Workspace

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from wintage.vm import Vm


class Drive:
    """QEMU's CD drive: which file is in, how often it was read, who holds the tray."""

    def __init__(self, cdrom: str | None = None, *, looked_at: bool = True) -> None:
        self.cdrom, self.looked_at = cdrom, looked_at
        self.reads = 5
        self.unanswered = False
        self.locked = 0  # tries that the guest still refuses
        self.error = (
            "Device 'ide1-cd0' is locked and force was not specified, wait for tray to open"
        )

    def execute(self, command: str, arguments: dict[str, str] | None = None) -> object:
        if command == "query-block":
            inserted = {"inserted": {"file": self.cdrom}} if self.cdrom else {}
            return [{"device": "ide0-hd0"}, {"device": "ide1-cd0", **inserted}]
        if command == "query-blockstats":
            return [{"device": "ide1-cd0", "stats": {"rd_operations": self.reads}}]
        assert arguments
        assert arguments["device"] == "ide1-cd0"
        if self.locked:
            self.locked -= 1
            raise QmpError(self.error)
        assert command in ("eject", "blockdev-change-medium")
        self.cdrom = arguments.get("filename")
        self.reads += self.looked_at
        return {}


def machine_with(drive: Drive, tmp_path: Path) -> Vm:
    paths = machine_paths(tmp_path / "var", "m")
    paths.folder.mkdir(parents=True, exist_ok=True)
    return cast("Vm", SimpleNamespace(qmp=drive, paths=paths))


@pytest.fixture
def note(tmp_path: Path) -> Path:
    file = tmp_path / "note.txt"
    file.write_text("hello")
    return file


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cddrive, "SEEN_S", 0.02)
    monkeypatch.setattr(cddrive, "LOOK_S", 0.001)


def discs(vm: Vm) -> list[Path]:
    return sorted(vm.paths.scratch.glob("*.iso"))


def test_files_are_put_in_and_the_cd_comes_back(tmp_path: Path, note: Path) -> None:
    own = tmp_path / "windows.iso"
    own.touch()
    drive = Drive(str(own))
    vm = machine_with(drive, tmp_path)
    given = put(vm, [note])
    assert (given.names, given.seen) == (("note.txt",), True)
    assert "read error" not in str(given)  # Windows' own CD was in the drive
    assert drive.cdrom == str(discs(vm)[0])
    with open_iso(Path(drive.cdrom)) as image:
        assert image.read(image.find("NOTE.TXT")) == b"hello"
    first = drive.cdrom
    given = put(vm, [note, own])  # the CD before is still the machine's own, the first disc is gone
    assert "a program started from it may stop" in str(given)
    assert [str(disc) for disc in discs(vm)] == [drive.cdrom]
    assert drive.cdrom != first
    assert put_back(vm) == str(own)
    assert drive.cdrom == str(own)
    assert not discs(vm)
    with pytest.raises(NoCdError, match="no CD of"):
        put_back(vm)


def test_the_last_cd_is_known_when_qemu_is_gone(tmp_path: Path, note: Path) -> None:
    own = tmp_path / "windows.iso"
    own.touch()
    drive = Drive(str(own))
    vm = machine_with(drive, tmp_path)
    assert last_cd(vm.paths, own) == (own, True)  # nobody has changed it
    put(vm, [note])
    assert last_cd(vm.paths, None) == (Path(str(drive.cdrom)), True)
    drive.locked, drive.error = 1, "no such device"
    with pytest.raises(QmpError):
        put(vm, [note])
    assert last_cd(vm.paths, None) == (Path(str(drive.cdrom)), True)  # the one that stayed in
    put_back(vm)
    assert last_cd(vm.paths, None) == (own, True)


def test_a_change_that_nobody_wrote_down_is_a_guess(
    tmp_path: Path, note: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(_paths: MachinePaths, _cdrom: str | None) -> None:
        raise OSError("No space left on device")

    own = tmp_path / "windows.iso"
    own.touch()
    drive = Drive(str(own))
    vm = machine_with(drive, tmp_path)
    monkeypatch.setattr(cddrive, "note_cd", full)
    for _ in range(2):  # the second one finds the marker of none, too
        put(vm, [note])  # the files are in: that is no failure
        assert last_cd(vm.paths, own) == (Path(str(drive.cdrom)), False)
    put_back(vm)
    assert last_cd(vm.paths, None) == (own, True)  # with the files gone it is clear again


def test_a_killed_change_leaves_no_wrong_word(tmp_path: Path, note: Path) -> None:
    class Killed(Drive):
        """Changes the CD; then the command is killed, and nothing after it is done."""

        gone = False

        def execute(self, command: str, arguments: dict[str, str] | None = None) -> object:
            if self.gone:
                raise QmpError("no command is there to ask")
            answer = super().execute(command, arguments)
            if command == "blockdev-change-medium":
                self.gone = True
                raise KeyboardInterrupt
            return answer

    own = tmp_path / "windows.iso"
    own.touch()
    drive = Killed(str(own))
    vm = machine_with(drive, tmp_path)
    vm.paths.scratch.mkdir()
    note_cd(vm.paths, str(own))  # as after an earlier change
    with pytest.raises((KeyboardInterrupt, QmpError)):
        put(vm, [note])
    assert last_cd(vm.paths, own) == (Path(str(drive.cdrom)), False)


class Cut(QmpClient):
    """A real client whose user presses Ctrl-C while the answer to one command is on its way."""

    cut = ""
    _asked = ""

    def execute(self, command: str, arguments: Mapping[str, object] | None = None) -> object:
        self._asked = command
        return super().execute(command, arguments)

    def _read_message(self) -> dict[str, Any]:
        if self.cut and self._asked == self.cut:
            self.cut = ""
            assert self._reader
            self._reader.peek(1)  # QEMU has done it, and has answered
            raise KeyboardInterrupt
        return super()._read_message()


def answer_for(drive: Drive, server: socket.socket) -> None:
    """Let the stand-in speak QMP with one client."""
    conn, _ = server.accept()
    with conn, conn.makefile("rwb") as stream:
        stream.write(b'{"QMP": {}}\n')
        stream.flush()
        for line in stream:
            asked = json.loads(line)
            known = asked["execute"] != "qmp_capabilities"
            said = drive.execute(asked["execute"], asked.get("arguments")) if known else {}
            stream.write(json.dumps({"return": said}).encode() + b"\n")
            stream.flush()


@pytest.mark.parametrize("command", ["query-blockstats", "blockdev-change-medium"])
def test_an_answer_that_was_cut_off_is_not_taken_for_an_empty_drive(
    tmp_path: Path, note: Path, command: str
) -> None:
    own = tmp_path / "windows.iso"
    own.touch()
    drive = Drive(str(own))
    vm = machine_with(drive, tmp_path)
    put(vm, [note])
    first = drive.cdrom
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(vm.paths.qmp_socket))
        server.listen(1)
        threading.Thread(target=answer_for, args=(drive, server), daemon=True).start()
        with Cut(vm.paths.qmp_socket, timeout=5) as qmp:
            vm.qmp, qmp.cut = qmp, command
            with pytest.raises(KeyboardInterrupt):
                put(vm, [note])
    changed = command == "blockdev-change-medium"
    assert (drive.cdrom != first) == changed
    assert Path(str(drive.cdrom)).is_file()  # the guest reads it
    assert last_cd(vm.paths, own) == (Path(str(drive.cdrom)), not changed)
    vm.qmp = cast("QmpClient", drive)
    assert put_back(vm) == str(own)
    assert not discs(vm)  # what was left behind is gone with the next change


def test_an_empty_drive_is_empty_again(tmp_path: Path, note: Path) -> None:
    drive = Drive()
    vm = machine_with(drive, tmp_path)
    put(vm, [note])
    assert put_back(vm) is None
    assert last_cd(vm.paths, note) == (None, True)
    assert drive.cdrom is None


def test_a_guest_that_does_not_look_yet_is_told(tmp_path: Path, note: Path) -> None:
    given = put(machine_with(Drive(looked_at=False), tmp_path), [note])
    assert not given.seen
    assert "when the drive is opened" in str(given)


def test_a_locked_tray_opens_or_is_told(
    tmp_path: Path, note: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    drive = Drive("/own.iso")
    drive.locked = 2
    vm = machine_with(drive, tmp_path)
    put(vm, [note])
    monkeypatch.setattr(cddrive, "LOCKED_S", 0.01)
    before, drive.locked = drive.cdrom, 10_000
    with pytest.raises(NoCdError, match="holds the CD"):
        put(vm, [note])
    assert drive.cdrom == before
    assert [str(disc) for disc in discs(vm)] == [before]  # the new one is not left behind
    drive.error, drive.locked = "no such device", 1
    with pytest.raises(QmpError, match="no such device"):
        put(vm, [note])


def test_what_cannot_be_put_changes_nothing(tmp_path: Path) -> None:
    drive = Drive("/own.iso")
    vm = machine_with(drive, tmp_path)
    for files in ([], [tmp_path / "none"]):
        with pytest.raises(ValueError, match=r"which files|no such file"):
            put(vm, files)
    assert drive.cdrom == "/own.iso"
    assert not discs(vm)


def test_a_cd_that_is_gone_does_not_come_back(tmp_path: Path, note: Path) -> None:
    drive = Drive(str(tmp_path / "gone.iso"))
    vm = machine_with(drive, tmp_path)
    put(vm, [note])
    with pytest.raises(NoCdError, match="is gone"):
        put_back(vm)
    assert len(discs(vm)) == 1


def test_the_command_and_the_tool_want_files_or_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    asked: list[Sequence[Path]] = []

    def fake(_workspace: Workspace, _target: str, files: Sequence[Path]) -> str:
        asked.append(files)
        return "done"

    monkeypatch.setattr("wintage.cli_put.put_files", fake)
    monkeypatch.setattr("wintage.mcp_tools.put_files", fake)
    root = ["--root", str(tmp_path)]
    assert cli.main([*root, "put", "m@a", "x", "y"]) == 0
    assert cli.main([*root, "put", "m@a", "--back"]) == 0
    assert cli.main([*root, "put", "m@a"]) == 2
    assert cli.main([*root, "put", "m@a", "x", "--back"]) == 2
    assert capsys.readouterr().out == "done\ndone\n"
    box = Toolbox(Workspace(tmp_path))
    assert "done" in str(box.put({"machine": "m@a", "files": ["/x"]}, Cancel()))
    box.put({"machine": "m@a", "back": True}, Cancel())
    assert asked == [[Path("x"), Path("y")], [], [Path("/x")], []]
    for wrong in ({}, {"files": ["x"]}, {"files": ["/x"], "back": True}):
        with pytest.raises(targets.UsageError):
            box.put({"machine": "m@a", **wrong}, Cancel())


def test_a_run_that_stopped_is_told(tmp_path: Path) -> None:
    (tmp_path / "machines").mkdir()
    (tmp_path / "machines" / "m.toml").write_text("[qemu]\nmemory_mb = 16\n")
    with pytest.raises(LaunchError, match="not running"):
        targets.put_files(Workspace(tmp_path), "m@a", [])


def test_the_cd_back_tells_of_the_program_on_the_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vm = SimpleNamespace(put_back=lambda: None)
    done = SimpleNamespace()
    monkeypatch.setattr(targets, "running", lambda *_: contextlib.nullcontext(vm))
    monkeypatch.setattr(targets, "recording", lambda *_: contextlib.nullcontext(done))
    said = targets.put_files(Workspace(tmp_path), "m@a", [])
    assert said.startswith("in the CD drive: nothing; the CD of the last `put` is out")
    assert (done.ok, done.message) == (True, said)
