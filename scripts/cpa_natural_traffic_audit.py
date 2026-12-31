#!/usr/bin/env python3
r"""Read-only natural-traffic audit for the CPA admission journal.

The admission journal already records per-request latency, capacity scope,
protocol completion, and SSE byte counts.  What it did not have was a compact
way to answer the operational questions that keep coming back:

* Which lane/model is currently carrying a burst close to a provider's limit?
* Is a slow turn waiting in admission, or is upstream or decoding itself slow?
* How much output bytes per second does a completed stream actually deliver?
* Did a nominally completed response contain no user-visible text?

This tool reads the journal on the host (or a saved copy) and emits aggregates
only.  Health-probe request counts stay visible, while latency, protocol,
throughput and cache metrics use natural request records so cold probe
prefixes and tiny probe outputs cannot be mistaken for user traffic.  It never
prints prompts, response text, request IDs, client keys, or credential
material.  ``sse_bytes_per_s`` is a transport proxy for output speed; it is
not a token-throughput measurement.  ``output_tokens_per_s`` is a bounded
stream-window estimate, never a provider throughput benchmark.

Examples::

    ./.venv/Scripts/python.exe scripts/cpa_natural_traffic_audit.py --hours 24
    ./.venv/Scripts/python.exe scripts/cpa_natural_traffic_audit.py --ssh-profile bwg --json
    journalctl -u cpa-admission -o short-iso-precise --no-pager > /tmp/cpa.log
    ./.venv/Scripts/python.exe scripts/cpa_natural_traffic_audit.py --file /tmp/cpa.log
    ./.venv/Scripts/python.exe scripts/cpa_natural_traffic_audit.py --hours 24 ^
      --origin chatgpt-oauth/gpt-6-luna:C:\captures\one-response.dump
"""

from __future__ import annotations

import argparse
import ast
import base64
import json
import math
import pathlib
import re
import subprocess
import sys
import tempfile
import zlib
from collections import Counter
from datetime import datetime, timedelta
from typing import Any, Iterable, Sequence

try:
    from scripts import launcher_transport
    from scripts.audit_cli import make_streams_lossy_safe
    from vps_ssh_launcher import config as target_config
except ImportError:
    if __package__:
        raise
    from bootstrap import ensure_repo_imports  # type: ignore[import-not-found]

    ensure_repo_imports()
    from scripts import launcher_transport  # type: ignore[import-not-found,no-redef]
    from scripts.audit_cli import (  # type: ignore[import-not-found]
        make_streams_lossy_safe,
    )
    from vps_ssh_launcher import config as target_config  # type: ignore[import-not-found,no-redef]

_TIMESTAMP = re.compile(r"^(\S+)")
_FIELD = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=([^\s]+)")
_EMPTY_TEXT_FINISH_REASONS = frozenset({"empty_text"})
# `tool_call` is a distinct completion shape, not an empty answer: a Codex
# agentic turn legitimately ends on a function call with no visible text. The
# admission classifier reported it as `reasoning_only` until 2026-11-08, which
# made 1444 of one day's chatgpt-oauth results look like reasoning turns.
_TOOL_CALL_FINISH_REASONS = frozenset(
    {"tool_call", "tool_calls", "function_call", "tool_use"}
)
_REASONING_ONLY_FINISH_REASONS = frozenset({"reasoning_only"})
_TRUNCATED_TEXT_FINISH_REASONS = frozenset(
    # A CPA protocol reports one of these only when the preceding user-visible
    # text event was cut off by its own output budget.
    {"length", "max_tokens", "max_output_tokens", "MAX_TOKENS"}
)
_TEXT_FINISH = re.compile(rb'"text"\s*:\s*"[^\"]')
_TEXT_STOP_SENTINEL = re.compile(rb'"text"\s*:\s*"stop"')
_TEXT_OUTPUT_DONE = re.compile(
    rb'"type"\s*:\s*"response\.output_text\.done"[^}\n]*"text"\s*:\s*"[^\"]'
)
_EMPTY_TEXT_DONE = re.compile(
    rb'"type"\s*:\s*"response\.output_text\.done"[^}\n]*"text"\s*:\s*""'
)
_FINISH_REASON = re.compile(rb'"finish_reason"\s*:\s*"([^"]+)"')
_FINISH_REASON_CAMEL = re.compile(rb'"finishReason"\s*:\s*"([^"]+)"')
_STOP_REASON = re.compile(rb'"stop_reason"\s*:\s*"([^"]+)"')
_ORIGIN_COUNT = 4
_OUTPUT_FINISH = "output"
_OUTPUT_EMPTY = "empty"
_OUTPUT_TRUNCATED = "truncated"
_OUTPUT_REASONING_ONLY = "reasoning_only"
_OUTPUT_UNKNOWN = "unknown"

# Cache telemetry is observation-only. Require enough natural token reports and
# input volume before flagging a low ratio, so short sessions do not create a
# tuning signal from one cold prefix.
_CACHE_HEALTH_MIN_REPORTS = 10
_CACHE_HEALTH_MIN_INPUT_TOKENS = 1_000_000
_CACHE_CANDIDATE_MIN_TOKENS = 20_000
_CACHE_HEALTH_WARN_RATIO = 0.5
_MIN_STREAM_RATE_DURATION_MS = 50


def _journal_unit(value: str) -> str:
    """Accept one explicit service unit, never shell syntax or journal patterns."""

    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@-]{0,254}", value):
        raise argparse.ArgumentTypeError("journal unit must be one plain service name")
    return value


def _parse_timestamp(token: str) -> datetime | None:
    """Parse the leading journal timestamp without assuming a timezone suffix."""

    try:
        return datetime.fromisoformat(token.replace(",", "."))
    except ValueError:
        return None


def _parse_int(value: str | None) -> int | None:
    if value is None or value in ("na", "none"):
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _percentile(values: Sequence[float], fraction: float) -> float | None:
    """Nearest-rank percentile, matching the doctor's bounded reporting style."""

    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(fraction * len(ordered)) - 1))
    return ordered[index]


def _peak_in_window(timestamps: Sequence[datetime], seconds: float) -> int:
    """Largest number of events inside any sliding window of ``seconds``."""

    # A 60-second rolling window is half-open: event at T and event at T+60s
    # do not share a minute.  Keep the stored timestamps exact for downstream
    # attribution, and only place the boundary on the exclusive end here.
    ordered = sorted(timestamps)
    peak = 0
    start = 0
    for end, current in enumerate(ordered):
        while (current - ordered[start]).total_seconds() >= seconds:
            start += 1
        peak = max(peak, end - start + 1)
    return peak


def _text_finish_reason(line: str) -> str | None:
    """Return a bounded completion shape from admission's allowlist field."""

    observed = dict(_FIELD.findall(line)).get("sse_text_finish")
    if observed in (
        _EMPTY_TEXT_FINISH_REASONS
        | _TRUNCATED_TEXT_FINISH_REASONS
        | _TOOL_CALL_FINISH_REASONS
        | _REASONING_ONLY_FINISH_REASONS
    ):
        return str(observed)
    return None


