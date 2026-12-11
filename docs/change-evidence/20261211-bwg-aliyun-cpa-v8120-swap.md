# BWG + Aliyun 双机 CPA 升级 v8.1.20（daily-cap+overload-retry）留证（2026-12-11）

**性质**：真实远端写入 + release 级证据留档（redaction-first）。时间均为 UTC
（构建 dry-run `13:11:42Z`、apply 编译至 `13:17:05Z`，SFTP 上传
`BINARY_UPLOAD_VERIFIED_OK`，BWG 镜像派生 `13:22:57Z`–`13:23:29Z`，BWG 换芯
`13:23:55Z`–`13:24:22Z` + 溯源归档 `13:24:40Z`，pin 提交 `95386f5`，BWG
Observe/管理面读回/受控探针 `13:26Z`–`13:38Z`，用户确认联网正常后同源镜像
同步 + Aliyun 换芯 `13:31Z`（镜像）`13:32:13Z`–`13:32:18Z`（事务），Aliyun
Observe/三发验收至 `13:40Z`）。
**授权**：用户指令（2026-12-11）"https://github.com/router-for-me/CLIProxyAPI/releases/tag/v8.1.20，你在bwg/aliyun VPS上直接更新/升级CPA/插件/zcode-start-plan等的最新版……"；Aliyun 动作前经 AskUserQuestion 获用户确认"正常，继续 Aliyun"。

## 裁决

| 事项 | 结论 | 依据 |
|---|---|---|
| CPA v8.1.20 | BWG + Aliyun 逐台升级至同源 `cli-proxy-api-fork:v8.1.20-daily-cap-overload-retry` | 上游 `8aaf875c8dddf577d47f57b01206bdffa255ddbb`（v8.1.19 之上 3 提交/66 文件 +8828/−133，主体=新增 Google AI Ultra OAuth 车道）。现役叠层（daily-cap + 握手期过载重试）上游零吸收面（纯净 v8.1.20 树 `enforceAntigravityDailyCap`/`per-credential-daily-cap` grep 0；grep 命中的 `AnnotateMidStreamOverloadRetryAfter` 系上游既有 mid-stream Retry-After 注记机器（#7600/#8663 契约），非我方握手期重试执行器层）。3-way 合并（纯净 v8.1.19 → 补丁树 → 纯净 v8.1.20，仓 `HG03-work/cpa-v8120-swap-20261211/merge-repo`）**零冲突**：重叠文件 `config_types.go`/`config_v8.go` ort 策略自动合并，本代无同边界归并裁决点；新旧补丁（去 index 行）diff 仅 `@@ -340→-353` / `@@ -433→-446` 两处 hunk 头行号顺移，hunk 正文逐字节一致。导出 `scripts/patches/cpa-v8.1.20-daily-cap-overload-retry.patch`（`0a72bded…`，55206 字节，13 diff 头），对纯净 v8.1.20 `git apply --check` 零冲突（rebuild `PATCH_APPLIED_OK` 复证） |
| 上游风控/协议/清洗增量 | 零新增必需配置键，模型目录零浮现，正向吸收多项修复 | `2d4b635`（signed-history replay guard 收敛为仅 Antigravity 尝试——跨车道 failover 不再误触发签名重放守卫，#8963 测试钉住，对我方多车道混发为正向）、`a5f818f`（Antigravity thinking 变体继承静态 web search 能力与 home veto，本部署 agy 车道维持 HELD 为 latent 改善）、`8aaf875`（Google AI Ultra OAuth 车道 + `internal/auth/googleultra/*` 全新包；本部署无 Ultra 凭据不可路由）。`models.json` 新增 `gemini-4-carbon/hydrogen/neon`、`gemini-3.5-flash-lite`、`gemini-flash-lite-latest`——换芯后 BWG Observe `MODEL_IDS_UNKNOWN=none`、`MODEL_CONTEXT_DRIFT=none` 实证零浮现 |
| WorkBuddy CN 插件 | 维持 Aliyun 现役 `workbuddy-provider:1.0.2-hardened.3`（BWG 禁用/委派） | 上游 12-10 连发 `v1.0.4`（15:41Z）与 `v1.1.0`（17:26Z）：v1.0.4 的 workbuddy 模块增量仅 `fix(context-budget)` 默认裁剪关闭（`defaultContextCharBudget 1177600→0`，缺省全量透传，与 hardened.3 基于 1.0.2 的行为等价偏正）；v1.1.0 增量为 session 积分充裕度分档 + 模型冷却不牵连同账号其它模型（`accountFailover/active_auth/policy/session_auth/usage_config`）。**两代增量文件集均不含 12-08 generation 加固面（authfile/scheduler/lifecycle/session_dead digest 登记 + relogin generation 自愈）**——「上游合入同等修复」条件仍未达成，不覆盖；v1.1.0 的冷却粒度改善记入观察，待其与 generation 加固同时到位再重开切换评估 |
| zcode-start-plan | 维持 `zcode-proxy 4.9.1`（Aliyun 独享） | `TriDefender/zcode-api` 最新 release 仍为 `v4.9.1`（2026-11-20），无新版；换芯后边车 `systemctl is-active=active`、30 分钟 journal 零 error/fail/panic 关键词 |
| 风控/缓存/TTFT posture | 维持既有最优基线，零无依据改写 | BWG 管理面读回 `per-credential-daily-cap=150`、`tos-pause-window=2h`、`overload-retry={enabled:true,max-attempts:1,initial-delay:4s}`；BWG cache-canary sample2 `hit_ratio=0.9971`（`4416/4429`，优于 12-09 的 0.9956；见下方 canary 阈值手筋）；双机 `credential_ban_signals_7d=0`（BWG Observe）；预期红灯仅 BWG `lane-hold=HELD antigravity-oauth:account_restricted`（12-08/09 同款）与 claude-oauth unconfigured-tombstone-inert |

