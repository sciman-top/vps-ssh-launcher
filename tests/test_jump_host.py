"""Profile-level SSH jump host: config resolution and channel dispatch."""

from __future__ import annotations

import argparse
import json
import unittest
import unittest.mock
from types import SimpleNamespace
from typing import Any

from vps_ssh_launcher import cli
from vps_ssh_launcher import connection
from vps_ssh_launcher import config as target_config
from launcher_fakes import FakeParamikoModule, FakeSSHClient, patch_attr


def _no_override_base() -> argparse.Namespace:
    return argparse.Namespace(password=None, key=None, allow_agent=False)


def _jump_config(tmp: str) -> str:
    from pathlib import Path

    config_path = Path(tmp) / "target.json"
    config_path.write_text(
        json.dumps(
            {
                "profiles": {
                    "target": {
                        "host": "203.0.113.10",
                        "port": 22,
                        "user": "root",
                        "password": "target-pw",
                        "jump": "hop",
                    },
                    "hop": {
                        "host": "198.51.100.7",
                        "port": 29712,
                        "user": "root",
                        "password": "hop-pw",
                    },
                },
                "default": "target",
            }
        ),
        encoding="utf-8",
    )
    return str(config_path)


class ResolveJumpNameTests(unittest.TestCase):
    def test_absent_field_returns_none(self) -> None:
        self.assertIsNone(target_config.resolve_jump_name({}, profile_name="p"))

    def test_valid_reference_returns_name(self) -> None:
        self.assertEqual(
            target_config.resolve_jump_name({"jump": " hop "}, profile_name="p"),
            "hop",
        )

    def test_empty_string_rejected(self) -> None:
        with self.assertRaises(ValueError):
            target_config.resolve_jump_name({"jump": "  "}, profile_name="p")

    def test_non_string_rejected(self) -> None:
        with self.assertRaises(ValueError):
            target_config.resolve_jump_name({"jump": 29712}, profile_name="p")

    def test_self_reference_rejected(self) -> None:
        with self.assertRaises(ValueError):
            target_config.resolve_jump_name({"jump": "p"}, profile_name="p")

    def test_validate_profile_accepts_jump(self) -> None:
        target_config.validate_profile(
            {"host": "h", "user": "u", "password": "p", "jump": "hop"},
            "p",
        )

    def test_validate_profile_rejects_jump_and_socks5_together(self) -> None:
        with self.assertRaises(ValueError):
            target_config.validate_profile(
                {
                    "host": "h",
                    "user": "u",
                    "password": "p",
                    "jump": "hop",
                    "socks5": "127.0.0.1:10808",
                },
                "p",
            )


