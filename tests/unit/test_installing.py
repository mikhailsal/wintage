from __future__ import annotations

import shutil
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from cdimage import make_cd

from wintage import cli, installing
from wintage.cli_fonts import Taken
from wintage.installing import build, fill, load_install
from wintage.machine import load_secrets
from wintage.qemu import LaunchError, MachinePaths
from wintage.tables import DefinitionError
from wintage.workspace import Workspace

if TYPE_CHECKING:
    from collections.abc import Callable

ROOT = Path(__file__).resolve().parents[2]
MACHINE = """
[qemu]
[disk]
[cdrom]
media = "cd"
[screen]
vnc_display = 0
[ports]
parallel_file = true
"""
INSTALL = """
done = "done"
failed = "failed"
[[file]]
text = "answers.txt"
to = "c:/ANSWERS.INF"
"""


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    """A machine that can be built, as far as its files go."""
    (tmp_path / "cd").write_bytes(make_cd({"A.TXT": b"a"}))
    (tmp_path / "local.toml").write_text(
        f'[media]\ncd = "{tmp_path / "cd"}"\n[secrets]\nkey = "s3cret"\n'
    )
    (tmp_path / "machines").mkdir()
    (tmp_path / "machines" / "m.toml").write_text(MACHINE)
    (tmp_path / "installs" / "m").mkdir(parents=True)
    (tmp_path / "installs" / "m" / "install.toml").write_text(INSTALL)
    (tmp_path / "installs" / "m" / "answers.txt").write_text("key={secret:key}\n")
    return Workspace(tmp_path)


class Guest:
    """What a guest says, a line for each look, and when it turns itself off.

    After a word with "!" it is off already at the look that finds this word.
    """

    def __init__(self, said: str, *, stays: bool = False) -> None:
        self.said = said.split()
        self.stays = stays
        self.paths: MachinePaths | None = None
        self.vnc: int | None = 99
        self.now = 0.0

    def start(self, machine: object, paths: MachinePaths, **_media: object) -> int:
        self.paths, self.vnc = paths, getattr(machine, "vnc_display", 99)
        return 1

    def pid(self, paths: MachinePaths) -> int | None:
        if paths != self.paths:
            return None
        if self.said:
            with paths.parallel_file.open("a", newline="") as port:
                word = self.said.pop(0)
                port.write(word.strip("!").replace("+", "\r\n") + "\r\n")
            return None if word.endswith("!") else 1
        return 1 if self.stays else None

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def play(monkeypatch: pytest.MonkeyPatch, workspace: Workspace) -> Callable[[Guest], list[str]]:
    """Build the machine with a made-up guest; returns what was told."""

    def lay_out(_install: object, _texts: object, _cd: Path, disk: Path, _size: str) -> Path:
        disk.write_bytes(b"disk")
        return disk

    def run(guest: Guest) -> list[str]:
        monkeypatch.setattr(installing, "lay_out", lay_out)
        monkeypatch.setattr(installing, "start", guest.start)
        monkeypatch.setattr(installing, "running_pid", guest.pid)
        monkeypatch.setattr("wintage.installing.time.sleep", guest.sleep)
        monkeypatch.setattr("wintage.installing.time.monotonic", lambda: guest.now)
        told: list[str] = []
        build(workspace, workspace.machine("m"), told.append)
        return told

    return run


def test_the_disk_is_the_machines_once_the_guest_is_done_and_off(
    workspace: Workspace, play: Callable[[Guest], list[str]]
) -> None:
    guest = Guest("copying done")
    assert play(guest)[1:] == ["copying", "done"]
    assert guest.vnc is None  # the display of the definition is the base machine's
    folder = workspace.var_dir / "m"
    assert (folder / "disk.qcow2").read_bytes() == b"disk"
    assert (folder / "disk.qcow2").stat().st_mode & 0o777 == 0o600
    assert not list((folder / "runs").iterdir())


@pytest.mark.parametrize(
    ("guest", "message"),
    [
        (Guest("copying"), "turned itself off before it said 'done'"),
        (Guest("copying failed", stays=True), "setup failed"),
        (Guest("failed+done!"), "setup failed"),
        (Guest("copying", stays=True), "not done in time"),
        (Guest("done", stays=True), "not done in time"),
    ],
)
def test_nothing_is_left_of_a_build_that_did_not_end_well(
    workspace: Workspace, play: Callable[[Guest], list[str]], guest: Guest, message: str
) -> None:
    with pytest.raises(LaunchError, match=message):
        play(guest)
    folder = workspace.var_dir / "m"
    assert not (folder / "disk.qcow2").exists()
    assert not list((folder / "runs").iterdir())


def test_a_guest_that_is_done_gets_little_time_to_turn_itself_off(
    play: Callable[[Guest], list[str]],
) -> None:
    guest = Guest("done", stays=True)
    with pytest.raises(LaunchError):
        play(guest)
    assert guest.now < 100


