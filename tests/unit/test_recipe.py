"""Recipe files: what is accepted, what is refused before a machine is touched, parameters."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from wintage.image import Region
from wintage.png import RgbImage, encode_png
from wintage.recipe import (
    ParameterError,
    Recipe,
    escape_places,
    find_recipe,
    load_recipe,
    parse_recipe,
)
from wintage.tables import DefinitionError
from wintage.workspace import Workspace, default_root

HEAD = 'about = "a"\n'
OPEN = """
about = "Open a page"
params = ["url", "title"]
[[step]]
keys = ["ctrl-o"]
until_text = "Открыть:"
[[step]]
type = "{url}\\n"
until_text = "{title} - Microsoft"
fail_text = "no {title}"
timeout = 30
"""


def parse(source: str, folder: Path = Path()) -> Recipe:
    return parse_recipe("r", tomllib.loads(source), folder)


def test_every_recipe_in_the_repository_loads_and_belongs_to_a_machine() -> None:
    workspace = Workspace(default_root())
    files = sorted(workspace.recipes_dir.glob("*/*"))
    assert files
    for file in files:
        workspace.machine(file.parent.name)
        assert find_recipe(file.parent, file.stem) == load_recipe(file)


def test_parameters_are_typed_as_they_are_and_searched_for_as_plain_text() -> None:
    recipe = parse(OPEN)
    first, second = recipe.fill({"url": "http://h/?a={title}", "title": "What? (1+1)"})
    assert first.keys == ("ctrl-o",)
    assert second.text == "http://h/?a={title}\n"  # a value is not looked into again
    assert second.wait is not None
    assert second.wait.text is not None
    assert re.search(second.wait.text, "What? (1+1) - Microsoft")
    assert second.wait.fail_text == r"no What\? \(1\+1\)"
    assert second.wait.timeout == 30
    assert recipe.signature() == "r url=… title=…"


@pytest.mark.parametrize(
    ("values", "words"),
    [
        ({"url": "u"}, "needs title"),
        ({"url": "u", "title": "t", "x": "y"}, "has no parameter x"),
        ({"url": "привет", "title": "t"}, "US keyboard"),
    ],
)
def test_wrong_parameters_are_refused(values: dict[str, str], words: str) -> None:
    with pytest.raises(ParameterError, match=words):
        parse(OPEN).fill(values)


@pytest.mark.parametrize(
    "text", ["{a}", "{{a}}", "{{{a}}}", "x{a}{{b}}y", "{2}", "{}", "{A}", "{a", "{{a}"]
)
def test_a_text_with_braces_can_be_written_down(text: str) -> None:
    written = escape_places(text).replace("\\", "\\\\")
    (step,) = parse(f'{HEAD}[[step]]\ntype = "{written}"\nstable = 1').fill({})
    assert step.text == text


@pytest.mark.parametrize(
    ("source", "words"),
    [
        ("[[step]]\nstable = 1", "say in `about`"),
        (HEAD, "no steps"),
        (HEAD + "[step]\nstable = 1", "step must be list"),
        (HEAD + "step = [1]", r"as \[\[step\]\]"),
        (HEAD + "[[step]]\nkeys = ['ret']", "step 1: it waits for nothing"),
        (HEAD + "[[step]]\nstable = 1\nuntil = 'x'", "step 1: unknown field.* until"),
        (HEAD + "[[step]]\nstable = 1\n[[step]]\nstable = 1\nkeys = ['retrun']", "step 2: no key"),
        (HEAD + "[[step]]\nstable = 1\nkeys = 'ret'", "keys must be list"),
        (HEAD + "[[step]]\nstable = 1\nkeys = [1]", "list of strings"),
        (HEAD + "[[step]]\nstable = true", "number of seconds"),
        (HEAD + "[[step]]\nstable = nan", "0 or more"),
        (HEAD + "[[step]]\nuntil_text = 'x'\ntimeout = -1", "0 or more"),
        (HEAD + "[[step]]\nuntil_text = '('", "bad regular expression"),
        (HEAD + "[[step]]\nuntil_text = 'x'\nfail_text = '('", "bad regular expression"),
        (HEAD + "[[step]]\nuntil_text = ''", "on every screen"),
        (HEAD + "[[step]]\nuntil_text = 'x'\nuntil_change = true", "not several"),
        (HEAD + "[[step]]\nstable = 1\nregion = '1,2'", "1,2"),
        (HEAD + "[[step]]\nuntil_image = 'gone.png'", "gone.png"),
        (HEAD + "[[step]]\nuntil_text = '{ulr}'", "{ulr} is not in params"),
        (HEAD + "params = ['a']\n[[step]]\nstable = 1", "'a' is used nowhere"),
        (HEAD + "params = ['a', 'a']\n[[step]]\nuntil_text = '{a}'", "twice"),
        (HEAD + "params = ['A']\n[[step]]\nstable = 1", "bad parameter name"),
    ],
)
def test_mistakes_are_refused(source: str, words: str) -> None:
    with pytest.raises(DefinitionError, match=words):
        parse(source)


def test_a_picture_lies_next_to_the_recipe(tmp_path: Path) -> None:
    dot = RgbImage(1, 1, b"\1\2\3")
    (tmp_path / "ok.png").write_bytes(encode_png(dot))
    file = tmp_path / "look.toml"
    file.write_text(HEAD + "[[step]]\nuntil_image = 'ok.png'\nregion = '0,0,9,9'", encoding="utf-8")
    (step,) = load_recipe(file).steps
    assert step.wait is not None
    assert (step.wait.image, step.wait.region) == (dot, Region(0, 0, 9, 9))


def test_recipes_are_found_by_name_or_by_file(tmp_path: Path) -> None:
    file = tmp_path / "one.toml"
    file.write_text(OPEN, encoding="utf-8")
    assert find_recipe(tmp_path, "one") == find_recipe(Path("/nowhere"), file)
    with pytest.raises(DefinitionError, match=r"no recipe 'two'.*known: one"):
        find_recipe(tmp_path, "two")
    with pytest.raises(DefinitionError, match=r"no recipe '\.\./one'"):
        find_recipe(tmp_path / "x", "../one")
    with pytest.raises(DefinitionError, match="no recipe at"):
        find_recipe(tmp_path, tmp_path / "two.toml")
    file.write_text("about = ", encoding="utf-8")
    with pytest.raises(DefinitionError, match=r"one\.toml"):
        find_recipe(tmp_path, "one")
