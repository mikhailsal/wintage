"""The click of the command line and of the tool ``act``: what a step they make of it."""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

import pytest

from wintage import cli, mcp_tools
from wintage.acting import Outcome, Step
from wintage.cli_wait import EXIT_USAGE
from wintage.clicking import Click
from wintage.mcp_server import Cancel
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

    monkeypatch.setattr(cli, "_do", do)
    assert cli.main(["click", "m", *words]) == 0
    assert steps[0].click == click
    assert (steps[0].wait is not None) == ("--text" in words)


@pytest.mark.parametrize(
    "words", [[], ["OK", "--at", "1,2"], ["--at", "here"], ["("], ["--double"]]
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
    given = {"machine": "m@r", "click": "OK", "button": "right", "double": True, "keys": ["ret"]}
    with pytest.raises(StoppedError):
        mcp_tools.Toolbox(Workspace(tmp_path)).act(given, Cancel())
    assert steps == [Step(keys=("ret",), click=Click("OK", button="right", double=True))]
