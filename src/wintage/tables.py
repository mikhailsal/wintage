"""Reading our TOML files field by field: a wrong type or an unknown field is an error."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping


class DefinitionError(ValueError):
    """A machine definition, a recipe or local.toml is wrong."""


class Table:
    """A TOML table read field by field; fields nobody read are reported as typos."""

    def __init__(self, data: Mapping[str, object], where: str) -> None:
        """Take a parsed table and what to call it in messages."""
        self._data = data
        self._where = where
        self._read: set[str] = set()

    def _get(self, key: str, kind: type[object], default: object) -> object:
        self._read.add(key)
        value = self._data.get(key, default)
        if value is not None and not isinstance(value, kind):
            raise DefinitionError(f"{self._where}: {key} must be {kind.__name__}")
        return value

    def text(self, key: str, default: str) -> str:
        """Return a string."""
        return str(self._get(key, str, default))

    def optional_text(self, key: str) -> str | None:
        """Return a string, or None if it is not there."""
        value = self._get(key, str, None)
        return None if value is None else str(value)

    def texts(self, key: str) -> tuple[str, ...]:
        """Return a list of strings; a missing one is empty."""
        value = self._get(key, list, None)
        items = value if isinstance(value, list) else []
        if not all(isinstance(item, str) for item in items):
            raise DefinitionError(f"{self._where}: {key} must be a list of strings")
        return tuple(items)

    def integer(self, key: str, default: int) -> int:
        """Return a whole number."""
        value = self._get(key, int, default)
        if isinstance(value, bool) or not isinstance(value, int):
            raise DefinitionError(f"{self._where}: {key} must be an integer")
        return value

    def optional_integer(self, key: str) -> int | None:
        """Return a whole number, or None if it is not there."""
        return None if key not in self._data else self.integer(key, 0)

    def seconds(self, key: str, default: float) -> float:
        """Return a duration: a number that is not negative."""
        value = self._get(key, object, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise DefinitionError(f"{self._where}: {key} must be a number of seconds")
        try:
            seconds = float(value)
        except OverflowError:  # an integer of hundreds of digits
            seconds = math.inf
        if not math.isfinite(seconds) or seconds < 0:
            raise DefinitionError(f"{self._where}: {key} must be 0 or more seconds, not {seconds}")
        return seconds

    def boolean(self, key: str, *, default: bool) -> bool:
        """Return true or false."""
        return bool(self._get(key, bool, default))

    def table(self, key: str) -> Table:
        """Return a sub-table; a missing one reads as empty, so every field takes its default."""
        value = self._get(key, dict, None)
        data = value if isinstance(value, dict) else {}
        return Table(data, f"{self._where} [{key}]")

    def tables(self, key: str) -> list[Table]:
        """Return an array of tables (``[[key]]``), each called by its number."""
        value = self._get(key, list, None)
        items = value if isinstance(value, list) else []
        if not all(isinstance(item, dict) for item in items):
            raise DefinitionError(f"{self._where}: write each {key} as [[{key}]]")
        return [Table(item, f"{self._where} {key} {at}") for at, item in enumerate(items, 1)]

    def has(self, key: str) -> bool:
        """Tell whether a field is there."""
        return key in self._data

    def fail(self, message: str) -> DefinitionError:
        """Return an error about this table, to raise."""
        return DefinitionError(f"{self._where}: {message}")

    def finish(self) -> None:
        """Refuse the fields nobody has asked for."""
        unknown = sorted(set(self._data) - self._read)
        if unknown:
            raise DefinitionError(f"{self._where}: unknown field(s) {', '.join(unknown)}")
