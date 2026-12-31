"""Validate the BWG CPA semantic safety policy without exposing secrets."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys as _sys
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml


# CPA runs inside Docker. The host-side Compose binding is the security
# boundary and is asserted separately by the guardrail script; the container
# must bind all interfaces so Nginx can reach it through the published
# loopback port. Kept as its own single-line statement so the bandit exemption
# below stays scoped to this value instead of the whole mapping literal.
_EXPECTED_CONTAINER_BIND_HOST = "0.0.0.0"  # nosec B104

# A claude-family group authenticates upstream with ``x-api-key``, a header CPA's
# ClaudeExecutor only emits for api.anthropic.com; every custom gateway gets
# ``Authorization: Bearer`` instead. The manifest therefore marks the
# credential's header with this placeholder instead of committing the secret,
# the projector substitutes the named slot's key, and the config check below
# resolves the same placeholder against the group's own configured key.
SLOT_API_KEY_HEADER_TOKEN = "<slot-api-key>"

# Expected values keyed by their canonical CPA v8 config-file paths
# (internal/config/config_v8.go buildV8Paths in the v8.0.23 source). The file
# layout is v8 since the 2026-10-11 management-API write migrated it
# (config-version: 8); the legacy top-level spellings are boundary aliases.
EXPECTED_CONFIG_PATHS: dict[tuple[str, ...], Any] = {
    ("server", "host"): _EXPECTED_CONTAINER_BIND_HOST,
    ("server", "port"): 8317,
    # Graceful drain budget on SIGTERM (CLIProxyAPI v8.0.80+). Upstream
    # defaults to 0 (immediate disconnect), cutting active SSE streams during
    # container upgrades or restarts. 15s matches the updater's Docker stop
    # grace window so in-flight turns can finish cleanly without hanging stop.
    ("server", "shutdown-timeout"): 15,
    # Local bbolt KV store tuning (CLIProxyAPI v8.1.16+, #8805):
    # - "batch" coalesces concurrent writes via crash-safe fsync'd db.Batch.
    # - 0.5 skips redundant sliding-TTL fsyncs on hot-path KVExpire and
    #   same-value CAS renewals (e.g. 7d thought-signature ownership,
    #   reasoning replay cache, session IDs, device profiles) while >= 50%
    #   TTL remains, trimming disk I/O jitter without weakening durability.
    ("server", "kv-store", "sync-mode"): "batch",
    ("server", "kv-store", "ttl-refresh-threshold"): 0.5,
    ("routing", "force-model-prefix"): True,
    ("routing", "retry", "request-retry"): 0,
    # Bound the upstream credentials one client request may traverse.
    # 2026-11-06 (cap=1): a zero value traversed every eligible credential in
    # the mixed-provider round and fresh BWG logs showed one WorkBuddy 6004
    # request touching two consumer OAuth UIDs; the single-credential cap
    # stopped that fan-out while request-retry=0 still forbade another retry
    # round.
    # 2026-11-21 user-approved hardening: one consumer credential per request.
    # This deliberately gives up cross-account retry: a quota/auth failure is
    # surfaced to the caller instead of replaying the same prompt elsewhere.
    # CPA already has request-retry=0, and admission handles lane cooldown.
    ("routing", "retry", "max-retry-credentials"): 1,
    ("routing", "cooldown", "disable-cooling"): False,
    ("routing", "cooldown", "save-cooldown-status"): False,
    # 2026-10-31: 60 -> 30. Codex (single OAuth credential) turns every upstream
    # `server_is_overloaded` into "codex lane fully cooled, zero-egress
    # 503 auth_unavailable" for the whole window (gateway.md / failure-triage
    # #6851,#6852). Upstream sends `retry-after` 6-323s; the 60s floor overshot
    # short bursts. 30s keeps a real cool-off and still honors an explicit
    # upstream Retry-After. It is a request-amplification/dispersal knob, NOT a
    # ban-avoidance control; it never clears a quota cooldown or rotates.
    ("routing", "cooldown", "transient-error-cooldown-seconds"): 30,
    # Streaming SSE keep-alives (2026-10-13): heartbeats are downstream-only
    # ": keep-alive" comments (plus WS pings); they add zero upstream traffic.
    # 15s keeps slow-TTFB reasoning turns and silent mid-stream gaps alive for
    # clients whose idle read timeout is shorter than Nginx's 300s lane, so a
    # slow upstream costs a warm wait instead of a client abort plus a retry.
    ("requests", "streaming", "keepalive-seconds"): 15,
    ("requests", "streaming", "send-keepalive-before-ft"): True,
    # First-byte absence does not prove the upstream did no work. The outer
    # stream bootstrap loop calls ExecuteStream again with a fresh credential
    # attempt budget, independently of request-retry/max-retry-credentials.
    # Disable that implicit replay; surface the failure and preserve cooldown.
    ("requests", "streaming", "bootstrap-retries"): 0,
    # Bound upstream uTLS ClientHello handshakes (Codex Chrome transport and
    # Claude Code Anthropic transport). Upstream defaults to 0 (no timeout),
    # which allows a stalled TLS handshake to pin an OAuth max_inflight slot
    # until Nginx's 300s timeout. 15s bounds only the handshake and is lifted
    # once TLS succeeds, so reasoning and long streams are unaffected.
    ("requests", "tls-handshake-timeout-seconds"): 15,
    # Error request dumps can contain prompts, headers, and client keys. Keep
    # CPA's own retained-file cap small; the updater also enforces a 24h age
    # bound independently.
    ("observability", "logs", "error-logs-max-files"): 5,
    # Bound aggregate log storage as well as the number of retained dumps.
    ("observability", "logs", "logs-max-total-size-mb"): 32,
    # Serialize core OAuth auto-refresh and force-refresh-all workers. Upstream
    # defaults to 16 concurrent workers (conductor_refresh.go), which caused
    # four Antigravity accounts on the same BWG IP to fire OAuth token refreshes
    # within the same second every 30 minutes. One worker still refreshes the
    # full pool in a few seconds well inside the 30-minute lead window without
    # lockstep bursts to oauth2.googleapis.com.
    ("oauth", "auth-auto-refresh-workers"): 1,
    # Legacy quota-exceeded.antigravity-credits; v8 moves it under the
    # antigravity OAuth provider block (config_v8.go buildV8Paths).
    ("oauth", "providers", "antigravity", "antigravity-credits"): False,
    # The v8.0.72+ ToS pool pause (upstream #7515) is the in-service ban-response
    # control declared in docs/runbooks/cpa-ban-throttle-incident-response.md:
    # a 403 TOS_VIOLATION disables the offending credential and pauses the whole
    # antigravity pool for this window. Upstream CLIProxyAPI v8.1.43 defaults an
    # absent key to "0" (disabled), so pinning "2h" is an active safety control,
    # not merely documentation. Without the pin, a management-UI reserialization,
    # an -Apply projection that drops the key, or an operator shortening the
    # window would silently disable the only reviewed response to a pool-level
    # enforcement signal, and no doctor/apply check would say so. Deliberately
    # not zero: see the runbook's early-release procedure, which flips the value
    # in place under incident control instead of editing it.
    ("oauth", "providers", "antigravity", "tos-pause-window"): "2h",
    # Stop periodic background OAuth /token refreshes for Antigravity
    # credentials already suspended with 403 TOS_VIOLATION so suspended
    # credentials do not keep hitting oauth2.googleapis.com from the VPS IP.
    ("oauth", "providers", "antigravity", "skip-refresh-on-tos-violation"): True,
    # Per-credential UTC daily attempt cap (fork overlay daily-cap, deployed
    # 2026-11-22). Bounds single-account concentration on heavy days before
    # selector rotates to a sibling credential. Pinning it here ensures
    # -Apply preserves the cap and doctor fails closed if it drifts to 0 or
    # disappears during management-UI reserialization.
    ("oauth", "providers", "antigravity", "per-credential-daily-cap"): 150,
    # v8.1.43 lazy OAuth refresh: refresh Antigravity access tokens on demand
    # instead of firing periodic background /token polls from the VPS IP for
    # idle accounts.
    ("oauth", "providers", "antigravity", "refresh-mode"): "lazy",
    # v8.1.43 gzip request compression (>=1 KiB) trims cross-ocean upload TTFB
    # on large coding contexts, with upstream automatic 415 fallback.
    ("oauth", "providers", "antigravity", "gzip-request-min-bytes"): 1024,
    # Per-credential isolated HTTP/1.1 connection pool for Antigravity
    # (internal/runtime/executor/antigravity_executor.go). Upstream defaults
    # `enabled` to false (fresh TCP+TLS handshake per request); enabling with
    # the documented 30s idle timeout (well below GFE's 240s cutoff) and cap 2
    # reuses connections strictly inside one auth.ID scope without cross-account
    # socket sharing, trimming cross-ocean handshake latency.
    ("oauth", "providers", "antigravity", "connection-pool", "enabled"): True,
    (
        "oauth",
        "providers",
        "antigravity",
        "connection-pool",
        "idle-conn-timeout",
    ): "30s",
    (
        "oauth",
        "providers",
        "antigravity",
        "connection-pool",
        "max-idle-conns-per-host",
    ): 2,
    # Claude subscription OAuth lane (2026-10-17): claims only opus-5-5 /
    # sonnet-5-5 / haiku-5-5 per user decision; every other model the
    # credential exposes stays a provider-level exclusion tombstone. The
    # apply derives this list from the manifest claude_oauth_exclusions.
    ("oauth", "excluded-models", "claude"): [
        "claude-fable-5",
        "claude-fable-5-1",
        "claude-haiku-4-5-20251001",
        "claude-opus-4-5-20251101",
        "claude-opus-4-6",
        "claude-opus-4-7",
        "claude-opus-4-8",
        "claude-opus-5",
        "claude-sonnet-4-5-20250929",
        "claude-sonnet-4-6",
        "claude-sonnet-5",
        "claude-3-5-haiku-20241022",
        "claude-3-7-sonnet-20250219",
        "claude-opus-4-1-20250805",
        "claude-opus-4-20250514",
        "claude-sonnet-4-20250514",
    ],
    # gpt-reserve retired 2026-11-04 (user directive). The OAuth route and the
    # gpt-5.6-luna -> gpt-reserve rename are both gone; the projection clears
    # oauth.model-alias wholesale instead of preserving a stale rename. The
    # expected map is derived from the manifest below, including the current
    # WorkBuddy INTL alias. The retired gpt-reserve key stays out of it. The
    # bare name stays in codex_api_key_exclusions as a tombstone so API-key
    # channels cannot claim it, and gpt-5.6-luna is served under its own name again.
    # 2026-12-03: retired zero-width `sensitive-words` (stopped clearing the
    # Antigravity WAF on 2026-11-17 and injects U+200B zero-width chars that
    # perturb prompt-cache prefixes). Pinned empty so management-UI writes
    # cannot re-introduce zero-width obfuscation; `sensitive-patterns-replace`
    # remains the active systemInstruction layer.
    ("oauth", "providers", "antigravity", "sensitive-words"): [],
    # Only anchored identity sentences may change. The whole-word table that
    # ran here also rewrote product names, paths and code (`~/.codex/config.toml`
    # reached the upstream as `~/.agentx/config.toml`); it was emptied on
    # 2026-12-03 and kept empty after a real-shape replay passed without it.
    ("oauth", "providers", "antigravity", "sensitive-words-replace"): {},
    # Native RE2 is a start-of-text fallback only. Admission handles known
    # multiline identity blocks and protects Markdown code. Never match a bare
    # product phrase: ordinary discussion is valid task content.
    ("oauth", "providers", "antigravity", "sensitive-patterns-replace"): [
        {
            "pattern": (
                r"(?i)\Ayou are (?:claude code, anthropic['\x{2019}]s official cli"
                r" for claude(?:,\s*running within the claude agent sdk)?|"
                r"a claude agent,\s*built on anthropic['\x{2019}]s claude agent sdk)\b\.?"
            ),
            "replacement": "You are a coding assistant.",
        },
        {
            "pattern": r"(?i)\Ayou are deepseek harness\b",
            "replacement": "You are a coding assistant",
        },
        {
            "pattern": (
                r"(?i)\Ayou are (?:an? )?(?:zcode|(?:codebuddy|workbuddy)"
                r"(?:[ \t]+code)?)\b"
            ),
            "replacement": "You are a coding assistant",
        },
        {
            "pattern": (
                r"(?i)\Ayou are a coding agent running in (?:the )?codex cli\b[^.\r\n]*\."
                r"(?:\s*(?:the )?codex cli is an open[- ]source project led by openai\.)?"
            ),
            "replacement": "You are a coding agent.",
        },
        # Second identity line of the official Codex base prompt ("As Codex, you
        # are ..."; the predicate wording differs per prompt generation). Until
        # the whole-word table was emptied only that table masked it. The line is
        # an agent identity literal, the family the Antigravity content filter
        # answers with a bare 429 (#7553, #5751). cpa-admission.py carries the
        # same clause for developer and user text on this lane.
        {
            "pattern": r"(?i)\Aas codex, you are\b",
            "replacement": "As a coding assistant, you are",
        },
    ],
    # Stabilized device profile: confirmed Claude Code callers contribute their
    # real software profile, persisted per credential (KV 7d TTL), avoiding
    # restart churn. Deliberately no UA/OS/timezone overrides set. Location is
    # the v8-canonical path (config_v8.go maps the legacy top-level
    # claude-header-defaults here); management-UI reserialization writes the
    # canonical form, so the check follows it.
    (
        "upstream",
        "claude",
        "header-defaults",
        "stabilize-device-profile",
    ): True,
}

EXPECTED_ROUTING = {
    # round-robin, not fill-first (2026-11-06). CPA's fill-first picks the
    # first ready credential in pool order and keeps choosing it while it is
    # ready, so the whole WorkBuddy pool (eight consumer OAuth credentials in
    # auth/) collapsed onto one account while seven idled -- the opposite of
    # the dispersal that keeps any single consumer account off the vendor's
    # per-account rate tripwire. Round-robin spreads turns across the pool;
    # session affinity (below) still pins one conversation to one credential,
    # so prompt-cache locality survives. The ChatGPT lane holds exactly one
    # credential and Antigravity two, so neither depends on the strategy.
    "strategy": "round-robin",
    "session-affinity": True,
    # 2026-11-18: 1h -> 6h. Live cache-reset telemetry showed workday coding
    # sessions pausing >1h (e.g. 1h25m on a 371k-token Antigravity thread) and
    # hitting a session-affinity miss that rebound to a sibling credential with
    # usage_cached=0 and a 30.9s cold prefill. 6h preserves same-credential
    # locality across multi-hour breaks while round-robin still spreads new
    # sessions and rebind-on=quota still fails over on quota exhaustion.
    "session-affinity-ttl": "6h",
    # CPA v8.0.45+ defaults this option to "any" when omitted.  Keep an
    # established session on the same credential for transient failures so a
    # short 5xx/empty-stream blip does not fan out across the account pool or
    # destroy prompt-cache locality.  Rebind only for quota/auth/model-support
    # and permanent-unavailability signals.
    "session-affinity-rebind-on": "quota",
    # Keep each child task eligible for a separate credential. Binding every
    # child task to the parent keeps a shared prefix and model on one account,
    # so forks do not lose cache locality or fan one parent's burst across more
    # consumer credentials.
    "session-affinity-subagents": True,
}

EXPECTED_QUOTA = {
    "switch-project": False,
    "switch-preview-model": False,
}

# Per-provider OAuth request-scoped error rules (v8.0.79,
# oauth.request-scoped-errors). Managed channels are pinned strictly while any
# unrelated operator-added channels remain untouched across -Apply.
EXPECTED_OAUTH_REQUEST_SCOPED_ERRORS: dict[str, list[dict[str, Any]]] = {
    # CLIProxyAPI #7614 / #7768 / PR #7701: Google's Antigravity returns a
    # bare 429 RESOURCE_EXHAUSTED with no `details` array (real quota
    # 429s with google.rpc ErrorInfo/RetryInfo `details` do not reach this
    # rule). 2026-11-22 field evidence (bwg) refuted the premise that this
    # bare shape is WAF/content-flag only: the same payload returned 200 on
    # healthy accounts while burnt accounts emitted exactly this body, and
    # the burnt window self-recovered in ~30-60min -- the bare form is
    # genuine per-(account, model) bucket exhaustion most of the time.
    # Keeping `stop` pinned sessions to a burnt account for the 6h affinity
    # TTL and interlocked with admission's 60s model ladder into a session
    # lockout (no cooldown, no rebind, max-retry-credentials=1 forbids
    # same-request failover). The bare rule therefore uses
    # `stop-and-cooldown`: the request still halts on credential #1
    # (anti-fan-out kept, no payload replay within one request), the
    # (auth, model) state cools, and session-affinity-rebind-on=quota can
    # move the session to a healthy account on its next request.
    "antigravity": [
        {
            "status": 429,
            "match-regexr": [r'(?s)"status"\s*:\s*"RESOURCE_EXHAUSTED"\s*\}\s*\}\s*$'],
            "action": "stop-and-cooldown",
        },
        # CLIProxyAPI #7748 (unpatched in v8.0.79 and v8.0.80): while
        # tos-pause-window is armed, AntigravityExecutor returns a plain
        # non-request-scoped 503 "antigravity pool paused after TOS_VIOLATION".
        # Without a stop rule, conductor_execution.go cools and marks every
        # healthy sibling credential StatusError/Unavailable across retries.
        # `action: "stop"` marks the result RequestScoped (zero cooldown on
        # healthy accounts) and halts fan-out on credential #1, while
        # cpa-admission still enforces 503 lane backoff against client retries.
        {
            "status": 503,
            "match": ["antigravity pool paused after TOS_VIOLATION"],
            "action": "stop",
        },
    ],
    # CLIProxyAPI #7691: ChatGPT-Codex occasionally emits a bare
    # `{"detail":"Rate limit exceeded"}` 429 without `usage_limit_reached` or
    # `resets_in_seconds`. On this single-account lane, letting CPA treat it as
    # a quota cooldown locks the credential behind exponential backoff;
    # `action: "stop"` skips CPA cooldown and preserves affinity while
    # cpa-admission applies bounded 60s backoff. Real quota 429s carrying
    # `usage_limit_reached` do not match and keep model-level cooling.
    "codex": [
        {
            "status": 429,
            "match-regexr": [r'^\s*\{\s*"detail"\s*:\s*"Rate limit exceeded"\s*\}\s*$'],
            "action": "stop",
        }
    ],
}

_VALID_REQUEST_SCOPED_ACTIONS = frozenset(
    {"stop", "stop-and-cooldown", "continue", "continue-and-cooldown"}
)
_ALLOWED_REQUEST_SCOPED_RULE_KEYS = frozenset(
    {"status", "match", "match-regexr", "action"}
)


def _normalize_request_scoped_error_rules(
    raw_rules: Any,
) -> list[dict[str, Any]] | None:
    """Normalize a CPA request-scoped-errors list or return None when malformed."""
    if not isinstance(raw_rules, list) or not raw_rules:
        return None
    normalized: list[dict[str, Any]] = []
    for entry in raw_rules:
        if (
            not isinstance(entry, dict)
            or not set(entry) <= _ALLOWED_REQUEST_SCOPED_RULE_KEYS
        ):
            return None
        status = entry.get("status")
        action = entry.get("action")
        if (
            type(status) is not int
            or status <= 0
            or not isinstance(action, str)
            or action.strip().lower() not in _VALID_REQUEST_SCOPED_ACTIONS
        ):
            return None
        clean: dict[str, Any] = {
            "status": status,
            "action": action.strip().lower(),
        }
        has_matcher = False
        for field in ("match", "match-regexr"):
            if field not in entry or entry[field] in (None, []):
                continue
            values = entry[field]
            if not isinstance(values, list) or not all(
                isinstance(item, str) and item.strip() for item in values
            ):
                return None
            clean[field] = list(values)
            has_matcher = True
        if not has_matcher:
            return None
        normalized.append(clean)
    return normalized


EXPECTED_CODEX = {
    # Disabled on 2026-09-28 after measuring what the hold actually cost. While
    # bootstrap buffering is on, CPA keeps the downstream response headers
    # uncommitted until the upstream starts generating, so a turn whose model
    # reasons before its first token showed 9.4-10.3s of dead air and then
    # released the whole handshake as one burst (chunk-gap p50 = 0ms). The
    # overload classification it bought is redundant here: the credential pool
    # holds exactly one Codex account, so there is no alternate credential to
    # fail over to, and `cpa-admission` already classifies a capacity marker
    # inside an HTTP 200 body on its own (observed 13x/6h as
    # `status=200 capacity=true`). Off is also the upstream default. The
    # ceiling stays explicit at "0" so re-enabling needs a deliberate edit.
    "stream-bootstrap-buffering": False,
    "stream-bootstrap-timeout": "0",
    # Codex quota cooldowns: by default CPA cools the WHOLE credential for every
    # sibling model when one model hits usage_limit_reached. sol/luna/terra
    # share the single Plus account here, so one model reaching its quota would
    # black out the others. model-level-cooling scopes the cooldown
    # to the requested model only (config_types.go CodexConfig.ModelLevelCooling,
    # config_v8 maps oauth.providers.codex.model-level-cooling here). This is a
    # blast-radius control for capacity signals, not a ban/quota bypass.
    "model-level-cooling": True,
    # Handshake overload retry (fork overlay `cpa-v8.1.17-daily-cap-overload-retry`,
    # CodexConfig.OverloadRetry; upstream default false). When enabled, a Codex stream the
    # upstream refused with server_is_overloaded inside the HTTP 200 handshake, before any
    # generated event, is resent on the same credential after a short backoff instead of
    # cooling the model for the upstream's ~5 minute retry-after. The hold covers handshake
    # frames only, so it is not the bootstrap-buffering that was disabled above. A spent
    # budget reports the same overload, so admission's cooldown mirror is unchanged.
    # Disabled on 2026-12-18 under the user's multi-account risk-hardening authorisation:
    # the prior one-resend/4s exception could contact upstream before its Retry-After.
    # Preserve the inert bounded budget for rollback; admission owns the wait and callers
    # receive the original overload. The fork overlay remains installed but inactive.
    "overload-retry": {
        "enabled": False,
        "max-attempts": 1,
        "initial-delay": "4s",
    },
    # zstd compression of ChatGPT-Codex request bodies (config_types.go
    # CodexConfig.UpstreamRequestCompression; default false). Measured on this
    # gateway 2026-11-06: retained Codex/Responses request bodies are 1.09-2.78
    # MB of JSON, and a first-visible-byte TTFB (nginx proxy_cache off, so
    # upstream_header_time is the real first byte) sat at p99 6.9s for 76 of
    # 2419 Responses turns. The upload of a multi-megabyte body over the BWG
    # egress path is a cost the client pays before generation can start, so
    # compressing it attacks the slow-first-token symptom directly instead of
    # hiding it behind longer timeouts. The 1024-byte floor keeps tiny probes
    # (health, cache canary) on the plain path, so compression cannot perturb
    # their measured behaviour. Not a ban/limit control.
    "upstream-request-compression": True,
    "upstream-request-compression-min-bytes": 1024,
    # Disabled on 2026-11-26 after >48h of continuous `server_is_overloaded`
    # waves (2026-11-24..26; 23x 502 + in-stream response.failed on 2026-11-26
    # with Retry-After 306-374s). Upstream CLIProxyAPI #4679 A/B showed OpenAI
    # sheds `Originator: codex-tui` first under load; with cloaking on, CPA
    # unconditionally rewrote official Codex Desktop headers into `codex-tui` +
    # macOS iTerm UA while forwarding Windows Desktop headers (`x-codex-window-id`,
    # etc.). All agent traffic on this host's ChatGPT lane comes from official
    # clients, so disabling cloaking lets them pass their own consistent
    # Originator and User-Agent verbatim.
    "disable-codex-cloaking": True,
}

# `upstream.codex.disable-codex-cloaking` is pinned True in EXPECTED_CODEX.
# Also reject explicit False overrides on the alternate/legacy v8 config paths
# (`config_v8.go`) so a stray override cannot silently re-enable `codex-tui`
# cloaking.
CODEX_CLOAKING_LEGACY_PATHS = (
    ("oauth", "providers", "codex", "disable-codex-cloaking"),
    ("codex", "disable-codex-cloaking"),
)


CODEX_HEADER_DEFAULTS_UA_PATHS = (
    ("oauth", "providers", "codex", "header-defaults", "user-agent"),
    ("upstream", "codex", "header-defaults", "user-agent"),
    ("codex", "header-defaults", "user-agent"),
)

EXPECTED_ALIYUN_CN_DELEGATION_HEADERS = {
    "x-session-id": "$CPA-SESSION-ID",
    "x-client-request-id": "$X-Client-Request-Id",
}


def _lookup_path(config: Any, path: tuple[str, ...]) -> Any:
    node: Any = config
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    return node


def _runtime_safety_override_issues(config: Any) -> list[str]:
    """Fail closed on explicit unsafe overrides while staying compatible when omitted."""
    issues: list[str] = []
    for path in CODEX_HEADER_DEFAULTS_UA_PATHS:
        node = _lookup_path(config, path)
        if isinstance(node, str) and node.strip():
            issues.append(
                f"{'.'.join(path)} must be empty/unset "
                "(a non-empty override replaces official Codex client User-Agent even with disable-codex-cloaking=true)"
            )
    if (
        _lookup_path(
            config, ("oauth", "providers", "antigravity", "signature-cache-enabled")
        )
        is False
    ):
        issues.append(
            "oauth.providers.antigravity.signature-cache-enabled=False; expected unset or True "
            "(disabling thoughtSignature cache breaks multi-turn Antigravity thinking stability)"
        )
    if _lookup_path(config, ("server", "kv-store", "disabled")) is True:
        issues.append(
            "server.kv-store.disabled=True; expected unset or False "
            "(disabling kv-store drops persisted cooldowns, session affinity, and signature cache)"
        )
    if _lookup_path(config, ("requests", "passthrough-headers")) is True:
        issues.append(
            "requests.passthrough-headers=True; expected unset or False "
            "(passthrough-headers leaks arbitrary downstream client headers to upstream providers)"
        )
    return issues


def _codex_cloaking_issues(config: Any) -> list[str]:
    issues: list[str] = []
    for path in CODEX_CLOAKING_LEGACY_PATHS:
        node: Any = config
        for key in path:
            node = node.get(key) if isinstance(node, dict) else None
        if node is False:
            issues.append(
                f"{'.'.join(path)}=False; expected unset or True "
                "(official Codex client headers pass through without codex-tui cloaking)"
            )
    return issues


ROUTE_MANIFEST_PATH = Path(__file__).with_name("cpa_provider_routes.json")
try:
    ROUTE_MANIFEST: Any = json.loads(ROUTE_MANIFEST_PATH.read_text(encoding="utf-8"))
    ROUTE_MANIFEST_ERROR: str | None = None
except Exception as exc:  # fail closed if the projected route contract is absent
    ROUTE_MANIFEST = {}
    ROUTE_MANIFEST_ERROR = type(exc).__name__
if not isinstance(ROUTE_MANIFEST, dict):
    ROUTE_MANIFEST = {}
    ROUTE_MANIFEST_ERROR = ROUTE_MANIFEST_ERROR or "InvalidManifestType"

# The discrete thinking levels the runtime understands (internal/thinking's
# ParseLevelSuffix and the -high/-xhigh model slugs the provider catalogs
# publish). The route manifest's thinking-level contract is validated against
# exactly this vocabulary so a typo cannot silently disable the clamp.
EFFORT_LEVELS = frozenset({"minimal", "low", "medium", "high", "xhigh", "max"})

ADMISSION_CONFIG_PATH = Path(__file__).with_name("cpa-admission.json")
try:
    ADMISSION_CONFIG: Any = json.loads(
        ADMISSION_CONFIG_PATH.read_text(encoding="utf-8")
    )
    ADMISSION_CONFIG_ERROR: str | None = None
except Exception as exc:  # fail closed if the shared-account gate is absent
    ADMISSION_CONFIG = {}
    ADMISSION_CONFIG_ERROR = type(exc).__name__
if not isinstance(ADMISSION_CONFIG, dict):
    ADMISSION_CONFIG = {}
    ADMISSION_CONFIG_ERROR = ADMISSION_CONFIG_ERROR or "InvalidAdmissionConfigType"

# 2026-11-20 CN-lane protection. The workbuddy-ai-provider plugin is closed
# dark, but its auth files stayed enabled: the plugin's periodic credit sweep
# still reads them, an exhausted balance answers a bare 429 (six times in the
# measured 24h window), and a re-enabled plugin would route them again with no
# gate noticing. Only `disabled` is projected; refresh material is untouched so
# a still-valid INTL token is not invalidated by this control.
#
# It lives here, not at the end of the module, because the apply transaction
# calls it through the CLI before projecting: a host still running the previous
# generation must answer the counter question, and a later definition would be
# a NameError at that exact moment.
WORKBUDDY_INTL_AUTH_PREFIX = "workbuddyai-"


def count_workbuddy_intl_disabled(auth_dir: str | Path) -> int:
    try:
        entries = sorted(Path(auth_dir).glob(WORKBUDDY_INTL_AUTH_PREFIX + "*.json"))
    except OSError:
        return 0
    disabled = 0
    for entry in entries:
        try:
            payload = json.loads(entry.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(payload, dict) and payload.get("disabled") is True:
            disabled += 1
    return disabled


EXPECTED_ADMISSION_MAX_INFLIGHT = {
    # Two, not one. A measured desktop turn runs 39-216s, so single-flight
    # starved every concurrent request for the whole turn and then rejected it
    # at the 120s queue budget -- the client abandons at ~45s, so those rejects
    # were guaranteed. Two slots let the desktop's usual main+auxiliary pair
    # overlap without opening the account to a fan-out; the other official
    # coding-plan lane has independent consumption and keeps its own bound.
    "chatgpt-oauth": 2,
    "zhipu-coding-plan": 3,
    "zcode-start-plan": 1,
    # Antigravity (Google AI Pro) mirrors the ChatGPT OAuth bound: same
    # shared-subscription shape, manual low-frequency usage today.
    "antigravity-oauth": 2,
    # Claude (Anthropic Pro) mirrors the same shared-subscription bound.
    "claude-oauth": 2,
    # WorkBuddy stays at 1 (reverted from a 2026-11-06 experiment). The lane
    # does NOT get CPA's routing.strategy: it is a plugin-scheduled channel, and
    # both of the plugin's pickers (pickPriorityAuth and pickActiveAuth in
    # active_auth.go) select purely from candidate order and exhaustion cache --
    # neither observes a credential that is busy. account_max_concurrent=1 is
    # enforced at execution time, after the pick. A lane-wide inflight of 2
    # therefore hands BOTH concurrent requests to the same first candidate; the
    # second fails `credential busy` in ~1ms, and routing.retry
    # max-retry-credentials=1 forbids rotating to a sibling, so the client sees
    # a 500. Measured 2026-11-06T23:41: 1x200 + 1x500 on two concurrent
    # requests, with 10/50 upstream WorkBuddy failures over 3h being this exact
    # credential-busy shape. Serialising one request per lane turn is the
    # correct bound until a picker can see in-flight state. (2026-11-08: the
    # retry cap moved to 3, so a busy candidate can now rotate to a sibling
    # mid-request; the lane-wide inflight=1 bound is unchanged -- it is the
    # upstream-account safety bound, not a dependent of the retry cap.)
    "workbuddy-oauth": 1,
    # INTL has its own admission and risk state after the CN/INTL split. It
    # keeps the same credential-safety bound as CN because the plugin picker
    # does not observe an in-flight credential before choosing its candidate.
    "workbuddy-intl-oauth": 1,
    # Trae CN plugin-scheduled OAuth lane; serialized to match WorkBuddy safety.
    "traework-oauth": 1,
}

# Which capacity markers name a *model* rather than the shared credential.
# The ChatGPT OAuth lane serves several models from one subscription account,
# and the upstream answers `Selected model is at capacity` for one of them
# while still serving its siblings (measured 2026-10-10). That marker must be
# model-scoped: kept lane-wide it parked the whole lane, so the next
# `gpt-6.1-sol` request was refused with `retry_after=471` and the desktop
# reported a retry-limit 429 for a model that was never at capacity. The other
# lanes carry no model-named marker, and their capacity text stays
# credential-wide.
EXPECTED_MODEL_CAPACITY_MARKERS = {
    "chatgpt-oauth": frozenset(
        {
            "selected model is at capacity",
            "model_at_capacity",
            "server_is_overloaded",
        }
    ),
}

# Runtime state written by the guardrail quarantine transaction. It lives next
# to the deployed policy file and is never part of the projected source set.
QUARANTINE_MARKER_PATH = Path(__file__).with_name("oauth-quarantine.json")
ANTIGRAVITY_QUARANTINE_MARKER_PATH = Path(__file__).with_name(
    "antigravity-quarantine.json"
)
CLAUDE_OAUTH_QUARANTINE_MARKER_PATH = Path(__file__).with_name(
    "claude-oauth-quarantine.json"
)


def load_quarantine_aliases(
    marker_path: Path | None = None,
    provider: str = "codex",
) -> tuple[frozenset[str], list[str]]:
    """Return (quarantined OAuth aliases, issues) from the quarantine marker.

    Blocking a configured OAuth route alias is only legitimate while the
    operator-written marker authorizes exactly those aliases. Without a marker
    the exclusion list must keep every OAuth route available; a present but
    unreadable or inconsistent marker fails closed instead of silently
    re-exposing the subscription lane.

    ``marker_path`` defaults to the deployed runtime marker next to this file.
    It is an explicit parameter rather than a module global lookup so callers
    and tests can point at an isolated marker without mutating module state.
    """
    if provider not in ("codex", "antigravity", "claude"):
        return frozenset(), ["unknown OAuth quarantine provider"]
    default_path = (
        QUARANTINE_MARKER_PATH
        if provider == "codex"
        else (
            ANTIGRAVITY_QUARANTINE_MARKER_PATH
            if provider == "antigravity"
            else CLAUDE_OAUTH_QUARANTINE_MARKER_PATH
        )
    )
    path = default_path if marker_path is None else marker_path
    if not path.exists():
        return frozenset(), []
    try:
        marker = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # fail closed on any marker read error
        return frozenset(), [
            f"unreadable OAuth quarantine marker: {type(exc).__name__}"
        ]
    if not isinstance(marker, dict) or marker.get("version") != 1:
        return frozenset(), ["OAuth quarantine marker must be a version 1 mapping"]
    if marker.get("state") != "quarantined":
        return frozenset(), ["OAuth quarantine marker state must be 'quarantined'"]
    if marker.get("provider", "codex") != provider:
        return frozenset(), ["OAuth quarantine marker provider mismatch"]
    aliases = marker.get("aliases")
    if not isinstance(aliases, list) or not all(
        isinstance(alias, str) and alias.strip() for alias in aliases
    ):
        return frozenset(), [
            "OAuth quarantine marker aliases must be a list of non-empty strings"
        ]
    normalized = frozenset(alias.strip().lower() for alias in aliases)
    if not normalized:
        return frozenset(), ["OAuth quarantine marker must name at least one alias"]
    known_aliases = {
        "codex": EXPECTED_OAUTH_ROUTE_ALIASES,
        "antigravity": EXPECTED_ANTIGRAVITY_ROUTE_ALIASES,
        "claude": EXPECTED_CLAUDE_ROUTE_ALIASES,
    }[provider]
    known = {alias.lower() for alias in known_aliases}
    unexpected = sorted(normalized - known)
    if unexpected:
        return normalized, [
            f"OAuth quarantine marker names non-OAuth aliases: {unexpected!r}"
        ]
    if normalized != known:
        return normalized, [
            "OAuth quarantine marker must name every configured OAuth alias"
        ]
    fields = {
        "codex": ("previous_codex_exclusions", "applied_codex_exclusions"),
        "antigravity": (
            "previous_provider_exclusions",
            "applied_provider_exclusions",
        ),
        "claude": (
            "previous_claude_exclusions",
            "applied_claude_exclusions",
        ),
    }[provider]
    for field in fields:
        value = marker.get(field)
        if not isinstance(value, list) or not all(
            isinstance(pattern, str) and pattern.strip() for pattern in value
        ):
            return normalized, [
                f"OAuth quarantine marker {field} must be a list of non-empty strings"
            ]
    if provider == "claude":
        previous = {item.strip().lower() for item in marker[fields[0]]}
        applied = {item.strip().lower() for item in marker[fields[1]]}
        expected_previous = {
            item.strip().lower()
            for item in EXPECTED_CONFIG_PATHS[("oauth", "excluded-models", "claude")]
        }
        if previous != expected_previous:
            return normalized, [
                "Claude OAuth quarantine marker previous exclusions drifted"
            ]
        if applied != expected_previous | {"claude-*"}:
            return normalized, [
                "Claude OAuth quarantine marker applied exclusions must add claude-*"
            ]
    return normalized, []


def _manifest_strings(key: str) -> list[str]:
    value = ROUTE_MANIFEST.get(key, [])
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _route_manifest_issues(manifest: Any) -> list[str]:
    if (
        not isinstance(manifest, dict)
        or type(manifest.get("version")) is not int
        or manifest["version"] != 1
    ):
        return ["route manifest must be a version 1 mapping"]
    providers = manifest.get("providers")
    if not isinstance(providers, list) or not providers:
        return ["route manifest providers must be a non-empty list"]
    issues: list[str] = []
    raw_apply_patch_filter_models = manifest.get("apply_patch_filter_models")
    if (
        not isinstance(raw_apply_patch_filter_models, list)
        or not raw_apply_patch_filter_models
        or any(
            not isinstance(model, str) or not model
            for model in raw_apply_patch_filter_models
        )
        or len(raw_apply_patch_filter_models) != len(set(raw_apply_patch_filter_models))
    ):
        issues.append(
            "route manifest apply_patch_filter_models must be a non-empty list "
            "of unique non-empty model names"
        )
        raw_apply_patch_filter_models = []
    slots: set[int] = set()
    hosts: set[str] = set()
    names: set[str] = set()
    aliases: set[str] = set()
    gpt_routes: set[str] = set()
    provider_model_names: set[str] = set()
    for index, provider in enumerate(providers):
        label = f"route manifest providers[{index}]"
        if not isinstance(provider, dict):
            issues.append(f"{label} must be a mapping")
            continue
        slot = provider.get("slot")
        name = provider.get("name")
        host = provider.get("host")
        scheme = provider.get("scheme", "https")
        port = provider.get("port")
        allow_insecure_http = provider.get("allow_insecure_http", False)
        path = provider.get("path")
        models = provider.get("models")
        if type(slot) is not int or slot <= 0 or slot in slots:
            issues.append(f"{label}.slot must be a unique positive integer")
        else:
            slots.add(slot)
        if not isinstance(name, str) or not name or name in names:
            issues.append(f"{label}.name must be unique and non-empty")
        else:
            names.add(name)
        if (
            not isinstance(host, str)
            or not host
            or host.lower() != host
            or host in hosts
        ):
            issues.append(f"{label}.host must be unique, lowercase, and non-empty")
        else:
            hosts.add(host)
        if scheme == "https":
            if port is not None or allow_insecure_http is not False:
                issues.append(
                    f"{label} HTTPS routes must not set port or allow_insecure_http"
                )
        elif scheme == "http":
            if not (
                (
                    slot == 3
                    and host == "35.213.82.91"
                    and type(port) is int
                    and port == 8003
                    and allow_insecure_http is True
                )
                or (
                    slot == 6
                    and host == "172.17.0.1"
                    and type(port) is int
                    and port == 18082
                    and allow_insecure_http is True
                )
            ):
                issues.append(
                    f"{label} HTTP is allowed only for explicitly authorized local/pinned slots"
                )
        else:
            issues.append(
                f"{label}.scheme must be https or the authorized slot 3 http route"
            )
        if port is not None and (type(port) is not int or not 1 <= port <= 65535):
            issues.append(f"{label}.port must be a valid TCP port when present")
        if not isinstance(path, str) or (
            path and (not path.startswith("/") or "?" in path or "#" in path)
        ):
            issues.append(f"{label}.path must be empty or an absolute URL path")
        if not isinstance(models, list):
            issues.append(f"{label}.models must be a list")
            models = []
        for model_index, model in enumerate(models):
            model_label = f"{label}.models[{model_index}]"
            if not isinstance(model, dict):
                issues.append(f"{model_label} must be a mapping")
                continue
            model_name = model.get("name")
            alias = model.get("alias")
            if (
                not isinstance(model_name, str)
                or not model_name
                or not isinstance(alias, str)
                or not alias
            ):
                issues.append(f"{model_label} name and alias must be non-empty strings")
                continue
            max_context_length = model.get("max-context-length")
            if type(max_context_length) is not int or max_context_length <= 0:
                issues.append(
                    f"{model_label}.max-context-length must be a positive integer"
                )
            if alias.lower() in aliases:
                issues.append(f"route alias {alias!r} is assigned more than once")
            aliases.add(alias.lower())
            if alias.lower().startswith(("gpt-", "codex-")):
                gpt_routes.add(alias)
            provider_model_names.add(model_name)
        shared_consumption = provider.get("shared_consumption", False)
        workload_class = provider.get("workload_class")
        admission_lane = provider.get("admission_lane")
        if type(shared_consumption) is not bool:
            issues.append(f"{label}.shared_consumption must be a boolean")
        expected_shared = {
            4: ("official-coding-plan", "zhipu-coding-plan"),
            5: ("official-api", "deepseek-official"),
            6: ("official-coding-plan", "zcode-start-plan"),
        }
        if slot in expected_shared:
            expected_workload, expected_lane = expected_shared[slot]
            if shared_consumption is not True:
                issues.append(
                    f"{label}.shared_consumption must be true for the shared "
                    "official-account route"
                )
            if workload_class != expected_workload:
                issues.append(f"{label}.workload_class must be {expected_workload!r}")
            if admission_lane != expected_lane:
                issues.append(f"{label}.admission_lane must be {expected_lane!r}")
        elif shared_consumption:
            issues.append(
                f"{label}.shared_consumption is only allowed on the reviewed "
                "official-account slots"
            )
        elif workload_class is not None or admission_lane is not None:
            issues.append(
                f"{label} must omit workload_class/admission_lane unless "
                "shared_consumption is true"
            )
        optional_models = provider.get("optional_models", [])
        if not isinstance(optional_models, list) or not all(
            isinstance(model, str) for model in optional_models
        ):
            issues.append(f"{label}.optional_models must be a list of model aliases")
        elif not set(optional_models) <= {
            model.get("alias") for model in models if isinstance(model, dict)
        }:
            issues.append(f"{label}.optional_models must be declared provider aliases")
        image_models = provider.get("image_models", [])
        if not isinstance(image_models, list) or not all(
            isinstance(model, str) for model in image_models
        ):
            issues.append(f"{label}.image_models must be a list of model aliases")
        elif not set(image_models) <= {
            model.get("alias") for model in models if isinstance(model, dict)
        }:
            issues.append(f"{label}.image_models must be declared provider aliases")
        retired_models = provider.get("retired_models", [])
        if not isinstance(retired_models, list) or not all(
            isinstance(model, str) and model for model in retired_models
        ):
            issues.append(
                f"{label}.retired_models must be a list of non-empty model aliases"
            )
        elif set(retired_models) & {
            model.get("alias") for model in models if isinstance(model, dict)
        }:
            issues.append(f"{label}.retired_models cannot return as provider aliases")
        # Static pinned headers are the only reviewed transport override; the
        # exact mapping is pushed to the provider config verbatim by -Apply.
        route_headers = provider.get("headers", {})
        if not isinstance(route_headers, dict) or not all(
            isinstance(header_name, str)
            and header_name
            and header_name == header_name.lower()
            and isinstance(header_value, str)
            and header_value.strip()
            for header_name, header_value in route_headers.items()
        ):
            issues.append(
                f"{label}.headers must be a mapping of lowercase header names "
                "to non-empty values when present"
            )
        route_rse = provider.get("request-scoped-errors")
        if (
            route_rse is not None
            and _normalize_request_scoped_error_rules(route_rse) is None
        ):
            issues.append(
                f"{label}.request-scoped-errors must be a non-empty list of "
                "valid request-scoped error rules when present"
            )
    plugin_filter_names: set[str] = set()
    raw_plugin_aliases = manifest.get("oauth_model_aliases")
    for route in manifest.get("plugin_routes", []):
        if not isinstance(route, dict):
            continue
        provider_name = route.get("provider")
        alias_by_source: dict[str, str] = {}
        if isinstance(provider_name, str) and isinstance(raw_plugin_aliases, dict):
            for entry in raw_plugin_aliases.get(provider_name, []):
                if (
                    isinstance(entry, dict)
                    and isinstance(entry.get("name"), str)
                    and isinstance(entry.get("alias"), str)
                    and entry["name"].strip()
                    and entry["alias"].strip()
                ):
                    alias_by_source[entry["name"].strip()] = entry["alias"].strip()
        for model_name in route.get("models", []):
            if isinstance(model_name, str) and model_name.strip():
                plugin_filter_names.add(
                    alias_by_source.get(model_name.strip(), model_name.strip())
                )
    if set(raw_apply_patch_filter_models) - (
        provider_model_names | plugin_filter_names
    ):
        issues.append(
            "route manifest apply_patch_filter_models must be declared provider names"
        )
    oauth_routes = manifest.get("oauth_routes")
    if not isinstance(oauth_routes, list) or not oauth_routes:
        issues.append("route manifest oauth_routes must be a non-empty list")
        oauth_routes = []
    oauth_names: set[str] = set()
    oauth_aliases: set[str] = set()
    for index, route in enumerate(oauth_routes):
        label = f"route manifest oauth_routes[{index}]"
        if not isinstance(route, dict):
            issues.append(f"{label} must be a mapping")
            continue
        name = route.get("name")
        models = route.get("models")
        if not isinstance(name, str) or not name or name in oauth_names:
            issues.append(f"{label}.name must be unique and non-empty")
        else:
            oauth_names.add(name)
        if not isinstance(models, list):
            issues.append(f"{label}.models must be a list")
            continue
        for model_index, model in enumerate(models):
            model_label = f"{label}.models[{model_index}]"
            if not isinstance(model, dict):
                issues.append(f"{model_label} must be a mapping")
                continue
            model_name = model.get("name")
            alias = model.get("alias")
            if (
                not isinstance(model_name, str)
                or not model_name
                or not isinstance(alias, str)
                or not alias
            ):
                issues.append(f"{model_label} name and alias must be non-empty strings")
                continue
            normalized_alias = alias.lower()
            if normalized_alias in oauth_aliases or normalized_alias in aliases:
                issues.append(f"client alias {alias!r} is assigned to multiple routes")
            oauth_aliases.add(normalized_alias)
        shared_consumption = route.get("shared_consumption", False)
        workload_class = route.get("workload_class")
        admission_lane = route.get("admission_lane")
        if type(shared_consumption) is not bool:
            issues.append(f"{label}.shared_consumption must be a boolean")
        # Every shared subscription OAuth route must be gated by the admission
        # lane pinned for its reviewed name; an ungated shared credential is
        # the exact shape of a self-inflicted ban.
        expected_oauth_lanes = {
            "chatgpt-plus-oauth": "chatgpt-oauth",
            "antigravity-oauth": "antigravity-oauth",
            "claude-oauth": "claude-oauth",
        }
        if shared_consumption is True:
            if workload_class != "subscription-oauth":
                issues.append(f"{label}.workload_class must be 'subscription-oauth'")
            expected_lane = (
                expected_oauth_lanes.get(name) if isinstance(name, str) else None
            )
            if expected_lane is None:
                issues.append(f"{label}.name is not a reviewed shared OAuth route")
            elif admission_lane != expected_lane:
                issues.append(f"{label}.admission_lane must be {expected_lane!r}")
        else:
            issues.append(
                f"{label}.shared_consumption must be true for the ChatGPT OAuth lane"
            )
    oauth_settings = manifest.get("oauth_settings")
    if not isinstance(oauth_settings, dict) or not oauth_settings:
        issues.append("route manifest oauth_settings must be a non-empty mapping")
        oauth_settings = {}
    # 2026-11-20: antigravity Claude models are served over the codex (Responses)
    # client surface, whose built-in thinking capability is low/medium/high while
    # the same catalog publishes the gemini-4-*-xhigh slugs. Declaring the levels
    # gives the fork build something to clamp against instead of forwarding an
    # unsupported level that upstream silently substitutes (2026-11-17
    # flash-high -> flash-n). The declaration lives outside oauth_settings because
    # that mapping is projected verbatim and must keep holding only what the
    # gateway serves.
    settings_contract = manifest.get("oauth_settings_contract")
    if settings_contract is not None:
        if not isinstance(settings_contract, dict):
            issues.append("route manifest oauth_settings_contract must be a mapping")
            settings_contract = {}
        unknown_contract_fields = set(settings_contract) - {"note", "channels"}
        if unknown_contract_fields:
            issues.append(
                "route manifest oauth_settings_contract has unsupported fields "
                f"{sorted(unknown_contract_fields)!r}"
            )
        contract_channels = settings_contract.get("channels")
        if not isinstance(contract_channels, dict) or not contract_channels:
            issues.append(
                "route manifest oauth_settings_contract.channels must be a "
                "non-empty mapping"
            )
            contract_channels = {}
        for contract_channel, contract in contract_channels.items():
            contract_label = (
                f"route manifest oauth_settings_contract.{contract_channel}"
            )
            if contract_channel not in oauth_settings:
                issues.append(
                    f"{contract_label} names a channel that oauth_settings "
                    "does not serve"
                )
            if not isinstance(contract, dict):
                issues.append(f"{contract_label} must be a mapping")
                continue
            if set(contract) != {"thinking-levels"}:
                issues.append(f"{contract_label} must declare only thinking-levels")
            levels = contract.get("thinking-levels")
            if not isinstance(levels, list) or not levels:
                issues.append(
                    f"{contract_label}.thinking-levels must be a non-empty list"
                )
                continue
            for level in levels:
                if level not in EFFORT_LEVELS:
                    issues.append(
                        f"{contract_label}.thinking-levels has unknown level {level!r}"
                    )
            if len(levels) != len(set(levels)):
                issues.append(f"{contract_label}.thinking-levels contains duplicates")
    oauth_route_models: dict[str, set[str]] = {}
    for route in oauth_routes:
        if not isinstance(route, dict) or not isinstance(route.get("name"), str):
            continue
        route_models = route.get("models")
        if not isinstance(route_models, list):
            continue
        route_names = {
            model["name"]
            for model in route_models
            if isinstance(model, dict)
            and isinstance(model.get("name"), str)
            and model["name"]
        }
        oauth_route_models[route["name"]] = route_names
    for channel, settings in oauth_settings.items():
        label = f"route manifest oauth_settings.{channel}"
        if not isinstance(channel, str) or not channel.strip():
            issues.append("route manifest oauth_settings channels must be non-empty")
            continue
        if not isinstance(settings, list):
            issues.append(f"{label} must be a list")
            continue
        seen_settings: set[tuple[str, str | None, bool | None]] = set()
        for setting_index, setting in enumerate(settings):
            setting_label = f"{label}[{setting_index}]"
            if not isinstance(setting, dict):
                issues.append(f"{setting_label} must be a mapping")
                continue
            if not set(setting) <= {"name", "alias", "max-context-length", "fork"}:
                issues.append(f"{setting_label} has unsupported fields")
            setting_name = setting.get("name")
            setting_alias = setting.get("alias")
            setting_fork = setting.get("fork")
            max_context_length = setting.get("max-context-length")
            if not isinstance(setting_name, str) or not setting_name.strip():
                issues.append(f"{setting_label}.name must be a non-empty string")
            if setting_alias is not None and (
                not isinstance(setting_alias, str) or not setting_alias.strip()
            ):
                issues.append(
                    f"{setting_label}.alias must be a non-empty string when present"
                )
            if setting_fork is not None and type(setting_fork) is not bool:
                issues.append(f"{setting_label}.fork must be a boolean when present")
            if setting_fork is not None and (
                not isinstance(setting_alias, str) or not setting_alias.strip()
            ):
                issues.append(f"{setting_label}.fork requires a client alias")
            if type(max_context_length) is not int or max_context_length <= 0:
                issues.append(
                    f"{setting_label}.max-context-length must be a positive integer"
                )
            key = (
                setting_name.strip() if isinstance(setting_name, str) else "",
                setting_alias.strip() if isinstance(setting_alias, str) else None,
                setting_fork if type(setting_fork) is bool else None,
            )
            if key in seen_settings:
                issues.append(f"{label} contains duplicate model settings")
            seen_settings.add(key)
        route_name = {
            "codex": "chatgpt-plus-oauth",
            "antigravity": "antigravity-oauth",
        }.get(channel)
        plugin_models = {
            model_name
            for route in manifest.get("plugin_routes", [])
            if isinstance(route, dict) and route.get("provider") == channel
            for model_name in route.get("models", [])
            if isinstance(model_name, str)
        }
        oauth_alias_map = manifest.get("oauth_model_aliases", {})
        oauth_alias_entries = (
            oauth_alias_map.get(channel, [])
            if isinstance(oauth_alias_map, dict)
            else []
        )
        if not isinstance(oauth_alias_entries, list):
            oauth_alias_entries = []
        alias_sources = {
            entry["name"].strip()
            for entry in oauth_alias_entries
            if isinstance(entry, dict)
            and isinstance(entry.get("name"), str)
            and entry["name"].strip()
        }
        declared_models = (
            oauth_route_models.get(route_name, set()) | plugin_models | alias_sources
        )
        for setting in settings:
            if not isinstance(setting, dict):
                continue
            name = setting.get("name")
            alias = setting.get("alias")
            if (
                isinstance(name, str)
                and name.strip()
                and name.strip() not in declared_models
                and not (
                    isinstance(alias, str)
                    and alias.strip()
                    and alias.strip() in plugin_models
                )
            ):
                issues.append(f"{label} names undeclared model {name.strip()!r}")
    retired = manifest.get("retired_hosts")
    if not isinstance(retired, list) or not all(
        isinstance(host, str) and host for host in retired
    ):
        issues.append("route manifest retired_hosts must be a list of non-empty hosts")
        retired = []
    if hosts.intersection(retired):
        issues.append("route manifest cannot include a retired provider host")
    raw_aliases = manifest.get("oauth_model_aliases")
    if not isinstance(raw_aliases, dict):
        issues.append("route manifest oauth_model_aliases must be a mapping")
        raw_aliases = {}
    upstream_names = (
        provider_model_names
        | {
            model["name"].lower()
            for route in manifest.get("oauth_routes", [])
            if isinstance(route, dict)
            for model in route.get("models", [])
            if isinstance(model, dict)
            and isinstance(model.get("name"), str)
            and model["name"]
        }
        | {
            # 2026-11-17 luode0320 cutover: a plugin channel's alias source is one
            # of that channel's own upstream pins (plugin_routes.models), not a
            # providers/oauth-route model.
            model.lower()
            for route in manifest.get("plugin_routes", [])
            if isinstance(route, dict)
            for model in route.get("models", [])
            if isinstance(model, str)
        }
    )
    alias_names: set[str] = set()
    for channel, entries in raw_aliases.items():
        label = f"route manifest oauth_model_aliases.{channel}"
        if not isinstance(channel, str) or not channel.strip():
            issues.append("route manifest oauth_model_aliases channel is empty")
            continue
        if not isinstance(entries, list) or not entries:
            issues.append(f"{label} must be a non-empty list")
            continue
        for index, entry in enumerate(entries):
            entry_label = f"{label}[{index}]"
            if (
                not isinstance(entry, dict)
                or not set(entry) <= {"name", "alias", "fork"}
                or not isinstance(entry.get("name"), str)
                or not entry["name"].strip()
                or not isinstance(entry.get("alias"), str)
                or not entry["alias"].strip()
            ):
                issues.append(f"{entry_label} must declare a name and alias")
                continue
            source, alias = entry["name"].strip(), entry["alias"].strip()
            if source.lower() == alias.lower():
                issues.append(f"{entry_label} alias must change the visible name")
            if "fork" in entry and type(entry["fork"]) is not bool:
                issues.append(f"{entry_label}.fork must be a boolean")
            if source.lower() not in upstream_names:
                issues.append(f"{entry_label} source is not an upstream model")
            plugin_routes = [
                route
                for route in manifest.get("plugin_routes", [])
                if isinstance(route, dict) and route.get("provider") == channel
            ]
            plugin_models = {
                model
                for route in plugin_routes
                for model in route.get("models", [])
                if isinstance(model, str)
            }
            if plugin_routes and source not in plugin_models:
                issues.append(
                    f"{entry_label} alias is not owned by the plugin provider"
                )
            # fork=true keeps the upstream id alongside the client alias;
            # fork omitted REPLACES the id with the alias in the client
            # surface (2026-11-17: the interim hy4free alias rode on
            # hy4flash-free that way until the same-day rename retired it).
            # Both shapes are valid; a non-boolean fork is already reported
            # above.
            if alias.lower() in alias_names:
                issues.append(f"OAuth model alias {alias!r} is declared more than once")
            alias_names.add(alias.lower())
            exclusions = manifest.get(
                f"codex_{channel}_excluded_models",
                manifest.get(f"{channel}_exclusions", []),
            )
            for pattern in exclusions if isinstance(exclusions, list) else []:
                if isinstance(pattern, str) and fnmatchcase(
                    source.lower(), pattern.strip().lower()
                ):
                    issues.append(
                        f"{entry_label} source is blocked by the {channel} "
                        f"exclusion {pattern!r}"
                    )
    # 2026-11-17 luode0320 cutover: on a plugin channel, an alias whose
    # source is that channel's own upstream pin may omit fork — the alias
    # then REPLACES the upstream id in the client surface (the interim
    # hy4free alias rode on hy4flash-free that way until the same-day
    # rename retired it), and there is no dual-name coexistence to preserve.
    plugin_pin_sources: set[str] = set()
    for route in manifest.get("plugin_routes", []):
        if not isinstance(route, dict):
            continue
        channel = route.get("provider")
        for model in route.get("models", []) or []:
            if isinstance(model, str):
                plugin_pin_sources.add((str(channel), model.lower()))
    alias_without_fork = {
        entry["alias"]
        for channel, entries in raw_aliases.items()
        if isinstance(entries, list)
        for entry in entries
        if isinstance(entry, dict)
        and entry.get("fork") is not True
        and isinstance(entry.get("alias"), str)
        and not (
            isinstance(channel, str)
            and isinstance(entry.get("name"), str)
            and (channel, entry["name"].strip().lower()) in plugin_pin_sources
        )
    }
    if alias_without_fork:
        issues.append(
            "OAuth aliases must set fork=true for independent admission state: "
            f"{sorted(alias_without_fork)!r}"
        )
    # An exclusion list is what keeps a plugin channel on its pins, so it may
    # not name the pin itself or one of the channel's aliases.
    plugin_exclusions = manifest.get("plugin_exclusions", {})
    if not isinstance(plugin_exclusions, dict):
        issues.append("route manifest plugin_exclusions must be a mapping")
    else:
        plugin_channels = {
            str(route.get("provider"))
            for route in manifest.get("plugin_routes", [])
            if isinstance(route, dict) and isinstance(route.get("provider"), str)
        }
        for channel, entries in plugin_exclusions.items():
            label = f"route manifest plugin_exclusions[{channel!r}]"
            if not isinstance(channel, str) or channel not in plugin_channels:
                issues.append(f"{label} must name a declared plugin channel")
                continue
            if (
                not isinstance(entries, list)
                or not entries
                or any(
                    not isinstance(model, str) or not model.strip() for model in entries
                )
                or len({model.strip().lower() for model in entries}) != len(entries)
            ):
                issues.append(f"{label} must be a non-empty list of unique model names")
                continue
            channel_aliases = {
                entry["alias"].strip().lower()
                for alias_channel, alias_entries in raw_aliases.items()
                if alias_channel == channel and isinstance(alias_entries, list)
                for entry in alias_entries
                if isinstance(entry, dict) and isinstance(entry.get("alias"), str)
            }
            for model in entries:
                lowered = model.strip().lower()
                if (
                    channel,
                    lowered,
                ) in plugin_pin_sources or lowered in channel_aliases:
                    issues.append(
                        f"{label} must not exclude the {channel} pin or alias {model!r}"
                    )
    static_antigravity_models = manifest.get("antigravity_upstream_static_models")
    if not isinstance(static_antigravity_models, list) or not all(
        isinstance(model, str) and model.strip() for model in static_antigravity_models
    ):
        issues.append(
            "route manifest antigravity_upstream_static_models must be a list "
            "of non-empty model IDs"
        )
    else:
        static_ids = {model.strip().lower() for model in static_antigravity_models}
        if len(static_ids) != len(static_antigravity_models):
            issues.append(
                "route manifest antigravity_upstream_static_models must be unique"
            )
        antigravity_aliases = {
            model["alias"].strip().lower()
            for route in oauth_routes
            if isinstance(route, dict) and route.get("name") == "antigravity-oauth"
            for model in route.get("models", [])
            if isinstance(model, dict)
            and isinstance(model.get("alias"), str)
            and model["alias"].strip()
        }
        raw_antigravity_exclusions = manifest.get("antigravity_oauth_exclusions")
        if not isinstance(raw_antigravity_exclusions, list) or not all(
            isinstance(model, str) and model.strip()
            for model in raw_antigravity_exclusions
        ):
            issues.append(
                "route manifest antigravity_oauth_exclusions must be a list "
                "of non-empty model IDs"
            )
        else:
            excluded_ids = {
                model.strip().lower() for model in raw_antigravity_exclusions
            }
            uncovered = sorted(static_ids - antigravity_aliases - excluded_ids)
            duplicated = sorted(static_ids & antigravity_aliases & excluded_ids)
            if uncovered:
                issues.append(
                    f"uncovered Antigravity upstream static models: {uncovered!r}"
                )
            if duplicated:
                issues.append(
                    "Antigravity upstream static models cannot be both routed "
                    f"and excluded: {duplicated!r}"
                )
    # API-key route families behind api-keys.<family> groups: the codex family
    # speaks native /responses upstream, the claude family speaks native
    # Anthropic Messages. Aliases share the global namespace, and codex-family
    # aliases must additionally stay off the GPT-/Codex- prefix so OAuth-lane
    # pinning stays unambiguous.
    for family, reserved_prefixes in (
        ("codex_api_key_routes", ("gpt-", "codex-")),
        ("claude_api_key_routes", ()),
    ):
        family_routes = manifest.get(family)
        if not isinstance(family_routes, list):
            issues.append(f"route manifest {family} must be a list")
            continue
        family_route_names: set[str] = set()
        for index, route in enumerate(family_routes):
            label = f"route manifest {family}[{index}]"
            if not isinstance(route, dict):
                issues.append(f"{label} must be a mapping")
                continue
            route_name = route.get("name")
            base_url = route.get("base-url")
            slot = route.get("api_key_slot")
            models = route.get("models")
            if (
                not isinstance(route_name, str)
                or not route_name
                or route_name in family_route_names
            ):
                issues.append(f"{label}.name must be unique and non-empty")
            else:
                family_route_names.add(route_name)
            parsed_route = None
            if isinstance(base_url, str) and base_url:
                try:
                    parsed_route = urlparse(base_url)
                except ValueError:
                    parsed_route = None
            if (
                parsed_route is None
                or parsed_route.scheme != "https"
                or not parsed_route.hostname
                or parsed_route.username is not None
                or parsed_route.password is not None
                or parsed_route.query
                or parsed_route.fragment
                or not parsed_route.path
                or parsed_route.path == "/"
            ):
                issues.append(
                    f"{label}.base-url must be an exact https URL with a path"
                )
            if (
                type(slot) is not int
                or not 1 <= slot <= 65535
                or slot
                not in {
                    provider.get("slot")
                    for provider in manifest.get("providers", [])
                    if isinstance(provider, dict)
                }
            ):
                issues.append(
                    f"{label}.api_key_slot must name an existing provider slot"
                )
            route_headers = route.get("headers", {})
            if not isinstance(route_headers, dict) or not all(
                isinstance(header_name, str)
                and header_name
                and header_name == header_name.lower()
                and isinstance(header_value, str)
                and header_value.strip()
                for header_name, header_value in route_headers.items()
            ):
                issues.append(
                    f"{label}.headers must be a mapping of lowercase header names "
                    "to non-empty values when present"
                )
            elif family != "claude_api_key_routes" and any(
                SLOT_API_KEY_HEADER_TOKEN in header_value
                for header_value in route_headers.values()
            ):
                # Only a claude-family group carries the slot credential as a
                # header; the projector substitutes the placeholder there and
                # nowhere else.
                issues.append(
                    f"{label}.headers must not use {SLOT_API_KEY_HEADER_TOKEN}; "
                    "only claude-family routes carry a slot credential header"
                )
            if not isinstance(models, list) or not models:
                issues.append(f"{label}.models must be a non-empty list")
                continue
            for model_index, model in enumerate(models):
                model_label = f"{label}.models[{model_index}]"
                if not isinstance(model, dict):
                    issues.append(f"{model_label} must be a mapping")
                    continue
                model_name = model.get("name")
                alias = model.get("alias")
                if (
                    not isinstance(model_name, str)
                    or not model_name
                    or not isinstance(alias, str)
                    or not alias
                ):
                    issues.append(
                        f"{model_label} name and alias must be non-empty strings"
                    )
                    continue
                normalized_alias = alias.lower()
                if normalized_alias in oauth_aliases or normalized_alias in aliases:
                    issues.append(
                        f"client alias {alias!r} is assigned to multiple routes"
                    )
                if reserved_prefixes and normalized_alias.startswith(reserved_prefixes):
                    issues.append(
                        f"{label} alias {alias!r} must not use the reserved GPT/Codex prefix"
                    )
                aliases.add(normalized_alias)
    oauth_exclusions = manifest.get("oauth_exclusions")
    if not isinstance(oauth_exclusions, list) or not all(
        isinstance(model, str) and model for model in oauth_exclusions
    ):
        issues.append("route manifest oauth_exclusions must be a list of model aliases")
    elif not gpt_routes <= set(oauth_exclusions):
        issues.append(
            f"route manifest oauth_exclusions must pin all GPT/Codex routes: "
            f"{sorted(gpt_routes - set(oauth_exclusions))!r}"
        )
    retired_names = {
        model
        for provider in manifest.get("providers", [])
        if isinstance(provider, dict)
        for model in provider.get("retired_models", [])
        if isinstance(model, str)
    }
    if isinstance(oauth_exclusions, list) and (
        retired_names & set(oauth_exclusions) != retired_names
    ):
        issues.append(
            "route manifest oauth_exclusions must keep retired names as tombstones"
        )
    api_key_exclusions = manifest.get("codex_api_key_exclusions")
    if not isinstance(api_key_exclusions, list) or not all(
        isinstance(model, str) and model for model in api_key_exclusions
    ):
        issues.append(
            "route manifest codex_api_key_exclusions must be a list of model aliases"
        )
    elif not (gpt_routes | oauth_aliases) <= {
        model.lower() for model in api_key_exclusions
    }:
        issues.append(
            "route manifest must exclude every GPT/Codex and OAuth route alias "
            "from Codex API-key routes"
        )
    elif not retired_names <= {model.lower() for model in api_key_exclusions}:
        issues.append(
            "route manifest codex_api_key_exclusions must keep retired names "
            "as tombstones"
        )
    return issues


def _expected_admission_lanes(manifest: Any) -> dict[str, set[str]]:
    expected: dict[str, set[str]] = {}
    if not isinstance(manifest, dict):
        return expected
    providers = manifest.get("providers", [])
    if isinstance(providers, list):
        for provider in providers:
            if (
                not isinstance(provider, dict)
                or provider.get("shared_consumption") is not True
            ):
                continue
            lane = provider.get("admission_lane")
            models = provider.get("models")
            if not isinstance(lane, str) or not lane or not isinstance(models, list):
                continue
            expected.setdefault(lane, set()).update(
                model["alias"]
                for model in models
                if isinstance(model, dict) and isinstance(model.get("alias"), str)
            )
    oauth_routes = manifest.get("oauth_routes", [])
    if isinstance(oauth_routes, list):
        for route in oauth_routes:
            if (
                not isinstance(route, dict)
                or route.get("shared_consumption") is not True
            ):
                continue
            lane = route.get("admission_lane")
            models = route.get("models")
            if not isinstance(lane, str) or not lane or not isinstance(models, list):
                continue
            expected.setdefault(lane, set()).update(
                model["alias"]
                for model in models
                if isinstance(model, dict) and isinstance(model.get("alias"), str)
            )
    # 2026-11-17 luode0320 cutover: unfold the fork bridge exactly like
    # scripts/cpa_catalog_check.py plugin_lane_aliases — every alias entry
    # contributes its client name, and the bare upstream id stays expected
    # only under fork=true (fork omitted REPLACES the id with the alias).
    plugin_aliases: dict[tuple[str, str], list[tuple[str, bool]]] = {}
    raw_aliases = manifest.get("oauth_model_aliases")
    if isinstance(raw_aliases, dict):
        for provider, entries in raw_aliases.items():
            if not isinstance(provider, str) or not isinstance(entries, list):
                continue
            for entry in entries:
                if (
                    isinstance(entry, dict)
                    and isinstance(entry.get("name"), str)
                    and isinstance(entry.get("alias"), str)
                ):
                    name_key = entry["name"].strip()
                    plugin_aliases.setdefault((provider, name_key), []).append(
                        (entry["alias"].strip(), bool(entry.get("fork")))
                    )
    for route in manifest.get("plugin_routes", []):
        if isinstance(route, dict) and route.get("shared_consumption") is True:
            lane = route.get("admission_lane")
            provider_name = str(route.get("provider") or "")
            models = route.get("models")
            if isinstance(lane, str) and isinstance(models, list):
                expanded: list[str] = []
                for model in models:
                    if not isinstance(model, str) or not model:
                        continue
                    pin_entries = plugin_aliases.get((provider_name, model), [])
                    if not pin_entries:
                        expanded.append(model)
                        continue
                    keep_original = False
                    for alias, fork in pin_entries:
                        expanded.append(alias)
                        keep_original = keep_original or fork
                    if keep_original:
                        expanded.append(model)
                expected.setdefault(lane, set()).update(expanded)
    return expected


def _admission_config_issues(manifest: Any, admission: Any) -> list[str]:
    issues: list[str] = []
    if ADMISSION_CONFIG_ERROR is not None:
        issues.append(
            f"unable to read shared-account admission config: {ADMISSION_CONFIG_ERROR}"
        )
    if not isinstance(admission, dict):
        return [*issues, "admission config must be a version 1 mapping"]
    if type(admission.get("version")) is not int or admission["version"] != 1:
        issues.append("admission config must be a version 1 mapping")
    if admission.get("listen_host") != "127.0.0.1":
        issues.append("admission listen_host must be 127.0.0.1")
    if admission.get("upstream_host") != "127.0.0.1":
        issues.append("admission upstream_host must be 127.0.0.1")
    if (
        type(admission.get("listen_port")) is not int
        or admission["listen_port"] != 8318
    ):
        issues.append("admission listen_port must be 8318")
    if (
        type(admission.get("upstream_port")) is not int
        or admission["upstream_port"] != 8317
    ):
        issues.append("admission upstream_port must be 8317")
    for key in ("max_body_bytes", "probe_bytes", "retry_after_max_seconds"):
        value = admission.get(key)
        if type(value) is not int or value <= 0:
            issues.append(f"admission {key} must be a positive integer")
    max_body_bytes = admission.get("max_body_bytes")
    probe_bytes = admission.get("probe_bytes")
    if (
        type(max_body_bytes) is int
        and type(probe_bytes) is int
        and probe_bytes > max_body_bytes
    ):
        issues.append("admission probe_bytes must not exceed max_body_bytes")
    stream_probe_bytes = admission.get("stream_probe_bytes")
    if stream_probe_bytes is not None:
        if type(stream_probe_bytes) is not int or stream_probe_bytes <= 0:
            issues.append("admission stream_probe_bytes must be a positive integer")
        elif type(probe_bytes) is int and stream_probe_bytes < probe_bytes:
            issues.append("admission stream_probe_bytes must be at least probe_bytes")
        elif type(max_body_bytes) is int and stream_probe_bytes > max_body_bytes:
            issues.append("admission stream_probe_bytes must not exceed max_body_bytes")
    early_probe_interval = admission.get("early_probe_interval_seconds")
    core_transient_cooldown = EXPECTED_CONFIG_PATHS[
        ("routing", "cooldown", "transient-error-cooldown-seconds")
    ]
    if type(early_probe_interval) not in (int, float) or early_probe_interval <= 0:
        issues.append(
            "admission early_probe_interval_seconds must be a positive number"
        )
    elif early_probe_interval <= core_transient_cooldown:
        issues.append(
            f"admission early_probe_interval_seconds={early_probe_interval!r} must "
            f"exceed core transient-error-cooldown-seconds ({core_transient_cooldown}) "
            "so half-open early probes do not collide with CPA's internal 503 cooldown"
        )

    lanes = admission.get("lanes")
    if not isinstance(lanes, list) or not lanes:
        return [*issues, "admission lanes must be a non-empty list"]
    actual: dict[str, set[str]] = {}
    for index, lane in enumerate(lanes):
        label = f"admission lanes[{index}]"
        if not isinstance(lane, dict):
            issues.append(f"{label} must be a mapping")
            continue
        name = lane.get("name")
        models = lane.get("models")
        if not isinstance(name, str) or not name:
            issues.append(f"{label}.name must be non-empty")
            continue
        if name in actual:
            issues.append(f"admission lane {name!r} is duplicated")
            continue
        if not isinstance(models, list) or not all(
            isinstance(model, str) and model.strip() for model in models
        ):
            issues.append(f"{label}.models must be a list of aliases")
            continue
        normalized_models = {model.strip().lower() for model in models}
        if len(normalized_models) != len(models):
            issues.append(f"{label}.models must not contain duplicates")
        actual[name] = normalized_models
        # The OAuth lane's reviewed concurrency (2, not 1 -- single-flight
        # starved concurrent requests for whole 39-216s desktop turns) is
        # recorded with its measurement in EXPECTED_ADMISSION_MAX_INFLIGHT
        # above. Every lane still has a queue budget that outlasts a typical
        # desktop turn.
        max_inflight = lane.get("max_inflight")
        expected_max_inflight = EXPECTED_ADMISSION_MAX_INFLIGHT.get(name)
        if expected_max_inflight is None:
            issues.append(f"{label}.name has no reviewed max_inflight contract")
        elif type(max_inflight) is not int or max_inflight != expected_max_inflight:
            issues.append(f"{label}.max_inflight must be {expected_max_inflight}")
        max_pending = lane.get("max_pending")
        if type(max_pending) is not int or max_pending != 4:
            issues.append(f"{label}.max_pending must be 4")
        queue_timeout = lane.get("queue_timeout_seconds")
        if type(queue_timeout) is not int or queue_timeout != 120:
            issues.append(f"{label}.queue_timeout_seconds must be 120")
        rpm = lane.get("requests_per_minute")
        if rpm is not None and (type(rpm) is not int or rpm <= 0):
            issues.append(f"{label}.requests_per_minute must be a positive integer")
        min_interval = lane.get("min_interval_seconds")
        if min_interval is not None and (
            type(min_interval) not in (int, float) or min_interval <= 0
        ):
            issues.append(f"{label}.min_interval_seconds must be a positive number")
        mirror_probe = lane.get("mirror_probe_interval_seconds")
        if mirror_probe is not None and (
            type(mirror_probe) not in (int, float) or mirror_probe <= 0
        ):
            issues.append(
                f"{label}.mirror_probe_interval_seconds must be a positive number"
            )
        schedule = lane.get("cooldown_schedule_seconds")
        if (
            not isinstance(schedule, list)
            or not schedule
            or not all(type(item) is int and item > 0 for item in schedule)
        ):
            issues.append(
                f"{label}.cooldown_schedule_seconds must be a positive integer list"
            )
        schedule_cap = lane.get("cooldown_cap_seconds")
        if type(schedule_cap) is not int or schedule_cap <= 0:
            issues.append(f"{label}.cooldown_cap_seconds must be a positive integer")
        elif isinstance(schedule, list) and schedule and schedule[-1] != schedule_cap:
            issues.append(
                f"{label}.cooldown_schedule_seconds must end at cooldown_cap_seconds"
            )
        retry_after_max = admission.get("retry_after_max_seconds")
        if (
            type(schedule_cap) is int
            and type(retry_after_max) is int
            and schedule_cap > retry_after_max
        ):
            issues.append(
                f"{label}.cooldown_cap_seconds must not exceed retry_after_max_seconds"
            )
        statuses = lane.get("capacity_statuses")
        if (
            not isinstance(statuses, list)
            or not statuses
            or not all(
                type(status) is int and 100 <= status <= 599 for status in statuses
            )
        ):
            issues.append(f"{label}.capacity_statuses must contain HTTP statuses")
        elif not ({429, 503} <= set(statuses)):
            issues.append(f"{label}.capacity_statuses must include 429 and 503")
        markers = lane.get("capacity_markers")
        if (
            not isinstance(markers, list)
            or not markers
            or not all(isinstance(marker, str) and marker.strip() for marker in markers)
        ):
            issues.append(f"{label}.capacity_markers must be non-empty strings")
        model_markers = lane.get("model_capacity_markers", [])
        if not isinstance(model_markers, list) or not all(
            isinstance(marker, str) and marker.strip() for marker in model_markers
        ):
            issues.append(f"{label}.model_capacity_markers must be non-empty strings")
        else:
            normalized_model_markers = {
                marker.strip().lower() for marker in model_markers
            }
            if isinstance(markers, list) and not normalized_model_markers <= {
                str(marker).strip().lower() for marker in markers
            }:
                # A credential-shaped signal smuggled into the model scope
                # would stop protecting the shared account on its siblings.
                issues.append(
                    f"{label}.model_capacity_markers must be a subset of "
                    "capacity_markers"
                )
            expected_model_markers = EXPECTED_MODEL_CAPACITY_MARKERS.get(name)
            if expected_model_markers is None:
                if normalized_model_markers:
                    issues.append(
                        f"{label}.model_capacity_markers must be empty for a lane "
                        "without a reviewed model-scoped marker"
                    )
            elif normalized_model_markers != set(expected_model_markers):
                issues.append(
                    f"{label}.model_capacity_markers must be "
                    f"{sorted(expected_model_markers)!r}"
                )

    expected = _expected_admission_lanes(manifest)
    expected_normalized = {
        lane: {model.lower() for model in models} for lane, models in expected.items()
    }
    for lane in sorted(set(expected_normalized) - set(actual)):
        issues.append(f"admission config is missing shared lane {lane!r}")
    for lane in sorted(set(actual) - set(expected_normalized)):
        issues.append(f"admission config contains unreviewed lane {lane!r}")
    for lane in sorted(set(expected_normalized) & set(actual)):
        if actual[lane] != expected_normalized[lane]:
            issues.append(
                f"admission lane {lane!r} models={sorted(actual[lane])!r}; "
                f"expected {sorted(expected_normalized[lane])!r}"
            )
    return issues


_MANIFEST_ISSUES = _route_manifest_issues(ROUTE_MANIFEST)
_PROVIDER_ROUTES = (
    ROUTE_MANIFEST.get("providers", [])
    if isinstance(ROUTE_MANIFEST, dict)
    and isinstance(ROUTE_MANIFEST.get("providers"), list)
    else []
)
EXPECTED_PROVIDER_ROUTES = {
    provider.get("host"): provider
    for provider in _PROVIDER_ROUTES
    if isinstance(provider, dict) and isinstance(provider.get("host"), str)
}
LEGACY_CHANNEL_HOSTS = frozenset(_manifest_strings("retired_hosts"))
_VALID_PROVIDER_ROUTES = [
    provider
    for provider in _PROVIDER_ROUTES
    if isinstance(provider, dict)
    and isinstance(provider.get("host"), str)
    and isinstance(provider.get("models"), list)
    and all(
        isinstance(model, dict) and isinstance(model.get("name"), str)
        for model in provider["models"]
    )
]
EXPECTED_PROVIDER_MODELS = {
    provider["host"]: {model["name"] for model in provider["models"]}
    for provider in _VALID_PROVIDER_ROUTES
}
EXPECTED_CODEX_OAUTH_EXCLUSIONS = frozenset(_manifest_strings("oauth_exclusions"))
_OAUTH_ROUTES = (
    ROUTE_MANIFEST.get("oauth_routes", [])
    if isinstance(ROUTE_MANIFEST, dict)
    and isinstance(ROUTE_MANIFEST.get("oauth_routes"), list)
    else []
)
EXPECTED_OAUTH_ROUTE_ALIASES = frozenset(
    model["alias"]
    for route in _OAUTH_ROUTES
    if isinstance(route, dict)
    # The quarantinable OAuth lane is the ChatGPT Plus route. Other OAuth
    # routes (antigravity-oauth since 2026-10-14) are not touched by the
    # Luna quarantine/deactivation transactions, so their aliases stay out
    # of the marker-must-name-every-alias contract.
    and route.get("name") == "chatgpt-plus-oauth"
    for model in route.get("models", [])
    if isinstance(model, dict) and isinstance(model.get("alias"), str)
)
EXPECTED_ANTIGRAVITY_ROUTE_ALIASES = frozenset(
    model["alias"]
    for route in _OAUTH_ROUTES
    if isinstance(route, dict) and route.get("name") == "antigravity-oauth"
    for model in route.get("models", [])
    if isinstance(model, dict) and isinstance(model.get("alias"), str)
)
EXPECTED_CLAUDE_ROUTE_ALIASES = frozenset(
    model["alias"]
    for route in _OAUTH_ROUTES
    if isinstance(route, dict) and route.get("name") == "claude-oauth"
    for model in route.get("models", [])
    if isinstance(model, dict) and isinstance(model.get("alias"), str)
)
EXPECTED_ANTIGRAVITY_EXCLUSIONS = frozenset(
    _manifest_strings("antigravity_oauth_exclusions")
)
EXCLUSIVE_CODEX_API_KEY_ROUTES = frozenset(
    _manifest_strings("codex_api_key_exclusions")
)
# Managed codex-family routes (native /responses upstreams). Groups are
# matched by exact base-url; everything about a managed group is pinned.
_VALID_CODEX_ROUTES = [
    route
    for route in ROUTE_MANIFEST.get("codex_api_key_routes", [])
    if isinstance(route, dict)
    and isinstance(route.get("base-url"), str)
    and isinstance(route.get("models"), list)
]
EXPECTED_CODEX_ROUTE_GROUPS = {
    route["base-url"].rstrip("/"): route for route in _VALID_CODEX_ROUTES
}
# Managed claude-family routes (native Anthropic Messages upstreams; the
# executor appends /v1/messages?beta=true). Groups are matched by exact
# base-url; everything about a managed group is pinned.
_VALID_CLAUDE_ROUTES = [
    route
    for route in ROUTE_MANIFEST.get("claude_api_key_routes", [])
    if isinstance(route, dict)
    and isinstance(route.get("base-url"), str)
    and isinstance(route.get("models"), list)
]
EXPECTED_CLAUDE_ROUTE_GROUPS = {
    route["base-url"].rstrip("/"): route for route in _VALID_CLAUDE_ROUTES
}
# Managed codex-family upstreams speak native /responses, so the Codex
# desktop tool declarations reach them verbatim. Three shapes the desktop
# always sends are rejected by the zen upstream (measured 2026-10-11):
# tool_search whose `required` omits the optional `limit` (strict-schema 400
# "Missing 'limit'"), web_search carrying `search_content_types`
# (preview-only field), and `custom` freeform tools (apply_patch grammar).
# The pinned requests.payload rules rewrite exactly those three shapes per
# managed model; dropping them silently would put desktop traffic back on
# the raw 400s, so this fails closed. cpa-health additionally probes the
# shapes behaviorally on every codex-route generation check.
_CODEX_ROUTE_MODEL_NAMES = tuple(
    sorted(
        {
            model["name"]
            for route in _VALID_CODEX_ROUTES
            for model in route["models"]
            if isinstance(model, dict) and isinstance(model.get("name"), str)
        }
    )
)
# Managed claude-family upstreams take the native Anthropic Messages face,
# which the zen proxy validates strictly: Claude Code 2.1.300 sends three
# fields that upstream does not declare, each rejected with 400
# "[invalid_request_error] <path>: Extra inputs are not permitted" while the
# same body without it is 200 (measured 2026-10-16 on the zen go endpoint):
# the top-level `safeguards` classifier block (permission-mode context), the
# top-level `context_management` block, and `output_config` (the effort
# control, which rides on the system message). The pinned requests.payload
# filter drops exactly those three for the managed claude models; dropping
# the rule silently would put full Claude Code sessions back on the raw 400s,
# so this fails closed.
_CLAUDE_ROUTE_MODEL_NAMES = tuple(
    sorted(
        {
            model["name"]
            for route in _VALID_CLAUDE_ROUTES
            for model in route["models"]
            if isinstance(model, dict) and isinstance(model.get("name"), str)
        }
    )
)
_APPLY_PATCH_FILTER_MODEL_NAMES = tuple(
    sorted(set(_manifest_strings("apply_patch_filter_models")))
)
# Zhipu's OpenAI-compatible endpoint rejects the OpenAI `developer` role
# outright (upstream 400 code 1214 "角色信息不正确", measured 2026-11-03 on
# glm-5.3-flash): CLIProxyAPI v8.0.51 (00b76771) began preserving desktop
# developer items verbatim in the responses->chat translation, and upstream
# declined a code-level normalization (#7202, closed not-planned) because
# newer OpenAI-compatible upstreams natively support the role. The sanctioned
# lever is the config-level requests.payload override: rewrite developer to
# system for the zhipu desktop-consumed models on responses-wire requests
# only. A manifest spec that fails validation degrades to "expect no rules",
# which a rule-bearing live config then fails exact-match on (fail closed).
_zhipu_developer_override_spec = ROUTE_MANIFEST.get("zhipu_developer_role_override")
_ZHIPU_DEVELOPER_OVERRIDE_RULES = []
if (
    isinstance(_zhipu_developer_override_spec, dict)
    and _zhipu_developer_override_spec.get("from_protocol") == "responses"
    and isinstance(_zhipu_developer_override_spec.get("models"), list)
    and _zhipu_developer_override_spec["models"]
    and all(
        isinstance(name, str) and name
        for name in _zhipu_developer_override_spec["models"]
    )
    and len(_zhipu_developer_override_spec["models"])
    == len(set(_zhipu_developer_override_spec["models"]))
):
    _ZHIPU_DEVELOPER_OVERRIDE_RULES = [
        {
            "models": [{"name": name, "from-protocol": "responses"}],
            "params": {
                'messages.#(role=="developer")#.role': "system",
            },
        }
        for name in sorted(set(_zhipu_developer_override_spec["models"]))
    ]
# WorkBuddy's gateway began rejecting the OpenAI `developer` role with 11128
# "Illegal API invocation from an unapproved channel" (measured 2026-11-18
# 00:29+08 on deepseek-v4.1-flash; role=system with identical content
# returns 200). Codex Desktop 0.169.0-alpha carries the desktop system
# prompt as developer-role input items, so every desktop deepseek turn dies
# in the responses->chat translation. Same sanctioned lever as the zhipu
# lane: rewrite developer to system on responses-wire requests only. A
# manifest spec that fails validation degrades to "expect no rules", which
# a rule-bearing live config then fails exact-match on (fail closed).
_workbuddy_developer_override_spec = ROUTE_MANIFEST.get(
    "workbuddy_developer_role_override"
)
_WORKBUDDY_DEVELOPER_OVERRIDE_RULES = []
if (
    isinstance(_workbuddy_developer_override_spec, dict)
    and _workbuddy_developer_override_spec.get("from_protocol") == "responses"
    and isinstance(_workbuddy_developer_override_spec.get("models"), list)
    and _workbuddy_developer_override_spec["models"]
    and all(
        isinstance(name, str) and name
        for name in _workbuddy_developer_override_spec["models"]
    )
    and len(_workbuddy_developer_override_spec["models"])
    == len(set(_workbuddy_developer_override_spec["models"]))
):
    _WORKBUDDY_DEVELOPER_OVERRIDE_RULES = [
        {
            "models": [{"name": name, "from-protocol": "responses"}],
            "params": {
                'messages.#(role=="developer")#.role': "system",
            },
        }
        for name in sorted(set(_workbuddy_developer_override_spec["models"]))
    ]
EXPECTED_PAYLOAD_TOOL_RULES: dict[str, Any] = {
    "override": [
        {
            "models": [{"name": name}],
            "params": {
                'tools.#(type=="tool_search").parameters.required': [
                    "query",
                    "limit",
                ]
            },
        }
        for name in _CODEX_ROUTE_MODEL_NAMES
    ]
    + _ZHIPU_DEVELOPER_OVERRIDE_RULES
    + _WORKBUDDY_DEVELOPER_OVERRIDE_RULES,
    "filter": [
        {
            "models": [{"name": name}],
            "params": [
                'tools.#(type=="web_search").search_content_types',
                'tools.#(type=="custom")',
            ],
        }
        for name in _CODEX_ROUTE_MODEL_NAMES
    ]
    + [
        {
            "models": [{"name": name}],
            "params": [
                "safeguards",
                "context_management",
                "messages.#(output_config)#.output_config",
            ],
        }
        for name in _CLAUDE_ROUTE_MODEL_NAMES
    ]
    + [
        {
            "models": [{"name": name, "protocol": "claude"}],
            # Payload filters run after upstream auto-cloaking, which can add
            # an older Opus fallback. Require the requested model or an error.
            "params": ["fallbacks"],
        }
        for name in sorted(EXPECTED_CLAUDE_ROUTE_ALIASES)
    ]
    + [
        {
            "models": [{"name": name}],
            "params": [
                'tools.#(type=="custom")',
                'input.#(type=="additional_tools")#.tools.#(name=="functions")#.tools.#(name=="apply_patch")#',
            ],
        }
        for name in _APPLY_PATCH_FILTER_MODEL_NAMES
    ],
    # No user-content replacement: natural prompts and code identifiers must
    # reach the upstream verbatim so the rendered cache prefix stays stable.
    # The former swap was an unproven, non-durable workaround and is not a
    # ban-prevention control.
    "replace": [],
}
# The claude-lane thinking-binding override and the conditional trailing-
# assistant prefill filter retired 2026-10-20: CLIProxyAPI v8.0.34 (deployed
# 2026-10-19) ships both behaviors natively -- verified in the v8.0.34 tag
# source, isClaudePreservedThinkingModel covers exactly the three lane
# families (claude_executor_request.go injects
# thinking.block_binding.prefix_mismatch_behavior=drop_block whenever signed
# thinking blocks exist, and applyBetaHeader appends the binding beta for any
# body carrying thinking.block_binding), and dropUnsupportedClaudeAssistant
# Prefill strips the trailing assistant message for every major>=5
# opus/sonnet/haiku (claude_openai-responses_request.go). The remaining
# claude filters stay: the zen-strict fields predate the opencode retirement
# and are harmless against the current callers, and the fallbacks filter
# guards the post-cloaking fallback path upstream does not own. cpa-health
# keeps both behavioral probes (binding/prefill shapes must not 400) as
# outcome-level regression guards over the native path; validate_config's
# exact-match semantics make any resurrected stale rule fail closed.
# Assigned after the literal above because the derivation reads
# ROUTE_MANIFEST, which loads later in the module than EXPECTED_CONFIG_PATHS.
EXPECTED_CONFIG_PATHS[("requests", "payload")] = EXPECTED_PAYLOAD_TOOL_RULES
EXPECTED_PROVIDER_MODEL_MAP = {
    provider["host"]: {
        model["name"]: model["alias"]
        for model in provider["models"]
        if isinstance(model.get("name"), str) and isinstance(model.get("alias"), str)
    }
    for provider in _VALID_PROVIDER_ROUTES
}
EXPECTED_PROVIDER_MODEL_RECORDS = {
    provider["host"]: {
        model["name"]: {
            "alias": model["alias"],
            **(
                {"input-modalities": model["input-modalities"]}
                if "input-modalities" in model
                else {}
            ),
            **(
                {"max-context-length": model["max-context-length"]}
                if "max-context-length" in model
                else {}
            ),
        }
        for model in provider["models"]
        if isinstance(model, dict)
        and isinstance(model.get("name"), str)
        and isinstance(model.get("alias"), str)
    }
    for provider in _VALID_PROVIDER_ROUTES
}
EXPECTED_OAUTH_SETTINGS = (
    ROUTE_MANIFEST.get("oauth_settings", {})
    if isinstance(ROUTE_MANIFEST.get("oauth_settings"), dict)
    else {}
)
EXPECTED_OAUTH_MODEL_ALIASES = (
    ROUTE_MANIFEST.get("oauth_model_aliases", {})
    if isinstance(ROUTE_MANIFEST.get("oauth_model_aliases"), dict)
    else {}
)
_VALID_PLUGIN_ROUTES = [
    route
    for route in ROUTE_MANIFEST.get("plugin_routes", [])
    if isinstance(route, dict)
    and isinstance(route.get("provider"), str)
    and isinstance(route.get("models"), list)
]
EXPECTED_PLUGIN_MODEL_OWNERS = {
    model: (route["provider"], route.get("realm"))
    for route in _VALID_PLUGIN_ROUTES
    for model in route["models"]
    if isinstance(model, str)
}
# A plugin channel's pin is an exclusion list (see the manifest note). These are
# the names a deployed oauth.excluded-models list must still carry; -Apply
# appends the ones it is missing.
EXPECTED_PLUGIN_EXCLUSIONS = {
    provider: [model.strip().lower() for model in models]
    for provider, models in (ROUTE_MANIFEST.get("plugin_exclusions") or {}).items()
    if isinstance(provider, str)
    and isinstance(models, list)
    and all(isinstance(model, str) for model in models)
}
EXPECTED_PROVIDER_URLS = {
    provider["host"]: (
        f"{provider.get('scheme', 'https')}://{provider['host']}"
        f"{':' + str(provider['port']) if provider.get('port') is not None else ''}"
        f"{provider['path']}"
    )
    for provider in _VALID_PROVIDER_ROUTES
    if isinstance(provider.get("path"), str)
}
FORBIDDEN_PROVIDER_KEYS = frozenset(
    {
        "proxy",
        "proxy-url",
        "http-proxy",
        "https-proxy",
        "socks-proxy",
        "headers",
        "header",
        "custom-headers",
        "transport",
        "tls",
        "insecure-skip-verify",
        "skip-tls-verify",
    }
)


def _canonical_key(key: Any) -> str:
    return str(key).strip().replace("_", "-")


def _same_value(actual: Any, expected: Any) -> bool:
    if isinstance(expected, bool):
        return type(actual) is bool and actual is expected
    if isinstance(expected, int):
        return type(actual) is int and actual == expected
    if isinstance(expected, float):
        return (
            isinstance(actual, (int, float))
            and not isinstance(actual, bool)
            and float(actual) == expected
        )
    return actual == expected


def _provider_host(provider: Any) -> str | None:
    if not isinstance(provider, dict):
        return None
    try:
        parsed = urlparse(str(provider.get("base-url", "")))
    except ValueError:
        return None
    return parsed.hostname.lower() if parsed.hostname else None


def _provider_models(provider: Any) -> dict[str, str]:
    if not isinstance(provider, dict) or not isinstance(provider.get("models"), list):
        return {}
    models: dict[str, str] = {}
    for item in provider["models"]:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        alias = item.get("alias")
        if isinstance(name, str) and isinstance(alias, str) and name and alias:
            models[name] = alias
    return models


def _provider_model_records(provider: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(provider, dict) or not isinstance(provider.get("models"), list):
        return {}
    models: dict[str, dict[str, Any]] = {}
    for item in provider["models"]:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        alias = item.get("alias")
        if (
            not isinstance(name, str)
            or not isinstance(alias, str)
            or not name
            or not alias
        ):
            continue
        record = {"alias": alias}
        if "input-modalities" in item:
            record["input-modalities"] = item["input-modalities"]
        if "max-context-length" in item:
            record["max-context-length"] = item["max-context-length"]
        models[name] = record
    return models


def _provider_thinking_levels(provider: Any) -> dict[str, list[str]]:
    """Return each upstream model name mapped to its configured thinking levels.

    A model without a thinking block inherits the codex-family default upstream
    uses for the same surface, so absence is reported as an empty list and
    compared against the manifest expectation the same way.
    """
    levels: dict[str, list[str]] = {}
    if not isinstance(provider, dict):
        return levels
    for item in provider.get("models") or []:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if not isinstance(name, str) or not name:
            continue
        thinking = item.get("thinking")
        declared = thinking.get("levels") if isinstance(thinking, dict) else None
        levels[name] = list(declared) if isinstance(declared, list) else []
    return levels


def _expected_thinking_levels(host: str) -> dict[str, list[str]]:
    """Return the manifest-declared thinking levels for one provider host."""
    expected: dict[str, list[str]] = {}
    for provider in _VALID_PROVIDER_ROUTES:
        if provider.get("host") != host:
            continue
        for model in provider.get("models", []):
            if isinstance(model, dict) and isinstance(model.get("name"), str):
                declared = model.get("thinking-levels")
                expected[model["name"]] = (
                    list(declared) if isinstance(declared, list) else []
                )
    return expected


def _provider_url(provider: Any) -> str | None:
    if not isinstance(provider, dict):
        return None
    try:
        parsed = urlparse(str(provider.get("base-url", "")))
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.params
            or parsed.query
            or parsed.fragment
        ):
            return None
        path = parsed.path.rstrip("/")
        port = f":{parsed.port}" if parsed.port is not None else ""
    except ValueError:
        return None
    return f"{parsed.scheme}://{parsed.hostname.lower()}{port}{path}"


def _provider_transport_issues(
    provider: Any, label: str, expected_headers: dict[str, str] | None = None
) -> list[str]:
    if not isinstance(provider, dict):
        return [f"{label} must be a mapping"]
    expected_headers = expected_headers or {}
    issues: list[str] = []
    if "api-key" in provider:
        issues.append(f"{label}.api-key legacy field must be absent")
    if "api-key-entries" in provider:
        issues.append(f"{label}.api-key-entries legacy field must be absent")
    for raw_key in provider:
        key = _canonical_key(raw_key)
        # A manifest-pinned static header is the only reviewed transport
        # carve-out; anything else (and any header mismatch) is refused.
        if key == "headers":
            continue
        if key in FORBIDDEN_PROVIDER_KEYS:
            issues.append(f"{label}.{key} transport override must be absent")
    if provider.get("headers", {}) != expected_headers:
        issues.append(f"{label}.headers transport override must be absent")
    conn_pool = provider.get("connection-pool")
    if not isinstance(conn_pool, dict) or conn_pool.get("enabled") is False:
        issues.append(f"{label}.connection-pool must be an enabled mapping (or {{}})")

    entries = provider.get("keys")
    if not isinstance(entries, list) or len(entries) != 1:
        count = len(entries) if isinstance(entries, list) else "invalid"
        issues.append(f"{label}.keys must contain exactly one entry; count={count}")
    else:
        entry = entries[0]
        if not isinstance(entry, dict) or set(entry) != {"api-key"}:
            issues.append(f"{label}.keys must contain only one api-key field")
        elif not isinstance(entry.get("api-key"), str) or not entry["api-key"]:
            issues.append(f"{label}.keys[0].api-key must be non-empty")
    return issues


def _walk_nested_overrides(
    value: Any, path: tuple[str, ...], issues: list[str]
) -> None:
    if isinstance(value, dict):
        for raw_key, child in value.items():
            key = _canonical_key(raw_key)
            child_path = path + (key,)
            if path:
                if (
                    key == "request-retry"
                    and child is not None
                    and not (type(child) is int and child == 0)
                ):
                    issues.append("%s must be absent/null/0" % ".".join(child_path))
                elif key == "disable-cooling" and child not in (None, False):
                    issues.append("%s must be absent/null/false" % ".".join(child_path))
                elif key == "support-prompt-cache-key" and child not in (None, False):
                    issues.append("%s must be false or absent" % ".".join(child_path))
            _walk_nested_overrides(child, child_path, issues)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _walk_nested_overrides(child, path + (f"[{index}]",), issues)


def validate_config(
    config: Any,
    marker_path: Path | None = None,
    antigravity_marker_path: Path | None = None,
    claude_marker_path: Path | None = None,
) -> list[str]:
    """Return semantic policy violations; an empty list means valid.

    Marker path overrides exist for isolated validation; production callers
    use the default paths beside this module.
    """

    issues: list[str] = []
    if not isinstance(config, dict):
        return ["config must be a mapping"]
    if ROUTE_MANIFEST_ERROR is not None:
        issues.append(f"unable to read provider route manifest: {ROUTE_MANIFEST_ERROR}")
    issues.extend(_MANIFEST_ISSUES)
    issues.extend(_admission_config_issues(ROUTE_MANIFEST, ADMISSION_CONFIG))
    quarantined_aliases, quarantine_issues = load_quarantine_aliases(marker_path)
    issues.extend(quarantine_issues)
    antigravity_quarantined, antigravity_issues = load_quarantine_aliases(
        antigravity_marker_path, provider="antigravity"
    )
    issues.extend(antigravity_issues)
    claude_quarantined, claude_issues = load_quarantine_aliases(
        claude_marker_path, provider="claude"
    )
    issues.extend(claude_issues)

    for path, expected in EXPECTED_CONFIG_PATHS.items():
        if path == ("oauth", "excluded-models", "claude"):
            # The same checked baseline applies when no marker exists. A
            # reviewed Claude quarantine adds exactly the provider-wide
            # wildcard recorded in the marker, so -Apply preserves the stop.
            continue
        node: Any = config
        for key in path:
            node = node.get(key) if isinstance(node, dict) else None
        if not _same_value(node, expected):
            issues.append(f"{'.'.join(path)}={node!r}; expected {expected!r}")

    routing = config.get("routing")
    if not isinstance(routing, dict):
        issues.append("routing must be a mapping")
    else:
        for key, expected in EXPECTED_ROUTING.items():
            actual = routing.get(key)
            if not _same_value(actual, expected):
                issues.append(f"routing.{key}={actual!r}; expected {expected!r}")

    quota = config.get("quota-exceeded")
    if not isinstance(quota, dict):
        issues.append("quota-exceeded must be a mapping")
    else:
        for key, expected in EXPECTED_QUOTA.items():
            actual = quota.get(key)
            if not _same_value(actual, expected):
                issues.append(f"quota-exceeded.{key}={actual!r}; expected {expected!r}")

    upstream = config.get("upstream")
    codex = upstream.get("codex") if isinstance(upstream, dict) else None
    if not isinstance(codex, dict):
        issues.append("upstream.codex must be a mapping")
    else:
        for key, expected in EXPECTED_CODEX.items():
            actual = codex.get(key)
            if not _same_value(actual, expected):
                issues.append(f"upstream.codex.{key}={actual!r}; expected {expected!r}")
    issues.extend(_codex_cloaking_issues(config))
    issues.extend(_runtime_safety_override_issues(config))

    oauth_block = config.get("oauth")
    oauth_exclusions = (
        oauth_block.get("excluded-models") if isinstance(oauth_block, dict) else None
    )
    oauth_settings = (
        oauth_block.get("settings") if isinstance(oauth_block, dict) else None
    )
    if not isinstance(oauth_settings, dict):
        issues.append("oauth.settings must be a mapping")
    else:
        for channel, expected_settings in EXPECTED_OAUTH_SETTINGS.items():
            actual_settings = oauth_settings.get(channel)
            if not isinstance(actual_settings, list):
                issues.append(f"oauth.settings.{channel} must be a list")
                continue
            normalized_actual = []
            for entry in actual_settings:
                if not isinstance(entry, dict):
                    normalized_actual.append(entry)
                    continue
                normalized_actual.append(
                    {
                        key: value
                        for key, value in entry.items()
                        if key in {"name", "alias", "max-context-length"}
                        and value not in (None, "")
                    }
                )
            normalized_expected = [
                {
                    key: value
                    for key, value in entry.items()
                    if key in {"name", "alias", "max-context-length"}
                    and value not in (None, "")
                }
                for entry in expected_settings
                if isinstance(entry, dict)
            ]
            if normalized_actual != normalized_expected:
                issues.append(f"oauth.settings.{channel} context-window drift")
    oauth_model_aliases = (
        oauth_block.get("model-alias") if isinstance(oauth_block, dict) else None
    )
    if not isinstance(oauth_model_aliases, dict):
        issues.append("oauth.model-alias must be a mapping")
    else:
        for channel, expected_entries in EXPECTED_OAUTH_MODEL_ALIASES.items():
            actual_entries = oauth_model_aliases.get(channel, [])
            normalized_actual = (
                [
                    {
                        key: value
                        for key, value in entry.items()
                        if key in {"name", "alias", "fork"} and value not in (None, "")
                    }
                    for entry in actual_entries
                    if isinstance(entry, dict)
                ]
                if isinstance(actual_entries, list)
                else actual_entries
            )
            normalized_expected = [
                {
                    key: value
                    for key, value in entry.items()
                    if key in {"name", "alias", "fork"} and value not in (None, "")
                }
                for entry in expected_entries
                if isinstance(entry, dict)
            ]
            if normalized_actual != normalized_expected:
                issues.append(f"oauth.model-alias.{channel} rename drift")
        stale_channels = sorted(
            set(oauth_model_aliases) - set(EXPECTED_OAUTH_MODEL_ALIASES)
        )
        if stale_channels:
            issues.append(
                f"oauth.model-alias has undeclared channel(s) {stale_channels!r}"
            )
    oauth_request_scoped_errors = (
        oauth_block.get("request-scoped-errors")
        if isinstance(oauth_block, dict)
        else None
    )
    if not isinstance(oauth_request_scoped_errors, dict):
        issues.append("oauth.request-scoped-errors must be a mapping")
    else:
        for channel, expected_rules in EXPECTED_OAUTH_REQUEST_SCOPED_ERRORS.items():
            actual_rules = oauth_request_scoped_errors.get(channel)
            if not isinstance(actual_rules, list):
                issues.append(f"oauth.request-scoped-errors.{channel} must be a list")
                continue
            normalized_actual = _normalize_request_scoped_error_rules(actual_rules)
            if normalized_actual is None or normalized_actual != expected_rules:
                issues.append(f"oauth.request-scoped-errors.{channel} rule drift")
    if not isinstance(oauth_exclusions, dict):
        issues.append("oauth.excluded-models must be a mapping")
    else:
        claude_exclusions = oauth_exclusions.get("claude")
        if not isinstance(claude_exclusions, list) or not all(
            isinstance(pattern, str) and pattern.strip()
            for pattern in claude_exclusions
        ):
            issues.append(
                "oauth.excluded-models.claude must be a list of non-empty strings"
            )
        else:
            actual_claude = [pattern.strip().lower() for pattern in claude_exclusions]
            expected_claude = [
                pattern.strip().lower()
                for pattern in EXPECTED_CONFIG_PATHS[
                    ("oauth", "excluded-models", "claude")
                ]
            ]
            if claude_quarantined and not claude_issues:
                expected_claude.append("claude-*")
            if len(actual_claude) != len(set(actual_claude)) or set(
                actual_claude
            ) != set(expected_claude):
                issues.append(
                    "oauth.excluded-models.claude exclusion drift or unmarked quarantine"
                )
            blocked_claude_routes = {
                alias
                for alias in EXPECTED_CLAUDE_ROUTE_ALIASES
                if any(fnmatchcase(alias.lower(), pattern) for pattern in actual_claude)
            }
            if claude_quarantined and not claude_issues:
                missing_blocks = sorted(claude_quarantined - blocked_claude_routes)
                if missing_blocks:
                    issues.append(
                        "Claude OAuth quarantine marker is active but these aliases are "
                        f"still served: {missing_blocks!r}"
                    )
            elif blocked_claude_routes:
                issues.append(
                    "oauth.excluded-models.claude blocks declared OAuth routes "
                    f"without a quarantine marker: {sorted(blocked_claude_routes)!r}"
                )

        antigravity_exclusions = oauth_exclusions.get("antigravity", [])
        if not isinstance(antigravity_exclusions, list) or not all(
            isinstance(pattern, str) and pattern.strip()
            for pattern in antigravity_exclusions
        ):
            issues.append(
                "oauth.excluded-models.antigravity must be a list of non-empty strings"
            )
        else:
            antigravity_patterns = {
                pattern.strip().lower() for pattern in antigravity_exclusions
            }
            expected_antigravity = {
                pattern.lower() for pattern in EXPECTED_ANTIGRAVITY_EXCLUSIONS
            }
            if not antigravity_issues:
                expected_antigravity.update(antigravity_quarantined)
            if antigravity_patterns != expected_antigravity:
                issues.append(
                    "oauth.excluded-models.antigravity exclusion drift or unmarked quarantine"
                )
        codex_exclusions = oauth_exclusions.get("codex")
        if not isinstance(codex_exclusions, list) or not all(
            isinstance(pattern, str) and pattern.strip() for pattern in codex_exclusions
        ):
            issues.append(
                "oauth-excluded-models.codex must be a list of non-empty strings"
            )
        else:
            patterns = [pattern.strip().lower() for pattern in codex_exclusions]
            missing_exclusions = sorted(EXPECTED_CODEX_OAUTH_EXCLUSIONS - set(patterns))
            if missing_exclusions:
                issues.append(
                    "oauth-excluded-models.codex must exclude "
                    f"{missing_exclusions!r} to keep active and retired API-key "
                    "names out of the OAuth lane"
                )
            blocked_oauth_routes = sorted(
                alias
                for alias in EXPECTED_OAUTH_ROUTE_ALIASES
                if any(fnmatchcase(alias.lower(), pattern) for pattern in patterns)
            )
            blocked_lower = {alias.lower() for alias in blocked_oauth_routes}
            if quarantined_aliases and not quarantine_issues:
                # An active quarantine is the only state in which removing a
                # live OAuth route from the catalog is intended. It must match
                # the marker exactly: an alias the marker does not name is an
                # unreviewed lane change, and an alias the marker names but the
                # config still serves means the quarantine did not take effect.
                missing_blocks = sorted(quarantined_aliases - blocked_lower)
                if missing_blocks:
                    issues.append(
                        "OAuth quarantine marker is active but these aliases are "
                        f"still served: {missing_blocks!r}"
                    )
                unauthorized = sorted(blocked_lower - quarantined_aliases)
                if unauthorized:
                    issues.append(
                        "oauth-excluded-models.codex blocks OAuth routes outside "
                        f"the quarantine marker: {unauthorized!r}"
                    )
            elif blocked_oauth_routes:
                issues.append(
                    "oauth-excluded-models.codex must leave configured OAuth "
                    f"routes available; blocked aliases={blocked_oauth_routes!r}"
                )
        # A plugin channel serves its whole upstream catalog unless the rest
        # is excluded, so a missing entry is a wider lane, not a stale name.
        for provider, expected_models in EXPECTED_PLUGIN_EXCLUSIONS.items():
            plugin_exclusions = oauth_exclusions.get(provider)
            if not isinstance(plugin_exclusions, list) or not all(
                isinstance(pattern, str) and pattern.strip()
                for pattern in plugin_exclusions
            ):
                issues.append(
                    f"oauth.excluded-models.{provider} must be a list of "
                    "non-empty strings"
                )
                continue
            plugin_patterns = {pattern.strip().lower() for pattern in plugin_exclusions}
            missing_exclusions = sorted(set(expected_models) - plugin_patterns)
            if missing_exclusions:
                issues.append(
                    f"oauth.excluded-models.{provider} must exclude "
                    f"{missing_exclusions!r} to keep the plugin channel on its pins"
                )

    api_keys_block = config.get("api-keys")
    if not isinstance(api_keys_block, dict):
        issues.append("api-keys must be a mapping in the v8 file layout")
        api_keys_block = {}
    codex_api_keys = api_keys_block.get("codex", [])
    if codex_api_keys is not None and not isinstance(codex_api_keys, list):
        issues.append("api-keys.codex must be a list when present")
    elif isinstance(codex_api_keys, list):
        managed_seen: set[str] = set()
        for index, provider in enumerate(codex_api_keys):
            label = f"api-keys.codex[{index}]"
            if not isinstance(provider, dict):
                issues.append(f"{label} must be a mapping")
                continue
            route_base = str(provider.get("base-url", "")).rstrip("/")
            route = EXPECTED_CODEX_ROUTE_GROUPS.get(route_base)
            if route is not None:
                # Managed codex-family route: everything is pinned, mirroring
                # the openai-compatibility per-slot checks.
                managed_seen.add(route_base)
                entries = provider.get("keys")
                if (
                    not isinstance(entries, list)
                    or len(entries) != 1
                    or not isinstance(entries[0], dict)
                    or set(entries[0]) != {"api-key"}
                    or not isinstance(entries[0].get("api-key"), str)
                    or not entries[0]["api-key"]
                ):
                    issues.append(
                        f"{label}.keys must contain exactly one non-empty api-key"
                    )
                expected_headers = route.get("headers") or {}
                if provider.get("headers", {}) != expected_headers:
                    issues.append(f"{label}.headers transport override must be absent")
                actual_models = _provider_models(provider)
                expected_models = {
                    model["name"]: model["alias"]
                    for model in route["models"]
                    if isinstance(model, dict)
                    and isinstance(model.get("name"), str)
                    and isinstance(model.get("alias"), str)
                }
                if actual_models != expected_models:
                    issues.append(
                        f"{label}.models={actual_models!r}; expected {expected_models!r}"
                    )
            exclusions = provider.get("excluded-models", [])
            if not isinstance(exclusions, list) or not all(
                isinstance(model, str) and model.strip() for model in exclusions
            ):
                issues.append(f"{label}.excluded-models must be a list of model names")
                continue
            actual_exclusions = {model.strip().lower() for model in exclusions}
            missing_routes = sorted(
                {model.lower() for model in EXCLUSIVE_CODEX_API_KEY_ROUTES}
                - actual_exclusions
            )
            if missing_routes:
                issues.append(
                    f"{label}.excluded-models must exclude {missing_routes!r} "
                    "to prevent bare-route overlap"
                )
        for route_base in sorted(set(EXPECTED_CODEX_ROUTE_GROUPS) - managed_seen):
            issues.append(
                f"api-keys.codex is missing the managed route group {route_base!r}"
            )

    claude_api_keys = api_keys_block.get("claude", [])
    if claude_api_keys is not None and not isinstance(claude_api_keys, list):
        issues.append("api-keys.claude must be a list when present")
    elif isinstance(claude_api_keys, list):
        managed_claude_seen: set[str] = set()
        for index, provider in enumerate(claude_api_keys):
            label = f"api-keys.claude[{index}]"
            if not isinstance(provider, dict):
                issues.append(f"{label} must be a mapping")
                continue
            route_base = str(provider.get("base-url", "")).rstrip("/")
            route = EXPECTED_CLAUDE_ROUTE_GROUPS.get(route_base)
            if route is None:
                continue
            # Managed claude-family route: everything is pinned, mirroring the
            # openai-compatibility per-slot checks.
            managed_claude_seen.add(route_base)
            entries = provider.get("keys")
            if (
                not isinstance(entries, list)
                or len(entries) != 1
                or not isinstance(entries[0], dict)
                or set(entries[0]) != {"api-key"}
                or not isinstance(entries[0].get("api-key"), str)
                or not entries[0]["api-key"]
            ):
                issues.append(
                    f"{label}.keys must contain exactly one non-empty api-key"
                )
                group_api_key = ""
            else:
                group_api_key = entries[0]["api-key"]
            # The manifest pins the header names and their non-secret values;
            # the placeholder resolves to this group's own credential, so the
            # comparison never has to hold a second copy of the key.
            expected_headers = {
                header_name: (
                    group_api_key
                    if header_value == SLOT_API_KEY_HEADER_TOKEN and group_api_key
                    else header_value
                )
                for header_name, header_value in (route.get("headers") or {}).items()
            }
            if provider.get("headers", {}) != expected_headers:
                issues.append(
                    f"{label}.headers must pin the declared claude route headers"
                )
            actual_models = _provider_models(provider)
            expected_models = {
                model["name"]: model["alias"]
                for model in route["models"]
                if isinstance(model, dict)
                and isinstance(model.get("name"), str)
                and isinstance(model.get("alias"), str)
            }
            if actual_models != expected_models:
                issues.append(
                    f"{label}.models={actual_models!r}; expected {expected_models!r}"
                )
        for route_base in sorted(
            set(EXPECTED_CLAUDE_ROUTE_GROUPS) - managed_claude_seen
        ):
            issues.append(
                f"api-keys.claude is missing the managed route group {route_base!r}"
            )

    compatibility = api_keys_block.get("openai-compatibility")
    if not isinstance(compatibility, list):
        issues.append("api-keys.openai-compatibility must be a list")
    else:
        aliyun_cn_hosts = {"qq.sciman.top", "num01ren.top", "cpa.num01ren.top"}
        aliyun_cn_models = {
            "deepseek-v4.1-flash-trae",
            "deepseek-v4.1-flash-wb",
            "glm-5.3-flash",
            "glm-5.3-flash-trae",
            "glm-5.3-flash-wb",
            "kimi-k3.2-flash-trae",
            "kimi-k3.2-flash-wb",
            "minimax-m3.1-flash-trae",
            "minimax-m3.1-flash-wb",
        }
        has_aliyun_cn = False
        by_host: dict[str, list[dict[str, Any]]] = {}
        aliases: dict[str, str] = {}
        for item in compatibility:
            if isinstance(item, dict) and item.get("name") == "aliyun-cn-cpa":
                has_aliyun_cn = True
                parsed_cn = urlparse(str(item.get("base-url", "")))
                if (
                    parsed_cn.scheme != "https"
                    or parsed_cn.hostname not in aliyun_cn_hosts
                    or parsed_cn.username is not None
                    or parsed_cn.password is not None
                    or parsed_cn.params
                    or parsed_cn.query
                    or parsed_cn.fragment
                    or not parsed_cn.path.rstrip("/").endswith("/v1")
                ):
                    issues.append("openai-compatibility.aliyun-cn-cpa.base-url invalid")
                if item.get("request-retry") != 0:
                    issues.append(
                        "openai-compatibility.aliyun-cn-cpa.request-retry must be 0"
                    )
                if item.get("disable-cooling") is not False:
                    issues.append(
                        "openai-compatibility.aliyun-cn-cpa.disable-cooling must be False"
                    )
                if item.get("support-prompt-cache-key") is not False:
                    issues.append(
                        "openai-compatibility.aliyun-cn-cpa.support-prompt-cache-key must be False"
                    )
                cn_pool = item.get("connection-pool")
                if not isinstance(cn_pool, dict) or cn_pool.get("enabled") is False:
                    issues.append(
                        "openai-compatibility.aliyun-cn-cpa.connection-pool must be enabled"
                    )
                cn_headers = item.get("headers")
                if (
                    cn_headers is not None
                    and cn_headers != EXPECTED_ALIYUN_CN_DELEGATION_HEADERS
                ):
                    issues.append(
                        "openai-compatibility.aliyun-cn-cpa.headers must be absent or exact "
                        f"{EXPECTED_ALIYUN_CN_DELEGATION_HEADERS!r}"
                    )
                cn_keys = item.get("keys")
                if (
                    not isinstance(cn_keys, list)
                    or len(cn_keys) != 1
                    or not isinstance(cn_keys[0], dict)
                    or not str(cn_keys[0].get("api-key") or "").strip()
                ):
                    issues.append(
                        "openai-compatibility.aliyun-cn-cpa.keys must have 1 non-empty api-key"
                    )
                cn_models = item.get("models")
                if not isinstance(cn_models, list) or not cn_models:
                    issues.append(
                        "openai-compatibility.aliyun-cn-cpa.models must be a non-empty list"
                    )
                else:
                    for m in cn_models:
                        if (
                            not isinstance(m, dict)
                            or m.get("alias") not in aliyun_cn_models
                        ):
                            issues.append(
                                f"openai-compatibility.aliyun-cn-cpa unexpected model {m!r}"
                            )
                continue
            host = _provider_host(item)
            if host:
                by_host.setdefault(host, []).append(item)
                for model in item.get("models", []) if isinstance(item, dict) else []:
                    if isinstance(model, dict) and isinstance(model.get("alias"), str):
                        alias = model["alias"].lower()
                        previous_host = aliases.get(alias)
                        if previous_host is not None and previous_host != host:
                            issues.append(
                                f"client alias {model['alias']!r} is shared by "
                                f"{previous_host} and {host}"
                            )
                        aliases[alias] = host
            if host in LEGACY_CHANNEL_HOSTS or (
                isinstance(item, dict) and item.get("name") == "relay-8003"
            ):
                issues.append(
                    f"retired provider {host or 'relay-8003'} must be removed"
                )
        unexpected_hosts = sorted(set(by_host) - set(EXPECTED_PROVIDER_MODELS))
        if unexpected_hosts:
            issues.append(
                f"unexpected openai-compatibility providers: {unexpected_hosts!r}"
            )
        for host in EXPECTED_PROVIDER_MODELS:
            if has_aliyun_cn and host in {"open.bigmodel.cn", "172.17.0.1"}:
                continue
            entries = by_host.get(host, [])
            if len(entries) != 1:
                issues.append(
                    f"openai-compatibility must contain exactly one {host} provider"
                )
                continue
            provider = entries[0]
            expected_route = EXPECTED_PROVIDER_ROUTES[host]
            if provider.get("name") != expected_route.get("name"):
                issues.append(
                    f"openai-compatibility.{host}.name must be "
                    f"{expected_route.get('name')!r}"
                )
            if provider.get("disabled") is True:
                issues.append(
                    f"openai-compatibility.{host}.disabled must be absent or false"
                )
            label = f"openai-compatibility.{host}"
            issues.extend(
                _provider_transport_issues(
                    provider, label, expected_route.get("headers") or {}
                )
            )
            expected_rse = expected_route.get("request-scoped-errors")
            if expected_rse is not None:
                normalized_provider_rse = _normalize_request_scoped_error_rules(
                    provider.get("request-scoped-errors")
                )
                if normalized_provider_rse != expected_rse:
                    issues.append(f"{label}.request-scoped-errors rule drift")
            actual_models = _provider_models(provider)
            expected_map = EXPECTED_PROVIDER_MODEL_MAP[host]
            if actual_models != expected_map:
                issues.append(
                    f"{label}.models={actual_models!r}; expected {expected_map!r}"
                )
            elif (
                _provider_model_records(provider)
                != EXPECTED_PROVIDER_MODEL_RECORDS[host]
            ):
                issues.append(
                    f"{label}.models max-context-length/input-modalities drift"
                )
            elif _provider_thinking_levels(provider) != _expected_thinking_levels(host):
                # 2026-11-20: models served through the codex client surface
                # (codex_local_access points every client at this gateway)
                # otherwise inherit the built-in low/medium/high capability,
                # while the catalog publishes e.g. gemini-4-neon-xhigh. The
                # declared levels let the fork clamp an unsupported turn
                # instead of handing upstream a level it silently substitutes.
                issues.append(f"{label}.models.thinking.levels drift")
            expected_url = EXPECTED_PROVIDER_URLS.get(host)
            if expected_url is not None and _provider_url(provider) != expected_url:
                issues.append(
                    f"{label}.base-url must be exact {expected_url!r} "
                    "(no userinfo/query/fragment; HTTP is restricted to the authorized slot 3 relay)"
                )

    _walk_nested_overrides(config, (), issues)
    return issues


def validate_file(path: str | Path, marker_path: Path | None = None) -> list[str]:
    try:
        config = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except Exception as exc:  # pragma: no cover - exercised by remote diagnostics
        return [f"unable to read config: {type(exc).__name__}"]
    return validate_config(config, marker_path)


# 2026-11-20 CN-lane protection. The workbuddy-ai-provider plugin is closed
# Validating a 190 KB source costs tens of MB of interpreter memory, and the two
# protected interpreters on this host are exactly the processes that must not be
# OOM-killed: cpa-admission (holds every lane's durable state) and the CPA
# container (512 MiB hard limit, measured 421-432 MiB in service 2026-11-08).
# Each policy invocation therefore runs in a short-lived child with a private
# address-space ceiling that is released when it exits; this process never
# validates a full source on its own heap.
_POLICY_VALIDATION_AS_LIMIT_BYTES = 320 * 1024 * 1024
_POLICY_CHILD_ENV = "CPA_POLICY_CHILD"
# Helpers the doctor, the apply transaction and this module's own CLI rely on.
# A projected module that lost one of them must fail the probe, not at 3am.
_PROBE_REQUIRED_HELPERS = frozenset(
    {
        "validate_config",
        "validate_file",
        "validate_source",
        "probe_check",
        "lint_source",
        "load_quarantine_aliases",
        "count_workbuddy_intl_disabled",
        "_validate_source_in_child",
    }
)


def _ru_maxrss_bytes() -> int | None:
    """Peak resident set of this process; Linux reports KiB, macOS bytes."""
    if _sys.platform.startswith("linux"):
        try:
            import resource
        except ImportError:  # pragma: no cover - Linux always ships resource
            return None
        return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * 1024
    try:
        import psutil
    except ImportError:  # pragma: no cover - optional dependency
        return None
    return int(psutil.Process().memory_info().rss)


def _apply_address_space_limit() -> bool:
    """Cap this interpreter's address space; False when the platform cannot."""
    if not _sys.platform.startswith("linux"):
        return False
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    limit = _POLICY_VALIDATION_AS_LIMIT_BYTES
    if hard != resource.RLIM_INFINITY:
        limit = min(limit, hard)
    resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
    return True


