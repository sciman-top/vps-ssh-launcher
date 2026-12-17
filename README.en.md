# vps-ssh-launcher

<p align="center">
  <strong>⚡ Windows-First High-Performance SSH Launcher · Declarative VPS Maintenance Control Plane · Production-Grade AI Gateway Guardrails</strong>
</p>

<p align="center">
  <a href="README.md">中文文档</a> | <a href="#-why-vps-ssh-launcher">Features</a> | <a href="#-quick-start">Quick Start</a> | <a href="#-core-architecture">Architecture</a> | <a href="#-declarative-vps-maintenance-control-plane-vps-maint">Control Plane</a> | <a href="#-production-grade-ai-gateway-guardrails-cpa">AI Gateway Guardrails</a> | <a href="#-runbook-navigation">Runbooks</a>
</p>

> **This English mirror is intentionally narrower.** It keeps the launcher,
> the `vps-maint` control plane and infrastructure operations in English;
> the AI-gateway deep water (429 triage, admission lanes, quarantine) and
> the anti-blocking hardening lanes are documented in the authoritative
> [README.md](README.md) only. Do not operate the gateway or the hardening
> lanes from this file.

<p align="center">
  <img src="https://img.shields.io/badge/Platform-Windows%20%7C%20Linux-0078D6?logo=windows" alt="Platform">
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python" alt="Python">
  <img src="https://img.shields.io/badge/PowerShell-7%2B-5391FE?logo=powershell" alt="PowerShell">
  <img src="https://img.shields.io/badge/SSH%20Core-Paramiko%205.x-green" alt="Paramiko">
  <img src="https://img.shields.io/badge/Code%20Style-Ruff-black?logo=ruff" alt="Ruff">
  <img src="https://img.shields.io/badge/Type%20Check-Mypy-blue" alt="Mypy">
  <img src="https://img.shields.io/badge/Security-Bandit-red" alt="Bandit">
</p>

---

## 📖 Introduction

`vps-ssh-launcher` is a Windows-first, cross-platform **Python/PowerShell SSH launcher, declarative VPS maintenance control plane, and production-grade AI gateway (CLIProxyAPI) guardrail stack**.

It is engineered to solve common pain points when managing Linux VPS fleets from Windows: escaping chaos across CMD/PowerShell, fragile credential boundaries, collateral damage during bulk concurrent executions, lack of declarative rollback guarantees, and the notorious "429 Rate Limit mystery" and account-risk problems when running high-concurrency AI API gateways.

> [!TIP]
> **Three Distinct Product Boundaries**:
> 1. **Universal SSH Launcher**: Eliminates Windows quote/escaping hell via file-level clean transport (`-CommandFile`), SOCKS5 tunneling, idle/hard timeouts, and safe allowlist-only concurrent diagnostics (`-RunAll`).
> 2. **Declarative VPS Maintenance Control Plane (`vps-maint`)**: Follows a strict `State -> Inventory -> Plan -> Apply -> Receipt` closed loop in SQLite, with exact binary/image digest pinning, host fact fingerprint drift detection, and automated atomic rollback.
> 3. **AI Gateway Guardrails & Scheduling (CPA)**: Built for production CLIProxyAPI deployments, featuring 4-tier 429 smart failure triage, 4 physically isolated admission lanes with model-level circuit breaking, zero-downtime reversible account quarantine, and host-wide mutual exclusion lock protection.

---

## ✨ Why vps-ssh-launcher?

Targeting everyday Linux VPS operations and AI gateway setups, `vps-ssh-launcher` provides out-of-the-box engineering solutions:

| Ops Pain Point | Traditional Challenges | vps-ssh-launcher Solution |
| --- | --- | --- |
| **Windows Command "Escaping Hell"** | CMD / PowerShell quotes, pipes (`\|`), `&&`, and newlines frequently break during SSH forwarding | **Native `-CommandFile` Support**: Write complex shell scripts to local UTF-8 files; built-in Base64 / chunked transport streams them cleanly to the remote host without escaping issues |
| **Credential Leaks & Accidental Damage** | Config files accidentally committed to Git; bulk concurrent operations taking down multiple servers at once | **Physical Credential Isolation + Strict Readonly Allowlist**: Real credentials live exclusively in local `%APPDATA%`; operations default to readonly probes; `-RunAll` concurrent mode permits only allowlisted diagnostic commands; proxy-stack changes on `zz`/`bwg` run serially with automated connectivity verification before advancing, while CPA upgrades on `aliyun`/`bwg` require explicit manual confirmation |
| **Non-Deterministic Upgrades & Lack of Rollbacks** | Relying on one-click scripts blindly; unable to rollback when environments change or configs conflict | **Declarative Maintenance Control Plane (`vps-maint`)**: SQLite-backed state tracking, mandatory version / container image SHA-256 pinning, pre-apply host fact fingerprint verification, and fully automated atomic rollback on failure |
| **AI Gateway & Multi-Account "429 Mystery"** | Client receives 429; impossible to tell if it's local throttling, Nginx rate limits, queue timeouts, or upstream capacity bans | **4-Tier 429 Smart Failure Triage**: Pinpoints root cause by analyzing request wait budgets and access logs; 4 physically isolated Admission Lanes prevent single-model overload from cascading |
| **High-Value OAuth Account Ban & Contagion** | Testing new models or traffic spikes leading to the ban of your sole ChatGPT/Claude/Gemini account | **Zero-Downtime Reversible Account Quarantine**: Safely isolates high-risk accounts from routing catalogs with zero downtime while preserving credentials, preventing aggressive retries from triggering collateral bans |
| **Multi-Task Crontab Conflicts & Overwrites** | Automated scripts clashing, or third-party tools wiping crontab during cert renewals | **System-Wide Distributed Lock + `/etc/cron.d/`**: Unified `/run/vps-ssh-launcher-maintenance.lock` (flock); all scheduled tasks live in isolated `/etc/cron.d/` units, completely immune to crontab overwrites |

