"""Offline Go RE2 validator, payload leak auditor, and loopback capture gate for CPA."""

from __future__ import annotations

import argparse
import json
import functools
import hashlib
import socket
import threading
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


def audit_source_fingerprint() -> dict[str, str]:
    """Bind capture-time results to the sanitizer, policy and independent auditor."""
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (Path(__file__), CPA_POLICY_PATH, CPA_ADMISSION_PATH)
    }


def receipt_source_status(receipt: dict[str, Any]) -> dict[str, Any]:
    recorded = receipt.get("audit_sources")
    current = audit_source_fingerprint()
    return {
        "current": recorded == current,
        "reason": (
            "matched"
            if recorded == current
            else "missing_source_fingerprint"
            if recorded is None
            else "source_changed"
        ),
    }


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

_AUDIT_ZERO_WIDTH_CHARS = re.compile(r"[\u034f\u200b-\u200d\u2060\ufeff\u00ad]+")
_AUDIT_NON_ASCII_SPACES = re.compile(r"[\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]")


def _normalize_audit_text(text: str) -> str:
    text = _AUDIT_ZERO_WIDTH_CHARS.sub("", text)
    return _AUDIT_NON_ASCII_SPACES.sub(" ", text)


def _find_audit_inline_code_close(text: str, start: int, width: int) -> int:
    pos = start
    length = len(text)
    while pos < length:
        idx = text.find("`", pos)
        if idx < 0:
            return -1
        run_end = idx
        while run_end < length and text[run_end] == "`":
            run_end += 1
        if run_end - idx == width:
            return run_end
        pos = run_end
    return -1


def _iter_markdown_prose_segments(text: str) -> list[tuple[bool, str]]:
    """Split text into prose outside Markdown code fences/spans independently of admission."""
    segments: list[tuple[bool, str]] = []
    plain_start = 0
    cursor = 0
    length = len(text)
    while cursor < length:
        if text[cursor] not in "`~":
            cursor += 1
            continue
        char = text[cursor]
        end = cursor
        while end < length and text[end] == char:
            end += 1
        width = end - cursor
        line_start = text.rfind("\n", 0, cursor) + 1
        fenced = width >= 3 and not text[line_start:cursor].strip()
        if char == "~" and not fenced:
            cursor = end
            continue
        if fenced:
            closing = re.search(
                r"(?m)^[ \t]{0,3}"
                + re.escape(char)
                + "{"
                + str(width)
                + r",}[ \t]*\r?$",
                text[end:],
            )
            protected_end = length if closing is None else end + closing.end()
        else:
            protected_end = _find_audit_inline_code_close(text, end, width)
            if protected_end < 0:
                cursor = end
                continue
        if cursor > plain_start:
            midline = bool(plain_start and text[plain_start - 1] not in "\r\n")
            segments.append((midline, text[plain_start:cursor]))
        cursor = protected_end
        plain_start = cursor
    if plain_start < length:
        midline = bool(plain_start and text[plain_start - 1] not in "\r\n")
        segments.append((midline, text[plain_start:length]))
    return segments


_COMMON_EMPTY_METADATA_SHELL = re.compile(
    r"<(system-reminder|billing-header|claude-code-attribution)>"
    r"[ \t\r\n\u034f\u00a0\u1680\u2000-\u200d\u202f\u205f\u2060\u3000\ufeff\u00ad]*</\1>",
    re.IGNORECASE,
)
_COMMON_BILLING_HEADER_LEAK = re.compile(
    r"x-anthropic-billing-header\s*:\s*cc_version=", re.IGNORECASE
)
_COMMON_CLAUDE_CODE_IDENTITY_LEAK = re.compile(
    r"(?m)^[ \t]*you are (?:claude code, anthropic['\u2019]s official cli|"
    r"a claude agent,\s*built on anthropic)",
    re.IGNORECASE,
)
_COMMON_CODEX_IDENTITY_LEAK = re.compile(
    r"(?m)^[ \t]*you are (?:a coding agent running in (?:the )?codex cli|(?:an? )?codex\b)",
    re.IGNORECASE,
)
_COMMON_DEEPSEEK_HARNESS_LEAK = re.compile(
    r"(?m)^[ \t]*you are deepseek harness\b", re.IGNORECASE
)
_COMMON_ZCODE_OPENCODE_LEAK = re.compile(
    r"(?m)^[ \t]*you are (?:an? )?(?:zcode|opencode)\b",
    re.IGNORECASE,
)
_COMMON_ZCODE_WORKBUDDY_LEAK = re.compile(
    r"(?m)^[ \t]*(?:you are (?:an? )?(?:zcode|(?:codebuddy|workbuddy)(?:[ \t]+code)?|opencode)"
    r"|you are a coding assistant[ \t]+code)\b",
    re.IGNORECASE,
)
_COMMON_ANTIGRAVITY_IDENTITY_LEAK = re.compile(
    r"(?m)^[ \t]*you are antigravity,\s*a powerful agentic ai",
    re.IGNORECASE,
)
_COMMON_TRAE_IDENTITY_LEAK = re.compile(
    r"(?m)^[ \t]*you are (?:an? )?trae\b",
    re.IGNORECASE,
)