class NamespaceCarryingTests(unittest.TestCase):
    def _entry(self) -> dict[str, Any]:
        return {
            "host": "203.0.113.10",
            "port": 22,
            "user": "root",
            "password": "target-pw",
            "jump": "hop",
        }

    def _hop_entry(self) -> dict[str, Any]:
        return {
            "host": "198.51.100.7",
            "port": 29712,
            "user": "root",
            "password": "hop-pw",
        }

    def test_build_connect_namespace_nests_jump_credentials(self) -> None:
        ns = target_config.build_connect_namespace(
            self._entry(),
            profile_name="target",
            base_args=_no_override_base(),
            config_dir=target_config.SOURCE_ROOT,
            strict_host_key_checking=True,
            profiles={"target": self._entry(), "hop": self._hop_entry()},
        )
        self.assertEqual(ns.socks5, None)
        jump = ns.jump
        self.assertIsNotNone(jump)
        self.assertEqual(jump.host, "198.51.100.7")
        self.assertEqual(jump.port, 29712)
        self.assertEqual(jump.user, "root")
        self.assertEqual(jump.password, "hop-pw")
        # The jump leg carries no further jump and its own namespace stays
        # clean of target-leg credentials.
        self.assertIsNone(jump.jump)
        self.assertNotEqual(jump.password, ns.password)

    def test_build_connect_namespace_without_jump_has_none(self) -> None:
        ns = target_config.build_connect_namespace(
            self._hop_entry(),
            profile_name="hop",
            base_args=_no_override_base(),
            config_dir=target_config.SOURCE_ROOT,
            strict_host_key_checking=True,
        )
        self.assertIsNone(ns.jump)

    def test_missing_jump_target_rejected(self) -> None:
        with self.assertRaises(ValueError):
            target_config.build_connect_namespace(
                self._entry(),
                profile_name="target",
                base_args=_no_override_base(),
                config_dir=target_config.SOURCE_ROOT,
                strict_host_key_checking=True,
                profiles={"target": self._entry()},
            )

    def test_jump_chain_cycle_rejected(self) -> None:
        entry = self._entry()
        hop = self._hop_entry()
        hop["jump"] = "target"
        with self.assertRaisesRegex(ValueError, "cycle"):
            target_config.build_connect_namespace(
                entry,
                profile_name="target",
                base_args=_no_override_base(),
                config_dir=target_config.SOURCE_ROOT,
                strict_host_key_checking=True,
                profiles={"target": entry, "hop": hop},
            )

    def test_cli_no_jump_override_disables_profile_jump(self) -> None:
        ns = target_config.build_connect_namespace(
            self._entry(),
            profile_name="target",
            base_args=argparse.Namespace(
                password=None, key=None, allow_agent=False, no_jump=True
            ),
            config_dir=target_config.SOURCE_ROOT,
            strict_host_key_checking=True,
            profiles={"target": self._entry(), "hop": self._hop_entry()},
        )
        self.assertIsNone(ns.jump)

    def test_cli_jump_override_replaces_profile_jump(self) -> None:
        ns = target_config.build_connect_namespace(
            self._entry(),
            profile_name="target",
            base_args=argparse.Namespace(
                password=None, key=None, allow_agent=False, jump="hop"
            ),
            config_dir=target_config.SOURCE_ROOT,
            strict_host_key_checking=True,
            profiles={"target": self._entry(), "hop": self._hop_entry()},
        )
        self.assertIsNotNone(ns.jump)

    def test_cli_socks5_override_with_profile_jump_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "cannot be combined"):
            target_config.build_connect_namespace(
                self._entry(),
                profile_name="target",
                base_args=argparse.Namespace(
                    password=None,
                    key=None,
                    allow_agent=False,
                    socks5="127.0.0.1:10808",
                ),
                config_dir=target_config.SOURCE_ROOT,
                strict_host_key_checking=True,
                profiles={"target": self._entry(), "hop": self._hop_entry()},
            )


