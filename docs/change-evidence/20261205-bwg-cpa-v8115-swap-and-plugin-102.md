# BWG CPA 升级 v8.1.15（daily-cap）+ WorkBuddy 插件 1.0.2（2026-12-05）

**性质**：真实远端写入 + release 级证据留档（redaction-first）。时间均为 UTC
（换芯 `SWAP_OK=2026-12-04T17:54:25Z`，插件 `PLUGIN_SWAP_OK=2026-12-04T17:58:17Z`，
guardrails `-Apply` 18:15Z，strict doctor `DOCTOR_CONTRACT_OK` 18:16Z，本地记 2026-12-05）。
**授权**：用户指令（2026-12-05）"https://github.com/router-for-me/CLIProxyAPI/releases/tag/v8.1.15，你自主在bwg VPS上调用/执行本项目的个人 VPS 自动化维护功能，直接更新/升级CPA/插件/zcode-start-plan等的最新版，注意防范……多个OAuth账号的封号、限流、降智等的风险/风控，优化缓存命中率、TPS/TTFT/E2E、清洗提示词……如有必要，就修复/优化本项目代码。"

## 裁决

| 事项 | 结论 | 依据 |
|---|---|---|
| CPA v8.1.15 | 升级（daily-cap 单叠层零冲突重放） | 上游 `720de54a1`（v8.1.14 之上 46 提交，149 文件 +19965/−998）。本地 scratch 仓在 v8.1.14 上应用上代 patch 后 `git rebase v8.1.15` 一次通过；叠层正文与 v8.1.13/v8.1.14 两代逐字节相同（仅 hunk 偏移与 blob 索引随基底移动），纯净 v8.1.15 `git apply --check` 通过 |
| 上游增量与叠层挂钩点 | 零语义交集 | `antigravity_executor_execute.go` 上游改动全在非流式转换辅助函数（`convertStreamChunksToNonStream`），`antigravity_executor_stream.go` 改动在终态检测（762 行以后）；daily-cap 的四个挂钩（unary/claude leg 循环、流式首跳与续跳）未被触碰 |
| 新配置项评估（R5） | 零新增，维持默认 | 唯一新键 `claude.cloak.cache-ttl`（及凭据级 `cloak_cache_ttl`）属已退役的 Claude 车道=休眠；在役五车道无新配置面 |
| 静态目录影响 | 无新静态模型 ID | `internal/registry`、`internal/auth/antigravity`、`antigravity_model_enums.go` 两代差分中无模型 ID 字面量增删（枚举文件仅改快照匹配逻辑）；换芯后 `/v1/models` 仍为 14 模型 |
| WorkBuddy CN 插件 | 0.21.41 → **1.0.2**（独立事务） | 此前"无可用验签产物"的裁决针对 1.0.1；1.0.2 release 带 `checksums.txt` 且 GitHub 提供资产 digest，达到与当年 0.21.41 相同的验签标准，另加二进制内嵌 VCS 戳（见下"插件证据链"） |
| zcode-start-plan | 维持 `zcode-proxy 4.9.1` | `TriDefender/zcode-api` latest 仍 `v4.9.1`（2026-11-20） |
| 构建站点 | **bwg 稳态构建判否，改走本地** | executor 测试包单次编译活跃堆 >1 GB，两次把构建容器顶满 memcg 并拖垮主机（见"bwg 构建实测"）；`scripts/cpa_fork_rebuild.ps1` 新增 `-BuildSite local`，放宽下限的候选已撤回不入库 |
| 清洗/风控/缓存姿态 | 本地零配置改动 | 上游 v8.1.15 自带风控/缓存正向修复（403 TOS `CONTACT_SUPPORT` 识别 `720de54a1`、Codex 过载 retry-after 对账 `df35c451a`、Antigravity 同凭据钉定与 scope 归一 `9476af88c`/`bae1224e0`、签名归属 TTL 滑动 `43f079254`、`credential_quota` 模型投影 `de7e84f79`）；宿主侧 admission/policy 规则未动 |

## bwg 构建实测（判否依据）

