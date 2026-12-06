# BWG + Aliyun 双机 CPA 升级 v8.1.17（daily-cap）留证（2026-12-06）

**性质**：真实远端写入 + release 级证据留档（redaction-first）。时间均为 UTC
（Aliyun 前置 Observe `12:04:50Z`，BWG 前置 Observe `12:05:18Z`，WSL 编译
`12:07:30Z–12:10:52Z`，BWG 镜像构建 `12:15:51Z`，BWG 换芯 `12:16:35Z` +
Guardrails `-Apply` `12:16:59Z`，Aliyun 镜像同步 `12:20:59Z`，Aliyun 换芯
`12:23:48Z` + 验收 `12:24:02Z`；本地记 2026-12-06）。
**授权**：用户指令（2026-12-06）"https://github.com/router-for-me/CLIProxyAPI/releases/tag/v8.1.17，你自主在bwg/aliyun VPS上调用/执行本项目的个人 VPS 自动化维护功能，直接更新/升级CPA/插件/zcode-start-plan等的最新版……"

## 裁决

| 事项 | 结论 | 依据 |
|---|---|---|
| CPA v8.1.17 | BWG + Aliyun 逐台升级至同源 `cli-proxy-api-fork:v8.1.17-daily-cap` | 上游 `b2e9927fc1f8be7e4c801f1bec58a8fe6c2a3f00`（v8.1.16 之上 27 提交，135 文件）。纯净 v8.1.17 树直接重放 `cpa-v8.1.16-daily-cap.patch` 零冲突，生成规范补丁 `scripts/patches/cpa-v8.1.17-daily-cap.patch`（`1f277109…`，23062 字节） |
| 上游风控/协议/清洗增量 | 零新增配置项，自动吸收多项关键修复 | 无 `internal/config/` 变更，无需改写护栏策略；上游自带 TOS 刷新禁用与锁序修复（`5aafdb44`）、凭据锁定态对账保留（`bb6c99c3`）、Claude `x-claude-code` 头大小写/顺序/beta 对齐（`53e6d28d`）、Codex HTTP/WS 请求头完整透传（`b2e9927f`）、Antigravity failover 请求 ID 轮换（`1e9aa8e8`）、请求级策略错误隔离（`0d88003c`）、延迟目录停冷自动探测（`3422c3f6`）、取消态防空流误冷却（`0956c97c`）、Gemini schema 清洗加固（`3390e40c`）与模型注册表去重（`cd81979d`） |
| WorkBuddy CN 插件 | 维持 `1.0.2`（BWG 禁用/委派，Aliyun 启用） | `luode0320/cpa-workbuddy-plugin` 最新 release 仍为 `workbuddy-provider-v1.0.2`（2026-12-03）；Aliyun 启动日志确认 `plugin registered plugin_id=workbuddy-provider version=1.0.2` |
| zcode-start-plan | 维持 `zcode-proxy 4.9.1`（Aliyun 独享） | `TriDefender/zcode-api` 最新 release 仍为 `v4.9.1`（2026-11-20），无需升级 |
| 宿主机基线与护栏 | 沿用 12-06 加固基线，零漂移 | BWG `kv-store`（`batch`/`0.5`）、admission 清洗（`0091cefd…`）与 17 项投影全部 `MATCH`；Aliyun 4 项投影全部 `MATCH`、`config_hardening=OK`、`fail2ban_cpa_cn=OK` |

## 构建与镜像