class ApplyConfigJumpTests(unittest.TestCase):
    def test_apply_config_resolves_jump_namespace(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            config_path = _jump_config(tmp)
            args = argparse.Namespace(
                host=None,
                port=None,
                user=None,
                config=config_path,
                profile="target",
                password=None,
                key=None,
                allow_agent=False,
            )
            target_config.apply_config(args)
            self.assertEqual(args.host, "203.0.113.10")
            jump = args.jump
            self.assertIsNotNone(jump)
            self.assertEqual(jump.host, "198.51.100.7")
            self.assertEqual(jump.port, 29712)
            self.assertEqual(jump.password, "hop-pw")

    def test_apply_config_without_jump_sets_none(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            config_path = _jump_config(tmp)
            args = argparse.Namespace(
                host=None,
                port=None,
                user=None,
                config=config_path,
                profile="hop",
                password=None,
                key=None,
                allow_agent=False,
            )
            target_config.apply_config(args)
            self.assertIsNone(args.jump)

    def test_cli_no_jump_disables_profile_jump(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            config_path = _jump_config(tmp)
            parser = cli.build_parser()
            args = parser.parse_args(
                ["--config", config_path, "--profile", "target", "--no-jump", "check"]
            )
            target_config.apply_config(args)
            self.assertIsNone(args.jump)

    def test_cli_jump_and_no_jump_are_mutually_exclusive(self) -> None:
        parser = cli.build_parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(["--jump", "hop", "--no-jump", "check"])

    def test_direct_target_with_jump_rejected(self) -> None:
        parser = cli.build_parser()
        args = parser.parse_args(
            [
                "--host",
                "203.0.113.10",
                "--user",
                "root",
                "--password-stdin",
                "--jump",
                "hop",
                "check",
            ]
        )
        with self.assertRaisesRegex(ValueError, "profiles"):
            target_config.apply_config(args)

    def test_unknown_jump_target_rejected_at_apply(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            config_path = _jump_config(tmp)
            parser = cli.build_parser()
            args = parser.parse_args(
                [
                    "--config",
                    config_path,
                    "--profile",
                    "target",
                    "--jump",
                    "missing",
                    "check",
                ]
            )
            with self.assertRaisesRegex(ValueError, "missing"):
                target_config.apply_config(args)


class ConnectClientJumpDispatchTests(unittest.TestCase):
    def test_connect_client_recurses_through_jump_namespace(self) -> None:
        # The target args carry a built jump namespace for the hop host. The
        # recursion must open the TCP socket to the JUMP endpoint, proving the
        # nested namespace drove a real connect_client call.
        args = SimpleNamespace(
            host="203.0.113.10",
            port=22,
            user="root",
            password="target-pw",
            key=None,
            allow_agent=False,
            strict_host_key_checking=True,
            socks5=None,
            jump=SimpleNamespace(
                host="198.51.100.7",
                port=29712,
                user="root",
                password="hop-pw",
                key=None,
                allow_agent=False,
                strict_host_key_checking=True,
                socks5=None,
                jump=None,
            ),
        )
        with unittest.mock.patch.object(
            connection.socket,
            "create_connection",
            side_effect=OSError("stop before SSH handshake"),
        ) as create_connection:
            with self.assertRaises(OSError):
                connection.connect_client(args)
        create_connection.assert_called_once_with(
            ("198.51.100.7", 29712), timeout=connection.CONNECT_TIMEOUT
        )

    def test_connect_client_opens_direct_tcpip_channel_over_jump(self) -> None:
        target_host, target_port = "203.0.113.10", 29712
        open_channel_calls: list[tuple[Any, ...]] = []
        connect_calls: list[dict[str, Any]] = []
        channels: list[Any] = []

        class FakeJumpTransport:
            def open_channel(
                self,
                kind: str,
                destination: tuple[str, int],
                origin: tuple[str, int],
                *,
                timeout: float,
            ) -> Any:
                open_channel_calls.append((kind, destination, origin, timeout))
                channel = SimpleNamespace(
                    close=lambda: None,
                    setsockopt=lambda *_args: None,
                )
                channels.append(channel)
                return channel

            def set_keepalive(self, _interval: int) -> None:
                pass

        fake_tcp_sock = SimpleNamespace(
            close=lambda: None,
            setsockopt=lambda *_args: None,
        )
        args = SimpleNamespace(
            host=target_host,
            port=target_port,
            user="root",
            password="target-pw",
            key=None,
            allow_agent=False,
            strict_host_key_checking=True,
            socks5=None,
            jump=SimpleNamespace(
                host="198.51.100.7",
                port=29712,
                user="root",
                password="hop-pw",
                key=None,
                allow_agent=False,
                strict_host_key_checking=True,
                socks5=None,
                jump=None,
            ),
        )
        with patch_attr(
            connection.socket, "create_connection", return_value=fake_tcp_sock
        ) as create_connection:
            with patch_attr(
                connection, "_load_paramiko", return_value=FakeParamikoModule
            ):
                with patch_attr(
                    FakeSSHClient,
                    "connect",
                    side_effect=lambda **kwargs: connect_calls.append(kwargs),
                ):
                    with patch_attr(
                        FakeSSHClient,
                        "get_transport",
                        side_effect=lambda: FakeJumpTransport(),
                    ):
                        client = connection.connect_client(args)

        self.assertIsInstance(client, FakeSSHClient)
        self.assertEqual(
            open_channel_calls,
            [
                (
                    "direct-tcpip",
                    (target_host, target_port),
                    ("127.0.0.1", 0),
                    connection.CONNECT_TIMEOUT,
                )
            ],
        )
        # Only the jump leg dialed TCP; the target leg rode the channel.
        create_connection.assert_called_once_with(
            ("198.51.100.7", 29712), timeout=connection.CONNECT_TIMEOUT
        )
        # Leg order: the jump SSH session connected first (over the TCP
        # socket), then the target SSH session over the forwarded channel.
        self.assertEqual(len(connect_calls), 2)
        self.assertIs(connect_calls[0]["sock"], fake_tcp_sock)
        self.assertIs(connect_calls[1]["sock"], channels[0])

    def test_connect_client_rejects_jump_and_socks5_together(self) -> None:
        args = SimpleNamespace(
            host="203.0.113.10",
            port=22,
            user="root",
            password="pw",
            key=None,
            allow_agent=False,
            strict_host_key_checking=True,
            socks5=("127.0.0.1", 10808),
            jump=SimpleNamespace(
                host="198.51.100.7",
                port=29712,
                user="root",
                password="hop-pw",
                key=None,
                allow_agent=False,
                strict_host_key_checking=True,
                socks5=None,
                jump=None,
            ),
        )
        with self.assertRaisesRegex(ValueError, "cannot be combined"):
            connection.connect_client(args)


if __name__ == "__main__":
    unittest.main()
