"""Offline Go RE2 validator, payload leak auditor, and loopback capture gate for CPA."""

from __future__ import annotations

import argparse
import json
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
CPA_POLICY_PATH = REPO_ROOT / "scripts" / "remote" / "cpa_policy.py"
CPA_ADMISSION_PATH = REPO_ROOT / "scripts" / "remote" / "cpa-admission.py"

_REDACTED_HEADERS = frozenset(
    {
        "authorization",
        "x-api-key",
        "cookie",
        "set-cookie",
        "proxy-authorization",
        "x-goog-api-key",
    }
)

_GO_RE2_CHECKER_SRC = r"""package main

import (
	"encoding/json"
	"fmt"
	"os"
	"regexp"
)

type PatternItem struct {
	Label   string `json:"label"`
	Pattern string `json:"pattern"`
}

type Failure struct {
	Label   string `json:"label"`
	Pattern string `json:"pattern"`
	Error   string `json:"error"`
}

func main() {
	var items []PatternItem
	if err := json.NewDecoder(os.Stdin).Decode(&items); err != nil {
		fmt.Fprintf(os.Stderr, "decode error: %v\n", err)
		os.Exit(2)
	}
	failures := make([]Failure, 0)
	for _, item := range items {
		if _, err := regexp.Compile(item.Pattern); err != nil {
			failures = append(failures, Failure{
				Label:   item.Label,
				Pattern: item.Pattern,
				Error:   err.Error(),
			})
		}
	}
	out := map[string]any{
		"engine":   "go-re2",
		"checked":  len(items),
		"failures": failures,
	}
	_ = json.NewEncoder(os.Stdout).Encode(out)
	if len(failures) > 0 {
		os.Exit(1)
	}
}
"""

_LEAK_CHECKS_BY_LANE: dict[str, tuple[tuple[str, re.Pattern[str]], ...]] = {
    "antigravity-oauth": (
        (
            "claude_billing_header",
            re.compile(r"x-anthropic-billing-header\s*:\s*cc_version=", re.IGNORECASE),
        ),
        (
            "claude_code_identity",
            re.compile(
                r"\byou are (?:claude code, anthropic['\u2019]s official cli|a claude agent,\s*built on anthropic)",
                re.IGNORECASE,
            ),
        ),
        (
            "codex_cli_identity",
            re.compile(
                r"\byou are (?:a coding agent running in (?:the )?codex cli|(?:an? )?codex\b)",
                re.IGNORECASE,
            ),
        ),
        (
            "deepseek_harness_phrase",
            re.compile(r"\bdeepseek harness\b", re.IGNORECASE),
        ),
        (
            "zero_width_char",
            re.compile(r"[\u200b-\u200d\u2060\ufeff\u00ad]"),
        ),
        (
            "empty_metadata_shell",
            re.compile(
                r"<(system-reminder|billing-header|claude-code-attribution)>[ \t\r\n]*</\1>",
                re.IGNORECASE,
            ),
        ),
    ),
    "workbuddy-oauth": (
        (
            "claude_billing_header",
            re.compile(r"x-anthropic-billing-header\s*:\s*cc_version=", re.IGNORECASE),
        ),
        (
            "claude_code_identity",
            re.compile(
                r"\byou are (?:claude code, anthropic['\u2019]s official cli|a claude agent,\s*built on anthropic)",
                re.IGNORECASE,
            ),
        ),
        (
            "codex_cli_identity",
            re.compile(
                r"\byou are (?:a coding agent running in (?:the )?codex cli|(?:an? )?codex\b)",
                re.IGNORECASE,
            ),
        ),
        (
            "antigravity_identity",
            re.compile(
                r"\byou are antigravity,\s*a powerful agentic ai",
                re.IGNORECASE,
            ),
        ),
        (
            "zero_width_char",
            re.compile(r"[\u200b-\u200d\u2060\ufeff\u00ad]"),
        ),
    ),
    "zcode-start-plan": (
        (
            "claude_billing_header",
            re.compile(r"x-anthropic-billing-header\s*:\s*cc_version=", re.IGNORECASE),
        ),
        (
            "claude_code_identity",
            re.compile(
                r"\byou are (?:claude code, anthropic['\u2019]s official cli|a claude agent,\s*built on anthropic)",
                re.IGNORECASE,
            ),
        ),
        (
            "codex_cli_identity",
            re.compile(
                r"\byou are (?:a coding agent running in (?:the )?codex cli|(?:an? )?codex\b)",
                re.IGNORECASE,
            ),
        ),
        (
            "antigravity_identity",
            re.compile(
                r"\byou are antigravity,\s*a powerful agentic ai",
                re.IGNORECASE,
            ),
        ),
        (
            "zero_width_char",
            re.compile(r"[\u200b-\u200d\u2060\ufeff\u00ad]"),
        ),
    ),
}

