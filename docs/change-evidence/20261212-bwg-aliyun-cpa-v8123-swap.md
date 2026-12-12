# BWG + Aliyun 双机 CPA 升级 v8.1.23（daily-cap+overload-retry）+ gpt-6.3-astra 开名留证（2026-12-12）

**性质**：真实远端写入 + release 级证据留档（redaction-first）。时间均为 UTC。
构建干跑 `09:03Z`、编译+Go 测试门至 `09:07Z`（`BUILT_SHA=d0544b04…`），
SFTP 三件套 `BINARY_UPLOAD_VERIFIED_OK`，BWG 镜像派生 `09:13Z`（基底
`eceasy/cli-proxy-api:v8.1.23@sha256:e62a131c…`，镜像 `sha256:c0f3885b…`）。
BWG 换芯首次干跑 `09:16Z` `PREFLIGHT_READINESS_FAILED`（见下节根因），
用户裁决开名后：开名事务 `4733e66`（Full gates PASS 2079 tests）→ BWG
`-Apply` `GUARDRAILS_APPLIED` → doctor 终验绿 → pin 提交 `1964349` → BWG
换芯 `09:40:47Z`–`09:40:50Z` `SWAP_OK` → 溯源归档 `PROVENANCE_OK 09:41Z` →
验收轮（管理面读回/三发/canary）→ 用户确认联网正常（AskUserQuestion）→
镜像同步 `IMAGE_SYNC_OK 09:49Z` → Aliyun 换芯 `09:50:21Z`–`09:50:26Z`
`SWAP_OK` → Aliyun Observe 首轮 DRIFT（开名投影未同步）→ Aliyun
`-Apply` `ALIYUN_GUARDRAILS_APPLIED 09:51Z` → Observe 复验 OK → 三发+
developer 流式差分全绿。

**授权**：用户指令（2026-12-12）"v8.1.23，你在bwg/aliyun VPS上直接更新/升级
CPA/插件/zcode-start-plan等的最新版……"；任务中途用户裁决追加
"CPA中开放gpt-6.3-astra"；Aliyun 动作前经 AskUserQuestion 获用户确认
"正常，继续 Aliyun"。

## 裁决