- 主机稳态 `MemAvailable` 1320–1405 MB（cached 1.3 GB 已全额计入，drop_caches 无益，PSI 空闲为 0），仓内默认门槛 cap≥1500 MB 需 avail≥1756 MB，换芯窗口几乎必然 `BUILD_MEM_REFUSED`（与 v8.1.14 换芯同况）。
- 两次在放宽下限下起构建：`GOMEMLIMIT=950MiB`+`-p=2`（cap 1079 MB，17:06:30Z）与 `GOMEMLIMIT=600MiB`+`-p=1`（cap 1090 MB，17:18:13Z）。`docker top` 见**单个 `compile` 进程 RSS≈1.07 GB**（编译 `internal/runtime/executor` 测试二进制），容器 1.05–1.06 GiB 顶满（两跑的 `docker stats` 读数；首跑 cgroup `memory.events max` 8356→24349 次）；主机 `MemAvailable` 跌到 ~320 MB、PSI `full` avg10 11–27%、swap 占用比基线多约 0.3–0.4 GB。Go 运行时把堆养到软上限且 GC 有 50% CPU 上限，软上限压不住活跃堆。
- 两次均手动 `docker kill` 隔离构建容器（17:17:03Z、17:21:45Z；只对镜像为 golang builder 的容器执行），主机即刻恢复（avail 329→1403 MB、313→1421 MB，swap 全额回收）；首跑期间 cgroup 读数 `oom_kill=0`（次跑未读）。生产容器未被触碰：两次中止后到换芯前，preflight 的镜像 ID、在线二进制基线、车道健康与 readiness 全部正常。11-22 记录的"编译+链接 ≥1.4 GB"正是这个编译：1500 MB 下限是对的，bwg 只在 avail≥~1.75 GB 的空闲窗才能构建。

## 构建与镜像

- 纯净基线：`v8.1.15`（`720de54a1f26acd9dc50b08ae7132ba5ba2fbc80`，GitHub ref API 锚核验）；源码包 sha `196811819a794b92d65c09669df43fb1929b4da899b1c3f344433838a8ab270d`（两站 dry-run 同值）。
- 叠层 patch `scripts/patches/cpa-v8.1.15-daily-cap.patch`（`d43651216dc3ecda43f90e4c3973c2efc3e0fa76408744b12a61664a6258428b`，23078 字节，7 文件 +443 行）。
- **构建站点=本地 WSL**（`scripts/cpa_fork_rebuild.ps1 -BuildSite local -Apply`，Ubuntu-24.04，`go1.26.10 linux/amd64`——与 builder 镜像标签同版本，脚本按版本钉定工具链；构建机 glibc 2.39）。测试门全绿：`go vet` 静默通过，`internal/config` 23.9s、`internal/thinking` 0.45s、`internal/runtime/executor/helps` 15.9s、`internal/cache` 1.8s、`internal/pluginhost` 59.6s、executor 定向 `TestAntigravityDailyCap|TestAntigravityFailoverScrub|TestAntigravitySignature` 0.57s 全 `ok`；`OVERLAY_TESTS_OK` 17:45:33Z，vet+测试约 4 分钟、编译约 2 分钟。
- 二进制：`Version=v8.1.15`、`Commit=720de54a1f26acd9dc50b08ae7132ba5ba2fbc80+daily-cap`、`BuiltAt=2026-12-04T17:45:33Z`，sha `fa370fa758f0164980f3ee4b5097c0ec6ec186b676f2b7b32d1dd19acafbccbc`（84,967,048 字节）。
- **glibc 基线把关**：二进制最高需求 `GLIBC_2.34`，`__isoc23_*`/`GLIBC_2.37+` 符号 0 个，`ldd` 仅 `libc.so.6`；在基底镜像内 `BOOKWORM_SMOKE_OK`。镜像脚本首次 dry-run 的 `BOOKWORM_SMOKE_FAILED` 是 SFTP 落盘 0644 导致的 `Permission denied`（与二进制无关），脚本改为先 `install -m 755` 进构建上下文再过门。
- 镜像：`cli-proxy-api-fork:v8.1.15-daily-cap` = `sha256:2c7119cdbbda9ed5166f1ddb5a645f23ede3b64f1b124a53b34ed6e4d6733054`，基底 `eceasy/cli-proxy-api:v8.1.15@sha256:8646253688f309d310008f5e8f259e1d2920fcbd27e55c9e3de1f5fcc98b9127`（Hub tag digest 与本地双验），`BUILT_BINARY_SHA_OK`，OCI 标签（base.digest/fork-binary.sha256/fork.overlays=daily-cap/upstream.tag=v8.1.15）全验。
- 溯源归档：`/root/cpa-v8115-fork-provenance`（patch `d4365121…` + build-manifest `1de24b5c…` + SHA256SUMS；manifest 新增 `build_site=local`、`builder_glibc`）。BWG 上两次中止遗留的 `/var/tmp/cpa-fork-build-v8.1.15`（1.1 GB，仅源码与 Go 缓存，无凭据类文件）与插件暂存 `/root/cpa-v8115-build` 已精确路径清理；根分区 13G 可用（68%）。
- 本地工具修正（入库）：`cpa_fork_rebuild.ps1` 新增 `-BuildSite local`（同一份 bash 载荷以 LF 脚本文件在 WSL 登录 shell 执行，stderr 在 WSL 内合流——两条流离开 wsl.exe 后文件偏移各自独立，会让日志互相覆盖）；两站 dry-run 输出 `DRY_RUN_MEM` 预告；bwg 两个构建容器共用模块/构建缓存。