_LEAK_CHECKS_BY_LANE: dict[str, tuple[tuple[str, re.Pattern[str]], ...]] = {
    "antigravity-oauth": (
        ("claude_billing_header", _COMMON_BILLING_HEADER_LEAK),
        ("claude_code_identity", _COMMON_CLAUDE_CODE_IDENTITY_LEAK),
        ("codex_cli_identity", _COMMON_CODEX_IDENTITY_LEAK),
        (
            "codex_second_identity_line",
            re.compile(r"(?m)^[ \t]*as codex, you are\b", re.IGNORECASE),
        ),
        ("deepseek_harness_phrase", _COMMON_DEEPSEEK_HARNESS_LEAK),
        ("zcode_workbuddy_identity", _COMMON_ZCODE_WORKBUDDY_LEAK),
        ("trae_identity", _COMMON_TRAE_IDENTITY_LEAK),
        ("empty_metadata_shell", _COMMON_EMPTY_METADATA_SHELL),
    ),
    "chatgpt-oauth": (
        ("claude_billing_header", _COMMON_BILLING_HEADER_LEAK),
        ("empty_metadata_shell", _COMMON_EMPTY_METADATA_SHELL),
    ),
    "workbuddy-oauth": (
        ("claude_billing_header", _COMMON_BILLING_HEADER_LEAK),
        ("claude_code_identity", _COMMON_CLAUDE_CODE_IDENTITY_LEAK),
        ("codex_cli_identity", _COMMON_CODEX_IDENTITY_LEAK),
        ("deepseek_harness_phrase", _COMMON_DEEPSEEK_HARNESS_LEAK),
        ("zcode_opencode_identity", _COMMON_ZCODE_OPENCODE_LEAK),
        ("antigravity_identity", _COMMON_ANTIGRAVITY_IDENTITY_LEAK),
        ("trae_identity", _COMMON_TRAE_IDENTITY_LEAK),
        ("empty_metadata_shell", _COMMON_EMPTY_METADATA_SHELL),
    ),
    "traework-oauth": (
        ("claude_billing_header", _COMMON_BILLING_HEADER_LEAK),
        ("claude_code_identity", _COMMON_CLAUDE_CODE_IDENTITY_LEAK),
        ("codex_cli_identity", _COMMON_CODEX_IDENTITY_LEAK),
        ("deepseek_harness_phrase", _COMMON_DEEPSEEK_HARNESS_LEAK),
        ("zcode_workbuddy_identity", _COMMON_ZCODE_WORKBUDDY_LEAK),
        ("antigravity_identity", _COMMON_ANTIGRAVITY_IDENTITY_LEAK),
        ("empty_metadata_shell", _COMMON_EMPTY_METADATA_SHELL),
    ),
    "zcode-start-plan": (
        ("claude_billing_header", _COMMON_BILLING_HEADER_LEAK),
        ("claude_code_identity", _COMMON_CLAUDE_CODE_IDENTITY_LEAK),
        ("codex_cli_identity", _COMMON_CODEX_IDENTITY_LEAK),
        ("deepseek_harness_phrase", _COMMON_DEEPSEEK_HARNESS_LEAK),
        ("zcode_workbuddy_identity", _COMMON_ZCODE_WORKBUDDY_LEAK),
        ("antigravity_identity", _COMMON_ANTIGRAVITY_IDENTITY_LEAK),
        ("trae_identity", _COMMON_TRAE_IDENTITY_LEAK),
        ("empty_metadata_shell", _COMMON_EMPTY_METADATA_SHELL),
    ),
    "zhipu-coding-plan": (
        ("claude_billing_header", _COMMON_BILLING_HEADER_LEAK),
        ("claude_code_identity", _COMMON_CLAUDE_CODE_IDENTITY_LEAK),
        ("codex_cli_identity", _COMMON_CODEX_IDENTITY_LEAK),
        ("deepseek_harness_phrase", _COMMON_DEEPSEEK_HARNESS_LEAK),
        ("zcode_workbuddy_identity", _COMMON_ZCODE_WORKBUDDY_LEAK),
        ("antigravity_identity", _COMMON_ANTIGRAVITY_IDENTITY_LEAK),
        ("trae_identity", _COMMON_TRAE_IDENTITY_LEAK),
        ("empty_metadata_shell", _COMMON_EMPTY_METADATA_SHELL),
    ),
}

_LEAK_CHECKS_BY_LANE["workbuddy-intl-oauth"] = _LEAK_CHECKS_BY_LANE["workbuddy-oauth"]
_SUPPORTED_LANES = frozenset((*_LEAK_CHECKS_BY_LANE, "chatgpt-oauth", "claude-oauth"))

_NON_CLAUDE_ALLOWED_ANTHROPIC_HEADERS = frozenset({"anthropic-version"})

_CLIENT_ATTRIBUTION_HEADERS = (
    "cf-connecting-ip",
    "cf-ipcountry",
    "cf-ray",
    "cf-visitor",
    "http-referer",
    "origin",
    "referer",
    "sec-ch-ua",
    "sec-fetch-",
    "true-client-ip",
    "x-client-ip",
    "x-cluster-client-ip",
    "x-cockpit-instance-id",
    "x-original-forwarded-for",
    "x-title",
)

