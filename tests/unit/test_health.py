"""Reading registers and telling a hung machine from a live one."""

from __future__ import annotations

from dataclasses import replace
from itertools import chain, repeat
from typing import TYPE_CHECKING

import pytest

from wintage.health import (
    TICKS_PER_DAY,
    Probe,
    Registers,
    fpu_loop,
    hung,
    parse_registers,
    ticks_between,
    timer_stopped,
    verdict,
)

if TYPE_CHECKING:
    from collections.abc import Callable

# QEMU 6.2, bios-only machine in the SeaBIOS boot menu (trimmed).
REAL_MODE_DUMP = """\
EAX=00000000 EBX=00000001 ECX=0000b58c EDX=00000000
ESI=00000000 EDI=00000000 EBP=00000000 ESP=0000fff0
EIP=0000b5a8 EFL=00000246 [---Z-P-] CPL=0 II=0 A20=1 SMM=0 HLT=1
ES =d980 000d9800 ffffffff 008f9300
CS =f000 000f0000 ffffffff 008f9b00
SS =0000 00000000 ffffffff 008f9300
CR0=00000010 CR2=00000000 CR3=00000000 CR4=00000000
"""
PROTECTED_DUMP = """\
ESI=00000000 EDI=00000000 EBP=00000000 ESP=c0004000
EIP=c0001234 EFL=00000202 [-------] CPL=0 II=0 A20=1 SMM=0 HLT=0
CS =0028 00000000 ffffffff 00cf9b00
SS =0030 00000000 ffffffff 00cf9300
CR0=80000011 CR2=00000000 CR3=00000000 CR4=00000000
"""
V86_DUMP = PROTECTED_DUMP.replace("EFL=00000202", "EFL=00020202")


def test_parse_registers() -> None:
    real = parse_registers(REAL_MODE_DUMP)
    assert real == Registers(
        real_mode=True,
        v86=False,
        halted=True,
        cs=0xF000,
        eip=0xB5A8,
        ss=0,
        esp=0xFFF0,
        cr0=0x10,
    )
    assert (real.where, real.mode) == ("f000:0000b5a8", "real mode")
    assert parse_registers(PROTECTED_DUMP).mode == "protected mode"
    assert parse_registers(V86_DUMP).mode == "virtual 8086 mode"
    moved = parse_registers(
        REAL_MODE_DUMP.replace("A20=1", "A20=0") + "IDT=     00000500 000003ff\n"
    )
    assert (moved.idt, moved.a20) == (0x500, False)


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


IRET, FNINIT = 0xFFF53, 0x3017 * 16 + 0x33
AT_FNINIT = Registers(
    real_mode=True, v86=False, halted=False, cs=0x3017, eip=0x33, ss=0x3000, esp=0x100, cr0=0x1A
)
AT_IRET = replace(AT_FNINIT, cs=0xF000, eip=0xFF53)


def memory(**changed: bytes) -> Callable[[int, int], bytes]:
    """The memory of a Windows 98 that hangs on its way through real mode."""
    places = {
        "vector": (7 * 4, b"\x53\xff\x00\xf0"),
        "handler": (IRET, b"\xcf"),
        "stack": (0x30100, b"\x33\x00\x17\x30"),
        "code": (FNINIT, b"\xdb\xe3\x90\x90"),
    }
    data = bytearray(1 << 20)
    for name, (at, usual) in places.items():
        value = changed.get(name, usual)
        data[at : at + len(value)] = value
    return lambda address, size: bytes(data[address : address + size])


def caught(
    registers: Registers, memory: Callable[[int, int], bytes], *later: Registers
) -> str | None:
    looks = chain(later, repeat(registers))
    return fpu_loop(registers, lambda: next(looks), memory)


def test_an_instruction_that_is_tried_for_ever_is_found() -> None:
    for registers in (AT_FNINIT, AT_IRET):
        assert caught(registers, memory()) == "3017:0033"
        assert caught(registers, memory(code=b"\x2e\xd9\x2e\x00")) == "3017:0033"  # fldcw cs:[..]
        assert caught(registers, memory(code=b"\x9b\xdb\xe3\x90")) == "3017:0033"  # finit
        assert caught(replace(registers, cr0=0x18), memory(code=b"\x9b\xdb\xe3\x90")) is None
        assert caught(registers, memory(code=b"\x90\xdb\xe3\x90")) is None  # another instruction
        assert caught(registers, memory(handler=b"\x50")) is None  # it does something about it
        assert caught(replace(registers, real_mode=False), memory()) is None
        assert caught(replace(registers, cr0=0x12), memory()) is None
        assert caught(replace(registers, halted=True), memory()) is None  # it waits after a hlt
        assert caught(replace(registers, idt=0x500), memory()) is None  # its handler is another


def test_one_look_may_find_the_processor_at_an_interrupt() -> None:
    timer = replace(AT_IRET, eip=0xFEA5)
    assert caught(timer, memory(), timer, AT_IRET) == "3017:0033"
    assert caught(timer, memory()) is None


def test_a_handler_that_does_something_ends_the_looks_at_once() -> None:
    def again() -> Registers:
        raise AssertionError("looked again")

    assert fpu_loop(AT_FNINIT, again, memory(handler=b"\x50")) is None


def test_the_address_on_a_stack_that_goes_round() -> None:
    data = bytearray(memory()(0, 1 << 20))
    data[0x3FFFE:0x40002] = b"\x33\x00\x00\x10"  # what follows the segment is not of the stack
    data[0x30000:0x30002] = b"\x17\x30"
    wrapped = replace(AT_IRET, esp=0xFFFE)
    assert caught(wrapped, lambda at, size: bytes(data[at : at + size])) == "3017:0033"


def test_without_a20_the_memory_begins_again_after_a_megabyte() -> None:
    high = replace(AT_FNINIT, cs=0xFFFF, eip=0x7C19)
    both = memory()(0, 1 << 20) + bytes(0x7C09) + b"\xdb\xe3" + bytes(9)

    def read(address: int, size: int) -> bytes:
        return both[address : address + size]

    assert caught(high, read) == "ffff:7c19"
    assert caught(replace(high, a20=False), read) is None
    moved = replace(AT_FNINIT, idt=1 << 20)
    assert caught(moved, read) is None
    assert caught(replace(moved, a20=False), read) == "3017:0033"


def test_a_machine_in_such_a_loop_is_hung_though_its_timer_runs() -> None:
    first, last = probe(0, 500), probe(5, 591)
    assert not hung(first, last)
    first, last = replace(first, loop="3017:0033"), replace(last, loop="3017:0033")
    assert hung(first, last)
    assert verdict(first, last).startswith("hung: the instruction of the numeric processor at 3017")
    assert not hung(replace(first, loop=None), last)