---

## 🏛️ Core Architecture

```text
+---------------------------------------------------------------------------------+
|                         Local Host (Windows / Linux)                            |
|                                                                                 |
|  +-----------------------+  +-------------------------+  +-------------------+  |
|  |  Universal Launcher   |  |   Declarative Control   |  |   CPA Gateway     |  |
|  |                       |  |   Plane (vps-maint)     |  |   Guardrails      |  |
|  |  • run.cmd            |  |  • Inventory (Readonly) |  |  • 429 Triage     |  |
|  |  • connect.ps1        |  |  • Plan (Fingerprint)   |  |  • Risk Audit     |  |
|  |  • -CommandFile       |  |  • Apply (Pin/Rollback) |  |  • Lane Admission |  |
|  |  • -RunAll (Safe)     |  |  • Receipts (SQLite)    |  |  • Quarantine     |  |
|  +-----------+-----------+  +------------+------------+  +---------+---------+  |
|              |                           |                         |            |
|              +---------------------------+-------------------------+            |
|                                          |                                      |
|                       Local Auth: %APPDATA%/target.json                         |
|                       Paramiko 5.x / SOCKS5 / SSH Agent                         |
+------------------------------------------+--------------------------------------+
                                           |  Encrypted SSH (Base64/Chunked)
                                           v
+---------------------------------------------------------------------------------+
|                              Remote Linux VPS                                   |
|                                                                                 |
|    [ Unified Maintenance Lock: /run/vps-ssh-launcher-maintenance.lock (flock) ] |
|                                                                                 |
|  +---------------------------+  +---------------------+  +-------------------+  |
|  | Core Services             |  | AI Gateway (CPA)    |  | Scheduled Tasks   |  |
|  | • Xray / sing-box         |  | • Nginx (TLS 8443)  |  | (/etc/cron.d/)    |  |
|  | • Docker Compose Stacks   |  | • Admission (8318)  |  | • Kernel Updates  |  |
|  | • v2ray-agent (Pinned)    |  | • CPA Daemon (8317) |  | • Monthly Apt     |  |
|  +---------------------------+  +---------------------+  +-------------------+  |
+---------------------------------------------------------------------------------+
```

### Module Boundaries & Implementation Matrix

The SSH core is strictly separated by responsibility. Existing commands, exit codes, and the `ssh_tool.py` entrypoint remain backward-compatible.
New code imports from corresponding capability modules directly; public re-exports in `cli.py` preserve legacy Python callers.
Package initialization loads only shared contracts, deferring CLI loading until `main()` is called.
Launcher unit tests align with modules: `test_config.py` / `test_connection.py` / `test_execution.py` / `test_batch.py` map to the four capability modules; `test_ssh_tool.py` retains CLI parsing, `main()`, and compatibility surfaces. Shared fakes and patch helpers reside in `tests/launcher_fakes.py`.