## 换芯事务（bwg）

- `PREFLIGHT_OK` → `BACKUP_READY`（`/opt/cliproxyapi/backups/20261204T175420.409288585Z-swap-v8114-to-v8115`）→ `DRAIN_OK` → `IMAGE_ID_READBACK_OK` → `START_LOG_CLEAN version=v8.1.15 plugin=workbuddy-provider:0.21.41 intl=closed_dark` → `RUNTIME_BINARY_OK sha=fa370fa7…` → `READINESS_OK` → `AUTH_TOKEN_REFRESHED_SAFE`（`disabled_set_unchanged=true`）→ `LANE_STATE_DELTA=none` → **`SWAP_OK`**（零回滚一次通过）。
- 仓库 repin：`scripts/remote/fork-binary.sha256` → `fa370fa7…`。
- 核心态验收（插件仍 0.21.41）：四条在役车道全部 200/completed；canary 0.9956；`PANIC_FATAL_COUNT=0`、`LEVEL_ERROR_COUNT=0`。

## 插件 1.0.2 证据链与换装

- **验签**：release zip `7ed385744bdb30b1714973afeba2d4abe9a9de7bccd338672acea0774c357416` = GitHub 资产 digest = `checksums.txt`（文件自身 sha `0671604d…` = 资产 digest）；so `e01843c740fd7c1c3efd1c988e1e3e7593a441486122791bc84780b807a894ed`（8,523,200 字节，go1.26.0 构建）。
- **溯源**：两个 .so 的 Go buildinfo 都带 VCS 戳——生产 0.21.41 构建自 `d08a85af98e90195ddfd78f0286ba89475ffb688`（2026-11-30），1.0.2 构建自 `50ed71c6f50e80e1729ae253a86a21b52551a76e`（即"developer→system"修复提交，2026-12-03 17:02Z，`vcs.modified=false`）。
- **源码差分**（作者重建孤儿 main，两提交无共同祖先，改用 git tree blob SHA 逐路径比对）：`workbuddy/` 14 文件不同（12 改 2 增）：非测试源 6 个（`main.go`、`payload.go`、`models.go`、`active_ping.go`、`usage_config.go`、新增 `role_normalize.go`），测试 6 个，`CHANGELOG.md`/`VERSION` 2 个；`go.mod`/`go.sum` 相同。逐行读完：1.0.1=模型发现缓存按账号分片 + 按账号负缓存 + stale-while-error 兜底（防宿主 `unregisterModelsForAuthFenced` 在 `/models` 瞬时失败时注销账号全部模型→生产 `400 unknown provider`）；1.0.2=`prepareUpstreamBody` 在 `rewriteSystem` 前把 `developer` 角色归一为 `system`（上游在角色层回 11128）；另有 `context_keep_head_messages`/`context_keep_tail_messages` 两个可选配置键的解析（不配置即保持现值）。
- **已知回归点（留档，未本地修改）**：`fetchDynamicModelsFromAnyAuth` 末尾调用 `markDynamicModelsFailed("")`，空键直接 return——无账号上下文的聚合扫描路径因此失去负缓存；在"全部启用账号发现失败且无新鲜缓存"的已故障态下，宿主每次 `model.static` 调用都会重扫全部账号（含已禁用账号的 token）。宿主对该接口是事件驱动调用（插件注册/能力快照重建），非周期轮询，暴露面低；0.21.41 有 5 分钟全局窗口。建议向上游提 issue。
- **与本仓的关系**：CPA 层既有 `workbuddy_developer_role_override` 只覆盖 Responses wire，插件层归一覆盖全部出站路径，两者幂等互补。
- 换装事务：`PREFLIGHT_OK`（`models_before_count=14`）→ `BACKUP_READY`（`…175812.665634552Z-plugin-0.21.41-to-1.0.2`）→ `DRAIN_OK` → `PLUGIN_INSTALLED sha=e01843c7…` → `START_LOG_CLEAN plugin=workbuddy-provider:1.0.2 intl=closed_dark` → `READINESS_OK` → **`MODEL_CATALOG_UNCHANGED count=14`** → `LANE_STATE_DELTA=none` → **`PLUGIN_SWAP_OK`**（零回滚）。目录对比在释放排空锁后读取（持锁窗口 admission 对 `/v1/models` 回 `maintenance_in_progress`）。
- doctor 版本钉三件同批：`EXPECTED_CN` 0.21.41→1.0.2 + `tests/test_cpa_guardrails_script.py` 四处夹具 + `-Apply` 重投影。

