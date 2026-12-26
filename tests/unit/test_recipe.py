"""Recipe files: what is accepted, what is refused before a machine is touched, parameters."""

from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path

import pytest

from wintage import png
from wintage.image import Region
from wintage.png import RgbImage, encode_png
from wintage.recipe import (
    ParameterError,
    Recipe,
    escape_places,
    find_recipe,
    load_recipe,
    parse_recipe,
    recipe_names,
)
from wintage.screentext import ScreenText, TextLine
from wintage.tables import DefinitionError
from wintage.waiting import WaitSpec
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


def test_a_key_is_held_as_long_as_the_recipe_says() -> None:
    step = HEAD + '[[step]]\nkeys = ["right"]\nstable = 1\n'
    assert parse(step + "hold_seconds = 2").fill({})[0].hold_seconds == 2
    assert parse(step).fill({})[0].hold_seconds == 0
    with pytest.raises(DefinitionError, match="0 to 60 seconds"):
        parse(step + "hold_seconds = 61")


@pytest.mark.parametrize(
    ("title", "comes", "fails"),
    [
        ("Home", True, False),
        ("My Home", False, False),  # of the page before
        ("Сервер не найден", False, True),
        ("Невозможно отобразить страницу", False, True),
        ("HTTP 404 Не найдено", False, True),
        ("HTTP 500 Внутренняя ошибка сервера", False, True),
        ("Почему Сервер не найден", False, False),
        ("О HTTP 404 и других", False, False),
    ],
)
def test_ie_open_tells_a_page_by_its_whole_title(title: str, *, comes: bool, fails: bool) -> None:
    recipe = load_recipe(default_root() / "recipes" / "win98se" / "ie-open.toml")
    wait = recipe.fill({"url": "http://10.0.2.2/", "title": "Home"})[-1].wait
    assert wait is not None
    assert wait.text is not None
    assert wait.fail_text is not None
    texts = ("Пуск", f"{title} - Microsoft Internet Explorer", "Файл")
    lines = [TextLine(text, Region(20, 0, 9, 9), tuple(range(len(text)))) for text in texts]
    screen = ScreenText(tuple(lines))
    assert screen.contains(wait.text) == comes
    assert screen.contains(wait.fail_text) == fails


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
    ("pattern", "value", "there", "other"),
    [
        ("(?x)^{t}$", "Order #42", "Order #42", "Order"),
        ("(?ix: {t} )", "a b", "A B", "ab"),
        ("^[{t}]$", "a-c", "-", "b"),
        (r"(o)\1{t}", "23", "oo23", "S"),
        (r"(o)\1{t}", "٢", "oo٢", "o٢"),
        (r"\d{t}", "23", "123", "23"),
    ],
)
def test_a_parameter_changes_nothing_around_it(
    pattern: str, value: str, there: str, other: str
) -> None:
    recipe = parse(f"{HEAD}params = ['t']\n[[step]]\nuntil_text = '{pattern}'")
    (step,) = recipe.fill({"t": value})
    assert step.wait is not None
    assert step.wait.text is not None
    assert re.search(step.wait.text, there)
    assert not re.search(step.wait.text, other)


def test_a_window_and_a_highlighted_line_take_parameters_too() -> None:
    recipe = parse(
        "about = 'a'\nparams = ['title', 'item']\n"
        "[[step]]\nuntil_window = '^{title}$'\nuntil_highlighted = '^{item}'"
    )
    (step,) = recipe.fill({"title": "a (1)", "item": "Open..."})
    assert step.wait == WaitSpec(window=r"^a \(1\)$", highlighted=r"^Open\.\.\.")
    with pytest.raises(ParameterError, match="item is empty"):
        recipe.fill({"title": "a", "item": ""})


def test_only_what_is_typed_may_be_empty() -> None:
    assert parse(OPEN).fill({"url": "", "title": "t"})[1].text == "\n"


