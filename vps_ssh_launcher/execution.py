"""Remote command submission, concurrent stream draining and bounded capture."""

from __future__ import annotations

import codecs
import logging
import sys
import threading
import time
from contextlib import suppress
from typing import Any, Callable

from .contracts import (
    CaptureResult,
    CMD_TIMEOUT,
    CHANNEL_POLL_INTERVAL,
    CHANNEL_READ_BURST,
    EXIT_OK,
    EXIT_STATUS_DRAIN_GRACE_SECONDS,
    MAX_REMOTE_EXIT_CODE,
    RemoteCommandClient,
)

logger = logging.getLogger("ssh_tool")


def _redact_command_for_log(command: str) -> str:
    return f"<redacted remote command; length={len(command)}>"


def _coerce_timeout(value: Any, *, context: str) -> int:
    """Normalize command timeout seconds; 0 disables command timeout."""
    if isinstance(value, bool):
        raise ValueError(f"{context}: timeout must be an integer >= 0, got {value!r}.")
    if isinstance(value, int):
        timeout = value
    elif isinstance(value, str) and value.strip().isdigit():
        timeout = int(value.strip())
    else:
        raise ValueError(f"{context}: timeout must be an integer >= 0, got {value!r}.")
    if timeout < 0:
        raise ValueError(
            f"{context}: timeout must be an integer >= 0, got {timeout!r}."
        )
    return timeout


def command_timeout_arg(args: Any) -> int:
    raw_timeout = getattr(args, "command_timeout", None)
    if raw_timeout is None:
        return CMD_TIMEOUT
    return _coerce_timeout(raw_timeout, context="Command timeout")


def command_hard_timeout_arg(args: Any) -> int:
    raw_timeout = getattr(args, "command_hard_timeout", None)
    if raw_timeout is None:
        return 0
    return _coerce_timeout(raw_timeout, context="Command hard timeout")


class _DecodedOutput:
    """Decode one remote stream and optionally emit/capture it with a hard cap."""

    def __init__(
        self,
        stream_name: str,
        *,
        writer: Callable[[str], Any] | None,
        capture_limit: int | None,
    ) -> None:
        self._stream_name = stream_name
        self._writer = writer
        self._capture_limit = capture_limit
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._chunks: list[str] = []
        self._captured_chars = 0
        self.truncated = False

    def feed(self, data: bytes) -> None:
        self._emit(self._decoder.decode(data))

    def finish(self) -> None:
        self._emit(self._decoder.decode(b"", final=True))

    def _emit(self, text: str) -> None:
        if not text:
            return
        if self._writer is not None:
            self._writer(text)
        if self._capture_limit == 0:
            return
        if self._capture_limit is None:
            self._chunks.append(text)
            self._captured_chars += len(text)
            return

        remaining = self._capture_limit - self._captured_chars
        if remaining > 0:
            captured = text[:remaining]
            self._chunks.append(captured)
            self._captured_chars += len(captured)
        if len(text) > max(remaining, 0):
            self.truncated = True

    def render(self) -> str:
        text = "".join(self._chunks)
        if not self.truncated or self._capture_limit is None:
            return text
        marker = (
            f"\n[{self._stream_name} truncated at {self._capture_limit} chars; "
            "showing prefix only]\n"
        )
        prefix_limit = max(self._capture_limit - len(marker), 0)
        return (text[:prefix_limit] + marker)[: self._capture_limit]


def _read_available_channel_data(
    channel: Any,
    stdout_output: _DecodedOutput,
    stderr_output: _DecodedOutput,
) -> bool:
    progressed = False
    for _ in range(CHANNEL_READ_BURST):
        if not channel.recv_ready():
            break
        data = channel.recv(32768)
        if not data:
            break
        stdout_output.feed(data)
        progressed = True

    for _ in range(CHANNEL_READ_BURST):
        if not channel.recv_stderr_ready():
            break
        data = channel.recv_stderr(32768)
        if not data:
            break
        stderr_output.feed(data)
        progressed = True

    return progressed


