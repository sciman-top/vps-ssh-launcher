# scripts/patches — CPA 当前补丁与 WorkBuddy 历史归档

## traework 插件补丁（当前代）

现役 = `traework-provider 1.0.16-hardened.1`（2027-01-02 部署，binary
`06d964b38b3c8d2d69184a1103933cba3ba24441c608124c621b48b9974b4177`）：上游
`traework-provider-v1.0.16`（`a6001c4`；v1.0.12–16 = 移除上下文裁剪与转录截断、
默认开启 Max 上下文并对齐 `create_agent_task __max` 会话协议字段、超 768 KiB
请求体去重 variables 重复副本、user_input 256 KiB 准入红线去重收紧——全是
请求形态对齐官方客户端的修复）+ `v1.0.6` session-affinity（原样套用）+
移植补丁 `traework-v1.0.16-hardened-ping-and-raw-headers.patch`（自 v1.0.9 版
移植：上游 v1.0.13 在 `defaultTraeConfig` 字面量与 `applyConfigLines` 两处插入
`max_mode_enabled`/`MaxModeEnabled`，两处 hunk 随之重排——结构体字面量按
gofmt 对齐到 `ActivePingEnabled` 最长键、parse cases 插到 `max_mode_enabled`
之后）+ `v1.0.11` no-pseudo-gate-without-retry（原样套用，含 2 条回归测试）。
构建走 `scripts/cpa_plugin_build.ps1`（`-ModuleSubdir traework`，LF 树，
gofmt/vet/test 全过）。**插件未声明 `SessionBindingRestorer`**（#9130 host 侧
能力仍无插件侧 opt-in，容器重建活跃会话照旧冷一轮）。台账见
[2027-01-02 换芯与插件回执](../../docs/change-evidence/20270102-bwg-aliyun-cpa-v820-swap-and-traework-v1016.md)。

历史上一代 = `traework-provider 1.0.11-hardened.1`（2026-12-31 部署，binary
`03c38c47c31f64ea06c46a5189776f8ee04f8e4490b434af9aaa0d1f5c94c4e2`）：上游
`traework-provider-v1.0.11`（`bcaf7a20`，460 KiB 请求体预算 + U002 请求级 400
封装）+ `v1.0.6` session-affinity、`v1.0.9` ping/raw headers（均干净套用）+
`traework-v1.0.11-hardened-no-pseudo-gate-without-retry.patch`（零重试预算
`ctx.Budget <= 0` 时禁用缓冲伪完成闸门与丢弃）。台账见
[2026-12-31 trae 修复回执](../../docs/change-evidence/20261231-aliyun-traework-v1011-pseudo-gate-fix.md)。

## CPA 当前补丁

`cpa-v8.2.0-daily-cap-overload-retry.patch`（sha `c42ef1ff7dbe2c55cd0d6009e7d021a25e66af54cb942a70ef79d8a6fae05a30`）
基于上游 `v8.2.0` / `96d7d7bb7bbfbd0501eb384e91cca9237ca26ac6`，是这一代 fork
二进制的**现役构建输入**（2027-01-02 换芯；叠层身份不变：
`daily-cap+overload-retry+hold-bound`。生产在役的是哪一版以
`scripts/remote/fork-binary.sha256` 与最新换芯回执为准）。
移植走 `scripts/cpa_fork_port.ps1 -FullPristineGate`（新鲜 tag 纪律）：v8.1.43→
v8.2.0 与 13 文件叠层交叠 2 个（`antigravity_executor_execute.go`/
`antigravity_executor_stream.go`，上游 49b2593c6 瞬态 404 微重试与叠层
daily-cap 守卫不同区域），`MERGE_CLEAN` + `REPRO_IDENTICAL` + `OVERLAY_VET_OK`
（4 包）；合并树全量仅 `internal/home` 时序抖动（`FLAKY_ISOLATED_OK` 串行复跑
绿）；纯净 v8.2.0 基线 `rc=1 fails=2 baseline_only=true`
（`internal/registry`+`internal/runtime/executor`——上游 `c56f8f375` 把 cloak
常量与测试断言升到 `codex-tui/0.180.0` 却漏改数据文件
`internal/registry/models/models.json`，4 处 `gpt-5.6-luna` 条目仍钉
`0.154.0`，`PRISTINE_CONTAINED` 不阻断）。
**本代叠层新增一枚 hunk**（总 14 文件）：`models.json` 4 处 cloak
`0.154.0→0.180.0`，把上游漏改的 per-model UA 覆盖钉到与常量一致（否则运行时
luna 出站 UA 仍是 0.154.0，指纹刷新不落地）；上游修复数据文件后下代去化。
本地 WSL（`go1.26.10 linux/amd64`）编译二进制
`72371952f3a09416b289dc10fdda7f479ec2f0800f7c079a0196e77f13c50d0e`，派生镜像
`cli-proxy-api-fork:v8.2.0-daily-cap-overload-retry-hold-bound`
（`sha256:33ab0a833db99dbf49df1829fe131b93dc1ecb88d449b622dfdb102a2d3613f4`，
base `eceasy/cli-proxy-api:v8.2.0@sha256:00fd104c…`）。台账见
[2027-01-02 换芯与插件回执](../../docs/change-evidence/20270102-bwg-aliyun-cpa-v820-swap-and-traework-v1016.md)。

上游 v8.2.0 吸收面（11 commits/101 文件）：**内建 `/v0/management` 端点退役**
（唯一 breaking；本仓 `cpa_status.py`/keepalive 已于 12-24 迁
`/v8/management`，doctor 的 `client_version` 探针同步升 `0.180.0`）；codex cloak
默认 `0.154.0→0.180.0`（常量+我方数据面 hunk）；**Antigravity 瞬态 404/gRPC-5
NOT_FOUND 从 12h 模型冷却改为微重试+递增退避**（49b2593c6，并修重启后持锁）；
claude 连续性前置修复、codex/gemini compaction 摘要先校验再发 usage、
pluginhost 静态 executor 模型优先级刷新重仲裁；`pluginabi`/`pluginapi` 零 diff
（现役插件零重建）。

`cpa-v8.1.43-daily-cap-overload-retry.patch`（sha `d44ef426f24656ac5e5189ff3eb595c96de832821e4b4eb97c6b8812f1ca69f3`）
基于上游 `v8.1.43` / `c4aacbfdb7c41613685b4f5be3c5f8c1686c6708`（**已被 v8.2.0
版取代，留作溯源对照**；2026-12-31 换芯）：13 文件叠层与 `v8.1.41..43` 增量
零重叠，导出补丁与输入逐字节同 sha；binary
`a2652868fe8e41fd366579081e2076a517eedf2b876412861be6faff784a8c67`，镜像
`sha256:d9834567…`，base `eceasy:v8.1.43@sha256:f81318c6…`。台账见
[2026-12-31 换芯回执](../../docs/change-evidence/20261231-bwg-aliyun-cpa-v8143-swap.md)。

