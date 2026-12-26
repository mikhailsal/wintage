"""Machines on another computer: ``--host``, ``wintage tunnel``, and the other end, ``serve``."""

from __future__ import annotations

import argparse
import os
from typing import TYPE_CHECKING

from wintage.cli_proxy import port_number
from wintage.hosts import HOST_ENV, HostError, host_of, tunnel
from wintage.mcp_relay import serve_agents_there
from wintage.remote import run_there
from wintage.targets import UsageError

if TYPE_CHECKING:
    from wintage.workspace import Workspace

# They work beside the sites and the browser proxy of this computer.
STAY_HERE = ("proxy", "page", "tunnel", "serve")


def add_host_option(parser: argparse.ArgumentParser) -> None:
    """Add ``--host``; ``proxy`` has one of its own, so this one is ``args.computer``."""
    parser.add_argument(
        "--host",
        dest="computer",
        default=os.environ.get(HOST_ENV),
        metavar="NAME",
        help=f"the machines are on that computer; ssh reaches it (or ${HOST_ENV})",
    )


def goes_away(args: argparse.Namespace) -> bool:
    """Tell whether the command is to run on another computer."""
    return bool(args.computer) and args.command not in STAY_HERE


def words_of(argv: list[str]) -> list[str]:
    """Return the command without the options before it, which are for this computer."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--root")
    parser.add_argument("--host")
    parser.add_argument("words", nargs=argparse.REMAINDER)
    words: list[str] = parser.parse_args(argv).words
    return words


def cmd_there(workspace: Workspace, args: argparse.Namespace, argv: list[str]) -> int:
    """Run the command on the other computer."""
    host = host_of(workspace, args.computer)
    if args.command == "mcp":
        return serve_agents_there(host)
    return run_there(host, args, words_of(argv))


def cmd_tunnel(workspace: Workspace, args: argparse.Namespace) -> int:
    """Keep the ports open until Ctrl+C."""
    if not args.computer:
        raise UsageError("a tunnel from where? wintage --host NAME tunnel PORT")
    host = host_of(workspace, args.computer)
    with tunnel(host, args.ports) as process:
        for port in args.ports:
            print(f"port {port} of this computer is 10.0.2.2:{port} for the guests", flush=True)
        try:
            process.wait()
        except KeyboardInterrupt:
            return 0
    raise HostError(f"the connection to {host.name} is lost")


def add_tunnel_command(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add ``tunnel``."""
    opening = sub.add_parser(
        "tunnel", help="with --host: let the guests there reach a site of this computer"
    )
    opening.add_argument("ports", nargs="+", type=port_number, metavar="PORT")
    opening.set_defaults(handler=cmd_tunnel)
