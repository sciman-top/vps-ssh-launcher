#!/usr/bin/env python3
"""Periodic, staggered WorkBuddy CN OAuth token keepalive and session-health report.

Keeps ``plugins.configs.workbuddy-provider.token_keepalive`` disabled (avoiding
the plugin's 6x/day full-pool concurrent sweeps and dead-session retries) and
renews active CN accounts whenever their accessToken age reaches
``--max-age-hours`` (default 16h) or accessToken expiry is within ``--lead-days``.

What a refresh can and cannot do: it renews the 28-day accessToken and is the
only server-confirmed liveness probe. A future JWT ``exp`` proves nothing —
upstream periodically revokes CN offline sessions in bulk (12153 "Offline user
session not found" / "invalid_grant: refresh token revoked") regardless of
refresh cadence, host or IP (2026-12-07 fingerprint reconciliation: none of the
revoked sessions had ever been rotated by any CPA instance). A revoked session
is recoverable only by the account owner re-logging in, so every run also emits
``WORKBUDDY_SESSION_HEALTH`` to make the pending re-login visible instead of
letting the pool shrink silently behind unexpired tokens.

Safety invariants:
- Read-only by default (dry-run); ``--apply`` is required for network calls.
- Serializes on the fleet lock ``/run/vps-ssh-launcher-maintenance.lock``
  (bounded wait, exits 75 when busy).
- Loopback-only management endpoint; reads ``/root/.cpa-management-key`` (0600,
  non-symlink) into memory without logging secrets, tokens, nicknames, or UIDs.
- Single-shot per due account with jittered inter-account delay, pre-refresh
  on-disk change check (skips if rotated during wait), post-refresh fingerprint
  verification, immediate batch abort on 429/rate-limit, and zero automatic
  retries (fail-closed on error or 12153 session-dead).
- Refreshes go through the v8 scoped plugin route
  ``POST /v8/management/plugin-routes/workbuddy-provider/plugins/workbuddy-provider/keepalive``
  pinned by the ``X-CPA-Plugin-Generation`` header fetched per run from
  ``GET /v8/management/plugins`` (upstream announced the legacy
  ``/v0/management`` surface for retirement; a missing or zero
  ``runtime_generation`` fails the whole run loudly instead of falling back).
"""

from __future__ import annotations

import argparse
import base64
import datetime
import hashlib
import json
import os
import re
import secrets
import stat
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

DEFAULT_AUTH_DIR = "/opt/cliproxyapi/auth"
DEFAULT_MANAGEMENT_KEY_FILE = "/root/.cpa-management-key"
DEFAULT_MANAGEMENT_URL = "http://127.0.0.1:8317"
DEFAULT_LOCK_FILE = "/run/vps-ssh-launcher-maintenance.lock"
DEFAULT_LEAD_DAYS = 7
DEFAULT_MAX_AGE_HOURS = 16
DEFAULT_MAX_PER_RUN = 20
DEFAULT_DELAY_SECONDS = 10.0
DEFAULT_DELAY_JITTER_SECONDS = 20.0
DEFAULT_JITTER_SECONDS = 900
DEFAULT_LOCK_WAIT_SECONDS = 60.0

PLUGIN_ID = "workbuddy-provider"
V8_PLUGINS_PATH = "/v8/management/plugins"
# The plugin registers its management routes with FULL /v0/management paths
# (…/plugins/workbuddy-provider/keepalive), and the host's scoped dispatcher
# keys them as managementBasePath + subpath — so the scoped subpath must
# repeat the plugin's own segment (verified live 2026-12-25; the naive
# /v8/management/plugin-routes/<id>/keepalive 404s with plugin_route_not_found).
V8_PLUGIN_KEEPALIVE_PATH = (
    f"/v8/management/plugin-routes/{PLUGIN_ID}/plugins/{PLUGIN_ID}/keepalive"
)
DEFAULT_TIMEOUT_SECONDS = 30.0
EXIT_LOCK_BUSY = 75

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_DEAD_SESSION_MARKERS = ("session dead", "12153")
_RATE_LIMIT_MARKERS = (
    "429",
    "too many requests",
    "rate limit",
    "rate-limited",
    "rate_limit",
)
_JWT_PATTERN = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
_BEARER_PATTERN = re.compile(r"(?i)bearer\s+\S+")