| 事项 | 结论 | 依据 |
|---|---|---|
| CPA v8.1.23 | BWG + Aliyun 逐台升级至同源 `cli-proxy-api-fork:v8.1.23-daily-cap-overload-retry` | 上游 `60c4f9a7395c20c140d244740a766158137efbae`（v8.1.20 之上 126 文件 +17231/−795，三代 v8.1.21/22/23 合计）。现役叠层（daily-cap + 握手期过载重试）上游零吸收面（纯净 v8.1.23 树 `enforceAntigravityDailyCap`/`per-credential-daily-cap` grep 0；codex 命中的 overload 字样系上游既有 bootstrap 失败转移机器）。3-way 归并（仓 `HG03-work/cpa-v8123-swap-20261212/merge-repo`）**零冲突**：交集文件仅 `config_types.go`/`config_v8.go`，ort 自动合并；新旧补丁（去 index 行）diff 仅 2 处 hunk 头行号顺移，正文逐字节一致。导出 `scripts/patches/cpa-v8.1.23-daily-cap-overload-retry.patch`（`d5f5fb45…`），对纯净 v8.1.23 `git apply --check` 零冲突（rebuild `PATCH_APPLIED_OK` 复证） |
| 上游风控/协议/清洗增量 | 零新增必需配置键，模型目录 `gpt-6.3-astra`/`gemini-nano-banana-3` 等，正向吸收多项修复 | v8.1.21：HTTP/1.1 transport + **MetaConfig 专用** connection-pool（默认 `enabled=false`、本部署无 Meta 凭据=latent）、Claude cloak `caller-system-as-reminder`（claude-oauth 退役=latent，默认关）、Antigravity Hub 2.39.0 + 合成缺失 Claude tool call ID（agy HELD=latent）、pluginhost 对 opt-out 拦截器省略请求体、Codex→Gemini usageMetadata 缓存/推理 token 映射。v8.1.22：Claude cloak 移动 system 块后保持 global cache scope（PR #9003）、OpenCode 子会话 date pin 按 `x-opencode-session-id` 隔离、Codex websocket usage 继承 reasoning effort。v8.1.23：Vertex per-model context override 与函数参数流式（无 Vertex 车道=latent）、Codex persistent/ultra effort 枚举（客户端自选，默认无行为变化）。换芯后双机 `MODEL_IDS_UNKNOWN=none`、`MODEL_CONTEXT_DRIFT=none` 实证零意外浮现 |
| gpt-6.3-astra 开名（用户裁决） | chatgpt-oauth 车道挂名 + `codex_api_key_exclusions` 同钉（API-key 车道永不抢注），`oauth_exclusions` 不动 | 换芯前 readiness 预检失败根因=该模型经 Codex OAuth 动态发现浮现于 BWG `/v1/models`（上游为账号启用），不在钉定 allowed 集→目录门按设计 fail-closed。开名事务按 [cpa-catalog-change-checklist.md](../runbooks/cpa-catalog-change-checklist.md) 执行：真源 manifest 11 文件（含 `--sync` 派生 4 文件、4 个 CHOICE_SITES 入口点、READY 文案、2 runbook），`CATALOG_CHECK=PASS`，full gates PASS（receipt tree `e4fc6636…`，2079 tests，336.8s），`4733e66` → BWG `-Apply` → doctor `MODEL_IDS_UNKNOWN=none`、`catalog_oauth_missing=none`、`catalog_oauth_aliases` 含新名。Aliyun 投影同步于换芯后补 apply（首轮 Observe DRIFT 2 文件即此，复验 4/4 MATCH） |
| 开名生成级验收 | 契约级完成；生成级挂起=上游容量**持续饱和**（用户要求的收口复验轮亦终局于此） | 经 admission 全链（8318）四发终局（跨 ~1h 四个独立事务轮次，逐发留痕）：#1 `502 server_is_overloaded`（`retry-after=327`，`sequence_number=3` 流内帧——上游**接受模型名**，非 400 model_not_found）；#2/#3 admission 429 `official_account_admission_circuit_open`（模型级冷却镜像 74s/25s，**sibling gpt-6.1-sol 同窗 6.2s pong 正常**）；#4（~50min 后收口复验轮）`502 server_is_overloaded`（`retry-after=359`）——1h 内 502/429/429/502 四点一致，定性为该新模型上游容量持续饱和（账号级逐发裁定，launch-day 需求叠加），**本地不可修**（与 chatgpt 车道容量甩载定性一致：勿多账号/勿降压缩/勿缩冷却）；冷却自愈，交自然流量落地 |
| WorkBuddy CN 插件 | 维持 Aliyun 现役 `workbuddy-provider:1.0.2-hardened.3`（BWG 禁用/委派） | 上游 12-12 `v1.1.1` 增量仅 `main.go`/`panel.go`/`panel.html`（面板 token 授权到期时间展示），**不含 12-08 generation 加固面**（authfile/scheduler/lifecycle/session_dead digest+relogin generation）→「上游合入同等修复」条件仍未达成；换芯 `START_LOG_CLEAN plugin_pattern_matched=true` 实证未覆盖 |
| zcode-start-plan | 维持 `zcode-proxy 4.9.1`（Aliyun 独享） | `TriDefender/zcode-api` 最新 release 仍 `v4.9.1`（2026-11-20），无新版；换芯后边车 `systemctl is-active=active` |
| 风控/缓存/TTFT posture | 维持既有最优基线，零无依据改写 | BWG 管理面读回 `per-credential-daily-cap=150`、`tos-pause-window=2h`、`overload-retry={enabled:true,max-attempts:1,initial-delay:4s}`（key sha8 `22bd415f` 锚定）；BWG cache-canary sample2 `hit_ratio=0.9956`（input 4114 > 4096 最小可缓存前缀阈值手筋，与 12-09 持平）；双机 `credential_ban_signals_7d=0`（BWG Observe，八类全 0）；预期红灯仅 BWG `lane-hold=HELD antigravity-oauth:account_restricted` 与 claude-oauth unconfigured-tombstone-inert（12-08/09/11 同款） |

## 构建与镜像

