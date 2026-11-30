# BWG CPA `chatgpt-oauth` 前缀缓存安全正向去重、辅助 `gpt-6-luna` 槽位预留与网关重试收敛投影验收（2026-11-30）

**性质**：真实远端写入（受审原子 `cpa-admission` 换代 + `cpa_bwg_guardrails.ps1 -Apply` 全量受管投影）+ 宿主回环 5 组端到端隔离模拟 + 换代后实战自然流量验收（redaction-first）。时间除特别注明外均为 UTC。
**授权**：用户指令（2026-11-30）“授权按你的推荐/建议连续自动修复和优化，直至完成所有任务”。
**代码提交**：`96f5250`、`64e5894`（`fix(cpa-admission): use prefix-cache-safe forward dedup on chatgpt-oauth and drop synthetic responses-lite header`）。

## 1. 问题诊断与四层根因

| 编号 | 模块 | 问题根因 | 修复内容 |
| --- | --- | --- | --- |
| 1 | `scripts/remote/cpa-admission.py` (`normalize_antigravity_developer_context`) | **长会话 `usage_cached` 每轮坍塌回 `3,712` tokens 的核心根因**：`normalize_antigravity_developer_context` 原本对所有 `/responses` 车道执行**反向去重（`reversed`）**——每当 Codex Desktop 在新回合队尾追加一条新的 `<collaboration_mode>` 或 `<codex_apps_client_time_context>`，反向去重会保留队尾新块并**从历史前缀中段（紧接在 3,712 tokens 系统前缀后的 `input[3]`）删除上一轮已缓存的块**。在 OpenAI Responses API 的严格前缀匹配机制下，删除历史中段节点会使 `input[3..N]`（100,000+ tokens）全部左移失配，导致每个新回合的第 1 子回合被迫重新预填充 103K–118K 未缓存 tokens，瞬间打穿单张 ChatGPT Plus 账号约 100K uncached-TPM 突发窗口，使 4 秒后的第 2 子回合必报 `server_is_overloaded`（`retry-after: 317..345s`） | 在 `chatgpt-oauth` 车道改为**前缀缓存安全的单调正向按内容去重（Prefix-Cache-Safe Forward Content Deduplication）**：从前往后扫描 `items[first_conv_index:]`，剥离与 leading prefix 或前文已出现内容 `norm` 完全一致的重复块（覆盖 `collaboration_mode`、`plugins_instructions`、`codex_apps_client_time_context`、`multi_agent_role`、`multi_agent_mode`、`tools`），同时将首次出现或状态更新的块保留在原位置不动，保证 `input[0..k]` 跨轮 100% 单调不变 |
| 2 | `scripts/remote/cpa-admission.py` (`LaneState`) | Codex Desktop 在回合启动与收尾时并发触发 2–3 个后台 `gpt-6-luna` 辅助请求，直接占满 `chatgpt-oauth` 的 `max_inflight = 2` 并发槽位，使主力模型 `gpt-6.1-sol` / `gpt-6.2-sol` 排队等待 10s+ 并与辅助请求争抢同账号突发窗口 | 新增 `_CHATGPT_OAUTH_AUXILIARY_MODELS = frozenset({"gpt-6-luna"})`、`_model_inflight` 与 `_enqueue_pending_ticket()`：当 `chatgpt-oauth` 的 `max_inflight > 1` 时，将 `gpt-6-luna` 最大在途并发限制为 `max_inflight - 1`（为主力模型预留 1 个槽位），且主力模型在 `_pending_queue` 中优先于排队的 `gpt-6-luna` 出队 |
| 3 | `scripts/remote/cpa-admission.py` (`filter_upstream_request_headers`) | 线上实战日志（`12:44:13Z` `error-v1-responses-2026-11-30T204436-b74e9a2a.log`）证实：当 Codex Desktop 在 HTTP 模式下未发送 `"reasoning": {"context": "all_turns"}` 时，若网关代为注入 `X-OpenAI-Internal-Codex-Responses-Lite: true`，上游 `chatgpt.com` 会拒绝并返回 `HTTP 400 invalid_request_error: X-OpenAI-Internal-Codex-Responses-Lite requires reasoning.context to be all_turns` | 移除合成 `X-OpenAI-Internal-Codex-Responses-Lite: true` 注入，保持官方 Codex 头原样透传、异构客户端头精确剥离 |
| 4 | 本机 `~/.codex/config.toml` | 曾临时切至 Direct OAuth（`model_provider = "openai"`），触发客户端默认 4 次自动重试，在 `server_is_overloaded` 时形成重试风暴 | 收敛回 `fq.sciman.top`（`codex_local_access`）并显式固定顶层与 provider 级 `request_max_retries = 0`、`stream_max_retries = 2`、`stream_idle_timeout_ms = 300000`（备份于 `config.toml.bak-20261130-cpaopt`） |

