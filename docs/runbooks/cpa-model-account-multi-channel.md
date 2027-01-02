# 多 OAuth 账号 + 多 API key 渠道：封号 / 限流 / 降智 / 吐字 的判读与操作

> [!IMPORTANT]
> **长期不变量（用户裁决固化，2026-12-31）**：**ChatGPT / Codex OAuth 即使未来重新登录，也始终只保留单个账号（绝不扩多账号池）**；Antigravity 若重登亦维持单活跃账号。后续任何审查、排障或升级评估**不得**再以“Codex 多账号”为前提反复提议放宽 `FAIL_MULTIPLE_ACTIVE_FILES` 单号门禁、改动 `codex` 裸 429 `action: "stop"` 或做 Codex 多账号跨号头隔离改造。

## 2027-01-02 换芯 v8.2.0 + traework 1.0.16 后的多账号就绪度复核

换芯与插件升级的实施细节见
[2027-01-02 回执](../change-evidence/20270102-bwg-aliyun-cpa-v820-swap-and-traework-v1016.md)；
本节只记对"多账号防封/限流/缓存/指纹"判读有影响的增量与剩余缺口。

- **各车道姿态（当日验收）**：双机 `v8.2.0` fork；Aliyun WB CN×3 + Trae CN×3 全
  active（traework 升至 `1.0.16-hardened.1`，`plugin_freshness=OK`），目录 9/9、
  零封号信号、`4011=0`；BWG 零 OAuth 凭据（12-31 deprecated cleanup 后常态）。
  Codex/Antigravity 重登前的全部准备面就绪。
- **指纹面增量**：codex cloak 常量与 `models.json` 数据面（我方 hunk 补上游漏改）
  统一到 `0.180.0`——Codex 车道重登时出站 UA 与官方 0.180.0 对齐；doctor 的
  `client_version` 探针同步升 0.180.0。traework 1.0.12–16 上游把请求形态对齐官方
  客户端（去上下文裁剪、Max 上下文/协议字段对齐），窄带通道风控面收窄。
- **限流/封号面增量**：Antigravity 瞬态 404 从"12h 模型冷却+可持久锁"改为微重试
  +递增退避（重登 Antigravity 时的可用性正向）；其余不变量照旧——车道帽不随账号
  数放大、`max-retry-credentials=1`、插件 `retry_on_4xx=0`、WB/Trae 6h 滑动粘性、
  Antigravity 1 活跃 + 余 disabled。
- **缓存面**：跨机 session 亲和（BWG 委派槽注入会话头）+ 插件粘性不变，是命中率
  的根；`traework 1.0.16` 仍未声明 `SessionBindingRestorer`（#9130 恢复收益继续
  待插件侧 opt-in）——容器重建后活跃会话照旧冷一轮，属已知成本。Codex 跨模型
  切换丢会话亲和的上游 #9416/#9421 仍 open：同一 Codex 线程内少切模型。
- **加号清单不变**（见 12-18 节）：每加一个 WB/Trae 账号先 `-Observe` 看
  `catalog_contract undeclared`，新名字报用户裁决；一号一主机
  （`credential_placement foreign=none` 门禁在）。
- **剩余缺口**：① CPAMC 面板存量 basic auth 401 待用户自验，且 `/v0/management`
  已随 v8.2.0 移除——旧版面板需换 v8-aware 版本；② 参考仓登记真源
  `sciman-top/cpa-multi-plugins` 404，manifest 上游字段改登记待用户裁决（审读已
  走公有 `luode0320/cpa-workbuddy-plugin`）；③ Antigravity 404 微重试为上游行
  为、车道零凭据未做独立验收（latent）。

## 2026-12-30 复核：现网验收、上游 v8.1.38–v8.1.41 增量与换芯就绪度

只读复核（本地 2026-12-30 20:53–20:58 +08；双机各 1–2 次合并只读探针，零生成探针、零部署、
零配置改动）。当日 20:05–20:28 另有一个并行 WorkBuddy 会话做过同题只读复核（记录只在其
`.workbuddy/memory/`，未入仓）：它曾把 Trae 4011 加进 admission 容量标记（commit `70007714`），
核实生产 admission 已按响应文本 "rate limit" 判容量、改动冗余后 `git reset --hard HEAD~1`
撤回；本轮独立复核结论一致，该事件已裁决闭环。

### 现网验收（全部干净）

- 双机现役 `cli-proxy-api-fork:v8.1.37-daily-cap-overload-retry-hold-bound`（BWG 12-24 换芯后
  持续运行；Aliyun Up 23h，与 12-29 晚 Trae v1.0.9-hardened.2 硬化上线时间吻合）。
- 凭据：BWG 7×WorkBuddy INTL 全 `disabled`，Codex/Antigravity/Gemini 0；Aliyun
  WorkBuddy CN×3 + Trae CN×3 全 active（12-25 时为 WB×4/Trae×2，用户已调整组合）。
  Antigravity 车道两侧 strict_backoff 持锁；全车道 `cooldown_active=false`。
- wb 车道 1h 遥测（双机同数）：缓存命中 98.76%（n=181，cached 29.88M tok）。Trae 车道当日
  20:05 单发 200+4011（上游文案 "exceeded the rate limit"），admission 按 capacity 处置、
  40s 冷却已过，无半开循环复发。
- BWG 更新器 12-30 04:01Z：`CANDIDATE current=v8.1.37 target=v8.1.38 soak=72h` →
  `PLUGIN_CANARY_REQUIRED enabled_native_plugins=true` exit 77——fork+原生插件不会自动换芯。
- **channels 视图已闭合（同日 22:30 +08）**：用户提供明钥经离线 bcrypt 校验 MATCH
  （fp `bb3dfd9ce4`）写入 `/root/.cpa-management-key`（0600）；6 凭据（Trae×3+WB×3）
  全 active 可见，keepalive 到期续期的钥源同步补齐。**下方 12-18 节"浏览器 →
  `fq.sciman.top:28317`"配方对 aliyun 作废**：该面板前置 **BWG**（域名实测解析
  `144.34.229.116` = sciman 主机），其 localStorage blob 只能还原 BWG 钥
  （fp `9173dca063`，对 aliyun 哈希离线校验 MISMATCH、零写入）；BWG 侧
  `/root/.cpa-management-key` 候选同败。HG03-work push 脚本的 ssh_tool 参数重复
  `run` 已修（首次端到端运行才暴露）。
- 两机管理钥明文已持久保存至仓外用户配置根
  `%APPDATA%\vps-ssh-launcher\cpa-management-keys.txt`（bwg fp `9173dca063` /
  aliyun fp `bb3dfd9ce4`；与 `cpamc-basic-auth.txt` 同区域，**永不入仓**——本仓
  只留本指针与指纹，值不可见）。

### 上游 v8.1.38–v8.1.41（12-25/27/28/30 四个 tag；refs 已刷新，main==v8.1.41，dev 仅 3 commits）

12-24 挂账的"下代候选"已全部入 tag，下次换芯自然吸收，不在裸 main 上加码；下文 12-18 节
"上游在途"清单里的 `6cbfa06e`/`97b97f22`/`5032d8e7`/`4942b80d` 至此全部落地：

- Antigravity/Gemini：#9280 Unified OAuth scoped refresh 对齐（`2ce2c934c`）、#9313 官方 CLI
  systemInstruction 会话 ID（`a78e23ba2`）、account-track 集中化/proxy 放行/登录轨道修复
  （`86f3327eb`/`e87fbc62e`/`76f546d37`）、systemInstruction HTML 字符保留（`4c87b054c`）。
- 刷新与调度：#9322 主动刷新不能延长有效期时按剩余寿命比例退避（`91168178b`，v8.1.39，
  多账号刷新风暴面收窄）、池冷却复位对齐最早恢复（`a0d7e29db`）、凭据 `last_refresh`
  跨生命周期/重启保留（`9bde388a8`）。
- 插件面：#9130 会话绑定重启后恢复（`97b97f22`）+ 原生 ABI v2（`5032d8e7`）——容器重建不再
  必然让活跃 WB/Trae 会话换号冷一轮，对 WB×3/Trae×3 的缓存与可用性是直接增量；换芯前须核对
  现役插件（WB 1.2.2-hardened.1 / Trae 1.0.9-hardened.2）与 ABI v2 的 schema 兼容。
- 其他：CF 1010→请求级故障上游官方修复（`6cbfa06e`）、usage 暴露逐 attempt 上游目标
  （`1f5fe7cce`，降智归因新变量）、Codex compaction 完成后停止账号回退（`ba140c4da`）。
- 仍未合（open）：#9297 openai-compat opt-in gzip、#9132/#9133/#9137（单凭据错峰恢复/池最早
  reset 上报/优先最早配额重置账号）、#9416/#9421（Codex 跨模型切换会话亲和丢失与继承——
  ChatGPT 车道重开后影响缓存命中，保持关注）。

### 结论

无代码缺陷需修；增量集中在换芯时机（v8.1.41 已收齐候选且新增插件会话绑定恢复；换芯属高风险
远端写入，等用户授权）与加号前清单（见下文 12-18 节）。

## 2026-12-18 授权执行：GLM Plan 与过载退避

用户确认 GLM 为 Coding Plan，并授权按审查建议执行。本栈的 `zhipu-coding-plan`
继续按 Plan 权益处理，保留并发 3、30 RPM，不按多个 key 倍增，不套用标准 API
缓存差异计费。套餐等级和官方支持客户端范围仍决定实际可用额度及接入授权；
网关限速与协议兼容不能把未支持的使用场景变成已授权场景。

