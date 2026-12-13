# BWG + Aliyun 双机 CPA 升级 v8.1.24 + WorkBuddy 插件 `1.2.0-hardened.1`（2026-12-13）

**性质**：真实远端写入 + release 级证据留档（redaction-first）。时间均为 UTC。
上游 `v8.1.24` 发布于 `14:09:33Z`；本地 `14:42Z` 取到 tag，并行全量测试门 `14:53Z` 前后起跑，
隔离串行复验至 `15:10Z`；构建干跑 `15:08:43Z`、编译与脚本测试门 `15:14:33Z`–`15:18:15Z`
（`BUILT_SHA=4742db1e…`）；三件套上传 `BINARY_UPLOAD_VERIFIED_OK`；BWG 镜像派生
`15:24:20Z`（镜像 `sha256:d073aba0…`）；BWG 换芯 `15:25:22Z`–`15:25:24Z` `SWAP_OK` →
溯源归档 `PROVENANCE_OK 15:25:59Z` → pin 提交 `aa836aa5` → Observe + 受控验收 →
用户确认 BWG 正常（AskUserQuestion）→ 镜像同步 `IMAGE_SYNC_OK` → Aliyun 隔离加载验证
`15:41Z` → Aliyun 换芯 `15:42:14Z`–`15:42:18Z` `SWAP_OK` → Observe + 受控验收（旧插件）→
插件事务 `15:44:13Z` `PLUGIN_V120_HARDENED1_DEPLOYED` → 受控验收 + Observe（`15:49:38Z`）。
四次远端写入全部零回滚。

**授权**：用户指令（2026-12-13）给出 v8.1.24 release 链接并要求"在bwg/aliyun VPS上直接
更新/升级CPA/插件/zcode-start-plan等的最新版……如有必要，就修复/优化本项目代码"，并说明
本地外置仓可先更新；会话中用户补充"zcode-start-plan 已经卸载，不用管它"；Aliyun 动作前经
AskUserQuestion 获确认"正常，继续 Aliyun"，插件一项获裁决"升级到 1.2.0-hardened.1"。

## 裁决

| 事项 | 结论 | 依据 |
|---|---|---|
| CPA v8.1.24 | BWG + Aliyun 逐台升级至同源 `cli-proxy-api-fork:v8.1.24-daily-cap-overload-retry` | 上游 `e465cf4fd982a9cedbe16ed7312f46dc16d1c530`（v8.1.23 之上 40 提交 / 222 文件 +18434/−5509）。现役叠层（daily-cap + 握手期过载重试）上游零吸收面；3-way 归并零冲突，与补丁交集仅 `config_types.go` / `config_v8.go` / `codex_executor_stream.go`，上游只动了非叠层区域。新旧补丁（去 index 行与 hunk 头）逐字节一致，唯一差异是 `config_v8.go` 一处 hunk 上下文行随上游改名 `buildV8Paths`→`CredentialConfigPaths`。导出 `scripts/patches/cpa-v8.1.24-daily-cap-overload-retry.patch`（`cac1cc13…`），对纯净 v8.1.24 `git apply --check` 零冲突 |
| 新鲜 tag 的准入 | 发布约 30 分钟，标准构建门之外先过全量 Go 测试门 | 见下节。合并树独有失败为零；隔离串行复跑（含 v8.1.23 对照树）全绿 |
| 上游风控/协议增量 | 零新增必需配置键；对现网兼容 | 纯 403 VALIDATION_REQUIRED 仅在显式配置 continue 规则时放行，TOS_VIOLATION / AI_POLICY_REQUIRED / UNSUPPORTED_CLIENT / ACCOUNT_SUSPENDED 保持终态——BWG 的两条 request-scoped 规则动作均为 `stop`/`stop-and-cooldown`，不受影响。凭据 `model_aliases` 严格校验只作用于上传与字段补丁路径（双机凭据文件均无该字段）。admission 依赖的冷却文案、封号信号字样、`Retry-After`、`auth_file` 在两版间出现次数持平（`TOS_VIOLATION` +1，新增终态判定分支）。管理 API `auth-files` 的 `cooldowns` 形状只增可选字段。时区改动只在示例 compose，不涉及镜像 |
| WorkBuddy CN 插件 | 不切官方件，移植 hardened 层为 `1.2.0-hardened.1`（用户裁决） | 上游 `workbuddy-provider-v1.2.0`（`13:03:02Z`）把失败处置由「写盘禁用 + 禁用探活」换成纯内存阶梯冷却，修复了旧版的三个缺陷（失败记账以 AccessToken 为键致冷却失效、流式路径漏前置冷却、探活循环热重载后不重建），且令牌不再入键落盘；但对 12153 不再停量，撞一次冷一段、到期再试。hardened 补丁移植到 v1.2.0：合并基取 PR#5 头 `d535d5c`，零冲突，移植增量与原补丁归一化后逐字节一致 |
| zcode-start-plan | 不动（用户说明已卸载） | 上游 `TriDefender/zcode-api` 最新仍 `v4.9.1`；admission 里该车道声明保持原样，未做任何操作 |
| 握手嗅探首字节 15s（下代候选） | 本代不改，保持叠层零行为变化 | 候选修法要改并发读模型；chatgpt-oauth 车道零凭据无法实测，且有"晚到的过载拒绝会暴露给客户端"的取舍。留待有凭据后单独裁决 |

