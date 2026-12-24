#!/usr/bin/env python3
"""One-shot controlled acceptance probe through the CPA admission front door.

Every fork swap, catalog transaction, and lane recovery ends with the same
manual step: fire exactly one generation request at the host's admission
endpoint (``127.0.0.1:8318``), expect a status code, and read the admission
journal for the ``lane_admit``/``lane_reject`` telemetry. Doing that by hand
cost minutes per swap (2026-12-15: ~3.7 min assembling the payload) and once
leaked an access key into probe output (2026-12-16). This script is the
versioned replacement:

- the access key is read on the remote host from that host's ``config.yaml``
  (``access.api-keys[0]``) and never leaves the host or appears in output;
- exactly one HTTP request is sent -- no retry, no follow-up, mirroring the
  "一发不重试" discipline -- and 408/429/5xx are reported, not chased;
- the response body is only matched, never printed, unless ``--show-body``
  truncates it to 200 characters for the evidence record;
- the verdict maps to the exit code (0 = match, 3 = mismatch, 4 = transport
  or payload failure) so callers can assert it.
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import shlex
from typing import Any, Callable, cast

try:
    from scripts import cpa_fork_transfer
except ImportError:
    if __package__:
        raise
    from bootstrap import ensure_repo_imports  # type: ignore[import-not-found]

    ensure_repo_imports()
    from scripts import cpa_fork_transfer  # type: ignore[import-not-found,no-redef]

_PROFILE_CONFIG_PATHS = {
    "bwg": "/opt/cliproxyapi/config.yaml",
    "aliyun": "/opt/cliproxyapi-cn/config.yaml",
}
_PROFILE_JOURNAL_UNITS = {
    "bwg": "cpa-admission",
    "aliyun": "cpa-admission-cn",
}
_CONFIG_PATH_RE = re.compile(r"^/opt/cliproxyapi(?:-cn)?/config\.yaml$")
_ENDPOINT_RE = re.compile(r"^https?://(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?$")
_JOURNAL_UNIT_RE = re.compile(r"^[A-Za-z0-9._@-]+$")

# Executed on the remote host via base64 stdin. sys.argv carries the caller's
# validated arguments; the key exists only inside this process and only in the
# Authorization header. Everything printed is sanitized.
_REMOTE_PAYLOAD = r"""
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

import yaml

(
    config_path, endpoint, model, prompt, max_tokens, expect_status,
    expect_body, show_body, timeout, journal_unit,
) = sys.argv[1:11]
interval = float(sys.argv[11]) if len(sys.argv) > 11 else 0.0
models = [model] + list(sys.argv[12:])

def emit(result: dict) -> None:
    print("PROBE_RESULT " + json.dumps(result, ensure_ascii=False))

with open(config_path, encoding="utf-8") as handle:
    cfg = yaml.safe_load(handle)
keys = ((cfg.get("access") or {}).get("api-keys") or [])
if not keys:
    for target_model in models:
        emit({"model": target_model, "error": "NO_ACCESS_KEY"})
    raise SystemExit(0)

# Loopback direct, bypassing any ambient proxy environment; exactly one send
# per target model (never retries).
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