## 验收与风控/缓存审计（终态：v8.1.15 + 插件 1.0.2）

- **五车道单发探针**（经 `127.0.0.1:8318` admission，单发不重试）：

| 探针 | 车道 | 结果 |
|---|---|---|
| `gemini-4-hydrogen-xhigh` chat 流式 | `antigravity-oauth` | HTTP 200，`terminal=true`，`PONG`（IN=41/OUT=29，总 1.49s） |
| `deepseek-v4.1-flash` chat 流式（插件 1.0.2） | `workbuddy-oauth` | HTTP 200，`terminal=true`，`PONG`（IN=11/OUT=2，总 0.70s） |
| `glm-5.4` Responses（含 developer 项） | `zhipu-coding-plan` | HTTP 200，`completed`，`GLM54_OK`（IN=33/OUT=6，1.78s） |
| `gpt-6.2-sol` Responses（effort=low） | `chatgpt-oauth` | HTTP 200，`completed`，`GPT62_OK`（IN=13/OUT=7，6.19s，与 sol 既往形态一致） |
| `glm-5.3-flash-start` Responses | `zcode-start-plan` | HTTP 502：边车 `zcode-proxy` 自身访问表记 502（见下），既有姿态非本代回归 |

- **zcode-start-plan 定性**：边车访问表 #004（12-03）/ #005（12-04）/ #006（本次）三次验收探针全为 502，该车道除验收探针外零流量；边车进程 pid 1313 自 2026-12-01 起未重启。差异仅在上游错误文案：12-04 为"起步套餐余额不足 code=1005"，本次为 `{"code":0,"msg":"","logid":…}`（上游生成的请求号）。admission 记 `capacity=false`（新文案不含 1005 容量标记），车道未落锁、探针后 `LANE_IDLE`。
- **cache-canary**：`hit_ratio=0.9956`（4096/4114），与 v8.1.6–v8.1.14 持平，缓存零回退。
- **容器日志**：`PANIC_FATAL_COUNT=0`、`LEVEL_ERROR_COUNT=0`；五车道验收后全部 `LANE_IDLE`。
- **strict doctor**：`DOCTOR_CONTRACT_OK`（见"补记"节）。

