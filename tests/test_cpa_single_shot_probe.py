"""Tests for the one-shot controlled CPA acceptance probe."""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import shlex
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
_PROBE_PATH = ROOT / "scripts" / "cpa_single_shot_probe.py"
_spec = importlib.util.spec_from_file_location("cpa_single_shot_probe", _PROBE_PATH)
if _spec is None or _spec.loader is None:  # pragma: no cover - import plumbing
    raise RuntimeError("cannot load cpa_single_shot_probe module")
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)

# A canary key: the probe must never move it from the host to the command
# string or the local output.
_SECRET = "SECRET-KEY-XYZ-000"


class _FakeChannel:
    def __init__(self, rc: int) -> None:
        self._rc = rc

    def recv_exit_status(self) -> int:
        return self._rc


class _FakeStream:
    def __init__(self, payload: bytes, rc: int) -> None:
        self._payload = payload
        self.channel = _FakeChannel(rc)

    def read(self) -> bytes:
        return self._payload


class _FakeSshClient:
    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.commands: list[str] = []
        self.closed = False

    def exec_command(self, command: str) -> tuple[Any, _FakeStream, _FakeStream]:
        self.commands.append(command)
        rc, out, err = self.handler(command, self)
        return (
            io.BytesIO(),
            _FakeStream(out.encode("utf-8"), rc),
            _FakeStream(err.encode("utf-8"), rc),
        )

    def close(self) -> None:
        self.closed = True


def _decode_payload(command: str) -> tuple[str, list[str]]:
    """Split the one exec call into payload text and the remote argv tail."""

    assert command.startswith("printf %s ")
    rest = command[len("printf %s ") :]
    token, _, tail = rest.partition(" ")
    payload = base64.b64decode(token).decode("utf-8")
    prefix = "python3 -u - "
    assert prefix in tail
    # shlex, not a plain split: a prompt with spaces travels single-quoted.
    return payload, shlex.split(tail.split(prefix, 1)[1])