for index, target_model in enumerate(models):
    if index > 0 and interval > 0:
        time.sleep(interval)
    body = json.dumps(
        {
            "model": target_model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": int(max_tokens),
            "stream": False,
        }
    ).encode("utf-8")
    # urllib's default `Python-urllib/x.y` User-Agent is forwarded verbatim by CPA
    # to openai-compatibility providers, and admission only filters User-Agent on
    # lane-bearing requests, so a lane-less relay model would receive it. Name the
    # proxy's own default explicitly, the value cpa-health.py already sends.
    request = urllib.request.Request(
        endpoint.rstrip("/") + "/v1/chat/completions",
        data=body,
        headers={
            "Authorization": "Bearer " + keys[0],
            "Content-Type": "application/json",
            "User-Agent": "cli-proxy-openai-compat",
        },
        method="POST",
    )
    started = time.time()
    status = None
    parsed = {}
    error = ""
    try:
        with opener.open(request, timeout=int(timeout)) as response:
            status = int(response.status)
            parsed = json.loads(response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        try:
            parsed = json.loads(exc.read().decode("utf-8", "replace"))
        except Exception:
            parsed = {}
    except Exception as exc:  # transport-level failure, no upstream status
        error = type(exc).__name__ + ": " + str(exc)
    elapsed_ms = int((time.time() - started) * 1000)

    finish_reason = ""
    content = ""
    if parsed.get("choices"):
        choice = parsed["choices"][0] or {}
        finish_reason = choice.get("finish_reason") or ""
        message = choice.get("message") or {}
        content = message.get("content") or ""
        if isinstance(content, list):
            content = " ".join(
                part.get("text", "") for part in content if isinstance(part, dict)
            )

    # Admission telemetry: one journalctl call bounded to this probe window.
    since = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(started - 2))
    journal_line = ""
    try:
        journal = subprocess.run(
            ["journalctl", "-u", journal_unit, "--since", since, "-o", "cat", "--no-pager"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        ).stdout
        hits = [
            line
            for line in journal.splitlines()
            if ("lane_admit" in line or "lane_reject" in line) and target_model in line
        ]
        journal_line = hits[-1] if hits else ""
    except Exception:
        journal_line = ""
    waited_ms = None
    match = re.search(r"waited_ms=(\d+)", journal_line)
    if match:
        waited_ms = int(match.group(1))

    result = {
        "model": target_model,
        "status": status,
        "elapsed_ms": elapsed_ms,
        "finish_reason": finish_reason,
        "body_match": (expect_body in content) if expect_body else None,
        "waited_ms": waited_ms,
        "journal_line": journal_line,
        "error": error,
    }
    if show_body == "1":
        result["echo"] = content[:200]
    emit(result)
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Send one controlled generation probe per model via a host's admission endpoint."
    )
    parser.add_argument("--profile", default="bwg")
    target_group = parser.add_mutually_exclusive_group(required=True)
    target_group.add_argument("--model", default=None)
    target_group.add_argument(
        "--models",
        action="append",
        default=None,
        help=(
            "comma-separated or repeated model names probed serially over one "
            "SSH session (still strictly one shot, zero retries per model)"
        ),
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=1.0,
        help="seconds to wait between models in --models mode (default: 1.0)",
    )
    parser.add_argument("--expect-status", type=int, default=200)
    parser.add_argument("--expect-body", default="")
    parser.add_argument(
        "--prompt",
        default=None,
        help=(
            "prompt text; omitted means a bare 'OK', or a request to echo "
            "--expect-body exactly when one is given"
        ),
    )
    parser.add_argument("--max-tokens", type=int, default=256)
    parser.add_argument("--config-path", default=None)
    parser.add_argument("--endpoint", default="http://127.0.0.1:8318")
    parser.add_argument("--journal-unit", default=None)
    parser.add_argument(
        "--show-body",
        action="store_true",
        help="include at most 200 characters of the reply text in the evidence",
    )
    parser.add_argument("--timeout", type=int, default=120)
    return parser


def parse_models(raw_models: list[str]) -> list[str]:
    models: list[str] = []
    for entry in raw_models:
        for item in entry.split(","):
            cleaned = item.strip()
            if cleaned:
                models.append(cleaned)
    if not models:
        raise SystemExit(
            "INVALID_MODELS: at least one non-empty model name is required"
        )
    return models