## 全量测试门（新鲜 tag）

- **并行全量门**（WSL，两棵树同时跑，`-p 8`）：纯净 v8.1.24 `38,106` 通过 / `45` 失败 / `29` 跳过（包 111 过 3 败），合并树 `37,656` 通过 / `43` 失败 / `29` 跳过（包 111 过 2 败）。**合并树独有失败 = 无**；纯净树独有 1 例（`TestCodexChatInputAudioNormalizedToAudioURL_Issue9030`）。
- **失败成因**：`sdk/cliproxy` 42 例全部是 `listen tcp 127.0.0.1:0: bind: address already in use`；`internal/discovery` 1 例是 mDNS 广播名被另一棵树的同名测试抢占（`cpa-livetest-42` → `-2`）。均为两树并行的环境干扰。
- **隔离串行复跑**（一次一棵树，`-p 2`）：`sdk/cliproxy` + `internal/discovery` 在 v8.1.23 对照树、v8.1.24 纯净树、合并树上全部 rc=0；`internal/runtime/executor` 整包在纯净树与合并树上全部 rc=0。
- **源码等价性**：GitHub tarball 与参考仓 `git archive v8.1.24` 的全部 Go 源码、`go.mod` 逐字节一致，`go.sum`（312 行）与合并仓提交的 blob 逐字节一致。比对时出现的两类差异均为本地工具产物：合并仓 `git add -A` 漏掉上游自己 ignore 的 16 个跟踪文件（`AGENTS.md`、`CLAUDE.md`、`docs/sdk-*.md`、`auths/.gitkeep`，均非源码）；测试副本里 `go mod download all` 把 `go.sum` 补到 365 行。
- **合并树单独的隔离串行全量门**（换芯后的复核，`-p 4`，250 秒）：`38,175` 通过 / `0` 失败 / `29` 跳过，包 114 过 0 败 24 无测试——**全绿**。合并树比纯净树多 24 个测试，即叠层自带的回归；并行那轮合并树只跑完 37,699 个，差的 476 个是父测试在端口绑定失败处提前中止、未被执行的子测试。

## 构建与镜像

- 纯净基线：`v8.1.24`（`e465cf4fd982a9cedbe16ed7312f46dc16d1c530`，GitHub ref API 核验为轻量 tag）。当次下载 tarball sha `b3f4248b…`（字节 sha 跨日不稳定，等价性以上述内容级比对为准）。
- 叠层补丁：`scripts/patches/cpa-v8.1.24-daily-cap-overload-retry.patch`（`cac1cc137c5f5ec27cfd21369dc1ab2300d781b2aa6f7904c8ae7a8917e18254`，13 个 diff 头）。
- 构建站点=本地 WSL：`cpa_fork_rebuild.ps1 -BuildSite local -Apply`（Ubuntu-24.04，go1.26.10，glibc 2.39）。脚本测试门 `OVERLAY_TESTS_OK`（config / thinking / helps / cache / pluginhost 整包 + executor 叠层定向），`BUILT_SHA=4742db1e1d6a634f5cac0bedbea7cb053a0e22fc3f624a9cafd112499a77597b`。
- 派生镜像：`cli-proxy-api-fork:v8.1.24-daily-cap-overload-retry` = `sha256:d073aba094542aa26909e770a685babb3344cbecd8d32b9552aa714d5f50f473`，基底 `eceasy/cli-proxy-api:v8.1.24@sha256:ddb011057561bd98f73493e8d7861814c1538d8dfac95ee94d0467a2b28615ea`（`BASE_DIGEST_OK`，Docker Hub 交叉校验），`BOOKWORM_SMOKE_OK`、`OVERLAY_IDENTITY_OK`、`BUILT_BINARY_SHA_OK`。
- 溯源归档：BWG `/root/cpa-v8124-fork-provenance/`（补丁 + `build-manifest.json` + `SHA256SUMS`）。