@dataclass(frozen=True)
class AccountAssessment:
    filename: str
    short_id: str
    decision: str  # due | skip
    reason: str
    access_exp: float | None = None
    refresh_exp: float | None = None
    remaining_seconds: int | None = None
    access_iat: float | None = None
    age_seconds: int | None = None
    probe_failed: bool = False
    sid_prefix: str = "na"
    at_fp: str = "na"
    rt_fp: str = "na"


# Reasons whose credential cannot serve or renew and only a re-login fixes.
_RELOGIN_REASONS = frozenset({"session_dead_marked", "refresh_token_expired"})
# Reasons whose file is structurally unusable (no token / no expiry to schedule).
_UNUSABLE_REASONS = frozenset(
    {
        "invalid_json",
        "non_workbuddy_cn_file",
        "missing_auth_section",
        "missing_refresh_token",
        "unknown_access_expiry",
    }
)


def _utc_iso(ts: float | None) -> str:
    if ts is None:
        return "unknown"
    return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _parse_timestamp(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if value <= 0:
            return None
        return float(value) / 1000.0 if value > 1e12 else float(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.isdigit():
            return _parse_timestamp(int(text))
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.datetime.fromisoformat(text)
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.timestamp()
    return None


def _decode_jwt_claims(token: Any) -> dict[str, Any] | None:
    """Decode only unverified JWT claims dict; never return raw token."""
    if not isinstance(token, str) or token.count(".") < 2:
        return None
    payload_segment = token.split(".")[1]
    if not payload_segment:
        return None
    padded = payload_segment + "=" * ((4 - len(payload_segment) % 4) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        claims = json.loads(decoded.decode("utf-8"))
    except Exception:
        return None
    return claims if isinstance(claims, dict) else None


def jwt_exp_timestamp(token: Any) -> float | None:
    """Decode only the unverified JWT ``exp`` numeric claim; never return claims."""
    claims = _decode_jwt_claims(token)
    if claims is None:
        return None
    return _parse_timestamp(claims.get("exp"))


def jwt_iat_timestamp(token: Any) -> float | None:
    """Decode only the unverified JWT ``iat`` numeric claim.

    Never falls back to ``auth_time``: ``auth_time`` records initial login and
    does not advance on token refresh, so using it as refresh age would cause
    every scheduled run to force-refresh once ``auth_time`` exceeds max age.
    """
    claims = _decode_jwt_claims(token)
    if claims is None:
        return None
    return _parse_timestamp(claims.get("iat"))


def _token_fingerprint(token: Any) -> str:
    """Return a non-secret 12-char correlation fingerprint (JWT jti or sha256)."""
    claims = _decode_jwt_claims(token)
    if claims is not None:
        jti = claims.get("jti")
        if isinstance(jti, str) and jti.strip():
            return jti.strip()[:12]
    if isinstance(token, str) and token.strip():
        digest = hashlib.sha256(token.strip().encode("utf-8")).hexdigest()
        return f"h{digest[:11]}"
    return "na"


def _session_id_prefix(token: Any) -> str:
    """Return an 8-char redacted Keycloak session ID prefix from JWT ``sid``."""
    claims = _decode_jwt_claims(token)
    if claims is None:
        return "na"
    sid = claims.get("sid")
    if isinstance(sid, str) and sid.strip():
        return sid.strip()[:8]
    return "na"


def _redact_detail(detail: Any, limit: int = 96) -> str:
    """Sanitize plugin detail text for logs without leaking JWTs or Bearer creds."""
    if not isinstance(detail, str):
        return ""
    text = _JWT_PATTERN.sub("<jwt>", detail)
    text = _BEARER_PATTERN.sub("Bearer <redacted>", text)
    text = " ".join(text.split())
    text = "".join(ch for ch in text if 32 <= ord(ch) <= 126)
    if len(text) > limit:
        return text[: limit - 3] + "..."
    return text


def _is_rate_limited(http_code: int, row_status: str, detail: str) -> bool:
    """Detect upstream 429/rate-limit signals so the batch aborts fail-closed."""
    if http_code == 429:
        return True
    lowered_status = row_status.strip().lower()
    if lowered_status in {"rate-limited", "rate_limited", "throttled"}:
        return True
    lowered_detail = detail.lower()
    return any(marker in lowered_detail for marker in _RATE_LIMIT_MARKERS)


def assess_auth_file(
    path: Path,
    now_ts: float,
    lead_seconds: int,
    max_age_seconds: int = DEFAULT_MAX_AGE_HOURS * 3600,
) -> AccountAssessment:
    """Classify one ``workbuddy-*.json`` file without leaking secret material."""
    name = path.name
    short_id = name[:18]
    if not (name.startswith("workbuddy-") and name.endswith(".json")):
        return AccountAssessment(name, short_id, "skip", "non_workbuddy_cn_file")
    try:
        raw = path.read_text(encoding="utf-8")
        doc = json.loads(raw)
    except Exception:
        return AccountAssessment(name, short_id, "skip", "invalid_json")
    if not isinstance(doc, dict):
        return AccountAssessment(name, short_id, "skip", "invalid_json")
    # Top-level flag written by the plugin's scheduled active ping: the account
    # is latched out of scheduling until a later ping succeeds.
    probe_failed = doc.get("test_failed") is True
    auth = doc.get("auth")
    refresh_token = (
        auth.get("refreshToken") or auth.get("refresh_token")
        if isinstance(auth, dict)
        else None
    )
    access_token = (
        auth.get("accessToken") or auth.get("access_token")
        if isinstance(auth, dict)
        else None
    )
    sid_prefix = _session_id_prefix(refresh_token)
    if sid_prefix == "na":
        sid_prefix = _session_id_prefix(access_token)
    rt_fp = _token_fingerprint(refresh_token)
    at_fp = _token_fingerprint(access_token)

    if doc.get("disabled") is True:
        return AccountAssessment(
            name,
            short_id,
            "skip",
            "disabled",
            sid_prefix=sid_prefix,
            at_fp=at_fp,
            rt_fp=rt_fp,
        )
    note = str(doc.get("note") or "").lower()
    if any(marker in note for marker in _DEAD_SESSION_MARKERS):
        return AccountAssessment(
            name,
            short_id,
            "skip",
            "session_dead_marked",
            probe_failed=probe_failed,
            sid_prefix=sid_prefix,
            at_fp=at_fp,
            rt_fp=rt_fp,
        )

    if not isinstance(auth, dict):
        return AccountAssessment(name, short_id, "skip", "missing_auth_section")

    if not isinstance(refresh_token, str) or not refresh_token.strip():
        return AccountAssessment(
            name,
            short_id,
            "skip",
            "missing_refresh_token",
            sid_prefix=sid_prefix,
            at_fp=at_fp,
        )

    refresh_exp = jwt_exp_timestamp(refresh_token)
    if refresh_exp is not None and refresh_exp <= now_ts:
        return AccountAssessment(
            name,
            short_id,
            "skip",
            "refresh_token_expired",
            refresh_exp=refresh_exp,
            sid_prefix=sid_prefix,
            at_fp=at_fp,
            rt_fp=rt_fp,
        )

    access_exp = jwt_exp_timestamp(access_token)
    if access_exp is None:
        access_exp = _parse_timestamp(auth.get("expiresAt") or auth.get("expires_at"))
    if access_exp is None:
        return AccountAssessment(
            name,
            short_id,
            "skip",
            "unknown_access_expiry",
            refresh_exp=refresh_exp,
            sid_prefix=sid_prefix,
            at_fp=at_fp,
            rt_fp=rt_fp,
        )

    access_iat = jwt_iat_timestamp(access_token)
    if access_iat is None:
        access_iat = jwt_iat_timestamp(refresh_token)
    if access_iat is None:
        try:
            access_iat = path.stat().st_mtime
        except OSError:
            access_iat = None
    age_seconds = max(0, int(now_ts - access_iat)) if access_iat is not None else None
    remaining = int(access_exp - now_ts)
    if remaining <= 0:
        reason = "expired_access_token"
    elif remaining <= lead_seconds:
        reason = "within_lead_window"
    elif (
        max_age_seconds > 0
        and age_seconds is not None
        and age_seconds >= max_age_seconds
    ):
        reason = "max_age_exceeded"
    else:
        return AccountAssessment(
            name,
            short_id,
            "skip",
            "fresh",
            access_exp=access_exp,
            refresh_exp=refresh_exp,
            remaining_seconds=remaining,
            access_iat=access_iat,
            age_seconds=age_seconds,
            probe_failed=probe_failed,
            sid_prefix=sid_prefix,
            at_fp=at_fp,
            rt_fp=rt_fp,
        )

    return AccountAssessment(
        name,
        short_id,
        "due",
        reason,
        access_exp=access_exp,
        refresh_exp=refresh_exp,
        remaining_seconds=remaining,
        access_iat=access_iat,
        age_seconds=age_seconds,
        probe_failed=probe_failed,
        sid_prefix=sid_prefix,
        at_fp=at_fp,
        rt_fp=rt_fp,
    )


def summarize_session_health(
    assessments: list[AccountAssessment],
) -> dict[str, Any]:
    """Bucket accounts by server-confirmed session state.

    ``assumed_alive`` deliberately avoids the word "alive": it only means no
    server-side rejection has been observed yet, because a JWT ``exp`` in the
    future is not evidence that the offline session still exists.
    """
    buckets: dict[str, list[str]] = {
        "assumed_alive": [],
        "probe_failed": [],
        "needs_relogin": [],
        "disabled": [],
        "unusable": [],
    }
    for item in assessments:
        if item.reason == "disabled":
            buckets["disabled"].append(item.short_id)
        elif item.reason in _RELOGIN_REASONS:
            buckets["needs_relogin"].append(item.short_id)
        elif item.reason in _UNUSABLE_REASONS:
            buckets["unusable"].append(item.short_id)
        elif item.probe_failed:
            buckets["probe_failed"].append(item.short_id)
        else:
            buckets["assumed_alive"].append(item.short_id)
    return {
        "total": len(assessments),
        **{key: len(ids) for key, ids in buckets.items()},
        "relogin_ids": buckets["needs_relogin"],
        "probe_failed_ids": buckets["probe_failed"],
    }


def format_session_health(summary: dict[str, Any]) -> str:
    """Render one machine-readable health line; ids are file-name prefixes only."""

    def _ids(key: str) -> str:
        return ",".join(summary[key]) if summary[key] else "-"

    return (
        f"WORKBUDDY_SESSION_HEALTH total={summary['total']} "
        f"assumed_alive={summary['assumed_alive']} "
        f"probe_failed={summary['probe_failed']} "
        f"needs_relogin={summary['needs_relogin']} "
        f"disabled={summary['disabled']} "
        f"unusable={summary['unusable']} "
        f"relogin_ids={_ids('relogin_ids')} "
        f"probe_failed_ids={_ids('probe_failed_ids')}"
    )


def scan_workbuddy_auths(
    auth_dir: Path,
    now_ts: float,
    lead_days: int,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
) -> list[AccountAssessment]:
    """Scan CN WorkBuddy auth files and return deterministic assessments."""
    lead_seconds = max(0, lead_days) * 86400
    max_age_seconds = max(0, int(max_age_hours * 3600))
    assessments = [
        assess_auth_file(path, now_ts, lead_seconds, max_age_seconds)
        for path in sorted(auth_dir.glob("workbuddy-*.json"))
        if path.is_file() and not path.is_symlink()
    ]
    return assessments


def select_due_accounts(
    assessments: list[AccountAssessment],
    max_per_run: int,
) -> tuple[list[AccountAssessment], list[AccountAssessment]]:
    """Order due accounts by urgency (expired -> near-expiry -> oldest) and cap."""

    def _sort_key(item: AccountAssessment) -> tuple[int, int, int, str]:
        if item.reason == "expired_access_token":
            tier = 0
        elif item.reason == "within_lead_window":
            tier = 1
        else:
            tier = 2
        rem = item.remaining_seconds if item.remaining_seconds is not None else 0
        neg_age = -(item.age_seconds if item.age_seconds is not None else 0)
        return (tier, rem, neg_age, item.filename)

    due = sorted(
        (item for item in assessments if item.decision == "due"),
        key=_sort_key,
    )
    cap = max(1, max_per_run)
    return due[:cap], due[cap:]


def validate_loopback_url(url: str) -> str:
    parsed = urlsplit(url.strip())
    if parsed.scheme != "http" or parsed.hostname not in _LOOPBACK_HOSTS:
        raise ValueError(
            "management URL must be loopback http://127.0.0.1|::1|localhost"
        )
    return url.strip().rstrip("/")


def read_management_key(path: Path) -> str:
    """Read a root-only 0600 non-symlink management key file."""
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise ValueError("management key path must be a regular non-symlink file")
    if os.name != "nt" and (stat.S_IMODE(info.st_mode) & 0o077) != 0:
        raise ValueError("management key file must not be group/world readable")
    key = path.read_text(encoding="utf-8").strip()
    if not key:
        raise ValueError("management key file is empty")
    return key


def _loopback_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def default_mgmt_request(
    base_url: str,
    key: str,
    method: str,
    path: str,
    body: dict[str, Any] | None,
    timeout: float,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    validated = validate_loopback_url(base_url)
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    request_headers = {
        "Authorization": f"Bearer {key}",
        "X-Management-Key": key,
    }
    if headers:
        request_headers.update(headers)
    if payload is not None:
        request_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        validated + path,
        data=payload,
        headers=request_headers,
        method=method,
    )
    try:
        with _loopback_opener().open(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(text) if text.strip() else {}
    except urllib.error.HTTPError as exc:
        raw_body = b""
        try:
            raw_body = exc.read(4096) or b""
        except OSError:
            raw_body = b""
        text = raw_body.decode("utf-8", errors="replace").strip()
        if text:
            try:
                parsed = json.loads(text)
            except ValueError:
                return exc.code, {"http_error": exc.code, "error": text[:512]}
            if isinstance(parsed, dict):
                return exc.code, {"http_error": exc.code, **parsed}
            return exc.code, {"http_error": exc.code, "body": parsed}
        return exc.code, {"http_error": exc.code}


class KeepalivePluginLookupError(RuntimeError):
    """The v8 plugin surface did not yield a usable runtime generation."""


def fetch_plugin_generation(
    mgmt_request: Callable[..., tuple[int, Any]],
    validated_url: str,
    key: str,
    timeout_seconds: float,
    plugin_id: str = PLUGIN_ID,
) -> tuple[int, str | None]:
    """Read the plugin's runtime generation (and artifact sha) for route pinning.

    Fail-closed: any missing piece raises instead of degrading to the legacy
    /v0/management surface, so a route-shape change upstream breaks this run
    loudly rather than silently keeping the deprecated path alive.
    """
    status, body = mgmt_request(
        validated_url, key, "GET", V8_PLUGINS_PATH, None, timeout_seconds
    )
    if status != 200 or not isinstance(body, dict):
        raise KeepalivePluginLookupError(f"plugins_list http={status}")
    plugins = body.get("plugins")
    if not isinstance(plugins, list):
        raise KeepalivePluginLookupError("plugins_array_missing")
    for entry in plugins:
        if not isinstance(entry, dict) or entry.get("id") != plugin_id:
            continue
        if entry.get("effective_enabled") is False:
            raise KeepalivePluginLookupError("plugin_not_effectively_enabled")
        generation = entry.get("runtime_generation")
        if not isinstance(generation, int) or generation <= 0:
            raise KeepalivePluginLookupError("runtime_generation_missing")
        sha = entry.get("artifact_sha256")
        sha_hex = str(sha).strip().lower() if isinstance(sha, str) else ""
        if len(sha_hex) != 64 or any(c not in "0123456789abcdef" for c in sha_hex):
            sha_hex = ""
        return int(generation), sha_hex or None
    raise KeepalivePluginLookupError("plugin_entry_missing")


def _acquire_fleet_lock(
    lock_path: Path,
    wait_seconds: float = DEFAULT_LOCK_WAIT_SECONDS,
    poll_interval: float = 5.0,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Any:
    if os.name == "nt":
        return None
    import fcntl

    fcntl_mod: Any = fcntl
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_CLOEXEC", 0)
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(str(lock_path), flags, 0o600)
    deadline = time.monotonic() + max(0.0, wait_seconds)
    try:
        while True:
            try:
                fcntl_mod.flock(fd, fcntl_mod.LOCK_EX | fcntl_mod.LOCK_NB)
                return (fd, fcntl_mod)
            except BlockingIOError:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    os.close(fd)
                    return False
                sleep_fn(min(max(0.1, poll_interval), remaining))
    except Exception:
        os.close(fd)
        raise


def _release_fleet_lock(lock_handle: Any) -> None:
    if not lock_handle or not isinstance(lock_handle, tuple):
        return
    fd, fcntl = lock_handle
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def run_keepalive(
    *,
    auth_dir: Path,
    management_key_file: Path,
    management_url: str,
    lead_days: int,
    max_per_run: int,
    delay_seconds: float,
    timeout_seconds: float,
    apply: bool,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
    delay_jitter_seconds: float = 0.0,
    now_ts: float | None = None,
    mgmt_request: Callable[..., tuple[int, Any]] = default_mgmt_request,
    sleep_fn: Callable[[float], None] = time.sleep,
    randbelow: Callable[[int], int] = secrets.randbelow,
    emit: Callable[[str], None] = print,
) -> int:
    current_ts = time.time() if now_ts is None else now_ts
    mode = "apply" if apply else "dry-run"
    lead_seconds = max(0, lead_days) * 86400
    max_age_seconds = max(0, int(max_age_hours * 3600))
    assessments = scan_workbuddy_auths(
        auth_dir, current_ts, lead_days, max_age_hours=max_age_hours
    )
    selected, deferred = select_due_accounts(assessments, max_per_run)

    emit(
        f"WORKBUDDY_KEEPALIVE_SCAN ts={_utc_iso(current_ts)} mode={mode} "
        f"scanned={len(assessments)} due={len(selected) + len(deferred)} "
        f"selected={len(selected)} deferred={len(deferred)} "
        f"lead_days={lead_days} max_age_hours={max_age_hours:g}"
    )
    for item in assessments:
        rem_days = (
            f"{item.remaining_seconds / 86400.0:.1f}d"
            if item.remaining_seconds is not None
            else "na"
        )
        age_hours = (
            f"{item.age_seconds / 3600.0:.1f}h"
            if item.age_seconds is not None
            else "na"
        )
        emit(
            f"ACCOUNT id={item.short_id} decision={item.decision} "
            f"reason={item.reason} age={age_hours} remaining={rem_days} "
            f"sid={item.sid_prefix} rt={item.rt_fp} at={item.at_fp} "
            f"access_exp={_utc_iso(item.access_exp)} "
            f"refresh_exp={_utc_iso(item.refresh_exp)}"
        )

    def _emit_health(items: list[AccountAssessment]) -> None:
        # Exactly one health line per run, immediately before the summary line,
        # so log consumers can always take the last occurrence.
        emit(format_session_health(summarize_session_health(items)))

    if not selected:
        _emit_health(assessments)
        emit("WORKBUDDY_KEEPALIVE_RESULT status=noop refreshed=0 failed=0")
        return 0
    if not apply:
        _emit_health(assessments)
        emit(
            f"WORKBUDDY_KEEPALIVE_RESULT status=dry_run_due due={len(selected)} "
            f"deferred={len(deferred)}"
        )
        return 0

    validated_url = validate_loopback_url(management_url)
    key = read_management_key(management_key_file)
    list_status, list_body = mgmt_request(
        validated_url, key, "GET", "/v8/management/credentials", None, timeout_seconds
    )
    if list_status != 200 or not isinstance(list_body, (dict, list)):
        _emit_health(assessments)
        emit(f"WORKBUDDY_KEEPALIVE_ERROR stage=auth_files http={list_status}")
        return 1

    entries = (
        list_body.get("files") or list_body.get("auth_files") or []
        if isinstance(list_body, dict)
        else list_body
    )
    index_by_name: dict[str, str] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        fname = str(entry.get("name") or entry.get("id") or "")
        auth_idx = str(entry.get("auth_index") or "").strip()
        if fname and auth_idx:
            index_by_name[fname] = auth_idx

    try:
        plugin_generation, plugin_sha256 = fetch_plugin_generation(
            mgmt_request, validated_url, key, timeout_seconds
        )
    except KeepalivePluginLookupError as exc:
        _emit_health(assessments)
        emit(f"WORKBUDDY_KEEPALIVE_ERROR stage=plugin_generation reason={exc}")
        return 1

    refreshed = 0
    failed = 0
    skipped_changed = 0
    aborted = 0
    rate_limited = False
    for idx, item in enumerate(selected):
        if idx > 0 and (delay_seconds > 0 or delay_jitter_seconds > 0):
            extra = (
                randbelow(int(delay_jitter_seconds * 1000) + 1) / 1000.0
                if delay_jitter_seconds > 0
                else 0.0
            )
            step_delay = max(0.0, delay_seconds) + extra
            if step_delay > 0:
                sleep_fn(step_delay)

        # Re-read the auth file immediately before sending refresh: if the host
        # or an operator already rotated/disabled/marked-dead this credential
        # while we waited, never replay an older refresh token.
        live_ts = time.time() if now_ts is None else now_ts
        live = assess_auth_file(
            auth_dir / item.filename, live_ts, lead_seconds, max_age_seconds
        )
        if live.decision != "due" or live.rt_fp != item.rt_fp:
            skipped_changed += 1
            emit(
                f"REFRESH id={item.short_id} status=skipped reason=changed_since_scan "
                f"live_reason={live.reason} sid={live.sid_prefix} "
                f"rt_before={item.rt_fp} rt_live={live.rt_fp}"
            )
            continue

        auth_index = index_by_name.get(item.filename)
        if not auth_index:
            failed += 1
            emit(
                f"REFRESH id={item.short_id} status=failed reason=missing_auth_index "
                f"sid={item.sid_prefix} rt={item.rt_fp}"
            )
            continue
        pin_headers = {"X-CPA-Plugin-Generation": str(plugin_generation)}
        if plugin_sha256:
            pin_headers["X-CPA-Plugin-SHA256"] = plugin_sha256
        code, resp = mgmt_request(
            validated_url,
            key,
            "POST",
            V8_PLUGIN_KEEPALIVE_PATH,
            {"auth_index": auth_index},
            timeout_seconds,
            headers=pin_headers,
        )
        row_status = "unknown"
        row_detail = ""
        if code == 200 and isinstance(resp, dict):
            rows = resp.get("results")
            if isinstance(rows, list) and rows and isinstance(rows[0], dict):
                row_status = str(rows[0].get("status") or "unknown")
                row_detail = _redact_detail(rows[0].get("detail"))
            elif "error" in resp:
                row_detail = _redact_detail(resp.get("error"))
        elif isinstance(resp, dict):
            raw_detail = resp.get("detail") or resp.get("error") or resp.get("message")
            if raw_detail is not None:
                row_detail = _redact_detail(raw_detail)

        if code == 200 and row_status == "refreshed":
            refreshed += 1
            after = assess_auth_file(
                auth_dir / item.filename, live_ts, lead_seconds, max_age_seconds
            )
            rt_rotated = (
                "yes" if (after.rt_fp != "na" and after.rt_fp != item.rt_fp) else "no"
            )
            at_rotated = (
                "yes" if (after.at_fp != "na" and after.at_fp != item.at_fp) else "no"
            )
            emit(
                f"REFRESH id={item.short_id} http={code} status=refreshed "
                f"sid={item.sid_prefix} rt_before={item.rt_fp} rt_after={after.rt_fp} "
                f"rt_rotated={rt_rotated} at_rotated={at_rotated}"
            )
        elif _is_rate_limited(code, row_status, row_detail):
            failed += 1
            rate_limited = True
            aborted = len(selected) - idx - 1
            detail_part = f" detail={row_detail}" if row_detail else ""
            emit(
                f"REFRESH id={item.short_id} http={code} status=rate_limited_abort "
                f"sid={item.sid_prefix} rt={item.rt_fp} aborted={aborted} "
                f"retry=none{detail_part}"
            )
            break
        else:
            failed += 1
            detail_part = f" detail={row_detail}" if row_detail else ""
            emit(
                f"REFRESH id={item.short_id} http={code} status={row_status} "
                f"sid={item.sid_prefix} rt={item.rt_fp} retry=none{detail_part}"
            )

    if rate_limited:
        overall = "rate_limited_abort"
    elif failed == 0:
        overall = "ok"
    else:
        overall = "partial_or_failed"
    # A session-dead answer or concurrent rotation changes disk state, so rescan
    # when any account failed or was skipped due to mid-run change.
    final_assessments = assessments
    if failed or skipped_changed:
        final_assessments = scan_workbuddy_auths(
            auth_dir, current_ts, lead_days, max_age_hours=max_age_hours
        )
    _emit_health(final_assessments)
    emit(
        f"WORKBUDDY_KEEPALIVE_RESULT status={overall} "
        f"refreshed={refreshed} failed={failed} deferred={len(deferred) + aborted} "
        f"skipped={skipped_changed}"
    )
    return 0 if failed == 0 else 1


def compute_prelock_jitter(
    auth_dir: Path,
    *,
    lead_days: int,
    max_per_run: int,
    jitter_seconds: int,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
    now_ts: float | None = None,
    randbelow: Callable[[int], int] = secrets.randbelow,
) -> int:
    """Choose a pre-lock jitter delay only when at least one account is due."""
    if jitter_seconds <= 0:
        return 0
    current_ts = time.time() if now_ts is None else now_ts
    assessments = scan_workbuddy_auths(
        auth_dir, current_ts, lead_days, max_age_hours=max_age_hours
    )
    selected, _ = select_due_accounts(assessments, max_per_run)
    if not selected:
        return 0
    return randbelow(jitter_seconds + 1)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Periodic, staggered WorkBuddy CN OAuth token keepalive."
    )
    parser.add_argument("--auth-dir", default=DEFAULT_AUTH_DIR)
    parser.add_argument("--management-key-file", default=DEFAULT_MANAGEMENT_KEY_FILE)
    parser.add_argument("--management-url", default=DEFAULT_MANAGEMENT_URL)
    parser.add_argument("--lock-file", default=DEFAULT_LOCK_FILE)
    parser.add_argument("--lead-days", type=int, default=DEFAULT_LEAD_DAYS)
    parser.add_argument("--max-age-hours", type=float, default=DEFAULT_MAX_AGE_HOURS)
    parser.add_argument("--max-per-run", type=int, default=DEFAULT_MAX_PER_RUN)
    parser.add_argument("--delay-seconds", type=float, default=DEFAULT_DELAY_SECONDS)
    parser.add_argument(
        "--delay-jitter-seconds",
        type=float,
        default=DEFAULT_DELAY_JITTER_SECONDS,
    )
    parser.add_argument("--jitter-seconds", type=int, default=DEFAULT_JITTER_SECONDS)
    parser.add_argument(
        "--lock-wait-seconds",
        type=float,
        default=DEFAULT_LOCK_WAIT_SECONDS,
    )
    parser.add_argument(
        "--timeout-seconds", type=float, default=DEFAULT_TIMEOUT_SECONDS
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Execute single-shot refresh calls via loopback management API.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    auth_dir = Path(args.auth_dir)
    if args.apply and args.jitter_seconds > 0:
        jitter = compute_prelock_jitter(
            auth_dir,
            lead_days=args.lead_days,
            max_per_run=args.max_per_run,
            jitter_seconds=args.jitter_seconds,
            max_age_hours=args.max_age_hours,
        )
        if jitter > 0:
            print(f"WORKBUDDY_KEEPALIVE_JITTER seconds={jitter}", flush=True)
            time.sleep(jitter)
    lock_handle: Any = None
    if args.apply:
        lock_handle = _acquire_fleet_lock(
            Path(args.lock_file), wait_seconds=args.lock_wait_seconds
        )
        if lock_handle is False:
            print("WORKBUDDY_KEEPALIVE_LOCK_BUSY")
            return EXIT_LOCK_BUSY
    try:
        return run_keepalive(
            auth_dir=auth_dir,
            management_key_file=Path(args.management_key_file),
            management_url=args.management_url,
            lead_days=args.lead_days,
            max_age_hours=args.max_age_hours,
            max_per_run=args.max_per_run,
            delay_seconds=args.delay_seconds,
            delay_jitter_seconds=args.delay_jitter_seconds,
            timeout_seconds=args.timeout_seconds,
            apply=args.apply,
        )
    except Exception as exc:
        print(f"WORKBUDDY_KEEPALIVE_ERROR class={type(exc).__name__}")
        return 1
    finally:
        _release_fleet_lock(lock_handle)


if __name__ == "__main__":
    raise SystemExit(main())
