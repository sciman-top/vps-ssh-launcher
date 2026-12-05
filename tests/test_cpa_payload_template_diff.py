"""Behavioral regression tests for offline client prompt-template upgrade review."""

from __future__ import annotations

import copy
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from scripts.cpa_client_payload_audit import (
    diff_request_shapes,
    main,
    summarize_request_shape,
)


class TestPromptTemplateDiff(unittest.TestCase):
    def test_same_shape_prompt_changes_require_review_without_plaintext(self) -> None:
        for payload, change in (
            ({"instructions": "template before"}, {"instructions": "template after"}),
            (
                {"system": [{"type": "text", "text": "template before"}]},
                {"system": [{"type": "text", "text": "template after"}]},
            ),
            (
                {"messages": [{"role": "system", "content": "template before"}]},
                {"messages": [{"role": "system", "content": "template after"}]},
            ),
            (
                {
                    "input": [
                        {
                            "type": "message",
                            "role": "developer",
                            "content": [
                                {"type": "input_text", "text": "template before"}
                            ],
                        }
                    ]
                },
                {
                    "input": [
                        {
                            "type": "message",
                            "role": "developer",
                            "content": [
                                {"type": "input_text", "text": "template after"}
                            ],
                        }
                    ]
                },
            ),
        ):
            with self.subTest(payload=payload):
                old = summarize_request_shape({}, payload)
                new = summarize_request_shape({}, change)
                self.assertEqual(old["field_shapes"], new["field_shapes"])
                self.assertIn("prompt_templates", diff_request_shapes(old, new))
                encoded = json.dumps(new)
                self.assertNotIn("template after", encoded)
                self.assertNotIn("template before", json.dumps(old))

    def test_user_and_assistant_content_do_not_change_template_digest(self) -> None:
        payload = {
            "input": [
                {"role": "user", "content": "before"},
                {"role": "developer", "content": "stable template"},
                {"role": "assistant", "content": "before"},
            ]
        }
        changed = copy.deepcopy(payload)
        changed["input"][0]["content"] = "after"
        changed["input"][2]["content"] = "after"
        self.assertEqual(
            diff_request_shapes(
                summarize_request_shape({}, payload),
                summarize_request_shape({}, changed),
            ),
            {},
        )

    def test_non_template_turns_do_not_shift_template_digest(self) -> None:
        first = {"messages": [{"role": "system", "content": "stable template"}]}
        changed = copy.deepcopy(first)
        changed["messages"].insert(0, {"role": "user", "content": "task"})
        self.assertEqual(
            summarize_request_shape({}, first)["prompt_templates"],
            summarize_request_shape({}, changed)["prompt_templates"],
        )

    def test_template_order_changes_require_review(self) -> None:
        payload = {
            "input": [
                {"role": "developer", "content": "first"},
                {"role": "system", "content": "second"},
            ]
        }
        changed = {"input": list(reversed(payload["input"]))}
        self.assertIn(
            "prompt_templates",
            diff_request_shapes(
                summarize_request_shape({}, payload),
                summarize_request_shape({}, changed),
            ),
        )

    def test_old_structural_baseline_requires_review_even_without_templates(
        self,
    ) -> None:
        shape = summarize_request_shape({}, {"messages": []})
        old = {
            key: val
            for key, val in shape.items()
            if key not in ("prompt_template_format", "prompt_templates")
        }
        self.assertIn("prompt_template_format", diff_request_shapes(old, shape))

    def test_cli_blocks_changed_template_with_compatible_redacted_receipts(
        self,
    ) -> None:
        before = summarize_request_shape({}, {"instructions": "before"})
        after = summarize_request_shape({}, {"instructions": "after"})
        with tempfile.TemporaryDirectory() as tmp:
            baseline = Path(tmp) / "baseline.json"
            current = Path(tmp) / "current.json"
            baseline.write_text(json.dumps({"shape": before}), encoding="utf-8")
            current.write_text(
                json.dumps(
                    {
                        "capture_format": "redacted-audit-receipt-v1",
                        "shape": after,
                        "reports": {
                            "antigravity-oauth": {
                                "idempotent": True,
                                "leak_count": 0,
                            }
                        },
                    }
                ),
                encoding="utf-8",
            )
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                exit_code = main(
                    [
                        "--audit-file",
                        str(current),
                        "--baseline",
                        str(baseline),
                    ]
                )
            self.assertEqual(exit_code, 1)
            self.assertIn(
                "prompt_templates", json.loads(output.getvalue())["shape_diff"]
            )


if __name__ == "__main__":
    unittest.main()
