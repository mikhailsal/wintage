"""Machine definitions and local media paths."""

from __future__ import annotations

from pathlib import Path

import pytest

from wintage.machine import (
    load_machine,
    load_media,
    machine_names,
    parse_machine,
    resolve_media,
)
from wintage.tables import DefinitionError

REPO_MACHINES = Path(__file__).resolve().parents[2] / "machines"


def test_every_machine_in_the_repository_loads() -> None:
    names = machine_names(REPO_MACHINES)
    assert "win98se" in names
    assert "bios-only" in names
    for name in names:
        assert load_machine(REPO_MACHINES, name).name == name


def test_win98se_definition() -> None:
    machine = load_machine(REPO_MACHINES, "win98se")
    assert machine.qemu.vga == "cirrus"
    assert machine.qemu.nic == "pcnet"
    assert machine.disk is not None
    assert machine.disk.file == "disk.qcow2"
    assert machine.cdrom_media == "win98se-ru"
    assert machine.codepage == "cp866"
    assert machine.vnc_display == 0
    assert machine.parallel_file


def test_defaults_fill_a_minimal_definition() -> None:
    machine = parse_machine("tiny", {"qemu": {}})
    assert machine.qemu.binary == "qemu-system-i386"
    assert machine.qemu.nic == "none"
    assert machine.disk is None
    assert machine.cdrom_media is None
    assert machine.boot_order == "c"
    assert machine.vnc_display is None
    assert not machine.parallel_file


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({}, "a \\[qemu\\] table is required"),
        ({"qemu": {}, "colour": "red"}, "unknown field\\(s\\) colour"),
        ({"qemu": {"memroy_mb": 64}}, "unknown field\\(s\\) memroy_mb"),
        ({"qemu": {}, "screen": {"vnc": 0}}, "unknown field\\(s\\) vnc"),
        ({"qemu": {"memory_mb": "64"}}, "memory_mb must be int"),
        ({"qemu": {"memory_mb": True}}, "memory_mb must be an integer"),
        ({"qemu": {"pointer": "lightpen"}}, "pointer must be one of"),
        ({"qemu": {}, "screen": {"codepage": "cp0"}}, "unknown codepage 'cp0'"),
        ({"qemu": {}, "emulator": "bochs"}, "emulator must be one of"),
        ({"qemu": {}, "disk": {"file": "../escape.qcow2"}}, "plain name like"),
        ({"qemu": {}, "disk": {"file": "fonts"}}, "plain name like"),  # a folder of ours
        ({"qemu": {}, "disk": {"file": "disk.img"}}, "plain name like"),
        ({"qemu": {}, "screen": {"codepage": "base64"}}, "unknown codepage 'base64'"),
        ({"qemu": {}, "screen": {"codepage": "utf-8"}}, "not one byte per character"),
        ({"qemu": {}, "screen": {"codepage": "cp932"}}, "not one byte per character"),
        ({"qemu": {}, "screen": {"codepage": "iso2022_jp"}}, "not one byte per character"),
    ],
)
def test_mistakes_are_reported(data: dict[str, object], message: str) -> None:
    with pytest.raises(DefinitionError, match=message):
        parse_machine("m", data)


@pytest.mark.parametrize("name", ["Win98", "-x", "a b", "a/b", ""])
def test_bad_names(name: str) -> None:
    with pytest.raises(DefinitionError, match="bad machine name"):
        parse_machine(name, {"qemu": {}})


def test_unknown_machine_lists_the_known_ones(tmp_path: Path) -> None:
    (tmp_path / "one.toml").write_text("[qemu]\n", encoding="utf-8")
    with pytest.raises(DefinitionError, match="known: one"):
        load_machine(tmp_path, "two")


def test_media_paths_come_from_local_toml(tmp_path: Path) -> None:
    iso = tmp_path / "cd.iso"
    iso.write_bytes(b"")
    local = tmp_path / "local.toml"
    local.write_text(f'[media]\ncd = "{iso}"\n', encoding="utf-8")
    assert resolve_media(load_media(local), "cd", local) == iso


def test_missing_local_toml_means_no_media(tmp_path: Path) -> None:
    local = tmp_path / "local.toml"
    assert load_media(local) == {}
    with pytest.raises(DefinitionError, match="add `cd = "):
        resolve_media({}, "cd", local)


def test_media_file_must_exist(tmp_path: Path) -> None:
    with pytest.raises(DefinitionError, match="no file at"):
        resolve_media({"cd": tmp_path / "gone.iso"}, "cd", tmp_path / "local.toml")