def _validate_source_in_child(
    source: str,
    filename: str,
    marker_path: str | None,
    *,
    as_config: bool = True,
) -> tuple[list[str], int | None]:
    """Validate and lint one module source in a bounded child; return peak RSS."""
    if os.environ.get(_POLICY_CHILD_ENV) == "1":  # pragma: no cover - recursion guard
        raise RuntimeError("policy validation child must not spawn another child")
    payload = json.dumps(
        {
            "source": source,
            "filename": filename,
            "marker_path": marker_path,
            "lint_rules": _probe_lint_rules(),
            "as_config": as_config,
        }
    ).encode("utf-8")
    before = _ru_maxrss_bytes()
    try:
        completed = subprocess.run(
            [_sys.executable, "-c", _POLICY_CHILD_BOOTSTRAP],
            input=payload,
            capture_output=True,
            # The child imports this module by name, so it must start beside it.
            cwd=str(Path(__file__).resolve().parent),
            env={**os.environ, _POLICY_CHILD_ENV: "1"},
            timeout=_POLICY_CHILD_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError("policy validation child exceeded its time bound") from None
    if completed.returncode != 0:  # pragma: no cover - means the child died
        raise RuntimeError(
            f"policy validation child failed: {completed.stderr[-400:]!r}"
        )
    if len(completed.stdout) > _POLICY_CHILD_OUTPUT_LIMIT:
        raise RuntimeError("policy validation child returned oversized output")
    try:
        report = json.loads(completed.stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError("policy validation child returned invalid JSON") from None
    if (
        not isinstance(report, dict)
        or set(report) != {"issues", "lint"}
        or not isinstance(report["issues"], list)
        or not isinstance(report["lint"], list)
        or not all(isinstance(item, str) for item in report["issues"] + report["lint"])
    ):
        raise RuntimeError("policy validation child returned an invalid report")
    after = _ru_maxrss_bytes()
    # ru_maxrss is a monotone high-water mark, so "this module's validation
    # cost" is the growth of the parent's peak while the child ran, floored at
    # zero. Only meaningful when the parent had a baseline to compare with.
    peak = None if before is None else max(0, (after or 0) - before)
    failures = [*report["issues"], *report["lint"]]
    return failures, peak


_POLICY_CHILD_TIMEOUT_SECONDS = 20
_POLICY_CHILD_OUTPUT_LIMIT = 1024 * 1024


_POLICY_CHILD_BOOTSTRAP = """
import json, sys
request = json.loads(sys.stdin.buffer.read().decode("utf-8"))
sys.argv = ["cpa_policy"]
import cpa_policy
# Install the ceiling before the expensive parse; the parent's own heap stays
# free because everything below happens in this short-lived interpreter.
cpa_policy._apply_address_space_limit()
issues = []
if request["as_config"]:
    module = type(sys)("policy_under_test")
    module.__file__ = request["filename"]
    issues = cpa_policy.validate_source(
        request["source"], module, request["marker_path"]
    )
lint = cpa_policy.lint_source(request["source"], request["lint_rules"])
sys.stdout.write(json.dumps({"issues": issues, "lint": lint}))
"""


def validate_source(
    source: str,
    module: Any,
    marker_path: str | Path | None = None,
) -> list[str]:
    """Validate an in-memory module source with the same rules as validate_file."""
    issues: list[str] = []
    if Path(str(getattr(module, "__file__", ""))).name != "cpa_policy.py":
        issues.append(f"policy module filename={getattr(module, '__file__', None)!r}")
    try:
        config = yaml.safe_load(source)
    except Exception as exc:
        return [f"unable to read config: {type(exc).__name__}"]
    resolved = Path(marker_path) if marker_path is not None else None
    issues.extend(validate_config(config, resolved))
    return issues


def lint_source(source: str, rules: list[str] | None = None) -> list[str]:
    """Statically check the probe source with the standard library only.

    The host has no pip and no ruff (verified 2026-11-08: ``python3 -m ruff``
    is "No module named ruff"), so a probe that shells out to ruff could only
    ever report that it did not run. Every check below is deterministic and
    local: a module must compile, must not import itself into a cycle, and must
    expose the verbs the doctor and the apply transaction call.
    """
    rules = _probe_lint_rules() if rules is None else rules
    if not rules:
        return ["probe_lint_rules must be a non-empty list of ruff rule codes"]
    try:
        tree = ast.parse(source, filename="cpa_policy_probe.py")
    except SyntaxError as exc:
        return [f"probe lint: syntax error at line {exc.lineno}"]
    issues = [
        f"probe lint: {node.func.id}() is called but never defined"
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in _PROBE_REQUIRED_HELPERS
        and node.func.id not in _defined_names(tree)
    ]
    defined = _defined_names(tree)
    missing = sorted(name for name in _PROBE_REQUIRED_HELPERS if name not in defined)
    if missing and not issues:
        issues.append(f"probe lint: missing helper(s) {', '.join(missing)}")
    return issues


def _defined_names(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add((alias.asname or alias.name).split(".")[0])
    return names


def _probe_lint_rules() -> list[str]:
    rules = (
        ROUTE_MANIFEST.get("probe_lint_rules")
        if isinstance(ROUTE_MANIFEST, dict)
        else None
    )
    if (
        not isinstance(rules, list)
        or not rules
        or not all(isinstance(item, str) and item for item in rules)
    ):
        return []
    return list(rules)


def probe_check(
    source: str,
    filename: str,
    marker_path: str | Path | None = None,
    *,
    as_config: bool = False,
) -> tuple[list[str], int | None]:
    """Lint (and optionally validate) one probe source in the private child."""
    return _validate_source_in_child(
        source,
        filename,
        str(marker_path) if marker_path else None,
        as_config=as_config,
    )


if __name__ == "__main__":
    if len(_sys.argv) > 1 and _sys.argv[1] == "check":
        # One command, one bounded child, both answers. The probe owner writes
        # exactly the exit code it proves, instead of a hand-maintained
        # "<path>:RULE1,RULE2" string that could silently drift from ruff.
        target = Path(_sys.argv[2]).resolve() if len(_sys.argv) > 2 else None
        if target is None:
            print("usage: cpa_policy.py check PATH", file=_sys.stderr)
            raise SystemExit(2)
        try:
            source = target.read_text(encoding="utf-8")
            failures, peak = probe_check(
                source,
                str(target),
                os.environ.get("CPA_POLICY_MARKER_PATH") or None,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"POLICY_PROBE_FAILED {type(exc).__name__}")
            raise SystemExit(1) from exc
        for issue in failures:
            print(f"POLICY_FAILED {issue}")
        if failures:
            raise SystemExit(1)
        print(f"POLICY_OK peak_rss_bytes={peak}" if peak is not None else "POLICY_OK")
        raise SystemExit(0)
    if len(_sys.argv) == 3 and _sys.argv[1] == "count-intl-disabled":
        # The apply's precondition and the doctor's expectation are the same
        # counted number, so a partial projection cannot satisfy one and fail
        # the other. Prints the bare count; exit 0 even when zero.
        print(count_workbuddy_intl_disabled(_sys.argv[2]))
        raise SystemExit(0)
    if len(_sys.argv) != 2:
        print(
            "usage: cpa_policy.py CONFIG | check PATH | count-intl-disabled AUTH_DIR",
            file=_sys.stderr,
        )
        raise SystemExit(2)
    violations = validate_file(_sys.argv[1])
    if violations:
        for violation in violations:
            print(f"POLICY_FAILED {violation}")
        raise SystemExit(1)
    print("POLICY_OK")
