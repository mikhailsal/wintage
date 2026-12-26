"""Values of wintage on their way to the wintage of another computer, and back.

They are pickled, but only plain data comes out at the other end: strings, numbers and the like,
paths, the dataclasses of wintage and errors. Nothing else is looked up: no function can be called.
"""

from __future__ import annotations

import importlib
import io
import pickle
import zlib
from dataclasses import fields, is_dataclass
from pathlib import Path, PurePath
from types import BuiltinFunctionType, FunctionType
from typing import TYPE_CHECKING, Any, BinaryIO, cast

if TYPE_CHECKING:
    from collections.abc import Callable

SIGN = b"wintage-parcel-1\n"  # another number when the two ends would no longer understand it
_SIZE_BYTES = 8
_FAST = 1  # of zlib: a picture of the screen gets some twenty times smaller in 10 ms


class NoParcelError(OSError):
    """Something else came than a parcel, or only a part of one."""


def _known(module: str, name: str) -> type[Any] | None:
    """Return a dataclass of wintage, or an error of wintage or of Python; None for all else."""
    if module.partition(".")[0] not in ("wintage", "builtins"):
        return None
    found = getattr(importlib.import_module(module), name, None)
    if isinstance(found, type) and (is_dataclass(found) or issubclass(found, Exception)):
        return found
    return None


def _found(module: str, name: str) -> type[Any]:
    if (cls := _known(module, name)) is None:
        raise pickle.UnpicklingError(f"{module}.{name} has no place in a parcel")
    return cls


def _made(module: str, name: str, state: dict[str, object]) -> object:
    """Make a dataclass of its fields; what it was made of has been checked before."""
    value: object = object.__new__(_found(module, name))
    value.__dict__.update(state)
    return value


def _path(name: str) -> Path:
    """Make a path; the class itself has another module in each version of Python."""
    return Path(name)


def _raised(
    module: str, name: str, args: tuple[object, ...], state: dict[str, object]
) -> Exception:
    """Make an error again; one of wintage without the __init__ that puts its message together."""
    cls = _found(module, name)
    error: Any
    if module == "builtins":
        error = cls(*args)
    else:
        error = cls.__new__(cls, *args)
        if isinstance(error, OSError):  # one with an __init__ of its own takes them only here
            OSError.__init__(error, *args)
    error.__dict__.update(state)
    return cast("Exception", error)


class _Packer(pickle.Pickler):
    def reducer_override(self, value: object) -> tuple[Callable[..., object], tuple[object, ...]]:
        """Say how to make this value again; a TypeError if the other end would refuse it."""
        cls = type(value)
        name = (cls.__module__, cls.__name__)
        if isinstance(value, PurePath):
            return _path, (str(value),)
        if isinstance(value, Exception):
            if _known(*name) is not cls:
                return _raised, ("builtins", "RuntimeError", (f"{cls.__name__}: {value}",), {})
            args = value.__reduce__()[1]  # with the file of an OSError, which `args` leaves out
            return _raised, (*name, args, dict(vars(value)))
        if is_dataclass(value) and _known(*name) is cls:
            here = vars(value)  # without what it keeps beside its fields: that is made again
            return _made, (*name, {f.name: here[f.name] for f in fields(value) if f.name in here})
        if value in _MAKERS:
            return NotImplemented  # type: ignore[no-any-return]
        what = "a function" if isinstance(value, FunctionType | BuiltinFunctionType) else "this"
        told = getattr(value, "__qualname__", None) or f"{cls.__qualname__} {value!r:.100}"
        raise TypeError(f"{what} cannot go to another computer: {told}")


class _Unpacker(pickle.Unpickler):
    def find_class(self, module: str, name: str) -> object:
        """Find only what makes the values: a class in the open could be changed by a parcel."""
        for maker in _MAKERS:
            if (module, name) == (maker.__module__, maker.__name__):
                return maker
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
