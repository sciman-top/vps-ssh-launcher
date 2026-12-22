"""Command-line parsing and dispatch; legacy facade for ``import ssh_tool``.

Exit codes: 0 success, 1 SSH/auth, 2 configuration, 3 connection timeout,
4 network, 5 command failure. Single-host run returns remote codes 0-255.

The ``X as X`` imports below are the deliberate legacy-Python-caller facade
(ssh_tool.py aliases this module); tests/test_ssh_tool.py pins that surface.
"""

from __future__ import annotations

import argparse
import logging
import sys
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from .batch import run_on_all
from .batch import ProfileRunResult as ProfileRunResult
from .config import apply_config
from .config import resolve_default_config_path as resolve_default_config_path
from .connection import (
    ConnectionErrorClassification as ConnectionErrorClassification,
    classify_connection_error,
    connect_with_retry,
)
from .contracts import (
    CMD_TIMEOUT,
    EXIT_CMD_ERROR,
    EXIT_CONFIG_ERROR,
    EXIT_OK,
    EXIT_SSH_ERROR,
    RemoteCommandClient,
    ClosableRemoteCommandClient,
    __version__ as __version__,
    CONNECT_TIMEOUT as CONNECT_TIMEOUT,
)
from .execution import (
    command_hard_timeout_arg,
    command_timeout_arg,
    exec_remote as exec_remote,
    run_command,
)
from .platform_utils import default_streams, harden_stream_errors

logger = logging.getLogger("ssh_tool")


@dataclass(frozen=True)
class MainConnectionResult:
    client: ClosableRemoteCommandClient | None
    exit_code: int | None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ssh_tool",
        description="Minimal multi-VPS remote shell helper",
        # Abbreviation matching is ambiguous across the top-level and "run"
        # options on Python < 3.13: "--all" prefix-matches --allow-agent and
        # --allow-unknown-host-key there, so "run --all" died with
        # "ambiguous option" on the 3.11 matrix leg while parsing fine on 3.13.
        # Every documented spelling is the full option name.
        allow_abbrev=False,
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    parser.add_argument("--user")
    parser.add_argument("--config", help="JSON config file path")
    parser.add_argument("--profile", help="Profile name from config")
    password_group = parser.add_mutually_exclusive_group()
    password_group.add_argument(
        "--password",
        help="SSH password (visible in process listings; prefer --password-stdin).",
    )
    password_group.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read the SSH password from one line on stdin.",
    )
    parser.add_argument("--key", help="SSH private key path")
    parser.add_argument(
        "--allow-agent",
        action="store_true",
        help="Use SSH agent for authentication",
    )
    parser.add_argument("--verbose", "-v", action="store_true")
    host_key_group = parser.add_mutually_exclusive_group()
    host_key_group.add_argument(
        "--strict-host-key-checking",
        dest="strict_host_key_checking",
        action="store_true",
        default=True,
        help="Reject unknown host keys (default)",
    )
    host_key_group.add_argument(
        "--allow-unknown-host-key",
        dest="strict_host_key_checking",
        action="store_false",
        help="Compatibility-only TOFU mode; accepts and persists an unknown host key",
    )
    socks5_group = parser.add_mutually_exclusive_group()
    socks5_group.add_argument(
        "--socks5",
        help="Override profile SOCKS5 proxy ('host:port' or 'host')",
    )
    socks5_group.add_argument(
        "--no-socks5",
        action="store_true",
        help="Disable any profile-configured SOCKS5 proxy for a direct connection",
    )
    jump_group = parser.add_mutually_exclusive_group()
    jump_group.add_argument(
        "--jump",
        help=(
            "Route the connection through another config profile as an SSH jump host"
        ),
    )
    jump_group.add_argument(
        "--no-jump",
        action="store_true",
        help="Disable any profile-configured jump host for a direct connection",
    )

    sub = parser.add_subparsers(dest="action", required=True)

    run = sub.add_parser(
        "run", help="Run command on remote host(s)", allow_abbrev=False
    )
    run.add_argument("--command", required=True)
    run.add_argument(
        "--stdin-file",
        help="Local file whose raw bytes are streamed to remote command stdin.",
    )
    run.add_argument(
        "--command-timeout",
        type=int,
        default=CMD_TIMEOUT,
        help=(
            "Remote command idle timeout in seconds; 0 disables command timeout "
            f"(default: {CMD_TIMEOUT})."
        ),
    )
    run.add_argument(
        "--command-hard-timeout",
        type=int,
        default=0,
        help="Absolute remote command timeout in seconds; 0 disables it.",
    )
    run.add_argument(
        "--all",
        action="store_true",
        dest="run_all",
        help="Run on all profiles in parallel",
    )

    sub.add_parser("check", help="Test connectivity")

    return parser


