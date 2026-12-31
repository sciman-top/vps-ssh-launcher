"""Tests for low-frequency near-expiry WorkBuddy CN token keepalive."""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "scripts" / "remote" / "cpa_workbuddy_keepalive.py"
CRON_SCRIPT_PATH = ROOT / "scripts" / "cpa_workbuddy_keepalive_cron.ps1"

PLUGIN_ARTIFACT_SHA256 = "a" * 64
PLUGIN_LIST_RESPONSE = {
    "plugins_enabled": True,
    "plugins": [
        {
            "id": "workbuddy-provider",
            "effective_enabled": True,
            "runtime_generation": 7,
            "artifact_sha256": PLUGIN_ARTIFACT_SHA256,
        }
    ],
}


def _load_module() -> Any:
    spec = importlib.util.spec_from_file_location(
        "cpa_workbuddy_keepalive", MODULE_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _make_jwt(iat: int, exp: int) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"RS256"}').rstrip(b"=").decode("ascii")
    payload = (
        base64.urlsafe_b64encode(json.dumps({"iat": iat, "exp": exp}).encode("utf-8"))
        .rstrip(b"=")
        .decode("ascii")
    )
    return f"{header}.{payload}.sig"


class WorkBuddyKeepaliveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mod = _load_module()
        self.now = 1_800_000_000.0

    def _write_auth(
        self,
        directory: Path,
        name: str,
        *,
        disabled: bool = False,
        note: str = "CN · 积分未知",
        access_exp_offset_days: float | None = 15.0,
        refresh_exp_offset_days: float | None = 25.0,
        access_iat_offset_hours: float = 1.0,
        include_refresh: bool = True,
        extra: dict[str, Any] | None = None,
    ) -> Path:
        auth_obj: dict[str, Any] = {"domain": "www.codebuddy.cn"}
        if access_exp_offset_days is not None:
            exp = int(self.now + access_exp_offset_days * 86400)
            iat = int(self.now - access_iat_offset_hours * 3600)
            auth_obj["accessToken"] = _make_jwt(iat, exp)
            auth_obj["expiresAt"] = exp
        if include_refresh:
            if refresh_exp_offset_days is not None:
                rt_exp = int(self.now + refresh_exp_offset_days * 86400)
                auth_obj["refreshToken"] = _make_jwt(int(self.now - 86400), rt_exp)
            else:
                auth_obj["refreshToken"] = "opaque-refresh-token"
        doc = {
            "type": "workbuddy-provider",
            "provider": "workbuddy-provider",
            "disabled": disabled,
            "note": note,
            "auth": auth_obj,
            "account": {"nickname": "SECRET_NICKNAME", "uid": "SECRET_UID_123456"},
        }
        if extra:
            doc.update(extra)
        path = directory / name
        path.write_text(json.dumps(doc), encoding="utf-8")
        return path

    def test_scan_filters_disabled_dead_intl_and_fresh_accounts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            auth_dir = Path(tmp)
            self._write_auth(
                auth_dir,
                "workbuddy-aaaa1111-expired.json",
                access_exp_offset_days=-1.0,
                refresh_exp_offset_days=20.0,
            )
            self._write_auth(
                auth_dir,
                "workbuddy-bbbb2222-soon.json",
                access_exp_offset_days=5.0,
                refresh_exp_offset_days=15.0,
            )
            self._write_auth(
                auth_dir,
                "workbuddy-cccc3333-fresh.json",
                access_exp_offset_days=20.0,
                refresh_exp_offset_days=22.0,
            )
            self._write_auth(
                auth_dir,
                "workbuddy-dddd4444-disabled.json",
                disabled=True,
                access_exp_offset_days=-2.0,
            )
            self._write_auth(
                auth_dir,
                "workbuddy-eeee5555-dead.json",
                note="Session dead (12153): re-login required",
                access_exp_offset_days=-2.0,
            )
            self._write_auth(
                auth_dir,
                "workbuddy-ffff6666-rtexpired.json",
                access_exp_offset_days=-2.0,
                refresh_exp_offset_days=-0.5,
            )
            # INTL file must never be scanned.
            self._write_auth(
                auth_dir,
                "workbuddyai-99999999-intl.json",
                access_exp_offset_days=-2.0,
            )

            results = self.mod.scan_workbuddy_auths(auth_dir, self.now, lead_days=10)
            by_name = {item.filename: item for item in results}
            self.assertNotIn("workbuddyai-99999999-intl.json", by_name)
            self.assertEqual(by_name["workbuddy-aaaa1111-expired.json"].decision, "due")
            self.assertEqual(
                by_name["workbuddy-aaaa1111-expired.json"].reason,
                "expired_access_token",
            )
            self.assertEqual(by_name["workbuddy-bbbb2222-soon.json"].decision, "due")
            self.assertEqual(
                by_name["workbuddy-bbbb2222-soon.json"].reason, "within_lead_window"
            )
            self.assertEqual(by_name["workbuddy-cccc3333-fresh.json"].decision, "skip")
            self.assertEqual(by_name["workbuddy-cccc3333-fresh.json"].reason, "fresh")
            self.assertEqual(
                by_name["workbuddy-dddd4444-disabled.json"].reason, "disabled"
            )
            self.assertEqual(
                by_name["workbuddy-eeee5555-dead.json"].reason, "session_dead_marked"
            )
            self.assertEqual(
                by_name["workbuddy-ffff6666-rtexpired.json"].reason,
                "refresh_token_expired",
            )

    def test_dry_run_makes_zero_network_calls_and_redacts_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_auth(
                root,
                "workbuddy-11111111-due.json",
                access_exp_offset_days=3.0,
                refresh_exp_offset_days=10.0,
            )
            key_file = root / "mgmt.key"
            key_file.write_text("SUPER_SECRET_MGMT_KEY_1234567890", encoding="utf-8")
            calls: list[Any] = []
            lines: list[str] = []

            def forbidden_request(*args: Any) -> tuple[int, Any]:
                calls.append(args)
                raise AssertionError("dry-run must not call management API")

            rc = self.mod.run_keepalive(
                auth_dir=root,
                management_key_file=key_file,
                management_url="http://127.0.0.1:8317",
                lead_days=10,
                max_per_run=4,
                delay_seconds=0.0,
                timeout_seconds=10.0,
                apply=False,
                now_ts=self.now,
                mgmt_request=forbidden_request,
                emit=lines.append,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(calls, [])
            joined = "\n".join(lines)
            self.assertIn("status=dry_run_due", joined)
            self.assertNotIn("SECRET_NICKNAME", joined)
            self.assertNotIn("SECRET_UID_123456", joined)
            self.assertNotIn("SUPER_SECRET_MGMT_KEY", joined)

    def test_apply_respects_max_per_run_ordering_delay_and_zero_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_auth(
                root, "workbuddy-00000001-a.json", access_exp_offset_days=2.0
            )
            self._write_auth(
                root, "workbuddy-00000002-b.json", access_exp_offset_days=1.0
            )
            self._write_auth(
                root, "workbuddy-00000003-c.json", access_exp_offset_days=4.0
            )
            key_file = root / "mgmt.key"
            key_file.write_text("SUPER_SECRET_MGMT_KEY_1234567890", encoding="utf-8")
            if os.name != "nt":
                os.chmod(key_file, 0o600)

            requests_seen: list[tuple[str, str, Any]] = []
            headers_seen: list[dict[str, str] | None] = []
            sleeps: list[float] = []
            lines: list[str] = []

            def fake_mgmt(
                base_url: str,
                key: str,
                method: str,
                path: str,
                body: dict[str, Any] | None,
                timeout: float,
                headers: dict[str, str] | None = None,
            ) -> tuple[int, Any]:
                requests_seen.append((method, path, body))
                if method == "GET" and path == "/v8/management/plugins":
                    return 200, PLUGIN_LIST_RESPONSE
                if method == "POST":
                    headers_seen.append(headers)
                if method == "GET":
                    return 200, {
                        "files": [
                            {
                                "name": "workbuddy-00000001-a.json",
                                "auth_index": "idx-a",
                            },
                            {
                                "name": "workbuddy-00000002-b.json",
                                "auth_index": "idx-b",
                            },
                            {
                                "name": "workbuddy-00000003-c.json",
                                "auth_index": "idx-c",
                            },
                        ]
                    }
                if body == {"auth_index": "idx-b"}:
                    return 200, {
                        "results": [{"auth_index": "idx-b", "status": "refreshed"}]
                    }
                return 200, {
                    "results": [{"auth_index": "idx-a", "status": "session-dead"}]
                }

            rc = self.mod.run_keepalive(
                auth_dir=root,
                management_key_file=key_file,
                management_url="http://127.0.0.1:8317",
                lead_days=10,
                max_per_run=2,
                delay_seconds=3.5,
                timeout_seconds=10.0,
                apply=True,
                now_ts=self.now,
                mgmt_request=fake_mgmt,
                sleep_fn=sleeps.append,
                emit=lines.append,
            )
            self.assertEqual(rc, 1)
            # Earliest expiring (b=1d) then (a=2d); c=4d deferred by max_per_run=2;
            # session-dead on a must NOT be retried.
            self.assertEqual(
                requests_seen,
                [
                    ("GET", "/v8/management/credentials", None),
                    ("GET", "/v8/management/plugins", None),
                    (
                        "POST",
                        "/v8/management/plugin-routes/workbuddy-provider/plugins/workbuddy-provider/keepalive",
                        {"auth_index": "idx-b"},
                    ),
                    (
                        "POST",
                        "/v8/management/plugin-routes/workbuddy-provider/plugins/workbuddy-provider/keepalive",
                        {"auth_index": "idx-a"},
                    ),
                ],
            )
            # Every keepalive POST pins the runtime generation from the plugin
            # list (plus the artifact sha when the host reports one).
            self.assertEqual(
                headers_seen,
                [
                    {
                        "X-CPA-Plugin-Generation": "7",
                        "X-CPA-Plugin-SHA256": PLUGIN_ARTIFACT_SHA256,
                    }
                ]
                * 2,
            )
            self.assertEqual(sleeps, [3.5])
            joined = "\n".join(lines)
            self.assertIn("refreshed=1 failed=1 deferred=1", joined)
            self.assertNotIn("SUPER_SECRET_MGMT_KEY", joined)

    def test_missing_runtime_generation_fails_closed_without_post(self) -> None:
        """A plugin list without runtime_generation aborts the run loudly.

        The v8 scoped route requires a positive X-CPA-Plugin-Generation; an
        absent field (older host, renamed field) must fail this run instead of
        silently falling back to the deprecated /v0/management surface.
        """
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_auth(
                root, "workbuddy-00000001-a.json", access_exp_offset_days=2.0
            )
            key_file = root / "mgmt.key"
            key_file.write_text("SECRET_KEY_123", encoding="utf-8")
            if os.name != "nt":
                os.chmod(key_file, 0o600)

            posts: list[Any] = []
            lines: list[str] = []

            def fake_mgmt(
                base_url: str,
                key: str,
                method: str,
                path: str,
                body: dict[str, Any] | None,
                timeout: float,
                headers: dict[str, str] | None = None,
            ) -> tuple[int, Any]:
                if method == "GET" and path == "/v8/management/plugins":
                    return 200, {
                        "plugins": [
                            {
                                "id": "workbuddy-provider",
                                "effective_enabled": True,
                            }
                        ]
                    }
                if method == "GET":
                    return 200, {
                        "files": [
                            {
                                "name": "workbuddy-00000001-a.json",
                                "auth_index": "idx-a",
                            }
                        ]
                    }
                posts.append(body)
                return 200, {
                    "results": [{"auth_index": "idx-a", "status": "refreshed"}]
                }

            rc = self.mod.run_keepalive(
                auth_dir=root,
                management_key_file=key_file,
                management_url="http://127.0.0.1:8317",
                lead_days=7,
                max_per_run=5,
                delay_seconds=0.0,
                timeout_seconds=10.0,
                apply=True,
                now_ts=self.now,
                mgmt_request=fake_mgmt,
                sleep_fn=lambda _: None,
                emit=lines.append,
            )
            self.assertEqual(rc, 1)
            self.assertEqual(posts, [])
            joined = "\n".join(lines)
            self.assertIn(
                "WORKBUDDY_KEEPALIVE_ERROR stage=plugin_generation "
                "reason=runtime_generation_missing",
                joined,
            )
            # Health still emitted exactly once so the pool stays observable.
            self.assertEqual(
                len([x for x in lines if x.startswith("WORKBUDDY_SESSION_HEALTH ")]),
                1,
            )

    def test_plugin_entry_missing_fails_closed(self) -> None:
        """A plugin list without the workbuddy entry fails the run loudly."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_auth(
                root, "workbuddy-00000001-a.json", access_exp_offset_days=2.0
            )
            key_file = root / "mgmt.key"
            key_file.write_text("SECRET_KEY_123", encoding="utf-8")
            if os.name != "nt":
                os.chmod(key_file, 0o600)

            lines: list[str] = []

            def fake_mgmt(
                base_url: str,
                key: str,
                method: str,
                path: str,
                body: dict[str, Any] | None,
                timeout: float,
                headers: dict[str, str] | None = None,
            ) -> tuple[int, Any]:
                if method == "GET" and path == "/v8/management/plugins":
                    return 404, {"http_error": 404}
                if method == "GET":
                    return 200, {
                        "files": [
                            {
                                "name": "workbuddy-00000001-a.json",
                                "auth_index": "idx-a",
                            }
                        ]
                    }
                return 200, {
                    "results": [{"auth_index": "idx-a", "status": "refreshed"}]
                }

            rc = self.mod.run_keepalive(
                auth_dir=root,
                management_key_file=key_file,
                management_url="http://127.0.0.1:8317",
                lead_days=7,
                max_per_run=5,
                delay_seconds=0.0,
                timeout_seconds=10.0,
                apply=True,
                now_ts=self.now,
                mgmt_request=fake_mgmt,
                sleep_fn=lambda _: None,
                emit=lines.append,
            )
            self.assertEqual(rc, 1)
            joined = "\n".join(lines)
            self.assertIn(
                "WORKBUDDY_KEEPALIVE_ERROR stage=plugin_generation "
                "reason=plugins_list http=404",
                joined,
            )

    def test_rejects_non_loopback_management_url(self) -> None:
        with self.assertRaises(ValueError):
            self.mod.validate_loopback_url("https://example.com:8317")
        with self.assertRaises(ValueError):
            self.mod.validate_loopback_url("http://192.168.1.10:8317")
        self.assertEqual(
            self.mod.validate_loopback_url("http://127.0.0.1:8317/"),
            "http://127.0.0.1:8317",
        )

    def test_defaults_and_prelock_jitter_only_run_when_accounts_due(self) -> None:
        self.assertEqual(self.mod.DEFAULT_LEAD_DAYS, 7)
        self.assertEqual(self.mod.DEFAULT_MAX_AGE_HOURS, 16)
        self.assertEqual(self.mod.DEFAULT_MAX_PER_RUN, 20)
        self.assertEqual(self.mod.DEFAULT_DELAY_SECONDS, 10.0)
        self.assertEqual(self.mod.DEFAULT_DELAY_JITTER_SECONDS, 20.0)
        self.assertEqual(self.mod.DEFAULT_JITTER_SECONDS, 900)
        self.assertEqual(self.mod.DEFAULT_LOCK_WAIT_SECONDS, 60.0)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_auth(
                root,
                "workbuddy-aaaa0001-fresh.json",
                access_exp_offset_days=15.0,
                access_iat_offset_hours=2.0,
            )
            self.assertEqual(
                self.mod.compute_prelock_jitter(
                    root,
                    lead_days=7,
                    max_per_run=20,
                    jitter_seconds=900,
                    max_age_hours=12,
                    now_ts=self.now,
                    randbelow=lambda bound: bound - 1,
                ),
                0,
            )
            self._write_auth(
                root,
                "workbuddy-bbbb0002-due.json",
                access_exp_offset_days=3.0,
                access_iat_offset_hours=2.0,
            )
            self.assertEqual(
                self.mod.compute_prelock_jitter(
                    root,
                    lead_days=7,
                    max_per_run=20,
                    jitter_seconds=900,
                    max_age_hours=12,
                    now_ts=self.now,
                    randbelow=lambda bound: 420 if bound == 901 else -1,
                ),
                420,
            )
            self.assertEqual(
                self.mod.compute_prelock_jitter(
                    root,
                    lead_days=7,
                    max_per_run=20,
                    jitter_seconds=0,
                    max_age_hours=12,
                    now_ts=self.now,
                ),
                0,
            )

    def test_max_age_hours_triggers_keepalive_and_orders_oldest_first(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_auth(
                root,
                "workbuddy-11111111-young.json",
                access_exp_offset_days=25.0,
                access_iat_offset_hours=6.0,
            )
            self._write_auth(
                root,
                "workbuddy-22222222-stale.json",
                access_exp_offset_days=25.0,
                access_iat_offset_hours=14.0,
            )
            self._write_auth(
                root,
                "workbuddy-33333333-older.json",
                access_exp_offset_days=25.0,
                access_iat_offset_hours=30.0,
            )
            results = self.mod.scan_workbuddy_auths(
                root, self.now, lead_days=7, max_age_hours=12
            )
            by_name = {item.filename: item for item in results}
            self.assertEqual(by_name["workbuddy-11111111-young.json"].decision, "skip")
            self.assertEqual(by_name["workbuddy-11111111-young.json"].reason, "fresh")
            self.assertEqual(by_name["workbuddy-22222222-stale.json"].decision, "due")
            self.assertEqual(
                by_name["workbuddy-22222222-stale.json"].reason, "max_age_exceeded"
            )
            self.assertEqual(by_name["workbuddy-33333333-older.json"].decision, "due")
            selected, deferred = self.mod.select_due_accounts(results, max_per_run=1)
            self.assertEqual(
                [x.filename for x in selected], ["workbuddy-33333333-older.json"]
            )
            self.assertEqual(
                [x.filename for x in deferred], ["workbuddy-22222222-stale.json"]
            )

            # max_age_hours=0 disables age-based refresh
            disabled_age = self.mod.scan_workbuddy_auths(
                root, self.now, lead_days=7, max_age_hours=0
            )
            self.assertTrue(all(x.decision == "skip" for x in disabled_age))

    def test_cron_installer_contract_uses_shared_lock_cron_d_and_rollback(self) -> None:
        text = CRON_SCRIPT_PATH.read_text(encoding="utf-8")
        self.assertIn("[switch]$Apply", text)
        self.assertIn("/etc/cron.d/vps-launcher-workbuddy-keepalive", text)
        self.assertIn("/run/vps-ssh-launcher-maintenance.lock", text)
        self.assertIn("backup_apply_state", text)
        self.assertIn("restore_apply_state", text)
        self.assertIn("rollback_apply", text)
        self.assertIn("ROLLBACK_VERIFIED", text)
        self.assertIn("python3 -I -m py_compile", text)
        self.assertIn("--max-age-hours", text)
        self.assertIn("--delay-seconds", text)
        self.assertIn("--jitter-seconds", text)
        self.assertNotIn("crontab -", text)

    def test_cron_installer_remove_contract_and_mutual_exclusion(self) -> None:
        text = CRON_SCRIPT_PATH.read_text(encoding="utf-8")
        self.assertIn("[switch]$Remove", text)
        self.assertIn("Cannot specify both -Apply and -Remove.", text)
        self.assertIn("WORKBUDDY_KEEPALIVE_CRON_REMOVED", text)
        self.assertIn("cpa-workbuddy-keepalive-remove-backup-", text)
        self.assertIn('rm -f "$cron_file" "$logrotate_file" "$install_path"', text)

    def test_delay_jitter_randomizes_inter_account_wait(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_auth(
                root, "workbuddy-00000001-a.json", access_exp_offset_days=2.0
            )
            self._write_auth(
                root, "workbuddy-00000002-b.json", access_exp_offset_days=1.0
            )
            key_file = root / "mgmt.key"
            key_file.write_text("SUPER_SECRET_MGMT_KEY_1234567890", encoding="utf-8")
            if os.name != "nt":
                os.chmod(key_file, 0o600)

            sleeps: list[float] = []

            def fake_mgmt(
                base_url: str,
                key: str,
                method: str,
                path: str,
                body: dict[str, Any] | None,
                timeout: float,
                headers: dict[str, str] | None = None,
            ) -> tuple[int, Any]:
                if method == "GET" and path == "/v8/management/plugins":
                    return 200, PLUGIN_LIST_RESPONSE
                if method == "GET":
                    return 200, {
                        "files": [
                            {
                                "name": "workbuddy-00000001-a.json",
                                "auth_index": "idx-a",
                            },
                            {
                                "name": "workbuddy-00000002-b.json",
                                "auth_index": "idx-b",
                            },
                        ]
                    }
                assert body is not None
                return 200, {
                    "results": [
                        {"auth_index": body["auth_index"], "status": "refreshed"}
                    ]
                }

            rc = self.mod.run_keepalive(
                auth_dir=root,
                management_key_file=key_file,
                management_url="http://127.0.0.1:8317",
                lead_days=7,
                max_per_run=5,
                delay_seconds=10.0,
                delay_jitter_seconds=20.0,
                timeout_seconds=10.0,
                apply=True,
                now_ts=self.now,
                mgmt_request=fake_mgmt,
                sleep_fn=sleeps.append,
                randbelow=lambda bound: 7500 if bound == 20001 else 0,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(sleeps, [17.5])

    def test_session_health_buckets_by_server_confirmed_state(self) -> None:
        """A future JWT exp is not liveness: only server-side signals leave assumed_alive."""
        with tempfile.TemporaryDirectory() as tmp:
            auth_dir = Path(tmp)
            self._write_auth(
                auth_dir,
                "workbuddy-aaaa1111-fresh.json",
                access_exp_offset_days=20.0,
                refresh_exp_offset_days=22.0,
            )
            # Due for refresh but never rejected: still only "assumed" alive.
            self._write_auth(
                auth_dir,
                "workbuddy-bbbb2222-due.json",
                access_exp_offset_days=20.0,
                refresh_exp_offset_days=22.0,
                access_iat_offset_hours=20.0,
            )
            self._write_auth(
                auth_dir,
                "workbuddy-cccc3333-dead.json",
                note="Session dead (12153): re-login required",
                access_exp_offset_days=20.0,
            )
            self._write_auth(
                auth_dir,
                "workbuddy-dddd4444-rtdead.json",
                refresh_exp_offset_days=-0.5,
            )
            self._write_auth(
                auth_dir,
                "workbuddy-eeee5555-disabled.json",
                disabled=True,
                note="Session dead (12153): re-login required",
            )
            self._write_auth(
                auth_dir,
                "workbuddy-ffff6666-probe.json",
                access_exp_offset_days=20.0,
                refresh_exp_offset_days=22.0,
                extra={"test_failed": True},
            )
            self._write_auth(
                auth_dir,
                "workbuddy-77777777-nort.json",
                include_refresh=False,
            )

            items = self.mod.scan_workbuddy_auths(auth_dir, self.now, 7)
            summary = self.mod.summarize_session_health(items)

        self.assertEqual(summary["total"], 7)
        self.assertEqual(summary["assumed_alive"], 2)
        self.assertEqual(summary["probe_failed"], 1)
        self.assertEqual(summary["needs_relogin"], 2)
        self.assertEqual(summary["disabled"], 1)
        self.assertEqual(summary["unusable"], 1)
        self.assertEqual(
            summary["relogin_ids"], ["workbuddy-cccc3333", "workbuddy-dddd4444"]
        )
        self.assertEqual(summary["probe_failed_ids"], ["workbuddy-ffff6666"])
        self.assertEqual(
            self.mod.format_session_health(summary),
            "WORKBUDDY_SESSION_HEALTH total=7 assumed_alive=2 probe_failed=1 "
            "needs_relogin=2 disabled=1 unusable=1 "
            "relogin_ids=workbuddy-cccc3333,workbuddy-dddd4444 "
            "probe_failed_ids=workbuddy-ffff6666",
        )
        self.assertEqual(
            self.mod.format_session_health(self.mod.summarize_session_health([])),
            "WORKBUDDY_SESSION_HEALTH total=0 assumed_alive=0 probe_failed=0 "
            "needs_relogin=0 disabled=0 unusable=0 relogin_ids=- probe_failed_ids=-",
        )

    def test_run_emits_exactly_one_health_line_before_summary(self) -> None:
        for apply, statuses, expected_rc in (
            (False, None, 0),
            (True, ["refreshed", "session-dead"], 1),
        ):
            with self.subTest(apply=apply), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self._write_auth(
                    root,
                    "workbuddy-00000001-a.json",
                    access_exp_offset_days=20.0,
                    refresh_exp_offset_days=22.0,
                    access_iat_offset_hours=30.0,
                )
                self._write_auth(
                    root,
                    "workbuddy-00000002-b.json",
                    access_exp_offset_days=20.0,
                    refresh_exp_offset_days=22.0,
                    access_iat_offset_hours=40.0,
                )
                key_file = root / "mgmt.key"
                key_file.write_text(
                    "SUPER_SECRET_MGMT_KEY_1234567890", encoding="utf-8"
                )
                if os.name != "nt":
                    os.chmod(key_file, 0o600)

                lines: list[str] = []

                def fake_mgmt(
                    base_url: str,
                    key: str,
                    method: str,
                    path: str,
                    body: dict[str, Any] | None,
                    timeout: float,
                    headers: dict[str, str] | None = None,
                    _statuses: list[str] | None = statuses,
                ) -> tuple[int, Any]:
                    if method == "GET" and path == "/v8/management/plugins":
                        return 200, PLUGIN_LIST_RESPONSE
                    if method == "GET":
                        return 200, {
                            "files": [
                                {
                                    "name": "workbuddy-00000001-a.json",
                                    "auth_index": "idx-a",
                                },
                                {
                                    "name": "workbuddy-00000002-b.json",
                                    "auth_index": "idx-b",
                                },
                            ]
                        }
                    assert body is not None and _statuses is not None
                    # Oldest-first ordering refreshes idx-b before idx-a.
                    position = 0 if body["auth_index"] == "idx-b" else 1
                    return 200, {
                        "results": [
                            {
                                "auth_index": body["auth_index"],
                                "status": _statuses[position],
                            }
                        ]
                    }

                rc = self.mod.run_keepalive(
                    auth_dir=root,
                    management_key_file=key_file,
                    management_url="http://127.0.0.1:8317",
                    lead_days=7,
                    max_per_run=5,
                    delay_seconds=0.0,
                    timeout_seconds=10.0,
                    apply=apply,
                    now_ts=self.now,
                    mgmt_request=fake_mgmt,
                    sleep_fn=lambda _seconds: None,
                    emit=lines.append,
                )
                self.assertEqual(rc, expected_rc)
                health = [x for x in lines if x.startswith("WORKBUDDY_SESSION_HEALTH ")]
                self.assertEqual(len(health), 1)
                summary = [
                    x for x in lines if x.startswith("WORKBUDDY_KEEPALIVE_RESULT ")
                ]
                self.assertEqual(len(summary), 1)
                # The fake management layer writes no note, so the post-run
                # rescan still reports both accounts as assumed alive.
                self.assertIn("total=2 assumed_alive=2 ", health[0])
                self.assertIn("needs_relogin=0 ", health[0])
                self.assertLess(lines.index(health[0]), lines.index(summary[0]))
                self.assertEqual(lines[-1], summary[0])
                self.assertNotIn("SUPER_SECRET_MGMT_KEY_1234567890", "\n".join(lines))

    def test_aliyun_guardrails_surfaces_relogin_and_keeps_helper_restart_free(
        self,
    ) -> None:
        ps1 = (ROOT / "scripts" / "cpa_aliyun_guardrails.ps1").read_text(
            encoding="utf-8"
        )
        # -Observe: a pending re-login is surfaced loudly but stays an observation.
        self.assertIn("grep -E '^WORKBUDDY_SESSION_HEALTH '", ps1)
        self.assertIn("WORKBUDDY_RELOGIN_REQUIRED count=", ps1)
        self.assertIn("==trae-session-health==", ps1)
        self.assertIn("trae_session_health=total:", ps1)
        self.assertIn("probe_failed:{probe_failed}", ps1)
        self.assertIn("TRAE_PROBE_FAILED count=", ps1)
        self.assertIn("TRAE_RELOGIN_REQUIRED count=", ps1)
        self.assertIn("fix=verify_upstream_and_plugin_update", ps1)
        self.assertIn('echo "ALIYUN_CPA_OBSERVE=OK${WB_RELOGIN}"', ps1)
        self.assertIn('echo "ALIYUN_CPA_OBSERVE=DRIFT${WB_RELOGIN}"', ps1)

        # 2026-12-30: the v8.1.41 swap reused an older generation's "upstream
        # plugins unchanged" verdict and missed traework v1.0.10 (published
        # 12-29 15:50Z, the 4011 fix). Every -Observe must compare the
        # upstream registry versions (fetched on the operator machine) against
        # the versions the running container registered.
        self.assertIn("registry.json", ps1)
        self.assertIn("$upstreamPluginVersions", ps1)
        self.assertIn("UPSTREAM_WB=", ps1)
        self.assertIn("UPSTREAM_TR=", ps1)
        self.assertIn("==plugin-freshness==", ps1)
        self.assertIn(
            "plugin_freshness ${prov} installed=${INSTALLED} upstream=${UP:-unknown} state=${STATE}",
            ps1,
        )
        self.assertIn(
            "PLUGIN_UPSTREAM_NEWER action=rebuild_hardened_plugin_from_upstream_tag",
            ps1,
        )

        # -Apply -KeepaliveOnly is refused without -Apply and never restarts.
        self.assertIn("[switch]$KeepaliveOnly,", ps1)
        self.assertIn('throw "-KeepaliveOnly requires -Apply."', ps1)
        self.assertIn("ALIYUN_GUARDRAILS_APPLIED keepalive_only=1 restart=none", ps1)
        self.assertIn("/opt/cliproxyapi-cn/cpa-workbuddy-keepalive.py \\", ps1)
        self.assertIn("/etc/cron.d/cpa-workbuddy-keepalive-cn \\", ps1)
        # The cron and logrotate files share a basename; backups must not clobber.
        self.assertIn('cp -a "$f" "$BK/cron.d-$(basename "$f")"', ps1)
        self.assertIn('cp -a "$f" "$BK/logrotate.d-$(basename "$f")"', ps1)
        apply_start = ps1.index("$applyScript = @'")
        bash_exit = ps1.index("keepalive_only=1 restart=none", apply_start)
        self.assertLess(bash_exit, ps1.index("caddy reload", apply_start))
        self.assertLess(bash_exit, ps1.index("up -d --force-recreate", apply_start))
        self.assertLess(
            bash_exit,
            ps1.index("systemctl restart cpa-admission-cn.service", apply_start),
        )
        py_helper = ps1.index(
            'write_verified(Path("/opt/cliproxyapi-cn/cpa-workbuddy-keepalive.py")'
        )
        py_exit = ps1.index("KEEPALIVE_ONLY_PROJECTION_APPLIED")
        self.assertLess(py_helper, py_exit)
        self.assertLess(
            py_exit,
            ps1.index('write_verified(Path("/opt/cliproxyapi-cn/cpa-admission.py")'),
        )
        self.assertLess(py_exit, ps1.index('"CN_CONFIG_HARDENING_APPLIED"'))

    def test_observe_reports_session_health_even_when_config_check_fails(self) -> None:
        """A route/config drift must not hide an independent re-login warning."""
        bash = (
            str(Path("C:/Program Files/Git/bin/bash.exe"))
            if os.name == "nt"
            else shutil.which("bash")
        )
        if not bash or not Path(bash).is_file():
            self.skipTest("Bash unavailable")
        source = (ROOT / "scripts/cpa_aliyun_guardrails.ps1").read_text(
            encoding="utf-8"
        )
        start = source.index('echo "==config-hardening=="')
        end = source.index('echo "==keepalive-and-cron=="', start)
        block = source[start:end]
        # Substitute only the Python check; execute the actual shell control flow.
        py_start = block.index("\n", block.index("python3 - <<'PY'")) + 1
        py_end = block.index("\nPY\n", py_start)
        for check_rc in (0, 1):
            with self.subTest(check_rc=check_rc):
                script = (
                    "set -eu\nDRIFT_FAIL=0\n"
                    + f"python3() {{ cat >/dev/null; return {check_rc}; }}\n"
                    + block[:py_start]
                    + f"raise SystemExit({check_rc})"
                    + block[py_end:]
                    + '\necho WORKBUDDY_RELOGIN_REQUIRED\nexit "$DRIFT_FAIL"\n'
                )
                result = subprocess.run(
                    [bash, "-c", script],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=15,
                )
                self.assertIn("WORKBUDDY_RELOGIN_REQUIRED", result.stdout)
                self.assertEqual(result.returncode, check_rc, result.stderr)

    def test_keycloak_offline_session_keepalive_invariant_locked(self) -> None:
        """Prevent regression to expiry-only keepalive that triggers 12153."""
        self.assertGreater(self.mod.DEFAULT_MAX_AGE_HOURS, 0)
        self.assertLessEqual(self.mod.DEFAULT_MAX_AGE_HOURS, 24)
        self.assertGreaterEqual(self.mod.DEFAULT_MAX_PER_RUN, 10)

        aliyun_guardrails = (ROOT / "scripts" / "cpa_aliyun_guardrails.ps1").read_text(
            encoding="utf-8"
        )
        self.assertIn("20 2,10,18 * * *", aliyun_guardrails)
        self.assertIn("--max-age-hours 16", aliyun_guardrails)
        self.assertIn("--max-per-run 5", aliyun_guardrails)
        self.assertIn("--delay-jitter-seconds 20", aliyun_guardrails)
        self.assertIn("keepalive_cron=DRIFT_OLD_SCHEDULE", aliyun_guardrails)
        self.assertIn("/etc/logrotate.d/cpa-workbuddy-keepalive-cn", aliyun_guardrails)
        self.assertGreaterEqual(
            aliyun_guardrails.count("--max-age-hours 16 --lead-days 7 --max-per-run 5"),
            3,
        )

    def test_observe_surfaces_hourly_sweep_401(self) -> None:
        """A revocation wave leaves JWT-fresh zombies; observe must surface them.

        The file-based session health only flips after a refresh probe, so the
        hourly plugin credits sweep (the earliest upstream 401 signal) is read
        directly during observe.
        """
        aliyun_guardrails = (ROOT / "scripts" / "cpa_aliyun_guardrails.ps1").read_text(
            encoding="utf-8"
        )
        self.assertIn("credits sweep done", aliyun_guardrails)
        self.assertIn("WORKBUDDY_SWEEP_401_SUSPECTED", aliyun_guardrails)
        self.assertIn("--since 26h", aliyun_guardrails)
        sweep_at = aliyun_guardrails.index("credits sweep done")
        self.assertLess(sweep_at, aliyun_guardrails.index("==fail2ban=="))

    def test_aliyun_guardrails_hardening_parity_with_bwg_locked(self) -> None:
        """Aliyun CN CPA must enforce single-credential retry cap, zero bootstrap
        replay, bounded TLS handshake, serialized OAuth refresh, and zhipu
        connection pooling in both -Apply and -Observe."""
        ps1 = (ROOT / "scripts" / "cpa_aliyun_guardrails.ps1").read_text(
            encoding="utf-8"
        )
        observe_part, apply_part = ps1.split("$applyScript = @'", 1)

        # -Apply must project BWG-equivalent risk & latency controls.
        for expected in (
            'routing["force-model-prefix"] = True',
            'cooldown["disable-cooling"] = False',
            'cooldown["save-cooldown-status"] = False',
            'routing["retry"] = {"request-retry": 0, "max-retry-credentials": 1}',
            '"bootstrap-retries": 0',
            'requests_cfg["tls-handshake-timeout-seconds"] = 15',
            'oauth_cfg["auth-auto-refresh-workers"] = 1',
            'p["request-retry"] = 0',
            'p["disable-cooling"] = False',
            'p["support-prompt-cache-key"] = False',
            'p["connection-pool"] = {}',
        ):
            self.assertIn(expected, apply_part)
        self.assertNotIn('"max-retry-credentials": 3', apply_part)

        # -Observe must detect drift on every hardened control.
        for expected in (
            'issues.append("server.shutdown-timeout")',
            'issues.append("routing.force-model-prefix")',
            'issues.append("routing.session-affinity-rebind-on")',
            'issues.append("routing.cooldown")',
            'retry.get("max-retry-credentials") != 1',
            'streaming.get("bootstrap-retries") != 0',
            'issues.append("requests.tls-handshake-timeout-seconds")',
            'issues.append("oauth.auth-auto-refresh-workers")',
            'issues.append("zhipu-plan.hardening")',
        ):
            self.assertIn(expected, observe_part)

    def test_aliyun_apply_projects_retired_lane_settings_from_manifest(self) -> None:
        """A lane retired in the manifest (2026-12-12: chatgpt-oauth, antigravity)
        keeps no host-side pin on the CN host: -Apply projects both keys, and
        observe reports a leftover without failing on it yet."""
        ps1 = (ROOT / "scripts" / "cpa_aliyun_guardrails.ps1").read_text(
            encoding="utf-8"
        )
        observe_part, apply_part = ps1.split("$applyScript = @'", 1)
        self.assertIn('for provider in ("codex", "antigravity"):', apply_part)
        self.assertIn(
            "settings_cfg[provider] = list("
            'routes_manifest.get("oauth_settings", {}).get(provider, []))',
            apply_part,
        )

        start = observe_part.index("settings_drift = [")
        end = observe_part.index('print("oauth_settings_drift="', start)
        end = observe_part.index("\n", end) + 1
        self.assertLess(start, observe_part.index("raise SystemExit(1)", start))
        self.assertNotIn('issues.append("oauth_settings', observe_part)
        manifest: dict[str, Any] = {"oauth_settings": {"codex": [], "antigravity": []}}
        for live, want in (
            # What the host carried on 2026-12-12, left over from the migration.
            (
                {
                    "codex": [{"name": "gpt-6-luna", "max-context-length": 272000}],
                    "antigravity": [{"name": "gemini-4-hydrogen-xhigh"}],
                },
                ["codex", "antigravity"],
            ),
            # Absent and empty are the same declared state.
            ({"workbuddy-provider": [{"name": "hy4flash"}]}, []),
            ({"codex": [], "antigravity": []}, []),
        ):
            with self.subTest(live=live):
                namespace: dict[str, Any] = {
                    "cfg": {"oauth": {"settings": live}},
                    "routes_manifest": manifest,
                }
                exec(observe_part[start:end], namespace)
                self.assertEqual(namespace["settings_drift"], want)

    def _aliyun_observe_catalog_contract(self) -> tuple[str, Any]:
        """Load catalog_contract() out of the Aliyun observe block (no host I/O)."""
        source = (ROOT / "scripts" / "cpa_aliyun_guardrails.ps1").read_text(
            encoding="utf-8"
        )
        start = source.index("def catalog_contract(")
        end = source.index("\ncfg = yaml.safe_load(", start)
        namespace: dict[str, Any] = {}
        exec(source[start:end], namespace)
        return source, namespace["catalog_contract"]

    def test_aliyun_observe_catalog_tripwire_fails_on_undeclared_model(self) -> None:
        """The CN host holds the live plugin credentials, so it needs the BWG
        client-model-catalog contract: admission passes a model no lane owns
        through with none of that lane's caps, so a published name the manifest
        never declared must fail observe instead of serving silently."""
        source, contract = self._aliyun_observe_catalog_contract()
        observe_part = source.split("$applyScript = @'", 1)[0]
        check_at = observe_part.index('issues.append("catalog_undeclared:"')
        self.assertLess(check_at, observe_part.index("raise SystemExit(1)", check_at))
        self.assertIn("catalog_contract expected_count=", observe_part)

        manifest: dict[str, Any] = {
            "providers": [
                {
                    "name": "zhipu-plan",
                    "models": [{"name": "glm-5.3-flash", "alias": "glm-5.3-flash"}],
                },
                {"name": "ai.input.im", "models": [{"name": "gpt-6-astra"}]},
            ],
            "oauth_model_aliases": {
                "workbuddy-provider": [
                    {"name": "glm-5.3-flash", "alias": "glm-5.3-flash-wb"}
                ]
            },
            "plugin_routes": [
                {
                    "provider": "workbuddy-provider",
                    "models": ["deepseek-v4.1-flash", "glm-5.3-flash", "hy4flash"],
                }
            ],
        }
        live = ["deepseek-v4.1-flash", "glm-5.3-flash", "glm-5.3-flash-wb", "hy4flash"]

        # The published set on 2026-12-12: every name declared, nothing to report.
        expected, undeclared, missing = contract(manifest, {"zhipu-plan"}, live)
        self.assertEqual(
            expected,
            {"glm-5.3-flash", "deepseek-v4.1-flash", "glm-5.3-flash-wb", "hy4flash"},
        )
        self.assertEqual(undeclared, [])
        self.assertEqual(missing, [])

        # A plugin credential lands and a name the manifest never declared shows up.
        _, undeclared, _ = contract(
            manifest, {"zhipu-plan"}, [*live, "undeclared-model"]
        )
        self.assertEqual(undeclared, ["undeclared-model"])

        # The plugin publishes glm-5.3-flash under its -wb alias only; the bare
        # name belongs to zhipu, so neither may stand in for the other.
        _, undeclared, missing = contract(
            manifest,
            {"zhipu-plan"},
            ["glm-5.3-flash-wb", "deepseek-v4.1-flash", "hy4flash"],
        )
        self.assertEqual(undeclared, [])
        self.assertEqual(missing, ["glm-5.3-flash"])
        _, undeclared, _ = contract(
            manifest, {"zhipu-plan"}, [*live, "glm-5.3-flash-intl"]
        )
        self.assertEqual(undeclared, ["glm-5.3-flash-intl"])

        # A provider this host does not carry contributes nothing to the expected set.
        expected, undeclared, _ = contract(manifest, set(), [])
        self.assertEqual(
            expected, {"deepseek-v4.1-flash", "glm-5.3-flash-wb", "hy4flash"}
        )
        self.assertEqual(undeclared, [])

    def test_aliyun_observe_reports_enabled_plugin_the_manifest_does_not_declare(
        self,
    ) -> None:
        """A new check reports before it enforces: the line is printed ahead of
        the exit and never feeds the drift list."""
        source = (ROOT / "scripts" / "cpa_aliyun_guardrails.ps1").read_text(
            encoding="utf-8"
        )
        observe_part = source.split("$applyScript = @'", 1)[0]
        report_at = observe_part.index('print(f"plugin_contract undeclared_enabled=')
        self.assertLess(report_at, observe_part.index("raise SystemExit(1)", report_at))
        self.assertIn('plugin.get("enabled") is True', observe_part)
        self.assertNotIn('issues.append("plugin_undeclared', observe_part)

    def test_aliyun_observe_reports_cross_plugin_bare_name_ownership_collision(
        self,
    ) -> None:
        """Detect live bare-name collisions (e.g. traework publishing a bare WorkBuddy pin)
        as observe-before-enforce telemetry without failing existing flat catalog checks."""
        source = (ROOT / "scripts" / "cpa_aliyun_guardrails.ps1").read_text(
            encoding="utf-8"
        )
        start = source.index("def catalog_contract(")
        end = source.index("\ncfg = yaml.safe_load(", start)
        namespace: dict[str, Any] = {}
        exec(source[start:end], namespace)
        ownership_drift = namespace["catalog_ownership_drift"]

        observe_part = source.split("$applyScript = @'", 1)[0]
        report_at = observe_part.index('print(f"catalog_ownership mismatched=')
        self.assertLess(report_at, observe_part.index("raise SystemExit(1)", report_at))
        self.assertNotIn('issues.append("catalog_ownership', observe_part)

        manifest: dict[str, Any] = {
            "pooled_aliases": [],
            "providers": [
                {"name": "zhipu-plan", "models": [{"name": "glm-5.3-flash"}]},
            ],
            "oauth_model_aliases": {
                "workbuddy-provider": [
                    {"name": "glm-5.3-flash", "alias": "glm-5.3-flash-wb"}
                ],
                "traework-provider": [
                    {"name": "deepseek-v4.1-flash", "alias": "deepseek-v4.1-flash-trae"}
                ],
            },
            "plugin_routes": [
                {
                    "provider": "workbuddy-provider",
                    "models": [
                        "deepseek-v4.1-flash",
                        "deepseek-v4.1-flash-1214",
                        "glm-5.3-flash",
                    ],
                },
                {
                    "provider": "traework-provider",
                    "models": ["deepseek-v4.1-flash"],
                },
            ],
        }
        published_entries = [
            {"id": "glm-5.3-flash", "owned_by": "zhipu-plan"},
            {"id": "glm-5.3-flash-wb", "owned_by": "workbuddy-provider"},
            {"id": "deepseek-v4.1-flash", "owned_by": "workbuddy-provider"},
            {"id": "deepseek-v4.1-flash-trae", "owned_by": "traework-provider"},
            # Collision: traework dynamically claims bare deepseek-v4.1-flash-1214
            {"id": "deepseek-v4.1-flash-1214", "owned_by": "traework-provider"},
        ]
        self.assertEqual(
            ownership_drift(manifest, {"zhipu-plan"}, published_entries),
            [
                "deepseek-v4.1-flash-1214:owned_by=traework-provider,expected=workbuddy-provider"
            ],
        )
        # Pooled aliases are explicitly allowed to resolve to either owner.
        manifest["pooled_aliases"] = ["deepseek-v4.1-flash-1214"]
        self.assertEqual(
            ownership_drift(manifest, {"zhipu-plan"}, published_entries),
            [],
        )

    def test_auth_time_does_not_trigger_forced_refresh_when_iat_absent(self) -> None:
        header = (
            base64.urlsafe_b64encode(b'{"alg":"RS256"}').rstrip(b"=").decode("ascii")
        )
        # Access token without iat, only stale auth_time from 10 days ago.
        at_payload = (
            base64.urlsafe_b64encode(
                json.dumps(
                    {
                        "auth_time": int(self.now - 10 * 86400),
                        "exp": int(self.now + 25 * 86400),
                        "sid": "sid1234567890",
                        "jti": "atjti1234567890",
                    }
                ).encode("utf-8")
            )
            .rstrip(b"=")
            .decode("ascii")
        )
        # Refresh token carries a recent iat (2h ago).
        rt_payload = (
            base64.urlsafe_b64encode(
                json.dumps(
                    {
                        "iat": int(self.now - 2 * 3600),
                        "exp": int(self.now + 28 * 86400),
                        "sid": "sid1234567890",
                        "jti": "rtjti1234567890",
                    }
                ).encode("utf-8")
            )
            .rstrip(b"=")
            .decode("ascii")
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "workbuddy-11112222-noiat.json"
            path.write_text(
                json.dumps(
                    {
                        "type": "workbuddy-provider",
                        "disabled": False,
                        "auth": {
                            "accessToken": f"{header}.{at_payload}.sig",
                            "refreshToken": f"{header}.{rt_payload}.sig",
                        },
                    }
                ),
                encoding="utf-8",
            )
            item = self.mod.assess_auth_file(
                path, self.now, lead_seconds=7 * 86400, max_age_seconds=16 * 3600
            )
            self.assertEqual(item.decision, "skip")
            self.assertEqual(item.reason, "fresh")
            self.assertEqual(item.sid_prefix, "sid12345")
            self.assertEqual(item.rt_fp, "rtjti1234567")
            self.assertEqual(item.at_fp, "atjti1234567")

    def test_rate_limit_429_aborts_remaining_accounts_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_auth(
                root, "workbuddy-00000001-a.json", access_exp_offset_days=1.0
            )
            self._write_auth(
                root, "workbuddy-00000002-b.json", access_exp_offset_days=2.0
            )
            key_file = root / "mgmt.key"
            key_file.write_text("SECRET_KEY_123", encoding="utf-8")
            if os.name != "nt":
                os.chmod(key_file, 0o600)

            posts: list[Any] = []
            lines: list[str] = []

            def fake_mgmt(
                base_url: str,
                key: str,
                method: str,
                path: str,
                body: dict[str, Any] | None,
                timeout: float,
                headers: dict[str, str] | None = None,
            ) -> tuple[int, Any]:
                if method == "GET" and path == "/v8/management/plugins":
                    return 200, PLUGIN_LIST_RESPONSE
                if method == "GET":
                    return 200, {
                        "files": [
                            {
                                "name": "workbuddy-00000001-a.json",
                                "auth_index": "idx-a",
                            },
                            {
                                "name": "workbuddy-00000002-b.json",
                                "auth_index": "idx-b",
                            },
                        ]
                    }
                posts.append(body)
                return 200, {
                    "results": [
                        {
                            "auth_index": "idx-a",
                            "status": "failed",
                            "detail": "refresh rejected (HTTP 429): Bearer secret.tok eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4In0.sig",
                        }
                    ]
                }

            rc = self.mod.run_keepalive(
                auth_dir=root,
                management_key_file=key_file,
                management_url="http://127.0.0.1:8317",
                lead_days=7,
                max_per_run=5,
                delay_seconds=0.0,
                timeout_seconds=10.0,
                apply=True,
                now_ts=self.now,
                mgmt_request=fake_mgmt,
                sleep_fn=lambda _: None,
                emit=lines.append,
            )
            self.assertEqual(rc, 1)
            self.assertEqual(posts, [{"auth_index": "idx-a"}])
            joined = "\n".join(lines)
            self.assertIn("status=rate_limited_abort", joined)
            self.assertIn("aborted=1", joined)
            self.assertIn("deferred=1", joined)
            self.assertNotIn("secret.tok", joined)
            self.assertNotIn("eyJhbGciOiJSUzI1NiJ9", joined)

    def test_pre_refresh_disk_change_skips_duplicate_refresh_and_post_rotation_logged(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p_a = self._write_auth(
                root, "workbuddy-00000001-a.json", access_exp_offset_days=1.0
            )
            p_b = self._write_auth(
                root, "workbuddy-00000002-b.json", access_exp_offset_days=2.0
            )
            key_file = root / "mgmt.key"
            key_file.write_text("SECRET_KEY_123", encoding="utf-8")
            if os.name != "nt":
                os.chmod(key_file, 0o600)

            posts: list[Any] = []
            lines: list[str] = []

            def fake_mgmt(
                base_url: str,
                key: str,
                method: str,
                path: str,
                body: dict[str, Any] | None,
                timeout: float,
                headers: dict[str, str] | None = None,
            ) -> tuple[int, Any]:
                if method == "GET" and path == "/v8/management/plugins":
                    return 200, PLUGIN_LIST_RESPONSE
                if method == "GET":
                    return 200, {
                        "files": [
                            {
                                "name": "workbuddy-00000001-a.json",
                                "auth_index": "idx-a",
                            },
                            {
                                "name": "workbuddy-00000002-b.json",
                                "auth_index": "idx-b",
                            },
                        ]
                    }
                posts.append(body)
                # Simulate plugin rotating p_a on disk, and host concurrently
                # rotating p_b before p_b's turn arrives.
                self._write_auth(
                    root,
                    p_a.name,
                    access_exp_offset_days=28.0,
                    refresh_exp_offset_days=30.0,
                    access_iat_offset_hours=0.0,
                )
                self._write_auth(
                    root,
                    p_b.name,
                    access_exp_offset_days=28.0,
                    refresh_exp_offset_days=30.0,
                    access_iat_offset_hours=0.0,
                )
                return 200, {
                    "results": [{"auth_index": "idx-a", "status": "refreshed"}]
                }

            rc = self.mod.run_keepalive(
                auth_dir=root,
                management_key_file=key_file,
                management_url="http://127.0.0.1:8317",
                lead_days=7,
                max_per_run=5,
                delay_seconds=0.0,
                timeout_seconds=10.0,
                apply=True,
                now_ts=self.now,
                mgmt_request=fake_mgmt,
                sleep_fn=lambda _: None,
                emit=lines.append,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(posts, [{"auth_index": "idx-a"}])
            joined = "\n".join(lines)
            self.assertIn("rt_rotated=yes at_rotated=yes", joined)
            self.assertIn("reason=changed_since_scan", joined)
            self.assertIn("refreshed=1 failed=0 deferred=0 skipped=1", joined)

    def test_aliyun_guardrails_projects_cn_payload_workbuddy_state_and_integrity_gate(
        self,
    ) -> None:
        source = (ROOT / "scripts/cpa_aliyun_guardrails.ps1").read_text(
            encoding="utf-8"
        )
        fn_start = source.index("def expected_cn_payload(routes_manifest):")
        fn_end = source.index("\nroutes_manifest = json.loads(", fn_start)
        ns: dict[str, Any] = {}
        exec(source[fn_start:fn_end], ns)  # noqa: S102
        routes_manifest = json.loads(
            (ROOT / "scripts/remote/cpa_provider_routes.json").read_text(
                encoding="utf-8"
            )
        )
        payload = ns["expected_cn_payload"](routes_manifest)
        override_models = [rule["models"][0]["name"] for rule in payload["override"]]
        self.assertEqual(
            override_models,
            [
                "deepseek-v4.1-flash-wb",
                "glm-5.3-flash",
                "glm-5.3-flash-wb",
                "kimi-k3.2-flash-wb",
                "minimax-m3.1-flash-wb",
            ],
        )
        self.assertTrue(
            all(
                rule["models"][0]["from-protocol"] == "responses"
                and rule["params"] == {'messages.#(role=="developer")#.role': "system"}
                for rule in payload["override"]
            )
        )
        filter_models = [rule["models"][0]["name"] for rule in payload["filter"]]
        self.assertEqual(
            filter_models,
            ["glm-5.3-flash", "glm-5.3-flash-trae", "glm-5.3-flash-wb"],
        )
        self.assertEqual(payload["replace"], [])

        # Observe checks requests.payload, workbuddy-oauth persistence, and CN integrity gate.
        self.assertIn('issues.append("requests.payload")', source)
        self.assertIn('issues.append("traework-provider.settings")', source)
        self.assertIn('issues.append("workbuddy-oauth.state_persisted")', source)
        self.assertIn("admission_cn_integrity=OK", source)
        self.assertIn("traework_keepalive_observe=", source)
        self.assertIn(
            '"active_ping_enabled": trae_cfg.get("active_ping_enabled")', source
        )
        # Apply installs the startup integrity gate drop-in.
        self.assertIn("ADMISSION_CN_INTEGRITY_GATE_INSTALLED", source)
        self.assertIn(
            "ExecStartPre=/usr/local/libexec/cpa-admission-cn-integrity-check", source
        )
        self.assertIn(
            r"TRAE_RATELIMIT_PATTERN='exceeded the rate limit|error code=4011|\bcode[=:]4011\b'",
            source,
        )

    def test_http_error_body_is_preserved_for_rate_limit_detection(self) -> None:
        import email.message
        import io
        import urllib.error
        from unittest import mock

        err = urllib.error.HTTPError(
            "http://127.0.0.1:8317/v8/management/plugins",
            500,
            "Internal Server Error",
            email.message.Message(),
            io.BytesIO(b'{"error":"upstream 429 rate limit exceeded"}'),
        )
        fake_opener = mock.MagicMock()
        fake_opener.open.side_effect = err
        with mock.patch.object(self.mod, "_loopback_opener", return_value=fake_opener):
            status, payload = self.mod.default_mgmt_request(
                "http://127.0.0.1:8317",
                "SECRET",
                "POST",
                "/v8/management/plugins",
                {"auth_index": "idx-a"},
                5.0,
            )
        self.assertEqual(status, 500)
        self.assertIn("rate limit", str(payload.get("error", "")))
        self.assertTrue(
            self.mod._is_rate_limited(status, "unknown", str(payload.get("error", "")))
        )


if __name__ == "__main__":
    unittest.main()