@pytest.mark.parametrize(
    ("values", "words"),
    [
        ({"url": "u", "title": ""}, "title is empty"),
        ({"url": "u", "title": " "}, "title is empty"),
        ({"url": "u"}, "needs title"),
        ({"url": "u", "title": "t", "x": "y"}, "has no parameter x"),
        ({"url": "привет, café", "title": "t"}, "no key types 'é'"),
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
        (HEAD + "[[step]]\nuntil_text = 'a{4294967296}'", "bad regular expression"),
        (HEAD + f"[[step]]\nuntil_text = '{'(' * 9999}{')' * 9999}'", "bad regular expression"),
        (HEAD + "[[step]]\nstable = 1\ntimeout = " + "9" * 400, "0 or more"),
        (HEAD + "[[step]]\nuntil_text = ''", "on every screen"),
        (HEAD + "[[step]]\nuntil_text = 'x'\nuntil_change = true", "not several"),
        (HEAD + "[[step]]\nuntil_window = 'x'\nuntil_change = true", "not several"),
        (HEAD + "[[step]]\nuntil_highlighted = '('", "bad regular expression"),
        (HEAD + "[[step]]\nstable = 1\nregion = '1,2'", "1,2"),
        (HEAD + "[[step]]\nuntil_image = 'gone.png'", "gone.png"),
        (HEAD + "[[step]]\nuntil_text = '{ulr}'", "{ulr} is not in params"),
        (HEAD + "params = ['a']\n[[step]]\nstable = 1", "'a' is used nowhere"),
        (HEAD + "params = ['a', 'a']\n[[step]]\nuntil_text = '{a}'", "twice"),
        (HEAD + "page_port = '{port}'\n[[step]]\nstable = 1", "{port} is not in params"),
        (HEAD + "params = ['A']\n[[step]]\nstable = 1", "bad parameter name"),
    ],
)
def test_mistakes_are_refused(source: str, words: str) -> None:
    with pytest.raises(DefinitionError, match=words):
        parse(source)


def test_a_port_alone_uses_its_parameter() -> None:
    recipe = parse(HEAD + "params = ['port']\npage_port = '{port}'\n[[step]]\nstable = 1")
    assert recipe.proxy_port({"port": "81"}) == 81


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
    (tmp_path / "open_Page 2.toml").write_text(OPEN, encoding="utf-8")
    (tmp_path / "two.toml.toml").write_text(OPEN, encoding="utf-8")  # its name would be a path
    assert {find_recipe(tmp_path, name).name for name in recipe_names(tmp_path)} == {
        "one",
        "open_Page 2",
    }
    file.write_text("about = ", encoding="utf-8")
    with pytest.raises(DefinitionError, match=r"one\.toml"):
        find_recipe(tmp_path, "one")


def test_what_is_not_a_plain_file_is_not_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.mkfifo(tmp_path / "pipe.png")
    os.mkfifo(tmp_path / "pipe.toml")
    (tmp_path / "big.png").write_bytes(encode_png(RgbImage(1, 1, b"abc")))
    monkeypatch.setattr(png, "MAX_FILE", 9)
    for name in ("pipe.png", "big.png"):
        with pytest.raises(DefinitionError, match=name):
            parse(f"{HEAD}[[step]]\nuntil_image = '{name}'", tmp_path)
    with pytest.raises(DefinitionError, match="no recipe at"):
        load_recipe(tmp_path / "pipe.toml")


@pytest.mark.parametrize("source", ["x = " + "9" * 5000, "x = " + "[" * 9999])
def test_a_file_toml_chokes_on_is_a_mistake_too(tmp_path: Path, source: str) -> None:
    (tmp_path / "a.toml").write_text(source, encoding="utf-8")
    with pytest.raises(DefinitionError, match=r"a\.toml"):
        load_recipe(tmp_path / "a.toml")


def test_a_recipe_that_cannot_be_opened_is_a_mistake_too(tmp_path: Path) -> None:
    with pytest.raises(DefinitionError, match="too long"):
        load_recipe(tmp_path / f"{'a' * 300}.toml")
