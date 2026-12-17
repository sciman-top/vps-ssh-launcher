# 2026-12-17 CPA 多渠道深度审查修复与双机投影（aliyun + bwg）

- **目标主机**：`aliyun`、`bwg`（双机均已运行 `cli-proxy-api-fork:v8.1.29-daily-cap-overload-retry-hold-bound`）
- **证据层级**：`repo_verified -> filesystem_projected -> host_loaded -> controlled_live`（双机 `nobody` 主机级模拟 + `aliyun` `zhipu-plan` 非 OAuth 单发受控验收）
- **提交**：`a24b41ba`（代码、测试与完整性 pin）
- **事务与备份目录**：
  - `aliyun` 投影备份：`/root/cpa-aliyun-guardrails-backup-20261217T151057.955015353Z`
  - `bwg` Admission 代际换代脚本：`outputs/deploy-admission-cn-agent-prefix-20261217.ps1`
  - `bwg` Admission 代际备份：`/opt/cliproxyapi/backups/20261217T151358.957920927Z-admission-20261217-cn-agent-prefix`
  - `bwg` Guardrails 全量投影备份：`/root/cpa-guardrails-backup-20261217T151434.492267544Z`

## 变更内容

1. **修复风险审计器漏列 `traework-oauth` 缺陷**（`scripts/cpa_admission_risk_audit.py`、`tests/test_cpa_admission_risk_audit.py`）：
   - `STRICT_COOLDOWN_LANES` 与 `audit_live_health()` 补齐 `traework-oauth`（10 RPM），消除对现役 6 车道 `/healthz` 快照误报 `live-health-lane-set` 的问题；新增与 `cpa-admission.json`、`cpa-admission.py` 对齐的防漂移测试。
2. **补齐跨 Provider `agent_message` 模型前缀盲区**（`scripts/remote/cpa-admission.py`、`scripts/remote/cpa-admission-integrity-pin.txt`、`tests/test_cpa_admission.py`）：
   - 抽取共享前缀 `_NON_OPENAI_AGENT_MESSAGE_MODEL_PREFIXES`，新增 `hy4` 与 `mimo-`，覆盖 CN 现役模型 `hy4flash`、`mimo-v2.6-pro`、`mimo-v2.6-pro-trae`；完整性 pin 从 `8489ec40…` 换代至 `3881e4e2…`。
3. **补齐 `aliyun` 相对 `bwg` 的三处防护与观测落差**（`scripts/cpa_aliyun_guardrails.ps1`、`tests/test_cpa_workbuddy_keepalive.py`）：
   - 投影并校验 `requests.payload`（基于 `cpa_provider_routes.json` 派生 `zhipu`/`workbuddy` 的 `responses` `developer -> system` 覆写与 `glm-5.3-flash` 的 `apply_patch` 过滤）；
   - `-Observe` 补齐 `workbuddy-oauth.state_persisted` 强校验与 `traework_keepalive_observe` 观测；
   - `-Apply` 安装 `cpa-admission-cn.service` 启动前 SHA-256 完整性门（`/usr/local/libexec/cpa-admission-cn-integrity-check` + `/etc/systemd/system/cpa-admission-cn.service.d/10-integrity.conf`）并接入 `-Observe` 门禁。

## 验证证据（脱敏）

- **本地 Full 并行门禁**：`scripts/run_gates.ps1 -RunParallel` 通过（`CATALOG_CHECK=PASS`，Bandit/Ruff/Format/Mypy 181 files 全绿，`2187 passed, 32 skipped, 987 subtests passed`）。
- **`aliyun` 投影与验收**：
  - `cpa_aliyun_guardrails.ps1 -Profile aliyun -Apply` → `ADMISSION_CN_INTEGRITY_GATE_INSTALLED`、`ALIYUN_GUARDRAILS_APPLIED`；
  - `cpa_aliyun_guardrails.ps1 -Profile aliyun -Observe` → `ALIYUN_CPA_OBSERVE=OK`，全部 5 个投影文件 `MATCH`（`cpa-admission.py` `3881e4e2dc44`），`admission_cn_integrity=OK`，`config_hardening=OK`（含 `requests.payload`），`workbuddy-oauth` 与 `traework-oauth` 均 `state_persisted=true`，`credential_ban_signals_7d=0`。
- **`bwg` 换代、投影与验收**：
  - `deploy-admission-cn-agent-prefix-20261217.ps1 -DryRun` → `DRY_RUN_OK baseline=8489ec40… candidate=3881e4e2… no_swap=true`；
  - 实切 → `ADMISSION_SWAP_OK pin=3881e4e2…`；
  - `cpa_bwg_guardrails.ps1 -Profile bwg -Apply` → 17 项 `PROJECTION_HASH_VERIFIED` 全匹配，`config-mount-bytes=MATCH`，`HEALTH_OK`，`READY_STATUS=200`，`GUARDRAILS_APPLIED`；
  - strict doctor：`admission-integrity=OK`，`POLICY_OK`，`semantic-policy=OK`，`MODEL_IDS_UNKNOWN=none`，所有语法检查 OK（唯一既有 FAIL 为刻意保留的 `antigravity-oauth:account_restricted` 持久锁）。
- **主机级模拟与受控实战（2026-12-18 补验，零 OAuth 请求）**：
  - `aliyun`：`/usr/local/libexec/cpa-admission-cn-integrity-check` → `ADMISSION_CN_INTEGRITY_OK`；以 `nobody` 加载线上 `/opt/cliproxyapi-cn/cpa-admission.py` 对 `hy4flash`、`mimo-v2.6-pro`、`mimo-v2.6-pro-trae` 执行 `normalize_cross_provider_agent_messages` 与 `unsupported_encrypted_agent_payload` 18 项断言全过（`HOST_SIM_OK`）。
  - `aliyun` 单发受控实战（非 OAuth `zhipu-plan`）：向 `127.0.0.1:8318/v1/responses` 单发 `glm-5.3-flash` 带 `role: "developer"` 极小请求（`max_output_tokens=16`，`stream=false`，无重试）→ `CONTROLLED_LIVE_OK http=200 model=glm-5.3-flash usage={"input_tokens":19,"input_tokens_details":{"cached_tokens":0},"output_tokens":16,"output_tokens_details":{"reasoning_tokens":15},"total_tokens":35} elapsed_ms=946`（实证新增 `requests.payload` `developer -> system` 覆写生效，未触发智谱 400/1214；`status=incomplete` 系 16 token 输出预算上限所致）。
  - `bwg`：`/usr/local/libexec/cpa-admission-integrity-check` → `ADMISSION_INTEGRITY_OK`；以 `nobody` 加载线上 `/opt/cliproxyapi/cpa-admission.py` 执行同类 18 项断言全过（`HOST_SIM_OK`）。

## 回滚入口

- `aliyun`：从 `/root/cpa-aliyun-guardrails-backup-20261217T151057.955015353Z` 恢复 `config.yaml` 与 `cpa-admission.py`，移除 `/etc/systemd/system/cpa-admission-cn.service.d/10-integrity.conf` 后 `systemctl daemon-reload && systemctl restart cpa-admission-cn.service`。
- `bwg`：从 `/opt/cliproxyapi/backups/20261217T151358.957920927Z-admission-20261217-cn-agent-prefix` 还原 `cpa-admission.py`、`cpa_request_guard.py` 与 `cpa-admission.sha256` 并重启 `cpa-admission`，随后回滚仓库提交并执行 `-Apply`。
