"""Local target configuration, profile selection and authentication precedence."""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any, cast

from .contracts import APP_CONFIG_DIR, MIN_PORT, MAX_PORT
from . import windows_acl

APP_CONFIG_FILE = "target.json"
SOURCE_ROOT = Path(__file__).resolve().parents[1]
CONFIG_FILE_NAME = APP_CONFIG_FILE


def coerce_port(value: Any, *, context: str) -> int:
    """Normalize a port value and fail fast on invalid input."""

    def invalid(got: Any) -> ValueError:
        return ValueError(
            f"{context}: port must be an integer {MIN_PORT}-{MAX_PORT}, got {got!r}."
        )

    if isinstance(value, bool):
        raise invalid(value)
    if isinstance(value, int):
        port = value
    elif isinstance(value, str) and value.strip().isdigit():
        port = int(value.strip())
    else:
        raise invalid(value)
    if not MIN_PORT <= port <= MAX_PORT:
        raise invalid(port)
    return port


def _cli_password_arg(args: Any) -> str | None:
    password = getattr(args, "password", None)
    return password if isinstance(password, str) and password else None


def cli_key_arg(args: Any) -> str | None:
    key = getattr(args, "key", None)
    return key.strip() if isinstance(key, str) and key.strip() else None


def allow_agent_arg(args: Any) -> bool:
    return bool(getattr(args, "allow_agent", False))


def password_stdin_arg(args: Any) -> bool:
    return bool(getattr(args, "password_stdin", False))


def has_direct_auth_arg(args: Any) -> bool:
    """Whether the CLI names its own SSH authentication source."""
    return bool(
        allow_agent_arg(args)
        or _cli_password_arg(args) is not None
        or password_stdin_arg(args)
        or cli_key_arg(args) is not None
    )


def parse_socks5_proxy(
    proxy: Any,
    *,
    context: str,
) -> tuple[str, int] | None:
    """Parse and validate a SOCKS5 proxy specification.

    Accepts ``"host:port"``, ``"host"``, or ``{"host": ..., "port": ...}``;
    returns ``None`` when ``proxy`` is ``None``. IPv6 literals must use the
    object form.
    """
    if proxy is None:
        return None
    if isinstance(proxy, str):
        text = proxy.strip()
        if not text:
            raise ValueError(f"{context}: 'socks5' must not be an empty string.")
        if re.search(r"[\s\x00-\x1f\x7f]", text):
            raise ValueError(
                f"{context}: 'socks5' must not contain whitespace or control characters."
            )
        host, sep, port_text = text.rpartition(":")
        if sep and host.count(":") == 0:
            host = host.strip()
            if not host:
                raise ValueError(
                    f"{context}: 'socks5' host part must not be empty "
                    "in 'host:port' form."
                )
            return host, coerce_port(port_text.strip(), context=f"{context} socks5")
        if ":" in text and text.count(":") > 1:
            raise ValueError(
                f"{context}: 'socks5' IPv6 literals must use the "
                '{"host": ..., "port": ...} object form.'
            )
        return text, 1080
    if isinstance(proxy, dict):
        unknown = set(proxy) - {"host", "port"}
        if unknown:
            raise ValueError(
                f"{context}: unsupported socks5 fields: "
                + ", ".join(sorted(str(field) for field in unknown))
            )
        proxy_host = proxy.get("host")
        if not isinstance(proxy_host, str) or not proxy_host.strip():
            raise ValueError(f"{context}: 'socks5.host' must be a non-empty string.")
        if re.search(r"[\s\x00-\x1f\x7f]", proxy_host):
            raise ValueError(
                f"{context}: 'socks5.host' must not contain whitespace or controls."
            )
        port = coerce_port(proxy.get("port", 1080), context=f"{context} socks5")
        parsed_host = proxy_host.strip()
        if any(char in parsed_host for char in "[]/"):
            raise ValueError(
                f"{context}: 'socks5.host' must be a bare host without brackets "
                "or path separators."
            )
        return parsed_host, port
    raise ValueError(
        f"{context}: 'socks5' must be 'host:port' or an object with host/port."
    )


def resolve_socks5_proxy(
    entry: dict[str, Any],
    *,
    profile_name: str,
) -> tuple[str, int] | None:
    """Resolve the optional profile ``socks5`` tunnel endpoint."""
    return parse_socks5_proxy(entry.get("socks5"), context=f"Profile '{profile_name}'")


