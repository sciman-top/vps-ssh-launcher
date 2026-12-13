# Aliyun Trae CN 正式纳管与双机 CPA 护栏深审加固留证（2026-12-13）

**性质**：真实远端写入留证（redaction-first）。时间均为 UTC。
**授权**：用户指令（2026-12-13）确认已登录 Trae CN 账号并授权连续自动修复与优化；按 `AGENTS.md` 逐台执行。

## 变更摘要（提交 `f1ff10b3`）

- **Trae CN 正式纳管与同名碰撞阻断**：
  - 现场只读探查发现 `traework-provider`（Aliyun 1 枚 CN 凭据）未设排除表，向 `/v1/models` 暴露 22 个模型，并与在役 `zhipu-plan`（`glm-5.3-flash`）及 `workbuddy-provider`（`deepseek-v4.1-flash`、`mimo-v2.6-pro`）发生同名流量碰撞。
  - 在 `scripts/remote/cpa_provider_routes.json` 声明 `traework-provider`（`realm: cn`, `admission_lane: traework-oauth`, `models: []`）并写入全部 22 个模型的 `plugin_exclusions` 快照，阻断碰撞并保持未声明模型零泄漏，待用户点名所需 Trae CN 独有模型后再按清单开闸。
  - 在 `scripts/remote/cpa-admission.json`、`scripts/remote/cpa-admission.py`、`scripts/remote/cpa_policy.py`、`scripts/cpa_catalog_check.py` 与派生脚本新增 `traework-oauth` 车道（`max_inflight: 1`, `rpm: 10`, `min_interval_seconds: 4`, 原生 `Trae` UA/头白名单 + 跨生态头剥离 + `system`/`developer`/`user` 身份句中性化）。
- **四项深审缺口修复**：
  - `scripts/remote/cpa-guardrail-apply.sh`（及 `tests/test_cpa_policy_runtime.py` alias 映射修复）：为 BWG `aliyun-cn-cpa` 委派槽的 `glm-5.3-flash-wb` 补齐 `max-context-length: 1000000`。
  - `scripts/remote/cpa-admission.py`（及 `scripts/remote/cpa-admission-integrity-pin.txt`）：全车道剥离反向代理链头（`x-forwarded-*`/`x-real-ip`/`forwarded`/`via`），新增 `zhipu-coding-plan` 车道 Header 清洗，并扩展 `_FOREIGN_AGENT_HEADER_TOKENS`（覆盖 `cursor`/`windsurf`/`cline`/`roo-code`/`kilo-code`/`aider`/`go-http-client`/`axios/`/`python-requests`）。
  - `scripts/cpa_aliyun_guardrails.ps1`：补齐 `workbuddy_failover_probe_401_7d` / `workbuddy_failover_probe_401_auths_7d` 观测、补齐 `traework-provider` 插件护栏（`scheduler_mode: session`, `retry_on_4xx: 0`）与 `excluded-models` 投影，并对齐 BWG 写入/校验 `/etc/vps-ssh-launcher/cpa-admission.sha256`。
- **本地全量门禁**：`pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/run_gates.ps1 -RunParallel` 退出码 `0`（`CATALOG_CHECK=PASS`、`bandit`、`ruff`、`mypy` 175 files、`2095 passed, 32 skipped, 963 subtests passed` in `99.76s`）。

## 逐台投影与复验

### 1. Aliyun（已完成并复验通过）

- **Apply 执行**（`08:41:22Z`）：`pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/cpa_aliyun_guardrails.ps1 -Apply`
  - 备份目录：`/root/cpa-aliyun-guardrails-backup-20261213T084122.815704032Z`
  - 5 项 `PROJECTION_HASH_VERIFIED`（含 `/etc/vps-ssh-launcher/cpa-admission.sha256`）、`CN_CONFIG_HARDENING_APPLIED`、`CADDY_RELOADED_OK`、`FAIL2BAN_CPA_CN_READY`、`cli-proxy-api-cn` 重建启动、`ALIYUN_GUARDRAILS_APPLIED`。
- **Apply 后复验**（`08:41:41Z`）：`pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/cpa_aliyun_guardrails.ps1 -Observe`
  - **`ALIYUN_CPA_OBSERVE=OK`**
  - 5/5 投影哈希 `MATCH`、`config_hardening=OK`、`oauth_settings_drift=none`
  - `admission_wb={"rpm": 10, "min_interval_seconds": 4.0, "hold_reason": null}`
  - `admission_trae={"rpm": 10, "min_interval_seconds": 4.0, "hold_reason": null}`
  - `models_count=5 models=['deepseek-v4.1-flash', 'glm-5.3-flash', 'glm-5.3-flash-wb', 'hy4flash', 'mimo-v2.6-pro']`
  - `catalog_contract expected_count=5 undeclared=[] missing=[]`
  - `plugin_contract undeclared_enabled=[]`
  - `credential_ban_signals_7d=0`、`workbuddy_failover_probe_401_7d=0`、`workbuddy_failover_probe_401_auths_7d=0`、`fail2ban_cpa_cn=OK`。

### 2. BWG（因 SSH 传输瞬断暂缓，待复试）

- 两次执行 `scripts/cpa_bwg_guardrails.ps1 -Apply` 均在 `go-re2` 本地校验通过后发送大脚本时遭遇 `Command failed: Socket is closed`（退出码 `5`）。
- 期间运行只读 doctor 确认 BWG 服务运行正常且未被半途改写（`cli-proxy-api` 运行中，`8317`/`8318`/`8443` 监听正常，`POLICY_OK`），待网络链路稳定后补跑 BWG `-Apply` 与严格 doctor 复验。

## 回滚入口

- **Aliyun**：在维护锁下自 `/root/cpa-aliyun-guardrails-backup-20261213T084122.815704032Z` 恢复 `config.yaml` 与投影文件，并重启 `cli-proxy-api-cn` 与 `cpa-admission-cn.service`。
- Git 回滚不能代替远端恢复。