## 逐台换芯与验收

### 1. BWG（先执行，用户确认后再动 Aliyun）

- **换芯前只读探针**：`running restarts=0 started=2026-12-13T11:32:35Z image=sha256:c0f3885b…`，compose v8.1.23，磁盘余 26G；凭据目录 7 枚 `workbuddy-ai-provider` 全部禁用、无 `model_aliases`；管理面读回 `daily_cap=150 / tos_pause=2h / overload-retry={enabled,max-attempts:1,initial-delay:4s}`；近 5 分钟零请求。
- **换芯事务**：干跑 `PREFLIGHT_OK` → `DRY_RUN_OK`；执行备份 `/opt/cliproxyapi/backups/20261213T152521.001442622Z-swap-to-v8.1.24` → `DRAIN_OK` → `IMAGE_ID_READBACK_OK` → `OVERLAY_STAMP_SEEN` → `START_LOG_CLEAN version=v8.1.24 overlays=daily-cap+overload-retry workbuddy=delegated_disabled intl=closed_dark` → `RUNTIME_BINARY_OK sha=4742db1e…` → `READINESS_OK` → `AUTH_BYTES_UNCHANGED` → `LANE_STATE_DELTA=none` → `SWAP_OK`（零回滚）。
- **Guardrails Observe**（pin 提交 `aa836aa5` 之后）：`runtime_binary_hash=MATCH`；投影漂移全 MATCH；`admission-integrity=OK`、`semantic-policy=OK`、`admission-health=OK`；`MODEL_IDS_UNKNOWN=none`、`MODEL_CONTEXT_DRIFT=none`；`credential_ban_signals_7d=0`（七类全 0）；`heartbeat=cpa-update result=success`（此前的陈旧失败已自愈）。唯一红灯为预期内的包装判定 `lane-hold=FAIL`（antigravity `account_restricted` + claude 未配置墓碑），同前三代。
- **受控单发验收**（经 admission 8318，n=1、零重试）：`deepseek-v4.1-flash` 200 `finish=stop 'PONG'` 2.14s；`glm-5.3-flash` 1.97s；`gpt-6.2-astra` 10.44s；`deepseek-v4.1-flash` developer 角色流式 `chunks=4 first_chunk_ms=857 done=True`（零 11128）。管理面三项旋钮读回与换芯前一致（上游配置重构未吞掉我方键）。
- **本地契约探针**：未声明模型 404 `model_undeclared`、`upstream_contacted=false`，journal 两条 `lane_reject reason=model_undeclared`；`/v1/images/edits` 415。
- **cache-canary**：提示 4483 tokens（>4096 最小可缓存前缀）时 sample2 `cached=4480 hit_ratio=0.9993`（12-12 为 0.9956）。首轮误用 3439 tokens 的旧 filler 得到 `cached=0`，属探针形状问题。
- **容器身份**：`running restarts=0 started=2026-12-13T15:25:23Z image=sha256:d073aba0… oom=false`。

### 2. Aliyun（用户确认 BWG 正常后执行）

