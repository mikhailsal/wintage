"""Playing recipes: the order of the steps, the stop at a failure, what is told about it."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest

from wintage import playing, vm
from wintage.acting import Outcome, Step
from wintage.machine import parse_machine
from wintage.playing import RecipeFailedError, play
from wintage.png import RgbImage, decode_png
from wintage.qemu import MachinePaths
from wintage.recipe import ParameterError, Recipe
from wintage.vm import Vm
from wintage.waiting import WaitSpec

if TYPE_CHECKING:
    from pathlib import Path

    from wintage.machine import Machine
    from wintage.qmp import QmpClient

FRAME = RgbImage(1, 1, b"\1\2\3")
STILL = WaitSpec(stable=1)
RECIPE = Recipe(
    "r", "a", ("x",), (Step("{x}", wait=STILL), Step(keys=("ret",), wait=STILL), Step(wait=STILL))
)


@pytest.fixture
def done(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Let every step succeed, except one that types "bad"; return what was done."""
    did: list[str] = []

    def perform(_vm: Vm, step: Step, _sleep: object) -> Outcome:
        did.append(step.describe())
        return Outcome(step.text != "bad", "TIMEOUT: x" if step.text == "bad" else "seen", FRAME)

    monkeypatch.setattr(playing, "perform", perform)
    return did


def test_the_steps_are_done_in_turn(done: list[str]) -> None:
    told: list[str] = []
    played = play(cast("Vm", None), RECIPE, {"x": "hi"}, tell=told.append)
    assert done == ["type 'hi'", "ret", "look"]
    assert played.ok
    assert told == list(played.lines)
    assert told[1:] == ["2/3 ret: seen", "3/3 look: seen", "played r"]


def test_a_failure_ends_the_recipe(done: list[str]) -> None:
    played = play(cast("Vm", None), RECIPE, {"x": "bad"})
    assert len(done) == 1
    assert not played.ok
    assert played.end == "RECIPE FAILED: r, step 1 of 3 (type 'bad'): TIMEOUT: x"


@pytest.mark.parametrize(("typed", "told"), [("hi", "8118"), ("bad", None)])
def test_a_machine_remembers_the_proxy_its_browser_was_given(
    done: list[str], tmp_path: Path, typed: str, told: str | None
) -> None:
    machine = cast("Vm", SimpleNamespace(paths=MachinePaths(tmp_path)))
    recipe = replace(RECIPE, params=("x", "port"), page_port="{port}")
    for port in ("x", "0", "65536", "-1", ""):
        with pytest.raises(ParameterError, match="no such port"):
            play(machine, recipe, {"x": typed, "port": port})
    assert done == []
    play(machine, recipe, {"x": typed, "port": "8118"})
    file = tmp_path / "proxy.json"
    assert (file.read_text(encoding="ascii") if file.exists() else None) == told


def test_wrong_parameters_touch_nothing(done: list[str]) -> None:
    with pytest.raises(ParameterError):
        play(cast("Vm", None), RECIPE, {})
    assert done == []


def test_a_recipe_with_a_letter_the_machine_never_types_is_not_begun() -> None:
    definition = parse_machine("m", {"qemu": {"memory_mb": 16}})
    machine = SimpleNamespace(  # it cannot press a key
        machine=definition, frame=lambda: FRAME, status=lambda: "running"
    )
    recipe = Recipe("r", "a", ("x",), (Step(keys=("ret",)), Step("{x}")))
    played = play(cast("Vm", machine), recipe, {"x": "ж"})
    assert not played.ok
    assert played.end.startswith("RECIPE FAILED: r, step 2 of 2 (type 'ж'): NOT TYPED: 'ж': ")
    assert played.outcome.frame == FRAME


def test_a_test_gets_the_step_the_screen_and_a_picture(
    done: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine = Vm(cast("Machine", _Named()), MachinePaths(tmp_path / "run"), cast("QmpClient", None))
    monkeypatch.setattr(vm, "words_on_screen", lambda _vm, _outcome: "Error 5")
    file = tmp_path / "go.toml"
    file.write_text('about="a"\nparams=["x"]\n[[step]]\ntype="{x}"\nstable=1', encoding="utf-8")
    assert machine.play(file, x="fine").ok
    machine.pictures = tmp_path / "shots"
    with pytest.raises(
        RecipeFailedError, match=r"go, step 1 of 1 .*\n.*\nscreen:\nError 5"
    ) as told:
        machine.play(str(file), x="bad")
    picture = tmp_path / "shots" / "go-failed.png"
    assert f"picture: {picture}" in str(told.value)
    assert decode_png(picture.read_bytes()) == told.value.outcome.frame == FRAME
    assert done == ["type 'fine'", "type 'bad'"]
    machine.pictures = file / "not-a-folder"
    with pytest.raises(RecipeFailedError, match=r"\nno picture: .*\nscreen:\nError 5"):
        machine.play(str(file), x="bad")


class _Named:
    name = "m"


def test_the_picture_of_a_failure_does_not_bring_a_deleted_run_back(tmp_path: Path) -> None:
    paths = MachinePaths(tmp_path / "run")
    machine = Vm(cast("Machine", _Named()), paths, cast("QmpClient", None))
    with pytest.raises(FileNotFoundError):
        machine.failure_picture("go")
    assert not paths.folder.exists()
