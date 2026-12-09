# BWG + Aliyun 双机 CPA 升级 v8.1.19（daily-cap+overload-retry）留证（2026-12-09）

**性质**：真实远端写入 + release 级证据留档（redaction-first）。时间均为 UTC
（WSL 构建 dry-run `15:31:51Z`–`15:32:09Z`、apply 编译至 `15:36:13Z`，SFTP 上传
`BINARY_UPLOAD_VERIFIED_OK`，BWG 镜像派生 `15:42:08Z`–`15:42:35Z`，BWG 换芯
`15:43:27Z`–`15:43:32Z` + 溯源归档 `15:43:47Z`，BWG 管理面读回/探针
`15:50Z`–`15:55Z`，同源镜像同步 + Aliyun 换芯 `15:56:14Z`–`15:56:34Z`，
Aliyun Observe/三发验收至 `16:00Z`）。
**授权**：用户指令（2026-12-09）"https://github.com/router-for-me/CLIProxyAPI/releases/tag/v8.1.19，你自主在bwg/aliyun VPS上调用/执行本项目的个人 VPS 自动化维护功能，直接更新/升级CPA/插件/zcode-start-plan等的最新版……"

## 裁决

| 事项 | 结论 | 依据 |
|---|---|---|
| CPA v8.1.19 | BWG + Aliyun 逐台升级至同源 `cli-proxy-api-fork:v8.1.19-daily-cap-overload-retry` | 上游 `44c9b4e06f50259502dde8ff106c9614b35180b4`（v8.1.18 之上 9 提交，33 文件 +5557/−280）。现役叠层（daily-cap + 握手期过载重试）上游均无吸收面（纯净 v8.1.19 树 `per-credential-daily-cap`/`enforceAntigravityDailyCap` 与 `overload-retry`/`OverloadRetry` 执行器语义 grep 均 0），两层保留零去化。3-way 合并仓（纯净 v8.1.18 → 补丁树 → 纯净 v8.1.19 merge）仅 `antigravity_executor_execute.go`/`antigravity_executor_stream.go` 三处同边界冲突（上游在 HTTP dispatch 边界新增 `RecordAntigravityBusinessExecutionAttempt`，与我方 `enforceAntigravityDailyCap` 门同位），归并顺序固定「cap 门先行、业务尝试记录紧随」——cap 拦截时不产生业务尝试记录，语义正确；其余 11 文件逐字节一致（新旧补丁除 index 行外 diff 仅 3 处插入+行号顺移）。导出 `scripts/patches/cpa-v8.1.19-daily-cap-overload-retry.patch`（`5ba980e9…`，55206 字节，13 diff 头），对纯净 v8.1.19 `git apply --check` 零冲突（rebuild 脚本 `PATCH_APPLIED_OK` 复证） |
| 上游风控/协议/清洗增量 | 零新增必需配置键，模型目录零浮现，正向吸收多项修复 | `50c994ce`（Codex websocket Home 流错误失效时保留活动回合上下文）、`96fcbaa9`（Antigravity 可清洗 thought signature 的 mid-request failover 记账，`antigravity_request_ownership.go` +434；与我方 cap 门互补）、`44c9b4e0`（Gemini in-band SSE error frame 带上游状态）、`eb589ad9`（Claude provenance 剥离去二次方根查找，性能）、`9e3ef93d`（OAuth 插件候选进入 v8 管理面模型定义，仅管理发现、不可路由）、`13e1e018`（新增 `muse-ember-1.1`，`type=meta`，本部署无 Meta 车道凭据不浮现）。换芯后 BWG/Aliyun 双 Observe `MODEL_IDS_UNKNOWN=none`、`MODEL_CONTEXT_DRIFT=none` 实证 |
| WorkBuddy CN 插件 | 维持 Aliyun 现役 `workbuddy-provider:1.0.2-hardened.3`（BWG 禁用/委派） | 上游当日 `13:46Z` 发布 `workbuddy-provider-v1.0.3`（40 commits/52 文件）：**已合并我方 PR #4（聚合模型发现负缓存）与 PR #5（12-07 fork 提交的刷新单飞/设备头/计费头/429 分类加固，`c756c8dd`）**；但其 12153 语义仍为「flag disabled + `[SESSION-DEAD]` note，停量至手工 re-login」，且 workbuddy 增量文件集（billing/keepalive/main/models/oauth + 测试）不含我方 12-08 generation 加固面（authfile/scheduler/lifecycle/session_dead 均未动，`session_dead_refresh_sha256` digest 登记 + relogin generation 自愈不在其中）——「上游合入同等修复」条件未达成，不覆盖。Aliyun 换芯启动日志 `plugin_pattern_matched=true`（pattern 匹配 `1\.0\.2(?:-hardened\.\*)?`），developer 角色流式差分零 11128 |
| zcode-start-plan | 维持 `zcode-proxy 4.9.1`（Aliyun 独享） | `TriDefender/zcode-api` 最新 release 仍为 `v4.9.1`（2026-11-20），无新版 |
| 风控/缓存/TTFT posture | 维持既有最优基线，零无依据改写 | BWG 管理面读回 `per-credential-daily-cap=150`、`tos-pause-window=2h`、`overload-retry={enabled:true,max-attempts:1,initial-delay:4s}`，`restarts=0`；`cache-canary hit_ratio=0.9956`（`4096/4114`，与 12-08 全等）；双机 `credential_ban_signals_7d=0`；预期红灯仅 BWG `lane-hold=HELD antigravity-oauth:account_restricted`（12-08 同款） |