def parse_journal(
    lines: Iterable[str],
    *,
    rejections: Counter[tuple[str, str, str]] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Pair admission and downstream header lines with terminal delivery.

    The admission event anchors upstream timing. For older logs, the
    downstream header timestamp can provide a bounded fallback. A result
    without either anchor cannot measure elapsed time to completion.
    """

    header_logs: dict[str, datetime] = {}
    admission_logs: dict[str, datetime] = {}
    probe_ids: set[str] = set()
    last_client_model: dict[str, str] = {}
    records: list[dict[str, Any]] = []
    header_lines = 0
    for raw in lines:
        line = raw.rstrip("\n")
        match = _TIMESTAMP.match(line)
        if not match:
            continue
        timestamp = _parse_timestamp(match.group(1))
        if timestamp is None:
            continue
        fields = {key: value for key, value in _FIELD.findall(line)}
        if rejections is not None and " lane_reject " in line:
            rejections[
                (
                    fields.get("lane", "unknown"),
                    fields.get("model", "other"),
                    fields.get("reason", "unknown"),
                )
            ] += 1
            continue
        request_id = fields.get("request_id")
        if request_id and " lane_probe " in line:
            probe_ids.add(request_id)
            continue
        if request_id and " lane_admit " in line:
            admission_logs[request_id] = timestamp
            continue
        if request_id and " http " in line and "upstream_result " not in line:
            # log_message runs when downstream headers are written. Queued
            # SSE writes them before admission, other paths after CPA headers.
            header_logs[request_id] = timestamp
            header_lines += 1
            continue
        if "upstream_result " not in line:
            continue
        header_at = header_logs.get(request_id) if request_id else None
        waited_ms = _parse_int(fields.get("waited_ms"))
        header_ms = _parse_int(fields.get("upstream_header_ms"))
        first_byte_ms = _parse_int(fields.get("upstream_first_byte_ms"))
        first_text_ms = _parse_int(fields.get("first_text_ms"))
        sse_inspection = fields.get("sse_inspection_complete") or "na"
        lane_name = fields.get("lane") or "unknown"
        admission_ts = admission_logs.get(request_id) if request_id else None
        if admission_ts is None and header_at is not None and header_at <= timestamp:
            if (
                lane_name != "passthrough"
                and waited_ms is not None
                and sse_inspection != "na"
            ):
                # Older lane-owned SSE logs have only the early queue header.
                admission_ts = header_at + timedelta(milliseconds=waited_ms)
            elif header_ms is not None:
                # Passthrough SSE and buffered replies write downstream headers
                # after CPA responds. Subtract that upstream wait from the anchor.
                admission_ts = header_at - timedelta(milliseconds=header_ms)
        if admission_ts is not None and admission_ts > timestamp:
            admission_ts = None
        upstream_duration_ms = (
            round((timestamp - admission_ts).total_seconds() * 1000)
            if admission_ts is not None
            else None
        )
        total_duration_ms = (
            waited_ms + upstream_duration_ms
            if waited_ms is not None and upstream_duration_ms is not None
            else None
        )
        first_output_ms = (
            waited_ms + first_byte_ms
            if waited_ms is not None and first_byte_ms is not None
            else None
        )
        # Mixed journal/monotonic clocks can disagree. Omit inconsistent
        # samples instead of converting them to an apparent zero-second tail.
        if (
            total_duration_ms is not None
            and first_output_ms is not None
            and total_duration_ms < first_output_ms
        ):
            total_duration_ms = None
        stream_duration_s = (
            (timestamp - header_at).total_seconds()
            if header_at is not None and timestamp >= header_at
            else None
        )
        sse_events = _parse_int(fields.get("sse_events")) or 0
        # Terminal JSON and single-frame SSE have no observable token stream.
        # Multi-event SSE can estimate delivery time after the first payload.
        decode_ms = (
            upstream_duration_ms - first_byte_ms
            if upstream_duration_ms is not None
            and first_byte_ms is not None
            and upstream_duration_ms >= first_byte_ms
            and sse_inspection == "true"
            and fields.get("sse_terminal_seen") == "true"
            and sse_events > 1
            else None
        )
        model_name = fields.get("model") or "unknown"
        is_probe = request_id in probe_ids if request_id else False
        usage_in = _parse_int(fields.get("usage_in"))
        client_hash = fields.get("client_request_hash")
        has_client_hash = bool(client_hash and client_hash not in ("-", "na", "none"))
        prev_model = (
            last_client_model.get(str(client_hash))
            if has_client_hash and not is_probe
            else None
        )
        model_switch_from_other = bool(
            prev_model is not None and prev_model != model_name
        )
        same_model_continuation = bool(
            prev_model is not None and prev_model == model_name
        )
        if (
            has_client_hash
            and not is_probe
            and usage_in is not None
            and (fields.get("protocol_result") or "unknown") == "completed"
        ):
            last_client_model[str(client_hash)] = model_name
        records.append(
            {
                "lane": lane_name,
                "model": model_name,
                "protocol_result": fields.get("protocol_result") or "unknown",
                "waited_ms": waited_ms,
                "header_ms": header_ms,
                "first_byte_ms": first_byte_ms,
                "first_text_ms": first_text_ms,
                "first_text_with_queue_ms": waited_ms + first_text_ms
                if waited_ms is not None and first_text_ms is not None
                else None,
                "sse_bytes": _parse_int(fields.get("sse_bytes")) or 0,
                "sse_events": sse_events,
                "sse_inspection": sse_inspection,
                "text_finish": _text_finish_reason(line),
                "first_output_ms": first_output_ms,
                "total_duration_ms": total_duration_ms,
                "decode_ms": decode_ms,
                "usage_in": usage_in,
                "usage_cached": _parse_int(fields.get("usage_cached")),
                "usage_out": _parse_int(fields.get("usage_out")),
                "usage_cost_usd": _parse_cost(fields.get("usage_cost_usd")),
                "probe": is_probe,
                "client_hash": str(client_hash) if has_client_hash else None,
                "model_switch_from_other": model_switch_from_other,
                "same_model_continuation": same_model_continuation,
                "admission_ts": admission_ts,
                "result_ts": timestamp,
                "stream_duration_s": stream_duration_s,
            }
        )
    return records, header_lines


def _values(records: Sequence[dict[str, Any]], key: str) -> list[float]:
    return [
        float(value) for record in records if (value := record.get(key)) is not None
    ]


def _parse_cost(value: str | None) -> float | None:
    if value is None or value in ("na", "none"):
        return None
    try:
        parsed = float(value)
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) and parsed >= 0 else None


def _dump_response_section(raw: bytes) -> bytes:
    """Return the response half of a short CPA request dump, or all of a stream.

    CPA labels the response section in request dumps, but a raw streaming
    capture may contain only SSE bytes.  Never scan the request half: it may
    include prompt text that merely discusses truncation or an empty answer.
    """

    text = raw.decode("utf-8", "replace")
    offset = max(
        (
            text.rfind(marker)
            for marker in (
                "=== RESPONSE HEADERS ===",
                "=== RESPONSE BODY ===",
                "=== RESPONSE ===",
                "=== UPSTREAM RESPONSE ===",
            )
        ),
        default=-1,
    )
    if offset >= 0:
        return text[offset:].encode("utf-8")
    first = raw.lstrip()[:1]
    return raw if first in (b"d", b"e", b"{") else b""


def _finish_reason(body: bytes) -> str | None:
    found = [
        match.group(1).decode("ascii", "replace")
        for pattern in (_FINISH_REASON, _FINISH_REASON_CAMEL, _STOP_REASON)
        if (match := pattern.search(body))
    ]
    return found[-1] if found else None


def _response_origin(body: bytes) -> str:
    """Classify a captured response without retaining text or tokens.

    A non-empty output text part proves a text answer.  An empty final text
    with a normal stop proves the empty-completion failure.  A terminal
    success without a text part is labelled reasoning-only, not empty prose,
    because CPA emits identical event names for those distinct outcomes.
    """

    if (
        _TEXT_FINISH.search(body) and not _TEXT_STOP_SENTINEL.search(body)
    ) or _TEXT_OUTPUT_DONE.search(body):
        return _OUTPUT_FINISH
    if _EMPTY_TEXT_DONE.search(body):
        return _OUTPUT_EMPTY
    normal = (
        b'"type":"response.incomplete"',
        b'"type": "response.incomplete"',
        b'"type":"response.completed"',
        b'"type": "response.completed"',
        b'"finish_reason":"stop"',
        b'"finish_reason": "stop"',
        b'"finishReason":"STOP"',
        b'"finishReason": "STOP"',
        b'"stop_reason":"end_turn"',
        b'"stop_reason": "end_turn"',
    )
    if not any(marker in body for marker in normal):
        return (
            _OUTPUT_TRUNCATED
            if _finish_reason(body) in _TRUNCATED_TEXT_FINISH_REASONS
            else _OUTPUT_UNKNOWN
        )
    # The canary sentinel is an empty visible text part followed by a normal
    # stop. A terminal event with no text part at all is reasoning-only and
    # must not be labelled an empty answer.
    # Match via the shared whitespace-tolerant sentinel; the historical
    # literal `b'"text":"stop"'` here disagreed with it and would have
    # mislabelled a spaced-JSON empty answer as reasoning_only.
    return _OUTPUT_EMPTY if _TEXT_STOP_SENTINEL.search(body) else _OUTPUT_REASONING_ONLY


def _merge_origins(
    previous: tuple[str, ...] | None, observed: str
) -> tuple[str, ...] | None:
    """Bound explicit canary origin tracking to four observations."""

    if previous is not None and len(previous) >= _ORIGIN_COUNT:
        return previous
    current = list(previous or ())
    current.append(observed)
    return tuple(current)


def _origin_projection(origins: Sequence[str], name: str) -> tuple[str, ...]:
    """Select canary observations for one lane/model without substring bleed.

    ``model`` names can be prefixes of another model, so a plain ``startswith``
    would attribute one canary to both routes.  Split once at the lane/model
    separator and compare the complete label.
    """

    selected: list[str] = []
    for origin in origins:
        label, separator, state = origin.rpartition(":")
        if separator and label == name:
            selected.append(state)
    return tuple(selected)


def summarize(
    records: Sequence[dict[str, Any]],
    window_hours: float,
    header_logs: int = 0,
    origins: Sequence[str] | None = None,
    *,
    rejections: Counter[tuple[str, str, str]] | None = None,
) -> dict[str, Any]:
    """Aggregate by lane/model without retaining request-level identifiers."""

    models_by_client_hash: dict[str, set[str]] = {}
    for record in records:
        if record.get("probe"):
            continue
        client_hash = record.get("client_hash")
        if client_hash and record.get("usage_in") is not None:
            models_by_client_hash.setdefault(str(client_hash), set()).add(
                str(record["model"])
            )

    groups: dict[str, list[dict[str, Any]]] = {}
    lane_admit_times: dict[str, list[datetime]] = {}
    lane_models_seen: dict[str, set[str]] = {}
    lane_has_consumer_signal: dict[str, bool] = {}
    for record in records:
        groups.setdefault(f"{record['lane']}/{record['model']}", []).append(record)
        if not record.get("probe"):
            lane_name = str(record["lane"])
            lane_models_seen.setdefault(lane_name, set()).add(str(record["model"]))
            if record.get("admission_ts") is not None:
                lane_admit_times.setdefault(lane_name, []).append(
                    record["admission_ts"]
                )
            if record.get("protocol_result") in (
                "completed",
                "capacity",
                "client_disconnect",
                "upstream_error",
            ):
                lane_has_consumer_signal[lane_name] = True

    lanes: list[dict[str, Any]] = []
    for name in sorted(groups):
        items = groups[name]
        # This is a natural-traffic audit. Health probes share the same lane
        # and can intentionally use cold prefixes and tiny outputs, so folding
        # them into latency/cache aggregates makes the operator attribute probe
        # behaviour to user traffic. Keep their count observable while all
        # operational metrics below use only non-probe requests.
        natural_items = [record for record in items if not record.get("probe")]
        results = [record["protocol_result"] for record in natural_items]
        completed = [
            record
            for record in natural_items
            if record["protocol_result"] == "completed"
        ]
        capacity = [
            record
            for record in natural_items
            if record["protocol_result"] == "capacity"
        ]
        disconnects = [
            record
            for record in natural_items
            if record["protocol_result"] == "client_disconnect"
        ]
        upstream_errors = [
            record
            for record in natural_items
            if record["protocol_result"] == "upstream_error"
        ]
        stream_durations = _values(completed, "stream_duration_s")
        total_durations = [
            record["total_duration_ms"] / 1000
            for record in completed
            if record.get("total_duration_ms") is not None
        ]
        queue_ms = [
            float(record["waited_ms"])
            for record in completed
            if record.get("waited_ms") is not None
        ]
        # upstream_first_byte_ms already starts at the upstream request (after
        # admission).  Do not subtract waited_ms again; otherwise a request
        # that waited longer than 5s is counted as an upstream stall even when
        # the upstream answered promptly.
        upstream_ttft_ms = [
            float(record["first_byte_ms"])
            for record in completed
            if record.get("first_byte_ms") is not None
        ]
        first_text_ms = _values(completed, "first_text_ms")
        first_text_with_queue_ms = _values(completed, "first_text_with_queue_ms")
        decode_ms = _values(completed, "decode_ms")
        slow_parts = {
            "queue": sum(value >= 5000 for value in queue_ms),
            "upstream": sum(value >= 5000 for value in upstream_ttft_ms),
            "decode": sum(value >= 5000 for value in decode_ms),
        }
        throughput = []
        output_rates = []
        for record in completed:
            duration_ms = record.get("decode_ms")
            if duration_ms is None or duration_ms <= _MIN_STREAM_RATE_DURATION_MS:
                continue
            if record["sse_bytes"] > 0:
                throughput.append(1000 * record["sse_bytes"] / duration_ms)
            tokens = record["usage_out"]
            if tokens is not None and tokens > 0:
                output_rates.append(1000 * tokens / duration_ms)
        tiny_sse = [
            record
            for record in completed
            if record["sse_inspection"] == "true"
            and (record["sse_events"] <= 3 or record["sse_bytes"] < 1200)
        ]
        lane_origins = _origin_projection(origins or (), name)
        origin_states = tuple(origin.split(":", 1)[0] for origin in lane_origins)
        empty_text = [state for state in origin_states if state == _OUTPUT_EMPTY]
        truncated_text = [
            state for state in origin_states if state == _OUTPUT_TRUNCATED
        ]
        text_completed = [state for state in origin_states if state == _OUTPUT_FINISH]
        reasoning_only = [
            state for state in origin_states if state == _OUTPUT_REASONING_ONLY
        ]
        unexplained = [state for state in origin_states if state == _OUTPUT_UNKNOWN]
        text_finishes = [
            str(record["text_finish"])
            for record in completed
            if record.get("text_finish")
        ]
        reasoning_only += [
            state for state in text_finishes if state in _REASONING_ONLY_FINISH_REASONS
        ]
        # A tool-call turn is a legitimate completion with no visible text. It
        # must be counted separately from empty_text (a real defect) and from
        # reasoning_only (no answer was requested), or the operator reads every
        # agentic step as a broken answer.
        tool_call_text = [
            state for state in text_finishes if state in _TOOL_CALL_FINISH_REASONS
        ]
        empty_text += [
            state for state in text_finishes if state in _EMPTY_TEXT_FINISH_REASONS
        ]
        truncated_text += [
            state for state in text_finishes if state in _TRUNCATED_TEXT_FINISH_REASONS
        ]
        non_sse = [record for record in completed if record["sse_inspection"] == "na"]
        # Token/cache telemetry: only requests whose upstream reported usage.
        # Providers do not agree on whether `usage_in` includes cache reads.
        # Most OAuth/OpenAI-shaped responses report total input, while the
        # WorkBuddy/DeepSeek shape observed on BWG reports uncached input and
        # places cache reads in `usage_cached`.  A cached count greater than the
        # reported input is an unambiguous signal for the latter shape. Keep the
        # existing total-input ratio for the former, but use cached+input for
        # the latter. Record-level normalization prevents a single warm turn
        # from losing all of its cached reads. `cache_candidate_*` additionally
        # excludes tiny title/probe requests, whose tiny cold prefixes should
        # not make a healthy long-context lane look broken.
        # Sums are observation-only; `token_reports` states the support.
        token_reports = [r for r in natural_items if r["usage_in"] is not None]
        tokens_input = sum(r["usage_in"] for r in token_reports)
        tokens_output = sum(
            r["usage_out"] for r in token_reports if r["usage_out"] is not None
        )
        cache_reports = [
            r
            for r in completed
            if r["usage_in"] is not None and r["usage_cached"] is not None
        ]
        uncached_parts = []
        cached_parts = []
        candidate_uncached_parts = []
        candidate_cached_parts = []
        same_model_candidate_uncached_parts = []
        same_model_candidate_cached_parts = []
        single_model_conv_uncached_parts = []
        single_model_conv_cached_parts = []
        mixed_model_conv_reports = 0
        model_switch_candidate_reports = 0
        additive_cache_shape = False
        cache_shape_by_model: dict[str, set[str]] = {}
        for record in cache_reports:
            reported_input = record["usage_in"]
            reported_cached = record["usage_cached"]
            if reported_cached > reported_input:
                # The provider's input count excludes cache reads.
                uncached = reported_input
                cached = reported_cached
                additive_cache_shape = True
                shape = "additive"
            else:
                # The provider's input count includes cache reads.
                cached = reported_cached
                uncached = reported_input - cached
                shape = "total"
            cache_shape_by_model.setdefault(str(record["model"]), set()).add(shape)
            uncached_parts.append(uncached)
            cached_parts.append(cached)
            if cached + uncached >= _CACHE_CANDIDATE_MIN_TOKENS:
                candidate_uncached_parts.append(uncached)
                candidate_cached_parts.append(cached)
                client_hash = record.get("client_hash")
                conv_models = (
                    models_by_client_hash.get(str(client_hash), set())
                    if client_hash
                    else set()
                )
                if len(conv_models) > 1:
                    mixed_model_conv_reports += 1
                elif len(conv_models) == 1:
                    single_model_conv_uncached_parts.append(uncached)
                    single_model_conv_cached_parts.append(cached)
                if record.get("model_switch_from_other"):
                    model_switch_candidate_reports += 1
                elif record.get("same_model_continuation"):
                    same_model_candidate_uncached_parts.append(uncached)
                    same_model_candidate_cached_parts.append(cached)
        tokens_uncached = sum(uncached_parts)
        tokens_cached = sum(cached_parts)
        candidate_uncached = sum(candidate_uncached_parts)
        candidate_cached = sum(candidate_cached_parts)
        same_model_candidate_uncached = sum(same_model_candidate_uncached_parts)
        same_model_candidate_cached = sum(same_model_candidate_cached_parts)
        same_model_candidate_denom = (
            same_model_candidate_cached + same_model_candidate_uncached
        )
        same_model_candidate_hit_ratio = (
            same_model_candidate_cached / same_model_candidate_denom
            if same_model_candidate_denom > 0
            else None
        )
        single_model_conv_uncached = sum(single_model_conv_uncached_parts)
        single_model_conv_cached = sum(single_model_conv_cached_parts)
        single_model_conv_denom = single_model_conv_cached + single_model_conv_uncached
        single_model_conv_hit_ratio = (
            single_model_conv_cached / single_model_conv_denom
            if single_model_conv_denom > 0
            else None
        )
        cache_shape_mixed_models = sorted(
            model for model, shapes in cache_shape_by_model.items() if len(shapes) > 1
        )
        cost_reports = [r for r in natural_items if r.get("usage_cost_usd") is not None]
        cost_usd = sum(r["usage_cost_usd"] for r in cost_reports)
        zero_cost_reports = sum(1 for r in cost_reports if r["usage_cost_usd"] == 0)
        admission_times: list[datetime] = []
        for record in natural_items:
            admission_ts = record.get("admission_ts")
            if isinstance(admission_ts, datetime):
                admission_times.append(admission_ts)
        admit_peak_60s = (
            _peak_in_window(admission_times, 60) if admission_times else None
        )
        cache_denominator = tokens_cached + tokens_uncached
        cache_hit_ratio = (
            tokens_cached / cache_denominator if cache_denominator > 0 else None
        )
        candidate_denominator = candidate_cached + candidate_uncached
        candidate_cache_hit_ratio = (
            candidate_cached / candidate_denominator
            if candidate_denominator > 0
            else None
        )
        span_minutes = 0.0
        if len(natural_items) > 1:
            result_times = [record["result_ts"] for record in natural_items]
            span_minutes = (max(result_times) - min(result_times)).total_seconds() / 60
        lanes.append(
            {
                "lane_model": name,
                "requests": len(items),
                "natural_requests": len(natural_items),
                "avg_rpm": len(natural_items) / (window_hours * 60)
                if window_hours > 0
                else None,
                "observed_span_minutes": round(span_minutes, 1),
                "peak_60s": _peak_in_window(
                    [record["result_ts"] for record in natural_items], 60
                ),
                "admit_peak_60s": admit_peak_60s,
                "admission_paired": len(admission_times),
                "probe_requests": sum(1 for record in items if record.get("probe")),
                "completed": len(completed),
                "capacity": len(capacity),
                "client_disconnect": len(disconnects),
                "upstream_error": len(upstream_errors),
                "other": len(natural_items)
                - len(completed)
                - len(capacity)
                - len(disconnects)
                - len(upstream_errors),
                "header_completed_p50_ms": _percentile(
                    _values(completed, "header_ms"), 0.5
                ),
                "header_completed_p90_ms": _percentile(
                    _values(completed, "header_ms"), 0.9
                ),
                "first_byte_p50_ms": _percentile(
                    _values(completed, "first_byte_ms"), 0.5
                ),
                "first_output_p50_ms": _percentile(
                    _values(completed, "first_output_ms"), 0.5
                ),
                "first_output_p90_ms": _percentile(
                    _values(completed, "first_output_ms"), 0.9
                ),
                "first_byte_p90_ms": _percentile(
                    _values(completed, "first_byte_ms"), 0.9
                ),
                "first_text_p50_ms": _percentile(first_text_ms, 0.5),
                "first_text_p90_ms": _percentile(first_text_ms, 0.9),
                "first_text_reports": len(first_text_ms),
                "first_text_with_queue_p50_ms": _percentile(
                    first_text_with_queue_ms, 0.5
                ),
                "first_text_with_queue_p90_ms": _percentile(
                    first_text_with_queue_ms, 0.9
                ),
                "first_text_with_queue_reports": len(first_text_with_queue_ms),
                "queue_ms_p50": _percentile(queue_ms, 0.5),
                "queue_ms_p90": _percentile(queue_ms, 0.9),
                "decode_ms_p50": _percentile(decode_ms, 0.5),
                "decode_ms_p90": _percentile(decode_ms, 0.9),
                "slow_5s_attribution": slow_parts,
                "stream_duration_p50_s": _percentile(stream_durations, 0.5),
                "stream_duration_p90_s": _percentile(stream_durations, 0.9),
                "total_duration_p50_s": _percentile(total_durations, 0.5),
                "total_duration_p90_s": _percentile(total_durations, 0.9),
                "stream_paired_completed": len(stream_durations),
                "stream_coverage": (
                    len(stream_durations) / len(completed) if completed else 0.0
                ),
                "sse_bytes_per_s_p50": _percentile(throughput, 0.5),
                "sse_bytes_per_s_p90": _percentile(throughput, 0.9),
                "output_tokens_per_s_p50": _percentile(output_rates, 0.5),
                "output_tokens_per_s_p90": _percentile(output_rates, 0.9),
                "output_rate_reports": len(output_rates),
                "tiny_sse_completed": len(tiny_sse),
                "tiny_sse_tool_call_completed": sum(
                    record.get("text_finish") in _TOOL_CALL_FINISH_REASONS
                    for record in tiny_sse
                ),
                "output_origins": len(origin_states),
                "text_finish_reports": len(text_finishes),
                "empty_text_completed": len(empty_text),
                "truncated_text_completed": len(truncated_text),
                "text_output_completed": len(text_completed),
                "reasoning_only_completed": len(reasoning_only),
                "tool_call_completed": len(tool_call_text),
                "unexplained_output_origins": len(unexplained),
                "non_sse_completed": len(non_sse),
                "token_reports": len(token_reports),
                "cache_reports": len(cache_reports),
                "community_consumer_signal": name.startswith("workbuddy-oauth/")
                and (
                    len(completed) > 0
                    or len(capacity) > 0
                    or len(disconnects) > 0
                    or len(upstream_errors) > 0
                    or len(tiny_sse) > 0
                ),
                "tokens_input": tokens_input if token_reports else None,
                "tokens_cached": tokens_cached if cache_reports else None,
                "tokens_uncached": tokens_uncached if cache_reports else None,
                "tokens_output": tokens_output if token_reports else None,
                "cache_hit_ratio": cache_hit_ratio,
                "cache_candidate_reports": len(candidate_cached_parts),
                "cache_candidate_cached": (
                    candidate_cached if candidate_cached_parts else None
                ),
                "cache_candidate_uncached": (
                    candidate_uncached if candidate_cached_parts else None
                ),
                "cache_candidate_hit_ratio": candidate_cache_hit_ratio,
                "cache_same_model_candidate_reports": len(
                    same_model_candidate_cached_parts
                ),
                "cache_same_model_candidate_hit_ratio": (
                    same_model_candidate_hit_ratio
                ),
                "cache_model_switch_candidate_reports": (
                    model_switch_candidate_reports
                ),
                "cache_single_model_conv_candidate_reports": len(
                    single_model_conv_cached_parts
                ),
                "cache_single_model_conv_candidate_hit_ratio": (
                    single_model_conv_hit_ratio
                ),
                "cache_mixed_model_conv_candidate_reports": (mixed_model_conv_reports),
                "cache_accounting": (
                    "cached_plus_reported_input"
                    if additive_cache_shape
                    else "reported_input_total"
                    if cache_reports
                    else "na"
                ),
                "cache_accounting_mixed_models": cache_shape_mixed_models,
                "cost_reports": len(cost_reports),
                "cost_usd": cost_usd if cost_reports else None,
                "zero_cost_reports": zero_cost_reports,
                "protocol_results": {
                    result: results.count(result) for result in sorted(set(results))
                },
            }
        )
    warnings: list[str] = []
    for lane in lanes:
        name = lane["lane_model"]
        admit_peak = lane["admit_peak_60s"]
        if (
            name.startswith("workbuddy-oauth/")
            and admit_peak is not None
            and admit_peak >= 13
            # The community signal concerns the consumer-session API. The
            # workbuddy-oauth admission lane also carries the official codex
            # API-key shape, so require evidence that the lane is handling
            # generation traffic before attributing that signal to this lane.
            and lane["community_consumer_signal"]
        ):
            warnings.append(
                f"{name} admit_peak_60s={admit_peak} is at/above the community "
                "14003 range (13-19 rpm); reduce burstiness, do not rotate "
                "accounts or egress IPs"
            )
        if (
            name == "chatgpt-oauth/gpt-6-luna"
            and admit_peak is not None
            and admit_peak >= 15
        ):
            warnings.append(
                f"{name} admit_peak_60s={admit_peak} crossed the local 15/min "
                "review threshold; prefer fewer parallel title/summary requests. "
                "This is a local risk-review threshold, not a provider limit"
            )
        tiny_non_tool = (
            lane["tiny_sse_completed"] - lane["tiny_sse_tool_call_completed"]
        )
        if tiny_non_tool:
            warnings.append(
                f"{name} tiny_sse_non_tool_completed={tiny_non_tool}; "
                "inspect credits/protocol before attributing it to an account "
                "or treating it as proof of empty output"
            )
        cache_ratio = lane["cache_candidate_hit_ratio"]
        if lane["cache_accounting"] == "cached_plus_reported_input":
            warnings.append(
                f"{name} cache_usage_shape=cached_plus_reported_input; "
                "the provider reports cache reads separately from usage_in, "
                "so the hit ratio uses cached/(cached+usage_in)"
            )
        if lane["cache_accounting_mixed_models"]:
            warnings.append(
                f"{name} cache_usage_shape_mixed_models="
                f"{','.join(lane['cache_accounting_mixed_models'])}; "
                "one model emitted both total and additive cache usage, so its "
                "hit ratio is ambiguous until the provider's fields are confirmed"
            )
        if lane["zero_cost_reports"]:
            warnings.append(
                f"{name} zero_cost_reports={lane['zero_cost_reports']}; provider-"
                "reported zero spend does not establish free capacity or a safe route"
            )
        if lane["unexplained_output_origins"]:
            warnings.append(
                f"{name} unexplained_output_origins="
                f"{lane['unexplained_output_origins']}; the explicit canary "
                "response lacked a recognizable text or terminal marker"
            )
        if lane["empty_text_completed"]:
            warnings.append(
                f"{name} empty_text_completed={lane['empty_text_completed']}; "
                "completed text events had no visible text. Do not treat cache "
                "or quality as healthy until protocol and output limits are checked"
            )
        if lane["truncated_text_completed"]:
            warnings.append(
                f"{name} truncated_text_completed={lane['truncated_text_completed']}; "
                "the model stopped on a token/length limit, not a complete answer"
            )
        if (
            lane["cache_candidate_reports"] >= _CACHE_HEALTH_MIN_REPORTS
            and (lane["cache_candidate_cached"] or 0)
            + (lane["cache_candidate_uncached"] or 0)
            >= _CACHE_HEALTH_MIN_INPUT_TOKENS
            and cache_ratio is not None
            and cache_ratio < _CACHE_HEALTH_WARN_RATIO
        ):
            same_model_ratio = lane.get("cache_same_model_candidate_hit_ratio")
            switch_reports = lane.get("cache_model_switch_candidate_reports", 0)
            single_conv_ratio = lane.get("cache_single_model_conv_candidate_hit_ratio")
            mixed_conv_reports = lane.get("cache_mixed_model_conv_candidate_reports", 0)
            if (
                same_model_ratio is not None
                and same_model_ratio >= _CACHE_HEALTH_WARN_RATIO
                and switch_reports > 0
            ):
                warnings.append(
                    f"{name} cache_candidate_hit_ratio={cache_ratio:.2f} across "
                    f"{lane['cache_candidate_reports']} requests with >= "
                    f"{_CACHE_CANDIDATE_MIN_TOKENS}-token prompts "
                    f"(review threshold {_CACHE_HEALTH_WARN_RATIO:.2f}), but "
                    f"same_model_continuation_hit_ratio={same_model_ratio:.2f} "
                    f"across {lane['cache_same_model_candidate_reports']} "
                    f"same-model turns (cross_model_switch_turns={switch_reports}); "
                    "low aggregate ratio is driven by cross-model one-shot/subagent "
                    "switches rather than session-affinity loss"
                )
            elif (
                single_conv_ratio is not None
                and single_conv_ratio >= _CACHE_HEALTH_WARN_RATIO
                and mixed_conv_reports > 0
            ):
                warnings.append(
                    f"{name} cache_candidate_hit_ratio={cache_ratio:.2f} across "
                    f"{lane['cache_candidate_reports']} requests with >= "
                    f"{_CACHE_CANDIDATE_MIN_TOKENS}-token prompts "
                    f"(review threshold {_CACHE_HEALTH_WARN_RATIO:.2f}), but "
                    f"single_model_conversation_hit_ratio={single_conv_ratio:.2f} "
                    f"across {lane['cache_single_model_conv_candidate_reports']} "
                    f"dedicated-session turns (mixed_model_conversation_turns={mixed_conv_reports}); "
                    "low aggregate ratio is driven by cross-model subagent/review "
                    "calls sharing a parent client_request_hash"
                )
            else:
                warnings.append(
                    f"{name} cache_candidate_hit_ratio={cache_ratio:.2f} across "
                    f"{lane['cache_candidate_reports']} requests with >= "
                    f"{_CACHE_CANDIDATE_MIN_TOKENS}-token prompts "
                    f"(review threshold {_CACHE_HEALTH_WARN_RATIO:.2f}); inspect "
                    "prompt-prefix stability and session affinity before changing "
                    "cache keys"
                )
    # Multi-model lanes share one credential pool and RPM budget; check
    # aggregated per-lane 60s admission burst so concurrent traffic spread
    # across sibling models (e.g. 4x -wb or 4x -trae models) cannot hide
    # under single-model peaks.
    _lane_burst_thresholds = (
        ("workbuddy-oauth", 13, "community 14003 range (13-19 rpm)"),
        ("traework-oauth", 10, "lane 10 rpm budget (4011 risk)"),
        ("antigravity-oauth", 12, "lane 12 rpm budget"),
        ("zhipu-coding-plan", 30, "lane 30 rpm budget"),
    )
    for lane_name, threshold, label in _lane_burst_thresholds:
        admit_times = lane_admit_times.get(lane_name)
        if not admit_times:
            continue
        lane_peak = _peak_in_window(admit_times, 60)
        if lane_peak < threshold:
            continue
        if lane_name == "workbuddy-oauth" and (
            not lane_has_consumer_signal.get(lane_name)
            or len(lane_models_seen.get(lane_name, ())) < 2
        ):
            continue
        warnings.append(
            f"{lane_name}/* lane_admit_peak_60s={lane_peak} across "
            f"{len(lane_models_seen.get(lane_name, ()))} model(s) reached "
            f"{label}; reduce concurrent multi-model bursts"
        )
    return {
        "window_hours": window_hours,
        "records": len(records),
        "header_logs": header_logs,
        "admission_rejections": [
            {"lane": lane, "model": model, "reason": reason, "count": count}
            for (lane, model, reason), count in sorted((rejections or {}).items())
        ],
        "lanes": lanes,
        "warnings": warnings,
        "origins_tracked": len(origins or ()),
    }


def _format_metric(value: float | None, unit: str = "") -> str:
    if value is None:
        return "na"
    if unit == "ms":
        return f"{value:.0f}ms"
    if unit == "s":
        return f"{value:.2f}s"
    if unit == "bps":
        return f"{value:.0f}B/s"
    return f"{value:.2f}"


def _optional_int(value: int | None) -> str:
    return "na" if value is None else str(value)


def render(summary: dict[str, Any]) -> list[str]:
    lines = [
        "== CPA natural traffic audit ==",
        f"window_hours={summary['window_hours']:g} "
        f"records={summary['records']} header_logs={summary['header_logs']}",
    ]
    if not summary["lanes"]:
        lines.append("NO_TRAFFIC: the journal window contains no upstream_result lines")
    for rejection in summary["admission_rejections"]:
        lines.append(
            f"local_reject {rejection['lane']}/{rejection['model']} "
            f"reason={rejection['reason']} count={rejection['count']}"
        )
    for warning in summary.get("warnings", []):
        lines.append(f"WARN: {warning}")
    for lane in summary["lanes"]:
        lines.append(
            f"{lane['lane_model']} n={lane['requests']} "
            f"natural={lane['natural_requests']} "
            f"avg_rpm={_format_metric(lane['avg_rpm'])} "
            f"peak_completed_60s={lane['peak_60s']} "
            f"admit_peak_60s={_optional_int(lane['admit_peak_60s'])} "
            f"admission_paired={lane['admission_paired']} "
            f"probes={lane['probe_requests']} "
            f"completed={lane['completed']} capacity={lane['capacity']} "
            f"client_disconnect={lane['client_disconnect']} "
            f"upstream_error={lane['upstream_error']} other={lane['other']}"
        )
        lines.append(
            "  header "
            f"p50={_format_metric(lane['header_completed_p50_ms'], 'ms')} "
            f"p90={_format_metric(lane['header_completed_p90_ms'], 'ms')} "
            "first_byte "
            f"p50={_format_metric(lane['first_byte_p50_ms'], 'ms')} "
            f"p90={_format_metric(lane['first_byte_p90_ms'], 'ms')}"
        )
        attribution = lane["slow_5s_attribution"]
        lines.append(
            "  first_upstream_byte_with_queue "
            f"p50={_format_metric(lane['first_output_p50_ms'], 'ms')} "
            f"p90={_format_metric(lane['first_output_p90_ms'], 'ms')} "
            "first_text_after_admit "
            f"p50={_format_metric(lane['first_text_p50_ms'], 'ms')} "
            f"p90={_format_metric(lane['first_text_p90_ms'], 'ms')} "
            f"reports={lane['first_text_reports']} "
            "first_text_with_queue "
            f"p50={_format_metric(lane['first_text_with_queue_p50_ms'], 'ms')} "
            f"p90={_format_metric(lane['first_text_with_queue_p90_ms'], 'ms')} "
            f"reports={lane['first_text_with_queue_reports']} "
            f"queue p50={_format_metric(lane['queue_ms_p50'], 'ms')} "
            f"p90={_format_metric(lane['queue_ms_p90'], 'ms')} "
            f"decode p50={_format_metric(lane['decode_ms_p50'], 'ms')} "
            f"p90={_format_metric(lane['decode_ms_p90'], 'ms')} "
            f"slow_5s=queue:{attribution['queue']},"
            f"upstream:{attribution['upstream']},decode:{attribution['decode']}"
        )
        lines.append(
            "  stream_duration "
            f"p50={_format_metric(lane['stream_duration_p50_s'], 's')} "
            f"p90={_format_metric(lane['stream_duration_p90_s'], 's')} "
            "total_duration "
            f"p50={_format_metric(lane['total_duration_p50_s'], 's')} "
            f"p90={_format_metric(lane['total_duration_p90_s'], 's')} "
            f"paired={lane['stream_paired_completed']}/{lane['completed']} "
            "sse_bytes_per_s "
            f"p50={_format_metric(lane['sse_bytes_per_s_p50'], 'bps')} "
            f"p90={_format_metric(lane['sse_bytes_per_s_p90'], 'bps')} "
            "output_tokens_per_s "
            f"p50={_format_metric(lane['output_tokens_per_s_p50'])} "
            f"p90={_format_metric(lane['output_tokens_per_s_p90'])} "
            f"reports={lane['output_rate_reports']} "
            f"tiny_sse_completed={lane['tiny_sse_completed']} "
            f"tiny_sse_tool_call_completed={lane['tiny_sse_tool_call_completed']} "
            f"empty_text_completed={lane['empty_text_completed']} "
            f"truncated_text_completed={lane['truncated_text_completed']} "
            f"text_output_completed={lane['text_output_completed']} "
            f"reasoning_only_completed={lane['reasoning_only_completed']} "
            f"tool_call_completed={lane['tool_call_completed']} "
            f"unexplained_output_origins={lane['unexplained_output_origins']} "
            f"non_sse_completed={lane['non_sse_completed']}"
        )
        lines.append(
            "  tokens "
            f"reports={lane['token_reports']} "
            f"cache_reports={lane['cache_reports']} "
            f"in={_optional_int(lane['tokens_input'])} "
            f"cached={_optional_int(lane['tokens_cached'])} "
            f"uncached={_optional_int(lane['tokens_uncached'])} "
            f"out={_optional_int(lane['tokens_output'])} "
            f"cache_hit_ratio={_format_metric(lane['cache_hit_ratio'])} "
            f"accounting={lane['cache_accounting']} "
            "mixed_accounting_models="
            + (
                ",".join(lane["cache_accounting_mixed_models"])
                if lane["cache_accounting_mixed_models"]
                else "none"
            )
        )
        lines.append(
            "  cache_candidates "
            f"reports={lane['cache_candidate_reports']} "
            f"cached={_optional_int(lane['cache_candidate_cached'])} "
            f"uncached={_optional_int(lane['cache_candidate_uncached'])} "
            f"cache_hit_ratio={_format_metric(lane['cache_candidate_hit_ratio'])} "
            f"same_model_reports={lane['cache_same_model_candidate_reports']} "
            f"same_model_hit_ratio={_format_metric(lane['cache_same_model_candidate_hit_ratio'])} "
            f"model_switch_reports={lane['cache_model_switch_candidate_reports']} "
            f"single_model_conv_reports={lane['cache_single_model_conv_candidate_reports']} "
            f"single_model_conv_hit_ratio={_format_metric(lane['cache_single_model_conv_candidate_hit_ratio'])} "
            f"mixed_model_conv_reports={lane['cache_mixed_model_conv_candidate_reports']} "
            f"min_prompt_tokens={_CACHE_CANDIDATE_MIN_TOKENS}"
        )
        if lane["cost_reports"]:
            lines.append(
                "  cost "
                f"reports={lane['cost_reports']} "
                f"usd={lane['cost_usd']:.8f} "
                f"zero_cost_reports={lane['zero_cost_reports']}"
            )
    lines.append(
        "-- coverage: admission journal only; aggregates only; no prompts, "
        "request IDs, client keys, or credentials; sse_bytes_per_s is a "
        "transport proxy, not tokens/s; token sums come from upstream usage "
        "fields only when the provider reported them (cache_reports counts completed "
        "requests with both input and cache counts; providers may report usage_in as total input or "
        "uncached input, and the audit switches to cached+usage_in when "
        "cached_tokens exceeds usage_in; cache_candidates further excludes "
        f"requests whose total prompt is below {_CACHE_CANDIDATE_MIN_TOKENS} "
        "tokens, and the cache review warning evaluates that long-prefix view; "
        "neither ratio proves causal attribution; cost_usd is provider-reported numeric "
        "spend when present, not proof of free capacity; empty_text/truncated_text come from "
        "the additive sse_text_finish allowlist field when deployed; "
        "text_output comes only from explicit --origin canary dumps; natural "
        "reasoning_only_completed and tool_call_completed use admission's "
        "bounded sse_text_finish shape and never retain response bodies; "
        "tool_call_completed includes tool_call, tool_calls, function_call, "
        "and tool_use (an agentic turn that ended on a tool call, not an empty "
        "answer); peak_60s is a half-open "
        "rolling window on completion timestamps; slow_5s counts one request "
        "in each stage that exceeded five seconds (categories can overlap); "
        "admit_peak_60s uses lane_admit when present and a bounded derivation "
        "otherwise; stream_duration starts at downstream headers, which queued "
        "SSE sends before admission; total_duration includes the measured queue "
        "and runs to terminal delivery; first_upstream_byte_with_queue adds "
        "queue wait to the first upstream byte, which can carry metadata or a "
        "keepalive; decode and stream rates cover the time from first "
        "upstream byte to completion of an inspected multi-event SSE response; "
        "first_text_after_admit starts at the upstream attempt and "
        "first_text_with_queue also includes measured admission wait; local_reject "
        "counts lane_reject events separately from upstream_result; "
        "marked breaker-probe counts remain visible but those records are excluded "
        "from natural latency/protocol/cache/cost aggregates --"
    )
    return lines


def _remote_upload_command(source: bytes) -> str:
    """Build one bounded compressed source upload.

    Plain base64 is too large for Windows ``CreateProcess`` arguments. The
    compressed payload stays below the launcher budget and is decoded directly
    into the private remote temp file before the journal reader starts.
    """

    payload = base64.b64encode(zlib.compress(source, level=9)).decode("ascii")
    # The bound is restated here because the staged copy must run with no
    # repository imports; keep the number in step with
    # scripts.launcher_transport.PAYLOAD_ARGV_BUDGET, which the contract test
    # pins so the two paths cannot drift apart.
    if len(payload) > 24000:
        raise ValueError(
            "compressed remote audit payload exceeds the SSH command budget"
        )
    return (
        "printf %s '"
        + payload
        + "' | base64 -d | python3 -c 'import sys,zlib;sys.stdout.buffer.write("
        + 'zlib.decompress(sys.stdin.buffer.read()))\' > "$tmp"'
    )


REMOTE_TRANSFER_HARD_TIMEOUT_SECONDS = 900
_STAGED_PREAMBLE_MARKER = b"from __future__ import annotations\n"
# The staged upload must execute with no repository imports, so this exact
# local-only import block is replaced by an inline adapter. Keep it in sync
# with the module's own import block: staged_remote_source() fails closed when
# the source no longer matches, which is what makes that copy safe to trust.
_STAGED_IMPORT_BLOCK = (
    b"try:\n"
    b"    from scripts import launcher_transport\n"
    b"    from scripts.audit_cli import make_streams_lossy_safe\n"
    b"    from vps_ssh_launcher import config as target_config\n"
    b"except ImportError:\n"
    b"    if __package__:\n"
    b"        raise\n"
    b"    from bootstrap import ensure_repo_imports  # type: ignore[import-not-found]\n"
    b"\n"
    b"    ensure_repo_imports()\n"
    b"    from scripts import launcher_transport  # type: ignore[import-not-found,no-redef]\n"
    b"    from scripts.audit_cli import (  # type: ignore[import-not-found]\n"
    b"        make_streams_lossy_safe,\n"
    b"    )\n"
    b"    from vps_ssh_launcher import config as target_config  # type: ignore[import-not-found,no-redef]\n"
)


def staged_remote_source(script_path: pathlib.Path) -> bytes:
    """Build a one-file audit upload without an editable local checkout."""

    script_path = script_path.resolve()
    audit_source = script_path.read_bytes()
    if (
        audit_source.count(_STAGED_PREAMBLE_MARKER) != 1
        or audit_source.count(_STAGED_IMPORT_BLOCK) != 1
    ):
        raise RuntimeError("remote audit import block is missing or ambiguous")
    preamble = (
        _STAGED_PREAMBLE_MARKER.decode()
        + '__doc__ = "Read-only natural-traffic audit for the CPA admission journal."\n'
    )
    adapter = (
        "def make_streams_lossy_safe() -> None:\n"
        "    sys.stdin.reconfigure(errors='replace')\n"
        "    sys.stdout.reconfigure(errors='replace')\n"
        "    sys.stderr.reconfigure(errors='replace')\n"
    )
    source = preamble.encode("utf-8") + audit_source.replace(
        _STAGED_PREAMBLE_MARKER, b"", 1
    ).replace(_STAGED_IMPORT_BLOCK, adapter.encode("utf-8"), 1)
    if str(script_path.parent) in source.decode("utf-8"):
        raise RuntimeError("staged upload contains a local checkout path")
    compile(source, str(script_path), "exec")
    return source


def staged_remote_bootstrap_check(script_path: pathlib.Path) -> str:
    """Parse the staged upload without importing or executing its main path."""

    source = staged_remote_source(script_path)
    syntax = ast.parse(source, filename=str(script_path))
    imports = [
        node
        for node in ast.walk(syntax)
        if isinstance(node, ast.ImportFrom)
        and node.module in {"bootstrap", "scripts", "scripts.audit_cli"}
    ]
    if imports:
        raise RuntimeError("staged audit depends on a local package import")
    if not any(
        isinstance(node, ast.FunctionDef)
        and node.name == "make_streams_lossy_safe"
        and not node.decorator_list
        for node in syntax.body
    ):
        raise RuntimeError("staged audit stream adapter is missing")
    return "STAGED_BOOTSTRAP_PARSE_OK"


def _analyse_remotely(
    profile: str, hours: float, journal_unit: str = "cpa-admission"
) -> tuple[int, str, str]:
    journal_unit = _journal_unit(journal_unit)
    source = staged_remote_source(pathlib.Path(__file__))
    # The target-config probe used to restate the %APPDATA% layout, so a host
    # that keeps its config elsewhere silently fell back to the default profile
    # resolution. Ask the launcher for the path instead.
    config = target_config.resolve_default_config_path(
        pathlib.Path(__file__).resolve().parents[1]
    )
    with tempfile.TemporaryDirectory() as temporary:
        response_path = pathlib.Path(temporary) / "response.json"
        with response_path.open("w", encoding="utf-8") as response:
            upload = _remote_upload_command(source)
            final = (
                "set -o pipefail; umask 077; "
                "tmp=$(mktemp /tmp/cpa-natural-traffic.XXXXXXXXXX.py) || exit 1; "
                "trap 'rm -f -- \"$tmp\"' EXIT; "
                + upload
                + " && "
                + f"journalctl -u {journal_unit} --since '{hours:g} hours ago' "
                + "-o short-iso-precise --no-pager | "
                + f'python3 "$tmp" --remote --hours {hours:g} --json'
            )
            argv = launcher_transport.launcher_argv(
                repo_root=pathlib.Path(__file__).resolve().parent.parent,
                command=final,
                profile=profile,
                config=config,
                idle_timeout_seconds=REMOTE_TRANSFER_HARD_TIMEOUT_SECONDS,
                hard_timeout_seconds=REMOTE_TRANSFER_HARD_TIMEOUT_SECONDS,
            )
            try:
                completed = subprocess.run(
                    [sys.executable, *argv],
                    stdout=response,
                    # Keep stderr out of the response file: ssh warnings (banner,
                    # "Permanently added") merged into stdout used to make
                    # json.loads fail below even on a successful exit
                    # (cpa_error_dump_forensics.py separates them the same way).
                    stderr=subprocess.PIPE,
                    text=True,
                    check=False,
                    timeout=REMOTE_TRANSFER_HARD_TIMEOUT_SECONDS + 30,
                )
            except subprocess.TimeoutExpired:
                return (
                    2,
                    "",
                    (
                        "remote audit exceeded its local hard timeout "
                        f"({REMOTE_TRANSFER_HARD_TIMEOUT_SECONDS + 30}s)"
                    ),
                )
        return (
            completed.returncode,
            response_path.read_text(encoding="utf-8", errors="replace"),
            completed.stderr or "",
        )


def _origin_files(values: Sequence[str] | None) -> list[tuple[str, pathlib.Path]]:
    """Resolve one explicit response dump per ``lane/model:path`` argument."""

    parsed: list[tuple[str, pathlib.Path]] = []
    for value in values or ():
        label, separator, raw_path = value.partition(":")
        if not separator or "/" not in label or not raw_path:
            raise ValueError(
                "--origin must be lane/model:/absolute/path/to/response.dump"
            )
        parsed.append((label, pathlib.Path(raw_path)))
    return parsed


def origins_from_dumps(
    files: Sequence[tuple[str, pathlib.Path]],
) -> dict[str, tuple[str, ...]]:
    """Return bounded output-origin observations grouped by explicit lane/model."""

    grouped: dict[str, tuple[str, ...]] = {}
    for label, path in files:
        grouped[label] = (
            _merge_origins(
                grouped.get(label),
                _response_origin(_dump_response_section(path.read_bytes())),
            )
            or ()
        )
    return grouped


def _read_lines(paths: Sequence[pathlib.Path]) -> Iterable[str]:
    """Stream saved journal lines lazily; windows span hundreds of MB."""
    for path in paths:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            yield from handle


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--file",
        type=pathlib.Path,
        action="append",
        default=[],
        help="saved journal file; may be repeated; omit to read stdin",
    )
    parser.add_argument(
        "--ssh-profile",
        help="read the live journal through ssh_tool.py and print aggregates",
    )
    parser.add_argument(
        "--journal-unit",
        type=_journal_unit,
        default=None,
        help="remote service unit (defaults to cpa-admission-cn for aliyun, else cpa-admission)",
    )
    parser.add_argument("--hours", type=float, default=24.0)
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--origin",
        action="append",
        default=[],
        metavar="LANE/MODEL:PATH",
        help=(
            "explicit controlled-canary response dump; classifies visible text "
            "without printing or retaining it"
        ),
    )
    parser.add_argument("--remote", action="store_true", help=argparse.SUPPRESS)
    return parser


def _main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    make_streams_lossy_safe()
    if args.hours <= 0:
        parser.error("--hours must be positive")
    if args.ssh_profile and args.origin:
        parser.error(
            "--origin dumps are local-only and are silently ignored by "
            "--ssh-profile; run the canary against --file/stdin instead"
        )
    try:
        origin_files = _origin_files(args.origin)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        origin_sets = origins_from_dumps(origin_files)
    except OSError as exc:
        print(f"origin read error: {exc}", file=sys.stderr)
        return 2
    origins = tuple(
        f"{label}:{state}" for label, states in origin_sets.items() for state in states
    )

    if args.ssh_profile and not args.remote:
        journal_unit = args.journal_unit or (
            "cpa-admission-cn" if args.ssh_profile == "aliyun" else "cpa-admission"
        )
        try:
            returncode, output, remote_stderr = _analyse_remotely(
                args.ssh_profile, args.hours, journal_unit
            )
        except ValueError as exc:
            # The staged payload can exceed the one-argv transport budget. That
            # is a LOCAL input error, and its sibling cpa_status.py already
            # returns 2 for it; letting the ValueError escape exited 1 with a
            # traceback, which reads as "audit found findings".
            print(f"audit transport error: {exc}", file=sys.stderr)
            return 2
        if returncode != 0:
            sys.stderr.write(remote_stderr or output)
            return returncode or 2
        if args.json:
            sys.stdout.write(output)
            return 0
        try:
            print("\n".join(render(json.loads(output))))
        except json.JSONDecodeError as exc:
            print(f"remote audit produced invalid JSON: {exc}", file=sys.stderr)
            sys.stderr.write(remote_stderr)
            return 2
        return 0

    rejections: Counter[tuple[str, str, str]] = Counter()
    try:
        lines = _read_lines(args.file) if args.file and not args.remote else sys.stdin
        records, header_logs = parse_journal(lines, rejections=rejections)
    except OSError as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    summary = summarize(
        records, args.hours, header_logs, origins, rejections=rejections
    )
    if args.json or args.remote:
        print(json.dumps(summary, indent=2, sort_keys=True))
    else:
        print("\n".join(render(summary)))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    return _main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
