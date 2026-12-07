# 2026-12-07 BWG `chatgpt-oauth` 容量排查、本机重试收敛与非 200 过载重试期限修复

**性质**：只读相关性复核 + 本机 `~/.codex/config.toml` 重试收敛 + BWG `cpa-admission` 排空原子换代（零 CPA 容器重启、零 OAuth 凭据触碰、零外部模型探针）。时间除注明外均为 UTC。
**授权**：用户指令（2026-12-07）“保留现有唯一ChatGPT OAuth的前提下，授权按你的推荐/建议连续自动修复和优化，直至完成所有任务”。
**代码提交**：`9ed1fb3`（`fix(cpa-admission): emit retry-after header on non-200 chatgpt model overload`）。

## 1. 现场只读复核与因果归因

1. **7 天 `chatgpt-oauth` 相关性复核**（BWG `journalctl -u cpa-admission --since "7 days ago"`，`n=186` 上游结果）：
   - 按模型：`gpt-6-luna` 32/90（35.6%）、`gpt-6.1-sol` 18/75（24.0%）、`gpt-6.2-sol` 9/21（42.9%）；形态为 HTTP 200 SSE `response.failed`（57 次）与 HTTP 502（2 次）。
   - 按准入并发：`inflight=1` 为 47/152（30.9%），`inflight=2` 为 12/34（35.3%）。
   - 按请求间隔：`>=60s` 孤立请求仍为 20/62（32.3%）；距上次容量失败 `>6min` 仍为 29/93（31.2%）。
   - 保留错误转储的脱敏响应头确认 Plus 账号自身额度近乎空闲（`X-Codex-Primary-Used-Percent: 3`、`X-Codex-Secondary-Used-Percent: 3`），出站头完整透传官方 `Codex Desktop/0.174.0-alpha.17` 指纹。
   - 同期同网关、同 client key 的 API key 渠道 `gpt-6-astra`（槽位 1）近 24h 为 350 发完成 339 发、容量失败 0 次、缓存命中 85%。
   - **判定**：OpenAI 消费级 Plus 后端固有约 31% 级 `server_is_overloaded` 甩流不可通过降低并发、加 pacing、缩短/清除冷却或开启上游重试消除；保留唯一 OAuth 凭据与既有 `request-retry=0` / `max-retry-credentials=1` / `disable-cooling=false` / `max_inflight=2` 不变。

2. **检出的两处真实可修缺陷**：
   - **本机 `~/.codex/config.toml` 重试放大**：`[model_providers.codex_local_access]` 的 `request_max_retries` 漂移为 `1`（触发 `scripts/cockpit_provider_health.py` exit 1：`desktop-gateway-retry-amplification` 及连带 `desktop-gateway-stream-retry-zero`），导致 Codex Desktop 在 HTTP 502/503/429 非 SSE 失败时忽略 `Retry-After` 于 ~200ms 后盲重发。
   - **网关 `scripts/remote/cpa-admission.py` 非 200 过载缺客户端可读等待期限**：近 24h 线上观测到 `chatgpt-oauth/gpt-6.2-sol/HTTP502/capacity:2`（带内嵌 `retry-after: 321s / 367s`）。在 `early_stream`（`/v1/responses` `stream=true`）分支，CPA 返回 HTTP 502 JSON 时 `forward_upstream_stream=False`，admission 提取 `retry_after` 并在 `release()` 武装模型级冷却，但合成 `event: response.failed` 时未传 `server_directed=True`，漏掉 Codex 客户端唯一解析的 `error.headers["retry-after"]`，导致客户端立刻短退避重连撞进 `model_cooldown` 白白消耗 1 次 `stream_max_retries`。

## 2. 变更内容

1. **本机宿主配置**：
   - 备份 `C:\Users\sciman\.codex\config.toml.capacity-backup-20261207T195204`（原字节核验一致），仅将 `model_providers.codex_local_access.request_max_retries` 从 `1` 改为 `0`（保留 `stream_max_retries = 2` 及 `fq_sciman_top` 的 `0/0`），结构差异验证仅此 1 键变化。
