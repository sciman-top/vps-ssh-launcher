# 双机 CPA 深度审查加固与 Trae CN 持久化熔断接线留证（2026-12-13）

**性质**：真实远端写入留证（redaction-first）。时间均为 UTC。
**授权**：用户指令（2026-12-13）授权按深度审查推荐项连续自动修复、优化并逐台投影。

## 变更摘要（提交 `297e9214`）

- **`traework-oauth` 账号级风控识别与持久化状态全链路接线**：
  - 修复 `scripts/remote/cpa-admission.py` 中 `oauth_risk_signal()` 遗漏 `traework-oauth` 分支导致账号停用/鉴权异常不落持久人工复核锁的缺陷（保留对 Cloudflare/Edge 非 JSON 403 的误锁免疫，WorkBuddy 专属 `11140`/`6008` 仍限定于 `WORKBUDDY_LANES`）。
  - 全链路接入 `traework-risk.json` 持久化状态文件：`cpa-admission.py`（`--traework-state-file` 强制校验）、`cpa_admission_bootstrap.py`、`cpa-acceptance-branches.py`、`cpa-guardrail-apply.sh`（备份/恢复/0600 初始化）、`cpa-guardrail-doctor.sh`（权限、`admission-health`、`lane-hold`）、`cpa-auto-update.sh`、`system_maintenance_cron.ps1` 与 `cpa_aliyun_guardrails.ps1`（`cpa-admission-cn.service` 注入 `--traework-state-file /var/lib/cpa-admission-cn/traework-risk.json` 与 `state_persisted=true` 门禁）。
- **缓存防击穿与跨生态身份清洗补齐**：
  - 将 `zhipu-coding-plan` 纳入 `cpa-admission.py` 的 `_AGENT_IDENTITY_TEXT_ROLES` 与 `_NON_ANTIGRAVITY_CODING_PLAN_LANES`，每轮剥离 Claude Code 注入的动态 `x-anthropic-billing-header`（`cch=` 哈希）与跨生态身份句，消除 BigModel Prompt Cache 每轮击穿。
  - 补齐 `OpenCode` 锚定身份句与非 `traework-oauth` 车道的 `Trae` 锚定身份句清洗（保护 `traework-oauth` 原生身份、Markdown 代码块/行内代码与路径）。
  - 更新 `scripts/remote/cpa-admission-integrity-pin.txt` 至 `525468fe981bb1c9d5a671f05af15dc769172dcba8571b3ef4f3bdddd4f7be9b`。
- **本地验证**：`scripts/run_gates.ps1 -RunParallel` 静态门禁全通过（`CATALOG_CHECK=PASS`、`build`、`bandit`、`bandit-scripts`、`ruff`、`ruff format`、`mypy` 175 files），`pytest` 覆盖 `test_cpa_admission.py`、`test_cpa_guardrails_script.py`、`test_cpa_updater_apply.py`、`test_ci_meta.py` 全通过（2096+ passed；1 例与改动无关的 Windows Git Bash 并行时序用例单测复验 `1 passed`）。

## 逐台投影与复验

### 1. Aliyun（`11:31Z`）

- **`cpa_aliyun_guardrails.ps1 -Apply`**：
  - 备份目录：`/root/cpa-aliyun-guardrails-backup-20261213T113108.381296719Z`
  - 5/5 `PROJECTION_HASH_VERIFIED`（`cpa-admission.py` `525468fe981b`）、`TRAEWORK_RISK_STATE_INITIALIZED path=/var/lib/cpa-admission-cn/traework-risk.json`、`ADMISSION_CN_UNIT_UPDATED traework_state_file=wired`、`CN_CONFIG_HARDENING_APPLIED`、`CADDY_RELOADED_OK`、`FAIL2BAN_CPA_CN_READY`、`ALIYUN_GUARDRAILS_APPLIED`。
- **`cpa_aliyun_guardrails.ps1 -Observe`**：
  - **`ALIYUN_CPA_OBSERVE=OK`**
  - 5/5 投影哈希 `MATCH`、`config_hardening=OK`、`oauth_settings_drift=none`
  - `admission_trae={"rpm": 10, "min_interval_seconds": 4.0, "hold_reason": null, "state_persisted": true}`
  - `models_count=8`、`catalog_contract expected_count=8 undeclared=[] missing=[]`、`credential_ban_signals_7d=0`、`fail2ban_cpa_cn=OK`。

### 2. BWG（`11:32Z`）

