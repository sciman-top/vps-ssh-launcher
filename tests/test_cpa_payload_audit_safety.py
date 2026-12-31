"""Offline audit must not persist captured secrets or approximate Go semantics."""

from __future__ import annotations

import http.client
import json
import shutil
import socket
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from scripts.cpa_client_payload_audit import (
    capture_loopback_request,
    main,
    simulate_antigravity_system_obfuscation,
    summarize_request_shape,
    diff_request_shapes,
    simulate_and_audit_request,
)


@pytest.mark.parametrize("lane", ["workbuddy-oauth", "workbuddy-intl-oauth"])
@pytest.mark.parametrize("string_input", [True, False])
def test_leak_audit_preserves_user_examples_on_international_lane_and_string_input(
    lane: str, string_input: bool
) -> None:
    text = "prefix x-anthropic-billing-header: cc_version=2.1.400; cch=abcdef;"
    payload = {"input": text if string_input else [{"role": "user", "content": text}]}
    report = simulate_and_audit_request("/v1/responses", {}, payload, lane)
    assert report["leak_count"] == 0
    assert report["output_payload"] == payload
    # The same unremoved metadata in a developer instruction remains auditable.
    report = simulate_and_audit_request(
        "/v1/responses", {}, {"instructions": text}, lane
    )
    assert report["leak_count"] == 1
    assert report["leaks"][0]["rule"] == "claude_billing_header"


def test_unknown_audit_lane_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unsupported audit lane"):
        simulate_and_audit_request("/v1/responses", {}, {}, "antigravity-oauth-typo")
    with pytest.raises(SystemExit) as error:
        main(["--lane", "antigravity-oauth-typo"])
    assert error.value.code == 2


def test_second_identity_rule_preserves_user_code_literals() -> None:
    text = 'Add a test asserting prompt.startswith("As Codex, you are").'
    payload = {"instructions": text, "input": text}
    report = simulate_and_audit_request(
        "/v1/responses", {}, payload, "antigravity-oauth"
    )
    assert report["output_payload"] == payload


@pytest.mark.skipif(not shutil.which("go"), reason="real Go toolchain required")
def test_real_go_matcher_expands_captures_and_keeps_replacements_non_cascading() -> (
    None
):
    clean = simulate_antigravity_system_obfuscation
    assert (
        clean("foo42", [{"pattern": r"foo(\d+)", "replacement": "id-${1}"}], {})
        == "id-42"
    )
    assert (
        clean("foo", [{"pattern": "foo", "replacement": "bar"}], {"bar": "oops"})
        == "bar"
    )
    # Literal rules have no word boundaries in CPA, unlike the old Python model.
    assert clean("foobar", [], {"foo": "id"}) == "idbar"


@pytest.mark.skipif(not shutil.which("go"), reason="real Go toolchain required")
def test_enclosing_empty_deletion_subsumes_earlier_empty_span() -> None:
    rules = [
        {"pattern": "billing", "replacement": ""},
        {"pattern": "<tag>billing</tag>", "replacement": ""},
    ]
    assert (
        simulate_antigravity_system_obfuscation("x<tag>billing</tag>y", rules, {})
        == "xy"
    )
    # Earlier non-empty replacement still wins over an overlapping later rule.
    rules[0]["replacement"] = "fee"
    assert (
        simulate_antigravity_system_obfuscation("<tag>billing</tag>", rules, {})
        == "<tag>fee</tag>"
    )


