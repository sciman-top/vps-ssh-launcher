"""Remote command submission, stream draining, timeouts and capture caps."""

from __future__ import annotations

import argparse
import io
import threading
import time
import unittest
from collections.abc import Iterator
from contextlib import redirect_stdout
from typing import Any, cast
from unittest import mock

from vps_ssh_launcher import cli as ssh_tool
from vps_ssh_launcher import contracts, execution
from launcher_fakes import (
    BlockingChannel,
    FakeChannel,
    FakeClient,
    FakeFile,
    FakeStdin,
    InvalidEofChannel,
    patch_attr,
)


class ExecutionTests(unittest.TestCase):
    def test_capture_limit_bounds_marker_and_rejects_invalid_limits(self) -> None:
        for limit in (1, 10, 64):
            with self.subTest(limit=limit):
                result = execution.execute_remote_capture(
                    FakeClient(FakeChannel(stdout_chunks=[b"x" * 100])),
                    "true",
                    capture_limit=limit,
                )
                self.assertLessEqual(len(result[1]), limit)
                self.assertTrue(result[3])
        for invalid in (-1, True, 1.5, "10"):
            with self.subTest(invalid=invalid):
                client = mock.Mock()
                with self.assertRaisesRegex(ValueError, "Capture limit"):
                    execution.execute_remote_capture(
                        client, "true", capture_limit=cast(Any, invalid)
                    )
                client.exec_command.assert_not_called()

    def test_exit_status_before_eof_does_not_discard_late_output(self) -> None:
        channel = FakeChannel()
        channel.eof_received = False  # type: ignore[attr-defined]
        client = FakeClient(channel)

        def deliver(_seconds: float) -> None:
            channel._stdout_chunks.append(b"late output\n")
            channel.eof_received = True  # type: ignore[attr-defined]

        with mock.patch.object(execution.time, "sleep", side_effect=deliver):
            self.assertEqual(
                execution.exec_remote(client, "true"), (0, "late output\n", "")
            )

    @staticmethod
    def _exit_status_first_channel(first: bytes) -> FakeChannel:
        """A Paramiko-shaped channel whose exit status is already in hand.

        OpenSSH sends the exit status as soon as the remote process exits, so
        it is ready from the first poll on; ``eof_received`` stays at
        Paramiko's initial integer ``0`` until the tail of the stream and EOF
        arrive.
        """
        channel = FakeChannel(stdout_chunks=[first])
        channel.eof_received = 0  # type: ignore[attr-defined]
        channel.exit_status_ready = lambda: True  # type: ignore[method-assign]
        return channel

    def test_exit_status_before_trailing_output_keeps_draining_until_eof(self) -> None:
        channel = self._exit_status_first_channel(b"first\n")
        waves = iter([[b"middle\n"], [b"tail\n"], []])

        def deliver(_seconds: float) -> None:
            wave = next(waves)
            if wave:
                channel._stdout_chunks.extend(wave)
            else:
                channel.eof_received = True  # type: ignore[attr-defined]

        with mock.patch.object(execution.time, "sleep", side_effect=deliver):
            self.assertEqual(
                execution.exec_remote(FakeClient(channel), "true"),
                (0, "first\nmiddle\ntail\n", ""),
            )

    def test_exit_status_grace_restarts_while_output_keeps_arriving(self) -> None:
        channel = self._exit_status_first_channel(b"w1\n")
        # One wave per fake second for longer than the grace period: every
        # wave restarts the quiet timer, so the stream is never cut.
        waves: Iterator[list[bytes]] = iter([[b"w2\n"]] * 12 + [[]])
        clock = [0.0]

        def deliver(_seconds: float) -> None:
            clock[0] += 1.0
            wave = next(waves)
            if wave:
                channel._stdout_chunks.extend(wave)
            else:
                channel.eof_received = True  # type: ignore[attr-defined]

        with (
            mock.patch.object(execution.time, "sleep", side_effect=deliver),
            mock.patch.object(
                execution.time, "monotonic", side_effect=lambda: clock[0]
            ),
            self.assertNoLogs("ssh_tool", level="WARNING"),
        ):
            self.assertEqual(
                execution.exec_remote(FakeClient(channel), "true"),
                (0, "w1\n" + "w2\n" * 12, ""),
            )

    def test_exit_status_without_eof_ends_after_bounded_grace_and_warns(self) -> None:
        channel = self._exit_status_first_channel(b"done\n")
        clock = [0.0]

        def advance(_seconds: float) -> None:
            clock[0] += 1.0

        grace = contracts.EXIT_STATUS_DRAIN_GRACE_SECONDS
        with (
            mock.patch.object(execution.time, "sleep", side_effect=advance),
            mock.patch.object(
                execution.time, "monotonic", side_effect=lambda: clock[0]
            ),
            self.assertLogs("ssh_tool", level="WARNING") as captured,
        ):
            self.assertEqual(
                execution.exec_remote(FakeClient(channel), "true"),
                (0, "done\n", ""),
            )
        self.assertEqual(clock[0], grace)
        self.assertTrue(any("reported no EOF" in line for line in captured.output))

    def test_exit_status_grace_stays_inside_the_idle_timeout(self) -> None:
        channel = self._exit_status_first_channel(b"done\n")
        clock = [0.0]

        def advance(_seconds: float) -> None:
            clock[0] += 1.0

        with (
            mock.patch.object(execution.time, "sleep", side_effect=advance),
            mock.patch.object(
                execution.time, "monotonic", side_effect=lambda: clock[0]
            ),
            self.assertLogs("ssh_tool", level="WARNING") as captured,
        ):
            # Resolves as a complete stream with a warning at the idle bound,
            # not as a misleading idle TimeoutError.
            self.assertEqual(
                execution.exec_remote(FakeClient(channel), "true", command_timeout=3),
                (0, "done\n", ""),
            )
        self.assertEqual(clock[0], 3)
        self.assertTrue(any("within 3s" in line for line in captured.output))

    def test_trailing_stderr_after_exit_status_is_kept_too(self) -> None:
        channel = self._exit_status_first_channel(b"out\n")
        waves: Iterator[tuple[list[bytes], list[bytes]]] = iter(
            [([], [b"err\n"]), ([], [])]
        )

        def deliver(_seconds: float) -> None:
            out_wave, err_wave = next(waves)
            channel._stdout_chunks.extend(out_wave)
            channel._stderr_chunks.extend(err_wave)
            if not out_wave and not err_wave:
                channel.eof_received = True  # type: ignore[attr-defined]

        with mock.patch.object(execution.time, "sleep", side_effect=deliver):
            self.assertEqual(
                execution.exec_remote(FakeClient(channel), "true"),
                (0, "out\n", "err\n"),
            )

    def test_channel_protocol_errors_have_a_stable_failure_boundary(self) -> None:
        channel = InvalidEofChannel(stdout_chunks=[b"ok\n"], exit_status=0)
        with self.assertRaisesRegex(RuntimeError, "exit state"):
            execution.exec_remote(FakeClient(channel), "true")
        self.assertTrue(channel.closed)

    def test_bool_eof_receipt_is_not_treated_as_a_callable(self) -> None:
        channel = FakeChannel(stdout_chunks=[b"ok\n"], exit_status=0)
        channel.eof_received = True  # type: ignore[attr-defined]
        self.assertEqual(
            execution.exec_remote(FakeClient(channel), "true"), (0, "ok\n", "")
        )

    def test_closed_channel_supplies_eof_even_without_booleof_flag(self) -> None:
        channel = FakeChannel(stdout_chunks=[b"ok\n"], exit_status=0)
        channel.eof_received = None  # type: ignore[attr-defined]
        channel.closed = True
        self.assertEqual(
            execution.exec_remote(FakeClient(channel), "true"), (0, "ok\n", "")
        )

    def test_large_output_is_fully_captured_after_exit_status(self) -> None:
        payload = b"raw-block\n" * 5000
        chunks = [payload[i : i + 32768] for i in range(0, len(payload), 32768)]
        code, output, error, out_truncated, err_truncated = (
            execution.execute_remote_capture(
                FakeClient(FakeChannel(stdout_chunks=chunks)),
                "large-output",
                capture_limit=None,
            )
        )
        self.assertEqual(code, 0)
        self.assertEqual(output.encode("utf-8"), payload)
        self.assertEqual(error, "")
        self.assertFalse(out_truncated)
        self.assertFalse(err_truncated)

    def test_eof_without_exit_status_times_out_explicitly(self) -> None:
        channel = FakeChannel(stdout_chunks=[], exit_status=0)
        channel.eof_received = True  # type: ignore[attr-defined]
        channel.exit_status_ready = lambda: False  # type: ignore[method-assign]
        with self.assertRaisesRegex(TimeoutError, "without exit status"):
            execution.exec_remote(FakeClient(channel), "true")
        self.assertTrue(channel.closed)

    def test_cleanup_failure_preserves_command_result_and_timeout(self) -> None:
        for fails in (False, True):
            with self.subTest(timeout=fails):
                channel = FakeChannel()
                stdout = FakeFile(channel)
                stderr = FakeFile(channel)
                client = mock.Mock()
                client.exec_command.return_value = (FakeStdin(), stdout, stderr)
                with (
                    mock.patch.object(
                        stdout, "close", side_effect=OSError("close failed")
                    ),
                    mock.patch.object(
                        execution,
                        "_drain_channel",
                        side_effect=TimeoutError("original timeout") if fails else None,
                        return_value=("", "", 7, False, False),
                    ),
                ):
                    if fails:
                        with self.assertRaisesRegex(TimeoutError, "original timeout"):
                            execution.exec_remote(client, "true")
                    else:
                        self.assertEqual(
                            execution.exec_remote(client, "true"), (7, "", "")
                        )
                self.assertTrue(stderr.closed)
                self.assertTrue(channel.closed)

    def test_submission_timeout_closes_client_for_open_and_exec_waits(self) -> None:
        for stage in ("channel open", "exec acknowledgement"):
            with self.subTest(stage=stage):
                release = threading.Event()
                client = mock.Mock()

                # Bind the loop variables as defaults: the closure is invoked
                # within the same iteration today, but the pattern is a trap
                # (B023) if the call ever moves out of the loop body.
                def stalled(
                    command: str,
                    stage: str = stage,
                    release: threading.Event = release,
                ) -> Any:
                    if not release.wait(2):
                        raise AssertionError("watchdog failed to close client")
                    raise RuntimeError(stage + " closed")

                client.exec_command.side_effect = stalled
                client.close.side_effect = release.set
                started = time.monotonic()
                with self.assertRaisesRegex(TimeoutError, "submission timed out"):
                    execution._submit_remote_command(client, "true", timeout=0.03)
                self.assertLess(time.monotonic() - started, 1)
                client.close.assert_called_once()

    def test_submission_success_cancels_watchdog(self) -> None:
        client = FakeClient(FakeChannel())
        timer = mock.Mock()
        with mock.patch.object(
            execution.threading, "Timer", return_value=timer
        ) as factory:
            execution._submit_remote_command(client, "true", timeout=1)
            # Even a callback already scheduled at cancellation must do nothing.
            factory.call_args.args[1]()
        timer.cancel.assert_called_once()
        self.assertFalse(client.closed)

    def test_submission_passes_native_timeout_when_supported(self) -> None:
        client = mock.Mock()
        client.exec_command.return_value = (object(), object(), object())
        execution._submit_remote_command(client, "true", timeout=1.25)
        client.exec_command.assert_called_once_with("true", timeout=1.25)

    def test_submission_falls_back_only_for_missing_timeout_kwarg(self) -> None:
        client = mock.Mock()

        def old_client(command: str) -> Any:
            raise TypeError("unexpected keyword argument timeout")

        with mock.patch.object(client, "exec_command", side_effect=old_client):
            client.close = mock.Mock()
            with mock.patch.object(execution.threading, "Timer") as timer:
                timer.return_value = mock.Mock()
                with self.assertRaisesRegex(TypeError, "timeout"):
                    execution._submit_remote_command(client, "true", timeout=1)

    def test_hard_deadline_includes_submission_and_closes_streams(self) -> None:
        channel = FakeChannel(stdout_chunks=[b"too late"])
        client = FakeClient(channel)
        now = [0.0]
        original = client.exec_command

        def delayed(command: str) -> Any:
            now[0] = 5.0
            return original(command)

        with (
            mock.patch.object(client, "exec_command", side_effect=delayed),
            mock.patch.object(execution.time, "monotonic", side_effect=lambda: now[0]),
        ):
            with self.assertRaisesRegex(TimeoutError, "hard timeout of 3s"):
                execution.exec_remote(client, "true", command_hard_timeout=3)
        self.assertTrue(channel.closed)

    def test_exec_remote_reads_both_streams(self) -> None:
        channel = FakeChannel(
            stdout_chunks=[b"hello ", b"world\n"],
            stderr_chunks=[b"warn\n"],
            exit_status=7,
        )
        client = FakeClient(channel)

        code, out, err = execution.exec_remote(client, "echo test")

        self.assertEqual(code, 7)
        self.assertEqual(out, "hello world\n")
        self.assertEqual(err, "warn\n")
        self.assertFalse(client.closed)

    def test_exec_remote_uses_custom_command_timeout(self) -> None:
        channel = FakeChannel(stdout_chunks=[b"ok\n"], exit_status=0)
        client = FakeClient(channel)

        code, out, err = execution.exec_remote(
            client,
            "echo ok",
            command_timeout=120,
        )

        self.assertEqual(code, 0)
        self.assertEqual(out, "ok\n")
        self.assertEqual(err, "")
        self.assertEqual(channel.timeout, 120)

    def test_exec_remote_allows_disabling_command_timeout(self) -> None:
        channel = FakeChannel(stdout_chunks=[b"ok\n"], exit_status=0)
        client = FakeClient(channel)

        code, out, err = execution.exec_remote(
            client,
            "echo ok",
            command_timeout=0,
        )

        self.assertEqual(code, 0)
        self.assertEqual(out, "ok\n")
        self.assertEqual(err, "")
        self.assertIsNone(channel.timeout)

    def test_exec_remote_enforces_explicit_hard_timeout(self) -> None:
        channel = BlockingChannel()
        client = FakeClient(channel)
        monotonic_values = iter([0.0, 0.0, 1.0, 2.0, 4.0])

        with patch_attr(
            execution.time,
            "monotonic",
            side_effect=lambda: next(monotonic_values),
        ):
            with patch_attr(execution.time, "sleep", return_value=None):
                with self.assertRaisesRegex(TimeoutError, "hard timeout of 3s"):
                    execution.exec_remote(
                        client,
                        "sleep 10",
                        command_timeout=0,
                        command_hard_timeout=3,
                    )

        self.assertTrue(channel.closed)

    def test_remote_completion_requires_confirmed_exit_status(self) -> None:
        channel = BlockingChannel()
        channel.exit_status_ready = lambda: True  # type: ignore[method-assign]
        channel.recv_exit_status = lambda: (_ for _ in ()).throw(  # type: ignore[method-assign]
            RuntimeError("missing confirmation")
        )
        with self.assertRaisesRegex(RuntimeError, "final state"):
            execution.exec_remote(FakeClient(channel), "true")

    def test_exec_remote_closes_channel_after_success(self) -> None:
        channel = FakeChannel(stdout_chunks=[b"ok\n"], exit_status=0)
        client = FakeClient(channel)

        execution.exec_remote(client, "echo ok")

        self.assertTrue(channel.closed)

    def test_exec_remote_rejects_negative_command_timeout(self) -> None:
        channel = FakeChannel(stdout_chunks=[b"ok\n"], exit_status=0)
        client = FakeClient(channel)

        with self.assertRaisesRegex(ValueError, "timeout"):
            execution.exec_remote(client, "echo ok", command_timeout=-1)

    def test_exec_remote_rejects_invalid_exit_status(self) -> None:
        channel = FakeChannel(stdout_chunks=[b"done\n"], exit_status=-1)
        client = FakeClient(channel)

        with self.assertRaisesRegex(RuntimeError, "invalid exit status"):
            execution.exec_remote(client, "printf done")

    def test_exec_remote_closes_stream_handles(self) -> None:
        channel = FakeChannel(stdout_chunks=[b"ok\n"], stderr_chunks=[], exit_status=0)
        stdin = FakeStdin()
        stdout = FakeFile(channel)
        stderr = FakeFile(channel)

        class FakeHandleClient:
            def exec_command(
                self, command: str, *, timeout: float | None = None
            ) -> tuple[FakeStdin, FakeFile, FakeFile]:
                return stdin, stdout, stderr

        client = FakeHandleClient()

        code, out, err = execution.exec_remote(client, "echo ok")

        self.assertEqual(code, 0)
        self.assertEqual(out, "ok\n")
        self.assertEqual(err, "")
        self.assertTrue(stdout.closed)
        self.assertTrue(stderr.closed)

    def test_exec_remote_never_logs_remote_command_text(self) -> None:
        channel = FakeChannel(stdout_chunks=[b"ok\n"], stderr_chunks=[], exit_status=0)
        client = FakeClient(channel)

        with self.assertLogs("ssh_tool", level="DEBUG") as captured:
            code, out, err = execution.exec_remote(client, "printf harmless-value")

        self.assertEqual(code, 0)
        self.assertEqual(out, "ok\n")
        self.assertEqual(err, "")
        self.assertTrue(
            any("<redacted remote command; length=" in line for line in captured.output)
        )
        self.assertFalse(any("harmless-value" in line for line in captured.output))

    def test_exec_remote_preserves_utf8_split_across_channel_chunks(self) -> None:
        channel = FakeChannel(
            stdout_chunks=[bytes.fromhex("e2"), bytes.fromhex("82ac")],
            stderr_chunks=[],
            exit_status=0,
        )

        code, out, err = execution.exec_remote(FakeClient(channel), "printf euro")

        self.assertEqual((code, out, err), (0, "€", ""))

    def test_run_command_streams_output_before_remote_exit_is_observed(self) -> None:
        channel = FakeChannel(
            stdout_chunks=[b"partial\n"],
            stderr_chunks=[],
            exit_status=0,
        )
        stdout = io.StringIO()
        output_seen_at_exit_check: list[bool] = []
        original_exit_status_ready = channel.exit_status_ready

        def observed_exit_status_ready() -> bool:
            output_seen_at_exit_check.append(bool(stdout.getvalue()))
            return original_exit_status_ready()

        cast(Any, channel).exit_status_ready = observed_exit_status_ready
        with redirect_stdout(stdout):
            code = execution.run_command(FakeClient(channel), "demo")

        self.assertEqual(code, 0)
        self.assertTrue(any(output_seen_at_exit_check))
        self.assertEqual(stdout.getvalue(), "partial\n")

    def test_execute_remote_caps_captured_output_while_draining_stream(self) -> None:
        limit = contracts.RUN_ALL_OUTPUT_LIMIT
        channel = FakeChannel(
            stdout_chunks=[b"x" * (limit + 100)],
            stderr_chunks=[],
            exit_status=0,
        )

        code, out, err, stdout_truncated, stderr_truncated = (
            execution.execute_remote_capture(
                FakeClient(channel),
                "large-output",
                capture_limit=limit,
            )
        )

        self.assertEqual(code, 0)
        self.assertEqual(len(out), limit)
        self.assertIn("stdout truncated", out)
        self.assertEqual(err, "")
        self.assertTrue(stdout_truncated)
        self.assertFalse(stderr_truncated)

    def test_command_hard_timeout_arg_contract(self) -> None:
        parser = ssh_tool.build_parser()
        args = parser.parse_args(
            [
                "run",
                "--command",
                "uptime",
                "--command-hard-timeout",
                "90",
            ]
        )
        self.assertEqual(args.command_hard_timeout, 90)

        # Unset means disabled (0), and negative values are rejected.
        self.assertEqual(
            execution.command_hard_timeout_arg(
                argparse.Namespace(command_hard_timeout=None)
            ),
            0,
        )
        with self.assertRaisesRegex(ValueError, "hard timeout"):
            execution.command_hard_timeout_arg(
                argparse.Namespace(command_hard_timeout=-1)
            )

    def test_execute_remote_capture_streams_stdin_data_and_shuts_down_write(
        self,
    ) -> None:
        class StdinChannel(FakeChannel):
            def __init__(self) -> None:
                super().__init__(stdout_chunks=[b"streamed\n"], exit_status=0)
                self.sent = bytearray()
                self.write_shut_down = False

            def sendall(self, data: bytes | memoryview) -> None:
                self.sent.extend(data)

            def shutdown_write(self) -> None:
                self.write_shut_down = True

        channel = StdinChannel()
        client = FakeClient(channel)
        payload = b"x" * 70000
        code, out, err, _, _ = execution.execute_remote_capture(
            client,
            "gzip -dc | bash",
            stdin_data=payload,
        )
        self.assertEqual(code, 0)
        self.assertEqual(out, "streamed\n")
        self.assertEqual(err, "")
        self.assertEqual(bytes(channel.sent), payload)
        self.assertTrue(channel.write_shut_down)

    def test_cli_stdin_file_argument_rejects_all_flag(self) -> None:
        parser = ssh_tool.build_parser()
        args = parser.parse_args(
            ["run", "--command", "bash", "--stdin-file", "payload.gz"]
        )
        self.assertEqual(args.stdin_file, "payload.gz")
        with mock.patch(
            "sys.argv",
            [
                "ssh_tool",
                "run",
                "--all",
                "--command",
                "bash",
                "--stdin-file",
                "payload.gz",
            ],
        ):
            self.assertEqual(ssh_tool.main(), 2)

    def test_stdin_send_socket_closed_still_drains_remote_error(self) -> None:
        channel = FakeChannel(
            stdout_chunks=[b"REFUSE admission_pin_transition_pending\n"],
            exit_status=1,
        )

        def fail_sendall(_chunk: Any) -> None:
            raise OSError("Socket is closed")

        channel.sendall = fail_sendall  # type: ignore[attr-defined]
        code, out, err, _out_trunc, _err_trunc = execution.execute_remote_capture(
            FakeClient(channel),
            "bash",
            stdin_data=b"payload" * 10000,
        )
        self.assertEqual(code, 1)
        self.assertIn("REFUSE admission_pin_transition_pending", out)
        self.assertEqual(err, "")


if __name__ == "__main__":
    unittest.main()
