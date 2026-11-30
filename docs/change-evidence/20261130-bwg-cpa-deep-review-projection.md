# BWG CPA 深审修复投影与单发验收（2026-11-30 UTC）

授权：用户要求“授权按你的推荐/建议连续自动修复和优化，直至完成所有任务”。
代码提交：`6158917`。时间为 UTC；北京时间跨入 2026-12-01。

## 变更与仓库验证

- developer 去重保留 `A → B → A` 状态回切，GPT 历史前缀保持原位。
- SSE 合并风险时允许后到的账号限制升级先到的认证失败。
- policy 与投影器统一 `requests.streaming.bootstrap-retries=0`，关闭独立于
  `request-retry=0` 的首字前隐式重放。失败直接返回，客户端也须限制自动重发。
- `scripts/run_gates.ps1 -RunParallel` 退出 0：`1925 passed, 30 skipped,
  903 subtests passed`；目录契约、build、bandit、ruff、format、mypy 均通过。
  跳过项涉及 POSIX/权限能力与未启用的真实 SSH integration。

## 预演、事务与备份

现场基线读取时间 `2026-11-30T15:57:14Z`：admission 旧 pin
`de8e05ac92d3f49753305edc2711e4bfa2b0e5204bbbf2c365c240b014588765`，
各车道无在途、排队、hold 或冷却，路由与 bootstrap 哈希已绑定。

一次性受审脚本 `outputs/deploy-admission-deep-review-20261130.ps1` 从已有换代事务
派生，保留维护锁、请求排空锁、基线断言、完整性验证和失败回滚。

1. `-DryRun` 退出 0：`STAGED_RULE_OK state_reversion_ok strongest_stream_signal_ok
   header_guard_ok luna_priority_ok`、`ADMISSION_INTEGRITY_OK`、`DRY_RUN_OK no_swap=true`。
   staged module 隔离运行，没有调用供应商。
2. `-Apply` 退出 0：`DEPLOY_OK`，新 pin
   `a0b4672471dbab24a0e911392318881d1f20450b6725f84976d49e81bdd81d19`。
   备份 `/opt/cliproxyapi/backups/20261130T155808.444610148Z-admission-deepreview-20261130`。
3. `scripts/cpa_bwg_guardrails.ps1 -Profile bwg -Apply` 退出 0：
   `GUARDRAILS_APPLIED`、`READY_STATUS=200`，17 项受管文件 hash 验证。
   备份 `/root/cpa-guardrails-backup-20261130T155830.371566417Z`。
   INTL `changed=0 already=7`，账号、路由与限流预算保持原有值。
   服务切换期间出现短暂连接重置/拒绝，最终就绪验证通过。

## 分层验收

| 层级 | 证据 | 结果 |
|---|---|---|
| repo_verified | Full 门禁及新回归用例修前失败、修后通过 | PASS |
| filesystem_projected | `cpa_bwg_guardrails.ps1 -Profile bwg -AuditProjection` | `CPA_PROJECTION_AUDIT=PASS evidence=filesystem_projection` |
| host_loaded | 严格 doctor、服务就绪、GPT 请求前现场配置读取 | `DOCTOR_CONTRACT_OK`；`bootstrap-retries=0` |
| controlled_live | GPT 一次短生成，VPS 回环 admission → CPA → 原路由 | PASS，见下文 |
| live_accepted | 改后自然长会话、持续负载与质量对照 | 未建立 |

受控验收使用 `/run/cpa-admission/health-probe.lock` 排他锁；先核实 ChatGPT lane 无
inflight/pending/hold/冷却，读取现有 client key 仅用于内存中的回环请求，不打印。
单次 `gpt-6.1-sol`、stream=true、effort=low、1024 输出预算，要求返回固定标记。
全流程有超时，不自动重试，不换账号、模型或出口。

回执：`attempts=1 http_status=200 terminal_completed=true error_event=false
exact_output=true events=11 duration_seconds=6.96 bootstrap_retries=0`，退出 0。
不覆盖公网 nginx、桌面客户端、长上下文或其他 OAuth 车道；不能证明上游容量问题
长期消失、账号长期安全或输出质量提升。改后 1h 聚合窗口仍混有部署前请求，不用作
前后性能比较；受控请求也不能冒充自然流量。

## 回滚

在维护锁、请求排空与基线复核下，先从 guardrails 备份还原本次 config/policy 及
受管文件；如需撤销 admission 换代，再从 admission 备份恢复 `cpa-admission.py`、
`cpa_request_guard.py`、`cpa-admission.sha256`，执行完整性检查并重启 admission。
必须保持源码、rendered guard 与 pin 同一代际；不能只恢复其中一个。
复验旧策略 doctor/健康与路由，不清除新出现的冷却或账号限制。Git 回滚不代替远端恢复。
