# CPA WorkBuddy 插件 runbook（bwg）

> **核心不变量（2026-12-08 复核）**：WorkBuddy CN 使用 Keycloak OIDC 离线会话（`typ: "Offline"`），刷新后必须保存新的 refresh token 并避免旧 token 重放。JWT `exp` 在未来不构成服务端会话存活证明；业务接口成功只证明当次 access token 被接受，刷新成功只证明当次可续期。已经观察到部分 CN 会话在 JWT 到期前被服务端拒绝，刷新返回 `12153: Offline user session not found` / `invalid_grant: refresh token revoked`。**具体吊销触发条件、周期及 realm 的 idle/max/reuse 配置尚无官方确认**；不可把同步失效直接定性为固定周期清扫，或把所有失效归因于刷新不足。已失效会话需要账号本人重登。证据与结论边界见 [12-08 复核](../change-evidence/20261208-workbuddy-cn-session-followup.md)。
>
> 据此保持两条约束：
>
> 1. **定时刷新不得关闭。** 它既负责续期，也提供当次可续期的服务端证据；不能延长服务端设定的最大会话寿命，也不能恢复已吊销的会话。在保持插件 `token_keepalive: false`（避免 6x/day 全池并发刷新与死号重复续期）的前提下，由外置 `scripts/remote/cpa_workbuddy_keepalive.py` 按 `--max-age-hours <= 24` 定期串行刷新活跃账号（账号间随机间隔；刷新前复核磁盘上的 refresh token 指纹，等待期间已被轮换则跳过；遇 `429`/限流立即中止本批剩余账号；零自动重试），**严禁**退回仅按 `--lead-days` 临期刷新（由 `tests/test_cpa_workbuddy_keepalive.py` 与 `scripts/cpa_aliyun_guardrails.ps1` 门禁钉死）。当前没有证据支持进一步提高刷新频率；已返回 12153 的会话不应反复刷新。
> 2. **一个会话只能有一方持有。** 同一会话被两方持有（两台 CPA、本机 Cockpit Tools、WorkBuddy 客户端）并续期时，旧 token 再次使用即吊销整个会话。托管号不要在本机登录、刷新或切号；凭据文件不要在两台在线的 CPA 之间复制，迁移时先停用源端再启用目标端。
>
> 需重登的号通过 `scripts/cpa_aliyun_guardrails.ps1 -Observe` 的 `WORKBUDDY_SESSION_HEALTH` / `WORKBUDDY_RELOGIN_REQUIRED` 查看；更新保活脚本用 `-Apply -KeepaliveOnly`，避免重建容器打断重登。

