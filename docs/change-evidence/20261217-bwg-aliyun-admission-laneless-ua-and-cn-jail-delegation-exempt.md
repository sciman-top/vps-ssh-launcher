# 双机 admission 无车道 UA 清洗与 CN jail 委派主机豁免留证（2026-12-17）

**性质**：真实远端写入留证（redaction-first）。时间均为 UTC。双机严格串行投影，零并行写两台。
**授权**：用户 2026-12-17 指令"授权按你的推荐/建议连续自动修复和优化，直至完成所有任务"；Codex 车道已定性为永久单账号（凭证维度议题不再提出）。

## 变更摘要（提交 `3d77ead4` + `7c745154`）

- **admission 无车道请求剥库类默认 UA（`scripts/remote/cpa-admission.py`）**：
  - 无车道请求（声明的 astra 中继模型，`lane=None`）此前原样转发全部客户端头，而 CPA 的 openai-compat 执行器会把客户端 `User-Agent` 透传上游（v8.1.29 `ensureOpenAICompatUserAgent`）；上游 #9138 实证 `Python-urllib` 触发 Cloudflare 1010 后被改写为 `insufficient_quota`、模型被冷却 20+ 分钟波及所有客户端。
  - 现对 `lane=None` 请求仅删除库/CLI 默认 UA（`_LIBRARY_CLIENT_HEADER_TOKENS`：`curl/`、`wget`、`python-`、`go-http-client`、`axios/`、`okhttp`、`java/`、`aiohttp`、`node-fetch`、`libcurl`、`powershell` 等）；**agent 拒绝清单刻意不适用于无车道请求**——官方 Codex 桌面 UA 含 "codex" 字样，中继路径依赖该客户端原样通过。CPA 随后替换为自身默认 `cli-proxy-openai-compat`。
  - 完整性 pin 轮换：`5d8a68d545e4099ca22d046f97c9f3f715c3341682b62c6d138f932330a6a3cf` → `8489ec40296d1ff78da91f875e6a302c76682264d04cd3e015ab5c45219eab05`。
- **Aliyun CN jail 委派主机豁免（`scripts/cpa_aliyun_guardrails.ps1`）**：
  - `cpa-cn-gateway` jail 同时计 404 与 401（`maxretry=15 / findtime=600 / bantime=3600`），而 BWG 委派主机 `144.34.229.116` 是跨洋链路（`aliyun-cn-cpa`）唯一来源：12-06→12-17 的 11 天里它名下累计 56 条被计数的 404（全部是运维自身 fail-closed 验证探针），峰值 4 条/600s，距 15 条的封禁线不远。一次墓碑模型扫描或委派密钥失配就会把主机封 1 小时、拖垮全部 CN 车道。
  - 修复：`ignoreip = 127.0.0.1/8 ::1 144.34.229.116/32`。主机认证在先，其认证失败属运维事故须修复而非封禁来源；公网扫描器照常计数。
- **探针工具 UA 钉值（`scripts/cpa_single_shot_probe.py`，`3d77ead4`）**：单发验收载荷显式携带中性 UA `cli-proxy-openai-compat`，不再让 `Python-urllib` 默认值经无车道中继模型直达上游（正是本次 admission 修复所防的形态）；配套回环服务器行为测试。
- **测试**：jail 行为测试按 fail2ban 真实求值顺序（ignoreip 先于 filter 正则）对 Caddy 形状记录断言（委派主机 404/401 不计数、扫描源照常计数、200 不计数）；admission 过滤器断言库默认删除、官方客户端保留、`Originator` 与会话头不动。
- **换代事务脚本**：`outputs/deploy-admission-laneless-ua-20261217.ps1`（`git add -f` 入库），由 2026-12-13 模板程序化派生（`gen_rotate.py`），两个锚定哈希均程序回填、人工零手打。
- **本地门禁**：`scripts/run_gates.ps1 -RunParallel`（Full 档）全绿——2182 passed / 32 skipped。

## 逐台串行投影与验收

### 1. BWG（`13:54Z–13:55Z`，维护锁下三件套换代）