- **6 件原子 admission 换代事务**（维护锁 `/run/vps-ssh-launcher-maintenance.lock` 下）：
  - 备份目录：`/root/cpa-bwg-admission-rotate-20261213T113210Z`
  - 初始化 `/var/lib/cpa-admission/traework-risk.json`（`0600 nobody:nogroup`），原子替换 `cpa-admission.py`、`cpa-admission.json`、`cpa_provider_routes.json`、`cpa_admission_bootstrap.py`、`cpa_request_guard.py`（新 `SOURCE_SHA256`）与 `/etc/vps-ssh-launcher/cpa-admission.sha256`，重启并验通 `/healthz`：`BWG_ADMISSION_ROTATED_OK traework_persisted=True pin=525468fe981bb1c9d5a671f05af15dc769172dcba8571b3ef4f3bdddd4f7be9b`。
- **`cpa_bwg_guardrails.ps1 -Apply`**：
  - 备份目录：`/root/cpa-guardrails-backup-20261213T113228.909421048Z`
  - 17/17 `PROJECTION_HASH_VERIFIED`、`config-mount-bytes=MATCH`、`HEALTH_OK`、`READY_STATUS=200`、`models=10`、`GUARDRAILS_APPLIED`。
- **`cpa_bwg_guardrails.ps1` 严格 Doctor 复验**：
  - `admission-integrity=OK`、`admission-health=OK`、`oauth_lane=traework-oauth posture=OPEN hold_reason=none`、`traework-risk-state-permissions=OK`、`lane-hold-traework-oauth=OPEN`、`POLICY_OK`、`semantic-policy=OK`、`credential_ban_signals_7d=0`、全部语法检查 `OK`；唯一既有预期项仍为 `lane-hold=HELD antigravity-oauth:account_restricted`。

## 模拟与受控实战验收（`11:40Z–11:41Z`，零重试）

- **Aliyun（部署态进程内模拟 + `127.0.0.1:8318` 单发零重试，间隔 6s）**：
  - 零出网加载 `/opt/cliproxyapi-cn/cpa-admission.py` 实测 `traework-oauth` `account_suspended -> account_restricted`、非 JSON 403 免疫，以及 `zhipu-coding-plan` 不同 `cch=` 计费头剥离后两轮前缀逐字节相等：`ALIYUN_INPROCESS_SIMULATION=PASS`。
  - `glm-5.3-flash`（携带模拟 `claude-cli` UA、`x-anthropic-billing-header` 与 `You are OpenCode.`）：HTTP `200`、`served=glm-5.3-flash`、`finish=stop`、`'pong'`、`0.863s` — **`LIVE_ACCEPTED`**。
  - `deepseek-v4.1-flash-trae`（携带模拟 `claude-cli` UA 与 `You are OpenCode.`）：HTTP `200`、`served=deepseek-v4.1-flash`、`finish=stop`、`'pong'`、`1.135s` — **`LIVE_ACCEPTED`**。
  - `/var/lib/cpa-admission-cn/traework-risk.json` 实证写前持久化全周期：在途落盘 `unverified_request`，完成后自动清零为 `{"hold_reason": null, "not_before": 0, "version": 1}`。
- **BWG（部署态进程内模拟 + `127.0.0.1:8318` 跨洋委派单发零重试）**：
  - 零出网加载 `/opt/cliproxyapi/cpa-admission.py` 同项校验：`BWG_INPROCESS_SIMULATION=PASS`。
  - `deepseek-v4.1-flash-trae`（经 BWG admission → `aliyun-cn-cpa` 委派至 Aliyun Trae CN）：HTTP `200`、`served=deepseek-v4.1-flash`、`finish=stop`、`'pong'`、`2.347s` — **`LIVE_ACCEPTED`**。
  - `/var/lib/cpa-admission/traework-risk.json` 终态 clean：`BWG_TRAEWORK_RISK_CLEAN=OK`。

## 回滚入口

- **Aliyun**：在维护锁下自 `/root/cpa-aliyun-guardrails-backup-20261213T113108.381296719Z` 恢复配置与脚本，重启 `cli-proxy-api-cn` 与 `cpa-admission-cn.service`。
- **BWG**：在维护锁下自 `/root/cpa-guardrails-backup-20261213T113228.909421048Z` 与 `/root/cpa-bwg-admission-rotate-20261213T113210Z` 恢复，并按 `cpa_bwg_guardrails.ps1` 复验。
- Git 回滚不能代替远端恢复。