| Target File | Responsibility | Verification on Changes |
| --- | --- | --- |
| `vps_ssh_launcher/contracts.py` | Defaults, exit codes, remote client protocols | Verify all consumers and compatibility |
| `vps_ssh_launcher/config.py` | Local config, profile selection, auth resolution | Config errors, CLI overrides, relative key paths |
| `vps_ssh_launcher/connection.py` | SSH lifecycle, host keys, retry logic | Strict trust, failure cleanup, transient retry only |
| `vps_ssh_launcher/socks5.py` | SOCKS5 CONNECT handshake and failure cleanup | IPv4/IPv6/domain, truncated replies, SSH stream alignment |
| `vps_ssh_launcher/safe_files.py` | Private atomic file primitives for maintenance state and receipts | Atomic write/replace in `tests/test_safe_files.py` |
| `vps_ssh_launcher/execution.py` | Command execution, stdout/stderr drain, timeout caps | Dual streams, UTF-8 chunking, idle/total timeout |
| `vps_ssh_launcher/batch.py` | Readonly admission, concurrency cap, per-host aggregation | Write rejection, output limits, failure classification |
| `vps_ssh_launcher/cli.py` | Argument parsing, action dispatch, terminal exit codes | CLI compatibility, entrypoint error mapping |
| `vps_ssh_launcher/windows_acl.py` | Windows DACL inspection and tightening for private local credential files | ACL refusal, inherited-permission tightening, public target load |
| `vps_ssh_launcher/platform_utils.py` / `scripts/audit_cli.py` | Shared terminal-encoding adapter; never imported by remote runtimes | CP936 output survives, CLI compatibility, standalone audit import |
| `vps_ssh_launcher/maintenance_cli.py` | `vps-maint` arguments, action dispatch, output and the apply entry lock | CLI flows in `tests/test_maintenance.py` |
| `vps_ssh_launcher/maintenance/commands.py` | Shared policy, target, integration admission and exit-code constants for maintenance commands | Policy/profile scope, missing target, pre-integration refusal |
| `vps_ssh_launcher/maintenance/apply.py` | Apply orchestration: outcome adjudication, busy reconciliation, attempt accounting, interrupted receipts | Apply state machine in `tests/test_maintenance.py` |
| `vps_ssh_launcher/maintenance/workflow.py` | Validate one host's plan, run adapters, persist each transition | Connect failure, result markers, adapter interruption, client close |
| `vps_ssh_launcher/maintenance/` | Policy, inventory, planner, state, adapters, receipts | Plan / execution / rollback in `tests/test_maintenance.py` |
| `vps_ssh_launcher/maintenance/resources.py` | Unified resource registry: pin validation, plan build | Resource config -> plan -> execution workflow |
| `vps_ssh_launcher/maintenance/fingerprint.py` | Canonical JSON and inventory identity fingerprints, without SSH | Volatile telemetry stays out; listener changes require a new plan |
| `vps_ssh_launcher/maintenance/planner.py` / `transitions.py` / `models.py` | Plan building, state transitions, and the status contract | Profile scope, unknown status rejection, monotonic terminal states |
| `vps_ssh_launcher/maintenance/state.py` / `state_store.py` / `state_codec.py` | Plan persistence facade, private SQLite storage, and JSON/row validation | Historical plan compatibility, rewind refusal, private database |
| `vps_ssh_launcher/maintenance/state_automation.py` | Automation attempt ledger, remote-start markers, busy recovery, and refunds | Attempt accounting, busy recovery, receipt state |
| `vps_ssh_launcher/maintenance/inventory_protocol.py` | Fixed remote probe, fact allowlist, and bounded decoding | Probe output, unknown-field dropping, fingerprint boundary |
| `vps_ssh_launcher/maintenance/xray.py` / `docker.py` | Resource-specific pin schema, upgrade logic, rollback | Resource plan, execution, failure recovery |
| `vps_ssh_launcher/windows_ctypes.py` | Lazily loaded Windows ctypes API so the Linux config entrypoint stays importable | Cross-platform import, native ACL calls, error mapping |
| `vps_ssh_launcher/maintenance/pins.py` / `adapters.py` | Shared pin validation / registry dispatch & verdict | Unknown resource rejection, success/rollback markers |
| `scripts/cpa_bwg_guardrails.ps1` | CPA admission, template loading, hash projection | PowerShell parsing, source drift, parameter stability |
| `scripts/remote/cpa-guardrail-*.sh` | Doctor, apply, path rotation, OAuth deactivation/quarantine | Bash syntax, template loading, fixture tests |
| `scripts/launcher_transport.py` | Local bootstrap transport shared by the audit tools: argv budget, payload encoding, `ssh_tool.py` argument order | Oversized payloads fail locally, both encodings, projected host runtimes must not import it |
| `scripts/dependency_audit.py` | Snapshot the packages installed in the gate interpreter and audit them (`pip-audit --no-deps`); bootstrap tooling and the editable project are excluded | `-RunDependencyAudit` covers dev and transitive packages, not just `requirements.txt` |
| `scripts/lib/project_environment.ps1` | Windows process environment, Python resolution, the user-data root (`Get-LauncherUserDataRoot` / `Resolve-LauncherUserDataPath`) and the shared remote transport | Path parity in `test_launcher_user_data.py`, transport contract in `test_ci_meta.py` |
| `scripts/` and `scripts/remote/` | Local ops entrypoints and byte-deployed remote runtimes | Domain tests in `tests/`, projection manifest |

### Working-tree line endings (measured)

`core.autocrlf=true` on this Windows checkout writes some `eol=lf` files with CRLF bytes.
**Do not** "fix" that by changing `.gitattributes`:

- `Path.read_text()` and `git show` both apply universal-newline translation, so multi-line
  assertions in docs and tests are unaffected;
- only byte-reading paths are exposed (projection, `sha256sum`), and those already normalize to
  LF or are re-checked-out before use;
- to make a local worktree agree with the attributes, run `git checkout -- <path>` per file; it
  produces no content diff.

Add Python subpackages under `vps_ssh_launcher/` with an `__init__.py`; package discovery
is restricted to that prefix. Inspect the built wheel when adding modules. Keep CLI
argument/output handling in the entrypoint and remote execution in the maintenance workflow;
plan status transitions live in `maintenance.transitions.updated_plan()` with the
legacy import re-exported by `planner`. Shared maintenance
policy/target/integration admission belongs in `maintenance/commands.py`; the
Windows ACL module has no configuration or SSH semantics.

Tests prefer behaviour over source text. A string assertion against a `.ps1` or shell
script (`assertIn` on `read_text()`) is only acceptable when the slice cannot be proven
behaviourally, and it must be paired with at least one behavioural check: run the fragment,
stub `Invoke-LauncherRemoteCommand`/`ssh_tool.py`, or execute the real entrypoint. Literal-only
assertions pass through refactors they should catch and miss the regressions they exist for;
the `pwsh`/`subprocess` companions in `tests/test_cpa_guardrails_script.py` are the template.

---

## ⚡ Quick Start

```powershell
.\run.cmd
```

On first run, a configuration template will be automatically created at `%APPDATA%\vps-ssh-launcher\target.json`. Fill in your server details and run again:

```powershell
# Connectivity probe
.\run.cmd -Profile example

# Execute remote single-line command
.\run.cmd -Profile example -Command "uname -a"
```

> [!NOTE]
> `run.cmd` is a short alias for `connect.cmd`. The end-to-end invocation chain is:
> ```text
> run.cmd -> connect.cmd -> connect.ps1 -> ssh_tool.py -> vps_ssh_launcher/cli.py
> ```

### Eliminating Windows Escaping Hell: `-CommandFile`

Never paste complex shell commands directly into CMD arguments. Write your remote shell script into a UTF-8 file and pass its path.
The file content can freely include pipes, `&&`, nested quotes, and multiline scripts. Built-in Base64 / chunked transport streams it losslessly to the remote host:

```powershell
@'
printf '%s\n' "quoted" | grep quoted && echo 'done'
'@ | Set-Content -LiteralPath .\remote-command.sh -Encoding utf8NoBOM

.\run.cmd -Profile example -CommandFile .\remote-command.sh
```