- 纯净基线：`v8.1.17`（`b2e9927fc1f8be7e4c801f1bec58a8fe6c2a3f00`，GitHub ref API 核验）；源码包 sha `86a62b1ca990fa9caf6cf71a1b281c12b5cac6bf50b4c40d762d9f758ec9f9c2`。
- 叠层 patch：`scripts/patches/cpa-v8.1.17-daily-cap.patch`（`1f2771091e4822d3baf17f5f5a7e55914665d9c2ed2b95fdfff092402b85e2d3`，23062 字节）。
- **构建站点=本地 WSL**：`scripts/cpa_fork_rebuild.ps1 -BuildSite local -Apply`（Ubuntu-24.04，`go1.26.10 linux/amd64`，glibc 2.39）。Go 测试门全绿：`internal/config` 13.04s、`internal/thinking` 0.30s、`internal/runtime/executor/helps` 11.73s、`internal/cache` 0.61s、`internal/pluginhost` 30.55s、`internal/runtime/executor` 定向 0.28s；`OVERLAY_TESTS_OK`。
- 二进制 sha：`54cd004c5330f353ad78ac5556259d80f808789e0b5c4b1e15d28d0635b054af`；`GLIBC > 2.36` 符号 0 个，`BOOKWORM_SMOKE_OK`。
- 派生镜像：`cli-proxy-api-fork:v8.1.17-daily-cap` = `sha256:2acc9671f20486cbad68fde48175a74871e25bd097d044d3795852c7afb025e6`，基底 `eceasy/cli-proxy-api:v8.1.17@sha256:e82783f73cfa5032d0b8f6c028117574b2d1c2ddca22b3f00aff41708d3e03ac`，`BUILT_BINARY_SHA_OK`。
- 仓内提交与门禁：提交 `7271996`（更新 `scripts/patches/cpa-v8.1.17-daily-cap.patch`、`scripts/patches/README.md`、`scripts/remote/fork-binary.sha256`）；`scripts/cpa_bwg_guardrails.ps1 -AuditProjection` `PASS`；`scripts/run_gates.ps1 -RunParallel` 退出码 0（`2003 passed, 32 skipped, 933 subtests passed`）。

## 逐台换芯与验收

### 1. BWG（先执行并复验）

- **换芯与归档**：干跑 `DRY_RUN_OK` → 备份 `/opt/cliproxyapi/backups/20261206T121631.214156261Z-swap-v8116-to-v8117` → `DRAIN_OK` → `IMAGE_ID_READBACK_OK` → `START_LOG_CLEAN version=v8.1.17 workbuddy=delegated_disabled intl=closed_dark` → `RUNTIME_BINARY_OK` → `READINESS_OK` → `AUTH_BYTES_UNCHANGED` → `SWAP_OK`；溯源归档 `/root/cpa-v8117-fork-provenance`（`PROVENANCE_OK`）。
- **Guardrails `-Apply` 与 `-Observe`**：备份 `/root/cpa-guardrails-backup-20261206T121648.240397679Z`，17 项 `PROJECTION_HASH_VERIFIED`，`config-mount-bytes=MATCH`，`READY_STATUS=200`，`GUARDRAILS_APPLIED`；提交 `7271996` 后 `-Observe` 确认 `runtime_binary_hash=MATCH`、`POLICY_OK`、`semantic-policy=OK`、`admission-integrity=OK`、`admission-health=OK`（唯一红灯为预期 fail-closed 告警 `lane-hold=HELD antigravity-oauth:account_restricted`）。
- **受控单发验收与读回**：
  - `deepseek-v4.1-flash`（经 BWG 委派至 Aliyun）：HTTP 200，`PONG`，`1.69s`。
  - `glm-5.4`（经 BWG 委派至 Aliyun Responses）：HTTP 200，`completed`，`GLM54_V8117_OK`，`6.4s`。
  - `gpt-6.2-sol`（`chatgpt-oauth`）：单发遇 OpenAI 上游 `502 server_is_overloaded`（`retry-after: 367s`），admission 与 CPA 立即遵循冷却、零重试；同期自然流量 `gpt-6-astra` 持续 `200 OK` 且缓存命中 >85%（`52352/60169`）。
  - `cache-canary`：`hit_ratio=0.9956`（`4096/4114`），`HEALTH_OK`。
  - 管理面读回：`MGMT_READBACK_OK`（`kv_sync_mode="batch"`、`kv_ttl_refresh_threshold=0.5`、`antigravity_daily_cap=150`、`antigravity_tos_pause="2h"`、`shutdown_timeout=15`）；`RESTARTS=0`、`PANIC_FATAL_COUNT=0`。

### 2. Aliyun（BWG 验收通过后执行）