- 纯净基线：`v8.1.23`（`60c4f9a7395c20c140d244740a766158137efbae`，GitHub ref API 核验；外置仓已 fetch 三代 tag）。tarball 当次下载 sha `be69e19f…`（字节 sha 跨日不稳定，内容级核验以 `git -c core.autocrlf=false archive` 等价为准）。
- 叠层补丁：`scripts/patches/cpa-v8.1.23-daily-cap-overload-retry.patch`（`d5f5fb452d0f2ccd5fa59231e97e23e1499b4e219c913d3aad09f382aba67c79`，13 diff 头）。
- 构建站点=本地 WSL：`cpa_fork_rebuild.ps1 -BuildSite local -Apply`（Ubuntu-24.04，go1.26.10，glibc 2.39），Go 测试门全绿 `BUILT_SHA=d0544b04e4bac223039061d1bb0038d92354d2181767287747d3863bfb8ac66f`。
- 派生镜像：`cli-proxy-api-fork:v8.1.23-daily-cap-overload-retry` = `sha256:c0f3885b4ed460dd35b279f729539e8da1996783ba18917928b36d241920a0db`，基底 `eceasy/cli-proxy-api:v8.1.23@sha256:e62a131cd2921c90d8fee43d75a7100ae3256446fe1ab38b54e0591159fe0cff`（`BASE_DIGEST_OK` Docker Hub 交叉校验），`BOOKWORM_SMOKE_OK`、`OVERLAY_IDENTITY_OK`、`FORK_BINARY_SHA_OK`。
- 仓内提交：`4733e66`（开名 11 文件）+ `1964349`（pin：补丁+README+`scripts/remote/fork-binary.sha256`）。

## 逐台换芯与验收

### 1. BWG（先执行并复验）

- **换芯前只读探针**：`running restarts=0 started=2026-12-11T13:24:21Z image=sha256:94957e6e… oom=false`、compose v8.1.20、磁盘余 26G（与 12-11 终态逐字节一致）。
- **首次换芯干跑失败与根因**（09:16Z）：`PREFLIGHT_READINESS_FAILED`（`LOCAL_CONTRACT_FAILED` ×6=wait_readiness 重试循环）。远端 `cpa-health.py readiness` 静默 exit 20；定向取证 `/v1/models` 12 id 中 `UNKNOWN=['gpt-6.3-astra']`（Codex OAuth 动态发现浮现，目录门 fail-closed 按设计）。**生产 v8.1.20 在 09:16Z 前后即处于 readiness 不绿状态**（上游 12-11 深夜至 12-12 为账号启用新模型所致），非本次换芯动作引入。
- **开名事务**：见裁决表；BWG `-Apply` 备份 `/root/cpa-aliyun…/cpa-guardrails-backup-20261212T095127…`（BWG 侧 guardrails 备份随 apply 日志）+ doctor 终验全绿。
- **换芯与归档**：干跑 `PREFLIGHT_OK` → `DRY_RUN_OK`（pin 提交 `1964349` 后）；执行备份 `/opt/cliproxyapi/backups/20261212T094046.343203603Z-swap-to-v8.1.23` → `DRAIN_OK` → `IMAGE_ID_READBACK_OK` → `OVERLAY_STAMP_SEEN` → `START_LOG_CLEAN version=v8.1.23 overlays=daily-cap+overload-retry workbuddy=delegated_disabled intl=closed_dark` → `RUNTIME_BINARY_OK sha=d0544b04…` → `READINESS_OK` → `AUTH_BYTES_UNCHANGED` → `LANE_STATE_DELTA=none` → `SWAP_OK`（零回滚）。溯源归档 `PROVENANCE_OK`（stage 清理，磁盘余 26G）。
- **Guardrails Observe**：`runtime_binary_hash=MATCH`；projection-drift 全 MATCH；`admission-integrity=OK`、`semantic-policy=OK`、`oauth_monitor=OK`、`MODEL_IDS_UNKNOWN=none`、`MODEL_CONTEXT_DRIFT=none`、`credential_ban_signals_7d=0`（八类全 0）；`catalog_oauth_aliases=gpt-6-luna,gpt-6.1-sol,gpt-6.1-terra,gpt-6.2-sol,gpt-6.3-astra`、`catalog_oauth_missing=none`；唯一红灯为预期 `lane-hold=HELD antigravity-oauth:account_restricted`（包装判定，同前三代）。
- **管理面读回与受控单发验收（n=1 each，零重试）**：
  - `/v8/management/config`：`daily_cap=150 tos_pause=2h`、`overload_retry={"enabled":true,"initial-delay":"4s","max-attempts":1}`；key sha8 `22bd415f`。
  - `glm-5.3-flash`（经 BWG 委派至 Aliyun）：HTTP 200 `finish=stop 'pong'` 3.0s。
  - `deepseek-v4.1-flash`（委派）：HTTP 200 `finish=stop 'pong'` 0.8s。
  - `gpt-6.1-sol`（宿主本地 8317 直击）：HTTP 200 `finish=stop 'pong'` 6.2s。
  - `gpt-6.3-astra`：#1 8318 admission 全链 `502 server_is_overloaded`（上游接受模型名）；#2/#3 admission 429 模型级冷却镜像（74s/25s）；三发即停。
  - **cache-canary**：sample1 `hit_ratio=0.0000`、sample2 `cache_read=4096 hit_ratio=0.9956`（input_tokens=4114，>4096 阈值）。