When using `connect.ps1` directly, pass `-CommandFile <path>`. `-CommandFile` and `-Command` are mutually exclusive. Simple single-line commands can still use `-Command`.

### Timeouts & Long Command Protection

- `--command-timeout <seconds>` (default `60`): Idle timeout. Enforced during command submission; once output begins, acts as "idle timeout without output" and renews automatically upon receiving data; `0` disables idle timeout.
- `--command-hard-timeout <seconds>` (default `0`): Absolute maximum duration calculated from command submission; `0` disables hard timeout.
- Silent long-running commands (e.g. slow model generation, heavy compilations) must explicitly increase or set timeouts to `0`, otherwise they will be terminated locally after 60 seconds.

---

## ⚙️ Configuration & Security Model

### Search Order & Physical Isolation

1. `%APPDATA%\vps-ssh-launcher\target.json` (**Primary source of truth**, immune to accidental Git commits)
2. Repository root `target.json` (Retained for legacy compatibility only)

### Configuration Example (`target.json`)

```json
{
  "profiles": {
    "example": {
      "host": "YOUR_VPS_IP",
      "port": 22,
      "user": "root",
      "password_env": "VPS_EXAMPLE_PASSWORD",
      "socks5": "127.0.0.1:10808"
    }
  },
  "default": "example"
}
```

### Credentials & Security Standards

> [!IMPORTANT]
> Never commit or log real `target.json`, plaintext passwords, private key files, tokens, subscription URLs, or sensitive command output in code, documentation, or Pull Requests.

- **Multiple Authentication Methods**: Supports environment variable `password_env`, local `password`, private key path `key`, runtime `-Key`, and `-AllowAgent` (SSH Agent). Runtime parameters override profile configurations. Relative key paths resolve against the config file directory.
- **Safe Pipeline Input**: Supports `--password-stdin` to read a password line from stdin, completely preventing plaintext passwords from appearing in process listings.
- **SOCKS5 Tunnel Integration**: Supports `socks5` field (e.g. `"127.0.0.1:10808"` or `{"host": "::1", "port": 1080}`). When configured, SSH connects through the SOCKS5 proxy while host key verification and `known_hosts` remain strictly bound to the real destination address.
- **Host Key Verification**: The CLI and `connect.ps1` enforce strict verification by default and reject unknown or changed host keys. TOFU is opt-in only through `--allow-unknown-host-key` / `-AllowUnknownHostKey`; a first-use key is persisted in the user profile directory, and later changes still fail closed.
  - **Private target configuration**: Loading a `target.json` in the user directory or legacy repository location verifies local read access; on Windows it tightens broad inherited ACEs when possible and refuses the file if privacy cannot be established. Non-default-port keys use the standard `[host]:port` form; legacy host-only entries are still honoured but are never a silent identity relaxation.

---

## 📋 CLI Parameters & Exit Codes

### Common CLI Parameters

| Parameter | Behavior |
|---|---|
| `-Config <path>` | Specify configuration file path |
| `-Profile <name>` | Select target profile |
| `-Command <text>` | Execute remote command; checks connectivity when omitted |
| `-CommandFile <path>` | Submit remote shell script from local UTF-8 file, eliminating escaping conflicts |
| `-CommandTimeout <seconds>` | Idle timeout in seconds (default `60`, `0` disables) |
| `-CommandHardTimeout <seconds>` | Absolute maximum duration in seconds (default `0`, disabled) |
| `-Key <path>` | Use specified private key |
| `--password-stdin` | Read SSH password from stdin to avoid exposing it in process listings |
| `-AllowAgent` | Use SSH Agent for authentication |
| `-StrictHostKeyChecking` | Explicitly require strict verification (already the default); mutually exclusive with `-AllowUnknownHostKey` |
| `-AllowUnknownHostKey` | Explicitly enable first-use TOFU; later key changes fail closed |
| `-RunAll` | Concurrently execute all profiles; implementation accepts only allowlisted diagnostic commands and rejects writes |
| `-AllowGlobalBootstrap` | Explicitly allow dependency installation into non-isolated Python |
| `-Verbose` | Output verbose debug logging |

### Standardized Exit Codes

| Exit Code | Meaning | Remediation |
|:---:|---|---|
| `0` | Success | Command completed normally |
| `1` | SSH Authentication Error | Check password, private key, SSH Agent, or remote permissions |
| `2` | Configuration Parsing Error | Check `target.json` syntax, missing profile, or field types |
| `3` | Connection Timeout | Check network connectivity, firewall rules, or SOCKS5 proxy status |
| `4` | Network Error | Check DNS resolution, port listening, or routing reachability |
| `5` | Local Driver / Remote Timeout / Internal Error | Check idle timeout budget or local execution pipe |
| `0-255` | Remote Command Native Exit Code | Once SSH connects, `run` passes remote exit codes directly |

After successful SSH connection, `run` returns remote exit codes `0-255` verbatim. `-RunAll` prints results and failure classifications per profile, returning the maximum exit code.

Single-host `run` streams stdout/stderr incrementally. `-RunAll` buffers up to 64K characters per stream in memory to prevent output interleaving.

### Safe Concurrent Diagnostics: `-RunAll` Allowlist

`-RunAll` restricts execution to fixed diagnostic commands: `uptime`, `uname`/`uname -a`, `df`/`df -h`/`df -Pk`,
`free`/`free -h`/`free -m`, `hostname`, `id`, `whoami`, `pwd`, `true`, `test`,
`ss -ltn`/`ss -ltnp`, `ps aux`, `docker ps`/`docker images`/`docker version`, and
`systemctl cat|is-active|is-enabled|show|status <literal-unit...>`.
All other commands must be executed via single-host `run` to prevent multi-purpose write arguments from bypassing batch boundaries.

