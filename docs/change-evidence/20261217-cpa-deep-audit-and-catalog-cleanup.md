# 双机 CPA 深度审查加固与 CN 插件目录清理留证（2026-12-17）

**性质**：真实远端写入留证（redaction-first）。时间均为 UTC。双机严格串行投影，零并行写两台。
**授权**：用户指令（2026-12-17）明确要求未特意开名的新冒模型一律不自动开名、退役重复/碰撞的 `deepseek-v4.1-flash-1214`，并授权按推荐方案连续自动修复、优化、逐台投影至收口。

## 变更摘要（提交 `25b5a757`）

- **准入清洗、缓存遥测与风控精确度加固（`scripts/remote/cpa-admission.py`）**：
  - 适配 2026-12 腾讯更名 **`WorkBuddy Code` / `CodeBuddy Code` 5.0**，`AGENT_IDENTITY_SENTENCES` 升级为 `(?:zcode|(?:codebuddy|workbuddy)(?:[ \t]+code)?|opencode)\b`，消除替换后残留畸形 `" Code"`。
  - `_FOREIGN_AGENT_HEADER_TOKENS` 补齐 `"python-urllib"`，剥离易触发 Cloudflare `1010` 的 `Python-urllib/*` 请求头。
  - `usage_numbers()` 接入 `prompt_cache_hit_tokens` / `prompt_cache_miss_tokens`，并消除 `prompt_tokens` 已含总量时对 `cache_creation_tokens` 的重复分母累加。
  - `STANDING_RESTRICTION_REASONS` 同步上游 `v8.1.29` 新增 `TOS_VIOLATION_CONTACT_SUPPORT` 与 `WORKSPACE_TOS_VIOLATION_CONTACT_SUPPORT`；`protocol_errors()` 补齐 `traework-oauth` 散文内嵌 JSON 解包。
  - 同步更新 `scripts/remote/cpa-admission-integrity-pin.txt` 至 `5d8a68d545e4099ca22d046f97c9f3f715c3341682b62c6d138f932330a6a3cf`。
- **离线载荷审计与 Aliyun 跨插件归属观测**：
  - `scripts/cpa_client_payload_audit.py` 补齐 `traework-oauth` / `zhipu-coding-plan` 覆盖、跨生态头前缀与 `WorkBuddy Code` / `OpenCode` / `Trae` 规则，修复官方 `WorkBuddy` UA 在原生车道被误报泄漏的假阳性。
  - `scripts/cpa_aliyun_guardrails.ps1` 在 `-Observe` 新增 `catalog_ownership_drift()`（`E2` 先观察后强制），输出 `catalog_ownership mismatched=[...]` 暴露跨插件裸名抢注。
- **CN 插件目录清理（`scripts/remote/cpa_provider_routes.json` + `--sync` 派生）**：
  - 将 `workbuddy-provider` 新冒出的 `minimax-m4-highspeed` 追加进 `plugin_exclusions.workbuddy-provider`（此前 12-15 仅在 `traework-provider` 排除）。
  - 将实测 `owned_by=traework-provider` 且与 `deepseek-v4.1-flash` / `deepseek-v4.1-flash-trae` 重复的 `deepseek-v4.1-flash-1214` 从 `plugin_routes[workbuddy-provider]` 退役，并追加至 `plugin_exclusions.workbuddy-provider` 与 `plugin_exclusions.traework-provider` 双墓碑。
  - `cpa_catalog_check.py --sync` 同步 `cpa-admission.json`、`cpa-guardrail-apply.sh`、`cpa-guardrail-doctor.sh` 等派生文件，更新对应测试夹具与回归单测。
- **本地全量门禁**：`pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/run_gates.ps1 -RunParallel`（Full 档）一次全绿——`CATALOG_CHECK=PASS`、`build`、`bandit`、`ruff`、`ruff format`、`mypy`（181 files）、**`2179 passed, 32 skipped, 987 subtests passed`（`exit=0`）**。

## 逐台串行投影与受控单发验收

### 1. Aliyun（`10:55Z–10:56Z`）