- **容器身份**：`running restarts=0 started=2026-12-12T09:40:48Z image=sha256:c0f3885b… oom=false`。

### 2. Aliyun（用户确认 BWG 联网正常后执行）

- **同源镜像同步**：BWG 导出（tar.gz sha `90d0c979…`，105.9 MB）经本地 SFTP 双端校验加载，`IMAGE_SYNC_OK id=sha256:c0f3885b…`。
- **换芯前只读探针**：compose v8.1.20、磁盘余 23G、zcode-start-plan active、备份目录含 12-11 条目。
- **换芯事务**：干跑 `PREFLIGHT_OK`（`min_models=5`）→ 执行备份 `/opt/cliproxyapi-cn/backups/20261212T095021.720636703Z-swap-to-v8.1.23` → `DRAIN_OK` → `IMAGE_ID_READBACK_OK` → `START_LOG_CLEAN version=v8.1.23 plugin_pattern_matched=true`（hardened.3 保持）→ `RUNTIME_BINARY_OK` → `READINESS_OK` → `AUTH_BYTES_UNCHANGED` → `LANE_STATE_DELTA=none` → `SWAP_OK`（零回滚）。
- **投影同步与护栏**：首轮 Observe `ALIYUN_CPA_OBSERVE=DRIFT`——`cpa-admission.json`/`cpa_provider_routes.json` 2 文件 MISMATCH（开名事务仅 apply 至 BWG，HEAD 已含新投影）；`cpa_aliyun_guardrails.ps1 -Apply`（备份 `/root/cpa-aliyun-guardrails-backup-20261212T095127…`，`PROJECTION_HASH_VERIFIED` 对齐 HEAD）→ 复验 `ALIYUN_CPA_OBSERVE=OK`（4/4 投影 MATCH、5 现役模型齐备、4 枚 WB CN 凭据全 `fresh`/`assumed_alive=4`/`needs_relogin=0`、`fail2ban_cpa_cn=OK`）。
- **三发受控单发验收**（key sha8 `10325c8e`）：
  - `deepseek-v4.1-flash`：HTTP 200 `finish=stop 'pong'` 0.6s。
  - `glm-5.3-flash`：HTTP 200 `finish=stop 'pong'` 1.3s。
  - `deepseek-v4.1-flash` `developer` 角色流式差分探针：`chunks=4 done=True err_marker=False` 0.7s（零 11128，`workbuddy-provider:1.0.2-hardened.3` + v8.1.23 `developer`→`system` 清洗正常）。
- **容器身份**：`running restarts=0 oom=false started=2026-12-12T09:51:29Z image=sha256:c0f3885b…`；边车 `zcode-start-plan` active。

## 回滚