## 构建与镜像

- 纯净基线：`v8.1.19`（`44c9b4e06f50259502dde8ff106c9614b35180b4`，GitHub ref API 核验）；源码包 sha `092214fba26380dc3c2ade2e50fc3cb12c1db92ab41d12813c30036b7f7f729a`。
- 叠层补丁：`scripts/patches/cpa-v8.1.19-daily-cap-overload-retry.patch`（`5ba980e96494364744cd51e0ecb7d1f0c1a8b6ff8ebd55642ce99f9d54868c23`，55206 字节，13 diff 头）。3-way 合并仓位于 `HG03-work/cpa-v8119-swap-20261209/merge-repo`（纯净 v8.1.18 → 补丁树 → merge 纯净 v8.1.19）。
- **构建站点=本地 WSL**：`scripts/cpa_fork_rebuild.ps1 -BuildSite local -Apply`（Ubuntu-24.04，`go1.26.10 linux/amd64`，glibc 2.39）。Go 测试门全绿后 `BUILT_SHA=6214f27cbdc04bbdf8013e9e8029e2e67937a2e560af8ba5ece7ee78da5fbf8c`。
- 派生镜像：`cli-proxy-api-fork:v8.1.19-daily-cap-overload-retry` = `sha256:7ace1f0f459c90ab50a9734b2a81b0388606086207cfa70806d7d65a39fed24b`，基底 `eceasy/cli-proxy-api:v8.1.19@sha256:678d9bf5a69f84017e3c20a9c0be8b021ea4d34273a4c28a245b6ffe571c8206`（Docker Hub 交叉校验匹配），`BOOKWORM_SMOKE_OK`、`OVERLAY_IDENTITY_OK`、`BUILT_BINARY_SHA_OK`（glibc 门无违例符号）。
- 仓内 pin 提交：`e616ea7`（更新 `scripts/patches/cpa-v8.1.19-daily-cap-overload-retry.patch`、`scripts/patches/README.md`、`scripts/remote/fork-binary.sha256`）。

## 逐台换芯与验收

### 1. BWG（先执行并复验）