- 投影前确认 `cpa-admission-cn` 近 5 分钟 `0` 请求。
- **`cpa_aliyun_guardrails.ps1 -Apply`**（`exit=0`）：
  - 备份目录：`/root/cpa-aliyun-guardrails-backup-20261217T105513.956147936Z`
  - 5/5 `PROJECTION_HASH_VERIFIED`（`cpa-admission.py` `5d8a68d545e4`）、`CN_CONFIG_HARDENING_APPLIED`、`CADDY_RELOADED_OK`、`FAIL2BAN_CPA_CN_READY`、`cli-proxy-api-cn` 重建就绪、保活扫描 4/4 `fresh`、`ALIYUN_GUARDRAILS_APPLIED`。
- **`cpa_aliyun_guardrails.ps1 -Observe`**（`exit=0`）：
  - **`ALIYUN_CPA_OBSERVE=OK`**
  - 5/5 投影哈希 `MATCH`、`config_hardening=OK`、`oauth_settings_drift=none`
  - `models_count=8`、`catalog_contract expected_count=8 undeclared=[] missing=[]`、`catalog_ownership mismatched=[]`、`credential_placement foreign_enabled=none`、`credential_ban_signals_7d=0`。
- **受控单发实测（`scripts/cpa_single_shot_probe.py`，零重试）**：
  - `deepseek-v4.1-flash`（`workbuddy-oauth`）：HTTP `200`、`finish_reason=stop`、`body_match=true`、`473ms` — **`LIVE_ACCEPTED`**
  - `deepseek-v4.1-flash-trae`（`traework-oauth`）：HTTP `200`、`finish_reason=stop`、`body_match=true`、`1136ms` — **`LIVE_ACCEPTED`**
  - `deepseek-v4.1-flash-1214`：HTTP `404`（`model_undeclared`、`3ms`）— fail-closed 验证通过
  - `minimax-m4-highspeed`：HTTP `404`（`model_undeclared`、`4ms`）— fail-closed 验证通过

### 2. BWG（`10:56Z–10:58Z`）

- **六件原子 admission 换代事务**（维护锁 `/run/vps-ssh-launcher-maintenance.lock` 下）：
  - 备份目录：`/root/cpa-bwg-admission-rotate-20261217T105659Z`
  - 原子替换 `cpa-admission.py`、`cpa-admission.json`、`cpa_provider_routes.json`、`cpa_admission_bootstrap.py`、`cpa_request_guard.py`（新 `SOURCE_SHA256`）与 `/etc/vps-ssh-launcher/cpa-admission.sha256`，校验 `ADMISSION_INTEGRITY_OK` 与 `/healthz`：`BWG_ADMISSION_ROTATED_OK bak=5d8a68d545e4 wb_models=deepseek-v4.1-flash,glm-5.3-flash-wb,hy4flash,mimo-v2.6-pro`。
- **`cpa_bwg_guardrails.ps1 -Profile bwg -Apply`**（`exit=0`）：
  - 备份目录：`/root/cpa-guardrails-backup-20261217T105720.916360187Z`
  - 17/17 `PROJECTION_HASH_VERIFIED`、`config-mount-bytes=MATCH`、`HEALTH_OK`、`READY_STATUS=200`、`models=10`、`GUARDRAILS_APPLIED`。
- **`cpa_bwg_guardrails.ps1 -Profile bwg -Observe`**（`exit=0`）：
  - `runtime_binary_hash=MATCH`、17/17 投影哈希 `MATCH`、`admission-integrity=OK`、`admission-health=OK`、`POLICY_OK`、`semantic-policy=OK`、`MODEL_IDS_UNKNOWN=none`；唯一预期项仍为既有 `lane-hold=HELD antigravity-oauth:account_restricted`。
- **跨洋受控单发实测（经 BWG `8318` → `aliyun-cn-cpa`，零重试）**：
  - `deepseek-v4.1-flash-trae`：HTTP `200`、`finish_reason=stop`、`body_match=true`、`2723ms`（`waited_ms=2`）— **`LIVE_ACCEPTED`**
  - `deepseek-v4.1-flash-1214`：HTTP `404`（`model_undeclared`、`3ms`）— fail-closed 验证通过

## 回滚入口

- **Aliyun**：在维护锁下自 `/root/cpa-aliyun-guardrails-backup-20261217T105513.956147936Z` 恢复配置与脚本，重启 `cli-proxy-api-cn` 与 `cpa-admission-cn.service`。
- **BWG**：在维护锁下自 `/root/cpa-guardrails-backup-20261217T105720.916360187Z` 与 `/root/cpa-bwg-admission-rotate-20261217T105659Z` 恢复，并按 `cpa_bwg_guardrails.ps1` 复验。
- Git 回滚不能代替远端恢复。