- **BWG**：在维护锁与排空锁下自 `/opt/cliproxyapi/backups/20261212T094046.343203603Z-swap-to-v8.1.23` 恢复 `compose.yml` 为 `cli-proxy-api-fork:v8.1.20-daily-cap-overload-retry`（`sha256:94957e6e503c35948b324ec37a9ccf89bac3fa5486dd50e453880d89049213ca`）并 `docker compose up -d --force-recreate --pull never`；仓内 `scripts/remote/fork-binary.sha256` 回退至 `2452d35d5450ae6192a8692cde055cb8424990354bb1dfb1d5ba8aeaa8d4db2c`（Git 回滚不能替代远端恢复）。
- **Aliyun**：在维护锁与排空锁下自 `/opt/cliproxyapi-cn/backups/20261212T095021.720636703Z-swap-to-v8.1.23` 恢复 compose 为 v8.1.20 镜像（同上 id）。
- **开名回滚**：manifest `providers[].models` 摘名 + `codex_api_key_exclusions` 保留为墓碑（防复现浮现面打红 readiness）→ `--sync` → 双机 apply。

## 证据边界

- 受控探针全部遵守最小探测纪律（每模型 n=1、零重试）；gpt-6.3-astra 三发为**开名验收轮的不同事务轮次**（#1 换芯前开名轮、#2 换芯后验收轮、#3 冷却复验轮），逐发留痕，非失败重试循环；#3 后按升级纪律停止。
- 换芯窗未跑自然流量审计：BWG admission 面 12-11 收口时已定性（桌面车道指针 `localhost:5288`、QQ bot 等走 Aliyun 宿主直连 8317，均不经该面），本代不重复留证。
- BWG `proxy_hardening_drift` 本代未触发（`gate_na`：变更不触及代理硬化面，alternative=Observe 的 nginx/tls 段全 OK）。
- 上游 Meta connection-pool、Claude cloak cache 选项均为 latent（无凭据/车道退役），启用须先风控评估。
- 本地公网全链探针前置仍失效（12-09 已记录，未改用户配置）；本代继续以宿主本地直击等价覆盖。

## 门禁与本地测试收口

- 开名事务（目录/config 契约变更）走 full：`run_gates.ps1` 首轮挂 `lint:format`（`--sync` 把空列表写成多行，ruff format 修复后全绿）。
- **Full receipt（权威本地绿）**：`PASS / Full / tree e4fc663643c81058c23100206845aacb4757c0bd1382333add1e5cd39970c3ed / 2079 tests / 336.8s / 2026-12-12T09:35:10Z`（本会话 ZCode 上下文此次 test 腿全绿，12-11 的 DACL 环境性失败未复现；`zcode-session-dacl-test-failures` 记忆保持为"按上下文漂移"口径）。
- 推送后 CI receipt（权威绿）：push `3b06322` 后 CI run `48960281246` conclusion=success（`Static gates`、`Tests ubuntu/py3.11`、`ubuntu/py3.13`、`windows/py3.13`、`windows/py3.11` 5/5 绿）；`Documentation checks` run `48960281166` 亦 success。

## 增补：用户删除 BWG 唯一 ChatGPT OAuth 账号（2026-12-12 换芯收口后，用户自主动作）

- **事件**：用户经 CPA 管理面删除 ChatGPT OAuth 账号；`/opt/cliproxyapi/auths/` 清零（0 凭据），容器热重载 `running restarts=0`（原 v8.1.23 启动未变）。
- **验证（只读，全部设计内降级，零红灯）**：readiness `HEALTH_OK`（OAuth 别名目录门天生 optional）；doctor `oauth_monitor=ABSENT_OPTIONAL`、`catalog_oauth_missing=gpt-6-luna,gpt-6.1-sol,gpt-6.1-terra,gpt-6.2-sol,gpt-6.3-astra`（如实列出，missing≠unknown）、`MODEL_IDS_UNKNOWN=none`、`MODEL_CONTEXT_DRIFT=none`、admission-integrity/semantic-policy OK、`credential_ban_signals_7d=0`、`lane-hold-chatgpt-oauth=OPEN`；唯一红=预期 `lane-hold=HELD antigravity-oauth:account_restricted` 包装判定。
- **catalog 终态**：7 id——slot-1 API-key `gpt-6-astra`/`gpt-6.2-astra`（在役）+ 委派/插件 `deepseek-v4.1-flash`/`glm-5.3-flash`/`glm-5.3-flash-wb`/`hy4flash`/`mimo-v2.6-pro`。
- **裁定：仓库零改动**。manifest 5 个 chatgpt-oauth 模型声明保留（与 claude-oauth 同款"声明在、凭据无"惰性墓碑形态；用户重挂账号即自动恢复）；`oauth_exclusions`/`codex_api_key_exclusions` 墓碑不动（readiness fail-closed 继续拦截旧名重现）；按退役铁律不做自动摘名——若需正式摘名走 [cpa-catalog-change-checklist.md](../runbooks/cpa-catalog-change-checklist.md) 由用户明示发起。
- 事件账目登记于本节；探针遵守最小探测纪律（单次合并只读命令 + 一次 Observe）。