- **换芯与归档**：干跑 `PREFLIGHT_OK` → `DRY_RUN_OK`；执行备份 `/opt/cliproxyapi/backups/20261209T154327.439719844Z-swap-to-v8.1.19` → `DRAIN_OK` → `IMAGE_ID_READBACK_OK` → `OVERLAY_STAMP_SEEN` → `START_LOG_CLEAN version=v8.1.19 overlays=daily-cap+overload-retry workbuddy=delegated_disabled intl=closed_dark` → `RUNTIME_BINARY_OK` → `READINESS_OK` → `AUTH_BYTES_UNCHANGED` → `LANE_STATE_DELTA=none` → `SWAP_OK`（零回滚）。溯源归档 `/root/cpa-v8119-fork-provenance`（`PROVENANCE_OK`，清理临时 stage，磁盘余 9.4G）。
- **Guardrails 审计与 Observe**（pin 提交 `e616ea7` 后）：`CPA_PROJECTION_AUDIT=PASS`；`-Observe` 确认 `runtime_binary_hash=MATCH`、17/17 项 `==projection-drift==` `MATCH`、`semantic-policy=OK`、`admission-integrity=OK`、`admission-health=OK`、`oauth_monitor=OK`、`MODEL_IDS_UNKNOWN=none`、`MODEL_CONTEXT_DRIFT=none`、`credential_ban_signals_7d=0`（唯一红灯为预期 fail-closed 告警 `lane-hold=HELD antigravity-oauth:account_restricted`，`DOCTOR_CONTRACT_OBSERVE_FAILED` 即该预期项的包装判定，12-08 同款）。顺序教训复证：doctor 期望值取 **HEAD blob** 的 fork-binary pin（`Get-HeadBlobText`），pin 提交前 Observe 会报 `runtime_binary_hash=MISMATCH`——须先提交 pin 再 Observe（12-08 同序）。
- **管理面读回与受控单发验收（n=1，零重试）**：
  - `/v8/management/config`：`daily_cap=150 tos_pause=2h`、`overload_retry={"enabled":true,"initial-delay":"4s","max-attempts":1}`、`restarts=0`。
  - `cache-canary`（glm-5.3-flash 两连发）：sample2 `hit_ratio=0.9956`（`cache_read_tokens=4096/4114`），`HEALTH_OK`。
  - `deepseek-v4.1-flash`（经 BWG 委派至 Aliyun）：HTTP 200，`finish=stop`，`'PONG'`。
  - `glm-5.3-flash`（经 BWG 委派至 Aliyun）：HTTP 200，`finish=length`（探针 max_tokens=16 被思考 token 占满的形状性结果，车道健康由 canary 两连发实证，未重发）。
  - `gpt-6.1-sol`（宿主本地 `127.0.0.1:8317` 直击）：HTTP 200，`finish=stop`，`'PONG'`，11.72s（与 12-08 公网全链 11.8s 同量级；v8.1.19 触达的 codex executor 路径 + 我方过载重试层验收通过）。
- **公网全链探针前置失效说明**：`scripts/cpa_stream_acceptance.py --model gpt-6.1-sol` 本地返回 `invalid_public_endpoint`（`total_ms=0`，零外发）——根因是本机 `~/.codex/config.toml` 的 `codex_local_access.base_url` 在 12-08 之后已被切至 `http://localhost:5288`（桌面车道指针变更，与本代换芯无关，时间线：12-08 该探针 PASS）。不改用户 codex 配置（托盘车道属用户现场）；改用宿主本地直击等价覆盖 codex executor 面，nginx/admission 公网面由 Observe `public-route-contract` 与 admission journal 覆盖。

### 2. Aliyun（BWG 全链验收通过后执行）

- **同源镜像同步**：由 BWG 导出 `cli-proxy-api-fork:v8.1.19-daily-cap-overload-retry`（tar.gz sha `cd1d8667…`，105.3 MB），经本地 SFTP 双端校验加载至 Aliyun，`IMAGE_SYNC_OK id=sha256:7ace1f0f…`。
- **换芯事务**：干跑 `PREFLIGHT_OK` → `DRY_RUN_OK`（`min_models=5`）；执行备份 `/opt/cliproxyapi-cn/backups/20261209T155629.227940320Z-swap-to-v8.1.19` → `DRAIN_OK` → `IMAGE_ID_READBACK_OK` → `START_LOG_CLEAN version=v8.1.19 plugin_pattern_matched=true` → `RUNTIME_BINARY_OK` → `READINESS_OK` → `AUTH_BYTES_UNCHANGED` → `LANE_STATE_DELTA=none` → `SWAP_OK`（零回滚）。
- **护栏与三发受控单发验收**：
  - `scripts/cpa_aliyun_guardrails.ps1 -Profile aliyun -Observe`：**`ALIYUN_CPA_OBSERVE=OK`**（exit 0；4/4 投影 `MATCH`、5 现役模型齐备 `deepseek-v4.1-flash/glm-5.3-flash/glm-5.3-flash-wb/hy4flash/mimo-v2.6-pro`、4 枚 WorkBuddy CN 凭据全 `fresh`/`assumed_alive=4`/`needs_relogin=0`、`fail2ban_cpa_cn=OK`）。
  - `deepseek-v4.1-flash`：HTTP 200，`finish=stop`，`'PONG'`。
  - `glm-5.3-flash`：HTTP 200，`finish=stop`，`'PONG'`。
  - `deepseek-v4.1-flash` `developer` 角色流式差分探针：`chunks=3 finish=stop done=True err_marker=False`（零 11128，验证 `workbuddy-provider:1.0.2-hardened.3` + v8.1.19 `developer`→`system` 清洗正常）。