2. **仓内与 BWG `cpa-admission`**：
   - `scripts/remote/cpa-admission.py`：仅当 `lane_name == "chatgpt-oauth"`、`capacity_kind == "model"`、`hold_reason is None`、`lease is not None` 且提取到显式 `retry_after` 时，在 `early_stream` 非 200 合成失败帧中传入 `server_directed=True`（仍受 `CLIENT_RETRY_ADVICE_MAX_SECONDS=600` 约束，长窗配额拒绝继续快速失败；Antigravity 及其他车道保持原裸字段契约不变）并输出明确模型过载文案。
   - `scripts/remote/cpa-admission-integrity-pin.txt`：同步更新 LF SHA-256 为 `7c67e4305746a8f9358952e8e8f1affbeb519913b37b89222fb89cfae52e83e5`（基线 `0091cefd11756d224929f5df2e63c03367b7a06b4578eaefdb19e1d84374588c`）。
   - `tests/test_cpa_admission.py`：新增 `test_non_200_codex_overload_in_responses_stream_names_its_retry_deadline` 回归测试。

## 3. 分层验证回执

| 层级 | 命令 / 方式 | 结果 |
|---|---|---|
| 本机配置健康 | `scripts/cockpit_provider_health.py` | `HEALTH_EXIT=0`，`desktop-gateway-retry-*` 告警清零 |
| `repo_verified` | `pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/run_gates.ps1 -RunParallel` | exit 0；`CATALOG_CHECK=PASS`、`bandit`、`ruff`、`mypy`（172 文件）、`2004 passed, 32 skipped, 933 subtests passed` |
| 远端干跑 | `outputs/deploy-admission-502-retry-advice-20261207.ps1 -DryRun` | `ADMISSION_IDLE_OK` → `ADMISSION_INTEGRITY_OK` → `DRY_RUN_OK baseline=0091cefd… candidate=7c67e430… no_swap=true` |
| 远端排空换代 | `outputs/deploy-admission-502-retry-advice-20261207.ps1` | `ADMISSION_IDLE_OK` → `BACKUP_READY` → `ADMISSION_INTEGRITY_OK`×2 → `ADMISSION_SWAP_OK pin=7c67e430…` |
| `filesystem_projected` | `scripts/cpa_bwg_guardrails.ps1 -Profile bwg -AuditProjection` | `CPA_PROJECTION_AUDIT=PASS evidence=filesystem_projection`；BWG `live_sha256 == pin_sha256 == 7c67e430…` |
| `host_loaded` + 宿主回环模拟 | `systemctl show cpa-admission` + `docker inspect cli-proxy-api` + `runuser -u nobody` 隔离回环 3 用例 | `ActiveState=active`、`SubState=running`、`NRestarts=0`、`cli-proxy-api` 未重启（`started=2026-12-06T12:16:55Z`、`restarts=0`）、`codex_auth_files=1` 未变、`healthz_status=ok`、`HOST_502_RETRY_ADVICE_E2E_OK cases=3 external_upstream_calls=0` |

## 4. 边界、附带观测与回滚

- **验收边界**：本轮证明到 `host_loaded` 与宿主回环隔离模拟通过；未发送外部 OpenAI 生成探针（遵循 A.2 最小探测纪律），未重启运行中的 Codex Desktop（已开启的旧会话需新开或重启 Desktop 后生效）。本修复消除客户端非 SSE 重试放大与 502 首包盲重连损耗，不降低 OpenAI Plus 上游自身的过载概率。
- **附带观测（未在本次切片修改，属 12-06 Aliyun CN 迁移遗留范围外项）**：
  - BWG `cpa_bwg_guardrails.ps1 -Profile bwg -Observe` 报告 `model-input-modalities=FAIL`、`model-max-context-length=FAIL`、`model-context-catalog=FAIL`（`deepseek-v4.1-flash`、`hy4flash`、`mimo-v2.6-pro` 在 BWG 委派槽上下文为 `272000` vs 期望 `1000000`），及预期的 `lane-hold=HELD antigravity-oauth:account_restricted`。
  - 本机 `scripts/verify-codex-model-context.ps1` 报告 `mimo-v2.6-pro` 上下文漂移（`128000` vs `1000000`）。
