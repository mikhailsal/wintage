"""``wintage put``: files of this computer for the guest, on a CD."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from wintage.targets import UsageError, put_files

if TYPE_CHECKING:
    import argparse

    from wintage.workspace import Workspace


def cmd_put(workspace: Workspace, args: argparse.Namespace) -> int:
    """Put files into the CD drive of a running machine, or its own CD back."""
    if args.back == bool(args.files):
        raise UsageError("give the files and folders to put on the CD, or --back")
    print(put_files(workspace, args.machine, args.files))
    return 0


def add_put_command(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add ``put``."""
    putting = sub.add_parser("put", help="give the guest files and folders, on a CD in its drive")
    putting.add_argument("machine")
    putting.add_argument("files", nargs="*", type=Path, help="files and folders of this computer")
    putting.add_argument("--back", action="store_true", help="put the CD in that was there before")
    putting.set_defaults(handler=cmd_put)