def resolve_cli_socks5_override(
    args: Any,
) -> tuple[bool, tuple[str, int] | None]:
    """Resolve an explicit CLI ``--socks5`` or ``--no-socks5`` override."""
    no_socks5 = bool(getattr(args, "no_socks5", False))
    raw_socks5 = getattr(args, "socks5", None)
    if no_socks5:
        if isinstance(raw_socks5, str):
            raise ValueError("CLI --socks5 and --no-socks5 cannot be used together.")
        return True, None
    if isinstance(raw_socks5, str):
        return True, parse_socks5_proxy(raw_socks5, context="CLI --socks5")
    return False, None


def resolve_jump_name(
    entry: dict[str, Any],
    *,
    profile_name: str,
) -> str | None:
    """Resolve the optional profile ``jump`` SSH jump-host profile reference."""
    jump = entry.get("jump")
    if jump is None:
        return None
    if not isinstance(jump, str) or not jump.strip():
        raise ValueError(
            f"Profile '{profile_name}': 'jump' must be a non-empty string."
        )
    jump_name = jump.strip()
    if jump_name == profile_name:
        raise ValueError(
            f"Profile '{profile_name}': 'jump' must not reference its own profile."
        )
    return jump_name


def resolve_cli_jump_override(args: Any) -> tuple[bool, str | None]:
    """Resolve an explicit CLI ``--jump`` or ``--no-jump`` override."""
    no_jump = bool(getattr(args, "no_jump", False))
    raw_jump = getattr(args, "jump", None)
    if no_jump:
        if isinstance(raw_jump, str):
            raise ValueError("CLI --jump and --no-jump cannot be used together.")
        return True, None
    if isinstance(raw_jump, str):
        if not raw_jump.strip():
            raise ValueError("CLI --jump must not be an empty string.")
        return True, raw_jump.strip()
    return False, None


def has_cli_auth_override(args: Any) -> bool:
    return has_direct_auth_arg(args)


def has_complete_direct_target(args: Any) -> bool:
    """A CLI host/user pair without a profile credential merge."""
    return bool(
        isinstance(args.host, str)
        and args.host.strip()
        and isinstance(args.user, str)
        and args.user.strip()
    )


def resolve_auth_for_entry(
    entry: dict[str, Any],
    args: Any,
    *,
    config_dir: Path | None = None,
) -> tuple[str | None, str | None]:
    """Resolve password/key after applying CLI authentication overrides."""
    cli_key = cli_key_arg(args)
    if cli_key is not None:
        return None, cli_key

    cli_password = _cli_password_arg(args)
    if cli_password is not None:
        return cli_password, None

    if password_stdin_arg(args):
        return None, None

    if allow_agent_arg(args):
        return None, None

    profile_key = _resolve_key(entry, config_dir=config_dir)
    if profile_key is not None:
        return None, profile_key
    return _resolve_password(entry), None


def load_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    assert_private_target_config(path)
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise ValueError(f"Unable to read config file: {path}: {exc}") from exc
    except UnicodeError as exc:
        raise ValueError(
            f"Invalid encoding in config file: {path}; expected UTF-8."
        ) from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in config file: {path}") from exc
    if not isinstance(config, dict):
        raise ValueError("Config root must be a JSON object.")
    return cast(dict[str, Any], config)


def _ensure_windows_private_dacl(path: Path) -> None:
    """Delegate to the stable ACL seam; the facade keeps test patch targets."""
    windows_acl._ensure_windows_private_dacl(path, _tighten_windows_dacl)


def _tighten_windows_dacl(path: Path) -> int | None:
    return windows_acl._tighten_windows_dacl(path)


def assert_private_target_config(path: Path) -> None:
    """Fail closed rather than reading a target other users can access."""
    if str(path).startswith("<"):
        return
    # Every config actually loaded through this seam carries credentials, no
    # matter what the caller named it. The old filename check meant
    # "--config C:\Users\Public\prod.json" skipped the symlink, ACL and mode
    # checks entirely, contradicting this function's own contract.
    if not _is_credential_config(path):
        return
    if not path.exists():
        # Nothing exists yet, so nothing can be exposed. The caller's own
        # "config not found" error is the right diagnostic; reporting a privacy
        # failure here would misdirect the operator.
        return
    try:
        if path.is_symlink():
            raise ValueError(
                f"Refusing target config accessible through a symlink: {path}"
            )
        if os.name == "nt":
            _ensure_windows_private_dacl(path)
        elif stat.S_IMODE(path.stat(follow_symlinks=False).st_mode) & 0o077:
            raise ValueError(
                f"Refusing target config accessible to other users: {path}"
            )
    except OSError as exc:
        raise ValueError(
            f"Unable to verify target config privacy ({type(exc).__name__}); repair its permissions first."
        ) from exc


