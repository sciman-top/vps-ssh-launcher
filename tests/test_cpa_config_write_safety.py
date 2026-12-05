"""Exercise the deployed writer without invoking SSH or the apply transaction."""

import os
import tempfile
from pathlib import Path
from unittest.mock import patch
from typing import Any, Callable, cast

import pytest


SOURCE = Path(__file__).resolve().parents[1] / "scripts/remote/cpa-guardrail-apply.sh"


def writer() -> Callable[[Path, str, int], None]:
    source = SOURCE.read_text(encoding="utf-8")
    function = source.split("def atomic_write(", 1)[1].split("\n\nconfig_path =", 1)[0]
    namespace: dict[str, Any] = {"Path": Path, "os": os, "tempfile": tempfile}
    exec("def atomic_write(" + function, namespace)
    return cast(Callable[[Path, str, int], None], namespace["atomic_write"])


def test_identical_projection_preserves_inode_and_mtime(tmp_path: Path) -> None:
    target = tmp_path / "config.yaml"
    target.write_bytes(b"routing: {}\n")
    before = target.stat()
    writer()(target, "routing: {}\n", 0o600)
    after = target.stat()
    assert (before.st_ino, before.st_mtime_ns) == (after.st_ino, after.st_mtime_ns)


def test_system_cleanup_preserves_product_names_paths_and_code() -> None:
    from scripts.cpa_client_payload_audit import (
        load_policy_module,
        simulate_and_audit_request,
    )

    text = 'Use OpenAI and ChatGPT. Read /opt/codex/gpt/config.py; print("codex").'
    report = simulate_and_audit_request(
        path="/v1/messages",
        headers={},
        payload={"system": text, "messages": [{"role": "user", "content": "hello"}]},
        lane="antigravity-oauth",
        policy=load_policy_module(),
    )
    assert report["output_payload"]["system"] == text
    assert report["idempotent"]


@pytest.mark.skipif(
    os.name == "nt", reason="production writer uses Linux directory fsync"
)
def test_changed_projection_flushes_file_before_replace_and_directory_after(
    tmp_path: Path,
) -> None:
    target = tmp_path / "config.yaml"
    target.write_bytes(b"old: true\n")
    events: list[str] = []
    real_sync, real_replace = os.fsync, os.replace

    def sync(fd: int) -> None:
        events.append("sync")
        real_sync(fd)

    def replace(src: Any, dst: Any) -> None:
        events.append("replace")
        real_replace(src, dst)

    with patch.object(os, "fsync", sync), patch.object(os, "replace", replace):
        writer()(target, "new: true\n", 0o600)
    assert events == ["sync", "replace", "sync"]
    assert target.read_bytes() == b"new: true\n"
    assert target.stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(os.name == "nt", reason="production writer uses Linux fchmod")
def test_failed_replace_keeps_prior_config_and_removes_candidate(
    tmp_path: Path,
) -> None:
    target = tmp_path / "config.yaml"
    target.write_bytes(b"old: true\n")
    with patch.object(os, "replace", side_effect=OSError("injected failure")):
        with pytest.raises(OSError, match="injected failure"):
            writer()(target, "new: true\n", 0o600)
    assert target.read_bytes() == b"old: true\n"
    assert list(tmp_path.iterdir()) == [target]


def test_managed_oauth_lists_refuse_operator_changes_without_mutation() -> None:
    from copy import deepcopy
    import runpy

    policy = runpy.run_path(str(SOURCE.parent / "cpa_policy.py"))
    expected = policy["EXPECTED_OAUTH_REQUEST_SCOPED_ERRORS"]
    source = SOURCE.read_text(encoding="utf-8")
    block = source.split("oauth_request_scoped_after = ", 1)[1].split(
        'oauth_block_after["request-scoped-errors"] = oauth_request_scoped_after', 1
    )[0]
    block = "oauth_request_scoped_after = " + block
    operator = {"status": 403, "match": ["operator-specific"], "action": "stop"}
    for channel in ("antigravity", "codex"):
        rules = deepcopy(expected)
        rules[channel].append(operator)
        before = deepcopy(rules)
        with pytest.raises(SystemExit, match="REFUSE operator edits"):
            exec(block, {"oauth_block_after": {"request-scoped-errors": rules}})
        assert rules == before
    rules = deepcopy(expected)
    rules["operator-lane"] = [operator]
    namespace = {"oauth_block_after": {"request-scoped-errors": rules}}
    exec(block, namespace)
    assert rules["operator-lane"] == [operator]
    before = deepcopy(rules)
    exec(block, namespace)
    assert rules == before
