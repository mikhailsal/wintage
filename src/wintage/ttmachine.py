"""The machine that runs TrueType instructions: they fit an outline to the grid of pixels.

Written from the published TrueType specification; the names of its instructions stand at the
methods. :mod:`wintage.ttmoves` has those that move points, :mod:`wintage.ttstate` those that
set how.

A font is data from a disk that we do not control, so its programs have limits: so much work for
a letter and for all of them, so many calls within each other, numbers of 32 bits. What goes
beyond ends in a :class:`~wintage.sfnt.FontError`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from wintage.sfnt import FontError
from wintage.ttpoints import PIXEL, Graphics, Zone, ratio
from wintage.ttstate import DELTAS, NUMBERS, ROUNDINGS, WORD, Settings, signed

if TYPE_CHECKING:
    from collections.abc import Callable

    from wintage.sfnt import TrueTypeFile

CALLS = 32  # within each other
VERSION = 35  # what GETINFO tells of Windows 95 and 98: outlines are fitted in both directions
LONG = 1 << 32
NUMBERS_A_UNIT = 16  # of a list that is copied, for a unit of work
NPUSHB, NPUSHW, PUSHB, PUSHW, MDRP = 0x40, 0x41, 0xB0, 0xB8, 0xC0
IF, ELSE, EIF, FDEF, ENDF, IDEF = 0x58, 0x1B, 0x59, 0x2C, 0x2D, 0x89
# Instructions that share a method with others and do something of their own in it.
JMPR, JROT, CLEAR, DEPTH, DUP, CINDEX, SWAP, ROLL = 0x1C, 0x78, 0x22, 0x24, 0x20, 0x25, 0x23, 0x8A
WS, WCVTF, RCVT, ODD = 0x42, 0x70, 0x45, 0x56
Code = bytes


def _divided(first: int, second: int) -> int:
    if not second:
        raise FontError("it divides by zero")
    share = abs(first) * PIXEL // abs(second)
    return share if (first < 0) == (second < 0) else -share


_TWO: dict[int, Callable[[int, int], int]] = {
    0x50: lambda a, b: a < b,
    0x51: lambda a, b: a <= b,
    0x52: lambda a, b: a > b,
    0x53: lambda a, b: a >= b,
    0x54: lambda a, b: a == b,
    0x55: lambda a, b: a != b,
    0x5A: lambda a, b: bool(a and b),
    0x5B: lambda a, b: bool(a or b),
    0x60: lambda a, b: a + b,
    0x61: lambda a, b: a - b,
    0x62: _divided,
    0x63: lambda a, b: ratio(a, b, PIXEL),
    0x8B: max,
    0x8C: min,
}
_ONE: dict[int, Callable[[int], int]] = {
    0x5C: lambda a: not a,
    0x64: abs,
    0x65: lambda a: -a,
    0x66: lambda a: a & -PIXEL,
    0x67: lambda a: (a + PIXEL - 1) & -PIXEL,
}


class Machine(Settings):
    """A font at one size: what its own program has set up, and the letters it then fits."""

    def __init__(self, font: TrueTypeFile, size: int) -> None:
        """Run the programs that the font has for all letters and for all of this size."""
        super().__init__([], font.limits.twilight)
        self.scale = (size * PIXEL, font.em)
        values = font.control_values()
        self.budget.spend(len(values))
        self.control_values = [self.scaled(units) for units in values]
        self.size = size
        self._storage = [0] * font.limits.storage
        self._most = font.limits.stack
        self._functions: dict[int, Code] = {}
        self._instructions: dict[int, Code] = {}  # those that the font has made itself
        self._is_letter = False
        self._depth = 0
        self._code: Code = b""
        self._at = 0
        self._run(font.program("fpgm"))
        self.graphics = Graphics()
        self.steps = 0
        self._run(font.program("prep"))
        self._is_letter = True
        self._start = self.graphics
        self._kept = self.control_values, self._storage, self.twilight

    def fit(self, letter: Zone, code: Code, *, is_composite: bool) -> tuple[bool, int]:
        """Run the instructions of a letter; returns whether thin parts are saved, and how."""
        values, storage, twilight = self._kept  # a letter does not change them for the next one
        self.budget.spend(len(twilight) + (len(values) + len(storage)) // NUMBERS_A_UNIT)
        self.control_values, self._storage = list(values), list(storage)
        self.twilight = twilight.copy()
        self.letter, self.is_composite = letter, is_composite
        self.graphics = self._start.for_letter()
        if self.graphics.instruct:
            self._run(code)
        return self.graphics.dropouts, self.graphics.dropout_kind

    def _run(self, code: Code) -> None:
        self.stack.clear()
        self._depth = 0
        self.directions_changed()
        self._execute(code)

    def _execute(self, code: Code) -> None:
        """Run a program or a function to its end."""
        if self._depth >= CALLS:
            raise FontError("its functions call each other without an end")
        outer = self._code, self._at
        self._code, self._at = code, 0
        self._depth += 1
        while self._at < len(code):
            operation = code[self._at]
            self.count()
            following = self._after(self._at)
            if operation in (NPUSHB, NPUSHW) or PUSHB <= operation < MDRP:
                self._push_data(operation, following)
                self._at = following
                continue
            here, self._at = self._at, following
            action = self._ACTIONS.get(operation)
            if action is not None:
                action(self, operation)
            elif operation in self._instructions:
                self._execute(self._instructions[operation])
            else:
                raise FontError(f"byte {here} of a program is no instruction: {operation:#x}")
        self._depth -= 1
        self._code, self._at = outer

    def _after(self, at: int) -> int:
        """Return where the instruction after this one begins: some have data behind them."""
        operation = self._code[at]
        if operation in (NPUSHB, NPUSHW):
            if at + 1 >= len(self._code):
                raise FontError("a program ends in the middle of an instruction")
            following = at + 2 + self._code[at + 1] * (operation - NPUSHB + 1)
        elif PUSHB <= operation < PUSHW:
            following = at + 2 + operation - PUSHB
        elif PUSHW <= operation < MDRP:
            following = at + 1 + 2 * (operation - PUSHW + 1)
        else:
            return at + 1
        if following > len(self._code):
            raise FontError("a program ends in the middle of an instruction")
        return following

    def _push_data(self, operation: int, end: int) -> None:
        start = self._at + (2 if operation in (NPUSHB, NPUSHW) else 1)
        data = self._code[start:end]
        if operation == NPUSHW or operation >= PUSHW:
            pairs = zip(data[::2], data[1::2], strict=True)
            values = [signed(high << 8 | low, WORD) for high, low in pairs]
        else:
            values = list(data)
        self.count(len(values))
        self.stack += values
        self._check_stack()

    def _check_stack(self) -> None:
        if len(self.stack) > self._most:
            raise FontError("it puts more on the stack than it said")

    def push(self, value: int) -> None:
        """Put a number on the stack, in 32 bits as the specification has it."""
        self.stack.append(signed(value, LONG))
        self._check_stack()

    # --- the flow

    def _skip(self, ends: tuple[int, ...]) -> None:
        """Go on after the ELSE or EIF that belongs to this IF."""
        inner, at = 0, self._at
        while at < len(self._code):
            self.count()
            operation = self._code[at]
            at = self._after(at)
            if operation == IF:
                inner += 1
            elif not inner and operation in ends:
                self._at = at
                return
            elif operation == EIF:
                inner -= 1
        raise FontError("an IF has no end")

    def _if(self, _code: int) -> None:
        if not self.pop():
            self._skip((ELSE, EIF))

    def _else(self, _code: int) -> None:
        self._skip((EIF,))

    def _nothing(self, _code: int) -> None:
        """EIF, DEBUG, AA and the like."""

    def _pop_one(self, _code: int) -> None:
        self.pop()

    def _jump(self, code: int) -> None:
        """JMPR, and JROT and JROF: on a condition."""
        here = self._at - 1
        if code != JMPR and bool(self.pop()) != (code == JROT):
            self.pop()
            return
        target = here + self.pop()
        if not 0 <= target <= len(self._code):
            raise FontError("a program jumps out of itself")
        self._at = target

    def _define(self, code: int) -> None:
        """FDEF, IDEF: keep a function, or an instruction that fonts did not have before."""
        if self._is_letter:  # all letters after it would be drawn with that
            raise FontError("a letter defines a function: only the programs for all letters may")
        kept = self._functions if code == FDEF else self._instructions
        number, start, at = self.pop(), self._at, self._at
        while at < len(self._code):
            self.count()
            if self._code[at] == ENDF:
                self.count(at - start)
                kept[number] = self._code[start:at]
                self._at = at + 1
                return
            at = self._after(at)
        raise FontError("a function has no end")

    def _call(self, code: int) -> None:
        """CALL, LOOPCALL."""
        number = self.pop()
        times = self.pop() if code & 1 == 0 else 1
        if number not in self._functions:
            raise FontError(f"it calls function {number}, which it does not have")
        for _ in range(times):
            self.count()  # a function may be empty
            self._execute(self._functions[number])

    # --- the stack, memory and arithmetic

    def _stack_order(self, code: int) -> None:
        """DUP, CLEAR, SWAP, DEPTH, CINDEX, MINDEX, ROLL."""
        stack = self.stack
        if code == CLEAR:
            stack.clear()
            return
        if code == DEPTH:
            self.push(len(stack))
            return
        index = {DUP: 1, SWAP: 2, ROLL: 3}.get(code) or self.pop()
        if not 0 < index <= len(stack):
            raise FontError("an instruction finds nothing on the stack")
        self.push(stack[-index] if code in (DUP, CINDEX) else stack.pop(-index))

    def _store(self, code: int) -> None:
        """WS, WCVTP, WCVTF."""
        value, index = self.pop(), self.pop()
        target = self._storage if code == WS else self.control_values
        if not 0 <= index < len(target):
            raise FontError(f"it writes to place {index} of {len(target)}")
        target[index] = self.scaled(value) if code == WCVTF else value

    def _read(self, code: int) -> None:
        """RS, RCVT."""
        index = self.pop()
        if code == RCVT:
            self.push(self.control_value(index))
            return
        self.push(self._storage[index] if 0 <= index < len(self._storage) else 0)

    def _two(self, code: int) -> None:
        """LT to NEQ, AND, OR, ADD, SUB, DIV, MUL, MAX, MIN."""
        second, first = self.pop(), self.pop()
        self.push(int(_TWO[code](first, second)))

    def _one(self, code: int) -> None:
        """NOT, ABS, NEG, FLOOR, CEILING."""
        self.push(int(_ONE[code](self.pop())))

    def _round(self, _code: int) -> None:
        self.push(self.graphics.rounding(self.pop()))

    def _is_odd(self, code: int) -> None:
        """ODD, EVEN."""
        odd = self.graphics.rounding(self.pop()) & PIXEL != 0
        self.push(int(odd == (code == ODD)))

    def _size(self, _code: int) -> None:
        """MPPEM, MPS."""
        self.push(self.size)

    def _information(self, _code: int) -> None:
        """GETINFO: only the version, for nothing is turned, stretched or smoothed."""
        self.push(VERSION if self.pop() & 1 else 0)

    _ACTIONS: ClassVar[dict[int, Callable[[Machine, int], None]]] = {
        code: action
        for action, codes in (
            (Settings.axes, tuple(range(6))),
            (Settings.direction, (0x06, 0x07, 0x08, 0x09, 0x86, 0x87)),
            (Settings.direction_from_stack, (0x0A, 0x0B)),
            (Settings.push_direction, (0x0C, 0x0D)),
            (Settings.freedom_as_projection, (0x0E,)),
            (Settings.to_intersection, (0x0F,)),
            (Settings.reference, (0x10, 0x11, 0x12)),
            (Settings.zones, (0x13, 0x14, 0x15, 0x16)),
            (Settings.set_number, tuple(NUMBERS)),
            (Settings.set_rounding, tuple(ROUNDINGS)),
            (Settings.set_fine_rounding, (0x76, 0x77)),
            (Settings.single_width, (0x1F,)),
            (_else, (ELSE,)),
            (_if, (IF,)),
            (_jump, (0x1C, 0x78, 0x79)),
            (_define, (FDEF, IDEF)),
            (_call, (0x2A, 0x2B)),
            (_nothing, (EIF, *range(0x6C, 0x70))),
            (_pop_one, (0x21, 0x4F, 0x7E, 0x7F)),
            (_stack_order, (0x20, 0x22, 0x23, 0x24, 0x25, 0x26, 0x8A)),
            (_store, (0x42, 0x44, 0x70)),
            (_read, (0x43, 0x45)),
            (_two, tuple(_TWO)),
            (_one, tuple(_ONE)),
            (_round, tuple(range(0x68, 0x6C))),
            (_is_odd, (0x56, 0x57)),
            (_size, (0x4B, 0x4C)),
            (_information, (0x88,)),
            (Settings.flip, (0x4D, 0x4E)),
            (Settings.dropout_control, (0x85,)),
            (Settings.set_dropout_kind, (0x8D,)),
            (Settings.instruction_control, (0x8E,)),
            (Settings.coordinate, (0x46, 0x47)),
            (Settings.distance, (0x49, 0x4A)),
            (Settings.delta, tuple(DELTAS)),
            (Settings.on_curve, (0x80, 0x81, 0x82)),
            (Settings.to_coordinate, (0x48,)),
            (Settings.align_points, (0x27,)),
            (Settings.untouch, (0x29,)),
            (Settings.touch_point, (0x2E, 0x2F)),
            (Settings.interpolate_untouched, (0x30, 0x31)),
            (Settings.shift_points, (0x32, 0x33)),
            (Settings.shift_contour, (0x34, 0x35)),
            (Settings.shift_zone, (0x36, 0x37)),
            (Settings.shift_by_pixels, (0x38,)),
            (Settings.interpolate, (0x39,)),
            (Settings.from_reference, (0x3A, 0x3B)),
            (Settings.align_to_reference, (0x3C,)),
            (Settings.to_control_value, (0x3E, 0x3F)),
            (Settings.keep_distance, tuple(range(MDRP, 0xE0))),
            (Settings.table_distance, tuple(range(0xE0, 0x100))),
        )
        for code in codes
    }
