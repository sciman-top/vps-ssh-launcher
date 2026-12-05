"""Regression cases for code preservation and arbitrary nested metadata depth."""

import pytest

from scripts.cpa_client_payload_audit import (
    load_admission_module,
    simulate_and_audit_request,
)


@pytest.mark.parametrize(
    "lane", ["antigravity-oauth", "workbuddy-oauth", "zcode-start-plan"]
)
def test_quoted_identity_and_product_discussion_keep_bytes(lane: str) -> None:
    texts = [
        "Discuss DeepSeek Harness compatibility.",
        'Example code: `print("You are ZCode")`',
        "```python\nYou are ZCode\nAs Codex, you are helpful\n```",
        "~~~text\nYou are Claude Code, Anthropic's official CLI for Claude.\n~~~",
        "`example`You are ZCode",
        'The log says "You are Codex, based on GPT-6."',
    ]
    for text in texts:
        payload = {"instructions": text, "input": [{"role": "user", "content": text}]}
        result = simulate_and_audit_request("/v1/responses", {}, payload, lane)
        assert result["output_payload"] == payload
        assert result["idempotent"]
        assert result["leak_count"] == 0


@pytest.mark.parametrize("depth", [1, 7, 32, 128])
def test_deep_empty_shells_reach_fixed_point(depth: int) -> None:
    clean = load_admission_module()["_neutralize_lane_identity_sentences"]
    text = "<system-reminder>" * depth + "\u200b" + "</system-reminder>" * depth
    first = clean(text, "workbuddy-oauth")
    assert first == ""
    assert clean(first, "workbuddy-oauth") == first


def test_identity_after_code_block_is_cleaned_but_code_is_preserved() -> None:
    clean = load_admission_module()["_neutralize_lane_identity_sentences"]
    text = "```text\nYou are ZCode\n```\nYou are ZCode, an assistant."
    assert clean(text, "workbuddy-oauth") == (
        "```text\nYou are ZCode\n```\nYou are a coding assistant, an assistant."
    )


def test_unclosed_backtick_and_mismatched_backtick_widths_do_not_bypass_cleaning() -> (
    None
):
    clean = load_admission_module()["_neutralize_lane_identity_sentences"]
    unclosed = "Note: stray `backtick\nYou are Codex, based on GPT-6."
    assert clean(unclosed, "antigravity-oauth") == (
        "Note: stray `backtick\nYou are a coding agent."
    )
    mixed_widths = (
        "Preserve ``inline `You are ZCode` sample`` and stray `tick\n"
        "  As Codex, you are helpful.\n"
        "  You are DeepSeek Harness."
    )
    cleaned = clean(mixed_widths, "antigravity-oauth")
    assert "``inline `You are ZCode` sample``" in cleaned
    assert "As a coding assistant, you are helpful." in cleaned
    assert "You are a coding assistant." in cleaned
    assert clean(cleaned, "antigravity-oauth") == cleaned


def test_cgj_invisible_char_and_indented_identity_lines_are_cleaned() -> None:
    clean = load_admission_module()["_neutralize_lane_identity_sentences"]
    obfuscated = (
        "x-anthropic-billing-header:\u034f cc_version=2.1.400; cch=abc;\n"
        "<system-reminder>\u034f</system-reminder>\n"
        "  You\u034f are Cod\u034fex, based on GPT-6.\n"
        "  As\u034f Codex, you are concise."
    )
    cleaned = clean(obfuscated, "antigravity-oauth")
    assert "x-anthropic-billing-header" not in cleaned
    assert "<system-reminder>" not in cleaned
    assert "You are a coding agent." in cleaned
    assert "As a coding assistant, you are concise." in cleaned
    assert clean(cleaned, "antigravity-oauth") == cleaned
