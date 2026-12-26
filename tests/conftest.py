"""What every test needs."""

from __future__ import annotations

import pytest

from wintage.hosts import HOST_ENV


@pytest.fixture(autouse=True)
def _this_computer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the commands of the tests here, though the user works with another computer."""
    monkeypatch.delenv(HOST_ENV, raising=False)
