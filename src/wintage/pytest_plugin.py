"""Throwaway machines for pytest.

Turn it on in the consumer's top ``conftest.py``: ``pytest_plugins = ["wintage.pytest_plugin"]``.

    def test_page_opens(wintage_run):
        vm = wintage_run("win98se", ready="desktop")
        vm.press("ctrl-esc")

        vm.play("tests/recipes/open-page.toml", url="http://10.0.2.2:8000/", title="Home")

The fixture ``wintage_proxy`` is a web proxy for the browser in the guest (docs/web-proxy.md).

Every machine a test starts is stopped and deleted when the test ends. Machines come from the
wintage checkout (``$WINTAGE_ROOT``, or where the package is installed from); override the
``wintage_workspace`` fixture to use another one. With ``$WINTAGE_HOST`` they run on that computer
(docs/other-computer.md), and the test, its files and its sites stay on this one.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from typing import TYPE_CHECKING

import pytest

from wintage.farvm import far_throwaway
from wintage.hosts import HOST_ENV, Host, host_of, tunnel
from wintage.session import run_of
from wintage.vm import Vm
from wintage.webproxy import WebProxy
from wintage.workspace import Workspace, default_root

if TYPE_CHECKING:
    from pathlib import Path

StartRun = Callable[..., Vm]
SiteAddress = Callable[[int], str]


@pytest.fixture(scope="session")
def wintage_workspace() -> Workspace:
    """Return the checkout that holds the machines."""
    return Workspace(default_root())


@pytest.fixture
def wintage_host(wintage_workspace: Workspace) -> Host | None:
    """Return the other computer that the machines are on, or None: they are on this one."""
    name = os.environ.get(HOST_ENV)
    return host_of(wintage_workspace, name) if name else None


@pytest.fixture
def wintage_run(
    wintage_workspace: Workspace, wintage_host: Host | None, tmp_path: Path
) -> Iterator[StartRun]:
    """Return a function that starts a throwaway machine: ``(name, ready=None)``.

    The picture of a failed recipe goes to the test's ``tmp_path``, which outlives the machine.
    """
    with ExitStack() as stack:

        def start(name: str, ready: str | None = None) -> Vm:
            if wintage_host is None:
                vm = stack.enter_context(run_of(wintage_workspace, name, ready))
            else:
                vm = stack.enter_context(far_throwaway(wintage_host, name, ready))
            vm.recipes, vm.pictures = wintage_workspace.recipes_dir, tmp_path
            return vm

        yield start


@pytest.fixture
def wintage_proxy(wintage_host: Host | None) -> Iterator[WebProxy]:
    """Return a running proxy for the guest's browser: set its ``hosts``, read ``log``, ``errors``.

    The browser has to be told its ``address``: the recipe ``ie-proxy`` does that.
    """
    with ExitStack() as stack:
        proxy = stack.enter_context(WebProxy())
        if wintage_host is not None:
            stack.enter_context(tunnel(wintage_host, (proxy.port,)))
        yield proxy


@pytest.fixture
def wintage_site(wintage_host: Host | None) -> Iterator[SiteAddress]:
    """Return a function: the port of a site on this computer -> its address for the guest."""
    tunnelled = set()
    with ExitStack() as stack:

        def address(port: int) -> str:
            if wintage_host is not None and port not in tunnelled:
                tunnelled.add(port)
                stack.enter_context(tunnel(wintage_host, (port,)))
            return f"http://10.0.2.2:{port}"

        yield address
