"""Windows 98 or 95 for a test, on this computer or on ``$WINTAGE_HOST``."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest

from wintage.farvm import FarVm
from wintage.hosts import HOST_ENV
from wintage.throwaway import ready_names
from wintage.workspace import Workspace, default_root

if TYPE_CHECKING:
    from wintage.pytest_plugin import StartRun
    from wintage.vm import Vm

FAR = bool(os.environ.get(HOST_ENV))  # looked at now: during a test it is not set (../conftest.py)


def start_windows(start: StartRun, ready: str, machine: str = "win98se") -> Vm:
    """Start it from a ready point. Skip the test if this computer has none; another one must."""
    if not FAR:
        workspace = Workspace(default_root())
        base = workspace.paths(workspace.machine(machine))
        if ready not in ready_names(base) or not base.fonts.is_dir():
            pytest.skip(f"needs {machine} with a ready point `{ready}` and its fonts")
    vm = start(machine, ready=ready)
    assert isinstance(vm, FarVm) == FAR
    return vm