`cpa-v8.1.41-daily-cap-overload-retry.patch`（sha `d44ef426f24656ac5e5189ff3eb595c96de832821e4b4eb97c6b8812f1ca69f3`）
基于上游 `v8.1.41` / `ca3da71e2d62c4a08c41539b24cbb854a0c85db5`（**已被 v8.1.43
版取代，留作溯源对照**；2026-12-30 换芯；叠层身份不变：
`daily-cap+overload-retry+hold-bound`）。
移植走 `scripts/cpa_fork_port.ps1 -FullPristineGate`（新鲜 tag 纪律）：v8.1.38–41
四个 tag（12-25/27/28/30）与 13 文件叠层交叠 3 个（`config_types.go`/
`config_v8.go`/`antigravity_executor_stream.go`），全部 `Auto-merging` 零冲突
（`MERGE_CLEAN`），resend 适配点上游零触碰原样平移。`REPRO_IDENTICAL`、
`OVERLAY_VET_OK`（4 包）通过；合并树全量门 `MERGED_GATE_OK`，纯净 v8.1.41
全量 **rc=0 fails=0**——上游已修 #9231 家族，连续三代的 `internal/util`
`PRISTINE_CONTAINED` 判例本代不再需要。本地 WSL（`go1.26.10 linux/amd64`）
编译二进制
`111ac11822b9f67d93937df70cd19873664a3ed56b9646d8ecb6fdceef7ab72c`，派生镜像
`cli-proxy-api-fork:v8.1.41-daily-cap-overload-retry-hold-bound`
（`sha256:8386d1155ea0453e7ca6ff8514d54e30970716bbbd7c3bdbb5c0f60944be31cb`，
base `eceasy/cli-proxy-api:v8.1.41@sha256:46474397…`）。台账见
[2026-12-30 换芯回执](../../docs/change-evidence/20261230-bwg-aliyun-cpa-v8141-swap.md)。

上游 v8.1.38–41 吸收面（交叠 3 文件：config 两文件为纯插入零语义交叠；
`antigravity_executor_stream.go` 上游改动=emitChunk 的 `PairedTerminalError`
机械改写+通道缓冲 1→2，与叠层 daily-cap 守卫不同区域）：**#9280 Antigravity
Unified OAuth scoped refresh 对齐**、#9313 官方 CLI systemInstruction 会话 ID、
account-track 集中化/proxy 放行、**#9130 插件会话绑定重启恢复**（插件侧 opt-in
capability，现役 WB/Trae 插件未声明——host 升级零破坏，恢复收益待插件换代）+
原生 ABI v2 host、#9322 主动刷新不能延长有效期时按剩余寿命比例退避、CF 1010→
请求级故障上游官方修复、usage 暴露逐 attempt 上游目标（降智归因新变量）、Codex
compaction 完成后停止账号回退；`internal/pluginabi`/`internal/pluginapi` 两包
相对 v8.1.37 零变化（现役插件零重建）。

`cpa-v8.1.37-daily-cap-overload-retry.patch`（sha `681dfe2cdc5702bc8767604b54a983847b90e273607f8f1b9c810f888a3c47ca`）
基于上游 `v8.1.37` / `8dbe34fb595ef135f4b025807eb35d9c857e0dba`（**已被 v8.1.41
版取代，留作溯源对照**；2026-12-24 换芯；叠层身份不变：
`daily-cap+overload-retry+hold-bound`。生产在役的是哪一版以
`scripts/remote/fork-binary.sha256` 与最新换芯回执为准）。
移植走 `scripts/cpa_fork_port.ps1 -FullPristineGate`（新鲜 tag 纪律）：三路合并
`antigravity_executor_stream.go` 一处冲突按 runbook 手工裁决后以镜像脚本复跑
导出+门禁——**本代归并适配** = 续流腿 `tracedClient.Do` 前的插入点两侧取并集：
叠层 daily-cap 守卫保持在前，上游 8dbe34fb5（#9281 首块前取消诊断）新增的
`currentPhase = antigravityStreamPhaseAwaitingHeaders` 与 `currentHTTPStatus = 0`
并入其后，其余 12 文件零冲突。`REPRO_IDENTICAL`、`OVERLAY_VET_OK`（4 包）通过；
合并树全量仅 `internal/util` 失败且纯净 v8.1.37 同败（上游 #9231 家族 in-place
copy 未登记 `reviewedInPlaceByteWrites`，与 v8.1.36 同判例延续，
`PRISTINE_CONTAINED` 不阻断），纯净全量 `rc=1 fails=1 baseline_only=true`。
本地 WSL（`go1.26.10 linux/amd64`）编译二进制
`2ebc636558b3216b77d3272bd3555ff520be8266ce33a24e04ccffe23954958a`，派生镜像
`cli-proxy-api-fork:v8.1.37-daily-cap-overload-retry-hold-bound`
（`sha256:d8395fe031d704dc514a549d4b8f28e6a87f7a8d06ad4ae16accfa88c6895e92`，
base `eceasy/cli-proxy-api:v8.1.37@sha256:d071d69c…`）。台账见
[2026-12-24 换芯回执](../../docs/change-evidence/20261224-bwg-aliyun-cpa-v8137-swap.md)。

上游 v8.1.37 吸收面（与叠层 13 文件交叠 3 个：`antigravity_executor_execute.go`/
`antigravity_executor_stream.go`/`codex_executor_stream.go`，均为 `…Context(ctx,…)`
机械改名+取消诊断插桩，除上述裁决点外零语义交叠）：**Antigravity/Gemini 兄弟签名
旁路修复**（#9281：OpenAI Chat Completions 翻译面的 `skip_thought_signature_validator`
兜底注入收窄到每个 model turn 首个 functionCall part，保留合法 Gemini 兄弟签名；
request_id 贯穿签名清洗/thinking/replay 日志；ExecuteStream 首块前取消按阶段记录
诊断、不再把上游失败误报成客户端取消）、auth 凭据分类与元数据更新同步
（读路径加 MetadataMu 读锁）、claude 派生确定性 prompt ID 按凭据+会话隔离
（claude 车道退役，零现网影响）、Copilot/Devin 目录扩展（无车道，latent）。