本轮将 BWG `upstream.codex.overload-retry.enabled` 的策略与投影值改为 `false`，
取消先前同凭据 4 秒后重发一次的例外，由 admission 根据原始过载错误执行等待。
保留 fork 二进制和关闭状态下不生效的预算参数；恢复旧行为须单独复核，不自动开启。
Aliyun 仅承载 CN/Plan 车道，不为这一 BWG 专属变化重启其服务。
下文关于 overload-retry 已开启的描述仅代表变更前历史。

本次不改写请求前缀、身份词表或现有客户端会话，不扩充账号池、不恢复已退役
OpenCode Go 目录、不释放 Antigravity 持久锁。缓存与共享额度的改进依赖供应商
支持的客户端及真实预算，不能通过网关伪造客户端、修改身份或猜测套餐金额实现。

## 2026-12-18 补充审查：证据边界与接入决策

本节纠正下文过强的推论，优先于历史建议。此次只读现场回执时间为
`2026-12-17T16:16Z`（北京时间 12 月 18 日 00:16），未发送生成探针或部署。
Aliyun `ALIYUN_CPA_OBSERVE=OK`、五项投影 MATCH、8 模型目录一致；BWG 二进制与
17 项投影 MATCH，但 Antigravity `account_restricted` 持久锁导致
`DOCTOR_CONTRACT_OBSERVE_FAILED`。车道 OPEN 不等于存在有效凭据，BWG Codex、
Antigravity 当前均无凭据。一次通过或零错误不能证明未来多账号安全。

48h journal：BWG 中继 `gpt-6.2-astra` 227 条记录、163 completed，长提示缓存
0.88、同模型 0.90；`gpt-6-astra` 16 条、14 completed，分别 0.72/0.90。
这不是订阅 OAuth 指标。Aliyun WorkBuddy 当前名 4 条、旧名 1 条，Trae 4 条，
多为极短请求；无长前缀候选，Trae 未上报 cached usage，不能推断缓存故障。
审计器仅排除显式 probe 标记，统计可能含未标记验收请求和历史版本记录。
BWG 55 次 HTTP 503 多为快速失败，客户端间隔中位数 3 秒；须关联冷却原因，
客户端遵从 Retry-After，不能把这些数目当成 55 次供应商容量拒绝。

### 授权、账号与缓存的边界