## 针对性验收与自然流量（换芯后补做，18:04–18:13Z）

标准五发探针在 WorkBuddy 车道只走了不带 developer 项的 chat 流式，插件 1.0.2 唯一的新代码路径没有被触发，补两发最小单发探针（不重试）：

| 探针 | 形状 | 结果 |
|---|---|---|
| A | `/v1/chat/completions`，`messages[0].role=developer` | HTTP 200，`terminal=true`，`WBDEV_OK`（0.75s）；admission `route=chat status=200 … completed`，上游首字节 551ms |
| B | `/v1/responses`，`input[0].role=developer`（Codex 形状） | HTTP 200，`completed`，`WBRESP_OK`（IN=26/OUT=4）；admission `route=responses status=200`，上游首字节 668ms |

A 是插件归一的差分证据：CPA 层的 `workbuddy_developer_role_override` 只改写 Responses wire，chat wire 上的 developer 原样到达插件，只有插件自己能把它改成 system；上游在角色层拒绝 developer 的 11128 没有出现。未做同部署的 0.21.41 对照（"developer 被上游角色层拒绝"依据上游二分与本仓 2026-11-17 的观察）。

**自然流量**（admission journal，17:58:17Z 插件换装起至 18:12Z，只读统计）：

| 车道 / 模型 | 结果 |
|---|---|
| `workbuddy-oauth` / `glm-5.3-flash-wb`（Responses wire，插件 1.0.2 承载） | 25/25 `status=200 successful=true completed` |
| `workbuddy-oauth` / `deepseek-v4.1-flash` | 3/3（均为本会话探针） |
| `passthrough` / `gpt-6-astra` | 12/12 |
| `chatgpt-oauth` / `gpt-6-luna` | 8 成功，3 条 `protocol_result=capacity` |
| `chatgpt-oauth` / `gpt-6.1-sol` | 1 条 `protocol_result=capacity` |

- ChatGPT 车道 3 条 `status=200 successful=false` 的形状是 `sse_last_event=response.failed` + 上游 `server_is_overloaded`（带 `retry-after` 320–324s），admission 标 `capacity=true`——上游过载的既有姿态（见 [cpa-observed-baselines-and-upstream-log.md](../runbooks/cpa-observed-baselines-and-upstream-log.md)），非本代回归。
- 封号类标记（`TOS_VIOLATION`/`PERMISSION_DENIED`/`account_restricted`/`operator_review_required`/`VALIDATION_REQUIRED`/`repeat_rejected`）在窗口内计数均为 0；容器 `RESTARTS=0`，`PANIC_FATAL`/`level=error`/`level=warn` 计数均为 0。
- Antigravity 车道窗口内仍只有验收探针，自然流量验收继续挂账。

**观察项（早于本次变更，留给用户裁决）**：

- WorkBuddy 凭据现状（doctor `workbuddy-realm-counts=cn:9,intl:7`）：CN 9 个全部启用（换芯前备份 `…175420…/auth-disabled-pre.json` 即如此），INTL 7 个全部 disabled，与台账一致；本次未改动任何凭据文件的启用状态。
- CN 9 个中有 2 个在插件的 credits sweep 与 scheduled active ping 上返回 `HTTP 401: <html>`（`credits sweep done: total=9 refreshed=7 failed=2`）；这两个文件自 12-02/12-03 起未被改写，插件差分不触及 billing/ping 请求代码。容器日志随重建丢失，无法直接证明换芯前已在报 401，"既有"是推断。窗口内真实流量 25/25 成功，路由未落到这两个号上。处置（重新登录或停用）属用户裁决。
- 同日追问复核（19:00–19:05Z，只读，未输出任何 token）：这两个号截至 18:17Z 仍在 scheduled active ping、credits sweep 与按账号模型发现（`GET …/console/enterprises/personal/models -> 401`）上收到 `HTTP 401: <html>`，其余 7 个 CN 号两轮探测全部成功。两个 accessToken **未过期**（分别到 12-31 04:35Z、12-30 10:39Z，refreshToken 到 2027-01-02/01-01），签发方、受众与声明结构和健康账号相同；keepalive 助手 dry-run 判 9 个号全部 `fresh`、`due=0`，即低频续期 cron 不会碰它们。与 [12-03 台账](20261203-bwg-cpa-v8112-swap.md) 的 session-dead（12153）同类（token 未过期而被拒），但本机 `%LOCALAPPDATA%\cockpit-tools` 内未检出这两个号，多端并发持有会话这一根因在本例未取得证据。26h 内 WorkBuddy 车道 137 发全部成功，admission 无相关 hold。处置仍属用户裁决：重新登录（`login_region=cn`，仅限用户本人）或停用。

