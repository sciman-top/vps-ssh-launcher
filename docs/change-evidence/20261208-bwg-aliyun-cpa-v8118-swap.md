# BWG + Aliyun 双机 CPA 升级 v8.1.18（daily-cap+overload-retry）留证（2026-12-08）

**性质**：真实远端写入 + release 级证据留档（redaction-first）。时间均为 UTC
（WSL 编译 `15:42:19Z–15:46:51Z`，BWG 前置 Observe `15:52:05Z`，Aliyun 前置 Observe
`15:53:32Z`，BWG 镜像构建 `15:55:44Z–15:55:56Z`，BWG 换芯 `15:57:42Z–15:57:45Z` +
溯源归档 `15:58:32Z` + 公网/本地验收 `16:01:27Z`，Aliyun 同源镜像同步 + 换芯
`16:06:53Z–16:06:57Z` + Observe/三发验收 `16:07:22Z`；本地记 2026-12-08/09）。
**授权**：用户指令（2026-12-08）"https://github.com/router-for-me/CLIProxyAPI/releases/tag/v8.1.18，你自主在bwg/aliyun VPS上调用/执行本项目的个人 VPS 自动化维护功能，直接更新/升级CPA/插件/zcode-start-plan等的最新版……"

## 裁决

| 事项 | 结论 | 依据 |
|---|---|---|
| CPA v8.1.18 | BWG + Aliyun 逐台升级至同源 `cli-proxy-api-fork:v8.1.18-daily-cap-overload-retry` | 上游 `4b6f627dd4bd86c76248fd5f3e1fbbc01545bdc2`（v8.1.17 之上 12 提交，78 文件）。纯净 v8.1.18 树直接重放合并叠层（daily-cap + 握手期过载重试），仅 3 个重叠文件上下文重排（`config_v8.go`/`config_types.go`/`codex_executor_stream.go`），零冲突导出 `scripts/patches/cpa-v8.1.18-daily-cap-overload-retry.patch`（`334bb4e1…`，55031 字节，13 diff 头）。Aliyun 同步至同一签名镜像（无 chatgpt-oauth 车道，`overload-retry` 保持默认关闭），消除双机二进制分叉 |
| 上游风控/协议/清洗增量 | 零新增必需配置键、零模型目录新增 ID（`internal/registry/` 无变更），正向吸收多项修复 | `4b6f627d`（Codex 订阅共享限额升格凭据级 429 并保留 resets 提示 + bootstrap 透明换号）、`c8c22496`（Codex 跨消息保留显式 pending tool calls）、`a44702ef`（per-credential `disable-image-generation`）、`93ee0b48`（Codex `phase: "commentary"` 路由至 `reasoning_content`）、`c0619387`（Antigravity 全量 5 类 credits/prepaid 余额耗尽识别）、`60be7d9e`（Antigravity 429 `resets in` 与 `LocalizedMessage` 窗口解析）、`5780455b`（pluginhost 非 Responses 插件的 Responses compaction 支持）、`012b0eb0`（Interactions 前置 system/developer 提升与 Devin sanitizer 收窄）、`4264d35a`（Claude cloaked sdk-cli 空 tools 数组） |
| WorkBuddy CN 插件 | 维持 Aliyun 现役 `workbuddy-provider:1.0.2-hardened.3`（BWG 禁用/委派） | `luode0320/cpa-workbuddy-plugin` 的 `workbuddy-provider` 线最新仍为 `v1.0.2`（12-07 新发布系生产未加载的 `opencode-provider`）。Aliyun 当日已运行加固版 `1.0.2-hardened.3`（保留 relogin generation / 防误杀 dead session，提交 `4954db7`），**不得以普通上游 1.0.2 覆盖**；换芯后启动日志确认 `plugin registered plugin_id=workbuddy-provider version=1.0.2-hardened.3`，且 `developer` 角色流式差分探针 HTTP 200 零 11128 |
| zcode-start-plan | 维持 `zcode-proxy 4.9.1`（Aliyun 独享） | `TriDefender/zcode-api` 最新 release 仍为 `v4.9.1`（2026-11-20），`zcode-start-plan.service=active`；`glm-5.3-flash-start` 已于 `9697264` 关闭目录暴露 |
| 风控/缓存/TTFT/清洗 posture | 维持既有最优基线，零无依据改写 | BWG 管理面读回确认 `overload-retry={enabled:true, max-attempts:1, initial-delay:4s}`、`stream-bootstrap-buffering=false`、`disable-codex-cloaking=true`、`model-level-cooling=true`、`kv-store={sync_mode:batch, ttl_refresh_threshold:0.5}`、`session-affinity=true(6h, rebind-on=quota)`、`per-credential-daily-cap=150`、`tos-pause-window=2h`、`shutdown-timeout=15`；`cache-canary hit_ratio=0.9956`（`4096/4114`）；`antigravity-oauth` 维持 `HELD account_restricted`，`claude-oauth` 维持 `RETIRED`，`credential_ban_signals_7d=0` |

