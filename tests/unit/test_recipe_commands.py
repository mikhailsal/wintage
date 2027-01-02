"""``play`` and ``draft`` at the command line and over MCP; what the journal gets from both."""

from __future__ import annotations

import base64
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

import pytest

from wintage import cli, cli_input, cli_recipe, mcp_tools, playing
from wintage.acting import Outcome, Step
from wintage.cli_wait import EXIT_FAILED, EXIT_USAGE
from wintage.fontfiles import FontsMissingError
from wintage.image import Region
from wintage.journal import read_journal
from wintage.mcp_server import Cancel, JsonObject
from wintage.mcp_tools import Toolbox
from wintage.png import RgbImage, decode_png
from wintage.qemu import MachinePaths
from wintage.qmp import QmpClient
from wintage.targets import UsageError
from wintage.win9x import WindowsUnreadError
from wintage.workspace import Workspace

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from wintage.front import Front
    from wintage.waiting import WaitResult, WaitSpec

FRAME = RgbImage(1, 1, b"\1\2\3")
GO = 'about = "Go"\nparams = ["x"]\n[[step]]\ntype = "{x}"\nuntil_text = "Done"\n'


class FakeVm:
    """A run whose screen never changes and cannot be read."""

    def __init__(self, folder: Path) -> None:
        self.paths = MachinePaths(folder, folder.parent)
        self.qmp = QmpClient(self.paths.qmp_socket)
        self.did: list[str] = []
        self.has_picture = True

    def status(self) -> str:
        return "running"

    def frame(self) -> RgbImage:
        if not self.has_picture:
            raise OSError("no space left")
        return FRAME

    def text_screen(self) -> None:
        return None

    def read_screen(self, _frame: RgbImage | None = None) -> object:
        raise FontsMissingError("a graphics mode")

    def front(self, _frame: RgbImage, *, search: bool = True) -> Front:
        del search
        raise WindowsUnreadError("not Windows")

    def type_text(self, text: str, _sleep: object) -> None:
        self.did.append(text)

    def press(self, combo: str, _sleep: object, _seconds: float = 0.0) -> None:
        self.did.append(combo)

    def wait(self, _spec: WaitSpec, _reference: RgbImage | None = None) -> WaitResult:
        raise AssertionError("no wait was asked for")

    def failure_picture(self, recipe: str) -> Path:
        return self.paths.folder / f"{recipe}-failed.png"


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    for folder in ("machines", "recipes/m", "var/m/runs/r"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "machines" / "m.toml").write_text("[qemu]\n", encoding="utf-8")
    (tmp_path / "recipes" / "m" / "go.toml").write_text(GO, encoding="utf-8")
    return Workspace(tmp_path)


@pytest.fixture
def vm(workspace: Workspace, monkeypatch: pytest.MonkeyPatch) -> FakeVm:
    """The run m@r; a step that types "bad" fails."""
    fake = FakeVm(workspace.var_dir / "m" / "runs" / "r")

    @contextmanager
    def running(_workspace: Workspace, _target: str) -> Iterator[FakeVm]:
        yield fake

    def perform(vm: FakeVm, step: Step, _sleep: object) -> Outcome:
        vm.did.append(step.text)
        ok = step.text != "bad"
        return Outcome(ok, "seen" if ok else "TIMEOUT: Done", FRAME)

    for module in (cli, cli_input, cli_recipe, mcp_tools):
        monkeypatch.setattr(module, "running", running)
    for performer in (playing, mcp_tools):
        monkeypatch.setattr(performer, "perform", perform)
    return fake


def command(workspace: Workspace, *words: str) -> int:
    return cli.main(["--root", str(workspace.root), *words])