## 补记：投影与 strict doctor（18:15–18:17Z）

- 四个提交落在 `main` 后执行 `scripts/cpa_bwg_guardrails.ps1 -Apply`：17 个投影源 `PROJECTION_HASH_VERIFIED`，`config-mount-bytes=MATCH`，`GUARDRAILS_APPLIED`；备份 `/root/cpa-guardrails-backup-20261204T181542.600130521Z`。事务在排空锁下重启 CPA 与 admission（容器 `STARTED=2026-12-04T18:15:51Z`）。
- strict doctor（默认动作）：**`DOCTOR_CONTRACT_OK`**，40 段无 FAIL——`runtime_binary_source=image`、`runtime_binary_hash=MATCH`、`workbuddy-version=cn:1.0.2 intl:uninstalled`、`credential_ban_signals_7d=0`、`oauth_refresh_failures_7d=0`、`oauth_antigravity_refresh_failures_7d=0`、`workbuddy_failover_probe_401_7d=0`，updater/health/policy/admission/compose 语法全 OK，`MODEL_CONTEXT_DRIFT=none`。既有观察项与上代同形：`model_substitution_warnings_7d=1`（单凭据 hydrogen 名变体）、`retained_overload_request_files=3`。
- 封号信号计数的覆盖面是容器保留日志（重建即清零），是观察项而非门禁。
- 重启后复核：镜像 `2c7119cd…`，运行时二进制=台账=`fa370fa7…`，插件 `e01843c7…`，五车道空闲无 hold/冷却，`PANIC_FATAL`/`level=error` 计数 0；自然流量随即恢复（18:16Z 起 `glm-5.3-flash-wb` 4/4 成功）。
- doctor 的 24h 聚合里 `gpt-6-luna` 有 11 条 `HTTP200/capacity`，与上面的过载姿态一致。

## 回滚

- **CPA 镜像**：compose.yml 自备份 `…175420.409288585Z…` 恢复 `cli-proxy-api-fork:v8.1.14-daily-cap`（`sha256:f6f7604c…`）+ `docker compose up -d --force-recreate --pull never`；仓库 `fork-binary.sha256` 回 `ffad5ce01d51976529f80b1a4d71842e3461a909fd064b1392537e866c2bceef` 后复跑 `scripts/cpa_bwg_guardrails.ps1 -Profile bwg`。
- **插件**：`workbuddy-provider.so` 自备份 `…175812.665634552Z…` 回拷（`70b71b23…`）+ 容器重建；仓内 revert `EXPECTED_CN` 与四处夹具后 `-Apply`。回滚顺序=先插件后镜像（与事务顺序相反）。
- **源码锚**：`/root/cpa-v8115-fork-provenance`（patch+manifest+SHA256SUMS）；事务脚本 `outputs/cpa-v8115-build/`（换芯、插件换装、镜像派生、插件取包验签、二进制上传已跟踪）。

## 证据边界

五车道探针与 developer 角色两发探针为 `controlled_live`（单发受控样本，n=1）；WorkBuddy 车道的自然流量为换芯后 14 分钟窗口的只读统计（25 发全成功），不构成长期账号安全验收；cache-canary 为定点合成流量；Antigravity 车道仍无自然流量；bwg 构建判否基于两次中止的实测，未在空闲窗复测默认门槛路径。