- [Antigravity 条款](https://antigravity.google/terms/) 明确限制 OAuth token 在
  官方 runtime 外直接使用及 raw model proxy。单活跃号、低 RPM、独立出口和身份句
  替换均不改变授权范围，也没有免封证明。未来接入优先采用原版 harness 的受支持
  接口，或有独立权益的 Gemini API；现有持久锁不自动释放。
- [OpenAI 条款](https://openai.com/policies/terms-of-use/) 禁止共享账号凭据与规避
  限制，但不能仅据此断言一切自用多账号代理均被禁止。客户端会话标识跨凭据复用
  是源码事实，不能直接定性为执法信号。按用户、组织及真实额度归属隔离；额度耗尽
  不以换号、换 key 或清冷却绕过。插件开源许可证不授予供应商服务使用权。
- [CodeBuddy 协议](https://www.codebuddy.cn/agreement) 与
  [Trae 当前协议](https://docs.trae.cn/ide_terms-of-service) 均有限制第三方软件或
  自动化接入的条款；WorkBuddy 须核对实际产品合同，不能仅凭同源关系认定适用。
- [GLM FAQ](https://docs.bigmodel.cn/cn/coding-plan/faq) 限定 Coding Plan 的支持
  工具和产品环境；自建应用集成应核对标准 API 权益。多个 key 不等于多份套餐额度。
- [OpenCode Go](https://opencode.ai/docs/console/go/) 明确支持符合要求的其他编码
  客户端，要求真实客户端 UA、稳定 `x-opencode-session`；workspace keys 共享
  订阅覆盖范围。恢复前决定 `Use balance` 是否允许超额扣余额。Go 与 GLM Coding
  Plan 授权范围不同，不把两者合并为“仅限官方客户端”。
- 多账号缓存隔离取决于供应商组织、区域及实现；“换号后必然全冷”和“会话亲和是
  唯一杠杆”均过强。保持亲和可减少冷启动，但不保证命中。上游 #9130 是重启亲和
  丢失的线索，须核对生产插件，不能由 issue 直接认定本栈存在同样缺陷。
- [OpenAI 缓存文档](https://developers.openai.com/api/docs/guides/prompt-caching)
  要求完整渲染前缀一致；15 RPM 是缓存机器溢出路由描述，不是账号安全限额。
  文档称 GPT-5.6 及以后自动处理缓存路由，无需靠 key 优化。
  对文档所述官方 API GPT-6.2（含 Astra/Sol），顶层 `instructions` 位于可缓存
  断点之后、每次按 uncached 计费；可复用内容应放初始 developer 消息。此行为须
  按实际模型和接口验证，不能静默重排现有 OAuth/中继对话或全车道改写角色。
- [GLM 缓存文档](https://docs.bigmodel.cn/cn/guide/capabilities/cache) 的 >8K 公共
  前缀是测试建议；不填充无用 token，差异计费说明不适用于 Coding Plan。
- 不把身份词清洗当成防封措施，也不继续扩大替换词表。保留安全指令、技能更新、
  代码、路径、工具结果与用户原文；日志采用计数与脱敏元数据。确有协议不兼容时
  先做离线对照与语义回归，不能以缓存命中率代替质量证明。

### 当前最值得落实的措施

保留 `request-retry=0`、插件 `retry_on_4xx=0`、6h 会话亲和与现有限额。
Codex 原有 `overload-retry` 同凭据 4 秒后重发一次的例外已在本轮关闭；恢复 OAuth
前仍须复核客户端重试，不能声称全链路零重试。Admission 没有 TPM/支出准入预算，供应商
控制台限额与客户端预算须覆盖共享组织/套餐，不能按 key 数量倍增。

质量评估固定模型、渠道、上下文、reasoning、输出预算与工具，检查 SSE 终态、
截断、任务正确性和约束保持。一个凭据承载全部 served/requested 名称告警，只
证明当前保留窗口的告警集中，不能证明该账号降智。本轮相应修正 doctor 文案。
社区 #8942 的 issue 正文不足以支持“20 分钟封号”的精确说法；下文数字不作为
风险率或接入决策依据。现阶段不新增风控规则、账号轮换或探针频率。

## 2026-12-18 复核：按"各车道都可能多账号"前提重查

本节与下节"23:32 续审"是同日并行的两次取证，结论一致；这里只写它没有覆盖的部分：
各车道从 1 个账号扩到 N 个时的源码事实、7 天观察、新增外部证据、上游在途与状态视图。
此前三轮复核都以"ChatGPT 单账号、Antigravity 归零"为前提（用户 2026-12-18 追加确认：
**OpenAI 没有多账号**，故 Codex 行仅作参考，不构成接入场景）。取证时间 2026-12-17
15:30–16:10Z，双机只读，未部署、未发生成探针。上游 refs 已刷新：tag 仍为 `v8.1.29`
（`origin/main=b2b8f863` 仅多 1 个无关的 Grok 图片修复），`origin/dev` 领先 13 个提交。

### 各车道从 1 个账号扩到 N 个时的源码事实（v8.1.29，带出处）

| 车道 | 上游/现役件已经按账号隔离的 | 仍然共享、网关无法消除的 | 加号前的动作 |
|---|---|---|---|
| Codex（ChatGPT OAuth） | 会话亲和 6h、`max-retry-credentials=1`、`rebind-on=quota`、`model-level-cooling` | `prompt_cache_key`、`Session-Id`、`Thread-Id`、`X-Codex-Turn-State`、`X-Codex-Window-Id` 全部来自客户端，**不按凭据分域**；换号后同一套会话标识出现在另一个 `Chatgpt-Account-Id` 下 | 维持单请求单凭据；接受"配额换号=该会话缓存全冷"；不为提高可用性放宽 `max-retry-credentials` |
| Antigravity / Gemini OAuth | `request.sessionId` 按凭据重算；签名缓存作用域=凭据 ID + grant + project_id；TCP 连接池按凭据隔离；`userAgent` 为常量 | 出口 IP、条款本身；上游 issue 有登录后约 20 分钟被封的个案 | 先按事故 runbook 解锁；**1 个活跃、其余凭据 `disabled` 冷备**（现役 `round-robin` 会把新会话摊到每个号上）；每凭据日帽 150、`tos-pause-window: 2h` 不动 |
| WorkBuddy CN（插件 `1.2.0-hardened.2`） | `retry_on_4xx=0`；每账号独立的虚拟设备/会话标识（按 UID 的 SHA-256，跨重启稳定）；6h 滑动粘性；客户端会话号只用于本地粘性 | 出口 IP、条款 §8.2(6) | 加号后先跑 Aliyun `-Observe` 看 `catalog_contract undeclared`；一个会话只由 Aliyun 一方持有 |
| Trae CN（插件 `1.0.6-hardened.1`） | `retry_on_4xx=0`（`-Observe` 强制）；登录时每账号生成独立 `machineID`；6h 滑动粘性 | 出口 IP、条款 5.2/5.3（自动化接入、超速率限制） | 同上；保持独立 `-trae` 别名 |
| zhipu GLM / OpenCode Go | 按套餐并发；`developer→system` 归一 | 条款明文限定官方支持的工具；多个 key 不等于多份额度 | OpenCode Go 槽位 11-20 已退役入墓碑，重开属目录变更事务，需用户裁决 |

源码出处（只读参考工作树 `D:\CODE\external\vps-ssh-launcher-references\repos\CLIProxyAPI`）：

- Codex：`internal/runtime/executor/codex_executor_request.go:183-218` `codexPromptCacheID`
  依次取客户端 `prompt_cache_key`、会话派生 UUID、chat 请求按客户端 API key 派生的 UUID，
  没有任何分支含凭据 ID；`:586-599` 用 `misc.EnsureHeader` 原样转发
  `X-Codex-Turn-State` / `X-Client-Request-Id` / `X-Codex-Window-Id` / `Thread-Id` / `Session-Id`，
  cloak 关闭时 UA 取客户端值。`sdk/cliproxy/auth/selector.go:1387-1394`：`any`（上游默认）
  在任何凭据归因失败时换号，`quota` 跨瞬态失败保绑定，`never` 全部保绑定。
- Antigravity：`antigravity_executor_request.go:2046-2056`
  `scopeIncomingAntigravitySessionID(authID, …)`；`:1909-1936` `antigravitySignatureCacheScope`；
  `antigravity_executor.go:124,457-466` 按 `auth.ID` 分池；`:1955` `userAgent` 写死 `antigravity`。
- 插件（`HG03-work\cpa-review-20261214\`）：WorkBuddy `main.go:705-726`
  `deriveAccountStableID` / `injectAccountDeviceHeaders`、`session_auth.go:126-146` 会话键来源、
  `retry_config.go:28` `retryOn4xxDefault = 10`；Trae `login.go:176` `machineID := randomHex(32)`、
  同名 `retry_config.go:28` 默认 10。仓内强制点：`scripts/cpa_aliyun_guardrails.ps1` 的
  `workbuddy-provider` 与 `traework-provider` 两段（`retry_on_4xx != 0` 记 DRIFT）。
- openai-compatibility：`openai_compat_executor.go:42-47` 客户端 UA 优先、缺省补
  `cli-proxy-openai-compat`；`:1211-1235` `support-prompt-cache-key` 只在显式开启时注入
  派生键（本栈维持 `false`，既定裁决）。

Codex 这一行的含义：多凭据下，"配额耗尽自动换号"会把同一客户端的会话标识带到另一个账号
下，这正是条款"规避限制"的字面形状。它是上游行为，fork 目前没有叠层处理；在出现实际执法
证据之前不预做（R5），但加第 2 个 Codex 账号前应当知道这一点。**用户 2026-12-18 确认
OpenAI 单账号，本段仅作参考。**

### 7 天现网观察（自然流量，样本薄）

- **BWG 15:32–15:40Z 的 52 次 503 全部是网关本地快速失败**（`upstream_header_ms` 30–42ms，
  `gpt-6.2-astra` 中继车道）。追认定性（后续只读取证收口）：客户端=**本机 Codex 桌面端**
  （`X-Client-Request-Id` 会话稳定头、nginx 源 IP=BWG 出口=代理车道）；链路=中继真 503 一次
  → CPA 核心模型冷却 → Codex **agent 层**回合重试（2–9s 间隔；本机 provider 段已钉
  `request_max_retries=0` + `stream_max_retries=0`，HTTP 层无重试）→ 每发被核心 30ms 本地
  挡掉，**中继全程只被真打了 1 次，零放大**。`upstream_result ... status=503` 且
  header<50ms 是核心侧冷却镜像，不是 admission 拒绝（拒绝记 `lane_reject` 行）。改核心 503
  文本=fork 补丁仪式，不做；服务端同凭据重发例外已由"过载退避"一节（2026-12-18 授权执行）
  关闭。
- **缓存**：`glm-5.3-flash-wb` 0.98、`gpt-6.2-astra` 0.80（同模型 0.86）、`gpt-6-astra` 长提示
  0.49（18 发，低于 0.50 审查线，沿用"gpt-6.2-astra 渠道缓存 miss=渠道自身上限"的既有定性，
  样本不足以归因）、zhipu 0.27（多为小请求）、Trae 不上报缓存字段（不可观测）。多账号本身
  不改变这些比例：每账号各有一份缓存，会话亲和是唯一杠杆；`rebind-on=quota` 换号后的第一发
  必然全量 prefill，这是多账号固有代价，不能靠改写前缀追回。
- **fail-closed 生效**：Aliyun 本地拒绝 `trae-solo-undefined`×5、`minimax-m4-highspeed`、
  `doubao-seed-2.2-turbo` 等 undeclared 名字，零上游接触。`trae-solo-undefined` 已溯源收口：
  12-13 00:13–01:11Z 五发（含 13ms 三连发端点探测），无客户端特征头、不走 Caddy、BWG 无痕
  → 来自另一台机器经隧道直连的某工具（模型名 `-undefined` 为拼接缺陷）；fail-closed 兜住、
  之后零复发，复发也会被 undeclared 绊线拦住；若那台机器仍留 `trae-solo` pin 删掉即可。
- **身份句覆盖是枚举式的**：`scripts/remote/cpa-admission.py` `AGENT_IDENTITY_SENTENCES` 只列
  已见过的客户端（Claude Code/Agent SDK、DeepSeek Harness、ZCode、CodeBuddy/WorkBuddy、
  OpenCode、Codex CLI 非 GPT 模板）。新客户端接入时先经 admission 发一次受控请求、看
  `identity_text_stats`；不在覆盖内的 agent（记忆里登记过 omp / pi / Hermes）身份句会原样
  到达上游，需补规则并随 admission 的 reviewed deploy 上线。

### 新增外部证据（下节未覆盖的部分）

- [openai/codex #41664](https://github.com/openai/codex/issues/41664)（2026-08-30 起 open，
  无官方回复）追问多账号代理是否合规——官方未澄清。社区有 sub2api 侧 3 个账号被封的报告
  （小样本）。OpenAI 缓存文档：`prompt_cache_key` "influence routing; they do not pin requests"
  （约 15 req/min/key）；"Caches are not shared across organizations"；破前缀字段另含
  `text.verbosity`、`context_management`。
- [CLIProxyAPI #8942](https://github.com/router-for-me/CLIProxyAPI/issues/8942)：用户报告
  Antigravity OAuth 测试约 20 分钟后账号因违反条款被停用（n=1）。Gemini CLI 免费 OAuth 层
  1000 请求/用户/日；隐式缓存最小 4096 token，前缀"最晚 24 小时过期、多数更早"，无保留保证。
- 智谱 [Coding Plan FAQ](https://docs.bigmodel.cn/cn/coding-plan/faq)："仅限在官方支持的指定
  工具与产品环境中使用"，自建应用请用标准 API；并发按套餐等级，低峰动态提升。OpenCode Go
  [文档](https://opencode.ai/docs/console/go)：不强制官方客户端，但要求自有 UA 与稳定的
  `x-opencode-session`，流量受滥用监控，workspace key 共享订阅人额度。
- 社区（linux.do，样本小）：一条 IP 挂十几个号有成规模封号报告；"一号一固定出口 + 会话粘性"
  被多人印证有效。国内三家没有成规模的第三方网关封号样本。

### 上游在途（dev 未入 tag，下次换芯的吸收清单）

- `6cbfa06e` 把 Cloudflare 403/1010 归类为请求级故障（#9138 的上游官方修复；本栈已用
  admission 的库类 UA 剥离自保）。
- `97b97f22` 插件原生会话绑定在重启后恢复（#9130）：入 tag 后容器重建不再必然让活跃的
  WorkBuddy / Trae 会话换号冷一轮。
- `5032d8e7` 插件二进制原生 ABI v2：下次换芯前核对现役 WB/Trae 插件与 host 的 schema 兼容。
- `4942b80d`（调度扫描推迟到 token 临近过期）、`c59cd6c1`（405 视为请求级故障）、
  `b2e05a91`（客户端冷却状态码可配）不改变多凭据语义。在途 PR #9132 / #9133 / #9137
  （错峰恢复、优先最早配额重置的账号）是多凭据调度的上游化方向，合并前不作为依赖。

### 加号前核对清单（在 12-14 清单之上的增量）

1. 每加一个账号，先在**归属主机**跑只读检查：Aliyun `-Observe`（`catalog_contract undeclared`、
   `credential_placement`）、BWG 严格 doctor；有新名字报用户裁决。
2. 一个凭据只由一台主机负责刷新；不在本机登录托管号，不在两台在线 CPA 间复制同一凭据。
3. Antigravity 保持"1 活跃 + 其余 `disabled`"；解锁、申诉、释放锁都走事故 runbook。
4. 新客户端先过身份句覆盖核对；OpenCode Go 重开走目录变更清单。
5. Aliyun 的逐模型状态：`scripts/cpa_status.py --profile aliyun`（本次新增主机布局支持，
   `--profile aliyun` 自动选 CN 布局，输出头标 `layout=`）。配置、admission `/healthz`、
   路由清单、风险状态四个数据面已可读；channels 视图还差管理密钥明文：浏览器 DevTools →
   `fq.sciman.top:28317` → localStorage 复制 `cli-proxy-auth` →
   `HG03-work/decode-cpamc-key.py` 存入 `%LOCALAPPDATA%\Temp\cpamc-key.txt` → 跑
   `HG03-work/cpa-multi-account-review-20261217-r2/push-cpa-management-key-aliyun.py`。
   脚本先取 Aliyun 的 bcrypt 哈希做**离线校验**：MISMATCH 拒绝并退出（exit 3，零远端写入），
   MATCH 才写 `/root/.cpa-management-key`（0600，只回显 mode+指纹）。
6. Antigravity 令牌刷新已核（v8.1.29 `internal/auth/antigravity/oauth_grant.go`
   `ParseTerminalOAuthGrantError`）：泛型 `invalid_grant` 不当吊销处理，仅 Google 明说
   "token expired/revoked" 或 `invalid_client`/`unauthorized_client` 等才判终态——多账号下
   瞬时刷新失败不会误杀凭据。刷新无错峰抖动（按各自 expiry+lead 调度），同批导入的账号会
   同窗刷新：观察项，不改现役。

## 2026-12-17 23:32 北京时间续审

本节优先说明本次新增发现。双机只读 Observe、24h journal 审计及公开文档读取已经完成，
本次未发送模型生成探针。Aliyun `ALIYUN_CPA_OBSERVE=OK`，5 个投影哈希 MATCH，
8 模型目录一致，WorkBuddy CN 4 个账号，Trae CN 2 个账号；BWG 二进制与 17 项投影一致，
Antigravity 仍为 `account_restricted` 持久锁。BWG 当前 Codex 与 Antigravity 凭据数均为 0，
历史台账有一条 `invalidated_oauth_token`，不能据此判定当前账号封禁。

### 本次代码修复与验收边界

两个 Antigravity 兼容 helper 原先忽略 lane，对全部 `/responses` 删除完整的
`<model_switch>` / `<skills_instructions>` developer 内容，或搬移与去重 developer 上下文。
即使 skills 已更新也会删除，足以构成可复现的指令丢失。现限定
`strip_antigravity_model_switch_items` 与 `normalize_antigravity_developer_context`
仅在 `antigravity-oauth` 生效，其他车道逐字节保留输入，独立 payload 审计器同步使用相同逻辑。
覆盖 string/array content、更新后的技能、会话状态回切及真实 HTTP 入口。
本次 Full 门禁通过，`2198 passed, 32 skipped, 987 subtests passed`；
定向验证 `498 passed, 3 skipped`，`DOCS_CHECK=PASS` 与 `git diff --check` 通过。
Windows 跳过 POSIX 锁、权限与真实 SSH integration，替代证明为本地 HTTP 转发回归及只读现场观察。
该选择优先保证指令保真，生产切换后首批请求的前缀可能变化并冷启动缓存。
Antigravity 原有兼容变换仍需在重开车道前单独审查语义影响。

用户随后授权执行，已按 Aliyun → BWG 串行部署 `dac138f6`，排空请求并备份后仅切换 admission。
双机完整性校验与健康检查通过，Aliyun 五项、BWG 十七项投影一致，CPA 容器持续运行。
BWG doctor 仍报告既有 Antigravity `account_restricted` 锁，整体结果为
`DOCTOR_CONTRACT_OBSERVE_FAILED`。此次未发送模型生成探针，长期质量与缓存收益待自然使用验证。
部署、备份及回滚见 [部署证据](../change-evidence/20261218-cpa-developer-preservation-rollout.md)。
历史 2026-11-23 高缓存命中率只支持当时样本的性能观察，不能证明被删除的技能内容语义等价。

### 重试、限额与账号归属

- `request-retry=0` 与插件 `retry_on_4xx=0` 已可见，但 Codex 另有显式启用的
  `upstream.codex.overload-retry`，历史 2026-12-07 授权为首次生成事件前命中指定
  `server_is_overloaded` 时，同凭据等待 4s 重发一次。本轮未修改此例外。
  在恢复 Codex OAuth 前须复核此开关与供应商 Retry-After，不能把全链路描述为零重试。
- WorkBuddy、Trae 各为 lane 并发 1、10 RPM、最小间隔 4 秒；GLM 为 3 并发、30 RPM。
  这些值没有供应商免封保证。Admission 尚无 TPM 或日月支出准入预算，供应商控制台的组织、
  套餐与支出限制仍须生效，多 key 共用额度按同一预算管理。
- OAuth 同号只由一个实例刷新。CN 凭据归 Aliyun，BWG 仅委派 CN 请求。
  WorkBuddy 内置刷新/rotation 已关闭，由外置任务负责；Trae 的 `token_keepalive=true`
  目前只观察，插件后台刷新所有权须按生产版本核对，不能照搬 WorkBuddy 的结论。
- 新凭据可能扩展插件动态模型目录，先 Observe 核对 ownership、undeclared、excluded models
  与 lane 覆盖。Aliyun 的异地 provider 凭据只有事后 Observe 检查，仍无运行时放置门。

### 缓存与质量

保持稳定且必要的 developer/system、工具定义和顺序，会话锚点稳定，动态任务数据靠后。
技能更新必须传入；不以缓存收益为由删除指令。身份归一属于协议/提示词兼容行为，
没有证据证明删除产品词可以降低封号概率。普通 user、工具输出、代码和引用内容须保真。
日志只记录计数、token 和脱敏身份，不把完整提示词或凭据写入常驻审计。

当前 24h 样本极少。Aliyun WorkBuddy 3 次、Trae 3 次完成，Trae 无 cached usage，
WorkBuddy 3 次上报 cached=0，但其中含历史受控短请求，不能推断缓存损坏。
BWG 14 次 `gpt-6.2-astra` 完成、`gpt-6-astra` 两次分别 429/502，
这些是中继路径，不能外推为 OpenAI OAuth 可用性。
审计器 `natural_requests` 仅排除显式探针标记，未标记的受控探针仍会进入统计。

BWG 一条 served `deepseek-v4.1-flash` / requested `deepseek-v4.1-flash-trae`
告警与声明的 Trae 别名对应，单靠名称不支持降智判断。质量验收需要固定任务、
明确模型/渠道/版本、reasoning 参数、工具成功率及答案正确性，对比上下文压缩前后约束保持。
现有样本不足以证明长期稳定、缓存改进幅度或多账号质量等价。

### 公开资料与未来接入

本次 GitHub API 核对最新 release 为 `v8.1.29`，main 为 `b2b8f863`，与本地外置
CLIProxyAPI 参考 checkout 一致，因此无需更新。参考源码不代表生产 fork 的补丁已经包含在上游。
社区 issue 是复现线索，须和本机调用链核对。

- Antigravity 官方条款明确限制 OAuth 凭据用于官方运行时之外的软件和 raw model proxy。
  新流程可使用其支持接口的未修改官方 harness，或核对独立 Gemini API 权益。
  限速和提示词处理无法改变服务授权范围。[官方条款](https://antigravity.google/terms)
- OpenAI 禁止共享账号凭据和规避限制。缓存最小长度、保留时间与费用依模型及接口，
  缓存仍计 TPM，不能把正式 API 的缓存控制直接套用订阅 OAuth。
  [条款](https://openai.com/policies/terms-of-use/) · [缓存](https://developers.openai.com/api/docs/guides/prompt-caching)
- WorkBuddy / CodeBuddy 协议限制未经授权第三方软件登录使用，Trae API 的广义定义也不足以证明
  当前插件获得授权。先核对具体产品与套餐支持路径。
  [CodeBuddy 协议](https://www.codebuddy.cn/agreement) · [Trae 协议](https://www.trae.cn/terms-of-service)
- GLM 官方说明为隐式缓存，建议用超过 8K token 的真实公共前缀观察，
  `usage.prompt_tokens_details.cached_tokens` 提供命中量；文档的缓存差异计费明确排除
  GLM Coding Plan 套餐，不据此推算当前订阅费用或人为填充提示词。
  [上下文缓存](https://docs.bigmodel.cn/cn/guide/capabilities/cache)
- OpenCode Go 当前 `opencode.ai` 位于项目 `retired_hosts`，恢复需明确模型、账号归属与
  lane 预算后修改契约。官方要求可靠会话支持，列有客户端兼容性问题，新增适配需保留稳定
  session 信息、核对 5h/周/月额度及 workspace key 共享范围。`Use balance` 可在额度后继续扣余额，
  应按用户支出意图配置；隐私/地区/训练与保留设置按具体模型核对。
  [Go 官方文档](https://opencode.ai/docs/go/)
- 上游 #9138 报告库默认 UA 触发 WAF 后误冷却，本栈已有 UA 兼容处理，但错误归因仍需区分
  WAF、quota 与账号限制；#9130 报告重启后会话绑定丢失，维护应避开活跃会话。
  [#9138](https://github.com/router-for-me/CLIProxyAPI/issues/9138) · [#9130](https://github.com/router-for-me/CLIProxyAPI/issues/9130)


## 2026-12-17 复核：多账号前的已验证事实与剩余缺口

本节只补充取证结果，不改变下文 2026-12-14 的结论与核对清单。取证时间为 2026-12-17 12:30Z，双机
只读；同日经用户授权落地的两项修复见下文「同日已修」。全程未发生成探针。上游 tag 仍为
`v8.1.29`，无新风控面。

**凭据快照**：BWG = WorkBuddy INTL 7 枚（全部 disabled）、Codex 0（当日用户删除）、Antigravity 0；
Aliyun = WorkBuddy CN 4 枚 + Trae CN 2 枚（全部 active）、zhipu 1 把 key。近 48h 双机几乎全是验收
探针，零上游错误、零封号信号；5 次 `model_undeclared` 本地 404 属 fail-closed 生效。

**已验证的源码与实测事实**

1. **插件跨号重放已关死**：WorkBuddy / Trae 插件的 `retry_on_4xx` 上游默认 **10**（账号级 4xx 时同一
   请求最多换号重试 10 次）。本栈两件均为 `0`，并由 `cpa_aliyun_guardrails.ps1 -Observe` 强制。
   新接任何 OAuth 插件，第一件事是核对这个值。
2. **两个插件自带 `developer → system` 归一并自建上游请求头**（不转发客户端指纹头），Aliyun 直连
   路径不依赖 BWG 的 `requests.payload.override`。Trae 上游拒绝 developer 角色时返回
   **HTTP 200 + 0 token 空响应**，会触发客户端重试风暴，所以这层归一不能省。
3. **多账号不会把同一会话轮询打散**：核心会话键有 12 级回退，最终落到按首条消息内容派生的
   稳定哈希（`sdk/cliproxy/auth/selector.go` `ExtractSessionID`）。插件侧同理由宿主派生的会话
   身份兜底。缓存不会因多账号本身而碎。
4. **Codex 会话态头是跨账号关联面**：`codex_executor_request.go` `applyCodexHeadersWithSIWC`
   原样转发 `X-Codex-Turn-State` / `X-Codex-Window-Id` / `Thread-Id` / `Session-Id`，而
   `Chatgpt-Account-Id` 取自当前被选中的凭据。单账号无害；多凭据 Codex 车道下，会话一旦被调度到
   另一凭据（配额换绑，或原凭据不可用），同一台客户端的会话标识就会出现在另一个 account-id 下
   （对应下文核对清单第 6 条）。
5. **openai-compatibility 上游会收到客户端 `User-Agent`**（`openai_compat_executor.go`
   `ensureOpenAICompatUserAgent`，未带时补 `cli-proxy-openai-compat`）。上游
   [#9138](https://github.com/router-for-me/CLIProxyAPI/issues/9138)（2026-12-17，open）：Cloudflare
   对 `Python-urllib/*` 回 403/1010，v8.1.29 把它改写成 `insufficient_quota` 并让该模型对所有客户端
   冷却 20 分钟以上。当日实测 input.codes 在 Cloudflare 后，但对 `Python-urllib/3.12` 回 401（要
   key）而非 1010，链路暂不可触发。仓内 `cpa_single_shot_probe.py` 原先带 stdlib 默认 UA，已显式钉
   `cli-proxy-openai-compat`（与 `cpa-health.py` 一致）；admission 对无车道请求的处理见下文
   「同日已修」。
6. **官方口径当次原文**：[OpenAI Terms of Use](https://openai.com/policies/terms-of-use/)
   （Effective 2026-01-01）禁止共享凭据与“circumvent any rate limits or restrictions”，**未限制
   账号数量**；[OpenAI 缓存文档](https://developers.openai.com/api/docs/guides/prompt-caching)
   GPT-5.6+ 最小 1024 token、30 分钟读取续期、GPT-6.2+ 顶层 `instructions` 排在 input 之后并按
   未缓存计费、缓存 token 仍计 TPM、**缓存不跨组织共享**。多账号意味着每个账号各自一份冷缓存。
7. **Antigravity 的字面替换（`sensitive-words-replace`）为空是有意为之**：`b2419b5`（2026-11-21）
   摘除了有损的全量替换，改由 `sensitive-patterns-replace` + admission
   `neutralize_agent_identity_text()` 两层处理身份句。重开 Antigravity 车道时**不要恢复**。

**上游 2026-12-13 后的新 issue 中与本栈相关的**：[#9130](https://github.com/router-for-me/CLIProxyAPI/issues/9130)
（open）插件会话绑定在代理重启后丢失、会话被重新分配——每次容器重建，活跃的 WorkBuddy / Trae
会话都会冷一轮缓存，重建尽量避开活跃会话；[#9055](https://github.com/router-for-me/CLIProxyAPI/issues/9055)
单凭据 `excluded_models` 会静默覆盖全局排除表——新账号登录后照核对清单第 5 条跑 `-Observe`。

**同日已修（用户授权后连续执行，留证见 change-evidence 当日记录）**

- **admission 对无车道请求剥离库类 `User-Agent`**（`gpt-6-astra` / `gpt-6.2-astra` 这类无车道
  passthrough 此前原样透传）。只剥库与命令行工具的默认 UA（`_LIBRARY_CLIENT_HEADER_TOKENS`：
  `Python-urllib`、`curl/`、`Wget`、`python-requests`、`Go-http-client`、`axios/`、`okhttp`、
  `Java/`、`aiohttp`、`node-fetch`、`libcurl`、`PowerShell`），由 CPA 补
  `cli-proxy-openai-compat`。**代理产品清单不适用于无车道请求**：官方 Codex 桌面端 UA 在那份清单里
  算 "codex"，而 astra 中继路径依赖它原样通过；`Originator` 与会话头也不动。
- **Aliyun `cpa-cn-gateway` jail 把 BWG 委派主机加入 `ignoreip`**（`144.34.229.116/32`）。这个 jail
  把 Caddy 访问日志里的 **404 也算失败**（为了驱逐路径扫描器），而委派主机承载运维自己的 fail-closed
  验证请求：11 天被计数 56 次、任意 600 秒窗口峰值 4 次（封禁线 15）。一次对已摘名模型的批量验证
  扫描，或委派 key 两边不同步造成的全量 401，都会让 BWG 被封 1 小时、其后的全部 CN 车道一起断。
  委派主机的认证失败是要修的运维事件，不是该封的来源。
- **读数口径**：`fail2ban-client status` 的 `Total failed` / `Total banned` 只累计到 fail2ban 上次
  重启；2026-12-17 的 `269 / 5` 对应日志里的约 611 次匹配 / 12 次封禁（jail 建于 2026-12-06）。
  同期边缘 401/403 为 **0**——全部失败都是 404，来自 244 个扫描器 IP，Caddy 对未知路径直接回 404，
  到不了 CPA 和账号。

**仍未动的剩余缺口**（无现行触发证据，按 R5 不预做）

- 凭据登错主机只有 `-Observe` 事后拦截（`credential_placement`），没有运行时防线；上游也没有整类
  provider 的禁用开关。
- Trae 车道自接入以来的请求全是 `pong` 级探针，真实 agent 形状（长 system、工具定义、多轮）尚未
  经自然流量验证；首次真实使用后用 `cpa_natural_traffic_audit.py` 按
  [cpa-failure-triage](cpa-failure-triage.md) 复查。

## 2026-12-14 双机复审：当前结论与未来接入

本节优先于下文历史基线。取证时间为北京时间 2026-12-14 凌晨，远端只读，未发生成探针、未解锁账号、未部署本轮修复。同日午后续审里经用户授权部署的插件叠层，见下文核对清单第 5 条与 [WorkBuddy 插件 runbook](cpa-workbuddy-plugin.md) 末节。

- Aliyun Observe 通过：5 项投影哈希一致、8 个模型与目录契约一致，WorkBuddy / Trae 均为并发 1、10 RPM、最小间隔 4 秒，Trae 风险状态持久化。
- BWG 二进制哈希一致，`request-retry=0`、`max-retry-credentials=1`、会话亲和 6h、`rebind-on=quota` 可见；严格 Doctor **失败**，原因是既有 Antigravity `account_restricted` 锁。零新增封号日志不能推翻该锁，也不能证明账号安全。
- OpenAI 当前观测在 `passthrough`，不能用空 `chatgpt-oauth.models` 的限额推断它已获得该 lane 的账号预算保护。未来重新接入 OAuth 必须核对实际执行器、模型清单与 lane 覆盖，不能仅登录后依赖目录自动发现。
- 本轮修复两个 P2：普通 user 翻译/编辑素材被身份清洗静默改写；两个审计工具固定读取 BWG unit，漏读 Aliyun。前者保留普通 user 原文及既有 handoff 兼容路径，并同步独立审计器；后者新增显式 `--journal-unit cpa-admission-cn`。handoff 文本前缀仍不是经过认证的来源证明。

### 官方政策与渠道选择

本次直接读取官方页面；这些政策不能由本地限速、UA 或提示词改写消除。

| 渠道 | 官方依据与判断 | 建议 |
|---|---|---|
| Antigravity OAuth | [Terms](https://antigravity.google/terms) 明确禁止把其 OAuth 凭据用于官方运行时之外的第三方软件，及将 harness 改作外部模型代理；支持接口运行未修改 harness 的情形另有区别 | 保持当前人工复核锁；新工作流优先官方运行时或正式 Gemini API，不能把消费订阅当通用推理后端 |
| OpenAI | [Terms of Use](https://openai.com/policies/terms-of-use/) 禁止共享凭据、规避限制；API 与 Codex 登录的授权范围分别核对 | 自动化服务优先正式 API / 官方支持集成；每项目 key 和支出预算，订阅 OAuth 不外推为 API 权益 |
| WorkBuddy / CodeBuddy CN | [协议 §8.2(6)](https://www.codebuddy.cn/agreement) 禁止未经腾讯云授权的第三方软件登录或使用 | 保留现有渠道与护栏，但第三方插件不代表获得服务方授权；不扩池来跨越额度 |
| Trae CN | [2026-12-11 用户协议](https://www.trae.cn/terms-of-service) 涵盖 IDE / SDK / API，禁止未经授权访问、绕过限制；广义 API 定义不证明现有 OAuth 插件获准 | 核对具体套餐与受支持 API；保持独立 `-trae` 别名和账号状态，不混同 WorkBuddy 配额 |
| OpenCode Go | [Go 文档](https://opencode.ai/docs/go/) 正式说明 workspace API keys、套餐/成员额度、客户端兼容与隐私区域设置 | 用正式 key 和文档端点，核对工作区支出、超额策略、区域及模型数据保留；多个 key 不等于多个独立额度 |

### 账号、缓存和性能的操作顺序

1. 同一 OAuth 凭据只由一个运行实例负责刷新与调度；BWG 委派 Aliyun 的 CN 账号，不在两台机复制同号各自刷新。未来新增账户先核对归属、套餐、刷新所有者和模型白名单，再开放流量。
2. 保持服务端及客户端单请求零自动重放，遵守 Retry-After；插件自身重试也须关闭。`invalid_grant`、停用、TOS、11140 等进入凭据隔离/人工复核；429/503、WAF 403 与传输错误分别归因，不扫池试号。
3. RPM 只是一个维度；未来扩容同时核对每账号/组织 TPM、输入/输出 token、日/月支出与在途请求。现有 lane 总限额和本地 daily cap 都不是供应商许可额度。没有可归属的用量数据时先观察，不直接提高预算。
4. 保持 system、工具定义、顺序与会话锚点稳定，动态任务数据放在后部；按账号、模型、客户端和上下文长度比较缓存。普通 user、工具输出及代码素材保持原文；不靠删除品牌词、伪造客户端、插入随机噪声或更换出口规避风控。已有 system/developer 兼容清洗也应作为行为变更审查，不能宣称降低封号概率。
5. [OpenAI 缓存文档](https://developers.openai.com/api/docs/guides/prompt-caching) 当前区分模型最小长度、`prompt_cache_options`、写入和读取费用；[Gemini 缓存文档](https://ai.google.dev/gemini-api/docs/caching) 指出隐式缓存无保证保留窗口。正式 API 字段与计费不能直接套到 OAuth/plugin。缺失 cached usage 必须报未知，不能记为零。
6. TTFT 用首个非空文本事件，排除心跳/响应头；工具调用与纯推理轮另列。E2E 说明是 admission 请求生命周期；TPS 是有 usage 的流窗口估计，字节/秒另列。服务端指标不能当桌面端完整网络体验或供应商基准。
7. 当前自然日志样本支持保持限额：BWG `passthrough/gpt-6-astra` 103 条，94 完成、5 upstream_error（其余另有分类），缓存 token 比约 73.9%，可见文本 TTFT p90 25.6s（23 样本），E2E p90 26.3s，排队 p90 0ms。Aliyun WorkBuddy 11 条，排队 p90 3.427s、可见文本 TTFT p90 3.978s（5 样本）；Trae DeepSeek 6 条且无可用缓存/TPS样本。不能据少量短请求证明缓存故障、模型降级或长期稳定；日志未标探针的历史受控请求仍可能进入自然集合。
8. 客户端在国内且访问 CN 服务时，优先合法、已授权的 Aliyun 直连路径，可避免 BWG 中转；两组历史请求并非配对实验，不能用它们相减宣称固定跨海开销。需要降低长推理等待时，在客户端明确选择 reasoning budget，质量评估与速度一起看，不静默换模型。

Aliyun 只读指标入口（修复后）：

```powershell
.\.venv\Scripts\python.exe scripts/cpa_natural_traffic_audit.py --ssh-profile aliyun --journal-unit cpa-admission-cn --hours 24 --json
.\.venv\Scripts\python.exe scripts/cpa_cache_reset_probe.py --ssh-profile aliyun --journal-unit cpa-admission-cn --hours 48 --json
```

本次 fetched 上游 `origin/main=e465cf4f`，只读参考工作树未切换。新增 WebSocket 转换为 opt-in，不能据此自动升级生产或声称解决当前 TTFT；生产仍须携带 daily-cap/overload-retry 补丁、完整二进制来源和回滚验证。

### 多账号接入前的核对清单

2026-12-14 午后复审（双机只读快照 14:34Z；凭据=BWG codex×1，Aliyun WorkBuddy CN×4 + Trae×1，Antigravity 0；同日 `15:47Z` 用户把 Trae 加到 2 个）。以下是该快照下的新增事实与未闭合项，接入第 2 个同类账号前逐条核对。

1. **凭据落在哪台主机**：OpenAI / Google 的 OAuth 凭据只放 BWG，WorkBuddy CN / Trae CN 只放 Aliyun。Aliyun 的准入同样挂着 `chatgpt-oauth` 与 `antigravity-oauth` 车道，但该机没有 `upstream.codex` 与 `oauth.providers.antigravity` 加固段——凭据登错主机不会报错。Aliyun `-Observe` 现输出 `credential_placement foreign_enabled=…`，非 `none` 记入 `DRIFT`（只观察，未强制）。
2. **Antigravity 先解锁再登录**：BWG 的 `antigravity-risk.json` 仍是 `account_restricted` 持久锁，新凭据登录后的请求会被准入直接拒绝；释放走 [事故 runbook](cpa-ban-throttle-incident-response.md) 的人工复核流程。`per-credential-daily-cap=150` 是进程内计数，容器重建即清零。
3. **车道帽不随账号数放大**：RPM、最小间隔、并发都是车道级（保护的是出口 IP），加号只增加可用性，不增加吞吐。`max-retry-credentials=1` 保持：冗余靠“下一发换号”，不靠“同一发跨号重放”。
4. **准入停车没有凭据维度**：停车只按车道或模型名键控。`chatgpt-oauth` 保持单账号（2026-12-14 用户确认不再增加），那里的"配额判车道级、服从 Retry-After（封顶 24h）"是正确语义。WorkBuddy、Trae、Antigravity 是严格车道，首次拒绝即停；多账号下一个号的配额事件会让其余号一起短暂停车（WorkBuddy 6004 为模型级、封顶 300 秒）。这是有界的可用性代价，换取不扫池试号，维持不动。
5. **插件车道的会话粘性与核心不一致（2026-12-14 已修并部署）**：上游 WorkBuddy（至 v1.2.2）与 Trae（至 v1.0.8）插件的 `scheduler_mode: session` 粘性窗口自首次分配起固定 1h、命中不续期，没有配置开关；核心 `routing.session-affinity-ttl: 6h` 是滑动窗口。池内 2 个及以上账号时，会话每小时被重新分配，下一轮缓存全冷。Aliyun 现役两件已改为自最近一次 pick 起算的 6h 滑动窗口：WorkBuddy `1.2.0-hardened.2`、Trae `1.0.6-hardened.1`（LF 构建件 `8bf89183…`，与仓内补丁逐字节对应），补丁、构建、回滚见 [WorkBuddy 插件 runbook](cpa-workbuddy-plugin.md)。上游把叠层移到新基底时须保留这一层。**加号后立刻暴露的下一件事**：第 2 个 Trae 账号经插件动态模型发现多发布了一个未声明模型 `minimax-m4-highspeed`（归属 `traework-provider`）；已按用户 2026-12-15 裁决摘名进 `plugin_exclusions` 墓碑（[台账](../change-evidence/20261215-aliyun-trae-minimax-exclusion.md)）。以后每加一个账号，第一件事就是跑 Aliyun `-Observe` 看 `catalog_contract undeclared` 这一行，有新名字报请用户裁决。
6. **Codex 会话态头是透传的**：`X-Codex-Turn-State` 等由客户端带入。会话因配额换绑到另一个账号后的第一发，会带着前一个账号的回合状态；只在 `rebind-on: quota` 触发，单账号的 `chatgpt-oauth` 不会发生，仅在将来出现多凭据 Codex 车道时才需要复核。
7. **[OpenAI 缓存文档](https://developers.openai.com/api/docs/guides/prompt-caching)（GPT-5.6 及以后）**：最小 1024 token；默认保留 30 分钟、读取即续期；GPT-6.2 及以后的顶层 `instructions` 不进缓存、每次按未缓存输入计费，可复用指令应放 developer 消息；`reasoning.effort`、工具定义或顺序、`parallel_tool_calls` 任一变化即破前缀；缓存 token 仍计入 TPM。正式 API 的字段与计费不能直接套到 OAuth / 插件车道。

适用问题：**把若干订阅账号（ChatGPT/Codex、Antigravity、WorkBuddy CN/INTL、Claude）与若干
API key 渠道同时挂在一台 CPA 上，怎样不把账号打死、不把自己限死、不让模型偷偷降级、
不让用户等字等到放弃。**

本页是**判读与操作手册**（什么信号说明什么、该动哪一层），不替代证据台账：
历史基线见 [20261116 复审](../change-evidence/20261116-bwg-cpa-multi-account-risk-review.md)，
当前实际值以现场只读探针为准；2026-11-30 的观察见本页末尾。工具与判据边界见
[cpa-admission-risk-audit](cpa-admission-risk-audit.md)、
[cpa-failure-triage](cpa-failure-triage.md)、
[cpa-context-speed-budget](cpa-context-speed-budget.md)。

---

## 0. 一句话结论

**网关能做的只有三件事**：把请求**摊开**（每条共享账号 lane 有并发/速率上限）、把失败
**归到正确的层**（模型 / 凭据 / lane / 客户端）、把最强信号**立刻停手**（长期限制不骑阶梯）。
网关**做不到**的是"让上游不封你"，也**不该做**的是改写 prompt 前缀去追缓存命中率。

四类风险的杠杆分配：

| 风险 | 真正的主导变量 | 网关杠杆 | 网关无责的部分 |
|---|---|---|---|
| 封号 | 账号画像、IP 信誉、第三方反向代理行为、上游政策 | 并发上限、每请求凭据数上限、长期限制立刻停手 | 政策判定、申诉、支付与设备关联 |
| 限流 | 每（凭据 × 模型）窗口、池化别名扩散 | 冷却作用域、退避时长、探测节奏 | 上游真实容量 |
| 降智 | 上游响应模型、客户端请求形态 | 只做**观测**（`model_substitution`），不改写 | 模型选择本身 |
| 吐字慢 | **上游思考时长、首包与稳定前缀** | 排队时延、连接复用、bootstrap 重试、子任务亲和 | prefill 物理成本 |

---

## 1. 账号面：什么算"账号级信号"

只有下面这些才是账号可能出事的证据；**其余全部不是**。

| 是 | 不是（常见误判） |
|---|---|
| `TOS_VIOLATION` / `POLICY_VIOLATION` / `SERVICE_DISABLED`（Google `ErrorInfo.reason`） | 边缘/WAF 的 HTML/纯文本 403 | 
| `account has been suspended/disabled` 等停用措辞（任意 `message`/`reason` 字段） | WorkBuddy 插件**签到**日志里的 `403 growth system is only available for personal users` |
| `invalid_grant`（刷新令牌失效） | `429`、`6004`、`6008`、`14003`（频率/额度族，可恢复） |
| `code 11140`（WorkBuddy 账号异常行为） | fallback 腿返回的裸 401/403 JSON |
| 同一账号在**官方客户端**也不可用 | 网关侧 429、客户端超时、SSE 半截 |

**纪律**：出现"是"列的信号才进入处置（停流 / 隔离 / 申诉）；出现"不是"列时，
**不得**做预防性换号、清冷却或提并发——那是在用更大的风险换一个不存在的收益。

**长期限制的处置层级**（由内到外）：

1. **凭据级**：上游自己把该凭据 `disabled`（`v8.0.75` 起 `TOS_VIOLATION` 会这么做，OAuth
   刷新保留，可直接申诉）；插件（WorkBuddy）把 11140 隔离并注明"插件无法解除"。
2. **lane 级**：admission 锁 `account_restricted`，等人工复核。
3. **池级**：上游 `oauth.providers.antigravity.tos-pause-window` 默认 `0`，但本栈已按
   2026-11-17 裁决显式钉定为 `"2h"`（并由 `cpa_policy.py` 门禁校验），用于在池内出现首条
   `403 TOS_VIOLATION` 时立即暂停同池其余凭据 2 小时，防止自动化扫池连坐。如人工核验确认为
   单号孤立事件、需要提前恢复，按 [cpa-ban-throttle-incident-response](cpa-ban-throttle-incident-response.md)
   的保 inode 释放流程在事故控制下临时翻回 `"0"`，不得借日常投影静默归零。

---

## 2. 限流面：先问"这个冷却作用在谁身上"

三层作用域，判读顺序固定：

| 作用域 | 表现 | 谁负责 | 什么时候该用 |
|---|---|---|---|
| 模型 | `/healthz` → `model_cooldowns` 非空、`cooldown_scope=model` | admission | 上游明说"单个模型"（`selected model is at capacity`、6004、池化别名） |
| 凭据 | 该账号在这条 lane 上整体不可用，其他 lane 正常 | CPA 凭据池 | 账号级 429 / 配额 |
| lane | `cooldown_scope=lane`，整条 lane 429 且带 `Retry-After` | admission | 账号级过载、`server_is_overloaded`、`RESOURCE_EXHAUSTED` |

模型级窗口可单独存在：被点名的模型可能按其上游 `Retry-After` 保留冷却，而其他模型
仍可服务。读 `/healthz.model_cooldowns`，不能因兄弟模型成功就判定该窗口不存在；
也不能为了尽快恢复而换号、换 IP 或缩短真实等待。模型冷却默认受
`retry_after_max_seconds` 约束；Antigravity 尚无模型级容量标记，其 429/503 可停整条
`strict_backoff` lane 并保留完整正等待。这不是“最多 24 小时”的保证，也不是缩短
真等待的理由。

**池化别名例外（2026-11-16；当前无池化）**：一个模型名同时由两个 provider 承载时，
**按名字冻结整条 lane 会顺手删掉另一个合法承载路由**。admission 因此把这类信号收窄到
模型作用域并封顶 300 s（`pooled_models` + `POOLED_LANE_MODEL_COOLDOWN_SECONDS`）；
真正的"每（凭据 × 模型）"park 仍由插件注册表持有。2026-11-20 OpenCode 槽退役后，
`deepseek-v4.1-flash` 只由 WorkBuddy 提供，`pooled_aliases` 为空；不能用上述例外
自动恢复或轮换其他 OAuth 账号。

**不要做的事**：

- 不要为了"少 429"把 `retry_after_max_seconds` 调小 —— 那是让本地在上游配额耗尽后继续压上游。
- 不要在 6004 上镜像上游的整段 reset（实测一次 22254 s）—— 那是按模型名删备份路由。
- 不要提高 `max-retry-credentials` 去"吸收"限流 —— 每多一个凭据就是多一个账号被同一请求连坐。

**请求级止损与会话重绑边界（`oauth.request-scoped-errors` & `session-affinity-rebind-on`）**：

- `routing.session-affinity-rebind-on` 三个取值语义：`any`（上游默认）在任何失败含瞬态 5xx
  时都重绑凭据；`quota`（本栈钉定）仅在 429/403 等配额/鉴权/永久不可用信号时重绑、瞬态 5xx
  留在原凭据保缓存；`never` 永不换号。
- 当前生产为 `max-retry-credentials: 1` + `session-affinity-rebind-on: quota`。
  如果上游版本或配置回退到多凭据回退，一旦 Antigravity 收到
  Google WAF/内容过滤返回的**裸 `429 RESOURCE_EXHAUSTED`（无 `details`）**，CPA 默认会当成配额
  冷却首号并把同一标红 payload 重放到兄弟账号。本栈通过 `oauth.request-scoped-errors.antigravity`
  （正则 `(?s)"status"\s*:\s*"RESOURCE_EXHAUSTED"\s*\}\s*\}\s*$`，`action: "stop-and-cooldown"`）在首号立即止损，
  冷却该凭据且不在同一请求中换号，同时保留 admission 退避。裸 429 也可能是真实账号/模型
  配额耗尽，不能只据响应形状判为内容过滤。后续独立请求的资格由凭据冷却和亲和规则决定；
  带 `details`（`ErrorInfo`/`RetryInfo`）的配额 429 同样受单请求单凭据上限约束。
- `oauth.request-scoped-errors.codex` 同步匹配单账号 Codex 车道偶发的裸
  `{"detail":"Rate limit exceeded"}` 429（`action: "stop"`），避免误触发 CPA 指数配额冷却锁死整号，
  同时不影响携带 `usage_limit_reached` / `resets_in_seconds` 的真实配额模型级冷却。

---

## 3. 降智面：只观测，不改写

医生台的 `model_substitution` 记录"请求的名字"与"上游回显的名字"。已审查的名字变体对：
`gemini-3.8-flash(-n) <== gemini-3.8-flash-high`、`gemini-4-hydrogen <== gemini-4-hydrogen-xhigh`、
`gemini-4-carbon <== gemini-4-carbon-high`、`gemini-4-argon(-trial) <== gemini-4-argon-high`、
`gemini-4-neon <== gemini-4-neon-xhigh`、`hy4-flash-free <== hy4flash-free`、
`glm-5.3-flash <== glm-5.3-flash-trae`、`glm-5.3-flash <== glm-5.3-flash-wb`、
`deepseek-v4.1-flash <== deepseek-v4.1-flash-wb`（同机制，12-25 依类登记）
（上游把 `-high`/`-xhigh` 拆入 `thinkingLevel` 后可能只回显基础名或 `-n`/`-trial` 后缀；名字差异本身不能证明降级或质量等价，须核对实际预算和输出；历史行 `hy4-free <== hy4free`
属于 2026-11-17 更名前退役的上游。2026-12-24 审查的 glm 两对：bwg 的 CN 委派车道
（traework/workbuddy-oauth→aliyun 插件）上游按基础名回显，7 天 156 发集中单凭据，
时延与吞吐同 wb 基线一致，机制=委派回显而非降级；已登记进 doctor
`KNOWN_NAME_VARIANT_PATTERN`，仍按 `WARN_SUBSTITUTION_REVIEWED_PAIR` 保警示）。

出现**未知**变体对时：先看该名字的 `first_text_ms` 与输出长度分布是否同步劣化，
再去上游 release / issue 找对应说明。**网关不做别名改写**：改写会让缓存键变化、
让 A/B 结论失效，且把"观测"变成"猜测"。

---

## 4. 吐字面：三个可动项，一个禁区

| 可动项 | 条件 | 手段 |
|---|---|---|
| 排队时延 | `waited_ms` p90 > 50 ms 且 `pending` 常年非零 | 调整 inflight/queue 预算（属契约变更，需与测试同提交） |
| 首字前失败 | 上游已接收请求，但首字节前断流 | 关闭隐式重放：目标 `requests.streaming.bootstrap-retries = 0`；未收到输出不能证明上游尚未执行 |
| 连接复用与压缩 | 大请求体（1 MB+）上传占满首字预算、或每轮新建跨海 TLS 握手 | Codex `upstream-request-compression`；`api-keys.openai-compatibility` 的 `connection-pool: {}`；Antigravity 每凭据隔离 `oauth.providers.antigravity.connection-pool`（`enabled: true`、`idle-conn-timeout: "30s"`、`max-idle-conns-per-host: 2`，按 `auth.ID` 严格隔离、不跨号共享连接）；`requests.tls-handshake-timeout-seconds: 15` |
| 子任务缓存与账号扩散 | 多子任务共享父会话前缀、却分落到不同凭据 | `session-affinity=true`、TTL `6h`、`session-affinity-subagents=true` 均已在 bwg 加载；仍缺独立自然子任务 A/B。保持模型不变，新工作流另开父会话 |

**禁区**：任何在网关层改写 prompt 前缀的动作（截断旧消息、重排 system/tools、注入摘要）。
命中率已在 90–99%，改写把 90% 打到 0，同时把单账号每分钟 token 消耗抬一个数量级——
**那才是最容易触发上游限流的自伤动作**。

客户端侧（收益最大、风险最低）：新任务开新会话；压缩时带 `X-Session-ID`（上游 `84534584`
说明 Merkle LCP 匹配要求至少 2 轮相同尾部）；不要在同一会话里换模型。

---

## 5. 渠道组合的选型原则

| 渠道类型 | 典型 | 风险特征 | 建议 |
|---|---|---|---|
| 消费级 OAuth（订阅） | ChatGPT Plus、Google AI Pro、WorkBuddy、Claude 订阅 | 账号、政策和用途约束不能由网关消除；具体封禁原因和可申诉性由供应商决定 | 保持当前按 lane 审核的小并发、每请求凭据数 = 1、长期限制立刻停手 |
| Coding Plan | 智谱 GLM Coding Plan | 协议限制（`developer` 角色 400/1214）、并发按套餐 | 保持协议兼容层（payload.override），不越套餐并发 |
| 官方/中转 API key | input.im、自有官方 API 项目、自建 bridge | 官方 API 项目仍可因政策、账单或配额受限；中转 key 不证明其背后使用官方 API 计费 | 作为经授权的**备份路由**与重负载通道；不要与订阅模型共用裸名。第三方 relay 的信任、上游身份与数据边界仍需单独评审 |

**裸名归属纪律**：一个裸名只能有一个"主"承载者；确有池化时必须在清单
`pooled_aliases` 登记，由审计器的 `alias-multi-slot-pooled` 保留可见性。未登记的裸名
碰撞会让客户端**无法预知**自己落到哪个上游——这既是排障噩梦，也是封号归因的盲区。

---

## 6. 一页速查（排障顺序）

1. `scripts/cpa_status.py` —— 每个模型为什么不可用（车道/模型冷却、配额、凭据失效、手动 hold）。
2. `scripts/cpa_failure_triage.py --hours 4` —— 这次 429 出自哪一层。
3. `scripts/cpa_admission_risk_audit.py --hours 24` —— 这份配置自洽吗、宣告的名字还活着吗。
4. `scripts/cpa_cache_reset_probe.py --ssh-profile bwg --hours 48` —— 对照冷请求前后的客户端实例、
   请求模型、准入车道和缓存读取。上游凭据重绑与缓存驱逐需另行取证。首次轮次不能当作
   “可避免的缓存丢失”；`warm_to_cold` 也只是现场 census，不是 cache reset 的因果证明。
5. `scripts/cpa_natural_traffic_audit.py --ssh-profile bwg --hours 24` —— 分 lane 的压力画像。

这些工具不可互相替代：**绿灯不代表上游健康，归因全绿不代表配置自洽**。

## 7. 2026-11-30 深审：观测、修复与剩余边界

只读 doctor 于 `2026-11-30T15:39Z` 开始，返回 `DOCTOR_CONTRACT_OK`。
运行镜像为 `v8.1.8-gemini-raw-daily-cap-authiso-sigiso`；受管投影与当时仓库 HEAD
一致。ChatGPT OAuth 1 枚、Antigravity 2 枚；WorkBuddy CN 9 枚、INTL 7 枚均禁用且
插件未安装；Claude OAuth 0 枚、路由退役。本次不恢复退役渠道，不更改凭据、出口或冷却，
不发送生成探针。doctor 的零封禁信号仅覆盖保留容器日志，容器重建会截断该窗口。

24 小时 natural-traffic 审计快照截至约 `15:40Z`（北京时间 23:40）。请求数按
`natural_requests` 计，完成要求协议终态；延迟和缓存使用有对应字段的样本。

| 路由 | 请求 / 完成 | 容量失败 / 其他上游错误 | 缓存读取占输入 | 首文本 p50 / p90（含排队，秒） | E2E p50 / p90（秒） | 输出 tokens/s p50 |
|---|---|---|---|---|---|---|
| ChatGPT / gpt-6-luna | 41 / 23 | 8 / 8 | 36.0% | 8.35 / 27.11 | 5.77 / 40.80 | 41.3 |
| ChatGPT / gpt-6.1-sol | 18 / 9 | 9 / 0 | 64.7% | 8.98 / 17.96 | 19.28 / 99.10 | 20.6 |
| ChatGPT / gpt-6.2-sol | 15 / 5 | 4 / 6 | 37.6% | 21.28 / 21.28 | 20.05 / 27.38 | 11.4 |
| API relay / gpt-6-astra | 431 / 406 | 0 / 10 | 87.0% | 7.55 / 16.11 | 11.28 / 18.93 | 122.4 |
| WorkBuddy / glm-5.3-flash-wb | 699 / 697 | 0 / 0 | 97.6% | 4.77 / 26.75 | 5.52 / 19.63 | 65.0 |

ChatGPT 三行首文本有效样本分别仅 11、2、1 条，WorkBuddy 为 100 条，API relay 为
103 条。工具调用终态不一定有文本，故首文本与 E2E 使用的样本集不同；TPS 是流窗口
估算，不能作为不同模型的公平基准。WorkBuddy 的排队 p90 为 8.97 秒；提高并发需要套餐
与账号预算证据，本次不因长尾直接放宽。其他未完成请求包含客户端断开。
`gpt-6.1-terra` 另有 5 条上游错误，该名字不在当前受管路由中；不据此复活模型。
Antigravity、ZCode、智谱官方套餐、Claude 在该快照没有对应生成样本，性能未验证。

`gpt-6-luna` 同模型续轮候选的加权命中率为 90.6%（13 条），不能由 36.0% 聚合值
推断会话亲和丢失。`gpt-6.2-sol` 同模型候选只有 4 条、命中 44.7%，尚无足够证据区分
压缩、前缀变化、上游缓存驱逐和账号因素。WorkBuddy 的同模型大前缀候选仅 1 条，
97.6% 聚合命中率本身比该单候选更有解释力。6h 亲和 TTL 不保证上游缓存也保留 6h。

本次修复目标：

- developer 状态去重须保留 `A → B → A` 回切。ChatGPT 按前向的当前状态比较，保留
  历史前缀和每次状态变化；其他车道的最新状态即便与 leading prefix 相同，也须覆盖中间 B。
- 流式风险合并允许后到的 `account_restricted` 升级先到的认证失败；两种顺序和逐字节
  分块均应保留封禁原因。旧实现两者都会停流，但会把 TOS 限制误导为重新登录问题。
- `requests.streaming.bootstrap-retries` 从 1 收敛为 0。v8.1.8
  `sdk/api/handlers/handlers_stream.go` 的 `bootstrapEligible` 对若干网络、鉴权和容量失败
  可进入第二次 `ExecuteStream`；quota gate 和 request-stop 能阻止部分情况，不能证明
  所有首字前失败均零重放。`request-retry=0` 与单次调用的凭据上限不能替代该开关。
  代价是首字前失败直接返回，调用端也应禁自动重试并尊重返回等待。

上述修复已在用户后续授权下投影：原子换代、策略 Apply、投影审计、严格 doctor 和
一次 GPT 短请求均通过。详见 [部署证据](../change-evidence/20261130-bwg-cpa-deep-review-projection.md)。
当前达到 `controlled_live`，尚未建立改后长会话自然验收；回滚使用该次事务备份，
不能用 Git 回滚代替远端恢复。

提示词清理按语义层处理：

| 层 | 保留与约束 |
|---|---|
| System / Developer | 保留授权、安全要求和状态变化；仅处理已复现的协议不兼容或明确重复；不要全局删厂商词、工具定义或规则 |
| User | 保留任务、引用、代码和路径；身份句兼容规则不是隐私脱敏，不能保证移除业务数据 |
| Assistant / tool | 保留结果、调用 ID、参数、角色和顺序；工具调用无可见文本不算空回答；不通过改写结果提高命中率 |
| Reasoning | 保持供应商原生签名/加密块与绑定关系；跨模型历史只做已有兼容约束；不伪造签名或用可见摘要冒充隐藏推理 |
| Headers / Metadata | 保留真实客户端协议与会话连续性；跨生态头按已验证作用域过滤，不随机化设备、UA、IP；删除 metadata 前先确认不参与亲和和工具连续性 |

现有兼容策略还有两个有损边界：历史图片在后续 assistant/reasoning/tool-call 项之后
可能被替换成占位文字，跨轮识图追问可能失去原图；user 内引用的身份句也可能被中和，
不能用于要求逐字保真的日志/代码取证。两者属于已有显式策略，本次未扩大或删除该行为。

账号控制优先于清洗：TOS/停用信号停流并人工复核；配额与过载保留模型/凭据/lane
作用域和 Retry-After；使用有界排队、单请求单凭据和已有日上限。正则替换不能改变
服务授权，也没有长期防封证明。第三方 OAuth 桥和 relay 的上游身份不能由 CPA 绿灯证明。
ZCode 的 HTTP 段是 Docker bridge 到宿主 `172.17.0.1:18082`，doctor 确认无公网监听；
仍有宿主/同网段容器的明文边界，不能误写成整段公网明文，也不能视为 TLS。

质量排查应固定任务、模型、effort、输出预算、工具 schema 和上下文，比较正确率、工具
参数有效率、截断率和终态；经授权后才做有限配对试验。本次保留错误样本包括
`Invalid apply_patch tool arguments received from upstream.` 后续包装成 `auth_unavailable`
的 503，以及 `server_is_overloaded`；未查看请求正文。它们说明协议错误与容量错误
需要分别归因，尚不能证明模型替换或质量下降。日志仅保留最新 5 个错误文件。

官方参考（本次读取；API 产品文档不自动适用于消费级 OAuth 桥）：

- [OpenAI prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching)：前缀、最小长度、breakpoint 和保留策略按模型/设置区分；本栈未自动添加新字段或套用 API 计费。
- [Claude prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)：`cache_control` 与模型对应最小长度，5 分钟/1 小时 TTL；不能把 OpenAI 的缓存字段原样塞入 Claude。
- [Claude rate limits](https://platform.claude.com/docs/en/api/rate-limits)：支出上限拒绝可能没有 `retry-after`，重试不能解除限制；需按具体错误判断。
- Gemini 文档入口本次重定向到 [AI Studio caching](https://aistudio.google.com/docs/caching)，未获取足够正文；本次不据此对 Antigravity 的隐式/显式缓存作兼容承诺。
- [CLIProxyAPI v8.1.8](https://github.com/router-for-me/CLIProxyAPI/tree/v8.1.8)：本地只读参考 HEAD `dbe641f286a489ecb39e3c041c554371e6add864`，用于核对 bootstrap 重放路径；不执行外置仓构建或变更。
