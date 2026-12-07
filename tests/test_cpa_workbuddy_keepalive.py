"""Tests for low-frequency near-expiry WorkBuddy CN token keepalive."""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "scripts" / "remote" / "cpa_workbuddy_keepalive.py"
CRON_SCRIPT_PATH = ROOT / "scripts" / "cpa_workbuddy_keepalive_cron.ps1"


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
            sleeps: list[float] = []
            lines: list[str] = []

            def fake_mgmt(
                base_url: str,
                key: str,
                method: str,
                path: str,
                body: dict[str, Any] | None,
                timeout: float,
            ) -> tuple[int, Any]:
                requests_seen.append((method, path, body))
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
                    ("GET", "/v0/management/auth-files", None),
                    (
                        "POST",
                        "/v0/management/plugins/workbuddy-provider/keepalive",
                        {"auth_index": "idx-b"},
                    ),
                    (
                        "POST",
                        "/v0/management/plugins/workbuddy-provider/keepalive",
                        {"auth_index": "idx-a"},
                    ),
                ],
            )
            self.assertEqual(sleeps, [3.5])
            joined = "\n".join(lines)
            self.assertIn("refreshed=1 failed=1 deferred=1", joined)
            self.assertNotIn("SUPER_SECRET_MGMT_KEY", joined)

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
            ) -> tuple[int, Any]:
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


if __name__ == "__main__":
    unittest.main()
