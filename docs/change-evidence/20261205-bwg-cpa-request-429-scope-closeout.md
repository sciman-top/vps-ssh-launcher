# 2026-12-05 BWG 请求级 429 治理收口

- 授权：用户要求按审计建议连续修复、投影、模拟与受控实战验收。
- 实现提交：`eef87f9`；目标为 BWG CPA `v8.1.15-daily-cap`。
- 本次只修正文误改、深层空壳非幂等、模板变更漏检与托管规则覆盖问题；保留单请求一份凭据、零重试、既有亲和与账号风险状态。

## 修复与验证

- 身份匹配收窄到声明上下文，保留普通品牌讨论、引用、Markdown 行内代码和围栏代码；原生 Antigravity RE2 只作整段开头补充。
- 空元数据壳使用栈处理，7/32/128 层回归证明一次收敛与重复执行一致；未命中 Unicode 保真。
- 升级基线增加显式 system/developer/instructions 模板内容摘要与顺序。普通对话不参与；旧基线缺少格式字段会要求重审。摘要不保存原文。
- 托管规则遇未知手工编辑拒绝覆盖，其他通道保留；重复投影与拒绝分支有行为测试。
- `scripts/run_gates.ps1 -RunParallel`：exit 0，`1991 passed, 32 skipped, 930 subtests passed`，catalog/build/bandit/ruff/format/mypy 通过（172 source files）。跳过项含平台权限/POSIX 特性与未启用的真实 SSH 集成；远端验证另计。
- Go RE2：7 条编译通过；历史真实 Claude Code 首轮完整请求在五条车道重新离线回放，全部 `leak_count=0`、`idempotent=true`。这是已登记模式审计，不证明未知指纹不存在。
- `scripts/check_docs.py`：PASS；`git diff --check`：通过。

## 投影、宿主与模拟

- 只读预演确认 `/opt/cliproxyapi/config.yaml` 为 Docker 单文件 bind-mount。
- admission 换代 DryRun：`DRY_RUN_OK no_swap=true`；排空备份后 `ADMISSION_SWAP_OK`，新 pin `da79da8e8a7331a7278634720a3d54c7bcd94468ec7102df414549cdaa1c26fe`。
- admission 备份：`/opt/cliproxyapi/backups/20261205T080906.632917175Z-admission-429scope-20261205`。
- 既有 guardrail 事务：`GUARDRAILS_APPLIED`、`READY_STATUS=200`、`HEALTH_OK`、`config-mount-bytes=MATCH`。
- guardrail 备份：`/root/cpa-guardrails-backup-20261205T080925.916146929Z`。
- 严格 doctor：exit 0，`DOCTOR_CONTRACT_OK`，17 项投影 MATCH，`admission-integrity=OK`、`POLICY_OK`、`semantic-policy=OK`。
- 主机 nobody 加载已投影源执行 12 项回归：`HOST_NOBODY_SIMULATION_OK cases=12`；宿主/容器配置哈希前缀同为 `55f8d269d79d64da`。
- 实际 Handler 接本地 Mock Upstream，隔离状态/锁路径，零外网回环 HTTP 模拟：`HOST_HTTP_E2E_SIMULATION_OK cases=6`。

## 受控实战

2026-12-05T09:22:34Z 起，公网网关两笔最小正向请求。请求体与请求头先在本地清洗、通过离线审计，随后才发送；没有未清洗负向 A/B，没有自动重试。

| 车道 | request ID | 结果 | 时间 |
| --- | --- | --- | --- |
| antigravity-oauth | `833df527beb5401c8c7ed32a5a20b22c` | HTTP 200，PONG，服务端 `protocol_result=completed`、`sse_last_event=response.completed`、`sse_terminal_seen=true` | 客户端总计 2891 ms |
| workbuddy-oauth | `0e580ad5b4e3443185d2c696116af8e9` | HTTP 200，PONG，`stop_reason=end_turn`，服务端 `protocol_result=completed` | 客户端总计 1375 ms |

后置 healthz 为 ok，五条车道 inflight/pending/failure_streak 均为 0；10 分钟配置/正则告警与 admission 错误为 0。SSE helper 的 `done=false` 表示未收到 OpenAI `[DONE]` 哨兵，不否定已经确认的 Responses `response.completed` 终态。

## 验收边界与回滚

- 已达到 `repo_verified -> filesystem_projected -> host_loaded -> controlled_live`，不等同自然客户端或长期风控 `live_accepted`，不保证消除上游容量/配额 429。
- 管理接口内存配置读取仍为 **BLOCKED_HASH_ONLY**：现有配置只有 bcrypt 哈希，未尝试认证、未启用或改动管理面。挂载一致、重启、策略与受控请求不能替代管理内存态读回。
- 当前客户端首轮零外发新采集 **NOT_RUN**：本机非管理员，未取得可验证的进程出站隔离。历史样本不是当前所有客户端首轮证据；未实施客户端升级。
- 先在维护锁和请求排空锁下恢复 guardrail 备份并重启复验，再按需要恢复 admission 备份中的源、guard 与 pin 并重启 admission；保留原账号风险与冷却状态。Git 回滚不能替代远端恢复。
