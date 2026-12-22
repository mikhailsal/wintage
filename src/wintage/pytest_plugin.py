"""Throwaway machines for pytest.

Turn it on in the consumer's top ``conftest.py``: ``pytest_plugins = ["wintage.pytest_plugin"]``.

    def test_page_opens(wintage_run):
        vm = wintage_run("win98se", ready="desktop")
        vm.press("ctrl-esc")

Every machine a test starts is stopped and deleted when the test ends. Machines come from the
wintage checkout (``$WINTAGE_ROOT``, or where the package is installed from); override the
``wintage_workspace`` fixture to use another one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack

import pytest

from wintage.throwaway import RunOptions, throwaway
from wintage.vm import Vm
from wintage.workspace import Workspace, default_root

StartRun = Callable[..., Vm]


@pytest.fixture(scope="session")
def wintage_workspace() -> Workspace:
    """Return the checkout that holds the machines."""
    return Workspace(default_root())


@pytest.fixture
def wintage_run(wintage_workspace: Workspace) -> Iterator[StartRun]:
    """Return a function that starts a throwaway machine: ``(name, ready=None)``."""
    with ExitStack() as stack:

        def start(name: str, ready: str | None = None) -> Vm:
            machine = wintage_workspace.machine(name)
            cdrom = None if ready else wintage_workspace.cdrom(machine)
            options = RunOptions(ready=ready, cdrom=cdrom)
            return stack.enter_context(
                throwaway(machine, wintage_workspace.paths(machine), options)
            )

        yield start