`cpa-v8.1.36-daily-cap-overload-retry.patch`（sha `d8a807bc33a0c12e95bbe46eef260f8acefabbf131278bc61f82975d2b9ae0c5`）
基于上游 `v8.1.36` / `49290bdec9e0eb8fb5b0f7c37300e1de2c404daa`（**已被 v8.1.37
版取代，留作溯源对照**；2026-12-23 换芯；叠层身份不变：
`daily-cap+overload-retry+hold-bound`。生产在役的是哪一版以
`scripts/remote/fork-binary.sha256` 与最新换芯回执为准）。
移植走 `scripts/cpa_fork_port.ps1 -FullPristineGate`（新鲜 tag 纪律）：三路合并
`codex_executor_stream.go` 一处冲突按 runbook 手工裁决后复跑导出+门禁——
**本代归并适配** = 握手期过载重试 resend 的终调用从
`doCodexRequest(…, upstreamBody, …)` 平移为 `doCodexRequestWithDoc(…, doc, …)`
（上游 f8b89971b 把 ExecuteStream 改为 ojson.Doc 流式请求体、`upstreamBody`
不再存在；resend 闭包从首次 Do 前捕获的原始 GetBody 重放 body、zstd 拒收回退
与主调用同构地重流 doc，另加 GetBody nil 守卫防 panic）。`REPRO_IDENTICAL`、
`OVERLAY_VET_OK`（4 包）通过；合并树全量仅 `internal/util` 失败且纯净 v8.1.36
同败（上游 #9231 identity.go 新增 in-place copy 未登记
`reviewedInPlaceByteWrites`，上游 tag 自带，`PRISTINE_CONTAINED` 不阻断），
纯净全量 `rc=1 fails=1 baseline_only=true`。本地 WSL（`go1.26.10 linux/amd64`）
编译二进制
`7467ce6e218cf0156ba478b41ec5492af203d53372b278c942224476cf083757`，派生镜像
`cli-proxy-api-fork:v8.1.36-daily-cap-overload-retry-hold-bound`
（`sha256:e33b920686ddfea98994368e481e162d9b03f94d90ae39fe59d82502d3443bcc`，
base `eceasy/cli-proxy-api:v8.1.36@sha256:cc04dd9b…`）。台账见
[2026-12-23 换芯回执](../../docs/change-evidence/20261223-bwg-aliyun-cpa-v8136-swap.md)。

上游 v8.1.35/36 吸收面（与叠层 13 文件交叠仅 `config_types.go` 注释行与
`codex_executor_stream.go` 上述适配点）：codex Responses doc 流式（免全量序列化）
+ 未命中 payload 规则免快照、Antigravity Unified OAuth 登录/双客户端刷新/
`X-Aicode-Account-Track` 头（#9245）、request ownership 与 session identity
派生的零拷贝化（语义保持，#9231/#9232）、Claude 5.6 模型与 CLI 指纹 2.1.354
（claude 车道退役，零目录影响）、日志头确定性序、模型表确定性排序。

`cpa-v8.1.34-daily-cap-overload-retry.patch`（sha `0a515382cd62e3bbb29a963ceee4a02c6f943a2d2a8ff80ae5652314cd324486`）
基于上游 `v8.1.34` / `d5188c8374c4d56b4981921ce016b9be9680dd3b`，是这一代 fork
二进制的**现役构建输入**（2026-12-21 换芯；叠层身份不变：
`daily-cap+overload-retry+hold-bound`。生产在役的是哪一版以
`scripts/remote/fork-binary.sha256` 与最新换芯回执为准）。
移植走 `scripts/cpa_fork_port.ps1 -FullPristineGate`（新鲜 tag 纪律）：三路合并零冲突；
**本代唯一归并适配** = 握手期过载重试的 resend 不再在首次 Do 之后调
`httpReq.GetBody()`——上游 v8.1.32 起 `helps.StreamRequestClient.Do` 在 Do 返回时
把 `GetBody` 换成恒返 `io.ErrClosedPipe` 的闭包（buffer-release 优化），首次全量门按
`MERGED_UNIQUE_FAILURES` 阻断后改为「首次 doCodexRequest 前捕获原始 GetBody 闭包，
resend 用捕获版并统一走 `StreamRequestClient`」。`REPRO_IDENTICAL`（tracked 内容）
与 `OVERLAY_VET_OK` 通过；合并树独有失败为零（`cmd/server` 并行窗 bind 抖动
`FLAKY_ISOLATED_OK`，两树串行全绿）。本地 WSL（`go1.26.10 linux/amd64`）编译二进制
`9b58dc612547a1187bcf91cf7d2724fa2d387857b64a8a0af998ad7241e29a85`，派生镜像
`cli-proxy-api-fork:v8.1.34-daily-cap-overload-retry-hold-bound`
（`sha256:95addeeadef12214c46abf01bfbda30559978868cf6c8b287c4be3483b8fe640`，
base `eceasy/cli-proxy-api:v8.1.34@sha256:f5b2697c…`）。台账见
[2026-12-21 换芯回执](../../docs/change-evidence/20261221-bwg-aliyun-cpa-v8134-swap-and-wb-v122-hardened1.md)。

`cpa-v8.1.31-daily-cap-overload-retry.patch`（sha `6c97f09611e5f5c8f6b55685859c7ad58fd170f3f5a822083b0891dc8e3c5cab`）
基于上游 `v8.1.31` / `4bcc50d0f164888104a1b64a79bb95dd3a459965`（**已被 v8.1.34
版取代，留作溯源对照**；2026-12-17/18 换芯；叠层身份不变）。
移植走 `scripts/cpa_fork_port.ps1 -FullPristineGate`：零冲突，`REPRO_IDENTICAL`
与 `OVERLAY_VET_OK` 一次通过；合并树仅 `internal/cmd` 并行时序抖动，隔离串行复跑
`FLAKY_ISOLATED_OK`；纯净树基线 `PRISTINE_GATE_DONE rc=1 fails=1 baseline_only=true`，
合并树独有失败为零。本地 WSL（`go1.26.10 linux/amd64`）编译输出二进制
`5c91a3d4ea35e0f4623fd4b6359a50e42df11366d95f142ca1777c494c42f568`，`OVERLAY_TESTS_OK`，
`BOOKWORM_SMOKE_OK`，派生镜像 `cli-proxy-api-fork:v8.1.31-daily-cap-overload-retry-hold-bound`
（`sha256:1e4d1c9b1746ddaffc1bb7ba9108b4d9a8fc9fd9f88bf42b615935326b67dcf7`）。