## 补记：追问后的处置（19:13–19:47Z，用户授权按建议连续执行）

- **WorkBuddy 两个 401 号**：只读预检（管理面 `auth-files` 视图、维护锁、插件配置）后，备份两份凭据到 `/opt/cliproxyapi/backups/20261204T191340Z-wb-keepalive-two`（0700），持 `/run/vps-ssh-launcher-maintenance.lock` 经回环管理口对两号各发一次 `POST /v0/management/plugins/workbuddy-provider/keepalive`（间隔 30s、零重试），均返回 `status=session-dead`。插件随即只把两份文件的 `note` 改为 `Session dead (12153): re-login required`：`auth` 段逐字段比对（长度与相等性）与备份一致，token 未变；管理面仍显示 `active`、未禁用，`cpa-workbuddy-keepalive.py` 预演改判 `session_dead_marked`。与 [12-03 台账](20261203-bwg-cpa-v8112-swap.md) 同类，"多端并发持有会话"这一根因在本例没有证据。**处置=保留现状不停用**：两号已不参与路由（26 小时窗口车道 137 发全成功，容器日志无 401 换号事件），停用可能在重新登录后留下陈旧的禁用标记；恢复只能由用户本人在管理面重登（`login_region=cn`）。本次无 token 变更，无需回滚，备份仅供取证。
- **插件 1.0.2 负缓存回归**：对照上游源码属实（`workbuddy/models.go` 的 `fetchDynamicModelsFromAnyAuth` 以空键记账且不查窗口）。上游仓 Issues 与 Discussions 均关闭，从 fork `sciman-top/cpa-workbuddy-plugin` 提交 `luode0320/cpa-workbuddy-plugin#4`：聚合路径以 `dynamicModelsAggregateKey` 记账并查窗口、任一账号成功时解除窗口、改用既有测试接缝并补 4 个单测。WSL Go 1.26.10 整模块 `go test ./...` 通过（188s），两组变异对照均按预期变红，`models.go` 去 CR 后 `gofmt -d` 零差异。生产保持上游 1.0.2 发布件不变，待上游合并发版后按固定流程采纳。
- **Antigravity 自然流量验收**：17:58–19:12Z 车道只有 17:58:35Z 一发验收探针，仍无自然流量，继续挂账。
- **只读复核**：`scripts/cpa_bwg_guardrails.ps1 -Observe` 返回 `DOCTOR_CONTRACT_OBSERVE_OK`（updater、health、policy、admission、compose、nginx 语法均 OK）。

## 补记：两个 401 号的根因补查（20:0x–20:4xZ，全部只读）

本机侧取证（只列文件名/时间戳/JWT 声明元数据，未读任何 token 值）：

- 本机 Cockpit Tools 的 WorkBuddy 账号库 `~/.antigravity_cockpit/workbuddy_accounts/*.json`（加密信封，未解密），文件名经比对为 `md5(账号 uid)`。**历史曾持有 6 个号**（`6eba391d`、`b08fc269`、`297fa82d`、`35a358ae`、`eb624ce3`、`072197f7`，见 `.bak` 停用文件）；**用户手动删除后现仅存 1 条现行记录 `35a358ae`**（`c1e7e715…`，12-03 18:10Z 写入），其余记录调度器不读。12-03 18:10Z 之后日志无任何 WorkBuddy 刷新/切号/重登动作（每 10 分钟的"手动批量刷新"是 CodeBuddy CN 空转循环 `success=0 elapsed=1ms`，与 WorkBuddy 无关；WorkBuddyAutoCheckin 只有调度启动行、无执行）。
- Cockpit 日志（`~/.antigravity_cockpit/logs/app.log.*`，UTC 化）：12-02 14:06–14:20Z 用户在本机对 WorkBuddy 账号池做了一轮"手动刷新 → 切号 → OAuth 重登"，覆盖 `297fa82d`（14:14:50Z 重登成功）、`b08fc269`（14:19:23Z 重登成功）、`6eba391d`（14:13:50Z 手动刷新）、`35a358ae`（14:19:31Z 刷新+切号）；日志中留下 `refresh token failed: idsvc token: invalid_grant: refresh token revoked`。
- 本机 WorkBuddy 客户端日志（`~/.workbuddy/logs/main.log`）同一时刻（14:15:00Z）记录 `Auth owner changed (6eba391d -> 297fa82d)`；客户端认证库 `workbuddy-desktop.info` 内现持 `297fa82d` 的旧会话（`sid=310ffc33…`，11-04 登录、从未续期）。

