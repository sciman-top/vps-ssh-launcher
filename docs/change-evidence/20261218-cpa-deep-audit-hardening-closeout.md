# 2026-12-18 双机 CPA 多渠道深度审查加固与串行部署留证

**性质**：真实远端写入与受控实战验收留证（redaction-first）。时间均为 UTC（北京时间 +8h）。严格按 `aliyun -> bwg` 串行部署，零并行写两台；受控实战仅发 2 发零重试最小探针。
**授权**：用户指令（2026-12-18）明确授权按本轮深度审查推荐方案自动执行全部修复、优化与双机投影至收口。

## 代码与配置变更摘要（提交 `93266a7d`）

1. **受管车道请求头与 UA 加固（`scripts/remote/cpa-admission.py`、`scripts/cpa_client_payload_audit.py`）**：
   - 全部受管车道补剥 `X-Title`、`HTTP-Referer`、`Referer`、`Origin` 客户端归因头（无车道中继透传保持不变），并同步离线载荷审计器。
   - `_is_foreign_agent_header_value()` 统一覆盖 `_LIBRARY_CLIENT_HEADER_TOKENS`（补齐 `node-fetch`、`aiohttp`、`okhttp`、`Wget`、`libcurl`、`PowerShell`），消除受管黑名单车道遗漏库类 UA 引发 Cloudflare `1010` 误冷却的风险。
2. **指令保真、缓存保护与原生身份豁免（`scripts/remote/cpa-admission.py`、`scripts/cpa_client_payload_audit.py`）**：
   - 将 `collapse_antigravity_retry_user_turns()` 限定仅对 `antigravity-oauth` 生效，其余车道逐字节保留连续短用户消息。
   - `chatgpt-oauth` 仅对 `system`/`developer` 剥离每轮变化的 `x-anthropic-billing-header`（动态 `cch=` 哈希）与空元数据标签壳，消除跨客户端调用 Codex OAuth 的前缀缓存击穿，不改写身份句或普通 user 原文。
   - 拆分 `_WORKBUDDY_SELF_INTRO_SENTENCES`，`workbuddy-oauth` / `workbuddy-intl-oauth` 豁免自身原生 `WorkBuddy` / `CodeBuddy` 身份句，同步修正审计器假阳性。
   - 完整性 pin（`scripts/remote/cpa-admission-integrity-pin.txt`）由 `ea7c00f9…` 换代至 `006e121377a411e597c535598f5f19cc36f2431a7cbcd5af328534c624ee2e24`。
3. **HTTP `529` 冷却、Trae 1M 上下文元数据与 GLM `apply_patch` 过滤**：
   - `scripts/remote/cpa-admission.json`：全部 6 条车道的 `capacity_statuses` 升级为 `[429, 503, 529]`，覆盖裸 `529` 过载冷却。
   - `scripts/remote/cpa_provider_routes.json` + `scripts/remote/cpa_policy.py` + `scripts/cpa_aliyun_guardrails.ps1` + `--sync` 派生（`config/codex-model-context-overrides.json`）：
     - `oauth_settings` 补齐 `traework-provider` 3 模型 1M 上下文（`deepseek-v4.1-flash`、`glm-5.3-flash`、`mimo-v2.6-pro`），Aliyun `-Apply`/`-Observe` 同步投影并强校验；
     - `apply_patch_filter_models` 扩展覆盖 `glm-5.3-flash-wb` 与 `glm-5.3-flash-trae`。

## 分层验证证据

| 层级 | 证据 |
| --- | --- |
| `repo_verified` | Full 并行门禁 `scripts/run_gates.ps1 -RunParallel` 一次全绿：`CATALOG_CHECK=PASS`、`build`、`bandit`、`ruff`、`ruff format`、`mypy`（181 files）、**`2204 passed, 32 skipped, 987 subtests passed`**（`exit=0`） |
| `filesystem_projected` | Aliyun 5/5 投影 `MATCH`；BWG 代际换代 `ADMISSION_SWAP_OK` + 17/17 投影 `PROJECTION_HASH_VERIFIED`、`config-mount-bytes=MATCH` |
| `host_loaded` | Aliyun `ALIYUN_CPA_OBSERVE=OK`（`admission_cn_integrity=OK`、`config_hardening=OK`、`models_count=8`、4/4 WorkBuddy `assumed_alive`）；BWG `runtime_binary_hash=MATCH`、`HEALTH_OK`、`READY_STATUS=200`、`admission-integrity=OK`、`admission-health=OK`、`POLICY_OK`、`semantic-policy=OK`（唯一既有 FAIL 为刻意保留的 `antigravity-oauth:account_restricted` 人工复核锁） |
| `controlled-live` | 经用户确认执行 2 发零重试跨机单发实测（BWG `8318` → Aliyun CN）：`glm-5.3-flash-wb` HTTP `200` / `finish_reason=stop` / `body_match=true` / `2830ms`（`waited_ms=3`）；`deepseek-v4.1-flash-trae` HTTP `200` / `finish_reason=stop` / `body_match=true` / `1118ms`（`waited_ms=3`）— 均为 **`LIVE_ACCEPTED`**。自然流量长期缓存与质量留待后续观察 |

## 串行部署记录与回滚入口

### 1. Aliyun（`2026-12-17T17:25Z`）
- 执行：`pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/cpa_aliyun_guardrails.ps1 -Profile aliyun -Apply` -> `ALIYUN_GUARDRAILS_APPLIED`（`exit=0`）。
- 备份目录：`/root/cpa-aliyun-guardrails-backup-20261217T172510.493749476Z`。
- 复验：`cpa_aliyun_guardrails.ps1 -Profile aliyun -Observe` -> `ALIYUN_CPA_OBSERVE=OK`。
- 回滚：维护锁下自上述备份目录还原配置与脚本，重启 `cli-proxy-api-cn` 与 `cpa-admission-cn.service` 并复验 `-Observe`。

### 2. BWG（`2026-12-17T17:26Z–17:27Z`）
- Admission 代际换代（本地 ignored 执行器 `outputs/deploy-admission-deep-audit-20261218.ps1`）：
  - `-DryRun`：`ADMISSION_IDLE_OK`、`ADMISSION_INTEGRITY_OK`、`DRY_RUN_OK baseline=ea7c00f9… candidate=006e1213…`；
  - 实切：`ADMISSION_SWAP_OK pin=006e121377a4…`；
  - 备份目录：`/opt/cliproxyapi/backups/20261217T172638.511596916Z-admission-20261218-deep-audit-hardening`。
- 全量护栏投影：`cpa_bwg_guardrails.ps1 -Profile bwg -Apply` -> 17/17 `PROJECTION_HASH_VERIFIED`、`HEALTH_OK`、`READY_STATUS=200`、`GUARDRAILS_APPLIED`。
  - 备份目录：`/root/cpa-guardrails-backup-20261217T172704.900933554Z`。
- 复验：`cpa_bwg_guardrails.ps1 -Profile bwg -Observe` -> 全部配置/完整性/健康/语法断言通过，仅保留既有 `antigravity-oauth:account_restricted` 人工复核锁。
- 回滚：维护锁与排空锁下自上述两份备份恢复 `cpa-admission.py`、`cpa_request_guard.py`、`cpa-admission.sha256`、`cpa-admission.json`、`cpa_policy.py`、`cpa_provider_routes.json` 与 `config.yaml`，重启对应服务并复验；Git 回滚不能代替远端恢复。