def _capture(
    tmp_path: Path, body: bytes, *, max_body_bytes: int = 8192
) -> tuple[dict, Path]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    result: dict = {}
    target = tmp_path / "receipt.json"

    def run() -> None:
        try:
            result["value"] = capture_loopback_request(
                port, target, timeout_seconds=3, max_body_bytes=max_body_bytes
            )
        except ValueError as exc:
            result["error"] = str(exc)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    # Retry only local connection readiness; transmit exactly one request.
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    for _ in range(40):
        try:
            conn.connect()
            break
        except ConnectionRefusedError:
            time.sleep(0.01)
    conn.request(
        "POST",
        "/v1/messages?key=secret-query",
        body,
        headers={
            "Content-Type": "application/json",
            "x-custom-secret": "secret-header",
            "Authorization": "Bearer secret-token",
        },
    )
    response = conn.getresponse()
    result["status"] = response.status
    response.read()
    conn.close()
    worker.join(15)
    assert not worker.is_alive()
    return result, target


def test_capture_receipt_redacts_body_and_all_header_values(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    result, target = _capture(
        tmp_path,
        json.dumps(
            {
                "model": "example",
                "messages": [
                    {
                        "role": "user",
                        "content": "private@example.com project-123 secret-body",
                    }
                ],
                "tools": [{"name": "read_file", "description": "secret-description"}],
            }
        ).encode(),
    )
    assert result["status"] == 200
    saved = target.read_text(encoding="utf-8")
    for secret in (
        "private@example.com",
        "project-123",
        "secret-body",
        "secret-header",
        "secret-token",
        "secret-query",
        "secret-description",
    ):
        assert secret not in saved
    receipt = json.loads(saved)
    assert receipt["capture_format"] == "redacted-audit-receipt-v1"
    assert receipt["shape"]["tool_names"] == ["read_file"]
    assert receipt["reports"]["workbuddy-oauth"]["idempotent"] is True
    assert main(["--audit-file", str(target), "--lane", "workbuddy-oauth"]) == 0
    assert "capture-time audit receipt" in capsys.readouterr().out

    # Capture mode must enforce the same upgrade baseline as saved-file mode.
    from unittest.mock import patch

    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"payload": {"messages": []}}), encoding="utf-8")
    with patch(
        "scripts.cpa_client_payload_audit.capture_loopback_request",
        return_value=result["value"],
    ):
        assert (
            main(
                [
                    "--capture-loopback",
                    "--output",
                    str(target),
                    "--baseline",
                    str(baseline),
                ]
            )
            == 1
        )
        summary = json.loads(capsys.readouterr().out)
        assert "tools" in summary["shape_diff"]["top_level_keys"]["added"]
        assert (
            main(
                [
                    "--capture-loopback",
                    "--output",
                    str(target),
                    "--baseline",
                    str(target),
                ]
            )
            == 0
        )


@pytest.mark.parametrize(
    "body,max_bytes", [(b"not json", 8192), (b"[]", 8192), (b"{}", 1)]
)
def test_rejected_capture_creates_no_success_receipt(
    tmp_path: Path, body: bytes, max_bytes: int
) -> None:
    result, target = _capture(tmp_path, body, max_body_bytes=max_bytes)
    assert result["status"] == 400
    assert "error" in result
    assert not target.exists()


def test_capture_without_client_expires_without_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="timed out"):
        capture_loopback_request(0, tmp_path / "receipt.json", timeout_seconds=0.05)
    assert not (tmp_path / "receipt.json").exists()


def test_shape_diff_detects_schema_changes_without_recording_description() -> None:
    before = {
        "tools": [
            {
                "name": "read",
                "description": "private text",
                "input_schema": {"type": "object"},
            }
        ]
    }
    after = {
        "tools": [
            {
                "name": "read",
                "description": "changed private text",
                "input_schema": {"type": "object"},
            }
        ],
        "metadata": {"new_field": True},
    }
    old_shape = summarize_request_shape({}, before)
    new_shape = summarize_request_shape({}, after)
    diff = diff_request_shapes(old_shape, new_shape)
    assert "tool_definitions" in diff
    assert "$.metadata.new_field:bool" in diff["field_shapes"]["added"]
    assert "private text" not in json.dumps(new_shape)