- **DryRun**：`ADMISSION_IDLE_OK`、`ADMISSION_INTEGRITY_OK`、`DRY_RUN_OK baseline=5d8a68d5… candidate=8489ec40… no_swap=true`。
- **Apply（13:55:03Z）**：`BACKUP_READY path=/opt/cliproxyapi/backups/20261217T135503.044117489Z-admission-20261217-laneless-ua`；`ADMISSION_INTEGRITY_OK`×2；`ADMISSION_SWAP_OK pin=8489ec40…`（`cpa-admission.py` + `cpa_request_guard.py`（新 `SOURCE_SHA256`）+ `/etc/vps-ssh-launcher/cpa-admission.sha256` 三件原子轮换）。
- **`-Observe`（13:55:26Z 起）**：`runtime_binary_hash=MATCH`、projection-drift **17/17 MATCH**、`admission-integrity=OK`、`admission-health=OK`、`POLICY_OK`、`semantic-policy=OK`。收尾标记为 `DOCTOR_CONTRACT_OBSERVE_FAILED`，唯一判负项为既有 `lane-hold=FAIL`（antigravity-oauth `account_restricted`，权属用户、未动）；`credential_ban_signals_7d=1` 为已知 12-15 `invalidated_oauth_token`（`9ae43315`）。这些均非本次变更引入。
- **部署后复核（14:06:16Z）**：`live_sha=8489ec40…`；`cpa-admission` active since 13:55:04Z；healthz ok（lanes=6）；**`DEPLOYED_BEHAVIOUR=OK cases=7`**（部署字节行为：无车道剥 `Python-urllib/3.12` / `curl/8.5.0` / `aiohttp`，Codex Desktop UA 与 CPA 默认 UA 原样保留；zhipu 车道照剥；chatgpt 车道保留 `codex_cli_rs`）。

### 2. Aliyun（`13:57Z`，guardrails apply）

- 投影前确认 `cpa-admission-cn` 近 5 分钟零请求。
- **`cpa_aliyun_guardrails.ps1 -Apply`（13:57:35–43Z）**：`BACKUP_DIR=/root/cpa-aliyun-guardrails-backup-20261217T135736.913621300Z`；5/5 `PROJECTION_HASH_VERIFIED`（`cpa-admission.py` sha `8489ec40296d…`）；`CN_CONFIG_HARDENING_APPLIED`、`CADDY_RELOADED_OK`、`FAIL2BAN_CPA_CN_READY`、`ALIYUN_GUARDRAILS_APPLIED`。
- **`-Observe`**：**`ALIYUN_CPA_OBSERVE=OK`**；5/5 drift MATCH；`catalog_contract expected_count=8 undeclared=[] missing=[]`；`credential_placement foreign_enabled=none`；`credential_ban_signals_7d=0`。
- **部署后复核（14:06:19Z）**：`live_sha=8489ec40…`；unit active since 13:57:39Z（CST 21:57:39）；healthz ok holds=none；`DEPLOYED_BEHAVIOUR=OK cases=7`；`jail_file_ignoreip=ignoreip = 127.0.0.1/8 ::1 144.34.229.116/32`；运行态 `fail2ban-client get cpa-cn-gateway ignoreip` 已含 `144.34.229.116`；jail 当前 failed=0 / banned=0。

## 验收矩阵

### 模拟（离线/行为级）

- **jail 豁免离线判定（Aliyun，只读零流量）**：本机 `fail2ban-regex` 1.0.2 无 `--ignoreip` 选项，只能判 filter 侧（真实切片 605 条 401/404 全部 matched，与此前统计一致）。豁免侧改用**守护进程同一库**（`fail2ban.server.filter.Filter`，按其真实判定位置 `processLineAndAdd`→`_inIgnoreIPList`→`addFailure` 计数），线上 failregex + 线上 ignoreip：
  - 合成记录（真实记录做模板，仅换 `remote_ip`/`status`）：免豁免计 4（委派 404/401 + 两扫描源 404，200 不计）；豁免后仅剩 2 条扫描源，委派 0 —— `SYNTHETIC_EXEMPTION=OK`。
  - 真实切片 605 条（245 个源 IP，委派占 56）+ 2 条合成委派记录：免豁免 607 → 豁免后 549，委派 0，其余 244 源逐条不变 —— `REAL_SLICE_EXEMPTION=OK`。
  - `/32` 边界：邻址 `144.34.229.117` 不豁免、扫描源不豁免 —— `DIRECT_EXEMPTION=OK`。
