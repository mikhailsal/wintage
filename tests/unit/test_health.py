"""Reading registers and telling a hung machine from a live one."""

from __future__ import annotations

import pytest

from wintage.health import (
    TICKS_PER_DAY,
    Probe,
    Registers,
    parse_registers,
    ticks_between,
    timer_stopped,
    verdict,
)

# QEMU 6.2, bios-only machine in the SeaBIOS boot menu (trimmed).
REAL_MODE_DUMP = """\
EAX=00000000 EBX=00000001 ECX=0000b58c EDX=00000000
EIP=0000b5a8 EFL=00000246 [---Z-P-] CPL=0 II=0 A20=1 SMM=0 HLT=1
ES =d980 000d9800 ffffffff 008f9300
CS =f000 000f0000 ffffffff 008f9b00
SS =0000 00000000 ffffffff 008f9300
CR0=00000010 CR2=00000000 CR3=00000000 CR4=00000000
"""
PROTECTED_DUMP = """\
EIP=c0001234 EFL=00000202 [-------] CPL=0 II=0 A20=1 SMM=0 HLT=0
CS =0028 00000000 ffffffff 00cf9b00
CR0=80000011 CR2=00000000 CR3=00000000 CR4=00000000
"""
V86_DUMP = PROTECTED_DUMP.replace("EFL=00000202", "EFL=00020202")


def test_parse_registers() -> None:
    real = parse_registers(REAL_MODE_DUMP)
    assert real == Registers(real_mode=True, v86=False, halted=True, cs=0xF000, eip=0xB5A8)
    assert (real.where, real.mode) == ("f000:0000b5a8", "real mode")
    assert parse_registers(PROTECTED_DUMP).mode == "protected mode"
    assert parse_registers(V86_DUMP).mode == "virtual 8086 mode"


def test_parse_registers_refuses_other_text() -> None:
    with pytest.raises(ValueError, match="CR0"):
        parse_registers("unknown command")


def probe(when: float, ticks: int, status: str = "running", dump: str = REAL_MODE_DUMP) -> Probe:
    return Probe(when, status, ticks, parse_registers(dump))


def test_ticks_across_midnight() -> None:
    assert ticks_between(probe(0, 100), probe(1, 118)) == 18
    assert ticks_between(probe(0, TICKS_PER_DAY - 2), probe(1, 3)) == 5


def test_timer_stopped_only_counts_in_real_mode() -> None:
    assert timer_stopped(probe(0, 500), probe(5, 500))
    assert not timer_stopped(probe(0, 500), probe(5, 591))
    assert not timer_stopped(probe(0, 500, dump=PROTECTED_DUMP), probe(5, 500, dump=PROTECTED_DUMP))
    assert not timer_stopped(probe(0, 500), probe(5, 500, status="paused"))


def test_verdict() -> None:
    assert verdict(probe(0, 500), probe(2, 536)) == "ok"
    assert verdict(probe(0, 500), probe(2, 500, status="shutdown")) == "not running (shutdown)"
    hung = verdict(probe(0, 500), probe(4.5, 500))
    assert hung.startswith("hung: the BIOS timer stood still for 4.5 s in real mode at f000:")
