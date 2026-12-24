"""Throwaway machines for pytest.

Turn it on in the consumer's top ``conftest.py``: ``pytest_plugins = ["wintage.pytest_plugin"]``.

    def test_page_opens(wintage_run):
        vm = wintage_run("win98se", ready="desktop")
        vm.press("ctrl-esc")

        vm.play("tests/recipes/open-page.toml", url="http://10.0.2.2:8000/", title="Home")

The fixture ``wintage_proxy`` is a web proxy for the browser in the guest (docs/web-proxy.md).

Every machine a test starts is stopped and deleted when the test ends. Machines come from the
wintage checkout (``$WINTAGE_ROOT``, or where the package is installed from); override the
``wintage_workspace`` fixture to use another one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack
from typing import TYPE_CHECKING

import pytest

from wintage.throwaway import RunOptions, throwaway
from wintage.vm import Vm
from wintage.webproxy import WebProxy
from wintage.workspace import Workspace, default_root

if TYPE_CHECKING:
    from pathlib import Path

StartRun = Callable[..., Vm]


@pytest.fixture(scope="session")
def wintage_workspace() -> Workspace:
    """Return the checkout that holds the machines."""
    return Workspace(default_root())


@pytest.fixture
def wintage_run(wintage_workspace: Workspace, tmp_path: Path) -> Iterator[StartRun]:
    """Return a function that starts a throwaway machine: ``(name, ready=None)``.

    The picture of a failed recipe goes to the test's ``tmp_path``, which outlives the machine.
    """
    with ExitStack() as stack:

        def start(name: str, ready: str | None = None) -> Vm:
            machine = wintage_workspace.machine(name)
            cdrom = None if ready else wintage_workspace.cdrom(machine)
            options = RunOptions(ready=ready, cdrom=cdrom)
            vm = stack.enter_context(throwaway(machine, wintage_workspace.paths(machine), options))
            vm.recipes, vm.pictures = wintage_workspace.recipes_dir, tmp_path
            return vm

        yield start


@pytest.fixture
def wintage_proxy() -> Iterator[WebProxy]:
    """Return a running proxy for the guest's browser: set its ``hosts``, read ``log``, ``errors``.

    The browser has to be told its ``address``: the recipe ``ie-proxy`` does that.
    """
    with WebProxy() as proxy:
        yield proxy