class CpaSingleShotProbeTests(unittest.TestCase):
    def _run(
        self,
        handler: Any,
        expect_status: int = 200,
        expect_body: str = "OK",
        profile: str = "bwg",
        config_path: str | None = None,
        endpoint: str = "http://127.0.0.1:8318",
    ) -> int:
        rc = probe.run_probe(
            profile=profile,
            model="gpt-6-luna",
            expect_status=expect_status,
            expect_body=expect_body,
            prompt="OK",
            max_tokens=256,
            config_path=config_path,
            endpoint=endpoint,
            journal_unit="cpa-admission",
            show_body=False,
            timeout=30,
            connector=lambda _p: _FakeSshClient(handler),
        )
        # The probe module is loaded via importlib, so run_probe is Any to
        # mypy; narrow the result before returning it as the test's int.
        assert isinstance(rc, int)
        return rc

    def test_matching_probe_is_one_shot_and_never_moves_the_key(self) -> None:
        clients: list[_FakeSshClient] = []

        def _handler(command: str, client: _FakeSshClient) -> tuple[int, str, str]:
            clients.append(client)
            payload, argv = _decode_payload(command)
            # The command travels before the key is ever read: neither the
            # payload nor the argv may carry key material.
            self.assertNotIn(_SECRET, command)
            self.assertNotIn("api-keys[0]", payload.replace('get("api-keys")', ""))
            self.assertEqual(argv[0], "/opt/cliproxyapi/config.yaml")
            self.assertIn("gpt-6-luna", argv)
            result = {
                "model": "gpt-6-luna",
                "status": 200,
                "elapsed_ms": 1000,
                "finish_reason": "stop",
                "body_match": True,
                "waited_ms": 4,
                "journal_line": "lane_admit lane=chatgpt-oauth waited_ms=4",
                "error": "",
            }
            return 0, "PROBE_RESULT " + json.dumps(result), ""

        rc = self._run(_handler)
        self.assertEqual(rc, 0)
        self.assertEqual(len(clients), 1, "one-shot: exactly one exec call")
        self.assertTrue(clients[0].closed)

    def test_status_mismatch_maps_to_exit_3(self) -> None:
        def _handler(_command: str, _client: _FakeSshClient) -> tuple[int, str, str]:
            result = {
                "model": "deepseek-v4.1-flash-1214",
                "status": 404,
                "elapsed_ms": 1,
                "finish_reason": "",
                "body_match": None,
                "waited_ms": None,
                "journal_line": "lane_reject lane=undeclared reason=model_undeclared",
                "error": "",
            }
            return 0, "PROBE_RESULT " + json.dumps(result), ""

        rc = self._run(_handler, expect_status=200)
        self.assertEqual(rc, 3)

    def test_body_expectation_must_match_when_given(self) -> None:
        def _handler(_command: str, _client: _FakeSshClient) -> tuple[int, str, str]:
            result = {
                "model": "gpt-6-luna",
                "status": 200,
                "elapsed_ms": 900,
                "finish_reason": "stop",
                "body_match": False,
                "waited_ms": 5,
                "journal_line": "lane_admit lane=chatgpt-oauth waited_ms=5",
                "error": "",
            }
            return 0, "PROBE_RESULT " + json.dumps(result), ""

        self.assertEqual(self._run(_handler, expect_body="WRONG"), 3)
        self.assertEqual(self._run(_handler, expect_body=""), 0)

    def test_missing_result_line_maps_to_exit_4(self) -> None:
        def _handler(_command: str, _client: _FakeSshClient) -> tuple[int, str, str]:
            return 0, "host printed something unexpected", ""

        self.assertEqual(self._run(_handler), 4)

    def test_aliyun_profile_maps_to_the_cn_config_path(self) -> None:
        seen: dict[str, str] = {}

        def _handler(command: str, _client: _FakeSshClient) -> tuple[int, str, str]:
            _, argv = _decode_payload(command)
            seen["config"] = argv[0]
            result = {"model": "m", "status": 200, "body_match": None}
            return 0, "PROBE_RESULT " + json.dumps(result), ""

        rc = self._run(_handler, expect_body="", profile="aliyun")
        self.assertEqual(rc, 0)
        self.assertEqual(seen["config"], "/opt/cliproxyapi-cn/config.yaml")

    def test_invalid_input_refuses_before_any_connection(self) -> None:
        def _refuse(_profile: str) -> _FakeSshClient:
            raise AssertionError("connector must not run on invalid input")

        def _run(**overrides: Any) -> None:
            base: dict[str, Any] = {
                "profile": "bwg",
                "model": "m",
                "expect_status": 200,
                "expect_body": "",
                "prompt": "OK",
                "max_tokens": 16,
                "config_path": None,
                "endpoint": "http://127.0.0.1:8318",
                "journal_unit": "cpa-admission",
                "show_body": False,
                "timeout": 30,
                "connector": _refuse,
            }
            base.update(overrides)
            probe.run_probe(**base)

        with self.assertRaises(SystemExit):
            _run(endpoint="http://10.0.0.1:8318")
        with self.assertRaises(SystemExit):
            _run(journal_unit="bad unit")

    def test_unknown_profile_without_config_path_refuses(self) -> None:
        def _refuse(_profile: str) -> _FakeSshClient:
            raise AssertionError("connector must not run on unknown profile")

        with self.assertRaises(SystemExit) as ctx:
            probe.run_probe(
                profile="zz",
                model="m",
                expect_status=200,
                expect_body="",
                prompt="OK",
                max_tokens=16,
                config_path=None,
                endpoint="http://127.0.0.1:8318",
                journal_unit="cpa-admission",
                show_body=False,
                timeout=30,
                connector=_refuse,
            )
        self.assertIn("UNKNOWN_PROFILE", str(ctx.exception))

    def test_config_override_outside_known_layouts_refuses(self) -> None:
        def _refuse(_profile: str) -> _FakeSshClient:
            raise AssertionError("connector must not run on invalid config path")

        with self.assertRaises(SystemExit) as ctx:
            probe.run_probe(
                profile="bwg",
                model="m",
                expect_status=200,
                expect_body="",
                prompt="OK",
                max_tokens=16,
                config_path="/etc/evil/config.yaml",
                endpoint="http://127.0.0.1:8318",
                journal_unit="cpa-admission",
                show_body=False,
                timeout=30,
                connector=_refuse,
            )
        self.assertIn("INVALID_CONFIG_PATH", str(ctx.exception))

    def test_omitted_prompt_asks_for_the_echo_when_an_expect_body_is_given(
        self,
    ) -> None:
        # A reasoning model does not copy a bare "OK" prompt reliably: the
        # first v8.1.29 acceptance probe (2026-12-16) answered a full
        # sentence, --expect-body OK failed with exit 3, and the rerun cost a
        # second real upstream request.
        self.assertEqual(probe.resolve_prompt(None, "OK"), "Reply with exactly: OK")
        self.assertEqual(probe.resolve_prompt(None, ""), "OK")
        self.assertEqual(probe.resolve_prompt("custom", "OK"), "custom")
        seen: list[str] = []

        def _handler(command: str, _client: _FakeSshClient) -> tuple[int, str, str]:
            _, argv = _decode_payload(command)
            seen.append(argv[3])
            return (
                0,
                "PROBE_RESULT "
                + json.dumps({"model": "m", "status": 200, "body_match": True}),
                "",
            )

        client = _FakeSshClient(_handler)
        with mock.patch.object(
            probe.cpa_fork_transfer, "connect_profile", lambda _profile: client
        ):
            rc = probe.main(["--profile", "bwg", "--model", "m", "--expect-body", "OK"])
        assert isinstance(rc, int)
        self.assertEqual(rc, 0)
        self.assertEqual(seen, ["Reply with exactly: OK"])
        self.assertTrue(client.closed)

    def test_remote_request_names_a_neutral_user_agent(self) -> None:
        """The host-side request must not reach an upstream as `Python-urllib`.

        CPA forwards the client's User-Agent to openai-compatibility providers
        and admission filters that header only on lane-bearing requests, so a
        lane-less relay model sees whatever the probe sends (upstream #9138:
        a Cloudflare 1010 on the stdlib UA parks the model for every client).
        The payload runs here as it does on the host: a script on stdin.
        """
        seen: dict[str, str | None] = {}

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                seen["user_agent"] = self.headers.get("User-Agent")
                seen["authorization"] = self.headers.get("Authorization")
                reply = json.dumps(
                    {
                        "choices": [
                            {"message": {"content": "pong"}, "finish_reason": "stop"}
                        ]
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

            def log_message(self, *_args: Any) -> None:
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                config_path = Path(tmp) / "config.yaml"
                config_path.write_text(
                    "access:\n  api-keys:\n    - fixture-client-key\n",
                    encoding="utf-8",
                )
                done = subprocess.run(
                    [
                        sys.executable,
                        "-u",
                        "-",
                        str(config_path),
                        f"http://127.0.0.1:{server.server_address[1]}",
                        "fixture-model",
                        "Reply with exactly: pong",
                        "64",
                        "200",
                        "pong",
                        "0",
                        "30",
                        "cpa-admission",
                    ],
                    input=probe._REMOTE_PAYLOAD.encode("utf-8"),
                    capture_output=True,
                    timeout=60,
                    check=False,
                )
        finally:
            server.shutdown()
            server.server_close()
        output = done.stdout.decode("utf-8", "replace")
        self.assertIn(
            "PROBE_RESULT ",
            output,
            done.stderr.decode("utf-8", "replace")[-400:],
        )
        result = json.loads(
            next(
                line for line in output.splitlines() if line.startswith("PROBE_RESULT ")
            ).removeprefix("PROBE_RESULT ")
        )
        self.assertEqual(result["status"], 200)
        self.assertIs(result["body_match"], True)
        self.assertEqual(seen["authorization"], "Bearer fixture-client-key")
        self.assertEqual(seen["user_agent"], "cli-proxy-openai-compat")

    def test_batch_probe_runs_multiple_models_over_one_ssh_session(self) -> None:
        clients: list[_FakeSshClient] = []
        seen_argv: list[list[str]] = []

        def _handler(command: str, client: _FakeSshClient) -> tuple[int, str, str]:
            clients.append(client)
            _, argv = _decode_payload(command)
            seen_argv.append(argv)
            lines = [
                "PROBE_RESULT "
                + json.dumps(
                    {
                        "model": m,
                        "status": 200,
                        "elapsed_ms": 100,
                        "finish_reason": "stop",
                        "body_match": True,
                    }
                )
                for m in ("m-a", "m-b", "m-c")
            ]
            return 0, "\n".join(lines), ""

        with mock.patch.object(
            probe.cpa_fork_transfer,
            "connect_profile",
            lambda _p: _FakeSshClient(_handler),
        ):
            rc = probe.main(
                [
                    "--profile",
                    "aliyun",
                    "--models",
                    "m-a,m-b",
                    "--models",
                    "m-c",
                    "--interval",
                    "0.5",
                    "--expect-body",
                    "PONG",
                ]
            )
        self.assertEqual(rc, 0)
        self.assertEqual(len(clients), 1, "batch mode must reuse one SSH session")
        self.assertTrue(clients[0].closed)
        self.assertEqual(seen_argv[0][2], "m-a")
        self.assertEqual(seen_argv[0][9], "cpa-admission-cn")
        self.assertEqual(seen_argv[0][10], "0.5")
        self.assertEqual(seen_argv[0][11:], ["m-b", "m-c"])

    def test_batch_probe_returns_3_if_any_model_mismatches_and_4_if_incomplete(
        self,
    ) -> None:
        def _partial_fail(
            _command: str, _client: _FakeSshClient
        ) -> tuple[int, str, str]:
            lines = [
                "PROBE_RESULT "
                + json.dumps({"model": "m-a", "status": 200, "body_match": True}),
                "PROBE_RESULT "
                + json.dumps({"model": "m-b", "status": 404, "body_match": False}),
            ]
            return 0, "\n".join(lines), ""

        rc_fail = probe.run_batch_probe(
            profile="aliyun",
            models=["m-a", "m-b"],
            expect_status=200,
            expect_body="",
            prompt="OK",
            max_tokens=64,
            config_path=None,
            endpoint="http://127.0.0.1:8318",
            journal_unit="cpa-admission",
            show_body=False,
            timeout=30,
            interval=0.0,
            connector=lambda _p: _FakeSshClient(_partial_fail),
        )
        self.assertEqual(rc_fail, 3)

        def _missing_one(
            _command: str, _client: _FakeSshClient
        ) -> tuple[int, str, str]:
            return (
                0,
                "PROBE_RESULT "
                + json.dumps({"model": "m-a", "status": 200, "body_match": True}),
                "",
            )

        rc_incomplete = probe.run_batch_probe(
            profile="aliyun",
            models=["m-a", "m-b"],
            expect_status=200,
            expect_body="",
            prompt="OK",
            max_tokens=64,
            config_path=None,
            endpoint="http://127.0.0.1:8318",
            journal_unit="cpa-admission",
            show_body=False,
            timeout=30,
            interval=0.0,
            connector=lambda _p: _FakeSshClient(_missing_one),
        )
        self.assertEqual(rc_incomplete, 4)

    def test_batch_probe_rejects_negative_interval_before_connect(self) -> None:
        def _refuse(_profile: str) -> _FakeSshClient:
            raise AssertionError("connector must not run on negative interval")

        with self.assertRaises(SystemExit) as ctx:
            probe.run_batch_probe(
                profile="bwg",
                models=["m-a", "m-b"],
                expect_status=200,
                expect_body="",
                prompt="OK",
                max_tokens=64,
                config_path=None,
                endpoint="http://127.0.0.1:8318",
                journal_unit="cpa-admission",
                show_body=False,
                timeout=30,
                interval=-1.0,
                connector=_refuse,
            )
        self.assertIn("INVALID_INTERVAL", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