def run_batch_probe(
    *,
    profile: str,
    models: list[str],
    expect_status: int,
    expect_body: str,
    prompt: str,
    max_tokens: int,
    config_path: str | None,
    endpoint: str,
    journal_unit: str | None,
    show_body: bool,
    timeout: int,
    interval: float = 1.0,
    connector: Callable[[str], object] | None = None,
) -> int:
    if not models:
        raise SystemExit(
            "INVALID_MODELS: at least one non-empty model name is required"
        )
    if interval < 0:
        raise SystemExit(f"INVALID_INTERVAL (must be >= 0): {interval}")
    if not _ENDPOINT_RE.fullmatch(endpoint):
        raise SystemExit(f"INVALID_ENDPOINT (loopback only): {endpoint}")
    resolved_unit = journal_unit or _PROFILE_JOURNAL_UNITS.get(profile, "cpa-admission")
    if not _JOURNAL_UNIT_RE.fullmatch(resolved_unit):
        raise SystemExit(f"INVALID_JOURNAL_UNIT: {resolved_unit}")
    resolved_config = config_path or _PROFILE_CONFIG_PATHS.get(profile)
    if not resolved_config:
        raise SystemExit(
            f"UNKNOWN_PROFILE without --config-path (known: {sorted(_PROFILE_CONFIG_PATHS)}): {profile}"
        )
    if not _CONFIG_PATH_RE.fullmatch(resolved_config):
        raise SystemExit(f"INVALID_CONFIG_PATH: {resolved_config}")

    connect = connector or cpa_fork_transfer.connect_profile
    argv_parts: list[str] = [
        resolved_config,
        endpoint,
        models[0],
        prompt,
        str(max_tokens),
        str(expect_status),
        expect_body,
        "1" if show_body else "0",
        str(timeout),
        resolved_unit,
    ]
    if len(models) > 1:
        argv_parts.append(str(interval))
        argv_parts.extend(models[1:])
    argv = " ".join(shlex.quote(part) for part in argv_parts)
    encoded = base64.b64encode(_REMOTE_PAYLOAD.encode("utf-8")).decode("ascii")
    command = f"printf %s {encoded} | base64 -d | python3 -u - {argv}"

    client = cast(Any, connect(profile))
    try:
        out = cpa_fork_transfer._exec_checked(client, command)
    finally:
        client.close()
    result_lines = [
        line.removeprefix("PROBE_RESULT ")
        for line in out.splitlines()
        if line.startswith("PROBE_RESULT ")
    ]
    if len(result_lines) != len(models):
        print(out)
        return 4
    results = [json.loads(raw) for raw in result_lines]
    if len(results) == 1:
        print(json.dumps(results[0], ensure_ascii=False, indent=2))
    else:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    all_matched = all(
        item.get("status") == expect_status
        and (expect_body == "" or item.get("body_match") is True)
        for item in results
    )
    if not all_matched:
        return 3
    return 0


def run_probe(
    *,
    profile: str,
    model: str,
    expect_status: int,
    expect_body: str,
    prompt: str,
    max_tokens: int,
    config_path: str | None,
    endpoint: str,
    journal_unit: str | None,
    show_body: bool,
    timeout: int,
    connector: Callable[[str], object] | None = None,
) -> int:
    return run_batch_probe(
        profile=profile,
        models=[model],
        expect_status=expect_status,
        expect_body=expect_body,
        prompt=prompt,
        max_tokens=max_tokens,
        config_path=config_path,
        endpoint=endpoint,
        journal_unit=journal_unit,
        show_body=show_body,
        timeout=timeout,
        interval=0.0,
        connector=connector,
    )


def resolve_prompt(prompt: str | None, expect_body: str) -> str:
    """The prompt a CLI probe sends when --prompt is omitted.

    A reasoning model does not reliably copy a bare "OK" prompt: the first
    v8.1.29 acceptance probe (2026-12-16) answered a full sentence, the echo
    assertion failed, and the rerun cost a second real upstream request. An
    echo assertion therefore asks for the echo explicitly.
    """
    if prompt is not None:
        return prompt
    if expect_body:
        return f"Reply with exactly: {expect_body}"
    return "OK"


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    prompt = resolve_prompt(args.prompt, args.expect_body)
    if args.models is not None:
        return run_batch_probe(
            profile=args.profile,
            models=parse_models(args.models),
            expect_status=args.expect_status,
            expect_body=args.expect_body,
            prompt=prompt,
            max_tokens=args.max_tokens,
            config_path=args.config_path,
            endpoint=args.endpoint,
            journal_unit=args.journal_unit,
            show_body=args.show_body,
            timeout=args.timeout,
            interval=args.interval,
        )
    return run_probe(
        profile=args.profile,
        model=args.model,
        expect_status=args.expect_status,
        expect_body=args.expect_body,
        prompt=prompt,
        max_tokens=args.max_tokens,
        config_path=args.config_path,
        endpoint=args.endpoint,
        journal_unit=args.journal_unit,
        show_body=args.show_body,
        timeout=args.timeout,
    )


if __name__ == "__main__":
    raise SystemExit(main())
