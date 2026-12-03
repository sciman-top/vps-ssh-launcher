"""Invariant tests for CPA request-scoped 429 defense architecture."""

from __future__ import annotations

import http.client
import json
import shutil
import threading
import unittest
from pathlib import Path
from typing import Any

from scripts.cpa_client_payload_audit import (
    capture_loopback_request,
    collect_policy_regex_items,
    diff_request_shapes,
    load_admission_module,
    load_policy_module,
    simulate_and_audit_request,
    simulate_antigravity_system_obfuscation,
    summarize_request_shape,
    validate_go_re2_patterns,
)


class TestCpaRequest429Defense(unittest.TestCase):
    policy: dict[str, Any]
    admission: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        cls.policy = load_policy_module()
        cls.admission = load_admission_module()

    def test_identity_cleanup_preserves_unmatched_unicode(self) -> None:
        clean = self.admission["_neutralize_lane_identity_sentences"]
        samples = [
            "Please preserve 👩‍💻 and a\u200bb in this fixture.",
            "D:/fixtures/full　width.txt",
            "می‌روم",
        ]
        for lane in ("antigravity-oauth", "workbuddy-oauth", "zcode-start-plan"):
            for text in samples:
                with self.subTest(lane=lane, text=text):
                    self.assertEqual(clean(text, lane), text)
                    mixed = (
                        "You\u00a0are Cl\u200baude Code, Anthropic’s official CLI for Claude. "
                        + text
                    )
                    result = clean(mixed, lane)
                    self.assertTrue(result.endswith(text), result)
                    self.assertNotIn("Cl\u200baude Code", result)
                    self.assertEqual(clean(result, lane), result)

    def test_codex_second_identity_line_is_neutralized_on_antigravity(self) -> None:
        second_line = (
            "As Codex, you are a curious, thoughtful collaborator and a lucid "
            "communicator. Read ~/.codex/config.toml when asked."
        )
        report = simulate_and_audit_request(
            path="/v1/responses",
            headers={"Content-Type": "application/json"},
            payload={
                "model": "gemini-4-hydrogen-xhigh",
                "instructions": "You are Codex, an agent based on GPT-6.\n"
                + second_line,
                "input": [
                    {
                        "role": "developer",
                        "content": [{"type": "input_text", "text": second_line}],
                    },
                    {"role": "user", "content": "hello"},
                ],
            },
            lane="antigravity-oauth",
            admission=self.admission,
            policy=self.policy,
        )
        self.assertTrue(report["idempotent"])
        self.assertEqual(report["leak_count"], 0, report["leaks"])
        cleaned = report["output_payload"]["instructions"]
        self.assertEqual(
            cleaned,
            "You are a coding agent.\nAs a coding assistant, you are a curious, "
            "thoughtful collaborator and a lucid communicator. Read "
            "~/.codex/config.toml when asked.",
        )
        # The developer item restating the base prompt is rewritten by admission.
        self.assertEqual(
            report["output_payload"]["input"][0]["content"][0]["text"],
            cleaned.split("\n")[1],
        )

    def test_policy_pattern_rewrites_both_known_codex_wordings(self) -> None:
        expected = self.policy["EXPECTED_CONFIG_PATHS"]
        patterns = expected[
            ("oauth", "providers", "antigravity", "sensitive-patterns-replace")
        ]
        words = expected[
            ("oauth", "providers", "antigravity", "sensitive-words-replace")
        ]
        # No whole-word table is in force: product names, paths and code keep
        # their bytes.
        self.assertEqual(words, {})
        run = simulate_antigravity_system_obfuscation
        self.assertEqual(
            run(
                "As Codex, you are a curious, thoughtful collaborator.", patterns, words
            ),
            "As a coding assistant, you are a curious, thoughtful collaborator.",
        )
        self.assertEqual(
            run("As Codex, you are an excellent communicator.", patterns, words),
            "As a coding assistant, you are an excellent communicator.",
        )
        # The replacement is a fixed clause with the same casing as the base
        # prompt, and a second pass is a no-op.
        once = run("It says as Codex, you are warm.", patterns, words)
        self.assertEqual(once, "It says As a coding assistant, you are warm.")
        self.assertEqual(run(once, patterns, words), once)

    def test_go_re2_compiles_all_managed_policy_patterns(self) -> None:
        if not shutil.which("go"):
            self.skipTest("go toolchain not installed")
        items = collect_policy_regex_items(policy=self.policy)
        self.assertGreaterEqual(len(items), 6)
        result = validate_go_re2_patterns(items)
        self.assertEqual(result["engine"], "go-re2")
        self.assertEqual(result["checked"], len(items))
        self.assertEqual(result["failures"], [])

    def test_go_re2_rejects_lookahead_and_backreference(self) -> None:
        if not shutil.which("go"):
            self.skipTest("go toolchain not installed")
        bad_items = [
            {"label": "lookahead", "pattern": r"foo(?=bar)"},
            {"label": "backref", "pattern": r"(foo)\1"},
        ]
        result = validate_go_re2_patterns(bad_items)
        self.assertEqual(len(result["failures"]), 2)

    def test_preprocessing_strips_zero_width_and_non_ascii_spaces_idempotently(
        self,
    ) -> None:
        payload = {
            "model": "gemini-4-hydrogen-xhigh",
            "system": [
                {
                    "type": "text",
                    "text": (
                        "<system-reminder>\n"
                        "x-anthropic-billing-header: cc_version=2.1.321; cch=deadbeef;\n"
                        "</system-reminder>\n"
                    ),
                },
                {
                    "type": "text",
                    "text": (
                        "You\u00a0are Cl\u200baude Code, Anthropic\u2019s official CLI "
                        "for Claude, running within the Claude Agent SDK.\n"
                        "Keep .claude/settings.json and .zcode/skills intact."
                    ),
                },
            ],
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                "You\u3000are a coding agent running in the "
                                "Cod\u200bex CLI. The Codex CLI is an open-source "
                                "project led by OpenAI. Fix `OPENAI_API_KEY`."
                            ),
                        }
                    ],
                }
            ],
        }
        headers = {
            "Authorization": "Bearer local-key",
            "User-Agent": "claude-cli/2.1.321 (external, cli)",
            "Originator": "Codex Desktop",
            "anthropic-version": "2023-06-01",
            "anthropic-beta": "claude-code-20250219",
            "x-claude-code-session-id": "sess-1",
            "x-stainless-lang": "js",
            "x-codex-window-id": "win-9",
            "x-zcode-session": "z-1",
            "Content-Type": "application/json",
        }
        report = simulate_and_audit_request(
            path="/v1/messages",
            headers=headers,
            payload=payload,
            lane="antigravity-oauth",
            admission=self.admission,
            policy=self.policy,
        )
        self.assertTrue(report["idempotent"])
        self.assertEqual(report["leak_count"], 0, report["leaks"])
        self.assertEqual(report["pass2_stats"], {})
        # Empty billing-header shell block should not survive in workbuddy/zcode;
        # on antigravity-oauth system role is handled by CPA systemInstruction layer.
        user_text = report["output_payload"]["messages"][0]["content"][0]["text"]
        self.assertIn("You are a coding agent.", user_text)
        self.assertIn("`OPENAI_API_KEY`", user_text)
        self.assertNotIn("\u200b", user_text)
        self.assertNotIn("\u3000", user_text)

    def test_empty_shell_and_whitespace_block_removed_for_cache_stability(
        self,
    ) -> None:
        payload = {
            "model": "deepseek-v4.1-flash",
            "system": [
                {
                    "type": "text",
                    "text": (
                        "<system-reminder>\n"
                        "x-anthropic-billing-header: cc_version=2.1.321; cch=12345678;\n"
                        "</system-reminder>\n   "
                    ),
                },
                {
                    "type": "text",
                    "text": "You are Antigravity, a powerful agentic AI assistant designed by the Google Deepmind team.",
                },
            ],
            "messages": [
                {
                    "role": "user",
                    "content": "Check .zcode/skills/my-skill/SKILL.md please.",
                }
            ],
        }
        report = simulate_and_audit_request(
            path="/v1/messages",
            headers={
                "Content-Type": "application/json",
                "anthropic-version": "2023-06-01",
                "x-claude-code-session-id": "sess-1",
                "User-Agent": "claude-cli/2.1.321",
            },
            payload=payload,
            lane="workbuddy-oauth",
            admission=self.admission,
            policy=self.policy,
        )
        self.assertTrue(report["idempotent"])
        self.assertEqual(report["leak_count"], 0, report["leaks"])
        # The emptied billing-header block must be pruned completely.
        system_blocks = report["output_payload"]["system"]
        self.assertEqual(len(system_blocks), 1)
        self.assertEqual(system_blocks[0]["text"], "You are a coding assistant.")
        # Paths in user text remain intact.
        self.assertEqual(
            report["output_payload"]["messages"][0]["content"],
            "Check .zcode/skills/my-skill/SKILL.md please.",
        )

    def test_lane_isolation_preserves_native_codex_and_claude_lanes(self) -> None:
        codex_payload = {
            "model": "gpt-6.1-sol",
            "instructions": "You are Codex, based on GPT-5.",
            "input": [{"role": "user", "content": "hello"}],
        }
        codex_headers = {
            "Originator": "Codex Desktop",
            "User-Agent": "Codex Desktop/0.120.0",
            "Content-Type": "application/json",
        }
        codex_report = simulate_and_audit_request(
            path="/v1/responses",
            headers=codex_headers,
            payload=codex_payload,
            lane="chatgpt-oauth",
            admission=self.admission,
            policy=self.policy,
        )
        self.assertTrue(codex_report["idempotent"])
        self.assertEqual(
            codex_report["output_payload"]["instructions"],
            "You are Codex, based on GPT-5.",
        )
        self.assertIn("Originator", codex_report["filtered_header_names"])
        self.assertIn("User-Agent", codex_report["filtered_header_names"])

        claude_payload = {
            "model": "claude-sonnet-5-5",
            "system": "You are Claude Code, Anthropic's official CLI for Claude.",
            "messages": [{"role": "user", "content": "hi"}],
        }
        claude_headers = {
            "User-Agent": "claude-cli/2.1.321",
            "anthropic-beta": "claude-code-20250219",
            "x-claude-code-session-id": "sess-9",
            "Content-Type": "application/json",
        }
        claude_report = simulate_and_audit_request(
            path="/v1/messages",
            headers=claude_headers,
            payload=claude_payload,
            lane="claude-oauth",
            admission=self.admission,
            policy=self.policy,
        )
        self.assertTrue(claude_report["idempotent"])
        self.assertEqual(
            claude_report["output_payload"]["system"],
            "You are Claude Code, Anthropic's official CLI for Claude.",
        )
        self.assertIn("anthropic-beta", claude_report["filtered_header_names"])
        self.assertIn(
            "x-claude-code-session-id", claude_report["filtered_header_names"]
        )

    def test_loopback_capture_redacts_secrets_and_diffs_upgrade_shape(self) -> None:
        import socket
        import tempfile

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]

        with tempfile.TemporaryDirectory() as tmp_dir:
            out_path = Path(tmp_dir) / "captured.json"
            holder: dict[str, object] = {}

            def run_server() -> None:
                holder["captured"] = capture_loopback_request(port, out_path)

            thread = threading.Thread(target=run_server, daemon=True)
            thread.start()
            # Give server a brief moment to bind
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            body = json.dumps(
                {
                    "model": "deepseek-v4.1-flash",
                    "system": "You are Claude Code, Anthropic's official CLI for Claude.",
                    "messages": [{"role": "user", "content": "ping"}],
                    "tools": [{"name": "read_file"}, {"name": "new_beta_tool"}],
                }
            ).encode("utf-8")
            for _ in range(20):
                try:
                    conn.request(
                        "POST",
                        "/v1/messages",
                        body,
                        headers={
                            "Content-Type": "application/json",
                            "Authorization": "Bearer secret-token-value",
                            "x-api-key": "sk-secret",
                            "User-Agent": "claude-cli/2.1.400",
                            "x-new-client-header": "v2",
                        },
                    )
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, 200)
                    resp.read()
                    conn.close()
                    break
                except OSError:
                    import time

                    # A refused connect leaves the connection in Request-sent
                    # state; the retry would raise CannotSendRequest.
                    conn.close()
                    time.sleep(0.05)
            thread.join(timeout=5)
            self.assertTrue(out_path.exists())
            saved = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["headers"]["Authorization"], "<REDACTED>")
            self.assertEqual(saved["headers"]["x-api-key"], "<REDACTED>")

            base_shape = summarize_request_shape(
                {
                    "Content-Type": "application/json",
                    "User-Agent": "claude-cli/2.1.321",
                },
                {
                    "model": "deepseek-v4.1-flash",
                    "system": "",
                    "messages": [],
                    "tools": [{"name": "read_file"}],
                },
            )
            cur_shape = summarize_request_shape(saved["headers"], saved["payload"])
            diff = diff_request_shapes(base_shape, cur_shape)
            self.assertIn("x-new-client-header", diff["header_names"]["added"])
            self.assertIn("new_beta_tool", diff["tool_names"]["added"])


if __name__ == "__main__":
    unittest.main()