def _is_credential_config(path: Path) -> bool:
    """Decide which local files this privacy gate must guard.

    Only the checked-in repository template is exempt. An explicit
    ``--config`` may use any name, including ``target.example.json`` in another
    directory, and that file still carries profile credentials.
    """
    try:
        candidate = path.expanduser().resolve(strict=False)
        template = (SOURCE_ROOT / "target.example.json").resolve(strict=False)
    except OSError:
        # An unresolvable path is not trusted as a template.
        return True
    return candidate != template


def app_config_dir() -> Path:
    """Resolve the one local-state directory every profile/config path derives from.

    ``user_config_path()``, ``maintenance.config.default_policy_path()`` and the
    known_hosts store all hang off this root, so the platform rule lives here
    once instead of being restated per consumer.
    """
    if os.name == "nt":
        base_dir = os.environ.get("APPDATA")
        if base_dir:
            return Path(base_dir) / APP_CONFIG_DIR
    return Path.home() / ".config" / APP_CONFIG_DIR


def user_config_path() -> Path:
    return app_config_dir() / APP_CONFIG_FILE


def initialise_user_config(path: Path) -> Path:
    """Create the template without exposing future credentials to the directory."""
    path = path.expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return path
    template = {
        "profiles": {
            "example": {
                "host": "YOUR_VPS_IP",
                "port": 22,
                "user": "root",
                # The value is an environment variable name, not a credential.
                "password_env": "VPS_EXAMPLE_PASSWORD",  # nosec B105
            }
        },
        "default": "example",
    }
    try:
        # O_EXCL sits inside the try so a concurrent creator losing the race
        # (or a third party creating between the exists() check and here)
        # surfaces as the same normalized config error, not a bare
        # FileExistsError traceback without path context.
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return path
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write((json.dumps(template, indent=2) + "\n").encode("utf-8"))
        if os.name == "nt":
            _ensure_windows_private_dacl(path)
        else:
            os.chmod(path, stat.S_IMODE(0o600))
    except Exception as exc:
        with suppress(OSError):
            path.unlink()
        raise ValueError(
            f"Unable to create a private target config at {path}; "
            f"use a local NTFS/user-profile directory ({type(exc).__name__})."
        ) from exc
    return path