_FORBIDDEN_HEADERS_BY_LANE: dict[str, tuple[str, ...]] = {
    "chatgpt-oauth": (
        *_CLIENT_ATTRIBUTION_HEADERS,
        "anthropic-",
        "x-anthropic-",
        "x-claude-",
        "x-codebuddy-",
        "x-gemini-",
        "x-goog-",
        "x-opencode-",
        "x-stainless-",
        "x-trae-",
        "x-workbuddy-",
        "x-zcode-",
        "x-app",
    ),
    "antigravity-oauth": (
        *_CLIENT_ATTRIBUTION_HEADERS,
        "openai-beta",
        "openai-organization",
        "openai-project",
        "x-anthropic-",
        "x-app",
        "x-claude-",
        "x-codebuddy-",
        "x-opencode-",
        "x-stainless-",
        "x-trae-",
        "x-workbuddy-",
        "x-zcode-",
        "x-codex-",
        "x-openai-internal-",
    ),
    "workbuddy-oauth": (
        *_CLIENT_ATTRIBUTION_HEADERS,
        "openai-beta",
        "openai-organization",
        "openai-project",
        "x-anthropic-",
        "x-app",
        "x-claude-",
        "x-gemini-",
        "x-goog-",
        "x-opencode-",
        "x-stainless-",
        "x-trae-",
        "x-zcode-",
        "x-codex-",
        "x-openai-internal-",
    ),
    "workbuddy-intl-oauth": (
        *_CLIENT_ATTRIBUTION_HEADERS,
        "openai-beta",
        "openai-organization",
        "openai-project",
        "x-anthropic-",
        "x-app",
        "x-claude-",
        "x-gemini-",
        "x-goog-",
        "x-opencode-",
        "x-stainless-",
        "x-trae-",
        "x-zcode-",
        "x-codex-",
        "x-openai-internal-",
    ),
    "traework-oauth": (
        *_CLIENT_ATTRIBUTION_HEADERS,
        "openai-beta",
        "openai-organization",
        "openai-project",
        "x-anthropic-",
        "x-app",
        "x-claude-",
        "x-codebuddy-",
        "x-gemini-",
        "x-goog-",
        "x-opencode-",
        "x-stainless-",
        "x-workbuddy-",
        "x-zcode-",
        "x-codex-",
        "x-openai-internal-",
    ),
    "zcode-start-plan": (
        *_CLIENT_ATTRIBUTION_HEADERS,
        "openai-beta",
        "openai-organization",
        "openai-project",
        "x-anthropic-",
        "x-app",
        "x-claude-",
        "x-codebuddy-",
        "x-gemini-",
        "x-goog-",
        "x-opencode-",
        "x-stainless-",
        "x-trae-",
        "x-workbuddy-",
        "x-codex-",
        "x-openai-internal-",
    ),
    "zhipu-coding-plan": (
        *_CLIENT_ATTRIBUTION_HEADERS,
        "openai-beta",
        "openai-organization",
        "openai-project",
        "x-anthropic-",
        "x-app",
        "x-claude-",
        "x-codebuddy-",
        "x-gemini-",
        "x-goog-",
        "x-opencode-",
        "x-stainless-",
        "x-trae-",
        "x-workbuddy-",
        "x-zcode-",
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
        api_keys_cfg = config_data.get("api-keys", {})
        if isinstance(api_keys_cfg, dict):
            for provider_key, groups in api_keys_cfg.items():
                if not isinstance(groups, list):
                    continue
                for g_idx, group in enumerate(groups):
                    if not isinstance(group, dict):
                        continue
                    for r_idx, rule in enumerate(
                        group.get("request-scoped-errors") or []
                    ):
                        if not isinstance(rule, dict):
                            continue
                        for p_idx, pat in enumerate(rule.get("match-regexr") or []):
                            if isinstance(pat, str):
                                items.append(
                                    {
                                        "label": (
                                            f"config.api-keys.{provider_key}[{g_idx}]"
                                            f".request-scoped-errors[{r_idx}]"
                                            f".match-regexr[{p_idx}]"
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


_GO_MATCHER_SRC = r"""package main

import (
	"encoding/json"
	"fmt"
	"os"
	"regexp"
	"sort"
	"strings"
	"unicode/utf8"
)

type Rule struct {
	Pattern     string `json:"pattern"`
	Replacement string `json:"replacement"`
}
type Input struct {
	Text     string            `json:"text"`
	Patterns []Rule            `json:"patterns"`
	Words    map[string]string `json:"words"`
}
type Span struct {
	start, end  int
	replacement string
}

func main() {
	var in Input
	if err := json.NewDecoder(os.Stdin).Decode(&in); err != nil {
		panic(err)
	}
	spans := []Span{}
	overlaps := func(a, b Span) bool {
		if a.start == a.end {
			return b.start <= a.start && a.start <= b.end
		}
		if b.start == b.end {
			return a.start <= b.start && b.start <= a.end
		}
		return a.start < b.end && b.start < a.end
	}
	// Source-derived from CLIProxyAPI v8.1.13 collectPatternSpans: all rules
	// match original text; earlier spans win, except enclosing empty deletions.
	for _, rule := range in.Patterns {
		re, err := regexp.Compile(rule.Pattern)
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		accepted := []Span{}
		removed := map[int]bool{}
		for _, idx := range re.FindAllStringSubmatchIndex(in.Text, -1) {
			c := Span{idx[0], idx[1], string(re.ExpandString(nil, rule.Replacement, in.Text, idx))}
			if c.start == c.end && c.replacement == "" {
				continue
			}
			conflict := false
			subsumed := []int{}
			for j, old := range spans {
				if removed[j] || !overlaps(c, old) {
					continue
				}
				if c.replacement == "" && old.replacement == "" && c.start <= old.start && old.end <= c.end {
					subsumed = append(subsumed, j)
				} else {
					conflict = true
					break
				}
			}
			if conflict {
				continue
			}
			for _, j := range subsumed {
				removed[j] = true
			}
			accepted = append(accepted, c)
		}
		kept := []Span{}
		for j, old := range spans {
			if !removed[j] {
				kept = append(kept, old)
			}
		}
		spans = append(kept, accepted...)
		sort.SliceStable(spans, func(i, j int) bool {
			if spans[i].start == spans[j].start {
				return spans[i].end < spans[j].end
			}
			return spans[i].start < spans[j].start
		})
	}
	rawKeys := []string{}
	for k := range in.Words {
		rawKeys = append(rawKeys, k)
	}
	sort.Strings(rawKeys)
	exact := map[string]string{}
	lower := map[string]string{}
	keys := []string{}
	seen := map[string]bool{}
	for _, raw := range rawKeys {
		k := strings.TrimSpace(raw)
		if k == "" {
			continue
		}
		if _, ok := exact[k]; !ok || raw == k {
			exact[k] = in.Words[raw]
		}
		l := strings.ToLower(k)
		if _, ok := lower[l]; !ok {
			lower[l] = in.Words[raw]
		}
		if !seen[l] {
			keys = append(keys, k)
			seen[l] = true
		}
	}
	sort.SliceStable(keys, func(i, j int) bool {
		a, b := keys[i], keys[j]
		if utf8.RuneCountInString(a) != utf8.RuneCountInString(b) {
			return utf8.RuneCountInString(a) > utf8.RuneCountInString(b)
		}
		if len(a) != len(b) {
			return len(a) > len(b)
		}
		return strings.ToLower(a) < strings.ToLower(b)
	})
	apply := func(s string) string { return s }
	if len(keys) > 0 {
		escaped := []string{}
		for _, k := range keys {
			escaped = append(escaped, regexp.QuoteMeta(k))
		}
		re := regexp.MustCompile("(?i:" + strings.Join(escaped, "|") + ")")
		apply = func(s string) string {
			return re.ReplaceAllStringFunc(s, func(m string) string {
				if v, ok := exact[m]; ok {
					return v
				}
				if v, ok := lower[strings.ToLower(m)]; ok {
					return v
				}
				for _, k := range keys {
					if strings.EqualFold(k, m) {
						return exact[k]
					}
				}
				return m
			})
		}
	}
	var out strings.Builder
	last := 0
	for _, span := range spans {
		out.WriteString(apply(in.Text[last:span.start]))
		out.WriteString(span.replacement)
		last = span.end
	}
	out.WriteString(apply(in.Text[last:]))
	json.NewEncoder(os.Stdout).Encode(map[string]string{"output": out.String(), "engine": "go-re2-source-derived-v8.1.13"})
}
"""


@functools.lru_cache(maxsize=1)
def _go_matcher_binary() -> tuple[tempfile.TemporaryDirectory[str], str]:
    """Build an offline standard-library-only fixture, never executing reference code."""
    go = shutil.which("go")
    if not go:
        raise RuntimeError("Go toolchain is required for native matcher execution")
    tmp = tempfile.TemporaryDirectory(prefix="cpa-go-matcher-")
    root = Path(tmp.name)
    source = root / "main.go"
    source.write_text(_GO_MATCHER_SRC, encoding="utf-8")
    binary = root / "matcher.exe"
    # A cold build of this regexp-heavy fixture takes a few seconds alone. The
    # cache is per process, so each parallel test worker builds its own copy,
    # and on a loaded Windows runner two of them exceeded 60 s together
    # (CI run 47396212830). The timeout bounds this build step only; it does
    # not wait on any behavior under test.
    proc = subprocess.run(
        [go, "build", "-o", str(binary), str(source)],
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    if proc.returncode:
        tmp.cleanup()
        raise RuntimeError(f"Go matcher fixture build failed: {proc.stderr.strip()}")
    return tmp, str(binary)


def simulate_antigravity_system_obfuscation(
    text: str,
    patterns_replace: list[dict[str, str]],
    words_replace: dict[str, str],
) -> str:
    """Execute the v8.1.13 source-derived span algorithm with real Go regexp.

    This fixture covers configured replacements, not the upstream executor,
    translator or sensitive-word obfuscation (the managed word list is empty).
    """
    if not text:
        return text
    _, binary = _go_matcher_binary()
    proc = subprocess.run(
        [binary],
        input=json.dumps(
            {"text": text, "patterns": patterns_replace, "words": words_replace}
        ),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
        check=False,
    )
    if proc.returncode:
        raise RuntimeError(f"Go matcher execution failed: {proc.stderr.strip()}")
    return str(json.loads(proc.stdout)["output"])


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
    if isinstance(payload.get("input"), str):
        blocks.append(("input(user)", payload["input"]))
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
    gemini_containers: list[tuple[str, dict[str, Any]]] = [("", payload)]
    if isinstance(payload.get("request"), dict):
        gemini_containers.append(("request.", payload["request"]))
    for prefix, container in gemini_containers:
        for sys_key in ("systemInstruction", "system_instruction"):
            sys_val = container.get(sys_key)
            if isinstance(sys_val, str):
                blocks.append((f"{prefix}{sys_key}", sys_val))
            elif isinstance(sys_val, dict) and isinstance(sys_val.get("parts"), list):
                for p_idx, part in enumerate(sys_val["parts"]):
                    if (
                        isinstance(part, dict)
                        and isinstance(part.get("text"), str)
                        and not part.get("thought")
                        and "thoughtSignature" not in part
                        and "thought_signature" not in part
                    ):
                        blocks.append(
                            (f"{prefix}{sys_key}.parts[{p_idx}]", part["text"])
                        )
        contents = container.get("contents")
        if isinstance(contents, list):
            for c_idx, item in enumerate(contents):
                if not isinstance(item, dict):
                    continue
                role = item.get("role")
                if role not in (None, "user"):
                    continue
                parts = item.get("parts")
                if isinstance(parts, list):
                    for p_idx, part in enumerate(parts):
                        if (
                            isinstance(part, dict)
                            and isinstance(part.get("text"), str)
                            and not part.get("thought")
                            and "thoughtSignature" not in part
                            and "thought_signature" not in part
                        ):
                            blocks.append(
                                (
                                    f"{prefix}contents[{c_idx}](user).parts[{p_idx}]",
                                    part["text"],
                                )
                            )
    return blocks


def _is_leaked_client_identity_header_value(
    lane: str, value: str, adm: dict[str, Any]
) -> bool:
    if lane == "chatgpt-oauth":
        return not bool(adm["_is_official_codex_header_value"](value))
    if lane == "antigravity-oauth":
        return not bool(adm["_is_official_antigravity_header_value"](value))
    if lane in {"workbuddy-oauth", "workbuddy-intl-oauth"}:
        return not bool(adm["_is_official_workbuddy_header_value"](value)) and bool(
            adm["_is_foreign_agent_header_value"](value)
        )
    if lane == "traework-oauth":
        return not bool(adm["_is_official_traework_header_value"](value))
    if lane == "zcode-start-plan":
        return not bool(adm["_is_official_zcode_header_value"](value)) and bool(
            adm["_is_foreign_agent_header_value"](value)
        )
    if lane == "zhipu-coding-plan":
        return bool(adm["_is_foreign_agent_header_value"](value))
    return False


def _lookup_nested_or_flat(
    data: dict[str, Any], *paths: tuple[str, ...]
) -> tuple[bool, Any]:
    for path in paths:
        cur: Any = data
        found = True
        for key in path:
            if isinstance(cur, dict) and key in cur:
                cur = cur[key]
            else:
                found = False
                break
        if found:
            return True, cur
    return False, None


def _is_omitempty_zero_value(value: Any) -> bool:
    return value in (0, False, "", [], {})


def compare_management_memory_policy(
    mgmt_config: dict[str, Any],
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare CPA management-API memory config against expected 429 defense policy.

    Handles Go `omitempty` semantics (absent key equals 0/false/empty list/map)
    and never echoes secrets or the full config payload.
    """
    pol = policy or load_policy_module()
    expected_paths = pol["EXPECTED_CONFIG_PATHS"]
    expected_routing = pol["EXPECTED_ROUTING"]
    expected_rse = pol["EXPECTED_OAUTH_REQUEST_SCOPED_ERRORS"]

    checks: list[tuple[str, Any, tuple[tuple[str, ...], ...]]] = [
        (
            "routing.retry.request-retry",
            expected_paths[("routing", "retry", "request-retry")],
            (("routing", "retry", "request-retry"), ("request-retry",)),
        ),
        (
            "routing.retry.max-retry-credentials",
            expected_paths[("routing", "retry", "max-retry-credentials")],
            (
                ("routing", "retry", "max-retry-credentials"),
                ("max-retry-credentials",),
            ),
        ),
        (
            "routing.cooldown.transient-error-cooldown-seconds",
            expected_paths[("routing", "cooldown", "transient-error-cooldown-seconds")],
            (
                ("routing", "cooldown", "transient-error-cooldown-seconds"),
                ("transient-error-cooldown-seconds",),
            ),
        ),
        (
            "requests.streaming.bootstrap-retries",
            expected_paths[("requests", "streaming", "bootstrap-retries")],
            (
                ("requests", "streaming", "bootstrap-retries"),
                ("streaming", "bootstrap-retries"),
            ),
        ),
        (
            "routing.strategy",
            expected_routing["strategy"],
            (("routing", "strategy"),),
        ),
        (
            "routing.session-affinity",
            expected_routing["session-affinity"],
            (("routing", "session-affinity"),),
        ),
        (
            "routing.session-affinity-ttl",
            expected_routing["session-affinity-ttl"],
            (("routing", "session-affinity-ttl"),),
        ),
        (
            "routing.session-affinity-rebind-on",
            expected_routing["session-affinity-rebind-on"],
            (("routing", "session-affinity-rebind-on"),),
        ),
        (
            "routing.session-affinity-subagents",
            expected_routing["session-affinity-subagents"],
            (("routing", "session-affinity-subagents"),),
        ),
        (
            "oauth.providers.antigravity.tos-pause-window",
            expected_paths[("oauth", "providers", "antigravity", "tos-pause-window")],
            (
                ("oauth", "providers", "antigravity", "tos-pause-window"),
                ("antigravity", "tos-pause-window"),
            ),
        ),
        (
            "oauth.providers.antigravity.per-credential-daily-cap",
            expected_paths[
                ("oauth", "providers", "antigravity", "per-credential-daily-cap")
            ],
            (
                ("oauth", "providers", "antigravity", "per-credential-daily-cap"),
                ("antigravity", "per-credential-daily-cap"),
            ),
        ),
        (
            "oauth.providers.antigravity.refresh-mode",
            expected_paths[("oauth", "providers", "antigravity", "refresh-mode")],
            (
                ("oauth", "providers", "antigravity", "refresh-mode"),
                ("antigravity", "refresh-mode"),
            ),
        ),
        (
            "oauth.providers.antigravity.gzip-request-min-bytes",
            expected_paths[
                ("oauth", "providers", "antigravity", "gzip-request-min-bytes")
            ],
            (
                ("oauth", "providers", "antigravity", "gzip-request-min-bytes"),
                ("antigravity", "gzip-request-min-bytes"),
            ),
        ),
        (
            "oauth.providers.antigravity.connection-pool.enabled",
            expected_paths[
                ("oauth", "providers", "antigravity", "connection-pool", "enabled")
            ],
            (
                ("oauth", "providers", "antigravity", "connection-pool", "enabled"),
                ("antigravity", "connection-pool", "enabled"),
            ),
        ),
        (
            "oauth.providers.antigravity.connection-pool.idle-conn-timeout",
            expected_paths[
                (
                    "oauth",
                    "providers",
                    "antigravity",
                    "connection-pool",
                    "idle-conn-timeout",
                )
            ],
            (
                (
                    "oauth",
                    "providers",
                    "antigravity",
                    "connection-pool",
                    "idle-conn-timeout",
                ),
                ("antigravity", "connection-pool", "idle-conn-timeout"),
            ),
        ),
        (
            "oauth.providers.antigravity.connection-pool.max-idle-conns-per-host",
            expected_paths[
                (
                    "oauth",
                    "providers",
                    "antigravity",
                    "connection-pool",
                    "max-idle-conns-per-host",
                )
            ],
            (
                (
                    "oauth",
                    "providers",
                    "antigravity",
                    "connection-pool",
                    "max-idle-conns-per-host",
                ),
                ("antigravity", "connection-pool", "max-idle-conns-per-host"),
            ),
        ),
        (
            "oauth.providers.antigravity.sensitive-words",
            expected_paths[("oauth", "providers", "antigravity", "sensitive-words")],
            (
                ("oauth", "providers", "antigravity", "sensitive-words"),
                ("antigravity", "sensitive-words"),
            ),
        ),
        (
            "oauth.providers.antigravity.sensitive-words-replace",
            expected_paths[
                ("oauth", "providers", "antigravity", "sensitive-words-replace")
            ],
            (
                ("oauth", "providers", "antigravity", "sensitive-words-replace"),
                ("antigravity", "sensitive-words-replace"),
            ),
        ),
        (
            "oauth.providers.antigravity.sensitive-patterns-replace",
            expected_paths[
                ("oauth", "providers", "antigravity", "sensitive-patterns-replace")
            ],
            (
                ("oauth", "providers", "antigravity", "sensitive-patterns-replace"),
                ("antigravity", "sensitive-patterns-replace"),
            ),
        ),
    ]
    for channel, rules in expected_rse.items():
        checks.append(
            (
                f"oauth.request-scoped-errors.{channel}",
                rules,
                (
                    ("oauth", "request-scoped-errors", channel),
                    ("oauth-request-scoped-errors", channel),
                ),
            )
        )

    mismatches: list[dict[str, Any]] = []
    omitted_zero_keys: list[str] = []
    for label, expected_val, candidate_paths in checks:
        found, actual_val = _lookup_nested_or_flat(mgmt_config, *candidate_paths)
        if not found:
            if _is_omitempty_zero_value(expected_val):
                omitted_zero_keys.append(label)
                continue
            mismatches.append(
                {
                    "key": label,
                    "reason": "missing",
                    "expected": expected_val,
                }
            )
            continue
        if actual_val != expected_val:
            mismatches.append(
                {
                    "key": label,
                    "reason": "value_mismatch",
                    "expected": expected_val,
                    "actual": actual_val,
                }
            )
    return {
        "ok": not mismatches,
        "checked": len(checks),
        "omitted_zero_keys": omitted_zero_keys,
        "mismatches": mismatches,
    }


def simulate_and_audit_request(
    path: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    lane: str,
    admission: dict[str, Any] | None = None,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run full 3-step admission + CPA simulation, idempotence check, and leak audit."""
    if lane not in _SUPPORTED_LANES:
        raise ValueError(f"Unsupported audit lane: {lane}")
    adm = admission or load_admission_module()
    pol = policy or load_policy_module()
    filter_headers = adm["filter_upstream_request_headers"]
    strip_model_switch = adm["strip_antigravity_model_switch_items"]
    normalize_dev_context = adm["normalize_antigravity_developer_context"]
    neutralize_text = adm["neutralize_agent_identity_text"]

    raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )

    def run_pass(
        in_headers: dict[str, str], in_bytes: bytes
    ) -> tuple[dict[str, str], bytes, dict[str, Any], dict[str, Any]]:
        out_headers = filter_headers(in_headers, lane)
        stage_bytes, ms_stats = strip_model_switch(path, in_bytes, lane)
        stage_bytes, dev_stats = normalize_dev_context(path, stage_bytes, lane)
        stage_bytes, id_stats = neutralize_text(path, stage_bytes, lane)
        combined_stats: dict[str, Any] = dict(id_stats)
        if ms_stats:
            combined_stats["model_switch_stripped"] = ms_stats
        if dev_stats:
            combined_stats["developer_context_normalized"] = dev_stats
        out_payload = json.loads(stage_bytes.decode("utf-8"))
        if lane == "antigravity-oauth":
            out_payload = _apply_antigravity_system_layer(out_payload, pol)
            stage_bytes = json.dumps(
                out_payload, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
        return out_headers, stage_bytes, out_payload, combined_stats

    # Pass 1 & Pass 2 (idempotence check: f(f(x)) == f(x))
    out_headers_1, out_bytes_1, out_payload_1, stats_1 = run_pass(headers, raw_bytes)
    out_headers_2, out_bytes_2, _out_payload_2, stats_2 = run_pass(
        out_headers_1, out_bytes_1
    )

    idempotent = out_bytes_1 == out_bytes_2 and out_headers_1 == out_headers_2

    # Leak audit
    leaks: list[dict[str, str]] = []
    forbidden_prefixes = _FORBIDDEN_HEADERS_BY_LANE.get(lane, ())
    for h_key, h_val in out_headers_1.items():
        lower = h_key.lower()
        non_claude_anthropic_leak = (
            lane != "claude-oauth"
            and lane != "chatgpt-oauth"
            and lower.startswith("anthropic-")
            and lower not in _NON_CLAUDE_ALLOWED_ANTHROPIC_HEADERS
        )
        if non_claude_anthropic_leak or any(
            lower == pref if not pref.endswith("-") else lower.startswith(pref)
            for pref in forbidden_prefixes
        ):
            leaks.append({"kind": "header", "rule": lower, "location": h_key})
        elif lower in {
            "user-agent",
            "originator",
        } and _is_leaked_client_identity_header_value(lane, str(h_val), adm):
            leaks.append(
                {
                    "kind": "header_value",
                    "rule": f"foreign_{lower.replace('-', '_')}",
                    "location": h_key,
                }
            )

    if path.split("?", 1)[0].rstrip("/").endswith("/responses"):
        items = out_payload_1.get("input")
        if isinstance(items, list):
            for idx, item in enumerate(items):
                dev_text = adm["_model_switch_developer_text"](item)
                if dev_text is not None and (
                    dev_text.startswith("<model_switch>")
                    and dev_text.endswith("</model_switch>")
                ):
                    leaks.append(
                        {
                            "kind": "text",
                            "rule": "model_switch_developer_notice",
                            "location": f"input[{idx}](developer)",
                        }
                    )

    for loc, text in _extract_auditable_text_blocks(out_payload_1):
        # User-supplied examples are task data, not client identity metadata.
        # Keep the existing handoff carrier in scope, independently of the
        # production sanitizer's implementation.
        if "(user)" in loc and not text.lstrip().lower().startswith(
            "another language model started to solve this problem"
        ):
            continue
        normalized_full = _normalize_audit_text(text)
        prose_segments: list[str] | None = None
        for rule_name, pattern in _LEAK_CHECKS_BY_LANE.get(lane, ()):
            if rule_name in {"claude_billing_header", "empty_metadata_shell"}:
                if pattern.search(normalized_full):
                    leaks.append({"kind": "text", "rule": rule_name, "location": loc})
                continue
            # Judge identity leaks independently of the production sanitizer:
            # inspect only normalized Markdown prose outside code spans/fences.
            if prose_segments is None:
                prose_segments = [
                    ("\x00" if midline else "") + _normalize_audit_text(seg)
                    for midline, seg in _iter_markdown_prose_segments(text)
                ]
            if any(pattern.search(segment) for segment in prose_segments):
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
    """Build a redacted structural and prompt-template fingerprint for upgrade review.

    Only explicit system/developer/instructions content is hashed. Ordinary
    user/assistant turns are excluded. Dynamic values inside these templates
    still change the digest and require review; hashes do not establish that
    changed content is safe, nor persist its plaintext for later inspection.
    """
    prompt_templates: list[str] = []

    def add_template(location: str, content: Any) -> None:
        encoded = json.dumps(
            content, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )
        prompt_templates.append(
            location + ":" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        )

    for key in ("instructions", "system"):
        if key in payload:
            add_template(key, payload[key])
    for key in ("messages", "input"):
        items = payload.get(key)
        if not isinstance(items, list):
            continue
        template_index = 0
        for item in items:
            if (
                isinstance(item, dict)
                and item.get("role") in ("system", "developer")
                and item.get("type") in (None, "message")
            ):
                add_template(
                    f"{key}.prompt[{template_index}].{item['role']}",
                    item.get("content"),
                )
                template_index += 1
    tools = payload.get("tools")
    tool_names: list[str] = []
    tool_definitions: list[str] = []
    if isinstance(tools, list):
        for tool in tools:
            if not isinstance(tool, dict):
                continue
            name = tool.get("name")
            if not name and isinstance(tool.get("function"), dict):
                name = tool["function"].get("name")
            if isinstance(name, str):
                tool_names.append(name)
                encoded = json.dumps(
                    tool, sort_keys=True, ensure_ascii=False, separators=(",", ":")
                )
                tool_definitions.append(
                    name + ":" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()
                )
    field_shapes: set[str] = set()

    def walk(value: Any, location: str) -> None:
        if isinstance(value, dict):
            field_shapes.add(location + ":object")
            for key, child in value.items():
                walk(child, location + "." + key)
        elif isinstance(value, list):
            field_shapes.add(location + ":array")
            for child in value:
                walk(child, location + "[]")
        else:
            field_shapes.add(location + ":" + type(value).__name__)

    walk(payload, "$")
    return {
        "header_names": sorted(k.lower() for k in headers),
        "top_level_keys": sorted(payload.keys()),
        "tool_names": sorted(set(tool_names)),
        "tool_definitions": sorted(tool_definitions),
        "field_shapes": sorted(field_shapes),
        # An older structural-only baseline must require review even when the
        # current request contains no explicit prompt templates.
        "prompt_template_format": ["sha256-v1"],
        "prompt_templates": sorted(prompt_templates),
    }


def diff_request_shapes(
    baseline: dict[str, Any], current: dict[str, Any]
) -> dict[str, dict[str, list[str]]]:
    """Compare two request shape summaries for pre-upgrade review."""
    diff: dict[str, dict[str, list[str]]] = {}
    for field in (
        "header_names",
        "top_level_keys",
        "tool_names",
        "tool_definitions",
        "field_shapes",
        "prompt_template_format",
        "prompt_templates",
    ):
        old_set = set(baseline.get(field, []))
        new_set = set(current.get(field, []))
        added = sorted(new_set - old_set)
        removed = sorted(old_set - new_set)
        if added or removed:
            diff[field] = {"added": added, "removed": removed}
    return diff


def redact_headers(headers: dict[str, str]) -> dict[str, str]:
    """Persist names only: custom headers can carry secrets too."""
    return {key: "<REDACTED>" for key in headers}


def _audit_summary(report: dict[str, Any]) -> dict[str, Any]:
    return {
        key: report[key]
        for key in (
            "lane",
            "idempotent",
            "leak_count",
            "leaks",
            "pass1_stats",
            "pass2_stats",
        )
    }


def _shape_only_payload(payload: dict[str, Any]) -> dict[str, Any]:
    # Preserve top-level and tool-name compatibility for existing shape consumers.
    shape = summarize_request_shape({}, payload)
    out: dict[str, Any] = {key: None for key in shape["top_level_keys"]}
    if "tools" in out:
        out["tools"] = [{"name": name} for name in shape["tool_names"]]
    return out


def capture_loopback_request(
    port: int,
    output_path: Path,
    *,
    timeout_seconds: float = 30,
    max_body_bytes: int = 8 * 1024 * 1024,
) -> dict[str, Any]:
    """Capture once locally; audit in memory and save only a redacted receipt.

    The listener never forwards. Client-wide egress isolation is a caller duty.
    Returned payload is in memory only; the disk receipt cannot replay it.
    """
    if timeout_seconds <= 0 or max_body_bytes <= 0:
        raise ValueError("Capture limits must be positive")
    sources_before = audit_source_fingerprint()
    captured: dict[str, Any] = {}
    failure: list[str] = []

    class CaptureHandler(BaseHTTPRequestHandler):
        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(timeout_seconds)
            self.deadline = threading.Timer(timeout_seconds, self._expire)
            self.deadline.daemon = True
            self.deadline.start()

        def _expire(self) -> None:
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        def finish(self) -> None:
            self.deadline.cancel()
            super().finish()

        def do_POST(self) -> None:  # noqa: N802
            try:
                if self.headers.get("Transfer-Encoding"):
                    raise ValueError("Transfer-Encoding is unsupported")
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) != 1 or not lengths[0].isdigit():
                    raise ValueError("Exactly one valid Content-Length is required")
                length = int(lengths[0])
                if length <= 0 or length > max_body_bytes:
                    raise ValueError("Capture body exceeds allowed size")
                self.connection.settimeout(timeout_seconds)
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise ValueError("Incomplete capture body")

                def reject_constant(value: str) -> None:
                    raise ValueError("Non-JSON numeric constant")

                payload = json.loads(
                    raw.decode("utf-8"), parse_constant=reject_constant
                )
                if not isinstance(payload, dict):
                    raise ValueError("Capture payload must be a JSON object")
            except (ValueError, UnicodeDecodeError, OSError):
                failure.append("Invalid, incomplete or oversized capture request")
                self.send_error(400, "Capture rejected")
                return
            captured.update(
                {
                    "path": self.path.split("?", 1)[0],
                    "headers": dict(self.headers.items()),
                    "payload": payload,
                }
            )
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
    server.timeout = timeout_seconds
    try:
        server.handle_request()
    finally:
        server.server_close()
    if failure or not captured:
        raise ValueError(
            failure[0] if failure else "Capture timed out without a request"
        )
    reports = {
        lane: _audit_summary(
            simulate_and_audit_request(
                captured["path"], captured["headers"], captured["payload"], lane
            )
        )
        for lane in (
            "antigravity-oauth",
            "workbuddy-oauth",
            "workbuddy-intl-oauth",
            "traework-oauth",
            "zcode-start-plan",
            "zhipu-coding-plan",
            "chatgpt-oauth",
            "claude-oauth",
        )
    }
    if sources_before != audit_source_fingerprint():
        raise ValueError("Audit sources changed during capture; recapture required")
    receipt = {
        "capture_format": "redacted-audit-receipt-v1",
        "audit_sources": sources_before,
        "path": "/<REDACTED>",
        "headers": redact_headers(captured["headers"]),
        "payload": _shape_only_payload(captured["payload"]),
        "shape": summarize_request_shape(captured["headers"], captured["payload"]),
        "reports": reports,
        "scope": "listener has no forwarding; client-wide egress not verified",
        "native_matcher": "go-re2-source-derived-v8.1.13",
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    # Never overwrite an earlier receipt or leave a partial successful-looking file.
    with output_path.open("x", encoding="utf-8") as handle:
        json.dump(receipt, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    captured["headers"] = redact_headers(captured["headers"])
    captured["receipt"] = receipt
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
        help="Audit one local request in memory; save a redacted receipt. Caller isolates client egress.",
    )
    parser.add_argument("--capture-timeout", type=float, default=30)
    parser.add_argument("--max-body-bytes", type=int, default=8 * 1024 * 1024)
    parser.add_argument("--port", type=int, default=18318)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--audit-file", type=Path)
    parser.add_argument(
        "--lane", choices=sorted(_SUPPORTED_LANES), default="antigravity-oauth"
    )
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args(argv)

    if args.capture_loopback:
        if not args.output:
            parser.error("--capture-loopback requires --output")
        captured = capture_loopback_request(
            args.port,
            args.output,
            timeout_seconds=args.capture_timeout,
            max_body_bytes=args.max_body_bytes,
        )
        shape = summarize_request_shape(
            captured.get("headers", {}), captured.get("payload", {})
        )
        receipt = captured["receipt"]
        report = receipt["reports"].get(args.lane)
        if report is None:
            raise ValueError("Capture does not support the requested audit lane")
        capture_summary = {
            "captured_path": str(args.output),
            "shape": shape,
            "audit": report,
            "source": "capture-time audit receipt",
        }
        shape_changed = False
        if args.baseline:
            base_fixture = json.loads(args.baseline.read_text(encoding="utf-8"))
            base_shape = base_fixture.get("shape") or summarize_request_shape(
                base_fixture.get("headers", {}), base_fixture.get("payload", {})
            )
            shape_diff = diff_request_shapes(base_shape, shape)
            capture_summary["shape_diff"] = shape_diff
            shape_changed = bool(shape_diff)
        print(json.dumps(capture_summary, indent=2))
        return int(
            shape_changed or report["leak_count"] > 0 or not report["idempotent"]
        )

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
        if fixture.get("capture_format") == "redacted-audit-receipt-v1":
            report = fixture.get("reports", {}).get(args.lane)
            if not isinstance(report, dict):
                raise ValueError("Receipt does not contain the requested lane audit")
            current_shape = fixture["shape"]
            summary = {
                **report,
                "shape": current_shape,
                "source": "capture-time audit receipt",
                "source_status": receipt_source_status(fixture),
            }
            if not summary["source_status"]["current"]:
                exit_code = 1
        else:
            if not isinstance(fixture.get("payload"), dict):
                raise ValueError("Audit fixture requires a JSON payload object")
            report = simulate_and_audit_request(
                path=fixture.get("path", "/v1/messages"),
                headers=fixture.get("headers", {}),
                payload=fixture["payload"],
                lane=args.lane,
            )
            current_shape = summarize_request_shape(
                fixture.get("headers", {}), fixture["payload"]
            )
            summary = {**_audit_summary(report), "shape": current_shape}
        if args.baseline:
            base_fixture = json.loads(args.baseline.read_text(encoding="utf-8"))
            base_shape = base_fixture.get("shape") or summarize_request_shape(
                base_fixture.get("headers", {}), base_fixture.get("payload", {})
            )
            summary["shape_diff"] = diff_request_shapes(base_shape, current_shape)
            # New/changed fields require review before upgrading the client.
            if summary["shape_diff"]:
                exit_code = 1
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        if report["leak_count"] > 0 or not report["idempotent"]:
            exit_code = 1

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