- **同源镜像同步**：由 BWG 导出 `cli-proxy-api-fork:v8.1.17-daily-cap`（105.1 MB，tar.gz sha `31f89511…`），经本地 SFTP 双端校验加载至 Aliyun，`ALIYUN_LOAD_OK id=sha256:2acc9671…`（与 BWG 完全同源）。
- **换芯事务**：干跑 `DRY_RUN_OK` → 备份 `/opt/cliproxyapi-cn/backups/20261206T122344.354038016Z-swap-v8116-to-v8117` → `DRAIN_OK` → `IMAGE_ID_READBACK_OK` → `START_LOG_CLEAN version=v8.1.17 plugin=workbuddy-provider:1.0.2` → `RUNTIME_BINARY_OK` → `READINESS_OK` → `AUTH_BYTES_UNCHANGED` → `SWAP_OK`。
- **护栏与三车道单发验收**：
  - `scripts/cpa_aliyun_guardrails.ps1 -Profile aliyun -Observe`：`ALIYUN_CPA_OBSERVE=OK`（4/4 `MATCH`、`config_hardening=OK`、9 模型齐备、5 枚 WorkBuddy CN 凭据均 `fresh`、`fail2ban_cpa_cn=OK`、`container_mem=74.72MiB / 384MiB`）。
  - `deepseek-v4.1-flash`：HTTP 200，`PONG`，`0.51s`。
  - `glm-5.4`：HTTP 200，`completed`，`GLM54_ALI_V8117_OK`，`4.41s`。
  - `glm-5.3-flash-start`：HTTP 502（`3.97s`，与 12-05/12-06 上游起步套餐既成基线一致，非本代回归）。
  - `ALI_RESTARTS=0`、`ALI_PANIC_FATAL=0`。

## 回滚

- **BWG**：在维护锁与排空锁下自 `/opt/cliproxyapi/backups/20261206T121631.214156261Z-swap-v8116-to-v8117` 恢复 `compose.yml` 为 `cli-proxy-api-fork:v8.1.16-daily-cap`（`sha256:6294b664…`）并 `docker compose up -d --force-recreate --pull never`；仓内 `fork-binary.sha256` 回退至 `7e8ee99b526bdb372c6ea6c8ed59136bcbf884f56629453c7a18dd68a716361f`（Git 回滚不能替代远端恢复）。
- **Aliyun**：在维护锁与排空锁下自 `/opt/cliproxyapi-cn/backups/20261206T122344.354038016Z-swap-v8116-to-v8117` 恢复 `/opt/cliproxyapi-cn/compose.yml` 为 `cli-proxy-api-fork:v8.1.16-daily-cap` 并 `docker compose up -d --force-recreate --pull never`。

## 证据边界

BWG 与 Aliyun 探针均为受控单发（`n=1`、零重试）；`antigravity-oauth` 因用户已删号并维持 `account_restricted` 锁定未执行生成探针；`chatgpt-oauth` 两次单发（`12:18Z` `retry-after: 367s`、`12:33Z` `retry-after: 321s`）均已抵达 OpenAI 上游并收到 `sequence_number: 3` 的实时 `502 server_is_overloaded`，按风控纪律均未重试。

## 增补复检（12:33Z–12:35Z）

- **BWG `chatgpt-oauth` 冷却后单发补验**：前置 `LANE_BEFORE` 确认 `cooldown_active=false, hold_reason=null, inflight=0, pending=0`；单发 `gpt-6.2-sol`（`6.2s`）返回 OpenAI 上游实时 `502 server_is_overloaded`（`retry-after: 321s`，`sequence_number: 3`），零重试收口，`LANE_AFTER` 归空闲。
- **BWG 代理硬化与 11 车道只读验收**：
  - `scripts/proxy_hardening_drift.ps1 -Profile bwg`：**`HARDENING_DRIFT=NONE`**（伪装站、REALITY shortId/target/flow/alt-SNI、Nginx stealth、XHTTP front、Hysteria2 masquerade/obfs、CDN fallback、合并订阅、TLS 证书 `2027-01-10`、Google IPv4、防火墙基线全部 `ok`）。
  - `scripts/proxy_lane_acceptance.ps1 -Profile bwg`：11 条代理车道（`reality-xray`、`reality-xray-alt`、`reality-fallback`、`reality-xray-public`、`xhttp-reality`、`xhttp-tls`、`cdn-ws`、`hysteria2-base`、`hysteria2-base-public`、`hysteria2-obfs`、`hysteria2-obfs-public`）全部 `PASS`，**`ACCEPTANCE_RESULT=PASS`**。
