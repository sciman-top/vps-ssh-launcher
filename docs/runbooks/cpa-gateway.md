# bwg CPA 公网网关运行手册

本页聚合 CPA（CLIProxyAPI）网关的全部运维细节：更新器策略、健康探针、
doctor 门禁、guardrails 入口与应急开关。README 只保留定位与边界；本页是
操作细节的唯一展开处。风控事件的分级处置见
[cpa-ban-throttle-incident-response.md](cpa-ban-throttle-incident-response.md)，
凭据生命周期见 [cpa-oauth-failure-recovery.md](cpa-oauth-failure-recovery.md)
与 [cpa-oauth-luna-slot.md](cpa-oauth-luna-slot.md)，冷却滞留见
[cpa-stale-cooldown-recovery.md](cpa-stale-cooldown-recovery.md)，
手动回滚见 [cpa-manual-rollback.md](cpa-manual-rollback.md)。

## 更新事务边界

- `cpa-health.py` 的默认及 CLI 入口使用带生产标记的目录请求。单模型 `generation` 会在任何生成请求前，对缺席的 `glm-5.3-flash` 做一次有界目录等待；普通目录读取不再被误当作生产预检。
- `cpa-auto-update.sh` 在取得维护锁后的 `TERM/INT` 会先恢复已启动的 Compose helper，再核验旧镜像、Compose 文件与本机 `readiness`。helper 已完成或已回收时，`/proc` 消失不能被误判为恢复失败；发送组信号前会复核 Docker 客户端身份。
- `cpa-updater-schedule-check.sh` 按 systemd 显式 `TimeoutStartSec` 优先规则判断有效上限，300 秒随机延迟是启动后的附加延迟。`-Apply` 在最终提交前回读 timer 有效日历、随机延迟和 service 有效启动超时。
- `scripts/proxy_hardening_drift.ps1` 核对 CDN 回环地址、端口、WS、无传输层 TLS、客户端及发布路径，并比较实际加载的防火墙 oneshot unit 和 drop-in，无法从当前规则健康推导重启后的持久化健康。

这些修复改善更新事务可恢复性、检查时序和漂移识别，**不保证**账号长期不封禁、模型不降智或所有网络的长期可用。证据仍按 `repo_verified -> filesystem_projected -> host_loaded -> live_accepted` 分层；本地及投影验证不等于真实客户端的长时验收。

## 流式受控验收

`scripts/cpa_stream_acceptance.py` 对指定本机 sidecar 发起一次 Responses 请求，
不重试、不跟随重定向、不使用环境 HTTP 代理。`--manifest` 指向该监听实例的
真实 manifest；仅从唯一启用的 key 读取凭据，不通过命令行传 key。

```powershell
.\.venv\Scripts\python.exe scripts/cpa_stream_acceptance.py --manifest $manifestPath --port 10909 --model gpt-6.2-astra
# 上一请求结束后，才单次验收基线
.\.venv\Scripts\python.exe scripts/cpa_stream_acceptance.py --manifest $manifestPath --port 10909 --model glm-5.3-flash
```

当前机器选择的是 Cockpit `public_gateway` 车道，两个本地侧车端口均不运行。
这时省略两个本地入口参数，复用 `[model_providers.codex_local_access]`
现有的 `base_url` 与 token（只从 `config.toml` 内存读取，不打印）：

```powershell
.\.venv\Scripts\python.exe scripts/cpa_stream_acceptance.py --model gpt-6.2-astra
# 上一条结束且结果为 PASS 后，才单发：
.\.venv\Scripts\python.exe scripts/cpa_stream_acceptance.py --model glm-5.3-flash
```

公网模式只接受 HTTPS；sidecar 模式必须同时提供 `--manifest` 与 `--port`，
公网模式则两者都不提供，不能混用两种入口。结果中的 `request_id` 只用于和
admission journal 关联，报告不含完整 URL、
路径、token 或模型正文。Cockpit 当前车道是 `public_gateway` 时，`10909` 无人
监听是预期状态，不是失败。

`STREAM_ACCEPTANCE` 为 PASS 且退出码 0，要求 HTTP 200、合法 SSE/JSON、非空
`response.output_text.delta`、预期短文本与成功 `response.completed`，期间没有
error/failed/incomplete。记录响应头、首事件、首文本与 completion 的独立时间；
短输出不构成持续 token 吞吐基准。默认 240 s 总期限包含排队与生成，超时返回
非零。此入口只证明受控请求，不代替 Desktop 完整回合或长期稳定性验收。

## 入口与部署形态

`scripts/cpa_bwg_guardrails.ps1` 是只针对 `bwg` 的 CPA 风险收紧入口，默认
只读；它不会连接或修改 `zz`。部署形态固定保留公网 Nginx TLS 入口和随机
capability path，不改成 SSH tunnel、VPN 或仅内网监听：宿主机通过 Compose 将
CPA 发布为 `127.0.0.1:8317`，Nginx 对外监听 `8443`；容器内 `config.yaml` 的
`host: 0.0.0.0` 是让 Nginx 经容器端口访问的预期值，不等于宿主公网暴露。

```powershell
# 默认：严格 doctor（契约失败返回非零）
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg
# 只观察未收紧的旧状态（终判为 DOCTOR_CONTRACT_OBSERVE_OK /
# DOCTOR_CONTRACT_OBSERVE_FAILED，不退出非零）
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg -Observe
# 本地投影预检：不读取 provider 环境或真实凭据，不连接或写入远端
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg -AuditProjection
# 确认影响和回滚后的单机 apply
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg -Apply
# 随机路径轮换（怀疑泄露时，非常规步骤）
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg -RotatePath
# 应急登出：唯一的凭据销毁入口（不可逆）
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg -DeactivateOAuthLuna
# 可逆隔离 / 恢复 OAuth lane（流量闸门，不销毁凭据、不重置配额）
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg -QuarantineOAuthLuna
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg -RestoreOAuthLuna
```

`-AuditProjection` 必须单独使用，在私有临时目录以惰性占位值渲染模板，检查
源文件 UTF-8/LF 字节、占位符、Shell/Python/JSON 语法与清理；它只证明本地
文件投影可生成，不证明宿主已加载、受控回放或自然流量验收。渲染后会删除
临时目录；退出码 0 的成功判据是
`CPA_PROJECTION_AUDIT=PASS evidence=filesystem_projection`。

`-Apply`、`-RotatePath`、`-DeactivateOAuthLuna`、`-QuarantineOAuthLuna`、
`-RestoreOAuthLuna`、每日 updater、系统维护、内核维护和通用远端 adapter 共享
`/run/vps-ssh-launcher-maintenance.lock` 的 `flock -n` 互斥：锁被占用时立即
拒绝，不排队等待，也不产生部分写入。

## CPA 出站代理与管理查询