_FORBIDDEN_HEADERS_BY_LANE: dict[str, tuple[str, ...]] = {
    "chatgpt-oauth": (
        "anthropic-",
        "x-claude-",
        "x-stainless-",
        "x-zcode-",
        "x-app",
    ),
    "antigravity-oauth": (
        "anthropic-beta",
        "anthropic-dangerous-direct-browser-access",
        "x-app",
        "x-claude-",
        "x-stainless-",
        "x-zcode-",
        "x-codex-",
        "x-openai-internal-",
    ),
    "workbuddy-oauth": (
        "anthropic-beta",
        "anthropic-dangerous-direct-browser-access",
        "x-app",
        "x-claude-",
        "x-stainless-",
        "x-zcode-",
        "x-codex-",
        "x-openai-internal-",
    ),
    "workbuddy-intl-oauth": (
        "anthropic-beta",
        "anthropic-dangerous-direct-browser-access",
        "x-app",
        "x-claude-",
        "x-stainless-",
        "x-zcode-",
        "x-codex-",
        "x-openai-internal-",
    ),
    "zcode-start-plan": (
        "anthropic-beta",
        "anthropic-dangerous-direct-browser-access",
        "x-app",
        "x-claude-",
        "x-stainless-",
        "x-codex-",
        "x-openai-internal-",
    ),
}


def load_policy_module() -> dict[str, Any]:
    return runpy.run_path(str(CPA_POLICY_PATH))


def load_admission_module() -> dict[str, Any]:
    return runpy.run_path(str(CPA_ADMISSION_PATH))