- **回滚入口**：
  - **BWG**：在维护锁与排空锁下自 `/opt/cliproxyapi/backups/20261207T115904.744891792Z-admission-502-retry-advice-20261207` 还原 `cpa-admission.py`、`cpa_request_guard.py`、`cpa-admission.sha256` 并执行 `systemctl restart cpa-admission`（Git 回滚不能替代远端恢复）。
  - **本机**：按 `C:\Users\sciman\.codex\config.toml.capacity-backup-20261207T195204` 仅还原 `model_providers.codex_local_access.request_max_retries` 键。
  - **仓内**：`git revert 9ed1fb3`（及本证据提交）。

## 5. 后续全量投影漂移复核与单发受控实战验收

用户追问是否需要投影与模拟/受控实战验收后，补做以下无破坏性复核与单发受控验收（未新增代码或运行配置变更，唯一 ChatGPT OAuth 凭据保持未动）：

1. **全量投影漂移复核（`scripts/cpa_bwg_guardrails.ps1 -Profile bwg -Observe`，`12:03:59Z`）**：
   - `==projection-drift==` 全部 17 项受管文件 `MATCH`（含 `cpa-admission.py` `7c67e430…`、`cpa_request_guard.py`、`cpa-admission.sha256`）；`admission-integrity=OK`、`admission-health=OK`、`POLICY_OK`、`semantic-policy=OK`、`cooldown_state=none`、`catalog_oauth_missing=none`、`luna_state=available`。
   - 无需另跑 `-Apply`（本次修改的 3 项已通过排空事务原子投影且 17/17 `MATCH`；Observe 中的 3 项 `model-*-context`/`modalities` 与 `antigravity-oauth:account_restricted` 属既有范围外项）。
2. **公网全链单发零重试受控实战验收（`scripts/cpa_stream_acceptance.py --model gpt-6.1-sol --timeout 60`，`12:04:33Z`）**：
   - 客户端回执：`result=PASS`、`transport=codex_public_gateway`、`attempt=1`、`retries=0`、`http_status=200`、`capacity_marker=false`、`data_event_count=9`、`text_matches=true`、`header_ms=589.027`、`first_text_ms=8507.681`、`completed_ms=8543.704`、`usage={in:313, out:5}`、`request_id=c389c7cfbf8d46b1b5c7e3cec898618e`（`ACCEPTANCE_EXIT=0`）。
   - BWG 新进程（PID `519867`）journal 同 `request_id` 精确对齐：`lane_admit lane=chatgpt-oauth model=gpt-6.1-sol waited_ms=3` → `upstream_result status=200 capacity=false successful=true protocol_result=completed upstream_header_ms=1018 first_text_ms=7913 sse_events=9 sse_last_event=response.completed sse_text_finish=stop usage_in=313 usage_out=5`。
   - 验收后 `/healthz`：`status=ok`、`inflight=0`、`pending=0`、`hold_reason=null`、`failure_streak=0`、`cooldown_active=false`、`model_cooldowns={}`。
3. **证明边界**：本次建立 `controlled_live`（公网全链单发短请求通过）+ `host_loaded`（宿主回环 3 用例通过，覆盖 HTTP 502 过载带 `error.headers["retry-after"]`、非容量 500 与超 600s 长窗配额不带头）；不等于 OpenAI Plus 上游过载概率消除，也不替代长上下文自然流量持续观测。