## 增补：chatgpt-oauth 车道正式摘名 + 并行会话工作合流（2026-12-12 晚，用户裁决）

- **摘名事务**（用户裁决"现在摘名"）：真源 `oauth_routes[chatgpt-plus-oauth].models→[]` + `oauth_settings.codex→[]` + 四 CHOICE_SITES 回槽（slot-1 双 astra + zhipu 基线 glm-5.3-flash，与调度 baseline 一致）；`--sync` 派生 + 治本修复 `cpa_catalog_check.py` 的 ADMISSION_LANE_MODELS 空列表写入器（单行 `[]`，消除 sync↔ruff 格式翻转）。fixture 全面适配：admission `config()`/`claude_lane_config()` 双面钉历史五名（复制 11-24 agy 先例）、policy 四测试经 `validate_config.__globals__` 杠杆钉别名（runpy.run_path 返回全局快照拷贝，改返回 dict 不可见）、catalog_check 合成 derive_lanes 注入、guardrails retire/quarantine 走 `_chatgpt_historical_manifest_text()` 钉车道、acceptance fixture codex-api-key 车道清空（镜像生产空形）。**全量 2047 passed ×2**（Git Bash 上下文）；gate 上下文（pwsh）失败集漂移再现（17 policy 例），按 12-11 先例以单跑全绿 + CI 权威收口（`gate_na`：ZCode 会话 AppContainer 上下文工件）。
- **并行会话 WIP 合流**（用户裁决"一起推"）：本地 `git add -A` 曾吸收另一会话的 WorkBuddy/CodeBuddy/Trae 头部硬化（`cpa-admission.py` 206 行）+ `cpa_policy.py` skip-refresh pin + aliyun 服务清单 + integrity pin 重钉；hunk 级拆分两次尝试均不可靠（共享测试文件双向纠缠：其测试依赖其 runtime，我的依赖我的）→ 按用户裁决两提交合流推送：`c5bef890`（摘名+共享测试）+ `03d660f8`（其 runtime 四文件+测试），**混合树全量 2047 ×2 + CI 5/5（run 48974855904）+ Docs checks 全绿**。
- **投影受阻（设计内，待并行会话 reviewed deploy）**：BWG `-Apply` 两次在语义校验后通道断裂（launcher `EXIT_CMD_ERROR=5`，"Socket is closed"，远端诊断输出丢失）；远端状态探针确认零部分写入（manifest 仍 4×luna、admission 仍 f1ebbda7、无新备份、load 0.00）。**本质=apply 脚本 L63 护栏按设计拒绝**：部署 pin（f1ebbda7）≠ 源 pin（06c3a05a）→ `REFUSE admission_pin_transition_pending`——admission 代码换代按 12-09 契约必须走 reviewed deploy 事务（六件同换），bulk -Apply 不得携带。**待办**：并行会话执行其 reviewed admission deploy（届时顺带投影摘名 manifest/lanes），或其完成后本会话重跑 -Apply（届时 pin 一致、护栏放行）。
- **生产现状**：安全无回退——gateway 处于已验证的优雅降级态（OAuth 凭据清零、5 名优雅缺席、幸存车道三发 pong 全绿），旧 admission 继续服务；仓库真源已领先于投影（HEAD 摘名+硬化），下次成功投影即收敛。
- stash `staged-verify-tmp`（拆分过程的混合快照）已确认被两提交完全覆盖后删除。

## 增补：BWG + Aliyun 双机 admission 换代投影与策略对齐（2026-12-12 晚，用户授权执行）