def _run_all_main_action(args: argparse.Namespace) -> int:
    try:
        return run_on_all(args, args.command)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    except Exception as exc:
        logger.debug("Unexpected run-all failure", exc_info=True)
        print(f"Run-all failed: {exc}", file=sys.stderr)
        return EXIT_CMD_ERROR


def _open_main_client(args: argparse.Namespace) -> MainConnectionResult:
    target = "unknown target"
    client: ClosableRemoteCommandClient | None = None
    exit_code: int | None = None

    try:
        apply_config(args)
        target = f"{args.user}@{args.host}:{args.port or 22}"
        client = connect_with_retry(args)
    except Exception as exc:
        classified = classify_connection_error(
            exc,
            target_known=target != "unknown target",
        )
        if classified.category == "connect_timeout":
            print(f"[{target}] Connection timed out: {exc}", file=sys.stderr)
        elif classified.category == "config_error":
            print(f"Config error: {exc}", file=sys.stderr)
        elif classified.category == "network_error":
            print(f"[{target}] Network error: {exc}", file=sys.stderr)
            print("  Hint: check connectivity and firewall rules.", file=sys.stderr)
        elif classified.category == "auth_error":
            print(f"[{target}] Auth failed: {exc}", file=sys.stderr)
            print(
                "  Hint: verify password/key in target.json or set password_env.",
                file=sys.stderr,
            )
        else:
            print(f"[{target}] Connection failed: {exc}", file=sys.stderr)
        exit_code = classified.code

    return MainConnectionResult(client=client, exit_code=exit_code)


def _run_main_action(
    args: argparse.Namespace,
    client: RemoteCommandClient,
    *,
    stdin_data: bytes | None = None,
) -> int:
    try:
        if args.action == "check":
            port = args.port if args.port is not None else 22
            print(f"OK - {args.user}@{args.host}:{port}", flush=True)
            return EXIT_OK
        command_timeout = command_timeout_arg(args)
        command_hard_timeout = command_hard_timeout_arg(args)
        return run_command(
            client,
            args.command,
            command_timeout=command_timeout,
            command_hard_timeout=command_hard_timeout,
            stdin_data=stdin_data,
        )
    except TimeoutError as exc:
        print(f"Command timed out: {exc}", file=sys.stderr)
        return EXIT_CMD_ERROR
    except Exception as exc:
        print(f"Command failed: {exc}", file=sys.stderr)
        return EXIT_CMD_ERROR


def _harden_stream_errors() -> None:
    """Never crash on characters the target stream encoding cannot represent.

    Piped stdout on legacy Windows code pages raises UnicodeEncodeError in the
    middle of streaming remote output; degrade to escapes instead.
    """
    harden_stream_errors(*default_streams())


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if getattr(args, "password_stdin", False):
        password = sys.stdin.readline().rstrip("\r\n")
        if not password:
            print(
                "Config error: --password-stdin received an empty password.",
                file=sys.stderr,
            )
            return EXIT_CONFIG_ERROR
        args.password = password

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    _harden_stream_errors()

    # --all: parallel execution across all profiles
    if getattr(args, "run_all", False):
        if getattr(args, "stdin_file", None):
            print(
                "Config error: --stdin-file cannot be combined with --all.",
                file=sys.stderr,
            )
            return EXIT_CONFIG_ERROR
        return _run_all_main_action(args)

    # Validate command timeouts before opening any connection: a config-class
    # input error must not pay a full SSH auth session, and it must be
    # reported as a configuration error, not a command failure. The --all
    # path already rejects these in batch.run_on_all before connecting.
    stdin_data: bytes | None = None
    if args.action == "run":
        try:
            command_timeout_arg(args)
            command_hard_timeout_arg(args)
        except ValueError as exc:
            print(f"Config error: {exc}", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        stdin_file = getattr(args, "stdin_file", None)
        if stdin_file is not None:
            stdin_path = Path(stdin_file)
            if not stdin_path.is_file():
                print(
                    f"Config error: --stdin-file does not exist: {stdin_file}",
                    file=sys.stderr,
                )
                return EXIT_CONFIG_ERROR
            try:
                stdin_data = stdin_path.read_bytes()
            except OSError as exc:
                print(
                    f"Config error: cannot read --stdin-file {stdin_file}: {exc}",
                    file=sys.stderr,
                )
                return EXIT_CONFIG_ERROR

    connection = _open_main_client(args)
    if connection.exit_code is not None:
        return connection.exit_code

    if connection.client is None:
        # Defensive: a connector that returns None instead of raising leaves no
        # classified exit code, and crashing here would hide the real failure.
        print("Connection failed: SSH client was not created.", file=sys.stderr)
        return EXIT_SSH_ERROR
    try:
        return _run_main_action(args, connection.client, stdin_data=stdin_data)
    finally:
        # A close failure is cleanup noise; it must not mask the command's
        # exit code or turn a completed run into an uncaught traceback.
        with suppress(Exception):
            connection.client.close()


if __name__ == "__main__":
    raise SystemExit(main())