## 2. 远端投影事务与备份

1. **原子 Admission 换代（`outputs/deploy-admission-chatgpt-native-lite-priority-20261130.ps1`）**：
   - DryRun：`STAGED_RULE_OK` → `ADMISSION_INTEGRITY_OK` → `DRY_RUN_OK baseline=b8445bdbb6bbf88cde7b6803b525c501b722276447478b2c48c95b32b63cdcc5 candidate=de8e05ac92d3f49753305edc2711e4bfa2b0e5204bbbf2c365c240b014588765 no_swap=true`。
   - Apply（`2026-11-30T12:57:55Z`）：在 `/run/vps-ssh-launcher-maintenance.lock` 与 `/run/cpa-admission/requests.lock` 排他空闲锁下原子轮换 `cpa-admission.py`、`cpa_request_guard.py` 与 `/etc/vps-ssh-launcher/cpa-admission.sha256`（`b8445bdb...` → `de8e05ac...`），返回 `DEPLOY_OK`。
   - 备份路径：`/opt/cliproxyapi/backups/20261130T125755.406517874Z-admission-nativelite-20261130`（前序基线备份 `/opt/cliproxyapi/backups/20261130T124123.600827159Z-admission-nativelite-20261130`）。
2. **Guardrails 全量受管配置投影（`scripts/cpa_bwg_guardrails.ps1 -Profile bwg -Apply`）**：
   - 17 项远端受管文件全部 `PROJECTION_HASH_VERIFIED`；INTL 7 枚凭据保持 `disabled=7 of=7`；返回 `GUARDRAILS_APPLIED`。
   - 备份路径：`/root/cpa-guardrails-backup-20261130T125802.883480172Z`。

## 3. 分层验证回执

| 层级 | 验证方式 | 结果 |
| --- | --- | --- |
| `repo_verified` | `pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/run_gates.ps1 -RunParallel` | `CATALOG_CHECK=PASS`、`bandit`、`ruff`、`format`、`mypy`、pytest `1917 passed, 30 skipped, 903 subtests passed` |
| `filesystem_projected` | `pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/cpa_bwg_guardrails.ps1 -Profile bwg -AuditProjection` | `CPA_PROJECTION_AUDIT=PASS evidence=filesystem_projection`；17 项远端受管文件 `PROJECTION_HASH_VERIFIED`（`cpa-admission.py` LF SHA-256 `de8e05ac92d3f49753305edc2711e4bfa2b0e5204bbbf2c365c240b014588765`） |
| `host_loaded` | `pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/cpa_bwg_guardrails.ps1 -Profile bwg` + `scripts/cpa_status.py --profile bwg` | `DOCTOR_CONTRACT_OK`（`admission-integrity=OK`、`admission-health=OK`、`oauth_lane=chatgpt-oauth posture=OPEN hold_reason=none`）；`gpt-6-luna`、`gpt-6.1-sol`、`gpt-6.2-sol` 状态全部 `OK` |
| 宿主回环隔离模拟 | BWG 加载线上 `/opt/cliproxyapi/cpa-admission.py` 对接本地回环 Mock Upstream 跑 5 组端到端用例 | `SIMULATION_E2E_OK=True cases=5 prefix_immutable=True`：① 官方 Codex Desktop 头原样透传且不注入合成 `X-OpenAI-Internal-Codex-Responses-Lite`；② 异构客户端头被剥离；③ 1 个在途 `gpt-6-luna` + 1 个排队 `gpt-6-luna` 下，`gpt-6.2-sol` 立即占用预留第 2 槽位，随后到达的 `gpt-6.1-sol` 在队列中优先于 `gpt-6-luna` 出队；④ `chatgpt-oauth` 跨轮追加新 `codex_apps_client_time_context` 与重复 `multi_agent_role`/`multi_agent_mode`/`tools` 时，重复块被剥离且历史前缀 `input[:len(turn1)]` 字节 100% 不变；⑤ 回放线上保留转储请求体跨轮追加 developer notice，`prefix_immutable=True` |
| `live_accepted` | 换代后线上自然流量与实战日志复核 | ① 实战日志捕获并消除了 `12:44Z` 合成 `Responses-Lite` 头引发的 `HTTP 400`；② `12:58Z` 换代后自然流量 `workbuddy-oauth/glm-5.3-flash-wb` 已完成 **8 条**（`ok/fail=8/0`，`cache=98.6% cached_tok=478848 in_tok=6970`）；`chatgpt-oauth` 保持零冷却待命 |

## 4. 边界与回滚

### 后续容量故障复核（2026-11-30 14:35 UTC 左右）