def test_upgrade_gate_rejects_unreviewed_shape_change(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline.json"
    current = tmp_path / "current.json"
    fixture: dict[str, Any] = {"headers": {}, "payload": {"messages": []}}
    baseline.write_text(json.dumps(fixture), encoding="utf-8")
    fixture["payload"]["metadata"] = {"new_field": True}
    current.write_text(json.dumps(fixture), encoding="utf-8")
    assert (
        main(
            [
                "--audit-file",
                str(current),
                "--baseline",
                str(baseline),
                "--lane",
                "workbuddy-oauth",
            ]
        )
        == 1
    )
    assert (
        main(
            [
                "--audit-file",
                str(baseline),
                "--baseline",
                str(baseline),
                "--lane",
                "workbuddy-oauth",
            ]
        )
        == 0
    )


def test_auditor_covers_traework_zhipu_and_workbuddy_code_rebrand() -> None:
    payload = {
        "model": "glm-5.3-flash",
        "messages": [
            {
                "role": "system",
                "content": (
                    "x-anthropic-billing-header: cc_version=2.1.321; cch=abc;\n"
                    "You are WorkBuddy Code, an AI coding assistant.\n"
                    "You are OpenCode, a CLI assistant.\n"
                    "You are Trae, an AI IDE."
                ),
            },
            {
                "role": "user",
                "content": "Keep `You are WorkBuddy Code` and `You are Trae` intact.",
            },
        ],
    }
    zhipu_report = simulate_and_audit_request(
        "/v1/chat/completions",
        {
            "User-Agent": "Python-urllib/3.12",
            "x-trae-session": "s1",
            "x-opencode-client": "oc1",
        },
        payload,
        "zhipu-coding-plan",
    )
    assert zhipu_report["idempotent"] is True
    assert zhipu_report["leak_count"] == 0
    assert "Code," not in zhipu_report["output_payload"]["messages"][0]["content"]

    trae_report = simulate_and_audit_request(
        "/v1/chat/completions",
        {
            "User-Agent": "Trae/1.0",
            "x-workbuddy-trace": "wb1",
            "x-codebuddy-id": "cb1",
        },
        payload,
        "traework-oauth",
    )
    assert trae_report["idempotent"] is True
    assert trae_report["leak_count"] == 0
    assert "You are Trae" in trae_report["output_payload"]["messages"][0]["content"]
    assert "User-Agent" in trae_report["filtered_header_names"]

    # Official WorkBuddy UA must not be misflagged as a foreign_user_agent leak.
    wb_report = simulate_and_audit_request(
        "/v1/chat/completions",
        {"User-Agent": "WorkBuddyCode/5.0"},
        {"model": "glm-5.3-flash-wb", "messages": [{"role": "user", "content": "hi"}]},
        "workbuddy-oauth",
    )
    assert wb_report["leak_count"] == 0
    assert "User-Agent" in wb_report["filtered_header_names"]

    # Native Gemini endpoints strip foreign OpenAI headers and clean systemInstruction.
    gemini_report = simulate_and_audit_request(
        "/v1beta/models/gemini-4-neon:streamGenerateContent",
        {
            "User-Agent": "Antigravity/1.0",
            "openai-organization": "org-leak",
            "openai-beta": "assistants=v2",
        },
        {
            "systemInstruction": {
                "parts": [
                    {
                        "text": "You are Claude Code, Anthropic's official CLI for Claude.\nAssist carefully."
                    }
                ]
            },
            "contents": [{"role": "user", "parts": [{"text": "hello"}]}],
        },
        "antigravity-oauth",
    )
    assert gemini_report["idempotent"] is True
    assert gemini_report["leak_count"] == 0
    assert (
        "Claude Code"
        not in gemini_report["output_payload"]["systemInstruction"]["parts"][0]["text"]
    )
    assert "openai-organization" not in gemini_report["filtered_header_names"]
    assert "openai-beta" not in gemini_report["filtered_header_names"]
