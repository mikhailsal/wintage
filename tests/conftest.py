"""What every test needs."""

from __future__ import annotations

import pytest

from wintage.hosts import HOST_ENV


@pytest.fixture(autouse=True)
def _this_computer(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the commands of the tests here, though the user works with another computer.

    Only the machines of ``wintage_run`` are there: its fixture looks at the variable before.
    """
    if "wintage_host" in request.fixturenames:
        request.getfixturevalue("wintage_host")
    monkeypatch.delenv(HOST_ENV, raising=False)