---

## 🐍 Environment & Runtime Resolution

### Interpreter Resolution Order

1. `VPS_SSH_LAUNCHER_PYTHON`
2. `.venv\Scripts\python.exe`
3. PATH `python`

### PowerShell 7+ Requirement

`connect.cmd` requires PowerShell 7; `VPS_SSH_LAUNCHER_POWERSHELL` can specify an approved launcher, avoiding silent fallback to legacy Windows PowerShell 5.1.

### Paramiko 5.x Modern SSH Core

If Paramiko is missing or differs from the sole exact pin in `requirements-runtime.lock`, `connect.ps1` installs or upgrades it inside an isolated environment from that lock file. Verified versions are cached in `paramiko-probe.cache`.
Runtime dependencies are pinned to validated Paramiko 5.x, with distribution hashes recorded in `requirements-runtime.lock`. Paramiko 5.x deprecates insecure RSA/SHA-1 signatures and outdated KEX/GSSAPI paths.

### Development & Quality Gates

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements-dev.lock
.\.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
```

`requirements-dev.lock` is generated from `pyproject.toml` and
`requirements-dev.in`. Refresh it with
`uv pip compile pyproject.toml requirements-dev.in --all-extras --universal
--generate-hashes --output-file requirements-dev.lock` when dependency
declarations change. Keep the default annotations: they are what makes a
refreshed lock reviewable against the declarations that pulled each pin in. Refresh the runtime lock with
`uv pip compile pyproject.toml --universal --generate-hashes
--output-file requirements-runtime.lock`.

The root `requirements.txt` is retained only as a legacy `pip install -r`
entrypoint and delegates to the hashed `requirements-runtime.lock`. New
reproducible installs should use the appropriate lock file directly.

Run focused tests for fast feedback:

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_ci_meta.py tests/test_connect_entrypoints.py
```

Unified local quality gate:

```powershell
.\scripts\run_gates.ps1
```

The default `Auto` profile picks the gate from `git diff`: anything under `vps_ssh_launcher/`, `scripts/`, the entry scripts, `pyproject.toml` or the CI workflows runs the equivalent of `Full`; test-only or doc-only changes stay `Focused`; a documentation-only change just runs `git diff --check` and `scripts/check_docs.py`; a clean working tree with nothing unpushed reports `NoChanges` without repeating the full gate (unpushed commits are classified like working-tree edits); any unrecognised path falls back to `Full`. `-Profile Full` still works explicitly.

`Full` executes an installed-package import check, the catalog consistency check (`contract:catalog`), pytest, Bandit, Ruff lint/format, and Mypy. With `-RunParallel`, pytest runs once in the parallel lane; add `-ProveParallel` only when a serial recheck is needed. CI runs the static scope once, runs the full suite on Windows and Ubuntu with Python 3.11, and uses a focused launcher compatibility smoke on Python 3.13; use `-FullScope Runtime` or `-FullScope Static` when selecting one scope explicitly.

`Focused` accepts a Python file or directory. For source changes, pass the relevant tests explicitly in the same `-FocusPath` list; a single `test_*.py` runs only that file. Changes to `tests/conftest.py` or another test support module widen the behavior leg to `pytest tests` because they affect collection and fixtures. A source-only list still receives Ruff, format, and Mypy checks.

### Running the same Full gate faster

Almost all of the Full wall clock is pytest: the static legs add up to about four seconds, the suite takes four to five minutes, and 457 child-process spawns inside it account for roughly 226 of those seconds. That is the part worth compressing; dropping gate layers is not.

```powershell
.\scripts\run_gates.ps1 -Profile Full -RunParallel
```

Four workers by default (`-MaxWorkers`, 2 through 32) distributed per file with `--dist loadfile`: test files share no in-process state, only fixtures inside a file do. Parallelism changes how the suite runs, never what it asserts.

The normal parallel gate runs the suite once. Add `-ProveParallel` when you need an equivalence check: `test` runs the suite in parallel, and `test:serial-recheck` runs the same suite one process at a time and compares passed/failed/skipped/errors at the whole-test level. `test:parallel-proof` names the receipt produced by that serial recheck; it no longer runs a third copy of the full suite. Subtest assertion counts may differ, but whole-test outcomes must match.

After both runs pass, the result is recorded in `outputs/gates/receipts/parallel-proof.json`. Later `-ProveParallel` runs on the same tree reuse a matching proof receipt; ordinary `-RunParallel` runs do not require one:

```powershell
.\scripts\run_gates.ps1 -Profile Full -RunParallel -ProveParallel -ReuseReceipts
```

`-RunParallel` is a request, not a promise: without `pytest-xdist` installed the gate falls back to serial and still gives the same answer. A parallel run gives every worker its own TEMP (`outputs/gates/tmp/run-<id>/<worker>`, removed at the end), and each gate invocation gets a fresh run leaf so stale worker cleanup cannot collide with a new run.

### Reusing gate evidence

Full records receipts for the test leg and the Linux filesystem-baseline leg under `outputs/gates/receipts/*.json` (machine-local working state, never committed); the other static legs run against the current tree each time. A receipt is reused only when both the repository content hash and the gate interpreter's runtime fingerprint plus installed distributions are identical, so editing any file, changing Python/platform, or upgrading any tool invalidates it; an old receipt can never vouch for a new tree.


---

## 🎯 Declarative VPS Maintenance Control Plane (`vps-maint`)

Addressing the pitfalls of blind, unaudited, non-rollbackable one-click scripts, `vps-maint` establishes a declarative closed loop:

