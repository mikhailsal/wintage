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

A step types, presses keys, then waits, like the tool ``act``; every step says what it waits for.
``{name}`` stands for a parameter: as it is in ``type``, and as plain text, not as a pattern, in
``until_text`` and ``fail_text``. ``{{name}}`` is the text ``{name}`` itself.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.acting import Step
from wintage.image import Region
from wintage.machine import NAME_PATTERN
from wintage.png import decode_png
from wintage.tables import DefinitionError, Table
from wintage.waiting import WaitSpec

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

SUFFIX = ".toml"
_PARAMETER = re.compile(r"[a-z][a-z0-9_]*\Z")
_PLACE = re.compile(r"\{\{([a-z][a-z0-9_]*)\}\}|\{([a-z][a-z0-9_]*)\}")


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

    def fill(self, values: Mapping[str, str]) -> list[Step]:
        """Put the parameters in; all of them, and nothing else, must be given."""
        missing = [name for name in self.params if name not in values]
        unknown = sorted(set(values) - set(self.params))
        problems = [f"needs {', '.join(missing)}"] if missing else []
        problems += [f"has no parameter {', '.join(unknown)}"] if unknown else []
        if problems:
            raise ParameterError(f"recipe {self.name} {' and '.join(problems)}")
        try:
            return [_filled(step, values) for step in self.steps]
        except ValueError as error:
            raise ParameterError(f"recipe {self.name}: {error}") from error

    def signature(self) -> str:
        """Return the name and the parameters, as a list of recipes shows them."""
        return " ".join([self.name, *(f"{name}=…" for name in self.params)])


def _filled(step: Step, values: Mapping[str, str]) -> Step:
    """Return a step with the parameters in it."""
    spec = step.wait
    if spec is not None:
        patterns = (
            None if text is None else _put(text, lambda name: as_pattern(values[name]))
            for text in (spec.text, spec.fail_text)
        )
        text, fail_text = patterns
        spec = replace(spec, text=text, fail_text=fail_text)
    return Step(_put(step.text, lambda name: values[name]), step.keys, spec)


def _put(text: str, value: Callable[[str], str]) -> str:
    return _PLACE.sub(lambda m: f"{{{m[1]}}}" if m[1] else value(m[2]), text)


def _places(step: Step) -> set[str]:
    """Return the names a step has places for."""
    spec = step.wait
    texts = [step.text, *([spec.text or "", spec.fail_text or ""] if spec else [])]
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
        places = _places(step)
        if unknown := sorted(places - set(params)):
            raise table.fail(f"{{{unknown[0]}}} is not in params (the text itself: {{{{…}}}})")
        used |= places
        try:  # what is wrong with any value: a key, a pattern, a letter that cannot be typed
            _filled(step, dict.fromkeys(params, "x"))
        except ValueError as error:
            raise table.fail(str(error)) from error
    if unused := [param for param in params if param not in used]:
        raise top.fail(f"parameter {unused[0]!r} is used nowhere")
    return Recipe(name, about.strip(), params, steps)


def _read_step(table: Table, folder: Path) -> Step:
    typed, keys = table.text("type", ""), table.texts("keys")
    image, region = table.optional_text("until_image"), table.optional_text("region")
    text, fail_text = table.optional_text("until_text"), table.optional_text("fail_text")
    change = table.boolean("until_change", default=False)
    stable, timeout = table.seconds("stable", 0.0), table.seconds("timeout", 60.0)
    table.finish()
    if text is None and image is None and not change and stable <= 0:
        raise table.fail("it waits for nothing: add until_text, or `stable = 1`")
    if "" in (text, fail_text):
        raise table.fail("an empty text is on every screen")
    file = folder / image if image is not None else None
    try:
        spec = WaitSpec(
            text=text,
            image=decode_png(file.read_bytes()) if file else None,
            change=change,
            stable=stable,
            region=Region.parse(region) if region is not None else None,
            timeout=timeout,
            fail_text=fail_text,
            image_file=file,
        )
        return Step(typed, keys, spec)
    except (OSError, ValueError) as error:
        raise table.fail(str(error)) from error


def load_recipe(path: Path) -> Recipe:
    """Read a recipe file."""
    try:
        with path.open("rb") as file:
            data = tomllib.load(file)
    except FileNotFoundError as error:
        raise DefinitionError(f"no recipe at {path}") from error
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise DefinitionError(f"{path}: {error}") from error
    return parse_recipe(path.stem, data, path.parent)


def recipe_names(folder: Path) -> list[str]:
    """List the recipes of a machine by the names ``find_recipe`` takes."""
    return sorted(path.stem for path in folder.glob(f"*{SUFFIX}"))


def find_recipe(folder: Path, recipe: str | Path) -> Recipe:
    """Load a recipe: a path ending in ``.toml``, or the name of one in the machine's folder."""
    if str(recipe).endswith(SUFFIX):
        return load_recipe(Path(recipe))
    if not NAME_PATTERN.match(str(recipe)) or str(recipe) not in recipe_names(folder):
        known = ", ".join(recipe_names(folder)) or "none"
        raise DefinitionError(
            f"no recipe {str(recipe)!r} in {folder} (known: {known}); a file is given as *{SUFFIX}"
        )
    return load_recipe(folder / f"{recipe}{SUFFIX}")
