"""``wintage proxy``: a proxy for the browser in a guest, told line by line on stdout."""

from __future__ import annotations

import signal
from typing import TYPE_CHECKING

from wintage.targets import UsageError
from wintage.webproxy import WebProxy, read_hosts

if TYPE_CHECKING:
    import argparse

    from wintage.pagefix import ScriptError
    from wintage.webproxy import Exchange
    from wintage.workspace import Workspace

USUAL_PORT = 8118
HIGHEST_PORT = 65535


def port_number(text: str) -> int:
    """Read a port (argparse names this function in its error)."""
    port = int(text)
    if not 0 <= port <= HIGHEST_PORT:
        raise ValueError(f"no such port: {port}")
    return port


def _tell(what: Exchange | ScriptError) -> None:
    print(what, flush=True)


def cmd_proxy(_workspace: Workspace, args: argparse.Namespace) -> int:
    """Serve until Ctrl+C."""
    try:
        hosts = dict(read_hosts(args.host))
    except ValueError as error:
        raise UsageError(str(error)) from error
    with WebProxy(hosts, args.port, report_errors=not args.unchanged, tell=_tell) as proxy:
        print(f"proxy for the guest's browser: {proxy.address}", flush=True)
        try:
            signal.pause()
        except KeyboardInterrupt:
            return 0
    return 0


def add_proxy_command(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add ``proxy``."""
    proxy = sub.add_parser("proxy", help="a web proxy for old browsers; prints what they ask for")
    proxy.add_argument("--port", type=port_number, default=USUAL_PORT, help="0: any free one")
    proxy.add_argument(
        "--host",
        action="append",
        default=[],
        metavar="SITE=ADDRESS:PORT",
        help="ask this server for that site, as site.ru=127.0.0.1:8000 (more than once)",
    )
    proxy.add_argument(
        "--unchanged", action="store_true", help="put no script into pages to report script errors"
    )
    proxy.set_defaults(handler=cmd_proxy)