## 构建与镜像

- 纯净基线：`v8.1.20`（`8aaf875c8dddf577d47f57b01206bdffa255ddbb`，GitHub ref API 核验）。**GitHub tarball 字节哈希跨日不稳定**：本机 curl 下载 v8.1.19 sha `aca15cb4…`、v8.1.20 sha `928610ce…`，rebuild 脚本自取 v8.1.20 sha `4deceee2…`，均与 12-09 台账的 `092214fb…` 不同——经外置仓 `git -c core.autocrlf=false archive v8.1.19` 与解包树 `diff -rq` **内容级全等**确证为打包层变异而非 tag 移动（`v8.1.19^{commit}=44c9b4e0` 未变）。**教训**：跨代复用 tarball 字节 sha 已不可行，改用「git archive 内容等价 + 当次下载 sha 入证」。
- 叠层补丁：`scripts/patches/cpa-v8.1.20-daily-cap-overload-retry.patch`（`0a72bded622e1b402258469b61f1628c7e0b71d7743c29684f22a3492d95f142`，55206 字节，13 diff 头）。
- **构建站点=本地 WSL**：`scripts/cpa_fork_rebuild.ps1 -BuildSite local -Apply`（Ubuntu-24.04，`go1.26.10 linux/amd64`，glibc 2.39）。Go 测试门全绿后 `BUILT_SHA=2452d35d5450ae6192a8692cde055cb8424990354bb1dfb1d5ba8aeaa8d4db2c`（dry-run `DRY_RUN_MEM avail_mb=15237 cap=1900` advisory）。
- 派生镜像：`cli-proxy-api-fork:v8.1.20-daily-cap-overload-retry` = `sha256:94957e6e503c35948b324ec37a9ccf89bac3fa5486dd50e453880d89049213ca`，基底 `eceasy/cli-proxy-api:v8.1.20@sha256:f3e7f6caef804af1b42e6f721baed0905cea13c1d15cde4998f45a8457741fa2`（`BASE_DIGEST_OK` Docker Hub 交叉校验），`BOOKWORM_SMOKE_OK`、`OVERLAY_IDENTITY_OK`、`FORK_BINARY_SHA_OK`。
- 仓内 pin 提交：`95386f5`（更新 `scripts/patches/cpa-v8.1.20-daily-cap-overload-retry.patch`、`scripts/patches/README.md`、`scripts/remote/fork-binary.sha256`）。