```text
Policy (TOML) ──> Readonly Inventory ──> Deterministic Plan (SQLite) ──> Controlled Apply ──> Redacted Receipt
```

### 1. Core Workflow & Commands

```powershell
# 1. Initialize local maintenance policy from template
Copy-Item .\maintenance.example.toml "$env:APPDATA\vps-ssh-launcher\maintenance.toml"

# 2. Collect readonly inventory facts
$env:VPS_SSH_LAUNCHER_RUN_INTEGRATION = "1"
vps-maint inventory --run-integration --target-config "$env:APPDATA\vps-ssh-launcher\target.json" --output .\inventory.json

# 3. Generate deterministic upgrade plan against target state
vps-maint --config "$env:APPDATA\vps-ssh-launcher\maintenance.toml" plan --inventory-file .\inventory.json

# 4. Review historical plans and execution state
vps-maint --config "$env:APPDATA\vps-ssh-launcher\maintenance.toml" history
```

> [!NOTE]
> Real inventory collection requires `--run-integration` and `$env:VPS_SSH_LAUNCHER_RUN_INTEGRATION = "1"`. State is persisted in `%APPDATA%\vps-ssh-launcher\maintenance.db` (SQLite), and execution receipts are written to `maintenance-receipts\` after known password, private-key, and token forms are redacted.

### 2. Host Fact Fingerprint Drift Prevention

`vps-maint apply` defaults to dry-run. Executing remote changes requires `--yes --remote-write --run-integration` under a single profile.
Prior to execution, inventory is freshly re-collected and verified against the planned **Fingerprint**:
- **Fingerprint Scope**: Covers identity facts (kernel, architecture, OS, binary SHA-256, container image digest, container lists, listening ports, service backends).
- **Telemetry Exemption**: Variable metrics (disk percentage, memory usage) are excluded from fingerprinting to avoid spurious plan invalidations.
- **Anti-Drift Guard**: Any modification in core identity facts aborts execution immediately, requiring a new plan.

### 3. Exact Pinning & Automated Rollback

- **Xray Core**: Strictly requires explicit version and binary SHA-256 pins (`Xray-linux-64.zip`); executes backup, config validation, service reload, and automated atomic rollback on failure.
- **Docker Containers**: Strictly requires absolute Compose file paths, service allowlists, and image digest pins; executes Compose config checks, health checks, digest readbacks, and rollback on failure.

Example upgrade command:

```powershell
$env:VPS_SSH_LAUNCHER_RUN_INTEGRATION = "1"
vps-maint --config "$env:APPDATA\vps-ssh-launcher\maintenance.toml" plan --live-inventory --run-integration --target-config "$env:APPDATA\vps-ssh-launcher\target.json" --profile bwg --output .\upgrade-plan.json
vps-maint --config "$env:APPDATA\vps-ssh-launcher\maintenance.toml" apply --plan-id <plan-id> --yes --remote-write --run-integration --target-config "$env:APPDATA\vps-ssh-launcher\target.json" --profile bwg
```

### 4. PowerShell Scheduled Maintenance Task

Install a daily silent observation task (`20:00`) that generates plans and local logs without executing remote changes:

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\install_vps_maintenance_task.ps1 -WhatIf
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\install_vps_maintenance_task.ps1
```

To remove the scheduled task:

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\install_vps_maintenance_task.ps1 -Remove
```

---

## 🛡️ Production-Grade AI Gateway Guardrails (CPA)

CLIProxyAPI (CPA) on BWG exposes OpenAI-compatible APIs behind Nginx TLS 8443 with high-entropy randomized capability paths:
- **Public Ingress**: Nginx (8443) terminates TLS and validates random capability paths; rate limits return standard 429 with `Retry-After`.
- **Admission Layer**: `cpa-admission.service` (listening on `127.0.0.1:8318`), mediating all upstream AI requests.
- **Core Container**: CPA container binds strictly to local `127.0.0.1:8317`, preventing external bypass.

`scripts/cpa_bwg_guardrails.ps1` provides unified management (defaulting to readonly diagnostic probes). See [CPA Gateway Runbook](docs/runbooks/cpa-gateway.md) for architectural details.

### 1. Summary Pointer

> [!IMPORTANT]
> **This section is intentionally a summary.** The authoritative, current
> documentation for the 4-tier 429 triage, the admission-lane model tables
> (truth source: `scripts/remote/cpa-admission.json`), risk/contract audits,
> quarantine boundaries and the client routing topology lives in
> [README.md](README.md) (sections CPA Guardrails) and the CPA runbooks
> below. Do not operate the gateway from this file.

Quick reference:

```powershell
# Strict readonly health check (Doctor gate)
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg

# Local desktop sidecar contract audit and verification
pwsh -NoProfile -File .\scripts\cockpit_sidecar_guardrails.ps1 -Mode Audit
pwsh -NoProfile -File .\scripts\cockpit_sidecar_guardrails.ps1 -Mode Verify

# Desktop provider config and endpoint check
.\.venv\Scripts\python.exe scripts/cockpit_provider_health.py

# Read-only per-model availability and channel status view
# (scripts/cpa_status.py; also served on-host behind the CPAMC nginx shell)
# — documented in README.md, CPA Guardrails section
```

---

## ⏰ Scheduled Tasks & Automated Operations

To prevent cron collisions and accidental crontab overwrites:
1. **System-Wide Distributed Mutex**: All scheduled tasks acquire `/run/vps-ssh-launcher-maintenance.lock` (`flock -n`), preventing concurrency conflicts.
2. **Decoupled from Root Crontab**: Tasks are installed into `/etc/cron.d/` units, completely immune to third-party scripts wiping crontab tables.

### 1. Xray / sing-box Kernel Updates (`vasma_kernel_update_cron.ps1`)

Automates weekly kernel updates with pre-execution verification of official binary SHA-256 and script fingerprints, automatically rolling back on failure:

```powershell
# 1. Readonly inspection
pwsh -NoProfile -File .\scripts\vasma_kernel_update_cron.ps1 -Profile bwg -Kernel xray