`cpa-v8.1.29-daily-cap-overload-retry.patch`（sha `1497a3c7c469b87ce52eb0f50e6d2b19f883a89fced2f8bfd06ad4524d6b8f28`）
基于上游 `v8.1.29` / `be4991ff33d6b4b9ece4d0f0016dded894f1a551`（**已被 v8.1.31
版取代，留作溯源对照**；2026-12-16 换芯；叠层身份不变：
`daily-cap+overload-retry+hold-bound`）。
移植走 `scripts/cpa_fork_port.ps1`（首次实战）：与 28 版相比唯一正文差异是两个
交叠文件的 hunk 行号顺移（上游在 `internal/config/config_v8.go` 的
`buildV8Paths` 表追加一条 configPath、在 `internal/runtime/executor/codex_executor_stream.go`
的 import 块加一行），零冲突，REPRO_IDENTICAL 一次通过。
上游 v8.1.29 吸收面：codex Responses 可选 MP4 上传/服务端视频读（默认关，本部署
不开——上传面抬升 chatgpt 车道指纹/风控暴露）、`client.codex.extra-user-agents`
（**入站**桌面客户端 UA 识别，不触出站 cloak=codex-tui/0.154.0 不变）、插件 ABI
v14/v15 纯增量（session binding advisor/outcome observer 均 opt-in；host 只拒
「插件 schema > host」，本栈插件 schema 13 原样在役，WB/Trae 不重建）、home
车道心跳保活修复（内部订阅失效切换鲁棒性）、GPT-6.2 native web search=元数据
能力旗标（模型 id 零增删，目录钉面无感）、`/v8/management/config.yaml` 原始读
+ v8 插件运行时路由（同一管理密钥信任域，纯增量）。
门禁（发布 <24h 新鲜 tag 纪律，`-FullPristineGate`）：合并树 vet 唯一发现=
上游自带的 `internal/pluginhost/host_test.go` copylocks（`sync.Once` 值拷贝，
纯净 v8.1.29 同报错；`go test` 默认 vet 子集不含 copylocks，不影响测试与构建）
→ `PRISTINE_VET_CONTAINED`；合并树全量仅 `internal/home` rc=1 → 隔离串行复跑
全绿（`FLAKY_ISOLATED_OK`，新 home 心跳测试的时序敏感族）；纯净树全量基线
`rc=0 fails=0`。port 全程 7 分钟；本地构建（持久缓存 `cpa-fork-go` 热态）
2m21s，binary `21a0ccf7…`。

`cpa-v8.1.28-daily-cap-overload-retry.patch`（sha `c03b3ae8015a8c59a95ffb4d39a556219d1d1341cd1c24b88c259176af1ffcb3`）
基于上游 `v8.1.28` / `d5c7cba2180ac9229ddaea93450df8fa7dd7f159`（**已被 v8.1.29
版取代，留作溯源对照**；2026-12-16 换芯）。
**与 v8.1.27 版逐字节相同**（同 sha）：上游 v8.1.27..v8.1.28 的 56 文件增量与
本补丁 13 个 diff 头零交叠，三路合并（固定 v8.1.27 生产树 → 纯净 v8.1.28）零冲突，
`git apply` 对纯净 v8.1.28 零摩擦。
上游 v8.1.28 无我方叠层吸收面，正向吸收：codex effort 更新改走客户端目录
（#9102）、openai responses 工具结果图片中继到 user 消息（chatgpt 车道正向）、
gemini/claude 流式 usage 元数据保真（遥测口径）、websocket 合并转录零拷贝
（性能，HTTP 车道 latent）、googleultra 月配额凭据级冷却（无 Ultra 车道=latent）、
S0 待机期 OAuth 刷新放行（Linux=latent）。
本代全量门 `./internal/... ./sdk/... ./cmd/...`：纯净 v8.1.28 对照树 2 个时序
敏感失败（SIWC 回调监听拒连 + heartbeat finalization，均为环境抖动——SIWC 与
v8.1.27 代 clean/merged 两侧出现过的同源竞态）；同内容合并树 116 包全绿、
零测试失败，合并树独有失败为零。

`cpa-v8.1.27-daily-cap-overload-retry.patch`（sha `c03b3ae8015a8c59a95ffb4d39a556219d1d1341cd1c24b88c259176af1ffcb3`）
基于上游 `v8.1.27` / `466d4c96b57575601b078317a09e5ee12a142f54`（**已被 v8.1.28
版取代，留作溯源对照**；2026-12-15 换芯）。
移植走三路合并（纯净 v8.1.24 → 生产树 → 纯净 v8.1.27，runbook 2026-11-26 配方）：
零冲突，`git apply` 对纯净 v8.1.27 零摩擦；与 v8.1.24 版去 index 行对比的唯一
正文差异是 `codex_overload_retry_config_test.go` 两处调用点——上游把归一化核心
搬进新文件 `internal/config/config_normalization.go` 并将静默变体升为公开的
`NormalizeConfigLayoutSilent(data, migrate)`（去掉私有 `normalizeConfigLayout`
的第三参），我方测试随改（首版移植曾因此测试编译失败，已修正）。
上游 v8.1.25..v8.1.27 无我方叠层吸收面（daily-cap / 握手期过载重试 / 握手扣帧
5s 上限均仍为 fork 独有），正向吸收：管理密钥含 YAML 键样内容误拒修复（#9067）、
混合 503 `auth_unavailable` 的聚合阻断原因（客户端可见文案只增不改，
`upstream 401` 拦截面与 admission 冷却镜像不受影响——`handlers_errors.go` 仅追加
上下文段）、codex 文件刷新认领支持 execute-only 祖先目录（chatgpt 车道相关）、
原生 OpenAI 语法 custom tools 与桥接 apply_patch 区分、`auth_kind` 跨文件加载器
保留；latent（本部署未启用对应车道）：claude 上游请求体可选 gzip、claude 中段
system 消息保位护前缀缓存、Devin 403 → `unauthorized_client` 映射、antigravity
裸 Gemini 家族 ID + thinkingLevel 原生路由（车道 HELD，重开时的正向项）。
上游 README 同步预告 `/v0/management` 2027-01-01 00:00 UTC 退役（v8.1.27 代码
仍双轨服务，未强制；插件自定义端点不受影响；本仓两个 auth-files 读法已迁
`/v8/management/credentials`——同 handler，响应形状全等）。
本代全量门 `./internal/... ./sdk/... ./cmd/...`：纯净 v8.1.27 对照树在冷缓存
首跑有 5 个时序敏感失败（auth 批量等待 / auth e2e×2 / copilot auto / devin 路由），
同内容合并树隔离复跑 115 包全绿、合并树独有失败为零。

