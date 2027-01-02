"""The click of the command line and of the tool ``act``: what a step they make of it."""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

import pytest

from wintage import cli, cli_input, mcp_tools
from wintage.acting import Outcome, Step
from wintage.cli_wait import EXIT_USAGE
from wintage.clicking import Click, Drop
from wintage.mcp_server import Cancel
from wintage.mcp_view import click_of
from wintage.workspace import Workspace

if TYPE_CHECKING:
    import argparse
    from collections.abc import Iterator
    from pathlib import Path


@pytest.mark.parametrize(
    ("words", "click"),
    [
        (["OK"], Click("OK")),
        (["--at", "3,4", "--double"], Click(at=(3, 4), double=True)),
        (["a", "--drop", "b"], Click("a", drop=Drop("b"))),
        (["a", "--drop-at=-5,+6"], Click("a", drop=Drop(by=(-5, 6)))),
        (["a", "--hold", "ctrl"], Click("a", hold=("ctrl",))),
        (["OK", "--right", "--text", "Done"], Click("OK", button="right")),
    ],
)
def test_the_command_clicks(
    monkeypatch: pytest.MonkeyPatch, words: list[str], click: Click
) -> None:
    steps: list[Step] = []

    def do(_workspace: Workspace, _args: argparse.Namespace, step: Step) -> int:
        steps.append(step)
        return 0

    monkeypatch.setattr(cli_input, "_do", do)
    assert cli.main(["click", "m", *words]) == 0
    assert steps[0].click == click
    assert (steps[0].wait is not None) == ("--text" in words)


@pytest.mark.parametrize(
    "words",
    [
        [],
        ["OK", "--at", "1,2"],
        ["--at", "here"],
        ["("],
        ["--double"],
        ["--drop", "b"],
        ["a", "--drop-at", "b"],
        ["a", "--hold", "alt"],
    ],
)
def test_a_command_without_sense_is_a_usage_error(words: list[str]) -> None:
    assert cli.main(["click", "m", *words]) == EXIT_USAGE


def test_the_tool_clicks_first(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class StoppedError(Exception):
        pass

    steps: list[Step] = []

    @contextmanager
    def running(_workspace: Workspace, _target: str) -> Iterator[object]:
        yield object()

    @contextmanager
    def recording(_vm: object, _did: object) -> Iterator[None]:
        yield

    def perform(_vm: object, step: Step, _sleep: object) -> Outcome:
        steps.append(step)
        raise StoppedError

    monkeypatch.setattr(mcp_tools, "running", running)
    monkeypatch.setattr(mcp_tools, "recording", recording)
    monkeypatch.setattr(mcp_tools, "perform", perform)
    given = {"machine": "m@r", "click": "OK", "button": "right", "double": True, "wheel": -2}
    given |= {"keys": ["right"], "hold_seconds": 1.5}
    with pytest.raises(StoppedError):
        mcp_tools.Toolbox(Workspace(tmp_path)).act(given, Cancel())
    click = Click("OK", button="right", double=True)
    assert steps == [Step(keys=("right",), click=click, wheel=-2, hold_seconds=1.5)]


def test_the_tool_drags() -> None:
    assert click_of({"click": "a", "drop": "b"}) == Click("a", drop=Drop("b"))
    assert click_of({"click_at": "1,2", "drop_at": "3,4"}) == Click(at=(1, 2), drop=Drop(at=(3, 4)))


def test_commands_that_point_and_that_hold_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    steps: list[Step] = []

    def do(_workspace: Workspace, _args: argparse.Namespace, step: Step) -> int:
        steps.append(step)
        return 0

    monkeypatch.setattr(cli_input, "_do", do)
    assert cli.main(["move", "m", "OK"]) == 0
    assert cli.main(["move", "m", "--at", "3,4"]) == 0
    assert cli.main(["key", "m", "right-spc", "--hold", "2"]) == 0
    assert steps == [
        Step(click=Click("OK", button="none")),
        Step(click=Click(at=(3, 4), button="none")),
        Step(keys=("right-spc",), hold_seconds=2),
    ]
    assert cli.main(["move", "m"]) == EXIT_USAGE
    assert cli.main(["key", "m", "a", "--hold", "99"]) == EXIT_USAGE


def test_the_command_turns_the_wheel(monkeypatch: pytest.MonkeyPatch) -> None:
    steps: list[Step] = []

    def do(_workspace: Workspace, _args: argparse.Namespace, step: Step) -> int:
        steps.append(step)
        return 0

    monkeypatch.setattr(cli_input, "_do", do)
    assert cli.main(["wheel", "m", "-3"]) == 0
    assert steps == [Step(wheel=-3)]
    assert cli.main(["wheel", "m", "101"]) == EXIT_USAGE
    assert cli.main(["wheel", "m", "0"]) == EXIT_USAGE