- **admission 部署字节行为**：双机 `DEPLOYED_BEHAVIOUR=OK cases=7`（14:06Z）。
- **本地 Full 门禁**：2182 passed / 32 skipped。

### 受控实战

- **Aliyun 侧**：jail 判定全部离线完成（见上），零上游流量；`-Observe` 全绿。
- **BWG 侧（14:20:45Z，一发、零重试）**：经 `127.0.0.1:8318` 对无车道模型 `gpt-6-astra` 携带 `User-Agent: Python-urllib/3.12` 单发 POST——**HTTP 429（8445ms）**，admission journal `lane=passthrough status=429 capacity=false retry_after=present protocol_result=upstream_error route=chat`。CPA 容器日志定性：`session-affinity: … auth=openai-compatibility:ai.input.im:9ba26320fcf5`；`429 | 8.43s | upstream execution failed: provider=openai-compatible-ai.input.im err={"error":{"message":"Upstream rate limit exceeded, please retry later","type":"rate_limit_error"}}`。
  - **定性**：请求完整穿过新 admission 字节、到达中转站 `ai.input.im`，被其**应用层**结构化限流；非 UA 触发的边缘拦截签名（无 Cloudflare 1010 的秒拒 HTML 403 形态；8.4s 为真实上游转发耗时）。**端到端 200 未获证明**；按探测纪律（禁自动重试）不发第二发，证据时效截至 2026-12-17。
  - **更正**：此前"同路径 10:57Z 仍 200"不成立——admission 对无车道历史请求只记 `model=other route=other` 脱敏桶，当前容器（10:57:28Z 起）`ai.input.im` 渠道仅此一发，无同渠道成功基线。
  - **副作用（源码定性，v8.1.29 `conductor_cooldown.go`/`conductor_refresh.go`）**：openai-compat 429 不带 `transientRateLimit` 标记（`newOpenAICompatStatusError` 未设置），落入通用 429=配额耗尽分支：该渠道 `gpt-6-astra` 模型态冷却 = 上游 `Retry-After`（下限 `minQuotaCooldownFloor=10s`）；无提示则退避阶梯首步（`quotaBackoffBase=1s`，上限 30 分钟）。**实际剩余时长无只读面可查**（`/v8/management/credentials` 仅列 OAuth 凭据文件；`cpa_status.py` 对这两个模型判 `UNOBSERVED`）。
- **CI**：`7c745154` 首跑 4/5 绿，`windows-latest/Python 3.11` 失败 1 个与本次改动无关的时序敏感用例（`test_temp_cleanup_guard.py::test_blocked_cleanup_returns_and_leaks_instead_of_hanging`，泄漏断言竞态；该文件最后触碰为 `922ac317` 目录化重组）。`--failed` 重跑后 **5/5 全绿（14:40:51Z）**。

## 回滚入口

- **BWG**：维护锁下自 `/opt/cliproxyapi/backups/20261217T135503.044117489Z-admission-20261217-laneless-ua` 恢复三件套（`cpa-admission.py`、`cpa_request_guard.py`、`cpa-admission.sha256`），pin 回 `5d8a68d5…`，随后 doctor 复验。
- **Aliyun**：自 `/root/cpa-aliyun-guardrails-backup-20261217T135736.913621300Z` 恢复 jail 配置与投影载荷，`fail2ban-client reload`；删除 ignoreip 中的委派条目即回到修复前状态（主机重新暴露于封禁）。
- Git 回滚不能代替远端恢复。

## 遗留与挂账

- `gpt-6-astra` / `gpt-6.2-astra` 中继端到端 200 待下次真实流量自然验证（本会话零重试纪律下不再主动探）。
- 无车道历史脱敏桶（`model=other route=other`）使回溯归因困难，属既有设计，未在本次范围内调整。
- 凭据错挂主机仅 `-Observe` 能兜住、Trae 车道真实 agent 形态待首用核验——两项既有缺口维持只记录不动作。