def resolve_default_config_path(script_dir: Path) -> Path | None:
    """Prefer user-local override, then legacy repo-local config."""
    candidates = (
        user_config_path(),
        script_dir / "target.json",
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def resolve_entry_config_path(config_arg: str | None) -> Path | None:
    """Entry-point config discovery shared by the launcher CLIs.

    An explicit ``--config``/``--target-config`` argument wins; otherwise fall
    back to the user-local default (then the legacy repo-local file). Returns
    ``None`` when no config exists; callers own their CLI-specific error.
    """
    if config_arg:
        return Path(config_arg).expanduser()
    return resolve_default_config_path(SOURCE_ROOT)


def _profile_strict_override(entry: dict[str, Any], profile_name: str) -> bool | None:
    """Type-checked read of a profile's ``strict_host_key_checking`` field.

    Returns None when the profile leaves the field unset and the bool value
    otherwise; anything other than a strict bool is a configuration error.
    """
    profile_strict = entry.get("strict_host_key_checking")
    if profile_strict is not None and type(profile_strict) is not bool:
        raise ValueError(
            f"Profile '{profile_name}': 'strict_host_key_checking' must be a boolean."
        )
    return profile_strict


def build_connect_namespace(
    entry: dict[str, Any],
    *,
    profile_name: str,
    base_args: argparse.Namespace,
    config_dir: Path,
    strict_host_key_checking: bool,
    profiles: dict[str, Any] | None = None,
    jump_chain: tuple[str, ...] = (),
) -> argparse.Namespace:
    """Build the ``connect_with_retry()`` argument namespace for one entry.

    ``base_args`` carries the caller's auth overrides (password/key/agent);
    the single-host CLI passes its parsed args, batch fans out per profile,
    and the maintenance inventory uses a no-override base namespace.

    ``profiles`` is the config's profile table and is required to resolve a
    ``jump`` reference into a fully built nested connect namespace; the
    connection layer then opens the target through that jump session. The
    jump leg always authenticates with the jump profile's own credentials,
    so target-leg CLI auth overrides never leak into it.
    """
    password, key = resolve_auth_for_entry(entry, base_args, config_dir=config_dir)
    # A profile may only TIGHTEN the caller's policy. The field used to be
    # accepted by validate_profile() and never read, so "strict_host_key_checking:
    # false" silently kept strict verification (and true gave a false sense of a
    # pin). Weakening stays an explicit CLI opt-out.
    profile_strict = _profile_strict_override(entry, profile_name)
    if profile_strict is not None:
        strict_host_key_checking = strict_host_key_checking or profile_strict
    has_socks5_override, cli_socks5 = resolve_cli_socks5_override(base_args)
    socks5_proxy = (
        cli_socks5
        if has_socks5_override
        else resolve_socks5_proxy(entry, profile_name=profile_name)
    )
    has_jump_override, cli_jump = resolve_cli_jump_override(base_args)
    jump_name = (
        cli_jump
        if has_jump_override
        else resolve_jump_name(entry, profile_name=profile_name)
    )
    jump_namespace: argparse.Namespace | None = None
    if jump_name is not None:
        if socks5_proxy is not None:
            raise ValueError(
                f"Profile '{profile_name}': 'jump' and 'socks5' "
                "cannot be combined on one connection."
            )
        jump_entry = profiles.get(jump_name) if isinstance(profiles, dict) else None
        if not isinstance(jump_entry, dict):
            raise ValueError(
                f"Profile '{profile_name}': jump target '{jump_name}' is not a "
                "defined profile."
            )
        if jump_name in jump_chain:
            chain = " -> ".join((*jump_chain, profile_name, jump_name))
            raise ValueError(f"Profile jump chain must not cycle: {chain}.")
        jump_namespace = build_connect_namespace(
            jump_entry,
            profile_name=jump_name,
            base_args=argparse.Namespace(password=None, key=None, allow_agent=False),
            config_dir=config_dir,
            strict_host_key_checking=strict_host_key_checking,
            profiles=profiles,
            jump_chain=(*jump_chain, profile_name),
        )
    return argparse.Namespace(
        host=cast(str, entry["host"]).strip(),
        port=coerce_port(entry.get("port", 22), context=f"Profile '{profile_name}'"),
        user=cast(str, entry["user"]).strip(),
        password=password,
        key=key,
        allow_agent=allow_agent_arg(base_args),
        strict_host_key_checking=strict_host_key_checking,
        socks5=socks5_proxy,
        jump=jump_namespace,
    )


def _resolve_password(entry: dict[str, Any]) -> str | None:
    """Resolve the profile password.

    ``password_env`` wins when set: an unset or empty variable is a hard
    configuration error (fail closed), never a silent fallback to the
    plaintext ``password`` field.
    """
    env_name = entry.get("password_env")
    if env_name:
        env_name = cast(str, env_name).strip()
        pw = os.environ.get(env_name)
        if not pw:
            raise ValueError(f"Environment variable '{env_name}' is not set or empty.")
        return pw
    password = entry.get("password")
    return password if isinstance(password, str) else None


def _resolve_key(
    entry: dict[str, Any], *, config_dir: Path | None = None
) -> str | None:
    """Resolve SSH key path, optionally relative to config directory."""
    key = entry.get("key")
    if not isinstance(key, str):
        return None
    key_text = key.strip()
    if not key_text:
        return None
    key_path = Path(key_text).expanduser()
    if config_dir is not None and not key_path.is_absolute():
        return str(config_dir / key_path)
    return str(key_path)


def validate_profile(
    entry: dict[str, Any],
    name: str,
    *,
    require_auth: bool = True,
    require_identity: bool = True,
) -> None:
    if not isinstance(entry, dict):
        raise ValueError(f"Profile '{name}' must be an object.")
    host = entry.get("host")
    if require_identity and (not isinstance(host, str) or not host.strip()):
        raise ValueError(f"Profile '{name}': 'host' is required and must be a string.")
    coerce_port(entry.get("port", 22), context=f"Profile '{name}'")
    user = entry.get("user")
    if require_identity and (not isinstance(user, str) or not user.strip()):
        raise ValueError(f"Profile '{name}': 'user' is required and must be a string.")
    password = entry.get("password")
    password_env = entry.get("password_env")
    key = entry.get("key")

    if password is not None and (not isinstance(password, str) or not password):
        raise ValueError(f"Profile '{name}': 'password' must be a non-empty string.")
    if password_env is not None and (
        not isinstance(password_env, str) or not password_env.strip()
    ):
        raise ValueError(
            f"Profile '{name}': 'password_env' must be a non-empty string."
        )
    if key is not None and (not isinstance(key, str) or not key.strip()):
        raise ValueError(f"Profile '{name}': 'key' must be a non-empty string.")
    unknown_fields = set(entry) - {
        "host",
        "port",
        "user",
        "password",
        "password_env",
        "key",
        "socks5",
        "jump",
        # Consumed by build_connect_namespace(): it may only tighten the
        # caller's policy, never weaken it.
        "strict_host_key_checking",
    }
    if unknown_fields:
        raise ValueError(
            f"Profile '{name}': unsupported fields: "
            + ", ".join(sorted(str(field) for field in unknown_fields))
        )

    if require_auth:
        has_auth = password is not None or password_env is not None or key is not None
        if not has_auth:
            raise ValueError(
                f"Profile '{name}': no auth method. Set 'password', 'password_env', or 'key'."
            )
    if (
        resolve_jump_name(entry, profile_name=name) is not None
        and resolve_socks5_proxy(entry, profile_name=name) is not None
    ):
        raise ValueError(
            f"Profile '{name}': 'jump' and 'socks5' cannot be combined on one profile."
        )
    resolve_socks5_proxy(entry, profile_name=name)


def _print_available_profiles(profiles: dict[str, Any], names: list[str]) -> None:
    print("Available VPS profiles:")
    for i, n in enumerate(names, 1):
        p = profiles[n]
        print(
            f"  {i}. {n} "
            f"({p.get('user', '?')}@{p.get('host', '?')}:{p.get('port', 22)})"
        )


def _read_profile_choice() -> str:
    try:
        return input("Select VPS (number or name): ").strip()
    except (KeyboardInterrupt, EOFError):
        print()
        raise ValueError("Cancelled.") from None


def _resolve_profile_choice(
    choice: str,
    profiles: dict[str, Any],
    names: list[str],
) -> str:
    if not choice:
        raise ValueError("No profile selected.")
    if choice.isdigit():
        idx = int(choice)
        if 1 <= idx <= len(names):
            return names[idx - 1]
        raise ValueError(f"Number out of range: {idx}")
    if choice in profiles:
        return choice
    raise ValueError(f"Unknown profile: {choice}")


def _select_interactive_profile(profiles: dict[str, Any]) -> str:
    names = list(profiles)
    _print_available_profiles(profiles, names)
    return _resolve_profile_choice(_read_profile_choice(), profiles, names)


def select_profile(
    profiles: dict[str, Any],
    default_name: str | None,
    requested_name: str | None,
) -> str:
    if requested_name:
        if requested_name not in profiles:
            raise ValueError(
                f"Unknown profile '{requested_name}'. Available: {', '.join(profiles)}"
            )
        return requested_name

    if default_name:
        if default_name not in profiles:
            raise ValueError(
                f"Default profile '{default_name}' not found. "
                f"Available: {', '.join(profiles)}"
            )
        return default_name

    if len(profiles) == 1:
        return next(iter(profiles))

    stdin_is_interactive = bool(getattr(sys.stdin, "isatty", lambda: False)())
    if not stdin_is_interactive:
        raise ValueError(
            "Multiple profiles found and no default/profile selected. "
            "Pass --profile or set 'default' in target.json. "
            f"Available: {', '.join(profiles)}"
        )

    return _select_interactive_profile(profiles)


def _select_config_entry(
    config: dict[str, Any],
    requested_profile: str | None,
) -> tuple[str, dict[str, Any]]:
    if "profiles" not in config:
        if requested_profile is not None:
            raise ValueError(
                "Explicit --profile requires a named profiles configuration."
            )
        return "(root)", config

    profiles = config["profiles"]
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError("'profiles' must be a non-empty object.")
    profiles = cast(dict[str, Any], profiles)
    default_name = config.get("default")
    if default_name is not None and not isinstance(default_name, str):
        raise ValueError("'default' must be a string when set.")
    name = select_profile(profiles, default_name, requested_profile)
    return name, cast(dict[str, Any], profiles[name])


def apply_config(args: argparse.Namespace) -> None:
    """Merge config file into CLI args (CLI takes precedence)."""
    has_socks5_override, cli_socks5 = resolve_cli_socks5_override(args)
    if has_socks5_override:
        args.socks5 = cli_socks5
    has_jump_override, cli_jump = resolve_cli_jump_override(args)
    if not has_jump_override:
        args.jump = None

    direct_target_complete = bool(
        has_complete_direct_target(args) and has_cli_auth_override(args)
    )
    if args.config is None and args.profile is None and direct_target_complete:
        if cli_jump is not None:
            # A direct CLI target has no profiles table to resolve the jump
            # profile against; failing here beats a raw string leaking into
            # the connection layer as if it were a built namespace.
            raise ValueError(
                "--jump requires a config with a 'profiles' table; direct "
                "CLI targets cannot resolve jump profiles."
            )
        return

    default_config = resolve_default_config_path(SOURCE_ROOT)
    config_path = args.config or (str(default_config) if default_config else None)
    if not config_path:
        return

    config_file = Path(config_path).expanduser()
    config = load_config(config_file)
    name, entry = _select_config_entry(config, args.profile)
    profiles_table = config.get("profiles")

    cli_key = cli_key_arg(args)
    cli_has_auth_override = has_cli_auth_override(args)
    explicit_direct_target = (
        has_complete_direct_target(args)
        and isinstance(args.host, str)
        and args.host.strip() != cast(str, entry.get("host", "")).strip()
    )

    validate_profile(
        entry,
        name,
        require_auth=not cli_has_auth_override,
        require_identity=not explicit_direct_target,
    )

    if args.host is None:
        args.host = cast(str, entry["host"]).strip()
    elif (
        isinstance(args.host, str)
        and args.host.strip() != cast(str, entry["host"]).strip()
        and (args.user is None or not has_direct_auth_arg(args))
    ):
        # A CLI --host override must not inherit any profile credential field.
        # An explicit direct authentication source is required; unrelated
        # profile fields such as socks5 or host-key policy may still apply.
        raise ValueError(
            f"--host {args.host.strip()} differs from profile '{name}' host "
            f"{cast(str, entry['host']).strip()}; refusing to reuse the "
            "profile's user or credentials. Set a profile for that host or "
            "provide --user plus --password-stdin/--key."
        )

    args.socks5 = (
        cli_socks5
        if has_socks5_override
        else resolve_socks5_proxy(entry, profile_name=name)
    )
    profile_strict = _profile_strict_override(entry, name)
    # A profile may tighten the caller's host-key policy, but never weaken an
    # explicit CLI setting. Parser-created namespaces default to strict mode;
    # small callers and tests may omit the field, so preserve that same
    # default when merging a config file.
    args.strict_host_key_checking = bool(
        getattr(args, "strict_host_key_checking", True)
    ) or bool(profile_strict)

    jump_name = (
        cli_jump if has_jump_override else resolve_jump_name(entry, profile_name=name)
    )
    args.jump = None
    if jump_name is not None:
        jump_entry = (
            profiles_table.get(jump_name) if isinstance(profiles_table, dict) else None
        )
        if not isinstance(jump_entry, dict):
            raise ValueError(
                f"Jump target '{jump_name}' is not a defined profile in {config_file}."
            )
        # The jump leg authenticates with the jump profile's own credentials;
        # a fresh no-override namespace keeps target-leg CLI auth isolated.
        args.jump = build_connect_namespace(
            jump_entry,
            profile_name=jump_name,
            base_args=argparse.Namespace(password=None, key=None, allow_agent=False),
            config_dir=config_file.parent,
            strict_host_key_checking=args.strict_host_key_checking,
            profiles=profiles_table,
            jump_chain=(name,),
        )
        if args.socks5 is not None:
            raise ValueError(
                f"Profile '{name}': 'jump' and 'socks5' cannot be combined."
            )

    if args.port is None:
        args.port = coerce_port(entry.get("port", 22), context=f"Profile '{name}'")
    else:
        args.port = coerce_port(args.port, context="CLI --port")

    if args.user is None:
        args.user = cast(str, entry["user"]).strip()
    explicit_auth = has_direct_auth_arg(args)
    profile_password, profile_key = resolve_auth_for_entry(
        entry,
        args,
        config_dir=config_file.parent,
    )
    if getattr(args, "password", None) is None and not explicit_auth:
        args.password = profile_password
    if cli_key is not None:
        args.key = cli_key
    elif getattr(args, "key", None) is None and not explicit_auth:
        args.key = profile_key