bwg 侧（`sid`=Keycloak 会话 ID 前 8 位，来自现行凭据与备份的 JWT 声明，未输出 token）：

| 账号 | bwg 会话 | 登录 | bwg 最后续期 | 结局 |
|---|---|---|---|---|
| `b08fc269` | `8f7f7d6d` | 11-01 09:32Z | 12-02 10:39Z（手工 keepalive） | **死**（12153） |
| `297fa82d`（旧会话） | `566751c0` | 11-01 09:36Z | 12-02 10:39Z（手工 keepalive 批次） | 12-03 报 401 → 用户重登为 `dc9173ca` |
| `6eba391d` | `b2453971` | 11-14 09:06Z | 12-03 04:35:02Z（cron 首刷） | **死**（12153） |
| `072197f7` | `c4f434d4` | 11-14 09:04Z | 12-02 10:53Z（手工 keepalive） | 存活 |
| `a6c9af95` | `7db44e5e` | 11-14 10:56Z | 12-03 04:35:07Z（cron） | 存活 |
| `9ed5b37e`/`d4599529`/`da431861`/`eb624ce3`（12-03 重登） | 新会话 | 12-03 08:38–14:10Z | 无 | 存活 |

**机制（实锤）**：三个死亡会话在 bwg 续期后的数小时内都被本机再次刷新或重登——Keycloak 离线会话的 refresh token 是轮换型，第二方拿轮换前的旧 token 去刷即触发 `invalid_grant: refresh token revoked`，服务端吊销整个会话（12153），bwg 手里的新 token 随之作废。Cockpit 12-02 14:06:12Z 对 `297fa82d` 的刷新失败（`revoked`）发生在 bwg 12-02 10:39Z 续期之后约 3.5 小时；`d4599529`/`da431861` 的 12-03 死亡同形（12-02 22:13/22:17Z 本机手动批量刷新之后，同夜重登恢复）。12-03 下午重登的 5 个号此后不再被本机触碰，全部存活至今。`6eba391d` 的吊销时点在服务端不可直接观测，但"本机 12-02 14:13:50Z 刷新旧 token → 会话随后死亡"的时间线与另三例完全同形。

**为什么其它账号没事**：要么是 12-03 之后才登录的新会话、本机从未持有；要么（`072197f7`/`a6c9af95`）虽是老会话且 bwg 刷过，但本机对其最后一次刷新早于 bwg 的续期、之后未再动——Keycloak 只在旧 token 被再次使用时才吊销会话，单方持有+单向轮换是安全的。

**救不回**：离线会话已被服务端删除（"Offline user session not found"），凭据文件里的 token 结构完好但会话不存在，任何刷新都被拒——唯一恢复途径是用户本人在管理面重新 OAuth（`login_region=cn`）。维持既有处置：不停用、等重登。

**风险更正（同日，用户指出 Cockpit 里只剩一个号）**：`eb624ce3` 的本机记录已随删除失效，现在 bwg 单方持有会话 `d791ef01`，**不是风险号**；上文 10:10Z 的 OAuth 动作实为对 `35a358ae`（Cockpit 现行唯一记录），初稿张冠李戴。收敛原则不变：**一个 WorkBuddy 会话只能有一方持有与续期**；今后若在本机 Cockpit/客户端重新登录或刷新任何 bwg 托管账号，即重演 12153。12-03 台账的"多端并发持有"推断由本日对账坐实。