def _channel_eof_state(channel: Any) -> tuple[bool, bool]:
    """Return ``(eof_known, eof_received)`` for one SSH channel.

    ``eof_known`` asks whether the channel exposes a real EOF flag at all;
    ``eof_received`` asks whether EOF (or a close, which implies it) has been
    seen. Paramiko keeps ``Channel.eof_received`` falsy but not a ``bool``
    (the integer ``0``) until EOF arrives, so the two questions cannot be
    collapsed into one truth test.
    """
    if getattr(channel, "closed", False):
        return True, True
    value = getattr(channel, "eof_received", None)
    if callable(value):
        value = value()
    if value is None:
        return False, False
    return True, bool(value)


def _drain_channel(
    channel: Any,
    *,
    command_timeout: int = CMD_TIMEOUT,
    command_hard_timeout: int = 0,
    stdout_writer: Callable[[str], Any] | None = None,
    stderr_writer: Callable[[str], Any] | None = None,
    capture_limit: int | None = None,
    hard_deadline: float | None = None,
    eof_ready: Callable[[], bool] | None = None,
    eof_timeout: float = 0,
) -> tuple[str, str, int, bool, bool]:
    """Read stdout and stderr without deadlocking the SSH channel.

    Uses a two-tier timeout:
    - Idle timeout: resets on every data received.
    - Hard total timeout: optional absolute upper bound regardless of activity.
    """
    stdout_output = _DecodedOutput(
        "stdout", writer=stdout_writer, capture_limit=capture_limit
    )
    stderr_output = _DecodedOutput(
        "stderr", writer=stderr_writer, capture_limit=capture_limit
    )
    idle_deadline: float | None = None
    if command_timeout > 0:
        now = time.monotonic()
        idle_deadline = now + command_timeout
    if command_hard_timeout > 0 and hard_deadline is None:
        hard_deadline = time.monotonic() + command_hard_timeout
    # Once the exit status is in hand, a channel that exposes an EOF flag is
    # given this long without further output before its stream is declared
    # complete. It stays below the idle deadline so a server that never sends
    # EOF resolves here, with a warning, instead of as a misleading timeout.
    eof_grace = EXIT_STATUS_DRAIN_GRACE_SECONDS
    if command_timeout > 0:
        eof_grace = min(eof_grace, command_timeout)
    exit_status_quiet_since: float | None = None

    while True:
        if hard_deadline is not None and time.monotonic() >= hard_deadline:
            raise TimeoutError(
                f"Remote command exceeded hard timeout of {command_hard_timeout}s."
            )
        progressed = _read_available_channel_data(
            channel,
            stdout_output,
            stderr_output,
        )
        if progressed and idle_deadline is not None:
            idle_deadline = time.monotonic() + command_timeout
        if progressed:
            exit_status_quiet_since = None

        # SSH exit-status can precede EOF and the last output packets: OpenSSH
        # sends it as soon as the remote process exits, while most of a large
        # stream may still be in flight. The channel's EOF flag is optional
        # (compatibility doubles may omit it or expose a method); where it
        # exists, exit status alone is never completion, because a false EOF
        # flag at that instant only means the tail has not arrived yet. Any
        # transport exception becomes a controlled command failure.
        try:
            exit_status_ready = channel.exit_status_ready()
            eof_known, eof_received = _channel_eof_state(channel)
            no_pending_output = (
                not channel.recv_ready() and not channel.recv_stderr_ready()
            )
        except Exception as exc:
            raise RuntimeError(
                "SSH channel failed while checking its exit state."
            ) from exc
        if exit_status_ready and no_pending_output:
            if eof_received or not eof_known:
                break
            now = time.monotonic()
            if exit_status_quiet_since is None:
                exit_status_quiet_since = now
            elif now - exit_status_quiet_since >= eof_grace:
                logger.warning(
                    "Remote exit status arrived but the channel reported no EOF "
                    "within %.0fs of its last output; treating the stream as "
                    "complete. A server that does not send EOF causes this; "
                    "otherwise the output above may be incomplete.",
                    eof_grace,
                )
                break
        else:
            exit_status_quiet_since = None

        # Output EOF can arrive before SSH delivers its final exit-status
        # packet. Bound that transport wait without truncating any output.
        if (
            eof_ready is not None
            and eof_ready()
            and no_pending_output
            and not exit_status_ready
        ):
            eof_deadline = time.monotonic() + eof_timeout
            while time.monotonic() < eof_deadline:
                if channel.exit_status_ready() and not (
                    channel.recv_ready() or channel.recv_stderr_ready()
                ):
                    break
                time.sleep(CHANNEL_POLL_INTERVAL)
            else:
                raise TimeoutError(
                    "Remote command output closed without exit status within "
                    f"{eof_timeout:g}s."
                )
            continue

        now = time.monotonic()
        if hard_deadline is not None and now > hard_deadline:
            raise TimeoutError(
                f"Remote command exceeded hard timeout of {command_hard_timeout}s."
            )
        if idle_deadline is not None and now > idle_deadline:
            raise TimeoutError(
                f"Remote command timed out after {command_timeout}s idle."
            )

        if not progressed:
            time.sleep(CHANNEL_POLL_INTERVAL)

    try:
        stdout_output.finish()
        stderr_output.finish()
        # The remote status is authoritative only after the channel has no
        # more output. Waiting for a second EOF signal can hang forever on
        # real Paramiko channels that close before their EOF helper changes.
        exit_code = channel.recv_exit_status()
    except Exception as exc:
        raise RuntimeError("SSH channel failed while reading its final state.") from exc
    return (
        stdout_output.render(),
        stderr_output.render(),
        exit_code,
        stdout_output.truncated,
        stderr_output.truncated,
    )