## 构建与镜像

- 纯净基线：`v8.1.18`（`4b6f627dd4bd86c76248fd5f3e1fbbc01545bdc2`，GitHub ref API 核验）；源码包 sha `98a71f62d6f24c62e0d7a3f2ab4807c03b1524d0421bedf4648660c9fed9fb8f`。
- 叠层补丁：`scripts/patches/cpa-v8.1.18-daily-cap-overload-retry.patch`（`334bb4e1c5302ebf192e00befe3d98abd814712178106a40ab1adf83a001fad8`，55031 字节，13 diff 头）。
- **构建站点=本地 WSL**：`scripts/cpa_fork_rebuild.ps1 -BuildSite local -Apply`（Ubuntu-24.04，`go1.26.10 linux/amd64`，glibc 2.39）。Go 测试门全绿：`internal/config` 15.84s、`internal/thinking` 0.21s、`internal/runtime/executor/helps` 13.46s、`internal/cache` 0.75s、`internal/pluginhost` 34.21s、`internal/runtime/executor` 定向 0.36s；`OVERLAY_TESTS_OK`。
- 二进制 sha：`d387571962031216bc6aab7b76e930eb4a84c4a81bed4a5343b8ad80cf216f9b`；`GLIBC > 2.36` 符号 0 个（最高 `GLIBC_2.34`），`__isoc23_*` 0 个，`BOOKWORM_SMOKE_OK`，`OVERLAY_IDENTITY_OK`。
- 派生镜像：`cli-proxy-api-fork:v8.1.18-daily-cap-overload-retry` = `sha256:9958b5816b7bb90a82b84fba2dc8ee02c0be5b7cd9ac2545b7b4de191179902f`，基底 `eceasy/cli-proxy-api:v8.1.18@sha256:070b9b60b93edfb691a80b00335fda5822afd08e99cff5c26bdc36640d745f41`（Docker Hub 交叉校验匹配），`BUILT_BINARY_SHA_OK`。
- 仓内 pin 提交：`fba0519`（更新 `scripts/patches/cpa-v8.1.18-daily-cap-overload-retry.patch`、`scripts/patches/README.md`、`scripts/remote/fork-binary.sha256`）。

## 逐台换芯与验收

### 1. BWG（先执行并复验）