本节指 CPA 容器访问上游的代理，不是浏览器/Claude Code 的代理，也不是 Nginx
入站转发。上游维护者在 [#6395](https://github.com/router-for-me/CLIProxyAPI/issues/6395)
明确：`HTTP_PROXY` / `HTTPS_PROXY` 不是 CPA 支持的代理配置入口。部分模型请求
偶然继承 Go 默认 transport 的环境代理，不能保证管理接口或自定义 transport 同样继承。
管理侧 `api-call`（包括部分额度查询）未选中显式代理时直接连接，忽略环境代理。

`v8.0.29` 的 [管理接口实现](https://github.com/router-for-me/CLIProxyAPI/blob/v8.0.29/internal/api/handlers/management/api_tools.go)
仍有此行为；[v8 配置转换](https://github.com/router-for-me/CLIProxyAPI/blob/v8.0.29/internal/config/config_v8.go)
将旧全局字段 `proxy-url` 映射到 `requests.proxy-url`，canonical 字段存在时优先。
确有合法出站代理需求时，先核对运行版本、容器实际加载的配置、凭据覆盖与请求覆盖，
不要只设置容器环境变量。代理地址可能含认证信息，检查只输出是否配置，不打印值。

没有出站代理需求时，无须为了“出口一致”新增代理。本仓 provider transport override
受 `cpa_policy.py` / apply 拒绝，不能照搬 issue 向 provider 块添加 `proxy-url`；改变
出口策略须独立评审、备份与回滚。未读取 auth 文件时，不宣称已排除全部凭据级覆盖。
源码与配置检查只证明选择规则，不证明实际出口、账号资格或防封效果；不要通过携带
真实凭据的额度查询或生成请求来测出口，需复现时使用本地假上游和无效测试凭据。

## 更新器策略（cpa-auto-update.sh）

受版本管理脚本为 `scripts/remote/cpa-auto-update.sh`，部署到
`/opt/cliproxyapi/auto-update.sh`，由 `cliproxyapi-update.timer` 每日 UTC
04:00–04:30 调用（2026-09-18 起从每周改为每日：候选 72h 成熟期是真正的节拍
门，让成熟版本最多晚一天收编）。要点：

- 默认执行更新；无成熟候选时只做本地 readiness 与最近 24 小时刷新失败标记
  检查，不发送 provider generation。`bash /opt/cliproxyapi/auto-update.sh
  --check` 仅检查候选并写既有更新日志，不修改服务，也不清理文件。
- 候选必须同时存在于官方 GitHub release 和 Docker Hub，并在两处均满 72
  小时；默认仅在当前 major/minor 线内选择最高 patch。minor/major 升级均需
  先做独立评审和 canary：发现成熟候选时仅写 `MINOR_CANDIDATE available=<tag>`
  或 `MAJOR_CANDIDATE available=<tag>` 日志（doctor 的 timer 段会带出），不做
  任何升级动作。不因更新鲜版本存在而跳过成熟版本，不降级。
- 2026-11-02 的 `v8.0.48 -> v8.0.50 -> v8.0.51`（后者插件 0.9.84 不变，
  隔离加载证明 ABI 兼容）与 WorkBuddy `0.9.82 -> 0.9.84`
  是用户当次明确授权的联合 canary，不改变上面的每日成熟候选规则。新插件
  带现有账号保护、字符串化 11-128 冷却修复与 auth operator-field 回填；
  （历史）doctor 的 `==workbuddy-version==` 曾锁定 `0.9.84`；2026-11-17 起该门钉定双插件 `workbuddy-provider 0.21.27 + workbuddy-ai-provider 0.1.40`，且拒绝 legacy `workbuddy.so` 残留。
  该门禁只读注册日志（168h 覆盖），不能证明请求层行为。
- 2026-11-03 的 `v8.0.51 -> v8.0.52`（插件 0.9.84 不变，隔离加载证明 ABI 兼容；
  同窗配对双 antigravity aicode re-login，runbook aicode 节闭环）同为用户明确
  授权的人工联合 canary。升级后 compose 现役=最高成熟候选，每日 updater 回到
  "无候选" exit 0 路径（候选在前的每日 77 deferred 态消失）。
  [台账](../change-evidence/20261103-bwg-cpa-v8052-antigravity-reauth.md)。
- 2026-11-04 的 `v8.0.53 -> v8.0.54` 与 WorkBuddy `0.9.84 -> 0.9.85`
  （上游插件 `v0.8.93`）是用户明确授权的联合 canary。宿主修复 Codex input item
  ID 清洗、pluginhost 热重载 quiesce/usage replay、Antigravity 模型发现与
  cached modality usage；插件把既有 priority reclaim 收编为显式
  `scheduler_priority_reclaim: true`，并在重注册后自动补取 credits guardrail
  快照。无登录/scope 变更，未重授权任何凭据；本地 priority patch 退役。
  [台账](../change-evidence/20261104-bwg-cpa-v8054-plugin-0985.md)。
- 2026-11-07 的 `v8.0.55 -> v8.0.58` 与 WorkBuddy 官方件收编（`v0.8.95`，
  WorkBuddy `0.9.87`，`.so` SHA `b2b80c06…`）是用户明确授权的联合 canary。
  宿主 32 commits 审阅无登录/scope/凭据迁移；conductor 将 terminal response
  归 request-scoped（不再驱动凭据轮换）。v8.0.58 起 OCI 多架构 index 发布，
  digest 钉定须随 tag 拉取回读（index digest ≠ amd64 叶子 digest）。
  同窗前置闭环：WorkBuddy 6008 "Credits exhausted" 计费误分类修复部署
  （pin → `541e5b9e…`）与 stale `retry_window_review_required` 持扣释放
  （drain 契约取代入口 503 盾）；swap 预检对齐 doctor 权威语义（磁盘
  `unverified_request` + live hold=none 为 write-ahead 镜像放行）。
  [宿主台账](../change-evidence/20261107-bwg-cpa-v8058-host-swap.md)、
  [6008 台账](../change-evidence/20261107-bwg-workbuddy-6008-credits-hold.md)、
  [收编台账](../change-evidence/20261107-bwg-workbuddy-0987-official-adoption.md)。
- 2026-11-07 晚的 `v8.0.58 -> v8.0.59` 与 WorkBuddy `0.9.87 -> 0.9.88`
  （`v0.8.96`，`.so` SHA `6b2b2284…`）同窗完成，同为用户授权联合 canary。
  宿主 11 commits 无 ABI 变更，正面向：claude/codex prompt-cache 保留、
  antigravity 多段 reasoning 保全、codex refresh 防重放；插件 0.9.88
  （issue #77）仅冷却清单/清除/面板观察面。同窗根治 wb 裸 429 车道锁
  （通用限频族改走容量梯子，admission pin → `57be26b5…`，stale 持扣
  同事务释放），并按 doctor 排序契约把 3 个 legacy 裸名 CN 凭据改名为
  `workbuddy-tier2-`（改名前逐文件断言 `auth.domain`，INTL→CN 顺序恢复）。
  [窗台账](../change-evidence/20261107-bwg-cpa-v8059-window.md)。
- 2026-11-08 的 `v8.0.59 -> v8.0.61` 与 WorkBuddy `0.9.88 -> 0.9.89`
  （`v0.8.97`，`.so` SHA `f2c678ff…`）同窗完成，同为用户当次授权的人工联合
  canary。**这一代不能只换镜像 tag**：运行时二进制是从
  `/opt/cliproxyapi/CLIProxyAPI-patched` bind-mount 进容器的本地 fork 构建
  （官方 tag + Gemini raw-reasoning 补丁），必须与镜像、插件在同一事务里一起换装，
  否则新 tag 下仍跑旧代码。上游 24 commits 含整族 SIWC 修复（恢复期不误判掉号、
  遵守续期窗口、deferral/expires_in 加固）与 `session-affinity-rebind-on: never`
  （可选，本栈仍为 `quota`）；区间无 prompt-cache 改动。插件 0.9.89 把模型级
  500/11134 记入 #35 冷却表。事务模板同时修掉四类缺陷：只 trap ERR 导致 `exit`
  不回滚、单点就绪采样、`pipefail` 下 `docker logs | grep` 的 SIGPIPE、只改
  bind-mount 时 `up -d` 不 recreate。见
  [v8.0.61 台账](../change-evidence/20261108-bwg-cpa-v8061-wb0989-gemini-raw.md)。
- 镜像固定 tag + digest；文件锁避免重叠执行。更新前只读检查备份根目录不是
  软链接、权限为 `700` 且文件系统至少保留 2 GiB 可用空间；异常即拒绝更新。
- 自动更新器在发现 `/CLIProxyAPI/CLIProxyAPI` bind-mount 时以 exit 77
  `RUNTIME_BINARY_CANARY_REQUIRED` 暂缓镜像更新；该状态必须走镜像、fork 二进制
  与插件的联合 canary，避免只换 tag 却继续运行旧 fork。
- 自动更新备份且只回滚它实际修改的 Compose 镜像声明，绝不删除、覆盖或回放
  auth 凭据文件。OAuth 刷新可在候选镜像运行期间轮换 token，凭据快照只能作
  为受控人工灾难恢复输入（见 [cpa-manual-rollback.md](cpa-manual-rollback.md)），
  不属于自动镜像回滚。
- 更新前用单个代表性非 OAuth 路由（`glm-5.3-flash`，走官方 GLM Coding
  Plan）做低频生成检查，失败则暂缓；OAuth 登出期间 Luna 目录不完整，显式
  Luna 检查自动按 exit 10 暂缓，不误报本地故障。更新后本地契约失败回滚并
  确认旧服务就绪；暂时上游失败只做本地 readiness 复验，不重复发送生成请求，
  保留本地就绪镜像并以 exit 10 报未验收。
- 更新流程在排它 drain（`requests.lock` 排它 flock）之后、改写 compose 之前
  采集 lane-hold 基线，容器重建且验收通过后做差分：仅当**本次重启期间新出现**
  的 durable hold（chatgpt/workbuddy/antigravity；claude 墓碑惰性不计）才以
  exit 10 报 `UNVERIFIED` 并保留镜像；既有 hold 归 `==lane-hold==` doctor 门禁，
  不归本次更新。镜像本身已验证，不回滚，处置走下文 OAuth 持久化风险状态的人工
  恢复（2026-10-21 第二案）。
- v8.0.50 引入的 per-api-key connection pool 是 opt-in；OAuth 凭据不会经
  该开关复用连接，Antigravity 的独立 pool 继续使用现有配置。不得为了压低
  TTFB 或提高缓存命中率盲目启用；它改变的是连接生命周期，既不是缓存键，
  也不是账号配额或风控豁免。
- 手动 canary 契约：`outputs/deploy-cpa-*.sh` 必须逐字复制 updater 的
  traffic-guard drain 块（`verify_traffic_guard` + `requests.lock` 排它 flock，
  置于 `MUTATED=1` 之前）并包含重启后 lane-hold 差分检查。只凭 healthz
  `inflight:0` 空闲快照放行，就是 10-21 v8.0.38 canary `unverified_request`
  hold 的直接根因（idle 快照之后、重建之前溜入在途流）。monthly apt 维护的
  daemon 弹跳无 drain 可言，容器恢复后只做 hold 检测日志
  （`lane-hold-state-after-maintenance`），执法同样归 `==lane-hold==`。
  启用原生插件（workbuddy `.so`）的宿主升级是联合 canary：脚本须钉定在役
  插件构建的 SHA-256 并在容器重建后断言插件注册行，注册缺失按本地契约失败
  回滚（timer 对插件宿主一律 exit 77，人工 canary 是唯一 sanctioned 路径；
  v8.0.39 canary 首次执行，2026-10-22）。
- 重启纪律（drain 契约适用面）：**任何**会切断在途流的操作——CPA 容器
  restart/recreate、`systemctl restart cpa-admission`——都必须先取
  `requests.lock` 排它 flock、断言 healthz `inflight:0/pending:0`，重启后做
  lane-hold 差分。sanctioned 路径三件：updater/canary 事务（2026-10-22 起）、
  guardrails `-Apply`（2026-10-24 起自带同款 drain），手动重启一律走
  `outputs/cpa-guarded-restart-20261024.sh`（container/admission/both，含
  差分与 refusal 退出码）。无 drain 的重启会在途流被切 + write-ahead 锁存
  `unverified_request`（10-20 ladder、10-21 canary、10-24 04:03Z 手动重启
  三案；第三案 14 分钟 403 窗口，取证见同日 hold-release 台账附录——canary
  契约本身无罪，切断来自未走契约的重启路径）。2026-10-31 起该竞态的后果已由
  admission 启动 stale 标记自动清除兜底（90s 有界复核窗，见「人工恢复」节），
  drain 纪律仍是第一道防线，勿因兜底存在而省略。
- 目录瞬态 `408/429/5xx` 只做一次请求并立即停止；只有 HTTP 200 但模型仍在
  注册时才允许最多两次短间隔复验，避免健康检查自身放大 provider 限流。
  单模型 `generation` 在消耗真实额度前另做目录重读，最多等待
  `CPA_HEALTH_PREFLIGHT_WAIT_SECONDS`（默认 30 秒，仅允许 0/15/30/45/60）；
  仍缺席时返回 `UPSTREAM_UNAVAILABLE` 且不发 generation。显式全路由矩阵
  继续保留原有探针范围，最多 30 秒复核必需的目录成员；OAuth 仍需显式
  `CPA_HEALTH_INCLUDE_OAUTH=1`，不会因目录复核自动打开。
  无新版本时不做 Luna generation；解除先前 `UNVERIFIED` 状态由人工显式执行
  一次低频探针。更新器不自动调用 `relay-soft`，每日无候选路径不会发送
  Luna/Sol/Terra/Astra generation。
- 日常 updater 路径把 `*-from-v*` 与显式登记的手动事务备份各保留最新 8 份；
  文件系统可用空间低于 8 GiB 时，事件事务家族收紧为最新 4 份。手动事务目录
  还须至少存在 168 小时。BuildKit 缓存只在
  `/opt/cliproxyapi` 剩余空间低于 4 GiB 时清理，命令限定为
  `docker builder prune --force --filter until=24h`；空间充足、清单读取
  失败或 prune 失败均正常返回并留下 `DISK_HYGIENE` 日志。
- fork 重建只用到钉定的 `golang:1.26.10-bookworm` 和对应源码树。源码树与
  `/root/wb-0987-go-cache` 保留最近 168 小时；之后只有同名 checksum 文件逐字
  校验通过，且 `docker image save` 生成的工具链归档摘要一致，才删除这两个目录。
  归档位于 `/opt/cliproxyapi/source-archives`，源码为 tar、工具链为 `.oci`；已有
  但损坏的归档不覆盖，仅报 `DISK_HYGIENE`，需要人工核对并重新生成。
  Docker 删除后可用正常的 `docker pull`（或这份归档）恢复镜像；源码树保留
  对应 tar 摘要。归档目录、链接、摘要读取或保存失败时一律保留。
- 源码与工具链归档都满七天且摘要当前有效，才释放输入。失败导致保留的旧
  归档不计为新的七天窗口；重新生成的归档会重新起算。归档文件是第一层恢复
  依据，仍须另行演练恢复并确认新归档可用。摘要和归档是“可恢复材料”，不等同
  于恢复成功或 CPA 的运行验收。
- 镜像删除在每日本地维护阶段与更新、重启及本地验收均成功后执行；上游
  不可用、验收失败或回滚路径不删除镜像。受保护集合包括当前运行镜像、
  最新 8 个带完整回滚记录的 `*-from-v*` 目录所记录的 image ID、全部 fork
  仓库镜像。手工事务目录不会占用这 8 个回滚名额；回滚记录缺失或损坏时延期
  镜像清理。删除目标必须由
  `docker image ls --no-trunc` 返回完整 ID，并通过 `image inspect` 复核仓库、
  创建时间和完整 rootfs；短 ID、未知/不完整层、仓库不匹配及 Docker 拒删
  一律跳过。删除失败、Docker 不可用或备份身份无法读取只记日志，不阻断
  每日 readiness，并由下一轮重新判定。
- newest-8 全局镜像保护与超窗家族备份的权衡已定案（2026-11-11）：可重拉的
  eceasy 代际丢镜像可按 digest 回补，fork 仓库镜像整体受保护，故超窗备份
  仅剩目录档案属可接受状态，不再按家族扩大镜像保护集。手动事务备份家族
  清单以 `RETENTION_BACKUP_PATTERNS` 为准；2026-11-10 事故一次性家族
  `*-raw-thought-*`、`*-accesskey-*`、`*-connpool-*`、`*-stale-doctor-copy-*`
  已显式登记，防止同类目录再次永不过期。
- 错误请求转储（`auth/logs/error-*.log`）按 24 小时保留期单独清理
  （`PRUNE scope=error_dumps`），防止积压重复 2026-09-17 那种 doctor
  读取超时。凭据、账号记录、有效配置、admission 风险状态、插件二进制与
  插件配置，以及无法确认归属的卷或镜像，均不进入自动删除候选；
  `--check` 模式和人工回滚窗口也不执行清理。
- 月度系统维护完成包升级和 30 天 journal 轮转后，仅在 Docker 可用且维护
  尚无失败时执行上述孤儿构建容器判定；月度维护不删除 CPA、fork 镜像或
  BuildKit 缓存，也不清理账号、插件、配置及卷。受控孤儿清理运行前不替代
  备份，实际远端执行仍需独立投影与验收。
- 部署后的受控演练使用隔离临时日志与 Docker 替身，验证完整容器 ID、停止
  状态和镜像缺失门槛；不删除 `cli-proxy-api` 运行容器。容器引用镜像时
  Docker 本身也会拒绝 `rm`，演练不通过强制删除绕过这一约束。首次真实的
  月度“包升级 → 清理 → 复验”只有在下一次受控维护窗口或 12 月定时运行
  后才算实战验收，部署和语法检查不能代替该验收。
- 仅 `cpa-wb-failover-build`、`-v2`、`-v3` 三个已确认的构建容器参与
  孤儿判定：必须停止，容器 ID 为完整格式，且其镜像已确认不可读取时才删除
  容器；镜像是否仍存在作为保守辅助判断，Docker 的引用保护仍是最终约束。
  其他容器、运行中的构建容器和仍有镜像的容器都保留；这里不删除卷，也不按
  “名字像临时目录”猜测其他对象。
- updater 每次运行把 `auth/logs` 修复为 `0700`、保留的错误转储修复为
  `0600`；strict doctor 和 `-Apply` 读回时阻断权限漂移。权限修复不读取或
  打印转储正文。任何 provider 探针前若无法收紧上述权限，以 `SECURITY_BLOCK`
  拒绝本次探针/更新，不以 warning 继续。
- `config.yaml` 含全部 provider 明文 API key，strict doctor 现在也对其
  fail-closed（`config-permissions=owner-only`，即除属主外无任何读写位）；
  此前它只被 `stat` 打印、从不参与门禁。

### 定时器时隙拆分（2026-11-20）

本机 04:0x–04:3x UTC 有四个后台事务：updater（本 timer）、月度系统维护
（04:10）、xray 内核周更（04:20）、sing-box 内核周更（04:30）。四者共用
`/run/vps-ssh-launcher-maintenance.lock`，而 updater 取锁是 `flock -n`
（不等待），所以它每日 04:00 起跑后落在谁的窗口里，决定了当天更新到底跑没跑。
实测 2026-11-19T04:13:29Z 的 `DEFER: no-update readiness failed; image unchanged`
对应 v8.0.78 已进入 72h 成熟窗的那一天，判定来源是锁而不是上游。

- 投影：`-Apply` 现在只改写 `cliproxyapi-update.timer` 的
  `[Timer]` 段（`OnCalendar=*-*-* 04:00:00`、`RandomizedDelaySec=300`），
  其余行原样保留；备份与回滚同交易（`$BK/cliproxyapi-update.timer`），
  `daemon-reload` 之前完成写入，rollback 标记 `updater_timer_slot_split`。
- 抖动上限 300s；systemd `TimeoutStartSec=40min` 是整个更新与恢复事务的
  fail-stop，不是六条可选项的时间加总。updater 的 `AUTO_UPDATE_BUDGETS`
  分别约束 pull 600s、Compose 180s、启停 45s、恢复 30s、Docker kill grace
  15s、健康请求 120s；这些单项硬限才是卡死调用的主要止损点。40min 为可选
  重试和恢复留出总边界，但不承诺所有重试都必然能在 2400s 内执行完；超限时
  由 `TimeoutStartSec` 发出 `SIGTERM`，updater 延迟信号并在已验证的回滚边界
  退出，恢复不了则以 `ROLLBACK_FAILED` / `manual_recovery_required=true` 留痕。
  40min 也不是 04:00–04:30 重叠窗口的放宽：updater 拥有独立的 04:00 锚点，
  其他维护任务分别在 04:10/04:20/04:30；宿主若额外运行同期任务，仍需以共享锁
  与 doctor 的 `RUNNING/BUSY` 证据判断，不能宣称从不重叠。
- doctor 新增 `==updater-schedule==`（`scripts/remote/cpa-updater-schedule-check.sh`，
  `--status` 只读模式始终退出 0）：打印四个锚点、抖动、start 预算与
  compose/容器前提的判定行。**它是决策读数而不是硬门**：doctor 在 `-Apply`
  之前运行，硬门会在每次投影变更时先失败、挡住安装拆分的那次事务；
  严格性留给 `==projection-drift==`（现场 timer 与提交内容不一致才算漂移）。
  它只证明调度面，不证明某天的更新真的执行过。
  预算读取按 `EffectiveTimeoutStartUSec`（systemd 支持时）与每单元
  `TimeoutStartUSec` 交叉核对，不把缺失的 Effective 属性当成 0，也不把
  manager 默认替代一个明确 40min 的单元。显式值与 Effective 不一致、或两者
  都读不到时 fail-closed；同时输出每项声明、其中最大单项和声明完整性，不以
  六项（合计 990s 的单腿上界）代替实际事务耗时。40min 是保守整体 fail-stop，
  实际耗时仍须从 updater 状态与日志判定；04:00 启动后到 04:10 月度维护前，
  不得把“所有可选重试都能跑完”当作前提或承诺。
- `==timer==` 同时输出 `timer_on_calendar`、`timer_randomized_delay` 与
  `timer_last_triggers`（最近触发），供人工判读拆分是否生效。

### CN 车道 INTL 凭据暗置（2026-11-20）

`workbuddy-ai-provider` 插件自 2026-11-17 起关闭暗置（不得注册），但它的 7 份
auth 文件一直保持启用：插件周期余额扫描仍会读它们，余额耗尽时上游回裸 429
（24h 窗口内实测 6 次 `passthrough/gemini-4-neon-xhigh` 之外唯一一类 429 面）。
现在：

- `-Apply` 把 `auth/workbuddyai-*.json` 的 `disabled` 就地改为 `true`
  （仅这一个键，字节布局与 JSON 键序不变；refresh 物料从不读取或改写），
  事务前快照到 `$BK/intl-auth/` 并按原名回滚。
- 前置条件与回读都走 `cpa_policy.py count-intl-disabled`：投影前的
  `cpa_policy` 没有该动词即 `REFUSE intl_disabled_counter_unavailable`；
  文件数大于已禁用数即 `REFUSE intl_disabled_expectation_partial`；
  写入后计数不一致即 `ROLLBACK intl_auth_disabled_readback`。
- strict doctor 的 `==workbuddy-config==` 段输出
  `workbuddy-intl-auth-files` / `workbuddy-intl-auth-disabled-guard`：
  期望值未投影时降级为 `READOUT_ONLY`（首次部署的自举窗口），一旦武装，
  任何重新启用的 INTL 凭据即 `workbuddy-intl-auth-enabled=PRESENT` 漂移。

## 版本与字段语义基线

当前 BWG fresh doctor 的运行版本以主机实际镜像 tag/digest 为准（字段语义
基线是 [CLIProxyAPI v8.0.2 官方配置](https://github.com/router-for-me/CLIProxyAPI/releases/tag/v8.0.2)，不代表当前运行版本）。CPA
**关闭** `codex.stream-bootstrap-buffering`（`false`，`stream-bootstrap-timeout`
固定为 `"0"`）。开启该开关时 CPA 会把下游响应头一直扣到上游开始生成为止：
2026-09-28 实测每轮 `gpt-6-luna` 的首字节要等 9.4–10.3 秒，之后整个握手
一次性爆出（分块间隔 p50=0ms），客户端在这段时间里看不到任何字节。关闭后
握手随上游首个事件立即下发，客户端立刻能看到流存活，模型推理时间不再被
误读成网关卡死。该开关原本换来的过载分类在本机是冗余的：Codex 凭据池只有
一个账号（`auth/` 下唯一 `*-plus.json`，没有可切换的凭据），而
`cpa-admission` 自己就能在 HTTP 200 响应体内识别 capacity marker —— 实测
6 小时 13 次 `status=200 capacity=true` —— 并据此打开对应 lane 熔断。关闭
后流内过载仍按流语义交给客户端，lane 冷却与 `Retry-After` 契约不变。
（v7.3.17 与 v8.0.2 的 bootstrap 实现逐字节同构，该结论与镜像版本无关。）

公网 gateway 同时固定校验 `client_max_body_size 32m`、
`client_body_buffer_size 2m`（2026-11-22 由 `128k` 同步提升，覆盖 200K–320K 上下文请求避免频繁落盘临时文件）、SSE `proxy_buffering off` 以及 300s 读写
超时；`cpa_safe` 日志格式末尾追加 `upstream_header_time=$upstream_header_time`，
该字段测量 Nginx 收到上游响应头的等待时间，不等于首个 SSE 事件或首个文本
delta 的延迟；`upstream_time` 包含 admission 等待与上游响应过程，也不能独立
定位模型生成耗时。首字与文本间隔需要在客户端解析 SSE 后测量。新字段追加在末尾，
避免移位 `bytes=` / `limit_req=` 等既有解析锚点。这些参数用于避免大请求或
流式响应在传输层被截断或反复落盘缓冲，不能替代 provider 账号/模型级配额
控制。Compose 侧为容器 stdout 日志固定
`json-file` 轮转（`max-size=32m`、`max-file=3`），doctor 会校验其生效；
镜像内无有界轮转属上游默认，依赖该显式配置。

入口限流自身也是受校验的契约：doctor 断言 `limit_req zone=cpa_rl burst=10;`
指令在位（`gateway-per-ip-rate-limit=OK`），而不只是 `limit_req_zone` 声明和
日志里的 `limit_req_status` 变量；本地节流必须回答 `429`
（`gateway-throttle-status=429`），因为 nginx 默认的 `503` 会让自伤限流与上游
过载在状态码层面无法区分，也让客户端收不到退避信号。2026-09-09 已设置 429，
但直到 2026-09-26 才纳入版本化契约：`-Apply` 缺失即就地补齐并回写校验
（`ROLLBACK gateway_throttle_contract`），strict doctor 缺失即 fail-closed。

## CPA 流量分配与账号暴露边界

> [!IMPORTANT]
> **有入口限流 ≠ 有账号配额保护。** 本节说明两者的语义边界，避免将服务端
> 节流误读为 provider 配额的替代品。

### 入口限流的实际作用

公网 nginx 入口限流（`limit_req zone=cpa_rl burst=10 rate=10r/s`、
`limit_conn cpa_cc 20`）是**本地 per-client-IP 保护**，对抗的是：

- 单个客户端 IP 的突发请求放大
- 本地端口耗尽 / upstream 连接堆积

> [!IMPORTANT]
> **为什么是 20（2026-10-02 上调；2026-10-22 复核）。** 连接预算按当时的
> 三条 lane 持有上限定为 `20`（OAuth `2+4=6`、GLM `3+4=7`、DeepSeek `3+4=7`）。
> 2026-10-11 DeepSeek lane 退役，随后新增 Antigravity（`2+4=6`）与 WorkBuddy
> （CN、INTL 各 `1+4=5`），现役五条 lane 的理论单 IP 持有上限为
> `6+7+6+5+5=29`，因此 `20`
> 现在是**低于理论上限的保守 per-IP 连接闸**（当前 access log 中
> `limit_conn=REJECTED` / `limit_req=REJECTED` 均为 0，无实际误伤样本）。
> 旧值 `6` 与中间值 `12` 都曾在四会话自然流量中被撞满；被 admission 排队的
> 请求在等待期间**一直占着 nginx 连接**，而每个 Desktop 会话还会打开辅助
> response/model 连接。调高到 24 属入口并发参数变更，须按维护窗口与
> change-evidence 单独评审，不在普通审查里顺手改；`20` 仍是有界保护，并非无界。
> 判据：`limit_conn=REJECTED` + `upstream_status=-` + `request_time<1s`。

被本地限流器拒绝的响应是 `429`，并带 `Retry-After: 1`：

```nginx
map "$limit_req_status:$limit_conn_status" $cpa_throttle_retry_after {
    default "";
    "~REJECTED" 1;
}
...
add_header Retry-After $cpa_throttle_retry_after always;
```

要点：

- 这个 `map` 只在 `$limit_req_status` 或 `$limit_conn_status` 为 `REJECTED`
  时给出非空值；nginx 对空值的 `add_header` 不会发出该头，因此
  `200`/`401`/`404` 与**上游透传的 `429`/`5xx` 都不会被伪造或覆盖**。
- `1` 是下界而非预测：`burst=10` 配 `10r/s` 时被拒的槽位约 1s 内回补，并发
  拒绝则随任一在途请求结束而解除。客户端仍应按自身退避策略处理。
- `add_header` 写在 **server 级**。这是安全的**前提**是文件内没有其它
  `add_header`：nginx 的 `add_header` 不做叠加继承，内层只要声明一个就会顶掉
  继承来的整组头。新增任何内层 `add_header` 时必须同时把这一行搬过去。
- strict doctor 用 `safe-throttle-retry-after=OK` 与
  `throttle-retry-after-map-count=1` 冻结该契约（既要求头存在，也要求它由
  throttle-status map 作用域约束，而不是无条件加）。

**受控压测验收**（可重复；必须用有效 key，否则 20 次 401 会触发 fail2ban
自伤封禁）：

```bash
# 从 VPS 本机对公网入口突发 60 个已认证 /v1/models 请求
# 期望：混合 200 与 429；429 全部带 Retry-After: 1，200 一个都不带
python3 - <<'PY'
import re, ssl, urllib.request, urllib.error
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import yaml
conf = Path('/etc/nginx/conf.d/cpa-gateway.conf').read_text()
prefix = re.search(r'/([0-9a-f]{16})/v1/', conf).group(1)
key = yaml.safe_load(Path('/opt/cliproxyapi/config.yaml').read_text())['api-keys'][0]
url = 'https://127.0.0.1:8443/%s/v1/models' % prefix
ctx = ssl._create_unverified_context()
def one(_):
    req = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + key})
    try:
        with urllib.request.urlopen(req, timeout=15, context=ctx) as r:
            return r.status, r.headers.get('Retry-After')
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get('Retry-After')
with ThreadPoolExecutor(max_workers=24) as pool:
    out = list(pool.map(one, range(60)))
print('codes', dict(Counter(str(c) for c, _ in out)))
ra = {}
for code, value in out:
    ra.setdefault(str(code), set()).add('none' if value is None else value)
print('retry-after', {k: sorted(v) for k, v in ra.items()})
PY
```

2026-09-26 实测：`codes {'200': 12, '429': 48}`、
`retry-after {'200': ['none'], '429': ['1']}`，窗口排空后单次请求
`CONTROL_STATUS=200` / `CONTROL_RETRY_AFTER=none`。

它**不能**代替 provider 的账号/模型级配额，原因如下：

| 维度 | 入口限流实际控制的 | 入口限流不控制的 |
|---|---|---|
| 作用粒度 | 每个客户端 IP | provider 账号、OAuth 订阅、Coding Plan 余额 |
| 计数依据 | nginx `$binary_remote_addr` | provider 侧的请求计数、token 消耗、日配额 |
| 对象 | 从 VPS 公网入口进入的流量 | provider 直接返回的 429/403/quota 错误 |

### 443 车道的入口契约（Desktop 实际路径）

ChatGPT desktop 走的是 **443**：`fq.sciman.top:443` → xray dokodemo-door
→ VLESS REALITY（`realitySettings.target = fq.sciman.top:33387`）→ nginx
`/etc/nginx/conf.d/subscribe.conf`（`listen 33387 ssl`）。也就是说
`00-cpa-443-http.conf` + `subscribe.conf` 这条 2026-09-30 以「后备车道」身份
上线、repo 此前只按计数容忍的路径，实际是桌面端的唯一入口；8443 车道只服务
直接指向 `:8443` 的客户端。

这条车道的入口限流与传输形态曾系统性落后于 8443 车道：

- `limit_conn cpa_cc443` 停在 `6`（2026-10-02 之前的值），而 8443 已按当时
  三条 lane 的持有预算升到 `20`。2026-10-10 在维护锁下改为 `20`；备份
  `/root/cpa-443-lane-backup-20261010T025311Z/`。
- 未声明 `limit_req_status` / `limit_conn_status`，落入 nginx 默认的 `503`。
  本机 21 并发打该车道限流：修复前 `10×503` 且无 `Retry-After`，修复后
  `10×429` 且 `retry-after: 1`。2026-10-10 修复；备份
  `/root/cpa-443-lane-backup-20261010T025904Z/`。
- 缺 `client_body_buffer_size 128k;`（8443 车道 2026-09-15 已补）。默认
  `8k/16k` 下超过缓冲的请求体会先写进 `client_temp` 临时文件再转发。
  2026-10-10 实测 A/B：同一 40708 字节请求体经该车道发一次，修复前
  `error.log` 出现 1 条 `a client request body is buffered to a temporary
  file`，修复后 0 条；207208 字节仍落盘（与 8443 车道同界）。修复；备份
  `/root/cpa-443-lane-backup-20261010T033221Z/`。

strict doctor 现在按「车道存在才校验」冻结这三点：`gateway-443-lane=OK
conn-budget=<n> body-buffer=<n>`，其中预算与 `cpa-gateway.conf` 的
`limit_conn cpa_cc` 比较、缓冲与同文件的 `client_body_buffer_size` 比较，
都不钉字面量，避免两条车道再次分叉；同时要求
`proxy_buffering off;`、`proxy_read_timeout 300s;`、`proxy_send_timeout
300s;` 三条 SSE 传输指令在位（丢失 `proxy_buffering off` 会让 token 成块
到达，回落到默认 60s 读超时会截断长回合）。车道未投影时输出
`gateway-443-lane=ABSENT`，不新增 fail-closed 要求。车道存在性仍由
`gateway-443-fallback-lane=` 报告。

**该车道的已知残余。** xray 的 REALITY 目标是为自己公网域名新建连接，
nginx 看到的 `$remote_addr` 是 VPS 自身地址，所以这条路径上的 per-IP 限流实际
等价于一个全局桶（`10r/s`、并发 `20`），无法按真实客户端 IP 区分。恢复 per-IP
语义需要改成带 `xver=1` 的 PROXY protocol 回退并让 nginx 用
`proxy_protocol` 接（属 v2ray-agent/xray 配置域），本次未改。另外
`subscribe.conf` 由 v2ray-agent 的 `install.sh` 生成，重装会连带删掉 CPA
location：doctor 的 `random-route-count` 会 fail-closed，需按本文件重建车道。

### ChatGPT Plus OAuth 账号的特殊性

- 整个部署只有**一个 ChatGPT Plus 订阅账号**，所有经由 OAuth lane（`gpt-6-luna` /
  `gpt-5.6-luna` / `gpt-6.1-sol` / `gpt-6.1-terra`，后两名 2026-11-13 随上游
  model_not_found 退役、2026-11-14 上游目录复活实证后恢复）的请求共用同一账号的使用配额与
  风控窗口。
- 入口 `limit_conn` 是 per-IP，允许多个不同 IP 同时打 Luna，**不构成聚合上限**。

### 多账号 / 多 key 的条款与配额边界（2026-10-21 复核）

> 结论先行：**多账号和多 key 不是防风控手段。** 消费级 OAuth 通过第三方网关使用，
> 在 Antigravity 与 WorkBuddy 的官方条款中已被明确限制；OpenAI ToS 也禁止共享
> 账号凭据和绕过 rate limits。技术控制只能降低概率和影响，不能把条款风险变成零。

| 类型 | 官方口径 | 允许用途 | 禁止用途 | 现有控制 | 缺口 |
|---|---|---|---|---|---|
| ChatGPT Plus OAuth | [OpenAI ToS](https://openai.com/policies/terms-of-use/) 禁止共享账号凭据、绕过 rate limits/保护措施 | 个人、单用户、低频；官方桌面/CLI 形态 | 多人共享、转售、pool、多账号轮换、对外当 API 卖 | `chatgpt-oauth` lane、inflight 2、`request-retry=0`、session affinity | 无 per-account RPM/TPM 预算；OAuth 条款风险不可技术消除 |
| Antigravity / Gemini | [Antigravity FAQ](https://antigravity.google/docs/faq) 明确第三方软件访问违反 ToS、可暂停/终止；建议 AI Studio/Enterprise API key；消费级不支持自动化账号切换 | 个人、单账号、低频；迁移官方 API key | 第三方 agent 自动化、账号轮换、headless 批量、用 OAuth 替代 API | `antigravity-oauth` lane、inflight 2、完整 Retry-After、persistent hold | OAuth 本身是条款风险；`sensitive-words` 只是兼容补丁，不是防封控制 |
| WorkBuddy CN/INTL | [WorkBuddy AUP](https://www.workbuddy.ai/document/acceptable-use-policy) 禁止自动化 bot/scraper、逆向、绕过限制、多账号规避、未授权互操作插件 | 个人、单账号、低频；CN/INTL 按合法身份分离 | 多账号 pool、跨 realm 续打、后台 tasks/lifecycle/keepalive 自动化、用插件绕配额；后台自动化唯一例外=CN 幂等签到（2026-10-24 用户授权开启，属风险自担的 carve-out，非 AUP 认可，见[签到台账](../change-evidence/20261024-bwg-workbuddy-cn-catalog-and-checkin.md)） | **BWG 工程现状**：2026-11-08 清点为 7 CN + 7 INTL；这是历史快照，不代表本次重新清点。`scheduler_mode=credits` 粘性选择+故障回退、每凭据 inflight 1。CPA 将 CN 裸名 `deepseek-v4.1-flash` 与 INTL fork 别名 `deepseek-v4.1-flash-intl` 分别送入两个 admission lane 和状态文件；`deepseek-v4.1-flash-sg` 保留为 INTL 第二模型桶，`hy4free` 为 INTL 零成本模型。该 admission 分流不约束插件实际选择的 auth realm，也不保证 per-auth 隔离。OpenCode 兜底槽已于 2026-11-20 整槽退役（用户退订），deepseek 车道回 wb 单腿。此实现不构成 AUP 授权或限流规避许可；doctor 钉定 `credits` 与并发上限。2026-11-28 起 CN lane 目录为四名（`deepseek-v4.1-flash`、`glm-5.3-flash-wb`、`glm-5.4-wb`、付费 `hy4flash` x0.03），INTL 仍关闭暗置；2026-12-22 用户指令再调：摘名 `hy4flash`/`mimo-v2.6-pro`（留墓碑）、`deepseek-v4.1-flash` 外部名更名 `deepseek-v4.1-flash-wb`、开名 `minimax-m3.1-flash-wb`（CN 目录三名），trae lane 同日摘 `mimo-v2.6-pro-trae`、开 `kimi-k3.2-flash-trae`/`minimax-m3.1-flash-trae`；2026-12-24 用户指令开名 `kimi-k3.2-flash-wb`（CN 目录四名；wb 侧 12-22 留置的裸名墓碑解除转钉） | 逆向协议无官方安全阈值；自动回退会触达其他凭据，不是账号保护；CN 用 BWG 美国 IP 属地理差异 |
| API key 渠道 | 官方允许编程访问，但受组织/项目配额、条款与 relay 条款约束 | 每消费者独立 key、最小权限、spend cap、HTTPS、pin model | 多 key 轮换绕配额、明文传敏感数据、用未审计 relay 承载生产数据 | provider 路由钉定、`openai-compatibility` 校验、exclusion 表 | CPA 核心无 per-key RPM/TPM；多 key 可能共享同一组织/项目额度 |

- **多账号放置规则**：一账号一 lane；每账号独立配额、独立告警；不共享、不 pool、
  不做**同请求跨号轮换**（`max-retry-credentials` 有界回退除外）；模型 pin 按各 realm 核准。WorkBuddy 的两个 realm 都 pin 上游
  `deepseek-v4.1-flash`，CPA 用 CN 裸名与 INTL fork alias 拆分入口、admission
  lane 和持久状态；WorkBuddy `credits` scheduler 仍可能在 auth pool 中回退，
  所以这不是 per-auth realm 绑定，也不能保证一次 6008 只来自对应 realm 的账号。
  `selected`/sticky 优先于 round-robin。只有
  合法分离（工作/个人、CN/INTL）才增加账号，不用来“扩容”。当前实际拓扑（2026-11-17 luode0320 插件切换当日
  `auth/` 只读清点：10 × `workbuddy-<uid>.json`（CN，type 改写
  `workbuddy-provider`）+ 7 × `workbuddyai-<uid>.json`（INTL，自
  `workbuddy-intl-` 改名，type 改写 `workbuddy-ai-provider`），
  凭据 token 原地平移、无一重登；2026-11-21 doctor/status 只读清点为
  ChatGPT OAuth 1 个账号、Antigravity OAuth 8 份、WorkBuddy CN 9 份
  （1 份 disabled）、INTL 7 份（全部 disabled/closed_dark），因此
  WorkBuddy 与两条 OAuth lane 的回退边界不同。**账号越多
  不等于越安全**：每个凭据都是独立的账号级风险面，池化只把“单账号被限”的影响摊到
  更多请求上，不改变任何单账号的限流/条款判定。Antigravity 的 8 个凭据共用同一 provider lane：未绑定会话按全局
  `routing.strategy`（现 `round-robin`）分配，会话亲和会继续固定该选择，只有配额、认证、
  模型不支持或永久不可用信号才允许重绑定；轮转发生在**不同请求之间**。本次
  目标将同请求凭据上限降为 `max-retry-credentials=1`，不把失败提示词重放到
  其他消费级账号。WorkBuddy 自动回退
  是当前已部署工程事实，不据此推断符合服务条款或不触发限流。
- **`max-retry-credentials` 语义（易误读）**：本轮目标值 `1` 将每个客户端请求
  限制为单一上游凭据，配合 `request-retry=0`，不会开启额外请求级重试轮次。
  这以瞬时可用性换取不把同一失败提示词和并发突发传播到多个账号；调用方下一次
  明确请求或用户选定的 API-key 路由承担降级。该权衡确有代价：一个账号的瞬时
  429 会更快成为该次请求的结果。2026-11-21 strict doctor 已回读 `1`；清冷却、
  轮换凭据或制造探针流量仍不在修复授权内。
- **路由与缓存**：`session-affinity=true`、TTL `6h`、
  `session-affinity-rebind-on=quota`、`session-affinity-subagents=true` 均已在
  2026-11-21 strict doctor 回读。子任务亲和已加载但尚无独立自然子任务 A/B，
  不能据此保证命中率上升或并发突发被限流。
  子任务继承父会话的凭据选择，优先保住共享前缀与模型的缓存局部性，也让一次分叉突发
  不扩散到更多消费级账号；这属于缓存与身份集中控制，不是限流规避，也没有经过
  自然子任务 A/B，不能保证缓存命中率上升。
  有会话标识的请求继续绑定已选凭据；瞬态 5xx、空流或缓冲失败不会因为缺省的
  `any` 语义而立即换号，从而保留缓存局部性并减少账号扩散。只有配额、认证、模型
  不支持或永久不可用信号才允许重绑定。未绑定会话的初始选择是 **`round-robin`**
  （2026-11-06 由 `fill-first` 改来：fill-first 把整个 WorkBuddy 池压到首个 ready 凭据上，
  与 per-account tripwire 的方向相反），由 `cpa_policy.py` 的 `EXPECTED_ROUTING` 机器钉定；
  它是跨请求的池内分散，不是同请求内的账号轮换，也不承诺降低上游限流。会话亲和
  （TTL 6h）保证一次会话仍钉在一个凭据上；子任务亲和已继承该选择。上游 v8 配置说明
  `switch-preview-model` 已无 v8 对应项；
  仓库仍将它钉为 `false`，供兼容旧配置，不把该字段当作 v8 运行时护栏。
  v8.1.15 另有 `DELETE /v8/management/routing/session-affinity?session_id=…`
  （或以 `auth_index`/`name` 释放单个凭据上的全部绑定），不重启、不影响在途
  请求，可在会话钉在耗尽凭据上时手工解绑（源码核实，未实操）。
- **多 key 放置规则**：每消费者独立 key；最小权限；设置 spend cap；只用 HTTPS；
  钉死模型；监控 401/403/429；不要跨渠道自动回退到质量不同的模型；不要用 relay
  承载敏感数据。多个 key 若共享同一组织/项目额度，轮换 key 不增加配额。
- **per-key 预算**：CPA 管理面没有 per-key/per-account 的 QPS/RPM/token 预算键；
  Nginx 的 per-IP `10r/s` 是入口保护，不是账号配额。对外消费者场景必须在
  admission 或网关插件层增加预算，再考虑扩容。**admission 层现有 per-lane
  `requests_per_minute` 请求速率护栏**（见下文 shared-account admission 段）：
  它只对每条共享官方账号 lane 的普通准入做滚动 60s 计数背压，是"防突发失控"
  的扩散控制，不是账号配额保护、不识别 token、也不规避上游限流。
- **明文 HTTP**：slot 6 `http://172.17.0.1:18082` 是 Start Plan sidecar 的已接受
  Docker-bridge 传输风险；防火墙限制来源网桥且不对公网暴露，但不改变同宿主
  观察面可读明文的事实。不传敏感数据、不把 key 写入日志/证据；迁移 TLS/unix
  socket 需独立评审。只读审计会以 `plaintext-http-provider` 警告持续暴露它。
- **残余风险登记（技术不可消除，按证据层记录）**：

| 残余风险 | 现状 / 证据层 | 触发与处置 | 关闭条件 |
|---|---|---|---|
| 消费级 OAuth 条款风险 | 官方 ToS/AUP 明确限制；`repo_verified` | 账号限制/认证异常按事故 runbook L3/L4 停流、保留凭据、人工核对 | 迁移官方 API key / Enterprise（用户决策） |
| 无 per-account RPM/TPM 预算 | CPA 核心无此键；`repo_verified`；admission 侧 2026-10-31 增加 per-lane `requests_per_minute` 请求速率护栏（`host_loaded`，仅计数非 token、非账号配额） | lane 并发 + 队列 + 冷却 + 客户端 0 重试兜底 + per-lane 请求速率背压 | CPA 上游提供账号级 token 预算，或独立实例隔离 |
| 多凭据请求回退 | 全局值=1；`host_loaded` | 同一请求不重放到兄弟消费级凭据；后续独立请求仍可能由 WorkBuddy `credits` 选择其他账号 | 保持 `request-retry=0` 与单凭据上限；跨请求账号选择仍受 WorkBuddy 调度和上游条款约束 |
| 明文 HTTP slot 6 | `insecure_http_providers=slot=6 host=172.17.0.1 port=18082`；`host_loaded` | 不传敏感数据；防火墙仅放行容器网桥，审计持续 `plaintext-http-provider` 警告 | 迁 TLS/unix socket（用户决策） |
| 冷却仅进程内存 | `save-cooldown-status=false`；`host_loaded` | CPA 重启清冷却，重启窗口内避免压上游 | 上游修复持久化滞留 bug 后评估重启 |
| ChatGPT OAuth 容量压力（单账号集中） | 24h 14 次容量事件，全部落在唯一 ChatGPT Plus 账号（gpt-6-luna 7 / sol 3 / terra 2 / 5.6-luna 2）；`controlled_live` 观测（2026-11-01 复核，见 [审查收口](../change-evidence/20261101-bwg-cpa-multiprovider-risk-review-closeout.md)） | model-level-cooling + per-model 冷却 + `Retry-After` 吸收，勿清冷却/换号/提并发；inflight=2、RPM24 | 上游容量恢复（无法本地消除）；降低集中度需**加账号容量**（用户决策，agent 不擅自新增/迁移账号） |

### shared-account admission 与熔断

主业务请求由 `/opt/cliproxyapi/cpa-admission.py` 在 CPA 前单独代理，拦截
Chat Completions、Responses、Messages、Interactions 与原生 Gemini 生成路径中
属于已审查共享官方账号的模型别名；manifest 已声明但没有车道归属的模型
（第三方中继槽位）与 `/v1/models` 等不命名模型的路径直接透传；既无车道又
未声明的模型名在 admission 本地拒绝（见下方「未声明模型本地拒绝」）。认证
`auth_request` 仍直达 `127.0.0.1:8317`，不会把本地拒绝误报成上游调用。

请求体只能是 `identity`（或省略 `Content-Encoding`）。CPA 本身会解码 `zstd`
请求体，而 admission 不能安全地对同一份原始字节同时完成 lane、图片和加密代理
载荷校验；放行编码体会让这些保护 fail-open。因此 admission 在任何 provider
调用前返回 `415 unsupported_content_encoding`，响应明确标记
`upstream_contacted=false`。这是对普通 JSON/SSE 客户端的兼容约束，不改变合法
请求的字节或模型路由。

原生 Gemini `:streamGenerateContent` 的流式语义来自路径而不是 `stream:true`，
因此也纳入早头+心跳的 queue-stream 分支。否则共享 OAuth lane 排队较长时，原生
Gemini 客户端会在 upstream 首事件前经历无字节静默，而被误读为“吐字慢”或网络
失败。该修复只改变 queue 期间的下游存活信号，不改变上游请求、模型或生成内容。

固定配置来自 `scripts/remote/cpa-admission.json`：

裸名/别名目录的增补、改名、退役按
[cpa-catalog-change-checklist.md](cpa-catalog-change-checklist.md) 执行
（真源 manifest、同步点、commit→apply→doctor 顺序与已知坑）。

- **未声明模型本地拒绝（2026-12-12）。** admission 启动时从同目录的
  `cpa_provider_routes.json` 派生「已声明模型集合」——与 doctor
  `client-model-catalog-contract` 的 `allowed` 是同一套派生，测试钉死两者相等。
  请求命名的模型既不属于任何 lane、也不在已声明集合里时，本地返回
  `404 {"error":{"code":"model_undeclared","type":"invalid_request_error","param":"model"}}`
  与 `upstream_contacted=false`，不发上游请求，journal 记
  `lane_reject lane=undeclared model=<名字> reason=model_undeclared`。
  背景：插件在凭据登录的瞬间就发布它的动态目录，此前这类名字不经 RPM、并发、
  冷却与持久锁直通；退役名（墓碑）同样按未声明拒绝，重开必须走目录事务。
  同次把 `requested_model` 的路径集合补齐到上游 v8.1.23 全部带顶层 `model` 的
  JSON 端点（`/v1/decisions`、`/v1/alpha/search`、`/v1/videos*`、`/v1/tts` 等），
  这些端点上的车道模型此前同样不取车道租约；原生 Gemini 路径的 `models/<名>`
  前缀写法归一为裸名（上游 Antigravity 查找本就剥掉该前缀）。**例外两处**：
  `/v1/images/edits` 的模型名在表单字段里（上游 `c.PostForm("model")`），admission
  读不到，按压缩体的同一先例在读取请求体之前回 `415 model_not_readable`
  （`upstream_contacted=false`，2026-12-13）——该端点不经网关提供；要在网关上提供
  图像编辑，先给 `requested_model` 补表单字段解析。websocket（`/v1/live`、
  `/v1/realtime*` 与 `/v1/responses` 的升级传输）不是绕过而是不支持：admission
  转发时剥掉 `Upgrade`/`Connection` 逐跳头，升级请求到不了上游。
- **封号信号跨容器重建留证（2026-12-12）。** docker 只保留在役容器的日志，容器一重建，
  doctor `==credential-ban-signals==` 的 7 天窗就被截成该容器的年龄（12-12 一天重建
  3 次，只剩 47 分钟）。现在每条重建路径（`cpa-auto-update.sh`、`cpa_fork_rollout.ps1`
  的 BWG/Aliyun 换芯、`cpa_aliyun_guardrails.ps1 -Apply`）在 `compose up` 之前先调
  `harvest_credential_ban_signals`，把即将销毁的容器里匹配信号行的内容按容器 ID 写到
  `/var/lib/vps-ssh-launcher/credential-ban-ledger/<id 前 12 位>.log`（幂等覆写、8 天后
  清理、仅 root 可读）；doctor 读「在役日志 + 账本」并仍按 168h 过滤，输出多了
  `credential_ban_ledger_files=N`。Aliyun `-Observe` 同步打印 `credential_ban_signals_7d`。
  分类与哈希逻辑仍只在 doctor 一处，四份留存函数由测试钉成字节一致。
  **没有采用** CPA 原生 `logging-to-file`：上游 `ConfigureLogOutput` 是在文件与 stdout
  之间切换，开启后 `docker logs` 变空，现有所有读容器日志的检查都会失效。

- 现役五条 lane 分别是 `chatgpt-oauth`（`gpt-6-luna` /
  `gpt-6.1-sol` / `gpt-6.1-terra` /
  `gpt-6.2-sol` / `gpt-6.3-astra`：2026-12-12 随用户删除唯一 ChatGPT OAuth 账号清空，
  2026-12-14 用户裁决恢复——账号当日重挂（`16:28Z`），声明按
  [cpa-catalog-change-checklist.md](cpa-catalog-change-checklist.md) 还原；
  当日早间曾按用户指令开名 `gpt-6.3-astra`）、`zhipu-coding-plan`（`glm-5.3` / `glm-5.3-flash`）、
  `antigravity-oauth`（`gemini-3.8-flash-high` / `gemini-4-hydrogen-xhigh` /
  `gemini-4-argon-high` / `gemini-4-neon-xhigh` / `claude-opus-5-5-high` /
  `claude-sonnet-5-5-high`，2026-11-16..19 扩池）、CN `workbuddy-oauth`
  （`deepseek-v4.1-flash`、`glm-5.4`；后者 2026-11-26 按用户指令开放为第二个
  pin）与 INTL `workbuddy-intl-oauth`
  （`deepseek-v4.1-flash-intl`、`deepseek-v4.1-flash-sg`）。
  `deepseek-v4.1-flash-intl` 是指向同一上游模型的 fork alias；`sg` 保留为
  INTL 的第二个独立模型桶。**2026-11-17（用户指令）INTL 双名关闭暗置**：
  声明与 admission lane 原样保留，`workbuddy-ai-provider` 插件在 config.yaml
  禁用（doctor `workbuddy-intl-plugin` 门钉 disabled）——两名不可见不可用，
  **重启用 = 翻回 `enabled: true`**（config reload 即回归）。同日
  `hy4flash-free`（x0.00 免费档，曾以过渡别名 `hy4free` 服役）**退役删除**：
  pin 摘除 + 排除表墓碑，doctor 目录门 fail-closed 拦截复现。
  2026-11-28（用户指令）该名在 **CN** lane 以裸 pin 重新开放（免费促销档，
  上游试用窗 2026-11-16..11-30）；同日用户裁决在促销到期前两天改挂付费兄弟
  `hy4flash`（x0.03，同名 "Hy4 flash" 同发布参数），免费 id 回归排除表墓碑；
  INTL 侧退役与关闭暗置不变。
  `deepseek-official` 已于 2026-10-11 随
  `api.deepseek.com` 退役并从 admission 删除；`claude-oauth` 已于 2026-10-20
  随账号停用退役（保留惰性墓碑）。
- `chatgpt-oauth` 与 `antigravity-oauth` 固定 `max_inflight=2`，
  `zhipu-coding-plan` 固定 `max_inflight=3`，两个 WorkBuddy lane 都固定
  `max_inflight=1`；五条 lane 都是 `max_pending=4`、
  `queue_timeout_seconds=120`。OAuth lane 的值是 2026-09-28
  实测后从 1 提到 2 的：CPA 侧一轮 turn 实测 39 s / 112 s / 216 s，`max_inflight=1`
  下同一轮的第二个请求必然排满整轮，然后在 120 s 预算处收到 429，而客户端在 ~45 s
  就已放弃 —— 那些拒绝是结构性的，不是上游过载。2 个槽位让 desktop 常见的主响应
  + 标题/摘要对不再互锁，同时没有把账号开放成扇出。排队等待由 `waited_ms`
  在 journal 里如实记录；客户端中途离开时，`acquire()` 会在一个 1 s 分片内
  交回 pending 槽位（`reason=downstream_gone`），不会占满整个预算。一条
  lane 的容量窗口不会拒绝另外四条。
- **120 s 预算对半开探针同样适用，且经 2026-10-01 复核后刻意保持不变。**
  探针是一条真实客户端请求，时长约等于一次正常生成（当日 `route=responses`
  `upstream_time` p50 21 s / p90 77 s / p99 188 s）；这些分位点不能推出
  120 s 的精确覆盖百分位，且该时长包含 admission 等待。上调
  会把探针失败时的最坏挂起一起拉长，下调则丢掉实测收益（用当日两次真实探针
  重算：5 个被拒请求中 4 个会在预算内被服务）。改这个值要同时改
  `ADMISSION_QUEUE_TIMEOUT_SECONDS` 与配置校验，属策略改动；
  **复访条件**：一旦 journal 出现 `reason=queue_timeout`，把它的时间戳与同一
  lane 最近的 `lane_probe`/`upstream_result` 配对，若多数超时都发生在探针成功
  前数秒，才说明预算偏小。
- **排队静默 × 桌面静默忍耐：早头+心跳是唯一完整修复（2026-10-31 实测定案）。**
  24h journal 实测 51/5321 个请求在队列静默 >25 s（`waited_ms` p50=2 ms，长尾
  集中在突发并发），而桌面客户端实测放弃簇 ~30.3 s / ~45.0 s（499 `request_time`
  与 `downstream_gone`）——排队中的请求在 admission 转发前**没有任何字节**
  （CPA 的 15 s 心跳要等请求进 CPA 才开始），超线即被客户端掐断，表现为
  "idle timeout waiting for SSE"/"high demand"，与具体模型无关（GLM 上游首字节
  p50 7 s / p90 15 s 只是把更多请求推进该窗口；nginx 侧已核无误，
  `proxy_buffering off` + `read/send_timeout 300s`）。修复在 admission：
  **入队即回 200+SSE 响应头，排队期每 15 s 发 `: keep-alive`，上游最终错误
  （429/503/queue_timeout）以流内终态事件交付**——状态码语义部分移入流内，
  须与在途的 admission 遥测轮合并为同一 reviewed deploy 事务，且**部署落在
  低峰窗（04:00-06:00 +0800），禁止落入活跃会话时段**（10-31 当晚 11:50/
  18:59/21:49 三次重启均掐断在途流的教训）。已否决的替代：`queue_timeout`
  120→30（挂起变快 503，但客户端重试行为不可控，净体验存疑）；nginx
  `proxy_read_timeout` 25s 计时器（心跳一旦回退即全量杀流，footgun）。
  实现边界（`cpa-admission.py`）：只对 `stream:true` 的共享车道请求提前提交
  `200 + text/event-stream`，首个心跳在完整 15s 周期后发送，因此立即获得槽位的
  成功流字节不变；排队拒绝、上游非 SSE/失败和截断流统一补 `response.failed`
  （chat-completions 补 error 帧与 `[DONE]`）。非流式请求与 pass-through 仍保留
  原 HTTP 状态语义。端到端测试覆盖“占用唯一槽位时第二个流先收到头与心跳”、
  `queue_timeout` 流内终态，以及坏 SSE 不得伪装成功。
- **维护旗标必须同事务关闭+契约验收（2026-10-31 22:05 实证）。** workbuddy 换装
  在公网 route 挂 `return 503; # cpa maintenance window` 后未随手拆除：后端全绿
  而公网**静默** 503（error log 零新增=配置级 return，与连接故障的鉴别要点），
  用户全线瘫痪约 20 分钟；修复=删行+reload（备份 /root/cpa-gateway.conf.maint-bak-
  20261031T141541Z），`valid_path_unauth=401` + 带 key 单发 200 双验通过。纪律：
  维护旗标只允许存在于部署事务脚本的 begin/commit 对内，事务收尾必须自动拆除，
  并以 `valid_path_unauth=401` + 带 key 公网单发双验收尾；**存活超过 10 分钟的
  维护旗标按事故处置**。
- **`healthz inflight` 不是 admission 重启的安全依据（2026-11-01 56 分钟实证）。**
  流式请求在排队前就已提交下游 `200 + SSE` 头；`healthz` 的短快照可能恰落在
  上游读线程/流租约已释放、仍有下游 Python 线程未退出的间隙，显示
  `inflight=0/pending=0` 时实际仍在传输。当日 19:36/19:45/19:57/20:17 四次
  admission 重启对应的流内中断规模约 2/2/6/4，合计 14 条（另 1 条属相邻
  未重启窗口），不能把空闲快照当 drain 证明。安全门槛是：先由操作者明确
  报告会话空闲，再对 `/run/cpa-admission/requests.lock` 取排他 `flock`；
  该锁由每条业务请求全程持有共享侧，排他锁能等到真实请求结束，而 `healthz`
  只作附加观测。自动化事务禁止 `--force` 跳过该锁；拒绝后不写文件、不重启。
- **仍有一个锁覆盖不到的极窄窗口**：请求已到达 admission 但在 Python handler
  取得共享锁之前被排他锁拦下。该请求会得到明确的维护 `503`，不会收到半截
  200 流；而 `requests.lock` 能覆盖所有已经进入上游或 SSE 的在途请求。
  因此发布必须安排在低峰，发布前由操作者报告无运行中的 deepseek/chatgpt
  会话，不能靠脚本“等 healthz 自己清零”。
- **per-lane 请求速率护栏（`requests_per_minute`，2026-10-31 引入）。** 每条
  lane 在 `cpa-admission.json` 里显式声明 `requests_per_minute`
  （`chatgpt-oauth=24`、`zhipu-coding-plan=30`、`antigravity-oauth=18`、
  `workbuddy-oauth=18`、`workbuddy-intl-oauth=18`）；缺省（键不存在）即不限制，保持历史语义。它只统计
  **普通准入**的滚动 60s 请求数，达到上限时新普通请求先进入该 lane 已有的
  有界 FIFO，等到最早槽位过期后再准入；只有队列已满或排队预算耗尽才拒绝
  （`admission_reason=rate_limited`，带指向最早槽位过期的正 `Retry-After`）。
  这使几秒的窗口延迟表现为可等待的排队，而不是已提交 SSE 头后的断流；**恢复
  探针绕过并不计入**该窗口，避免冷却无法复检。初始取值刻意
  高于 24h 自然峰值（chatgpt 18、workbuddy 17、antigravity 10、glm 5），只用于
  压掉并行标题/摘要这类失控突发，**不是账号配额保护、不识别 token，也不规避
  上游限流**。2026-10-31 自然峰值达到 15 后曾把 WorkBuddy 上限收紧到 12，
  但 12 低于当时已观测的自然突发带（13-19 rpm）；2026-11-01 投影落产当日，
  真实多会话突发（2-3 个并发会话哈希、分钟级 ~17 rpm、单请求 input 至
  36 万 token）在旧“立即拒绝”语义下产生 8 次 `rate_limited` 拒绝，而同一 24h
  上游零 capacity/6004 信号（全 200 completed、峰值 455 请求/小时），证明收紧
  挡的是真实工作而非上游风险，按本段上调判据回调到 18；BWG 在 2026-11-01
  04:32Z 的只读探针仍显示 12，且两次拒绝的 `Retry-After` 仅 6s/4s，进一步
  证明应排队而不是断流。**2026-11-20 观察**：WorkBuddy 自然完成峰值已达
  18-19 次/60s（admission 计 18 触帽；自然流量审计同步提示社区 14003 口径
  13-19 rpm 风险区间的上沿），处置=客户端降突发、勿轮换账号/出口 IP；
  帽 18 维持——低于自然突发带将重演 2026-10-31 挡真实工作的事故。运行态从
  `/healthz` 的 `lanes.<name>.requests_per_minute` 与 `state.rpm_window_used`
  观察。调值属策略改动，需同步 apply/doctor 契约、
  测试与台账；若出现 `lane_reject reason=rate_limited` 且集中在真实会话，
  先看拒绝是否来自“队列满/排队超时”；若队列有空间而仍被拒，说明设定偏紧，
  应上调而非清冷却/换号。
- 容量类 `429/503` 或 `Selected model is at capacity`、`model_at_capacity`、
  `server_is_overloaded`、`usage_limit_reached`、`too many requests` 等已审查
  文本信号进入对应 lane 的熔断。
- **容量信号分两个作用域。** `model_capacity_markers`（本栈 `chatgpt-oauth` = `selected model
  is at capacity`、`model_at_capacity`、`server_is_overloaded`）里的文本按**单个模型**冷却，只停该模型：
  `chatgpt-oauth` 一条凭据承载 `gpt-6-luna` / `gpt-6.1-sol` / `gpt-6.1-terra` / `gpt-6.2-sol`，
  2026-10-10 与 2026-11-27 实测 `gpt-6-luna` 的容量/过载事件（包括 Codex Desktop 新建线程时后台派生的两路 `ephemeralGenerationModel="gpt-6-luna"` 标题/建议生成撞上流内 `server_is_overloaded`）把整条 lane 冷却后，紧接着的主对话
  `gpt-6.1-sol` 请求被本地拒绝并回 `retry_after=314..471` —— 桌面侧直接断流，而主模型本身与 CPA 核心该模型的 shard 从未进入冷却。其余文本（`usage_limit_reached`、`rate limit`、`usage limit`）与"无标记的
  `429/503`"描述的是**凭据/账号**，仍然停整条 lane。流内 `response.failed` / `error` 事件嵌套的 `headers.retry-after`（或 `retry-after-ms`）由 `codex_overload_retry_after` 提取入 `model_retry_after`，使该模型首击即对齐 CPA 核心的模型级冷却窗口而不污染 `chatgpt-risk.json`。模型级窗口同样走
  `60/120/240/480/900` 阶梯、同样尊重上游 `Retry-After`（期间不提前探针）、
  同样只放一个探针并按代际校验成功；不同点是它只影响被点名的模型，并发预算
  仍由整条 lane 共享。运行态可从 `/healthz` 的 `cooldown_scope`
  （`lane` / `model` / `none`）与 `model_cooldowns` 观察；被点名模型的本地
  拒绝在 journal 里是 `lane_reject reason=model_cooldown`，探针是
  `lane_probe ... scope=model`。作用域由配置声明并由 doctor
  `admission-health`、审计 `lane-model-capacity-scope-missing` /
  `lane-model-capacity-marker-scope` 双向 fail-closed。
- WorkBuddy 的上游 `code=6004` 明确写着 only this model is throttled，因此
  同样按**模型级**窗口处理，不再产生需要人工复核的整账号 hold。`code=6003`
  的措辞没有证明只影响单模型，仍保持 lane 级保护；`11140` 仍按账号限制处理。
  该映射只停 DeepSeek 模型窗口，不会切换或轮换 WorkBuddy 账号。
  直接 JSON 与 CPA `error.message` 中 `upstream <status>: {json}` 包装的
  `6004` 使用相同分类；混合 `6003`、认证或账号限制信号仍保持 lane 级保护。
  插件缓存限流的 `server_error` 双语明文格式也按其明确的 model-level
  声明识别；上游给出的重置窗口仍有效，本地修复不解除上游限流。
- **只有上游真实答复的容量信号才计数**：连接被拒/reset、读超时等传输层失败
  会返回本地 `503` 并附 `Retry-After`，但**不推进失败阶梯**（journal 里
  `upstream_error ... transport_failure=true`），避免网络抖动单独打开熔断。
- 无有效 `Retry-After` 时按 `60/120/240/480/900` 秒退避；有有效值时优先使用，
  安全上限为 86400 秒。**失败阶梯要求连续**：默认阈值 2 次；未跨越更新容量
  失败的普通成功可清零，过期请求的成功不能覆盖更新的失败或服务端退避。
- 仅对本地选择的冷却，按 `early_probe_interval_seconds`（配置 35s，严格大于
  CPA 核心 `transient-error-cooldown-seconds=30`，避免早探必撞核心内部 503 冷却）放行
  **一个按需提前探针**；上游明确给出的 `Retry-After` 不允许提前绕过。探针同样
  受 `max_inflight` 约束，只有完整成功且期间没有更新容量失败才能清零解锁；
  传输错误、流内协议错误或客户端离开不能证明恢复。
- 等待者按 FIFO 获取空位，新到请求不能插队；超过自身排队截止时间或客户端已
  离开的请求不再占用生成槽。`busy` 表示队列已满，不等于上游额度耗尽。
- 熔断或队列拒绝返回本地 `429` 和 `Retry-After`，不修改请求体中的 model，不
  自动切到其它 lane，也不重放已开始输出的流式请求。半开探针在途时，并发请求
  优先进入现有有界 FIFO pending 队列，待探针完成后再按顺序入场；只有 pending
  已满或请求耗尽 120 秒排队预算时才返回 `429`，避免把一个长探针放大成快速
  重试风暴。**冷却期（`open_until` 未到）内的新到达走同一条队列**：剩余冷却
  不超过 120 秒预算时被扣住，待服务端退避到期或本地提前探针条件满足后，
  由队首作为探针发出；超过预算才立即拒绝。
  journal 因此以 `lane_probe`/`upstream_result` 的 `waited_ms` 记录这段等待，
  `lane_reject reason=cooldown` 只出现在冷却长于预算的情况。
- `queue_timeout`（耗尽排队预算）与 `busy`（pending 已满）的 `Retry-After`
  取**该 lane 下一次会重新评估的时刻**：冷却到期与下一个探针槽位两者较晚者，
  并以探针节奏（10s）为下限。这两个拒绝都不能报 `1` —— 已经等满预算的客户端
  若被要求 1 秒后重试，只会再次入队、再等一个完整预算。`cooldown`（未入队即
  被拒）仍按冷却剩余秒数返回。
- 每个请求生成独立的 `X-CPA-Request-Id`，并关联 `lane_reject`、`lane_probe`、
  `upstream_result` 等 journal 事件；本地拒绝额外返回
  `X-CPA-Admission-Reason`，上游 `429` 不带该本地标记。日志只记录入口类别及
  客户端请求/实例标识的短哈希，不记录原始标识或请求 URI。重复哈希仅表示客户端
  复用了标识，不能单独证明重试或实际运行实例身份；标识缺失时为 `-`。
- 客户端在 `429` 落地前已断开（desktop 重试风暴的常见形态）是良性竞态：
  admission 静默丢弃该响应并记 `downstream_gone`（响应侧）或
  `downstream_gone stage=request_line`（keep-alive 读下一请求行时），不产生
  journal traceback。

这会让突发重试更快得到可退避的本地响应，减少新的共享官方账号生成请求；代价是
命中容量窗口的 lane 会暂时变慢或明确不可用。

**冷却期内的新到达默认被"扣住"而不是立刻拒绝**：只要剩余冷却不超过该 lane 的
排队预算（120 s），请求就进入有界 FIFO 队列，由队首在允许的探针时刻发出。
上游明确的 `Retry-After` 必须等满；仅由本地选择的冷却仍允许按既有节奏提前探针，
因此不能把所有冷却都描述为与客户端等满 backoff 完全等价。服务端保持请求
不会消耗调用方的重试预算 —— 2026-10-01 的已配对失败回合没有成功等待恢复，而是让
**整个回合**以 `exceeded retry limit, last status: 429` 失败，因此"调用方会尊重
`Retry-After`"这个前提不成立。剩余冷却超过预算（例如配额冷却 525 s）时仍立即
拒绝：等下去也不可能等到，早失败对调用方更有用。GLM 与 DeepSeek 各有一条独立
lane，因此不会因 OAuth lane 熔断而被误伤。

### Luna 两种可切换模式的独立归因

Cockpit 可以在 direct OAuth 与 direct BWG API 之间切换。本节不假设两种模式
同时产生请求；必须使用各自模式下的新鲜日志分别归因。

- **direct OAuth**：`Selected model is at capacity` 是官方 direct OAuth 链路的
  capacity/overload 响应。BWG admission 不经过这条链路，因此不能靠调整 BWG
  队列修复它。
- **direct BWG API**：请求经过 Nginx 和本机 admission。当前本机记录能看到
  `503/429`；必须用远端 `upstream_status`、`Retry-After` 和 admission 状态区分
  上游响应与本地冷却返回的 `429`。`exceeded retry limit` 表示调用方报告自身
  重试上限已耗尽；这个错误本身不能证明 direct OAuth 与 BWG 同时并发。

**Windows provider gateway 还存在独立的账号闸门。** 当前 10909 将 BWG
聚合账号上的 OAuth 与 passthrough 模型共用 `maxAccountConcurrency=2`、
`accountConcurrencyWaitMs=120000`。2026-10-01 22:47:27 CST 已确认 Luna
等待 120.026 s 后在本机返回 429 并结束桌面回合；同期远端没有匹配的
admission 拒绝。因此远端 lane 修复不能证明本机超时也已解决。
复访此故障时先配对本机 `requestId/latencyMs` 与远端记录，确认阻塞层；
不要用提高全局并发或延长全部等待预算代替聚合 provider 的独立策略。
现有正式设置由全局 collection 复制进 provider manifest，Go 只在启动时加载；
配置重载走 sidecar stop/start，可能中断在途请求。仅编辑生成 manifest 不算已加载，
需要持久化策略、允许重载的窗口和加载后验收共同闭环。

两种模式先后切换时，必须分别记录模式、模型、上游状态、本地冷却状态和客户端
重试节奏。`request-retry=0` 只约束 CPA 自身；客户端 SDK 与 Cockpit sidecar
仍必须尊重 `Retry-After`。不要把 sidecar 并发上限调大或增加重试来处理 BWG
429。`-QuarantineOAuthLuna` 仅用于需要停止 BWG OAuth 流量的应急窗口，不是
两种 Cockpit 模式切换的日常前置条件。

应用入口：

```bash
systemctl is-enabled --quiet cpa-admission.service
systemctl is-active --quiet cpa-admission.service
curl --noproxy '*' -fsS http://127.0.0.1:8318/healthz
```

`healthz` 返回 lane、模型别名、配置并发上限和计数状态，不包含 token、请求体或
客户端地址；strict doctor 会用它确认新 admission 进程已加载有界并发配置。
该服务必须只监听 `127.0.0.1:8318`；Nginx 的随机公网路径仍是唯一外部数据面。

首次应用新版本时，`-Apply` 会先备份并停止/禁用旧的
`cpa-luna-admission.service`，再移除旧脚本、配置和 unit，最后启动
`cpa-admission.service`。任一阶段失败都会从同一个 backup 恢复旧文件及服务
启停状态；doctor 对任何旧服务、旧文件或旧 unit 残留均 fail-closed。

### doctor 的账号压力可见性

每次 strict doctor 的 `==gateway-statuses-current-log-24h==` 段输出包含：

- `route_classes`：按路由类别（`models`/`chat`/`responses`/`other`）分类的 24h 计数
- `last_1h_statuses`：最近 1h 各状态码计数（快速发现激增）
- `retry_after_classes`：上游 `Retry-After` 的类别分布（`absent`/`seconds`/`other`）
- `five_xx_local_vs_upstream`：500/502/503 的本地冷却快失败（<0.5s）vs 上游传递（≥3s）归因
- `client_503_maintenance_shape_total` / `..._by_client_masked`：44 字节、`upstream_time<0.5s`、
  `limit_req`/`limit_conn` 均 `PASSED` 的 503 单独计为 admission
  `maintenance_in_progress`（`five_xx_local_vs_upstream` 里对应
  `503/admission_maintenance_44B_upstream_lt_0_5s`），并从 `client_503_retry_pattern`
  剔除；否则计划内升级窗口的 1s 客户端重试会被读成“重试风暴”
- `admission_429_shape`：对 `203 bytes`、快速返回且 Nginx 限流均为 `PASSED` 的
  `upstream_status=429` 做“可能来自 admission”形态分类；这是日志启发式，具体
  cooldown/half-open 原因仍以 `cpa-admission` journal 为准
- `statuses_by_client_class`：每个状态码按客户端平面拆分（`loopback/…` =
  探针与本机压测残留，`external/…` = 真实客户端）。**读 429 总数前先看这一项**：
  两者混在一起会把压测残留读成生产故障
- `statuses_by_hour`：按小时（UTC）分桶的 `total` / 各状态码 / `limit_rejected`
  （Nginx 连接或速率层拒绝）。用于把一次突发定位到具体小时，判断它是否仍在持续

`statuses_by_client_class` 与 `statuses_by_hour` 都只输出类别与计数，不输出任何地址。

`==admission-journal-24h==` 另输出 `admission_request_guard_refusals_24h` 与
`admission_request_guard_refusal_reasons`，按 `stage/reason` 聚合 admission 自身的
`request_guard_refused` 记录：`flock/maintenance_busy` 是维护窗口的权威原因，
`flock/lock_error`、`open/lock_unavailable` 才是异常。2026-10-23 11:46Z 之前的
admission 版本只留 `http request_id` 行，那段时间的维护窗口只能按 44 字节形态反推。

这些是**定位信号**，不是 provider 封号或配额恢复的证明。shared-account
admission 的本地 `429` 也不能证明账号已经恢复，它只证明本机没有把新的 lane
请求送进 CPA。
账号级压力的最终判据只能来自 provider 侧的 403/quota 响应或 OAuth 刷新失败。

### 各通道账号暴露特征对比

> **当前覆盖（2026-11-21）**：全局 `max-retry-credentials=1` 已替代历史
> `3`/`0`。OpenCode slot 已退役，`deepseek-v4.1-flash` 仅由 WorkBuddy 承载；
> 单个客户端请求不重放到兄弟消费级凭据。旧段落中关于同一请求耗尽
> WorkBuddy 后落到 OpenCode 的描述属于历史行为，不是当前安全策略。

| 通道 | 账号类型 | 聚合保护 | 风险特征 |
|---|---|---|---|
| ChatGPT Plus OAuth（Luna） | 一个 Plus 订阅 | 本机 lane `max_inflight=2` + 4 个有界排队槽 + capacity 熔断 | 风控窗口敏感；turn-state 积累；OAuth 刷新每 24h 一次 |
| ai.input.im（Astra） | 第三方中转账号 | 无（中转方自行管理） | Sol 别名于 2026-11-11 退役；中转账号本身可能有配额或风控；403/408/5xx 按 `UPSTREAM_UNAVAILABLE` 处理 |
| opencode.ai zen（**2026-11-20 整槽退役**：用户退订 OpenCode Go；`deepseek-v4.1-flash-oc` + `glm-5.3-oc` / `glm-5.3-flash-oc` 三别名随之摘除、留 `oauth_exclusions` 墓碑） | 第三方中转账号 | 无 | 历史：2026-10-11 替换退役的 CIII 渠道；2026-10-18/2026-11-11 两度整槽退役、2026-10-24/2026-11-14 两度重收；2026-11-20 上午按用户指令增补 GLM 族单宿别名（`glm-5.3-oc`/`glm-5.3-flash-oc`，小写、1M 上下文），**同日用户退订，slot 2 连同三个 oc 别名最终退役**——manifest 删 slot 2、`opencode.ai` 入 `retired_hosts`（不入册则 apply 以孤儿 provider 回滚）、`x-opencode-session`/UA 钉头与 403/1010 request-scoped-errors 随槽消失；deepseek 车道回 wb 单腿。槽号不复用，`providers.env` 的 `BASE_URL_2`/`API_KEY_2` 映射保留未动作续订回加重放入口 |
| Slot 3 明文 HTTP（terra，2026-11-18 退役） | 历史第三方中转账号 | 无；明文传输 API key | 历史风险记录；当前 manifest 仅保留 retired host/tombstone |
| zcode Start Plan sidecar | 官方账号本地 sidecar | 本机 lane `max_inflight=1` + 20 RPM + 有界队列 | Docker-bridge HTTP 明文仅限容器到宿主 sidecar；不对公网暴露，但同宿主观察面可读。2026-11-27 起 strict doctor `==nginx-guardrails==` 另有三道 sidecar 门禁：`zcode-sidecar-service`（单元 enabled+active）、`zcode-sidecar-listener`（`172.17.0.1:18082` 的监听者须为 `zcode-proxy`）、`zcode-sidecar-public-socket`（不得绑公网/IPv6）；凭据文件年龄 `zcode-sidecar-credential-age-days` 仅观测不设门（加密文件的 JWT 过期语义未取证）。起因：2026-11-26T15:09Z 该 lane 48h 内唯一自然请求 502（8s），当时所有门禁全绿 |
| BigModel Coding Plan（GLM） | 官方 Coding Plan | 本机 lane 有界并发 + 4 个有界排队槽 + capacity 熔断 | 计划余额耗尽仍是上游真实信号，本地闸门不能提高额度 |
| DeepSeek 官方 API（flash） | 官方 API key | 本机 lane 有界并发 + 4 个有界排队槽 + capacity 熔断 | **2026-10-11 退役**（用户经管理 API 移除；admission lane 同步删除） |

## 路由清单与目录契约

路由映射由 `scripts/remote/cpa_provider_routes.json` 管理，包含
`gpt-6-luna` 的 ChatGPT Plus OAuth lane
（`gpt-6-sol` 已于 2026-09-30 退役，排除清单留墓碑；`gpt-5.6-luna` 曾于
2026-10-01 退役、2026-10-02 按用户要求恢复、**2026-11-20 最终退役**；`gpt-6.1-sol` /
`gpt-6.1-terra` 2026-11-13 随上游 model_not_found 退役、2026-11-14 上游复活后恢复，2026-11-26 按用户指令再次退役），以及 2026-10-14 新增的
Antigravity OAuth lane（Google AI Pro 订阅，当前加载 2 份凭据）。同日按用户决定
收窄为只开放 `gemini-3.8-flash-high`（antigravity 目录无裸名 `gemini-3.8-flash`，3.8
flash 档仅此一名）：该凭据暴露的其余 7 个模型（`gemini-3-flash` /
`gemini-3.1-flash-image` / `gemini-3.1-flash-lite` /
`gemini-3.5-flash-lite` / `claude-opus-4-6-thinking` /
`claude-sonnet-4-6` / `gpt-oss-120b-medium`）与 2026-10-16 加入的防抢注
墓碑 `claude-haiku-5-5`（槽位 2 同日认领同名裸名；该 ID 是否在
antigravity 目录未实测）通过 config
`oauth.excluded-models.antigravity` 做 provider 级排除（-Apply 从
manifest `antigravity_oauth_exclusions` 派生，doctor
`==antigravity-lane==` 门禁核对漂移），并在 `codex_api_key_exclusions`
留墓碑防 API-key lane 抢注；上游目录若新增未声明模型，doctor
`MODEL_IDS_UNKNOWN` fail-closed 拦截。2026-11-16 池扩至 4 份凭据（3 pro +
1 free），按用户决定开放 `gemini-4-hydrogen-xhigh`（上游以 xhigh 档注册，
1M 统一窗口）与 `claude-sonnet-5-5-high`（1M 窗口）：两模型仅其中一份 pro
凭据可供（IDE 实证），单点无 failover；`claude-sonnet-5-5-high` 同日移出
`antigravity_oauth_exclusions` 并入 `codex_api_key_exclusions` 防抢注。
2026-11-17 池重组为 7 份凭据文件（换血删 mamo、双新 pro 入池、cockpit 导入
与自有号入池）；同日夜间实证上游会对高级请求档做**静默降级替换**：
`gemini-3.8-flash-high` 被以 `gemini-3.8-flash-n` 服务、
`gemini-4-hydrogen-xhigh` 被以 `gemini-4-hydrogen` 服务，executor 仅打
`usage_helpers.go` warn、HTTP 照常 200；另有凭据对同一请求直接
`429 RESOURCE_EXHAUSTED`（裸错误体、本地用量≈0，与调用方用量无关，呈
凭据子集分化）。单发验收必须断言 served model，替换响应不得计为通过；
当日唯一未被替换的在役模型为 `claude-sonnet-5-5-high`。
2026-11-18 01:33+08 复测（outputs/probe-agy-flash-sample-20261118.ps1）：
429 已解除（6 发零 RESOURCE_EXHAUSTED），但 **flash-high→flash-n 替换已
扩散为全池**（6 个不同凭据 auth_index 均出现替换 warn）——`-high` 档被
上游整体降级，换凭据无法取回 high 档；`<system-conventions>` 内容触发
假设经带/不带对照探针判否。质量敏感流量用 `claude-sonnet-5-5-high`；
doctor `==model-substitution-by-credential==` 段为常驻观察面。社区同族
报告：CLIProxyAPI #5751（配额健康仍 429）、oh-my-pi #12029（另一客户端的
内容触发变体）、Google AI Dev Forum/Reddit 的静默降档报告。
2026-11-18 03:00+08 判决与修复（六发受控探针，脚本存档仓外
HG03-work `agy-probe-20261118/`）：上述"429 已解除"结论只基于
`max_output_tokens=32` 的裸 user 小探针，对 desktop 形状无效（重蹈 10/15
探针形状教训）。desktop 形状原样重放恒 429 快败（裸 RESOURCE_EXHAUSTED、
无 RetryInfo，0.5-0.7s/凭据），小探针恒过——单变量对照定案上游 WAF 当日
双重收紧：**user 角色文本也参与指纹字面量匹配（T1），且 `sensitive-words`
的零宽混淆被看穿（T2，经混淆的 developer 文本仍 429）**；tool schema 文本
不触发（T6：input 全换词 + tools 原样 157 处裸词 → 200/completed，与 10/15
后一个月的实绩一致）。修复 = 字面替换：`sensitive-words-replace`
（systemInstruction，大小写不敏感）+ `requests.payload.replace`（user 文本，
antigravity 两 gemini 模型、responses 线、user 轮全量），映射沿用探针验证过的
`codex→agentx / gpt→agentx / openai→vendor / chatgpt→chatservice`；验收=
desktop 原样 165KB 请求体 200/completed。这是把一次上游过滤症状映射为可用路线的
**临时兼容措施**，不是防封、协议授权或质量保证。现行规则对多个 Antigravity
模型的 all-user 文本逐字替换，可能改坏自然讨论、代码和复合标识符，并令前缀字节
变化；尚未隔离证明其收益或实际每次命中。是否停止 user 替换及另行审查 system
替换，属于生产策略变更，须先备份、固定回滚和可复现对照，不能把 200 计数当作
词表应保留或扩展的证据。残余暴露面：model 历史轮次文本
（payload.replace 引擎只处理 role=user，2026-11-17 前从未触发，列为观察项）。
词表不能随探测结果不断扩张；普通自然文本、代码与工具输出不应被无证据改写。
2026-11-21 本地策略已停止 `requests.payload.replace` 的 user 文本改写。
2026-11-23 复核收口（用户授权按推荐自动执行）：**systemInstruction 替换保留**——假 429
根因是上游对指纹词的字面量过滤，systemInstruction 是主要泄漏面，`sensitive-words` /
`sensitive-words-replace` 钉扎维持不变；user 改写维持停用（会改坏自然讨论、代码与复合
标识符，且收益未隔离证明）。旧远端 `requests.payload.replace` 规则按备份→投影→读回
随本次事务清除，台账见
[20261123-bwg-antigravity-sigiso-hardening.md](../change-evidence/20261123-bwg-antigravity-sigiso-hardening.md)。
`flash-high→flash-n` 替换与本修复无关，继续按 substitution warn 观察。
同日 -Apply 期间 readiness fail-closed 拦截上游新增未声明模型
`gemini-4-carbon-high`（池内凭据目录扩张，`ids-allowed` 非空两次拒跑
`cpa_model_catalog_contract`）：按墓碑三登记（static 宇宙 + antigravity 排除
+ codex API-key 墓碑）收编，未开放；是否开放属用户决定的目录变更。
随后按用户指令将静态上游目录已有的 `claude-opus-5-5-high` 加入
`antigravity-oauth` 路由，配置 1,000,000 上下文窗口；从
`antigravity_oauth_exclusions` 移除并加入 `codex_api_key_exclusions` 防抢注，
同步准入与 doctor 契约。2026-11-18 04:26Z 由提交 `1287209` 投影到 BWG：
doctor 读到 `claude-opus-5-5-high`，上下文为 `1000000`，`MODEL_IDS_UNKNOWN=none`、
`catalog_oauth_missing=none`，投影文件全 `MATCH`。但 strict doctor 以
`DOCTOR_CONTRACT_FAILED` 结束：运行二进制哈希与该投影提交台账不符，且
`antigravity-oauth` 的持久风险状态为 `account_restricted` /
`operator_review_required`。本次没有发送 Opus 5.5 生成请求；路由目前仅证明已投影
并被服务目录加载，尚未 `LIVE_ACCEPTED`。按 Antigravity 风险 runbook，先完成人工账号
状态复核与获准恢复，再考虑至多一次受控请求。当前 `main` 的提交 `3555bfb` 已记录
运行中 v8.0.77 的二进制台账，但还包含未随本次投影部署的其他改动；本次验收结论仅
对应实际投影源 `1287209`。
2026-11-19 Google 发布 `gemini-4-neon`（上游以 `gemini-4-neon-xhigh` 注册，1M 统一窗口）；按用户指令将 `gemini-4-neon-xhigh` 纳入 `antigravity-oauth` 路由与准入车道，历史版本的 user 文本身份词替换曾作为一次假 429 的临时兼容措施；配置 1,048,576 上下文窗口，加入 `codex_api_key_exclusions` 防抢注，并同步 apply/doctor 与预言机契约。
2026-11-23 钉扎复核修正：官方模型文档明示 `gemini-4-neon` 上下文上限 512K（`gemini-4-hydrogen`/`gemini-4-argon`/`gemini-3.8-flash` 三行未标数值，钉扎不变），且上游 CPA 对 antigravity 模型列表为 live fetch、不逐模型硬编码上下文——11-19 的 1,048,576 属车道内 gemini-4 家族统一取值而非上游注册值。`gemini-4-neon-xhigh` 上下文钉扎由 1,048,576 下调至 524,288（路由、排除、思考级契约不变），随本次授权事务投影 BWG 并复验。
同日按用户指令完成 `v8.0.77-gemini-raw → v8.0.78-gemini-raw` 换芯（binary `bf1e8fb5…`、
image_id `7bb4b400…`、base index digest `9ee2d808…` 钉定；`AUTH_BYTES_UNCHANGED`、
`LANE_HOLD_DELTA=none`、strict doctor `DOCTOR_CONTRACT_OK` + `runtime_binary_hash=MATCH`；
workbuddy 插件无新版本，CN 0.21.27 继续注册、INTL 保持 closed dark；cache-canary
0.9956 与基线一致）。全过程与观察项见
[20261119-bwg-cpa-v8078-swap.md](../change-evidence/20261119-bwg-cpa-v8078-swap.md)。
同日晚间上游发布 `v8.0.79`（含 Antigravity Hub changelist 升至 2.33.0 并钉定未映射版本、
Antigravity model probe 强制 HTTP/1.1 without ALPN、Codex tool schema 剥离 `uniqueItems`、
Home-backed codex continuity），按用户指令继续完成 `v8.0.78-gemini-raw → v8.0.79-gemini-raw`
换芯（binary `ec1ad20c…`、image_id `1d6eafc5…`、base index digest `ce02dd2b…` 钉定），
并同步修复 `cpa-guardrail-doctor.sh` 的 Gemini 4 已知回显基础名变体识别；详见
[20261119-bwg-cpa-v8079-swap.md](../change-evidence/20261119-bwg-cpa-v8079-swap.md)。
共享订阅 OAuth 通道按仓库不变量挂
`antigravity-oauth` admission lane（inflight=2/pending=4，与 ChatGPT
OAuth lane 同族参数）；`-QuarantineOAuthLuna` / `-DeactivateOAuthLuna`
只作用于 ChatGPT Plus 路由，不影响该通道）；当前
引用槽位为 `1/2/3/4`（2026-10-11 起槽位 5 退役）：

- 槽位 1（ai.input.im）：当前只暴露 `gpt-6-astra`。
  `gpt-6.1-sol-input`（上游 ID `gpt-6.1-sol`，改名路由避免与 OAuth lane 抢名）
  于 2026-11-11 按用户指令退役，旧名继续留在 `oauth_exclusions` 与
  `codex_api_key_exclusions` 作墓碑，防 OAuth / API-key lane 抢注复活。
  `gpt-image-2.5` 图像路由已于 2026-10-04 退役（从未投产使用，排除清单留
  墓碑；"图像不参与 chat 生成冒烟"的 skip 逻辑保留待未来图像路由复用）。
  `gpt-6.1-sol-input` 曾自 2026-10-03 起为 optional：上游的 sol 生成路径存在
  慢性 502 `upstream access forbidden` 窗口（10/2 三次、最长 2.5h+），窗口
  内 CPA 将其从目录视图摘除且不自行恢复，健康门不再把它当必需（模型仍
  声明，上游恢复后重启重注册即回归服务）；该 optional 声明随 2026-11-11
  退役一并移除。裸名
  `gpt-5.6-sol` 已于 2026-09-30 从该槽位退役；`gpt-6-sol-input`（上游
  `gpt-6-sol`）同日由 `gpt-6.1-sol-input` 接替（后者也已退役）；`deepseek-v4.1-flash` 曾于
  2026-10-01 短暂退役、同日按用户要求增补回，最终于 2026-10-11 迁往槽位 2
  （该名不入排除清单，readiness fail-closed 拦复活）。
- 槽位 2（opencode.ai zen）：2026-10-11 替换退役的 CIII 渠道，路径固定
  `https://opencode.ai/zen/go/v1`。**2026-10-18 整槽退役、2026-10-24 按用户
  要求复激活**：凭据沿用 `providers.env` 的 `BASE_URL_2`/`API_KEY_2`（槽号
  与 env 映射未改）。**2026-11-11 订阅失效整槽退役、2026-11-14 续订后重新
  收录：按用户指令槽 2 只开放 `deepseek-v4.1-flash-oc` 单宿别名——裸名
  `deepseek-v4.1-flash` 不回槽 2（仍属 workbuddy 车道独占），
  `muse-spark-1.3-contributor` 与 `claude-haiku-5-5` 不随槽回归。**
  **2026-11-20 上午按用户指令增补 `glm-5.3-oc` / `glm-5.3-flash-oc`
  （上游实测小写供名，1M 上下文）；同日用户退订 OpenCode Go，slot 2 连同
  三个 oc 别名最终退役**：manifest 删 slot 2、`opencode.ai` 入
  `retired_hosts`（20540ac 教训）、`x-opencode-session`/UA 钉头与
  403/1010 request-scoped-errors 随槽消失，三个别名留 `oauth_exclusions`
  墓碑；doctor `deepseek-route-order` 期望 `removed`、终行
  `WORKBUDDY_ONLY`。本节下文关于双宿/priority/muse/claude/CF1010 的段落
  均为此前世代的历史记录。
  `beam-free` 于 2026-10-27 从 provider 与目录移除；
  `longcat-2.5-preview-free` 已于 2026-10-25 按用户决定移除。
  以下 2026-10-25～10-30 段落记录的是历史 `max-retry-credentials=0` 混合回退
  行为；当前值为 `1`，单请求不重放到兄弟凭据，也不跨到已退役的 OpenCode。
  **2026-10-25 终态：裸名双宿（同日第二修订，用户决定）**：短命的桌面别名
  `deepseek-v4.1-flash-open` 当日退役（先经 CPA 面板添加并短暂契约化数小时，
  同日按用户指令移除，无墓碑——longcat 先例，doctor 未知 ID fail-closed
  拦复活）；opencode 槽改为直接暴露裸名 `deepseek-v4.1-flash`（上游
  `/models` 实测原生供此名，上下文钉 1000000，与 workbuddy settings 孪生
  钉值一致）。裸名自此双注册：workbuddy 插件 lane + opencode 槽位，registry
  池化两路凭据、执行层按可用性自动切换。`pickNextMixed` 只有在全局
  `max-retry-credentials=0` 时才会跨 provider 遍历完整 `tried` 集；当前值为 `1`
  且 OpenCode 已退役，不能宣称任何自动兜底。**边界（2026-10-30
  修复后沿用 2026-10-25 的实测形态）**：裸名仍按 workbuddy-oauth lane 过 admission 预算
  （max_inflight=1），但池化后 6004 不再上浮 admission——失败被 opencode
  成功腿吸收、终态 200，lane 不熔断，裸名在 8318 持续可用（实测：三凭据
  全 6004 窗内 8318 直接 200 落 opencode）。在历史 cap=0 下，单请求失败链是
  WorkBuddy 三凭据按 tried 集全量遍历（账号级切换，与插件 selected 模式
  正交）→ OpenCode 兜底；稳态由 CPA 冷却+会话亲和直接导向 OpenCode
  （实测 cache hit 零重试）。真正的快败边界只剩双腿同时失败：终态失败上浮
  admission → lane/模型冷却 429 快败。矩阵探测豁免维持（探裸名会顺路打到
  workbuddy 共享凭据）。**该端点生成请求必须携带
  `x-opencode-session` 静态头**
 （缺失报 400 MissingSessionID），精确值
  `{x-opencode-session: cpa-bwg-gateway-01}` 钉在清单 slot 2 中、由 -Apply
  逐字投影，是 2026-09-18 传输键禁令的唯一受控豁免。`deepseek-v4.1-flash`
  已于 2026-10-11 经 8318 全链单发实测 LIVE_ACCEPTED（该名随后随 10-18
  退役迁往 workbuddy 插件 lane），同日客户端 key 公网
  验收通过；GLM 缓存基线 0.9956 复测逐位一致；slot2 流式 TTFB 实测
  1.33s，且该通道不透传缓存计数（hit=0/create=null），缓存优化仅对
  BigModel 通道有意义。
  **主备优先级的真源（2026-11-02 起 oc 主 wb 备）**：OpenCode slot 2 在
  `scripts/remote/cpa_provider_routes.json` 中固定 `priority: 1`，由
  `-Apply` 投影并由 strict doctor 校验；WorkBuddy 插件凭据使用默认
  `priority=0`。宿主 priority 分桶只取最高非空层（高值=高层），oc 全冷却
  时 wb 层才接。此前（2026-10-24~11-02）为 WorkBuddy 主、OpenCode 备
  （`priority: -1`），用户 2026-11-02 指令翻转为 oc→INTL→CN，2026-11-08 指令再
  翻转为 oc→CN→INTL（CN 恢复契约裸名 `workbuddy-<uuid>*`，INTL 保留
  `workbuddy-intl-` 标记）。wb 层内仍由
  priority-reclaim 每请求取文件名序最前 live 候选决定 INTL/CN，不能把它
  描述成带 realm 参数的硬选择器。
  **Cloudflare 1010 与冷却放大（2026-10-24 复测、2026-11-20 钉入真源）**：
  上游对非浏览器指纹（如 `Python-urllib`）回 `403 error code: 1010`，CPA
  会把它记成该凭据的 `quota` 冷却（单一凭据即整槽 20 分钟 503
  `auth_unavailable`，期间 `/v1/models` 摘除相关模型）；且 2026-11-14 槽位
  重建后仅靠深拷贝保留的旧手工规则会静默丢失。现已在
  `scripts/remote/cpa_provider_routes.json` slot 2 中同时钉定
  `headers.user-agent: cpa-bwg-gateway/1.0`（从源头阻断裸脚本 UA 透传）与
  `request-scoped-errors: [{status: 403, match: ["1010"], action: "stop"}]`
  （纵深兜底防整槽冷却），由 `-Apply` 强制投影并由 `cpa_policy.py` 门禁校验。
  **不要用重启清冷却换取验收证据**，等自然过期再单发。
  `muse-spark-1.3-contributor` 曾因 Responses-only 协议与 CPA openai-compat
  执行器（只发 `chat/completions`，源码锚点
  `openai_compat_executor.go` `endpoint := "/chat/completions"`）不匹配于
  同日短暂退役；**同日已经受管 codex 通道族回归**（manifest
  `codex_api_key_routes`：原生 `/responses` 执行器，锚点
  `codex_executor_execute.go` `{base_url}/responses`；凭据复用 slot 2、
  同枚会话头经 `addConfigHeadersToAttrs`/`ApplyCustomHeadersFromAttrs`
  上线），8318 全链单发 LIVE_ACCEPTED（200/completed/0.96s）。该模型按
  上游口径以请求数据训练（敏感流量避开）；`zen/v1` 非 go 路径是另一计费
  通道，勿迁。
  **2026-10-16：`claude-haiku-5-5` 增补（初判三改后落地为受管 claude
  通道族）。** go 端点目录（`GET /zen/go/v1/models` 200；python UA 被
  CF 1010 拦勿绕，curl 可达）37 模型中唯一 Claude 即 haiku-5-5。协议
  路由：chat 面与 codex 族 `/responses` 面均 400
  `ModelProtocolUnsupported`（单发实测即停）；Claude 走原生 Anthropic
  Messages：`POST /zen/go/v1/messages` + **`x-api-key` 头** +
  `anthropic-version` + 会话头，实测 200（end_turn，usage 正常入账）。
  当日初判"凭据类别门控"（`Authorization: Bearer` 形 401 `Go requires a
  credential`）**有误**：实为鉴权头形差异，Bearer 在该面不被读取，
  两种头同时存在仍 200。故落地 = 新建第三条 api-key 通道族
  `claude_api_key_routes`（muse 规模）：CPA `ClaudeExecutor` 原生发
  `{base}/v1/messages?beta=true`，base-url 因此取
  `https://opencode.ai/zen/go`（**停在 `/v1` 之前**），凭据复用 slot 2。
  **槽位凭据头**：CPA 只在 base 为 `https://api.anthropic.com` 时发
  `x-api-key`，自定义网关一律发 `Authorization: Bearer`（源码锚点
  `claude_executor.go` `PrepareRequest` 与 `claude_executor_request.go`
  的 `isAnthropicBase && useAPIKey` 分支），而组自定义头在鉴权头之后应用
  （`ApplyCustomHeadersFromAttrs`，同 muse 族会话头），所以清单在该路由
  headers 里用占位符 `<slot-api-key>` 声明 `x-api-key`，由 -Apply 从
  slot 2 的 `API_KEY_2` 逐字展开投影（**仓库与证据都不存密钥**）；
  `cpa_policy.py` 反向按组内自己的 api-key 校验该头，组头与组密钥不一致
  即 fail-closed（占位符只允许出现在 claude 族）。`count_tokens` 无缺口：
  CPA 只对 `api.anthropic.com` 上调上游 `/v1/messages/count_tokens`，自定义
  base 一律本地估算（`shouldUseClaudeUpstreamTokenCount` 门），zen 对该
  路径的 404 不可达。**调用方指纹不外传（同日实证补钉）**：api-key 的
  Claude 路径把调用方 `User-Agent` 逐字转发上游，python 直探
  （`Python-urllib/…`）被 Cloudflare 1010 回 403，CPA 随即把该失败记成
  该凭据的冷却，此后不分调用方一律 503 `auth_unavailable`（0.01s 不出网）
  ——一次 bot 指纹调用即拖垮共享凭据。codex 执行器对同类上游本就"不转发
  下游 UA"（源码注释直指 CF 1010：`codex_executor_request.go`
  `applyCodexDirectImageHeaders` 上方 "Downstream client User-Agent values
  are not forwarded to reduce Cloudflare 1010 blocks"），claude api-key
  路径尚无该处理，故清单在该路由 headers 钉 `user-agent:
  cpa-bwg-gateway/1.0`（组头在鉴权头之后应用，生效位置同凭据头），由
  -Apply 逐字投影：路由可用性不再取决于调用方用哪个 HTTP 库，本仓 python
  探针无需伪造 UA，上游看到的是网关自身身份而非某个客户端指纹。
  **Claude Code 三个未声明字段（同日实测补钉）**：Claude Code 2.1.300 在
  messages 体里带三个 zen 未声明的字段——顶层 `safeguards`（权限模式分类器
  上下文）与 `context_management`，以及挂在 system 消息上的 `output_config`
  （effort 控制）。zen 的 Anthropic 面严格校验字段，逐个回 400
  `[invalid_request_error] <path>: Extra inputs are not permitted`（三者
  都实测：不去则该字段报错，去掉即前进，全部去掉后 88KB 真实客户端请求
  200 且 `text/event-stream` 正常开流）。故 `requests.payload.filter` 增一条
  按模型名钉死、顺序为 `safeguards` / `context_management` /
  `messages.#(output_config)#.output_config` 的删除规则：`cpa_policy.py` 的
  `EXPECTED_PAYLOAD_TOOL_RULES` 按清单 claude 路由模型名派生，apply/doctor
  反向核对（该段 apply 只校验不生成，改动须同时扩远端 `config.yaml` 的钉死
  段）；`cpa-health.py` 的 claude 生成探针每次携带该段做行为级回归——规则
  一旦丢失即健康门失败，而不是让真实客户端会话退回 400。
  **2026-10-16 晚：claude 路由 binding/prefill 两规则（`requests.payload`）。**
  Codex Desktop 经该路由的重连/继续回合必然重放历史，触发两族上游
  `invalid_request_error`：Anthropic 对重放的 thinking 块做创建时绑定校验
  （签名绑定创建时的会话前缀与 `tools` 清单，报 `Invalid 'signature' in
  'thinking' block ... bound to a different conversation`），且 haiku 拒绝
  尾部 assistant 消息（报 `This model does not support assistant message
  prefill`）。处置 = `requests.payload` 两处新增、按模型名钉死：`override`
  增 `thinking.block_binding.prefix_mismatch_behavior=drop_block` 与 body 键
  `betas=["thinking-binding-controls-2026-08-01"]`（claude 执行器
  `extractAndRemoveBetas` 在规则之后把它转成 `anthropic-beta` 头），令失配
  块由上游丢弃而不是整请求失败；`filter` 增条件条目（match
  `messages.@reverse.0.role=="assistant"` → 删 `messages.-1`）。两个实测坑已
  由 policy 注释与测试钉住：（1）该注入必须带 `exist` 门 `thinking.type`，
  否则 sjson 会给无 thinking 配置的请求合成裸 `thinking.block_binding`，上游
  对每个这类请求回 400 `thinking.type: Field required`（实测影响窗口约 6
  分钟，容器日志实证零真实流量命中）；（2）gjson 读无负索引，match 只能走
  `@reverse`，删除则用 sjson 文档支持的 `messages.-1`，两个引擎有意分工。
  `cpa-health.py` 的 `_claude_payload_rule_eval` 每次 claude 生成检查附带
  binding/prefill 两个微型探针，规则失效即 gate 20。**残留**：断流重连回合
  若被过滤删成空历史，该单回合失败（上游本就拒绝空 `messages`），不伤会话；
  `drop_block` 丢弃失配块 = 该回合损失部分旧推理上下文。**退役条件**：上游
  将 haiku 纳入 `claudeModelRejectsAssistantPrefill` 家族并原生注入
  binding controls 后，按 muse 先例删除规则与钉死段；已提交
  router-for-me/CLIProxyAPI#6692（正文副本
  `outputs/upstream-issue-claude-replay-400.md`）。
  **同日双面验收 LIVE_ACCEPTED**：-Apply 成功（`READY_STATUS=200`、
  `GUARDRAILS_APPLIED`、models=12）且 doctor 给出 `DOCTOR_CONTRACT_OK`
  （drift 全 MATCH、`MODEL_IDS_UNKNOWN=none`）后，经 8318 全链单发
  `claude-haiku-5-5`，调用方刻意使用 python 默认 UA（即此前被 CF 1010 拒
  的那枚指纹）：HTTP 200 / `stop_reason=end_turn` / 模型回显
  `claude-haiku-5-5` / text=OK / usage 18→4，0.96s；同一单发经公网 8443
  随机路径亦 200（0.76s），外部数据面同样可用。排除清单合并块对无 `excluded-models` 键的投影组需显式回写
  （游离 `.get` 默认列表曾静默吞掉全部 tombstone——已修并由
  `test_cpa_apply_config_transform_passes_policy_on_v8_fixture` 事务级
  回归测试钉住）。
  **2026-10-11 晚：desktop 工具形状三规则（`requests.payload`）。**
  ChatGPT desktop 的 Codex 引擎随每个请求发送的完整工具声明经 codex 执行器
  原样直通上游，zen 对其中三个形状报 400：`tool_search` 的 `required`
  未含可选键 `limit`（严格 schema 校验，报
  `'required' is required... Missing 'limit'`）、`web_search` 的
  `search_content_types`（仅 preview 支持）、`custom` 免格式工具
  （apply_patch grammar，报 `custom tools are not supported`）。处置 =
  CPA v8 配置级 payload 规则（生效锚点：codex 执行器
  `codex_executor_request.go` `cacheHelper` 内 `FinalizePayload`，规则路径
  支持 `tools.#(type=="tool_search")` 条件查询）：override 补
  `required=["query","limit"]`、filter 删 `search_content_types` 与整个
  `custom` 工具，全部按模型名钉死在受管 codex 通道族模型上，其他 lane 零
  影响。`cpa_policy.py` 的 `EXPECTED_PAYLOAD_TOOL_RULES` 按清单派生钉死该
  段（缺段/篡改即 FAIL），`cpa-health.py` 的 codex 生成探针每次携带三个
  工具形状做行为级回归。**代价**：desktop 会话中 muse 的文件编辑退化为
  shell 方式（`custom` apply_patch 被过滤；改写成 function 形状需
  function_call↔custom_tool_call 响应侧翻译，Responses 直通路径无此翻译，
  未验证不赌）。**退役条件**：上游（CPA codex 执行器内置清洗或 opencode
  zen 放宽校验）修复后可删规则与钉死，无害残留。管理 API 的
  `secret-key` 是 bcrypt 哈希、明文密钥不在服务器上，配置热改路径不可用；
  文件级编辑需 `docker restart`（在静默窗口执行，先快照）。
  旧 `gpt-6-astra-ciii` 与 `gpt-6.1-sol-ciii` 仅保留在
  排除清单中作为退役墓碑，`codex.ciii.club` 已入 `retired_hosts`。
- 槽位 3（历史，2026-11-18 已随 http-bridge 退役）：曾固定到
  `http://35.213.82.91:8003/v1`，CPA 会将该槽 API key 以明文发送给中转。
  该段保留为历史传输风险与路由演变记录；当前 manifest 只保留 retired host
  与模型墓碑，不能据此宣称仍在服务。2026-10-11 起只
  保留上游 `gpt-5.6-terra` 裸名（`gpt-6.1-sol-91` 退役，别名留在排除清单；
  旧别名 `gpt-6-sol-91` 同样留清单防抢注）。2026-10-27 上游 codex 目录新增
  `gpt-6.1-terra` 并经 OAuth 发现自动注册进客户端目录，doctor
  `MODEL_IDS_UNKNOWN` fail-closed 拦截；当日按用户指令反转采纳：裸名进
  ChatGPT Plus OAuth lane，`oauth_exclusions` 墓碑撤销，
  `codex_api_key_exclusions` 墓碑保留（API-key lane 永不抢注）。上下文钉
  272000：上游目录与 Codex 客户端元数据均未广播新名窗口，按 terra 族
  ChatGPT OAuth 目录已证钉值（`gpt-5.6-terra` 同族 272000）就低取值，
  上游证得更高窗口时另走"只改上下文钉值"流程上调。
- 槽位 4（BigModel）：只暴露 `glm-5.3`、`glm-5.3-flash` 两个裸名，其余
  BigModel 模型（含 `glm-5.3-flashx`）均不投影。
- 槽位 5（DeepSeek 官方）：**2026-10-11 退役**。`deepseek-flash` 与
  `api.deepseek.com` 一并移除（`deepseek-v4-pro` 已于 2026-09-30 退役），
  `retired_hosts` 留 `api.deepseek.com`，共享 lane `deepseek-official` 从
  admission 配置同步删除；本地缓存金丝雀的 DS 基线随之退役，默认金丝雀
  模型改为 `glm-5.3-flash`。

未列入清单的上游目录模型不会自动暴露。远端 `cpa_policy.py`、
`cpa-health.py` 和 apply 共用该清单校验 provider、alias 唯一性、OAuth/API-key
排除与可见模型集合。上游 `/models` 目录响应只用于清单候选核实，不代表生成
语义已验收；只有显式矩阵模式会向已列出的模型发送生成请求。

`scripts/remote/cpa_provider_routes.json` 将 `gpt-6-luna`
显式映射到 ChatGPT Plus OAuth lane（同车道另有 `gpt-6.1-sol` 和 `gpt-6.2-sol`）；它们不属于
`openai-compatibility` provider。
槽位 1 曾将 `gpt-6.1-sol-input` 映射到上游 `gpt-6.1-sol`，该改名路由已于
2026-11-11 退役；仍存活的 `gpt-6-astra`、槽位 2 的
`deepseek-v4.1-flash`、受管 codex 族的 `muse-spark-1.3-contributor`、
槽位 3 的 `gpt-5.6-terra` 均为上游原名直通。
`codex.ciii.club` 与 `api.deepseek.com` 自 2026-10-11 起退役，但
`codex-auto-review`、`gpt-5.5`、`gpt-5.6` 三个旧别名继续从 OAuth/Codex
API-key 路由排除。`gpt-reserve` 自 2026-10-31 开放到 ChatGPT OAuth lane
（272K），2026-11-04 按用户指令退役：OAuth 路由项、`oauth.settings.codex`
上下文项与 `oauth.model-alias` 的 `gpt-5.6-luna -> gpt-reserve` rename 全部
移除，`gpt-5.6-luna` 恢复以本名提供，`oauth.model-alias` 整段清空。它继续
保留在 Codex API-key 排除表作为 tombstone，避免 API key 渠道承载订阅模型。
OAuth 侧保留 `codex-*` 和
`gpt-5.7*` 排除，让 `gpt-6-luna` 留在
OAuth。CLIProxyAPI 这里提供的是 OAuth 排除规则，不是请求级正向 allowlist；
移除旧 `gpt-6*` 排除以放行 Luna 后，未来 Codex GPT-6 新模型可能进入上游
目录。健康门会把未登记 ID 判为本地契约失败，但不能拦截直接推理请求；每次
上游目录变化后都需先审阅并更新精确路由策略。

目录健康门要求路由清单登记的模型 ID（清单派生，无硬编码名单）；尚未开放的
GPT-6 Luna 或 GPT-6.1 Sol 可缺席并标为未验证，未知模型和 prefix 仍直接失败
（目录阶段的本地契约失败为 exit 20；目录已通过后，单路由 403 归类为
`UPSTREAM_UNAVAILABLE`，不把上游账号/路由决定误报为本地配置错误）。上游即使
返回 HTTP 200，只要响应体不是合法 JSON，也按 `UPSTREAM_UNAVAILABLE` /
`RELAY_DEGRADED` 处理；不把异常 200 当作成功，不重试，也不做内容包装后继续
转发。

strict doctor 自身现在也 fail-closed：`==client-model-catalog==` 从远端
`cpa_provider_routes.json` 派生 allowed 集合，输出 `MODEL_IDS=` 与
`MODEL_IDS_UNKNOWN=`，任何未登记 ID（含复活的退役别名）即 `mark_fail`。冷却
只会让 ID 变少、不会变多，因此该检查不会在合法瞬态冷却期误报；必要模型缺席
仍由 `cpa-health.py` 的 required 口径判定，doctor 只拦"多出来的"。

配置侧字段边界（v7.2.158 源码核实）：`excluded-models` 仅在 `codex-api-key`、
`gemini-api-key`、`claude-api-key` 等命名凭据条目上生效；
`openai-compatibility` 条目没有该字段，写入会被静默忽略——模型范围请使用其
`models:` 声明控制。

## 健康探针矩阵（cpa-health.py）

- `readiness`（定时路径）：本地目录契约 + 单次低频检查；`generation` 默认
  目标 `glm-5.3-flash`。缓存命中可见于 usage 透传；DeepSeek 官方缓存折扣
  语义见下文缓存段。
- `relay-soft`：目录已验证后可显式调用；当前软腿观察 `ai.input.im` 的
  `gpt-6-astra`，结果记录为 `HEALTH_OK|RELAY_DEGRADED`，不参与任何更新
  决策。该通道属于第三方中转，可能出现 403、408/429/5xx、账号风控、上游
  模型缺席或质量回退；sol/terra 只应作为非敏感备用通道使用，敏感内容走
  Luna（OAuth）或 `glm-5.3-flash`。
- `generation-all`：需要检查全部已暴露路由时显式运行；会增加真实 provider
  请求，不由定时更新器调用。继续完成剩余模型的单次探针，逐行输出
  `model`、HTTP `status`、`latency_ms`、`finish` 和脱敏 `error_class`，不输出
  key、请求体或响应正文。上游模型即使已在 CPA 本地目录登记，也可能尚未
  被第三方中转开放；显式探针的 403/404 归类为 `UPSTREAM_UNAVAILABLE`，不
  自动重试。
- `quality-canary`：版本或路由变动后检查最小语义契约；对每条已暴露路由仅
  发送一次非敏感算术/JSON 请求，不输出正文，不能证明长期模型质量。只接受
  原始 JSON 或单层 `json` Markdown 围栏。
- `quality-eval`：需要更高覆盖的人工评估；发出版本化的推理、JSON 指令
  遵循、受控 tool-call 结构和固定长上下文样例，且不打印正文。只能发现相对
  回归，不能证明真实底层模型身份或长期质量。
- `cache-canary`：`python3 /opt/cliproxyapi/cpa-health.py cache-canary` 在
  `glm-5.3-flash`（默认；白名单仅 `glm-5.3`/`glm-5.3-flash`）上以同一短期
  随机 session 发送两次相同的安全长前缀请求，
  只输出模型、输入、缓存读/写/未命中 token 和命中比例，绝不输出 key、
  session、prompt 或响应正文；没有 provider telemetry 时以
  `CACHE_TELEMETRY_UNAVAILABLE` 明确失败，不宣称缓存已改善。不进定时器；
  OAuth、ai.input.im 与其他 provider 必须各自得到同类证据后才可作结论。

所有真实 generation、quality 和 cache 探针共享
`/run/cpa-admission/health-probe.lock`
的非阻塞 `flock`；并发探针立即输出 `PROBE_ALREADY_RUNNING`，不排队、不重试。
定时门固定以 `glm-5.3-flash` 为目标；DeepSeek 保留在显式矩阵中，Luna 只在
显式矩阵或人工指定的低频检查中参与。

`generation-all` / `quality-canary` / `quality-eval` 的 OAuth lane 准入默认是
**排除**：两个 Luna 别名只有在显式设置 `CPA_HEALTH_INCLUDE_OAUTH=1` 时才回到
矩阵，默认运行时逐行输出
`ROUTE_PREPARED ... kind=oauth_lane_suppressed reason=default_opt_out`。
`CPA_HEALTH_NO_OAUTH=1` 保留为优先的硬抑制，即使同时写了 `INCLUDE` 也不会
回选（输出 `reason=CPA_HEALTH_NO_OAUTH`）。每次运行还会输出一行
`PROBE_BUDGET mode=... models=... cases_per_model=... planned_generation_requests=...
oauth_lane=...`，用于在执行前确认本次运行的计划生成请求量。定时路径本来就
避开 OAuth；该开关只影响显式矩阵模式，不改变 `readiness` / `generation` 的
既有语义。

探针开关只约束探针自身。要挡住**外部消费者**对唯一 OAuth 账号的访问，必须用
`-QuarantineOAuthLuna`（见下文"路径轮换与应急登出"后的隔离小节）。

## 缓存约束

只做不会改变 provider 语义的请求侧约束：稳定的系统提示和工具说明放在
prompt 前缀，时间戳、随机 ID、用户私有内容等动态部分放在后部；不跨用户
复用 session/cache key，不仅为追求命中率盲目打开 `support-prompt-cache-key`。
DeepSeek 的命中率以官方返回的 `prompt_cache_hit_tokens` /
`prompt_cache_miss_tokens` 观测，不把一次受控样本外推为长期收益；OAuth/Codex
路由和 ai.input.im 不套用 DeepSeek 或 OpenAI API 的缓存结论。

### 思考等级（thinking-levels）契约与 xhigh 降档（2026-11-20）

Antigravity 车道的客户端面是 codex（Responses）协议：Codex 客户端把
`codex_local_access` 指向本网关，`reasoning.effort` 由翻译器落成上游
`request.generationConfig.thinkingConfig.thinkingLevel`。上游
`sdk/cliproxy/service_models.go` 的 `buildConfiguredModelInfo` 对这类模型内置的
能力是 **low/medium/high**，而同一目录又把 `gemini-4-hydrogen-xhigh` /
`gemini-4-neon-xhigh` 发布给客户端——于是 `xhigh` 回合在这条车道上**没有可执行的
约束**，等级是否被静默替换/降档完全取决于上游（2026-11-17 `flash-high → flash-n`
先例）。

> [!IMPORTANT]
> `internal/thinking` 的共享思考校验在 antigravity 上**看不见信封里的等级**：
> 翻译后的载荷把等级放在 `request.generationConfig.thinkingConfig`，而共享校验按
> **源格式**（Responses）去原始 body 找 `reasoning.effort`，找不到就回落成翻译器
> 早先写入的值（内部 debug 日志 `thinking: no config found, passthrough`）。
> 因此仅声明能力不足以生效，必须让共享校验读到信封等级。

分层修复（fork 补丁，构建与哈希见台账
[20261120-bwg-cpa-thinking-levels](../change-evidence/20261120-bwg-cpa-thinking-levels-and-agy-effort.md)）：

1. `internal/thinking/apply.go`：新增 `ExtractReasoningEffortConfigPrefix` 与
   `reasoningEffortConfigPrefix`，仅 antigravity 在 doc 回落后读取信封等级，再交给
   正常的校验/钳制管线。用户自定义模型（本栈的 Gemini 模型）与 Gemini 源格式请求
   都不进入该分支。
2. `internal/runtime/executor/helps/model_capabilities.go`：调用方未自报等级
   （无 body 等级、无后缀）时，把信封等级拷到源 body 再跑共享校验；显式 body 等级
   与后缀永远优先。
3. manifest：`oauth_settings_contract.channels.antigravity.thinking-levels =
   [low, medium, high]`；provider 侧 glm 模型就地声明 `thinking-levels =
   [low, medium, high, xhigh]`。`-Apply` 把后者投影成 `models[].thinking.levels`，
   `cpa_policy.py` 同时校验 manifest 声明与运行配置的 `thinking.levels` 漂移。

命中率与"吐字"的实测结论（2026-11-19/20 窗口，`journalctl -u cpa-admission`）：

| 观测 | 数值 | 读法 |
|---|---|---|
| antigravity 输入 token 缓存命中 | 93.7%（564 请求） | 与 ChatGPT 车道 90–97% 同量级 |
| `upstream_header_ms ≥ 3s` 的 antigravity 请求 | 552/564 | 首字延迟主要由**思考阶段本身**决定，不是网关 |
| 其中输出 < 4KB | 2/552 | **不是**"大输入小输出"被浪费；"收紧上下文"没有依据 |
| 非 OAuth 车道 `route=other`（标题/摘要类）`upstream_time` p50/p90 | 3.0s / 4.7s | 轻量调用约占 24h 全部 200 响应的 88%，才是账号预算主要消耗者 |
| chatgpt 车道 `first_text_ms` p50/p90 | 3.5s / 39.4s | 尾部由长思考回合决定，与队列无关（`waited_ms` p90 = 7ms） |

因此缓存命中率（>93%）与排队（`waited_ms` p90 < 10ms）都**不是当前瓶颈**；
用户感知的"吐字慢"来自 xhigh 思考时长与 Codex 侧高频轻量调用，可调的杠杆是
客户端思考等级与轻量调用合并，而不是网关参数。
### 实测命中率与读法（2026-11-08）

admission 现在把 provider 回传的缓存计数按模型滚动聚合到 `/healthz` 的
`telemetry.models.<alias>`：`cached_tokens` / `uncached_input_tokens` /
`cache_hit_ratio`（仅统计完成且明确上报输入和缓存计数的生成，样本数见 `cache_samples`）与
`first_text_ms` 的 p50/p90/max。窗口 1h、序列上限 64，只有观测、不参与任何
准入决策；provider 不回报缓存时 `cache_hit_ratio` 缺省而不是 0。

> **2026-11-08 更正（必读）**：本节早先列出的 45–49% 全部是**公式错误**的产物，
> 不是真实命中率。当时 `ModelTelemetry` 对每个 provider 都用
> `cached / (cached + usage_in)`；而对 OpenAI / Antigravity / GLM / Codex 这类
> 「`usage_in` 已经是**总输入**、`cached` 只是其中一个子集」的形态，正确分母是
> `usage_in` 本身，实际应为 `cached / usage_in`。两者相差近一倍，于是真实的
> 96.8% 被显示成 49.2%。`cpa_natural_traffic_audit.py` 早就用
> `cached > usage_in` 作为判别式区分两种形态，只有 `/healthz` 那条路径漏掉了。
> 同日已修复（`snapshot()` 采用同一判别式）。下表是**修复后**重新聚合的 48h 窗口。

修复后 48h 实测（`journalctl -u cpa-admission` 逐行聚合，仅 `successful=true`）：

| lane / 模型 | 请求数 | 缓存命中（修复后） | 修正前误报 |
|---|---|---|---|
| `antigravity-oauth/gemini-3.8-flash-high` | 1771 | **96.8%** | 49.2% |
| `chatgpt-oauth/gpt-6-luna` | 3021 | **96.8%** | 49.2% |
| `chatgpt-oauth/gpt-6.1-terra` | 943 | **95.0%** | 48.7% |
| `chatgpt-oauth/gpt-6.1-sol` | 523 | **90.6%** | 47.5% |
| `workbuddy-oauth/deepseek-v4.1-flash` | 2400 | **99.1%** | 97.5% |
| `workbuddy-oauth/deepseek-v4.1-flash-sg` | 629 | **99.0%** | 86.7% |
| `zhipu-coding-plan/glm-5.3-flash` | 719 | **97.1%** | 49.3% |

三条读法：

1. **命中率本来就已经很高，"提升命中率"不是当前瓶颈**（这一条结论不变，但依据
   被大幅修正：不是"45–49% 尚可"，而是"90–99% 已接近上限"）。真正的损失仍来自
   **压缩/重置上下文**：一次 compact 会让整段前缀重算。这是调用端行为，网关
   无法也不应代为改写请求的字节（admission 不透明转发，改一字节即会破坏缓存键）。
   反过来说，任何"为了提升命中率去改写 prompt 前缀"的提案，前提本身就不成立。
2. **"大前缀 + 小产出"此前被算错了，2026-11-08 更正**。`gpt-6.1-sol` 的
   130 次里 77 次只产出 16 token，但**平均输入仅 53 token**（合计 4293 输入
   token），属轻量探活/标题类调用，几乎不占账号预算。旧文"16 token 却消费
   10 万级输入"把两个**不同请求集合**的数字相除（`usage_in` 聚合 vs 单次
   `usage_out`），**不成立**。真正的预算消耗者是长上下文会话本身。
3. **上游 v8.0.60 全部 8 个提交已核对**（`git log v8.0.59..v8.0.60`，`v8.0.60`
   即 main HEAD `91e0dee8`，之后**没有**未发布的修复）：
   `ce38c75c` `message_stop` 后 drain + 归还连接（首字/连接复用）、
   `91e0dee8` 图片流 SSE keep-alive 不再插入事件中间、`69637a66` 纯空白
   reasoning 不再开 thinking block（减少 400/重试）、`e6931d51` Claude
   `output_config.effort` 正确映射（**直接对降智**）、`5f38d557` SIWC 恢复期
   不误判掉号、`f4d3f061` 未答工具调用时替换 transcript、`b5b724d0` 插件
   shadow 跨重启复用。**该区间没有任何 cache_control / prompt-cache 改动**，
   所以"升级会提升命中率"不成立；收益在首字、连接复用与降智修复。
   升级仍需走既有 soak/换芯事务，不由本文触发。

另修一处只有实测才看得见的绑定问题：`observability.pprof.addr` 在容器内监听于
**容器网络命名空间**，`127.0.0.1` 不是宿主的回环地址，因此 pprof 的"只绑本机"
并不等于"宿主不可达"。启用时须用 `nsenter -t <pid> -n` 访问，或改绑到仅有
docker 网桥可达的地址并配合显式防火墙；`pprof` 只用于一次性诊断，用完即关。

### policy 探针不依赖外部 linter

`cpa_policy.py check <path>` 一次调用做三件事，全部只用标准库：在 `RLIMIT_AS`
受限的子进程里校验源文件、用 `ast` 检查必需 helper 是否齐全、输出该次校验的
峰值 RSS。**它不 shell out 到 ruff**——宿主上没有 pip 也没有 ruff
（2026-11-08 实测 `python3 -m ruff` = `No module named ruff`），依赖外部
linter 的探针只能报"没跑"，比不跑更糟。doctor 的 `policy-probe` 段读这个
退出码；旧投影没有 `check` 动词时报 `SUPERSEDED`，不判 drift。

## OAuth 到期与刷新监控

strict doctor 扫描活动 `type=codex` OAuth JSON 的到期元数据、保留错误转储的
响应侧段落与最近 7 天容器日志中的刷新失败信号。请求正文永不参与 OAuth
判定；每个匹配转储只计一个事件，后续成功刷新会把更早的转储信号标为已消解。
输出仅含剩余天数/小时、刷新年龄、计数和不完整覆盖范围，不输出 token；
未消解的刷新失败、到期或无法解析活动 token 到期时间会阻断 doctor。

剩余时间门禁按精确小时对齐上游刷新节奏（到期前 24h 自动刷新、最长 30 秒
唤醒校正、5 分钟失败退避）：进入 72h 显示非阻断 `WARN_RENEWAL_WINDOW`；
进入 24h 窗口且耗尽 2h 调度宽限仍未滚动（剩余 ≤22h）才判 `ACTION_REQUIRED`
阻断——取整天数阈值会提前近 24 小时误报，已弃用。OAuth 缺席时仅报告
`oauth_monitor=ABSENT_OPTIONAL`，因为非 OAuth 路由仍可独立提供服务。
处置流程见 [cpa-oauth-failure-recovery.md](cpa-oauth-failure-recovery.md)。

## 冷却状态

上游冷却状态陈旧（[#5639](https://github.com/router-for-me/CLIProxyAPI/issues/5639)、
[#5770](https://github.com/router-for-me/CLIProxyAPI/issues/5770)）在
`save-cooldown-status: true` 持久化下（2026-09-08～09-16）曾使模型在配额
恢复后持续缺席；2026-09-16 起部署为 `false`——冷却为纯内存态，重启即清，
`.cds` 不再生成。doctor 的 `==cooldown-state==` 段脱敏输出 `cooldown_state`、
`cooldown_next_retry_after`、`catalog_gpt6_luna`、`catalog_oauth_aliases`、
`catalog_oauth_missing` 与 `luna_state`。**在册性按整条 OAuth 路由判断**，期望
别名集合由 `cpa_provider_routes.json` 的 `oauth_routes` 派生（当前为
`gpt-6-luna` / `gpt-6.1-sol` / `gpt-6.1-terra` / `gpt-6.2-sol`），而不是只看规范名
`gpt-6-luna`：上游/账号侧的模型授权会变动，个别别名可能消失而同路由其他别名
仍在服务。因此：

- `available`：期望别名全部在册；
- `available_partial`：只有部分在册（lane 仍可达，不是故障），缺失项见
  `catalog_oauth_missing`；
- `unavailable_unclassified`：整条 OAuth 路由都不在册且无冷却——这才需要按
  上游或本地目录故障排查；
- `active_cooldown` / `stale_cooldown_suspected`：见
  [cpa-stale-cooldown-recovery.md](cpa-stale-cooldown-recovery.md)；
- `unknown_route_manifest` / `unknown_catalog_unreadable`：读不到清单或目录，
  不做可用性结论。

`catalog_gpt6_luna` 保留为单名兼容读数（只反映裸名），诊断时优先看
`luna_state` 与 `catalog_oauth_missing`。`active_cooldown` 是正常退避，不能
清除。持久化关闭后该段失去 `.cds` 数据源（`cooldown_state` 恒为 `none`），
滞留判据转为重启复验，恢复口径见
[cpa-stale-cooldown-recovery.md](cpa-stale-cooldown-recovery.md)，保持人工
个案执行。

## 访问日志与管理面

### 客户端升级前的离线审计

`scripts/cpa_client_payload_audit.py --capture-loopback --output <receipt.json>`
只监听本机回环，不转发请求；调用方仍须隔离客户端其他 AI 出站，并使用临时配置和虚拟密钥。
默认只保存 `redacted-audit-receipt-v1` 回执：请求头值全部遮盖，正文只在内存审计，
工具定义以哈希比较。不要把旧版原始抓包文件当作脱敏材料共享。
`--audit-file <receipt.json> --lane <lane> --baseline <approved-receipt.json>`
在已知泄露、非幂等或结构差异时返回非零；结构变化须人工审查后更新基线。
抓包时也可直接传 `--baseline <approved-receipt.json>`，同样输出 `shape_diff`
并在差异未获审查时返回非零；回执仍保留，供审查使用。
回执是捕获时证据，规则变化后需要重新捕获，不能用历史回执证明新规则生效。
回执的 `audit_sources` 绑定审计器、策略与 admission 源文件 SHA-256；
`--audit-file` 对缺失或不匹配的指纹返回非零，采集期间源文件变化也拒绝生成回执。
基线的结构比较仍可用于历史对照，不代表旧回执通过当前规则。
Go 夹具按 v8.1.13 matcher 核对，用真实 Go regexp 执行；不等同于生产 translator/executor 回放。

Windows CLI 临时隔离使用 `scripts/cpa_client_capture_isolation.ps1 -Program <exe> -Tag <unique-tag>`
先预演，管理员加 `-Apply` 建立按可执行文件的非回环 IPv4/IPv6 阻断，结束后用相同参数
加 `-Remove` 并核对 `remaining=0`。Windows 显式 Block 优先于 Allow，禁止以 Block Any
配合回环 Allow 证明隔离；旧的临时采集包装脚本不再用于新采集。
该入口不启动客户端、不修改其配置，也不隔离其他子可执行文件；采集客户端必须使用临时
配置、虚拟密钥、禁用 hooks/MCP 子进程。规则读回不等于包级出站验证。

升级基线同时比较显式 `instructions/system/developer` 提示内容的 SHA-256 摘要与顺序，
不保存原文，也不把普通 user/assistant 对话纳入模板摘要。相同结构下的提示变化仍阻断升级，
动态模板值变化需要人工审查；缺少 `prompt_template_format` 的旧基线必须重审。
“零泄露”仅表示零已登记模式命中，不能证明未知指纹不存在。

身份治理仅匹配已知声明上下文，保留普通产品讨论、引用和 Markdown 代码；
原生 Antigravity RE2 只作整段开头的补充，避免越过 admission 的代码保护边界。
托管的 Antigravity/Codex 请求级规则列表与 Antigravity 身份规则列表由仓库整体管理；
投影遇到未知手工编辑会拒绝覆盖并保留原配置。其他 OAuth 通道保持独立。
已识别的旧版托管身份列表允许迁移，不能把任意自定义规则混入该列表。

原生 Antigravity `sensitive-words-replace` 保持空表，仅保留强锚定身份句规则，
以免修改合法产品名、路径和代码。前置 admission 负责按车道处理已知包装和请求头。
`-Apply` 在 SSH 前对托管规则做 Go RE2 预检；配置事务以备份、持久化写入、排空、
重启及容器内配置哈希比对闭环，单文件 bind-mount 不依赖 watcher 热重载。
管理接口未授权可读或密钥不可用时，不启用管理面、不重试认证；挂载字节一致和 readiness
只能作为独立证据，不能替代管理接口内存态读取。

预检只证明托管正则可编译。上游 `request-scoped-errors` 对编译失败的正则和未知
`action` 都是静默跳过，规则不再命中其形状时同样没有日志（v8.1.15
`MatchRequestScopedErrorRules`），所以容器日志零正则报错不能证明规则生效。每条
`match-regexr` 规则的命中与排除形状由 `tests/test_cpa_policy_runtime.py` 在真实
Go RE2 下断言；Python `re` 只是替身，两者在 `$` 与 `\s` 上语义不同。

doctor 会输出当前 access log 的 HTTP/上游状态和限流标记汇总，以及保留错误
文件（最近 7 天内最新的 30 个）中的 overload 标记数量；对 499 客户端中断
汇总 `request_time` 的 count/min/p50/max——紧簇（如 ~45.0s）即可实证调用端
固定总超时签名（2026-09-20 实测 198 个 499 中 197 个落在 45.04s 簇）。安全
access log 只增加不含随机公网路径的 `route_class`（`models`、`chat`、
`responses`、`other`），用于把 499/502/503 按请求类别定位；旧日志标为
`legacy_unknown`。日志只记录上游 `Retry-After` 的类别（`absent`、`seconds`、
`other`），不保存原始 header；503 的本地/上游归因先看 `upstream_status`，再
按耗时分桶，避免把上游快速 503 误判为本地冷却。这些是定位信号，不是
provider 封禁或恢复的证明。

doctor 也检查安全访问日志的时间戳和 fail2ban 实际文件监控。Debian 默认
`backend=systemd` 不会读取 Nginx 文件日志，因此 `cpa-gateway` jail 必须显式
`backend=polling`，`logpath=/var/log/nginx/cpa_gateway.access.log tail`。
`tail` 避免启用时将旧的无时间戳日志当作当前失败；日志保留状态、入口限流
结果、耗时和时间，不记录随机路径或 Authorization。修改 jail 后应只重载该
jail，并用低于阈值的单次公网 401 验证 `Total failed` 增长；服务 active 或
正则匹配通过均不足以证明计数生效。

管理面有两种受认可状态：完全关闭（`allow-remote: false`，doctor 报
`management-remote=DISABLED`），或"loopback 加密钥"（`allow-remote: true` 且
`secret-key` ≥ 32 字符，doctor 报 `management-remote=LOOPBACK_KEYED`）——后者
用于经 SSH 隧道访问管理面板：docker-proxy 转发后容器内看到的源 IP 不是
127.0.0.1，纯 loopback 判定对隧道访问必然 403；8317 端口绑定的 loopback-only
断言与 `nginx-no-management-route` 检查共同保证公网暴露面不因开启而扩大。
CPA 自带管理密钥 5 次失败封 30 分钟；`secret-key` 支持明文（首次加载时自动
bcrypt 哈希并回写 config.yaml）或直接写哈希。`-Apply` 在 `allow-remote: true`
而密钥不足 32 字符时拒绝执行；`remote-management` 段不在 Apply 改动白名单
内，直接落在 config.yaml 上的状态会被原样保留。

原始管理密钥的托管位置是 BWG `/root/.cpa-management-key`（root、0600）；
`config.yaml` 中的 `secret-key` 只是校验用 bcrypt 哈希，不能当作密钥使用，也无法
还原。需要管理接口只读核验时，在服务器内存中读取该文件，不回显、不落盘，认证
失败即停止。仅凭 `config.yaml` 为哈希就判定“无可用管理密钥”是错误结论。

## apply 细节

`-Apply` 会读取 `%APPDATA%\vps-ssh-launcher\providers.env` 默认私有 env（也可
用 `-ProviderEnvPath` 指定）。脚本只把清单引用的 `BASE_URL_n/API_KEY_n` 行
编码进 SSH 远端事务，不打印或写入 Git。

apply 在 `/root/cpa-guardrails-backup-<UTC.nano>/` 创建权限为 700 的备份，
原子替换五个 `openai-compatibility` provider，清理清单以外的旧 provider，把
`gpt-6-luna` 留给 Codex OAuth，并把所有 GPT/Codex provider 裸名排除出竞争的
OAuth/API-key 路由。它还收紧 `request-retry`、会话、冷却和首包策略，投影
版本管理的 updater/health/policy/admission/fail2ban 源文件及 provider route
manifest，
校验完整 semantic policy 和 updater 密钥提取，再重启 CPA、reload Nginx 并
复验模型目录、端口和现有 `/etc/logrotate.d/nginx`。它不复制 `auth/logs`，
但备份的 `config.yaml` 会包含变更前 provider 配置，必须按远端权限保护。
关键校验失败会按备份恢复本次涉及的 CPA/updater/health/policy/Nginx 文件，
并输出 `ROLLBACK_VERIFIED` 或 `ROLLBACK_FAILED`。

该入口只保护公网入口和本地配置卫生，不能替代 provider 的账号/模型配额，
也不能保证第三方 relay 或 OAuth/Coding Plan 账户永不限流或封禁。
`request-retry=0` 的目标是避免网关放大失败请求；实际使用仍应遵守 provider
条款和速率限制，连续复验与自然使用观察应分开记录。

## 路径轮换与应急登出

随机路径是公网入口的 capability URL，不是认证替代品。普通 `-Apply` 会锁定
现有路径，不会自动轮换；若怀疑路径泄露，使用 `-RotatePath` 显式轮换，并
通过安全渠道重新分发新入口。轮换操作会备份 Nginx 配置、生成新的 64-bit hex
路径（16 个 hex 字符）、原子替换并 reload，验证旧路径 404、新路径在未认证
时为 401；失败会恢复备份。新路径不会输出到命令结果、Git、receipt 或 access
log。轮换不是日常维护步骤，也不使用 SSH tunnel 作为数据面替代。

`-DeactivateOAuthLuna` 的语义、目录契约与恢复路径见
[cpa-oauth-failure-recovery.md](cpa-oauth-failure-recovery.md)。契约核心：先
停 CPA，再从 `/root`、CPA 备份目录与活动 auth 目录删除全部 Codex OAuth
JSON；不备份、不编辑 config.yaml；登出后目录契约由清单派生断言校验（清单
provider 别名必须存活、OAuth 别名必须消失、清单外 ID 即失败），任何拓扑
意外都会 `REFUSE` 并保留文件。`OAUTH_REMOVAL_VERIFIED=yes` 只证明 VPS 本地
不再持有可刷新 OAuth 材料，不证明 provider 侧会话已吊销。

## OAuth lane 可逆隔离（quarantine / restore）

Claude subscription OAuth 使用 `-QuarantineClaudeOAuth` /
`-RestoreClaudeOAuth`，事务先备份并投影 marker-aware `cpa_policy.py`，再改
`oauth.excluded-models.claude` 与运行 marker
`/opt/cliproxyapi/claude-oauth-quarantine.json`。配置以保留文件 inode 的受控写入触发
CPA watcher，marker 原子写入；不重启 API 服务：

```powershell
# 隔离：保留凭据，不清额度或冷却；事务依赖 CPA 配置热加载，不重启服务
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg -QuarantineClaudeOAuth
# 恢复：必须人工显式调用
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg -RestoreClaudeOAuth
```

Marker 固定记录 Claude OAuth route 的全部别名，以及隔离前/后的排除集合；恢复会
比较当前配置与隔离后集合，存在漂移即拒绝，不覆盖第三方改动。隔离前事务校验
Claude OAuth 凭据恰好一份、语义基线通过、`claude-oauth` lane 三次 idle、当前目录
含齐清单别名；三次 idle 快照在备份、策略投影和目录预检后紧邻配置写入，但不锁住入口；执行期间
应暂停本机自动或并行派发。隔离后要求这些别名全从 `/v1/models` 消失。失败会恢复配置和 marker，
然后验证原目录；热加载失败不触发容器重启，需在维护窗口另行处置。strict doctor
报告 `claude_lane=QUARANTINED` 与 `CLAUDE_OAUTH_CATALOG=blocked`。

普通 `-Apply` 会保留 Claude quarantine marker 与通配排除，避免无意重开路由，但
`-Apply` 本身仍会重启 CPA；隔离期间不需要为此运行 Apply。显式 restore 后才可按
常规维护窗口执行 Apply。Claude 隔离仅阻止后续模型路由，不撤销 OAuth 授权/刷新，
也不代表账号已解封、免限流或通过质量验收。

每次事务的 `/root/cpa-oauth-quarantine-backup-*` 在写入前保存并逐字节校验原
`config.yaml`、marker（若有）和 `cpa_policy.py`；历史按 keep-8 保留。事务失败时
自动回滚并读回原文件与目录，备份本身保留以便调查。

Antigravity 已登录通道使用独立的 `-QuarantineAntigravity` / `-RestoreAntigravity`。
它复用同一事务，选择 `antigravity` provider，只改
`oauth.excluded-models.antigravity` 与 `/opt/cliproxyapi/antigravity-quarantine.json`。
标记包含 `provider=antigravity`、该 provider 的全部别名、
`previous_provider_exclusions` / `applied_provider_exclusions` 和时间、原因。
恢复前核对排除表未漂移；Luna 的配置与标记保持独立。`-Apply` 在 Codex /
Antigravity 隔离标记存在时拒绝执行，避免维护时重新开放流量；Claude marker 的
Apply 保留行为见上节。严格 doctor 显示
`antigravity_lane=QUARANTINED`，语义门拒绝无标记停用、排除表漂移和意外开放退役模型。

这两个开关是应急处置能力，正常通道不自动停用。发生明确账号限制、认证异常或
持续配额拒绝时，先停止调用方任务，再按需隔离；不通过换模型、换账号、清冷却
继续请求。隔离只停止生成路由，后台 token 刷新继续，不能证明 Google 侧风险状态
已解除。事务会重启 CPA，执行前须确认当前请求已结束；失败恢复备份并复验。

Google 的 [Antigravity FAQ](https://antigravity.google/docs/faq#why-cant-i-use-third-party-software-such-as-claude-code-openclaw-or-opencode-with-my-antigravity-login)
明确说明第三方软件访问 Antigravity 违反其条款，可能导致账号暂停或终止，并建议
第三方编程工具使用 AI Studio 或 Gemini Enterprise API key。当前保留的 OAuth
通道受此风险约束；订阅、固定出口、inflight=2、低频使用与一次成功均不是防封号
保证。官方 API 迁移需要独立凭据、项目与计费预算，不能把订阅 OAuth 自动替换为 API。
质量异常先查精确模型路由、thinking、token 上限、上下文和流式结束状态；
`gemini-3.8-flash-high` 返回 `gemini-3.8-flash-n` 的已记录观察不能单独证明降智。

### Antigravity 冷却与人工复核停流

保留 OAuth 通道时，admission 对 Antigravity 使用完整窗口退避：不执行原有
10 秒提前半开探测；窗口到期后，只放行一个真实来流请求验证恢复，不主动生成
巡检流量。上游 `Retry-After` 与 Google 结构化错误详情中的等待时间取最长值，
超过一天也不截短。Responses、Chat Completions、Messages、Gemini 原生
`generateContent` / `streamGenerateContent` 共用同一 lane；不改写模型或请求体。

上游 `401/403`、错误体/SSE 中明确的账号或服务停用消息进入人工复核停流。
后续请求本地返回 `403 operator_review_required`，无自动重试提示；这不代表
所有普通 `403` 都是封号。健康状态的 `hold_reason` 区分认证/权限待复核和明确
服务限制，`strict_backoff`、`state_persisted` 与 `state_write_failed` 可检查防护状态。
仍在途的成功请求不能清除该停流。

systemd 以 `nobody` 运行，并使用 mode 0700 的 `StateDirectory=cpa-admission`。
`/var/lib/cpa-admission/antigravity-risk.json` 只记录版本、等待截止时间和脱敏停流原因，
以原子替换保存，不保存凭据、请求或回答。启动时文件缺失、格式错误会拒绝启动；
运行中保存失败会停止该 lane 并将健康状态标记为 degraded。文件须随部署初始化，
不能用服务重启、删除文件或 `-RestoreAntigravity` 自动清除风险状态。
每次实际请求上游前先写入 `unverified_request` 标记，全部在途请求结束后才保存
最终状态；若进程崩溃或后续保存失败，重启会保留该标记并要求人工复核，避免将
未确认完成的请求当作安全重试依据。HTTP 认证/权限状态和流式错误事件一到达就
锁存，不等待流结束。若首次预写即失败，请求会在接触上游前拒绝；恢复存储并重启
后仍须先成功预写才可放行，该分支没有已发生的上游调用需要保留。

因此风险文件是**写前标记**，不是“当前是否停流”的实时读数：任一在途请求都会让
磁盘短暂显示 `unverified_request`。`==lane-hold==` 门禁以运行中 admission 的
`/healthz` 为准（`hold_reason` 为权威，`unverified_request` + `inflight>0` 只标注
`note=write_ahead_inflight=N` 不判失败）；仅当 `/healthz` 不可达时才退回磁盘判定，
以保留崩溃锁存的失败关闭语义。2026-10-22 曾因只读磁盘导致正常流量下严格 doctor
误报 `HELD`。

人工恢复必须先停止调用方任务，检查官方客户端/官方用量和限制提示；确认认证、
权限或账号限制已解决并获得恢复授权后，等待所有 lane 的 inflight/pending 清零，
停止 admission、备份风险状态文件，再将 `hold_reason` 清为 null。真实等待窗口未到
不得缩短 `not_before`；仅在已确认官方恢复/配额重置且授权复核后才可清为 0。
保持文件 owner=nobody、group=nogroup、mode=0600 后启动服务，先查 `/healthz`，
再至多单发一次授权验证请求。恢复失败立即停流，不轮换账号、不清冷却反复试通。
隔离标记与风险停流相互独立；`-RestoreAntigravity` 仅恢复排除表。

现有 `sensitive-words`、`sensitive-words-replace` 只作用于 System Instruction，
保留为待单独复核的兼容补丁；它们不证明上游检测机制，也不证明混淆降低封号风险。
自然 user 提示词与代码标识符不再做 `requests.payload.replace`，避免改坏内容及
破坏 byte-stable prefix。旧部署残留的 user 替换规则须按备份、投影与回读流程单独
清除，不能用“仍在运行”推定为仍应保留；迁移官方 API 时再整体退役 System 替换。
日常质量/生成矩阵默认排除所有 OAuth lane，保持这一已有开关即可。

`-QuarantineOAuthLuna` 与 `-RestoreOAuthLuna` 是 L3 风控静默期的**流量硬门**：
把该 provider 的全部别名从可路由目录移除，使持有公共 key 的外部消费者也无法再触达
唯一 ChatGPT Plus 账号。分级处置口径见
[cpa-ban-throttle-incident-response.md](cpa-ban-throttle-incident-response.md)。

- **机制**：改写 `config.yaml` 的 `oauth-excluded-models.codex`（与 `-Apply`
  计算排除清单是同一条路径，方向相反），并写状态标记
  `/opt/cliproxyapi/oauth-quarantine.json`（`0600`）。标记字段：`version`、
  `state`、`aliases`、`previous_codex_exclusions`（隔离前的完整排除清单）、
  `applied_codex_exclusions`（隔离后的完整排除清单）、`since`、`reason`。
  标记不是投影文件，属于运行态。
- **精确恢复**：`-RestoreOAuthLuna` 不靠"删掉 Luna 条目"猜测，而是先校验
  标记的 `aliases` 与当前路由清单一致、当前 `codex` 与 `applied_codex_exclusions`
  逐项相等（不等即 `REFUSE OAuth quarantine config drift detected`），然后写回
  `previous_codex_exclusions`。因此隔离期间任何第三方对排除清单的改动都会被
  拒绝而不是被静默覆盖。
- **整账号语义**：标记必须列全该 provider 的 OAuth 别名（按路由清单现派生，
  2026-11-20 起不含已退役的 `gpt-5.6-luna`）。只列一部分的标记会被 `cpa_policy.py` 判为
  `must name every configured OAuth alias`，不允许用它授权更宽的阻断。
- **凭据边界**：只读取拓扑，不修改、不复制、不删除、不回放凭据 JSON；后台 token 刷新继续
  运行，slot 不会因静默期过期；不调用 `reset-quota`，不清除冷却状态。输出
  `OAUTH_CREDENTIAL_RETAINED=yes`、`QUOTA_STATE_RESET=no`。销毁凭据仍只有
  `-DeactivateOAuthLuna`。
- **前置拓扑校验**：事务开始前严格确认 auth 目录里恰好一个目标 provider OAuth
  凭据（含 token 字段）；允许已登记的 Codex / Antigravity 凭据共存，不符即
  `REFUSE`，不发生任何写入。
- **基线语义门**：写入前先跑一次 `cpa_policy.py <config>`，基线不合法即
  `REFUSE baseline_policy` 并回显策略日志。隔离事务不是用来"修复"一个已经
  漂移的配置的——漂移要先单独归因处理。
- **事务性**：备份 config.yaml 与标记到 `/root/cpa-oauth-quarantine-backup-*`，
  原子改写、`docker restart cli-proxy-api`、轮询本地目录直至 200，然后断言
  隔离方向（Luna 必须消失、清单外 ID fail-closed）或恢复方向（Luna 不再被
  排除），最后跑 `cpa_policy.py` 语义复验；任一步失败即 `restore_all` 并输出
  `ROLLBACK_VERIFIED` / `ROLLBACK_FAILED`。幂等性：重复隔离或对无标记状态执行
  恢复都会被拒绝，不会静默 no-op。
- **拒绝不重启**：回滚前用 `cmp -s` 比对 `config.yaml` 与备份。字节一致说明
  什么都没改、运行中的容器仍持有隔离前配置，于是输出
  `ROLLBACK_SKIPPED no_mutation` 并跳过重启与就绪探测；只有确有改动才
  `docker restart` 并输出 `ROLLBACK_VERIFIED`。因此"拒绝执行"不会造成一次
  无谓的全量容器重启。
- **`RESTORED_OAUTH_ALIASES=pending_catalog`** 是预期读数而非失败：恢复后
  CPA 需要一点时间把 OAuth 路由重新登记进 `/v1/models`，此刻目录尚未更新。
  真正的恢复确认看下一次 doctor 的 `luna_state=available` 或
  `available_partial`（`catalog_oauth_aliases` 非 `none`）。注意不要只盯
  `catalog_gpt6_luna`：裸名 `gpt-6-luna` 会因上游/账号侧授权变动而缺席，
  兼容别名仍在服务时 lane 就是可用的。
- **互斥**：与其他远端写事务共用
  `/run/vps-ssh-launcher-maintenance.lock` 的非阻塞 `flock`。
- **与 `-Apply` 的关系**：隔离期间 `-Apply` 拒绝执行（
  `REFUSE OAuth lane quarantine is active`），避免例行投影把排除清单改回原样
  而静默撤销风控决定；需要 apply 时先 `-RestoreOAuthLuna`。
- **doctor 读数**：`==oauth-quarantine==` 输出 `oauth_quarantine=` 之一：
  `none`（无标记、无阻断，正常）、`active`（标记与阻断集合一致，契约成立）、
  `UNAVAILABLE`（config.yaml 不可读，不阻断）、`UNMARKED_OAUTH_BLOCK`（阻断
  无标记）、`INVALID_MARKER`（标记不可读或字段不合法）、`INCONSISTENT`（标记
  与阻断集合不一致）。除 `none` / `active` / `UNAVAILABLE` 外都会
  `mark_fail oauth-quarantine`。
- **语义层防回归**：`cpa_policy.py` 在没有标记时禁止阻断 OAuth 路由
  （`POLICY_FAILED`）；有标记时要求被阻断集合与标记完全一致——漏阻断报
  "still served"，多阻断报 "outside the quarantine marker"。

## 相关证据

- [`20260926-bwg-cpa-oauth-quarantine-projection.md`](../change-evidence/20260926-bwg-cpa-oauth-quarantine-projection.md)：
  OAuth lane 可逆隔离的投影与单机受控验收（含隔离/恢复往返的 `config.yaml`
  SHA-256 证据、拒绝路径不重启的实测、`pending_catalog` 读数口径）。
- [`20260913-bwg-cpa-update.md`](../change-evidence/20260913-bwg-cpa-update.md)：
  公网 key / 缓存验证落地。
- [`20260913-bwg-cpa-risk-closeout.md`](../change-evidence/20260913-bwg-cpa-risk-closeout.md)：
  后续风控收口。
- [`20260913-bwg-cpa-global-limit-removal.md`](../change-evidence/20260913-bwg-cpa-global-limit-removal.md)：
  撤销全入口总并发 3，只保留每 IP 并发 6、10r/s、burst 10（排队处理，不使用
  nodelay）；OAuth、GLM、r1 不再共享全局 3 请求上限。任何后续账号级限流须
  依据实际负载，不把入口阈值当作上游官方配额或防封号保证。
- [`20260913-bwg-cpa-controlled-acceptance.md`](../change-evidence/20260913-bwg-cpa-controlled-acceptance.md)：
  真实 timer 触发与隔离过载/回滚验收。
- [`20260913-bwg-cpa-guardrails-closeout.md`](../change-evidence/20260913-bwg-cpa-guardrails-closeout.md)：
  guardrail/fail2ban 远端最终收口（含"目录接口失败/越权模型"与"冷却导致
  模型暂时缺席"的区分）。
- [`20260913-bwg-cpa-updater-backup-health.md`](../change-evidence/20260913-bwg-cpa-updater-backup-health.md)：
  updater 备份健康检查与远端投影复验。


## OAuth 持久化风险状态的人工恢复

Claude 使用 `claude-risk.json`，Antigravity 使用 `antigravity-risk.json`，均在
`/var/lib/cpa-admission/`；provider 独立，保留 version 1 的字段
`version/not_before/hold_reason`。升级只创建缺失的 Claude 初始文件，不覆盖旧风险
状态；旧 Antigravity 状态逐字节保留。回滚代码和 unit 时仍保留两份状态，禁止
恢复旧快照覆盖新风险或因回滚而缩短上游等待窗口。

Claude 的 `strict_backoff/state_persisted` 与 Antigravity 均须为 true。
`hold_reason` 非空时先停止调用方并核对官方界面、限额截止时间、凭据状态。
`retry_window_review_required` 表示缺少可信等待期限，并不等于已封号；CPA 错误头
传递缺口见 [Claude 风险说明](cpa-claude-account-risk.md)。

`unverified_request` 是 write-ahead 在途标记而非风险判决：2026-10-31 起
admission 启动时会把残留的 stale 标记自动清为 null 并开一个 90 秒有界复核窗
（窗内 429 带 retry_after，非 403），不再要求人工恢复；人工恢复流程自此只适用
真实风险理由（`authentication_required`/`account_restricted`/
`account_credits_exhausted`/`retry_window_review_required`/`state_write_failed`）。
10-20/21/31 三次重启 latch 事故（journal 见各 change-evidence 台账）即旧行为，
双车道释放实录见 `20261031-bwg-two-lane-unverified-latch-release.md`。

**WorkBuddy 6008 的当前分类（2026-11-14 修订）**：`6008 "Credits exhausted"`
属于可恢复的额度时间窗，进入请求所命中的 WorkBuddy admission lane 冷却阶梯，
不再新建 `account_credits_exhausted` 持久 hold。CN 与 INTL 分别使用
`workbuddy-risk.json`、`workbuddy-intl-risk.json`；对 INTL alias 收到的 6008
不会因 admission lane 状态而直接冷却 CN lane。INTL lane 的 `x0.00` 零成本
例外已随 `hy4flash-free` 退役（2026-11-17）而摘除——该 lane 现处关闭暗置态，
其声明的 `deepseek-v4.1-flash-sg`/`-intl` 均经上游排除表关闭，不产生流量。
CN lane 同日改挂付费 `hy4flash`（x0.03）并摘除 `zero_cost_models`：
计费门控对全 lane 生效，6008 仍按可恢复时间窗冷却、不落持久 hold。
lane 隔离仍只证明 admission 状态分开，不证明 WorkBuddy
scheduler 选择了同名 realm 的凭据，也不代表账号额度已重置。旧版本遗留的
`account_credits_exhausted` 状态仍可读；不要手动清理或缩短 `not_before`。
上游 `6008` 既可能出现在裸 `{"code":6008,...}`，也可能出现在 CPA
`upstream 429: {json}` 包装里，分类器须同时识别。

只有确认官方已恢复并授权人工恢复后，才在所有 lane 空闲的维护窗口停止 admission，
备份目标 provider 状态，把 `hold_reason` 改为 null；未到期不得缩短 `not_before`。
只有独立确认官方额度已重置且获准复核，才可将截止时间归零。保持目标文件
owner=nobody、group=nogroup、mode=0600，父目录 0700，再启动服务并检查 `/healthz`。
如需生成验收，另做一次明确授权的正常请求；失败立即停流。不得轮换账号、清除状态
重试，或以服务重启、目录 restore、通用 reset 探针解除此锁。

初始化状态不复制任何 OAuth token；缺失或损坏状态由服务拒绝启动。正常运行前的
write-ahead、流式信号到达即锁存和持久化失败停流对两个 provider 同样成立。

## `bwg` admission 换代事务契约

`cpa_bwg_guardrails.ps1 -Apply` 校验的是 `HEAD` 已提交哈希；当 `cpa-admission.py`
代际变化时，bulk `-Apply` 会按设计报 `REFUSE admission_pin_transition_pending` 并拒绝
捎带写入。须走带备份与失败回滚的原子换代事务，在同一事务内同步更新：

1. `/opt/cliproxyapi/cpa-admission.py`
2. `/opt/cliproxyapi/cpa-admission.json`
3. `/etc/vps-ssh-launcher/cpa-admission.sha256`
4. `/opt/cliproxyapi/cpa_request_guard.py` 与 `/usr/local/libexec/cpa_request_guard.py`：
   **必须**将 `scripts/remote/cpa_request_guard.py` 中的 `__SOURCE_SHA256__` 替换为新版
   `cpa-admission.py` 的 SHA-256 后再写入，禁止直接拷贝未渲染模板。

完整性校验脚本实际位于 `/usr/local/libexec/cpa-admission-integrity-check`（不在
`/usr/local/sbin/`）；通过后再重启 `cpa-admission.service` 并复验 `/healthz` 与 strict
doctor（`ADMISSION_INTEGRITY_OK`、`DOCTOR_CONTRACT_OK`）。
