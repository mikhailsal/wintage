"""What every test needs."""

from __future__ import annotations

from itertools import count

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


@pytest.fixture
def even_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the looks before a click go by a clock that each glance at it moves on by 10 ms.

    For guests made up for a test whose sleep takes no time. By the real clock the number of looks,
    and so what such a guest shows at the last one, would be a matter of how quick the processor is.
    """
    glances = count()
    monkeypatch.setattr("wintage.hover.monotonic", lambda: next(glances) / 100)