`cpa-v8.1.24-daily-cap-overload-retry.patch`（sha `b6dc03ad8aaa0b412df6d98511fe65af26acec350ecbcdee442b98eac2467fdf`）
基于上游 `v8.1.24` / `e465cf4fd982a9cedbe16ed7312f46dc16d1c530`（**已被 v8.1.27
版取代，留作溯源对照**；2026-12-13 首发，sha `cac1cc13…`；2026-12-14 同 tag 自修：
握手扣帧加 5s 墙钟上限，叠层身份 `daily-cap+overload-retry+hold-bound`，见下文
「握手扣帧时限」——与首发版的差异只有 `codex_overload_retry.go` 及其测试两个文件，
其余 11 个 diff 头逐字节不变）。
首发版 13 个 diff 头与 v8.1.23 代逐一对应，
去 index 行与 hunk 头后正文逐字节一致——唯一差异是 `config_v8.go` 一处 hunk
上下文行随上游改名 `buildV8Paths`→`CredentialConfigPaths`；本代零归并裁决点，
`git apply` 对纯净 v8.1.24 零冲突）。
上游 v8.1.24 无我方叠层吸收面（daily-cap 与握手期过载重试均仍为 fork 独有）；
与补丁交集的三个文件里上游只动了非叠层区域：`CredentialConfigPaths()` 导出后仍由
`buildV8Paths()` 消费（overload-retry 四个叶子登记留在有效路径表内）、
`CodexKey.HTTPToWebsockets`、输入音频归一化与 `normalizeCodexHTTPOptionsDoc`。
正向吸收：纯 403 VALIDATION_REQUIRED 仅在显式配置 continue 规则时放行，
TOS_VIOLATION / AI_POLICY_REQUIRED / UNSUPPORTED_CLIENT / ACCOUNT_SUSPENDED
保持终态（本部署无 continue 规则）；凭据 `model_aliases` 严格校验（仅上传与
字段补丁路径）；凭据冷却按账号×模型双层并保留配额重置；Codex 刷新在落盘后确认；
可选的 HTTP→WebSocket 传输转换（默认关）。标签发布约 30 分钟即换芯，所以本代
先过全量 `./internal/... ./sdk/... ./cmd/...` 测试门：合并树独有失败为零；并行
全量门里 `sdk/cliproxy` 与 `internal/discovery` 的失败系两棵树并行时临时端口
绑定抖动与 mDNS 名称互抢，隔离串行复跑（含 v8.1.23 对照树）全绿。

`cpa-v8.1.23-daily-cap-overload-retry.patch`（sha `d5f5fb452d0f2ccd5fa59231e97e23e1499b4e219c913d3aad09f382aba67c79`）
基于上游 `v8.1.23` / `60c4f9a7395c20c140d244740a766158137efbae`（**已被 v8.1.24
版取代，留作溯源对照**；2026-12-12；13 个 diff 头与 v8.1.20 代逐一对应，
去 index 行 diff 仅 `config_types.go` 两处 hunk 头行号顺移（`-353→-357` /
`-446→-473`，上游 Antigravity/Codex 配置段插入所致）——hunk 正文逐字节一致，
本代零归并裁决点，`git apply` 对纯净 v8.1.23 零冲突）。
上游 v8.1.21..v8.1.23 无我方叠层吸收面（daily-cap 与握手期过载重试均仍为
fork 独有），正向吸收：Claude cloak `caller-system-as-reminder` 选项与
global cache scope 修复（本部署 claude 车道退役=latent）、Antigravity Hub
2.39.0 与合成缺失 Claude tool call ID（agy 车道 HELD=latent）、codex
bootstrap overload failover 既有机器无语义交叠、`gpt-6.3-astra` 入
`codex_client_models.json`（与本日用户指令开名同向）、`gemini-nano-banana-3`
目录项、Meta transport connection-pool（`MetaConfig` 专用，默认关=latent）、
Vertex per-model context/streaming（无 Vertex 车道=latent）。

`cpa-v8.1.20-daily-cap-overload-retry.patch`（sha `0a72bded622e1b402258469b61f1628c7e0b71d7743c29684f22a3492d95f142`）
基于上游 `v8.1.20` / `8aaf875c8dddf577d47f57b01206bdffa255ddbb`，是这一代 fork
二进制的**现役构建输入**（2026-12-11；13 个 diff 头与 v8.1.19 代逐一对应，
去 index 行 diff 仅 `config_types.go`/`config_v8.go` 两处 hunk 头行号顺移——
上游 Google AI Ultra 配置段插入所致——hunk 正文逐字节一致，本代零归并裁决点，
`git apply` 对纯净 v8.1.20 零冲突）。
上游 v8.1.20 无我方叠层吸收面（daily-cap 与握手期过载重试均仍为 fork 独有；
grep 命中的 `AnnotateMidStreamOverloadRetryAfter` 系上游既有 mid-stream
Retry-After 注记机器，非我方握手期重试层），正向吸收：signed-history replay
guard 收敛为仅 Antigravity 尝试（跨车道误拦修复，#8963 测试钉住）、
Antigravity thinking 变体继承静态 web search 能力与 home veto、新增
Google AI Ultra OAuth 车道（本部署无 Ultra 凭据不可路由）及其目录项
`gemini-4-carbon/hydrogen/neon`、`gemini-3.5-flash-lite`、
`gemini-flash-lite-latest`（`MODEL_IDS_UNKNOWN` 换芯后复证）。

`cpa-v8.1.19-daily-cap-overload-retry.patch`（sha `5ba980e96494364744cd51e0ecb7d1f0c1a8b6ff8ebd55642ce99f9d54868c23`）
基于上游 `v8.1.19` / `44c9b4e06f50259502dde8ff106c9614b35180b4`（2026-12-09，
**已被 v8.1.20 版取代，留作溯源对照**）：daily-cap 日限叠层 + 握手期过载重试
合并补丁的跨代重放；13 个 diff 头与 v8.1.18 代逐一对应，11 个文件逐字节
相同；仅 `antigravity_executor_execute.go`/`antigravity_executor_stream.go`
三处 HTTP dispatch 边界因上游新增
`RecordAntigravityBusinessExecutionAttempt` 记录行而 3-way 归并——归并顺序
固定为「我方 cap 门先行、上游业务尝试记录紧随」，cap 拦截时不产生业务尝试
记录，`git apply` 对纯净 v8.1.19 零冲突。
上游 v8.1.19 无我方叠层吸收面（daily-cap 与握手期过载重试均仍为 fork 独有），
正向吸收：Codex websocket Home 流错误失效时保留活动回合上下文、Antigravity
可清洗 thought signature 的 mid-request failover 记账（request ownership）、
Gemini in-band SSE error frame 带上游状态、Claude provenance 剥离去二次方
根查找（性能）、OAuth 插件候选进入 v8 管理面模型定义（仅管理发现、不可路由）、
新增 `muse-ember-1.1`（type=meta，本部署无 Meta 车道凭据不浮现）。

