"""What is loaded in the memory of DOS: a program that stays there after it has ended.

DOS keeps its first megabyte as a chain of blocks. Before each one is a paragraph that says whose it
is and how long. The block of a program belongs to the program itself, and has its name. Windows 98
is started from DOS, so what was loaded before it is still there, at the same place.
"""

from __future__ import annotations

import struct

# Physical memory: a program loaded high (LOADHIGH) is found only if the computer has memory there.
# EMM386 puts other memory at those addresses, and what lies in that is not seen.
DOS_SPAN = 1 << 20
PARAGRAPH = 16
BLOCK = struct.Struct("<cHH3x8s")  # "M", or "Z" for the last; whose it is, its length; the name


def has_resident(memory: bytes, name: str) -> bool:
    """Tell whether a program is there, by its name without the extension, in capitals."""
    label = name.encode("ascii")
    for number, (mark, owner, length, called) in enumerate(BLOCK.iter_unpack(memory)):
        if mark not in {b"M", b"Z"} or called.split(b"\0", 1)[0] != label:
            continue
        if owner == number + 1 and 0 < length <= len(memory) // PARAGRAPH - owner:
            return True
    return False