## 回滚

- **BWG**：在维护锁与排空锁下自 `/opt/cliproxyapi/backups/20261209T154327.439719844Z-swap-to-v8.1.19` 恢复 `compose.yml` 为 `cli-proxy-api-fork:v8.1.18-daily-cap-overload-retry`（`sha256:9958b5816b7bb90a82b84fba2dc8ee02c0be5b7cd9ac2545b7b4de191179902f`）并 `docker compose up -d --force-recreate --pull never`；仓内 `scripts/remote/fork-binary.sha256` 回退至 `d387571962031216bc6aab7b76e930eb4a84c4a81bed4a5343b8ad80cf216f9b`（Git 回滚不能替代远端恢复）。
- **Aliyun**：在维护锁与排空锁下自 `/opt/cliproxyapi-cn/backups/20261209T155629.227940320Z-swap-to-v8.1.19` 恢复 `/opt/cliproxyapi-cn/compose.yml` 为 `cli-proxy-api-fork:v8.1.18-daily-cap-overload-retry`（同上 id）并 `docker compose up -d --force-recreate --pull never`。

## 证据边界

- 本次探针全部遵守最小探测纪律（受控单发 `n=1`、零重试；glm finish=length 形状性结果未重发）；`antigravity-oauth` 维持 `account_restricted` 锁定未发生成探针；`claude-oauth` 维持退役未接触（doctor 侧 `lane-hold-claude-oauth=HELD authentication_required` 为 unconfigured-tombstone-inert 观察项，gate 不计入）；`glm-5.3-flash-start` 维持目录关闭未探测。
- BWG `proxy_hardening_drift` 本代未触发（`gate_na` reason=本代变更不触及代理硬化面，alternative_verification=Observe 的 `nginx-guardrails`/`public-route-contract` 全 OK）。
- 上游 v8.1.19 的 Antigravity mid-request failover 记账、Codex websocket 回合上下文保留在自然流量窗口的长期表现仍持续观察。
- WorkBuddy 上游 1.0.3（已收编我方 PR #4+#5）与 hardened.3 的并行走势继续观察；仅当上游合入 digest 登记 + relogin generation 同等修复时重开覆盖评估。

## 增补复检（换芯后自然流量窗与稳定性，2026-12-09/10）

- **只读自然流量审计（`cpa_natural_traffic_audit.py --hours 6`，零新探针）**：
  - BWG（`records=9`）：全车道 `upstream_error=0`、零新错误类；4 个 chatgpt 模型（luna/sol/terra/6.2-sol）各 1 次**容量终态**（`capacity=1`）后进入 `model_cooldown` 本地拒绝镜像（90 次 lane_reject）——已知慢性上游甩载形态（11-27 定性），非本代回归；委派 `workbuddy-oauth/hy4flash` 自然完成 1 例（first_text 6.38s、93.5 tok/s）；`passthrough/other n=4 completed=2 other=2` 为管理面/非 SSE 形状。
  - Aliyun：6h admission journal `records=0`——其服务车道（QQ bot 等）为宿主本地直连 8317，不经 admission 面，属拓扑预期覆盖形态，非零流量证明；权威健康证据为 Observe + 三发直击探针。
- **容器稳定性终验（换芯约 30–45 分钟后）**：BWG `status=running restarts=0 started=15:43:29Z`（换芯原启动，零异常）、起机窗 fault 关键词 0；Aliyun `restarts=0 oom=false`，容器于 **`16:29:09Z` 被 docker daemon 重启复活**（同窗并行会话的 daemon.json 日志轮转调优所需，非崩溃），复活后逐字节复验：image `sha256:7ace1f0f…`、容器内 binary `6214f27c…`、compose image 行 `v8.1.19-daily-cap-overload-retry`、起机行 `v8.1.19 +daily-cap+overload-retry`、插件 `workbuddy-provider:1.0.2-hardened.3` 全部保持；复活后 30m 日志 fault 关键词 0。