- **BWG reviewed admission deploy**：干跑 `DRY_RUN_OK baseline=f1ebbda7… candidate=06c3a05a…` → 原子换代 `ADMISSION_SWAP_OK pin=06c3a05a2713cb6aa7dd7f791301cfbab432204732e8212cc25de5734dd69c63`（备份 `/opt/cliproxyapi/backups/20261212T124927.608661012Z-admission-20261212`）。
- **BWG `-Apply` + `Observe` + 受控单发**：`cpa_bwg_guardrails.ps1 -Profile bwg -Apply`（备份 `/root/cpa-guardrails-backup-20261212T124946.171171689Z`）17 项 `PROJECTION_HASH_VERIFIED`、`READY_STATUS=200`、`HEALTH_OK`、`models=7`；只读 `Observe` 全部配置/完整性/策略绿灯（仅既有 `antigravity-oauth:account_restricted` 与 04:01Z `cpa-update` 定时器记录）；宿主受控单发（`127.0.0.1:8318`，`n=1` 零重试，携带跨生态测试头 `User-Agent: opencode/1.0` + `x-opencode-session-id`）读回 `skip_refresh_on_tos_violation=True`、`admission_healthz=ok`，`deepseek-v4.1-flash` HTTP 200 `'pong'` 2.14s，`glm-5.3-flash` HTTP 200 `finish=length` 1.18s。
- **Aliyun `-Apply` + `Observe` + 受控单发**（用户确认 BWG 正常后执行）：`cpa_aliyun_guardrails.ps1 -Apply`（备份 `/root/cpa-aliyun-guardrails-backup-20261212T125256.604940896Z`）4 项 `PROJECTION_HASH_VERIFIED`、`CN_CONFIG_HARDENING_APPLIED`、`ALIYUN_GUARDRAILS_APPLIED`；只读 `Observe` 输出 `ALIYUN_CPA_OBSERVE=OK`（4/4 MATCH、`models_count=5`、`assumed_alive:4 probe_failed:0 needs_relogin:0`、`fail2ban_cpa_cn=OK`）；宿主受控单发（`127.0.0.1:8318`，`n=1` 零重试）`admission_healthz=ok`，`deepseek-v4.1-flash` HTTP 200 `'pong'` 0.88s，`glm-5.3-flash` HTTP 200 `finish=length` 1.03s。

## 增补：摘名投影终验收口（2026-12-12 晚，本会话；时序在上一节的 admission 换代之后）

- **BWG `-Apply` 复跑成功**（备份 `/root/cpa-guardrails-backup-20261212T125621.330424414Z`、`READY_STATUS=200`）——并行会话换代后部署 pin=`06c3a05a` 与源一致，apply 脚本 L63 护栏按预期放行；doctor 终验：**`catalog_oauth_aliases=none` + `catalog_oauth_missing=none`**（missing 噪音清零，摘名首要目标达成）、`MODEL_IDS_UNKNOWN=none`、`MODEL_CONTEXT_DRIFT=none`、投影 drift **18/18 MATCH**（含新 `cpa-admission.py`+pin+摘名 manifest）、admission-integrity/semantic-policy OK、唯一红=预期 `lane-hold=HELD antigravity-oauth:account_restricted` 包装；`runtime_binary_hash=MATCH`（v8.1.23 fork `d0544b04` 未动）。
- **Aliyun `-Apply` + Observe**（备份 `/root/cpa-aliyun-guardrails-backup-20261212T125747.686293774Z`、`PROJECTION_HASH_VERIFIED` admission.py=`06c3a05a`）→ `ALIYUN_CPA_OBSERVE=OK`（4/4 MATCH、5 现役模型、WB 4 凭据全 fresh、fail2ban OK）。
- **受控实战（幸存车道终验，n=1 each 零重试）**：BWG `deepseek-v4.1-flash`（委派）1.6s / `glm-5.3-flash`（zhipu）1.7s / `gpt-6.2-astra`（slot-1）4.5s 全 pong；Aliyun deepseek 0.7s / glm 1.1s / developer 角色流式差分 `chunks=4 done=True err_marker=False`（零 11128）。
- **双机终态**：投影与 HEAD（`3320e69a`）一致；chatgpt-oauth 车道以"零声明+全墓碑"形态收口，重挂账号按 checklist 重开即可。留意项：Aliyun `zcode-start-plan.service` inactive 且已由并行会话移出服务监视清单（其会话裁决域，本会话未动）。