- 本节为后续只读复核，不改变上文部署时的历史回执。上表 `live_accepted`
  的成功样本只覆盖 WorkBuddy；`chatgpt-oauth` 零冷却待命不构成 GPT 生成验收。
- `scripts/cpa_natural_traffic_audit.py --ssh-profile bwg --hours 4` 和限定时间的
  admission journal 复核确认：北京时间 21:20–21:40（UTC 13:20–13:40）内，
  `gpt-6.1-sol` 完成 4 条、容量失败 3 条。失败时间为 UTC 13:24:38、13:31:55、
  13:38:05，均为 `status=200 capacity=true protocol_result=capacity`，
  `waited_ms` 分别为 4、2、3；该窗口的失败不能归因为网关排队超时。
- UTC 12:58 起至本次复核，GPT journal 记录为：`gpt-6.1-sol` 完成 5 条、
  容量失败 5 条；`gpt-6-luna` 完成 1 条、容量失败 4 条。前缀与槽位修复已经
  部署，但不能据此宣称上游容量问题消失。原始错误转储仅保留最新 5 个文件，
  未保留的事件不能仅凭 journal 计数追认具体错误文案或错误码。
- 原文“约 100K uncached-TPM 窗口”属于当时因果推断，没有官方配额证据；
  缓存失配与容量拒绝的时间关联不证明固定阈值，也不证明长前缀是唯一原因。
- 本次 `cpa_bwg_guardrails.ps1 -Profile bwg` 返回 `DOCTOR_CONTRACT_OK`，
  admission 哈希仍为 `de8e05ac92d3f49753305edc2711e4bfa2b0e5204bbbf2c365c240b014588765`，
  受管文件投影全部 MATCH，ChatGPT 车道 OPEN。有限保留日志内封禁信号为零；
  这些结果不构成上游接受度或长期账号安全证明。
- `gpt-6-astra` 在当前客户端目录中合法存在，并通过独立 OpenAI-compatible
  路由提供；其成功不能作为 ChatGPT OAuth 车道恢复的证据。
- 本次没有更改运行参数、账号、冷却或服务，也没有发起模型探测请求。
  客户端请求级重试为 0；保持现有冷却与有界排队，停止无因果依据的调参。

### 后续隔离模拟与单发受控验收（2026-11-30）

- 用户追问投影及模拟/受控实战验收后，另行执行本节检查；前节“没有发起模型
  探测”仅描述前一次只读复核。没有新增运行代码或运行配置改动。
- `pwsh -NoProfile -File scripts/cpa_bwg_guardrails.ps1 -Profile bwg -AuditProjection`
  返回 `CPA_PROJECTION_AUDIT=PASS evidence=filesystem_projection`；复用已加载的
  相同运行版本，不重复执行远端 Apply 或重启。
- 隔离模拟命令：`.venv/Scripts/python.exe -m pytest tests/test_cpa_admission.py tests/test_stream_acceptance.py -q -k "codex_overload or reserves_slot_and_prioritizes or model_capacity_verdict_parks or explicit_retry_after_is_capped or prefix or stream_acceptance"`。
  退出 0，`22 passed, 386 deselected, 22 subtests passed`；覆盖流内过载等待、
  模型冷却隔离、辅助模型槽位优先级及所选前缀与 SSE 验收用例。
- 受控请求前，实时 healthz 确认 ChatGPT 车道 `inflight=0/pending=0`、
  无 hold、无模型或车道冷却；获取现有 `health-probe.lock` 排他锁。
  单次请求从 VPS 回环 8318 admission 进入 CPA，使用现有 client key，
  指定 `gpt-6.1-sol`、stream=true、reasoning effort=low、1024 输出预算，
  要求只返回 `CPA_ACCEPT_OK`。不自动重试，不切凭据或模型。
- 回执：`attempts=1 http_status=200 terminal_completed=true capacity_marker=false
  exact_output=true events=11 reported_model=gpt-6.1-sol duration_seconds=9.06`，
  退出 0。仅证明该模型此刻的短请求达到 `controlled_live`；未覆盖桌面客户端、
  公网 nginx 路径、长上下文或持续负载，不证明频繁容量故障已长期消失。

- **远端回滚入口**：
  1. 在维护锁与请求排空锁下，从 `/opt/cliproxyapi/backups/20261130T124123.600827159Z-admission-nativelite-20261130` 还原 `cpa-admission.py`、`cpa_request_guard.py`、`cpa-admission.sha256` 并重启 `cpa-admission.service`。
  2. 从 `/root/cpa-guardrails-backup-20261130T125802.883480172Z` 还原受管配置文件，并复跑 `cpa_bwg_guardrails.ps1 -Profile bwg` 核验 `DOCTOR_CONTRACT_OK`。
  3. 本机配置可从 `C:\Users\sciman\.codex\config.toml.bak-20261130-cpaopt` 一键还原。