def execute_remote_capture(
    client: RemoteCommandClient,
    command: str,
    *,
    command_timeout: int = CMD_TIMEOUT,
    command_hard_timeout: int = 0,
    stdout_writer: Callable[[str], Any] | None = None,
    stderr_writer: Callable[[str], Any] | None = None,
    capture_limit: int | None = None,
    stdin_data: bytes | None = None,
) -> CaptureResult:
    """Execute one command, streaming or capturing its output under a hard cap."""
    command_timeout = _coerce_timeout(command_timeout, context="Command timeout")
    command_hard_timeout = _coerce_timeout(
        command_hard_timeout,
        context="Command hard timeout",
    )
    if capture_limit is not None and (
        type(capture_limit) is not int or capture_limit < 0
    ):
        raise ValueError("Capture limit must be an integer >= 0 or None.")
    logger.debug("Running: %s", _redact_command_for_log(command))
    # This tool intentionally executes the explicit command supplied by the user.
    started = time.monotonic()
    hard_deadline = started + command_hard_timeout if command_hard_timeout else None
    submission_limits = [v for v in (command_timeout, command_hard_timeout) if v > 0]
    submission_timeout = min(submission_limits) if submission_limits else None
    stdin, stdout, _stderr = _submit_remote_command(
        client, command, timeout=submission_timeout
    )
    channel = stdout.channel
    stdin_closed = False
    try:
        stdin_send_error: BaseException | None = None
        if stdin_data is not None:
            if command_timeout > 0:
                channel.settimeout(command_timeout)
            view = memoryview(stdin_data)
            try:
                for offset in range(0, len(view), 32768):
                    channel.sendall(view[offset : offset + 32768])
                shutdown_write = getattr(channel, "shutdown_write", None)
                if callable(shutdown_write):
                    shutdown_write()
            except (OSError, EOFError) as exc:
                # The remote command may have exited early and closed stdin;
                # drain stdout/stderr so the real remote diagnostic surfaces
                # instead of masking it behind "Socket is closed".
                stdin_send_error = exc
        with suppress(Exception):
            stdin.close()  # Prevent hangs on commands that read stdin
        stdin_closed = True
        if command_timeout > 0:
            with suppress(Exception):
                channel.settimeout(command_timeout)

        def output_eof() -> bool:
            eof_flag = getattr(channel, "eof_received", None)
            if callable(eof_flag):
                eof_flag = eof_flag()
            return stdin_closed and (
                eof_flag is True or bool(getattr(channel, "closed", False))
            )

        # Drain both streams incrementally to avoid filling one buffer while
        # waiting on the other. This keeps stderr-heavy commands safe.
        out, err, code, stdout_truncated, stderr_truncated = _drain_channel(
            channel,
            command_timeout=command_timeout,
            command_hard_timeout=command_hard_timeout,
            stdout_writer=stdout_writer,
            stderr_writer=stderr_writer,
            capture_limit=capture_limit,
            hard_deadline=hard_deadline,
            eof_ready=output_eof,
            eof_timeout=CHANNEL_POLL_INTERVAL * CHANNEL_READ_BURST,
        )
        if not EXIT_OK <= code <= MAX_REMOTE_EXIT_CODE:
            if stdin_send_error is not None:
                raise stdin_send_error
            raise RuntimeError(f"Remote command returned invalid exit status: {code}.")
        if stdin_send_error is not None and code == EXIT_OK:
            raise stdin_send_error
        return code, out, err, stdout_truncated, stderr_truncated
    finally:
        # Cleanup must neither replace a timeout nor discard a remote result.
        for stream in (stdin, stdout, _stderr):
            with suppress(Exception):
                stream.close()
        # Closing the channel cancels the local wait; the remote process may
        # outlive it, so timed-out commands are never retried by this client.
        with suppress(Exception):
            channel.close()