# 2. Deploy verified update task
pwsh -NoProfile -File .\scripts\vasma_kernel_update_cron.ps1 -Profile bwg -Kernel xray `
  -Version 26.3.27 -InstalledSha256 <binary-sha256> -VasmaSha256 <script-sha256> -Apply

# bwg is a dual-lane host (xray + sing-box coexist, vasma mixed mode); the
# projected cron file carries one line per wrapper at 14:20 / 14:30 UTC.
pwsh -NoProfile -File .\scripts\vasma_kernel_update_cron.ps1 -Profile bwg -Kernel sing-box `
  -Version 1.14.4 -InstalledSha256 <binary-sha256> -VasmaSha256 <script-sha256> `
  -Schedule '30 14 * * 5' -Apply
```

### 2. v2ray-agent Script Pinned Commit Updates (`v2ray_agent_script_update_cron.ps1`)

Pulls script updates strictly pegged to audited Git commits and file hashes defined in `scripts/remote/v2ray-agent-source-pin.json`:

```powershell
# 1. Read current remote script hash
pwsh -NoProfile -File .\scripts\v2ray_agent_script_update_cron.ps1 -Profile bwg

# 2. Deploy weekly cron update task (Fridays 14:40 UTC)
pwsh -NoProfile -File .\scripts\v2ray_agent_script_update_cron.ps1 -Profile bwg -InstallSha256 <fresh-sha256> -Apply
```

### 3. Monthly System Security Maintenance (`system_maintenance_cron.ps1`)

Runs security updates and housekeeping on the 1st of every month (`update` + `upgrade --with-new-pkgs` + `autoremove --purge` + 30-day journal vacuum):
- **Reboot policy**: bwg never reboots automatically; zz preserves a controlled auto-reboot only when `-PreserveAutoReboot` verifies the stored `AUTO_REBOOT_ON_MAINT=1 AUTO_REBOOT_DELAY_MIN=15` contract exactly. Reboot flags are logged to `/var/log/monthly-maintenance.log`.
- **Post-upgrade service health checks**: Verifies Xray, Nginx, fail2ban, etc.

```powershell
# 1. Readonly check
pwsh -NoProfile -File .\scripts\system_maintenance_cron.ps1 -Profile bwg

# 2. Deploy monthly maintenance task
pwsh -NoProfile -File .\scripts\system_maintenance_cron.ps1 -Profile bwg -Apply
```

### 4. BWG Full Maintenance Pipeline (`bwg_full_maintenance.ps1`)

```powershell
$env:VPS_SSH_LAUNCHER_RUN_INTEGRATION = "1"

# Readonly observe mode
pwsh -NoProfile -File .\scripts\bwg_full_maintenance.ps1 -Mode Observe -RunIntegration

# Immediate maintenance run
pwsh -NoProfile -File .\scripts\bwg_full_maintenance.ps1 -Mode RunNow -RunIntegration
```

### 5. High-Risk Installer Boundary (`auto_install.py`)

`auto_install.py` drives remote `/etc/v2ray-agent/install.sh`. It is blocked by default and requires explicit authorization. Blank answers for generic `select` prompts are limited to recognized installer phases; unknown prompts are never sent a blind newline:

```bash
python -m pip install '.[installer]'
python ./auto_install.py --execute --install-script-sha256 <sha256>
```

---

### Opt-in Coverage