`cpa-v8.1.18-daily-cap-overload-retry.patch`（sha `334bb4e1c5302ebf192e00befe3d98abd814712178106a40ab1adf83a001fad8`）
基于上游 `v8.1.18` / `4b6f627dd4bd86c76248fd5f3e1fbbc01545bdc2`：daily-cap +
握手期过载重试合并补丁（2026-12-08，**已被 v8.1.19 版取代，留作溯源对照**）。
上游 v8.1.18 吸收：`subscription_sharing_usage_limit_exceeded` 凭据级 429
（保留 resets 提示、bootstrap 透明换号）、per-credential disable-image-generation、
Antigravity credits 耗尽全原因识别与 429 resets-in 解析、Claude cloaked
sdk-cli 空 tools 数组、interactions 前置 system/developer 提升 + Devin
sanitizer 收窄、plugin host 非 Responses executor 的 Responses compaction。

`cpa-v8.1.17-daily-cap.patch` 基于上游 `v8.1.17` /
`b2e9927fc1f8be7e4c801f1bec58a8fe6c2a3f00`：按凭据 UTC 日限制实际推理 HTTP
发送次数（包含内部重试及 continuation），检查与占用原子化。额度仍为进程内
状态，重启会清零；不统计 OAuth refresh、目录发现和 CountTokens，不构成账号
安全保证。补丁保留 envelope effort 行为回归测试，源码适配层由上游实现替代。
admission 按报错文案把这条 429 识别为**单凭据轮换**信号（`antigravity_credential_switch_message`）：
非流式 429 与流内错误帧两条路径一致，都不锁模型、不锁车道。流内这一路是 2026-12-13 补的——
续段撞帽时错误落在已发头的 200 流里，上游给帧打的是通用 429 错误码，此前会被车道容量标记
判成车道级冷却。文案由测试与补丁对钉（`test_daily_cap_message_is_pinned_between_the_fork_patch_and_admission`），
重建时改文案必须同改 admission。

上代同文补丁 `cpa-v8.1.13-daily-cap.patch`、`cpa-v8.1.14-daily-cap.patch`、
`cpa-v8.1.15-daily-cap.patch`、`cpa-v8.1.16-daily-cap.patch` 留作溯源对照：叠层正文逐字节相同，仅 hunk 偏移与
blob 索引随基底移动。

`cpa-v8.1.17-daily-cap-overload-retry.patch`（sha `3d0bc53a…`）是 v8.1.17 基底
上的**合并补丁**（上一代构建输入，已被 v8.1.18 版取代，留作溯源对照）：

- daily-cap 半部与 `cpa-v8.1.17-daily-cap.patch` 逐字节相同（导出脚本对六个文件逐一比对）。
- 新增 `CodexConfig.OverloadRetry`（部署路径 `upstream.codex.overload-retry`，
  上游默认关闭）。开启后，Codex SSE 流若在 HTTP 200 握手阶段、尚未产生任何生成
  事件时被上游以 `server_is_overloaded` 拒绝，执行器在退避后用同一凭据、同一请求体
  重发，最多 `max-attempts` 次（默认 2，上限 4），间隔从 `initial-delay`（默认 2s）
  起逐次翻倍。
- 扣帧范围只到第一个非握手帧：比上游 `stream-bootstrap-buffering` 窄，不延迟已开始
  生成的回合，也绝不重放已产生输出的请求。
- 预算耗尽时返回与上游扣帧路径相同的过载错误，conductor 的冷却与 admission 的
  冷却镜像行为不变。
- 新键须在 `internal/config/config_v8.go` 按叶子登记（`walk` 只映射叶子字段），否则
  `upstream.codex.overload-retry` 会被静默丢弃；`TestCodexOverloadRetryYAMLRoundTrip`
  钉住这一点。
- 策略层 `EXPECTED_CODEX["overload-retry"]` 是该键的唯一真源（enabled / max-attempts /
  initial-delay）。2026-12-07 经用户授权开启：二进制先以关闭态换芯并过 doctor，再翻转
  此期望值并经护栏 `-Apply` 生效。调整预算须在同一提交里改策略、apply 写入值与对应测试。

**握手扣帧时限（2026-12-14 实施，同 tag 自修）**：握手期过载重试的扣帧体
`codexHandshakeSniffingBody` 会把握手帧一直扣到第一个非握手帧；对静默推理的请求，
首个下游字节因此落到 CPA 的 `keepalive-seconds` 心跳上。实施前线上实测（chatgpt-oauth
车道，两天 62 发）`upstream_header_ms` 恒为 `15004–15026ms`（12-04..07 旧值约 1s），
副作用是该车道的 header 时延遥测不再度量上游。这是首字节时间而非内容变慢
（首帧早于 15s 到达的样本 header 即首帧时刻）。12-12 深审时车道凭据为零而未动；
用户 12-13 提出处理并重挂 ChatGPT 账号后实施。

- **行为**：扣帧另受墙钟上限 `codexOverloadSniffMaxHold = 5s`（约为 1s 握手/拒绝时延的
  数倍、15s 心跳的三分之一），自本次尝试首次读取上游起算。上游静默时最迟 5s 放行
  已扣的握手帧；时限内到达的 `server_is_overloaded` 仍照旧在 CPA 内重发；时限之后
  到达的过载拒绝改为原样流内投递——与"非握手帧之后的拒绝"同一行为（12-07 实录里
  已有 1 例这种不重试的拒绝），admission 的冷却镜像不变。改善的是首字节/响应头时间，
  不是首 token 时间。
- **实现**：上游读取移入独立 goroutine（给 body 设读超时会永久废掉该响应体，不可用；
  上游自带的 `StreamBootstrapTimeout` 只在下一行到达时才检查，上游静默时不触发）。
  上限是补丁常量而非配置键，调整须重建 fork。
- **补丁导出手筋**：以真实上游提交为基、fork 提交为头做 `git diff`；改之前先确认能
  逐字节复现上一版补丁（本次 `REPRO_IDENTICAL`），再在其上改，导出后与上一版按
  diff 头逐节比对，只应多出预期的文件。

构建入口与回滚见 [fork 构建 runbook](../../docs/runbooks/cpa-fork-image-derivation-rfc.md)。

## WorkBuddy 插件现役补丁