- **同源镜像同步**：BWG 导出 tar.gz（sha `c9e957c3…`，106.1 MB）经本地双端校验加载，`IMAGE_SYNC_OK id=sha256:d073aba0…`。
- **隔离加载验证**（换芯前）：v8.1.24 fork 镜像 + 生产插件集（traework `1.0.6` 现役件 + workbuddy 候选件），`--network none`、空凭据、只读挂载，两插件均注册成功、零故障行、无残留容器。
- **换芯事务**：干跑 `PREFLIGHT_OK`（`min_models=5`）→ 执行备份 `/opt/cliproxyapi-cn/backups/20261213T154214.073894639Z-swap-to-v8.1.24` → `DRAIN_OK` → `IMAGE_ID_READBACK_OK` → `START_LOG_CLEAN version=v8.1.24 plugin_pattern_matched=true`（旧插件 hardened.3 在新二进制下注册）→ `RUNTIME_BINARY_OK` → `READINESS_OK` → `AUTH_BYTES_UNCHANGED` → `LANE_STATE_DELTA=none` → `SWAP_OK`（零回滚）。
- **Observe**：`ALIYUN_CPA_OBSERVE=OK`（5 项投影 MATCH、8 模型、`plugin_contract undeclared_enabled=[]`、WB 4 枚 `assumed_alive`、`needs_relogin=0`、`fail2ban_cpa_cn=OK`）。
- **受控单发验收（CPA 变量单独验证，插件仍为旧件）**：`deepseek-v4.1-flash` 0.62s、`glm-5.3-flash` 1.40s、`deepseek-v4.1-flash-trae` 0.96s，均 200 `finish=stop 'PONG'`；developer 角色流式首块 1632ms、普通流式 3954ms，均完整收尾。

## 插件事务：`1.0.2-hardened.3` → `1.2.0-hardened.1`（Aliyun）

- **测试与构建**：WSL Ubuntu-24.04、Go 1.26.10；`go vet ./...` 通过，`go test -race -timeout 6m -count=1 ./...` 通过（165.9s）；`CGO_ENABLED=1 go build -trimpath -buildmode=c-shared -ldflags "-s -w -X main.version=1.2.0-hardened.1"`；产物 sha `6e238fb4a6979990ae23ef0ec4799cacc928f40c629a31b6c9188d329f7bd65d`。补丁 `scripts/patches/workbuddy-v1.2.0-hardened-session-generation.patch`（`5d26c297…`，8 个 diff 头），对纯净 v1.2.0（`92eee11`）正向可应用、对合并树反向可应用。
- **部署**：`outputs/workbuddy-plugin-v120-hardened-deploy-20261213.ps1`，干跑 `DRY_RUN_OK` 后执行。维护锁与 admission 排空锁内两次确认各车道空闲，备份 `/opt/cliproxyapi-cn/backups/20261213T154413.359848962Z-plugin-120-hardened1`（旧件 sha `68a862cf…`），原子替换并重建单个容器；脚本内断言注册行 `version=1.2.0-hardened.1`、traework `1.0.6` 仍在、无故障行、镜像与配置哈希未变。`PLUGIN_V120_HARDENED1_DEPLOYED`。
- **验收**：经 admission 的受控单发 `deepseek-v4.1-flash` 0.52s、`glm-5.3-flash` 1.04s、`deepseek-v4.1-flash-trae` 0.96s，developer 角色流式首块 2049ms、普通流式 4162ms，均完整收尾；新容器启动后 4 账号动态模型发现成功、active ping 4/4、零错误行、`data/` 无 sidecar 文件；最终 `-Observe` `ALIYUN_CPA_OBSERVE=OK`（保活扫描在新插件下读到 4 账号）。容器 `running restarts=0 started=2026-12-13T15:44:14Z image=sha256:d073aba0… oom=false`。
- **时延读数（顺带取证）**：WB 车道流式首块 2–4s 而非流式整发 0.5s，admission journal 显示延迟全部落在排队 `waited_ms`（1057 / 1490 / 3427 / 3441ms），准入后上游响应 272–585ms；三次放行时刻精确相隔 4.0s，与 `workbuddy-oauth` 车道的 `min_interval_seconds: 4`（另有 `requests_per_minute: 10`、`max_inflight: 1`）吻合。近 24h 该车道 `waited_ms` 中位 5ms，≥250ms 的 4 发全部是本次背靠背探针。

## 回滚

