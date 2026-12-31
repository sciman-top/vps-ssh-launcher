# 2026-12-31 双机 CPA 深度审查加固与串行部署留证

**性质**：真实远端写入与受控实战验收留证（redaction-first）。时间均为 UTC（北京时间 +8h）。严格按 `aliyun -> bwg` 串行部署，零并行写两台；受控实战仅发 2 发零重试最小探针。
**授权**：用户指令（2026-12-31）明确授权按本轮深度审查推荐方案连续自动执行修复、双机投影与受控实战验收至收口。

## 代码与配置变更摘要（提交 `fc6f7f97`）

1. **Antigravity 身份句清洗与独立审计器对齐（`scripts/remote/cpa-admission.py`）**：
   - 将 `_ANTIGRAVITY_SELF_INTRO_SENTENCES` 由要求尾部 `designed by the google deepmind team` 调整为 `(?m)^[ \t]*you are antigravity,\s*a powerful agentic ai\b[^.\r\n]*`，与 `scripts/cpa_client_payload_audit.py` 的 `_COMMON_ANTIGRAVITY_IDENTITY_LEAK` 完全对齐；仅作用于 `_NON_ANTIGRAVITY_CODING_PLAN_LANES`，`antigravity-oauth` 原生身份句及 Markdown 代码块保持原样。
2. **黑名单车道第三方 Agent UA 补齐（`scripts/remote/cpa-admission.py`）**：
   - `_FOREIGN_AGENT_HEADER_TOKENS` 新增 `"openclaw"`、`"cherry-studio"`、`"hermes"`，防止未收录第三方客户端 UA 在黑名单车道（`workbuddy-oauth`、`workbuddy-intl-oauth`、`zcode-start-plan`、`zhipu-coding-plan`）透传。
   - 完整性 pin（`scripts/remote/cpa-admission-integrity-pin.txt`）由 `c3642644…` 换代至 `4c24b42d9e36100396c5daa50045ba4009ada29430468a0893fed8e12d3df20c`。
3. **Aliyun `-Observe` 补齐 Trae `active_ping_enabled` 只读观测（`scripts/cpa_aliyun_guardrails.ps1`）**：
   - `traework_keepalive_observe` 新增输出 `active_ping_enabled`，消除静音开关状态观测盲区（纯只读观测，不改 `-Apply` 行为）。
4. **回归测试（`tests/test_cpa_admission.py`、`tests/test_cpa_workbuddy_keepalive.py`）**：
   - 覆盖短版 Antigravity 身份句跨车道清洗/原生豁免、新增第三方 Agent UA 剥离及 `active_ping_enabled` 观测断言。

## 分层验证证据

| 层级 | 证据 |
| --- | --- |
| `repo_verified` | Full 并行门禁 `scripts/run_gates.ps1 -RunParallel` 全绿：`CATALOG_CHECK=PASS`、`build`、`bandit`、`ruff`、`ruff format`、`mypy`（183 files）、**`2246 passed, 32 skipped, 990 subtests passed`**（`exit=0`）；离线 Go RE2 校验 `cpa_client_payload_audit.py --validate-policy-re2` 返回 `checked=7, failures=[]`。 |
| `filesystem_projected` | Aliyun 5/5 投影 `PROJECTION_HASH_VERIFIED`（`cpa-admission.py sha=4c24b42d9e36`）；BWG Admission 代际换代 `ADMISSION_SWAP_OK pin=4c24b42d9e36…`。 |
| `host_loaded` | Aliyun `ALIYUN_CPA_OBSERVE=OK`（5/5 `MATCH`、`admission_cn_integrity=OK`、`config_hardening=OK`、`traework_keepalive_observe` 显式输出 `active_ping_enabled: true`、`models_count=9`、`catalog_contract undeclared=[] missing=[]`、`workbuddy_session_health=assumed_alive:3`、`trae_session_health=access_alive:3 probe_failed:0`）；BWG `admission-integrity=OK`、`admission-health=OK`、`POLICY_OK`、`semantic-policy=OK`、`syntax` 全绿（仅保留既有刻意维持的 `antigravity-oauth:account_restricted` 人工复核锁与同日早先 `v8.1.43` 换芯的 `runtime_binary_hash` 基线差异）。 |
| `controlled-live` | 经 `scripts/cpa_single_shot_probe.py --profile bwg` 发 2 发零重试跨机单发实测（BWG `8318` → Aliyun CN）：`glm-5.3-flash-wb` `HTTP 200` / `finish_reason=stop` / `body_match=true` / `1900ms`（`waited_ms=4`）；`deepseek-v4.1-flash-trae` `HTTP 200` / `finish_reason=stop` / `body_match=true` / `1387ms`（`waited_ms=2`）— 均为 **`LIVE_ACCEPTED`**。 |

## 串行部署记录与回滚入口

### 1. Aliyun（`2026-12-31T11:41Z`）
- 执行：`pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/cpa_aliyun_guardrails.ps1 -Profile aliyun -Apply` → `ALIYUN_GUARDRAILS_APPLIED`（`exit=0`）。
- 备份目录：`/root/cpa-aliyun-guardrails-backup-20261231T114104.642039491Z`。
- 复验：`scripts/cpa_aliyun_guardrails.ps1 -Profile aliyun -Observe` → `ALIYUN_CPA_OBSERVE=OK`。
- 回滚：维护锁下自上述备份目录还原配置与脚本，重启 `cli-proxy-api-cn` 与 `cpa-admission-cn.service` 并复验 `-Observe`。

### 2. BWG（`2026-12-31T11:42Z`）
- Admission 代际换代（本地 ignored 执行器 `outputs/deploy-admission-deep-audit-20261231.ps1`）：
  - `-DryRun`：`ADMISSION_IDLE_OK`、`ADMISSION_INTEGRITY_OK`、`DRY_RUN_OK baseline=c3642644… candidate=4c24b42d…`；
  - 实切：`ADMISSION_SWAP_OK pin=4c24b42d9e36100396c5daa50045ba4009ada29430468a0893fed8e12d3df20c`；
  - 备份目录：`/opt/cliproxyapi/backups/20261231T114220.573307371Z-admission-20261231-deep-audit`。
- 复验：`scripts/cpa_bwg_guardrails.ps1 -Profile bwg -Observe` → `admission-integrity=OK`、`admission-health=OK`、`POLICY_OK`、`semantic-policy=OK`、`syntax` 全绿。
- 回滚：维护锁与排空锁下自上述备份目录恢复 `cpa-admission.py`、`cpa_request_guard.py`、`cpa-admission.sha256`，重启 `cpa-admission.service` 并复验 `cpa-admission-integrity-check` 与 `-Observe`；Git 回滚不能代替远端恢复。