- **换芯与归档**：干跑 `PREFLIGHT_OK` → `DRY_RUN_OK`；执行备份 `/opt/cliproxyapi/backups/20261208T155741.472379356Z-swap-v8117-overload-retry-to-v8118` → `DRAIN_OK` → `IMAGE_ID_READBACK_OK` → `OVERLAY_STAMP_SEEN` → `START_LOG_CLEAN version=v8.1.18 overlays=daily-cap+overload-retry workbuddy=delegated_disabled intl=closed_dark` → `RUNTIME_BINARY_OK` → `READINESS_OK` → `AUTH_BYTES_UNCHANGED` → `LANE_STATE_DELTA=none` → `SWAP_OK`（零回滚）。溯源归档 `/root/cpa-v8118-fork-provenance`（`PROVENANCE_OK`，清理临时 stage）。
- **Guardrails 审计与 Observe**（提交 `fba0519` 后）：`CPA_PROJECTION_AUDIT=PASS`；`-Observe` 确认 `runtime_binary_hash=MATCH`、17/17 项 `==projection-drift==` `MATCH`、`POLICY_OK`、`semantic-policy=OK`、`admission-integrity=OK`、`admission-health=OK`、`oauth_monitor=OK`（codex OAuth 余 6 天 / 155.7h）、`MODEL_IDS_UNKNOWN=none`、`MODEL_CONTEXT_DRIFT=none`、`credential_ban_signals_7d=0`（唯一剩余红灯为预期 fail-closed 告警 `lane-hold=HELD antigravity-oauth:account_restricted`）。因 17/17 投影与配置零漂移，未额外触发不必要的 `-Apply` 重启。
- **管理面读回与受控单发验收（n=1，零重试）**：
  - `/v8/management/config`：`MGMT_READBACK_OK` + `AG_RUNTIME_OK 150 2h`；`restarts=0`、`faults_10m=0`。
  - `gpt-6.1-sol`（公网全链 `scripts/cpa_stream_acceptance.py --model gpt-6.1-sol --timeout 90`）：**`PASS`**，HTTP 200，`header_ms=1204ms`，`completed_ms=11844ms`，`data_event_count=9`，`text_matches=true`，`retries=0`，`capacity_marker=false`。
  - `deepseek-v4.1-flash`（经 BWG 委派至 Aliyun）：HTTP 200，`2.66s`，`finish=stop`，`'PONG'`。
  - `glm-5.3-flash`（经 BWG 委派至 Aliyun）：HTTP 200，`1.80s`；`cache-canary` `hit_ratio=0.9956`（`4096/4114`），`HEALTH_OK`。
- **代理硬化漂移只读核查**：`scripts/proxy_hardening_drift.ps1 -Profile bwg` → **`HARDENING_DRIFT=NONE`**。

### 2. Aliyun（BWG 全链验收通过后执行）

- **同源镜像同步**：由 BWG 导出 `cli-proxy-api-fork:v8.1.18-daily-cap-overload-retry`（105.2 MB，tar.gz sha `c9425dde…`），经本地 SFTP 双端校验加载至 Aliyun，`ALIYUN_LOAD_OK id=sha256:9958b581…`。
- **换芯事务**：干跑 `PREFLIGHT_OK` → `DRY_RUN_OK`；执行备份 `/opt/cliproxyapi-cn/backups/20261208T160652.543728799Z-swap-v8117-to-v8118` → `DRAIN_OK` → `IMAGE_ID_READBACK_OK` → `START_LOG_CLEAN version=v8.1.18 plugin=workbuddy-provider:1.0.2-hardened.3` → `RUNTIME_BINARY_OK` → `READINESS_OK` → `AUTH_BYTES_UNCHANGED` → `LANE_STATE_DELTA=none` → `SWAP_OK`（零回滚）。
- **护栏与三发受控单发验收**：
  - `scripts/cpa_aliyun_guardrails.ps1 -Profile aliyun -Observe`：**`ALIYUN_CPA_OBSERVE=OK`**（4/4 投影 `MATCH`、`config_hardening=OK`、5 现役模型齐备、4 枚 WorkBuddy CN 凭据全 `fresh` / `assumed_alive=4` / `needs_relogin=0`、`fail2ban_cpa_cn=OK`、`container_mem=57.79MiB / 384MiB`、`restarts=0`、`faults_10m=0`）。
  - `deepseek-v4.1-flash`：HTTP 200，`0.73s`，`finish=stop`，`'PONG'`。
  - `glm-5.3-flash`：HTTP 200，`1.51s`。
  - `deepseek-v4.1-flash` `developer` 角色流式差分探针：HTTP 200，`2.59s`，`done=True`，`err_marker=False`（零 11128，验证 `workbuddy-provider:1.0.2-hardened.3` + v8.1.18 `developer`→`system` 清洗正常）。