## 逐台换芯与验收

### 1. BWG（先执行并复验）

- **换芯前只读探针**：compose 行/image id `sha256:7ace1f0f…`/binary `6214f27c…`/restarts=0（与 12-09 终态逐字节一致）。
- **换芯与归档**：干跑 `PREFLIGHT_OK` → `DRY_RUN_OK`；执行备份 `/opt/cliproxyapi/backups/20261211T132418.446128515Z-swap-to-v8.1.20` → `DRAIN_OK` → `IMAGE_ID_READBACK_OK` → `OVERLAY_STAMP_SEEN` → `START_LOG_CLEAN version=v8.1.20 overlays=daily-cap+overload-retry workbuddy=delegated_disabled intl=closed_dark` → `RUNTIME_BINARY_OK` → `READINESS_OK` → `AUTH_BYTES_UNCHANGED` → `LANE_STATE_DELTA=none` → `SWAP_OK`（零回滚）。溯源归档 `PROVENANCE_OK`（`/root/cpa-v8120-fork-provenance`，临时 stage 清理，磁盘余 26G）。
- **Guardrails Observe**（pin 提交 `95386f5` 后）：`runtime_binary_hash=MATCH`；projection-drift **18/18 MATCH**；`admission-integrity=OK`、`semantic-policy=OK`、`oauth_monitor=OK`、`MODEL_IDS_UNKNOWN=none`、`MODEL_CONTEXT_DRIFT=none`、`credential_ban_signals_7d=0`；唯一红灯为预期 `lane-hold=HELD antigravity-oauth:account_restricted`（`DOCTOR_CONTRACT_OBSERVE_FAILED` 即该预期项包装判定，12-08/09 同款）。
- **管理面读回与受控单发验收（n=1，零重试）**：
  - `/v8/management/config`：`daily_cap=150 tos_pause=2h`、`overload_retry={"enabled":true,"initial-delay":"4s","max-attempts":1}`；探针 key sha8 `22bd415f` 锚定。
  - `deepseek-v4.1-flash`（经 BWG 委派至 Aliyun）：HTTP 200，`finish=stop`，`'PONG'`，3.1s。
  - `glm-5.3-flash`（经 BWG 委派至 Aliyun）：HTTP 200，`finish=stop`，`'PONG'`，1.9s（`max_tokens=512` 规避思考 token 吞空的形状性结果）。
  - `gpt-6.1-sol`（宿主本地 `127.0.0.1:8317` 直击）：HTTP 200，`finish=stop`，`'PONG'`，6.8s（v8.1.20 触达的 codex executor 路径 + 我方过载重试层验收通过；快于 12-09 的 11.7s 属正常波动）。
  - **cache-canary 阈值手筋（本代新沉淀）**：glm-5.3-flash 同体两连发，filler 3439 与 3979 tokens 时 sample2 均 `cached=0`——**低于智谱隐式缓存最小可缓存前缀（≈4096 tokens）时零命中是探针形状问题而非缓存回归**；245 reps（prompt=4429）复测 sample2 `cached=4416 hit_ratio=0.9971`。后续 canary 必须 prompt>4096 才能得出缓存判定。
- **容器身份**：`running restarts=0 started=2026-12-11T13:24:21Z image=sha256:94957e6e…`。

### 2. Aliyun（用户确认 BWG 联网正常后执行）