- **BWG（CPA）**：维护锁与排空锁内自 `/opt/cliproxyapi/backups/20261213T152521.001442622Z-swap-to-v8.1.24` 恢复 `compose.yml` 为 `cli-proxy-api-fork:v8.1.23-daily-cap-overload-retry`（`sha256:c0f3885b4ed460dd35b279f729539e8da1996783ba18917928b36d241920a0db`）并 `docker compose up -d --force-recreate --pull never`；仓内 `scripts/remote/fork-binary.sha256` 回退至 `d0544b04e4bac223039061d1bb0038d92354d2181767287747d3863bfb8ac66f`（Git 回滚不能替代远端恢复）。
- **Aliyun（CPA）**：自 `/opt/cliproxyapi-cn/backups/20261213T154214.073894639Z-swap-to-v8.1.24` 恢复 compose 为 v8.1.23 镜像（同上 id）。
- **Aliyun（插件）**：维护锁与排空锁内自 `/opt/cliproxyapi-cn/backups/20261213T154413.359848962Z-plugin-120-hardened1` 原子恢复 `plugins/workbuddy-provider.so`（核对 sha `68a862cf…`），重建容器，核对注册版本 `1.0.2-hardened.3`。只回退插件，不动认证目录与配置。
- 插件回滚后须把 `cpa_fork_rollout.ps1` 的 `-ExpectedPluginPattern` 默认值与对应测试标记一并改回。

## 证据边界

- 受控探针全部遵守最小探测纪律（每模型 n=1、零重试）；两台各重建两次（CPA 换芯、Aliyun 另有插件事务），每次重建后插件对每个账号各发一次动态模型发现与 active ping。
- **插件死会话门**：换芯当时只有隔离回归测试；事后补做的镜像内模拟见文末「投影复核与镜像内模拟验收」，真实 12153 的检测与标记路径仍未触发。上游 v1.2.0 的冷却模型发布仅数小时，未经时间检验，也未在模拟中制造失败。
- **握手嗅探首字节候选未实施**：chatgpt-oauth 车道零凭据，无法实测。
- 合并树的隔离串行全量门是**换芯之后**才补跑的；上产依据是并行全量门的失败集比对（合并树独有失败为零）加隔离串行复跑。
- 未验证项不得读作已验收：长期自然流量下的缓存命中与稳定性交自然流量。
- `zcode-start-plan` 车道在 admission 配置里仍有声明，按用户指示未动。

## 门禁与本地测试收口

- **Full receipt（权威本地绿）**：`PASS / Full / tree 5c976ad50753f7236ca40bd680636554b01490fd8fb09ce4350fe82cf265596f / 2129 tests（2097 passed, 32 skipped, 966 subtests）/ 109.9s / 2026-12-13T16:01:55Z`（`run_gates.ps1 -RunParallel`，固定序 `contract:catalog → build → test → invariant → hotspot → lint → type` 全过，默认不连真实 SSH；本会话 ZCode 上下文此次测试腿全绿，12-11 记录的 DACL 环境性失败未复现）。
- **合并树 Go 全量门（隔离串行）**：`38,175` 通过 / `0` 失败 / `29` 跳过，114 包全过。**插件模块**：`go test -race -timeout 6m -count=1 ./...` 通过（165.9s）。
- 回填本段之前的文档增量仅此一处，另跑 `git diff --check` 与 `scripts/check_docs.py` 复核。
- **提交**：pin `aa836aa5`（补丁 + 说明 + 二进制台账，须先于 Observe）；收尾提交含换芯脚本默认插件模式与测试标记、插件补丁、部署脚本、两份 runbook 与本文。
- 推送后的 CI 结果记在文末「CI」。

## 换芯后稳定性复查（16:15Z，只读）

- **BWG**（换芯后 50 分钟）：`running restarts=0 oom=false`，启动以来 40 行日志、零故障行、零 error 级行；10 发请求，客户端状态 `200×14 / 401×2 / 400×1`（400 是本轮误走 8317 的探针；401 为换芯前 24h 即有的背景量，当时 10 个）；磁盘余 26G，`MemAvailable` 1.46G。
- **Aliyun**（插件部署后 31 分钟）：`running restarts=0 oom=false`，56 行日志、零故障行、零 error 级行；5 发请求全部 200；磁盘余 23G，`MemAvailable` 881M。
- 两台各车道 `inflight=0 pending=0`，冷却全关；唯一 hold 仍是 BWG antigravity `account_restricted`。

## CI

- 推送 `95a3dbee` 后：CI run `49132638488` conclusion=success（`Static gates`、`Tests ubuntu/py3.11`、`ubuntu/py3.13`、`windows/py3.13`、`windows/py3.11` 5/5 绿）；`Documentation checks` run `49132638516` success。
- 本节与其上一节为纯文档追加，走 focused closeout（`git diff --check` + `scripts/check_docs.py`），推送后未再等第二轮 CI。

