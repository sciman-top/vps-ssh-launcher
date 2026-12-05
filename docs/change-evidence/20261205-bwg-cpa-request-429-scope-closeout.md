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

## 补充验收（2026-12-05 17:46–17:55 北京时间）

用户授权代理执行剩余两项后完成：

### 管理接口内存态读回

- 原始管理密钥位于 BWG `/root/.cpa-management-key`（root、0600），此前仅检查
  `config.yaml` 的 bcrypt 哈希就判定不可用，属于检查范围不完整。
- 单次只读 `GET /v8/management/config`，密钥仅在服务器内存读取、未回显、未落盘、
  认证失败不重试。结果 `management_memory_readback=OK`、`mismatch_count=0`，
  比对范围：`routing`、`oauth.providers.antigravity.sensitive-patterns-replace`、
  `oauth.providers.antigravity.connection-pool`、`oauth.request-scoped-errors`。
  该缺口已关闭。

### 当前客户端首轮零外发采集

- 隔离方式：按程序路径的 Windows 防火墙出站规则（Block Any + Allow 127.0.0.1），
  规则带唯一标记 `CPA-429-CAPTURE-*`，经 UAC 由隐藏辅助进程建立；采集后全部删除，
  `remaining_rules=0`。未改动 Codex App 或其他程序的规则。
- 采集器仅监听回环、不转发；客户端使用临时配置目录与虚拟密钥，不读取真实凭据。
- Claude Code `2.1.332`：14 个工具、19 个请求头、1 份系统模板摘要；六条车道
  `leak_count=0`、`idempotent=true`。
- Codex CLI `0.174.0`：8 个工具、17 个请求头（含 `Originator`、`X-Codex-*`）、
  2 份模板摘要；六条车道 `leak_count=0`、`idempotent=true`。
- 两份回执仅含脱敏头名、结构、模板摘要与审计结果，不含提示原文、密钥或会话 ID 值。
- 边界：隔离为配置级核实（规则启用、绑定程序正确、放行仅回环），未额外发起外部
  连接做负向探测；“零泄露”指零已登记模式命中，不证明未知指纹不存在。临时目录已清理。

## 补充验收（2026-12-05 18:10–18:18 北京时间：独立审计与边界加固）

- 实现提交：`fa6c3b4`（未改动 CPA `config.yaml` 与容器，保留既有亲和、重试上限、冷却与账号风险状态）。
- 修复项：
  1. 解除 `scripts/cpa_client_payload_audit.py` 的自豁免循环漏洞：移除以生产清洗器结果作为漏检前置条件的逻辑，改为独立 Markdown 正文切分 + 隐形字符归一化后直接判定，并补齐跨车道 `zcode_workbuddy_identity` 与 `deepseek_harness_phrase` 检查。
  2. 修复 `scripts/remote/cpa-admission.py` 三个清洗边界：① 遵循 CommonMark 精确宽度反引号匹配，未闭合单个反引号不再屏蔽后续全文清洗；② `_ZERO_WIDTH_INVISIBLE_CHARS` 补入历史混淆字符 `U+034F`（CGJ），并允许 `DeepSeek Harness` 与第二 Codex 身份句带前导缩进；③ 清除被洗空的 `/chat/completions` 与 `/responses` `system` 项以及仅剩空白字符的 `/messages` `system` 字符串，同时保持非空协议结构与 `user` 轮次交替。
  3. 同步更新 `scripts/remote/cpa-admission-integrity-pin.txt` 至 `c131e08b582197980a8dd32c765489ea98427fcef88115d8e350b8873392ac8e`。
- 本地门禁：`scripts/run_gates.ps1 -RunParallel` exit 0（`1996 passed, 32 skipped, 930 subtests passed`，catalog/build/bandit/ruff/format/mypy 172 files 全过）；Go RE2 校验 `checked=7, failures=[]`。
- BWG 投影与验证：
  - DryRun：`DRY_RUN_OK baseline=da79da8e… candidate=c131e08b… no_swap=true`、`ADMISSION_IDLE_OK`、`ADMISSION_INTEGRITY_OK`。
  - 排空换代：`ADMISSION_SWAP_OK pin=c131e08b582197980a8dd32c765489ea98427fcef88115d8e350b8873392ac8e`，备份 `/opt/cliproxyapi/backups/20261205T101717.036430034Z-admission-429audit-20261205`。
  - 严格 doctor：exit 0，`DOCTOR_CONTRACT_OK`，17 项投影全部 `MATCH`，`admission-integrity=OK`、`admission-health=OK`、`POLICY_OK`、`semantic-policy=OK`、`credential_ban_signals_7d=0`。
  - 宿主机 `nobody` 加载已投影 `cpa-admission.py` 执行 6 项边界回归：`HOST_NOBODY_AUDIT_HARDEN_SIMULATION_OK cases=6`、`config_mount_match=true`（`55f8d269d79d64da`）、`regex_or_config_warnings=0`、`admission_errors_10m=0`。
  - 宿主机真实 `AdmissionHandler -> MockUpstream` 回环 HTTP E2E（零外网，隔离状态/锁路径，校验磁盘 `cpa-admission.py` 哈希为 `c131e08b…`）：`HOST_HTTP_E2E_SIMULATION_OK pin=c131e08b58219798 cases=9`（覆盖既有 6 场景 + 未闭合/混宽反引号 + `U+034F` + 缩进身份行 + 被洗空 `/chat/completions` 与 `/messages` `system` 剔除）。
- 新代际受控实战（2026-12-05T10:49:19Z，公网网关 2 笔最小正向请求，先经新独立离线审计器通过 `pre_audit_ok=true`、`retries=0`，无未清洗负向 A/B）：
  - `antigravity-oauth`（`gemini-4-hydrogen-xhigh`）：`request_id=cadd313680ea43f79c583f5c4aa17c92`，HTTP 200，PONG，客户端总计 2609.4 ms，服务端 PID `434047` `protocol_result=completed`、`sse_last_event=response.completed`、`sse_terminal_seen=true`、`sse_text_finish=stop`。
  - `workbuddy-oauth`（`deepseek-v4.1-flash`）：`request_id=91bd545d87f84c98bc024fce4e7cd872`，HTTP 200，PONG，`stop_reason=end_turn`，客户端总计 1135.5 ms，服务端 PID `434047` `protocol_result=completed`。
  - 后置 `healthz` 为 `ok`，五条车道 `inflight=0`、`pending=0`、`cooldown_active=false`、`failure_streak=0`；近 10 分钟 `regex_or_config_warnings=0`、`admission_level_errors_10m=0`。

## 验收边界与回滚

- 新代际 `c131e08b…` 已独立完成 `repo_verified -> filesystem_projected -> host_loaded -> controlled_live` 全链验收，不等同自然客户端或长期风控 `live_accepted`，不保证消除上游容量/配额 429。
- 管理接口内存态与当前客户端首轮采集两项缺口均已关闭；仍未实施真实客户端升级，
  升级前须用本次回执作为基线重新采集并比对。
- 先在维护锁和请求排空锁下恢复 guardrail 备份并重启复验，再按需要恢复 admission 备份中的源、guard 与 pin 并重启 admission；保留原账号风险与冷却状态。Git 回滚不能替代远端恢复。