def test_a_recipe_is_played_from_the_command_line(
    workspace: Workspace, vm: FakeVm, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    shot = tmp_path / "end.png"
    assert command(workspace, "play", "m@r", "go", "x=a=b", "--shot", str(shot)) == 0
    assert vm.did == ["a=b"]
    assert "1/1 type 'a=b': seen\nplayed go" in capsys.readouterr().out
    assert decode_png(shot.read_bytes()) == FRAME
    assert command(workspace, "play", "m@r", "go", "x=bad") == EXIT_FAILED
    out = capsys.readouterr().out
    assert "RECIPE FAILED: go, step 1 of 1 (type 'bad'): TIMEOUT: Done" in out
    assert "no text: a graphics mode" in out
    assert decode_png(vm.failure_picture("go").read_bytes()) == FRAME
    unwritable = str(tmp_path / "no-such-folder" / "end.png")
    assert command(workspace, "play", "m@r", "go", "x=bad", "--shot", unwritable) == EXIT_FAILED
    told = capsys.readouterr()
    assert "no text: a graphics mode" in told.out
    assert f"no picture in {unwritable}" in told.err


def test_a_full_disk_does_not_hide_that_the_recipe_failed(
    workspace: Workspace,
    vm: FakeVm,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def full(*_args: object) -> Path:
        raise OSError("no space left")

    monkeypatch.setattr(vm, "failure_picture", full)
    monkeypatch.setattr(vm, "read_screen", full)
    assert command(workspace, "play", "m@r", "go", "x=bad") == EXIT_FAILED
    told = capsys.readouterr()
    assert "RECIPE FAILED: go" in told.out
    assert "(no text: no space left)" in told.out
    assert "no picture: no space left" in told.err


@pytest.mark.parametrize(
    ("words", "message"),
    [
        (["go"], "needs x"),
        (["go", "x"], "as name=value"),
        (["go", "x=1", "x=2"], "twice"),
        (["go", "x=1", "y=2"], "no parameter y"),
    ],
)
def test_wrong_parameters_are_a_usage_error(
    workspace: Workspace,
    vm: FakeVm,
    capsys: pytest.CaptureFixture[str],
    words: list[str],
    message: str,
) -> None:
    assert command(workspace, "play", "m@r", *words) == EXIT_USAGE
    assert message in capsys.readouterr().err
    assert vm.did == []


def test_what_is_done_at_the_command_line_comes_back_as_a_draft(
    workspace: Workspace, vm: FakeVm, capsys: pytest.CaptureFixture[str]
) -> None:
    assert command(workspace, "type", "m@r", "dir") == 0
    assert command(workspace, "key", "m@r", "ret", "alt-f4") == 0
    assert command(workspace, "play", "m@r", "go", "x=1") == 0
    assert vm.did == ["dir", "ret", "alt-f4", "1"]
    capsys.readouterr()
    assert command(workspace, "draft", "m@r") == 0
    out = capsys.readouterr().out
    assert 'type = "dir"' in out
    assert 'keys = ["ret", "alt-f4"]' in out
    assert "# Here go x=1 was played" in out


def test_keys_that_never_went_out_are_not_written_down(
    workspace: Workspace, vm: FakeVm, capsys: pytest.CaptureFixture[str]
) -> None:
    """The picture that ``--change`` compares with could not be had, so nothing was pressed."""
    vm.has_picture = False
    assert command(workspace, "key", "m@r", "ret", "--change") == 1
    assert "no space left" in capsys.readouterr().err
    assert (vm.did, read_journal(vm.paths)) == ([], [])


def test_keys_are_pressed_without_a_picture_nobody_asked_for(
    workspace: Workspace, vm: FakeVm
) -> None:
    vm.has_picture = False
    assert command(workspace, "key", "m@r", "ret") == 0
    assert vm.did == ["ret"]


def test_a_click_that_was_refused_is_left_out_of_the_draft(
    workspace: Workspace, vm: FakeVm, capsys: pytest.CaptureFixture[str]
) -> None:
    assert command(workspace, "click", "m@r", "OK") == 1
    assert "a graphics mode" in capsys.readouterr().err
    assert command(workspace, "key", "m@r", "ret") == 0
    assert vm.did == ["ret"]
    capsys.readouterr()
    assert command(workspace, "draft", "m@r") == 0
    out = capsys.readouterr().out
    assert "click" not in out.partition("[[step]]")[2]
    assert 'keys = ["ret"]' in out


def test_a_draft_goes_on_without_a_picture_that_was_removed(
    workspace: Workspace, vm: FakeVm, capsys: pytest.CaptureFixture[str]
) -> None:
    assert command(workspace, "key", "m@r", "ret") == 0
    for file in (vm.paths.folder / "journal").glob("*.png"):
        file.unlink()
    assert command(workspace, "draft", "m@r") == 0
    out = capsys.readouterr().out
    assert "Nothing to suggest: a picture of the journal cannot be read" in out
    assert 'keys = ["ret"]\nstable = 1\n' in out


def test_an_agent_plays_a_recipe(workspace: Workspace, vm: FakeVm) -> None:
    toolbox = Toolbox(workspace)

    def call(**arguments: object) -> list[Any]:
        return toolbox.play({"machine": "m@r", "recipe": "go", **arguments}, Cancel())

    (said, *_) = call(params={"x": "1"}, show=["text"])
    assert said["text"].startswith("played go\n1/1 type '1': seen")
    said, picture = call(params={"x": "bad"})
    assert said["text"].startswith("RECIPE FAILED: go, step 1 of 1")
    assert decode_png(base64.b64decode(picture["data"])) == FRAME
    assert [(entry.did["play"], entry.ok) for entry in read_journal(vm.paths)] == [
        ("go", True),
        ("go", False),
    ]
    with pytest.raises(ValueError, match="needs x"):
        call()
    with pytest.raises(UsageError, match="absolute path"):
        call(recipe="go.toml")


def test_what_an_agent_does_comes_back_as_a_draft(workspace: Workspace, vm: FakeVm) -> None:
    toolbox = Toolbox(workspace)
    call: JsonObject = {"machine": "m@r", "type": "dir\n", "until_text": "C:", "fail_text": "Bad"}
    toolbox.act(call, Cancel())
    assert vm.did == ["dir\n"]
    text = str(toolbox.draft({"machine": "m@r"}, Cancel())[0]["text"])
    assert 'type = "dir\\n"\nuntil_text = "C:"\nfail_text = "Bad"\n' in text


def test_an_agent_sees_what_the_last_step_of_a_recipe_changed(
    workspace: Workspace, vm: FakeVm, monkeypatch: pytest.MonkeyPatch
) -> None:
    changed = Outcome(ok=True, message="seen", frame=vm.frame(), changed=Region(0, 0, 1, 1))
    monkeypatch.setattr(playing, "perform", lambda *_: changed)
    call: JsonObject = {"machine": "m@r", "recipe": "go", "params": {"x": "1"}, "show": ["changes"]}
    said, picture = Toolbox(workspace).play(call, Cancel())
    assert str(said["text"]).startswith("played go")
    assert decode_png(base64.b64decode(str(picture["data"]))) == FRAME


def test_a_run_without_a_step_has_no_draft(
    workspace: Workspace, vm: FakeVm, capsys: pytest.CaptureFixture[str]
) -> None:
    assert vm.did == []
    assert command(workspace, "draft", "m@r") == 1
    assert "no step to write down in m@r" in capsys.readouterr().err


def test_a_recipe_whose_machine_is_gone_leaves_no_picture(
    workspace: Workspace, vm: FakeVm, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone = Outcome(ok=False, message="MACHINE STOPPED OR HUNG: x", frame=None)
    monkeypatch.setattr(playing, "perform", lambda *_: gone)

    def refuse(_recipe: str) -> Path:
        raise FileNotFoundError("the run is deleted")

    monkeypatch.setattr(vm, "failure_picture", refuse)
    assert command(workspace, "play", "m@r", "go", "x=1") == EXIT_FAILED