## 回滚

- **BWG**：在维护锁与排空锁下自 `/opt/cliproxyapi/backups/20261208T155741.472379356Z-swap-v8117-overload-retry-to-v8118` 恢复 `compose.yml` 为 `cli-proxy-api-fork:v8.1.17-daily-cap-overload-retry`（`sha256:d8476ac5439fad0096d34225a8dde834090e05d2fbfc58bae304556a8960e831`）并 `docker compose up -d --force-recreate --pull never`；仓内 `scripts/remote/fork-binary.sha256` 回退至 `b1695ef6e8850c46626100774d40c1d652364311db4d19f6c85927e2f3116329`（Git 回滚不能替代远端恢复）。
- **Aliyun**：在维护锁与排空锁下自 `/opt/cliproxyapi-cn/backups/20261208T160652.543728799Z-swap-v8117-to-v8118` 恢复 `/opt/cliproxyapi-cn/compose.yml` 为 `cli-proxy-api-fork:v8.1.17-daily-cap`（`sha256:2acc9671f20486cbad68fde48175a74871e25bd097d044d3795852c7afb025e6`）并 `docker compose up -d --force-recreate --pull never`。

## 证据边界

- 本次探针全部遵守最小探测纪律（受控单发 `n=1`、零重试）；`antigravity-oauth` 维持 `account_restricted` 锁定未发生成探针；`claude-oauth` 维持退役未接触；`glm-5.3-flash-start` 已从目录关闭未探测。
- BWG 24h 日志里存在的 `ai.input.im/gpt-6-astra` 503 群与 `glm-5.4 <== glm-5.4-wb` 168h 滚动替换告警均为换代前的历史/上游现象（`glm-5.4-wb` 已于 `9697264` 关闭），非本代回归。
- `overload-retry`（`1 / 4s`）与 v8.1.18 `subscription_sharing_usage_limit_exceeded` 429 分类在自然流量窗口的长期表现仍持续观察。

## 增补复检与工作流沉淀

- **GitHub Actions CI（`d736f0b`）**：`CI`（run `48103549779`）与 `Documentation checks`（run `48103549788`）双双 `completed/success`。
- **BWG 代理车道只读验收**：`scripts/proxy_lane_acceptance.ps1 -Profile bwg` 8/8 车道（`reality-xray`、`reality-xray-alt`、`reality-fallback`、`xhttp-reality`、`xhttp-tls`、`cdn-ws`、`hysteria2-base`、`hysteria2-obfs`）全部 `PASS`，**`ACCEPTANCE_RESULT=PASS`**。
- **双机 `/v1/responses` 线形受控单发（n=1，零重试）**：
  - BWG `glm-5.3-flash`（`max_output_tokens=256`）：HTTP 200，`2.87s`，`resp_status=completed`，`text='GLM53_V8118_OK'`；换芯后 admission 4/4 `completed`、`lane_rejects=0`、容器 `faults=0`。
  - Aliyun `deepseek-v4.1-flash`（`max_output_tokens=128`）：HTTP 200，`0.79s`，`resp_status=completed`，`text='WB_RESP_V8118_OK'`（实证 v8.1.18 `pluginhost` Responses 路径 + `workbuddy-provider:1.0.2-hardened.3` 无回归）。
- **可复用换代工作流沉淀**：新增参数化交付与换芯脚本 `scripts/cpa_fork_transfer.py`（`upload-binary`/`sync-image`）与 `scripts/cpa_fork_rollout.ps1`（`BuildImage`/`SwapBwg`/`SwapAliyun`/`ArchiveProvenance`，默认 dry-run，锁注册表入账 `tests/test_lock_registry.py`），配套单元测试 `tests/test_cpa_fork_rollout.py` 并更新 `docs/runbooks/cpa-fork-image-derivation-rfc.md`，终结连续六代在 `outputs/` 手工复制改常量的脆弱流程。
