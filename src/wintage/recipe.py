r"""Recipes: a sequence of steps with a machine, kept in a TOML file.

    about = "Open a page in the Internet Explorer that runs already"
    params = ["url", "title"]

    [[step]]
    keys = ["ctrl-o"]
    until_text = "Открыть:"

    [[step]]
    type = "{url}\n"
    until_text = "{title} - Microsoft Internet Explorer"
    fail_text = "Сервер не найден"
    timeout = 30

A step clicks (``click = "OK"``, a pattern for a text on the screen, or ``click_at = "300,200"``;
``button = "right"``, ``double = true``), types, presses keys, then waits,
like the tool ``act``; every step says what it waits for. Or it is a turn of a machine that then
stands still (``turn = ["up:0.5", "ctrl"]``, see :mod:`wintage.turns`): that waits for nothing.
``{name}`` stands for a parameter: as it is in ``type``, and as plain text, not as a pattern, in
``click``, ``until_text`` and ``fail_text``. ``{{name}}`` is the text ``{name}`` itself.

``page_port = "{port}"`` beside ``params`` says that the browser goes through the proxy at this
port once the recipe is played: from then on the text of web pages is a part of the screen's.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.acting import Step
from wintage.carried import here
from wintage.clicking import FIELDS, Click, Drop
from wintage.image import Region
from wintage.pagelink import HIGHEST_PORT
from wintage.png import read_png
from wintage.tables import DefinitionError, Table
from wintage.turns import Turn
from wintage.waiting import WaitSpec

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

SUFFIX = ".toml"

_PARAMETER = re.compile(r"[a-z][a-z0-9_]*\Z")
_PLACE = re.compile(r"\{\{([a-z][a-z0-9_]*)\}\}|\{([a-z][a-z0-9_]*)\}")


# Patterns in which a space, "#" or "-" may mean something: with (?x), or with a set in [].
_DELICATE = re.compile(r"\(\?[a-zA-Z]*x|\[")
_DIGIT = re.compile("[0-9]")
_GROUP_BEFORE = re.compile(r"\\\d+\Z")
_SPECIAL = re.compile(r"([\\.^$*+?{}\[\]|()])")


class ParameterError(ValueError):
    """The parameters given do not fit the recipe, or cannot be typed."""


@dataclass(frozen=True)
class Recipe:
    """A recipe as it is written: its steps still have places for the parameters."""

    name: str
    about: str
    params: tuple[str, ...]
    steps: tuple[Step, ...]
    page_port: str = ""  # that of the proxy the browser goes through after the recipe

    def fill(self, values: Mapping[str, str]) -> list[Step]:
        """Put the parameters in; all of them, and nothing else, must be given."""
        missing = [name for name in self.params if name not in values]
        unknown = sorted(set(values) - set(self.params))
        problems = [f"needs {', '.join(missing)}"] if missing else []
        problems += [f"has no parameter {', '.join(unknown)}"] if unknown else []
        sought = {name for step in self.steps for name in _places(_patterns(step))}
        problems += [
            f"looks for {{{name}}} on the screen, but {name} is empty"
            for name in self.params
            if name in sought and name in values and not values[name].strip()
        ]
        if problems:
            raise ParameterError(f"recipe {self.name} {' and '.join(problems)}")
        try:
            if self.page_port:
                self.proxy_port(values)
            return [_filled(step, values) for step in self.steps]
        except ValueError as error:
            raise ParameterError(f"recipe {self.name}: {error}") from error

    def proxy_port(self, values: Mapping[str, str]) -> int:
        """Return ``page_port`` with the parameters in it, as a number."""
        text = _put(self.page_port, lambda name: values[name])
        if not text.isdecimal() or not 0 < int(text) <= HIGHEST_PORT:
            raise ValueError(f"page_port: no such port: {text!r}")
        return int(text)

    def signature(self) -> str:
        """Return the name and the parameters, as a list of recipes shows them."""
        return " ".join([self.name, *(f"{name}=…" for name in self.params)])


def _filled(step: Step, values: Mapping[str, str]) -> Step:
    """Return a step with the parameters in it."""

    def pattern(text: str) -> str:
        escape = re.escape if _DELICATE.search(text) else as_pattern

        def value(match: re.Match[str]) -> str:
            if match[1]:
                return f"{{{match[1]}}}"
            plain = values[match[2]]
            if _DIGIT.match(plain) and _GROUP_BEFORE.search(text, 0, match.start()):
                return f"\\x{ord(plain[0]):02x}{escape(plain[1:])}"  # else \1 and 2 would be \12
            return escape(plain)

        return _PLACE.sub(value, text)

    spec = step.wait
    if spec is not None:
        spec = spec.with_patterns(pattern)
    click = step.click
    if click is not None and click.text is not None:
        click = replace(click, text=pattern(click.text))
    if click is not None and click.drop is not None and click.drop.text is not None:
        click = replace(click, drop=Drop(pattern(click.drop.text)))
    typed = _put(step.text, lambda name: values[name])
    return replace(step, text=typed, wait=spec, click=click)


def _put(text: str, value: Callable[[str], str]) -> str:
    return _PLACE.sub(lambda m: f"{{{m[1]}}}" if m[1] else value(m[2]), text)


def _patterns(step: Step) -> list[str]:
    click = step.click
    clicked = [click.text, click.drop.text if click.drop else None] if click else []
    return [*(text for text in clicked if text), *(step.wait.patterns if step.wait else [])]


def _places(texts: Iterable[str]) -> set[str]:
    """Return the names the texts have places for."""
    return {match[2] for text in texts for match in _PLACE.finditer(text) if match[2]}


def as_pattern(text: str) -> str:
    """Write a text as a regular expression; easier to read than what ``re.escape`` makes."""
    return _SPECIAL.sub(r"\\\1", text)


def escape_places(text: str) -> str:
    """Write a text so that a recipe takes it as it is, though it has a ``{name}`` in it."""
    return _PLACE.sub(lambda m: f"{{{{{m[2]}}}}}" if m[2] else f"{{{m[0]}}}", text)


def parse_recipe(name: str, data: Mapping[str, object], folder: Path) -> Recipe:
    """Build a recipe from parsed TOML; pictures are looked for from its folder on."""
    top = Table(data, f"recipe {name}")
    about, params, tables = top.text("about", ""), top.texts("params"), top.tables("step")
    port = top.text("page_port", "")
    top.finish()
    if not about.strip():
        raise top.fail("say in `about` what it does")
    if bad := [param for param in params if not _PARAMETER.match(param)]:
        raise top.fail(f"bad parameter name {bad[0]!r}: lowercase letters, digits, _")
    if len(set(params)) != len(params):
        raise top.fail("a parameter is named twice")
    if not tables:
        raise top.fail("no steps: write them as [[step]]")
    steps = tuple(_read_step(table, folder) for table in tables)
    used: set[str] = set()
    for table, step in zip(tables, steps, strict=True):
        places = _places([step.text, *_patterns(step)])
        if unknown := sorted(places - set(params)):
            raise table.fail(f"{{{unknown[0]}}} is not in params (the text itself: {{{{…}}}})")
        used |= places
        try:  # what is wrong with any value: a key, a pattern, a letter that cannot be typed
            _filled(step, dict.fromkeys(params, "x"))
        except ValueError as error:
            raise table.fail(str(error)) from error
    used |= _places([port])
    if unknown := sorted(_places([port]) - set(params)):
        raise top.fail(f"page_port: {{{unknown[0]}}} is not in params")
    if unused := [param for param in params if param not in used]:
        raise top.fail(f"parameter {unused[0]!r} is used nowhere")
    return Recipe(name, about.strip(), params, steps, port)


def _read_turn(table: Table) -> Step:
    moves, go_on = table.texts("turn"), table.boolean("go_on", default=False)
    try:
        table.finish()
    except DefinitionError as error:
        raise DefinitionError(f"{error}: a turn is a step of its own, with only go_on") from error
    try:
        return Step(turn=Turn(moves, go_on=go_on))
    except ValueError as error:
        raise table.fail(str(error)) from error


def _read_step(table: Table, folder: Path) -> Step:
    if table.has("turn") or table.has("go_on"):
        return _read_turn(table)
    typed, keys = table.text("type", ""), table.texts("keys")
    image, region = table.optional_text("until_image"), table.optional_text("region")
    text, fail_text = table.optional_text("until_text"), table.optional_text("fail_text")
    window, line = table.optional_text("until_window"), table.optional_text("until_highlighted")
    change = table.boolean("until_change", default=False)
    stable, timeout = table.seconds("stable", 0.0), table.seconds("timeout", 60.0)
    clicked: dict[str, object] = {name: table.optional_text(name) for name in FIELDS}
    clicked["double"], wheel = table.boolean("double", default=False), table.integer("wheel", 0)
    held = table.seconds("hold_seconds", 0.0)
    table.finish()
    if all(each is None for each in (text, window, line, image)) and not change and stable <= 0:
        raise table.fail("it waits for nothing: add until_text or until_window, or `stable = 1`")
    file = folder / image if image is not None else None
    try:
        spec = WaitSpec(
            text=text,
            window=window,
            highlighted=line,
            image=read_png(here(file)) if file else None,
            change=change,
            stable=stable,
            region=Region.parse(region) if region is not None else None,
            timeout=timeout,
            fail_text=fail_text,
            image_file=file,
        )
        return Step(typed, keys, spec, Click.of(clicked), wheel, held)
    except (OSError, ValueError) as error:
        raise table.fail(str(error)) from error


def load_recipe(path: Path) -> Recipe:
    """Read a recipe file."""
    try:  # only a plain file: a pipe may never end
        file = here(path)
        data = tomllib.loads(file.read_bytes().decode()) if file.is_file() else None
    except (OSError, ValueError, RecursionError) as error:  # not TOML, or too much for the parser
        raise DefinitionError(f"{path}: {error}") from error
    if data is None:
        raise DefinitionError(f"no recipe at {path}")
    return parse_recipe(path.stem, data, path.parent)


def recipe_names(folder: Path) -> list[str]:
    """List the recipes of a machine by the names ``find_recipe`` takes."""
    names = (path.stem for path in folder.glob(f"*{SUFFIX}"))
    return sorted(name for name in names if not name.endswith(SUFFIX))  # that would be a path


def find_recipe(folder: Path, recipe: str | Path) -> Recipe:
    """Load a recipe: a path ending in ``.toml``, or the name of one in the machine's folder."""
    if str(recipe).endswith(SUFFIX):
        return load_recipe(Path(recipe))
    if str(recipe) not in recipe_names(folder):
        known = ", ".join(recipe_names(folder)) or "none"
        raise DefinitionError(
            f"no recipe {str(recipe)!r} in {folder} (known: {known}); a file is given as *{SUFFIX}"
        )
    return load_recipe(folder / f"{recipe}{SUFFIX}")
