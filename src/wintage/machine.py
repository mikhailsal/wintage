"""Machine definitions: ``machines/<name>.toml`` (in git) and ``local.toml`` (not in git).

A definition describes the hardware and how to start it. Paths to installation media
are local to each computer, so a definition names a media key, and ``local.toml`` maps
keys to files:

    [media]
    win98se-ru = "/path/to/win98se.iso"

See ``machines/win98se.toml`` for every field.
"""

from __future__ import annotations

import codecs
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from wintage.tables import DefinitionError, Table

if TYPE_CHECKING:
    from collections.abc import Mapping

NAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]*\Z")
POINTERS = ("ps2", "usb-tablet")
EMULATORS = ("qemu",)
ANSI = {
    "cp737": "cp1253",
    "cp775": "cp1257",
    "cp852": "cp1250",
    "cp855": "cp1251",
    "cp857": "cp1254",
    "cp862": "cp1255",
    "cp864": "cp1256",
    "cp866": "cp1251",
    "cp869": "cp1253",
}
"""The code page of the windows by that of DOS in the same Windows; cp1252 for the others."""


@dataclass(frozen=True)
class QemuHardware:
    """The emulated PC."""

    binary: str
    machine: str
    cpu: str
    memory_mb: int
    vga: str
    nic: str  # a QEMU NIC model, or "none"
    sound: str  # a QEMU sound device, or "none"
    pointer: str  # "ps2" (relative, every guest) or "usb-tablet" (absolute, needs a driver)
    rtc_localtime: bool


@dataclass(frozen=True)
class Disk:
    """The hard disk, created as qcow2 in the machine's state folder on first start."""

    file: str
    size: str


@dataclass(frozen=True)
class Machine:
    """One machine definition."""

    name: str
    description: str
    qemu: QemuHardware
    disk: Disk | None
    cdrom_media: str | None
    boot_order: str
    boot_menu_ms: int
    codepage: str
    vnc_display: int | None
    parallel_file: bool

    @property
    def windows_codepage(self) -> str:
        """The code page of Windows programs; ``codepage`` is that of DOS."""
        return ANSI.get(codecs.lookup(self.codepage).name, "cp1252")


def _read_qemu(table: Table) -> QemuHardware:
    hardware = QemuHardware(
        binary=table.text("binary", "qemu-system-i386"),
        machine=table.text("machine", "pc"),
        cpu=table.text("cpu", "pentium3"),
        memory_mb=table.integer("memory_mb", 64),
        vga=table.text("vga", "std"),
        nic=table.text("nic", "none"),
        sound=table.text("sound", "none"),
        pointer=table.text("pointer", "ps2"),
        rtc_localtime=table.boolean("rtc_localtime", default=True),
    )
    table.finish()
    if hardware.pointer not in POINTERS:
        raise DefinitionError(f"[qemu] pointer must be one of {', '.join(POINTERS)}")
    return hardware


def _read_disk(table: Table) -> Disk:
    disk = Disk(file=table.text("file", "disk.qcow2"), size=table.text("size", "2G"))
    table.finish()
    if "/" in disk.file or disk.file.startswith(".") or not disk.file.endswith(".qcow2"):
        # The ending also keeps it apart from what else is there: "fonts", "tmp", "qemu.pid".
        raise DefinitionError("[disk] file is a plain name like disk.qcow2, in the state folder")
    return disk


def parse_machine(name: str, data: Mapping[str, object]) -> Machine:
    """Build a machine from parsed TOML; every unknown field is an error."""
    if not NAME_PATTERN.match(name):
        raise DefinitionError(f"bad machine name {name!r}: lowercase letters, digits, dashes")
    top = Table(data, f"machines/{name}.toml")
    description = top.text("description", "")
    if top.text("emulator", "qemu") not in EMULATORS:
        raise DefinitionError(f"{name}: emulator must be one of {', '.join(EMULATORS)}")
    if not top.has("qemu"):
        raise DefinitionError(f"{name}: a [qemu] table is required")
    qemu = _read_qemu(top.table("qemu"))
    disk = _read_disk(top.table("disk")) if top.has("disk") else None
    cdrom, boot, screen, ports = (top.table(key) for key in ("cdrom", "boot", "screen", "ports"))
    top.finish()
    machine = Machine(
        name=name,
        description=description,
        qemu=qemu,
        disk=disk,
        cdrom_media=cdrom.optional_text("media"),
        boot_order=boot.text("order", "c"),
        boot_menu_ms=boot.integer("menu_timeout_ms", 0),
        codepage=_codepage(screen.text("codepage", "cp437"), name),
        vnc_display=screen.optional_integer("vnc_display"),
        parallel_file=ports.boolean("parallel_file", default=False),
    )
    for table in (cdrom, boot, screen, ports):
        table.finish()
    return machine


def _codepage(codec: str, name: str) -> str:
    """Check that a codec turns every byte into one character, as a text screen needs."""
    pairs = bytes(byte for first in range(256) for second in range(256) for byte in (first, second))
    try:
        table = [bytes([byte]).decode(codec, errors="replace") for byte in range(256)]
        single = pairs.decode(codec, errors="replace") == "".join(table[byte] for byte in pairs)
    except (LookupError, UnicodeError) as error:
        raise DefinitionError(f"{name}: unknown codepage {codec!r}") from error
    if not single:
        raise DefinitionError(f"{name}: codepage {codec!r} is not one byte per character")
    return codec


def machine_names(machines_dir: Path) -> list[str]:
    """Names of the machines defined in a folder."""
    return sorted(path.stem for path in machines_dir.glob("*.toml"))


def load_machine(machines_dir: Path, name: str) -> Machine:
    """Read ``<machines_dir>/<name>.toml``."""
    path = machines_dir / f"{name}.toml"
    if not path.is_file():
        known = ", ".join(machine_names(machines_dir)) or "none"
        raise DefinitionError(f"no machine {name!r} in {machines_dir} (known: {known})")
    with path.open("rb") as file:
        return parse_machine(name, tomllib.load(file))


def _load_local(local_toml: Path, table: str, what: str) -> dict[str, str]:
    """Return a table of strings of local.toml; empty if the file or the table does not exist."""
    if not local_toml.is_file():
        return {}
    with local_toml.open("rb") as file:
        found = tomllib.load(file).get(table, {})
    if not isinstance(found, dict) or not all(isinstance(v, str) for v in found.values()):
        raise DefinitionError(f"{local_toml}: [{table}] maps names to {what}")
    return found


def load_media(local_toml: Path) -> dict[str, Path]:
    """Return the ``[media]`` table of local.toml; empty if the file does not exist."""
    media = _load_local(local_toml, "media", "path strings")
    return {key: Path(value).expanduser() for key, value in media.items()}


def load_secrets(local_toml: Path) -> dict[str, str]:
    """Return the ``[secrets]`` table of local.toml, such as product keys. Never print a value."""
    return _load_local(local_toml, "secrets", "strings")


def load_hosts(local_toml: Path) -> dict[str, str]:
    """Return the ``[hosts]`` table of local.toml: how wintage is started on other computers."""
    return _load_local(local_toml, "hosts", "commands")


def resolve_media(media: Mapping[str, Path], key: str, local_toml: Path) -> Path:
    """Return the file for a media key; say how to fix a missing one."""
    path = media.get(key)
    if path is None:
        hint = f'add `{key} = "<path>"` to [media] in {local_toml}'
        raise DefinitionError(f"media {key!r} is not set: {hint}")
    if not path.is_file():
        raise DefinitionError(f"media {key!r}: no file at {path}")
    return path