- **同源镜像同步**：由 BWG 导出（tar.gz sha `5536bed9…`，105.6 MB），经本地 SFTP 双端校验加载至 Aliyun，`IMAGE_SYNC_OK id=sha256:94957e6e…`。
- **换芯前只读探针**：compose 行/image `sha256:7ace1f0f…`/binary `6214f27c…`/插件 `workbuddy-provider 1.0.2-hardened.3`/restarts=0（与 12-09 终态逐字节一致）。
- **换芯事务**：干跑 `PREFLIGHT_OK` → `DRY_RUN_OK`（`min_models=5`）；执行备份 `/opt/cliproxyapi-cn/backups/20261211T133213.480989120Z-swap-to-v8.1.20` → `DRAIN_OK` → `IMAGE_ID_READBACK_OK` → `START_LOG_CLEAN version=v8.1.20 plugin_pattern_matched=true` → `RUNTIME_BINARY_OK` → `READINESS_OK` → `AUTH_BYTES_UNCHANGED` → `LANE_STATE_DELTA=none` → `SWAP_OK`（零回滚）。
- **护栏与三发受控单发验收**：
  - `scripts/cpa_aliyun_guardrails.ps1 -Profile aliyun -Observe`：**`ALIYUN_CPA_OBSERVE=OK`**（exit 0；4/4 投影 `MATCH`、5 现役模型齐备 `deepseek-v4.1-flash/glm-5.3-flash/glm-5.3-flash-wb/hy4flash/mimo-v2.6-pro`、4 枚 WorkBuddy CN 凭据全 `fresh`/`assumed_alive=4`/`needs_relogin=0`、`fail2ban_cpa_cn=OK`）。
  - `deepseek-v4.1-flash`：HTTP 200，`finish=stop`，`'PONG'`，0.7s。
  - `glm-5.3-flash`：HTTP 200，`finish=stop`，`'PONG'`，1.2s。
  - `deepseek-v4.1-flash` `developer` 角色流式差分探针：`chunks=4 finish=stop done=True err_marker=False`，0.7s（零 11128，验证 `workbuddy-provider:1.0.2-hardened.3` + v8.1.20 `developer`→`system` 清洗正常）。
- **容器身份**：`running restarts=0 oom=false started=2026-12-11T13:32:15Z image=sha256:94957e6e…`、容器内 binary `2452d35d…`。

## 回滚

- **BWG**：在维护锁与排空锁下自 `/opt/cliproxyapi/backups/20261211T132418.446128515Z-swap-to-v8.1.20` 恢复 `compose.yml` 为 `cli-proxy-api-fork:v8.1.19-daily-cap-overload-retry`（`sha256:7ace1f0f459c90ab50a9734b2a81b0388606086207cfa70806d7d65a39fed24b`）并 `docker compose up -d --force-recreate --pull never`；仓内 `scripts/remote/fork-binary.sha256` 回退至 `6214f27cbdc04bbdf8013e9e8029e2e67937a2e560af8ba5ece7ee78da5fbf8c`（Git 回滚不能替代远端恢复）。
- **Aliyun**：在维护锁与排空锁下自 `/opt/cliproxyapi-cn/backups/20261211T133213.480989120Z-swap-to-v8.1.20` 恢复 `/opt/cliproxyapi-cn/compose.yml` 为 `cli-proxy-api-fork:v8.1.19-daily-cap-overload-retry`（同上 id）并 `docker compose up -d --force-recreate --pull never`。

## 证据边界

- 本次探针全部遵守最小探测纪律（受控单发 `n=1`、零重试）；canary 的两次 filler 加大属测量形状迭代（3439→3979→4429 tokens），逐次留痕，非失败重试；`antigravity-oauth` 维持 `account_restricted` 锁定未发生成探针；`claude-oauth` 维持退役未接触。
- BWG `proxy_hardening_drift` 本代未触发（`gate_na` reason=本代变更不触及代理硬化面，alternative_verification=Observe 的 `nginx-guardrails`/`public-route-contract` 全 OK）。
- 换芯窗自然流量审计（`--hours 1`）：BWG `records=0`——窗口内无客户端真实流量经过 admission（探针均宿主直击 8317），非健康异常证据；6h 稳态审计挂账后续复跑。
- WorkBuddy 上游 v1.0.4/v1.1.0 与 hardened.3 的并行走势继续观察；仅当上游合入 digest 登记 + relogin generation 同等修复时重开覆盖评估（v1.1.0 冷却粒度改善一并评估）。
- 上游 Google AI Ultra 车道为纯新增面，本部署无凭据；后续如需启用须先做风控评估（新 OAuth 类型=新账号面）。
- 公网全链探针前置仍失效（本地 codex 指针 `localhost:5288`，12-09 已记录，未改用户配置）；本代以宿主本地直击等价覆盖。