def test_a_disk_that_is_there_or_comes_meanwhile_is_never_replaced(
    workspace: Workspace, play: Callable[[Guest], list[str]]
) -> None:
    disk = workspace.var_dir / "m" / "disk.qcow2"

    class Late(Guest):
        def sleep(self, seconds: float) -> None:
            super().sleep(seconds)
            disk.write_bytes(b"mine")

    with pytest.raises(LaunchError, match=r"the installed disk is .*/disk-\d+-\d+\.qcow2"):
        play(Late("done"))
    (spare,) = disk.parent.glob("disk-*.qcow2")  # hours of work are not thrown away
    assert spare.read_bytes() == b"disk"
    with pytest.raises(LaunchError, match="has a disk already"):
        play(Guest("done"))
    assert disk.read_bytes() == b"mine"


def test_two_builds_of_a_machine_do_not_meet(
    workspace: Workspace, play: Callable[[Guest], list[str]]
) -> None:
    other = workspace.var_dir / "m" / "runs" / "build"
    other.mkdir(parents=True)
    with pytest.raises(LaunchError, match="m@build is there already"):
        play(Guest("done"))
    assert other.is_dir()


def test_a_build_that_was_ended_leaves_the_next_one_alone(
    workspace: Workspace, play: Callable[[Guest], list[str]]
) -> None:
    folder = workspace.var_dir / "m" / "runs" / "build"

    class Ended(Guest):
        def sleep(self, seconds: float) -> None:
            super().sleep(seconds)
            shutil.rmtree(folder)
            folder.mkdir()
            self.paths = None

    with pytest.raises(LaunchError, match="turned itself off"):
        play(Ended("copying"))
    assert folder.is_dir()


def test_secrets_and_old_pictures_are_not_shown(
    workspace: Workspace, play: Callable[[Guest], list[str]]
) -> None:
    picture = workspace.var_dir / "m" / "tmp" / "build-failed.png"
    picture.parent.mkdir(parents=True)
    picture.write_bytes(b"of another build")
    assert play(Guest("key=s3cret done"))[1:] == ["key=...", "done"]
    assert not picture.exists()


@pytest.mark.parametrize(
    ("file", "old", "new", "message"),
    [
        ("machines/m.toml", 'media = "cd"', "", "no .cdrom. media"),
        ("machines/m.toml", "parallel_file = true", "", "parallel_file = true"),
        ("installs/m/answers.txt", "secret:key", "secret:other", r'other = "\.\.\."'),
        ("installs/m/answers.txt", "key=", "ключ=", "cannot be written in ascii"),
        ("installs/m/install.toml", "c:/ANSWERS.INF", "/ANSWERS.INF", "`to` must be a path on"),
        ("installs/m/install.toml", "c:/ANSWERS.INF", "c:/", "`to` must be a path on"),
        ("installs/m/install.toml", 'done = "done"', "", "on its parallel port"),
        ("installs/m/install.toml", "text =", "txt =", "unknown field"),
    ],
)
def test_a_mistake_is_told_before_anything_is_made(
    workspace: Workspace, file: str, old: str, new: str, message: str
) -> None:
    path = workspace.root / file
    path.write_text(path.read_text().replace(old, new), "utf-8")
    with pytest.raises(DefinitionError, match=message) as error:
        build(workspace, workspace.machine("m"), print)
    assert "s3cret" not in str(error.value)
    assert not workspace.var_dir.exists()


def test_a_machine_nobody_has_written_down_is_told(workspace: Workspace) -> None:
    with pytest.raises(DefinitionError, match="nobody has written down"):
        load_install(workspace.installs_dir / "other")


def test_secrets_are_strings_of_the_local_file(tmp_path: Path) -> None:
    local = tmp_path / "local.toml"
    assert load_secrets(local) == {}
    local.write_text('[secrets]\na = "zq9"\nb = 2\n')
    with pytest.raises(DefinitionError, match="maps names to strings") as error:
        load_secrets(local)
    assert "zq9" not in str(error.value)
    assert fill("{secret:a}, {b}", {"a": "x"}, local) == "x, {b}"


def test_the_command_says_how_to_look_and_takes_the_fonts(
    workspace: Workspace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("wintage.cli_build.build", lambda *_: Path("disk"))
    taken = Taken(["a.fon"], ["A 9"], ["b.ttf: not a TrueType font"], 2)
    monkeypatch.setattr("wintage.cli_build.take_fonts", lambda *_: taken)
    assert cli.main(["--root", str(workspace.root), "build", "m"]) == 0
    out, err = capsys.readouterr()
    assert "left out: b.ttf: not a TrueType font" in err
    assert "m@build" in out
    assert "2 fonts" in out
    assert cli.main(["--root", str(workspace.root), "build", "m@try"]) == 2


def test_the_installs_of_this_repository_can_be_read() -> None:
    folders = list((ROOT / "installs").iterdir())
    assert folders
    for folder in folders:
        assert folder.name in {file.stem for file in (ROOT / "machines").glob("*.toml")}
        install = load_install(folder)
        for answers in install.answers:
            text = (folder / answers.text).read_text("utf-8")
            assert fill(text, {"win98se-ru-key": "x"}, folder).encode(answers.encoding)
        said = "".join((folder / answers.text).read_text("utf-8") for answers in install.answers)
        assert install.done in said
        assert install.failed in said
