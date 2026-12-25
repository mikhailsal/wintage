"""Where wintage keeps machine definitions, local settings and machine state."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from wintage.machine import Machine, load_machine, load_media, resolve_media
from wintage.qemu import MachinePaths, machine_paths

ROOT_ENV = "WINTAGE_ROOT"


@dataclass(frozen=True)
class Workspace:
    """A wintage checkout.

    In git: ``machines/``, ``recipes/``, ``installs/``; not in git: ``local.toml``, ``var/``.
    """

    root: Path

    @property
    def machines_dir(self) -> Path:
        """Machine definitions."""
        return self.root / "machines"

    @property
    def local_toml(self) -> Path:
        """Local settings: paths to installation media."""
        return self.root / "local.toml"

    @property
    def var_dir(self) -> Path:
        """Machine state: disks, sockets, saved states."""
        return self.root / "var"

    @property
    def recipes_dir(self) -> Path:
        """Recipes, in a folder for each machine."""
        return self.root / "recipes"

    @property
    def installs_dir(self) -> Path:
        """How to install the machines with no human, in a folder for each."""
        return self.root / "installs"

    def machine(self, name: str) -> Machine:
        """Load a machine definition by name."""
        return load_machine(self.machines_dir, name)

    def paths(self, machine: Machine) -> MachinePaths:
        """Return the state folder of a machine."""
        return machine_paths(self.var_dir, machine.name)

    def cdrom(self, machine: Machine) -> Path | None:
        """Return the CD the definition puts in the drive, if any."""
        if machine.cdrom_media is None:
            return None
        return resolve_media(load_media(self.local_toml), machine.cdrom_media, self.local_toml)


def default_root() -> Path:
    """``$WINTAGE_ROOT``, else the checkout this package runs from (uv installs it editable)."""
    env = os.environ.get(ROOT_ENV)
    return Path(env) if env else Path(__file__).resolve().parents[2]