Aliyun 现役 `workbuddy-provider.so`（`1.2.2-hardened.1`，sha `6d8c1aa4707c201af4ceb8a38c157dbf91d40f9f2d09f5e45763f6ea5fd5424e`，
2026-12-21 上线）由下面三层补丁依次叠在纯净 `workbuddy-provider-v1.2.2`（`d0f9f046`）上构成。
上游 v1.2.1/1.2.2 delta = keepalive 统一为每 8h 主动续期 + 24h 临期兜底（与 Trae
1.0.8 采纳的续期语义同源）。`-race` 在纯净 v1.2.2 即有既有竞态族（`TestPruneGrowthLocksRemovesStale` /
`TestSlowConfigUnchangedStaysQuiet` 逐次不定，栈均为上游代码 × 上游测试捕获缓冲，
与我方叠层零交集）——阻塞门 = `go vet` + 非 race 全量（Trae 1.0.8 先例）。

1. `workbuddy-v1.2.2-hardened-session-generation.patch`（sha `96a468f738d0c7031f5e704ba4ad058f6ebcd8a7286223a3a6aded0a447cfaee`）
   ——会话代际加固，须先应用（2026-12-21 自 v1.2.0 版三路合并移植；8 个 diff 头不变）。
   三个冲突文件的裁决：`authfile.go` 两侧新增字段全保留（我方 session_dead digest 记账
   × 上游 refreshedAt 顶层透传）、`keepalive.go` 保留我方 3 参 `persistAuthTokens`
   防陈旧写并吸收上游 `sa.RefreshedAt` 记录行、`main.go` storedAuth 结构体两字段全保留；
   其余 5 文件 hunk 与 v1.2.0 版逐字节一致。
   上一代移植（v1.2.0 基底，sha `5d26c2973a431f0b16663da5a039a05cb0e5df41676555b9fba9c8153fa4c0f8`，2026-12-13）
   单独应用得到 `1.2.0-hardened.1`（sha `6e238fb4…`）。
   单独应用得到上一代生产件 `1.2.0-hardened.1`（sha `6e238fb4…`）。
   内容是 12-08 的会话代际加固原样移植：已确认死亡（12153）的会话按 refresh token 的
   SHA-256 登记，scheduler、换号、执行入口与刷新单飞一并拦截，同 UID 重登换 token 后
   自然恢复。归一化后（去 index 行与 hunk 头）与
   `workbuddy-v1.0.2-hardened-session-generation.patch` 逐字节一致。合并基须取 PR#5 头
   `d535d5c`：上游是 squash 合入，直接拿 v1.2.0 当另一方会把 #5 的改动算两次，在
   `keepalive.go` 出假冲突。v1.2.0 把上游的失败处置换成纯内存阶梯冷却（账号键统一为
   UID、流式路径补前置冷却、令牌不再入键），与本补丁互补——冷却管其它失败，代际层管
   已死会话。
2. `workbuddy-v1.2.0-hardened-session-affinity.patch`（sha `ae8ccd4986bf481aa0c5cc7e4bc8f78a1c20ae41b8a8438d1cca586f28353f86`）
   ——会话粘性对齐核心，须在第 1 层之后应用（2026-12-14；3 个 diff 头：`session_auth.go`、
   `session_auth_test.go`、`scheduler.go` 注释）。上游 `scheduler_mode: session` 的粘性
   窗口自首次分配起固定 1h、命中不续期，多账号池里活跃会话每小时被重新分配、下一轮缓存
   全冷；本层改为自会话最近一次 pick 起算的 6h 滑动窗口（与网关 `routing.session-affinity-ttl: 6h`
   同一契约），并加两条测试钉住"命中续期"与默认值。上游至 v1.2.2 仍是固定 1h、没有配置
   开关；2026-12-21 叠层移到 v1.2.2 基底时本层三层已随迁（第 2/3 层对 v1.2.2 原样零冲突）。
3. `workbuddy-v1.2.0-hardened-dead-session-quiet.patch`（sha `08490b3a8f52f6cf9bc5d2b1c8ea5f36cdc8ce4532ee443db3835bf4390d9ab8`）
   ——已死会话静默，须在第 2 层之后应用（2026-12-21；6 个 diff 头：`credits_sweep.go`、
   `watchdog.go`、`active_ping.go`、`checkin.go`、`models.go` 及新增竞态回归
   `session_dead_quiet_test.go`）。已标 `session_dead`（12153）的账号在每小时积分扫描、
   每 4 小时定时探活、自动签到/成长中心与动态模型发现中均跳过上游调用，避免死会话持续
   制造无效 401 噪声；同 UID 重登换新 refresh token 后自动恢复正常轮询。

**溯源（上一代 2026-12-21 核对）**：从纯净 v1.2.0（LF `git archive`）依次应用三层补丁，经
`go vet ./...` 与 `go test -race -timeout 6m -count=1 ./...`（166.6s）后，用
`CGO_ENABLED=1 go build -trimpath -buildmode=c-shared -ldflags "-s -w -X main.version=1.2.0-hardened.3"`
构建得 `a4ca85d3…`（8,554,368 字节）。现役 1.2.2-hardened.1 的溯源与门禁差异
（-race 基线判）见 [2026-12-21 换芯回执](../../docs/change-evidence/20261221-bwg-aliyun-cpa-v8134-swap-and-wb-v122-hardened1.md)。
构建、隔离加载与部署见 [fork 构建 runbook](../../docs/runbooks/cpa-fork-image-derivation-rfc.md)
与 [插件 runbook](../../docs/runbooks/cpa-workbuddy-plugin.md)。

`workbuddy-v1.0.2-hardened-session-generation.patch`（**已被上一项取代，留作溯源对照**）
基于 `d535d5c`（v1.0.2 + PR#5），对应上一代生产件 `1.0.2-hardened.3`（sha `68a862cf…`）。

## Trae 插件历史判据（现行代见顶部「traework 插件补丁（当前代）」）

以下为 v1.0.9 时代（2026-12-22 上线）的层构成与门禁判据记录，现行代已迭代至
1.0.16-hardened.1；`-race` 基线判据与 LF 构建纪律仍然有效：

1. `traework-v1.0.6-hardened-session-affinity.patch`（sha `cdb0d07e50aeb2083d384504dc0a686f7816aa295d7bb55cc469b462422ce430`）
   ——6h 滑动会话粘性（对 `v1.0.6`/`v1.0.8`/`v1.0.9` 均 `git apply --check` 零冲突）。

