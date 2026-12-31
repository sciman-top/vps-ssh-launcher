from __future__ import annotations

import errno
import json
import os
import tempfile
import http.client
import hashlib
import logging
import queue
import re
import runpy
import shutil
import socket
import socketserver
import struct
import threading
import time
import pytest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Iterator, cast

from cpa_catalog_expectations import (
    ADMISSION_MODEL_LANES,
    WORKBUDDY_PLUGIN_ADMISSION_MODELS,
    WORKBUDDY_PLUGIN_MODELS,
)
from script_validation_support import server_thread


ROUTE_MANIFEST_PATH = (
    Path(__file__).parents[1] / "scripts" / "remote" / "cpa_provider_routes.json"
)


def test_workbuddy_plugin_routes_match_realm_pins() -> None:
    manifest = json.loads(ROUTE_MANIFEST_PATH.read_text(encoding="utf-8"))
    upstream_pins = {
        route["realm"]: route["models"]
        for route in manifest["plugin_routes"]
        if str(route.get("provider", "")).startswith("workbuddy")
    }
    assert upstream_pins == WORKBUDDY_PLUGIN_MODELS
    admission = json.loads(
        ROUTE_MANIFEST_PATH.with_name("cpa-admission.json").read_text(encoding="utf-8")
    )
    lane_by_realm = {
        route["realm"]: route["admission_lane"]
        for route in manifest["plugin_routes"]
        if str(route.get("provider", "")).startswith("workbuddy")
    }
    admission_by_realm = {
        route["realm"]: [
            next(
                lane["models"]
                for lane in admission["lanes"]
                if lane["name"] == route["admission_lane"]
            )
        ]
        for route in manifest["plugin_routes"]
        if str(route.get("provider", "")).startswith("workbuddy")
    }
    assert set(lane_by_realm) == set(WORKBUDDY_PLUGIN_ADMISSION_MODELS)
    assert {
        realm: values[0] for realm, values in admission_by_realm.items()
    } == WORKBUDDY_PLUGIN_ADMISSION_MODELS


MODULE = runpy.run_path(
    str(Path(__file__).parents[1] / "scripts" / "remote" / "cpa-admission.py")
)


def _ephemeral_upstream(handler: type[BaseHTTPRequestHandler]) -> ThreadingHTTPServer:
    """Loopback upstream for a test, with bounded shutdown.

    ``daemon_threads=True`` releases the worker threads promptly, and
    ``block_on_close=False`` stops ``server_close()`` from joining them. Without
    both flags a worker still parked on a client socket keeps the interpreter
    alive after the pytest summary: measured 2026-11-08 on Windows, the suite
    printed "303 passed" and then had to be killed. The suite must exit on its
    own, and a teardown hang must never be mistaken for a product failure.
    """
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    server.block_on_close = False
    return server


LaneState = cast(Any, MODULE["LaneState"])
AdmissionProxy = cast(Any, MODULE["AdmissionProxy"])
AdmissionServer = cast(Any, MODULE["Server"])
is_capacity_response = cast(Any, MODULE["is_capacity_response"])
capacity_scope = cast(Any, MODULE["capacity_scope"])
load_config = cast(Any, MODULE["load_config"])
parse_retry_after = cast(Any, MODULE["parse_retry_after"])
requested_lane = cast(Any, MODULE["requested_lane"])
requested_model = cast(Any, MODULE["requested_model"])
requested_stream = cast(Any, MODULE["requested_stream"])
StreamErrorProbe = cast(Any, MODULE["StreamErrorProbe"])
workbuddy_6004_retry_after = cast(Any, MODULE["workbuddy_6004_retry_after"])
codex_overload_retry_after = cast(Any, MODULE["codex_overload_retry_after"])
completed_response_text_state = cast(Any, MODULE["completed_response_text_state"])
read_sse_upstream = cast(Any, MODULE["_read_sse_upstream"])
antigravity_risk_signal = cast(Any, MODULE["antigravity_risk_signal"])
oauth_risk_signal = cast(Any, MODULE["oauth_risk_signal"])
shared_route_model_lanes = cast(Any, MODULE["_shared_route_model_lanes"])
declared_route_models = cast(Any, MODULE["_declared_route_models"])
request_body_memory_limit = cast(
    int, MODULE["ADMISSION_REQUEST_BODY_MEMORY_LIMIT_BYTES"]
)
start_request_guard_broker = cast(Any, MODULE["start_request_guard_broker"])
_read_exact = cast(Any, MODULE["_read_exact"])


@pytest.mark.skipif(os.name == "nt", reason="process marker is a POSIX runtime API")
def test_old_direct_process_keeps_legacy_drain_guard(
    monkeypatch: Any, tmp_path: Path
) -> None:
    monkeypatch.delenv("VPS_SSH_LAUNCHER_ADMISSION_PROCESS_MARKER", raising=False)
    proxy = AdmissionProxy(config(), traffic_lock_path=tmp_path / "requests.lock")
    with proxy.request_guard() as admitted:
        assert admitted
    fcntl = pytest.importorskip("fcntl")
    with (tmp_path / "requests.lock").open("a") as exclusive:
        fcntl.flock(exclusive, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with proxy.request_guard() as admitted:
            assert not admitted


@pytest.mark.skipif(os.name == "nt", reason="process marker is a POSIX runtime API")
def test_launcher_generation_without_broker_fails_closed(
    monkeypatch: Any, tmp_path: Path
) -> None:
    monkeypatch.setenv(
        "VPS_SSH_LAUNCHER_ADMISSION_PROCESS_MARKER", str(tmp_path / "process")
    )
    proxy = AdmissionProxy(config(), traffic_lock_path=tmp_path / "requests.lock")
    with proxy.request_guard() as admitted:
        assert not admitted


def test_request_guard_uses_opened_broker_client(
    monkeypatch: Any, tmp_path: Path, caplog: Any
) -> None:
    monkeypatch.setenv(
        "VPS_SSH_LAUNCHER_ADMISSION_PROCESS_MARKER", str(tmp_path / "process")
    )
    refused = errno.ENOENT

    def acquire_refused(self: Any) -> None:
        self.last_error = refused

    monkeypatch.setattr(MODULE["RequestGuardBroker"], "acquire", acquire_refused)
    proxy = AdmissionProxy(config(), traffic_lock_path=tmp_path / "requests.lock")
    assert proxy.request_guard_broker is not None
    proxy.request_guard_broker._guard_fd = 9
    with caplog.at_level("ERROR"):
        with proxy.request_guard() as admitted:
            assert not admitted
    assert "request_guard_refused" in caplog.text


def test_proxy_wiring_holds_request_guard_around_every_turn() -> None:
    """The lock only protects production if the handler wiring routes every
    non-healthz request through request_guard and refuses held requests with
    503 maintenance_in_progress; the primitive test above proves neither. A
    regression here would silently re-introduce mid-update image replacement
    while every test stays green."""
    source = (Path(__file__).parents[1] / "scripts/remote/cpa-admission.py").read_text(
        encoding="utf-8"
    )
    trace = source.index("self._start_request_trace()")
    healthz = source.index('"/healthz"', trace)
    guard = source.index("with proxy.request_guard() as admitted:", trace)
    refusal = source.index("maintenance_in_progress", guard)
    unlocked_call = source.index("self._proxy_unlocked()", refusal)
    unlocked_def = source.index("def _proxy_unlocked", unlocked_call)
    # /healthz bypasses the guard; everything else enters it before any body
    # work, is refused with 503 while the updater holds the exclusive side,
    # and only the unlocked body runs inside the guard.
    assert trace < healthz < guard < refusal < unlocked_call < unlocked_def
    assert "close_connection = True" in source[guard:unlocked_call]


def risk_state_path(tmp_path: Path) -> Path:
    path = tmp_path / "antigravity-risk.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "not_before": 0,
                "hold_reason": None,
            }
        ),
        encoding="utf-8",
    )
    return path


@pytest.mark.skipif(os.name == "nt", reason="inherited descriptor is POSIX")
def test_admission_child_consumes_inherited_guard_socket() -> None:
    parent_socket, child_socket = socket.socketpair()
    parent_socket.settimeout(2)
    child = os.fork()  # type: ignore[attr-defined]
    if child == 0:
        parent_socket.close()
        os.write(child_socket.fileno(), b"C" + b"0" * 15)
        assert _read_exact(child_socket, 6) == b"\0" * 6
        os._exit(0)
    child_socket.close()
    try:
        assert _read_exact(parent_socket, 16) == b"C" + b"0" * 15
        parent_socket.sendall(b"\0" * 6)
        _, status = os.waitpid(child, 0)
        assert os.waitstatus_to_exitcode(status) == 0
    finally:
        parent_socket.close()
        try:
            os.kill(child, 9)
        except ProcessLookupError:
            pass


def test_reviewed_launcher_generation_keeps_both_legacy_and_broker_paths() -> None:
    """Deploying the new source directly would fail closed on every request.

    The old systemd unit starts this source without a marker, so it must
    still drain through a per-request lock. The new launcher supplies both a
    marker and an inherited descriptor; that branch must require the exact
    descriptor and broker identity rather than returning home or failing open.
    """
    source = (Path(__file__).parents[1] / "scripts/remote/cpa-admission.py").read_text(
        encoding="utf-8"
    )
    assert "if not marker:\n            import fcntl" in source
    assert "_bridge_fd: int | None = None" in source
    assert "_guard_fd: int | None = None" in source
    assert "_guard_fd == _bridge_fd" in source
    assert "_read_launcher_receipt" in source
    assert "_receive_guard_lease" in source
    assert "*reviewed_args[6:]" in source
    assert "peer_start != guard_start" in source


@pytest.mark.parametrize("lane_name", ["antigravity-oauth", "claude-oauth"])
def test_antigravity_waits_full_backoff_and_preserves_long_wait_across_restart(
    lane_name: str,
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    clock = [100.0]
    wall = [2000000000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "time", lambda: wall[0])
    loaded = dict(lane(claude_lane_config(), lane_name))
    loaded["queue_timeout_seconds"] = 0.01
    path = risk_state_path(tmp_path)
    state = LaneState(loaded, path)
    state.release(state.acquire(), capacity_error=True, retry_after=None)
    clock[0] += 11
    wall[0] += 11
    assert not state.acquire().admitted  # no ten-second early probe
    clock[0] += 50
    wall[0] += 50
    probe = state.acquire()
    assert probe.admitted and probe.probe
    state.release(probe, capacity_error=True, retry_after=100000)
    assert state.snapshot()["server_retry_after_remaining"] == 100000
    clock[0] += 86401
    wall[0] += 86401
    restarted = LaneState(loaded, path)
    assert not restarted.acquire().admitted
    assert restarted.snapshot()["server_retry_after_remaining"] == 13599
    clock[0] += 13600
    wall[0] += 13600
    resumed = restarted.acquire()
    assert resumed.admitted
    restarted.release(resumed, capacity_error=False, retry_after=None)
    assert json.loads(path.read_text())["not_before"] == 0


@pytest.mark.parametrize("lane_name", ["antigravity-oauth", "claude-oauth"])
def test_antigravity_manual_hold_survives_restart_and_stale_success(
    lane_name: str,
    tmp_path: Path,
) -> None:
    loaded = lane(claude_lane_config(), lane_name)
    path = risk_state_path(tmp_path)
    state = LaneState(loaded, path)
    rejected, outstanding = state.acquire(), state.acquire()
    state.release(
        rejected,
        capacity_error=False,
        retry_after=None,
        successful=False,
        hold_reason="authentication_required",
    )
    state.release(outstanding, capacity_error=False, retry_after=None)
    assert not state.acquire().admitted
    restarted = LaneState(loaded, path)
    assert restarted.acquire().reason == "operator_review_required"
    assert restarted.snapshot()["hold_reason"] == "authentication_required"
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        LaneState(loaded, path)
    path.unlink()
    with pytest.raises(FileNotFoundError):
        LaneState(loaded, path)
    path.mkdir()
    with pytest.raises(ValueError, match="regular file"):
        LaneState(loaded, path)


@pytest.mark.parametrize("lane_name", ["antigravity-oauth", "claude-oauth"])
def test_antigravity_state_write_failure_stops_admission(
    lane_name: str,
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    path = risk_state_path(tmp_path)
    state = LaneState(lane(claude_lane_config(), lane_name), path)
    outstanding = state.acquire()
    assert json.loads(path.read_text())["hold_reason"] == "unverified_request"

    def fail_replace(*args: Any) -> None:
        raise OSError("fixture: storage unavailable")

    monkeypatch.setattr(MODULE["os"], "replace", fail_replace)
    state.release(outstanding, capacity_error=True, retry_after=3600)
    assert state.acquire().reason == "operator_review_required"
    failed = state.snapshot()
    assert failed["state_write_failed"]
    assert failed["hold_reason"] == "state_write_failed"
    assert failed["cooldown_active"]
    assert state._state_recovery_phase == "recovery"

    monkeypatch.undo()
    assert state.recover_state()
    assert not state.snapshot()["state_write_failed"]
    # Persisting after an interrupted transaction does not prove account
    # recovery. Retain the operator-review hold and the original cooldown.
    assert state.snapshot()["hold_reason"] == "state_write_failed"
    assert state.acquire().reason == "operator_review_required"


def test_state_temp_files_use_unique_exclusive_names(
    tmp_path: Path, monkeypatch: Any
) -> None:
    path = risk_state_path(tmp_path)
    state = LaneState(lane(claude_lane_config(), "claude-oauth"), path)
    opened: list[str] = []
    real_open = MODULE["os"].open

    def observed_open(name: Any, flags: int, mode: int = 0o777) -> int:
        opened.append(str(name))
        if str(name).endswith(".tmp"):
            assert flags & MODULE["os"].O_EXCL
        return int(real_open(name, flags, mode))

    monkeypatch.setattr(MODULE["os"], "open", observed_open)
    outstanding = state.acquire()
    state.release(outstanding, capacity_error=False, retry_after=None)
    state_files = [name for name in opened if Path(name).name.startswith(".")]
    assert state_files
    assert len(set(state_files)) == len(state_files)
    assert all(name.endswith(".tmp") for name in state_files)


def test_state_hold_recovers_only_after_durable_write(
    tmp_path: Path, monkeypatch: Any
) -> None:
    path = risk_state_path(tmp_path)
    state = LaneState(lane(claude_lane_config(), "claude-oauth"), path)
    outstanding = state.acquire()

    def fail_replace(*args: Any) -> None:
        raise OSError("fixture: storage unavailable")

    monkeypatch.setattr(MODULE["os"], "replace", fail_replace)
    state.release(outstanding, capacity_error=True, retry_after=3600)
    assert state.snapshot()["state_write_failed"]
    monkeypatch.undo()
    assert state.recover_state()
    assert not state.snapshot()["state_write_failed"]
    assert state.snapshot()["hold_reason"] == "state_write_failed"
    assert state.acquire().reason == "operator_review_required"
    assert state.snapshot()["server_retry_after_remaining"] > 0


def test_state_hold_recovery_never_clears_an_upstream_hold(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    path = risk_state_path(tmp_path)
    state = LaneState(lane(claude_lane_config(), "claude-oauth"), path)
    outstanding = state.acquire()

    monkeypatch.setattr(
        MODULE["os"],
        "replace",
        lambda *_args: (_ for _ in ()).throw(OSError("fixture: unavailable")),
    )
    state.release(
        outstanding,
        capacity_error=False,
        retry_after=None,
        successful=False,
        hold_reason="authentication_required",
    )
    assert state.snapshot()["state_write_failed"]
    assert state.snapshot()["hold_reason"] == "state_write_failed"
    monkeypatch.undo()
    assert state.recover_state()
    assert state.snapshot()["hold_reason"] == "authentication_required"
    assert not state.acquire().admitted


def test_state_write_failure_survives_restart(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    path = risk_state_path(tmp_path)
    state = LaneState(lane(claude_lane_config(), "claude-oauth"), path)
    outstanding = state.acquire()
    monkeypatch.setattr(
        MODULE["os"],
        "replace",
        lambda *_args: (_ for _ in ()).throw(OSError("fixture: unavailable")),
    )
    state.release(outstanding, capacity_error=False, retry_after=None)
    monkeypatch.undo()
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "not_before": 0,
                "hold_reason": "state_write_failed",
            }
        ),
        encoding="utf-8",
    )
    restarted = LaneState(lane(claude_lane_config(), "claude-oauth"), path)
    assert restarted.snapshot()["state_write_failed"]
    assert not restarted.acquire().admitted
    assert restarted.recover_state()
    assert restarted.snapshot()["hold_reason"] == "state_write_failed"


def test_later_state_write_failure_retains_an_existing_upstream_hold(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    path = risk_state_path(tmp_path)
    state = LaneState(lane(claude_lane_config(), "claude-oauth"), path)
    first = state.acquire()
    state.release(first, capacity_error=False, retry_after=None)
    second = state.acquire()
    assert second.admitted
    state._manual_hold = "authentication_required"
    state._saved_risk = (
        state.open_until,
        "authentication_required",
        True,
    )
    monkeypatch.setattr(
        MODULE["os"],
        "replace",
        lambda *_args: (_ for _ in ()).throw(OSError("fixture: unavailable")),
    )
    state.release(second, capacity_error=False, retry_after=None)
    monkeypatch.undo()
    assert state.snapshot()["state_write_failed"]
    assert state.snapshot()["hold_reason"] == "state_write_failed"
    assert state._pre_failure_hold == "authentication_required"
    assert state.recover_state()
    assert state.snapshot()["hold_reason"] == "authentication_required"
    assert not state.acquire().admitted


@pytest.mark.parametrize("body", [b"\xff", b"{not-json"])
def test_malformed_reset_request_is_bounded_400(
    tmp_path: Path,
    body: bytes,
) -> None:
    with _admission_stack(
        _UncontactedUpstream,
        proxy_overrides={"chatgpt_state_path": risk_state_path(tmp_path)},
    ) as stack:
        proxy = stack["proxy"]
        proxy.lanes["chatgpt-oauth"]._state_write_failed = True
        client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=5)
        try:
            client.request("POST", "/admin/recover-after-reset", body=body)
            response = client.getresponse()
            assert response.status == 400
            assert b"unsupported" not in response.read()
        finally:
            client.close()
    # This fixture injected a storage error without its owning hold. A
    # malformed request must neither call an upstream nor release such a hold.
    assert proxy.lanes["chatgpt-oauth"].snapshot()["state_write_failed"]


@pytest.mark.parametrize(
    "lane_name",
    ["chatgpt-oauth", "antigravity-oauth", "claude-oauth", "workbuddy-oauth"],
)
def test_stale_write_ahead_marker_recovers_with_bounded_window(
    lane_name: str,
    tmp_path: Path,
) -> None:
    path = risk_state_path(tmp_path)
    path.write_text(
        json.dumps(
            {"version": 1, "not_before": 0, "hold_reason": "unverified_request"}
        ),
        encoding="utf-8",
    )
    loaded = lane(claude_lane_config(), lane_name)
    loaded["queue_timeout_seconds"] = 0.01
    restarted = LaneState(loaded, path)
    assert restarted.snapshot()["hold_reason"] is None
    assert not restarted.snapshot()["state_write_failed"]
    # The stale marker is rewritten to null immediately at startup, so a
    # /healthz outage no longer leaves the file authoritative with a hold.
    on_disk = json.loads(path.read_text())
    assert on_disk["hold_reason"] is None
    assert on_disk["not_before"] > 0
    # The verification window rejects immediately with a bounded retry hint;
    # it must not park the client in the FIFO queue for the whole window.
    lease = restarted.acquire()
    assert not lease.admitted and lease.reason == "stale_write_ahead_cooldown"
    assert 1 <= lease.retry_after <= 90


@pytest.mark.parametrize(
    "lane_name",
    ["chatgpt-oauth", "antigravity-oauth", "claude-oauth", "workbuddy-oauth"],
)
def test_stale_write_ahead_marker_never_shortens_saved_wait(
    lane_name: str,
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    wall = [2000000000.0]
    monkeypatch.setattr(time, "time", lambda: wall[0])
    path = risk_state_path(tmp_path)
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "not_before": wall[0] + 3600,
                "hold_reason": "unverified_request",
            }
        ),
        encoding="utf-8",
    )
    restarted = LaneState(lane(claude_lane_config(), lane_name), path)
    assert restarted.snapshot()["hold_reason"] is None
    # The stale-marker window only ever extends a cooldown; a saved upstream
    # wait must survive untouched instead of being shortened to the window.
    assert restarted.snapshot()["cooldown_remaining"] > 3500
    on_disk = json.loads(path.read_text())
    assert on_disk["hold_reason"] is None
    assert on_disk["not_before"] > wall[0] + 3500


@pytest.mark.parametrize("lane_name", ["antigravity-oauth", "claude-oauth"])
def test_antigravity_refuses_upstream_when_write_ahead_cannot_be_saved(
    lane_name: str,
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    path = risk_state_path(tmp_path)
    state = LaneState(lane(claude_lane_config(), lane_name), path)

    def fail_replace(*args: Any) -> None:
        raise OSError("fixture: storage unavailable")

    monkeypatch.setattr(MODULE["os"], "replace", fail_replace)
    refused = state.acquire()
    assert not refused.admitted and refused.reason == "operator_review_required"
    assert state.snapshot()["inflight"] == 0
    assert json.loads(path.read_text())["hold_reason"] is None


def test_antigravity_edge_denial_page_does_not_latch_operator_hold() -> None:
    """A Google-edge 403 page says nothing about the AI Pro account.

    The 2026-10-31 fix taught chatgpt/workbuddy that a non-JSON 403 is
    transport evidence, but the antigravity dispatch sits above that guard and
    classified every non-JSON 403 as `authentication_required`. Antigravity is
    served through Google's edge, so an HTML/plain 403 is the likeliest form of
    a blocked hop; latching it deleted a healthy lane until manual release.
    Structured evidence must still latch, and an empty body stays conservative.
    """

    signal = MODULE["oauth_risk_signal"]
    page = b"<!DOCTYPE html><html><head><title>403 Forbidden</title></head></html>"
    assert signal("antigravity-oauth", 403, page) == (None, None)
    assert signal("antigravity-oauth", 403, b"Forbidden: blocked by edge") == (
        None,
        None,
    )
    # Unknown evidence keeps the conservative latch.
    assert signal("antigravity-oauth", 403, b"")[0] == "authentication_required"
    # The 2026-11-06/07 enforcement wave must still reach account_restricted.
    tos = json.dumps(
        {
            "error": {
                "code": 403,
                "status": "PERMISSION_DENIED",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                        "reason": "TOS_VIOLATION",
                    }
                ],
            }
        }
    ).encode()
    assert signal("antigravity-oauth", 403, tos)[0] == "account_restricted"
    # Non-403 shapes are untouched by this guard.
    assert signal("antigravity-oauth", 401, b"")[0] == "authentication_required"


def test_google_retry_details_use_longest_window_and_ignore_generated_text() -> None:
    details = [
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "1.1s"},
        {
            "@type": "type.googleapis.com/google.rpc.ErrorInfo",
            "metadata": {"quotaResetDelay": "27h47m"},
        },
    ]
    error = json.dumps({"error": {"details": details}}).encode()
    assert antigravity_risk_signal(429, error) == (None, 100020)
    assert antigravity_risk_signal(200, b'{"text":"account suspended"}') == (None, None)
    assert antigravity_risk_signal(403, b"not json") == (
        "authentication_required",
        None,
    )
    probe = StreamErrorProbe(262144, lane(config(), "antigravity-oauth"))
    probe.feed(b'data: {"text":"hello"}\n\n' + b"data: " + error + b"\n\n")
    probe.finish()
    assert probe.retry_after == 100020
    assert probe.has_error
    restricted = json.dumps(
        {
            "error": {
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                        "reason": "SERVICE_DISABLED",
                    }
                ]
            }
        }
    ).encode()
    assert antigravity_risk_signal(200, restricted) == ("account_restricted", None)
    # A Google client need not echo @type; the duration-shaped hint is still
    # explicit provider evidence and must bound the lane's strict backoff.
    untyped = json.dumps({"error": {"details": [{"retryDelay": "2m"}]}}).encode()
    assert antigravity_risk_signal(429, untyped) == (None, 120)
    # A single unwrapped detail object keeps its evidence instead of being
    # dropped as "not a list".
    unwrapped = json.dumps(
        {
            "error": {
                "details": {
                    "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                    "reason": "TOS_VIOLATION",
                }
            }
        }
    ).encode()
    assert antigravity_risk_signal(403, unwrapped) == ("account_restricted", None)
    # Some transports flatten ErrorInfo onto the error object itself.
    flat = json.dumps({"error": {"reason": "POLICY_VIOLATION"}}).encode()
    assert antigravity_risk_signal(403, flat) == ("account_restricted", None)
    # A flattened reason is uppercase on the wire; matching must not depend on
    # the provider preserving case.
    lower = json.dumps({"error": {"reason": "tos_violation"}}).encode()
    assert antigravity_risk_signal(403, lower) == ("account_restricted", None)


@pytest.mark.parametrize("code", [401, 403])
def test_antigravity_account_restriction_survives_later_sse_auth_error(
    code: int,
) -> None:
    body = (
        'data: {"error":{"code":403,"reason":"TOS_VIOLATION"}}\n\n'
        f'data: {{"error":{{"code":{code}}}}}\n\n'
    ).encode()
    assert antigravity_risk_signal(200, body) == ("account_restricted", None)


@pytest.mark.parametrize("restricted_first", [False, True])
@pytest.mark.parametrize("chunk_size", [1, 4096])
def test_stream_probe_preserves_strongest_account_signal(
    restricted_first: bool, chunk_size: int
) -> None:
    auth = b'data: {"error":{"code":401}}\n\n'
    restricted = b'data: {"error":{"code":403,"reason":"TOS_VIOLATION"}}\n\n'
    body = restricted + auth if restricted_first else auth + restricted
    probe = StreamErrorProbe(262144, lane(config(), "antigravity-oauth"))
    for offset in range(0, len(body), chunk_size):
        probe.feed(body[offset : offset + chunk_size])
    probe.finish()
    assert probe.hold_reason == "account_restricted"


@pytest.mark.parametrize("lane_name", ["chatgpt-oauth", "antigravity-oauth"])
@pytest.mark.parametrize("array_content", [False, True])
def test_developer_context_preserves_state_reversion(
    lane_name: str, array_content: bool
) -> None:
    def message(mode: str) -> dict[str, Any]:
        text = f"<collaboration_mode>{mode}</collaboration_mode>"
        return {
            "role": "developer",
            "content": [{"type": "input_text", "text": text}]
            if array_content
            else text,
        }

    items = [
        message("Default"),
        {"role": "user", "content": "start"},
        message("Plan"),
        {"role": "user", "content": "plan"},
        message("Default"),
        {"role": "user", "content": "implement"},
    ]
    normalize = MODULE["normalize_antigravity_developer_context"]
    first, _ = normalize(
        "/v1/responses", json.dumps({"input": items}).encode(), lane_name
    )
    result = json.loads(first)["input"]
    modes = [item for item in result if item.get("role") == "developer"]
    assert modes[-1] == message("Default")
    if lane_name == "chatgpt-oauth":
        assert modes == [message("Default"), message("Plan"), message("Default")]
        second, _ = normalize(
            "/v1/responses",
            json.dumps({"input": [*items, message("Default")]}).encode(),
            lane_name,
        )
        assert json.loads(second)["input"] == [*items, message("Default")]


def test_gemini_resource_exhausted_cools_the_lane() -> None:
    """Google's own quota verdict must reach the ladder before the exemptions.

    RESOURCE_EXHAUSTED appears in none of the configured marker lists (no
    "quota exceeded" / "rate limit" substring), so a 400- or 200-shaped wrapper
    carried it past capacity_scope: the client saw the refusal while the lane
    stayed open and kept spending the same account's quota.
    """

    config = load_config(
        Path(__file__).parents[1] / "scripts" / "remote" / "cpa-admission.json",
        route_manifest_path=ROUTE_MANIFEST_PATH,
    )
    lane_config = lane(config, "antigravity-oauth")
    exhausted = json.dumps(
        {
            "error": {
                "code": 400,
                "status": "RESOURCE_EXHAUSTED",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                        "reason": "RESOURCE_EXHAUSTED",
                    }
                ],
            }
        }
    ).encode()
    assert capacity_scope(400, exhausted, None, lane_config) == "lane"
    assert capacity_scope(200, exhausted, None, lane_config) == "lane"
    # The marker is scoped to the lane it belongs to: no other lane declares
    # it, so the guard cannot leak a Google verdict onto another provider.
    for other in ("chatgpt-oauth", "zhipu-coding-plan"):
        assert not any(
            marker in lane(config, other)["capacity_markers"]
            for marker in MODULE["GEMINI_CAPACITY_MARKERS"]
        )


def test_standing_restriction_markers_cover_every_durable_lane() -> None:
    """A suspension outranks the recoverable shapes each lane lets through.

    The transient-tolerance paths exist because a fallback leg can return a
    rejection that looks like a bare 401/403. A standing restriction is the
    provider saying the account is gone; letting it ride the capacity ladder
    hides the state and keeps spending requests on a suspended account.
    """

    for lane_name in ("chatgpt-oauth", "workbuddy-oauth"):
        body = json.dumps(
            {"error": {"message": "Your account has been disabled.", "code": 403}}
        ).encode()
        assert oauth_risk_signal(lane_name, 403, body) == ("account_restricted", None)
    # The recoverable shapes those lanes deliberately tolerate are unchanged.
    assert oauth_risk_signal("chatgpt-oauth", 403, b"<html>denied</html>") == (
        None,
        None,
    )
    credits = json.dumps({"code": 6008, "msg": "Credits exhausted."}).encode()
    assert oauth_risk_signal("workbuddy-oauth", 429, credits) == (None, None)


@pytest.mark.parametrize(
    "lane_name",
    ["antigravity-oauth", "claude-oauth", "chatgpt-oauth", "workbuddy-oauth"],
)
def test_antigravity_latches_sse_risk_before_eof_and_client_disconnect(
    tmp_path: Path,
    lane_name: str,
) -> None:
    finish = threading.Event()
    received: list[bytes] = []

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(b'data: {"error":{"message":"account suspended"}}\n\n')
            self.wfile.flush()
            finish.wait(timeout=5)

        def log_message(self, *args: Any) -> None:
            pass

    path = risk_state_path(tmp_path)
    with _admission_stack(
        Upstream,
        config_loader=claude_lane_config,
        proxy_overrides={
            {
                "antigravity-oauth": "state_path",
                "claude-oauth": "claude_state_path",
                "chatgpt-oauth": "chatgpt_state_path",
                "workbuddy-oauth": "workbuddy_state_path",
            }[lane_name]: path
        },
    ) as stack:
        proxy = stack["proxy"]
        first = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=3)
        second = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=3)
        model = {
            "antigravity-oauth": "gemini-3.8-flash-high",
            "claude-oauth": "claude-sonnet-5-5",
            "chatgpt-oauth": "gpt-6-luna",
            "workbuddy-oauth": "deepseek-v4.1-flash-wb",
        }[lane_name]
        body = json.dumps({"model": model, "input": "hello"}).encode()
        try:
            first.request("POST", "/v1/responses", body)
            response = first.getresponse()
            assert response.status == 200
            deadline = time.monotonic() + 2
            while proxy.lanes[lane_name].snapshot()["hold_reason"] is None:
                assert time.monotonic() < deadline
                time.sleep(0.005)
            assert not finish.is_set()  # upstream has not ended the response
            second.request("POST", "/v1/responses", body)
            rejected = second.getresponse()
            assert rejected.status == 403
            rejected.read()
            response.close()
            first.close()
            assert received == [body]
            assert json.loads(path.read_text())["hold_reason"] == "account_restricted"
        finally:
            finish.set()
            first.close()
            second.close()


@pytest.mark.parametrize(
    "route,body",
    [
        ("/v1/messages", b'{"model":"gemini-3.8-flash-high"}'),
        ("/v1/completions", b'{"model":"gemini-3.8-flash-high"}'),
        ("/v1beta/interactions", b'{"model":"gemini-3.8-flash-high"}'),
        ("/v1beta/interactions", b'{"model":"models/gemini-3.8-flash-high(high)"}'),
        ("/v1/responses/compact", b'{"model":"gemini-3.8-flash-high"}'),
        ("/v1beta/models/gemini-3.8-flash-high:generateContent", b"{}"),
        (
            "/v1/models/gemini-3.8-flash-high%28high%29:streamGenerateContent?alt=sse",
            b"{}",
        ),
    ],
)
def test_all_generation_protocols_share_antigravity_admission(
    route: str, body: bytes
) -> None:
    assert requested_lane(route, body, config()) == (
        "antigravity-oauth",
        "gemini-3.8-flash-high",
    )


@pytest.mark.parametrize(
    "status,payload,content_type,expected",
    [
        (403, b"{}", "application/json", "operator_review_required"),
        (429, b"{}", "application/json", "model_cooldown"),
        (
            200,
            b'{"error":{"code":429,"status":"RESOURCE_EXHAUSTED"}}',
            "application/json",
            "model_cooldown",
        ),
        (
            429,
            b'{"error":{"details":[{"@type":"type.googleapis.com/google.rpc.RetryInfo","retryDelay":"100000s"}]}}',
            "application/json",
            "model_cooldown",
        ),
        (
            200,
            b'data: {"error":{"message":"service has been disabled for violation of terms"}}\n\n',
            "text/event-stream",
            "operator_review_required",
        ),
        (
            200,
            b'data: {"error":{"details":[{"@type":"type.googleapis.com/google.rpc.RetryInfo","retryDelay":"100000s"}]}}\n\n',
            "text/event-stream",
            "model_cooldown",
        ),
    ],
)
def test_antigravity_proxy_stops_after_risk_response_without_replaying(
    tmp_path: Path,
    status: int,
    payload: bytes,
    content_type: str,
    expected: str,
) -> None:
    received: list[bytes] = []

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            if content_type != "text/event-stream":
                self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: Any) -> None:
            pass

    with _admission_stack(
        Upstream,
        lane_overrides={"queue_timeout_seconds": 0.01},
        lane_name="antigravity-oauth",
        proxy_overrides={"state_path": risk_state_path(tmp_path)},
    ) as stack:
        proxy = stack["proxy"]
        client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=8)
        body = b'{"model":"gemini-3.8-flash-high","messages":[]}'
        try:
            client.request("POST", "/v1/messages", body)
            response = client.getresponse()
            assert response.status == status
            assert response.read() == payload
            deadline = time.monotonic() + 2
            while proxy.lanes["antigravity-oauth"].snapshot()["inflight"]:
                assert time.monotonic() < deadline
                time.sleep(0.005)
            client.request("POST", "/v1/messages", body)
            response = client.getresponse()
            assert response.status == (
                403 if expected == "operator_review_required" else 429
            )
            assert response.getheader("X-CPA-Admission-Reason") == expected
            if expected == "operator_review_required":
                assert response.getheader("Retry-After") is None
            else:
                assert int(response.getheader("Retry-After") or "0") >= (
                    59
                    if b"100000" not in payload or expected == "model_cooldown"
                    else 99999
                )
            response.read()
            assert received == [body]
        finally:
            client.close()


def test_sse_reader_backpressures_slow_consumer_and_cancels_full_queue() -> None:
    class FastResponse:
        def __init__(self) -> None:
            self.reads = 0
            self.blocked = threading.Event()

        def read1(self, size: int) -> bytes:
            self.reads += 1
            if self.reads == MODULE["SSE_QUEUE_CHUNKS"] + 1:
                self.blocked.set()
            return b"x" * size

    response = FastResponse()
    events: queue.Queue[tuple[bytes, BaseException | None]] = queue.Queue(
        maxsize=MODULE["SSE_QUEUE_CHUNKS"]
    )
    stop = threading.Event()
    reader = threading.Thread(
        target=read_sse_upstream, args=(response, events, stop), daemon=True
    )
    reader.start()
    try:
        assert response.blocked.wait(2)
        assert events.qsize() == events.maxsize
        # The next read cannot run until a consumer makes space.
        assert response.reads == events.maxsize + 1
        first, error = events.get(timeout=2)
        assert first == b"x" * 65536
        assert error is None
    finally:
        stop.set()
        reader.join(timeout=2)
    assert not reader.is_alive()


@pytest.mark.parametrize("failure", [None, OSError("upstream reset")])
def test_sse_reader_preserves_chunks_eof_and_errors(
    failure: BaseException | None,
) -> None:
    class Response:
        def __init__(self) -> None:
            self.chunks = iter([b"data: first\n\n", b"data: second\n\n"])

        def read1(self, size: int) -> bytes:
            chunk = next(self.chunks, b"")
            if not chunk and failure is not None:
                raise failure
            return chunk

    events: queue.Queue[tuple[bytes, BaseException | None]] = queue.Queue(maxsize=1)
    stop = threading.Event()
    reader = threading.Thread(
        target=read_sse_upstream, args=(Response(), events, stop), daemon=True
    )
    reader.start()
    try:
        assert events.get(timeout=2) == (b"data: first\n\n", None)
        assert events.get(timeout=2) == (b"data: second\n\n", None)
        if failure is not None:
            assert events.get(timeout=2) == (b"", failure)
        assert events.get(timeout=2) == (b"", None)
    finally:
        stop.set()
        reader.join(timeout=2)
    assert not reader.is_alive()


def config() -> dict[str, Any]:
    loaded = cast(
        dict[str, Any],
        load_config(
            Path(__file__).parents[1] / "scripts" / "remote" / "cpa-admission.json"
        ),
    )
    # The four Gemini models retired from the antigravity lane on 2026-11-24
    # (user directive; tombstoned in the route manifest). The admission
    # mechanics below -- model scoping, quota families, envelope scopes --
    # still exercise those names, so the synthetic config pins the historical
    # model set here, decoupled from the production catalog exactly like
    # claude_lane_config() above. model_lanes is the runtime model-to-lane
    # resolver, so both faces must be pinned.
    historical = [
        "gemini-3.8-flash-high",
        "gemini-4-hydrogen-xhigh",
        "gemini-4-argon-high",
        "gemini-4-neon-xhigh",
    ]
    for lane in loaded["lanes"]:
        if lane.get("name") == "antigravity-oauth":
            lane["models"] = [
                *historical,
                "claude-opus-5-5-high",
                "claude-sonnet-5-5-high",
            ]
    for model in historical:
        loaded["model_lanes"][model] = "antigravity-oauth"
    # The five gpt models retired from the chatgpt-oauth lane on 2026-12-12
    # (user deleted the only ChatGPT OAuth account; the route manifest models
    # list was emptied and the names tombstoned in the exclusion lists). The
    # admission mechanics below -- model scoping, quota families, envelope
    # scopes, latching -- still exercise those names, so the synthetic config
    # pins the historical model set here, decoupled from the production
    # catalog exactly like the antigravity pin above. model_lanes is the
    # runtime model-to-lane resolver, so both faces must be pinned.
    chatgpt_historical = [
        "gpt-6-luna",
        "gpt-6.1-sol",
        "gpt-6.1-terra",
        "gpt-6.2-sol",
        "gpt-6.3-astra",
    ]
    for lane in loaded["lanes"]:
        if lane.get("name") == "chatgpt-oauth":
            lane["models"] = list(chatgpt_historical)
    for model in chatgpt_historical:
        loaded["model_lanes"][model] = "chatgpt-oauth"
    return loaded


def claude_lane_config() -> dict[str, Any]:
    """The production claude-oauth lane retired 2026-10-20 (account
    suspended); these tests keep the risk/backoff machinery covered through
    a synthetic lane identical to the retired one, decoupled from the real
    admission.json."""
    loaded = json.loads(
        (
            Path(__file__).parents[1] / "scripts" / "remote" / "cpa-admission.json"
        ).read_text(encoding="utf-8")
    )
    retired_models = [
        "claude-opus-5-5",
        "claude-sonnet-5-5",
        "claude-haiku-5-5",
    ]
    retired = {
        "name": "claude-oauth",
        "models": retired_models,
        "max_inflight": 2,
        "max_pending": 4,
        "queue_timeout_seconds": 120,
        "cooldown_schedule_seconds": [60, 120, 240, 480, 900],
        "cooldown_cap_seconds": 900,
        "capacity_statuses": [429, 503, 529],
        "model_capacity_markers": [],
        "capacity_markers": [
            "server_is_overloaded",
            "overloaded_error",
            "rate limit",
            "rate_limit",
            "too many requests",
            "resource exhausted",
            "resource_exhausted",
            "quota exceeded",
            "usage limit",
            "usage_limit_reached",
        ],
    }
    # Re-run load_config over the retired lane so the top-level merges
    # (retry_after_max_seconds etc.) apply exactly as production did.
    synthetic = {**loaded, "lanes": list(loaded["lanes"]) + [retired]}
    synthetic_manifest = json.loads(ROUTE_MANIFEST_PATH.read_text(encoding="utf-8"))
    synthetic_manifest["oauth_routes"].append(
        {
            "name": "retired-claude-test",
            "shared_consumption": True,
            "admission_lane": "claude-oauth",
            "models": [{"name": model, "alias": model} for model in retired_models],
        }
    )
    # The four Gemini models retired 2026-11-24 (see config()): the
    # antigravity-lane parametrizations still exercise those names, so pin
    # them onto the synthetic config AND its manifest before load_config's
    # fail-closed model/lane cross-check runs.
    historical = [
        "gemini-3.8-flash-high",
        "gemini-4-hydrogen-xhigh",
        "gemini-4-argon-high",
        "gemini-4-neon-xhigh",
    ]
    antigravity_models = [
        *historical,
        "claude-opus-5-5-high",
        "claude-sonnet-5-5-high",
    ]
    for lane in synthetic["lanes"]:
        if lane.get("name") == "antigravity-oauth":
            lane["models"] = antigravity_models
    for route in synthetic_manifest["oauth_routes"]:
        if route.get("name") == "antigravity-oauth":
            route["models"] = [{"name": n, "alias": n} for n in antigravity_models]
    # The five gpt models retired 2026-12-12 (see config()): the chatgpt-lane
    # parametrizations still exercise those names, so pin them onto the
    # synthetic config AND its manifest the same way.
    chatgpt_historical = [
        "gpt-6-luna",
        "gpt-6.1-sol",
        "gpt-6.1-terra",
        "gpt-6.2-sol",
        "gpt-6.3-astra",
    ]
    for lane in synthetic["lanes"]:
        if lane.get("name") == "chatgpt-oauth":
            lane["models"] = list(chatgpt_historical)
    for route in synthetic_manifest["oauth_routes"]:
        if route.get("name") == "chatgpt-plus-oauth":
            route["models"] = [{"name": n, "alias": n} for n in chatgpt_historical]
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        config_path = root / "cpa-admission.json"
        manifest_path = root / "cpa_provider_routes.json"
        config_path.write_text(json.dumps(synthetic), encoding="utf-8")
        manifest_path.write_text(json.dumps(synthetic_manifest), encoding="utf-8")
        loaded_config = cast(
            dict[str, Any],
            load_config(config_path, route_manifest_path=manifest_path),
        )
        return loaded_config


@pytest.mark.parametrize(
    "drift",
    ["missing-model", "extra-model", "wrong-lane"],
)
def test_config_rejects_admission_model_route_drift(tmp_path: Path, drift: str) -> None:
    raw_config = json.loads(
        (ROUTE_MANIFEST_PATH.with_name("cpa-admission.json")).read_text(
            encoding="utf-8"
        )
    )
    manifest = json.loads(ROUTE_MANIFEST_PATH.read_text(encoding="utf-8"))
    # The chatgpt-oauth lane serves again since the 2026-12-14 catalog
    # restoration (user-directed; the credential was re-added 2026-12-13),
    # so the config-side drift is produced by removing a declared name from
    # the populated lane while the manifest stays behind.
    chatgpt = next(
        item for item in raw_config["lanes"] if item["name"] == "chatgpt-oauth"
    )
    zhipu = next(
        item for item in raw_config["lanes"] if item["name"] == "zhipu-coding-plan"
    )
    if drift == "missing-model":
        chatgpt["models"].remove("gpt-6-luna")
    elif drift == "extra-model":
        chatgpt["models"].append("unregistered-model")
    else:
        chatgpt["models"].remove("gpt-6-luna")
        zhipu["models"].append("gpt-6-luna")

    config_path = tmp_path / "cpa-admission.json"
    manifest_path = tmp_path / "cpa_provider_routes.json"
    config_path.write_text(json.dumps(raw_config), encoding="utf-8")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="exactly match shared route manifest"):
        load_config(config_path, route_manifest_path=manifest_path)


def test_config_rejects_plugin_alias_lane_drift(tmp_path: Path) -> None:
    raw_config = json.loads(
        ROUTE_MANIFEST_PATH.with_name("cpa-admission.json").read_text(encoding="utf-8")
    )
    manifest = json.loads(ROUTE_MANIFEST_PATH.read_text(encoding="utf-8"))
    cn = next(item for item in raw_config["lanes"] if item["name"] == "workbuddy-oauth")
    chatgpt = next(
        item for item in raw_config["lanes"] if item["name"] == "chatgpt-oauth"
    )
    cn["models"].remove("glm-5.3-flash-wb")
    chatgpt["models"].append("glm-5.3-flash-wb")
    config_path = tmp_path / "cpa-admission.json"
    manifest_path = tmp_path / "cpa_provider_routes.json"
    config_path.write_text(json.dumps(raw_config), encoding="utf-8")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="exactly match shared route manifest"):
        load_config(config_path, route_manifest_path=manifest_path)


def test_shared_route_manifest_allows_a_reviewed_pooled_alias_in_one_lane(
    tmp_path: Path,
) -> None:
    manifest = json.loads(ROUTE_MANIFEST_PATH.read_text(encoding="utf-8"))
    manifest_path = tmp_path / "cpa_provider_routes.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    assert shared_route_model_lanes(manifest_path)["deepseek-v4.1-flash-wb"] == (
        "workbuddy-oauth"
    )
    assert shared_route_model_lanes(manifest_path)["glm-5.3-flash-wb"] == (
        "workbuddy-oauth"
    )


def test_workbuddy_lanes_use_distinct_circuit_state_files(tmp_path: Path) -> None:
    loaded = config()
    if not any(item["name"] == "workbuddy-intl-oauth" for item in loaded["lanes"]):
        cn_template = dict(lane(loaded, "workbuddy-oauth"))
        cn_template["name"] = "workbuddy-intl-oauth"
        cn_template["models"] = ("deepseek-v4.1-flash-intl", "deepseek-v4.1-flash-sg")
        loaded["lanes"] = (*loaded["lanes"], cn_template)
        loaded["model_lanes"] = {
            **loaded["model_lanes"],
            "deepseek-v4.1-flash-intl": "workbuddy-intl-oauth",
            "deepseek-v4.1-flash-sg": "workbuddy-intl-oauth",
        }
    cn_path = tmp_path / "workbuddy-risk.json"
    intl_path = tmp_path / "workbuddy-intl-risk.json"
    initial = json.dumps({"version": 1, "not_before": 0, "hold_reason": None})
    cn_path.write_text(initial, encoding="utf-8")
    intl_path.write_text(initial, encoding="utf-8")
    proxy = AdmissionProxy(
        loaded,
        workbuddy_state_path=cn_path,
        workbuddy_intl_state_path=intl_path,
    )
    assert proxy.lanes["workbuddy-oauth"]._state_path == cn_path
    assert proxy.lanes["workbuddy-intl-oauth"]._state_path == intl_path
    assert proxy.lanes["workbuddy-oauth"]._state_path != (
        proxy.lanes["workbuddy-intl-oauth"]._state_path
    )


def test_shared_route_manifest_rejects_unreviewed_or_cross_lane_pooling(
    tmp_path: Path,
) -> None:
    manifest = json.loads(ROUTE_MANIFEST_PATH.read_text(encoding="utf-8"))
    manifest_path = tmp_path / "cpa_provider_routes.json"

    manifest["plugin_routes"].append(
        {
            "provider": "workbuddy-ai-provider",
            "realm": "intl",
            "models": ["deepseek-v4.1-flash-sg"],
            "shared_consumption": True,
            "admission_lane": "chatgpt-oauth",
        }
    )
    manifest["pooled_aliases"] = []
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert shared_route_model_lanes(manifest_path)["deepseek-v4.1-flash-sg"] == (
        "chatgpt-oauth"
    )
    manifest["pooled_aliases"] = ["deepseek-v4.1-flash-sg"]
    manifest["plugin_routes"][0]["models"].append("deepseek-v4.1-flash-sg")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="pooled model to different lanes"):
        shared_route_model_lanes(manifest_path)


def test_config_fails_closed_when_shared_route_manifest_is_missing(
    tmp_path: Path,
) -> None:
    raw_config = json.loads(
        ROUTE_MANIFEST_PATH.with_name("cpa-admission.json").read_text(encoding="utf-8")
    )
    config_path = tmp_path / "cpa-admission.json"
    config_path.write_text(json.dumps(raw_config), encoding="utf-8")
    with pytest.raises(ValueError, match="shared route manifest is missing or invalid"):
        load_config(config_path)


def test_config_rejects_manifest_missing_a_required_route_collection(
    tmp_path: Path,
) -> None:
    raw_config = json.loads(
        ROUTE_MANIFEST_PATH.with_name("cpa-admission.json").read_text(encoding="utf-8")
    )
    # If both the manifest and admission config lose these routes, defaulting a
    # missing collection to [] would silently allow both files to agree.
    raw_config["lanes"] = [
        item
        for item in raw_config["lanes"]
        if item["name"] not in {"chatgpt-oauth", "antigravity-oauth"}
    ]
    manifest = json.loads(ROUTE_MANIFEST_PATH.read_text(encoding="utf-8"))
    manifest.pop("oauth_routes")
    config_path = tmp_path / "cpa-admission.json"
    manifest_path = tmp_path / "cpa_provider_routes.json"
    config_path.write_text(json.dumps(raw_config), encoding="utf-8")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(
        ValueError, match="shared route manifest oauth_routes must be a list"
    ):
        load_config(config_path, route_manifest_path=manifest_path)


def test_config_rejects_boolean_version(tmp_path: Path) -> None:
    raw_config = json.loads(
        ROUTE_MANIFEST_PATH.with_name("cpa-admission.json").read_text(encoding="utf-8")
    )
    raw_config["version"] = True
    config_path = tmp_path / "cpa-admission.json"
    config_path.write_text(json.dumps(raw_config), encoding="utf-8")
    with pytest.raises(
        ValueError, match="admission config must be a version 1 mapping"
    ):
        load_config(config_path, route_manifest_path=ROUTE_MANIFEST_PATH)


def test_config_rejects_pooled_models_outside_the_lane(tmp_path: Path) -> None:
    """A pooled declaration that names an unserved model would never match.

    `pooled_models` narrows the capacity scope for a specific name; a typo
    would silently leave the pooled alias on the lane-wide path again, so the
    config load fails closed instead.
    """

    raw_config = json.loads(
        ROUTE_MANIFEST_PATH.with_name("cpa-admission.json").read_text(encoding="utf-8")
    )
    workbuddy = next(
        item for item in raw_config["lanes"] if item["name"] == "workbuddy-oauth"
    )
    workbuddy["pooled_models"] = ["deepseek-v4.1-flash-typo"]
    config_path = tmp_path / "cpa-admission.json"
    config_path.write_text(json.dumps(raw_config), encoding="utf-8")
    with pytest.raises(ValueError, match="pooled_models must be listed"):
        load_config(config_path, route_manifest_path=ROUTE_MANIFEST_PATH)


def lane(loaded: dict[str, Any], name: str) -> dict[str, Any]:
    return cast(
        dict[str, Any],
        next(item for item in loaded["lanes"] if item["name"] == name),
    )


def test_config_freezes_shared_official_account_lanes() -> None:
    # The real-file contract test: load the config directly, bypassing the
    # config() helper that pins the retired Gemini models for the mechanics
    # tests.
    loaded = cast(
        dict[str, Any],
        load_config(
            Path(__file__).parents[1] / "scripts" / "remote" / "cpa-admission.json"
        ),
    )
    assert loaded["listen_host"] == "127.0.0.1"
    assert loaded["listen_port"] == 8318
    assert loaded["upstream_port"] == 8317
    assert loaded["retry_after_max_seconds"] == 86400
    assert set(loaded["model_lanes"]) == ADMISSION_MODEL_LANES
    # The claude-oauth lane retired 2026-10-20 (account suspended); the
    # synthetic lane used by the risk-machinery tests is not part of the
    # real file contract asserted here.
    assert [item["name"] for item in loaded["lanes"]] == [
        "chatgpt-oauth",
        "zhipu-coding-plan",
        "zcode-start-plan",
        "antigravity-oauth",
        "workbuddy-oauth",
        "traework-oauth",
    ]
    expected_max_inflight = {
        "chatgpt-oauth": 2,
        "zhipu-coding-plan": 3,
        "zcode-start-plan": 1,
        "antigravity-oauth": 2,
        "workbuddy-oauth": 1,
        "traework-oauth": 1,
    }
    for loaded_lane in loaded["lanes"]:
        # The OAuth lane is one shared subscription account, so its bound is
        # deliberately small -- but not one: a turn runs 39-216s upstream, and
        # single-flight made every concurrent request wait out the whole turn
        # and then fail at the queue budget. API-key lanes have independent
        # consumption and keep their own bound. WorkBuddy is the exception: it
        # is plugin-scheduled, and neither plugin picker observes in-flight
        # state, so a second slot would hand both requests to the same
        # credential and fail one on account_max_concurrent.
        assert loaded_lane["max_inflight"] == expected_max_inflight[loaded_lane["name"]]
        assert loaded_lane["max_pending"] == 4
        # The queue budget must outlast a typical upstream turn, not just its
        # first few seconds.
        assert loaded_lane["queue_timeout_seconds"] == 120
        assert loaded_lane["cooldown_schedule_seconds"] == (
            60,
            120,
            240,
            480,
            900,
        )
        assert loaded_lane["early_probe_interval_seconds"] == 35
    health = AdmissionProxy(loaded).health()
    assert health["retry_after_max_seconds"] == 86400
    assert health["retired_readers"] == 0
    assert health["retired_readers_total"] == 0
    assert health["lanes"]["chatgpt-oauth"]["max_inflight"] == 2
    assert health["lanes"]["zhipu-coding-plan"]["max_inflight"] == 3


def test_oauth_lane_queues_a_concurrent_turn_instead_of_opening_parallel_upstream_calls() -> (
    None
):
    """The bound, not one, is what must queue: a turn takes 39-216s upstream.

    Single-flight starved every concurrent request for a whole turn and then
    rejected it at the 120s queue budget, which is why the bound is now the
    lane's declared `max_inflight` rather than a hardcoded 1.
    """

    loaded = config()
    state = LaneState(lane(loaded, "chatgpt-oauth"))
    bound = lane(loaded, "chatgpt-oauth")["max_inflight"]
    assert bound == 2

    held = [state.acquire() for _ in range(bound)]
    assert all(lease.admitted for lease in held)
    assert state.inflight == bound

    result: list[Any] = []

    def wait_for_slot() -> None:
        result.append(state.acquire())

    waiter = threading.Thread(target=wait_for_slot)
    waiter.start()
    deadline = time.monotonic() + 2
    while state.pending != 1 and time.monotonic() < deadline:
        time.sleep(0.005)
    assert state.pending == 1
    assert state.inflight == bound
    assert not result

    state.release(held.pop(), capacity_error=False, retry_after=None)
    waiter.join(timeout=2)
    assert not waiter.is_alive()
    assert len(result) == 1
    assert result[0].admitted
    assert state.inflight == bound
    for lease in held + result:
        state.release(lease, capacity_error=False, retry_after=None)


def test_policy_accepts_admission_contract_and_rejects_lane_drift() -> None:
    config_path = (
        Path(__file__).parents[1] / "scripts" / "remote" / "cpa-admission.json"
    )
    raw_config = json.loads(config_path.read_text(encoding="utf-8"))
    manifest = json.loads(
        (
            Path(__file__).parents[1]
            / "scripts"
            / "remote"
            / "cpa_provider_routes.json"
        ).read_text(encoding="utf-8")
    )
    policy = runpy.run_path(
        str(Path(__file__).parents[1] / "scripts" / "remote" / "cpa_policy.py")
    )
    assert policy["_admission_config_issues"](manifest, raw_config) == []

    drifted = json.loads(json.dumps(raw_config))
    drifted["lanes"][0]["models"].append("gpt-6-astra")
    issues = policy["_admission_config_issues"](manifest, drifted)
    assert any("admission lane 'chatgpt-oauth' models=" in issue for issue in issues)

    drifted_interval = json.loads(json.dumps(raw_config))
    drifted_interval["early_probe_interval_seconds"] = 0
    issues = policy["_admission_config_issues"](manifest, drifted_interval)
    assert any("early_probe_interval_seconds" in issue for issue in issues)

    drifted_interval["early_probe_interval_seconds"] = "60"
    issues = policy["_admission_config_issues"](manifest, drifted_interval)
    assert any("early_probe_interval_seconds" in issue for issue in issues)

    drifted_interval["early_probe_interval_seconds"] = 30
    issues = policy["_admission_config_issues"](manifest, drifted_interval)
    assert any("transient-error-cooldown-seconds" in issue for issue in issues)


def test_requested_lane_only_admits_shared_generation_routes() -> None:
    loaded = config()
    assert requested_lane(
        "/v1/responses",
        b'{"model":"gpt-6-luna","input":"hello"}',
        loaded,
    ) == ("chatgpt-oauth", "gpt-6-luna")
    assert requested_lane(
        "/v1/chat/completions",
        b'{"model":"GLM-5.3-FLASH","messages":[]}',
        loaded,
    ) == ("zhipu-coding-plan", "glm-5.3-flash")
    assert requested_lane(
        "/v1/responses",
        b'{"model":"deepseek-v4.1-flash-wb","input":"hello"}',
        loaded,
    ) == ("workbuddy-oauth", "deepseek-v4.1-flash-wb")
    assert (
        requested_lane(
            "/v1/responses",
            b'{"model":"muse-spark-1.3-contributor","input":"hello"}',
            loaded,
        )
        is None
    )
    assert requested_lane("/v1/models", b'{"model":"gpt-6-luna"}', loaded) is None
    assert (
        requested_lane(
            "/v1/responses",
            b'{"model":"gpt-6.1-sol-91","input":"hello"}',
            loaded,
        )
        is None
    )
    assert requested_lane("/v1/responses", b"not-json", loaded) is None


@pytest.mark.parametrize("route", ["/v1/responses", "/v1/chat/completions"])
@pytest.mark.parametrize(
    ("model", "lane", "base"),
    [
        ("gpt-6-luna(high)", "chatgpt-oauth", "gpt-6-luna"),
        ("gpt-6.1-sol(low)", "chatgpt-oauth", "gpt-6.1-sol"),
        # gpt-5.6-luna row removed 2026-11-20: the model retired from the
        # chatgpt-oauth lane and no longer classifies into it.
        ("GLM-5.3-FLASH (HIGH)", "zhipu-coding-plan", "glm-5.3-flash"),
        ("gpt-6-luna()", "chatgpt-oauth", "gpt-6-luna"),
    ],
)
def test_thinking_suffix_cannot_bypass_shared_lane(
    route: str, model: str, lane: str, base: str
) -> None:
    body = json.dumps({"model": model, "input": "hello"}).encode()
    assert requested_lane(route, body, config()) == (lane, base)
    assert json.loads(body)["model"] == model


def test_suffix_does_not_capture_unrelated_or_unresolved_models() -> None:
    for model in ("gpt-6.1-sol-91(high)", "gpt-6-luna(high", "gpt-6-luna(high)(low)"):
        body = json.dumps({"model": model}).encode()
        assert requested_lane("/v1/responses", body, config()) is None


def test_requested_model_names_pass_through_models_for_attribution() -> None:
    """A model outside every lane must still be attributable in the journal.

    `requested_lane` deliberately returns None for pass-through traffic, so the
    log lines used to collapse every such request into `model=other`. That hid
    which model a burst of pass-through 5xx belonged to, which is the only
    question such a burst raises.
    """

    assert (
        requested_model("/v1/responses", b'{"model":"gpt-6-sol-91","input":"hello"}')
        == "gpt-6-sol-91"
    )
    # Normalisation is shared with lane matching, so casing cannot fork the two.
    assert (
        requested_model(
            "/v1/chat/completions", b'{"model":"GLM-5.3-FLASH","messages":[]}'
        )
        == "glm-5.3-flash"
    )
    # Unparseable and unnameable bodies stay unattributable rather than guessed.
    assert requested_model("/v1/responses", b"not-json") is None
    assert requested_model("/v1/responses", b'{"model":"   "}') is None
    assert requested_model("/v1/responses", b'{"model":42}') is None
    assert requested_model("/v1/models", b'{"model":"gpt-6-luna"}') is None
    assert requested_model("/v1/responses", b"") is None


# The POST routes upstream registers with a top-level model
# (internal/api/server_routes.go). Each one selects a credential by that
# name, so each one must be nameable here: a route requested_model cannot
# read is a route no lane can gate and no declared-model check can refuse.
MODEL_BEARING_ROUTES = (
    "/v1/chat/completions",
    "/v1/completions",
    "/v1/responses",
    "/v1/responses/compact",
    "/v1/messages",
    "/v1/messages/count_tokens",
    "/v1/images/generations",
    "/v1/audio/speech",
    "/v1/interactions",
    "/v1beta/interactions",
    "/v1/decisions",
    "/v1/alpha/search",
    "/backend-api/codex/alpha/search",
    "/v1/videos",
    "/v1/videos/generations",
    "/v1/videos/edits",
    "/v1/videos/extensions",
    "/openai/v1/videos",
    "/v1/tts",
)


def test_requested_model_names_every_route_that_selects_a_credential() -> None:
    for route in MODEL_BEARING_ROUTES:
        assert requested_model(route, b'{"model":"Some-Model"}') == "some-model", route
    # Upstream's Antigravity lookup accepts the models/ prefix on the native
    # route, so the prefixed spelling must resolve to the same name.
    for route in (
        "/v1beta/models/models/Gemini-X:generateContent",
        "/v1/models/models/Gemini-X:countTokens",
        "/v1beta/models/Gemini-X:streamGenerateContent?alt=sse",
    ):
        assert requested_model(route, b"") == "gemini-x", route
    # Nothing else names a model: listing, retrieval, polling, the multipart
    # image edits and the management plane stay unattributed.
    for route in (
        "/v1/models",
        "/v1/models/gpt-6-astra",
        "/v1/videos/req-1",
        "/v1/images/edits",
        "/v0/management/quota/fetch",
        "/healthz",
    ):
        assert requested_model(route, b'{"model":"Some-Model"}') is None, route


def test_declared_models_match_the_doctor_catalog_contract() -> None:
    """Admission and the doctor must agree on which model names exist.

    The doctor's client-model-catalog-contract bounds what /v1/models may
    publish; admission's declared set bounds what a request may name. Both
    are read from one manifest, so a name one admits and the other refuses is
    a derivation bug. The oracle below is the doctor's own code.
    """

    doctor = ROUTE_MANIFEST_PATH.with_name("cpa-guardrail-doctor.sh").read_text(
        encoding="utf-8"
    )
    section = doctor[doctor.index('echo "==client-model-catalog=="') :]
    start = section.index("allowed = {")
    namespace: dict[str, Any] = {
        "manifest": json.loads(ROUTE_MANIFEST_PATH.read_text(encoding="utf-8"))
    }
    exec(section[start : section.index("if not allowed:", start)], namespace)  # nosec B102
    loaded = cast(
        dict[str, Any], load_config(ROUTE_MANIFEST_PATH.with_name("cpa-admission.json"))
    )
    declared = cast(frozenset[str], loaded["declared_models"])
    assert namespace["allowed"]
    assert declared == frozenset(name.strip().lower() for name in namespace["allowed"])
    # A lane-owned name is governed by its lane and never left to the refusal.
    assert set(loaded["model_lanes"]) <= declared


def test_declared_models_follow_each_manifest_section(tmp_path: Path) -> None:
    manifest_path = tmp_path / "cpa_provider_routes.json"
    manifest_path.write_text(
        json.dumps(
            {
                "version": 1,
                "providers": [
                    {
                        "name": "relay",
                        "models": [{"name": "Upstream-Id", "alias": "Relay-Alias"}],
                    }
                ],
                "oauth_routes": [
                    {"name": "oauth", "models": [{"name": "o", "alias": "OAuth-Alias"}]}
                ],
                "codex_api_key_routes": [
                    {"name": "codex", "models": [{"name": "c", "alias": "Codex-Alias"}]}
                ],
                "claude_api_key_routes": [
                    {
                        "name": "claude",
                        "models": [{"name": "cl", "alias": "Claude-Alias"}],
                    }
                ],
                "plugin_routes": [{"provider": "plug", "models": ["Pinned-Model"]}],
                "oauth_model_aliases": {
                    "plug": [
                        {"name": "Pinned-Model", "alias": "Pinned-Alias"},
                        {"name": "Never-Pinned", "alias": "Orphan-Alias"},
                    ]
                },
                # An exclusion list is a tombstone, not a declaration.
                "oauth_exclusions": ["Retired-Name"],
            }
        ),
        encoding="utf-8",
    )
    assert declared_route_models(manifest_path) == frozenset(
        {
            "relay-alias",
            "oauth-alias",
            "codex-alias",
            "claude-alias",
            "pinned-model",
            "pinned-alias",
        }
    )


@pytest.mark.parametrize(
    "section",
    [
        "providers",
        "oauth_routes",
        "codex_api_key_routes",
        "claude_api_key_routes",
        "plugin_routes",
    ],
)
def test_config_fails_closed_when_a_declaring_section_is_not_a_list(
    tmp_path: Path, section: str
) -> None:
    raw_config = json.loads(
        ROUTE_MANIFEST_PATH.with_name("cpa-admission.json").read_text(encoding="utf-8")
    )
    manifest = json.loads(ROUTE_MANIFEST_PATH.read_text(encoding="utf-8"))
    manifest[section] = "not-a-list"
    config_path = tmp_path / "cpa-admission.json"
    manifest_path = tmp_path / "cpa_provider_routes.json"
    config_path.write_text(json.dumps(raw_config), encoding="utf-8")
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match=f"{section} must be a list"):
        load_config(config_path, route_manifest_path=manifest_path)


@pytest.mark.parametrize(
    ("path", "body", "expected"),
    [
        ("/v1/responses", b'{"model":"gpt-6-luna","stream":true}', True),
        ("/v1/chat/completions", b'{"model":"glm-5.3","stream":true}', True),
        (
            "/v1beta/interactions",
            b'{"model":"gemini-3.8-flash-high","stream":true}',
            True,
        ),
        (
            "/v1beta/models/gemini-3.8-flash-high:streamGenerateContent?alt=sse",
            b"{}",
            True,
        ),
        (
            "/v1/models/gemini-3.8-flash-high%28high%29:streamGenerateContent",
            b"{}",
            True,
        ),
        ("/v1/responses", b'{"model":"gpt-6-luna","stream":false}', False),
        ("/v1/responses", b'{"model":"gpt-6-luna"}', False),
        ("/v1/models", b'{"model":"gpt-6-luna","stream":true}', False),
        (
            "/v1beta/models/gemini-3.8-flash-high:generateContent",
            b'{"model":"gemini-3.8-flash-high"}',
            False,
        ),
        ("/v1/responses", b"not-json", False),
    ],
)
def test_requested_stream_is_limited_to_generation_sse(
    path: str, body: bytes, expected: bool
) -> None:
    assert requested_stream(path, body) is expected


def test_capacity_classifier_uses_status_and_markers_without_rewriting() -> None:
    loaded = config()
    loaded_lane = lane(loaded, "zhipu-coding-plan")
    assert is_capacity_response(503, b"", None, loaded_lane)
    chatgpt_lane = lane(loaded, "chatgpt-oauth")
    assert is_capacity_response(
        200, b'{"error":"Selected model is at capacity"}', None, chatgpt_lane
    )
    assert is_capacity_response(429, b"upstream", "7", loaded_lane)
    assert not is_capacity_response(
        500, b'{"error":"invalid request"}', None, loaded_lane
    )


def test_stream_probe_detects_late_errors_and_preserves_scope() -> None:
    probe = StreamErrorProbe(262144, lane(config(), "chatgpt-oauth"))
    benign = b'data: {"type":"response.output_text.delta","delta":"rate limit"}\r\n\r\n'
    for _ in range(5000):
        probe.feed(benign)
    assert not probe.has_error
    assert probe.scope is None
    error = (
        b'data: {"type":"response.failed",\r\n'
        b'data: "response":{"error":{"code":"model_at_capacity"}}}\r\n\r\n'
    )
    for byte in error:
        probe.feed(bytes([byte]))
    assert probe.scope == "model"
    probe.feed(b'data: {"error":{"code":"usage_limit_reached"}}')
    probe.finish()
    assert probe.scope == "lane"
    assert probe.has_error and probe.complete


def test_stream_probe_bounds_oversized_event_and_resumes_at_next_event() -> None:
    probe = StreamErrorProbe(128, lane(config(), "chatgpt-oauth"))
    probe.feed(b"data: " + b"x" * 10000)
    assert len(probe.buffer) <= 128
    assert len(probe.data) <= 128
    probe.feed(b'\n\ndata: {"error":"server_is_overloaded"}\n\n')
    probe.finish()
    assert probe.scope == "model"
    assert probe.has_error
    assert not probe.complete


@pytest.mark.parametrize("code", ["model_not_found", "authentication_error"])
def test_stream_probe_does_not_treat_known_noncapacity_error_as_overload(
    code: str,
) -> None:
    probe = StreamErrorProbe(262144, lane(config(), "chatgpt-oauth"), 503)
    probe.feed(b"data: " + json.dumps({"error": {"code": code}}).encode() + b"\n\n")
    probe.finish()
    assert probe.has_error and probe.scope is None


def test_stream_probe_records_bounded_sse_event_metadata() -> None:
    probe = StreamErrorProbe(
        4096, lane(config(), "chatgpt-oauth"), path="/v1/responses"
    )
    first = b'data: {"type":"response.output_text.delta"}\n\n'
    opaque = b'data: {"type":"vendor-private-event-91f5","secret":"hidden"}\n\n'
    terminal = (
        b'data: {"type":"response.completed","response":{"status":"completed"}}\n\n'
    )

    probe.feed(first)
    assert probe.last_event_type == "response.output_text.delta"
    probe.feed(opaque)
    assert probe.last_event_type == "other"
    assert "vendor-private-event-91f5" not in probe.last_event_type
    probe.feed(terminal)
    probe.finish()

    assert probe.bytes_received == len(first) + len(opaque) + len(terminal)
    assert probe.event_count == 3
    assert probe.last_event_type == "response.completed"
    assert probe.terminal_success


def test_stream_probe_reports_text_output_finish_without_retaining_text() -> None:
    """The journal can distinguish an answer from reasoning-only completions."""

    terminal = (
        b'data: {"type":"response.completed","response":{"status":"completed"}}\n\n'
    )
    visible = StreamErrorProbe(
        4096, lane(config(), "chatgpt-oauth"), path="/v1/responses"
    )
    visible.feed(
        b'data: {"type":"response.output_text.delta","delta":"private answer"}\n\n'
    )
    visible.feed(terminal)
    visible.finish()
    assert visible.output_finish_reason == "stop"
    assert "private answer" not in visible.output_finish_reason

    reasoning = StreamErrorProbe(
        4096, lane(config(), "chatgpt-oauth"), path="/v1/responses"
    )
    reasoning.feed(
        b'data: {"type":"response.reasoning_summary_text.delta","delta":"hidden"}\n\n'
    )
    reasoning.feed(
        b'data: {"type":"response.completed","response":{"status":"completed",'
        b'"output":[{"type":"reasoning"}]}}\n\n'
    )
    reasoning.finish()
    assert reasoning.output_finish_reason == "reasoning_only"

    # A previous complete trace must not label a new metadata-only response.
    reasoning.feed(
        b'data: {"type":"response.created","response":{"status":"in_progress"}}\n\n'
    )
    reasoning.feed(
        b'data: {"type":"response.completed","response":{"status":"completed",'
        b'"output":[{"type":"reasoning"}]}}\n\n'
    )
    reasoning.finish()
    assert reasoning.output_finish_reason == "reasoning_only"

    empty = StreamErrorProbe(
        4096, lane(config(), "chatgpt-oauth"), path="/v1/responses"
    )
    empty.feed(
        b'data: {"type":"response.completed","response":{"status":"completed",'
        b'"output":[{"type":"message","content":[{"type":"output_text",'
        b'"text":""}]}]}}\n\n'
    )
    empty.finish()
    assert empty.output_finish_reason == "empty_text"

    # Real Responses streams repeat an empty last part before the terminal
    # event; the complete trace must still report stop rather than empty_text.
    full_responses = StreamErrorProbe(
        4096, lane(config(), "chatgpt-oauth"), path="/v1/responses"
    )
    full_responses.feed(
        b'data: {"type":"response.created","response":{"status":"in_progress"}}\n\n'
        b'data: {"type":"response.output_text.delta","delta":"answer"}\n\n'
        b'data: {"type":"response.output_text.done","text":"answer"}\n\n'
        b'data: {"type":"response.output_text.delta","delta":""}\n\n'
        b'data: {"type":"response.output_text.done","text":""}\n\n'
        b'data: {"type":"response.completed","response":{"status":"completed"}}\n\n'
    )
    full_responses.finish()
    assert full_responses.output_finish_reason == "stop"

    truncated = StreamErrorProbe(
        4096, lane(config(), "chatgpt-oauth"), path="/v1/responses"
    )
    truncated.feed(b'data: {"type":"response.output_text.delta","delta":"part"}\n\n')
    truncated.feed(
        b'data: {"type":"response.incomplete","response":{"status":"incomplete",'
        b'"incomplete_details":{"reason":"max_output_tokens"}}}\n\n'
    )
    truncated.finish()
    assert truncated.output_finish_reason == "max_output_tokens"

    chat = StreamErrorProbe(
        4096, lane(config(), "zhipu-coding-plan"), path="/v1/chat/completions"
    )
    chat.feed(
        b'data: {"choices":[{"delta":{"content":"answer"},'
        b'"finish_reason":"length"}]}\n\n'
    )
    chat.feed(b"data: [DONE]\n\n")
    chat.finish()
    assert chat.output_finish_reason == "length"

    claude = StreamErrorProbe(
        4096, lane(config(), "antigravity-oauth"), path="/v1/messages"
    )
    claude.feed(
        b'data: {"type":"content_block_delta","delta":{"type":"text_delta",'
        b'"text":"private answer"}}\n\n'
    )
    claude.feed(
        b'data: {"type":"message_delta","delta":{"stop_reason":"max_tokens"}}\n\n'
    )
    claude.finish()
    assert claude.output_finish_reason == "max_tokens"

    real_shape = StreamErrorProbe(
        65536, lane(config(), "chatgpt-oauth"), path="/v1/responses"
    )
    footer = "x" * 120000
    real_shape.feed(
        b'data: {"type":"response.created","response":{"status":"in_progress"}}\n\n'
    )
    real_shape.feed(b'data: {"type":"response.output_text.delta","delta":"answer"}\n\n')
    real_shape.finish()
    real_shape.feed(
        b'data: {"type":"response.output_text.done","text":"answer","footer":"'
        + footer.encode()
        + b'"}\n\n'
    )
    real_shape.feed(
        b'data: {"type":"response.completed","response":{"status":"completed",'
        b'"output":[{"type":"message","content":[{"type":"output_text",'
        b'"text":"answer"}]}]}}\n\n'
    )
    real_shape.finish()
    assert real_shape.output_finish_reason == "stop"

    assert (
        completed_response_text_state(
            {
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": "answer"}],
                    }
                ],
            }
        )
        == "text"
    )
    assert (
        completed_response_text_state(
            {
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": "  "}],
                    }
                ],
            }
        )
        == "empty"
    )
    assert (
        completed_response_text_state(
            {
                "status": "completed",
                "output": [
                    {"type": "reasoning", "summary": [{"type": "summary_text"}]}
                ],
            }
        )
        == "reasoning_only"
    )
    without_text = StreamErrorProbe(
        4096, lane(config(), "chatgpt-oauth"), path="/v1/responses"
    )
    without_text.feed(
        b'data: {"type":"response.output_item.done","item":{"type":"reasoning"}}\n\n'
    )
    without_text.feed(
        b'data: {"type":"response.completed","response":{"status":"completed",'
        b'"output":[{"type":"reasoning"}]}}\n\n'
    )
    without_text.finish()
    assert without_text.output_finish_reason == "reasoning_only"


def test_protocol_result_reason_distinguishes_terminal_and_safe_failure_classes() -> (
    None
):
    loaded = config()
    chat_lane = lane(loaded, "chatgpt-oauth")
    helper = MODULE["protocol_result_reason"]

    completed = StreamErrorProbe(1024, chat_lane, path="/v1/responses")
    completed.feed(
        b'data: {"type":"response.completed","response":{"status":"completed"}}\n\n'
    )
    completed.finish()
    assert (
        helper(
            status=200,
            successful=True,
            capacity_error=False,
            client_lost=False,
            stream_probe=completed,
            body_prefix=b"",
            lane_name="chatgpt-oauth",
        )
        == "completed"
    )

    missing = StreamErrorProbe(1024, chat_lane, path="/v1/responses")
    missing.feed(b'data: {"type":"response.output_text.delta"}\n\n')
    missing.finish()
    assert (
        helper(
            status=200,
            successful=False,
            capacity_error=False,
            client_lost=False,
            stream_probe=missing,
            body_prefix=b"",
            lane_name="chatgpt-oauth",
        )
        == "missing_terminal"
    )

    malformed = StreamErrorProbe(1024, chat_lane, path="/v1/responses")
    malformed.feed(b"data: {not-json}\n\n")
    malformed.finish()
    assert (
        helper(
            status=200,
            successful=False,
            capacity_error=False,
            client_lost=False,
            stream_probe=malformed,
            body_prefix=b"",
            lane_name="chatgpt-oauth",
        )
        == "malformed_event"
    )

    assert (
        helper(
            status=503,
            successful=False,
            capacity_error=True,
            client_lost=False,
            stream_probe=None,
            body_prefix=b"",
            lane_name="chatgpt-oauth",
        )
        == "capacity"
    )
    assert (
        helper(
            status=200,
            successful=False,
            capacity_error=False,
            client_lost=True,
            stream_probe=None,
            body_prefix=b"",
            lane_name="chatgpt-oauth",
        )
        == "client_disconnect"
    )


def test_lane_early_probe_respects_model_retry_after(monkeypatch: Any) -> None:
    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    state = LaneState(lane(config(), "chatgpt-oauth"))
    failed = state.acquire(model="gpt-6-luna")
    state.release(failed, capacity_error=True, retry_after=3600, capacity_scope="model")
    for _ in range(2):
        failed = state.acquire(model="gpt-6.1-sol")
        state.release(failed, capacity_error=True, retry_after=None)
    clock[0] += 36
    blocked = state.acquire(model="gpt-6-luna")
    assert not blocked.admitted and blocked.reason == "model_cooldown"
    assert blocked.retry_after == 3564
    assert state.inflight == 0 and not state.probe_inflight
    sibling = state.acquire(model="gpt-6.1-sol")
    assert sibling.admitted and sibling.reason == "early_probe"
    state.release(sibling, capacity_error=False, retry_after=None)
    assert not state.acquire(model="gpt-6-luna").admitted
    clock[0] += 3565
    recovered = state.acquire(model="gpt-6-luna")
    assert recovered.admitted
    state.release(recovered, capacity_error=False, retry_after=None)


def test_retry_after_accepts_seconds_and_http_date() -> None:
    assert parse_retry_after("12") == 12
    assert parse_retry_after("0") == 1
    now = datetime.now(timezone.utc).timestamp()
    future = datetime.now(timezone.utc) + timedelta(seconds=4)
    value = parse_retry_after(future.strftime("%a, %d %b %Y %H:%M:%S GMT"), now)
    assert value in {3, 4}
    assert parse_retry_after("not-a-date") is None


def test_lane_absorbs_a_lone_blip_and_opens_after_a_proven_streak() -> None:
    # A single upstream blip must not black out the lane. The upstream
    # advertises transient `server_is_overloaded` 503s that clear within
    # seconds, so the breaker waits for a consecutive streak before opening.
    loaded = config()
    # A cooldown shorter than the queue budget is now held rather than bounced,
    # so pin the budget low here to keep exercising the outright-refusal path.
    state = LaneState({**lane(loaded, "chatgpt-oauth"), "queue_timeout_seconds": 5})

    first = state.acquire()
    assert first.admitted
    state.release(first, capacity_error=True, retry_after=None)
    after_blip = state.acquire()
    assert after_blip.admitted
    assert state.snapshot()["cooldown_remaining"] == 0

    # The second consecutive failure is a proven outage: the breaker opens.
    state.release(after_blip, capacity_error=True, retry_after=None)
    blocked = state.acquire()
    assert not blocked.admitted
    assert blocked.reason == "cooldown"
    assert blocked.retry_after >= 1

    state.open_until = time.monotonic() - 1
    probe = state.acquire()
    assert probe.admitted and probe.probe
    queued: list[Any] = []
    waiter = threading.Thread(target=lambda: queued.append(state.acquire()))
    waiter.start()
    deadline = time.monotonic() + 2
    while state.pending != 1 and time.monotonic() < deadline:
        time.sleep(0.005)
    assert state.pending == 1
    assert not queued
    state.release(probe, capacity_error=False, retry_after=None)
    waiter.join(timeout=2)
    assert not waiter.is_alive()
    assert len(queued) == 1
    recovered = queued[0]
    assert recovered.admitted and not recovered.probe
    state.release(recovered, capacity_error=False, retry_after=None)


def test_lane_resets_the_failure_streak_after_a_success() -> None:
    # A success between two failures means the outage never materialised, so
    # the streak restarts and the breaker stays shut.
    loaded = config()
    state = LaneState(lane(loaded, "chatgpt-oauth"))

    first = state.acquire()
    state.release(first, capacity_error=True, retry_after=None)
    second = state.acquire()
    assert second.admitted
    state.release(second, capacity_error=False, retry_after=None)
    assert state.snapshot()["failure_streak"] == 0

    third = state.acquire()
    state.release(third, capacity_error=True, retry_after=None)
    assert state.snapshot()["cooldown_remaining"] == 0


def test_upstream_retry_after_opens_the_breaker_on_first_failure(
    monkeypatch: Any,
) -> None:
    # An upstream that advertises Retry-After is explicitly telling us to back
    # off, so honour it immediately instead of waiting for the streak.
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    loaded = config()
    state = LaneState(lane(loaded, "zhipu-coding-plan"))
    lease = state.acquire()
    assert lease.admitted
    state.release(lease, capacity_error=True, retry_after=45)
    snapshot = state.snapshot()
    assert snapshot["failure_streak"] == 1
    assert 1 <= snapshot["cooldown_remaining"] <= 45

    # A cooldown longer than the queue budget cannot be waited out, so the
    # arrival is refused outright with the advertised window.
    refused_state = LaneState(
        {**lane(loaded, "zhipu-coding-plan"), "queue_timeout_seconds": 1}
    )
    refused_state.open_until = clock[0] + 45
    refused_state.failure_streak = 1
    refused_state._next_probe_at = clock[0] + 1e9
    refused = refused_state.acquire()
    assert not refused.admitted
    assert refused.reason == "cooldown"
    assert refused.retry_after == 45

    # A cooldown that fits the budget is held instead of bounced: the arrival
    # waits the advertised backoff out and is then admitted as the recovery
    # probe, so the client never receives a 429 it cannot wait out.
    held = LaneState(lane(loaded, "zhipu-coding-plan"))
    held.open_until = clock[0] + 45
    held.failure_streak = 1
    held._next_probe_at = clock[0] + 1e9
    original_wait = held._condition.wait

    def advance(timeout: float | None = None) -> bool:
        clock[0] = 145.0  # the advertised window has passed
        held._next_probe_at = 0.0
        return True

    held._condition.wait = advance
    try:
        admitted = held.acquire()
    finally:
        held._condition.wait = original_wait
    assert admitted.admitted and admitted.probe
    assert admitted.waited_ms >= 45_000
    assert held.pending == 0


def test_cooldown_holds_a_fitting_arrival_instead_of_bouncing_it(
    monkeypatch: Any,
) -> None:
    """A cooldown shorter than the queue budget must not become a client 429.

    The observed client does not wait out a Retry-After -- it fails the whole
    turn -- so the gateway holds the request and sends it once the window
    opens. That protects the upstream exactly as much as the advertised
    backoff would, without spending the client's retry budget.
    """
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    state = LaneState(lane(config(), "chatgpt-oauth"))
    state.open_until = clock[0] + 40
    state._next_probe_at = clock[0] + 1e9
    state.failure_streak = 1
    original_wait = state._condition.wait

    def advance(timeout: float | None = None) -> bool:
        clock[0] = 140.0  # the advertised window has now elapsed
        state._next_probe_at = 0.0
        return True

    state._condition.wait = advance
    try:
        lease = state.acquire()
    finally:
        state._condition.wait = original_wait
    assert lease.admitted and lease.probe
    assert lease.waited_ms >= 40_000
    assert state.pending == 0


def test_long_local_cooldown_waits_for_eligible_early_probe(monkeypatch: Any) -> None:
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    state = LaneState(lane(config(), "chatgpt-oauth"))
    state.open_until = 1000.0
    state._next_probe_at = 110.0
    state.failure_streak = 6

    def advance(timeout: float | None = None) -> bool:
        clock[0] = 110.0
        return True

    monkeypatch.setattr(state._condition, "wait", advance)
    admitted = state.acquire()
    assert admitted.admitted and admitted.probe
    assert admitted.waited_ms == 10_000
    assert state.pending == 0
    assert state.inflight == 1
    state.release(admitted, capacity_error=False, retry_after=None)
    assert state.snapshot()["cooldown_remaining"] == 0


def test_lane_probes_only_a_locally_chosen_cooldown_early() -> None:
    loaded = config()
    loaded_lane = dict(lane(loaded, "chatgpt-oauth"))
    # Keep the next probe beyond the waiter's queue budget so this assertion
    # does not race a legitimate second probe under a busy test runner.
    loaded_lane["early_probe_interval_seconds"] = 1.0
    loaded_lane["queue_timeout_seconds"] = 0.5
    state = LaneState(loaded_lane)

    lease = state.acquire()
    state.release(lease, capacity_error=True, retry_after=None)
    lease = state.acquire()
    state.release(lease, capacity_error=True, retry_after=None)
    assert state.snapshot()["cooldown_remaining"] > 55

    # Inside the first interval the client still sees an honest cooldown
    # rejection carrying the advertised window.
    blocked = state.acquire()
    assert not blocked.admitted
    assert blocked.reason == "cooldown"
    assert blocked.retry_after >= 55

    # After one interval the lane verifies recovery with a single probe.
    time.sleep(1.1)
    probe = state.acquire()
    assert probe.admitted and probe.probe
    # Concurrent demand during the probe waits in the bounded queue instead of
    # becoming a fast half_open_probe 429. A failed probe keeps the breaker
    # open and the waiter eventually receives the normal queue-timeout result.
    during: list[Any] = []
    waiter = threading.Thread(target=lambda: during.append(state.acquire()))
    waiter.start()
    deadline = time.monotonic() + 2
    while state.pending != 1 and time.monotonic() < deadline:
        time.sleep(0.005)
    assert state.pending == 1
    state.release(probe, capacity_error=True, retry_after=None)
    waiter.join(timeout=2)
    assert not waiter.is_alive()
    assert len(during) == 1
    assert not during[0].admitted
    assert during[0].reason == "queue_timeout"
    # The shed must describe the lane's next recheck, not a 1s "retry now"
    # that would only re-queue the client for another full budget.
    assert during[0].retry_after > 1
    assert state.snapshot()["cooldown_remaining"] > 0

    # A successful probe heals the lane immediately.
    time.sleep(1.1)
    healed = state.acquire()
    assert healed.admitted and healed.probe
    state.release(healed, capacity_error=False, retry_after=None)
    normal = state.acquire()
    assert normal.admitted and not normal.probe
    state.release(normal, capacity_error=False, retry_after=None)


def test_explicit_retry_after_is_capped_and_not_bypassed_by_early_probe(
    monkeypatch: Any,
) -> None:
    real_monotonic = time.monotonic
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    loaded = config()
    state = LaneState(lane(loaded, "chatgpt-oauth"))
    lease = state.acquire()
    state.release(lease, capacity_error=True, retry_after=100000)
    max_retry_after = lane(loaded, "chatgpt-oauth")["retry_after_max_seconds"]
    assert state.snapshot()["cooldown_remaining"] <= max_retry_after

    # A provider value inside the safety bound is still honoured in full; the
    # early probe must not bypass it.
    clock[0] = 86300.0
    refused = state.acquire()
    assert not refused.admitted
    assert refused.reason == "cooldown"

    # Once the bounded window opens, the next arrival becomes the recovery
    # probe.  The old implementation would have kept this blocked for the
    # unbounded 100000-second provider value.
    clock[0] = 86501.0
    held: list[Any] = []
    waiter = threading.Thread(target=lambda: held.append(state.acquire()))
    waiter.start()
    deadline = real_monotonic() + 2
    while not held and real_monotonic() < deadline:
        time.sleep(0.005)
    waiter.join(timeout=3)
    assert not waiter.is_alive()
    assert len(held) == 1
    assert held[0].admitted and held[0].probe


def test_mirror_probe_verifies_recovery_inside_server_window(monkeypatch: Any) -> None:
    """2026-11-21: one Antigravity 429 carrying Retry-After 17504 latched the
    shared lane for the whole advertised window while sibling traffic was
    still being served seconds later. A mirror-probe lane re-tests recovery
    one request at a time on its configured cadence, and the cooldown
    rejection advertises the next recheck slot so a client retry rides the
    probe instead of sleeping out the window."""
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    state = LaneState(lane(config(), "antigravity-oauth"))
    lease = state.acquire()
    state.release(lease, capacity_error=True, retry_after=17504)
    assert state.snapshot()["cooldown_remaining"] == 17504

    # Inside the window the client is pointed at the next recheck slot, not
    # at the end of the mirrored window.
    blocked = state.acquire()
    assert not blocked.admitted
    assert blocked.reason == "cooldown"
    assert blocked.retry_after == 600

    # The slot re-tests recovery with a single reset probe.
    clock[0] += 600
    probe = state.acquire()
    assert probe.admitted and probe.probe and probe.reset_probe
    assert probe.reason == "mirror_probe"

    # A surviving probe clears the mirrored window immediately.
    state.release(probe, capacity_error=False, retry_after=None)
    snapshot = state.snapshot()
    assert snapshot["cooldown_active"] is False
    assert snapshot["server_retry_after_remaining"] == 0
    normal = state.acquire()
    assert normal.admitted and not normal.probe
    state.release(normal, capacity_error=False, retry_after=None)


def test_mirror_probe_failure_remirrors_and_rearms_cadence(monkeypatch: Any) -> None:
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    state = LaneState(lane(config(), "antigravity-oauth"))
    lease = state.acquire()
    state.release(lease, capacity_error=True, retry_after=17504)

    clock[0] += 600
    probe = state.acquire()
    assert probe.admitted and probe.reason == "mirror_probe"
    state.release(probe, capacity_error=True, retry_after=900)

    # A failed probe re-mirrors the upstream window (never shortens it) and
    # re-arms the cadence, so the probe rate stays bounded no matter how long
    # the upstream claims to be busy.
    assert state.snapshot()["cooldown_remaining"] == 16904
    blocked = state.acquire()
    assert not blocked.admitted
    assert blocked.reason == "cooldown"
    assert blocked.retry_after == 600


def test_mirror_probe_disabled_keeps_the_blind_window(monkeypatch: Any) -> None:
    """Lanes that omit the key keep the strict historical contract: the
    rejection advertises the mirrored window end and nothing probes early."""
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    disabled = {
        key: value
        for key, value in lane(config(), "antigravity-oauth").items()
        if key != "mirror_probe_interval_seconds"
    }
    state = LaneState(disabled)
    lease = state.acquire()
    state.release(lease, capacity_error=True, retry_after=17504)

    blocked = state.acquire()
    assert not blocked.admitted
    assert blocked.reason == "cooldown"
    assert blocked.retry_after == 17504

    clock[0] += 600
    still_blocked = state.acquire()
    assert not still_blocked.admitted
    assert still_blocked.reason == "cooldown"


def test_mirror_probe_lane_queues_a_fitting_arrival_for_the_recheck_slot(
    monkeypatch: Any,
) -> None:
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    state = LaneState(lane(config(), "antigravity-oauth"))
    state.release(state.acquire(), capacity_error=True, retry_after=17504)

    # An arrival whose queue budget reaches the recheck slot waits for it
    # instead of being bounced for the whole window; the FIFO head rides the
    # probe (same contract as the non-strict early probe, 074815a).
    clock[0] = 660.0
    held: list[Any] = []
    waiter = threading.Thread(target=lambda: held.append(state.acquire()))
    waiter.start()
    deadline = time.monotonic() + 2
    while state.pending != 1 and time.monotonic() < deadline:
        time.sleep(0.005)
    assert state.pending == 1
    clock[0] = 700.0
    waiter.join(timeout=3)
    assert not waiter.is_alive()
    assert len(held) == 1
    assert held[0].admitted and held[0].probe
    assert held[0].reason == "mirror_probe"
    state.release(held[0], capacity_error=False, retry_after=None)


def test_mirror_probe_never_runs_under_an_operator_hold(monkeypatch: Any) -> None:
    """A hold describes the account itself (enforcement or review), so the
    mirror-probe cadence must not turn client demand into upstream traffic."""
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    state = LaneState(lane(config(), "antigravity-oauth"))
    lease = state.acquire()
    state.release(
        lease,
        capacity_error=False,
        retry_after=None,
        successful=False,
        hold_reason="account_restricted",
    )
    clock[0] += 600
    assert state.acquire().reason == "operator_review_required"


def test_mirror_probe_cadence_survives_a_restart_inside_the_window(
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    clock = [100.0]
    wall = [2000000000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "time", lambda: wall[0])
    loaded_lane = dict(lane(config(), "antigravity-oauth"))
    path = risk_state_path(tmp_path)
    state = LaneState(loaded_lane, path)
    state.release(state.acquire(), capacity_error=True, retry_after=17504)
    clock[0] += 5
    wall[0] += 5

    # A restart inside an unverified window must not turn the first client
    # request into an immediate probe; the next recheck waits one interval.
    restarted = LaneState(loaded_lane, path)
    blocked = restarted.acquire()
    assert not blocked.admitted
    assert blocked.reason == "cooldown"
    assert blocked.retry_after == 600


def test_config_rejects_unsafe_mirror_probe_intervals(tmp_path: Path) -> None:
    raw_config = json.loads(
        ROUTE_MANIFEST_PATH.with_name("cpa-admission.json").read_text(encoding="utf-8")
    )
    manifest = json.loads(ROUTE_MANIFEST_PATH.read_text(encoding="utf-8"))
    antigravity = next(
        item for item in raw_config["lanes"] if item["name"] == "antigravity-oauth"
    )
    for bad, message in (("600", "positive number"), (10, "at least 30")):
        antigravity["mirror_probe_interval_seconds"] = bad
        drifted = json.loads(json.dumps(raw_config))
        config_path = tmp_path / "cpa-admission.json"
        manifest_path = tmp_path / "cpa_provider_routes.json"
        config_path.write_text(json.dumps(drifted), encoding="utf-8")
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with pytest.raises(ValueError, match=message):
            load_config(config_path, route_manifest_path=manifest_path)


def test_model_capacity_verdict_parks_only_the_requested_model(
    monkeypatch: Any,
) -> None:
    """2026-11-21 17:13Z: one opus 429 (Retry-After 17504) froze the whole
    lane -- including never-used argon -- for the advertised ~4.9h while
    sibling traffic was still being served seconds later. The generic Google
    quota verdict now parks exactly the requested model, and the rejection
    points at the mirror cadence's recheck slot instead of the advertised
    end, so a client retry rides the probe."""
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    state = LaneState(lane(config(), "antigravity-oauth"))
    lease = state.acquire(model="claude-opus-5-5-high")
    state.release(
        lease,
        capacity_error=True,
        retry_after=17504,
        capacity_scope="model",
    )

    # The lane itself stays open for siblings...
    sibling = state.acquire(model="gemini-4-argon-high")
    assert sibling.admitted and not sibling.probe
    state.release(sibling, capacity_error=False, retry_after=None)

    # ...while the failing model is refused at the next recheck slot.
    blocked = state.acquire(model="claude-opus-5-5-high")
    assert not blocked.admitted
    assert blocked.reason == "model_cooldown"
    assert blocked.retry_after == 600

    # The slot re-tests that one model, and a surviving probe clears it.
    clock[0] += 600
    probe = state.acquire(model="claude-opus-5-5-high")
    assert probe.admitted and probe.probe and probe.model_probe
    assert probe.reason == "model_half_open"
    state.release(probe, capacity_error=False, retry_after=None)
    normal = state.acquire(model="claude-opus-5-5-high")
    assert normal.admitted and not normal.probe
    state.release(normal, capacity_error=False, retry_after=None)


def test_model_capacity_failure_remirrors_and_rearms_the_cadence(
    monkeypatch: Any,
) -> None:
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    state = LaneState(lane(config(), "antigravity-oauth"))
    state.release(
        state.acquire(model="claude-opus-5-5-high"),
        capacity_error=True,
        retry_after=17504,
        capacity_scope="model",
    )

    clock[0] += 600
    probe = state.acquire(model="claude-opus-5-5-high")
    assert probe.admitted and probe.reason == "model_half_open"
    state.release(
        probe,
        capacity_error=True,
        retry_after=900,
        capacity_scope="model",
    )

    # A failed probe re-mirrors the upstream window (never shortens it) and
    # re-arms the cadence, so the per-model probe rate stays bounded.
    blocked = state.acquire(model="claude-opus-5-5-high")
    assert not blocked.admitted
    assert blocked.reason == "model_cooldown"
    assert blocked.retry_after == 600
    # The sibling still rides free while the failing model is parked.
    sibling = state.acquire(model="gemini-4-argon-high")
    assert sibling.admitted
    state.release(sibling, capacity_error=False, retry_after=None)


def test_model_capacity_hint_shorter_than_the_cadence_keeps_its_deadline(
    monkeypatch: Any,
) -> None:
    """A 30s hint (the MODEL_CAPACITY_EXHAUSTED shape from upstream #7884)
    must not be stretched to the 600s cadence: the bound is the hint itself,
    so the envelope and the probe slot both land at the hint's deadline."""
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    state = LaneState(lane(config(), "antigravity-oauth"))
    state.release(
        state.acquire(model="gemini-4-hydrogen-xhigh"),
        capacity_error=True,
        retry_after=30,
        capacity_scope="model",
    )
    blocked = state.acquire(model="gemini-4-hydrogen-xhigh")
    assert not blocked.admitted
    assert blocked.reason == "model_cooldown"
    assert blocked.retry_after == 30
    # Inside the hint the model stays parked...
    clock[0] += 29
    still_blocked = state.acquire(model="gemini-4-hydrogen-xhigh")
    assert not still_blocked.admitted
    assert still_blocked.reason == "model_cooldown"
    # ...and at the hint's own deadline the window is simply over: normal
    # admission, no probe needed (the hint was its own bound, never a
    # stretched 600s cadence).
    clock[0] += 1
    normal = state.acquire(model="gemini-4-hydrogen-xhigh")
    assert normal.admitted and not normal.probe
    state.release(normal, capacity_error=False, retry_after=None)


def test_quota_reset_probe_can_heal_before_old_server_deadline(
    monkeypatch: Any,
) -> None:
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    state = LaneState(lane(config(), "chatgpt-oauth"))
    lease = state.acquire()
    state.release(lease, capacity_error=True, retry_after=3600)
    assert not state.acquire().admitted
    generation = state.snapshot()["failure_generation"]
    assert state.acquire_after_reset(generation - 1).reason == "stale_generation"
    probe = state.acquire_after_reset(generation)
    assert probe.admitted and probe.probe and probe.reset_probe
    assert state.acquire_after_reset(generation).reason == "busy"
    state.release(probe, capacity_error=False, retry_after=None)
    assert state.snapshot()["cooldown_remaining"] == 0
    assert state.snapshot()["server_retry_after_remaining"] == 0
    normal = state.acquire()
    assert normal.admitted and not normal.probe
    state.release(normal, capacity_error=False, retry_after=None)


def test_failed_reset_probe_preserves_backoff_and_limits_repetition(
    monkeypatch: Any,
) -> None:
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    state = LaneState(lane(config(), "chatgpt-oauth"))
    lease = state.acquire()
    state.release(lease, capacity_error=True, retry_after=3600)
    generation = state.snapshot()["failure_generation"]
    probe = state.acquire_after_reset(generation)
    state.release(probe, capacity_error=False, retry_after=None, successful=False)
    assert state.snapshot()["cooldown_remaining"] == 3600
    assert state.acquire_after_reset(generation).reason == "reset_probe_throttled"
    clock[0] = 401.0
    probe = state.acquire_after_reset(generation)
    state.release(probe, capacity_error=True, retry_after=7200)
    assert state.snapshot()["cooldown_remaining"] == 7200
    assert state.acquire_after_reset(generation).reason == "stale_generation"
    assert not state.acquire().admitted


def test_reset_probe_success_cannot_clear_a_newer_capacity_event(
    monkeypatch: Any,
) -> None:
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    state = LaneState(lane(config(), "chatgpt-oauth"))
    lease = state.acquire()
    state.release(lease, capacity_error=True, retry_after=3600)
    probe = state.acquire_after_reset(state.snapshot()["failure_generation"])
    newer = MODULE["Lease"](True, "admitted", 0)
    state.release(newer, capacity_error=True, retry_after=7200)
    state.release(probe, capacity_error=False, retry_after=None)
    assert state.snapshot()["cooldown_remaining"] == 7200
    assert state.snapshot()["failure_streak"] == 2


def test_reset_probe_refuses_a_lane_with_outstanding_work() -> None:
    state = LaneState(lane(config(), "chatgpt-oauth"))
    first = state.acquire()
    held = state.acquire()
    state.release(first, capacity_error=True, retry_after=3600)
    assert (
        state.acquire_after_reset(state.snapshot()["failure_generation"]).reason
        == "busy"
    )
    state.release(held, capacity_error=False, retry_after=None)
    state.pending = 1
    assert (
        state.acquire_after_reset(state.snapshot()["failure_generation"]).reason
        == "busy"
    )
    state.pending = 0


def test_reset_probe_requires_completed_output_not_just_http_success() -> None:
    completed = MODULE["completed_reset_probe"]
    good = {
        "status": "completed",
        "output": [
            {"type": "message", "content": [{"type": "output_text", "text": "OK"}]}
        ],
    }
    assert completed(json.dumps(good).encode())
    for bad in (
        {**good, "status": "incomplete"},
        {**good, "error": {"type": "usage_limit_reached"}},
        {**good, "output": []},
        {"output_text": "OK"},
        {"status": "completed", "output": [None]},
        {"status": "completed", "output": None},
    ):
        assert not completed(json.dumps(bad).encode())
    assert not completed(b"data: " + json.dumps(good).encode())


def test_unsuccessful_probe_preserves_cooldown(monkeypatch: Any) -> None:
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    state = LaneState({**lane(config(), "chatgpt-oauth"), "queue_timeout_seconds": 1})
    for _ in range(2):
        lease = state.acquire()
        state.release(lease, capacity_error=True, retry_after=None)
    clock[0] = 136.0
    probe = state.acquire()
    assert probe.probe
    state.release(probe, capacity_error=False, retry_after=None, successful=False)
    assert state.snapshot()["cooldown_remaining"] == 24
    assert state.snapshot()["failure_streak"] == 2
    # The remaining cooldown exceeds this lane's queue budget, so the arrival
    # is refused outright instead of being held.
    assert not state.acquire().admitted


def test_half_open_probe_respects_inflight_bound() -> None:
    loaded_lane = dict(lane(config(), "chatgpt-oauth"))
    loaded_lane["max_inflight"] = 1
    loaded_lane["queue_timeout_seconds"] = 0.02
    state = LaneState(loaded_lane)
    held = state.acquire()
    state.open_until = time.monotonic() - 1
    rejected = state.acquire()
    assert not rejected.admitted
    assert rejected.reason == "queue_timeout"
    assert state.inflight == 1
    assert not state.probe_inflight
    state.release(held, capacity_error=False, retry_after=None)


def test_successful_probe_does_not_clear_newer_retry_after(monkeypatch: Any) -> None:
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    # A one-second budget keeps the final arrival on the outright-refusal path
    # instead of holding it for the whole cooldown.
    state = LaneState({**lane(config(), "chatgpt-oauth"), "queue_timeout_seconds": 1})
    first = state.acquire()
    concurrent = state.acquire()
    state.release(first, capacity_error=True, retry_after=None)
    second = state.acquire()
    state.release(second, capacity_error=True, retry_after=None)
    clock[0] = 136.0
    probe = state.acquire()
    assert probe.admitted and probe.probe
    state.release(concurrent, capacity_error=True, retry_after=60)
    state.release(probe, capacity_error=False, retry_after=None)
    assert state.snapshot()["cooldown_remaining"] == 60
    assert state.snapshot()["failure_streak"] == 3
    assert not state.acquire().admitted


def test_new_arrival_cannot_overtake_a_queued_request() -> None:
    loaded_lane = dict(lane(config(), "chatgpt-oauth"))
    loaded_lane["max_pending"] = 1
    loaded_lane["queue_timeout_seconds"] = 1
    state = LaneState(loaded_lane)
    held = [state.acquire() for _ in range(loaded_lane["max_inflight"])]
    results: list[Any] = []
    waiter = threading.Thread(target=lambda: results.append(state.acquire()))
    newcomer = None
    waiter.start()
    try:
        deadline = time.monotonic() + 2
        while state.pending != 1 and time.monotonic() < deadline:
            time.sleep(0.005)
        assert state.pending == 1
        with state._condition:
            state.release(held.pop(), capacity_error=False, retry_after=None)
            newcomer = state.acquire()
        assert not newcomer.admitted
        assert newcomer.reason == "busy"
    finally:
        if newcomer is not None and newcomer.admitted:
            state.release(newcomer, capacity_error=False, retry_after=None)
        waiter.join(timeout=2)
        for acquired in held + results:
            if acquired.admitted:
                state.release(acquired, capacity_error=False, retry_after=None)
    assert not waiter.is_alive()
    assert len(results) == 1
    assert results[0].admitted
    assert state.pending == 0


def test_queued_request_is_not_admitted_after_its_deadline(monkeypatch: Any) -> None:
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    loaded_lane = dict(lane(config(), "chatgpt-oauth"))
    loaded_lane["queue_timeout_seconds"] = 1
    state = LaneState(loaded_lane)
    held = [state.acquire() for _ in range(loaded_lane["max_inflight"])]

    def expire_and_release(timeout: float) -> None:
        clock[0] = 102.0
        state.release(held.pop(), capacity_error=False, retry_after=None)

    monkeypatch.setattr(state._condition, "wait", expire_and_release)
    rejected = state.acquire()
    assert not rejected.admitted
    assert rejected.reason == "queue_timeout"
    assert state.pending == 0
    for acquired in held:
        state.release(acquired, capacity_error=False, retry_after=None)


def test_queued_request_leaves_when_new_cooldown_exceeds_deadline(
    monkeypatch: Any,
) -> None:
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    loaded_lane = lane(config(), "chatgpt-oauth")
    state = LaneState(loaded_lane)
    held = [state.acquire() for _ in range(loaded_lane["max_inflight"])]

    def open_cooldown(timeout: float) -> None:
        if held:
            clock[0] += 10
            state.release(held.pop(), capacity_error=True, retry_after=306)
            state.release(held.pop(), capacity_error=False, retry_after=None)
        else:
            clock[0] = 220.0

    monkeypatch.setattr(state._condition, "wait", open_cooldown)
    rejected = state.acquire(model="gpt-6.1-sol")
    assert not rejected.admitted
    assert rejected.reason == "cooldown"
    assert rejected.retry_after == 306
    assert rejected.waited_ms == 10_000
    assert state.pending == 0


def test_shed_rejection_advertises_the_next_lane_recheck(monkeypatch: Any) -> None:
    """A shed must not advertise a 1s retry.

    A request that already burned its whole queue budget is only re-queued by
    an immediate retry, so the advertised interval has to describe when the
    lane will actually re-evaluate: the later of the cooldown expiry and the
    next probe slot, with the probe cadence as a floor.
    """
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    state = LaneState(lane(config(), "chatgpt-oauth"))

    # Healthy lane, nothing scheduled: the probe cadence is the floor.
    assert state._shed_retry_after(clock[0]) == 35

    # A cooldown longer than the cadence is the honest answer.
    state.open_until = clock[0] + 45
    assert state._shed_retry_after(clock[0]) == 45

    # A pending probe slot beyond the cooldown also delays the next recheck.
    state.open_until = clock[0] + 5
    state._next_probe_at = clock[0] + 40
    assert state._shed_retry_after(clock[0]) == 40


def test_capacity_classifier_ignores_generated_text_and_routing_errors() -> None:
    loaded_lane = lane(config(), "chatgpt-oauth")
    for body in (
        b'{"output_text":"Explain rate limit and server_is_overloaded"}',
        b'data: {"type":"response.output_text.delta","delta":"rate limit"}\n\n',
    ):
        assert not is_capacity_response(200, body, None, loaded_lane)
    assert not is_capacity_response(
        503, b'{"error":{"code":"model_not_found"}}', None, loaded_lane
    )
    assert is_capacity_response(
        200,
        b'data: {"type":"response.failed","response":{"error":{"code":"server_is_overloaded"}}}\n\n',
        None,
        loaded_lane,
    )


def test_capacity_scope_separates_model_signals_from_credential_signals() -> None:
    # Measured 2026-10-10: a `gpt-6-luna` capacity event parked the whole
    # `chatgpt-oauth` lane, so the next `gpt-6.1-sol` request was refused with
    # `retry_after=471` even though the credential had served it seconds
    # earlier. Only a marker that names a model may be model-scoped; everything
    # that describes the credential or the account stays lane-scoped.
    loaded = config()
    chatgpt = lane(loaded, "chatgpt-oauth")
    assert (
        capacity_scope(200, b'{"error":"Selected model is at capacity"}', None, chatgpt)
        == "model"
    )
    assert capacity_scope(429, b'{"error":"model_at_capacity"}', None, chatgpt) == (
        "model"
    )
    assert (
        capacity_scope(503, b'{"error":{"code":"server_is_overloaded"}}', None, chatgpt)
        == "model"
    )
    # Mixed evidence must fail closed to the credential scope: a model marker
    # cannot override an account-level quota/rate-limit marker in the same response.
    assert (
        capacity_scope(
            429,
            b'{"error":{"code":"usage_limit_reached",'
            b'"message":"Selected model is at capacity"}}',
            None,
            chatgpt,
        )
        == "lane"
    )
    assert capacity_scope(429, b'{"error":"usage_limit_reached"}', None, chatgpt) == (
        "lane"
    )
    assert capacity_scope(429, b"upstream", "7", chatgpt) == "lane"
    assert (
        capacity_scope(400, b'{"error":{"code":"model_not_found"}}', None, chatgpt)
        is None
    )
    # 2026-11-14: the core wraps the upstream body into an
    # `upstream <status>: {json}` message, whose embedded quotes land
    # escaped inside the extracted error dump; the wrapped shape must stay
    # exempt from lane scoping too, otherwise a synthesized 503 + huge
    # Retry-After around a model_not_found 400 parks the whole lane for
    # half-day windows (the 2026-11-13 chatgpt-oauth parks rode this gap).
    assert (
        capacity_scope(
            503,
            b'{"error":{"message":"upstream 400: {\\"code\\":\\"model_not_found\\",'
            b'\\"message\\":\\"not supported when using Codex with a ChatGPT '
            b'account\\"}"}}',
            "25902",
            chatgpt,
        )
        is None
    )
    assert (
        capacity_scope(
            503,
            b'{"error":{"message":"not supported when using Codex with a ChatGPT '
            b'account"}}',
            "25902",
            chatgpt,
        )
        is None
    )
    # Second gap (2026-11-14 review): the chatgpt lane does not unwrap the CPA
    # prose wrapper at all (protocol_errors unwraps integer WorkBuddy codes
    # only), so a pure-prose body yields no error entries and the dump is
    # empty; the raw-body scan must still reach the exemption.
    assert (
        capacity_scope(
            503,
            b'upstream 400: {"code":"model_not_found",'
            b'"message":"not supported when using Codex with a ChatGPT account"}',
            "25902",
            chatgpt,
        )
        is None
    )
    assert (
        capacity_scope(401, b'{"error":{"type":"authentication_error"}}', None, chatgpt)
        is None
    )
    # A model-scoped marker must stay a subset of the lane's capacity markers:
    # otherwise a credential-level signal could be smuggled into the narrow
    # scope and silently stop protecting the shared account.
    for loaded_lane in loaded["lanes"]:
        model_markers = set(loaded_lane["model_capacity_markers"])
        assert model_markers <= set(loaded_lane["capacity_markers"]), loaded_lane[
            "name"
        ]
    # A lane with no model-scoped marker keeps the historical lane-wide breaker.
    assert lane(loaded, "zhipu-coding-plan")["model_capacity_markers"] == ()


def test_start_plan_quota_refusal_is_a_lane_capacity_signal() -> None:
    # Measured 2026-11-27 on bwg: with the Start Plan exhausted, the zcode.z.ai
    # gateway answers HTTP 200 + {"code":1005,"msg":"exceed quota limit"}. The
    # zcode-proxy sidecar cannot translate that as a stream and emits
    # 502 `translation_failed` with the upstream JSON quoted in its message.
    # Without a marker the refusal read as a transport fault: no cooldown and
    # an immediate client retry against the same exhausted plan.
    loaded = config()
    start_plan = lane(loaded, "zcode-start-plan")
    sidecar_502 = (
        b'{"error":{"type":"translation_failed","message":"upstream returned '
        b'invalid Anthropic message: {\\"code\\":1005,\\"msg\\":\\"exceed quota '
        b'limit\\",\\"logid\\":\\"20261127135434914a4321\\"}"}}'
    )
    assert capacity_scope(502, sidecar_502, None, start_plan) == "lane"
    # A 429 carrying the same text is still capacity.
    assert (
        capacity_scope(
            429,
            b'{"error":{"code":1005,"message":"exceed quota limit"}}',
            None,
            start_plan,
        )
        == "lane"
    )
    # A sidecar translation failure for any other reason is not a quota
    # signal: it stays off the capacity ladder.
    assert (
        capacity_scope(
            502,
            b'{"error":{"type":"translation_failed","message":"upstream returned '
            b'non-JSON body: unexpected token"}}',
            None,
            start_plan,
        )
        is None
    )
    # The marker is scoped to this lane; its sibling GLM lane is unchanged.
    assert (
        "exceed quota limit"
        not in lane(loaded, "zhipu-coding-plan")["capacity_markers"]
    )


def test_start_plan_suspension_is_a_durable_account_hold(tmp_path: Path) -> None:
    signal = MODULE["oauth_risk_signal"]
    assert signal(
        "zcode-start-plan",
        405,
        b'{"code":3012,"msg":"Your account has been suspended for misusing the Start Plan"}',
    ) == ("account_restricted", None)
    assert signal(
        "zcode-start-plan",
        200,
        b'{"error":{"code":3012,"message":"misusing the Start Plan"}}',
    ) == ("account_restricted", None)
    assert signal(
        "zcode-start-plan",
        502,
        json.dumps(
            {
                "error": {
                    "type": "upstream_error",
                    "code": "translation_failed",
                    "message": (
                        'upstream returned {"code":3012,'
                        '"msg":"Your account has been suspended"}'
                    ),
                }
            }
        ).encode(),
    ) == ("account_restricted", None)
    assert signal(
        "zcode-start-plan",
        405,
        b'upstream 405: {"code":3012,"msg":"Start Plan suspended"}',
    ) == ("account_restricted", None)
    assert signal("zcode-start-plan", 405, b"{}") == (None, None)
    assert signal(
        "zcode-start-plan",
        405,
        b'{"error":{"code":405,"message":"Method Not Allowed"}}',
    ) == (None, None)

    state_file = risk_state_path(tmp_path)
    config = MODULE["load_config"](ROUTE_MANIFEST_PATH.with_name("cpa-admission.json"))
    proxy = MODULE["AdmissionProxy"](config, zcode_start_plan_state_path=state_file)
    proxy.lanes["zcode-start-plan"].record_risk("account_restricted", None)
    assert json.loads(state_file.read_text(encoding="utf-8"))["hold_reason"] == (
        "account_restricted"
    )
    restarted = MODULE["AdmissionProxy"](config, zcode_start_plan_state_path=state_file)
    assert restarted.lanes["zcode-start-plan"].snapshot()["hold_reason"] == (
        "account_restricted"
    )


def test_array_wrapped_antigravity_tos_and_retry_info_are_classified() -> None:
    # Upstream CLIProxyAPI #8409: Google Cloud Code / Vertex may return a
    # single-element JSON array `[{"error": {...}}]` on 403/429 responses.
    tos_array = json.dumps(
        [
            {
                "error": {
                    "code": 403,
                    "message": "Permission denied",
                    "status": "PERMISSION_DENIED",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                            "reason": "TOS_VIOLATION",
                            "domain": "cloudcode-pa.googleapis.com",
                        }
                    ],
                }
            }
        ]
    ).encode()
    assert oauth_risk_signal("antigravity-oauth", 403, tos_array) == (
        "account_restricted",
        None,
    )

    retry_array = json.dumps(
        [
            {
                "error": {
                    "code": 429,
                    "message": "No capacity available for model gemini-4-hydrogen-xhigh",
                    "status": "RESOURCE_EXHAUSTED",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.RetryInfo",
                            "retryDelay": "125s",
                        }
                    ],
                }
            }
        ]
    ).encode()
    assert oauth_risk_signal("antigravity-oauth", 429, retry_array) == (None, 125)

    bare_array = json.dumps(
        [
            {
                "error": {
                    "code": 429,
                    "message": "Resource has been exhausted (e.g. check quota).",
                    "status": "RESOURCE_EXHAUSTED",
                }
            }
        ]
    ).encode()
    assert MODULE["antigravity_bare_resource_exhausted"](429, bare_array) is True


def test_large_spooled_antigravity_bare_429_does_not_crash_and_arms_repeat_reject(
    tmp_path: Path, monkeypatch: Any
) -> None:
    received = [0]
    bare_429 = (
        b'{"error":{"code":429,"message":"Resource has been exhausted '
        b'(e.g. check quota).","status":"RESOURCE_EXHAUSTED"}}'
    )

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            received[0] += 1
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(bare_429)))
            self.end_headers()
            self.wfile.write(bare_429)

        def log_message(self, *args: Any) -> None:
            pass

    monkeypatch.setitem(MODULE, "ADMISSION_REQUEST_BODY_MEMORY_LIMIT_BYTES", 64)
    MODULE["reset_antigravity_repeat_reject_state"]()
    try:
        with _admission_stack(
            Upstream,
            lane_overrides={
                "queue_timeout_seconds": 0.01,
                "cooldown_schedule_seconds": [1, 1, 1, 1, 1],
            },
            lane_name="antigravity-oauth",
            proxy_overrides={"state_path": risk_state_path(tmp_path)},
        ) as stack:
            proxy = stack["proxy"]
            client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=8)
            # Exceeds the 64-byte spool threshold so `del body` executes before
            # upstream I/O, verifying record_antigravity_repeat_reject_arm uses
            # the precomputed digest without raising UnboundLocalError.
            body = json.dumps(
                {
                    "model": "gemini-3.8-flash-high",
                    "messages": [{"role": "user", "content": "x" * 200}],
                }
            ).encode()

            def wait_lane_idle() -> None:
                deadline = time.monotonic() + 2
                while proxy.lanes["antigravity-oauth"].snapshot()["inflight"]:
                    assert time.monotonic() < deadline
                    time.sleep(0.005)

            try:
                for _ in range(2):
                    client.request("POST", "/v1/messages", body)
                    response = client.getresponse()
                    assert response.status == 429
                    response.read()
                    wait_lane_idle()
                    time.sleep(1.1)
                assert received[0] == 2
                client.request("POST", "/v1/messages", body)
                response = client.getresponse()
                assert response.status == 429
                assert (
                    response.getheader("X-CPA-Admission-Reason")
                    == "repeat_rejected_cooldown"
                )
                assert json.loads(response.read())["upstream_contacted"] is False
                assert received[0] == 2
            finally:
                client.close()
    finally:
        MODULE["reset_antigravity_repeat_reject_state"]()


def test_expired_lane_deadline_is_not_reported_as_active_cooldown(
    monkeypatch: Any,
) -> None:
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    state = LaneState(lane(config(), "chatgpt-oauth"))
    lease = state.acquire(model="gpt-6-luna")
    state.release(lease, capacity_error=True, retry_after=60)
    assert state.snapshot()["cooldown_active"] is True

    # The deadline has elapsed, but no request has run the half-open probe yet.
    # Health must describe the elapsed deadline rather than the stale float.
    clock[0] = 160.0
    snapshot = state.snapshot()
    assert snapshot["cooldown_remaining"] == 0
    assert snapshot["cooldown_active"] is False
    assert snapshot["cooldown_scope"] == "none"


def test_config_rejects_blank_model_capacity_marker(tmp_path: Any) -> None:
    raw = json.loads(
        (
            Path(__file__).parents[1] / "scripts" / "remote" / "cpa-admission.json"
        ).read_text(encoding="utf-8")
    )
    raw["lanes"][0]["model_capacity_markers"] = ["  "]
    config_path = tmp_path / "cpa-admission.json"
    config_path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="model_capacity_markers"):
        load_config(config_path, route_manifest_path=ROUTE_MANIFEST_PATH)


@pytest.mark.parametrize("bad", [0, -1, "30", True, 601])
def test_config_rejects_invalid_requests_per_minute(tmp_path: Any, bad: Any) -> None:
    raw = json.loads(
        (
            Path(__file__).parents[1] / "scripts" / "remote" / "cpa-admission.json"
        ).read_text(encoding="utf-8")
    )
    raw["lanes"][0]["requests_per_minute"] = bad
    config_path = tmp_path / "cpa-admission.json"
    config_path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="requests_per_minute"):
        load_config(config_path, route_manifest_path=ROUTE_MANIFEST_PATH)


def test_model_cooldown_parks_only_the_named_model(monkeypatch: Any) -> None:
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    loaded = config()
    state = LaneState({**lane(loaded, "chatgpt-oauth"), "queue_timeout_seconds": 5})

    # The first model-scoped signal is absorbed as a blip, exactly like the
    # lane streak; the second one opens that model's window and nothing else.
    for _ in range(2):
        lease = state.acquire(model="gpt-6-luna")
        assert lease.admitted
        state.release(
            lease, capacity_error=True, retry_after=None, capacity_scope="model"
        )

    snapshot = state.snapshot()
    assert snapshot["cooldown_remaining"] == 0
    assert snapshot["failure_streak"] == 0
    assert snapshot["cooldown_scope"] == "model"
    assert snapshot["model_cooldowns"] == {"gpt-6-luna": 60}

    blocked = state.acquire(model="gpt-6-luna")
    assert not blocked.admitted
    assert blocked.reason == "model_cooldown"
    # The refusal advertises the window the upstream named, not a "retry now"
    # that would only burn the client's retry budget.
    assert blocked.retry_after == 60

    # The sibling on the same credential is admitted, keeping the lane's shared
    # concurrency budget, and a served sibling must not clear the parked model.
    sibling = state.acquire(model="gpt-6.1-sol")
    assert sibling.admitted and not sibling.probe
    state.release(sibling, capacity_error=False, retry_after=None)
    assert state.snapshot()["model_cooldowns"] == {"gpt-6-luna": 60}

    # One probe per interval re-tests the parked model.
    clock[0] = 136.0
    probe = state.acquire(model="gpt-6-luna")
    assert probe.admitted and probe.probe and probe.model_probe
    assert probe.reason == "model_half_open"
    # A failed probe walks the ladder and re-parks the model without touching
    # the lane.
    state.release(probe, capacity_error=True, retry_after=None, capacity_scope="model")
    assert state.snapshot()["model_cooldowns"]["gpt-6-luna"] == 120
    assert state.snapshot()["cooldown_remaining"] == 0

    clock[0] = 172.0
    healed = state.acquire(model="gpt-6-luna")
    assert healed.admitted and healed.model_probe
    state.release(healed, capacity_error=False, retry_after=None)
    assert state.snapshot()["model_cooldowns"] == {}
    assert state.snapshot()["cooldown_scope"] == "none"
    plain = state.acquire(model="gpt-6-luna")
    assert plain.admitted and not plain.probe
    state.release(plain, capacity_error=False, retry_after=None)


def test_antigravity_bare_resource_exhausted_has_no_local_reset_scope() -> None:
    classify = MODULE["antigravity_bare_resource_exhausted"]
    assert classify(
        429,
        b'{"error":{"code":429,"message":"Resource has been exhausted (e.g. check quota).","status":"RESOURCE_EXHAUSTED"}}',
    )
    assert not classify(
        429,
        b'{"error":{"status":"RESOURCE_EXHAUSTED","details":[{"retryDelay":"60s"}]}}',
    )
    assert not classify(500, b'{"error":{"status":"RESOURCE_EXHAUSTED"}}')


def test_antigravity_credential_switch_429_classification() -> None:
    classify = MODULE["antigravity_credential_switch_429"]
    assert classify(
        429,
        b'{"error":{"code":"rate_limit_exceeded","message":"auth in short cooldown, 17s remaining","type":"rate_limit_error"}}',
    )
    assert classify(
        429,
        b'{"error":{"code":"rate_limit_exceeded","message":"antigravity daily credential cap reached, 21955 seconds remaining","type":"rate_limit_error"}}',
    )
    assert not classify(
        429,
        b'{"error":{"code":"rate_limit_exceeded","message":"all credentials for model gemini-3.8-flash-high are in cooldown","type":"rate_limit_error"}}',
    )
    assert not classify(
        429,
        b'{"error":{"code":429,"message":"Resource has been exhausted (e.g. check quota).","status":"RESOURCE_EXHAUSTED"}}',
    )
    assert not classify(
        503,
        b'{"error":{"message":"auth in short cooldown, 17s remaining"}}',
    )


def _current_fork_daily_cap_message() -> str:
    """Render the daily-cap message of the patch the README names as the build input."""
    root = Path(__file__).parents[1]
    readme = (root / "scripts" / "patches" / "README.md").read_text(encoding="utf-8")
    patch_name = re.search(r"## CPA 当前补丁\s+`(cpa-v[^`]+\.patch)`", readme)
    assert patch_name is not None
    patch = (root / "scripts" / "patches" / patch_name.group(1)).read_text(
        encoding="utf-8"
    )
    template = re.search(
        r'fmt\.Sprintf\("(antigravity daily credential cap reached, [^"]*)"',
        patch,
    )
    assert template is not None
    return template.group(1).replace("%d", "21955")


def test_daily_cap_message_is_pinned_between_the_fork_patch_and_admission() -> None:
    """The fork owns the cap message; admission recognises it by that literal.

    Each side spells the prefix on its own (fmt.Sprintf in the patch,
    antigravity_credential_switch_message here) and nothing tied them, so a
    reworded patch at the next rebuild would have turned every daily-cap 429
    into a lane-wide park without a test going red.
    """
    message = _current_fork_daily_cap_message()
    assert "%d" not in message
    switch = MODULE["antigravity_credential_switch_message"]
    assert switch(message) is True
    body = json.dumps(
        {
            "error": {
                "message": message,
                "type": "rate_limit_error",
                "code": "rate_limit_exceeded",
            }
        }
    ).encode()
    assert MODULE["antigravity_credential_switch_429"](429, body) is True
    # Near misses stay ordinary capacity: another kind of cap, the same words
    # without the provider, or the same prefix without a remaining time.
    assert (
        switch("antigravity pool credential cap reached, 5 seconds remaining") is False
    )
    assert switch("daily credential cap reached, 5 seconds remaining") is False
    assert switch("antigravity daily credential cap reached, no time left") is False


@pytest.mark.parametrize(
    ("route", "frame"),
    [
        (
            "/v1/responses",
            'event: error\ndata: {"type":"error","error":{"type":"invalid_request_error",'
            '"code":"rate_limit_exceeded","message":"{message}","param":null},'
            '"sequence_number":4}\n\n',
        ),
        (
            "/v1/responses",
            'event: response.failed\ndata: {"type":"response.failed","sequence_number":5,'
            '"response":{"status":"failed","error":{"code":"rate_limit_exceeded",'
            '"message":"{message}"}}}\n\n',
        ),
        (
            "/v1/messages",
            'event: error\ndata: {"type":"error","error":{"type":"rate_limit_error",'
            '"code":"rate_limit_exceeded","message":"{message}"}}\n\n',
        ),
    ],
)
def test_daily_cap_error_inside_a_stream_is_not_a_lane_park(
    route: str, frame: str
) -> None:
    """A cap hit on a continuation leg parks one credential, not the lane.

    The fork enforces its daily cap before every upstream send, a stream's
    continuation legs included, so the cap 429 can arrive after the 200
    headers are committed. Upstream stamps that in-stream frame with the
    generic 429 code, which the lane's capacity markers read as lane-wide
    exhaustion, and healthy sibling credentials would be refused with it.
    The non-stream path already treats this message as a credential switch.
    """
    probe = StreamErrorProbe(
        4096, lane(config(), "antigravity-oauth"), path=route, status=200
    )
    probe.feed(frame.replace("{message}", _current_fork_daily_cap_message()).encode())
    probe.finish()
    assert probe.has_error is True
    assert probe.scope is None
    assert probe.hold_reason is None
    assert probe.retry_after is None
    assert probe.model_retry_after is None


def test_ordinary_quota_error_inside_a_stream_still_parks_the_lane() -> None:
    """The narrowing is by message; a real quota 429 frame keeps its scope."""
    probe = StreamErrorProbe(
        4096, lane(config(), "antigravity-oauth"), path="/v1/responses", status=200
    )
    probe.feed(
        b'event: error\ndata: {"type":"error","error":{"code":"rate_limit_exceeded",'
        b'"message":"Resource has been exhausted (e.g. check quota)."}}\n\n'
    )
    probe.finish()
    assert probe.has_error is True
    assert probe.scope == "lane"


def test_model_probe_success_cannot_clear_a_newer_model_failure(
    monkeypatch: Any,
) -> None:
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    loaded = config()
    state = LaneState({**lane(loaded, "chatgpt-oauth"), "queue_timeout_seconds": 5})
    for _ in range(2):
        lease = state.acquire(model="gpt-6-luna")
        state.release(
            lease, capacity_error=True, retry_after=None, capacity_scope="model"
        )

    clock[0] = 136.0
    probe = state.acquire(model="gpt-6-luna")
    assert probe.model_probe
    # A newer failure for the same model lands while the probe is in flight, so
    # the probe's success describes the older generation and must not clear the
    # window the newer failure just opened.
    state._record_model_capacity("gpt-6-luna", None, clock[0])
    state.release(probe, capacity_error=False, retry_after=None)
    assert state.snapshot()["model_cooldowns"]["gpt-6-luna"] > 0


def test_lane_probe_answered_with_a_model_marker_releases_the_lane(
    monkeypatch: Any,
) -> None:
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    loaded = config()
    state = LaneState({**lane(loaded, "chatgpt-oauth"), "queue_timeout_seconds": 5})
    for _ in range(2):
        lease = state.acquire(model="gpt-6-luna")
        state.release(lease, capacity_error=True, retry_after=None)
    assert state.snapshot()["cooldown_remaining"] > 0

    clock[0] = 136.0
    probe = state.acquire(model="gpt-6-luna")
    assert probe.admitted and probe.probe and not probe.model_probe
    # The probe was answered with a model marker: the account is reachable, so
    # the lane must reopen instead of holding its siblings behind a lane-level
    # refusal for the whole backoff window.
    state.release(probe, capacity_error=True, retry_after=None, capacity_scope="model")
    snapshot = state.snapshot()
    assert snapshot["cooldown_remaining"] == 0
    assert snapshot["failure_streak"] == 0
    sibling = state.acquire(model="gpt-6.1-sol")
    assert sibling.admitted and not sibling.probe
    state.release(sibling, capacity_error=False, retry_after=None)


def test_model_scope_without_an_attributed_model_stays_lane_wide() -> None:
    # If no model could be attributed to the lease, a model-scoped marker must
    # not be silently dropped: the lane keeps the protection it had before.
    loaded = config()
    state = LaneState({**lane(loaded, "chatgpt-oauth"), "queue_timeout_seconds": 5})
    for _ in range(2):
        lease = state.acquire()
        state.release(
            lease, capacity_error=True, retry_after=None, capacity_scope="model"
        )
    snapshot = state.snapshot()
    assert snapshot["cooldown_remaining"] > 0
    assert snapshot["model_cooldowns"] == {}


def test_lane_scoped_failures_build_a_per_model_streak(monkeypatch: Any) -> None:
    # Mixed traffic with an account-level signal text: upstream sheds are
    # model-correlated (2026-10-10 -- every gpt-6-luna request refused while
    # gpt-6.1-sol kept succeeding), but each sibling success resets the lane
    # streak, so the lane breaker alone never parks the refused model and its
    # clients burn a full upstream round trip on every attempt. The per-model
    # streak must survive the sibling's successes and park the refused model
    # after the same two-failure threshold, without touching the lane.
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    loaded = config()
    state = LaneState({**lane(loaded, "chatgpt-oauth"), "queue_timeout_seconds": 5})

    failed = state.acquire(model="gpt-6-luna")
    assert failed.admitted
    state.release(failed, capacity_error=True, retry_after=None)
    served = state.acquire(model="gpt-6.1-sol")
    assert served.admitted
    state.release(served, capacity_error=False, retry_after=None)
    assert state.snapshot()["cooldown_remaining"] == 0
    assert state.snapshot()["model_cooldowns"] == {}

    failed_again = state.acquire(model="gpt-6-luna")
    state.release(failed_again, capacity_error=True, retry_after=None)
    snapshot = state.snapshot()
    # The lane streak was reset by the served sibling, so the lane stays open;
    # the refused model's own streak hit the threshold and parks it alone.
    assert snapshot["cooldown_remaining"] == 0
    assert snapshot["cooldown_scope"] == "model"
    assert snapshot["model_cooldowns"] == {"gpt-6-luna": 60}

    # Inside the cooldown window the refused model is answered locally in
    # milliseconds instead of riding another full upstream round trip.
    clock[0] = 101.0
    blocked = state.acquire(model="gpt-6-luna")
    assert not blocked.admitted
    assert blocked.reason == "model_cooldown"
    assert blocked.retry_after == 59

    # The healthy sibling is unaffected and keeps the lane's concurrency
    # budget; a served sibling must not clear the parked model.
    sibling = state.acquire(model="gpt-6.1-sol")
    assert sibling.admitted and not sibling.probe
    state.release(sibling, capacity_error=False, retry_after=None)
    assert state.snapshot()["model_cooldowns"] == {"gpt-6-luna": 59}

    # One probe per interval re-tests the parked model; success clears it.
    clock[0] = 136.0
    probe = state.acquire(model="gpt-6-luna")
    assert probe.admitted and probe.probe and probe.model_probe
    state.release(probe, capacity_error=False, retry_after=None)
    assert state.snapshot()["model_cooldowns"] == {}
    assert state.snapshot()["cooldown_scope"] == "none"


def test_lane_probe_success_clears_the_probing_models_streak(
    monkeypatch: Any,
) -> None:
    # A half-open probe rides a real model request, so its success must clear
    # that model's per-model streak too -- otherwise a model that recovered
    # during a lane cooldown would be re-parked after a single fresh blip.
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    loaded = config()
    state = LaneState({**lane(loaded, "chatgpt-oauth"), "queue_timeout_seconds": 5})
    for _ in range(2):
        lease = state.acquire(model="gpt-6.1-sol")
        state.release(lease, capacity_error=True, retry_after=None)
    assert state.snapshot()["cooldown_remaining"] > 0
    assert state.snapshot()["model_cooldowns"] == {"gpt-6.1-sol": 60}

    clock[0] = 136.0
    probe = state.acquire(model="gpt-6-luna")
    assert probe.admitted and probe.probe and not probe.model_probe
    state.release(probe, capacity_error=False, retry_after=None)
    assert state.snapshot()["cooldown_remaining"] == 0

    # One fresh blip is absorbed: the cleared streak restarts from zero.
    blip = state.acquire(model="gpt-6-luna")
    assert blip.admitted
    state.release(blip, capacity_error=True, retry_after=None)
    assert "gpt-6-luna" not in state.snapshot()["model_cooldowns"]


@pytest.mark.parametrize("interval", [0, -1, float("nan"), float("inf"), -float("inf")])
def test_config_rejects_non_positive_early_probe_interval(
    tmp_path: Any, interval: float
) -> None:
    raw = json.loads(
        (
            Path(__file__).parents[1] / "scripts" / "remote" / "cpa-admission.json"
        ).read_text(encoding="utf-8")
    )
    raw["early_probe_interval_seconds"] = interval
    config_path = tmp_path / "cpa-admission.json"
    config_path.write_text(json.dumps(raw), encoding="utf-8")
    try:
        load_config(config_path, route_manifest_path=ROUTE_MANIFEST_PATH)
    except ValueError as exc:
        assert "early_probe_interval_seconds" in str(exc)
    else:
        raise AssertionError(
            "non-positive early_probe_interval_seconds must be rejected"
        )


def test_config_rejects_duplicate_lane_names(tmp_path: Path) -> None:
    raw = json.loads(
        (Path(__file__).parents[1] / "scripts/remote/cpa-admission.json").read_text(
            encoding="utf-8"
        )
    )
    duplicate = dict(raw["lanes"][0])
    duplicate["models"] = ["duplicate-lane-model"]
    raw["lanes"].append(duplicate)
    path = tmp_path / "admission.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate lane name"):
        load_config(path, route_manifest_path=ROUTE_MANIFEST_PATH)


def test_lane_respects_retry_after_beyond_local_backoff_schedule(
    monkeypatch: Any,
) -> None:
    # Same-tick Windows monotonic reads expose float error for a 7200s deadline.
    clock = 6419.828
    monkeypatch.setattr(time, "monotonic", lambda: clock)
    loaded = config()
    state = LaneState(lane(loaded, "zhipu-coding-plan"))
    lease = state.acquire()
    assert lease.admitted
    state.release(lease, capacity_error=True, retry_after=7200)
    snapshot = state.snapshot()
    assert snapshot["failure_streak"] == 1
    assert snapshot["cooldown_remaining"] >= 7199
    assert snapshot["cooldown_remaining"] <= 7200


def test_lane_does_not_shorten_an_existing_longer_cooldown() -> None:
    loaded = config()
    state = LaneState(lane(loaded, "zhipu-coding-plan"))
    first = state.acquire()
    concurrent = state.acquire()
    state.release(first, capacity_error=True, retry_after=60)

    # Model the next demand-driven early probe without waiting for the
    # production interval. A shorter concurrent Retry-After must not replace
    # the already advertised longer window.
    assert concurrent.admitted
    state.release(concurrent, capacity_error=True, retry_after=1)
    assert state.snapshot()["cooldown_remaining"] >= 55


def test_health_reaps_finished_retired_readers_but_keeps_total() -> None:
    loaded = config()
    proxy = AdmissionProxy(loaded)
    finished = threading.Thread(target=lambda: None)
    finished.start()
    finished.join(timeout=2)
    assert not finished.is_alive()
    assert proxy.note_retired_reader(finished) == 0

    release = threading.Event()
    resident = threading.Thread(target=release.wait)
    resident.start()
    deadline = time.monotonic() + 2
    while not resident.is_alive() and time.monotonic() < deadline:
        time.sleep(0.005)
    assert resident.is_alive()
    assert proxy.note_retired_reader(resident) == 1
    health = proxy.health()
    assert health["retired_readers"] == 1
    assert health["retired_readers_total"] == 2

    release.set()
    resident.join(timeout=2)
    assert not resident.is_alive()
    health = proxy.health()
    assert health["retired_readers"] == 0
    assert health["retired_readers_total"] == 2


def test_lane_pending_slots_bound_concurrency_and_reject_the_rest() -> None:
    # The bound is the contract: at most `max_inflight` upstream calls run at
    # once, at most `max_pending` waiters queue, and anything beyond that is
    # rejected immediately as busy rather than piling up.
    # Every assertion below runs against a one-second queue budget clone, so a
    # regression in the bound shows up as a wrong reason code rather than as a
    # test that blocks for the production queue timeout.
    loaded = config()
    loaded_lane = lane(loaded, "zhipu-coding-plan")
    inflight = loaded_lane["max_inflight"]
    max_pending = loaded_lane["max_pending"]

    short_lane = dict(loaded_lane)
    short_lane["queue_timeout_seconds"] = 1
    state = LaneState(short_lane)

    held = [state.acquire() for _ in range(inflight)]
    assert all(lease.admitted for lease in held)
    assert state.inflight == inflight

    results: list[Any] = []
    lock = threading.Lock()

    def wait_for_slot() -> None:
        lease = state.acquire()
        with lock:
            results.append(lease)

    waiters = [threading.Thread(target=wait_for_slot) for _ in range(max_pending)]
    for waiter in waiters:
        waiter.start()
    deadline = time.monotonic() + 3
    while state.pending != max_pending and time.monotonic() < deadline:
        time.sleep(0.005)
    assert state.pending == max_pending
    assert state.inflight == inflight

    # One more than the bound is rejected immediately rather than queued.
    rejected = state.acquire()
    assert not rejected.admitted
    assert rejected.reason == "busy"
    assert state.pending == max_pending

    # A waiter served after a release is admitted without ever exceeding the
    # concurrency bound.
    state.release(held.pop(), capacity_error=False, retry_after=None)
    served_deadline = time.monotonic() + 3
    while not results and time.monotonic() < served_deadline:
        time.sleep(0.005)
    assert len(results) == 1
    assert results[0].admitted
    assert state.inflight == inflight
    assert state.pending == max_pending - 1

    # The waiters that never got a slot time out rather than blocking forever.
    for waiter in waiters:
        waiter.join(timeout=5)
    assert not any(waiter.is_alive() for waiter in waiters)
    assert len(results) == max_pending
    assert all(
        not lease.admitted and lease.reason == "queue_timeout" for lease in results[1:]
    )
    assert state.inflight <= inflight


def test_queued_request_hands_its_slot_back_when_the_client_is_gone() -> None:
    """An abandoned request must not hold a pending slot for the whole budget.

    A queued request that nobody is listening for would otherwise occupy one
    of four pending slots for the 120s budget, long after its client left.
    """

    loaded = config()
    state = LaneState(lane(loaded, "chatgpt-oauth"))
    held = [
        state.acquire() for _ in range(lane(loaded, "chatgpt-oauth")["max_inflight"])
    ]
    assert all(lease.admitted for lease in held)
    # An immediate admit never queued, so its wait is stamped zero.
    assert all(lease.waited_ms == 0 for lease in held)

    gone = state.acquire(alive=lambda: False)
    assert not gone.admitted
    assert gone.reason == "downstream_gone"
    # The slot is returned, not leaked, and the request gave up after a poll
    # slice rather than sleeping out the 120s budget.
    assert state.pending == 0
    assert 0 <= gone.waited_ms < 30000

    # A live waiter still takes the lane the moment a holder releases it, and
    # its own queue wait is visible in the lease.
    results: list[Any] = []

    def wait_for_slot() -> None:
        results.append(state.acquire(alive=lambda: True))

    waiter = threading.Thread(target=wait_for_slot)
    waiter.start()
    deadline = time.monotonic() + 3
    while state.pending != 1 and time.monotonic() < deadline:
        time.sleep(0.005)
    assert state.pending == 1

    state.release(held.pop(), capacity_error=False, retry_after=None)
    waiter.join(timeout=5)
    assert not waiter.is_alive()
    assert len(results) == 1
    assert results[0].admitted
    assert state.pending == 0
    for lease in held + results:
        state.release(lease, capacity_error=False, retry_after=None)


def test_per_lane_rate_guard_queues_until_window_frees(monkeypatch: Any) -> None:
    """A full rolling window delays a normal admission instead of failing it.

    The lane already uses a bounded FIFO for concurrency waiters. A request
    that arrives after the rolling window fills joins that FIFO and is
    admitted when the oldest timestamp ages out; this keeps a short local
    shaping delay from becoming a mid-stream desktop failure. Recovery probes
    still bypass the guard so a cooldown can be re-tested.
    """

    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    lane_config = dict(lane(config(), "chatgpt-oauth"))
    lane_config["requests_per_minute"] = 2
    lane_config["queue_timeout_seconds"] = 120
    state = LaneState(lane_config)

    for _ in range(2):
        lease = state.acquire()
        assert lease.admitted
        assert lease.reason == "admitted"
        state.release(lease, capacity_error=False, retry_after=None)

    results: list[Any] = []

    def waiter() -> None:
        results.append(state.acquire())

    thread = threading.Thread(target=waiter)
    thread.start()
    try:
        deadline = time.time() + 2
        while state.pending != 1 and time.time() < deadline:
            time.sleep(0.01)
        assert state.pending == 1
        assert thread.is_alive()

        clock[0] += 61.0
        thread.join(timeout=5)
        assert not thread.is_alive()
        assert len(results) == 1
        assert results[0].admitted
        assert results[0].reason == "admitted"
        assert results[0].waited_ms >= 0
    finally:
        if thread.is_alive():
            thread.join(timeout=1)
        if results:
            state.release(results[0], capacity_error=False, retry_after=None)
    assert state.pending == 0
    snapshot = state.snapshot()
    assert snapshot["requests_per_minute"] == 2
    assert snapshot["rpm_window_used"] == 1


def test_per_lane_rate_guard_refuses_when_queue_budget_is_exhausted() -> None:
    """A zero queue budget still yields an immediate, attributable refusal."""

    loaded = config()
    lane_config = dict(lane(loaded, "chatgpt-oauth"))
    lane_config["requests_per_minute"] = 2
    lane_config["queue_timeout_seconds"] = 0
    state = LaneState(lane_config)

    for _ in range(2):
        lease = state.acquire()
        assert lease.admitted
        state.release(lease, capacity_error=False, retry_after=None)

    blocked = state.acquire()
    assert not blocked.admitted
    assert blocked.reason == "rate_limited"
    assert 1 <= blocked.retry_after <= 60
    assert state.inflight == 0
    assert state.pending == 0


def test_per_lane_rate_guard_is_absent_by_default() -> None:
    """A lane without requests_per_minute keeps unlimited historical behavior."""

    loaded = config()
    lane_config = dict(lane(loaded, "zhipu-coding-plan"))
    lane_config.pop("requests_per_minute", None)
    state = LaneState(lane_config)
    for _ in range(5):
        lease = state.acquire()
        assert lease.admitted
        state.release(lease, capacity_error=False, retry_after=None)
    assert state.snapshot()["requests_per_minute"] is None
    assert state.snapshot()["rpm_window_used"] is None
    assert state.snapshot()["min_interval_seconds"] is None


@pytest.mark.parametrize("bad", [0, -1, True, False, "4", 61])
def test_config_rejects_invalid_min_interval_seconds(tmp_path: Any, bad: Any) -> None:
    raw = json.loads(
        (
            Path(__file__).parents[1] / "scripts" / "remote" / "cpa-admission.json"
        ).read_text(encoding="utf-8")
    )
    raw["lanes"][0]["min_interval_seconds"] = bad
    path = tmp_path / "admission.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="min_interval_seconds"):
        load_config(path, route_manifest_path=ROUTE_MANIFEST_PATH)


def test_min_interval_seconds_paces_consecutive_admissions() -> None:
    """A lane with min_interval_seconds enforces spacing even when RPM has budget."""

    loaded = config()
    lane_config = dict(lane(loaded, "workbuddy-oauth"))
    lane_config["requests_per_minute"] = 10
    lane_config["min_interval_seconds"] = 5
    lane_config["queue_timeout_seconds"] = 0
    state = LaneState(lane_config)

    first = state.acquire()
    assert first.admitted
    state.release(first, capacity_error=False, retry_after=None)

    blocked = state.acquire()
    assert not blocked.admitted
    assert blocked.reason == "rate_limited"
    assert 1 <= blocked.retry_after <= 5
    assert state.snapshot()["min_interval_seconds"] == 5


def test_lease_waited_ms_reports_a_timeout_against_the_queue_budget() -> None:
    """A queue timeout must be attributable to the wait it actually served."""

    loaded = config()
    lane_config = dict(lane(loaded, "chatgpt-oauth"))
    lane_config["queue_timeout_seconds"] = 1
    state = LaneState(lane_config)
    held = [state.acquire() for _ in range(lane_config["max_inflight"])]
    assert all(lease.admitted for lease in held)

    started = time.monotonic()
    timed_out = state.acquire()
    elapsed_ms = int((time.monotonic() - started) * 1000)
    assert not timed_out.admitted
    assert timed_out.reason == "queue_timeout"
    assert elapsed_ms - 200 <= timed_out.waited_ms <= elapsed_ms + 500
    for lease in held:
        state.release(lease, capacity_error=False, retry_after=None)


def test_downstream_alive_tracks_a_client_that_leaves_while_queued() -> None:
    """The queue-reaping probe must read a closed socket as gone.

    Semantics under test, and why they are asymmetric: reaping only happens when
    the socket buffer is EMPTY and the peer has closed. A pipelined next request
    looks identical to a body followed by a FIN at the socket layer, so a
    non-empty buffer is always reported alive. That is the fail-safe direction --
    a missed reap falls back to the pre-existing full-budget wait, while a false
    reap would reject a live request.
    """

    handler_type = cast(Any, MODULE["Handler"])

    def handler_for(connection: socket.socket) -> Any:
        handler = object.__new__(handler_type)
        handler.connection = connection
        return handler

    def wait_gone(handler: Any) -> bool:
        deadline = time.monotonic() + 2
        while handler._downstream_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        return handler._downstream_alive() is False

    # An idle but connected client is alive.
    server_side, client_side = socket.socketpair()
    handler = handler_for(server_side)
    try:
        assert handler._downstream_alive() is True
        # A clean FIN with nothing buffered is a client that gave up.
        client_side.close()
        assert wait_gone(handler) is True
    finally:
        server_side.close()

    # A hard RST with nothing buffered is the desktop-abort shape.
    server_side, client_side = socket.socketpair()
    handler = handler_for(server_side)
    try:
        client_side.setsockopt(
            socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
        )
        client_side.close()
        assert wait_gone(handler) is True
    finally:
        server_side.close()

    # Buffered bytes keep the client "alive" on purpose, so a pipelined request
    # is never mistaken for an abandoned one.
    server_side, client_side = socket.socketpair()
    handler = handler_for(server_side)
    try:
        client_side.sendall(b"GET /healthz HTTP/1.1\r\n")
        client_side.close()
        assert handler._downstream_alive() is True
    finally:
        server_side.close()


def test_proxy_preserves_chunked_stream_framing() -> None:
    class UpstreamHandler(BaseHTTPRequestHandler):
        # Deliberately HTTP/1.0 close-delimited, matching the CPA upstream
        # the admission talks to.
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.flush()
            self.connection.sendall(b"data: one\n\n")
            self.connection.sendall(b"data: two\n\n")

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    with _admission_stack(UpstreamHandler) as stack:
        client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=8)
        client.request(
            "POST",
            "/v1/responses",
            body=b'{"model":"gpt-6.2-astra","input":"hello"}',
            headers={"Content-Type": "application/json"},
        )
        response = client.getresponse()
        assert response.status == 200
        assert response.getheader("Transfer-Encoding") == "chunked"
        assert response.read() == b"data: one\n\ndata: two\n\n"
        client.close()


def test_queued_stream_sends_headers_and_heartbeat_before_admission() -> None:
    """A queued SSE turn must speak before the client's 30-45s idle cutoff."""

    first_started = threading.Event()
    release_first = threading.Event()
    calls: list[int] = []
    completed_payload = (
        b'data: {"type":"response.created"}\n\n'
        b'data: {"type":"response.output_text.delta","delta":"ok"}\n\n'
        b'data: {"type":"response.completed","response":{"status":"completed"}}\n\n'
    )
    upstream_handler = _blocking_sse_upstream(
        completed_payload,
        first_started=first_started,
        release_first=release_first,
        calls=calls,
    )
    with _admission_stack(
        upstream_handler,
        heartbeat_interval=0.05,
        lane_overrides={"max_inflight": 1, "queue_timeout_seconds": 2},
    ) as stack:
        first_result: dict[str, Any] = {}
        heartbeat = b": keepalive\n\n"
        first_worker = _start_background_turn(
            stack["port"],
            "/v1/responses",
            b'{"model":"gpt-6-luna","stream":true}',
            first_result,
        )
        second: http.client.HTTPConnection | None = None
        try:
            assert first_started.wait(2)
            started = time.monotonic()
            second, queued = _post_admission_request(
                stack["port"], "/v1/responses", b'{"model":"gpt-6-luna","stream":true}'
            )
            assert time.monotonic() - started < 1
            assert queued.status == 200
            assert queued.getheader("Content-Type") == "text/event-stream"
            assert queued.getheader("X-CPA-Admission-Reason") == "queue_stream"
            # This read completes while the first request still owns the only slot.
            assert queued.read(len(heartbeat)) == heartbeat
            assert not release_first.is_set()

            release_first.set()
            rest = queued.read()
            first_worker.join(timeout=3)
            assert not first_worker.is_alive()
            assert first_result["status"] == 200
            assert first_result["body"].endswith(completed_payload)
            assert rest.endswith(completed_payload)
            assert len(calls) == 2
        finally:
            release_first.set()
            if second is not None:
                second.close()
            first_worker.join(timeout=3)


def test_stream_heartbeat_covers_wait_for_upstream_headers() -> None:
    """A leased turn stays alive before CPA has sent any response headers."""
    request_received = threading.Event()
    release_headers = threading.Event()
    calls: list[int] = []
    payload = (
        b'data: {"type":"response.completed","response":{"status":"completed"}}\n\n'
    )

    class SlowHeaders(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            calls.append(1)
            request_received.set()
            if not release_headers.wait(3):
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: Any) -> None:
            pass

    with _admission_stack(SlowHeaders, heartbeat_interval=0.05) as stack:
        client, response = _post_admission_request(
            stack["port"], "/v1/responses", b'{"model":"gpt-6-luna","stream":true}'
        )
        try:
            assert request_received.wait(2)
            assert response.status == 200
            # Complete this read while the mock is still withholding headers.
            assert response.read(len(b": keepalive\n\n")) == b": keepalive\n\n"
            assert not release_headers.is_set()
            release_headers.set()
            assert response.read().endswith(payload)
            assert calls == [1]
        finally:
            release_headers.set()
            client.close()


def test_queued_stream_delivers_queue_timeout_as_terminal_event() -> None:
    first_started = threading.Event()
    release_first = threading.Event()
    calls: list[int] = []
    upstream_handler = _blocking_sse_upstream(
        b'data: {"type":"response.completed","response":{"status":"completed"}}\n\n',
        first_started=first_started,
        release_first=release_first,
        calls=calls,
    )
    with _admission_stack(
        upstream_handler,
        heartbeat_interval=0.05,
        lane_overrides={"max_inflight": 1, "queue_timeout_seconds": 0.2},
    ) as stack:
        holder = _start_background_turn(
            stack["port"], "/v1/responses", b'{"model":"gpt-6-luna","stream":true}'
        )
        second: http.client.HTTPConnection | None = None
        try:
            assert first_started.wait(2)
            second, response = _post_admission_request(
                stack["port"],
                "/v1/responses",
                b'{"model":"gpt-6-luna","stream":true}',
                timeout=2.0,
            )
            assert response.status == 200
            streamed = response.read()
            assert b'"type":"response.failed"' in streamed
            assert b'"code":"queue_timeout"' in streamed
            assert len(calls) == 1
        finally:
            release_first.set()
            holder.join(timeout=3)
            if second is not None:
                second.close()


def test_queued_messages_stream_refusal_is_a_typed_error_event() -> None:
    """An Anthropic Messages stream refusal must stay protocol-parseable.

    A Messages client requires a ``type`` discriminator on every SSE data
    frame. An admission refusal that emits a bare ``{"error": ...}`` frame
    (the OpenAI-compatible shape) is read as a protocol violation, so the
    client reports a malformed response instead of the retryable capacity
    signal, never sees ``Retry-After``, and the turn fails outright. The
    refusal must therefore arrive as a typed ``event: error`` envelope.
    """

    first_started = threading.Event()
    release_first = threading.Event()
    calls: list[int] = []
    upstream_handler = _blocking_sse_upstream(
        b'event: message_stop\ndata: {"type":"message_stop"}\n\n',
        first_started=first_started,
        release_first=release_first,
        calls=calls,
    )
    with _admission_stack(
        upstream_handler,
        heartbeat_interval=0.05,
        lane_overrides={"max_inflight": 1, "queue_timeout_seconds": 0.2},
    ) as stack:
        messages_body = (
            b'{"model":"gpt-6-luna","max_tokens":8,"stream":true,'
            b'"messages":[{"role":"user","content":[{"type":"text","text":"hi"}]}]}'
        )
        holder = _start_background_turn(stack["port"], "/v1/messages", messages_body)
        second: http.client.HTTPConnection | None = None
        try:
            assert first_started.wait(2)
            second, response = _post_admission_request(
                stack["port"], "/v1/messages", messages_body, timeout=2.0
            )
            assert response.status == 200
            streamed = response.read()
            # Every data frame carries a type, and the refusal is the documented
            # in-stream error envelope rather than a bare provider error object.
            data_frame = streamed.split(b"data: ", 1)[1].split(b"\n", 1)[0]
            decoded = json.loads(data_frame)
            assert decoded["type"] == "error"
            assert decoded["error"]["code"] == "queue_timeout"
            assert decoded["error"]["type"] == "server_error"
            assert b"event: error" in streamed
            # The OpenAI-compatible bare shape is what regressed here.
            assert not streamed.startswith(b'data: {"error"')
            assert b"data: [DONE]" not in streamed
            assert len(calls) == 1
        finally:
            release_first.set()
            holder.join(timeout=3)
            if second is not None:
                second.close()


def test_rate_guard_end_to_end_rejects_without_contacting_upstream() -> None:
    """Controlled acceptance of the deployed rate-limit path.

    Drives the real Handler/AdmissionProxy/Server stack against a fake
    upstream with a lane cap of two: the first two requests reach the upstream
    and return 200; the third is refused with HTTP 429 after the lane's queue
    budget is deliberately set to zero,
    `X-CPA-Admission-Reason: rate_limited` and a positive Retry-After, and the
    upstream must see zero further connections. This proves the guard runs
    *before* any upstream call -- the property that makes it a dispersal
    control rather than a quota-consuming probe.
    """

    hits = {"count": 0}

    class UpstreamHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            hits["count"] += 1
            body = b'{"id":"x","output_text":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    # Production queues a short window delay; this test exercises the refusal
    # edge after that budget is exhausted.
    with _admission_stack(
        UpstreamHandler,
        lane_overrides={"requests_per_minute": 2, "queue_timeout_seconds": 0},
        lane_name="zhipu-coding-plan",
    ) as stack:

        def post() -> Any:
            client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=5)
            client.request(
                "POST",
                "/v1/responses",
                body=b'{"model":"glm-5.3-flash","input":"hi"}',
                headers={"Content-Type": "application/json"},
            )
            response = client.getresponse()
            response.read()
            status = response.status
            reason = response.getheader("X-CPA-Admission-Reason")
            retry_after = response.getheader("Retry-After")
            client.close()
            return status, reason, retry_after

        assert post()[0] == 200
        assert post()[0] == 200
        status, reason, retry_after = post()
        assert status == 429
        assert reason == "rate_limited"
        assert retry_after is not None and 1 <= int(retry_after) <= 60
        assert hits["count"] == 2  # the refused request never reached upstream


def test_rate_guard_window_recovers_after_sixty_seconds(monkeypatch: Any) -> None:
    """The rolling window frees a slot once the oldest admission ages out."""

    clock = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    lane_config = dict(lane(config(), "zhipu-coding-plan"))
    lane_config["requests_per_minute"] = 2
    lane_config["queue_timeout_seconds"] = 0
    state = LaneState(lane_config)

    for _ in range(2):
        lease = state.acquire()
        assert lease.admitted
        state.release(lease, capacity_error=False, retry_after=None)
    assert state.acquire().reason == "rate_limited"

    clock[0] += 61.0
    recovered = state.acquire()
    assert recovered.admitted
    state.release(recovered, capacity_error=False, retry_after=None)


def test_usage_numbers_reads_allowlisted_counts_only() -> None:
    """Only numeric allowlisted leaves are read; text and booleans never count."""

    usage_numbers = cast(Any, MODULE["usage_numbers"])
    usage_from_body = cast(Any, MODULE["usage_from_body"])
    assert usage_numbers(
        {
            "input_tokens": 100,
            "output_tokens": 20,
            "input_tokens_details": {"cached_tokens": 80},
        }
    ) == (100, 80, 20)
    assert usage_numbers(
        {
            "prompt_tokens": 50,
            "completion_tokens": 5,
            "prompt_tokens_details": {"cached_tokens": 40},
        }
    ) == (50, 40, 5)
    assert usage_numbers(
        {
            "promptTokenCount": 7,
            "candidatesTokenCount": 3,
            "cachedContentTokenCount": 2,
        }
    ) == (7, 2, 3)
    assert usage_numbers(
        {"input_tokens": 10, "output_tokens": 1, "cache_read_input_tokens": 9}
    ) == (19, 9, 1)
    # Anthropic reports uncached input, cache reads, and cache writes as
    # independent segments. Cache writes belong in the denominator but are not
    # cache hits.
    assert usage_numbers(
        {
            "input_tokens": 3085,
            "output_tokens": 253,
            "cache_read_input_tokens": 7,
            "cache_creation_input_tokens": 19514,
        }
    ) == (22606, 7, 253)
    # Interactions has explicit totals; they already include their cache
    # subset and must not be summed a second time.
    assert usage_numbers(
        {
            "total_input_tokens": 123,
            "total_cached_tokens": 5,
            "total_output_tokens": 36,
        }
    ) == (123, 5, 36)
    assert usage_numbers({"input_tokens": 3, "cache_write_tokens": 2}) == (
        5,
        None,
        None,
    )
    # bool is an int subclass and negatives are nonsense: neither is a count.
    assert usage_numbers({"input_tokens": True, "output_tokens": -1}) == (
        None,
        None,
        None,
    )
    assert usage_numbers(None) == (None, None, None)
    assert usage_from_body(b'{"usage":{"input_tokens":4,"output_tokens":2}}') == (
        4,
        None,
        2,
    )
    assert usage_from_body(
        b'{"event_type":"interaction.completed","interaction":{"usage":'
        b'{"total_input_tokens":123,"total_cached_tokens":5,"total_output_tokens":36}}}'
    ) == (123, 5, 36)
    assert usage_from_body(
        b'{"event_type":"finish","metadata":{"total_usage":'
        b'{"total_input_tokens":2,"total_cached_tokens":1,"total_output_tokens":6}}}'
    ) == (2, 1, 6)
    # A truncated body prefix must read as absent, never raise.
    assert usage_from_body(b'{"usage":{"input_tok') == (None, None, None)
    usage_cost_from_body = cast(Any, MODULE["usage_cost_from_body"])
    assert (
        usage_cost_from_body(
            b'{"usage":{"input_tokens":4,"output_tokens":2,"cost":0.00042}}'
        )
        == 0.00042
    )
    assert (
        usage_cost_from_body(
            b'{"response":{"usage":{"input_tokens":4,"total_cost_usd":0.0015}}}'
        )
        == 0.0015
    )
    assert usage_cost_from_body(b'{"usage":{"cost":true}}') is None
    assert usage_cost_from_body(b'{"usage":{"cost":-0.1}}') is None
    assert usage_cost_from_body(b'{"usage":{"cost') is None
    assert usage_cost_from_body(b"[1, 2, 3]") is None


def test_stream_probe_merges_usage_across_events() -> None:
    """input from the first event and output from the terminal event combine."""

    probe = StreamErrorProbe(
        262144, lane(config(), "zhipu-coding-plan"), 200, "/v1/responses"
    )
    probe.feed(
        b'data: {"type":"response.created","response":{"usage":{"input_tokens":120,'
        b'"input_tokens_details":{"cached_tokens":100}}}}\n\n'
    )
    probe.feed(
        b'data: {"type":"response.completed","response":{"status":"completed",'
        b'"usage":{"output_tokens":30}}}\n\n'
    )
    probe.finish()
    assert (probe.usage_input, probe.usage_cached, probe.usage_output) == (
        120,
        100,
        30,
    )


def test_stream_probe_merges_numeric_provider_cost_metadata() -> None:
    """A provider-reported numeric cost is telemetry, never a token count."""

    probe = StreamErrorProbe(
        262144, lane(config(), "workbuddy-oauth"), 200, "/v1/responses"
    )
    probe.feed(
        b'data: {"type":"response.created","response":{"usage":{'
        b'"input_tokens":120,"output_tokens":30,"cost":0.000125}}}\n\n'
    )
    probe.finish()
    assert probe.usage_cost_usd == 0.000125
    assert (probe.usage_input, probe.usage_output) == (120, 30)


def test_stream_probe_records_first_nonempty_text_without_retaining_content() -> None:
    """First visible text is timed for slow-output diagnosis only."""

    started = time.monotonic() - 0.2
    probe = StreamErrorProbe(
        262144,
        lane(config(), "chatgpt-oauth"),
        200,
        "/v1/responses",
        started_at=started,
    )
    probe.feed(b'data: {"type":"response.reasoning_summary_text.delta","delta":""}\n\n')
    assert probe.first_text_ms is None
    probe.feed(b'data: {"type":"response.output_text.delta","delta":"pong"}\n\n')
    assert probe.first_text_ms is not None
    assert probe.first_text_ms >= 150
    assert not hasattr(probe, "text")


def _read_raw_response(sock: socket.socket) -> bytes:
    chunks: list[bytes] = []
    while True:
        try:
            chunk = sock.recv(4096)
        except (socket.timeout, ConnectionError):
            break
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks)


def test_rejects_truncated_fixed_length_request_body() -> None:
    with _admission_stack(_UncontactedUpstream) as stack:
        sock = socket.create_connection(("127.0.0.1", stack["port"]), timeout=3)
        sock.settimeout(3)
        try:
            sock.sendall(
                b"POST /v1/responses HTTP/1.1\r\n"
                b"Host: 127.0.0.1\r\n"
                b"Content-Length: 5\r\n\r\n"
                b"abc"
            )
            sock.shutdown(socket.SHUT_WR)
            response = _read_raw_response(sock)
            assert b"400 Bad Request" in response
            assert b"request body ended before" in response
        finally:
            sock.close()


@pytest.mark.parametrize(
    "encoding,expected_reason",
    [
        ("zstd", "unsupported_content_encoding"),
        ("gzip", "unsupported_content_encoding"),
        ("identity, identity", "unsupported_content_encoding"),
        ("identity", None),
    ],
)
def test_rejects_encoded_request_before_upstream(
    encoding: str,
    expected_reason: str | None,
) -> None:
    """Non-identity request compression must not bypass admission parsing."""

    hits: list[bytes] = []

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            hits.append(self.rfile.read(length))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    with _admission_stack(Upstream) as stack:
        body = b'{"model":"gpt-6-luna","input":"hello"}'
        client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=5)
        client.request(
            "POST",
            "/v1/responses",
            body=body,
            headers={
                "Content-Type": "application/json",
                "Content-Encoding": encoding,
            },
        )
        response = client.getresponse()
        payload = json.loads(response.read())
        if expected_reason is None:
            assert response.status == 200
            assert response.getheader("X-CPA-Admission-Reason") is None
            assert hits == [body]
        else:
            assert response.status == 415
            assert response.getheader("X-CPA-Admission-Reason") == expected_reason
            assert payload["upstream_contacted"] is False
            assert payload["error"]["code"] == expected_reason
            assert hits == []
        client.close()


def test_rejects_truncated_chunked_request_body() -> None:
    with _admission_stack(_UncontactedUpstream) as stack:
        sock = socket.create_connection(("127.0.0.1", stack["port"]), timeout=3)
        sock.settimeout(3)
        try:
            sock.sendall(
                b"POST /v1/responses HTTP/1.1\r\n"
                b"Host: 127.0.0.1\r\n"
                b"Transfer-Encoding: chunked\r\n\r\n"
                b"5\r\n"
                b"abc"
            )
            sock.shutdown(socket.SHUT_WR)
            response = _read_raw_response(sock)
            assert b"400 Bad Request" in response
            assert b"request body ended before" in response
        finally:
            sock.close()


@pytest.mark.parametrize(
    "framing,body",
    [
        (b"Content-Length: 999999999\r\n", b""),
        (b"Content-Length: 0\r\nContent-Length: 1\r\n", b""),
        (b"Content-Length: 0\r\nTransfer-Encoding: chunked\r\n", b"0\r\n\r\n"),
        (b"Transfer-Encoding: chunked\r\n", b"+1\r\nx\r\n0\r\n\r\n"),
        (b"Transfer-Encoding: chunked\r\n", b"0\r\n" + b"X-Trailer: x\r\n" * 6000),
    ],
    ids=[
        "oversized-length",
        "duplicate-length",
        "conflicting-framing",
        "invalid-chunk-size",
        "oversized-trailers",
    ],
)
def test_malformed_body_closes_connection_before_pipelined_request(
    framing: bytes,
    body: bytes,
) -> None:
    with _admission_stack(_UncontactedUpstream) as stack:
        sock = socket.create_connection(("127.0.0.1", stack["port"]), timeout=3)
        try:
            sock.sendall(
                b"POST /v1/responses HTTP/1.1\r\nHost: localhost\r\n"
                + framing
                + b"\r\n"
                + body
                + b"GET /healthz HTTP/1.1\r\nHost: localhost\r\n\r\n"
            )
            response = _read_raw_response(sock)
            assert b"400 Bad Request" in response
            assert b"Connection: close" in response
            assert b"200 OK" not in response
        finally:
            sock.close()


@pytest.mark.parametrize(
    "framing,body",
    [
        (b"Content-Length: 1 \t\r\n", b"x"),
        (b"Transfer-Encoding: chunked\r\n", b"1 \t;name=value\r\nx\r\n0\r\n\r\n"),
    ],
    ids=["length-ows", "chunk-extension-bws"],
)
def test_valid_body_framing_whitespace_remains_compatible(
    framing: bytes,
    body: bytes,
) -> None:
    with _admission_stack(_UncontactedUpstream) as stack:
        with socket.create_connection(("127.0.0.1", stack["port"]), timeout=3) as sock:
            sock.sendall(
                b"GET /healthz HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n"
                + framing
                + b"\r\n"
                + body
            )
            response = _read_raw_response(sock)
            assert b"200 OK" in response
            assert b"400 Bad Request" not in response


def test_zero_chunk_without_trailer_terminator_is_rejected() -> None:
    with _admission_stack(_UncontactedUpstream) as stack:
        sock = socket.create_connection(("127.0.0.1", stack["port"]), timeout=3)
        try:
            sock.sendall(
                b"POST /v1/responses HTTP/1.1\r\nHost: localhost\r\n"
                b"Transfer-Encoding: chunked\r\n\r\n0\r\n"
            )
            sock.shutdown(socket.SHUT_WR)
            response = _read_raw_response(sock)
            assert b"400 Bad Request" in response
            assert b"invalid chunked trailer" in response
        finally:
            sock.close()


@pytest.mark.parametrize("fixed_length", [False, True])
@pytest.mark.parametrize("terminal", [False, True])
def test_only_completed_sse_can_heal_half_open_lane(
    fixed_length: bool, terminal: bool
) -> None:
    payload = b'data: {"type":"response.created"}\n\ndata: {"type":"response.output_text.delta","delta":"ok"}\n\n'
    if terminal:
        payload += (
            b'data: {"type":"response.completed","response":{"status":"completed"}}\n\n'
        )

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            if fixed_length:
                self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: Any) -> None:
            pass

    upstream, worker = _serve_local(Upstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded)
    state = proxy.lanes["chatgpt-oauth"]
    state.failure_streak = 2
    state.open_until = time.monotonic() - 1
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = proxy
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    try:
        client.request("POST", "/v1/responses", b'{"model":"gpt-6-luna","stream":true}')
        response = client.getresponse()
        streamed = response.read()
        assert response.status == 200
        assert streamed.startswith(payload)
        if terminal:
            assert streamed == payload
        else:
            # The response headers were committed before the upstream was
            # called, so a missing terminal must be repaired in-stream.
            assert b'"type":"response.failed"' in streamed
            assert b'"code":"missing_terminal"' in streamed
            # The client-visible message must name the upstream stream failure
            # instead of the old generic cooldown/admission wording. The last
            # event here is response.output_text.delta, which is not one of the
            # named stream-lifecycle events, so the generic protocol message is
            # expected; this assertion guards against the cooldown wording.
            assert b"cooling down" not in streamed
        deadline = time.monotonic() + 2
        while state.inflight:
            assert time.monotonic() < deadline
            time.sleep(0.005)
        assert state.failure_streak == (0 if terminal else 2)
        assert (state.open_until == 0) is terminal
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


def test_normalize_antigravity_developer_context_promotes_bundle_and_trims_duplicates() -> (
    None
):
    normalize = MODULE["normalize_antigravity_developer_context"]
    raw = json.dumps(
        {
            "model": "gemini-4-hydrogen-xhigh",
            "input": [
                {
                    "type": "message",
                    "role": "developer",
                    "content": [{"type": "input_text", "text": "base system prompt"}],
                },
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "early user prompt 1"}],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<app-context>desktop</app-context>",
                        },
                        {
                            "type": "input_text",
                            "text": "<skills_instructions>host skills</skills_instructions>",
                        },
                        {
                            "type": "input_text",
                            "text": "<collaboration_mode>Default</collaboration_mode>",
                        },
                        {
                            "type": "input_text",
                            "text": "<plugins_instructions>plugins</plugins_instructions>",
                        },
                    ],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<codex_apps_client_time_context>t1</codex_apps_client_time_context>",
                        }
                    ],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<collaboration_mode>Default</collaboration_mode>",
                        }
                    ],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<codex_apps_client_time_context>t2</codex_apps_client_time_context>",
                        }
                    ],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<skills_instructions>re-injected 1</skills_instructions>",
                        },
                        {
                            "type": "input_text",
                            "text": "<collaboration_mode>Default</collaboration_mode>",
                        },
                    ],
                },
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "working on it"}],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<skills_instructions>re-injected 2</skills_instructions>",
                        },
                        {
                            "type": "input_text",
                            "text": "<collaboration_mode>Default</collaboration_mode>",
                        },
                        {
                            "type": "input_text",
                            "text": "<plugins_instructions>plugins</plugins_instructions>",
                        },
                        {
                            "type": "input_text",
                            "text": "<multi_agent_role>role-1</multi_agent_role>",
                        },
                        {
                            "type": "input_text",
                            "text": "<multi_agent_mode>mode-1</multi_agent_mode>",
                        },
                        {
                            "type": "input_text",
                            "text": "<tools>deferred-tools</tools>",
                        },
                    ],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<multi_agent_role>role-1</multi_agent_role>",
                        },
                        {
                            "type": "input_text",
                            "text": "<multi_agent_mode>mode-1</multi_agent_mode>",
                        },
                        {
                            "type": "input_text",
                            "text": "<tools>deferred-tools</tools>",
                        },
                    ],
                },
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "continue"}],
                },
            ],
        }
    ).encode("utf-8")

    cleaned, stats = normalize("/v1/responses", raw, "antigravity-oauth")
    assert stats == {
        "promoted_bundles": 1,
        "stripped_skills_parts": 2,
        "deduped_parts": 7,
    }
    parsed = json.loads(cleaned)
    inp = parsed["input"]
    # Leading prefix now has base prompt + promoted <app-context> bundle before first user.
    assert inp[0]["role"] == "developer"
    assert inp[0]["content"][0]["text"] == "base system prompt"
    assert inp[1]["role"] == "developer"
    assert inp[1]["content"][0]["text"] == "<app-context>desktop</app-context>"
    assert (
        inp[1]["content"][1]["text"]
        == "<skills_instructions>host skills</skills_instructions>"
    )
    assert inp[2]["role"] == "user"
    assert inp[2]["content"][0]["text"] == "early user prompt 1"
    # Monotonic forward deduplication preserves earlier distinct time contexts (t1 before t2)
    # in place so historical prefix positions never shift and prompt caches stay intact.
    mid_devs = [item for item in inp[2:] if item.get("role") == "developer"]
    assert len(mid_devs) == 3
    assert (
        mid_devs[0]["content"][0]["text"]
        == "<codex_apps_client_time_context>t1</codex_apps_client_time_context>"
    )
    assert (
        mid_devs[1]["content"][0]["text"]
        == "<codex_apps_client_time_context>t2</codex_apps_client_time_context>"
    )
    assert [p["text"] for p in mid_devs[2]["content"]] == [
        "<multi_agent_role>role-1</multi_agent_role>",
        "<multi_agent_mode>mode-1</multi_agent_mode>",
        "<tools>deferred-tools</tools>",
    ]

    # Native and relay routes retain every instruction and its original position.
    cleaned_lane, stats_lane = normalize("/v1/responses", raw, "chatgpt-oauth")
    assert cleaned_lane == raw and stats_lane == {}
    inp_lane = json.loads(raw)["input"]
    # Appending a new turn with updated time context t3 on chatgpt-oauth must leave
    # every prior item in inp_lane byte-identical (100% prefix cache preservation).
    raw_turn_next_obj = json.loads(raw)
    raw_turn_next_obj["input"].extend(
        [
            {
                "type": "message",
                "role": "developer",
                "content": [
                    {
                        "type": "input_text",
                        "text": "<codex_apps_client_time_context>t3</codex_apps_client_time_context>",
                    },
                    {
                        "type": "input_text",
                        "text": "<multi_agent_role>role-1</multi_agent_role>",
                    },
                ],
            },
            {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "next turn"}],
            },
        ]
    )
    cleaned_next, _ = normalize(
        "/v1/responses",
        json.dumps(raw_turn_next_obj).encode("utf-8"),
        "chatgpt-oauth",
    )
    inp_next = json.loads(cleaned_next)["input"]
    assert inp_next[: len(inp_lane)] == inp_lane
    # Non-responses path must stay byte-identical.
    unchanged_path, stats_path = normalize(
        "/v1/chat/completions", raw, "antigravity-oauth"
    )
    assert unchanged_path == raw and stats_path == {}


@pytest.mark.parametrize(
    "lane_name",
    [None, "chatgpt-oauth", "workbuddy-oauth", "traework-oauth", "zhipu-coding-plan"],
)
@pytest.mark.parametrize("array_content", [False, True])
def test_developer_notice_compatibility_preserves_other_lanes(
    lane_name: str | None, array_content: bool
) -> None:
    def developer(text: str) -> dict[str, Any]:
        return {
            "role": "developer",
            "content": [{"type": "input_text", "text": text}]
            if array_content
            else text,
        }

    raw = json.dumps(
        {
            "input": [
                developer("<skills_instructions>old skill</skills_instructions>"),
                {"role": "user", "content": "load the updated skill"},
                developer("<model_switch>new constraints</model_switch>"),
                developer("<skills_instructions>updated skill</skills_instructions>"),
                developer("<collaboration_mode>Plan</collaboration_mode>"),
                developer("<collaboration_mode>Plan</collaboration_mode>"),
                developer("<app-context>displaced context</app-context>"),
            ]
        },
        indent=2,
    ).encode()
    for name in (
        "strip_antigravity_model_switch_items",
        "normalize_antigravity_developer_context",
    ):
        forwarded, stats = MODULE[name]("/v1/responses", raw, lane_name)
        assert forwarded == raw
        assert stats == {}


def test_normalize_antigravity_developer_context_keeps_changed_mode_and_spares_normal_sessions() -> (
    None
):
    normalize = MODULE["normalize_antigravity_developer_context"]
    # Normal session: <app-context> bundle is already in leading prefix -> no-op.
    normal_raw = json.dumps(
        {
            "model": "gemini-4-neon-xhigh",
            "input": [
                {
                    "type": "message",
                    "role": "developer",
                    "content": [{"type": "input_text", "text": "base prompt"}],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<app-context>desktop</app-context>",
                        },
                        {
                            "type": "input_text",
                            "text": "<skills_instructions>skills</skills_instructions>",
                        },
                        {
                            "type": "input_text",
                            "text": "<collaboration_mode>Default</collaboration_mode>",
                        },
                    ],
                },
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "hello"}],
                },
            ],
        }
    ).encode("utf-8")
    out_normal, stats_normal = normalize(
        "/v1/responses", normal_raw, "antigravity-oauth"
    )
    assert out_normal == normal_raw and stats_normal == {}

    # Mode switch mid-session (Default -> Plan): keep the latest changed mode.
    switched_raw = json.dumps(
        {
            "model": "gemini-4-neon-xhigh",
            "input": [
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<collaboration_mode>Default</collaboration_mode>",
                        }
                    ],
                },
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "enter plan mode"}],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<collaboration_mode>Default</collaboration_mode>",
                        }
                    ],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<collaboration_mode>Plan</collaboration_mode>",
                        }
                    ],
                },
            ],
        }
    ).encode("utf-8")
    out_switched, stats_switched = normalize(
        "/v1/responses", switched_raw, "antigravity-oauth"
    )
    assert stats_switched == {"deduped_parts": 1}
    parsed_switched = json.loads(out_switched)
    mid_devs = [
        item for item in parsed_switched["input"][2:] if item.get("role") == "developer"
    ]
    assert len(mid_devs) == 1
    assert (
        mid_devs[0]["content"][0]["text"]
        == "<collaboration_mode>Plan</collaboration_mode>"
    )


def test_native_gemini_first_text_excludes_thought_parts() -> None:
    probe = StreamErrorProbe(
        4096,
        None,
        path="/v1beta/models/gemini-4-hydrogen-xhigh:streamGenerateContent",
        started_at=time.monotonic(),
    )
    probe.feed(
        b'data: {"candidates":[{"content":{"parts":'
        b'[{"text":"thinking","thought":true}]}}]}\n\n'
    )
    assert probe.first_text_ms is None
    probe.feed(
        b'data: {"candidates":[{"content":{"parts":'
        b'[{"text":"answer"}]},"finishReason":"STOP"}]}\n\n'
    )
    assert probe.first_text_ms is not None
    assert probe.terminal_success


def test_stream_probe_supports_passthrough_without_lane_config() -> None:
    """Passthrough SSE probes collect usage/TTFT/errors with zero lane side effects."""
    probe = StreamErrorProbe(
        4096,
        None,
        status=200,
        path="/v1/responses",
        started_at=time.monotonic() - 0.05,
    )
    probe.feed(
        b'data: {"type":"response.output_text.delta","delta":"ok"}\n\n'
        b'data: {"type":"response.completed","response":{"status":"completed",'
        b'"output":[{"type":"message","content":[{"type":"output_text","text":"ok"}]}],'
        b'"usage":{"input_tokens":1000,"input_tokens_details":{"cached_tokens":800},'
        b'"output_tokens":42}}}\n\n'
    )
    probe.finish()
    assert probe.complete is True
    assert probe.terminal_success is True
    assert probe.has_error is False
    assert probe.output_finish_reason == "stop"
    assert probe.first_text_ms is not None and probe.first_text_ms >= 0
    assert (probe.usage_input, probe.usage_cached, probe.usage_output) == (
        1000,
        800,
        42,
    )
    assert probe.scope is None
    assert probe.hold_reason is None
    assert probe.retry_after is None
    assert probe.model_retry_after is None

    err_probe = StreamErrorProbe(4096, None, status=200, path="/v1/responses")
    err_probe.feed(
        b'data: {"type":"response.failed","response":{"status":"failed",'
        b'"error":{"message":"rate limit exceeded"}}}\n\n'
    )
    err_probe.finish()
    assert err_probe.has_error is True
    assert err_probe.terminal_success is False
    assert err_probe.scope is None
    assert err_probe.hold_reason is None
    assert err_probe.retry_after is None
    assert err_probe.model_retry_after is None


def test_passthrough_sse_records_telemetry_and_usage_without_lane_cooldown(
    caplog: Any,
) -> None:
    """Direct API-key passthrough SSE responses must populate TTFT/cache/stream telemetry."""
    ok_sse = (
        b'data: {"type":"response.created","response":{"status":"in_progress"}}\n\n'
        b'data: {"type":"response.output_text.delta","delta":"hello"}\n\n'
        b'data: {"type":"response.completed","response":{"status":"completed",'
        b'"output":[{"type":"message","content":[{"type":"output_text","text":"hello"}]}],'
        b'"usage":{"input_tokens":1000,"input_tokens_details":{"cached_tokens":800},'
        b'"output_tokens":42}}}\n\n'
    )
    fail_sse = (
        b'data: {"type":"response.failed","response":{"status":"failed",'
        b'"error":{"message":"upstream overload"}}}\n\n'
    )
    request_index = {"count": 0}

    class PassthroughSSEUpstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            request_index["count"] += 1
            body = ok_sse if request_index["count"] == 1 else fail_sse
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            pass

    upstream, worker = _serve_local(PassthroughSSEUpstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded)
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = proxy
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    caplog.set_level(logging.INFO)
    try:
        req_body = b'{"model":"gpt-6.2-astra","stream":true}'
        client.request("POST", "/v1/responses", req_body)
        resp1 = client.getresponse()
        assert resp1.status == 200
        assert resp1.read() == ok_sse

        client.request("POST", "/v1/responses", req_body)
        resp2 = client.getresponse()
        assert resp2.status == 200
        assert resp2.read() == fail_sse
        client.close()

        deadline = time.monotonic() + 2.0
        lines: list[str] = []
        while time.monotonic() < deadline:
            lines = [
                rec.getMessage()
                for rec in caplog.records
                if "upstream_result lane=passthrough model=gpt-6.2-astra"
                in rec.getMessage()
            ]
            if len(lines) == 2:
                break
            time.sleep(0.01)
        assert len(lines) == 2
        ok_line, fail_line = lines
        assert "successful=true protocol_result=completed" in ok_line
        assert "first_text_ms=na" not in ok_line
        assert "sse_events=3" in ok_line
        assert "sse_terminal_seen=true sse_text_finish=stop" in ok_line
        assert "usage_in=1000 usage_cached=800 usage_out=42" in ok_line

        assert "capacity=false" in fail_line
        assert "successful=false protocol_result=upstream_error" in fail_line
        assert "sse_terminal_seen=false" in fail_line

        snap = proxy.telemetry.snapshot()["models"]["gpt-6.2-astra"]
        assert snap["samples"] == 1
        assert snap["usage_samples"] == 1
        assert snap["cached_tokens"] == 800
        assert snap["uncached_input_tokens"] == 200
        assert snap["cache_hit_ratio"] == 0.8
        assert snap["first_text_ms"]["n"] == 1
        for lane_state in proxy.lanes.values():
            lane_snap = lane_state.snapshot()
            assert lane_snap["cooldown_active"] is False
            assert lane_snap["model_cooldowns"] == {}
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


def test_strip_antigravity_model_switch_items_removes_mid_session_notices() -> None:
    strip = MODULE["strip_antigravity_model_switch_items"]
    raw = json.dumps(
        {
            "model": "gemini-4-argon-high",
            "input": [
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {"type": "input_text", "text": "initial system prompt"}
                    ],
                },
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "hello"}],
                },
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "hi there"}],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<model_switch>\nYou are Codex...\n</model_switch>",
                        }
                    ],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<collaboration_mode>Default</collaboration_mode>",
                        }
                    ],
                },
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "turn 2"}],
                },
                {
                    "role": "developer",
                    "content": "<model_switch>second switch</model_switch>",
                },
            ],
        }
    ).encode("utf-8")

    cleaned, removed = strip("/v1/responses", raw, "antigravity-oauth")
    assert removed == {"model_switch": 2}
    parsed = json.loads(cleaned)
    assert len(parsed["input"]) == 5
    roles = [item["role"] for item in parsed["input"]]
    assert roles == ["developer", "user", "assistant", "developer", "user"]
    assert (
        parsed["input"][3]["content"][0]["text"]
        == "<collaboration_mode>Default</collaboration_mode>"
    )

    # Other /responses lanes retain model-specific developer instructions.
    cleaned_lane, removed_lane = strip("/v1/responses", raw, "chatgpt-oauth")
    assert cleaned_lane == raw and removed_lane == {}
    # Non-responses path must stay byte-identical.
    unchanged_path, removed_path = strip(
        "/v1/chat/completions", raw, "antigravity-oauth"
    )
    assert unchanged_path == raw and removed_path == {}


def test_strip_antigravity_model_switch_items_removes_prefix_notices_too() -> None:
    # Aborted-turn sessions accumulate <model_switch> developer notices before
    # the first assistant output; the strip must reach them (2026-11-22 live
    # 429 evidence) while still sparing user-quoted, unclosed, and multi-part
    # developer items.
    strip = MODULE["strip_antigravity_model_switch_items"]
    raw = json.dumps(
        {
            "model": "gemini-3.8-flash-high",
            "input": [
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {"type": "input_text", "text": "initial system prompt"}
                    ],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<model_switch>turn 1</model_switch>",
                        }
                    ],
                },
                {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<model_switch>user quoted</model_switch>",
                        }
                    ],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {"type": "input_text", "text": "<collaboration_mode>x"},
                        {
                            "type": "input_text",
                            "text": "<model_switch>multipart</model_switch>",
                        },
                    ],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {"type": "input_text", "text": "<model_switch>unclosed"}
                    ],
                },
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "go"}],
                },
                {
                    "type": "reasoning",
                    "encrypted_content": "enc",
                },
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "ok"}],
                },
            ],
        }
    ).encode("utf-8")

    cleaned, removed = strip("/v1/responses", raw, "antigravity-oauth")
    assert removed == {"model_switch": 1}
    parsed = json.loads(cleaned)
    assert len(parsed["input"]) == 7
    assert parsed["input"][0]["content"][0]["text"] == "initial system prompt"
    assert (
        parsed["input"][1]["content"][0]["text"]
        == "<model_switch>user quoted</model_switch>"
    )
    assert (
        parsed["input"][2]["content"][1]["text"]
        == "<model_switch>multipart</model_switch>"
    )
    assert parsed["input"][3]["content"][0]["text"] == "<model_switch>unclosed"


def test_strip_antigravity_skills_instructions_standalone_and_bundle() -> None:
    # Turn re-inits inject standalone <skills_instructions> developer items
    # (2026-11-22 17:10Z live 429 evidence); the session-start multi-part
    # bundle carries the same tag as one part and must survive untouched.
    strip = MODULE["strip_antigravity_model_switch_items"]
    raw = json.dumps(
        {
            "model": "gemini-4-neon-xhigh",
            "input": [
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<app-context>base</app-context>",
                        },
                        {
                            "type": "input_text",
                            "text": "<skills_instructions>host skills</skills_instructions>",
                        },
                        {
                            "type": "input_text",
                            "text": "<collaboration_mode>Default</collaboration_mode>",
                        },
                    ],
                },
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "hi"}],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<skills_instructions>re-injected</skills_instructions>",
                        }
                    ],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<skills_instructions>update</skills_instructions>",
                        }
                    ],
                },
                {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<skills_instructions>user quoted</skills_instructions>",
                        }
                    ],
                },
            ],
        }
    ).encode("utf-8")

    cleaned, removed = strip("/v1/responses", raw, "antigravity-oauth")
    assert removed == {"skills_instructions": 2}
    parsed = json.loads(cleaned)
    assert len(parsed["input"]) == 3
    assert parsed["input"][0]["content"][1]["text"].startswith(
        "<skills_instructions>host skills"
    )
    assert parsed["input"][0]["content"][2]["text"].startswith("<collaboration_mode>")
    assert (
        parsed["input"][2]["content"][0]["text"]
        == "<skills_instructions>user quoted</skills_instructions>"
    )


def test_collapse_antigravity_retry_user_turns_keeps_latest_only() -> None:
    collapse = MODULE["collapse_antigravity_retry_user_turns"]
    body = json.dumps(
        {
            "model": "gemini-4-hydrogen-xhigh",
            "input": [
                {"role": "user", "content": "initial task"},
                {"role": "user", "content": "继续"},
                {"role": "user", "content": "继续"},
                {"role": "user", "content": "continue"},
                {"role": "user", "content": "continue"},
                {"role": "user", "content": "final task"},
            ],
            "stream": True,
        },
        ensure_ascii=False,
    ).encode()

    normalized, removed = collapse("/v1/responses", body, "antigravity-oauth")

    assert removed == 2
    assert [item["content"] for item in json.loads(normalized)["input"]] == [
        "initial task",
        "继续",
        "continue",
        "final task",
    ]


def test_collapse_antigravity_retry_user_turns_works_after_history() -> None:
    collapse = MODULE["collapse_antigravity_retry_user_turns"]
    body = json.dumps(
        {
            "model": "gemini-3.8-flash-high",
            "input": [
                {"role": "user", "content": "initial task"},
                {"role": "assistant", "content": "partial result"},
                {"type": "function_call", "name": "inspect", "arguments": "{}"},
                {
                    "type": "function_call_output",
                    "call_id": "inspect",
                    "output": "result",
                },
                {"role": "user", "content": "继续"},
                {"role": "developer", "content": "<collaboration_mode>"},
                {"role": "user", "content": "继续"},
                {"role": "user", "content": "继续"},
            ],
        },
        ensure_ascii=False,
    ).encode()

    normalized, removed = collapse("/v1/responses", body, "antigravity-oauth")
    parsed = json.loads(normalized)

    assert removed == 1
    assert [item.get("role") for item in parsed["input"]] == [
        "user",
        "assistant",
        None,
        None,
        "user",
        "developer",
        "user",
    ]
    assert parsed["input"][-1]["content"] == "继续"


@pytest.mark.parametrize(
    "lane", ["antigravity-oauth", "chatgpt-oauth", "workbuddy-oauth"]
)
def test_collapse_antigravity_retry_user_turns_does_not_touch_normal_history(
    lane: str,
) -> None:
    collapse = MODULE["collapse_antigravity_retry_user_turns"]
    body = json.dumps(
        {
            "model": "gemini-4-hydrogen-xhigh",
            "input": [
                {"role": "user", "content": "继续"},
                {"role": "assistant", "content": "已完成"},
                {"role": "user", "content": "继续"},
                {
                    "role": "user",
                    "content": [{"type": "input_image", "image_url": "x"}],
                },
            ],
        },
        ensure_ascii=False,
    ).encode()

    normalized, removed = collapse("/v1/responses", body, lane)

    assert removed == 0
    assert normalized == body


def test_neutralize_agent_identity_sentences_keeps_paths_and_product_mentions() -> None:
    neutralize_sentences = MODULE["neutralize_agent_identity_sentences"]

    assert (
        neutralize_sentences(
            "You are Claude Code, Anthropic\u2019s official CLI for Claude."
        )
        == "You are a coding assistant."
    )
    assert (
        neutralize_sentences(
            "You are Claude Code, Anthropic's official CLI for Claude. You help."
        )
        == "You are a coding assistant. You help."
    )
    assert (
        neutralize_sentences(
            "You are Claude Code, Anthropic's official CLI for Claude, "
            "running within the Claude Agent SDK. You help."
        )
        == "You are a coding assistant. You help."
    )
    assert (
        neutralize_sentences(
            "You are a Claude agent, built on Anthropic\u2019s Claude Agent SDK."
        )
        == "You are a coding assistant."
    )
    assert (
        neutralize_sentences("You are DeepSeek Harness, a coding agent.")
        == "You are a coding assistant, a coding agent."
    )
    assert (
        neutralize_sentences("see deepseek harness docs, model deepseek-v4.1-flash")
        == "see deepseek harness docs, model deepseek-v4.1-flash"
    )
    assert (
        neutralize_sentences("you are ZCode, an interactive agent")
        == "you are a coding assistant, an interactive agent"
    )
    assert (
        neutralize_sentences("You are WorkBuddy, an assistant.")
        == "You are a coding assistant, an assistant."
    )
    assert (
        neutralize_sentences("You are Codex, based on GPT-6.")
        == "You are a coding agent."
    )
    # The model marker is a whole model id; stopping at the digits used to
    # leave "You are a coding agent-terra," behind.
    assert (
        neutralize_sentences("You are Codex, based on GPT-5.6-terra. You run.")
        == "You are a coding agent. You run."
    )
    assert (
        neutralize_sentences(
            "You are Codex, an agent based on GPT-5.1-codex-max, in the CLI."
        )
        == "You are a coding agent, in the CLI."
    )
    assert (
        neutralize_sentences("You are Codex, an agent based on GPT-6.1-sol, running.")
        == "You are a coding agent, running."
    )
    assert (
        neutralize_sentences(
            "You are a coding agent running in the Codex CLI, a terminal-based "
            "coding assistant. Codex CLI is an open source project led by OpenAI. "
            "Keep changes minimal."
        )
        == "You are a coding agent. Keep changes minimal."
    )
    assert (
        neutralize_sentences(
            "you are a coding agent running in Codex CLI, a terminal assistant."
        )
        == "you are a coding agent."
    )
    unchanged = (
        r"Read C:\x\.zcode\skills\a.md and ~/.codex/config.toml; "
        "GPT-5, OpenAI, ChatGPT, ZCode and the Codex CLI"
    )
    assert neutralize_sentences(unchanged) == unchanged


def test_neutralize_agent_identity_text_rewrites_only_the_identity_sentence() -> None:
    neutralize = MODULE["neutralize_agent_identity_text"]
    handoff = (
        "Another language model started to solve this problem and produced a "
        'summary of its thinking process. It quoted "You are Codex, an agent '
        'based on GPT-5" and mentioned ChatGPT desktop, OpenAI, and '
        "~/.codex/config.toml."
    )
    body = json.dumps(
        {
            "model": "gemini-3.8-flash-high",
            "input": [
                {
                    "role": "developer",
                    "content": "You are Codex, a coding agent based on GPT-5.",
                },
                {"role": "user", "content": handoff},
                {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "log line: 'you are ZCode' appears here",
                        },
                        {"type": "input_image", "image_url": "x"},
                    ],
                },
                {
                    "role": "user",
                    "content": "Check how Codex handles gpt-6-luna and ChatGPT desktop",
                },
                {"role": "assistant", "content": "You are Codex."},
                {
                    "type": "function_call_output",
                    "output": "You are Codex, an agent based on GPT-5.",
                },
            ],
        },
        ensure_ascii=False,
    ).encode()

    normalized, stats = neutralize("/v1/responses", body, "antigravity-oauth")
    parsed = json.loads(normalized)

    assert stats == {"developer_parts": 1}
    assert parsed["input"][0]["content"] == "You are a coding agent."
    assert parsed["input"][1]["content"] == (
        "Another language model started to solve this problem and produced a "
        'summary of its thinking process. It quoted "You are Codex, an agent '
        'based on GPT-5" '
        "and mentioned ChatGPT desktop, OpenAI, and ~/.codex/config.toml."
    )
    assert (
        parsed["input"][2]["content"][0]["text"]
        == "log line: 'you are ZCode' appears here"
    )
    assert parsed["input"][2]["content"][1] == {"type": "input_image", "image_url": "x"}
    assert (
        parsed["input"][3]["content"]
        == "Check how Codex handles gpt-6-luna and ChatGPT desktop"
    )
    assert parsed["input"][4]["content"] == "You are Codex."
    assert parsed["input"][5]["output"] == "You are Codex, an agent based on GPT-5."
    # A second pass changes nothing, and a body without an identity sentence
    # comes back as the same bytes.
    assert neutralize("/v1/responses", normalized, "antigravity-oauth") == (
        normalized,
        {},
    )
    clean = json.dumps(
        {
            "model": "gemini-3.8-flash-high",
            "input": [
                {"role": "user", "content": "Codex and GPT mentioned in passing"}
            ],
        }
    ).encode()
    assert neutralize("/v1/responses", clean, "antigravity-oauth") == (clean, {})


@pytest.mark.parametrize(
    "lane",
    [
        "antigravity-oauth",
        "traework-oauth",
        "workbuddy-oauth",
        "workbuddy-intl-oauth",
        "zcode-start-plan",
        "zhipu-coding-plan",
    ],
)
@pytest.mark.parametrize(
    "path", ["/v1/responses", "/v1/chat/completions", "/v1/messages"]
)
def test_identity_cleaning_preserves_user_translation_and_editing_material(
    lane: str, path: str
) -> None:
    text = (
        "Translate the following exact English prompt into Chinese, preserving its "
        "product name, then edit its grammar:\n"
        "You are OpenCode, an open-source coding assistant.\n"
        "You are Trae, an AI IDE.\n"
        "x-anthropic-billing-header: cc_version=2.1.321; cch=source-example;"
    )
    content = [
        {"type": "input_text" if path.endswith("responses") else "text", "text": text}
    ]
    key = "input" if path.endswith("responses") else "messages"
    payload = {"model": "example", key: [{"role": "user", "content": content}]}
    body = json.dumps(payload, ensure_ascii=False, indent=2).encode()
    assert MODULE["neutralize_agent_identity_text"](path, body, lane) == (body, {})
    if path.endswith("responses"):
        payload["input"] = text
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode()
        assert MODULE["neutralize_agent_identity_text"](path, body, lane) == (body, {})


def test_neutralize_agent_identity_text_covers_workbuddy_and_start_plan_lanes() -> None:
    neutralize = MODULE["neutralize_agent_identity_text"]
    chat = json.dumps(
        {
            "model": "deepseek-v4.1-flash-wb",
            "messages": [
                {
                    "role": "system",
                    "content": "You are DeepSeek Harness. Use model deepseek-v4.1-flash-wb.",
                },
                {
                    "role": "developer",
                    "content": [
                        {
                            "type": "text",
                            "text": "You are Claude Code, Anthropic's official CLI for Claude.",
                        }
                    ],
                },
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "You are CodeBuddy, an assistant."},
                        {"type": "image_url", "image_url": {"url": "x"}},
                    ],
                },
                {"role": "assistant", "content": "You are Codex."},
            ],
        },
        ensure_ascii=False,
    ).encode()

    normalized, stats = neutralize("/v1/chat/completions", chat, "workbuddy-oauth")
    parsed = json.loads(normalized)

    assert stats == {"developer_parts": 1, "system_parts": 1}
    assert (
        parsed["messages"][0]["content"]
        == "You are a coding assistant. Use model deepseek-v4.1-flash-wb."
    )
    assert parsed["messages"][1]["content"][0]["text"] == "You are a coding assistant."
    assert (
        parsed["messages"][2]["content"][0]["text"]
        == "You are CodeBuddy, an assistant."
    )
    assert parsed["messages"][2]["content"][1] == {
        "type": "image_url",
        "image_url": {"url": "x"},
    }
    assert parsed["messages"][3]["content"] == "You are Codex."

    messages = json.dumps(
        {
            "model": "glm-5.3-flash-start",
            "system": [{"type": "text", "text": "You are Codex, based on GPT-6."}],
            "messages": [
                {
                    "role": "user",
                    "content": (
                        "You are ZCode, an interactive agent. See "
                        r"C:\Users\u\.zcode\skills\a\SKILL.md"
                    ),
                }
            ],
        },
        ensure_ascii=False,
    ).encode()

    normalized, stats = neutralize("/v1/messages", messages, "zcode-start-plan")
    parsed = json.loads(normalized)

    assert stats == {"system_parts": 1}
    assert parsed["system"] == [{"type": "text", "text": "You are a coding agent."}]
    assert parsed["messages"][0]["content"] == (
        "You are ZCode, an interactive agent. "
        r"See C:\Users\u\.zcode\skills\a\SKILL.md"
    )
    # Responses instructions are eligible for cleaning; string input is user
    # task data and stays verbatim on every lane.
    responses_top = json.dumps(
        {
            "model": "glm-5.3-flash-wb",
            "instructions": (
                "You are Claude Code, Anthropic's official CLI for Claude, "
                "running within the Claude Agent SDK."
            ),
            "input": "You are ZCode, an interactive agent.",
        },
        ensure_ascii=False,
    ).encode()
    normalized_top, stats_top = neutralize(
        "/v1/responses", responses_top, "workbuddy-oauth"
    )
    parsed_top = json.loads(normalized_top)
    assert stats_top == {"system_parts": 1}
    assert parsed_top["instructions"] == "You are a coding assistant."
    assert parsed_top["input"] == "You are ZCode, an interactive agent."

    normalized_agy_top, stats_agy_top = neutralize(
        "/v1/responses", responses_top, "antigravity-oauth"
    )
    parsed_agy_top = json.loads(normalized_agy_top)
    assert stats_agy_top == {"system_parts": 1}
    assert parsed_agy_top["instructions"] == "You are a coding assistant."
    assert parsed_agy_top["input"] == "You are ZCode, an interactive agent."

    # The official-client lane, unlisted lanes, and non-chat routes keep their
    # bytes.
    assert neutralize("/v1/responses", chat, "chatgpt-oauth") == (chat, {})
    assert neutralize("/v1/responses", chat, None) == (chat, {})
    assert neutralize("/v1/models", chat, "workbuddy-oauth") == (chat, {})

    # zhipu-coding-plan is an openai-compatibility coding-plan lane and scrubs
    # foreign agent identity sentences alongside billing attribution headers.
    zhipu_out, zhipu_stats = neutralize(
        "/v1/chat/completions", chat, "zhipu-coding-plan"
    )
    assert zhipu_stats == {"developer_parts": 1, "system_parts": 1}
    assert zhipu_out != chat


def test_neutralize_agent_identity_text_scopes_antigravity_and_billing_attribution() -> (
    None
):
    neutralize = MODULE["neutralize_agent_identity_text"]
    agy_prompt = (
        "You are Antigravity, a powerful agentic AI coding assistant designed by "
        "the Google Deepmind team.\nFollow repository instructions."
    )
    agy_chat = json.dumps(
        {
            "model": "glm-5.3-flash-wb",
            "messages": [
                {"role": "system", "content": agy_prompt},
                {"role": "user", "content": agy_prompt},
            ],
        },
        ensure_ascii=False,
    ).encode()

    wb_out, wb_stats = neutralize("/v1/chat/completions", agy_chat, "workbuddy-oauth")
    wb_parsed = json.loads(wb_out)
    assert wb_stats == {"system_parts": 1}
    assert (
        wb_parsed["messages"][0]["content"]
        == "You are a coding assistant.\nFollow repository instructions."
    )
    assert wb_parsed["messages"][1]["content"] == agy_prompt

    zcode_out, zcode_stats = neutralize(
        "/v1/chat/completions", agy_chat, "zcode-start-plan"
    )
    assert zcode_stats == {"system_parts": 1}
    assert zcode_out == wb_out

    # Antigravity is the native client on `antigravity-oauth`, so its own
    # identity line stays untouched there.
    assert neutralize("/v1/chat/completions", agy_chat, "antigravity-oauth") == (
        agy_chat,
        {},
    )

    # Claude Code's per-turn `cch=` billing header is stripped on non-Claude
    # coding-plan lanes so two turns with different `cch=` hashes serialize to
    # identical cacheable prefixes without leaving an empty text block.
    def make_claude_messages(cch: str) -> bytes:
        return json.dumps(
            {
                "model": "glm-5.3-flash-start",
                "system": [
                    {
                        "type": "text",
                        "text": (
                            "x-anthropic-billing-header: cc_version=2.1.321.abc; "
                            f"cc_entrypoint=cli; cch={cch};"
                        ),
                    },
                    {
                        "type": "text",
                        "text": (
                            "You are Claude Code, Anthropic's official CLI for Claude."
                        ),
                    },
                ],
                "messages": [
                    {
                        "role": "user",
                        "content": "Explain x-anthropic-billing-header behavior.",
                    }
                ],
            },
            ensure_ascii=False,
        ).encode()

    turn1_out, turn1_stats = neutralize(
        "/v1/messages", make_claude_messages("1111aaaa"), "zcode-start-plan"
    )
    turn2_out, turn2_stats = neutralize(
        "/v1/messages", make_claude_messages("2222bbbb"), "zcode-start-plan"
    )
    assert turn1_stats == {"system_parts": 2}
    assert turn2_stats == {"system_parts": 2}
    assert turn1_out == turn2_out
    parsed_turn = json.loads(turn1_out)
    assert parsed_turn["system"] == [
        {"type": "text", "text": "You are a coding assistant."}
    ]
    assert (
        parsed_turn["messages"][0]["content"]
        == "Explain x-anthropic-billing-header behavior."
    )

    # zhipu-coding-plan also strips per-turn cch= billing headers so Claude Code
    # turns preserve prompt-cache prefix stability on BigModel.
    zhipu_t1, zhipu_t1_stats = neutralize(
        "/v1/messages", make_claude_messages("3333cccc"), "zhipu-coding-plan"
    )
    zhipu_t2, zhipu_t2_stats = neutralize(
        "/v1/messages", make_claude_messages("4444dddd"), "zhipu-coding-plan"
    )
    assert zhipu_t1_stats == {"system_parts": 2}
    assert zhipu_t2_stats == {"system_parts": 2}
    assert zhipu_t1 == zhipu_t2 == turn1_out

    # OpenCode identity lines are neutralized across non-native lanes while
    # Trae self-intro is preserved on traework-oauth and scrubbed elsewhere.
    trae_oc_payload = json.dumps(
        {
            "model": "glm-5.3-flash-trae",
            "messages": [
                {
                    "role": "system",
                    "content": "You are Trae, an AI IDE.\nYou are OpenCode.",
                },
                {
                    "role": "user",
                    "content": "Keep `You are Trae` and ~/.opencode/config intact.",
                },
            ],
        },
        ensure_ascii=False,
    ).encode()
    trae_native_out, trae_native_stats = neutralize(
        "/v1/chat/completions", trae_oc_payload, "traework-oauth"
    )
    trae_native_parsed = json.loads(trae_native_out)
    assert trae_native_stats == {"system_parts": 1}
    assert (
        trae_native_parsed["messages"][0]["content"]
        == "You are Trae, an AI IDE.\nYou are a coding assistant."
    )
    assert (
        trae_native_parsed["messages"][1]["content"]
        == "Keep `You are Trae` and ~/.opencode/config intact."
    )

    wb_from_trae_out, wb_from_trae_stats = neutralize(
        "/v1/chat/completions", trae_oc_payload, "workbuddy-oauth"
    )
    wb_from_trae_parsed = json.loads(wb_from_trae_out)
    assert wb_from_trae_stats == {"system_parts": 1}
    assert (
        wb_from_trae_parsed["messages"][0]["content"]
        == "You are a coding assistant, an AI IDE.\nYou are a coding assistant."
    )


def test_traework_oauth_risk_signal_latches_account_restriction_and_ignores_edge_403() -> (
    None
):
    risk_signal = MODULE["oauth_risk_signal"]
    suspended = json.dumps(
        {
            "error": {
                "code": "account_suspended",
                "message": "Account has been suspended",
            }
        }
    ).encode()
    assert risk_signal("traework-oauth", 403, suspended) == ("account_restricted", None)

    auth_err = json.dumps(
        {"error": {"type": "authentication_error", "message": "Token revoked"}}
    ).encode()
    assert risk_signal("traework-oauth", 401, auth_err) == (
        "authentication_required",
        None,
    )

    edge_html = b"<html><title>Access denied</title><body>Cloudflare 403</body></html>"
    assert risk_signal("traework-oauth", 403, edge_html) == (None, None)


def test_lane_less_requests_drop_only_library_default_user_agents() -> None:
    """A declared relay model has no lane, so the agent denylist must not apply.

    The official Codex desktop UA reads as "codex" to that list and the astra
    relay path depends on it passing unchanged. Only a library default is
    dropped: CPA forwards the client User-Agent to openai-compatibility
    providers, and a Cloudflare 1010 on `Python-urllib` parks the model for
    every client for 20+ minutes on v8.1.29 (upstream #9138).
    """
    filter_headers = MODULE["filter_upstream_request_headers"]
    for library_ua in (
        "Python-urllib/3.12",
        "curl/8.5.0",
        "Wget/1.21.4",
        "python-requests/2.32.3",
        "Go-http-client/2.0",
        "axios/1.7.9",
        "okhttp/4.12.0",
        "Java/17.0.2",
        "Python/3.12 aiohttp/3.9.5",
        "node-fetch/1.0 (+https://github.com/bitinn/node-fetch)",
    ):
        assert filter_headers(
            {"User-Agent": library_ua, "Authorization": "Bearer local-cpa-key"},
            None,
        ) == {"Authorization": "Bearer local-cpa-key"}

    for client_ua in (
        "Codex Desktop/0.174.0-alpha.17 (Windows 10.0.26300; x86_64)",
        "codex_cli_rs/0.171.0 (Windows 10.0.26300; x86_64)",
        "cli-proxy-openai-compat",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        # Agent products are not judged on a lane-less request.
        "claude-cli/2.1.321 (external, cli)",
    ):
        assert filter_headers({"User-Agent": client_ua}, None) == {
            "User-Agent": client_ua
        }

    # Only User-Agent is judged; Originator and session headers pass untouched.
    assert filter_headers(
        {
            "Originator": "codex_cli_rs",
            "Session_id": "019a0000-0000-7000-8000-000000000001",
            "User-Agent": "Python-urllib/3.12",
        },
        None,
    ) == {
        "Originator": "codex_cli_rs",
        "Session_id": "019a0000-0000-7000-8000-000000000001",
    }

    # Lanes keep their own policy: the same library UA is already stripped on
    # zhipu-coding-plan, and a Codex UA still passes on chatgpt-oauth.
    assert (
        filter_headers({"User-Agent": "Python-urllib/3.12"}, "zhipu-coding-plan") == {}
    )
    assert filter_headers({"User-Agent": "codex_cli_rs/0.171.0"}, "chatgpt-oauth") == {
        "User-Agent": "codex_cli_rs/0.171.0"
    }


def test_chatgpt_oauth_strips_foreign_client_headers_and_preserves_codex_headers() -> (
    None
):
    filter_headers = MODULE["filter_upstream_request_headers"]
    foreign_raw = {
        "Authorization": "Bearer local-cpa-key",
        "x-api-key": "local-cpa-key",
        "User-Agent": "claude-cli/2.1.321 (external, cli)",
        "Originator": "antigravity",
        "anthropic-beta": "claude-code-20250219,oauth-2025-04-20",
        "anthropic-version": "2023-06-01",
        "x-claude-code-session-id": "sess-1",
        "x-stainless-lang": "js",
        "x-zcode-session": "z-1",
        "x-opencode-session-id": "oc-1",
        "x-trae-trace": "tr-1",
        "x-workbuddy-client": "wb-1",
        "Accept-Encoding": "gzip, zstd",
        "Content-Type": "application/json",
    }
    filtered_chatgpt = filter_headers(foreign_raw, "chatgpt-oauth")
    assert filtered_chatgpt == {
        "Authorization": "Bearer local-cpa-key",
        "x-api-key": "local-cpa-key",
        "Content-Type": "application/json",
    }

    # Non-native coding-plan lanes strip foreign SDK / client fingerprint
    # headers while keeping protocol headers (anthropic-version).
    filtered_wb = filter_headers(foreign_raw, "workbuddy-oauth")
    assert filtered_wb["anthropic-version"] == "2023-06-01"
    assert filtered_wb["x-workbuddy-client"] == "wb-1"
    assert "User-Agent" not in filtered_wb
    assert "Originator" not in filtered_wb
    assert "anthropic-beta" not in filtered_wb
    assert "x-claude-code-session-id" not in filtered_wb
    assert "x-stainless-lang" not in filtered_wb
    assert "x-zcode-session" not in filtered_wb
    assert "x-opencode-session-id" not in filtered_wb
    assert "x-trae-trace" not in filtered_wb
    assert "Accept-Encoding" not in filtered_wb

    wb_native = {
        "User-Agent": "WorkBuddy/1.0",
        "Originator": "codebuddy",
        "x-workbuddy-client": "wb-1",
    }
    assert filter_headers(wb_native, "workbuddy-oauth") == wb_native

    # Native Antigravity headers survive on antigravity-oauth while foreign
    # client headers are stripped.
    ag_native = {
        **foreign_raw,
        "User-Agent": "antigravity/1.0",
        "Originator": "antigravity",
        "x-codex-window-id": "win-1",
    }
    filtered_ag = filter_headers(ag_native, "antigravity-oauth")
    assert filtered_ag["User-Agent"] == "antigravity/1.0"
    assert filtered_ag["Originator"] == "antigravity"
    assert filtered_ag["anthropic-version"] == "2023-06-01"
    assert "anthropic-beta" not in filtered_ag
    assert "x-claude-code-session-id" not in filtered_ag
    assert "x-stainless-lang" not in filtered_ag
    assert "x-zcode-session" not in filtered_ag
    assert "x-opencode-session-id" not in filtered_ag
    assert "x-trae-trace" not in filtered_ag
    assert "x-workbuddy-client" not in filtered_ag
    assert "x-codex-window-id" not in filtered_ag

    # Native Claude lane preserves all Claude / Anthropic headers (except Accept-Encoding).
    filtered_claude = filter_headers(foreign_raw, "claude-oauth")
    assert filtered_claude["User-Agent"] == "claude-cli/2.1.321 (external, cli)"
    assert filtered_claude["anthropic-beta"] == "claude-code-20250219,oauth-2025-04-20"
    assert filtered_claude["x-claude-code-session-id"] == "sess-1"
    assert "Accept-Encoding" not in filtered_claude

    # Official Codex Desktop / CLI headers pass through verbatim on chatgpt-oauth
    # without injecting X-OpenAI-Internal-Codex-Responses-Lite (which requires
    # reasoning.context="all_turns" and otherwise triggers upstream HTTP 400).
    codex_raw = {
        "Authorization": "Bearer local-cpa-key",
        "Originator": "Codex Desktop",
        "User-Agent": "Codex Desktop/0.116.0 (Windows 10.0.26100; x86_64)",
        "Session_id": "019a0000-0000-7000-8000-000000000001",
    }
    assert filter_headers(codex_raw, "chatgpt-oauth") == codex_raw
    explicit_lite_raw = {
        **codex_raw,
        "x-openai-internal-codex-responses-lite": "true",
    }
    assert filter_headers(explicit_lite_raw, "chatgpt-oauth") == explicit_lite_raw

    # Reverse-proxy chain headers injected by Nginx/Caddy are always stripped
    # before forwarding to loopback CPA across all lanes.
    proxy_chain_raw = {
        "Authorization": "Bearer local-cpa-key",
        "Content-Type": "application/json",
        "X-Forwarded-For": "203.0.113.10",
        "X-Forwarded-Proto": "https",
        "X-Forwarded-Host": "cpa.example.com",
        "X-Forwarded-Port": "443",
        "X-Real-IP": "203.0.113.10",
        "Forwarded": "for=203.0.113.10;proto=https",
        "Via": "1.1 nginx",
    }
    for lane in (
        "chatgpt-oauth",
        "antigravity-oauth",
        "workbuddy-oauth",
        "zhipu-coding-plan",
        "claude-oauth",
        None,
    ):
        assert filter_headers(proxy_chain_raw, lane) == {
            "Authorization": "Bearer local-cpa-key",
            "Content-Type": "application/json",
        }

    # zhipu-coding-plan strips cross-ecosystem SDK/agent headers and foreign UAs
    # while keeping protocol headers.
    zhipu_foreign = {
        **foreign_raw,
        "User-Agent": "Cursor/0.50.0",
        "Originator": "cline",
        "x-codex-window-id": "win-1",
    }
    filtered_zhipu = filter_headers(zhipu_foreign, "zhipu-coding-plan")
    assert filtered_zhipu == {
        "Authorization": "Bearer local-cpa-key",
        "x-api-key": "local-cpa-key",
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }

    # WorkBuddy lane also strips extended non-official IDE / HTTP client UAs.
    for foreign_ua in (
        "Cursor/0.50.0",
        "Windsurf/1.4.0",
        "Go-http-client/1.1",
        "axios/1.7.9",
        "python-requests/2.32.3",
    ):
        filtered_wb_ua = filter_headers(
            {"User-Agent": foreign_ua, "Content-Type": "application/json"},
            "workbuddy-oauth",
        )
        assert filtered_wb_ua == {"Content-Type": "application/json"}

    # Trae CN lane keeps native Trae headers and anthropic-version while
    # stripping cross-ecosystem headers and all non-Trae User-Agent/Originator.
    filtered_trae = filter_headers(
        {
            **foreign_raw,
            "x-codex-window-id": "win-1",
            "User-Agent": "Cursor/0.50.0",
        },
        "traework-oauth",
    )
    assert filtered_trae == {
        "Authorization": "Bearer local-cpa-key",
        "x-api-key": "local-cpa-key",
        "anthropic-version": "2023-06-01",
        "x-trae-trace": "tr-1",
        "Content-Type": "application/json",
    }
    trae_native = {
        "User-Agent": "Trae/0.1.61",
        "Originator": "trae-solo",
        "x-trae-trace": "tr-1",
    }
    assert filter_headers(trae_native, "traework-oauth") == trae_native

    captured_headers: list[dict[str, str]] = []

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            _ = self.rfile.read(int(self.headers["Content-Length"]))
            captured_headers.append({k.lower(): v for k, v in self.headers.items()})
            data = b'{"status":"completed","output":[]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: Any) -> None:
            pass

    body = json.dumps(
        {
            "model": "gpt-6-luna",
            "store": False,
            "stream": False,
            "input": [{"role": "user", "content": "ping"}],
        }
    ).encode()
    upstream, _ = _serve_local(Upstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded)
    server, _ = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = proxy
    try:
        conn1 = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        conn1.request(
            "POST",
            "/v1/responses",
            body,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "claude-cli/2.1.321 (external, cli)",
                "anthropic-beta": "claude-code-20250219",
                "x-stainless-runtime": "node",
            },
        )
        resp1 = conn1.getresponse()
        resp1.read()
        conn1.close()
        assert resp1.status == 200

        conn2 = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        conn2.request(
            "POST",
            "/v1/responses",
            body,
            headers={
                "Content-Type": "application/json",
                "Originator": "codex_cli_rs",
                "User-Agent": "codex_cli_rs/0.116.0 (Windows 10.0.26100; x86_64)",
            },
        )
        resp2 = conn2.getresponse()
        resp2.read()
        conn2.close()
        assert resp2.status == 200

        assert len(captured_headers) == 2
        assert "user-agent" not in captured_headers[0]
        assert "anthropic-beta" not in captured_headers[0]
        assert "x-stainless-runtime" not in captured_headers[0]
        assert "x-openai-internal-codex-responses-lite" not in captured_headers[0]
        assert captured_headers[1]["originator"] == "codex_cli_rs"
        assert captured_headers[1]["user-agent"].startswith("codex_cli_rs/0.116.0")
        assert "x-openai-internal-codex-responses-lite" not in captured_headers[1]
    finally:
        for service in (server, upstream):
            service.shutdown()


def test_neutralize_agent_identity_text_covers_second_codex_line_on_antigravity() -> (
    None
):
    neutralize = MODULE["neutralize_agent_identity_text"]
    clause = MODULE["_neutralize_lane_identity_sentences"]
    second_line = (
        "As Codex, you are a curious, thoughtful collaborator and a lucid "
        "communicator. Read ~/.codex/config.toml when asked."
    )
    older_wording = (
        "As Codex, you are an excellent communicator with a rich inner life."
    )

    # Both known prompt generations lose the identity clause alone; the rest of
    # the sentence, its casing and the path are kept, and a second pass is a
    # no-op.
    cleaned = clause(second_line, "antigravity-oauth")
    assert cleaned == (
        "As a coding assistant, you are a curious, thoughtful collaborator and a "
        "lucid communicator. Read ~/.codex/config.toml when asked."
    )
    assert clause(cleaned, "antigravity-oauth") == cleaned
    assert clause(older_wording, "antigravity-oauth") == (
        "As a coding assistant, you are an excellent communicator with a rich inner "
        "life."
    )
    assert clause("it says as Codex, you are warm today.", "antigravity-oauth") == (
        "it says as Codex, you are warm today."
    )

    # `instructions`, a developer item restating the base prompt and a user
    # handoff summary are all rewritten on this lane; tool output keeps its
    # bytes.
    payload = json.dumps(
        {
            "model": "gemini-4-hydrogen-xhigh",
            "instructions": "You are Codex, an agent based on GPT-6.\n" + second_line,
            "input": [
                {
                    "role": "developer",
                    "content": [{"type": "input_text", "text": second_line}],
                },
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_text",
                            "text": (
                                "Another language model started to solve this "
                                "problem.\n" + second_line
                            ),
                        }
                    ],
                },
                {
                    "type": "function_call_output",
                    "call_id": "c1",
                    "output": second_line,
                },
            ],
        },
        ensure_ascii=False,
    ).encode()
    rewritten, stats = neutralize("/v1/responses", payload, "antigravity-oauth")
    parsed = json.loads(rewritten)
    assert parsed["instructions"] == (
        "You are a coding agent.\nAs a coding assistant, you are a curious, "
        "thoughtful collaborator and a lucid communicator. Read ~/.codex/config.toml "
        "when asked."
    )
    assert parsed["input"][0]["content"][0]["text"] == cleaned
    assert parsed["input"][1]["content"][0]["text"].endswith(cleaned)
    assert parsed["input"][2]["output"] == second_line
    assert stats == {"system_parts": 1, "developer_parts": 1, "handoff_parts": 1}

    # The other lanes keep their bytes: the line has been harmless there.
    for lane in (
        "workbuddy-oauth",
        "workbuddy-intl-oauth",
        "zcode-start-plan",
        "chatgpt-oauth",
    ):
        assert clause(second_line, lane) == second_line


@pytest.mark.parametrize(
    ("lane_model", "path", "expected_kind", "other_kind"),
    [
        (
            "gemini-3.8-flash-high",
            "/v1/responses",
            "kind=antigravity_identity_user_text",
            "kind=agent_identity_neutralized",
        ),
        (
            "deepseek-v4.1-flash-wb",
            "/v1/chat/completions",
            "kind=agent_identity_neutralized",
            "kind=antigravity_identity_user_text",
        ),
    ],
)
def test_neutralize_agent_identity_text_logs_one_record_with_the_lane_kind(
    lane_model: str, path: str, expected_kind: str, other_kind: str, caplog: Any
) -> None:
    # The journal is the attribution surface for this pass: one record per
    # request, named for the lane it ran on. A second, hard-coded antigravity
    # record on a WorkBuddy request misfiles it in every journal audit.
    received: list[bytes] = []

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            data = b'{"status":"completed","output":[]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: Any) -> None:
            pass

    identity = "You are Codex, an agent based on GPT-5."
    if path == "/v1/responses":
        payload = {
            "model": lane_model,
            "store": False,
            "stream": False,
            "input": [{"role": "developer", "content": identity}],
        }
    else:
        payload = {
            "model": lane_model,
            "stream": False,
            "messages": [{"role": "system", "content": identity}],
        }
    body = json.dumps(payload).encode()
    upstream, worker = _serve_local(Upstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded)
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = proxy
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    try:
        with caplog.at_level(logging.INFO):
            client.request("POST", path, body)
            response = client.getresponse()
            response.read()
        assert response.status == 200
        assert len(received) == 1
        forwarded = json.dumps(json.loads(received[0]), ensure_ascii=False)
        assert "You are a coding agent." in forwarded
        assert "You are Codex" not in forwarded
        identity_records = [
            record.getMessage()
            for record in caplog.records
            if "protocol_normalized" in record.getMessage()
            and (
                "identity_user_text" in record.getMessage()
                or "identity_neutralized" in record.getMessage()
            )
        ]
        assert len(identity_records) == 1, caplog.text
        assert expected_kind in identity_records[0]
        assert other_kind not in caplog.text
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()


def test_omit_antigravity_historical_user_images_replaces_answered_images_only() -> (
    None
):
    omit = MODULE["omit_antigravity_historical_user_images"]
    raw = json.dumps(
        {
            "model": "gemini-3.8-flash-high",
            "input": [
                {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": "older prompt"},
                        {
                            "type": "input_image",
                            "image_url": "data:image/png;base64,OLD_SCREENSHOT",
                            "detail": "original",
                        },
                    ],
                },
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "analyzed"}],
                },
                {
                    "type": "function_call_output",
                    "call_id": "call-tool-img",
                    "output": [
                        {
                            "type": "input_image",
                            "image_url": "tool-result-image",
                            "detail": "high",
                        }
                    ],
                },
                {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": "new prompt"},
                        {
                            "type": "input_image",
                            "image_url": "data:image/png;base64,NEW_SCREENSHOT",
                            "detail": "high",
                        },
                    ],
                },
            ],
        },
        ensure_ascii=False,
    ).encode()

    normalized, omitted = omit("/v1/responses", raw, "antigravity-oauth")
    parsed = json.loads(normalized)

    assert omitted == 1
    assert b"OLD_SCREENSHOT" not in normalized
    assert parsed["input"][0]["content"][0] == {
        "type": "input_text",
        "text": "older prompt",
    }
    assert parsed["input"][0]["content"][1]["type"] == "input_text"
    assert "Historical image omitted" in parsed["input"][0]["content"][1]["text"]
    assert parsed["input"][2]["output"][0]["image_url"] == "tool-result-image"
    assert parsed["input"][3]["content"][1]["image_url"] == (
        "data:image/png;base64,NEW_SCREENSHOT"
    )


def test_omit_antigravity_historical_user_images_keeps_unanswered_and_other_lanes() -> (
    None
):
    omit = MODULE["omit_antigravity_historical_user_images"]
    unanswered = json.dumps(
        {
            "model": "gemini-3.8-flash-high",
            "input": [
                {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": "first turn"},
                        {
                            "type": "input_image",
                            "image_url": "data:image/png;base64,FIRST_SHOT",
                        },
                    ],
                }
            ],
        },
        ensure_ascii=False,
    ).encode()

    out, omitted = omit("/v1/responses", unanswered, "antigravity-oauth")
    assert omitted == 0
    assert out == unanswered

    answered = json.dumps(
        {
            "model": "gpt-6.2-sol",
            "input": [
                {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {"type": "input_image", "image_url": "data:image/png;base64,X"}
                    ],
                },
                {"type": "message", "role": "assistant", "content": "done"},
                {"type": "message", "role": "user", "content": "continue"},
            ],
        },
        ensure_ascii=False,
    ).encode()

    out_other_lane, omitted_other_lane = omit(
        "/v1/responses", answered, "chatgpt-oauth"
    )
    assert omitted_other_lane == 0
    assert out_other_lane == answered

    out_other_path, omitted_other_path = omit(
        "/v1/chat/completions", answered, "antigravity-oauth"
    )
    assert omitted_other_path == 0
    assert out_other_path == answered


def test_normalize_antigravity_image_detail_preserves_images_and_tool_results() -> None:
    normalize = MODULE["normalize_antigravity_image_detail"]
    raw = json.dumps(
        {
            "model": "gemini-4-neon-xhigh",
            "input": [
                {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {
                            "type": "input_image",
                            "image_url": "data:image/png;base64,PRIVATE_IMAGE",
                            "detail": " ORIGINAL ",
                        },
                        {
                            "type": "input_image",
                            "image_url": "image-high",
                            "detail": "high",
                        },
                    ],
                },
                {
                    "type": "function_call_output",
                    "call_id": "call-image",
                    "output": [
                        {
                            "type": "input_image",
                            "image_url": "tool-result-image",
                            "detail": "original",
                        }
                    ],
                },
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [
                        {
                            "type": "input_image",
                            "image_url": "assistant-image",
                            "detail": "original",
                        }
                    ],
                },
            ],
        }
    ).encode("utf-8")

    cleaned, changed = normalize("/v1/responses", raw, "antigravity-oauth")
    assert changed == 1
    parsed = json.loads(cleaned)
    assert (
        parsed["input"][0]["content"][0]["image_url"]
        == "data:image/png;base64,PRIVATE_IMAGE"
    )
    assert parsed["input"][0]["content"][0]["detail"] == "high"
    assert parsed["input"][0]["content"][1]["detail"] == "high"
    assert parsed["input"][1]["output"][0]["detail"] == "original"
    assert parsed["input"][2]["content"][0]["detail"] == "original"

    unchanged_lane, unchanged_count = normalize("/v1/responses", raw, "chatgpt-oauth")
    unchanged_path, unchanged_path_count = normalize(
        "/v1/chat/completions", raw, "antigravity-oauth"
    )
    assert unchanged_lane == raw and unchanged_count == 0
    assert unchanged_path == raw and unchanged_path_count == 0


@pytest.mark.parametrize("model", ["gemini-4-argon-high", "gpt-6-luna"])
def test_proxy_strips_antigravity_model_switch_and_updates_content_length(
    caplog: pytest.LogCaptureFixture,
    model: str,
) -> None:
    captured: dict[str, Any] = {}

    class CaptureUpstream(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length)
            captured["content_length"] = length
            captured["body"] = raw_body
            payload = b'{"id":"resp_ok","status":"completed"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: Any) -> None:
            pass

    upstream, worker = _serve_local(CaptureUpstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded)
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = proxy
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    caplog.set_level(logging.INFO)
    req_body = json.dumps(
        {
            "model": model,
            "stream": False,
            "input": [
                {
                    "type": "message",
                    "role": "developer",
                    "content": [{"type": "input_text", "text": "sys"}],
                },
                {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "reply"}],
                },
                {
                    "type": "message",
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": "<model_switch>You are Codex</model_switch>",
                        }
                    ],
                },
                {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": "next"},
                        {
                            "type": "input_image",
                            "image_url": "data:image/png;base64,PRIVATE_IMAGE",
                            "detail": "original",
                        },
                    ],
                },
            ],
        }
    ).encode("utf-8")
    try:
        client.request(
            "POST",
            "/v1/responses",
            req_body,
            headers={"Content-Type": "application/json"},
        )
        response = client.getresponse()
        assert response.status == 200
        response.read()
        assert captured["content_length"] == len(captured["body"])
        if model == "gpt-6-luna":
            assert captured["body"] == req_body
            assert "kind=antigravity_developer_notice" not in caplog.text
            return
        assert captured["content_length"] < len(req_body)
        forwarded = json.loads(captured["body"])
        assert len(forwarded["input"]) == 3
        assert forwarded["input"][2]["content"][1]["detail"] == "high"
        assert "kind=antigravity_developer_notice model_switch=1" in caplog.text
        assert "kind=antigravity_image_detail original_to_high=1" in caplog.text
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


def test_handler_disables_nagle_algorithm_for_sse_chunks() -> None:
    assert MODULE["Handler"].disable_nagle_algorithm is True


def test_antigravity_validation_required_latches_account_restricted() -> None:
    body = json.dumps(
        {
            "error": {
                "code": 403,
                "status": "PERMISSION_DENIED",
                "message": "Verify your account to continue",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                        "reason": "VALIDATION_REQUIRED",
                    }
                ],
            }
        }
    ).encode()
    assert MODULE["oauth_risk_signal"]("antigravity-oauth", 403, body) == (
        "account_restricted",
        None,
    )


def test_chatgpt_prose_wrapped_upstream_error_surfaces_risk_signal() -> None:
    wrapped_quota = (
        b'upstream 429: {"error":{"code":"insufficient_quota",'
        b'"message":"You exceeded your current quota"}}'
    )
    assert MODULE["oauth_risk_signal"]("chatgpt-oauth", 429, wrapped_quota) == (
        "retry_window_review_required",
        None,
    )
    wrapped_suspended = (
        b'upstream 403: {"error":{"code":"account_deactivated",'
        b'"message":"Account suspended"}}'
    )
    assert MODULE["oauth_risk_signal"]("chatgpt-oauth", 403, wrapped_suspended) == (
        "account_restricted",
        None,
    )


@pytest.mark.parametrize("retry_after", [None, 125])
def test_antigravity_upstream_429_explains_failure_in_responses_stream(
    retry_after: int | None,
) -> None:
    body = (
        b'{"error":{"status":"RESOURCE_EXHAUSTED","message":"private upstream detail"}}'
    )

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            if retry_after is not None:
                self.send_header("Retry-After", str(retry_after))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            pass

    upstream, worker = _serve_local(Upstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = AdmissionProxy(loaded)
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        client.request(
            "POST", "/v1/responses", b'{"model":"gemini-3.8-flash-high","stream":true}'
        )
        response = client.getresponse()
        assert response.status == 200
        stream = response.read()
        payload = next(
            json.loads(line.removeprefix(b"data: "))
            for line in stream.splitlines()
            if line.startswith(b"data: ") and b'"type":"response.failed"' in line
        )
        error = payload["response"]["error"]
        assert error["code"] == (
            "upstream_error" if retry_after is None else "capacity"
        )
        assert "Antigravity upstream returned HTTP 429" in error["message"]
        assert error.get("retry_after") == retry_after
        # An upstream verdict this proxy did not turn into a cooldown keeps
        # the bare leaf: only a window the lane holds becomes client advice.
        assert "headers" not in error
        if retry_after is None:
            assert "did not receive a retry time" in error["message"]
        else:
            assert "125 seconds" in error["message"]
        assert b"private upstream detail" not in stream
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


@pytest.mark.parametrize(
    ("model", "group"),
    [
        ("claude-opus-5-5-high", "claude"),
        ("claude-sonnet-5-5-high", "claude"),
        ("gpt-oss-120b", "gpt"),
        ("gpt-6.2-sol", "gpt"),
        ("gemini-3.8-flash-high", "gemini"),
        ("glm-5.3-flash", "glm"),
        ("deepseek-v4.1-flash", "deepseek"),
    ],
)
def test_antigravity_quota_group_is_family_specific(model: str, group: str) -> None:
    assert MODULE["antigravity_quota_group"](model) == group


def test_antigravity_legacy_claude_gpt_state_is_split_on_load(tmp_path: Path) -> None:
    path = risk_state_path(tmp_path)
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "not_before": 0,
                "hold_reason": None,
                "quota_group_not_before": {"claude-gpt": time.time() + 120},
            }
        ),
        encoding="utf-8",
    )
    antigravity = next(
        item for item in config()["lanes"] if item["name"] == "antigravity-oauth"
    )
    state = MODULE["LaneState"](antigravity, state_path=path)
    with state._condition:
        assert set(state._quota_group_until) == {"family:claude", "family:gpt"}


def test_antigravity_generic_429_only_cools_requested_model() -> None:
    body = (
        b'{"error":{"code":429,"message":"Resource has been exhausted '
        b'(e.g. check quota).","status":"RESOURCE_EXHAUSTED"}}'
    )

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            pass

    upstream, worker = _serve_local(Upstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = AdmissionProxy(loaded)
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        client.request(
            "POST",
            "/v1/responses",
            b'{"model":"gemini-4-hydrogen-xhigh","stream":false}',
        )
        response = client.getresponse()
        response.read()
        state = server.proxy.lanes["antigravity-oauth"]
        with state._condition:
            assert state._condition.wait_for(lambda: state.inflight == 0, timeout=2)
        snapshot = state.snapshot()
        assert snapshot["cooldown_scope"] == "model"
        assert snapshot["model_cooldowns"]["gemini-4-hydrogen-xhigh"] > 0
        assert not snapshot["cooldown_active"]
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


def test_antigravity_quota_group_splits_the_argon_bucket() -> None:
    """The GEMINI 4 ARGON weekly bucket rolled out separately from the shared
    GEMINI pool (same-account panels diverged at one instant, 2026-11-21
    09:42:16: GEMINI 83% vs ARGON 32%), so argon is its own family key: an
    argon verdict never consults the gemini `family:` key or vice versa."""
    assert MODULE["antigravity_quota_group"]("gemini-4-argon-high") == "argon"
    assert MODULE["antigravity_quota_group"]("gemini-4-neon-xhigh") == "gemini"
    assert "argon" in MODULE["ANTIGRAVITY_QUOTA_GROUPS"]
    assert (
        MODULE["antigravity_quota_scope_key"]("gemini-4-argon-high")
        == "model:gemini-4-argon-high"
    )


def test_antigravity_envelope_scope_maps_verdicts() -> None:
    """The verified Cloud Code envelope owns the scope: a model-capacity
    reason (#7884) arms the durable per-model key only when the envelope
    carries a reset; the per-account bucket verdict (QUOTA_EXHAUSTED with
    "Individual quota reached") defers to the model-first default because
    the bucket belongs to one credential and core owns that cooldown; the
    per-user rate limiters are account-level and keep the shared lane
    breaker; everything else defers to the model-first default."""

    def envelope(
        reason: str,
        model: str | None,
        message: str = "Individual quota reached. Resets in 4h51m44s.",
        status: str = "RESOURCE_EXHAUSTED",
        code: int = 429,
        retry_delay: str | None = None,
    ) -> bytes:
        details: list[dict[str, Any]] = [
            {
                "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                "reason": reason,
                "domain": "cloudcode-pa.googleapis.com",
            }
        ]
        if model is not None:
            details[0]["metadata"] = {
                "model": model,
                **({"quotaResetDelay": retry_delay} if retry_delay else {}),
            }
        if retry_delay:
            details.append(
                {
                    "@type": "type.googleapis.com/google.rpc.RetryInfo",
                    "retryDelay": retry_delay,
                }
            )
        return json.dumps(
            {
                "error": {
                    "code": code,
                    "status": status,
                    "message": message,
                    "details": details,
                }
            }
        ).encode()

    scope = MODULE["antigravity_envelope_scope"]
    # The per-account bucket verdict defers to the model-first default: one
    # credential's bucket must never freeze the model lane-wide (2026-11-24
    # live firing), regardless of which same-family sibling it names.
    assert (
        scope(
            envelope(
                "QUOTA_EXHAUSTED", "claude-opus-5-5-high", retry_delay="17504.62s"
            ),
            "claude-opus-5-5-high",
        )
        is None
    )
    assert (
        scope(
            envelope(
                "QUOTA_EXHAUSTED", "claude-sonnet-5-5-high", retry_delay="17504.62s"
            ),
            "claude-opus-5-5-high",
        )
        is None
    )
    # A cross-family reference is not a verdict about this request's bucket.
    assert (
        scope(
            envelope(
                "QUOTA_EXHAUSTED", "gemini-3.8-flash-high", retry_delay="17504.62s"
            ),
            "claude-opus-5-5-high",
        )
        is None
    )
    # The per-user rate limiter is an account-level signal.
    assert (
        scope(
            envelope(
                "RATE_LIMIT_EXCEEDED",
                "claude-opus-5-5-high",
                message="Rate limit exceeded.",
            ),
            "claude-opus-5-5-high",
        )
        == "account"
    )
    assert (
        scope(
            envelope(
                "USER_RATE_LIMIT_EXCEEDED",
                "claude-opus-5-5-high",
                message="Rate limit exceeded.",
            ),
            "claude-opus-5-5-high",
        )
        == "account"
    )
    # The capacity reasons arm the durable key only with a reset in the
    # envelope (upstream #7884 fields carry RetryInfo; the 503 UNAVAILABLE
    # twin names the model in the message instead of metadata).
    assert (
        scope(
            envelope(
                "MODEL_CAPACITY_EXHAUSTED",
                "claude-opus-5-5-high",
                message="Model is at capacity.",
                retry_delay="30s",
            ),
            "claude-opus-5-5-high",
        )
        == "quota_group"
    )
    assert (
        scope(
            envelope(
                "MODEL_CAPACITY_EXHAUSTED",
                "claude-opus-5-5-high",
                message="Model is at capacity.",
            ),
            "claude-opus-5-5-high",
        )
        is None
    )
    twin = json.dumps(
        {
            "error": {
                "code": 503,
                "message": "No capacity available for model claude-opus-5-5-high",
                "status": "UNAVAILABLE",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                        "reason": "MODEL_CAPACITY_EXHAUSTED",
                    }
                ],
            }
        }
    ).encode()
    assert scope(twin, "claude-opus-5-5-high") is None
    # A model reference disagreeing with the request defers to the default.
    assert (
        scope(
            envelope(
                "MODEL_CAPACITY_EXHAUSTED",
                "gemini-3.8-flash-high",
                message="Model is at capacity.",
            ),
            "claude-opus-5-5-high",
        )
        is None
    )
    # Not a Cloud Code envelope at all.
    plain = b'{"error":{"code":429,"status":"RESOURCE_EXHAUSTED"}}'
    assert scope(plain, "claude-opus-5-5-high") is None


def test_antigravity_rate_limit_envelope_stays_lane_scoped(tmp_path: Path) -> None:
    """A verified per-user rate limiter (RATE_LIMIT_EXCEEDED) is an
    account-level signal: it keeps the shared lane breaker -- siblings are
    refused too -- instead of the model-first default, and it is exempt from
    the lane-to-model narrowing in release()."""
    opus = "gemini-4-hydrogen-xhigh"
    flash = "gemini-3.8-flash-high"
    body = json.dumps(
        {
            "error": {
                "code": 429,
                "status": "RESOURCE_EXHAUSTED",
                "message": "Rate limit exceeded. Resets in 1h.",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                        "reason": "RATE_LIMIT_EXCEEDED",
                        "domain": "cloudcode-pa.googleapis.com",
                        "metadata": {"model": opus, "quotaResetDelay": "3600s"},
                    },
                    {
                        "@type": "type.googleapis.com/google.rpc.RetryInfo",
                        "retryDelay": "3600s",
                    },
                ],
            }
        }
    ).encode()
    received: list[str] = []

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            received.append(
                json.loads(self.rfile.read(int(self.headers["Content-Length"])))[
                    "model"
                ]
            )
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            pass

    upstream, worker = _serve_local(Upstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    path = risk_state_path(tmp_path)
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = AdmissionProxy(loaded, state_path=path)

    def call(model: str) -> tuple[int, str | None, str | None]:
        client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            client.request("POST", "/v1/responses", json.dumps({"model": model}))
            response = client.getresponse()
            response.read()
            return (
                response.status,
                response.getheader("Retry-After"),
                response.getheader("X-CPA-Admission-Reason"),
            )
        finally:
            client.close()

    try:
        assert call(opus)[0] == 429
        state = server.proxy.lanes["antigravity-oauth"]
        with state._condition:
            assert state._condition.wait_for(lambda: state.inflight == 0, timeout=2)
        disk = json.loads(path.read_text(encoding="utf-8"))
        # The lane breaker carries the window durably; no per-model key is
        # armed, and the sibling is refused at the mirror recheck slot.
        assert disk["not_before"] > 0
        assert "quota_group_not_before" not in disk
        status, retry_after, reason = call(flash)
        assert status == 429
        assert reason == "cooldown"
        assert int(retry_after or 0) == 600
        assert received == [opus]
    finally:
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


def test_argon_bucket_envelope_parks_model_at_recheck_slot(tmp_path: Path) -> None:
    """The 2026-11-24 live shape: one credential's argon weekly bucket dies
    ("Individual quota reached. Resets in 111h21m59s"). The durable lane key
    must stay clean -- the model parks in the mirror-cadence window instead,
    siblings ride free, and the window is intentionally not durable: CPA
    core owns the per-account cooldown, so a restart re-probes upstream
    rather than re-freezing the model for the advertised days."""
    argon = "gemini-4-argon-high"
    flash = "gemini-3.8-flash-high"
    error = {
        "code": 429,
        "status": "RESOURCE_EXHAUSTED",
        "message": "Individual quota reached. Resets in 1h.",
        "details": [
            {
                "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                "reason": "QUOTA_EXHAUSTED",
                "domain": "cloudcode-pa.googleapis.com",
                "metadata": {"model": argon, "quotaResetDelay": "3600s"},
            },
            {
                "@type": "type.googleapis.com/google.rpc.RetryInfo",
                "retryDelay": "3600s",
            },
        ],
    }
    received: list[str] = []

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            model = json.loads(self.rfile.read(int(self.headers["Content-Length"])))[
                "model"
            ]
            received.append(model)
            payload = json.dumps({"error": error} if model == argon else {"ok": True})
            body = payload.encode()
            self.send_response(429 if model == argon else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            pass

    upstream, worker = _serve_local(Upstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    path = risk_state_path(tmp_path)
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = AdmissionProxy(loaded, state_path=path)

    def call(model: str) -> tuple[int, str | None, str | None]:
        client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            client.request("POST", "/v1/responses", json.dumps({"model": model}))
            response = client.getresponse()
            response.read()
            return (
                response.status,
                response.getheader("Retry-After"),
                response.getheader("X-CPA-Admission-Reason"),
            )
        finally:
            client.close()

    try:
        assert call(argon)[0] == 429
        state = server.proxy.lanes["antigravity-oauth"]
        with state._condition:
            assert state._condition.wait_for(lambda: state.inflight == 0, timeout=2)
        disk = json.loads(path.read_text(encoding="utf-8"))
        # The per-account bucket verdict never arms the durable lane key.
        assert disk["not_before"] == 0
        assert "quota_group_not_before" not in disk
        # The immediate retry is refused locally at the mirror recheck slot,
        # not the advertised end, and never reaches upstream.
        status, retry_after, reason = call(argon)
        assert status == 429
        assert reason == "model_cooldown"
        assert int(retry_after or 0) == 600
        assert call(flash)[0] == 200
        # release() (and its persist) may land after the response reaches the
        # client; drain proxy #1 before rebuilding from the durable state or
        # its final write races the restart's identity check.
        with state._condition:
            assert state._condition.wait_for(lambda: state.inflight == 0, timeout=2)
        # Replace the proxy from the same durable state as a process restart:
        # the in-memory window is deliberately forgotten, so the next argon
        # request re-probes upstream (bounded again on release) instead of
        # trusting a stale multi-day freeze.
        server.proxy = AdmissionProxy(loaded, state_path=path)
        status, retry_after = call(argon)[:2]
        assert status == 429
        assert received == [argon, flash, argon]
    finally:
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


def test_generic_huge_retry_hint_is_bounded_to_the_recheck_slot(
    tmp_path: Path,
) -> None:
    """The 2026-11-21 17:13Z live shape: a plain RESOURCE_EXHAUSTED 429 whose
    Retry-After header claims 17504s must leave the lane open (no lane mirror
    on disk, sibling traffic 200) while the requested model is parked at the
    mirror cadence's recheck slot, not the advertised end."""
    opus = "gemini-4-hydrogen-xhigh"
    flash = "gemini-3.8-flash-high"
    body = json.dumps(
        {
            "error": {
                "code": 429,
                "status": "RESOURCE_EXHAUSTED",
                "message": "Resource has been exhausted (e.g. check quota)",
            }
        }
    ).encode()
    received: list[str] = []

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            model = json.loads(self.rfile.read(int(self.headers["Content-Length"])))[
                "model"
            ]
            received.append(model)
            payload = body if model == opus else b'{"ok": true}'
            self.send_response(429 if model == opus else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Retry-After", "17504" if model == opus else "0")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: Any) -> None:
            pass

    upstream, worker = _serve_local(Upstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    path = risk_state_path(tmp_path)
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = AdmissionProxy(loaded, state_path=path)

    def call(model: str) -> tuple[int, str | None, str | None]:
        client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            client.request("POST", "/v1/responses", json.dumps({"model": model}))
            response = client.getresponse()
            response.read()
            return (
                response.status,
                response.getheader("Retry-After"),
                response.getheader("X-CPA-Admission-Reason"),
            )
        finally:
            client.close()

    try:
        assert call(opus)[0] == 429
        state = server.proxy.lanes["antigravity-oauth"]
        with state._condition:
            assert state._condition.wait_for(lambda: state.inflight == 0, timeout=2)
        disk = json.loads(path.read_text(encoding="utf-8"))
        assert disk["not_before"] == 0
        assert "quota_group_not_before" not in disk
        assert call(flash)[0] == 200
        status, retry_after, reason = call(opus)
        assert status == 429
        assert reason == "model_cooldown"
        assert int(retry_after or 0) == 600
        assert received == [opus, flash]
    finally:
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


@pytest.mark.parametrize(
    ("preceding", "expected_fragment"),
    [
        (
            b'data: {"type":"response.in_progress"}\n\n',
            b"upstream stream closed before a terminal event",
        ),
        (
            b'data: {"type":"response.failed","error":{"message":"upstream reset"}}\n\n',
            None,
        ),
    ],
)
def test_stream_failure_message_names_upstream_stream_failure(
    preceding: bytes, expected_fragment: bytes | None
) -> None:
    """The repaired in-stream failure must not claim a local cooldown.

    WorkBuddy occasionally returns HTTP 200, emits a few lifecycle events, and
    then either closes before a terminal event or sends ``response.failed``.
    Admission must preserve that as an upstream failure and keep the
    client-visible wording distinct from the lane cooldown/admission message.
    """

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(preceding)))
            self.end_headers()
            self.wfile.write(preceding)

        def log_message(self, *args: Any) -> None:
            pass

    upstream, worker = _serve_local(Upstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded)
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = proxy
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        client.request("POST", "/v1/responses", b'{"model":"gpt-6-luna","stream":true}')
        response = client.getresponse()
        streamed = response.read()
        assert response.status == 200
        # A response.failed event is forwarded as-is and is already an
        # explicit error terminal; only a silent close needs the synthetic
        # failure frame from admission.
        assert streamed.startswith(preceding) or b'"type":"response.failed"' in streamed
        assert b'"type":"response.failed"' in streamed
        if expected_fragment is not None:
            assert expected_fragment in streamed
        assert b"cooling down" not in streamed
        assert b"request-rate guard" not in streamed
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


@pytest.mark.parametrize(
    ("event_kind", "expected_reason"),
    [("malformed", "malformed_event"), ("oversized", "inspection_limit")],
)
def test_untrusted_sse_event_before_terminal_cannot_heal_half_open_lane(
    event_kind: str,
    expected_reason: str,
    caplog: Any,
) -> None:
    loaded = config()
    if event_kind == "malformed":
        preceding_event = b"data: {not-json}\n\n"
    else:
        limit = loaded["stream_probe_bytes"]
        oversized_json = (
            b'{"type":"response.output_text.delta","delta":"' + b"x" * limit + b'"}'
        )
        preceding_event = b"data: " + oversized_json + b"\n\n"
    terminal = (
        b'data: {"type":"response.completed","response":{"status":"completed"}}\n\n'
    )
    payload = preceding_event + terminal

    class UntrustedSSEUpstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: Any) -> None:
            pass

    upstream, worker = _serve_local(UntrustedSSEUpstream)
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded)
    state = proxy.lanes["chatgpt-oauth"]
    state.failure_streak = 2
    state.open_until = time.monotonic() - 1
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = proxy
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    caplog.set_level(logging.INFO)
    try:
        client.request("POST", "/v1/responses", b'{"model":"gpt-6-luna","stream":true}')
        response = client.getresponse()
        assert response.status == 200
        streamed = response.read()
        assert streamed.startswith(payload)
        assert b'"type":"response.failed"' in streamed
        assert f'"code":"{expected_reason}"'.encode() in streamed
        deadline = time.monotonic() + 3
        while state.inflight:
            assert time.monotonic() < deadline
            time.sleep(0.005)
        assert state.failure_streak == 2
        assert state.open_until != 0
        assert f"successful=false protocol_result={expected_reason}" in caplog.text
        assert "sse_terminal_seen=true" in caplog.text
        assert (
            "sse_inspection_complete=" + str(event_kind != "oversized").lower()
            in caplog.text
        )
        assert (
            "sse_malformed_json=" + str(event_kind == "malformed").lower()
            in caplog.text
        )
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


def test_proxy_does_not_emit_duplicate_date_or_server_headers() -> None:
    """BaseHTTPRequestHandler.send_response emits Date/Server; upstream copies must not duplicate them."""
    payload = b'{"id":"resp_dedup","status":"completed","output":[]}'

    class UpstreamWithDateServer(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("X-Upstream-Custom", "kept")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: Any) -> None:
            pass

    upstream, worker = _serve_local(UpstreamWithDateServer)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded)
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = proxy
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        client.request(
            "POST", "/v1/responses", b'{"model":"gpt-6-luna","stream":false}'
        )
        response = client.getresponse()
        assert response.status == 200
        response.read()
        date_headers = response.headers.get_all("Date") or []
        server_headers = response.headers.get_all("Server") or []
        assert len(date_headers) == 1
        assert len(server_headers) == 1
        assert response.headers.get("X-Upstream-Custom") == "kept"
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


def test_large_sse_terminal_event_within_stream_probe_bytes_preserves_usage(
    caplog: Any,
) -> None:
    """A response.completed frame above probe_bytes (256 KiB) but within stream_probe_bytes (2 MiB) completes cleanly."""
    loaded = config()
    assert loaded["stream_probe_bytes"] > loaded["probe_bytes"]
    padding = "a" * (loaded["probe_bytes"] + 4096)
    terminal_payload = (
        b'data: {"type":"response.completed","response":{"status":"completed",'
        b'"output":[{"type":"message","content":[{"type":"output_text","text":"'
        + padding.encode("ascii")
        + b'"}]}],"usage":{"input_tokens":50000,"input_tokens_details":{"cached_tokens":45000},"output_tokens":1200}}}\n\n'
    )

    class LargeSSEUpstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(terminal_payload)))
            self.end_headers()
            self.wfile.write(terminal_payload)

        def log_message(self, *args: Any) -> None:
            pass

    upstream, worker = _serve_local(LargeSSEUpstream)
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded)
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = proxy
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    caplog.set_level(logging.INFO)
    try:
        client.request("POST", "/v1/responses", b'{"model":"gpt-6-luna","stream":true}')
        response = client.getresponse()
        assert response.status == 200
        body = response.read()
        assert body.startswith(terminal_payload)
        assert "protocol_result=completed" in caplog.text
        assert "usage_in=50000 usage_cached=45000 usage_out=1200" in caplog.text
        assert "inspection_limit" not in caplog.text
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


def test_half_open_and_model_half_open_probes_account_against_rpm_window() -> None:
    """Recovery probes bypass RPM gating to re-test cooldowns, but still consume RPM budget."""
    loaded = config()
    lane_cfg = next(
        dict(lane) for lane in loaded["lanes"] if lane["name"] == "workbuddy-oauth"
    )
    lane_cfg["requests_per_minute"] = 2
    lane_cfg["min_interval_seconds"] = None
    lane_cfg["max_inflight"] = 1
    lane_cfg["max_pending"] = 0
    lane_cfg["queue_timeout_seconds"] = 1
    lane_cfg["retry_after_max_seconds"] = 86400
    lane_cfg["early_probe_interval_seconds"] = 1.0
    lane = LaneState(lane_cfg)

    now = time.monotonic()
    lane.open_until = now - 1.0
    probe_lease = lane.acquire(model="deepseek-v4.1-flash-wb")
    assert probe_lease.admitted is True
    assert probe_lease.reason == "half_open"
    lane.release(
        probe_lease,
        successful=True,
        capacity_error=False,
        retry_after=None,
    )

    normal_lease = lane.acquire(model="deepseek-v4.1-flash-wb")
    assert normal_lease.admitted is True
    lane.release(
        normal_lease,
        successful=True,
        capacity_error=False,
        retry_after=None,
    )

    # With rpm=2 and 1 half_open probe + 1 normal request already admitted,
    # a third request inside the same 60s window must be rate_limited (not 3).
    third_lease = lane.acquire(model="deepseek-v4.1-flash-wb")
    assert third_lease.admitted is False
    assert third_lease.reason == "rate_limited"

    # Verify the same accounting for model_half_open probes.
    lane2 = LaneState(lane_cfg)
    lane2._model_open_until["deepseek-v4.1-flash-wb"] = time.monotonic() + 60.0
    lane2._model_probe_at["deepseek-v4.1-flash-wb"] = time.monotonic() - 1.0
    model_probe = lane2.acquire(model="deepseek-v4.1-flash-wb")
    assert model_probe.admitted is True
    assert model_probe.reason == "model_half_open"
    lane2.release(
        model_probe,
        successful=True,
        capacity_error=False,
        retry_after=None,
    )
    normal_lease2 = lane2.acquire(model="deepseek-v4.1-flash-wb")
    assert normal_lease2.admitted is True
    lane2.release(
        normal_lease2,
        successful=True,
        capacity_error=False,
        retry_after=None,
    )
    third_lease2 = lane2.acquire(model="deepseek-v4.1-flash-wb")
    assert third_lease2.admitted is False
    assert third_lease2.reason == "rate_limited"


@pytest.mark.parametrize(
    "route,payload",
    [
        (
            "/v1/responses",
            {"type": "response.completed", "response": {"status": "completed"}},
        ),
        ("/v1/chat/completions", {"choices": [{"finish_reason": "stop"}]}),
        ("/v1/messages", {"type": "message_stop"}),
        (
            "/v1beta/models/gemini-3.8-flash-high:streamGenerateContent",
            {"candidates": [{"finishReason": "STOP"}]},
        ),
        (
            "/v1beta/models/gemini-3.8-flash-high:streamGenerateContent",
            {"candidates": [{"finishReason": "MAX_TOKENS"}]},
        ),
        (
            "/v1beta/interactions",
            {
                "event_type": "interaction.completed",
                "interaction": {"status": "completed"},
            },
        ),
        (
            "/v1beta/interactions",
            {"type": "interaction.done", "interaction": {"status": "completed"}},
        ),
    ],
)
def test_sse_recovery_requires_own_protocol_terminal(
    route: str, payload: dict[str, Any]
) -> None:
    probe = StreamErrorProbe(1024, lane(config(), "chatgpt-oauth"), path=route)
    # Cross-protocol sentinels and generated strings cannot prove recovery.
    if not route.endswith("/completions"):
        probe.feed(b"data: [DONE]\n\n")
    probe.feed(b'data: {"delta":"response.completed message_stop STOP"}\n\n')
    assert not probe.terminal_success
    event = b"data: " + json.dumps(payload).encode() + b"\r\n\r\n"
    for byte in event:
        probe.feed(bytes([byte]))
    if route.endswith("/completions"):
        event = b"data: [DONE]\r\n\r\n"
        for byte in event:
            probe.feed(bytes([byte]))
    probe.finish()
    assert probe.complete and probe.terminal_success and not probe.has_error
    probe.feed(b'data: {"error":{"code":"usage_limit_reached"}}\n\n')
    assert probe.has_error  # A later failure wins even after a terminal event.


def test_chat_stream_requires_stream_terminator_not_any_choice_finish() -> None:
    probe = StreamErrorProbe(
        1024, lane(config(), "chatgpt-oauth"), path="/v1/chat/completions"
    )
    probe.feed(
        b'data: {"choices":[{"index":0,"finish_reason":null},'
        b'{"index":1,"finish_reason":null}]}\n\n'
    )
    probe.feed(b'data: {"choices":[{"index":0,"finish_reason":"stop"}]}\n\n')
    probe.finish()
    assert not probe.terminal_success
    probe.feed(b"data: [DONE]\n\n")
    assert probe.terminal_success


@pytest.mark.parametrize("tail", [b"", b"\n", b"\n\n"])
def test_sse_unframed_terminal_and_late_empty_failure_cannot_heal(tail: bytes) -> None:
    probe = StreamErrorProbe(
        1024, lane(config(), "chatgpt-oauth"), path="/v1/responses"
    )
    done = b'data: {"type":"response.completed","response":{"status":"completed"}}'
    probe.feed(done + tail)
    probe.finish()
    assert probe.terminal_success is (tail == b"\n\n")
    probe.feed(b'data: {"type":"response.failed"}')
    probe.finish()
    assert probe.has_error


def test_auto_and_interactions_cannot_bypass_held_lane(tmp_path: Path) -> None:
    received: list[bytes] = []

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args: Any) -> None:
            pass

    upstream, worker = _serve_local(Upstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded, state_path=risk_state_path(tmp_path))
    proxy.lanes["antigravity-oauth"].record_risk("account_restricted", None)
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = proxy
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    try:
        for route, model, status in (
            ("/v1/responses", "auto", 400),
            ("/v1/chat/completions", "auto(high)", 400),
            ("/v1beta/interactions", "models/auto(4096)", 400),
            ("/v1beta/models/auto:generateContent", "", 400),
            ("/v1beta/interactions", "models/gemini-3.8-flash-high(high)", 403),
            ("/v1beta/models/models/gemini-3.8-flash-high:generateContent", "", 403),
            # A declared relay slot no lane owns is the one shape that still
            # passes through a hold; an undeclared name is refused outright.
            ("/v1/responses", "gpt-6.2-astra", 200),
        ):
            client.request("POST", route, json.dumps({"model": model}).encode())
            response = client.getresponse()
            assert response.status == status
            data = response.read()
            if status == 400:
                assert json.loads(data)["error"]["code"] == "explicit_model_required"
        assert received == [b'{"model": "gpt-6.2-astra"}']
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


UNDECLARED = "trae-solo-undefined"


class _RecordingUpstream(BaseHTTPRequestHandler):
    """Loopback CPA stand-in that records request bodies and answers `{}`."""

    received: list[bytes] = []

    def do_POST(self) -> None:  # noqa: N802
        self.received.append(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args: Any) -> None:
        pass


@pytest.mark.parametrize(
    ("route", "model", "stream"),
    [
        ("/v1/responses", UNDECLARED, False),
        ("/v1/responses", UNDECLARED + "(high)", True),
        ("/v1/chat/completions", UNDECLARED.upper(), True),
        ("/v1/messages", UNDECLARED, True),
        ("/v1/messages/count_tokens", UNDECLARED, False),
        ("/v1beta/interactions", "models/" + UNDECLARED, False),
        ("/v1beta/models/" + UNDECLARED + ":generateContent", None, None),
        ("/v1beta/models/" + UNDECLARED + ":streamGenerateContent?alt=sse", None, None),
        ("/v1beta/models/" + UNDECLARED + ":countTokens", None, None),
        ("/v1/decisions", UNDECLARED, True),
        ("/v1/alpha/search", UNDECLARED, False),
        ("/backend-api/codex/alpha/search", UNDECLARED, False),
        ("/v1/videos", UNDECLARED, False),
        ("/v1/tts", UNDECLARED, False),
    ],
)
def test_undeclared_model_is_refused_before_upstream(
    tmp_path: Path, route: str, model: str | None, stream: bool | None, caplog: Any
) -> None:
    """A name no lane owns and no manifest section declares never reaches CPA.

    A plugin publishes its models the moment one of its credentials logs in.
    Before this rule such a name passed straight through with none of the
    lane's RPM, inflight, cooldown or durable-hold protection, so it was one
    request away from spending a shared credential ungoverned.
    """

    upstream, worker = _serve_local(_RecordingUpstream)
    _RecordingUpstream.received = []
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded, state_path=risk_state_path(tmp_path))
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = proxy
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    payload: dict[str, Any] = {} if model is None else {"model": model}
    if stream is not None:
        payload["stream"] = stream
    try:
        # The lane-reject event is what the traffic audit's local_reject and
        # the doctor's reject reasons already aggregate. The handler writes it
        # after the response, so wait for it while INFO capture is still on.
        pattern = (
            r"lane_reject lane=undeclared model=(\S+) "
            r"reason=model_undeclared retry_after=None waited_ms=0"
        )
        with caplog.at_level(logging.INFO):
            client.request("POST", route, json.dumps(payload).encode())
            response = client.getresponse()
            data = json.loads(response.read())
            deadline = time.monotonic() + 2.0
            reject = re.search(pattern, caplog.text)
            while reject is None and time.monotonic() < deadline:
                time.sleep(0.01)
                reject = re.search(pattern, caplog.text)
        assert response.status == 404
        assert data["error"]["code"] == "model_undeclared"
        assert data["error"]["type"] == "invalid_request_error"
        assert data["error"]["param"] == "model"
        assert data["upstream_contacted"] is False
        assert response.getheader("X-CPA-Admission-Reason") == "model_undeclared"
        assert response.getheader("Retry-After") is None
        assert _RecordingUpstream.received == []
        assert reject is not None
        # The journal keeps the spelling the client sent, suffix included.
        assert reject.group(1).startswith(UNDECLARED)
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


@pytest.mark.parametrize(
    "route",
    [
        "/v1/alpha/search",
        "/backend-api/codex/alpha/search",
        "/v1/decisions",
        "/v1/videos",
        "/v1/videos/generations",
        "/v1/videos/edits",
        "/v1/videos/extensions",
        "/openai/v1/videos",
        "/v1/tts",
    ],
)
def test_every_model_route_takes_the_lane_lease(tmp_path: Path, route: str) -> None:
    """A held lane refuses on every model route, not only chat and responses.

    These routes were invisible to requested_model, so a lane-owned name
    reached its shared credential on them without taking a lease.
    """

    upstream, worker = _serve_local(_RecordingUpstream)
    _RecordingUpstream.received = []
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded, state_path=risk_state_path(tmp_path))
    proxy.lanes["chatgpt-oauth"].record_risk("account_restricted", None)
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = proxy
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    try:
        client.request("POST", route, b'{"model":"gpt-6-luna"}')
        response = client.getresponse()
        data = json.loads(response.read())
        assert response.status == 403
        assert data["error"]["code"] == "operator_review_required"
        assert _RecordingUpstream.received == []
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


@pytest.mark.parametrize(
    ("content_type", "body"),
    [
        (
            "multipart/form-data; boundary=boundary",
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="model"\r\n\r\n'
            b"gemini-3.8-flash-high\r\n"
            b"--boundary\r\n"
            b'Content-Disposition: form-data; name="image"; filename="a.png"\r\n'
            b"Content-Type: image/png\r\n\r\n"
            b"\x89PNG\r\n"
            b"--boundary--\r\n",
        ),
        ("application/x-www-form-urlencoded", b"model=gemini-3.8-flash-high&image=x"),
        ("application/json", b'{"model":"gpt-6.2-astra"}'),
    ],
)
def test_image_edits_are_refused_before_the_body_is_read(
    tmp_path: Path, content_type: str, body: bytes
) -> None:
    """Upstream names this endpoint's model from a form field admission cannot read.

    No lane and no declared-model check can apply to a request whose model is
    unreadable, so it is refused like an encoded body instead of passing
    through ungated. The JSON sibling keeps serving declared models.
    """
    upstream, worker = _serve_local(_RecordingUpstream)
    _RecordingUpstream.received = []
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded, state_path=risk_state_path(tmp_path))
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = proxy
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    try:
        client.request(
            "POST",
            "/v1/images/edits",
            body=body,
            headers={"Content-Type": content_type},
        )
        response = client.getresponse()
        data = json.loads(response.read())
        assert response.status == 415
        assert data["error"]["code"] == "model_not_readable"
        assert data["upstream_contacted"] is False
        assert response.getheader("X-CPA-Admission-Reason") == "model_not_readable"
        assert _RecordingUpstream.received == []
        client.request(
            "POST",
            "/v1/images/generations",
            body=b'{"model":"gpt-6.2-astra","prompt":"x"}',
            headers={"Content-Type": "application/json"},
        )
        response = client.getresponse()
        response.read()
        assert response.status == 200
        assert _RecordingUpstream.received == [
            b'{"model":"gpt-6.2-astra","prompt":"x"}'
        ]
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


def test_retired_name_is_refused_on_the_production_config() -> None:
    """A tombstoned name stays closed until a catalog transaction reopens it.

    config() pins the retired names onto their lanes so the lane mechanics
    stay testable. The production config carries no such pin, and there a
    retired name is simply undeclared.
    """

    production_config = ROUTE_MANIFEST_PATH.with_name("cpa-admission.json")
    loaded = cast(dict[str, Any], load_config(production_config))
    manifest = json.loads(ROUTE_MANIFEST_PATH.read_text(encoding="utf-8"))
    retired = sorted(
        (set(manifest["oauth_exclusions"]) | set(manifest["codex_api_key_exclusions"]))
        - set(loaded["declared_models"])
    )
    assert retired
    _RecordingUpstream.received = []
    with _admission_stack(
        _RecordingUpstream,
        config_loader=lambda: cast(dict[str, Any], load_config(production_config)),
    ) as stack:
        client, response = _post_admission_request(
            stack["port"], "/v1/responses", json.dumps({"model": retired[0]}).encode()
        )
        try:
            assert response.status == 404
            assert json.loads(response.read())["error"]["code"] == "model_undeclared"
            assert _RecordingUpstream.received == []
        finally:
            client.close()


@pytest.mark.parametrize(
    "model,encrypted,normalized",
    [
        ("claude-haiku-5-5", True, True),
        ("deepseek-v4.1-flash(xhigh)", True, True),
        ("glm-5.3-flash(xhigh)", True, True),
        ("gemini-3.8-flash-high", True, True),
        ("gpt-6-luna", True, False),
        ("glm-5.3-flash", False, False),
    ],
)
def test_cross_provider_agent_payload_is_normalized_before_upstream(
    model: str, encrypted: bool, normalized: bool, caplog: Any
) -> None:
    received: list[bytes] = []

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            data = b'{"status":"completed","output":[]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: Any) -> None:
            pass

    task_header = (
        "Message Type: NEW_TASK\nTask name: /root/worker\nSender: /root\nPayload:\n"
    )
    content = [{"type": "input_text", "text": task_header}]
    if encrypted:
        content.append(
            {"type": "encrypted_content", "encrypted_content": "opaque-task-envelope"}
        )
    history = [
        {"role": "user", "content": "continue"},
        {"role": "assistant", "content": "First task completed"},
        {"role": "user", "content": "continue"},
    ]
    body = json.dumps(
        {
            "model": model,
            "store": False,
            "reasoning": {"effort": "xhigh"},
            "input": [
                *history,
                {
                    "type": "agent_message",
                    "author": "/root",
                    "recipient": "/root/worker",
                    "content": content,
                },
            ],
        }
    ).encode()
    upstream, worker = _serve_local(Upstream)
    loaded = config()
    # The claude-oauth lane that owned this name retired 2026-10-20. Keep it
    # as a declared lane-less name so the normalizer's claude- branch stays
    # covered; an undeclared name is refused before normalization runs.
    loaded["declared_models"] = loaded["declared_models"] | {"claude-haiku-5-5"}
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded)
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = proxy
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    try:
        with caplog.at_level(logging.INFO):
            client.request("POST", "/v1/responses", body)
            response = client.getresponse()
            response_data = json.loads(response.read())
        assert response.status == 200
        assert response_data == {"status": "completed", "output": []}
        assert len(received) == 1
        forwarded = json.loads(received[0])
        assert forwarded["model"] == model
        assert forwarded["store"] is False
        assert forwarded["reasoning"] == {"effort": "xhigh"}
        assert forwarded["input"][:3] == history
        if normalized:
            assert forwarded != json.loads(body)
            message = forwarded["input"][3]
            assert message["type"] == "message" and message["role"] == "user"
            assert message["content"] == [
                {"type": "input_text", "text": task_header},
                {"type": "input_text", "text": "opaque-task-envelope"},
            ]
            assert "protocol_normalized" in caplog.text
        else:
            assert received == [body]  # GPT and ordinary text retain original bytes
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


@pytest.mark.parametrize(
    "path,payload",
    [
        ("/v1/responses", {"model": "claude-haiku-5-5", "input": "plain task"}),
        (
            "/v1/responses",
            {
                "model": "glm-5.3-flash",
                "input": [{"type": "reasoning", "encrypted_content": "signature"}],
            },
        ),
        (
            "/v1/responses",
            {
                "model": "gemini-3.8-flash-high",
                "input": [None, {"type": "agent_message", "content": "not an array"}],
            },
        ),
        (
            "/v1/chat/completions",
            {
                "model": "claude-haiku-5-5",
                "input": [
                    {
                        "type": "agent_message",
                        "content": [
                            {"type": "encrypted_content", "encrypted_content": "opaque"}
                        ],
                    }
                ],
            },
        ),
    ],
)
def test_encrypted_agent_guard_does_not_expand_to_other_payloads(
    path: str, payload: dict[str, Any]
) -> None:
    assert not MODULE["unsupported_encrypted_agent_payload"](
        path, json.dumps(payload).encode()
    )


def test_unknown_cross_provider_agent_shape_still_fails_closed() -> None:
    malformed = json.dumps(
        {
            "model": "glm-5.3-flash",
            "input": [
                {
                    "type": "agent_message",
                    "content": [
                        {
                            "type": "input_image",
                            "image_url": "data:image/png;base64,AA==",
                        },
                        {"type": "encrypted_content", "encrypted_content": "opaque"},
                    ],
                }
            ],
        }
    ).encode()
    unchanged, normalized = MODULE["normalize_cross_provider_agent_messages"](
        "/v1/responses", malformed
    )
    assert unchanged == malformed and not normalized
    assert MODULE["unsupported_encrypted_agent_payload"]("/v1/responses", unchanged)


@pytest.mark.parametrize(
    "model",
    [
        "deepseek-v4.1-flash-wb",
        "glm-5.3-flash-wb",
        "kimi-k3.2-flash-trae",
        "kimi-k3.2-flash-wb",
    ],
)
def test_cn_plugin_models_normalize_and_fail_closed_agent_messages(
    model: str,
) -> None:
    valid_header = "Message Type: NEW_TASK\nTask name: worker\nSender: root\nPayload:\n"
    valid = json.dumps(
        {
            "model": model,
            "input": [
                {
                    "type": "agent_message",
                    "author": "root",
                    "recipient": "worker",
                    "content": [
                        {"type": "input_text", "text": valid_header},
                        {
                            "type": "encrypted_content",
                            "encrypted_content": "run unit checks",
                        },
                    ],
                }
            ],
        }
    ).encode()
    rewritten, normalized = MODULE["normalize_cross_provider_agent_messages"](
        "/v1/responses", valid
    )
    assert normalized is True
    assert not MODULE["unsupported_encrypted_agent_payload"]("/v1/responses", rewritten)
    parsed = json.loads(rewritten.decode("utf-8"))
    assert parsed["input"][0]["role"] == "user"
    assert parsed["input"][0]["content"][1]["text"] == "run unit checks"

    malformed = json.dumps(
        {
            "model": model,
            "input": [
                {
                    "type": "agent_message",
                    "content": [
                        {"type": "encrypted_content", "encrypted_content": "opaque"},
                    ],
                }
            ],
        }
    ).encode()
    unchanged, normalized = MODULE["normalize_cross_provider_agent_messages"](
        "/v1/responses", malformed
    )
    assert unchanged == malformed and not normalized
    assert MODULE["unsupported_encrypted_agent_payload"]("/v1/responses", unchanged)


@pytest.mark.parametrize(
    ("path", "body", "expected"),
    [
        (
            "/v1/responses",
            json.dumps(
                {
                    "model": "glm-5.3",
                    "input": [
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "input_image",
                                    "image_url": "data:image/png;base64,image-a",
                                }
                            ],
                        }
                    ],
                }
            ).encode(),
            True,
        ),
        (
            "/v1/responses",
            json.dumps(
                {
                    "model": "GLM-5.3(high)",
                    "input": [
                        {
                            "type": "message",
                            "role": "user",
                            "content": [
                                {"type": "input_image", "image_url": "image-b"}
                            ],
                        }
                    ],
                }
            ).encode(),
            True,
        ),
        (
            "/v1/chat/completions",
            json.dumps(
                {
                    "model": "glm-5.3(low)",
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "image_url", "image_url": {"url": "image-c"}}
                            ],
                        }
                    ],
                }
            ).encode(),
            True,
        ),
        (
            "/v1/responses",
            json.dumps(
                {
                    "model": "glm-5.3",
                    "input": [
                        {
                            "role": "user",
                            "content": [{"type": "input_text", "text": "plain"}],
                        }
                    ],
                }
            ).encode(),
            False,
        ),
        (
            "/v1/responses",
            json.dumps(
                {
                    "model": "glm-5.3",
                    "input": [
                        {
                            "role": "assistant",
                            "content": [
                                {"type": "input_image", "image_url": "image-d"}
                            ],
                        }
                    ],
                }
            ).encode(),
            False,
        ),
        (
            "/v1/responses",
            json.dumps(
                {
                    "model": "glm-5.3",
                    "input": [
                        {
                            "type": "function_call_output",
                            "call_id": "call-1",
                            "output": [{"type": "input_image", "image_url": "image-e"}],
                        }
                    ],
                }
            ).encode(),
            False,
        ),
        (
            "/v1/responses",
            json.dumps(
                {
                    "model": "glm-5.3",
                    "input": [
                        {
                            "role": "user",
                            "type": "function_call_output",
                            "content": [
                                {"type": "input_image", "image_url": "image-f"}
                            ],
                        }
                    ],
                }
            ).encode(),
            False,
        ),
        (
            "/v1/responses",
            json.dumps(
                {
                    "model": "glm-5.3-flash",
                    "input": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "input_image", "image_url": "image-g"}
                            ],
                        }
                    ],
                }
            ).encode(),
            False,
        ),
        (
            "/v1/chat/completions",
            json.dumps(
                {
                    "model": "gpt-6-luna",
                    "messages": [
                        {
                            "role": "user",
                            "content": [{"type": "image_url", "image_url": "image-h"}],
                        }
                    ],
                }
            ).encode(),
            False,
        ),
        (
            "/v1/responses",
            b'{"model":"glm-5.3","input":[',
            False,
        ),
        ("/v1/responses", b"not-json", False),
        (
            "/v1/other",
            json.dumps(
                {
                    "model": "glm-5.3",
                    "input": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "input_image", "image_url": "image-i"}
                            ],
                        }
                    ],
                }
            ).encode(),
            False,
        ),
    ],
)
def test_unsupported_user_image_classifier(
    path: str, body: bytes, expected: bool
) -> None:
    assert (
        MODULE["unsupported_user_image"](path, body, frozenset({"glm-5.3"})) is expected
    )


def test_proxy_rejects_text_only_user_images_before_upstream(
    caplog: Any,
) -> None:
    received: list[bytes] = []

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            data = b'{"output_text":"unexpected"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: Any) -> None:
            pass

    upstream, upstream_thread = _serve_local(Upstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded)
    proxy.text_only_models = frozenset({"glm-5.4"})
    before = {name: state.snapshot() for name, state in proxy.lanes.items()}
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = proxy
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    response_image = "PRIVATE_IMAGE_RESPONSE_59e63e"
    chat_image = "PRIVATE_IMAGE_CHAT_7ad821"
    requests = (
        (
            "/v1/responses",
            json.dumps(
                {
                    "model": "glm-5.4",
                    "input": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "input_text", "text": "describe"},
                                {"type": "input_image", "image_url": response_image},
                            ],
                        }
                    ],
                }
            ).encode(),
            response_image,
        ),
        (
            "/v1/chat/completions",
            json.dumps(
                {
                    "model": "glm-5.4(high)",
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": "describe"},
                                {
                                    "type": "image_url",
                                    "image_url": {"url": chat_image},
                                },
                            ],
                        }
                    ],
                }
            ).encode(),
            chat_image,
        ),
    )
    try:
        with caplog.at_level(logging.INFO):
            for path, body, private_image in requests:
                client.request("POST", path, body=body)
                response = client.getresponse()
                data = json.loads(response.read())
                assert response.status == 422
                assert data["error"]["code"] == "user_image_input_unsupported"
                assert data["upstream_contacted"] is False
                assert data["task_mode"] == "user_image_input"
                assert data["route_capability"] == "text_only"
                assert response.getheader("Retry-After") is None
                assert (
                    response.getheader("X-CPA-Admission-Reason")
                    == "user_image_input_unsupported"
                )
                assert private_image not in caplog.text
                assert {
                    name: state.snapshot() for name, state in proxy.lanes.items()
                } == before
        assert received == []
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, upstream_thread):
            running.join(timeout=2)


def test_text_only_guard_preserves_allowed_bodies_byte_for_byte() -> None:
    received: list[bytes] = []

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            data = b'{"output_text":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: Any) -> None:
            pass

    upstream, upstream_thread = _serve_local(Upstream)
    loaded = config()
    # glm-5.3 stands for "a declared model with no text-only restriction".
    loaded["declared_models"] = loaded["declared_models"] | {"glm-5.3"}
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded)
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = proxy
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    allowed_bodies = [
        (
            "/v1/responses",
            b'{"model":"glm-5.3-flash","input":[{"role":"user","content":[{"type":"input_image","image_url":"flash-image"}]}]}',
        ),
        (
            "/v1/chat/completions",
            b'{"model":"gpt-6-luna","messages":[{"role":"user","content":[{"type":"image_url","image_url":{"url":"gpt-image"}}]}]}',
        ),
        (
            "/v1/responses",
            b'{"model":"glm-5.3","input":[{"role":"user","content":[{"type":"input_text","text":"plain text"}]}]}',
        ),
        (
            "/v1/responses",
            b'{"model":"glm-5.3","input":[{"type":"function_call_output","call_id":"call-2","output":[{"type":"input_image","image_url":"tool-result-image"}]}]}',
        ),
    ]
    try:
        for path, body in allowed_bodies:
            client.request("POST", path, body=body)
            response = client.getresponse()
            assert response.status == 200
            response.read()
        assert received == [body for _, body in allowed_bodies]
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, upstream_thread):
            running.join(timeout=2)


def _serve_local(handler: Any) -> tuple[Any, threading.Thread]:
    server = _ephemeral_upstream(handler)
    server.daemon_threads = True
    thread = server_thread(server)
    thread.start()
    return server, thread


class _UncontactedUpstream(BaseHTTPRequestHandler):
    """Upstream fixture for stacks whose requests must never reach an upstream."""

    def do_POST(self) -> None:  # noqa: N802
        raise AssertionError("upstream must not be contacted")

    def do_GET(self) -> None:  # noqa: N802
        raise AssertionError("upstream must not be contacted")

    def log_message(self, fmt: str, *args: Any) -> None:
        return


@contextmanager
def _admission_stack(
    upstream_handler: Any,
    *,
    heartbeat_interval: float | None = None,
    lane_overrides: dict[str, Any] | None = None,
    lane_name: str = "chatgpt-oauth",
    configure: Callable[[dict[str, Any]], None] | None = None,
    config_loader: Callable[[], dict[str, Any]] | None = None,
    proxy_overrides: dict[str, Any] | None = None,
) -> Iterator[dict[str, Any]]:
    """Live AdmissionProxy/Server stack over a loopback upstream.

    Yields ``{"upstream", "proxy", "port"}`` and performs the suite's standard
    bounded teardown. ``lane_overrides`` mutate one lane of the loaded config;
    ``configure`` runs after the upstream is up but before the proxy spawns
    its threads, so tests can monkeypatch module globals the constructor
    captures. ``heartbeat_interval=None`` keeps the proxy default.
    ``config_loader`` replaces the ``config()`` fixture (the claude-lane
    family); ``proxy_overrides`` feed extra ``AdmissionProxy`` keyword
    arguments such as the per-lane risk state paths.
    """
    fixture_dir: Path | None = None
    upstream = upstream_thread = admission = admission_thread = None
    try:
        upstream, upstream_thread = _serve_local(upstream_handler)
        loaded = (config_loader or config)()
        loaded["upstream_port"] = upstream.server_address[1]
        proxy_kwargs: dict[str, Any] = {}
        fixture_dir = Path(tempfile.mkdtemp(prefix="dsh-admission-risk-"))
        for name in ("workbuddy-risk.json", "workbuddy-intl-risk.json"):
            (fixture_dir / name).write_text(
                json.dumps({"version": 1, "not_before": 0, "hold_reason": None}),
                encoding="utf-8",
            )
        proxy_kwargs["workbuddy_state_path"] = fixture_dir / "workbuddy-risk.json"
        proxy_kwargs["workbuddy_intl_state_path"] = (
            fixture_dir / "workbuddy-intl-risk.json"
        )
        if proxy_overrides:
            proxy_kwargs.update(proxy_overrides)
        if lane_overrides:
            lane(loaded, lane_name).update(lane_overrides)
        if configure is not None:
            configure(loaded)
        if heartbeat_interval is not None:
            proxy_kwargs["heartbeat_interval"] = heartbeat_interval
        proxy = AdmissionProxy(loaded, **proxy_kwargs)
        admission = AdmissionServer(("127.0.0.1", 0), proxy)
        admission_thread = server_thread(admission)
        admission_thread.start()
        yield {
            "upstream": upstream,
            "proxy": proxy,
            "port": admission.server_address[1],
        }
    finally:
        if admission is not None:
            admission.shutdown()
        if upstream is not None:
            upstream.shutdown()
        if admission is not None:
            admission.server_close()
        if upstream is not None:
            upstream.server_close()
        if admission_thread is not None:
            admission_thread.join(timeout=2)
        if upstream_thread is not None:
            upstream_thread.join(timeout=2)
        if fixture_dir is not None:
            shutil.rmtree(fixture_dir, ignore_errors=True)


def _post_admission_request(
    port: int, path: str, body: bytes, *, timeout: float = 5.0
) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
    """POST one JSON admission request; the caller owns closing the client."""
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    client.request(
        "POST", path, body=body, headers={"Content-Type": "application/json"}
    )
    return client, client.getresponse()


def _start_background_turn(
    port: int,
    path: str,
    body: bytes,
    result: dict[str, Any] | None = None,
) -> threading.Thread:
    """Run one admission turn on a worker thread so the test can interleave.

    With ``result``, the worker records ``status``/``body``; without it the
    response is drained and dropped.
    """

    def run() -> None:
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            client.request(
                "POST", path, body=body, headers={"Content-Type": "application/json"}
            )
            response = client.getresponse()
            if result is not None:
                result["status"] = response.status
                result["body"] = response.read()
            else:
                response.read()
        finally:
            client.close()

    worker = threading.Thread(target=run)
    worker.start()
    return worker


def _blocking_sse_upstream(
    payload: bytes,
    *,
    first_started: threading.Event,
    release_first: threading.Event,
    calls: list[int],
) -> type[BaseHTTPRequestHandler]:
    """Upstream whose first POST parks until release_first; later POSTs return
    immediately with ``payload`` as a text/event-stream body."""

    class BlockingUpstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            calls.append(1)
            if len(calls) == 1:
                first_started.set()
                assert release_first.wait(5)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    return BlockingUpstream


def test_large_lane_body_streams_from_spool_without_rewrite() -> None:
    """Large queued-capable bodies must not stay resident as request bytes."""

    received: list[bytes] = []

    class BodyCheckingUpstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            response_body = b'{"output_text":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response_body)))
            self.end_headers()
            self.wfile.write(response_body)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    with _admission_stack(BodyCheckingUpstream) as stack:
        payload = (
            b'{"model":"gpt-6-luna","input":"'
            + b"x" * (request_body_memory_limit + 1024)
            + b'","stream":false}'
        )
        client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=10)
        try:
            client.request(
                "POST",
                "/v1/responses",
                body=payload,
                headers={"Content-Type": "application/json"},
            )
            response = client.getresponse()
            assert response.status == 200
            response.read()
            assert received == [payload]
        finally:
            client.close()


@pytest.mark.parametrize("route", ["/v1/responses", "/v1/chat/completions"])
def test_proxy_gates_suffixed_model_without_rewriting_body(route: str) -> None:
    received: list[bytes] = []

    class SuffixUpstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            body = b'{"output_text":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    with _admission_stack(SuffixUpstream) as stack:
        proxy = stack["proxy"]
        client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=5)
        payload = b'{"model":"gpt-6-luna(high)","input":"hello","stream":false}'
        try:
            client.request("POST", route, body=payload)
            response = client.getresponse()
            assert response.status == 200
            response.read()
            assert received == [payload]
            state = proxy.lanes["chatgpt-oauth"]
            deadline = time.monotonic() + 3
            while state.snapshot()["inflight"]:
                assert time.monotonic() < deadline
                time.sleep(0.005)
            lease = state.acquire()
            state.release(lease, capacity_error=True, retry_after=3600)
            client.request("POST", route, body=payload)
            response = client.getresponse()
            assert response.status == 429
            assert response.getheader("X-CPA-Admission-Reason") == "cooldown"
            response.read()
            assert received == [payload]
        finally:
            client.close()


def test_admin_reset_probe_checks_access_completion_and_repeat_budget() -> None:
    good = {
        "status": "completed",
        "output": [
            {"type": "message", "content": [{"type": "output_text", "text": "OK"}]}
        ],
    }
    for upstream_payload, should_heal in (
        (good, True),
        ({**good, "status": "incomplete"}, False),
        ({"error": {"type": "usage_limit_reached"}}, False),
    ):
        received: list[dict[str, Any]] = []

        class RecoveryUpstream(BaseHTTPRequestHandler):
            def do_POST(
                self,
                received_requests: list[dict[str, Any]] = received,
                response_payload: dict[str, Any] = upstream_payload,
            ) -> None:
                received_requests.append(
                    {
                        "path": self.path,
                        "body": json.loads(
                            self.rfile.read(int(self.headers["Content-Length"]))
                        ),
                        "authorization": self.headers.get("Authorization"),
                    }
                )
                encoded = json.dumps(response_payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, fmt: str, *args: Any) -> None:
                return

        upstream, upstream_thread = _serve_local(RecoveryUpstream)
        loaded = config()
        loaded["upstream_port"] = upstream.server_address[1]
        proxy = AdmissionProxy(loaded)
        state = proxy.lanes["chatgpt-oauth"]
        failed = state.acquire()
        state.release(failed, capacity_error=True, retry_after=3600)
        payload = json.dumps(
            {
                "model": "gpt-6.1-sol",
                "reason": "quota_reset",
                "expected_generation": state.snapshot()["failure_generation"],
            }
        ).encode()
        admission = AdmissionServer(("127.0.0.1", 0), proxy)
        admission_thread = server_thread(admission)
        admission_thread.start()
        client = http.client.HTTPConnection(
            "127.0.0.1", admission.server_address[1], timeout=5
        )
        try:
            for method, body, headers, expected_status in (
                ("GET", b"", {}, 404),
                ("POST", payload, {"X-Forwarded-For": "192.0.2.1"}, 404),
                ("POST", b'{"model":"gpt-6.1-sol"}', {}, 400),
                (
                    "POST",
                    payload.replace(b'"gpt-6.1-sol"', b'"glm-5.3"'),
                    {},
                    400,
                ),
                (
                    "POST",
                    payload.replace(b'"quota_reset"', b'"automatic_timer"'),
                    {},
                    400,
                ),
            ):
                client.request(
                    method, "/admin/recover-after-reset", body=body, headers=headers
                )
                response = client.getresponse()
                assert response.status == expected_status
                response.read()
            assert not received
            client.request(
                "POST",
                "/v1/responses",
                body=b'{"model":"gpt-6.1-sol","input":"normal"}',
            )
            response = client.getresponse()
            assert response.status == 429
            assert response.getheader("X-CPA-Admission-Reason") == "cooldown"
            response.read()
            assert not received
            client.request(
                "POST",
                "/admin/recover-after-reset",
                body=payload,
                headers={"Authorization": "Bearer test-client-key"},
            )
            response = client.getresponse()
            assert response.status == 200
            response.read()
            deadline = time.monotonic() + 2
            while state.snapshot()["inflight"] and time.monotonic() < deadline:
                time.sleep(0.005)
            assert not state.snapshot()["inflight"]
            assert (state.snapshot()["cooldown_remaining"] == 0) == should_heal
            assert len(received) == 1
            assert received[0]["path"] == "/v1/responses"
            assert received[0]["body"]["model"] == "gpt-6.1-sol"
            assert received[0]["body"]["input"] == "Reply with exactly: OK"
            assert received[0]["body"]["stream"] is False
            assert received[0]["authorization"] == "Bearer test-client-key"
            client.request("POST", "/admin/recover-after-reset", body=payload)
            response = client.getresponse()
            assert response.status == 409
            response.read()
            assert len(received) == 1
        finally:
            client.close()
            admission.shutdown()
            upstream.shutdown()
            admission.server_close()
            upstream.server_close()
            admission_thread.join(timeout=2)
            upstream_thread.join(timeout=2)


def test_request_trace_distinguishes_upstream_and_local_rejections(caplog: Any) -> None:
    caplog.set_level(logging.INFO)
    received: list[dict[str, str]] = []
    incoming_request_id = "private-client-request-identifier"
    incoming_instance_id = "private-cockpit-instance-identifier"
    payload = b'{"model":"gpt-6-luna","input":"private-request-content"}'

    class TraceUpstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            received.append(dict(self.headers.items()))
            status = 200 if len(received) == 1 else 429
            response_body = (
                b'{"output_text":"ok"}'
                if status == 200
                else b'{"error":{"code":"rate_limit_exceeded"}}'
            )
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response_body)))
            self.send_header("X-CPA-Request-Id", "spoofed-upstream-identifier")
            self.send_header("X-CPA-Admission-Reason", "spoofed-upstream-reason")
            if status == 429:
                self.send_header("Retry-After", "30")
            self.end_headers()
            self.wfile.write(response_body)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    upstream, upstream_thread = _serve_local(TraceUpstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_address[1]
    # Keep the upstream's advertised cooldown longer than the queue budget so
    # this test still exercises the outright-refusal headers; a cooldown that
    # fits the budget is now held in the queue instead of being refused.
    for lane_config in loaded["lanes"]:
        lane_config["queue_timeout_seconds"] = 1
    proxy = AdmissionProxy(loaded)
    admission = AdmissionServer(("127.0.0.1", 0), proxy)
    admission_thread = server_thread(admission)
    admission_thread.start()
    client = http.client.HTTPConnection(
        "127.0.0.1", admission.server_address[1], timeout=5
    )
    request_ids: list[str] = []
    try:
        for route, expected_status in (
            ("/v1/responses?private-route-content=1", 200),
            ("/v1/chat/completions", 429),
        ):
            client.request(
                "POST",
                route,
                body=payload,
                headers={
                    "Content-Type": "application/json",
                    "X-Client-Request-Id": incoming_request_id,
                    "X-Cockpit-Instance-Id": incoming_instance_id,
                    "X-CPA-Request-Id": "spoofed-client-identifier",
                },
            )
            response = client.getresponse()
            assert response.status == expected_status
            request_id = response.getheader("X-CPA-Request-Id")
            assert request_id is not None and len(request_id) == 32
            assert int(request_id, 16) >= 0
            assert response.getheader("X-CPA-Admission-Reason") is None
            if expected_status == 429:
                assert response.getheader("Retry-After") == "30"
            assert response.read()
            request_ids.append(request_id)
            deadline = time.monotonic() + 2
            while proxy.lanes["chatgpt-oauth"].snapshot()["inflight"]:
                assert time.monotonic() < deadline
                time.sleep(0.005)
        assert len(received) == 2
        assert [headers.get("X-CPA-Request-Id") for headers in received] == request_ids
        client.request(
            "POST",
            "/v1/responses",
            body=payload,
            headers={
                "Content-Type": "application/json",
                "X-Client-Request-Id": incoming_request_id,
                "X-Cockpit-Instance-Id": incoming_instance_id,
            },
        )
        rejected = client.getresponse()
        assert rejected.status == 429
        assert rejected.getheader("X-CPA-Admission-Reason") == "cooldown"
        local_request_id = rejected.getheader("X-CPA-Request-Id")
        assert local_request_id is not None and len(local_request_id) == 32
        request_ids.append(local_request_id)
        retry_after_header = rejected.getheader("Retry-After")
        assert retry_after_header is not None
        assert 28 <= int(retry_after_header) <= 30
        rejection_body = rejected.read()
        assert b"cooling down or busy" in rejection_body
        assert b"retry after 30s" in rejection_body
        assert b"private-request-content" not in rejection_body
        assert len(received) == 2
        assert len(set(request_ids)) == 3
    finally:
        client.close()
        admission.shutdown()
        upstream.shutdown()
        admission.server_close()
        upstream.server_close()
        admission_thread.join(timeout=2)
        upstream_thread.join(timeout=2)
    log_text = caplog.text
    for request_id in request_ids:
        assert f"request_id={request_id}" in log_text
    assert "route=responses" in log_text
    assert "route=chat" in log_text
    assert (
        "client_request_hash="
        + hashlib.sha256(incoming_request_id.encode()).hexdigest()[:12]
    ) in log_text
    assert (
        "instance_hash="
        + hashlib.sha256(incoming_instance_id.encode()).hexdigest()[:12]
    ) in log_text
    for sensitive_value in (
        incoming_request_id,
        incoming_instance_id,
        "private-request-content",
        "private-route-content",
    ):
        assert sensitive_value not in log_text


def test_sse_stream_emits_heartbeat_comments_during_upstream_silence() -> None:
    class SlowSSEUpstream(BaseHTTPRequestHandler):
        # Deliberately HTTP/1.0 close-delimited, matching the CPA upstream
        # the admission talks to.
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.flush()
            # Frames go out on the raw socket on purpose: a buffered wfile
            # would batch the deliberate 1.5s silence away.
            self.connection.sendall(b"data: one\n\n")
            time.sleep(1.5)
            self.connection.sendall(b"data: two\n\n")

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    with _admission_stack(SlowSSEUpstream, heartbeat_interval=0.3) as stack:
        client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=10)
        client.request(
            "POST",
            "/v1/responses",
            body=b'{"model":"gpt-6.2-astra","input":"hello"}',
            headers={"Content-Type": "application/json"},
        )
        response = client.getresponse()
        assert response.status == 200
        payload = response.read()
        client.close()
        assert b"data: one\n\n" in payload
        assert b"data: two\n\n" in payload
        assert payload.count(b": keepalive\n\n") >= 1


@pytest.mark.parametrize(
    ("upstream_event", "last_event"),
    [
        (
            b'data: {"type":"response.output_text.delta"}\n\n',
            "response.output_text.delta",
        ),
        (
            b'data: {"type":"response.completed","response":{"status":"completed"}}\n\n',
            "response.completed",
        ),
    ],
)
@pytest.mark.parametrize("force_terminator_error", [False, True])
def test_client_disconnect_releases_lane_lease_during_upstream_silence(
    monkeypatch: Any,
    caplog: Any,
    upstream_event: bytes,
    last_event: str,
    force_terminator_error: bool,
) -> None:
    upstream_release = threading.Event()
    if force_terminator_error:
        socket_writer = cast(Any, socketserver)._SocketWriter
        original_write = socket_writer.write

        def write_with_failed_terminator(writer: Any, data: bytes) -> int:
            if data == b"0\r\n\r\n":
                raise BrokenPipeError("fixture: downstream closed before terminator")
            return cast(int, original_write(writer, data))

        monkeypatch.setattr(socket_writer, "write", write_with_failed_terminator)

    class SilentSSEUpstream(BaseHTTPRequestHandler):
        # Deliberately HTTP/1.0 close-delimited, matching the CPA upstream
        # the admission talks to.
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.flush()
            self.connection.sendall(upstream_event)
            upstream_release.wait(30)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    def disable_heartbeat(loaded: dict[str, Any]) -> None:
        # Hold the heartbeat out of this test so the forwarding loop's socket
        # peek is the path that observes and records the disconnect.
        real_thread = threading.Thread

        def without_heartbeat(*args: Any, **kwargs: Any) -> threading.Thread:
            target = kwargs.get("target")
            if getattr(target, "__name__", None) == "_heartbeat_loop":
                kwargs["target"] = lambda: None
            return real_thread(*args, **kwargs)

        monkeypatch.setattr(MODULE["threading"], "Thread", without_heartbeat)

    with _admission_stack(
        SilentSSEUpstream, heartbeat_interval=0.3, configure=disable_heartbeat
    ) as stack:
        proxy = stack["proxy"]
        try:
            client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=5)
            client.request(
                "POST",
                "/v1/responses",
                body=b'{"model":"gpt-6-luna","input":"hello"}',
                headers={"Content-Type": "application/json"},
            )
            caplog.set_level(logging.INFO)
            response = client.getresponse()
            assert response.status == 200
            assert response.read(len(upstream_event)) == upstream_event
            assert proxy.lanes["chatgpt-oauth"].snapshot()["inflight"] == 1
            client.sock.setsockopt(
                socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
            )
            client.close()
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                if proxy.lanes["chatgpt-oauth"].snapshot()["inflight"] == 0:
                    break
                time.sleep(0.1)
            assert proxy.lanes["chatgpt-oauth"].snapshot()["inflight"] == 0
            assert proxy.lanes["chatgpt-oauth"].snapshot()["failure_streak"] == 0
            assert proxy.lanes["chatgpt-oauth"].snapshot()["cooldown_remaining"] == 0
            assert (
                "successful=false protocol_result=client_disconnect" in caplog.text
                or "downstream_disconnect lane=chatgpt-oauth" in caplog.text
            )
            assert f"sse_bytes={len(upstream_event)} sse_events=1" in caplog.text
            assert f"sse_last_event={last_event}" in caplog.text
        finally:
            upstream_release.set()


def test_lane_sse_lease_released_when_client_leaves_before_upstream_speaks() -> None:
    # The disconnect must be honoured structurally, not by luck of timing: a
    # silent upstream must never let the forwarding thread park inside a read
    # while the client is gone. The reader thread owns every blocking read,
    # so the lane lease is released on the very next heartbeat slice no matter
    # how long the upstream stays quiet (production heartbeat is 15s, so one
    # slice is the worst case a client can pin a lane).
    upstream_release = threading.Event()

    class MutedSSEUpstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.flush()
            self.connection.sendall(b"data: one\n\n")
            upstream_release.wait(30)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    with _admission_stack(MutedSSEUpstream, heartbeat_interval=0.3) as stack:
        proxy = stack["proxy"]
        try:
            client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=5)
            client.request(
                "POST",
                "/v1/responses",
                body=b'{"model":"gpt-6-luna","input":"hello"}',
                headers={"Content-Type": "application/json"},
            )
            response = client.getresponse()
            assert response.status == 200
            assert response.read(1)
            assert proxy.lanes["chatgpt-oauth"].snapshot()["inflight"] == 1
            client.sock.setsockopt(
                socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
            )
            client.close()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if proxy.lanes["chatgpt-oauth"].snapshot()["inflight"] == 0:
                    break
                time.sleep(0.05)
            assert proxy.lanes["chatgpt-oauth"].snapshot()["inflight"] == 0
            assert proxy.lanes["chatgpt-oauth"].snapshot()["failure_streak"] == 0
            assert proxy.lanes["chatgpt-oauth"].snapshot()["cooldown_remaining"] == 0
        finally:
            upstream_release.set()


def test_lane_sse_stream_completes_when_upstream_closes_connection() -> None:
    # http.client detaches the socket (conn.sock becomes None) as soon as the
    # upstream signals close. A lane SSE stream must still be forwarded in
    # full: any readiness check that treats the detached socket as "nothing to
    # read" leaves the downstream waiting for data that is already buffered,
    # and check-then-read races on the same HTTPResponse cause IncompleteRead.
    # The client must receive both frames and the terminating chunk.
    class ClosingSSEUpstream(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.flush()
            self.connection.sendall(
                b"B\r\ndata: one\n\n\r\nB\r\ndata: two\n\n\r\n0\r\n\r\n"
            )
            self.close_connection = True

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    with _admission_stack(ClosingSSEUpstream) as stack:
        client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=5)
        client.request(
            "POST",
            "/v1/responses",
            body=b'{"model":"gpt-6-luna","input":"hello"}',
            headers={"Content-Type": "application/json"},
        )
        response = client.getresponse()
        assert response.status == 200
        assert response.getheader("Transfer-Encoding") == "chunked"
        assert response.read() == b"data: one\n\ndata: two\n\n"
        client.close()


def test_lane_sse_truncated_upstream_chunk_is_not_reported_as_success(
    caplog: Any,
) -> None:
    first_event = b'data: {"type":"response.output_text.delta","delta":"partial"}\n\n'
    incomplete_event = b'data: {"type":"response.completed"'

    class TruncatedSSEUpstream(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(f"{len(first_event):X}\r\n".encode("ascii"))
            self.wfile.write(first_event + b"\r\n")
            # Announce a second chunk larger than the fragment sent below, then
            # close the upstream write side before the SSE terminal event.
            self.wfile.write(f"{len(incomplete_event) + 8:X}\r\n".encode("ascii"))
            self.wfile.write(incomplete_event)
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            self.close_connection = True

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    with _admission_stack(TruncatedSSEUpstream) as stack:
        proxy = stack["proxy"]
        caplog.set_level(logging.WARNING)
        client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=1.5)
        try:
            client.request(
                "POST",
                "/v1/responses",
                body=b'{"model":"gpt-6-luna","input":"hello"}',
                headers={"Content-Type": "application/json"},
            )
            response = client.getresponse()
            assert response.status == 200
            assert response.getheader("Transfer-Encoding") == "chunked"
            assert response.read(len(first_event)) == first_event
            read_started = time.monotonic()
            with pytest.raises(
                (
                    http.client.IncompleteRead,
                    http.client.RemoteDisconnected,
                    ConnectionResetError,
                )
            ):
                # The proxy must leave the downstream response incomplete when the
                # upstream chunk is truncated; it cannot synthesize a successful
                # terminal chunk for an SSE turn that never completed. A timeout
                # does not count: the proxy must promptly close the broken stream.
                response.read()
            assert time.monotonic() - read_started < 1.0

            state = proxy.lanes["chatgpt-oauth"].snapshot()
            assert state["failure_streak"] == 0, state
            assert state["cooldown_remaining"] == 0, state
            assert "upstream_error lane=chatgpt-oauth" in caplog.text
            assert "upstream_result lane=chatgpt-oauth" not in caplog.text

            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if proxy.lanes["chatgpt-oauth"].snapshot()["inflight"] == 0:
                    break
                time.sleep(0.05)
            assert proxy.lanes["chatgpt-oauth"].snapshot()["inflight"] == 0
        finally:
            client.close()


def test_non_sse_client_disconnect_is_not_reported_as_upstream_error(
    caplog: Any,
) -> None:
    body_sent = threading.Event()

    class SlowJSONUpstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            body = b'{"output_text":"complete"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.flush()
            assert body_sent.wait(3)
            try:
                self.connection.sendall(body)
            except OSError:
                return

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    with _admission_stack(SlowJSONUpstream) as stack:
        proxy = stack["proxy"]
        caplog.set_level(logging.INFO)
        client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=5)
        client.request(
            "POST",
            "/v1/responses",
            body=b'{"model":"gpt-6-luna","input":"hello"}',
            headers={"Content-Type": "application/json"},
        )
        response = client.getresponse()
        assert response.status == 200
        # Headers alone are insufficient evidence for this race; the test
        # targets a blocking body read after the downstream socket resets.
        time.sleep(0.05)
        assert proxy.lanes["chatgpt-oauth"].snapshot()["inflight"] == 1
        client.sock.setsockopt(
            socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
        )
        client.close()
        body_sent.set()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if proxy.lanes["chatgpt-oauth"].snapshot()["inflight"] == 0:
                break
            time.sleep(0.05)
        assert proxy.lanes["chatgpt-oauth"].snapshot()["inflight"] == 0
    assert "downstream_disconnect lane=chatgpt-oauth" in caplog.text
    assert "upstream_error lane=chatgpt-oauth" not in caplog.text


def test_non_sse_read_error_coinciding_with_client_reset_is_not_upstream_error(
    monkeypatch: Any,
    caplog: Any,
) -> None:
    body_sent = threading.Event()
    body_partial = threading.Event()
    original_read1 = cast(Any, http.client.HTTPResponse).read1

    class SlowJSONUpstream(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            # A truncated HTTP chunk forces a real read1 IncompleteRead.
            # The downstream reset must win attribution.
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            body = b'{"output_text":"partial"}'
            self.wfile.write(f"{len(body):X}\r\n".encode() + body + b"\r\n")
            self.wfile.flush()
            assert body_sent.wait(3)
            try:
                self.wfile.write(b"20\r\npartial")
                self.wfile.flush()
                self.connection.shutdown(socket.SHUT_WR)
                self.close_connection = True
            except OSError:
                return

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    def pause_partial_read(response: Any, size: int) -> bytes:
        chunk = original_read1(response, size)
        if b"partial" in chunk:
            body_partial.set()
            assert body_sent.wait(3)
            # Read the following malformed chunk before forwarding the first
            # bytes so this test exercises read1(), not a downstream write.
            for _ in range(3):
                original_read1(response, size)
            raise AssertionError("truncated chunk did not raise during read1")
        return cast(bytes, chunk)

    with _admission_stack(SlowJSONUpstream) as stack:
        proxy = stack["proxy"]
        caplog.set_level(logging.INFO)
        monkeypatch.setattr(http.client.HTTPResponse, "read1", pause_partial_read)
        try:
            client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=5)
            client.request(
                "POST",
                "/v1/responses",
                body=b'{"model":"gpt-6-luna","input":"hello"}',
                headers={"Content-Type": "application/json"},
            )
            response = client.getresponse()
            assert response.status == 200
            assert body_partial.wait(3)
            client.sock.setsockopt(
                socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
            )
            client.close()
            body_sent.set()
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if proxy.lanes["chatgpt-oauth"].snapshot()["inflight"] == 0:
                    break
                time.sleep(0.05)
            assert proxy.lanes["chatgpt-oauth"].snapshot()["inflight"] == 0
        finally:
            body_sent.set()
    assert "downstream_disconnect lane=chatgpt-oauth" in caplog.text
    assert "upstream_error lane=chatgpt-oauth" not in caplog.text


def test_lane_reject_survives_a_client_that_left_before_the_429_landed() -> None:
    # A retry-storming client closes the socket the moment it has decided to
    # retry; the admission then writes the 429 into a dead pipe. That race
    # must be absorbed quietly -- it is not a handler crash and must not reach
    # the journal as a traceback -- while the lane bookkeeping stays intact.
    class OverloadedUpstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            body = b'{"error":{"code":"usage_limit_reached"}}'
            self.send_response(503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    upstream, upstream_thread = _serve_local(OverloadedUpstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_address[1]
    loaded_lane = next(
        item for item in loaded["lanes"] if item["name"] == "chatgpt-oauth"
    )
    # A short queue timeout keeps the two failures that open the breaker from
    # stalling the test; the production budget is untouched.
    loaded_lane["queue_timeout_seconds"] = 1
    proxy = AdmissionProxy(loaded)
    admission = AdmissionServer(("127.0.0.1", 0), proxy)
    admission_thread = server_thread(admission)
    admission_thread.start()

    payload = b'{"model":"gpt-6-luna","input":"hello"}'

    def raw_call(read_response: bool = True) -> None:
        # A full request/response cycle so the upstream 503 is classified as a
        # capacity blip (the client leaving early would be a disconnect, which
        # is deliberately not capacity evidence).
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(5)
        try:
            sock.connect(("127.0.0.1", admission.server_address[1]))
            sock.sendall(
                b"POST /v1/responses HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                b"Content-Type: application/json\r\nContent-Length: "
                + str(len(payload)).encode()
                + b"\r\nConnection: close\r\n\r\n"
                + payload
            )
            if read_response:
                while sock.recv(4096):
                    pass
        finally:
            sock.close()

    try:
        # Two consecutive capacity failures open the breaker (threshold 2).
        for _ in range(2):
            raw_call()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if proxy.lanes["chatgpt-oauth"].snapshot()["failure_streak"] >= 2:
                break
            time.sleep(0.05)
        assert proxy.lanes["chatgpt-oauth"].snapshot()["failure_streak"] >= 2

        # The next request is rejected with a 429; the socket is torn down with
        # SO_LINGER 0 so the server sees an RST and its write fails. Swallowing
        # that failure is the behaviour under test: the request thread survives
        # and the lane keeps its own bookkeeping.
        victim = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        victim.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        try:
            victim.connect(("127.0.0.1", admission.server_address[1]))
            victim.sendall(
                b"POST /v1/responses HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                b"Content-Type: application/json\r\nContent-Length: "
                + str(len(payload)).encode()
                + b"\r\nConnection: close\r\n\r\n"
                + payload
            )
        finally:
            victim.close()
        time.sleep(0.5)

        assert proxy.lanes["chatgpt-oauth"].snapshot()["cooldown_remaining"] > 0
        assert admission_thread.is_alive()
    finally:
        admission.shutdown()
        upstream.shutdown()
        admission.server_close()
        upstream.server_close()
        admission_thread.join(timeout=2)
        upstream_thread.join(timeout=2)


@pytest.mark.parametrize("late_stream", [False, True])
@pytest.mark.parametrize("fixed_length", [False, True])
def test_proxy_parks_only_the_capacity_limited_model(
    late_stream: bool, fixed_length: bool
) -> None:
    # End-to-end form of the 2026-10-10 measurement: with a model-scoped
    # capacity marker the old code opened a lane-wide cooldown, so a sibling
    # model on the same credential was refused with a 429 the client could only
    # read as a retry-limit failure. The marker must park the named model and
    # leave the sibling admitted.
    class ModelCapacityUpstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            model = json.loads(raw)["model"]
            body = (
                b'{"error":{"type":"capacity_error",'
                b'"message":"Selected model is at capacity"}}'
                if model == "gpt-6-luna"
                else b'{"output_text":"ok"}'
            )
            if late_stream:
                body = (
                    b'data: {"delta":"ordinary output"}\n\n' * 10000
                    + b"data: "
                    + body
                    + b"\n\n"
                )
            self.send_response(200)
            self.send_header(
                "Content-Type",
                "text/event-stream" if late_stream else "application/json",
            )
            if not late_stream or fixed_length:
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    upstream, upstream_thread = _serve_local(ModelCapacityUpstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_address[1]
    loaded_lane = next(
        item for item in loaded["lanes"] if item["name"] == "chatgpt-oauth"
    )
    loaded_lane["queue_timeout_seconds"] = 2
    proxy = AdmissionProxy(loaded)
    admission = AdmissionServer(("127.0.0.1", 0), proxy)
    admission_thread = server_thread(admission)
    admission_thread.start()

    def call(model: str) -> tuple[int, str | None, bytes]:
        client = http.client.HTTPConnection(
            "127.0.0.1", admission.server_address[1], timeout=10
        )
        try:
            body = json.dumps({"model": model, "input": "hello"}).encode()
            client.request(
                "POST",
                "/v1/responses",
                body=body,
                headers={"Content-Type": "application/json"},
            )
            response = client.getresponse()
            return (
                response.status,
                response.getheader("X-CPA-Admission-Reason"),
                response.read(),
            )
        finally:
            client.close()

    try:
        for _ in range(2):
            status, _, payload = call("gpt-6-luna")
            assert status == 200
            assert b"at capacity" in payload

        # The response body can reach the client before the handler's finally
        # block releases the lease, so wait for the bookkeeping rather than
        # reading it mid-teardown.
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = proxy.lanes["chatgpt-oauth"].snapshot()
            if state["inflight"] == 0 and state["cooldown_scope"] == "model":
                break
            time.sleep(0.02)
        state = proxy.lanes["chatgpt-oauth"].snapshot()
        assert state["cooldown_remaining"] == 0, state
        assert state["failure_streak"] == 0, state
        assert state["cooldown_scope"] == "model", state
        assert state["model_cooldowns"]["gpt-6-luna"] > 0, state

        status, reason, payload = call("gpt-6-luna")
        assert status == 429
        assert reason == "model_cooldown"
        assert payload

        status, _, payload = call("gpt-6.1-sol")
        assert status == 200
        if late_stream:
            assert payload == (
                b'data: {"delta":"ordinary output"}\n\n' * 10000
                + b'data: {"output_text":"ok"}\n\n'
            )
        else:
            assert payload == b'{"output_text":"ok"}'
        cooldowns = proxy.lanes["chatgpt-oauth"].snapshot()["model_cooldowns"]
        assert set(cooldowns) == {"gpt-6-luna"}
        assert 0 < cooldowns["gpt-6-luna"] <= 60
    finally:
        admission.shutdown()
        upstream.shutdown()
        admission.server_close()
        upstream.server_close()
        admission_thread.join(timeout=2)
        upstream_thread.join(timeout=2)


def test_upstream_transport_failure_does_not_open_the_breaker() -> None:
    # A connection refused / reset / read timeout proves the network hiccupped,
    # not that the shared account is out of capacity. Two such failures in a
    # row must leave the lane open for business: the request is still served a
    # bounded 503, but no cooldown opens and a later request is still admitted
    # rather than being cooldown-rejected.
    loaded = config()
    # Bind then release a port so an upstream call gets a prompt refusal.
    # Some Linux sandboxes accept :1 and route the connection away, so a
    # fixed closed port is not a portable transport-failure fixture.
    unavailable = socket.socket()
    try:
        unavailable.bind(("127.0.0.1", 0))
        loaded["upstream_port"] = unavailable.getsockname()[1]
    finally:
        unavailable.close()
    loaded_lane = next(
        item for item in loaded["lanes"] if item["name"] == "chatgpt-oauth"
    )
    loaded_lane["queue_timeout_seconds"] = 1
    proxy = AdmissionProxy(loaded)
    admission = AdmissionServer(("127.0.0.1", 0), proxy)
    admission_thread = server_thread(admission)
    admission_thread.start()
    try:
        client = http.client.HTTPConnection(
            "127.0.0.1", admission.server_address[1], timeout=10
        )
        for _ in range(2):
            client.request(
                "POST",
                "/v1/responses",
                body=b'{"model":"gpt-6-luna","input":"hello"}',
                headers={"Content-Type": "application/json"},
            )
            response = client.getresponse()
            assert response.status == 503
            assert response.read()
        state = proxy.lanes["chatgpt-oauth"].snapshot()
        assert state["failure_streak"] == 0, state
        assert state["cooldown_remaining"] == 0, state
        # Still admitted, not cooldown-rejected.
        client.request(
            "POST",
            "/v1/responses",
            body=b'{"model":"gpt-6-luna","input":"hello"}',
            headers={"Content-Type": "application/json"},
        )
        assert client.getresponse().status == 503
        client.close()
    finally:
        admission.shutdown()
        admission.server_close()
        admission_thread.join(timeout=2)


def test_non_sse_fixed_length_truncation_is_not_reported_as_success(
    caplog: Any,
) -> None:
    payload = b'{"choices":[{"message":{"content":"partial"}}]}'

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload) + 50))
            self.end_headers()
            self.wfile.write(payload)
            self.wfile.flush()

        def log_message(self, *args: Any) -> None:
            pass

    with _admission_stack(Upstream) as stack:
        proxy = stack["proxy"]
        client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=8)
        caplog.set_level(logging.INFO)
        try:
            client.request(
                "POST",
                "/v1/chat/completions",
                body=b'{"model":"gpt-6-luna"}',
                headers={"Content-Type": "application/json"},
            )
            response = client.getresponse()
            assert response.status == 200
            with pytest.raises(http.client.IncompleteRead) as incomplete:
                response.read()
            assert incomplete.value.partial == payload

            deadline = time.monotonic() + 2
            while proxy.lanes["chatgpt-oauth"].snapshot()["inflight"]:
                assert time.monotonic() < deadline
                time.sleep(0.005)
            assert "upstream_error lane=chatgpt-oauth" in caplog.text
            assert "successful=true" not in caplog.text
        finally:
            client.close()


def test_keep_alive_connection_reset_after_a_response_is_absorbed() -> None:
    # BaseHTTPRequestHandler.handle() re-enters handle_one_request() while the
    # connection is kept alive, and http.server guards only TimeoutError around
    # the next request-line read. A client that RSTs after a completed response
    # therefore raises ConnectionResetError out of the stdlib loop and
    # socketserver logs a full handler traceback -- indistinguishable in the
    # journal from a real crash. The handler must absorb it and close quietly.
    loaded = config()
    # A dead upstream keeps this test about the reader loop, not about proxying.
    loaded["upstream_port"] = 1
    proxy = AdmissionProxy(loaded)
    admission = AdmissionServer(("127.0.0.1", 0), proxy)
    admission_thread = server_thread(admission)
    admission_thread.start()

    # socketserver calls _handle_request_noblock; intercept the traceback that
    # its process_request_thread prints for an uncaught handler exception.
    logged: list[str] = []
    original_print_exc = socketserver.BaseServer.handle_error

    def capture(
        self: Any,
        request: socket.socket | tuple[bytes, socket.socket],
        client_address: Any,
    ) -> None:
        logged.append("handle_error")

    socketserver.BaseServer.handle_error = capture  # type: ignore[method-assign]
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(5)
        sock.connect(("127.0.0.1", admission.server_address[1]))
        # A completed request first, then an RST before the next request line.
        # The connection stays open after the response (that is the point), so
        # read exactly one framed response rather than draining to EOF.
        sock.sendall(b"GET /healthz HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        head = b""
        while b"\r\n\r\n" not in head:
            head += sock.recv(4096)
        length = int(
            next(
                line.split(b":", 1)[1]
                for line in head.split(b"\r\n")
                if line.lower().startswith(b"content-length:")
            )
        )
        body = head.split(b"\r\n\r\n", 1)[1]
        while len(body) < length:
            body += sock.recv(4096)
        assert head.startswith(b"HTTP/1.1 200")
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        sock.close()
        time.sleep(0.5)

        assert logged == [], f"handler logged a traceback: {logged}"
        assert admission_thread.is_alive()
        # The server is still healthy for the next request.
        client = http.client.HTTPConnection(
            "127.0.0.1", admission.server_address[1], timeout=10
        )
        client.request("GET", "/healthz")
        assert client.getresponse().status == 200
        client.close()
    finally:
        socketserver.BaseServer.handle_error = original_print_exc  # type: ignore[method-assign]
        admission.shutdown()
        admission.server_close()
        admission_thread.join(timeout=2)


@pytest.mark.parametrize(
    "status,payload,headers,expected,minimum",
    [
        (403, b"{}", {}, "operator_review_required", 0),
        (
            400,
            b'{"error":{"message":"This credential is only authorized for use with Claude Code"}}',
            {},
            "operator_review_required",
            0,
        ),
        (
            429,
            b'{"error":{"type":"rate_limit_error"}}',
            {},
            "operator_review_required",
            0,
        ),
        (
            429,
            b'{"error":{"type":"rate_limit_error"}}',
            {"Retry-After": "100000", "Retry-After-Ms": "100001000"},
            "cooldown",
            100000,
        ),
        *[
            (
                200,
                body,
                {
                    "Retry-After": "1",
                    "anthropic-ratelimit-unified-5h-status": "rejected",
                    "anthropic-ratelimit-unified-5h-reset": str(
                        int(time.time()) + 3600
                    ),
                },
                "cooldown",
                3500,
            )
            for body in (
                b'{"error":{"type":"rate_limit_error"}}',
                b'data: {"type":"error","error":{"type":"rate_limit_error"}}\n\n',
            )
        ],
        (529, b'{"error":{"type":"overloaded_error"}}', {}, "cooldown", 59),
        (
            200,
            b'{"error":{"type":"rate_limit_error"}}',
            {},
            "operator_review_required",
            0,
        ),
        (
            200,
            b'data: {"type":"error","error":{"type":"rate_limit_error"}}\n\n',
            {},
            "operator_review_required",
            0,
        ),
    ],
)
def test_claude_risk_proxy_preserves_response_and_blocks_next_request(
    tmp_path: Path,
    status: int,
    payload: bytes,
    headers: dict[str, str],
    expected: str,
    minimum: int,
) -> None:
    received: list[bytes] = []
    request_reset = 0

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(status)
            self.send_header(
                "Content-Type",
                "text/event-stream"
                if payload.startswith(b"data:")
                else "application/json",
            )
            self.send_header("Content-Length", str(len(payload)))
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: Any) -> None:
            pass

    upstream = _ephemeral_upstream(Upstream)
    loaded = claude_lane_config()
    loaded["upstream_port"] = upstream.server_port
    lane(loaded, "claude-oauth")["queue_timeout_seconds"] = 0.01
    path = risk_state_path(tmp_path)
    proxy = AdmissionProxy(loaded, claude_state_path=path)
    server = AdmissionServer(("127.0.0.1", 0), proxy)
    threads = [server_thread(s) for s in (upstream, server)]
    for thread in threads:
        thread.start()
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    body = b'{"model":"claude-sonnet-5-5","messages":[]}'
    try:
        client.request("POST", "/v1/messages", body)
        request_reset = int(time.time())
        response = client.getresponse()
        assert response.status == status and response.read() == payload
        if minimum == 100000:
            assert response.getheader("Retry-After") == "100001"
            assert response.getheader("Retry-After-Ms") is None
        deadline = time.monotonic() + 2
        while proxy.lanes["claude-oauth"].snapshot()["inflight"]:
            assert time.monotonic() < deadline
            time.sleep(0.005)
        client.request("POST", "/v1/messages", body)
        rejected = client.getresponse()
        assert rejected.status == (
            403 if expected == "operator_review_required" else 429
        )
        assert rejected.getheader("X-CPA-Admission-Reason") == expected
        if minimum:
            # The contract is "a Retry-After that covers the declared window".
            # Both sides are integer seconds and the server may stamp its own
            # clock a moment after this request was sent, so an exact
            # `>= window - elapsed` comparison can miss by a fraction of a
            # second (measured 2026-11-08: 60 >= 60.0125). Allow that one
            # second of clock granularity; anything lower than the window minus
            # one second would be a real under-report.
            remaining = time.time() + min(minimum, 59) - request_reset
            assert int(rejected.getheader("Retry-After") or "0") >= remaining - 1
        else:
            assert rejected.getheader("Retry-After") is None
        rejected.read()
        assert received == [body]
        restarted = LaneState(lane(loaded, "claude-oauth"), path)
        assert not restarted.acquire().admitted
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for thread in threads:
            thread.join(timeout=2)


def test_claude_deadlines_use_rejected_windows_and_longest_valid_header() -> None:
    from email.message import Message

    headers = Message()
    headers["Retry-After"] = "60"
    headers["Retry-After-Ms"] = "65001"
    headers["Anthropic-Ratelimit-Unified-5h-Status"] = "rejected"
    headers["Anthropic-Ratelimit-Unified-5h-Reset"] = "100100"
    headers["Anthropic-Ratelimit-Unified-7d-Status"] = "allowed"
    headers["Anthropic-Ratelimit-Unified-7d-Reset"] = "999999"
    parse = MODULE["claude_retry_after"]
    assert parse(headers, now=100000) == 100
    signal = MODULE["oauth_risk_signal"]
    assert signal("claude-oauth", 200, b'{"text":"account suspended"}') == (None, None)
    assert signal(
        "claude-oauth", 429, b'{"error":{"type":"rate_limit_error"}}', True
    ) == (None, None)
    del headers["Retry-After"]
    del headers["Retry-After-Ms"]
    headers.replace_header("Anthropic-Ratelimit-Unified-5h-Reset", "NaN")
    assert parse(headers, now=100000) is None
    headers["Retry-After"] = "-30"
    assert parse(headers, now=100000) is None
    headers.replace_header("Retry-After", "+30")
    assert parse(headers, now=100000) is None


@pytest.mark.parametrize("lane_name", ["chatgpt-oauth", "workbuddy-oauth"])
def test_additional_oauth_hold_survives_restart_and_reset(
    lane_name: str,
    tmp_path: Path,
) -> None:
    path = risk_state_path(tmp_path)
    loaded = lane(config(), lane_name)
    state = LaneState(loaded, path)
    lease = state.acquire()
    assert lease.admitted
    assert json.loads(path.read_text())["hold_reason"] == "unverified_request"
    state.record_risk("account_restricted", None)
    state.release(lease, capacity_error=False, retry_after=None)
    assert not state.acquire_after_reset(
        state.snapshot()["failure_generation"]
    ).admitted
    restarted = LaneState(loaded, path)
    assert not restarted.acquire().admitted
    assert restarted.snapshot()["hold_reason"] == "account_restricted"


@pytest.mark.parametrize("lane_name", ["chatgpt-oauth", "workbuddy-oauth"])
def test_additional_oauth_only_error_envelopes_trigger_restriction(
    lane_name: str,
) -> None:
    signal = MODULE["oauth_risk_signal"]
    body = json.dumps({"error": {"code": "account_deactivated"}}).encode()
    assert signal(lane_name, 400, body)[0] == "account_restricted"
    body = json.dumps(
        {
            "choices": [
                {"message": {"content": "account has been suspended; code 11140"}}
            ]
        }
    ).encode()
    assert signal(lane_name, 200, body) == (None, None)
    assert signal(lane_name, 429, b'{"error":{"code":"rate_limit"}}') == (None, None)
    # 2026-11-14: a bare 401/403 -- even with a JSON body that carries no
    # structured account evidence -- no longer latches a durable hold on
    # these two lanes. Mid-path and fallback-leg rejections share the status
    # (the 2026-11-11 overnight latch was a fallback leg's JSON 403), and a
    # genuinely revoked credential re-triggers with structured evidence.
    assert signal(lane_name, 401, b"{}") == (None, None)
    assert (
        signal(
            lane_name,
            401,
            b'{"error":{"type":"authentication_error"}}',
        )[0]
        == "authentication_required"
    )


def test_workbuddy_business_error_requires_review_without_guessing_code_meaning() -> (
    None
):
    signal = MODULE["oauth_risk_signal"]
    assert (
        signal("workbuddy-oauth", 200, b'{"code":11140,"msg":"request illegal"}')[0]
        == "account_restricted"
    )
    assert signal(
        "workbuddy-oauth",
        400,
        b'{"code":11128,"msg":"first message is not system prompt"}',
    ) == (None, None)


def test_workbuddy_unknown_rate_limit_window_cools_transiently() -> None:
    """2026-11-07: one transient 429 blip parked the whole lane behind the
    operator-review hold; the generic family rides the capacity ladder."""
    signal = MODULE["oauth_risk_signal"]
    body = b'{"error":{"type":"rate_limit_error"}}'
    assert signal("workbuddy-oauth", 200, body) == (None, None)
    assert signal("workbuddy-oauth", 200, body, True) == (None, None)


@pytest.mark.parametrize("lane_name", ["chatgpt-oauth", "workbuddy-oauth"])
def test_edge_denial_page_does_not_latch_operator_hold(lane_name: str) -> None:
    """A WAF/edge 403 page says nothing about the credential.

    2026-10-31: one Cloudflare "Access denied" page parked workbuddy-oauth
    behind `operator_review_required` until a manual release, and the request
    never reached CPA's provider fallback.
    """

    signal = MODULE["oauth_risk_signal"]
    page = b"<!doctype html><html><head><title>Access denied</title></head></html>"
    assert signal(lane_name, 403, page) == (None, None)
    assert signal(lane_name, 403, b"Forbidden: blocked by edge") == (None, None)
    # 2026-11-14: an empty body is also unknown evidence, and unknown
    # evidence must not manufacture a durable hold -- the conservative latch
    # here kept manufacturing phantom operator reviews (a genuinely revoked
    # credential re-triggers with structured evidence and latches then).
    assert signal(lane_name, 403, b"") == (None, None)


def test_structured_403_keeps_its_latch() -> None:
    signal = MODULE["oauth_risk_signal"]
    # 2026-11-14: permission_error is the shape the oc fallback leg's fatal
    # 403 arrived in (the 2026-11-11 overnight latch); it is a model/channel
    # capability refusal, not account death, so it rides through instead of
    # latching. Structured authentication evidence keeps its hold.
    permission = b'{"error":{"type":"permission_error","code":403}}'
    assert signal("chatgpt-oauth", 403, permission) == (None, None)
    assert signal("workbuddy-oauth", 403, permission) == (None, None)
    assert signal("workbuddy-oauth", 403, b'{"code":11140}')[0] == "account_restricted"
    assert (
        signal(
            "chatgpt-oauth",
            403,
            b'{"error":{"type":"authentication_error","code":403}}',
        )[0]
        == "authentication_required"
    )


def test_implausible_retry_after_clamps_api_key_lanes(
    tmp_path: Path, caplog: Any
) -> None:
    path = risk_state_path(tmp_path)
    state = LaneState(lane(claude_lane_config(), "workbuddy-oauth"), path)
    with caplog.at_level("WARNING"):
        state.record_risk(None, 2147483648)
    snap = state.snapshot()
    assert snap["hold_reason"] is None
    assert 0 < snap["cooldown_remaining"] <= 900
    assert json.loads(path.read_text())["hold_reason"] is None
    assert any(
        "implausible_retry_after_clamped" in record.message
        and "lane=workbuddy-oauth" in record.message
        for record in caplog.records
    )


def test_implausible_retry_after_still_holds_claude(tmp_path: Path) -> None:
    path = risk_state_path(tmp_path)
    state = LaneState(lane(claude_lane_config(), "claude-oauth"), path)
    state.record_risk(None, 2147483648)
    assert state.snapshot()["hold_reason"] == "retry_window_review_required"


def test_hold_latching_leaves_an_attributable_log(tmp_path: Path, caplog: Any) -> None:
    path = risk_state_path(tmp_path)
    state = LaneState(lane(claude_lane_config(), "workbuddy-oauth"), path)
    with caplog.at_level("WARNING"):
        state.record_risk("account_restricted", None)
    assert state.snapshot()["hold_reason"] == "account_restricted"
    assert any(
        "lane_hold_latched" in record.message
        and "reason=account_restricted" in record.message
        for record in caplog.records
    )


def test_workbuddy_model_busy_wave_cools_without_operator_hold(tmp_path: Path) -> None:
    """14003 "Model busy" is officially model-side congestion that self-clears
    (2026-10-20 wave: ~31 minutes). The signal layer must not hold it, and the
    header-site ladder rung must persist a plain cooldown that reopens by
    itself -- never an operator-review hold (the pre-2026-10-20 policy turned
    every peak-hour wave into a manual release)."""
    body = json.dumps({"code": 14003, "msg": "too many requests"}).encode()
    assert MODULE["oauth_risk_signal"]("workbuddy-oauth", 429, body) == (None, None)
    path = risk_state_path(tmp_path)
    state = LaneState(lane(claude_lane_config(), "workbuddy-oauth"), path)
    state.record_risk(None, 1260)
    restored = LaneState(lane(claude_lane_config(), "workbuddy-oauth"), path)
    snapshot = restored.snapshot()
    assert snapshot["hold_reason"] is None
    assert snapshot["cooldown_active"] is True


def test_workbuddy_model_busy_cpa_wrapper_cools_without_hold() -> None:
    """Production shape (2026-10-21 dump): CPA wraps the upstream 14003
    envelope inside error.message and labels the wrapper type
    rate_limit_error / code rate_limit_exceeded. The quoted provider code is
    the upstream's own classification, so the wrapper label must not re-arm
    the durable hold that the header-site ladder replaced (otherwise the
    first post-deploy wave becomes another manual release)."""
    inner = json.dumps(
        {
            "code": 14003,
            "msg": "too many requests",
            "requestId": "e8a29bc6",
            "displayMsg": {
                "en": "Model busy. Please switch models or retry later",
                "zh": "模型繁忙，请换模型或稍后重试",
            },
        },
        ensure_ascii=False,
    )
    body = json.dumps(
        {
            "error": {
                "message": f"upstream 429: {inner}",
                "type": "rate_limit_error",
                "code": "rate_limit_exceeded",
            }
        },
        ensure_ascii=False,
    ).encode("utf-8")
    signal = MODULE["oauth_risk_signal"]
    assert signal("workbuddy-oauth", 429, body) == (None, None)
    assert signal("workbuddy-oauth", 429, body, True) == (None, None)
    probe = StreamErrorProbe(4096, lane(config(), "workbuddy-oauth"), 429)
    probe.feed(b"data: " + body + b"\n\n")
    assert probe.has_error and probe.hold_reason is None


def test_workbuddy_wrapped_account_rate_limit_cools_transiently() -> None:
    """The rate_limit_error wrapper label alone is not account evidence; the
    quoted provider frequency codes keep their ladder cooldown via scope."""
    signal = MODULE["oauth_risk_signal"]
    bare = json.dumps(
        {
            "error": {
                "message": "rate limited",
                "type": "rate_limit_error",
                "code": "rate_limit_exceeded",
            }
        }
    ).encode()
    assert signal("workbuddy-oauth", 429, bare) == (None, None)
    for quoted in (6003,):
        inner = json.dumps({"code": quoted, "msg": "frequency limited"})
        wrapped = json.dumps(
            {
                "error": {
                    "message": f"upstream 429: {inner}",
                    "type": "rate_limit_error",
                    "code": "rate_limit_exceeded",
                }
            }
        ).encode()
        assert signal("workbuddy-oauth", 429, wrapped) == (None, None)


@pytest.mark.parametrize("code", [6003])
def test_workbuddy_business_rate_limit_is_an_error_in_json_and_sse(code: int) -> None:
    body = json.dumps({"code": code, "msg": "frequency limited"}).encode()
    signal = MODULE["oauth_risk_signal"]
    assert signal("workbuddy-oauth", 200, body) == (None, None)
    assert signal("workbuddy-oauth", 200, body, True) == (None, None)
    probe = StreamErrorProbe(4096, lane(config(), "workbuddy-oauth"), 200)
    probe.feed(b"data: " + body + b"\n\n")
    assert probe.has_error
    assert probe.hold_reason is None
    assert probe.scope == "lane"
    known = StreamErrorProbe(
        4096, lane(config(), "workbuddy-oauth"), 200, retry_after=600
    )
    known.feed(b"data: " + body + b"\n\n")
    assert known.has_error and known.scope == "lane" and known.hold_reason is None
    assert signal("chatgpt-oauth", 200, body) == (None, None)
    other = StreamErrorProbe(4096, lane(config(), "chatgpt-oauth"), 200)
    other.feed(b"data: " + body + b"\n\n")
    assert not other.has_error


def test_workbuddy_6004_is_model_scoped_and_not_a_manual_hold() -> None:
    body = json.dumps({"code": 6004, "msg": "frequency limited"}).encode()
    signal = MODULE["oauth_risk_signal"]
    assert signal("workbuddy-oauth", 200, body) == (None, None)
    workbuddy = lane(config(), "workbuddy-oauth")
    assert capacity_scope(200, body, None, workbuddy) == "model"
    # 6003 has no proven model-only wording and stays account-scoped.
    body_6003 = json.dumps({"code": 6003, "msg": "frequency limited"}).encode()
    assert capacity_scope(200, body_6003, None, workbuddy) == "lane"
    probe = StreamErrorProbe(4096, lane(config(), "workbuddy-oauth"), 200)
    probe.feed(b"data: " + body + b"\n\n")
    assert probe.has_error
    assert probe.hold_reason is None
    assert probe.scope == "model"


def test_workbuddy_11115_is_request_scoped_not_an_account_signal() -> None:
    body = json.dumps(
        {
            "code": 11115,
            "msg": "prompt is too long: 1283807 tokens > 1048576 maximum",
        }
    ).encode()
    workbuddy = lane(config(), "workbuddy-oauth")
    assert MODULE["oauth_risk_signal"]("workbuddy-oauth", 200, body) == (None, None)
    assert capacity_scope(200, body, None, workbuddy) is None
    # The real stream uses CPA's error envelope, not a bare provider body.
    envelope = json.dumps({"error": {"code": 11115, "message": body.decode()}})
    probe = StreamErrorProbe(4096, workbuddy, 200)
    probe.feed(b"data: " + envelope.encode() + b"\n\n")
    assert probe.has_error
    assert probe.hold_reason is None
    assert probe.scope != "lane"


def test_workbuddy_6004_mirrors_plugin_window_at_admission_boundary() -> None:
    workbuddy = lane(config(), "workbuddy-oauth")
    no_reset = json.dumps({"code": 6004, "msg": "frequency limited"}).encode()
    assert workbuddy_6004_retry_after(500, no_reset, workbuddy, now=1_800_000_000) == 60

    base = datetime(2026, 10, 26, 1, 0, 0, tzinfo=timezone.utc)
    reset = (base + timedelta(seconds=91)).astimezone(timezone(timedelta(hours=8)))
    wrapped = json.dumps(
        {
            "error": {
                "type": "server_error",
                "code": "internal_server_error",
                "message": (
                    "Upstream model-level rate limit (code 6004) — only this "
                    "model is throttled, other models on the same credential "
                    f"keep working, resets at {reset:%Y-%m-%d %H:%M:%S} UTC+8"
                ),
            }
        }
    ).encode()
    assert (
        workbuddy_6004_retry_after(500, wrapped, workbuddy, now=base.timestamp()) == 91
    )

    # A provider window far beyond probe scale is mirrored only at probe scale.
    # 2026-11-06: one 6004 body carried a 22254s reset, admission hard-pinned
    # the alias (no probe, no queue) and the OpenCode backup became unreachable
    # for the whole window while the account was fine in the official client.
    far = (base + timedelta(seconds=22254)).astimezone(timezone(timedelta(hours=8)))
    long_window = wrapped.replace(
        f"{reset:%Y-%m-%d %H:%M:%S}".encode(),
        f"{far:%Y-%m-%d %H:%M:%S}".encode(),
    )
    assert (
        workbuddy_6004_retry_after(500, long_window, workbuddy, now=base.timestamp())
        == 300
    )

    # Account-shaped 6003 remains lane-scoped and must not acquire the model
    # shortcut merely because it contains the same frequency wording.
    account_limit = json.dumps({"code": 6003, "msg": "frequency limited"}).encode()
    assert workbuddy_6004_retry_after(429, account_limit, workbuddy) is None


def test_workbuddy_6004_stream_deadline_keeps_model_scope() -> None:
    workbuddy = lane(config(), "workbuddy-oauth")
    body = json.dumps({"code": 6004, "msg": "frequency limited"}).encode()
    probe = StreamErrorProbe(4096, workbuddy, 500)
    probe.feed(b"data: " + body + b"\n\n")
    assert probe.has_error
    assert probe.scope == "model"
    assert probe.model_retry_after == 60
    assert probe.retry_after is None


def test_codex_overload_nested_retry_after_keeps_model_scope_and_spares_sibling() -> (
    None
):
    chatgpt = lane(config(), "chatgpt-oauth")
    failed_event = json.dumps(
        {
            "type": "response.failed",
            "response": {
                "error": {
                    "type": "service_unavailable_error",
                    "code": "server_is_overloaded",
                    "message": "Our servers are currently overloaded. Please try again later.",
                    "headers": {
                        "retry-after": "317",
                        "retry-after-ms": "317000",
                    },
                }
            },
            "sequence_number": 3,
        }
    ).encode()
    assert codex_overload_retry_after(200, failed_event, chatgpt) == 317

    ms_only_event = json.dumps(
        {
            "type": "error",
            "error": {
                "type": "service_unavailable_error",
                "code": "server_is_overloaded",
                "headers": {"retry-after-ms": "305200"},
            },
        }
    ).encode()
    assert codex_overload_retry_after(200, ms_only_event, chatgpt) == 306

    # Top-level headers outrank nested error.headers (matching CLIProxyAPI #7600).
    precedence_event = json.dumps(
        {
            "type": "error",
            "headers": {"retry-after": "326"},
            "error": {
                "type": "service_unavailable_error",
                "code": "server_is_overloaded",
                "headers": {"retry-after": "1"},
            },
        }
    ).encode()
    assert codex_overload_retry_after(200, precedence_event, chatgpt) == 326

    # Account-level usage_limit_reached remains lane-scoped and returns None here.
    quota_event = json.dumps(
        {
            "type": "error",
            "error": {
                "type": "usage_limit_reached",
                "code": "usage_limit_reached",
                "headers": {"retry-after": "3600"},
            },
        }
    ).encode()
    assert codex_overload_retry_after(429, quota_event, chatgpt) is None

    probe = StreamErrorProbe(4096, chatgpt, 200, "/v1/responses")
    probe.feed(b"event: response.failed\ndata: " + failed_event + b"\n\n")
    assert probe.has_error
    assert probe.scope == "model"
    assert probe.model_retry_after == 317
    assert probe.retry_after is None

    state = LaneState(chatgpt)
    luna_lease = state.acquire(model="gpt-6-luna")
    assert luna_lease.admitted
    state.release(
        luna_lease,
        capacity_error=True,
        retry_after=probe.model_retry_after,
        successful=False,
        capacity_scope=probe.scope,
    )
    snap = state.snapshot()
    assert snap["cooldown_active"] is False
    assert snap["cooldown_scope"] == "model"
    assert snap["model_cooldowns"].get("gpt-6-luna", 0) >= 316

    # Sibling gpt-6.1-sol is admitted immediately without lane cooldown collateral.
    sol_lease = state.acquire(model="gpt-6.1-sol")
    assert sol_lease.admitted
    state.release(sol_lease, capacity_error=False, retry_after=None, successful=True)


def _codex_overload_stream() -> bytes:
    """The upstream stream CPA relayed on 2026-11-27 10:30:47Z, same shape.

    HTTP 200, four events, no output: the overload verdict arrives as the
    terminal `response.failed` with the retry hint nested in the error.
    """

    return (
        b'event: response.created\ndata: {"type":"response.created",'
        b'"sequence_number":0}\n\n'
        b'event: response.in_progress\ndata: {"type":"response.in_progress",'
        b'"sequence_number":1}\n\n'
        b'data: {"type":"response.output_item.added","sequence_number":2}\n\n'
        b"event: response.failed\ndata: "
        + json.dumps(
            {
                "type": "response.failed",
                "response": {
                    "error": {
                        "type": "service_unavailable_error",
                        "code": "server_is_overloaded",
                        "message": (
                            "Our servers are currently overloaded. "
                            "Please try again later."
                        ),
                        "headers": {
                            "retry-after": "317",
                            "retry-after-ms": "317000",
                        },
                    }
                },
                "sequence_number": 3,
            },
            separators=(",", ":"),
        ).encode()
        + b"\n\n"
    )


def _failed_event_error(stream: bytes) -> dict[str, Any]:
    payload = next(
        json.loads(line.removeprefix(b"data: "))
        for line in stream.splitlines()
        if line.startswith(b"data: ") and b'"type":"response.failed"' in line
    )
    return cast(dict[str, Any], payload["response"]["error"])


def test_codex_overload_refusal_in_responses_stream_names_its_retry_deadline() -> None:
    """End-to-end replay of 2026-11-27 10:30:39-10:30:51Z on chatgpt-oauth.

    One background `gpt-6-luna` turn is refused upstream with the in-stream
    overload verdict, which parks that model alone. The refusal the next
    `gpt-6-luna` request then receives is written into an already-committed
    200 stream, so its retry deadline can only travel inside the event. The
    Codex client reads that deadline from `error.headers["retry-after"]` and
    from nowhere else (codex-rs `sse/responses_error.rs`); the bare
    `retry_after` leaf alone was invisible to it, so the client fell back to
    its short local backoff, spent both stream retries against the closed
    window within two seconds and reported a dead turn. The deadline must be
    present in the header map the client reads, and a lane that is not
    Antigravity must not introduce itself as Antigravity.
    """

    class OverloadedUpstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            overloaded = json.loads(raw).get("model") == "gpt-6-luna"
            body = (
                _codex_overload_stream()
                if overloaded
                else (
                    b'data: {"type":"response.output_text.delta","delta":"ok"}\n\n'
                    b'data: {"type":"response.completed","response":{"status":"completed"}}'
                    b"\n\n"
                )
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    upstream, upstream_thread = _serve_local(OverloadedUpstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_address[1]
    next(item for item in loaded["lanes"] if item["name"] == "chatgpt-oauth")[
        "queue_timeout_seconds"
    ] = 2
    proxy = AdmissionProxy(loaded)
    admission = AdmissionServer(("127.0.0.1", 0), proxy)
    admission_thread = server_thread(admission)
    admission_thread.start()

    def call(
        model: str, path: str = "/v1/responses", **fields: Any
    ) -> tuple[int, bytes]:
        client = http.client.HTTPConnection(
            "127.0.0.1", admission.server_address[1], timeout=10
        )
        try:
            body = json.dumps({"model": model, "stream": True, **fields})
            client.request(
                "POST",
                path,
                body=body.encode(),
                headers={"Content-Type": "application/json"},
            )
            response = client.getresponse()
            return response.status, response.read()
        finally:
            client.close()

    def settled() -> dict[str, Any]:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = proxy.lanes["chatgpt-oauth"].snapshot()
            if state["inflight"] == 0 and state["cooldown_scope"] == "model":
                return cast(dict[str, Any], state)
            time.sleep(0.02)
        return cast(dict[str, Any], proxy.lanes["chatgpt-oauth"].snapshot())

    try:
        status, stream = call("gpt-6-luna", input="hello")
        assert status == 200
        assert b'"code":"server_is_overloaded"' in stream
        relayed = _failed_event_error(stream)
        # The upstream verdict is relayed untouched, hint included.
        assert relayed["headers"]["retry-after"] == "317"
        state = settled()
        assert state["cooldown_remaining"] == 0, state
        assert state["cooldown_scope"] == "model", state
        assert 300 < state["model_cooldowns"]["gpt-6-luna"] <= 317, state

        status, stream = call("gpt-6-luna")
        assert status == 200
        assert b"server_is_overloaded" not in stream
        error = _failed_event_error(stream)
        assert error["code"] == "model_cooldown"
        assert error["type"] == "server_error"
        assert 300 <= error["retry_after"] <= 317
        # The one shape the Codex client parses, holding the same deadline.
        assert error["headers"] == {"retry-after": str(error["retry_after"])}
        assert error["message"] == (
            "Shared upstream lane chatgpt-oauth model gpt-6-luna is cooling down; "
            f"retry after {error['retry_after']}s. Sibling models on the lane "
            "remain available."
        )

        # The sibling model is served untouched: the parked model did not
        # take the user's turn down with it.
        status, stream = call("gpt-6.1-sol", input="hello")
        assert status == 200
        assert b'"type":"response.completed"' in stream
        assert b"response.failed" not in stream

        # Only the Responses route carries the nested header map; the chat
        # shape is unchanged apart from the corrected lane name.
        status, stream = call(
            "gpt-6-luna",
            "/v1/chat/completions",
            messages=[{"role": "user", "content": "hello"}],
        )
        assert status == 200
        assert stream.endswith(b"data: [DONE]\n\n")
        chat_error = json.loads(
            next(
                line.removeprefix(b"data: ")
                for line in stream.splitlines()
                if line.startswith(b"data: ") and line != b"data: [DONE]"
            )
        )["error"]
        assert "headers" not in chat_error
        assert chat_error["code"] == "model_cooldown"
        assert chat_error["message"].startswith(
            "Shared upstream lane chatgpt-oauth model gpt-6-luna is cooling down"
        )
    finally:
        admission.shutdown()
        upstream.shutdown()
        admission.server_close()
        upstream.server_close()
        admission_thread.join(timeout=2)
        upstream_thread.join(timeout=2)


def test_upstream_sees_one_content_length_matching_the_rewritten_body() -> None:
    """A client that spells the header `content-length` used to leave two
    disagreeing Content-Length headers on the upstream request: its own, for
    the body it sent, and this proxy's, for the body after identity
    neutralisation shortened it. Read by first match, the upstream then waited
    for bytes that never came (2026-11-27: codex-cli straight to admission;
    the nginx hop normalises the spelling and had been hiding it)."""

    body = json.dumps(
        {
            "model": "gemini-3.8-flash-high",
            "input": [
                {
                    "role": "developer",
                    "content": "You are Codex, a coding agent based on GPT-5.",
                }
            ],
        }
    ).encode()
    rewritten, _ = cast(Any, MODULE["neutralize_agent_identity_text"])(
        "/v1/responses", body, "antigravity-oauth"
    )
    assert len(rewritten) < len(body), "fixture must change the body length"

    seen: dict[str, Any] = {}

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            seen["lengths"] = self.headers.get_all("Content-Length")
            seen["received"] = len(self.rfile.read(int(self.headers["Content-Length"])))
            payload = b'{"output_text":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    upstream, worker = _serve_local(Upstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = AdmissionProxy(loaded)
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        # http.client keeps the caller's lowercase spelling as sent.
        client.request(
            "POST",
            "/v1/responses",
            body=body,
            headers={"content-length": str(len(body))},
        )
        response = client.getresponse()
        assert response.status == 200
        assert response.read() == b'{"output_text":"ok"}'
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)
    assert seen["lengths"] == [str(len(rewritten))], seen
    assert seen["received"] == len(rewritten), seen


def test_streamed_transport_failure_keeps_the_quick_retry_shape() -> None:
    """The 60s attached to a transport failure is a local heuristic, not a
    deadline the lane holds: CPA may be back within a second, so the client
    must keep its quick local backoff instead of sleeping out a full minute."""

    unavailable = socket.socket()
    loaded = config()
    try:
        unavailable.bind(("127.0.0.1", 0))
        loaded["upstream_port"] = unavailable.getsockname()[1]
    finally:
        unavailable.close()
    next(item for item in loaded["lanes"] if item["name"] == "chatgpt-oauth")[
        "queue_timeout_seconds"
    ] = 1
    proxy = AdmissionProxy(loaded)
    admission = AdmissionServer(("127.0.0.1", 0), proxy)
    admission_thread = server_thread(admission)
    admission_thread.start()
    try:
        client = http.client.HTTPConnection(
            "127.0.0.1", admission.server_address[1], timeout=10
        )
        try:
            client.request(
                "POST",
                "/v1/responses",
                body=b'{"model":"gpt-6-luna","input":"hello","stream":true}',
                headers={"Content-Type": "application/json"},
            )
            response = client.getresponse()
            assert response.status == 200
            error = _failed_event_error(response.read())
        finally:
            client.close()
        assert error["code"] == "upstream_transport_error"
        assert error["retry_after"] == 60
        assert "headers" not in error
    finally:
        admission.shutdown()
        admission.server_close()
        admission_thread.join(timeout=2)


def test_long_quota_window_refusal_keeps_the_quick_retry_shape() -> None:
    """A cooldown is client advice only while it stays inside a wait a person
    will accept. A usage-limit reset names minutes to hours; handed to Codex
    as a deadline it would park the turn on "Reconnecting" for that whole span,
    where the official client reports the limit at once. Past the bound the
    refusal keeps the bare leaf, so the client fails fast and the user reads
    the window instead of waiting it out."""

    body = json.dumps(
        {
            "error": {
                "type": "usage_limit_reached",
                "message": "The usage limit has been reached",
                "plan_type": "plus",
                "resets_at": int(time.time()) + 3600,
            }
        }
    ).encode()

    class QuotaUpstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("Retry-After", "3600")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    upstream, upstream_thread = _serve_local(QuotaUpstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_address[1]
    next(item for item in loaded["lanes"] if item["name"] == "chatgpt-oauth")[
        "queue_timeout_seconds"
    ] = 1
    proxy = AdmissionProxy(loaded)
    admission = AdmissionServer(("127.0.0.1", 0), proxy)
    admission_thread = server_thread(admission)
    admission_thread.start()

    def call() -> dict[str, Any]:
        client = http.client.HTTPConnection(
            "127.0.0.1", admission.server_address[1], timeout=10
        )
        try:
            client.request(
                "POST",
                "/v1/responses",
                body=b'{"model":"gpt-6.1-sol","input":"hello","stream":true}',
                headers={"Content-Type": "application/json"},
            )
            response = client.getresponse()
            assert response.status == 200
            return _failed_event_error(response.read())
        finally:
            client.close()

    try:
        # The upstream verdict itself: relayed as a capacity failure, but not
        # a window this proxy refuses on, so no client deadline.
        assert call()["code"] == "capacity"
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = proxy.lanes["chatgpt-oauth"].snapshot()
            if state["inflight"] == 0 and state["cooldown_active"]:
                break
            time.sleep(0.02)
        assert state["cooldown_scope"] == "lane", state
        assert state["cooldown_remaining"] > 3500, state

        error = call()
        assert error["code"] == "cooldown"
        assert 3500 < error["retry_after"] <= 3600
        assert "headers" not in error
        assert "is cooling down or busy" in error["message"]
    finally:
        admission.shutdown()
        upstream.shutdown()
        admission.server_close()
        upstream.server_close()
        admission_thread.join(timeout=2)
        upstream_thread.join(timeout=2)


def test_non_200_codex_overload_in_responses_stream_names_its_retry_deadline() -> None:
    """An early-stream HTTP 502 server_is_overloaded refusal with a bounded
    nested retry-after (observed 2026-12-06 on gpt-6.2-sol: 367s/321s) arms
    a model cooldown on release, so the synthesized response.failed event must
    already carry error.headers["retry-after"] on the first failure instead of
    forcing Codex to burn a short-backoff reconnect into model_cooldown."""

    overload_body = json.dumps(
        {
            "error": {
                "type": "service_unavailable_error",
                "code": "server_is_overloaded",
                "message": "Our servers are currently overloaded.",
                "headers": {"retry-after": "321"},
            }
        },
        separators=(",", ":"),
    ).encode()
    non_capacity_body = b'{"error":{"type":"server_error","message":"boom"}}'

    class Non200CodexUpstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            body = self.rfile.read(int(self.headers["Content-Length"]))
            payload = json.loads(body)
            model = payload.get("model")
            if model == "gpt-6.2-sol":
                self.send_response(502)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(overload_body)))
                self.end_headers()
                self.wfile.write(overload_body)
            else:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(non_capacity_body)))
                self.end_headers()
                self.wfile.write(non_capacity_body)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    upstream, upstream_thread = _serve_local(Non200CodexUpstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_address[1]
    next(item for item in loaded["lanes"] if item["name"] == "chatgpt-oauth")[
        "queue_timeout_seconds"
    ] = 1
    proxy = AdmissionProxy(loaded)
    admission = AdmissionServer(("127.0.0.1", 0), proxy)
    admission_thread = server_thread(admission)
    admission_thread.start()

    def call(model: str) -> dict[str, Any]:
        client = http.client.HTTPConnection(
            "127.0.0.1", admission.server_address[1], timeout=10
        )
        try:
            client.request(
                "POST",
                "/v1/responses",
                body=json.dumps(
                    {"model": model, "input": "hello", "stream": True}
                ).encode(),
                headers={"Content-Type": "application/json"},
            )
            response = client.getresponse()
            assert response.status == 200
            return _failed_event_error(response.read())
        finally:
            client.close()

    try:
        first = call("gpt-6.2-sol")
        assert first["code"] == "capacity"
        assert first["retry_after"] == 321
        assert first["headers"] == {"retry-after": "321"}
        assert "gpt-6.2-sol overload (HTTP 502)" in first["message"]
        assert "321s" in first["message"]

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = proxy.lanes["chatgpt-oauth"].snapshot()
            if state["inflight"] == 0 and state["model_cooldowns"].get("gpt-6.2-sol"):
                break
            time.sleep(0.02)
        assert state["cooldown_scope"] == "model", state
        assert 300 < state["model_cooldowns"]["gpt-6.2-sol"] <= 321, state

        # Non-capacity upstream 500 on a healthy sibling still withholds headers.
        sibling = call("gpt-6.1-sol")
        assert sibling["code"] == "upstream_error"
        assert "headers" not in sibling
    finally:
        admission.shutdown()
        upstream.shutdown()
        admission.server_close()
        upstream.server_close()
        admission_thread.join(timeout=2)
        upstream_thread.join(timeout=2)


@pytest.mark.parametrize("status", [200, 429, 500])
@pytest.mark.parametrize("code", [6003, 6004])
def test_workbuddy_quoted_business_limit_scope(status: int, code: int) -> None:
    inner = json.dumps({"code": code, "msg": "frequency limited"})
    body = json.dumps(
        {
            "error": {
                "code": "rate_limit_exceeded",
                "type": "rate_limit_error",
                "message": f"upstream 429: {inner}",
            }
        }
    ).encode()
    expected = "model" if code == 6004 else "lane"
    assert (
        capacity_scope(status, body, None, lane(config(), "workbuddy-oauth"))
        == expected
    )
    # The frequency family cools transiently regardless of scope; only the
    # capacity scope (model vs lane breaker) distinguishes the codes.
    assert MODULE["oauth_risk_signal"]("workbuddy-oauth", status, body) == (None, None)
    probe = StreamErrorProbe(4096, lane(config(), "workbuddy-oauth"), status)
    probe.feed(b"data: " + body + b"\n\n")
    assert probe.has_error and probe.scope == expected and probe.hold_reason is None


@pytest.mark.parametrize(
    ("other", "expected_hold"),
    # 2026-11-14: a 403/401 code whose type is the rate-limit family no
    # longer escalates to a durable hold -- only authentication_error or
    # account-state markers are account evidence. The lane still breaks via
    # the capacity_scope assertion above.
    [(6003, None), (11140, "account_restricted"), (403, None)],
)
def test_workbuddy_mixed_6004_does_not_narrow_account_signal(
    other: int, expected_hold: str | None
) -> None:
    body = json.dumps(
        {
            "error": {
                "code": other,
                "type": "rate_limit_error",
                "message": 'upstream 429: {"code":6004,"msg":"frequency limited"}',
            }
        }
    ).encode()
    assert capacity_scope(429, body, None, lane(config(), "workbuddy-oauth")) == "lane"
    # The quoted model-scoped 6004 must not narrow an account-level signal,
    # and the 6003 frequency family stays transient (capacity_scope above
    # still breaks the whole lane).
    assert MODULE["oauth_risk_signal"]("workbuddy-oauth", 429, body) == (
        expected_hold,
        None,
    )


def test_workbuddy_generic_rate_limit_family_never_latches_operator_hold(
    tmp_path: Path,
) -> None:
    """2026-11-07 bwg incident pin: one upstream 429 blip (no business code,
    no Retry-After) between healthy 200s latched retry_window_review_required
    and gated every lane model behind operator_review_required while a direct
    upstream single-shot probe succeeded minutes later. The frequency family
    must cool through the ladder without a hold, and the 6008 daily-allowance
    refusal rides the same ladder since 2026-11-14: the UTC+8 allowance
    self-heals at the day boundary, so a durable hold here manufactured the
    false "all 14 credentials dead, purchase add-on" verdict (falsified by a
    CN-credential 200 minutes after the boundary, zero account actions)."""
    signal = MODULE["oauth_risk_signal"]
    assert signal("workbuddy-oauth", 429, b'{"code":429,"msg":"rate limited"}') == (
        None,
        None,
    )
    path = risk_state_path(tmp_path)
    state = LaneState(lane(claude_lane_config(), "workbuddy-oauth"), path)
    state.record_risk(None, 900)
    restored = LaneState(lane(claude_lane_config(), "workbuddy-oauth"), path)
    snapshot = restored.snapshot()
    assert snapshot["hold_reason"] is None
    assert snapshot["cooldown_active"] is True
    # The 6008 never-latch invariant is pinned with three body shapes in
    # test_cpa_admission_credits.py; no duplicate here.


def test_workbuddy_and_chatgpt_bare_auth_status_never_latches_hold() -> None:
    """2026-11-14 pin: a bare 401/403 -- including a JSON body without
    structured account evidence -- must not latch a durable operator hold.
    The 2026-11-11 overnight latch was a fallback leg's JSON 403; a genuinely
    revoked credential re-triggers with authentication_error or account-state
    markers and latches then."""
    signal = MODULE["oauth_risk_signal"]
    assert signal("workbuddy-oauth", 403, b'{"error":{"type":"permission_error"}}') == (
        None,
        None,
    )
    assert signal("chatgpt-oauth", 401, b'{"error":{"code":401}}') == (None, None)
    # Structured account evidence still latches.
    assert signal(
        "workbuddy-oauth",
        403,
        b'{"error":{"type":"authentication_error","message":"bad token"}}',
    ) == ("authentication_required", None)
    assert signal(
        "chatgpt-oauth",
        403,
        b'{"error":{"message":"account has been suspended"}}',
    ) == ("account_restricted", None)


@pytest.mark.parametrize(
    "message",
    [
        # Rendered with the parsed reset time and no raw dump.
        "This model is under an upstream model-level rate limit (code 6004) "
        "— other models on the same credential are unaffected, "
        "resets at 2026-10-26 12:34:44 UTC+8 and recovers automatically",
        # Both deployed generations observed 2026-10-25 append a truncated
        # raw dump, so the brace-free guard previously missed this shape and
        # the failure fell through to lane-scoped markers.
        "This model is under an upstream model-level rate limit (code 6004) "
        "— other models on the same credential are unaffected, resets at "
        "2026-10-26 12:34:44 UTC+8, and recovers automatically. "
        '| raw: {"code":6004,"msg":"usage exceeds frequency limit, your usage '
        'will reset at 2026-10-26 12:34:44 UTC+8","reques',
        "Upstream model-level rate limit (code 6004) — only this model is throttled, "
        "other models on the same credential keep working, recovers automatically "
        'shortly; retry then. | raw: {"code":6004,"msg":"usage exceeds frequency '
        'limit, your usage will reset at 2026-10-26 12:16:03 UTC+8","reques',
        # Persisted-state rendering after a CPA restart (observed 2026-10-25):
        # the B opening with the A scope clause and the parsed reset time, and
        # no raw dump, so neither raw-prefix nor brace-free guards matched.
        "上游模型级频率限制（code 6004）——仅当前模型受限，同一凭证的其他模型不受影响，将于 "
        "2026-10-26 12:34:44 UTC+8 重置，到期自动恢复，无需更换凭证；上游建议期间切换其他模型继续使用。 // "
        "Upstream model-level rate limit (code 6004) — other models on the same "
        "credential are unaffected, resets at 2026-10-26 12:34:44 UTC+8 and recovers "
        "automatically; keep the credential; upstream suggests switching to another "
        "model meanwhile.",
    ],
)
def test_workbuddy_cached_plugin_model_limit_server_error(message: str) -> None:
    body = json.dumps(
        {
            "error": {
                "code": "internal_server_error",
                "type": "server_error",
                "message": message,
            }
        }
    ).encode()
    workbuddy = lane(config(), "workbuddy-oauth")
    assert capacity_scope(500, body, None, workbuddy) == "model"
    assert MODULE["oauth_risk_signal"]("workbuddy-oauth", 500, body) == (None, None)
    probe = StreamErrorProbe(4096, workbuddy, 500)
    probe.feed(b"data: " + body + b"\n\n")
    assert probe.has_error and probe.scope == "model" and probe.hold_reason is None
    # Ordinary generated content discussing this error is never a signal.
    prose = json.dumps({"choices": [{"delta": {"content": message}}]}).encode()
    assert capacity_scope(200, prose, None, workbuddy) is None


@pytest.mark.parametrize(
    "lane_name", ["chatgpt-oauth", "claude-oauth", "workbuddy-oauth"]
)
@pytest.mark.parametrize("code", [401, 403])
def test_embedded_auth_error_cannot_hide_behind_http_success(
    lane_name: str,
    code: int,
) -> None:
    payload = json.dumps({"error": {"code": code, "message": "denied"}}).encode()
    probe = StreamErrorProbe(4096, lane(claude_lane_config(), lane_name), 200)
    probe.feed(b"data: " + payload + b"\n\n")
    assert probe.has_error
    if lane_name == "claude-oauth":
        # The claude branch keeps the bare-status contract unchanged.
        assert probe.hold_reason == "authentication_required"
    else:
        # 2026-11-14: chatgpt/workbuddy no longer latch a durable hold from an
        # in-band 401/403 without typed account evidence. The error still
        # surfaces to the caller and a genuinely dead credential is cooled by
        # the CPA core's own credential layer; the durable hold here kept
        # manufacturing phantom operator reviews (2026-11-11 oc-fallback 403).
        assert probe.hold_reason is None
    prose = json.dumps({"choices": [{"delta": {"content": payload.decode()}}]}).encode()
    assert MODULE["oauth_risk_signal"](lane_name, 200, prose) == (None, None)


@pytest.mark.parametrize(
    "lane_name,model,state_arg,payload",
    [
        (
            "chatgpt-oauth",
            "gpt-6-luna",
            "chatgpt_state_path",
            # 2026-11-14: typed authentication evidence still latches before
            # EOF on these lanes; the bare in-band 403 shape no longer does.
            b'{"error":{"type":"authentication_error","code":403,"message":"denied"}}',
        ),
        (
            "claude-oauth",
            "claude-sonnet-5-5",
            "claude_state_path",
            b'{"error":{"details":{"error_code":"enforced_spend_limit_reached"}}}',
        ),
    ],
)
def test_json_risk_latches_before_response_eof(
    lane_name: str,
    model: str,
    state_arg: str,
    payload: bytes,
    tmp_path: Path,
) -> None:
    finish = threading.Event()

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload) + 1))
            self.end_headers()
            self.wfile.write(payload)
            self.wfile.flush()
            finish.wait(5)
            self.wfile.write(b" ")

        def log_message(self, *args: Any) -> None:
            pass

    path = risk_state_path(tmp_path)
    with _admission_stack(
        Upstream,
        config_loader=claude_lane_config,
        proxy_overrides={state_arg: path},
    ) as stack:
        proxy = stack["proxy"]
        client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=8)
        try:
            client.request("POST", "/v1/chat/completions", json.dumps({"model": model}))
            response = client.getresponse()
            assert response.status == 200
            deadline = time.monotonic() + 2
            while proxy.lanes[lane_name].snapshot()["hold_reason"] is None:
                assert time.monotonic() < deadline, (
                    "risk not latched before upstream EOF"
                )
                time.sleep(0.005)
            assert proxy.lanes[lane_name].snapshot()["inflight"] == 1
            assert json.loads(path.read_text())["hold_reason"] is not None
            finish.set()
            assert response.read() == payload + b" "
        finally:
            finish.set()
            client.close()


def test_workbuddy_json_frequency_family_persists_no_hold(tmp_path: Path) -> None:
    """2026-11-07: the 6003/429 frequency family rides the capacity ladder.

    The proxy path must persist no operator hold on disk while the ladder
    cooldown runs, so the lane self-recovers and only frequency evidence
    reaches the journal."""
    finish = threading.Event()

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            payload = b'{"code":6003,"msg":"frequency limited"}'
            self.send_header("Content-Length", str(len(payload) + 1))
            self.end_headers()
            self.wfile.write(payload)
            self.wfile.flush()
            finish.wait(5)
            self.wfile.write(b" ")

        def log_message(self, *args: Any) -> None:
            pass

    path = risk_state_path(tmp_path)
    with _admission_stack(
        Upstream,
        config_loader=claude_lane_config,
        proxy_overrides={"workbuddy_state_path": path},
    ) as stack:
        proxy = stack["proxy"]
        client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=8)
        try:
            client.request(
                "POST",
                "/v1/chat/completions",
                json.dumps({"model": "deepseek-v4.1-flash-wb"}),
            )
            response = client.getresponse()
            assert response.status == 200
            finish.set()
            assert response.read() == b'{"code":6003,"msg":"frequency limited"} '
            deadline = time.monotonic() + 2
            while not proxy.lanes["workbuddy-oauth"].snapshot()["cooldown_active"]:
                assert time.monotonic() < deadline, (
                    "ladder cooldown not armed after EOF"
                )
                time.sleep(0.005)
            lane_state = proxy.lanes["workbuddy-oauth"].snapshot()
            assert lane_state["hold_reason"] is None
            # 6003 is a credential/frequency signal. The CN/INTL split keeps
            # its lane-wide cooldown out of CN, while the model-specific
            # 6004 path still leaves the INTL sg bucket available.
            assert lane_state["cooldown_scope"] == "lane"
            assert 0 < lane_state["cooldown_remaining"] <= 300
            assert json.loads(path.read_text())["hold_reason"] is None
        finally:
            finish.set()
            client.close()


def test_workbuddy_6004_response_header_does_not_prearm_lane_cooldown(
    tmp_path: Path,
) -> None:
    """A model-only 6004 must not be promoted by its HTTP header.

    WorkBuddy can return 429 plus Retry-After and then identify only one model
    as rate-limited in the body. Header-side pre-arming made the lane look
    account-wide before the body could narrow the breaker, keeping healthy
    siblings and the OpenCode backup shut.
    """

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            payload = b'{"code":6004,"msg":"model frequency limited"}'
            self.send_response(429)
            self.send_header("Retry-After", "120")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: Any) -> None:
            pass

    upstream = _ephemeral_upstream(Upstream)
    loaded = claude_lane_config()
    loaded["upstream_port"] = upstream.server_port
    path = risk_state_path(tmp_path)
    proxy = AdmissionProxy(loaded, workbuddy_state_path=path)
    server = AdmissionServer(("127.0.0.1", 0), proxy)
    threads = [server_thread(s) for s in (upstream, server)]
    for thread in threads:
        thread.start()
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    try:
        client.request(
            "POST",
            "/v1/chat/completions",
            json.dumps({"model": "deepseek-v4.1-flash-wb"}),
        )
        response = client.getresponse()
        assert response.status == 429
        assert response.read() == b'{"code":6004,"msg":"model frequency limited"}'
        deadline = time.monotonic() + 2
        while not proxy.lanes["workbuddy-oauth"].snapshot()["model_cooldowns"]:
            assert time.monotonic() < deadline, "model cooldown was not armed"
            time.sleep(0.005)
        snapshot = proxy.lanes["workbuddy-oauth"].snapshot()
        assert snapshot["cooldown_active"] is False
        assert snapshot["cooldown_scope"] == "model"
        assert snapshot["model_cooldowns"]["deepseek-v4.1-flash-wb"] > 0
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for thread in threads:
            thread.join(timeout=2)


@pytest.mark.parametrize(
    "lane_name", ["chatgpt-oauth", "claude-oauth", "workbuddy-oauth"]
)
@pytest.mark.parametrize(
    "error",
    [
        {"code": "insufficient_quota"},
        {"code": "billing_hard_limit_reached"},
        {
            "type": "rate_limit_error",
            "details": {"error_code": "enforced_spend_limit_reached"},
        },
    ],
)
def test_explicit_spend_denial_persists_without_automatic_recovery(
    lane_name: str,
    error: dict[str, Any],
    tmp_path: Path,
) -> None:
    payload = json.dumps({"error": error}).encode()
    hold, delay = MODULE["oauth_risk_signal"](lane_name, 200, payload, True)
    assert hold == "retry_window_review_required" and delay is None
    path = risk_state_path(tmp_path)
    state = LaneState(lane(claude_lane_config(), lane_name), path)
    lease = state.acquire()
    state.record_risk(hold, delay)
    state.release(lease, capacity_error=False, retry_after=None)
    restored = LaneState(lane(claude_lane_config(), lane_name), path)
    assert restored.snapshot()["hold_reason"] == hold
    assert not restored.acquire_after_reset(
        restored.snapshot()["failure_generation"]
    ).admitted
    prose = json.dumps(
        {"choices": [{"message": {"content": payload.decode()}}]}
    ).encode()
    assert MODULE["oauth_risk_signal"](lane_name, 200, prose) == (None, None)


@pytest.mark.parametrize(
    "lane_name,model,state_arg",
    [
        ("chatgpt-oauth", "gpt-6-luna", "chatgpt_state_path"),
        ("workbuddy-oauth", "deepseek-v4.1-flash-wb", "workbuddy_state_path"),
        ("claude-oauth", "claude-sonnet-5-5", "claude_state_path"),
        ("antigravity-oauth", "gemini-3.8-flash-high", "state_path"),
    ],
)
def test_invalid_gateway_key_cannot_latch_oauth_account(
    lane_name: str,
    model: str,
    state_arg: str,
    tmp_path: Path,
) -> None:
    payload = b'{"error":"Invalid API key"}'

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: Any) -> None:
            pass

    state_path = risk_state_path(tmp_path)
    with _admission_stack(
        Upstream,
        config_loader=claude_lane_config,
        proxy_overrides={state_arg: state_path},
    ) as stack:
        proxy = stack["proxy"]
        client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=8)
        try:
            for _ in range(2):
                client.request("POST", "/v1/responses", json.dumps({"model": model}))
                response = client.getresponse()
                assert response.status == 401 and response.read() == payload
                deadline = time.monotonic() + 2
                while proxy.lanes[lane_name].snapshot()["inflight"]:
                    assert time.monotonic() < deadline
                    time.sleep(0.005)
                assert proxy.lanes[lane_name].snapshot()["hold_reason"] is None
                assert json.loads(state_path.read_text())["hold_reason"] is None
        finally:
            client.close()


def test_accept_encoding_is_stripped_upstream_and_sse_relayed_identity(
    tmp_path: Path,
) -> None:
    """Regression (2026-11-04): forwarding the client's Accept-Encoding made
    CPA gzip SSE responses while the re-framed downstream headers dropped
    Content-Encoding, so compression-advertising clients (DSH/undici) received
    undetectable gzip bytes and every streaming protocol failed with
    "Stream ended without finish_reason"/"missing_terminal" while curl and
    codex passed. The gate strips the header before CPA and relays identity
    bytes end to end."""
    seen: dict[str, str] = {}
    upstream_body = b'data: {"delta":1}\n\n'

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            seen.update({key.lower(): value for key, value in self.headers.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(upstream_body)
            self.wfile.flush()

        def log_message(self, *args: Any) -> None:
            pass

    with _admission_stack(
        Upstream,
        config_loader=claude_lane_config,
        proxy_overrides={"claude_state_path": risk_state_path(tmp_path)},
    ) as stack:
        conn = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=3)
        try:
            conn.request(
                "POST",
                "/v1/messages",
                json.dumps({"model": "claude-sonnet-5-5", "input": "hello"}).encode(),
                headers={"Accept-Encoding": "gzip, deflate"},
            )
            response = conn.getresponse()
            assert response.status == 200
            content_type = response.getheader("Content-Type") or ""
            payload = response.read()
            conn.close()
            assert "accept-encoding" not in seen
            assert "text/event-stream" in content_type
            assert payload == upstream_body
        finally:
            conn.close()


def test_upstream_content_encoding_fails_closed_on_sse(tmp_path: Path) -> None:
    """Defense in depth (2026-11-04): the gate strips Accept-Encoding upstream,
    so an encoded SSE response can only mean an upstream or config regression.
    The re-framed downstream headers do not faithfully re-issue
    Content-Encoding on every path, so the gate must fail closed with a
    relayable terminal error instead of forwarding bytes the client cannot
    detect as gzip (the 2026-11-04 DSH full-protocol outage)."""
    terminal = threading.Event()

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Encoding", "gzip")
            self.end_headers()
            self.wfile.write(b"\x1f\x8b\x08fake-gzip-bytes")
            self.wfile.flush()
            terminal.wait(timeout=5)

        def log_message(self, *args: Any) -> None:
            pass

    with _admission_stack(
        Upstream,
        config_loader=claude_lane_config,
        proxy_overrides={"claude_state_path": risk_state_path(tmp_path)},
    ) as stack:
        proxy = stack["proxy"]
        conn = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=3)
        try:
            conn.request(
                "POST",
                "/v1/messages",
                json.dumps(
                    {"model": "claude-sonnet-5-5", "input": "hello", "stream": True}
                ).encode(),
            )
            response = conn.getresponse()
            assert response.status == 200
            payload = response.read()
            text = payload.decode("utf-8", errors="replace")
            assert b"\x1f\x8b" not in payload  # encoded body must never relay
            assert "upstream_content_encoding" in text
            # A Messages client needs a typed error event; the bare OpenAI-style
            # ``data: {"error": ...}`` frame (and its ``[DONE]`` sentinel) is a
            # protocol violation there. Terminal event, not a dangling stream.
            decoded = json.loads(text.split("data: ", 1)[1].split("\n", 1)[0])
            assert decoded["type"] == "error"
            assert decoded["error"]["code"] == "upstream_content_encoding"
            assert "event: error" in text
            assert "data: [DONE]" not in text
            assert proxy.lanes["claude-oauth"].snapshot()["hold_reason"] is None
        finally:
            terminal.set()
            conn.close()


def test_request_path_hold_is_attributable_from_the_log(
    tmp_path: Path, caplog: Any
) -> None:
    """An OAuth hold latched on the request path must say so.

    2026-11-08: release(hold_reason=...) assigned _manual_hold directly, so a 401
    that parked a lane produced no lane_hold_latched line. The lane then
    answered operator_review_required with nothing to investigate -- the
    classifier had to be re-derived from a response dump CPA may already have
    rotated away. Every durable hold now goes through _latch_hold.
    """

    path = risk_state_path(tmp_path)
    state = LaneState(lane(claude_lane_config(), "antigravity-oauth"), path)
    lease = state.acquire(None, model="gemini-3.8-flash-high")
    with caplog.at_level("WARNING"):
        state.release(
            lease,
            capacity_error=False,
            retry_after=None,
            successful=False,
            hold_reason="authentication_required",
        )
    assert state.snapshot()["hold_reason"] == "authentication_required"
    assert any(
        "lane_hold_latched" in record.message
        and "lane=antigravity-oauth" in record.message
        and "reason=authentication_required" in record.message
        and "source=response_signal" in record.message
        for record in caplog.records
    )


def test_antigravity_tos_revocation_is_account_restricted_not_expired_token() -> None:
    """The 2026-11-06/07 Antigravity wave answered 403 PERMISSION_DENIED with
    reason=TOS_VIOLATION and no suspension prose. Treating that as
    authentication_required made a terms revocation look like an expired token,
    which is a different operator response (re-login vs stop and appeal)."""

    signal = MODULE["oauth_risk_signal"]
    tos = json.dumps(
        {
            "error": {
                "code": 403,
                "message": "The caller does not have permission",
                "status": "PERMISSION_DENIED",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                        "reason": "TOS_VIOLATION",
                        "domain": "cloudcode-pa.googleapis.com",
                    }
                ],
            }
        }
    ).encode()
    assert signal("antigravity-oauth", 403, tos)[0] == "account_restricted"
    detail_only = json.dumps(
        {
            "error": {
                "code": 403,
                "message": "denied",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                        "reason": "TOS_VIOLATION",
                    }
                ],
            }
        }
    ).encode()
    assert signal("antigravity-oauth", 403, detail_only)[0] == "account_restricted"
    # A plain expired token must still read as authentication_required so the
    # stricter reason keeps meaning "stop and appeal", not "sign in again".
    expired = json.dumps(
        {
            "error": {
                "code": 401,
                "message": "Request had invalid authentication credentials.",
                "status": "UNAUTHENTICATED",
            }
        }
    ).encode()
    assert signal("antigravity-oauth", 401, expired)[0] == "authentication_required"


def test_completed_tool_turn_is_not_labelled_reasoning_only() -> None:
    """A Codex agentic turn ends with a function_call item and no visible text.

    The classifier reported reasoning_only, so /healthz and the audit could not
    tell an answer-less tool turn from a reasoning turn: 1444 of the last 24h
    chatgpt-oauth results carried that label before 2026-11-08.
    """

    tool_turn = {
        "status": "completed",
        "output": [
            {"type": "reasoning", "summary": [{"type": "summary_text", "text": "x"}]},
            {
                "type": "function_call",
                "name": "shell",
                "arguments": "{}",
                "call_id": "c1",
            },
        ],
    }
    assert completed_response_text_state(tool_turn) == "tool_call"
    # Visible text outranks the tool shape: a turn that both answered and
    # called a tool delivered an answer, and must not be reported as one.
    answered = {
        "status": "completed",
        "output": [
            {"type": "message", "content": [{"type": "output_text", "text": "done"}]},
            {"type": "function_call", "name": "shell", "arguments": "{}"},
        ],
    }
    assert completed_response_text_state(answered) == "text"
    probe = StreamErrorProbe(
        4096, lane(config(), "chatgpt-oauth"), path="/v1/responses"
    )
    probe.feed(
        b'data: {"type":"response.completed","response":{"status":"completed",'
        b'"output":[{"type":"function_call","name":"shell","arguments":"{}"}]}}\n\n'
    )
    probe.finish()
    assert probe.output_finish_reason == "tool_call"


def _run_stream_result(
    upstream_body: bytes, caplog: Any, tmp_path: Path
) -> dict[str, str]:
    """Drive one SSE request through admission and return its logged fields."""

    class SseUpstream(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            framed = b"%X\r\n" % len(upstream_body) + upstream_body + b"\r\n"
            self.wfile.write(framed)
            self.wfile.write(b"0\r\n\r\n")

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    upstream, upstream_thread = _serve_local(SseUpstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded, chatgpt_state_path=risk_state_path(tmp_path))
    admission = AdmissionServer(("127.0.0.1", 0), proxy)
    admission_thread = server_thread(admission)
    admission_thread.start()
    client = http.client.HTTPConnection(
        "127.0.0.1", admission.server_address[1], timeout=10
    )
    try:
        with caplog.at_level("INFO"):
            client.request(
                "POST",
                "/v1/responses",
                body=json.dumps(
                    {"model": "gpt-6-luna", "input": "hi", "stream": True}
                ).encode(),
                headers={"Content-Type": "application/json"},
            )
            response = client.getresponse()
            assert response.status == 200
            response.read()
        lines = [
            record.getMessage()
            for record in caplog.records
            if "upstream_result " in record.getMessage()
        ]
        assert len(lines) == 1, lines
        fields: dict[str, str] = {}
        for part in lines[0].split():
            key, separator, value = part.partition("=")
            if separator:
                fields[key] = value
        return fields
    finally:
        client.close()
        for service in (admission, upstream):
            service.shutdown()
            service.server_close()
        admission_thread.join(timeout=2)
        upstream_thread.join(timeout=2)


def test_absent_first_text_is_spelled_na_not_none(tmp_path: Path, caplog: Any) -> None:
    """One field, one spelling.

    A probe that measured no first text used to leave the literal string None in
    the journal, so 24h of production data carried 4123 first_text_ms=None and
    3757 first_text_ms=na for one state. Readers that only knew "na" still fell
    back to a failed parse, so nothing was lost -- but a grep for na=
    undercounted the unavailable set, which is the number that decides whether a
    latency reading is even usable.
    """

    fields = _run_stream_result(
        b'data: {"type":"response.created","response":{"status":"in_progress"}}\n\n'
        b'data: {"type":"response.completed","response":{"status":"completed",'
        b'"output":[{"type":"reasoning"}]}}\n\n',
        caplog,
        tmp_path,
    )
    assert fields["first_text_ms"] == "na"
    assert fields["sse_text_finish"] == "reasoning_only"


def test_tool_turn_logs_tool_call_finish(tmp_path: Path, caplog: Any) -> None:
    """An agentic turn is not an empty answer and must not read as one."""

    fields = _run_stream_result(
        b'data: {"type":"response.created","response":{"status":"in_progress"}}\n\n'
        b'data: {"type":"response.completed","response":{"status":"completed",'
        b'"output":[{"type":"function_call","name":"shell","arguments":"{}"}]}}\n\n',
        caplog,
        tmp_path,
    )
    assert fields["sse_text_finish"] == "tool_call"
    assert fields["first_text_ms"] == "na"


def test_unimplemented_files_probe_is_answered_locally() -> None:
    """A Files-API probe must not cost an error-dump slot.

    CPA never implements /v1/files, so the 404 it returns is generated before
    any provider call -- it carries no upstream evidence, yet it lands in the
    error-dump ring that only holds ``error-logs-max-files=5`` entries.
    Measured on bwg 2026-11-08: 570 probes in six hours rotated all five slots
    every 12-25 seconds, so a real failure dump survived under 90 seconds.
    Admission now answers the probe itself and never forwards it.
    """

    received: list[str] = []

    class RecordingUpstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            received.append(self.path)
            body = b'{"ok":true}'
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    upstream, upstream_thread = _serve_local(RecordingUpstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded)
    admission = AdmissionServer(("127.0.0.1", 0), proxy)
    admission_thread = server_thread(admission)
    admission_thread.start()
    client = http.client.HTTPConnection(
        "127.0.0.1", admission.server_address[1], timeout=10
    )
    try:
        for route in ("/v1/files", "/v1/files/abc123", "/v1/files/list"):
            client.request("POST", route, body=b'{"purpose":"user_data"}')
            response = client.getresponse()
            payload = json.loads(response.read())
            assert response.status == 404, route
            assert payload["error"]["code"] == "files_api_unsupported"
            assert (
                response.getheader("X-CPA-Admission-Reason") == "files_api_unsupported"
            )
        for route in ("/v1/cockpit", "/v1/cockpit/connection", "/v1/cockpit/status"):
            client.request("GET", route)
            response = client.getresponse()
            payload = json.loads(response.read())
            assert response.status == 404, route
            assert payload["error"]["code"] == "cockpit_api_unsupported"
            assert (
                response.getheader("X-CPA-Admission-Reason")
                == "cockpit_api_unsupported"
            )
        # Nothing reached the upstream, so nothing can reach the dump ring.
        assert received == []
        # Every other route still forwards, including a sibling under /v1.
        client.request("POST", "/v1/files-not-really", body=b'{"model":"gpt-6-luna"}')
        response = client.getresponse()
        response.read()
        assert received == ["/v1/files-not-really"]
    finally:
        client.close()
        for service in (admission, upstream):
            service.shutdown()
            service.server_close()
        admission_thread.join(timeout=2)
        upstream_thread.join(timeout=2)


def test_parsed_json_body_memoizes_one_body_per_thread() -> None:
    """The guard-chain parse memo must be transparent to every consumer.

    Same bytes return the identical object, a different body evicts the
    single-slot entry, and an unparseable body memoizes the sentinel so
    consumers keep their historical decode/JSON-error mapping without a
    second failing parse.
    """
    parsed = cast(Any, MODULE["parsed_json_body"])
    sentinel = cast(Any, MODULE["_PARSE_FAILED"])
    body = b'{"model":"gpt-6-luna","stream":true}'
    first = parsed(body)
    assert first == {"model": "gpt-6-luna", "stream": True}
    assert parsed(body) is first
    other = parsed(b'{"model":"glm-5.3"}')
    assert other == {"model": "glm-5.3"}
    assert parsed(body) == first
    bad = b'{"model":'
    assert parsed(bad) is sentinel
    assert parsed(bad) is sentinel
    assert parsed(body) == first
    cast(Any, MODULE["_body_parse_state"]).entry = None


def test_admitted_request_journals_lane_admit(caplog: Any) -> None:
    """Every admitted lease emits lane_admit for cpa_natural_traffic_audit.

    The audit pairs lane_admit with the request's probe/http lines to
    measure true admit peaks; without this journal line it can only derive
    admission times from SSE terminals, which undercounts on non-stream
    traffic (the dead-contract finding of 2026-11-10).
    """
    payload = b'{"id":"resp_1","status":"completed","output":[]}'

    class EchoUpstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: Any) -> None:
            pass

    upstream, worker = _serve_local(EchoUpstream)
    loaded = config()
    loaded["upstream_port"] = upstream.server_port
    proxy = AdmissionProxy(loaded)
    server, thread = _serve_local(cast(Any, MODULE["Handler"]))
    server.proxy = proxy
    client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    caplog.set_level(logging.INFO)
    try:
        client.request(
            "POST", "/v1/responses", b'{"model":"gpt-6-luna","stream":false}'
        )
        response = client.getresponse()
        assert response.status == 200
        response.read()
        assert "lane_admit lane=chatgpt-oauth model=gpt-6-luna" in caplog.text
        assert "waited_ms=" in caplog.text
    finally:
        client.close()
        for service in (server, upstream):
            service.shutdown()
            service.server_close()
        for running in (thread, worker):
            running.join(timeout=2)


def test_antigravity_repeat_reject_pause_semantics() -> None:
    record = MODULE["record_antigravity_repeat_reject_arm"]
    remaining = MODULE["antigravity_repeat_reject_remaining"]
    MODULE["reset_antigravity_repeat_reject_state"]()
    try:
        base = 1000.0
        record("case-1", "gemini-4-neon-xhigh", now=base)
        assert remaining("case-1", now=base + 30) is None
        record("case-1", "gemini-4-neon-xhigh", now=base + 30)
        armed = remaining("case-1", now=base + 31)
        assert armed is not None and 1700 <= armed <= 1800
        # Sibling request ids and header-less requests are never paused.
        assert remaining("case-2", now=base + 31) is None
        assert remaining(None, now=base + 31) is None
        assert remaining("-", now=base + 31) is None
        # Placeholder "-" from diagnostic_hash(None) must never pool unrelated
        # headerless requests into a shared pause bucket.
        record("-", "gemini-4-neon-xhigh", now=base)
        record("-", "gemini-4-neon-xhigh", now=base + 10)
        assert remaining("-", now=base + 21) is None
        # Headerless retries of the exact same rejected payload are paused via
        # the payload digest without affecting sibling bodies or explicit ids.
        same_body = b'{"model":"gemini-4-neon-xhigh","input":"stuck turn"}'
        other_body = b'{"model":"gemini-4-neon-xhigh","input":"fresh turn"}'
        record("-", "gemini-4-neon-xhigh", now=base, body=same_body)
        record(None, "gemini-4-neon-xhigh", now=base + 5, body=same_body)
        assert remaining("-", now=base + 11, body=same_body) is not None
        assert remaining(None, now=base + 11, body=same_body) is not None
        assert remaining("-", now=base + 11, body=other_body) is None
        assert remaining("explicit-id", now=base + 11, body=same_body) is None
        # The pause holds for its full window and expires on its own.
        assert remaining("case-1", now=base + 1829) == 1
        assert remaining("case-1", now=base + 1831) is None
        # Arming clears the counter, so a fresh resubmission loop re-escalates.
        record("case-1", "gemini-4-neon-xhigh", now=base + 1832)
        assert remaining("case-1", now=base + 1845) is None
        record("case-1", "gemini-4-neon-xhigh", now=base + 1850)
        assert remaining("case-1", now=base + 1851) is not None
        # Arms outside the counting window do not accumulate toward the limit.
        MODULE["reset_antigravity_repeat_reject_state"]()
        record("case-3", "gemini-4-neon-xhigh", now=base)
        record("case-3", "gemini-4-neon-xhigh", now=base + 1805)
        assert remaining("case-3", now=base + 1806) is None
    finally:
        MODULE["reset_antigravity_repeat_reject_state"]()


def test_antigravity_repeat_reject_pauses_unchanged_payload_before_upstream(
    tmp_path: Path,
) -> None:
    received: list[bytes] = []
    bare_429 = (
        b'{"error":{"code":429,"message":"Resource has been exhausted '
        b'(e.g. check quota).","status":"RESOURCE_EXHAUSTED"}}'
    )

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(bare_429)))
            self.end_headers()
            self.wfile.write(bare_429)

        def log_message(self, *args: Any) -> None:
            pass

    MODULE["reset_antigravity_repeat_reject_state"]()
    try:
        with _admission_stack(
            Upstream,
            lane_overrides={
                "queue_timeout_seconds": 0.01,
                # Shrink the model cooldown ladder so each test hop outlives the
                # window the bare 429 arms, mirroring the live resubmission
                # rhythm (upstream hit -> window -> expiry -> next hit).
                "cooldown_schedule_seconds": [1, 1, 1, 1, 1],
            },
            lane_name="antigravity-oauth",
            proxy_overrides={"state_path": risk_state_path(tmp_path)},
        ) as stack:
            proxy = stack["proxy"]
            client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=8)
            body = b'{"model":"gemini-3.8-flash-high","messages":[]}'

            def wait_lane_idle() -> None:
                deadline = time.monotonic() + 2
                while proxy.lanes["antigravity-oauth"].snapshot()["inflight"]:
                    assert time.monotonic() < deadline
                    time.sleep(0.005)

            try:
                for _ in range(2):
                    client.request(
                        "POST",
                        "/v1/messages",
                        body,
                        headers={"X-Client-Request-Id": "repeat-case-handler"},
                    )
                    response = client.getresponse()
                    assert response.status == 429
                    response.read()
                    wait_lane_idle()
                    time.sleep(1.1)
                assert len(received) == 2
                # The second upstream rejection armed the request-id pause; the
                # model window has expired, so the next unchanged retry must be
                # refused locally with the repeat-reject reason.
                client.request(
                    "POST",
                    "/v1/messages",
                    body,
                    headers={"X-Client-Request-Id": "repeat-case-handler"},
                )
                response = client.getresponse()
                assert response.status == 429
                assert (
                    response.getheader("X-CPA-Admission-Reason")
                    == "repeat_rejected_cooldown"
                )
                retry_after = response.getheader("Retry-After")
                assert retry_after is not None and int(retry_after) > 1700
                assert json.loads(response.read())["upstream_contacted"] is False
                assert len(received) == 2
                client.request(
                    "POST",
                    "/v1/messages",
                    body,
                    headers={"X-Client-Request-Id": "repeat-case-sibling"},
                )
                response = client.getresponse()
                assert response.status == 429
                assert (
                    response.getheader("X-CPA-Admission-Reason")
                    != "repeat_rejected_cooldown"
                )
                response.read()
                assert len(received) == 3
            finally:
                client.close()
    finally:
        MODULE["reset_antigravity_repeat_reject_state"]()


def test_antigravity_credential_switch_429_does_not_park_model_or_arm_repeat_reject(
    tmp_path: Path,
) -> None:
    calls = [0]
    switch_bodies = (
        b'{"error":{"code":"rate_limit_exceeded","message":"antigravity daily credential cap reached, 21955 seconds remaining","type":"rate_limit_error"}}',
        b'{"error":{"code":"rate_limit_exceeded","message":"auth in short cooldown, 17s remaining","type":"rate_limit_error"}}',
    )

    class Upstream(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            idx = calls[0]
            calls[0] += 1
            if idx < len(switch_bodies):
                payload = switch_bodies[idx]
                self.send_response(429)
                self.send_header("Content-Type", "application/json")
                self.send_header("Retry-After", "21955")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            else:
                ok = b'{"id":"msg_1","type":"message","content":[{"type":"text","text":"OK"}]}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(ok)))
                self.end_headers()
                self.wfile.write(ok)

        def log_message(self, *args: Any) -> None:
            pass

    MODULE["reset_antigravity_repeat_reject_state"]()
    try:
        with _admission_stack(
            Upstream,
            lane_overrides={
                "queue_timeout_seconds": 0.05,
                "cooldown_schedule_seconds": [60, 180, 600, 1800, 3600],
            },
            lane_name="antigravity-oauth",
            proxy_overrides={"state_path": risk_state_path(tmp_path)},
        ) as stack:
            proxy = stack["proxy"]
            client = http.client.HTTPConnection("127.0.0.1", stack["port"], timeout=8)
            body = b'{"model":"gemini-4-argon-high","messages":[]}'

            def wait_lane_idle() -> None:
                deadline = time.monotonic() + 2
                while proxy.lanes["antigravity-oauth"].snapshot()["inflight"]:
                    assert time.monotonic() < deadline
                    time.sleep(0.005)

            try:
                for _ in range(2):
                    client.request(
                        "POST",
                        "/v1/messages",
                        body,
                        headers={"X-Client-Request-Id": "switch-case-1"},
                    )
                    response = client.getresponse()
                    assert response.status == 429
                    response.read()
                    wait_lane_idle()
                    snap = proxy.lanes["antigravity-oauth"].snapshot()
                    assert snap["model_cooldowns"] == {}
                    assert snap["cooldown_active"] is False

                # Next retry immediately reaches CPA (sibling credential) without
                # being blocked by a 600s model_cooldown.
                client.request(
                    "POST",
                    "/v1/messages",
                    body,
                    headers={"X-Client-Request-Id": "switch-case-1"},
                )
                response = client.getresponse()
                assert response.status == 200
                response.read()
                assert calls[0] == 3

                # Early-stream SSE path also reports the 1s credential-switch hint
                # without arming a model cooldown.
                calls[0] = 0
                client.request(
                    "POST",
                    "/v1/responses",
                    b'{"model":"gemini-4-argon-high","input":[],"stream":true}',
                    headers={"X-Client-Request-Id": "switch-case-stream"},
                )
                response = client.getresponse()
                assert response.status == 200
                sse_payload = response.read().decode("utf-8")
                wait_lane_idle()
                assert "Antigravity credential rotated locally" in sse_payload
                assert '"retry_after":1' in sse_payload
                assert (
                    proxy.lanes["antigravity-oauth"].snapshot()["model_cooldowns"] == {}
                )
            finally:
                client.close()
    finally:
        MODULE["reset_antigravity_repeat_reject_state"]()


def test_chatgpt_oauth_reserves_slot_and_prioritizes_primary_models_over_auxiliary_luna() -> (
    None
):
    """Background gpt-6-luna title/suggestion bursts must not starve gpt-6.1-sol/gpt-6.2-sol."""
    loaded = dict(lane(config(), "chatgpt-oauth"))
    loaded["queue_timeout_seconds"] = 2
    state = LaneState(loaded)
    assert loaded["max_inflight"] == 2

    # First auxiliary gpt-6-luna takes slot 1.
    luna_1 = state.acquire(model="gpt-6-luna")
    assert luna_1.admitted
    assert state.inflight == 1

    # Second auxiliary gpt-6-luna queues so slot 2 remains available for a primary model.
    admitted_order: list[str] = []
    order_lock = threading.Lock()
    held_leases: dict[str, Any] = {}

    def worker(tag: str, model_name: str) -> None:
        lease = state.acquire(model=model_name)
        assert lease.admitted
        with order_lock:
            admitted_order.append(tag)
            held_leases[tag] = lease

    t_luna_2 = threading.Thread(target=worker, args=("luna_2", "gpt-6-luna"))
    t_luna_3 = threading.Thread(target=worker, args=("luna_3", "gpt-6-luna"))
    t_luna_2.start()
    deadline = time.monotonic() + 2
    while state.pending < 1 and time.monotonic() < deadline:
        time.sleep(0.005)
    t_luna_3.start()
    while state.pending < 2 and time.monotonic() < deadline:
        time.sleep(0.005)
    assert state.inflight == 1
    assert state.pending == 2

    # Primary gpt-6.2-sol arrives while 2 auxiliary luna requests are queued
    # and immediately claims the reserved 2nd slot without waiting behind luna_2/luna_3.
    sol_1 = state.acquire(model="gpt-6.2-sol")
    assert sol_1.admitted
    assert sol_1.waited_ms < 200
    assert state.inflight == 2
    assert state.pending == 2

    # Another primary gpt-6.1-sol arrives while both slots are full (1 luna + 1 sol);
    # it queues ahead of luna_2 and luna_3 so it is admitted first on the next release.
    t_sol_2 = threading.Thread(target=worker, args=("sol_2", "gpt-6.1-sol"))
    t_sol_2.start()
    while state.pending < 3 and time.monotonic() < deadline:
        time.sleep(0.005)
    assert state.pending == 3

    # Release sol_1 -> sol_2 must be admitted ahead of luna_2 and luna_3.
    state.release(sol_1, capacity_error=False, retry_after=None)
    t_sol_2.join(timeout=2)
    assert not t_sol_2.is_alive()
    assert admitted_order == ["sol_2"]

    # Release luna_1 -> luna_2 is now admitted (since no luna is in flight).
    state.release(luna_1, capacity_error=False, retry_after=None)
    t_luna_2.join(timeout=2)
    assert not t_luna_2.is_alive()
    assert admitted_order == ["sol_2", "luna_2"]

    # Release sol_2 and luna_2 -> luna_3 is admitted.
    state.release(held_leases["sol_2"], capacity_error=False, retry_after=None)
    state.release(held_leases["luna_2"], capacity_error=False, retry_after=None)
    t_luna_3.join(timeout=2)
    assert not t_luna_3.is_alive()
    assert admitted_order == ["sol_2", "luna_2", "luna_3"]
    state.release(held_leases["luna_3"], capacity_error=False, retry_after=None)
    assert state.inflight == 0
    assert state.pending == 0


def test_workbuddy_code_rebrand_and_cache_hit_telemetry_and_risk_reasons() -> None:
    """Cover Dec 2026 WorkBuddy Code rebrand, DeepSeek cache telemetry, and v8.1.29 TOS enums."""
    neutralize_sentences = cast(Any, MODULE["neutralize_agent_identity_sentences"])
    filter_headers = cast(Any, MODULE["filter_upstream_request_headers"])
    usage_numbers = cast(Any, MODULE["usage_numbers"])
    oauth_risk_signal = cast(Any, MODULE["oauth_risk_signal"])

    # 1. WorkBuddy Code / CodeBuddy Code 5.0 rebrand must not leave dangling " Code".
    assert (
        neutralize_sentences("You are WorkBuddy Code, an AI coding assistant.")
        == "You are a coding assistant, an AI coding assistant."
    )
    assert (
        neutralize_sentences("You are CodeBuddy Code, a coding agent.")
        == "You are a coding assistant, a coding agent."
    )

    # 2. Python stdlib urllib User-Agent (Cloudflare 1010 bot trigger) is stripped
    # on foreign lanes while official WorkBuddy UA is preserved on workbuddy-oauth.
    assert "User-Agent" not in filter_headers(
        {"User-Agent": "Python-urllib/3.12"},
        "workbuddy-oauth",
    )
    assert "User-Agent" not in filter_headers(
        {"User-Agent": "Python-urllib/3.12"},
        "zhipu-coding-plan",
    )
    assert (
        filter_headers(
            {"User-Agent": "WorkBuddyCode/5.0.0"},
            "workbuddy-oauth",
        )["User-Agent"]
        == "WorkBuddyCode/5.0.0"
    )

    # 3. DeepSeek / OpenAI-compat prompt_cache_hit_tokens is recorded without
    # double-counting cache_creation_tokens onto total prompt_tokens.
    assert usage_numbers(
        {
            "prompt_tokens": 1200,
            "completion_tokens": 50,
            "prompt_cache_hit_tokens": 900,
            "prompt_cache_miss_tokens": 300,
        }
    ) == (1200, 900, 50)
    assert usage_numbers(
        {
            "prompt_tokens": 1200,
            "completion_tokens": 50,
            "prompt_cache_hit_tokens": 900,
            "prompt_cache_miss_tokens": 300,
            "cache_creation_tokens": 300,
        }
    ) == (1200, 900, 50)
    assert usage_numbers(
        {
            "prompt_cache_hit_tokens": 800,
            "prompt_cache_miss_tokens": 200,
            "completion_tokens": 25,
        }
    ) == (1000, 800, 25)

    # 4. Antigravity v8.1.29 TOS ErrorInfo reason variants latch account_restricted
    # instead of downgrading to authentication_required.
    for reason in (
        "TOS_VIOLATION_CONTACT_SUPPORT",
        "WORKSPACE_TOS_VIOLATION_CONTACT_SUPPORT",
    ):
        agy_body = json.dumps(
            {
                "error": {
                    "code": 403,
                    "message": "The caller does not have permission",
                    "status": "PERMISSION_DENIED",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                            "reason": reason,
                        }
                    ],
                }
            }
        ).encode("utf-8")
        assert oauth_risk_signal("antigravity-oauth", 403, agy_body) == (
            "account_restricted",
            None,
        )

    # 5. CPA prose-wrapped JSON error on traework-oauth unwraps structured account restriction.
    trae_wrapped = (
        b'upstream 403: {"error":{"code":"account_suspended","message":"banned"}}'
    )
    assert oauth_risk_signal("traework-oauth", 403, trae_wrapped) == (
        "account_restricted",
        None,
    )


def test_deep_audit_20261218_header_cache_and_lane_preservation() -> None:
    filter_headers = cast(Any, MODULE["filter_upstream_request_headers"])
    collapse = cast(Any, MODULE["collapse_antigravity_retry_user_turns"])
    neutralize = cast(Any, MODULE["neutralize_agent_identity_text"])

    # 1. Managed lanes strip third-party client attribution headers; lane-less relay stays untouched.
    attribution_raw = {
        "Authorization": "Bearer sk-test",
        "X-Title": "OpenCode",
        "HTTP-Referer": "https://opencode.ai",
        "Referer": "https://cline.bot/",
        "Origin": "https://roocode.com",
    }
    for lane_name in (
        "chatgpt-oauth",
        "antigravity-oauth",
        "workbuddy-oauth",
        "traework-oauth",
        "zhipu-coding-plan",
    ):
        filtered = filter_headers(attribution_raw, lane_name)
        assert filtered == {"Authorization": "Bearer sk-test"}
    assert filter_headers(attribution_raw, None) == attribution_raw

    # 2. Managed blacklist lanes also strip HTTP library UAs (Cloudflare 1010 / bot risk).
    for ua in (
        "node-fetch/3.3.2",
        "Python/3.12 aiohttp/3.10.5",
        "okhttp/4.12.0",
        "Wget/1.21.4",
        "libcurl/8.7.1",
        "PowerShell/7.4.6",
    ):
        assert "User-Agent" not in filter_headers({"User-Agent": ua}, "workbuddy-oauth")
        assert "User-Agent" not in filter_headers(
            {"User-Agent": ua}, "zhipu-coding-plan"
        )

    # 3. collapse_antigravity_retry_user_turns only rewrites antigravity-oauth.
    retry_body = json.dumps(
        {
            "model": "gpt-6.2-sol",
            "input": [
                {"role": "user", "content": "initial task"},
                {"role": "user", "content": "继续"},
                {"role": "user", "content": "继续"},
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    for other_lane in (
        "chatgpt-oauth",
        "workbuddy-oauth",
        "traework-oauth",
        "zhipu-coding-plan",
        None,
    ):
        out, removed = collapse("/v1/responses", retry_body, other_lane)
        assert removed == 0
        assert out == retry_body

    # 4. chatgpt-oauth strips per-turn dynamic x-anthropic-billing-header without rewriting identity prose.
    codex_body = json.dumps(
        {
            "model": "gpt-6.2-sol",
            "input": [
                {
                    "role": "developer",
                    "content": (
                        "x-anthropic-billing-header: cc_version=2.1.351; cch=abc123;\n"
                        "<billing-header>  </billing-header>\n"
                        "You are Claude Code, Anthropic's official CLI for Claude."
                    ),
                },
                {
                    "role": "user",
                    "content": "x-anthropic-billing-header: cc_version=2.1.351; cch=abc123;\nkeep user literal",
                },
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    codex_out, codex_stats = neutralize("/v1/responses", codex_body, "chatgpt-oauth")
    codex_parsed = json.loads(codex_out)
    assert codex_stats == {"developer_parts": 1}
    assert "x-anthropic-billing-header" not in codex_parsed["input"][0]["content"]
    assert "<billing-header>" not in codex_parsed["input"][0]["content"]
    assert (
        "You are Claude Code, Anthropic's official CLI for Claude."
        in codex_parsed["input"][0]["content"]
    )
    assert codex_parsed["input"][1]["content"].startswith("x-anthropic-billing-header:")

    # 5. workbuddy-oauth preserves native WorkBuddy/CodeBuddy self-intro while foreign lanes rewrite it.
    wb_body = json.dumps(
        {
            "model": "deepseek-v4.1-flash-wb",
            "messages": [
                {
                    "role": "system",
                    "content": "You are WorkBuddy Code, an AI coding assistant.",
                }
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    wb_out, wb_stats = neutralize("/v1/chat/completions", wb_body, "workbuddy-oauth")
    assert wb_stats == {}
    assert wb_out == wb_body

    trae_out, trae_stats = neutralize("/v1/chat/completions", wb_body, "traework-oauth")
    assert trae_stats == {"system_parts": 1}
    assert (
        json.loads(trae_out)["messages"][0]["content"]
        == "You are a coding assistant, an AI coding assistant."
    )

    # 6. Short Antigravity self-intro variants (without the Deepmind tail) are
    # neutralized consistently with the independent payload leak auditor, while
    # antigravity-oauth keeps its native self-intro verbatim.
    ag_short_body = json.dumps(
        {
            "model": "deepseek-v4.1-flash-wb",
            "messages": [
                {
                    "role": "system",
                    "content": "You are Antigravity, a powerful agentic AI coding assistant.",
                }
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    for non_ag_lane in ("workbuddy-oauth", "traework-oauth", "zhipu-coding-plan"):
        ag_cleaned, ag_stats = neutralize(
            "/v1/chat/completions", ag_short_body, non_ag_lane
        )
        assert ag_stats == {"system_parts": 1}
        assert (
            json.loads(ag_cleaned)["messages"][0]["content"]
            == "You are a coding assistant."
        )
    ag_native_out, ag_native_stats = neutralize(
        "/v1/chat/completions", ag_short_body, "antigravity-oauth"
    )
    assert ag_native_stats == {}
    assert ag_native_out == ag_short_body

    # 7. Extended third-party agent UAs are stripped on blacklist-governed lanes.
    for extra_ua in ("OpenClaw/2.4.0", "Cherry-Studio/1.5.0", "hermes-agent/0.9.1"):
        assert "User-Agent" not in filter_headers(
            {"User-Agent": extra_ua}, "workbuddy-oauth"
        )
        assert "User-Agent" not in filter_headers(
            {"User-Agent": extra_ua}, "zhipu-coding-plan"
        )


def test_request_guard_broker_acquire_does_not_self_deadlock_when_socket_is_none(
    tmp_path: Path,
) -> None:
    broker_cls = MODULE["RequestGuardBroker"]
    broker = broker_cls(tmp_path / "requests.lock")
    # Without reviewed launcher context, acquire() must return None cleanly
    # (setting ENOENT) rather than deadlocking by re-acquiring its own Lock.
    result: list[Any] = []
    done = threading.Event()

    def run_acquire() -> None:
        result.append(broker.acquire())
        done.set()

    worker = threading.Thread(target=run_acquire, daemon=True)
    worker.start()
    assert done.wait(timeout=3.0), "RequestGuardBroker.acquire() deadlocked"
    assert result == [None]
    assert broker.last_error == errno.ENOENT


def test_chat_completions_sse_captures_final_empty_delta_finish_reason() -> None:
    probe_cls = MODULE["StreamErrorProbe"]
    cfg = config()
    # Real OpenAI/GLM/WorkBuddy/Trae SSE streams deliver text chunks first and
    # emit finish_reason on a trailing empty-delta chunk.
    for finish_reason in ("stop", "length", "content_filter"):
        probe = probe_cls(
            4096, lane(cfg, "zhipu-coding-plan"), path="/v1/chat/completions"
        )
        probe.feed(
            b'data: {"choices":[{"delta":{"content":"hello"},"finish_reason":null}]}\n\n'
        )
        probe.feed(
            f'data: {{"choices":[{{"delta":{{}},"finish_reason":"{finish_reason}"}}]}}\n\n'.encode()
        )
        probe.feed(b"data: [DONE]\n\n")
        probe.finish()
        assert probe.output_finish_reason == finish_reason

    # Pure tool-call stream emits finish_reason=tool_calls without visible text.
    tool_probe = probe_cls(
        4096, lane(cfg, "zhipu-coding-plan"), path="/v1/chat/completions"
    )
    tool_probe.feed(
        b'data: {"choices":[{"delta":{"tool_calls":[{"id":"c1"}]},"finish_reason":null}]}\n\n'
    )
    tool_probe.feed(
        b'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}\n\n'
    )
    tool_probe.feed(b"data: [DONE]\n\n")
    tool_probe.finish()
    assert tool_probe.output_finish_reason == "tool_calls"


def test_deep_audit_protocol_envelopes_headers_and_passthrough_billing_strip() -> None:
    capacity_scope = MODULE["capacity_scope"]
    oauth_risk_signal = MODULE["oauth_risk_signal"]
    antigravity_risk_signal = MODULE["antigravity_risk_signal"]
    filter_headers = MODULE["filter_upstream_request_headers"]
    neutralize = MODULE["neutralize_agent_identity_text"]
    cfg = config()

    # 1. Bare Trae JSON 4011/9074 and WorkBuddy 6008/14003 route to lane capacity.
    trae_lane = lane(cfg, "traework-oauth")
    wb_lane = lane(cfg, "workbuddy-oauth")
    assert capacity_scope(200, b'{"code":4011,"msg":"busy"}', None, trae_lane) == "lane"
    assert (
        capacity_scope(200, b'{"code":9074,"message":"overloaded"}', None, trae_lane)
        == "lane"
    )
    assert (
        capacity_scope(200, b'{"code":6008,"msg":"Credits exhausted."}', None, wb_lane)
        == "lane"
    )
    assert (
        capacity_scope(200, b'{"code":14003,"msg":"too fast"}', None, wb_lane) == "lane"
    )

    # 2. ChatGPT top-level {"detail": ...} restriction is detected.
    assert oauth_risk_signal(
        "chatgpt-oauth",
        403,
        b'{"detail":{"code":"account_deactivated","message":"Account deactivated"}}',
    ) == ("account_restricted", None)

    # 3. Antigravity prose-wrapped upstream 403 and location refusals are caught.
    wrapped_tos = (
        b'upstream 403: {"error":{"code":403,"status":"PERMISSION_DENIED",'
        b'"details":[{"@type":"type.googleapis.com/google.rpc.ErrorInfo",'
        b'"reason":"TOS_VIOLATION"}]}}'
    )
    assert antigravity_risk_signal(502, wrapped_tos) == ("account_restricted", None)
    location_body = (
        b'{"error":{"code":400,"status":"FAILED_PRECONDITION",'
        b'"details":[{"@type":"type.googleapis.com/google.rpc.ErrorInfo",'
        b'"reason":"UNSUPPORTED_LOCATION"}]}}'
    )
    assert antigravity_risk_signal(400, location_body) == (
        "authentication_required",
        None,
    )

    # 4. CDN/proxy, Client Hint/Fetch Metadata, cockpit instance headers and
    # lane-less undici UA are stripped.
    cleaned_headers = filter_headers(
        {
            "CF-Connecting-IP": "1.2.3.4",
            "Sec-CH-UA": '"Chromium";v="130"',
            "Sec-Fetch-Site": "same-origin",
            "X-Cockpit-Instance-Id": "inst-123",
            "User-Agent": "undici",
            "Authorization": "Bearer ok",
        },
        None,
    )
    assert set(cleaned_headers) == {"Authorization"}

    # 5. Lane-less passthrough strips per-turn dynamic billing header in
    # system/developer roles for prompt-cache stability while keeping identity
    # prose and untouched whitespace parts intact.
    passthrough_body = json.dumps(
        {
            "model": "gpt-6.2-astra",
            "input": [
                {
                    "role": "developer",
                    "content": [
                        {
                            "type": "input_text",
                            "text": (
                                "x-anthropic-billing-header: cc_version=2.1.354; cch=abc;\n"
                                "<billing-header> </billing-header>\n"
                                "You are Claude Code, Anthropic's official CLI for Claude."
                            ),
                        },
                        {"type": "input_text", "text": "   "},
                    ],
                },
                {
                    "role": "user",
                    "content": "x-anthropic-billing-header: keep-in-user",
                },
            ],
        }
    ).encode("utf-8")
    out_bytes, stats = neutralize("/v1/responses", passthrough_body, None)
    parsed = json.loads(out_bytes)
    assert stats == {"developer_parts": 1}
    assert "x-anthropic-billing-header" not in parsed["input"][0]["content"][0]["text"]
    assert "You are Claude Code" in parsed["input"][0]["content"][0]["text"]
    assert parsed["input"][0]["content"][1]["text"] == "   "
    assert parsed["input"][1]["content"] == "x-anthropic-billing-header: keep-in-user"


def test_deep_audit_r3_workbuddy_11140_antigravity_prose_and_native_gemini() -> None:
    oauth_risk_signal = MODULE["oauth_risk_signal"]
    antigravity_risk_signal = MODULE["antigravity_risk_signal"]
    antigravity_envelope = MODULE["antigravity_envelope"]
    antigravity_envelope_scope = MODULE["antigravity_envelope_scope"]
    capacity_scope = MODULE["capacity_scope"]
    filter_headers = MODULE["filter_upstream_request_headers"]
    neutralize = MODULE["neutralize_agent_identity_text"]
    ag_config = lane(config(), "antigravity-oauth")

    # 1. Wrapped WorkBuddy 11140 must latch durable account_restricted.
    wb_wrapped_11140 = json.dumps(
        {
            "error": {
                "type": "server_error",
                "code": "internal_server_error",
                "message": 'upstream 403: {"code":11140,"msg":"request illegal"}',
            }
        }
    ).encode("utf-8")
    assert oauth_risk_signal("workbuddy-oauth", 403, wb_wrapped_11140) == (
        "account_restricted",
        None,
    )

    # 2. Non-streaming HTTP 200 answer merely mentioning RESOURCE_EXHAUSTED
    # must NOT trip the Antigravity capacity breaker, whereas HTTP 200 error
    # envelopes and non-2xx wrappers still must.
    normal_200 = json.dumps(
        {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "gRPC returns RESOURCE_EXHAUSTED when rate-limited.",
                    }
                }
            ]
        }
    ).encode("utf-8")
    assert capacity_scope(200, normal_200, None, ag_config) is None
    error_200 = json.dumps(
        {
            "error": {
                "code": 429,
                "status": "RESOURCE_EXHAUSTED",
                "message": "quota hit",
            }
        }
    ).encode("utf-8")
    assert capacity_scope(200, error_200, None, ag_config) == "lane"
    assert (
        capacity_scope(429, b"upstream 429: RESOURCE_EXHAUSTED", None, ag_config)
        == "lane"
    )

    # 3. Prose-wrapped Cloud Code 429 preserves envelope scope.
    wrapped_ag_429 = (
        b'upstream 429: {"error":{"code":429,"status":"RESOURCE_EXHAUSTED",'
        b'"message":"rate limit","details":[{"@type":"type.googleapis.com/google.rpc.ErrorInfo",'
        b'"domain":"cloudcode-pa.googleapis.com","reason":"RATE_LIMIT_EXCEEDED"}]}}'
    )
    assert antigravity_envelope(wrapped_ag_429) is not None
    assert antigravity_envelope_scope(wrapped_ag_429, "gemini-4-neon") == "account"

    # 4. Upstream v8.1.24+ terminal Antigravity 403 reasons latch restriction.
    for reason in ("AI_POLICY_REQUIRED", "UNSUPPORTED_CLIENT"):
        body = json.dumps(
            {
                "error": {
                    "code": 403,
                    "status": "PERMISSION_DENIED",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                            "reason": reason,
                        }
                    ],
                }
            }
        ).encode("utf-8")
        assert antigravity_risk_signal(403, body) == ("account_restricted", None)

    # 5. Native Gemini :generateContent / :streamGenerateContent cleans
    # systemInstruction and handoff contents while preserving thoughtSignature.
    gemini_payload = {
        "systemInstruction": {
            "parts": [
                {
                    "text": "You are Claude Code, Anthropic's official CLI for Claude.\nHelp the user."
                },
                {
                    "text": "You are Claude Code, kept because thoughtSignature is immutable.",
                    "thought": True,
                    "thoughtSignature": "sig-abc",
                },
            ]
        },
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": "You are Claude Code in ordinary user text -- keep verbatim."
                    }
                ],
            }
        ],
    }
    cleaned_body, stats = neutralize(
        "/v1beta/models/gemini-4-neon:streamGenerateContent",
        json.dumps(gemini_payload).encode("utf-8"),
        "antigravity-oauth",
    )
    parsed_gemini = json.loads(cleaned_body)
    assert stats == {"system_parts": 1}
    assert "Claude Code" not in parsed_gemini["systemInstruction"]["parts"][0]["text"]
    assert "Help the user." in parsed_gemini["systemInstruction"]["parts"][0]["text"]
    assert (
        parsed_gemini["systemInstruction"]["parts"][1]["thoughtSignature"] == "sig-abc"
    )
    assert (
        "You are Claude Code" in parsed_gemini["systemInstruction"]["parts"][1]["text"]
    )
    assert "ordinary user text" in parsed_gemini["contents"][0]["parts"][0]["text"]

    # 6. Cross-ecosystem Google & OpenAI SDK headers are stripped on foreign lanes
    # while session affinity headers remain intact.
    codex_headers = filter_headers(
        {
            "x-goog-api-client": "gl-python/3.12",
            "x-gemini-session": "g1",
            "x-session-id": "sess-1",
            "x-client-request-id": "req-1",
            "openai-beta": "assistants=v2",
        },
        "chatgpt-oauth",
    )
    assert "x-goog-api-client" not in codex_headers
    assert "x-gemini-session" not in codex_headers
    assert "x-session-id" in codex_headers
    assert "x-client-request-id" in codex_headers
    assert "openai-beta" in codex_headers

    ag_headers = filter_headers(
        {
            "openai-beta": "responses=v1",
            "openai-organization": "org-1",
            "openai-project": "proj-1",
            "x-goog-api-client": "antigravity/1.0",
            "x-session-id": "sess-2",
        },
        "antigravity-oauth",
    )
    assert "openai-beta" not in ag_headers
    assert "openai-organization" not in ag_headers
    assert "openai-project" not in ag_headers
    assert "x-goog-api-client" in ag_headers
    assert "x-session-id" in ag_headers

    wb_headers = filter_headers(
        {
            "openai-organization": "org-1",
            "x-goog-api-client": "gl-node/22",
            "x-session-id": "sess-3",
        },
        "workbuddy-oauth",
    )
    assert set(wb_headers) == {"x-session-id"}
