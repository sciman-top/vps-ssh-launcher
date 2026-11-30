# BWG CPA `chatgpt-oauth` 原生 Responses-Lite 路由保持、辅助 `gpt-6-luna` 槽位预留与开发者上下文去重投影验收（2026-11-30）

**性质**：真实远端写入（受审原子 `cpa-admission` 换代）+ 本机 Codex Desktop 网关重试策略收敛与门禁验收（redaction-first）。时间除特别注明外均为 UTC。
**授权**：用户指令（2026-11-30）“授权按你的推荐/建议连续自动修复和优化，直至完成所有任务”。
**代码提交**：`96f5250`（`fix(cpa-admission): preserve native Codex Responses-Lite route and prioritize primary ChatGPT models`）。

## 1. 问题诊断与根因

| 编号 | 模块 | 问题根因 | 修复内容 |
| --- | --- | --- | --- |
| 1 | `scripts/remote/cpa-admission.py` | Codex Desktop 通过 HTTP 网关（`supports_websockets = false`）调用 `/v1/responses` 时未携带 `X-OpenAI-Internal-Codex-Responses-Lite: true`，导致上游 CPA 核心 `helps.IsNativeCodexRequest()` 判定为 `false`（`preserveNativeOutput = false`），向请求体注入空顶层 `"instructions": ""` 并丢失 `X-Openai-Internal-Codex-Responses-Lite: true` 请求头 | 在 `filter_upstream_request_headers()` 中：当目标车道为 `chatgpt-oauth` 且请求具有官方 Codex 身份头（`Originator`/`User-Agent` 含 `codex` 或携带 `X-Codex-*` 头）且未显式设置该头时，自动补齐 `X-OpenAI-Internal-Codex-Responses-Lite: true` |
| 2 | `scripts/remote/cpa-admission.py` | Codex Desktop 在回合启动与收尾时并发触发 2–3 个后台 `gpt-6-luna` 辅助请求，直接占满 `chatgpt-oauth` 的 `max_inflight = 2` 并发槽位，使主力模型 `gpt-6.1-sol` / `gpt-6.2-sol` 排队等待 10s+ 并与辅助请求争抢同账号突发窗口 | 在 `LaneState` 新增 `_CHATGPT_OAUTH_AUXILIARY_MODELS = frozenset({"gpt-6-luna"})`、`_model_inflight` 与 `_enqueue_pending_ticket()`：当 `chatgpt-oauth` 的 `max_inflight > 1` 时，将 `gpt-6-luna` 最大在途并发限制为 `max_inflight - 1`（预留 1 个槽位给 `gpt-6.1-sol` / `gpt-6.2-sol`），且主力模型在 `_pending_queue` 中优先于排队的 `gpt-6-luna` 出队 |
| 3 | `scripts/remote/cpa-admission.py` | 长会话（>100K tokens）跨多次中断/切换时，对话中段反复累积相同的 `<multi_agent_role>`、`<multi_agent_mode>` 与 `<tools>` 开发者提示块，放大单轮 JSON 体积与未命中前缀缓存的预填充 token | 在 `_ANTIGRAVITY_DEDUP_DEVELOPER_PART_TAGS` 增加 `"multi_agent_role"`、`"multi_agent_mode"`、`"tools"`，在保留前缀锚点与最新一块的前提下剥离历史重复块 |
| 4 | 本机 `~/.codex/config.toml` + 会话诊断 | ① 曾临时切至 Direct OAuth（`model_provider = "openai"`），触发客户端默认 4 次自动重试，在 `server_is_overloaded` 时形成重试风暴；② 会话 `01a22c2e-36bf-7381-b0a0-64715e2cfbbd` 膨胀至 106K–122K input tokens（~1.15 MB/轮），等待 >5 分钟或中途切换模型（`gpt-6.2-sol` → `gpt-6.1-sol` → `gpt-6-luna`）均导致该模型首轮 prompt cache 冷启动（`usage_cached = 3,712`），单次预填充 103K–118K 未缓存 token 直接打满单张 ChatGPT Plus 账号约 100K uncached-TPM 突发窗口，使 4 秒后的第 2 子回合（工具返回后）必然触发 `server_is_overloaded`（`retry-after: 317..345s`） | 本机 `~/.codex/config.toml` 收敛回 `fq.sciman.top`（`codex_local_access`）并显式固定顶层与 provider 级 `request_max_retries = 0`、`stream_max_retries = 2`、`stream_idle_timeout_ms = 300000`（备份于 `config.toml.bak-20261130-cpaopt`） |

