"""The fixtures for consumers: a workspace of their own, one tunnel for each site."""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING

import pytest

from wintage.hosts import HOST_ENV, Host
from wintage.workspace import Workspace

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from wintage.pytest_plugin import SiteAddress

pytest_plugins = ["wintage.pytest_plugin"]


@pytest.fixture(autouse=True)
def _this_computer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Leave it to each test when the variable is read."""
    monkeypatch.delenv(HOST_ENV, raising=False)


@pytest.fixture
def wintage_workspace(tmp_path: Path) -> Workspace:
    """Make one for each test, as a consumer may."""
    return Workspace(tmp_path)


@pytest.fixture
def tunnels(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, tuple[int, ...]]]:
    """Return the tunnels that are made; the machines are on another computer."""
    made = []

    @contextmanager
    def tunnel(host: Host, ports: Sequence[int]) -> Iterator[None]:
        made.append((host.name, tuple(ports)))
        yield

    monkeypatch.setenv(HOST_ENV, "server")
    monkeypatch.setattr("wintage.pytest_plugin.tunnel", tunnel)
    return made


def test_a_site_here_needs_no_tunnel(wintage_site: SiteAddress, wintage_host: Host | None) -> None:
    assert wintage_host is None
    assert wintage_site(8000) == "http://10.0.2.2:8000"


def test_a_site_is_tunnelled_once(
    tunnels: list[tuple[str, tuple[int, ...]]], wintage_site: SiteAddress
) -> None:
    assert [wintage_site(port) for port in (8000, 8001, 8000)] == [
        "http://10.0.2.2:8000",
        "http://10.0.2.2:8001",
        "http://10.0.2.2:8000",
    ]
    assert tunnels == [("server", (8000,)), ("server", (8001,))]