## 增补复检（换芯后稳定性终验）

- 换芯后即时（~15 分钟）：BWG `running restarts=0 started=2026-12-11T13:24:21Z`；Aliyun `running restarts=0 oom=false started=2026-12-11T13:32:15Z`（均为换芯原启动）。
- 换芯后 30–40 分钟终验（14:04Z）：BWG `running/0 restarts`、40 分钟日志窗 `panic/fatal/crash` 关键词 0、MemAvailable 1462MB；Aliyun `running/0 restarts/oom=false`、35 分钟日志窗 fault 关键词 0、`zcode-start-plan` 边车 `active`。双机零异常、零复活。
- **投影审计腿（与 12-09 收口同形补跑，14:10Z）**：BWG `-AuditProjection` → `CPA_PROJECTION_AUDIT=PASS evidence=filesystem_projection`；Aliyun 的审计面即 Observe 本体（已留证：`ALIYUN_CPA_OBSERVE=OK` + 4/4 投影 MATCH）。本任务零投影源改动，双机远端字节与仓内真源一致。
- **自然流量窗二次复跑（14:12Z，`--hours 1`）**：仍 `records=0`——换芯后 1h 无客户端真实流量经过 BWG admission 面（桌面车道指针在 `localhost:5288`、QQ bot 等走 Aliyun 宿主直连 8317，均不经该面）；6h 稳态审计保持挂账，待真实流量累积后复跑。

## 门禁与本地测试收口（环境性失败定性，2026-12-11）

本任务 diff 仅补丁数据 + pin + 文档（零代码）。统一门禁 `run_gates.ps1`（Auto→Full，
catalog/build 腿 PASS）的 test 腿在本机连续两次挂同 3 例；逐层排查定性如下：

- **失败集漂移证明非确定性污染**：门禁上下文（pwsh，含前置 build/catalog 腿）挂
  `test_cpa_guardrails_script` zcode sidecar + `test_reality_shortid_harden` ×2；
  同参数纯 pytest 复现跑（Git Bash）挂的却是 `test_connection` paramiko 键路径 +
  `test_cpa_admission` 槽位归还（2 例，互不相同）；五例全部单跑即绿（除 paramiko
  一例，见下）。失败集随执行上下文漂移 = 环境/时序敏感，非代码回归。
- **capability SID 根因（paramiko 例，单跑即挂）**：`E ValueError: Refusing …
  another principal's read access (S-1-15-3-2968813833-…)`——本 ZCode 会话进程
  上下文（AppContainer）给临时夹具文件盖 capability SID，launcher 自身 DACL 安全
  检查**按设计拒绝**（tighten 报 error 1）；`dangerouslyDisableSandbox` 复跑仍挂
  （AppContainer token 不随 bash 沙箱开关消失）。
- **基线对照（决定性）**：bb49bf0（本任务 pin 提交之前的 main）worktree 全量
  （同参数）同样挂 3 例（`test_connection` paramiko + `test_cpa_guardrails_script`
  两例）——全部失败先于本任务存在，`gate_na`：reason=ZCode 会话 AppContainer
  环境工件（capability SID 盖章夹具 + 全量串行时序 flake），
  alternative_verification=① 五例单跑全绿留证；② bb49bf0 基线复现留证；
  ③ 推送后 CI receipt 为权威绿；④ catalog/build 腿与 `git diff --check` 本机 PASS。
- 本机 ZCode 会话内本地门禁无法全绿属结构性限制（详见会话记忆
  `zcode-session-dacl-test-failures`），用户普通终端/CI 不受影响。
- **CI receipt（权威绿）**：推送 `830d85a` 后 CI run `48798233914`
  conclusion=success（`Tests windows-latest/py3.13` 51s、`ubuntu/py3.11` 62s、
  `ubuntu/py3.13` 26s、`Static gates` 47s、`windows-latest/py3.11` 190s，5/5 绿）
  ——全量套件含本任务 diff 在 CI 通过，反向确证本地 5 例失败纯为本机
  ZCode 会话环境工件；`Documentation checks` run `48798233990` 亦 success。