## 2. 远端投影事务与备份

1. **原子 Admission 换代（`outputs/deploy-admission-chatgpt-native-lite-priority-20261130.ps1`）**：
   - DryRun：`STAGED_RULE_OK native_lite_ok header_guard_ok luna_slot_cap_and_priority_ok` → `ADMISSION_INTEGRITY_OK` → `DRY_RUN_OK baseline=b92fd0949951348885b8f44be6710fe3f2a580d12e91a22e243bc37e21a16fcb candidate=b8445bdbb6bbf88cde7b6803b525c501b722276447478b2c48c95b32b63cdcc5 no_swap=true`。
   - Apply（`2026-11-30T12:41:23Z`）：等待 `chatgpt-oauth` 模型冷却自然归零后，在 `/run/vps-ssh-launcher-maintenance.lock` 与 `/run/cpa-admission/requests.lock` 排他空闲锁下原子轮换 `cpa-admission.py`、`cpa_request_guard.py` 与 `/etc/vps-ssh-launcher/cpa-admission.sha256`（`b92fd094...` → `b8445bdb...`），返回 `DEPLOY_OK`。
   - 备份路径：`/opt/cliproxyapi/backups/20261130T124123.600827159Z-admission-nativelite-20261130`。

## 3. 分层验证回执

| 层级 | 验证方式 | 结果 |
| --- | --- | --- |
| `repo_verified` | `pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/run_gates.ps1 -RunParallel` | `CATALOG_CHECK=PASS`、`bandit`、`ruff`、`format`、`mypy`、pytest `1917 passed, 30 skipped, 903 subtests passed` |
| `filesystem_projected` | `pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/cpa_bwg_guardrails.ps1 -Profile bwg -AuditProjection` | `CPA_PROJECTION_AUDIT=PASS evidence=filesystem_projection`（`cpa-admission.py` LF SHA-256 `b8445bdbb6bbf88cde7b6803b525c501b722276447478b2c48c95b32b63cdcc5`） |
| `host_loaded` | `pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/cpa_bwg_guardrails.ps1 -Profile bwg` + `scripts/cpa_status.py --profile bwg` | `DOCTOR_CONTRACT_OK`（`admission-integrity=OK`、`admission-health=OK`、`oauth_lane=chatgpt-oauth posture=OPEN hold_reason=none`）；`gpt-6-luna`、`gpt-6.1-sol`、`gpt-6.2-sol` 状态全部 `OK` |
| 本机客户端契约 | `scripts/cockpit_provider_health.py` + `scripts/verify-codex-model-context.ps1` | 全部 `OK` / `CONTEXT_VERIFY=PASS` |

## 4. 边界与回滚

- **探测纪律**：严格遵守零合成生成探针原则，未向 `chatgpt-oauth` 发起额外生成请求。
- **远端回滚入口**：
  1. 在维护锁与请求排空锁下，从 `/opt/cliproxyapi/backups/20261130T124123.600827159Z-admission-nativelite-20261130` 还原 `cpa-admission.py`、`cpa_request_guard.py`、`cpa-admission.sha256` 并重启 `cpa-admission.service`。
  2. 本机配置可从 `C:\Users\sciman\.codex\config.toml.bak-20261130-cpaopt` 一键还原。