## 投影复核与镜像内模拟验收（2026-12-13 16:23–16:52Z，只读）

**投影**：本轮三次提交（`aa836aa5` / `95a3dbee` / `93dfe531`）没有触及任何投影目标，二进制台账由换芯脚本自写，所以没有执行 guardrails `-Apply`。`16:23Z` 以当时的 HEAD（`93dfe531`）重跑 Observe：BWG 17 项投影全 MATCH、`runtime_binary_hash=MATCH`、`admission-integrity=OK`、`semantic-policy=OK`、`credential_ban_signals_7d=0`，唯一红灯仍是预期内的 `lane-hold=FAIL`；Aliyun 5 项 MATCH、`ALIYUN_CPA_OBSERVE=OK`、`needs_relogin=0`。其后的 `6ef3bcca` 只改一份证据文档。同一时段另一会话在改 admission（`7f3629b5`）并自行投影，与本文的改动无关。

**模拟方法**（Aliyun，四轮）：用生产镜像 `sha256:d073aba0…` 起临时容器，`--network none`，只挂暂存目录里的假凭据和已部署插件库的副本（sha `6e238fb4…`）。生产容器、配置与认证目录既未挂载也未写入；唯一的读是拷一份插件库。请求用 `nsenter` 进入容器网络命名空间后打回环地址。隔离配置里用插件 `models:` 覆盖列表提供一个假模型，否则无网络时动态发现必败、请求到不了插件。假凭据照生产的键结构构造，顶层 `session_dead` 固定为 `false`，死没死只能由摘要标记推导。每轮前后生产容器身份一致（`restarts=0`、同一 `started`），临时容器与暂存目录零残留，生产日志零次出现假模型名。

**结果**

1. **拦截成立**。摘要与当前 refresh token 一致的凭据，非流式与流式各自作为进程首发请求，都在约 5ms 内被拒：`500 upstream 401: session dead (12153); re-login required`，宿主日志 `upstream execution failed … duration=0s`，零上游调用。
2. **摘要比对正确**。冷启动时“陈旧摘要 + 新 token”和“无摘要”都越过拦截、走到上游拨号（因无网络而失败）。重登后再写入与新 token 匹配的摘要，不用重启就重新拦截。
3. **混合池**（一死一健康）。宿主先试死亡凭据（0s 被执行层拒绝），随即切到健康凭据继续。本配置下插件调度层没有先行排除死亡候选，拦截由执行层完成；原因未实测，按源码推断是 `scheduler_mode: session` 在没有面板选中账号时不接管。
4. **宿主侧状态与恢复**。首次拦截后宿主把该账号记成 `status=error / unavailable=true`，`status_message` 就是上面那句文案，之后的请求在宿主选凭据阶段直接回 `503 auth_unavailable`。经宿主保存通道重登后，记录立即回到 `active`，请求在**距最后一次拦截约 60 秒**后自动恢复（两次夹测：+45s 拒、+60s 恢复；+55s 拒、+60s 恢复）。删除凭据、等宿主摘除后重新导入，或者重启容器，都是立即恢复。直接改凭据文件不算重登：25 秒内未恢复，宿主记录一直是 `status=error`；按宿主代码，这个终态只在它看得见的 token 字段变化时才清，而插件交给宿主的元数据不含 token。

**仍未覆盖**：真实 12153 的检测与标记路径（`markSessionDead` 与内存登记）没有被触发，那需要上游真实回包。重登演练用的是插件 `POST /v0/management/plugins/workbuddy-provider/import`（经 `host.auth.save`）；OAuth 登录回调同属宿主的 `store.Save` 通道，但登录流程本身没有演练。叠层两项（daily-cap、握手期过载重试）仍只有单测，对应车道零凭据，无法实测。

**教训**：第一轮只轮询了 16 秒，据此得出过“重登不恢复”的错误中间结论；残留退避约 60 秒，观察窗必须盖过它再下结论。脚本与日志在仓外 `HG03-work\cpa-v8124-swap-20261213\`（`aliyun-gate-sim*.sh`、`aliyun-gate-sim*.log`）。本节与 runbook 增量为纯文档，走 focused closeout（`git diff --check` + `scripts/check_docs.py`）。
