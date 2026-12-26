"""``wintage proxy``: a proxy for the browser in a guest; ``wintage page``: what it shows."""

from __future__ import annotations

import http
import signal
import sys
from typing import TYPE_CHECKING
from urllib.parse import urlencode

from wintage.cli_wait import EXIT_TIMEOUT
from wintage.hosts import HostError, host_of, tunnel
from wintage.pagelink import HIGHEST_PORT, NoProxyError, ask_proxy
from wintage.pagetext import ASK, NOT_FOUND
from wintage.targets import UsageError
from wintage.webproxy import WebProxy, read_hosts

if TYPE_CHECKING:
    import argparse

    from wintage.pagefix import ScriptError
    from wintage.webproxy import Exchange
    from wintage.workspace import Workspace

USUAL_PORT = 8118
LONGEST_WAIT_S = 3600
ANSWER_S = 30  # for the answer itself, over the time to wait


def port_number(text: str) -> int:
    """Read a port (argparse names this function in its error)."""
    port = int(text)
    if not 0 <= port <= HIGHEST_PORT:
        raise ValueError(f"no such port: {port}")
    return port


def seconds(text: str) -> float:
    """Read how long to wait (argparse names this function in its error)."""
    value = float(text)
    if not 0 <= value <= LONGEST_WAIT_S:  # so nan is refused too
        raise ValueError(f"not from 0 to {LONGEST_WAIT_S}: {text}")
    return value


def _tell(what: Exchange | ScriptError) -> None:
    print(what, flush=True)


def _until_stopped(workspace: Workspace, computer: str | None, port: int) -> int:
    """Wait for Ctrl+C; with ``--host`` the guests there reach the proxy meanwhile."""
    try:
        if not computer:
            signal.pause()
            return 0
        with tunnel(host_of(workspace, computer), [port]) as process:
            print(f"the guests of {computer} reach it", flush=True)
            process.wait()
    except KeyboardInterrupt:
        return 0
    raise HostError(f"the connection to {computer} is lost")


def cmd_proxy(workspace: Workspace, args: argparse.Namespace) -> int:
    """Serve until Ctrl+C."""
    try:
        hosts = dict(read_hosts(args.host))
        only, told = tuple(args.only), not args.unchanged
        made = WebProxy(hosts, args.port, only, report_errors=told, tell=_tell)
    except ValueError as error:
        raise UsageError(str(error)) from error
    with made as proxy:
        print(f"proxy for the guest's browser: {proxy.address}", flush=True)
        return _until_stopped(workspace, args.computer, proxy.port)


def cmd_page(_workspace: Workspace, args: argparse.Namespace) -> int:
    """Ask the running proxy what the page in the guest's browser shows."""
    words = {} if args.pattern is None else {"find": args.pattern, "timeout": args.timeout}
    try:
        status, text = ask_proxy(args.port, ASK + urlencode(words), args.timeout + ANSWER_S)
    except NoProxyError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    if status != http.HTTPStatus.OK:
        print(text, file=sys.stderr)
        return EXIT_TIMEOUT if status == NOT_FOUND else 1
    if text:
        print(text)
    return 0


def add_page_command(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add ``page``."""
    page = sub.add_parser(
        "page",
        help="the text of the web page in the guest, from the running `wintage proxy`",
    )
    page.add_argument(
        "pattern", nargs="?", metavar="REGEX", help="only where this is: x,y to click <tab> line"
    )
    page.add_argument("--port", type=port_number, default=USUAL_PORT, help="of the proxy")
    page.add_argument(
        "--timeout", type=seconds, default=30.0, metavar="S", help="to wait for the text (30)"
    )
    page.set_defaults(handler=cmd_page)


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
        "--only",
        action="append",
        default=[],
        metavar="SITE",
        help="this site, what is under it and those of --host; nothing of others (more than once)",
    )
    proxy.add_argument(
        "--unchanged", action="store_true", help="put no script into pages to report script errors"
    )
    proxy.set_defaults(handler=cmd_proxy)