- **`traework-v1.0.8-hardened-keepalive-client-id.patch`（sha `0f85207d…`）已退役（2026-12-22）**：其全部语义（`OAuthClientID` 持久化、browser ClientID 回退、假死 note 清理、测试文件 blob `f171a81` 逐字节同源）已随上游 PR #6 进入 `v1.0.9`，重建勿再叠加。
- 现役 LF 产物 sha `2c2214e31cd47b82d0edbe260c314be1c60c67d762c4d9fb29066bae5dc927c4`（8,702,912 字节）；
- 上一代 `1.0.8-hardened.2` sha `9799601eda52e047d7a87e85fb438762bbbe0a76f855191404e68f90ebea9223`（8,690,752 字节，已备份于 `backups/20261222T112016.024712975Z-trae-v109-hardened1-4011fix`）；
- 上一代 `1.0.8-hardened.1` sha `f4bf7c51dde20730a48421f6160e4cc21b3f40540bcf3166ed699f5a2fa62335`（已备份）。
Trae 模块的竞态门仍按"相对基线零新增"判（上游自身带 `-race` 有 6 个既有失败，见 12-14 复核；12-22 复测基线 8 个 DATA RACE、叠层 7 个、归一化后零新增——**包级 FAIL 行含耗时，comm 比较前须剥离时长**）；`go vet ./...`
与 `go test -count=1 ./...` 须全通过。源码检出须用 LF（`core.autocrlf=false` 或 `git archive`），否则重建件的哈希会随行尾漂移。luode0320 多插件仓的模块根在 `traework/` 子目录，`cpa_plugin_build.ps1` 须传 `-ModuleSubdir traework`（go 步骤在模块根跑，archive/补丁/gofmt 门在树根）。

## WorkBuddy 插件历史补丁归档索引

> **当前生产姿态**：Aliyun 生产为 `luode0320/cpa-workbuddy-plugin` 加上一节现役补丁的
> 自建件（源码 revision、补丁与产物 SHA-256 钉在 change-evidence）；BWG 不承载该插件
> （委派/禁用）。最新状态以 `docs/runbooks/cpa-workbuddy-plugin.md` 与
> `docs/change-evidence/` 为准。
> 本目录下全部 15 个 `workbuddy-v0.*.patch` 补丁均为旧上游 `github.com/mmqz/cpa-multi-plugins`（MIT）
> 时期的**历史/已退役/验收专用**归档素材，禁止直接用于当前生产。

- `workbuddy-v0.8.93-intl-shared-window.patch` 基于已被跨出口、跨 CDN 边缘和
  跨 token 探针证否的 INT 共享桶假设，属于**历史/已退役**；它会把仍可用的
  独立账号日窗短路，禁止用于生产。
- `workbuddy-v0.8.94-canonical-6004-registry.patch` 曾用于旧上游 0.9.87 统一
  scheduler/catalog 的 6004 坐标，已于 2026-11-07 随旧上游 `744f255`（v0.8.95）
  收编退役，仅留作历史归档，禁止再部署。

| 文件 | 目标 tag | 内容 | 状态 |
| --- | --- | --- | --- |
| `workbuddy-v0.8.68-selected-account.patch` | v0.8.68 | 新增 `scheduler_mode: selected`（所选账号不可用时拒绝回退） | 历史 |
| `workbuddy-v0.8.68-account-failover.patch` | v0.8.68 | 11128 → 凭据级五分钟熔断；全池不可用时 `Reject` | 历史 |
| `workbuddy-v0.8.68-intl-system-first.patch` | v0.8.68 | INTL realm 的 system-first 门 | 已退役（上游 PR #42 收编） |
| `workbuddy-v0.8.72-conversation-headers.patch` | v0.8.72 | 会话头三件套（Intl 扩展） | 已退役（上游 0.9.61+ 无条件填充 / PR #43） |
| `workbuddy-v0.8.78-truncation-guard.patch` | v0.8.78 | 200 流无 `finish_reason` 时按 `truncated_stream` 失败关闭 | 已退役（上游 PR #50） |
| `workbuddy-v0.8.84-selected-account.patch` | v0.8.84 | 同 0.8.68 版，仅 `main.go` 配置清单 hunk 适配 | 历史 |
| `workbuddy-v0.8.84-account-failover.patch` | v0.8.84 | 同上 | 历史 |
| `workbuddy-v0.8.86-selected-account.patch` | v0.8.86 | 同上（体积大，含整段上下文） | 历史 |
| `workbuddy-v0.8.87-selected-account.patch` | v0.8.87 | 同上 | 历史 |
| `workbuddy-v0.8.89-selected-account.patch` | v0.8.89 | 最后一版 selected 模式 | 历史 |
| `workbuddy-v0.8.89-account-failover.patch` | v0.8.89 | 最后一版熔断；`Reject` 语义 | 历史 |
| `workbuddy-v0.8.89-exhausted-pool-delegate.patch` | v0.8.89 | 全池冷却/额度耗尽时改判 `Handled:false` 交还宿主 | 历史；**该语义可上游** |
| `workbuddy-v0.8.93-intl-shared-window.patch` | v0.8.93 | INTL 6004 按 realm+model 共享 reset；CN/Global 保持账号级 | **历史/已退役（共享假设未证实，禁止生产）** |
| `workbuddy-v0.8.94-canonical-6004-registry.patch` | v0.8.94 | 让 scheduler 与 catalog 使用准确、非模糊的 UID/ID 坐标查询 6004 registry | **已退役（上游 744f255/v0.8.95 收编，生产为官方 0.9.87 `b2b80c06…`）** |
| `workbuddy-v0.8.93-cn-local-replay.patch` | v0.8.93 | 私有 fixture-only 本地回放 seam；用于验证 INT 失败后独立 CN 可达 | **验收专用，禁止生产** |

## 使用约束

- **顺序**：`selected-account` → `account-failover` → `exhausted-pool-delegate`；
  第三项会改写前一项的 `Reject` 分支，单独打会失配。
- **打补丁**：`git apply --recount`（hunk 计数非规范）；打完必须
  `gofmt -l`、`go vet ./...`、`go test -count=1 ./...` 全过再构建。
- **0.9.85 及以后**：上游枚举只有 `off`/`credits`，`scheduler_mode: selected`
  会让插件把每次 pick 都 defer 给宿主，不再具备"固定账号"语义。
- **上游化**：只提交缺陷/特性 hunk，不提交入口钳制与本地策略值；评估与正文见
  `outputs/upstream-drafts-20261104/README.md`。
## workbuddy-v0.8.93-intl-shared-window.patch（历史，不可用于生产）

该补丁曾用于 `v0.8.93` / WorkBuddy `0.9.85`，把一次 INTL 6004 扩展为
`(realm=intl, model)` 共享 reset。后续宿主侧直连探针证明限制键是
`(token, model)` 独立日窗：同 token 跨 BWG/ZZ 出口与不同 CDN 边缘的 reset
相同，而不同 token 的 reset 不同。因此 realm-wide 持久短路会隐藏其他尚未
耗尽的凭据，**已退役，禁止投影或部署**。CN 与 INTL 均按独立账号/模型窗口处理。