**截至 2026-11-08 的最后已知插件状态**：CPA `v8.0.61`（运行时为本地 fork 二进制
`681ce41b+gemini-raw`，SHA `31f2f9d9…`）+ WorkBuddy `0.9.89`（官方
`cpa-multi-plugins v0.8.97` 构建，生产 `.so` SHA `f2c678ff…`）。
0.9.89 只把 **模型级**上游故障（HTTP 500 + 业务码 `11134`）记入 #35 冷却表
（保守 60 s unknown 窗口），使调度、catalog 与 executor 快失败按
`model_provider_fault` 轮换掉该死组合；不改账号选择、粘性、并发与
`max-retry-credentials`。doctor 版本门禁随之钉 `0.9.89`，证据见
[v8.0.61 窗台账](../change-evidence/20261108-bwg-cpa-v8061-wb0989-gemini-raw.md)。
2026-11-17 的 CN/INTL 改动只调整 CPA 模型别名、admission lane 与风险状态文件，
不更换 WorkBuddy 插件二进制、不改 OAuth 凭据；加载与受控验收须以本次
change-evidence 记录为准。
**2026-11-07 历史状态**：CPA `v8.0.59` + WorkBuddy `0.9.88`（官方
`cpa-multi-plugins v0.8.96` 构建，生产 `.so` SHA `6b2b2284…`）。本地
canonical UID 补丁（`7093a190…`）与 0.9.85 INT 共享窗口补丁均已退役为重建
素材——同一语义由上游 `744f255`（issue #76）承载，官方件经 zip+so 双 SHA
staging、隔离加载与入口门受控换装收编，证据见
[官方收编台账](../change-evidence/20261107-bwg-workbuddy-0987-official-adoption.md)。
0.9.88（issue #77）是纯观察面升级：6004 模型级限频窗并入冷却清单、清除
动作与面板卡片，`scheduler.pick`、catalog 过滤与"never shorten an active
window"语义零改动；doctor 版本门禁随之钉 `0.9.88`。换芯与收编同窗完成，
证据见 [v8.0.59 窗台账](../change-evidence/20261107-bwg-cpa-v8059-window.md)。
2026-11-06 的受控事务将宿主 `routing.retry.max-retry-credentials` 由
`0` 收紧到 `1`，以削减 consumer OAuth 跨账号暴露（实测一次 6004 扇出到两个
UID）。2026-11-08 按该台账的再评审门槛重审并放宽到 `3`：单凭据上限曾使一个
凭据的 billing 形状 429 成为整条车道响应，经 admission 的 billing 落锁把两次
上游瞬态抖动（11-06/11-07）放大成全车道人工停摆；`3` 保持扇出有界（每失败
请求至多 3 个凭据），后备尝试可到达在役凭据。`request-retry=0`、credits
调度、并发与会话粘性均不变。
6004 的限制键是**每个凭据、每个模型独立日窗 `(token, model)`**，不同账号之间
可以独立回退；这不等同于共享上游限流或共享额度。0.9.87 只收口
`scheduler.pick`、catalog、executor 的 UID/ID 查询坐标，不跨账号共享窗口，
不增加重试或解除上游日窗。受控换装只改插件 `.so`，配置与凭据字节未变；
换装后单次生产流式为 HTTP `200`、终态完整、正文精确 `PONG`。证据见
[0.9.86→0.9.87 台账](../change-evidence/20261105-bwg-workbuddy-intl-shared-window.md#生产换装-local-0987)。

一次未命中本地 6004 registry 的裁决**不会解除上游限制**，最多省掉对同一
`(token, model)` 的重复上游访问。CN 与 INTL 都不能以 realm-wide 持久窗口把
一个账号的结果外推到其他账号；CN 与 INTL 均保留独立账号/模型窗口。日志中的
本地窗口回放不等于新的上游调用；同一请求若在冷启动时确实逐个访问多个账号，
应依据逐账号真实拒绝与日窗核查，不能按日志行数推断。
早期上游官方 0.9.86 的 `scheduler.pick` 不消费 6004 registry，调度器可能再次
选出已知受限对。该 registry 接入调度与目录边界已由上游 `744f255` 收编进
0.9.87 正式发布（v0.8.95），现役 0.9.88 原样承载；上游 issue #76 记录该缺陷
沿革，本仓不再维护对应的本地生产修复分支。
如需保守地“6004 后不跨账号续打”，应作为独立的 AUP 策略显式切换。
priority reclaim 已由上游以 opt-in `scheduler_priority_reclaim: true` 正式实现，
本地 `workbuddy-v0.9.84-priority-reclaim.patch` 已退役；0.9.85 还在插件重注册后
自动补取 credits 快照，避免 reserve/daily-cap guardrail 静默 fail-open。当前保持
`scheduler_mode=credits`、每凭据 `account_max_concurrent=1`、
`identity_switch_on_429=false`、CN/INTL 模型 pin 与 INTL 登录区偏好。升级事务、
短窗自然流量与回滚见
[本次台账](../change-evidence/20261104-bwg-cpa-v8054-plugin-0985.md)。

**官方 0.9.86 是零补丁构建（2026-11-05 复核）**：
`outputs/build-workbuddy-0986-20261105.ps1` 只做 `git clone --branch v0.8.94` +
`gofmt`/`go vet`/`go test`/c-shared 构建，**没有 `git apply`**；上游 v0.8.94 的
`scheduler.go` 无 `schedulerModeSelected`/`Reject` 分支，`cooldown.go` 无
`channel_rejected`。⇒ `scripts/patches/` 下的 `selected-account`、
`account-failover`（11128 五分钟凭据熔断）与 `exhausted-pool-delegate`
**均未随当前 0.9.88 部署**，只作 0.9.84 及更早的重建素材；早期
`intl-shared-window` 也已退役。另注意 `selected`
已不是可用调度值：上游枚举只有 `off`/`credits`，写 `selected` 等于让插件把
每次 pick 都 defer 给宿主调度（doctor 仍强制 `credits`）。上游化评估与已提交的
issue 正文见 `outputs/upstream-drafts-20261104/README.md`（上游 `#74`/`#75`；
cockpit `#2676` 已补代码证据）。

**2026-11-03 历史状态**：CPA `v8.0.52` + WorkBuddy `0.9.84`
（人工联合 canary：隔离加载证明 v8.0.52 的 #7159 系 pluginhost 变更下 ABI
兼容，同窗配对双 antigravity aicode re-login。证据见
[本次台账](../change-evidence/20261103-bwg-cpa-v8052-antigravity-reauth.md)；
前一棒 v8.0.51 见 [2026-11-02 台账](../change-evidence/20261102-bwg-cpa-v8051.md)。
WorkBuddy 0.9.84 由上游
`v0.8.92`（workbuddy 0.9.82）叠加本仓 selected-account、account-failover、
exhausted-pool-delegate 与字符串化 11-128 冷却构成。未改缓存、准入、额度或
OAuth 策略：`account_max_concurrent=1`、`request-retry=0`、
`max-retry-credentials=3`、现有账号池、CN/INTL 顺序与会话粘性均保留，
`identity_switch_on_429=false` 仍由 doctor 强制。联合加载、宿主更新 fixture、
drain 部署、strict doctor 与受控非 OAuth 验收已通过；OAuth 只观察自然流量。
0.9.84 的唯一实质插件修复：`isChannelRiskControl` 原本用整数结构接
`"code":"11-128"`，与上游字符串 wire shape 不符，渠道拒绝未能进入本地
冷却分类；现在业务码保持整数，渠道码单独按字符串解析。0.9.84 还带入上游
0.9.82 的 auth.parse operator-field 回填，避免重启后 proxy/priority 等字段
从内存记录中丢失；当日 v8.0.50 事务证据见
[该台账](../change-evidence/20261102-bwg-cpa-v8050-plugin-0984.md)。
下方历史版本保留。
本仓不把官方 store 二进制当作与本地账号保护补丁等价的工件；只接受经
Linux 源码、`go vet`、全套测试与 C-shared 构建验证并记录 SHA-256 的工件。

**2026-10-26 更新**：宿主 CPA `v8.0.43`（amd64 digest `sha256:cfb97095…`，联合
canary 事务 00:06:52Z，插件 0.9.69 随行钉定），WorkBuddy `0.9.70-local`（上游
`v0.8.84` 的 workbuddy `0.9.70`：billing 头按账号派生稳定 `X-Machine-ID`/
`X-Session-ID`+每调用新 `X-Request-ID`，消除多账号池"零设备区分"指纹；新增
opt-in `account_max_concurrent` 每凭据在途并发闸）。本地补丁迁移为
`scripts/patches/workbuddy-v0.8.84-{selected-account,account-failover}.patch`
（仅 main.go 配置清单 hunk 上下文适配，语义与 0.9.68 版一致；隔离构建 `go vet`+
`go test ./...` ok 13.590s）。`config.yaml` 新增
`plugins.configs.workbuddy.account_max_concurrent: 1`（每凭据同时只跑一路大上下文
会话，防并行会话堆积触发模型级 6004；占位失败为 plain error 供宿主轮换下一凭据，
不冒充限流语义），doctor `==workbuddy-config==` 门禁同步钉定该键（缺失/非 1 即
FAIL）。事务、备份与验证边界见
[当日台账](../change-evidence/20261026-bwg-cpa-v8043-plugin-0970.md)。

**2026-10-25 当前状态**：CPA 已切换到官方 `v8.0.42` 固定 amd64 digest，
WorkBuddy 已更新为 `0.9.69-local`（正式 release `v0.8.83` 源码 + 既有
selected-account/account-failover 补丁）。隔离构建、注册、strict doctor、
非 OAuth 缓存/SSE 与短窗自然流量通过；CN/Intl 分别归因、Antigravity 升级后
自然验收和长期账号/质量结论仍未证明。现有账号、渠道、模型钉定、并发、重试
与冷却约束保留。版本、哈希、维护窗口及回滚见
[升级记录](../change-evidence/20261025-bwg-cpa-v8042-plugin-0969.md)。下方较早版本行保留为历史。

**2026-10-24 更新**：当前宿主 CPA `v8.0.41`（同日 canary 事务升级，见
[当日台账](../change-evidence/20261024-bwg-cpa-v8041-canary.md)），WorkBuddy `0.9.66-local`
（上游 `v0.8.80` 的 workbuddy `0.9.66`：idle 连接切断归类为连接级计费错误、
走 4 级重试阶梯而非一次性逃逸；原 selected-account/account-failover 补丁不变，
补丁面与 billing.go 零重叠）。注册断言 `version=0.9.66`、readiness、lane-hold
快照与单发实战（HTTP 200 / 1.0s）通过；构建/安装脚本与回滚备份见
[升级台账](../change-evidence/20261024-bwg-cron-hardening-and-plugin-0966.md)。
上游 release 线止于 `v0.8.80`（`v0.9`+ 的 tag 是无 release 的 CI 连续打点，
勿当发版追）。前一日 0.9.65 的记录见
[当日台账](../change-evidence/20261023-bwg-cpa-v8040-canary.md)，下方日期较早的
版本与 hash 为历史记录。

**状态**: WorkBuddy 插件实例已启用并注册。2026-10-19 会话头补丁换装后，最小请求及后续网关流量已出现成功结果；多轮关联、重放和缓存语义尚未专项验收。自 2026-10-24 起，CN 账号启用 `checkin_auto=true` 以领取签到积分；`tasks_auto`、`lifecycle_auto`、`token_keepalive` 仍显式关闭。换装涉及 CPA 重启，详见同日台账。2026-10-22 已换装到 `0.9.64-local`，换装后 doctor `DOCTOR_CONTRACT_OK`，真实 INTL 流量（`deepseek-v4.1-flash`）恢复成功。同日再叠加 **truncation guard**（`scripts/patches/workbuddy-v0.8.78-truncation-guard.patch`）：200 流无 `finish_reason`/`[DONE]` 干净 EOF 时以 `truncated_stream` 失败关闭，不再把半截答案当成功；见[同日台账](../change-evidence/20261022-bwg-workbuddy-truncation-guard.md)。
**适用主机**: bwg（CPA 容器 `cli-proxy-api`，镜像 `eceasy/cli-proxy-api:v8.0.51`，digest `sha256:15d13889e1a39a688be306dfbf2f6cf9003e99cd913b5070fa463f8ab2aa0031` 锁定；2026-11-02 canary 事务升级，见 [本次台账](../change-evidence/20261102-bwg-cpa-v8051.md)）。

## 1. 来源与固定版本

| 项 | 值 |
| --- | --- |
| 插件上游 | `github.com/mmqz/cpa-multi-plugins`（MIT） |
| 现行上游（2026-11-27 复核） | [`luode0320/cpa-workbuddy-plugin`](https://github.com/luode0320/cpa-workbuddy-plugin)（已关闭 issue 区，最新 0.21.32；变更记录在其 `workbuddy/CHANGELOG.md`）。早期记录的 `cpa-multi-plugins` 地址已 404 |
| 初始落地 release tag | `v0.8.68`（2026-10-12；以下为初始落地记录） |
| 初始插件版本 | workbuddy `0.9.58` |
| 产物 | `cpa-multi-plugins-linux-amd64.zip` |
| zip SHA-256 | `b54325f7c3426b0ca7083018e671af50f5e12b3311b42cefc2822cf573b910a5` |
| `workbuddy.so` SHA-256 | `5872d3da9d584cd25306ba3a329a8da1e898e333421b87271f84e33554a30edd` |
| 宿主版本 | CLIProxyAPI `v8.0.32`，镜像 digest `sha256:68f6e2d691f7b71aca21cfe87c77b7076cbea26c8ef490b15619b1623a7c0699` |

**历史构建（2026-10-26 换装）**：源 tag `v0.8.84`（workbuddy `0.9.70`，tarball
SHA-256 `403fa287169be84ba9a2497e449ed8f0f800efca15aa52a108049ec197834413`）+
`scripts/patches/` 之 v0.8.84 版 selected-account、account-failover 两补丁（v0.8.68
版补丁对 v0.8.84 仅 main.go 配置清单 hunk 上下文失配——上游在 stream_head_timeout
后插入了 account_max_concurrent 条目；conversation-headers/intl-system-first/
truncation-guard 均维持退役）。`workbuddy.so` SHA-256
`33f2cb46c3a44b0ba34f8848dc251c1bb3ea7d1ebcdecbc8bc043c18bcbaaea5`（隔离构建
golang:1.26-bookworm 1CPU/768M，`go vet`+`go test ./...` ok 13.590s；回滚备份
`/opt/cliproxyapi/backups/20261026T000914.859852202Z-plugin-0969-to-0970`）。
上游要点：per-account billing 机器身份（#58）与 opt-in `account_max_concurrent`
（#60，本仓设 `1`；上游口径：并行大上下文会话是模型级限流的最快路径）。
见[当日台账](../change-evidence/20261026-bwg-cpa-v8043-plugin-0970.md)。

**历史构建（2026-10-22 换装，历史行保留）**：源 tag `v0.8.78`（workbuddy `0.9.64`，tarball
SHA-256 `feb582d5ac7307b275f1162285774e531cf4b5bd9506e21d8eb212cc16fe0998`）+
`scripts/patches/` 之 selected-account、account-failover、truncation-guard 三补丁。上游 0.9.63 将 11128
触发短语清洗扩展到全部角色（user/assistant 历史、`tool_calls` arguments、reasoning
mirrors），0.9.64 仅修正注册元数据中的错误 GitHub 仓库地址。`workbuddy.so` SHA-256
`86441f5d931a6ddeecd3875efcf115f53d7cc29fb1827cbaefcd067a761f15aa`（12,019,728 字节；
同日 truncation-guard 换装前为 `8d531f30…`）。**流截断语义**：`truncated_stream: workbuddy
upstream ended without finish_reason (unexpected EOF)` 属传输生命周期族，不冷却凭据；
`finish_reason=length`/`tool_calls` 仍算上游主动结束。该守卫只修失败语义与静默成功，
不修上游答案完整性。
换装事务、补丁矩阵与验收边界见[同日台账](../change-evidence/20261022-bwg-workbuddy-0964-plugin.md)。

**上一代构建（2026-10-21 换装，历史行保留作落地记录）**：源 tag `v0.8.76`
（workbuddy `0.9.62`，tarball SHA-256
`45e177377c3dc76020b244b8e97f59efc18368c99d71f57fbe6d8400ceef1409`）+ selected-account、
account-failover 两补丁；`workbuddy.so` SHA-256
`94a1c82550fc5ef2e3ee6098847f7efdb1e9292b93152906f0bc40c716194929`。该代将 11128
分类为 request-scoped（`statusError{400}`，插件层不再轮换/冷却账号）。
见[同日台账](../change-evidence/20261021-bwg-cpa-v8037-canary-plugin-0962.md)。

**上一代构建（2026-10-19 换装，历史行保留作落地记录）**：源 tag `v0.8.72`
（workbuddy `0.9.60`，tarball SHA-256 `810c5457…e9ed`）+ `scripts/patches/` 之
selected-account、account-failover、conversation-headers 三补丁（intl-system-first
补丁已由上游 PR #42 收编退役）；`workbuddy.so` SHA-256
`3bca8a39d0e88194342c078d3ad0066727671bae11943f39ca0ebd8500a72218`。
换装事务、补丁矩阵与验收边界见[同日台账 §6](../change-evidence/20261019-bwg-cpa-v8034-canary-workbuddy-0960.md)。

该插件实现的是第三方逆向协议。官方 [Acceptable Use Policy](https://www.workbuddy.ai/document/acceptable-use-policy) 与[个人服务协议](https://www.workbuddy.ai/document/term)限制未经授权的自动化访问、逆向工程、绕过使用限制及未获许可的互操作方式，并保留限制或停用账号的权利。没有公开、可核验的“安全请求数”或“安全频率”阈值；低频、换 IP、分离设备或多账号均不能据此视为安全。插件已注册不等于 WorkBuddy 官方认可此接入方式。

## 2. 部署与当前状态

- 插件文件仍保留在 `/opt/cliproxyapi/plugins/workbuddy.so`。**2026-10-26 只读核对确认当前有 3 份凭据（1 CN、2 INTL）**；本次 admission 投影未读取、复制或改动任何凭据文件。以下换装哈希和数量属于历史记录。2026-10-19 换装后该文件为 0.9.60-local 构建（原子 rename 替换，旧 0.9.58p 备份在 `/opt/cliproxyapi/backups/20261019T130612…-plugin-0958p-to-0960`）；同日晚终态为 `3bca8a39…`（再叠加 `scripts/patches/workbuddy-v0.8.72-conversation-headers.patch`，备份 `20261019T133954…`）；2026-10-21 换装后为 0.9.62-local（`94a1c825…`，旧 0.9.60 备份在 `20261021T131547…-plugin-0960-to-0962`）；**2026-10-22 换装后为 0.9.64-local（`8d531f30…`，原子 rename，旧 0.9.62 备份在 `/opt/cliproxyapi/backups/20261022T123315.481884659Z-plugin-0962-to-0964`）**。同日起上游 INTL 曾出现与本仓工件无关的 11128 `request illegal` 波（v8.0.33/v8.0.34、0.9.58p/0.9.60 跨矩阵同败），**同日已修复收口**：修复=补齐三个会话关联头（`X-Conversation-ID/-Request-ID/-Message-ID`）；Global 的作者 A/B 与本仓 Intl 补丁后成功支持该修复，但未证明网关仅作存在性校验或无需跨轮连续性，详见同日台账 §6；**2026-10-21 起会话头由上游 realm 无条件填充（0.9.61+），本地补丁退役**。再遇 11128 时先取 displayMsg 全文分辨子条件（system-first 文案 / #31 WAF 签名句 / 会话头通道校验 / 其它），转储在容器 `/root/.cli-proxy-api/logs/` 且随容器重建丢失。
- 当前配置为 `plugins.enabled: true`、`plugins.configs.workbuddy.enabled: true`。CN 每日签到已启用；成长中心任务循环、积分耗尽后的自动账号状态变更、定时 token 刷新仍关闭。当前策略和备份入口见 [2026-10-24 变更记录](../change-evidence/20261024-bwg-workbuddy-cn-catalog-and-checkin.md)。
- 2026-10-18 恢复时 `config.yaml` 权限 `0600`，SHA-256 `a2c7eb2e03872add97f70798aba748f57af688b6b9f18cfc57d598772a5e3`；该历史哈希不代表后续升级后的当前配置。恢复前快照为 `/opt/cliproxyapi/config.manual-snapshot-20261018T145110Z-pre-workbuddy-reenable.yaml`，权限 `0600`，SHA-256 `a8e731b68fd43641b0e1e98178ed302261eb85ad5942d0623e849e80d5dfcf1c`。快照是整份旧配置，见 §6 后再用于恢复。
- 2026-10-18 管理页读回“生效中 / 已注册”、有效插件 `1/1` 及 `0.9.58` 加载日志属于历史证据。2026-10-19 最终换装记录为 13:39:54Z 事务成功、注册 `version=0.9.60`；同日台账 §6 保存了产物哈希与回滚备份。2026-10-21 换装记录为 13:15:52Z 事务成功、注册 `version=0.9.62`（`go test` 全套 ok 8.484s）。2026-10-22 换装记录为 12:33:15Z 事务成功（drain 排空锁 + lane hold 差分）、注册 `version=0.9.64`（隔离构建 `go test ./...` ok 8.548s），换装后 readiness `HEALTH_OK`、strict doctor `DOCTOR_CONTRACT_OK`；同日 13:30:38Z 再换装 truncation-guard 构建（`86441f5d…`，`go test` ok 8.536s），备份 `20261022T133038.434808589Z-plugin-0964-to-0964trunc`，见[截断守卫台账](../change-evidence/20261022-bwg-workbuddy-truncation-guard.md)。
- 插件的历史关闭路径有 no-op shutdown，CPA loader 的逻辑卸载不代表 Go scheduler goroutine 已退出。2026-10-19 已经发生换装重启；旧进程未重启的限制不再适用于该次换装，但仍没有对自动任务生命周期作专项运行时验收。
- 详细操作、管理页证据、备份及真值分层见[恢复记录](../change-evidence/20261018-bwg-workbuddy-risk-controls.md)。

### 2.1 CN（国内版）+ INTL 双 realm 共挂

2026-10-20 评估定案：插件原生支持同一实例共挂 CN 与 INTL 凭据，无需代码改动。`login_region`（枚举 `cn`/`intl`）只决定**新登录**进哪个 realm（`cn`=copilot.tencent.com，`intl`=codebuddy.ai IDE 入口；Global 走面板凭据导入），每次登录使用独立 cookie jar，已有凭据不受影响；凭据文件按 realm 限定命名（`workbuddy-intl-<uid>.json` 与 CN/Global 文件不冲突），每份凭据自带 `Domain` 字段，payload 注入门、会话头补丁与 billing 全部按单账号域分派（CN 路径恒定逐字节不动）。

加入 CN 凭据属真实远端写入（config.yaml 变更 + 新凭据落盘），按 change-evidence 流程执行；仅限用户本人完成浏览器 OAuth（腾讯实名体系），agent 不代登录、不代注册。CN 出口为 bwg 美国 IP 访问 copilot.tencent.com，与国内版典型用户地理画像差异明显；CN 侧是否按 IP 地理聚合风控（对照 `14003`）零实测证据，加入前由用户自决。流程：

1. 管理页把 `login_region` 切到 `cn` **之后**再发起 CN 登录——这是 token 血统正确性要求，不只操作卫生：上游 issue #36 实证 intl 态下登录的凭据带 IDE 平台血统、走错头族（0.9.58 起登录平台持久化到 auth 文件已修，但血统在登录时铸定，事后不可迁移）。完成后立即把 `login_region` 翻回 `intl`。该值粘性且只影响新登录（存量凭据的请求路由恒按各自 auth 文件的域分派），残留 `cn` 会让后续新登录意外进 CN realm。
2. 插件候选目录收窄（luode 割接后为 oauth-excluded-models 双通道；此前的
   `models_cn`/`models_intl` pin 已随 mmqz 单插件退役）：CN 收窄到声明
   pin 集（2026-12-05 起：`deepseek-v4.1-flash`、`glm-5.3-flash`、
   `glm-5.4`、付费 `hy4flash`、`minimax-m4`、`mimo-v2.6-pro`）；INTL 声明 pin 为
   `deepseek-v4.1-flash-sg`（关闭暗置）。
   它们用于收窄候选目录，不能把相同的
   `deepseek-v4.1-flash` 变成 realm-aware 账号选择器。

   **排除表由清单管理（2026-11-25 起）**：插件注册的是上游加载时的整个
   动态目录，所以「收窄」只是一份排除表。两个通道的排除名单记在
   `cpa_provider_routes.json` 的 `plugin_exclusions`，`-Apply` 只追加缺失项
   （主机上单独记录的退役不会被投影抹掉），`cpa_policy.py` 把缺项判为漂移。
   上游日后新增的模型不在这份名单里，会先以 doctor
   `MODEL_IDS_UNKNOWN` → `client-model-catalog-contract=FAIL` 暴露，此时它
   不在任何 admission 车道内；处置二选一：把名字记入 `plugin_exclusions`，
   或经用户裁决声明为 pin。处置后都走 `-Apply`。
   首例 `glm-5.4`（2026-11-25 出现在 CN 目录，`owned_by=workbuddy-provider`）
   按用户 2026-11-26 指令**开放为第二个 pin**：与 `deepseek-v4.1-flash` 共用
   `workbuddy-oauth` 车道、并发/RPM 预算与凭据池；上下文按清单同族 GLM 的
   1,000,000 声明（插件不发布规格，WorkBuddy 侧数值未核实），桌面端压缩阈值
   320000。它同样在 `workbuddy_developer_role_override` 里——拒收 `developer`
   角色的是 WorkBuddy 网关（11128），与模型无关。

   次例：`minimax-m4`（2026-12-04 用户指令）与 `mimo-v2.6-pro`（2026-12-05
   用户指令）同法裸 pin 开放——两者原先都在 2026-11-25 快照的排除名单里，
   开名即同时离开排除表；均未加别名、未加上下文钉（上游未公布窗口），也
   不在 `workbuddy_developer_role_override` 表内（与 `hy4flash` 同形）。
   见[台账](../change-evidence/20261205-bwg-wb-cn-mimo-v2.6-pro-open.md)。
3. CPA admission 的客户端/状态分流如下（2026-11-17 第二批用户指令后）：

   | 请求名 | Admission lane | 持久状态 | 现状 |
   | --- | --- | --- | --- |
   | CN 裸名 `deepseek-v4.1-flash` | `workbuddy-oauth` | `workbuddy-risk.json` | 在役 |
   | INTL `deepseek-v4.1-flash-intl`（`fork=true`，上游为 `deepseek-v4.1-flash-sg`） | `workbuddy-intl-oauth` | `workbuddy-intl-risk.json` | **关闭暗置** |
   | INTL `deepseek-v4.1-flash-sg` | `workbuddy-intl-oauth` | `workbuddy-intl-risk.json` | **关闭暗置** |

   **关闭暗置（2026-11-17 用户指令）**：sg/intl 两名的声明与 admission lane
   原样保留（lane、状态文件、预言机全部不动），`workbuddy-ai-provider` 插件
   在 config.yaml 禁用（doctor `workbuddy-intl-plugin` 门钉 disabled）——
   不可见不可用；**重启用 = 翻回
   `plugins.configs.workbuddy-ai-provider.enabled: true`**（config reload 即
   回归）。`hy4flash-free`（x0.00 免费档，曾以过渡别名 `hy4free` 服役）
   则为**退役删除**：pin/settings/zero_cost/目录全撤 + 排除表墓碑，doctor
   目录门 fail-closed 拦截复现。2026-11-28（用户指令）该名曾在 CN lane 以
   裸 pin 重新开放，同日改挂付费兄弟 `hy4flash`（x0.03，早于 11-30 促销
   到期），免费 id 回归排除表墓碑；INTL 侧退役不变。
   `6008` 按请求的 admission lane
   记录冷却，不新建持久账号 hold。`sg` 只在模型级信号（例如 6004）下独立冷却；
   它与 INTL alias 共用 INTL lane。CN 裸名免受 INTL lane 冷却，是 lane 拆分的作用，
   不代表按凭据 realm 绑定调度。
4. **分 lane 不等于分凭据。** WorkBuddy 的 `credits` scheduler 仍能在配置的 auth
   pool 中回退；上面的 alias 与状态文件只隔离客户端入口和 admission breaker，
   不强制 INTL 请求只选 INTL 凭据，也不证明 realm、额度或风控域独立。不得据此
   自动换账号、跨 realm 续打、清 cooldown 或推断账号健康。若将来需要严格
   per-auth realm 绑定，必须单独实现并通过 scheduler 行为验收。
5. 当日按独立受控变更验收：配置前后快照、`/v1/models` 读回、两条 lane 的
   `/healthz` 与状态文件归属、CN 裸名和 INTL alias/`sg` 的单发受控
   验收分别留痕。单发通过只证明当次路由与响应，不证明长期 QoS、账号资格或
   provider 的全局限流隔离。单发必须同时断言 served model（SSE chunk 的
   `model` 字段或日志 `upstream served model`）与实际绑定的凭据文件：上游可
   静默用低配档替换请求档（2026-11-17 实证 `hy4flash-free`→`hy4`、
   `hy4-flash-free`），替换响应 HTTP 照常 200、仅一行 `usage_helpers.go`
   warn——按替换响应验收通过属假阳性。

Strict doctor 不把登录窗口中的 `cn` 当作立即失败，但会显式输出
`workbuddy-login_region=cn expected=intl warning=sticky_cn_new_logins_only`；
`intl` 才是常态。未知值只显示 `unknown`，不回显原始配置内容。看到 CN 残留时，
先确认没有正在进行的 CN 登录，再在 Cockpit 管理面切回 `intl`；不要在代理层或
凭据文件中伪造 realm，也不要通过重登来“清理”这个字段。

2026-11-17 luode0320 插件切换后 `login_region` 键随 mmqz 插件一并退役
（realm 由双插件天然分离），原受控 CLI `cpa_workbuddy_login_region.ps1`
已删除。若 doctor 报 `login_region` 相关键漂移，说明 config 停留在切换前
形状，按切换事务的备份恢复或重放迁移，而不是手工补键。

（历史）原受控 CLI 默认只读、`-Apply` 才写入：取得维护锁与 admission
`requests.lock` 45 秒排空后备份 `config.yaml`，同一 inode 只替换
`plugins.configs.workbuddy.login_region` 一个字段并验证 YAML 差异仅该路径；
脚本不重启 CPA，watcher 热加载后 strict doctor 显示
`workbuddy-login_region=intl state=ok`。回滚时恢复输出中的
备份文件并按现有 guarded restart 契约处理。

风控边界（2026-10-20 已核实，勿重复评估；**下列 failover 行为属补丁构建，
0.9.85 零补丁后已不存在，见文首**）：自动 failover 仅对 `11128` 通道级信号冷却并切换（`isChannelRiskControl` 只认 11128），`11140`/403 账号级信号不触发自动换号；`11115` 为官方定义的输入过长，也不应通过换号重试，与 §4 处置表一致；冷却键按 authID+model，双 realm 冷却互不污染。外部取证（2026-10-20）：官方[错误码文档](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Error-Code)未列 `11140`/`11128`，也无任何地域/IP 限制码；`6003`/`6004` 官方口径"专业版也可能出现"，`14003` 官方归模型侧（社区按出口 IP 聚合画像属非官方观测）；插件上游 issue 区 CN realm 在役使用（#29/#30/#36）未见 CN 封号潮报告，CN 已知缺陷（#30 `<thought>` 泄漏、#36 login_region 流式路径/血统错配）均已修于在役 0.9.60 之前。CN 侧风控强度（`6003`/`6004`/`11140` 在 CN 的实测阈值）仍无直接量化证据，出现时按 §4 表处置并记录，不预建 CN 专属工程。2026-10-21 起插件上游 0.9.62 将 11128 分类为 request-scoped（`statusError{400}`）：上游网关拒绝不再触发插件层账号轮换/冷却（此前裸错误曾致 v8 宿主轮遍全池并冷却全部 CN 账号、后续 503 auth_unavailable）；本仓 account-failover 补丁的 11128→5 分钟凭据级熔断分支保留作本地保险丝（只短冷却、不轮换），两层语义兼容。

## 3. API 与模型目录边界

- 2026-10-18 的 WorkBuddy Intl OAuth 插件目录观测中没有 `step-5-preview`。WorkBuddy Desktop 界面显示该名称，不能证明插件 OAuth API 或其他 API 接受该模型；也没有证据足以断言它“只能由 Desktop 调用”。
- 用户已确认当前没有可用的阶跃星辰独立 API，因此本 runbook 不把 StepFun API 列为回退路线。
- 国内 [WorkBuddy Open API 文档](https://open.workbuddy.cn/en/docs/openapi)描述的是注册应用和用户授权的接口；其云任务接口没有公开模型选择字段，也不能证明该 API 适用于 `workbuddy.ai` 国际版账号。
- `step-5-preview` 不得写入 `models_intl`、不得猜测模型别名或通过逆向插件试探。若未来官方文档明确提供当前账号可用的接口，再单独评估其适用范围、授权和限流规则。
- **面板 PUT 整段替换插件配置——pin 丢失的真根因（2026-10-24 深夜二次定案，
  推翻同日早间"pin 非 sticky/裸 reconfigure"初判）**：CPA 管理面
  `PUT /v8/management/config/plugins/configs/<id>` 是**整段替换**
  （`internal/api/handlers/management/plugins.go` 的 `PutPluginConfig` 直接
  `Configs[id] = updated`；`PATCH` 才是浅合并），而 config 变更 differ
  （`internal/watcher/diff/config_diff.go` 的 `BuildConfigChangeDetails`）
  **完全不覆盖 plugins.* 段**。面板以未渲染全部字段的表单发 PUT 时，
  `models_cn/models_intl` 会被**静默删除**且变更日志不可见；config reload
  后插件以新段重注册、按设计解 pin，下一次 `/v1/models` 触发 realm 全量
  discovery（实测 32 模型快照、29 个未批准 ID 晋升进客户端目录），doctor
  `MODEL_IDS_UNKNOWN` fail-closed 变红。插件与宿主各层均为按设计行为：
  admission lane 模型名单（仅 `deepseek-v4.1-flash`）全程挡住实际调用，
  fail-closed 分层无缺口。恢复 = 把两个键写回配置（面板完整表单重存、或对
  同一端点用 `PATCH` 合并 `models_cn`/`models_intl`、或直接改 config.yaml，
均随 reload/restart 生效）；**不要做 sticky 补丁**——那会对抗合法的解 pin
编辑。预防：面板保存插件配置后跑一次 strict doctor——`==workbuddy-config==`
门禁（2026-10-24 起）直接核对 `models_cn`/`models_intl` pin 存在性与四个
auto 开关的策略值（`checkin_auto=true`、`tasks_auto`/`lifecycle_auto`/
`token_keepalive=false`；键缺失即 FAIL，因上游四开关缺省均为 `true`，静默
翻回默认等于重开任务循环；2026-10-26 起并核对 `account_max_concurrent=1`，
缺省 0=并发闸关闭同样按漂移 FAIL），`==client-model-catalog==` 的
`MODEL_IDS_UNKNOWN` 仍作目录外溢的第二层兜底。源码锚与时间线见
[当日台账](../change-evidence/20261024-bwg-cpa-v8041-canary.md)的根因修正节。

## 4. 风控与事件处置

> **2026-11-27 复核**：11128 是内容指纹判定（上游扫描 system 与 assistant），本车道的
> 身份句清洗有实际作用；`11140` / `12153` 是账号级失效，按摘号处理；0.21.31 起硬禁用线
> 默认 20、保活线默认 50。证据与处置见
> [封号 runbook「2026-11-27 复核」](cpa-ban-throttle-incident-response.md)；
> 本车道 48h 流量画像见[上游台账六续](cpa-observed-baselines-and-upstream-log.md)。

**2026-10-26 调度检查补强**：保留 WorkBuddy 粘性选择与故障回退、OpenCode
双宿兜底；不调整渠道优先级、凭据数量、并发或重试预算。doctor 的
`==workbuddy-config==` 现在要求 `scheduler_mode: credits`，字段缺失、`off`
或其他值均报告漂移，避免面板 PUT 丢键后静默退回宿主调度。`selected`
是不同策略，若用户明确切换，须同步复核该检查。此检查只报告配置漂移，
不自动修复配置或阻断已运行的数据面。

`credits` 不按积分余额最大值排序，而是粘住当前合格账号，再选其他合格候选。
宿主 `request-retry=0` 禁止额外轮次，`max-retry-credentials=1` 将单个客户端
请求的上游凭据触达限制为一份。它不是客户端重试，也不保证上游配额隔离；
`account_max_concurrent=1`、
入口 lane 与会话粘性仍限制并发和请求扩散。6004 的模型级 reset 由插件内存表
负责；CN、INTL、Global 均按独立账号/模型（0.9.85 的 realm 共享补丁已退役），
普通失败冷却与 admission 的入口冷却是不同状态；配置热重载保留插件
进程内状态，进程重启会丢失这些内存表，不为验收而重启或清冷却。
OpenCode 兜底成功只证明最终请求成功，不证明三个 WorkBuddy 凭据健康；
判断其压力应结合现有分支日志中的上游错误，不能仅按 admission 的最终 200。

**2026-10-25 现行覆盖**：BWG 已将 `scheduler_mode` 由 selected 改回 credits
（事务回执与行为验证见[本次记录](../change-evidence/20261025-bwg-workbuddy-credits-failover.md)）。
动机：2026-10-25 三凭据在同日内先后吃到上游 6004 模型级限流（约 24h 窗），selected 模式把全部
deepseek 流量钉在单一账号、叠加客户端重试风暴加速触顶，且人工换号只是把同样压力搬到下一个账号。
credits 语义（0.9.66 源码核实）：粘性选择+故障回退（`active_auth.go:58-78`）、跳过 6004 park 的
(账号,模型)对（`scheduler.go:76`，issue #35）、park 按上游声明重置时间自然到期自动回归。自动回退
仍**不是**账号保护：没有任何本地阈值能防止 6004，credits 只提供优雅降级与到期自愈；上游容量窗、
`max_inflight=1` 与调用端 `request_max_retries=0` 等减压边界不变。

**2026-10-20 历史覆盖（已被 10-25 覆盖取代）**：BWG 曾将 `scheduler_mode` 由 credits 改为 selected，
动机是 11128 信号性质未明时防止自动选择其他账号扩散风险。selected 固定面板选择，在所选
账号缺失、禁用、额度耗尽或冷却时拒绝自动回退。下文 selected 描述仅为历史策略。
隔离模式测试与部署边界见[本次记录](../change-evidence/20261020-workbuddy-selected-risk-control.md)。

`11128` 不能单凭数值认定为可安全换账号的通道错误。**当前生产 0.9.88 构建
中本地 account-failover 熔断仍不存在**：上游把 11128 归为
request-scoped 400，插件层既不冷却凭据也不轮换，宿主不再因该码遍历账号池；
需要"五分钟凭据级熔断"时必须先重新打补丁并重建，不能假设它仍在。现行
credits 模式允许选择其他符合条件的凭据，历史 selected 模式则在所选账号
不可用时拒绝自动回退（该模式同样只存在于补丁构建）。§2.1 所述仅认 11128
指补丁的触发范围，不是官方错误分类或安全保证。
出现未知 11128 时按下表停止当前任务，不由调用端重试或跨 realm 续打；已知
system-first / 会话头格式问题应先修正协议。selected 的拒绝行为由插件与宿主
Reject ABI 共同实现，不能仅凭 admission 或 `request-retry=0` 推导；干净启动
无所选账号时仍会初始化候选，不承诺跨重启持久绑定。

CN 插件保留 `checkin_auto`，其他后台动作按 doctor 的开关契约检查。宿主的
`routing.retry.max-retry-credentials: 1` 约束宿主调度。`workbuddy-provider`
0.21.29 的来源仓库是 `luode0320/cpa-workbuddy-plugin`。上游代码在省略
`retry_on_4xx` 时默认 10 次重试（最多 11 次尝试），流式执行器会将同一预算用于
账号级 4xx、429、非队列满载的 5xx，以及满足可重放和候选账号条件的正文输出前
断流重试。上游有些注释仍称 5xx 只走跨请求冷却，但实际路径通过
`shouldRotateOnStatus` 对 500–599 执行同请求切号；429 同时进入跨请求冷却。

守卫投影为活跃 CN 插件写入整数
`plugins.configs.workbuddy-provider.retry_on_4xx: 0`，关闭上述同请求执行器重试，
doctor 拦截缺失或非零值。投影后以 doctor 和插件重载回执确认生效。后续独立请求
仍由 `credits` 选择合格凭据。调用端应收紧请求与流式自动重试，保留上游错误、
冷却和账号状态。

| 信号 | 处置 |
| --- | --- |
| `403 request illegal`、`11140`、官方客户端也提示账号受限 | 暂停当前调用任务并关闭调用端重试；保持凭据，不换账号、IP、设备或 token，不刷新 OAuth、不清冷却、不再用探针确认。保存时间、客户端/插件版本、模型、request ID 与脱敏错误，按官方支持渠道反馈。没有官方恢复信号前不要自动续打。 |
| `429`、`6003`、`6004` 或服务端返回冷却时间 | 停止调用端自动重试并保留 `Retry-After` / reset 信息；单请求只用一份凭据，不调用 cooldown-clear，不把同一请求换号续打。CN/INTL admission lane 分离不约束 WorkBuddy scheduler 的 auth 候选，不能把 lane 名当作“不得跨 realm 续打”的凭据保证。此逆向 OAuth 插件没有可验证的通用安全等待值，不能套用其他 API 的退避数字。2026-10-21 晚实测（CPA v8.0.35）：6004 生产 wrapper 形状=HTTP 500+`server_error`/`internal_server_error` 信封（message 尾段内嵌转义的上游 JSON，raw 正文自带 reset 时间戳），admission 归冷却阶梯自恢复、无 hold，与官方频率限制自恢复语义一致，勿当缺陷或回归。 |
| `6008 Credits exhausted` | 关闭调用端自动重试，保留上游错误和 `Retry-After`。admission 将它作为可恢复时间窗，冷却请求对应的 CN 或 INTL lane；它不会再新增 `account_credits_exhausted` 持久 hold。INTL lane 曾有的零成本例外（`hy4free`/`hy4flash-free`）已随 2026-11-17 该模型退役而摘除，lane 现关闭暗置不产生流量；CN lane 曾在 2026-11-28 白天短暂声明 `zero_cost_models: [hy4flash-free]`，同日改挂付费 `hy4flash` 后摘除——现全 lane 计费门控生效。lane 隔离不定位具体 auth，也不证明其它 realm 凭据额度健康；不得换号、清状态或主动制造 6008 验证。 |
| `14003` "模型繁忙"（官方归模型侧；2026-10-20 增补，同日策略更新） | 先分流：双账号同现且面板额度未耗尽支持模型/通道侧故障的判断，但不能单独排除共享出口或账号风控；单账号独现也不足以确认账号受限，须结合完整错误及官方账号状态。停止调用端连点重试（实测 Codex 客户端 5 连发会加深突发画像）。自 2026-10-20 起 admission 对模型侧 14003 **不再置 operator-review hold**：无 `Retry-After` 的 429 只落冷却阶梯首档（当前首档 60 秒，阶梯 60/120/240/480/900 秒；可信上游期限可延长窗口），窗后允许后续请求但不保证上游恢复；账号型信号（`rate_limit_error`/6003/6004/11140/认证类）仍照旧持锁。人工干预仅在整个阶梯走完仍失败时按 [cpa-gateway 人工恢复](cpa-gateway.md#oauth-持久化风险状态的人工恢复) 评估。实测窗口 2026-10-20 为 ~31 分钟自愈（[台账 §6](../change-evidence/20261020-bwg-cpa-v8035-canary.md)）；社区"按出口 IP 聚合"属非官方观测，不将换网络试探作为常规恢复动作。**2026-10-21 缺陷收口**：部署后首波 14003 经 CPA 包装信封（wrapper `type=rate_limit_error`）误置 durable hold——wrapper 标签击败 header 层阶梯改动（生产形状未被原钉住测试覆盖）；已修复并部署（[台账](../change-evidence/20261021-bwg-workbuddy-14003-wrapper-fix.md)，pin `19d64361`）：分类按 wrapper message 内嵌上游 code，wrapper-14003 归阶梯自恢复，裸 rate_limit_error/内嵌 6003/6004 仍持锁。 |
| `11115 INPUT TOO LONG` | 按官方错误码说明缩短输入或压缩上下文，在本地检查请求大小；该码本身不是账号受限证据，不换号重发超长请求。 |
| `11128`、超时或普通 5xx | 不循环重发原请求。保留一次脱敏错误上下文并停止自动化；若是请求格式错误，在本地修正后再按官方支持路径评估，不通过反复探测来确认账号状态。**2026-11-17 夜波根因（终态）=wb 上游开始拒绝 OpenAI `developer` 角色**：上游 11128 `Illegal API invocation from an unapproved channel`（HTTP 400）→ CPA 包装 500。判别实验钉死：`role=developer` 同内容必 11128、`role=system` 同内容 200（00:29+08 实测）；Codex Desktop 0.169.0-alpha 把桌面系统提示词作为 developer 角色输入项携带（17.7KB ITEM0），responses→chat 翻译原样透传，故仅 codex 流量中招（凭据、端点、流式、客户端头均被控制探针排除；首夜"按账户标记/客户端指纹"两个中间假设均被证伪）。**修复=`requests.payload.override` 的 `messages.#(role=="developer")#.role: system`**（与 zhipu 1214 修复 f2cad18 同模板，manifest `workbuddy_developer_role_override` 双侧派生，c00ee8e）；诊断期间注意 stream:true 的 curl 状态码不可信（错误在流内、HTTP 仍 200），判流内失败必须对日志或读流体。已知插件日志卫生缺陷：channel-level 行会把 bearer JWT 当 `auth=` 打进日志，向上游反馈时应一并报告。 |
| 输出质量变化（“降智”） | 不把单次回答或模型自动路由结果定性为账号处罚。记录实际模型/Auto 状态、套餐或积分、上下文长度、时间与 request ID；只在官方产品提供的固定模型/设置下做少量同任务对照，避免反复试探。没有受控对照或官方状态说明时标记为“原因未证实”。 |

官方[错误码说明](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Error-Code)将 `6003/6004` 列为频率限制信号，但没有公开可通用于该插件的请求阈值。社区 [issue #2152](https://github.com/yetone/magpie/issues/2152) 报告过 `403/11140` 与账号受限；这是单个用户报告，变量未经控制，不能推断封禁阈值、触发原因或安全 IP/请求节奏。

**403 分层（2026-10-31 增补）**：响应体是 HTML/纯文本的边缘拒绝
（Cloudflare `Access denied` 之类，非 JSON）只说明链路被挡，不构成账号证据：
admission 按瞬时信号走冷却阶梯、不再落持久人工锁；只有 JSON `11140`、
`permission_error` 或认证类 403 才进入上表的人工复核流程。人工锁出现时先读
`lane_hold_latched lane=… reason=… source=…` 定位来源，再按
[CPA 故障归因 runbook](cpa-failure-triage.md) 的释放流程处理。

**6004 在 admission 侧的窗口（2026-11-17 更新）**：6004 按上游给出的模型级
信号进入模型冷却，`WORKBUDDY_6004_MAX_COOLDOWN_SECONDS = 300` 将本地预测窗口
封顶在 5 分钟；有可信的更长上游 `Retry-After` 时仍尊重上游期限。现行
`pooled_aliases` 不再包含 WorkBuddy 裸名，OpenCode 只通过
`deepseek-v4.1-flash-oc` 单宿别名访问。CN 裸名与 INTL fork alias 分属两个
admission lane；INTL 的 `deepseek-v4.1-flash-sg` 仍是可单独观察和冷却的第二模型桶。
此模型级状态属于 admission，不改插件的 auth 选择，也不解除 provider 限制。
单请求只用一份凭据（`request-retry=0`、`max-retry-credentials=1`），不再跨号回退。

与[事故响应 runbook](cpa-ban-throttle-incident-response.md) 的词汇对应（2026-10-19 增补）：本页 `6003/6004`（官方频率限制）、`11128/11140`（需结合完整错误判断的 request illegal 信号）、`11115`（官方 INPUT TOO LONG）对应其增补词汇表 workbuddy 各行；社区观测另录 `14003`（按出口 IP 聚合的限流定量画像）、`11158`（intl 免费号模型级墙）、`11134/11102`（模型级故障/下线）、`14018`（credits）；另有 HTTP 200 空内容完成形态（额度到量的降智式表现，上游 [#6526](https://github.com/router-for-me/CLIProxyAPI/issues/6526)，2026-10-21 增补）——先查面板 credits/额度再归因，勿当健康绿灯。处置入口仍是本页 §4 表 + 事故 runbook 分级；账号级 vs 通道级的判别法（官方桌面同账号 A/B 单发）以事故 runbook 行为准。

**延迟与“吐字缓慢”的读法（2026-10-22 增补）**：`/v1/responses` 的 access log 总时长是**整段生成**耗时，不是首字延迟；`/v1/models` 是本地 0 秒目录读取，`/v1/responses` 常见 3–10 秒是上游生成时间，不能据此判定“吐字缓慢”。判断链路延迟要看 `stream-bootstrap-buffering=false` / `stream-bootstrap-timeout=0`、Nginx `proxy_buffering off` 与真实 SSE 首字；本机非 OAuth lane 的 `cache-canary` 与流式探针是唯一可复现的对照。不要为了压低时长改并发、轮换账号或放宽流式缓冲——那些会改变风控画像。单次长尾（p99 数十秒）在共享上游容量窗内属正常，按 §4 容量/`429` 处置，不做客户端连点重试。

## 5. 历史观测（仅作故障背景）

- 过去 OAuth 管理流程曾成功创建 WorkBuddy Intl 凭据，API 目录观测过 26 个模型；账号实际权益有限，因此当时将 `models_intl` 钉为 `deepseek-v4.1-flash`。该历史目录和单次成功调用不证明当前权益、账号状态或调用安全。
- 一次 user-first 请求得到 `11128`，随后出现凭据冷却；这只说明该次错误可影响后续调用，不代表可用的固定重试时长。
- 历史配置含 `scheduler_mode: credits`，本次保留该值；其具体账号选择和切换行为未独立复核，因此不把它描述成防封控制。
- 现行配置仅开启 CN 自动签到以领取签到积分；任务循环、生命周期和 token keepalive 自动动作关闭。不要依赖 token 保活或任务循环去维持账号。
- 上一轮逻辑卸载不能证明旧 scheduler goroutine 已退出；当前管理器已重新注册，CPA 未重启。若以后需要进程级清除，应单独评估重启对其他 provider 的影响，不能把普通风控处置自动升级为重启。

## 6. 配置恢复与回滚

WorkBuddy 当前应保持注册；不要把禁用实例作为常规风控措施。恢复前快照 `config.manual-snapshot-20261018T145110Z-pre-workbuddy-reenable.yaml` 是整份配置，并且记录的是 WorkBuddy 关闭、自动任务键未显式关闭的旧状态。直接覆盖当前配置会关闭 WorkBuddy 并可能撤销其他配置变更。仅在当前配置损坏时先比较快照与现状，备份之后的变化，再做语义级最小恢复；Git 回滚不能替代远端恢复。

## 7. 上游更新

### 保留全部账号与渠道时的运行约束

- 当前 credits 允许合格凭据回退；同名 CN/INTL 模型目录允许跨 realm 候选，
  不能宣称账号隔离或将回退当成防限流措施。遇账号风险或未知拒绝信号时停止
  当前任务，不由调用端连点重试、不清冷却或人工换号续打。
- OpenCode 的 DeepSeek 兜底槽位历史：2026-11-04 起固定 `priority: -1`
  （wb 主 oc 备）；2026-11-11 oc Go 订阅失效且用户决定暂不续订，slot-2
  整腿连同 `deepseek-v4.1-flash-oc` 单宿别名一并退役（routes manifest 删
  slot 2，apply 对账重建即清 live 段）。动因：wb 全候选耗尽时宿主兜底打到
  死 oc 腿回 JSON 403 `permission_error`，admission 按认证类分层落持久锁，
  把配额窗故障放大成整车道人工停摆。**2026-11-14 订阅续订后按用户指令
  重新收录并收窄：slot 2 只开放 `deepseek-v4.1-flash-oc` 单宿别名，裸名
  `deepseek-v4.1-flash` 不回 oc 槽、仍属 workbuddy 插件车道独占**；
  2026-11-20 上午 GLM 族（`glm-5.3-oc` / `glm-5.3-flash-oc`）按用户指令
  增补，**同日用户退订 OpenCode Go，slot 2 连同三个 oc 别名最终退役**：
  manifest 删 slot 2、`opencode.ai` 入 `retired_hosts`（20540ac 教训：不
  入册则 apply 以 POLICY_FAILED 孤儿 provider 回滚）、三个别名留
  `oauth_exclusions` 墓碑；deepseek 车道回到 wb 单腿，wb 全候选耗尽时按
  容量类阶梯窗自探自愈，无认证类持久锁（doctor `deepseek-route-order`
  期望 `removed`，终行 `WORKBUDDY_ONLY`）。
  providers.env 的 BASE_URL_2/API_KEY_2 映射历次退役期间均保留未动，
  续订沿用原 key。WorkBuddy 插件凭据保持默认 `priority=0`；priority 变更
  热加载不生效，须重启容器。
  wb 层内的 CN/INTL 候选自 2026-11-02 晚起是 priority-reclaim 每请求取
  文件名序最前 live 的软顺序（见 runbook 顶部），已有会话亲和可以暂时
  保持原 provider。
- `request-retry=0` 只禁止额外轮次；`max-retry-credentials=1` 让单个请求只触达
  一份合格凭据，因此深度双宿请求不会遍历整池，也不会扇出到 OpenCode。
  `credits` 仍负责后续请求的粘性选择，不能因凭据数增加便提高并发。多个
  API key 可能共享组织/项目额度。
- 限流同时核对上游错误、HTTP/SSE 信封、可信 reset 与调用方重试；并发上限
  不是 RPM/TPM 预算。未知供应商额度不设置猜测的安全阈值。
- 明文 HTTP 渠道在用户要求保留时如实提示传输风险；2026-10-31 只读
  TCP/TLS 探针确认 `35.213.82.91:443` 主动拒绝、`8003` 仍开放，未发现可
  替换的 HTTPS 端点。保持该渠道为已接受传输风险，不自动改 URL、放宽证书
  校验、轮换 key 或关闭渠道。
- 本地风险锁与官方账号状态分开：`unverified_request` 表示结果未确认，复核
  admission 停启与请求时间线后才按既有人工恢复流程处理，不自动清锁。
- 质量观测固定模型、reasoning 设置、上下文与输出预算；served model 名称
  差异只作线索，不改名消警，不以周期性 OAuth 生成探针证明账号安全。
- 2026-11-01 复核确认 `codex_local_access` 与 `fq_sciman_top` 均使用
  `request_max_retries=0`；现役 provider 使用 `stream_max_retries=2`，对照
  provider 保持 0。请求级失败不重放，已开始 SSE 的传输截断允许一次有界重连。
  隔离 A/B（Codex CLI 0.166.0）确认 0 只发 1 次并显示解码错误，2 自动重连一次
  后完成。仅证明磁盘配置与隔离客户端行为，下一会话加载效果待验证。
  Cockpit 管理目录中的退役模型
  仍须通过其 UI 获取上游模型后同步，禁止外部覆盖生成目录。

未来如评估插件更新，先核对官方服务条款、插件 release / asset digest、宿主 ABI 与插件源码实现，再执行独立受控变更；禁止未核哈希覆盖 `.so`。常规风险控制不包含自动下载或更新插件。

启用原生插件时，后台 CPA 镜像更新遇到新候选返回 `77 / deferred / PLUGIN_CANARY_REQUIRED`，保留当前镜像与插件，不发送生成探针。这是待人工复核的升级候选，不是插件已损坏。无新候选的每日 readiness 继续运行。

联合更新顺序：固定 CPA digest、插件源码 revision、补丁与产物 SHA-256；核对 Go 工具链、构建选项及共同依赖；在隔离且无真实凭据的环境验证加载/注册；备份镜像引用与插件；在维护窗口更新后读回实际注册版本和哈希。只有加载证据不能升级为业务验收；需要业务验收时按独立授权执行。回滚应匹配宿主与插件组合，保留当前凭据，不覆盖整份旧配置。

### v1.0.2 聚合模型发现失去负缓存（2026-12-05）

- 读 v1.0.2 源码确认：`workbuddy/models.go` 的 `fetchDynamicModelsFromAnyAuth`（无 AuthID 的 `model.static` 聚合路径）在 5d95611 按账号分片后失去负缓存——末尾 `markDynamicModelsFailed("")` 空键直接返回，函数体也不查窗口。全部账号发现失败且没有未过期正缓存时，每次 `model.static` 会把全部账号逐个重扫；按账号路径不受影响，任一账号成功即不再触发，影响面低。
- 上游仓 `luode0320/cpa-workbuddy-plugin` 的 Issues 与 Discussions 均关闭，只能走 PR：已从 fork `sciman-top/cpa-workbuddy-plugin` 提交 `luode0320/cpa-workbuddy-plugin#4`（聚合路径以 `dynamicModelsAggregateKey` 记账并查窗口、成功时解除窗口、改用既有测试接缝并补 4 个单测；Go 1.26.10 整模块 `go test ./...` 通过，两组变异对照均按预期变红）。待上游合并发版后，按本节联合更新顺序核对 release 与 digest 再采纳；在此之前生产保持上游 1.0.2 发布件，不本地打补丁。
- 同日对两个持续 401 的 CN 号（前缀 `6eba391d`、`b08fc269`）各发一次 keepalive（零重试）均为 `session-dead`，插件已把凭据 `note` 标为 `Session dead (12153): re-login required`，续期助手随之跳过。处置与 12-03 一致：保留现状、不停用，由用户本人在管理面重登（`login_region=cn`）；token 时间上未过期不代表会话存活。
- **12-05 根因补查（本机第二持有方实锤）**：`sid`（Keycloak 会话 ID）+ `md5(uid)` 对账把 bwg 凭据与本机 Cockpit Tools 的 `workbuddy_accounts` 记录（文件名=md5(uid)）逐号对上。`6eba391d`（bwg 会话 `b2453971`，11-14 登录、12-03 04:35Z 由 cron 首刷）与 `b08fc269`（`8f7f7d6d`，11-01 登录、12-02 10:39Z 手工续期）在本机都有记录：12-02 14:06–14:20Z 本机 Cockpit 对这两个号做"手动刷新/切号/OAuth 重登"，日志留下 `refresh token failed: idsvc token: invalid_grant: refresh token revoked`。机制=**同一 Keycloak 会话的 refresh token 轮换被两方并发持有**：bwg 先刷（旧 token 作废），本机随后用旧 token 刷新 → 服务端判复用 → 整会话吊销（12153）。`297fa82d` 的 12-03 死亡同形（bwg 12-02 10:39Z 刷过、本机 14:06Z 刷失败）；12-03 下午用户在管理面重登的 5 个号不再被本机触碰，全部存活。**收敛原则：一个 WorkBuddy 会话只能有一方持有与续期**——bwg 托管的号不要再从本机 Cockpit/客户端刷新或切号；确需本机使用时先在管理面把该号处置掉或接受其会被顶替。`eb624ce3` 的本机记录已被用户手动删除（Cockpit 现仅存 `35a358ae` 一条现行记录），现为 bwg 单方持有，无风险；本机 12-03 10:10Z 的 OAuth 动作实为对 `35a358ae`。除非确有需要，勿在本机对 bwg 托管账号做刷新类操作——2026-12-05 当晚用户已验证：删除多余记录后风险即解除。
- **2026-12-07 深度加固（Aliyun 插件 `1.0.2-hardened` + 保活脚本二期）**：针对上游 `workbuddy-provider v1.0.2` 缺少按账号 UID 刷新单飞/磁盘防重放、`refreshCall` 泄漏 `X-Auth-Refresh-Source: workbuddy-provider`、`billingHeaders` 缺真实客户端头及三路径缺账号级 `X-Machine-ID`/`X-Session-ID` 等 4 项缺陷，已经 fork `sciman-top/cpa-workbuddy-plugin`（commit `d535d5c`）向上游提交 `luode0320/cpa-workbuddy-plugin#5`，并经 GitHub Actions `ubuntu-24.04` + `go1.26.0` 隔离构建换装 Aliyun（`.so` SHA `e57b87ea…`，备份 `/opt/cliproxyapi-cn/backups/20261207T132701.358271021Z-plugin-102-to-102hardened`）；外置保活脚本同步加固 `429` 即刻熔断、去除静态 `auth_time` 回退、刷新前磁盘变更跳过与脱敏 `sid`/`rt_jti` 留痕，证据与回滚见 [2026-12-07 保活与插件加固台账](../change-evidence/20261207-aliyun-workbuddy-keepalive-fix.md)。待上游合并 `#5` 发版后，再按本节联合更新顺序切回官方 release digest。

### CN 会话批量掉线（12153）的根因更正与处置（2026-12-07）

文首“核心不变量”已按本节结论改写。此前版本把 12153 归因为“长期不调用 refresh 会被销毁离线会话”，该因果**不成立，不要再据此解释掉线**：12-07 指纹对账显示被吊销的 5 枚凭据在迁移后从未被任何 CPA 实例轮换，其中一枚距签发仅 41.7 小时即被吊销；11 月的会话 28–31 天不刷新仍然存活；bwg（美国出口）与 Aliyun（国内出口）同时死亡。社区多部署在同期记录了相同波次，并实测“每天保活全程没停，一起灭”。完整证据见[根因复核台账](../change-evidence/20261207-workbuddy-cn-session-revocation-root-cause.md)。

**2026-12-08 更正**：上述时间线支持“部分会话被服务端提前拒绝”，不足以证明固定周期、全网清扫或与刷新频率完全无关。官方 Keycloak 文档明确存在 Offline Session Idle/Max 和可选的一次性 RT 策略；WorkBuddy 实际配置不可见。客户端应减少可避免的 RT 重放并保留有界续期，但不能保证阻止所有失效；`12153` 本身也不等于账号封禁。后续处置：

- **保持单一持有方**。refresh token 是单次轮换型，同一会话被两方持有（两台 CPA、本机 Cockpit Tools、WorkBuddy 客户端）时，旧 token 再次使用即吊销整个会话。Aliyun 托管的号不要在本机登录、刷新或切号；bwg 侧保持插件禁用、凭据归档。
- **看服务端确认的健康，不看 JWT `exp`**。`scripts/cpa_aliyun_guardrails.ps1 -Observe` 输出 `WORKBUDDY_SESSION_HEALTH`；`needs_relogin` 的号只能由账号本人在 Aliyun 管理面重登（`login_region=cn`），agent 不代登录。`assumed_alive` 只表示尚未观察到拒绝，不是存活证明。
- **更新保活脚本用 `-Apply -KeepaliveOnly`**。它不重建容器——重建会掐断在途流并丢弃进行中的 OAuth 登录状态；重登期间尤其不要运行完整 `-Apply`。
- **不要**在没有失败模式证据时提高刷新频率、更换出口或调整限额；已吊销的会话不能靠这些动作恢复。

2026-12-08 已修复“确认死亡后仍可调度”的客户端缺口：Aliyun `1.0.2-hardened.3` 将死亡状态绑定到确切 refresh token 的 SHA-256，贯通三种凭据解析格式、storage、scheduler、内部 fallback 及 executor，并阻止磁盘采纳已标死的 token；不改人工 `disabled`，同 UID 重登换 token 后自然恢复。刷新缓存同时改为磁盘优先，避免迟到旧请求覆盖新登录。可复现补丁、部署 hash 和回滚见 [12-08 留证](../change-evidence/20261208-workbuddy-cn-session-followup.md)。首次失效被观察到之前仍有探测延迟；此修复不能阻止服务端主动吊销。

### 第三波吊销与 sweep 401 可见性（2026-12-08）

12-07 ~20:00Z 上游再批量吊销 4 枚（`072197f7`/`297fa82d`/`6eba391d`/`9ed5b37e`，12-06 12:40Z 同批登录；死亡窗口 19:28Z–20:00Z 约 30 分钟，签到/sweep/billing/active ping 全部 401 HTML），单发刷新探针 4/4 `session-dead`；唯一存活 `b08fc269`（12-07 12:29Z 重登、从未被机器刷新）。两波（12-06 15:26Z、12-07 20:00Z）存活均与会龄单调一致：幸存者 2.8h/7.5h，受害者 31.3–73h；"机器刷新招致死亡"假说被 wave1 证伪（受害者从未轮换仍全灭），刷新无害性亦未证实，16h max-age 探针维持不变。

- **`-Observe` 新增 `==wb-sweep-recent==`**：直读容器日志 26h 内每小时 `credits sweep` 的 `refreshed/failed`；末行 `failed>0` 时输出 `WORKBUDDY_SWEEP_401_SUSPECTED`。僵尸号（JWT 未过期但上游已吊销）按需检测延迟从 ≤24h 降到 ≤1h，零上游增量流量。
- **检测链已按真实事件补验**：单发探针 `session-dead` → 插件写 auth 文件 note → dry-run `session_dead_marked` → `WORKBUDDY_SESSION_HEALTH needs_relogin=N` → `WORKBUDDY_RELOGIN_REQUIRED`。掉线处置照[根因复核台账](../change-evidence/20261207-workbuddy-cn-session-revocation-root-cause.md)处置手册执行；健康行未翻转而 sweep 报 `WORKBUDDY_SWEEP_401_SUSPECTED` 时，以单发探针确认后再重登。
- 证据与回滚见 [12-08 台账](../change-evidence/20261208-aliyun-wb-cn-wave3-sweep-visibility.md)。

h3 仍不修改人工 `disabled`，但已确认死亡的确切 token 会被调度及执行入口拦截；首次观察到失效之前仍有探测延迟。上述第三波事件记录描述升级前行为，不代表 h3 仍会调度已确认死亡的会话。

### 上游 `workbuddy-provider-v1.0.3` 裁决：维持 `1.0.2-hardened.3`（2026-12-09）

上游当日 `13:46Z` 发布 `workbuddy-provider-v1.0.3`（40 commits/52 文件），**已收编我方两枚 PR**：#4（聚合模型发现负缓存，`d843e4a3`）与 #5（12-07 fork 提交的刷新单飞/设备头/计费头/429 分类加固，`c756c8dd`）——上节"待上游合并 #5 后切回官方"的条件**部分达成但被 12-08 加固面重新拉开**：1.0.3 的 12153 语义仍是 keepalive 检测到即 **flag disabled + `[SESSION-DEAD]` note，停量至手工 re-login**（workbuddy 增量文件集 billing/keepalive/main/models/oauth 及测试不含 authfile/scheduler/lifecycle/session_dead，`session_dead_refresh_sha256` digest 登记 + relogin generation 自愈不在其中）；而 hardened.3 已把死亡绑定到确切 refresh token 的 SHA-256 并在同 UID 重登换 token 后自然恢复，不占人工 `disabled` 通道。在 upstream 合入同等 digest+generation 修复前，Aliyun 现役维持 `1.0.2-hardened.3`（12-09 换芯启动日志 `plugin_pattern_matched=true`、developer 流式差分零 11128 复验），评估证据见 [12-09 CPA 换芯台账](../change-evidence/20261209-bwg-aliyun-cpa-v8119-swap.md)。

### 上游 `workbuddy-provider-v1.2.0`：移植 hardened 层为 `1.2.0-hardened.1`（2026-12-13）

上游 2026-12-13 `13:03Z` 发布 `workbuddy-provider-v1.2.0`（自 v1.1.1 起 `workbuddy/` 23 文件），把账号失败处置从「写盘禁用 + 禁用探活」整体换成纯内存阶梯冷却：

- 失败不再写 `disabled:true` 与 `failover_disable` 三键，只写内存冷却（账号级 / 账号×模型级，10 分钟基数、60 分钟封顶）；冷却到期自动回路由，不依赖后台循环或人工动作。
- 退役禁用探活循环（上游自述该循环 2026-12-12 热重载后未重建，5 个账号卡禁用 1–2 天）；`failover_disable_enabled` / `failover_disable_min_count` 静默忽略。
- 账号键统一为归一化 UID（`account_key.go`）：旧版失败记账用 AccessToken 当键，与路由判据对不上（冷却形同虚设），且令牌明文会落进 sidecar 与日志。
- 流式路径 `pumpUpstreamStream` 补前置冷却判定；永久封禁（11140）改由内存集合 + sidecar 承担，新增 `POST {base}/permanent/clear`。

**它不含 hardened 层**：v1.2.0 对 12153 的语义是“不停用、撞一次冷一段、到期再试”，与 1.0.3 的 flag-disabled 一样不满足 12-08 定下的“已确认死亡的会话零推理流量、重登自愈”。所以不切官方件，而是把 hardened 补丁移植到 v1.2.0：

- **合并基取 PR#5 头 `d535d5c`**（v1.0.2 + #5），我方 = 基 + hardened 补丁，另一方 = v1.2.0 树（`92eee11`）。零冲突，移植增量与原补丁归一化后逐字节一致；直接拿 v1.2.0 当另一方会把 squash 合入的 #5 算两次，在 `keepalive.go` 出假冲突。补丁 `scripts/patches/workbuddy-v1.2.0-hardened-session-generation.patch`（sha `5d26c297…`）。
- **语义核对**：执行入口第一步判 `sessionIsDead`，换号候选跳过死会话；v1.2.0 的前置冷却在其后，两层互补。保活管理端点（`POST /keepalive`、`GET /keepalive/status`）与 `credits sweep done` 日志格式未变，本仓保活脚本与 doctor 的解析继续适用。
- **测试与构建**：WSL Ubuntu-24.04、Go 1.26.10，`go vet ./...` 与 `go test -race -timeout 6m -count=1 ./...` 通过（165.9s）；`CGO_ENABLED=1 go build -trimpath -buildmode=c-shared -ldflags "-s -w -X main.version=1.2.0-hardened.1"`；产物 sha `6e238fb4a6979990ae23ef0ec4799cacc928f40c629a31b6c9188d329f7bd65d`。
- **隔离加载**：v8.1.24 fork 镜像、`--network none`、空凭据、只读挂载；BWG 单插件与 Aliyun 生产插件集（traework `1.0.6` + 候选件）两种组合都注册成功、零故障行。隔离配置须带 `plugins.configs.<id>.enabled: true` 且 `dir` 用默认相对路径，否则宿主不加载也不报错。
- **部署**（Aliyun，CPA 换芯之后的独立事务）：`outputs/workbuddy-plugin-v120-hardened-deploy-20261213.ps1`（默认预演，`-Apply` 写入）。维护锁与 admission 排空锁内确认各车道空闲，备份后原子替换并重建单个容器，任一检查失败自动恢复旧件。备份 `/opt/cliproxyapi-cn/backups/20261213T154413.359848962Z-plugin-120-hardened1`（旧件 sha `68a862cf…`）；镜像与配置未变；新容器注册 `version=1.2.0-hardened.1`，traework `1.0.6` 仍在。
- **验收**：`-Observe` 输出 `ALIYUN_CPA_OBSERVE=OK`（5 项 MATCH、8 模型、保活扫描到 4 个账号、`needs_relogin=0`）；经 admission 的受控单发（n=1、零重试）`deepseek-v4.1-flash` 200 `PONG` 0.52s、`glm-5.3-flash` 1.04s、`deepseek-v4.1-flash-trae` 0.96s，developer 角色流式与普通流式均完整收尾（零 11128）；启动后 4 账号动态模型发现成功、active ping 4/4、零错误行、无 sidecar 文件。台账见 [12-13 换芯记录](../change-evidence/20261213-bwg-aliyun-cpa-v8124-swap.md)。
- **镜像内模拟**（2026-12-13 16:34–16:52Z，Aliyun，生产镜像加已部署 `.so`，`--network none` 与假凭据，四轮）：摘要匹配的凭据在非流式与流式首发都在约 5ms 内被拒（`upstream 401: session dead (12153); re-login required`），零上游调用；陈旧摘要配新 token 正常放行；重登后写入匹配摘要，不用重启就重新拦截。首次拦截后宿主会把该账号标成 `status=error`（文案同上），之后的请求直接 `503 auth_unavailable`。**重登后约 60 秒自动恢复接流量**（宿主侧残留退避，自最后一次拦截起算）；删除后重新导入或重启容器则立即恢复。直接改凭据文件不算重登，宿主会一直保留错误状态。看到 `auth_unavailable … last upstream error: session_dead` 时，先判断是不是这段 60 秒窗口，再看账号页是否已重登。
- **未验证项**：真实 12153 的检测与标记路径没有触发（需要上游真实回包）；OAuth 登录流程没有演练（重登用的是插件导入接口，两者同属宿主保存通道）；上游新冷却模型发布仅数小时，未经时间检验。出现异常先看容器日志的 `[workbuddy]` 行。模拟细节见 [12-13 换芯记录](../change-evidence/20261213-bwg-aliyun-cpa-v8124-swap.md) 的模拟小节。

回滚：在维护锁与排空锁内从上述备份原子恢复 `/opt/cliproxyapi-cn/plugins/workbuddy-provider.so`（核对 sha `68a862cf6ccb2651aed146a07d585ca368a1990cbbc689441e060278192d6231`），执行 `docker compose -f /opt/cliproxyapi-cn/compose.yml up -d --force-recreate --pull never`，核对注册版本 `1.0.2-hardened.3` 与就绪。只回退插件，不动认证目录与配置。

两点行为提示：每次容器重建后插件会对每个账号各发一次动态模型发现与 active ping（本次 4 账号共 8 次上游调用），把变更并进同一次重建；`context_char_budget` 自上游 1.0.4 起默认 0（全量透传；1.0.2 基底默认 1177600 字符静默裁剪），本部署未显式配置，超过约 51 万 token 的请求不再被裁剪。

### 插件车道会话粘性对齐核心：WB `1.2.0-hardened.2` + Trae `1.0.6-hardened.1`（2026-12-14）

多账号复审（[多账号手册](cpa-model-account-multi-channel.md) 核对清单第 5 条）发现：两个 CN 插件在 `scheduler_mode: session` 下的粘性窗口自首次分配起固定 1h、命中不续期，而网关核心的 `routing.session-affinity-ttl: 6h` 是滑动窗口。WorkBuddy CN 已有 4 个账号、Trae 在 `15:47Z` 增至 2 个，活跃会话每小时被重新分配，下一轮提示缓存全冷。上游 WB 至 v1.2.2、Trae 至 v1.0.8 均未修，也没有配置开关。

- **补丁**：WorkBuddy 在 hardened.1 之上加一层 `scripts/patches/workbuddy-v1.2.0-hardened-session-affinity.patch`（3 个 diff 头）；Trae 以现役上游 v1.0.6 为基底新加 `scripts/patches/traework-v1.0.6-hardened-session-affinity.patch`（2 个 diff 头，单变量：不混入 v1.0.7 / v1.0.8 的内置续期改动）。行为：粘性窗口自会话最近一次 pick 起算 6h，命中即续期；账号被禁用、耗尽、冷却或测试失败时仍立即改绑；Trae 在账号超过并发软上限时仍改绑到更空闲账号（上游既有分支，未变）。
- **测试与构建**（WSL Ubuntu-24.04、Go 1.26.10）：WorkBuddy `go vet` 与 `go test -race -count=1 ./...` 通过（166.9s），gofmt 相对上游基线零新增脏文件（基线 13 个）。Trae：两条新测试在纯净源码上失败（阴性对照成立）；`go vet` 与不带竞态的全量测试通过；带竞态的失败集与纯净基线逐项相同（6 个既有失败、4 个既有竞态点，见 [12-14 上游扫描](cpa-observed-baselines-and-upstream-log.md)）；会话路由测试单独带竞态干净。构建配方同 12-13，`-X main.version=` 分别注入两个新版本串。
- **溯源**：WorkBuddy 两层补丁从纯净 v1.2.0 重建得 sha `5594365b…`，与部署件逐字节一致。Trae 部署件 sha `25239f84…` 由一份 CRLF 检出的源码树构建；同一补丁的 LF 构建是 `8bf89183…`，两者只差 cgo 生成符号名里的源码哈希、内嵌 `panel.html` 的行尾和 build ID，机器码与数据段逐字节相同（见 [补丁说明](../../scripts/patches/README.md)）。**待办**：下次因别的事由重建容器时把 Trae 换成 LF 构建的 `8bf89183…`，之后现役件才与补丁逐字节对应；不值得为它单独重建一次。
- **部署**（Aliyun，用户 2026-12-14 确认授权）：`outputs/plugins-session-affinity-stage-20261214.ps1`（字节上传到 `/root/cpa-plugins-20261214/`，远端核对 sha 后落位）→ `outputs/plugins-isolated-check-20261214.sh`（生产镜像、`--network none`、空凭据、只读挂载，两插件均按预期版本注册、零故障行）→ `outputs/plugins-session-affinity-deploy-20261214.ps1`（默认预演，`-Apply` 在维护锁与 admission 排空锁内一次重建容器换两件，任一检查失败自动恢复两件）。`16:57:19Z` 备份 `/opt/cliproxyapi-cn/backups/20261214T165719.249049825Z-plugins-session-affinity`（旧件 WB `6e238fb4…`、Trae `8da029b2…`），镜像与配置未变；新容器 `16:57:20Z` 启动，注册 `version=1.2.0-hardened.2` 与 `version=1.0.6-hardened.1`，`restarts=0`。
- **验收**：经 admission 的受控单发（n=1、零重试）`deepseek-v4.1-flash` 200 `PONG` 2.27s、`deepseek-v4.1-flash-trae` 200 `PONG` 1.54s，均 `protocol_result=completed`；6 条车道无 hold、无冷却；容器日志零故障行，WorkBuddy 4 个账号动态模型发现成功。台账见 [12-14 插件事务记录](../change-evidence/20261214-aliyun-plugin-session-affinity-rollout.md)。
- **同日新发现——未声明模型 `minimax-m4-highspeed`（已裁决摘名，2026-12-15）**：`/v1/models` 从 8 个变为 9 个，多出的这个归属 `traework-provider`，是新 Trae 账号经插件动态模型发现带出的（发现代码本次未改）。它不在目录清单里：准入对它返回 404（fail-closed），`-Observe` 自此报 `ALIYUN_CPA_OBSERVE=DRIFT`，唯一漂移项是 `catalog_contract undeclared=['minimax-m4-highspeed']`。这正是 12-12 加的目录绊线的预期行为。用户 2026-12-15 裁决摘名：manifest `plugin_exclusions.traework-provider` 追加墓碑（条目只追加不删除），经护栏 `-Apply` 投影到主机 `oauth.excluded-models.traework-provider`；处置记录见 [12-15 摘名台账](../change-evidence/20261215-aliyun-trae-minimax-exclusion.md)。以后每个新账号登录后都照此流程：先看 `-Observe` 的 `catalog_contract undeclared`，有新名字就报请用户裁决开名或摘名。
- **未验证项**：滑动续期在真实长会话上的效果没有实测——自然流量很薄，插件也不打粘性命中的日志行，只能由“同一会话超过 1 小时后的请求仍落在同一账号”间接确认。看到跨账号跳变时先核对账号是否被禁用、耗尽或处于冷却，这些情况下改绑是预期行为。

回滚：在维护锁与排空锁内从上述备份原子恢复 `/opt/cliproxyapi-cn/plugins/` 下的 `workbuddy-provider.so`（核对 sha `6e238fb4a6979990ae23ef0ec4799cacc928f40c629a31b6c9188d329f7bd65d`）与 `traework-provider.so`（sha `8da029b22849b8a64701eea8d630e31d17cbeb836d6ad71b9ed9f228a193cfd0`），执行 `docker compose -f /opt/cliproxyapi-cn/compose.yml up -d --force-recreate --pull never`，核对注册版本 `1.2.0-hardened.1` / `1.0.6` 与就绪。插件回滚后把 `scripts/cpa_fork_rollout.ps1` 的 `-ExpectedPluginPattern` 默认值与 `tests/test_cpa_fork_rollout.py` 的标记一并改回。只回退插件，不动认证目录与配置。

### 插件链工具化（2026-12-16）：构建与换装收进受测脚本

三代 outputs/ 逐代脚本（stage / isolated-check / deploy，2026-12-13..15 共 6 份）收敛为两个受测、参数化脚本，下代换代不再复制改常量：

- **构建**：`scripts/cpa_plugin_build.ps1`——从钉定 revision 经 `git -c core.autocrlf=false archive` 导出 LF 树（2026-12-15 的 CRLF 字节身份漂移在构造上封死），按序验哈希应用补丁，gofmt 门只查补丁触及文件（上游自带 13 个脏文件基线），`go vet` + `go test -count=1 ./...` 过门后以 `-buildmode=c-shared` 构建并注入 `-X main.version=`；两次构建逐字节可复现。Trae 的 `-race` 基线对照仍是补丁 README 记载的手工步骤，不进此脚本。夹具端到端验证：dry-run → apply → 两次构建同 sha。
- **换装**：`scripts/cpa_plugin_rollout.ps1`——JSON plan 描述一次换装的全部插件（name / candidate_path / candidate_sha256 / old_sha256 / version），按 `-Action Stage,IsolatedCheck,Swap` 三段执行：字节暂存（远端核 sha 后落位）、生产镜像 `--network none` 隔离注册断言、维护锁+排空锁内一次容器重建换全部插件（任一检查失败自动恢复全部备份件；镜像与配置前后断言不变）。多插件同重建是 12-14 实证的最省窗口做法；历史 outputs/ 脚本保留作逐代台账。

### 死号背景轮询静默：WB `1.2.0-hardened.3`（2026-12-21）

12-18/19 两批 CN 会话因服务端 `12153` 失效后，插件仍每小时对死号打 `get-user-resource`、每 4 小时打 `models` / `active ping` / `checkin`，持续制造无效 401。

- **补丁**：在 `hardened.2` 之上叠加 `scripts/patches/workbuddy-v1.2.0-hardened-dead-session-quiet.patch`（SHA `08490b3a…`），让已标 `session_dead` 的账号跳过 `credits sweep`、`watchdog/active ping`、`auto checkin/growth` 与动态模型发现；同 UID 重登换新 refresh token 后自动恢复。
- **构建与部署**：WSL Ubuntu-24.04、Go 1.26.10，`go vet` 与全量 `go test -race -count=1 ./...`（166.6s）通过；LF 产物 `1.2.0-hardened.3`（SHA `a4ca85d3…`，8,554,368 字节）经 `scripts/cpa_plugin_rollout.ps1` 完成暂存、生产镜像 `--network none` 隔离加载与维护锁/排空锁内原子替换（备份 `/opt/cliproxyapi-cn/backups/20261221T104804.322046275Z-wb-dead-session-quiet-120h3`），镜像与配置未变。完整台账见 [12-21 变更记录](../change-evidence/20261221-aliyun-wb-dead-session-quiet-and-bwg-cron-cleanup.md)。
- **回滚**：在维护锁与排空锁内从上述备份原子恢复 `workbuddy-provider.so`（核对 SHA `5594365b1616bc62e457cdae3b9d0284dadce53789d6ee2c3996f804dd8cd6f6`）并 `docker compose -f /opt/cliproxyapi-cn/compose.yml up -d --force-recreate --pull never`，核对注册版本 `1.2.0-hardened.2`。只回退插件，不动认证目录与配置。