def collect_policy_regex_items(
    policy: dict[str, Any] | None = None,
    config_data: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Collect all Go RE2 regexes from cpa_policy.py and/or a CPA config mapping."""
    items: list[dict[str, str]] = []
    if policy is not None:
        expected_paths = policy.get("EXPECTED_CONFIG_PATHS", {})
        patterns = expected_paths.get(
            ("oauth", "providers", "antigravity", "sensitive-patterns-replace"), []
        )
        for idx, rule in enumerate(patterns):
            if isinstance(rule, dict) and isinstance(rule.get("pattern"), str):
                items.append(
                    {
                        "label": f"policy.antigravity.sensitive-patterns-replace[{idx}]",
                        "pattern": rule["pattern"],
                    }
                )
        rse_map = policy.get("EXPECTED_OAUTH_REQUEST_SCOPED_ERRORS", {})
        for channel, rules in rse_map.items():
            for r_idx, rule in enumerate(rules):
                for p_idx, pat in enumerate(rule.get("match-regexr", [])):
                    items.append(
                        {
                            "label": (
                                f"policy.oauth.request-scoped-errors.{channel}"
                                f"[{r_idx}].match-regexr[{p_idx}]"
                            ),
                            "pattern": pat,
                        }
                    )
    if config_data is not None:
        oauth = config_data.get("oauth", {})
        if isinstance(oauth, dict):
            providers = oauth.get("providers", {})
            if isinstance(providers, dict):
                for prov_name, prov in providers.items():
                    if not isinstance(prov, dict):
                        continue
                    for idx, rule in enumerate(
                        prov.get("sensitive-patterns-replace") or []
                    ):
                        if isinstance(rule, dict) and isinstance(
                            rule.get("pattern"), str
                        ):
                            items.append(
                                {
                                    "label": (
                                        f"config.oauth.providers.{prov_name}"
                                        f".sensitive-patterns-replace[{idx}]"
                                    ),
                                    "pattern": rule["pattern"],
                                }
                            )
            rse = oauth.get("request-scoped-errors", {})
            if isinstance(rse, dict):
                for channel, rules in rse.items():
                    if not isinstance(rules, list):
                        continue
                    for r_idx, rule in enumerate(rules):
                        if not isinstance(rule, dict):
                            continue
                        for p_idx, pat in enumerate(rule.get("match-regexr") or []):
                            if isinstance(pat, str):
                                items.append(
                                    {
                                        "label": (
                                            f"config.oauth.request-scoped-errors"
                                            f".{channel}[{r_idx}].match-regexr[{p_idx}]"
                                        ),
                                        "pattern": pat,
                                    }
                                )
        requests_cfg = config_data.get("requests", {})
        if isinstance(requests_cfg, dict):
            payload_cfg = requests_cfg.get("payload", {})
            if isinstance(payload_cfg, dict):
                for r_idx, rule in enumerate(payload_cfg.get("replace") or []):
                    if not isinstance(rule, dict):
                        continue
                    for rep_idx, rep in enumerate(rule.get("replacements") or []):
                        if isinstance(rep, dict) and isinstance(
                            rep.get("pattern"), str
                        ):
                            items.append(
                                {
                                    "label": (
                                        f"config.requests.payload.replace[{r_idx}]"
                                        f".replacements[{rep_idx}]"
                                    ),
                                    "pattern": rep["pattern"],
                                }
                            )
    return items


def validate_go_re2_patterns(
    items: list[dict[str, str]],
    go_binary: str | None = None,
) -> dict[str, Any]:
    """Compile all patterns with the real Go RE2 regexp.Compile engine."""
    resolved_go = go_binary or shutil.which("go")
    if not resolved_go:
        raise RuntimeError("Go toolchain ('go') is required for real Go RE2 validation")
    with tempfile.TemporaryDirectory(prefix="cpa-go-re2-") as tmp_dir:
        tmp_path = Path(tmp_dir)
        (tmp_path / "go.mod").write_text(
            "module cpare2check\n\ngo 1.21\n", encoding="utf-8"
        )
        (tmp_path / "main.go").write_text(_GO_RE2_CHECKER_SRC, encoding="utf-8")
        proc = subprocess.run(
            [resolved_go, "run", "main.go"],
            cwd=str(tmp_path),
            input=json.dumps(items, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    if proc.returncode not in (0, 1):
        raise RuntimeError(
            f"Go RE2 validator failed (rc={proc.returncode}): {proc.stderr.strip()}"
        )
    parsed = json.loads(proc.stdout)
    if not isinstance(parsed, dict):
        raise RuntimeError("Unexpected Go RE2 validator output")
    return parsed


def _go_re2_to_python_regex(pattern: str) -> str:
    """Translate Go RE2 \\x{HHHH} hex escapes to Python \\uHHHH for local simulation."""
    return re.sub(
        r"\\x\{([0-9a-fA-F]{1,6})\}",
        lambda m: f"\\u{int(m.group(1), 16):04x}",
        pattern,
    )


def simulate_antigravity_system_obfuscation(
    text: str,
    patterns_replace: list[dict[str, str]],
    words_replace: dict[str, str],
) -> str:
    """Simulate CPA SensitiveWordMatcher.obfuscateText (patterns first, then word map)."""
    if not text:
        return text
    spans: list[tuple[int, int, str]] = []
    for rule in patterns_replace:
        compiled = re.compile(_go_re2_to_python_regex(rule["pattern"]))
        for match in compiled.finditer(text):
            start, end = match.span()
            if any(not (end <= s or start >= e) for s, e, _ in spans):
                continue
            spans.append((start, end, rule.get("replacement", "")))
    spans.sort(key=lambda item: item[0])

    def apply_words(segment: str) -> str:
        if not segment or not words_replace:
            return segment
        ordered_keys = sorted(words_replace.keys(), key=len, reverse=True)
        word_pat = re.compile(
            r"(?i)\b(" + "|".join(re.escape(k) for k in ordered_keys) + r")\b"
        )
        return word_pat.sub(
            lambda m: words_replace[m.group(1).lower()],
            segment,
        )

    out: list[str] = []
    cursor = 0
    for start, end, repl in spans:
        if start > cursor:
            out.append(apply_words(text[cursor:start]))
        out.append(repl)
        cursor = end
    if cursor < len(text):
        out.append(apply_words(text[cursor:]))
    return "".join(out)


def _apply_antigravity_system_layer(
    payload: dict[str, Any],
    policy: dict[str, Any],
) -> dict[str, Any]:
    """Apply CPA native Antigravity systemInstruction rules to system text only."""
    expected = policy["EXPECTED_CONFIG_PATHS"]
    patterns = expected[
        ("oauth", "providers", "antigravity", "sensitive-patterns-replace")
    ]
    words = expected[("oauth", "providers", "antigravity", "sensitive-words-replace")]
    cloned: dict[str, Any] = json.loads(json.dumps(payload))

    if isinstance(cloned.get("instructions"), str):
        cloned["instructions"] = simulate_antigravity_system_obfuscation(
            cloned["instructions"], patterns, words
        )
    if isinstance(cloned.get("system"), str):
        cloned["system"] = simulate_antigravity_system_obfuscation(
            cloned["system"], patterns, words
        )
    elif isinstance(cloned.get("system"), list):
        for part in cloned["system"]:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                part["text"] = simulate_antigravity_system_obfuscation(
                    part["text"], patterns, words
                )
    for list_key in ("messages", "input"):
        items = cloned.get(list_key)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict) or item.get("role") != "system":
                continue
            content = item.get("content")
            if isinstance(content, str):
                item["content"] = simulate_antigravity_system_obfuscation(
                    content, patterns, words
                )
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        part["text"] = simulate_antigravity_system_obfuscation(
                            part["text"], patterns, words
                        )
    return cloned


def _extract_auditable_text_blocks(payload: dict[str, Any]) -> list[tuple[str, str]]:
    """Extract (location, text) pairs from system/developer/user roles."""
    blocks: list[tuple[str, str]] = []
    if isinstance(payload.get("instructions"), str):
        blocks.append(("instructions", payload["instructions"]))
    if isinstance(payload.get("system"), str):
        blocks.append(("system", payload["system"]))
    elif isinstance(payload.get("system"), list):
        for idx, part in enumerate(payload["system"]):
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                blocks.append((f"system[{idx}]", part["text"]))
    for list_key in ("messages", "input"):
        items = payload.get(list_key)
        if not isinstance(items, list):
            continue
        for m_idx, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            if role not in {"system", "developer", "user"}:
                continue
            content = item.get("content")
            if isinstance(content, str):
                blocks.append((f"{list_key}[{m_idx}]({role})", content))
            elif isinstance(content, list):
                for p_idx, part in enumerate(content):
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        blocks.append(
                            (f"{list_key}[{m_idx}]({role})[{p_idx}]", part["text"])
                        )
    return blocks


def simulate_and_audit_request(
    path: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    lane: str,
    admission: dict[str, Any] | None = None,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run full admission + CPA simulation, idempotence check, and leak audit."""
    adm = admission or load_admission_module()
    pol = policy or load_policy_module()
    filter_headers = adm["filter_upstream_request_headers"]
    neutralize_text = adm["neutralize_agent_identity_text"]

    raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )

    # Pass 1
    out_headers_1 = filter_headers(headers, lane)
    out_bytes_1, stats_1 = neutralize_text(path, raw_bytes, lane)
    out_payload_1 = json.loads(out_bytes_1.decode("utf-8"))
    if lane == "antigravity-oauth":
        out_payload_1 = _apply_antigravity_system_layer(out_payload_1, pol)
        out_bytes_1 = json.dumps(
            out_payload_1, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")

    # Pass 2 (idempotence check: f(f(x)) == f(x))
    out_headers_2 = filter_headers(out_headers_1, lane)
    out_bytes_2, stats_2 = neutralize_text(path, out_bytes_1, lane)
    out_payload_2 = json.loads(out_bytes_2.decode("utf-8"))
    if lane == "antigravity-oauth":
        out_payload_2 = _apply_antigravity_system_layer(out_payload_2, pol)
        out_bytes_2 = json.dumps(
            out_payload_2, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")

    idempotent = out_bytes_1 == out_bytes_2 and out_headers_1 == out_headers_2

    # Leak audit
    leaks: list[dict[str, str]] = []
    forbidden_prefixes = _FORBIDDEN_HEADERS_BY_LANE.get(lane, ())
    for h_key in out_headers_1:
        lower = h_key.lower()
        if any(
            lower == pref if not pref.endswith("-") else lower.startswith(pref)
            for pref in forbidden_prefixes
        ):
            leaks.append({"kind": "header", "rule": lower, "location": h_key})

    for loc, text in _extract_auditable_text_blocks(out_payload_1):
        for rule_name, pattern in _LEAK_CHECKS_BY_LANE.get(lane, ()):
            if pattern.search(text):
                leaks.append({"kind": "text", "rule": rule_name, "location": loc})

    return {
        "lane": lane,
        "path": path,
        "idempotent": idempotent,
        "pass1_stats": stats_1,
        "pass2_stats": stats_2,
        "filtered_header_names": sorted(out_headers_1.keys()),
        "leak_count": len(leaks),
        "leaks": leaks,
        "output_payload": out_payload_1,
    }


def summarize_request_shape(
    headers: dict[str, str], payload: dict[str, Any]
) -> dict[str, Any]:
    """Build a redacted structural fingerprint for client pre-upgrade diffing."""
    tools = payload.get("tools")
    tool_names: list[str] = []
    if isinstance(tools, list):
        for tool in tools:
            if not isinstance(tool, dict):
                continue
            name = tool.get("name")
            if not name and isinstance(tool.get("function"), dict):
                name = tool["function"].get("name")
            if isinstance(name, str):
                tool_names.append(name)
    return {
        "header_names": sorted(k.lower() for k in headers),
        "top_level_keys": sorted(payload.keys()),
        "tool_names": sorted(set(tool_names)),
    }


def diff_request_shapes(
    baseline: dict[str, Any], current: dict[str, Any]
) -> dict[str, dict[str, list[str]]]:
    """Compare two request shape summaries for pre-upgrade review."""
    diff: dict[str, dict[str, list[str]]] = {}
    for field in ("header_names", "top_level_keys", "tool_names"):
        old_set = set(baseline.get(field, []))
        new_set = set(current.get(field, []))
        added = sorted(new_set - old_set)
        removed = sorted(old_set - new_set)
        if added or removed:
            diff[field] = {"added": added, "removed": removed}
    return diff


def redact_headers(headers: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in headers.items():
        if key.lower() in _REDACTED_HEADERS:
            out[key] = "<REDACTED>"
        else:
            out[key] = value
    return out


def capture_loopback_request(port: int, output_path: Path) -> dict[str, Any]:
    """Listen on 127.0.0.1:<port>, capture one request with zero external egress."""
    captured: dict[str, Any] = {}

    class CaptureHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            captured["path"] = self.path
            captured["headers"] = redact_headers(dict(self.headers.items()))
            try:
                captured["payload"] = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                captured["payload"] = {}
            reply = json.dumps(
                {
                    "id": "offline-capture-mock",
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "text", "text": "captured_offline"}],
                    "stop_reason": "end_turn",
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", port), CaptureHandler)
    try:
        server.handle_request()
    finally:
        server.server_close()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(captured, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return captured


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Offline CPA Go RE2 validator, payload leak auditor, and loopback capture gate."
    )
    parser.add_argument(
        "--validate-policy-re2",
        action="store_true",
        help="Validate all regex rules in scripts/remote/cpa_policy.py using real Go RE2.",
    )
    parser.add_argument(
        "--config-yaml",
        type=Path,
        help="Optional CPA config.yaml to include in Go RE2 validation.",
    )
    parser.add_argument(
        "--capture-loopback",
        action="store_true",
        help="Capture one local client request on 127.0.0.1 (zero external AI calls).",
    )
    parser.add_argument("--port", type=int, default=18318)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--audit-file", type=Path)
    parser.add_argument("--lane", type=str, default="antigravity-oauth")
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args(argv)

    if args.capture_loopback:
        if not args.output:
            parser.error("--capture-loopback requires --output")
        captured = capture_loopback_request(args.port, args.output)
        shape = summarize_request_shape(
            captured.get("headers", {}), captured.get("payload", {})
        )
        print(json.dumps({"captured_path": str(args.output), "shape": shape}, indent=2))
        return 0

    exit_code = 0
    if args.validate_policy_re2 or args.config_yaml:
        policy = load_policy_module() if args.validate_policy_re2 else None
        config_data = (
            yaml.safe_load(args.config_yaml.read_text(encoding="utf-8"))
            if args.config_yaml
            else None
        )
        items = collect_policy_regex_items(policy=policy, config_data=config_data)
        re2_result = validate_go_re2_patterns(items)
        print(json.dumps(re2_result, ensure_ascii=False, indent=2))
        if re2_result.get("failures"):
            exit_code = 1

    if args.audit_file:
        fixture = json.loads(args.audit_file.read_text(encoding="utf-8"))
        report = simulate_and_audit_request(
            path=fixture.get("path", "/v1/messages"),
            headers=fixture.get("headers", {}),
            payload=fixture.get("payload", {}),
            lane=args.lane,
        )
        current_shape = summarize_request_shape(
            fixture.get("headers", {}), fixture.get("payload", {})
        )
        summary: dict[str, Any] = {
            "lane": report["lane"],
            "idempotent": report["idempotent"],
            "leak_count": report["leak_count"],
            "leaks": report["leaks"],
            "pass1_stats": report["pass1_stats"],
            "pass2_stats": report["pass2_stats"],
            "shape": current_shape,
        }
        if args.baseline:
            base_fixture = json.loads(args.baseline.read_text(encoding="utf-8"))
            base_shape = summarize_request_shape(
                base_fixture.get("headers", {}), base_fixture.get("payload", {})
            )
            summary["shape_diff"] = diff_request_shapes(base_shape, current_shape)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        if report["leak_count"] > 0 or not report["idempotent"]:
            exit_code = 1

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