def _submit_remote_command(
    client: RemoteCommandClient,
    command: str,
    *,
    timeout: float | None,
) -> tuple[Any, Any, Any]:
    # Paramiko's SSHClient passes this bound to both open_session() and the
    # exec acknowledgement. In tests and compatibility clients, it may be a
    # Mock or a small adapter that accepts but ignores the kwarg, so keep an
    # active watchdog too. It cannot close a later command on this connection.
    if timeout is None:
        try:
            return client.exec_command(command, timeout=None)
        except TypeError as exc:
            if "timeout" not in str(exc):
                raise
            return client.exec_command(command)
    expired = threading.Event()
    lock = threading.Lock()
    active = True

    def cancel() -> None:
        with lock:
            if not active:
                return
            expired.set()
        close = getattr(client, "close", None)
        if callable(close):
            with suppress(Exception):
                close()

    timer = threading.Timer(max(0, timeout), cancel)
    timer.daemon = True
    timer.start()
    try:
        try:
            try:
                streams = client.exec_command(command, timeout=timeout)
            except TypeError as exc:
                if "timeout" not in str(exc):
                    raise
                streams = client.exec_command(command)
        except Exception as exc:
            if expired.is_set():
                raise TimeoutError("Remote command submission timed out.") from exc
            raise
    finally:
        timer.cancel()
        with lock:
            active = False
            timed_out = expired.is_set()
    if timed_out:
        for stream in streams:
            with suppress(Exception):
                stream.close()
        raise TimeoutError("Remote command submission timed out.")
    return streams


def exec_remote(
    client: RemoteCommandClient,
    command: str,
    *,
    command_timeout: int = CMD_TIMEOUT,
    command_hard_timeout: int = 0,
) -> tuple[int, str, str]:
    """Execute command and return its complete stdout/stderr for programmatic use."""
    code, out, err, _stdout_truncated, _stderr_truncated = execute_remote_capture(
        client,
        command,
        command_timeout=command_timeout,
        command_hard_timeout=command_hard_timeout,
    )
    return code, out, err


def write_stream(stream: Any, text: str) -> None:
    stream.write(text)
    stream.flush()


def run_command(
    client: RemoteCommandClient,
    command: str,
    *,
    command_timeout: int = CMD_TIMEOUT,
    command_hard_timeout: int = 0,
    stdin_data: bytes | None = None,
) -> int:
    """Execute command, stream output. Returns exit code."""
    code, _out, _err, _stdout_truncated, _stderr_truncated = execute_remote_capture(
        client,
        command,
        command_timeout=command_timeout,
        command_hard_timeout=command_hard_timeout,
        stdout_writer=lambda text: write_stream(sys.stdout, text),
        stderr_writer=lambda text: write_stream(sys.stderr, text),
        capture_limit=0,
        stdin_data=stdin_data,
    )
    logger.debug("Exit code: %d", code)
    return code
