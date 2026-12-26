"""Values of wintage on their way to the wintage of another computer, and back.

They are pickled, but only plain data comes out at the other end: strings, numbers and the like,
paths, the dataclasses of wintage and errors. Nothing else is looked up: no function can be called.
"""

from __future__ import annotations

import builtins
import io
import pickle
import zlib
from dataclasses import fields, is_dataclass
from pathlib import Path, PurePath
from types import BuiltinFunctionType, FunctionType
from typing import TYPE_CHECKING, BinaryIO

if TYPE_CHECKING:
    from collections.abc import Callable

SIGN = b"wintage-parcel-1\n"  # another number when the two ends would no longer understand it
_SIZE_BYTES = 8
_FAST = 1  # of zlib: a picture of the screen gets some twenty times smaller in 10 ms


class NoParcelError(OSError):
    """Something else came than a parcel, or only a part of one."""


def _made(cls: type, state: dict[str, object]) -> object:
    """Make a dataclass of its fields; what it was made of has been checked before."""
    value: object = object.__new__(cls)
    value.__dict__.update(state)
    return value


def _path(name: str) -> Path:
    """Make a path; the class itself has another module in each version of Python."""
    return Path(name)


def _raised(cls: type[Exception], args: tuple[object, ...], state: dict[str, object]) -> Exception:
    """Make an error again, without the __init__ that puts its message together."""
    error = cls.__new__(cls, *args)
    if isinstance(error, OSError):  # one with an __init__ of its own takes them only here
        OSError.__init__(error, *args)
    error.__dict__.update(state)
    return error


def _is_known(cls: type) -> bool:
    return cls.__module__.partition(".")[0] == "wintage" or cls in vars(builtins).values()


class _Packer(pickle.Pickler):
    def reducer_override(self, value: object) -> tuple[Callable[..., object], tuple[object, ...]]:
        """Say how to make this value again; the rest is pickled as usual."""
        if isinstance(value, PurePath):
            return _path, (str(value),)
        if isinstance(value, Exception):
            cls = type(value)
            if _is_known(cls):
                args = value.__reduce__()[1]  # with the file of an OSError, which `args` leaves out
                return _raised, (cls, args, dict(vars(value)))
            return RuntimeError, (f"{cls.__name__}: {value}",)
        if is_dataclass(value) and not isinstance(value, type):
            here = vars(value)  # without what it keeps beside its fields: that is made again
            state: dict[str, object] = {
                each.name: here[each.name] for each in fields(value) if each.name in here
            }
            return _made, (type(value), state)
        if isinstance(value, FunctionType | BuiltinFunctionType) and value not in _MAKERS:
            raise TypeError(f"a function cannot go to another computer: {value.__qualname__}")
        return NotImplemented  # type: ignore[no-any-return]


class _Unpacker(pickle.Unpickler):
    def find_class(self, module: str, name: str) -> object:
        """Find only what a parcel may hold."""
        if module.partition(".")[0] in ("wintage", "builtins") and "." not in name:
            found: object = super().find_class(module, name)
            if found in _MAKERS:
                return found
            if isinstance(found, type) and (is_dataclass(found) or issubclass(found, Exception)):
                return found
        raise pickle.UnpicklingError(f"{module}.{name} has no place in a parcel")


_MAKERS = (_made, _path, _raised)


def pack(value: object) -> bytes:
    """Make a parcel; a TypeError tells what cannot go."""
    buffer = io.BytesIO()
    _Packer(buffer, protocol=5).dump(value)
    data = zlib.compress(buffer.getbuffer(), _FAST)
    return SIGN + len(data).to_bytes(_SIZE_BYTES) + data


def receive(reader: BinaryIO) -> object:
    """Read one parcel; EOFError if there are no more."""
    sign = reader.readline(len(SIGN))
    if not sign:
        raise EOFError
    if sign != SIGN:  # a greeting of the other computer, or another version
        raise NoParcelError(f"no parcel of wintage, but {sign!r}")
    size = int.from_bytes(reader.read(_SIZE_BYTES))
    data = reader.read(size)
    if len(data) < size or not size:
        raise NoParcelError("the connection was cut")
    return _Unpacker(io.BytesIO(zlib.decompress(data))).load()