The default gate does not measure coverage: this suite is mostly contract tests, so an
absolute line percentage is not a pass criterion. Current baseline (2026-11-14, Windows):
about 91% for `vps_ssh_launcher` (84% before the behavioural tests added the same day); the
remaining gaps are POSIX-only permission branches (chmod/flock/symlink) and the Windows ctypes
lazy loader. When the question is "which branch was
never exercised", run:

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/run_gates.ps1 -Profile Full -RunCoverage
```

It only adds `--cov=vps_ssh_launcher --cov=scripts` with a `term-missing` report; no
threshold, no blocking. Locate slow tests with `pytest -q --durations=15 --durations-min=3`
(the longest single test is about 11s; the full suite lasts roughly 4.5 minutes). Full can
enable xdist with `-RunParallel`; workers receive private TEMP roots. The normal parallel
gate runs once; add `-ProveParallel` when an equivalence receipt is required.

## 🩺 Troubleshooting, Forensics & Evidence Boundaries

### Windows Process Environment Recovery

When encountering `WinError 10106` (Winsock catalog corruption), Python startup failures, or missing environment variables in minimal or sandbox hosts, follow [Windows Process Environment Recovery](docs/runbooks/windows-process-environment-recovery.md).

### Redaction-First Evidence Logging

- **Zero Leakage**: All receipts and logs are filtered through a strict sensitive information sanitization engine. Real IPs, passwords, private keys, tokens, and subscription URLs are never recorded.
- **Tiered Evidence Management**: Routine tests and readonly probes stay in commit messages; only actual remote changes, incidents, or releases record receipts in `docs/change-evidence/`. Reuse one current Full/CI/lane receipt per task, fix the failed slice first, then run one final closeout; archive older receipts on a schedule instead of loading every historical note into every coding run.

---

## 📚 Runbook Navigation

29 comprehensive operational runbooks covering AI gateways, client guardrails, core infrastructure, and recovery (this navigation mirrors the Chinese README; the runbooks themselves are the source of truth):

| Category | Runbook | Scenario & Solution |
|---|---|---|
| **AI Gateway (CPA)** | [cpa-gateway.md](docs/runbooks/cpa-gateway.md) | CPA deployment topology, Nginx TLS + random capability path, strict Doctor gates |
| | [cpa-failure-triage.md](docs/runbooks/cpa-failure-triage.md) | 4-tier 429 triage, wait-budget analysis, timeout vs upstream circuit breaker identification |
| | [cpa-admission-risk-audit.md](docs/runbooks/cpa-admission-risk-audit.md) | Shared account admission config consistency, route probes, risk defense |
| | [cpa-recovery-workflow.md](docs/runbooks/cpa-recovery-workflow.md) | End-to-end recovery workflow (Audit -> Triage -> Verify -> ControlledReplay) |
| | [cpa-ban-throttle-incident-response.md](docs/runbooks/cpa-ban-throttle-incident-response.md) | Emergency response and traffic shutdown on bans or massive 429 cascades |
| | [cpa-stale-cooldown-recovery.md](docs/runbooks/cpa-stale-cooldown-recovery.md) | In-memory cooldown state management and stale cooldown cleanup |
| | [cpa-oauth-failure-recovery.md](docs/runbooks/cpa-oauth-failure-recovery.md) | OAuth credential expiration, refresh failures, and capacity overload recovery |
| | [cpa-oauth-luna-slot.md](docs/runbooks/cpa-oauth-luna-slot.md) | Luna dedicated slot model mapping and multi-model dispatch |
| | [cpa-catalog-change-checklist.md](docs/runbooks/cpa-catalog-change-checklist.md) | Model catalog addition, renaming, or deprecation checklist |
| | [codex-model-catalog-change.md](docs/runbooks/codex-model-catalog-change.md) | Codex instance catalog, model visibility, and context pin changes |
| | [cpa-claude-account-risk.md](docs/runbooks/cpa-claude-account-risk.md) | Anthropic ToS constraints, subscription OAuth risk boundaries, official API alternatives |
| | [cpa-claude-oauth-attach.md](docs/runbooks/cpa-claude-oauth-attach.md) | Claude OAuth hot-reload quarantine and transaction rollback |
| | [cpa-workbuddy-plugin.md](docs/runbooks/cpa-workbuddy-plugin.md) | WorkBuddy integration standards and DeepSeek single-flight concurrency constraints |
| | [cpa-error-dump-forensics.md](docs/runbooks/cpa-error-dump-forensics.md) | Gateway error snapshot dump and network forensics |
| | [cpa-manual-rollback.md](docs/runbooks/cpa-manual-rollback.md) | Manual rollback procedures for CPA deployments, manifests, and projected files |
| | [cpa-observed-baselines-and-upstream-log.md](docs/runbooks/cpa-observed-baselines-and-upstream-log.md) | Upstream request baseline observation and latency behavior reference |
| | [cpa-context-speed-budget.md](docs/runbooks/cpa-context-speed-budget.md) | Context-length vs output-speed measurements, client-tunable knobs, rejected "acceleration" proposals |
| | [cpa-fork-image-derivation-rfc.md](docs/runbooks/cpa-fork-image-derivation-rfc.md) | Derived-image convergence decision record, binary fingerprint ledger, doctor runtime-consistency gate (implemented) |
| **Client & Sidecar** | [cockpit-sidecar-guardrails.md](docs/runbooks/cockpit-sidecar-guardrails.md) | Desktop Cockpit Sidecar concurrency caps, 45s wait limits, contract acceptance |
| | [cockpit-fq-access-mode-options.md](docs/runbooks/cockpit-fq-access-mode-options.md) | Technical comparison between direct access and gateway access modes |
| | [codex-desktop-gateway-attach.md](docs/runbooks/codex-desktop-gateway-attach.md) | Codex desktop per-host attach to the self-hosted gateway: standard form, pins, convergence steps |
| **VPS Core Infrastructure** | [v2ray-agent-script-update.md](docs/runbooks/v2ray-agent-script-update.md) | v2ray-agent script update, Git commit verification, rollback guide |
| | [proxy-camouflage-lanes.md](docs/runbooks/proxy-camouflage-lanes.md) | REALITY / XHTTP / Hysteria2 / CDN / subscription hardening, drift gate and per-host acceptance |
| | [proxy-client-failover.md](docs/runbooks/proxy-client-failover.md) | Switching nodes across IP, port and SNI failure domains, subscription recovery |
| | [kernel-core-manual-rollback.md](docs/runbooks/kernel-core-manual-rollback.md) | Manual emergency rollback guide for Xray / sing-box kernels |
| | [singbox-core-update-migration.md](docs/runbooks/singbox-core-update-migration.md) | sing-box 1.12+ architectural migration and lossless config upgrade |
| | [frp-aliyun-home-relay.md](docs/runbooks/frp-aliyun-home-relay.md) | HOME broadband H-frp relay end state (ECS 27000/52443 plus the controlled BWG frpc mapping) and layered acceptance |
| **System & Diagnostics** | [windows-process-environment-recovery.md](docs/runbooks/windows-process-environment-recovery.md) | Winsock corruption recovery and environment variable restoration |
| | [hg03-integration.md](docs/runbooks/hg03-integration.md) | HG-03 evidence contract: HOME baseline vs OFFICE on-site evidence, with the validation entrypoint |

---

## 🤝 Contributing & License

Contributions via Pull Requests and GitHub Issues are warmly welcomed! Please run local quality gates before submitting changes:

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_gates.ps1 -Profile Full
```

Licensed under the MIT License.
