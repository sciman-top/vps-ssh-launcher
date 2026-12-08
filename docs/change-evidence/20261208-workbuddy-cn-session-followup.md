# WorkBuddy CN 加固后会话再次失效复核（2026-12-08）

性质：用户要求深挖频繁掉线并尽量长期在线；先只读取证，随后按连续授权完成插件修复、备份部署与单发业务验收。下文保留各阶段证据，最终生产状态以文末 `1.0.2-hardened.3` 验收为准。本文时间使用北京时间（UTC+8）。

## 本次确认

- 20:50 实机：Aliyun 容器启动于 12-07 21:27:18，`RestartCount=0`；注册版本 `1.0.2-hardened`，插件 SHA-256 为 `e57b87ea3d2cad3101813df28e2ed819c080186bce49d3b1b5571be739800225`，与昨日部署件一致。并非加固未加载或被升级覆盖。
- 12-08 03:28，credits sweep 为 `total=5 refreshed=5 failed=0`。04:00:52 起多枚账号 billing 接口同步返回 HTML 401；10:28 为 `total=5 refreshed=1 failed=4`。
- 10:30:58、10:31:06、10:31:14、10:31:22 的四次 keepalive 后，插件各写一条 `session dead ... not auto-disabling`；10:31:30 的另一枚刷新成功。管理接口 HTTP 200 是包装状态，不代表其中每枚刷新成功。插件日志的 `refresh token expired` 是 `markSessionDead` 固定文案，不能据此认定 JWT 已过期；源码该分支识别的是 12153/offline-session 错误。
- 20:50 dry-run：当前凭据 `total=4 assumed_alive=4 probe_failed=0 needs_relogin=0`。其中两枚 access token 于 20:05/20:06 签发，不能把账号池恢复当作原会话持续在线。20:28 credits sweep 为 `total=4 refreshed=4 failed=0`，这里只是积分查询成功，未证明可续期或对话成功。
- cron 日志 12-07 04:20、12-08 02:20、12-08 10:20、12-08 18:20 存在运行记录，近期均 `due=0 status=noop`；不是 cron 未安装。健康汇总依据磁盘 note，可能滞后于上游拒绝，`assumed_alive` 必须保留其不确定含义。

## 根因分层与更正

1. 已知可修复风险：同一轮换会话多方持有、刷新竞态、异步 watcher 下旧 RT 重放。昨日部署的按账号单飞、磁盘采纳和新 token 保存可以降低这些风险。
2. 新证据：部署加固后仍有多枚会话同步失效，说明上述修复不足以保证长期在线。不能仅凭同步失效证明具体服务端策略，也未排除所有其他持有方；本轮未再次读取本机账号库或 bwg 归档凭据。
3. 官方 Keycloak 文档说明离线 token 必须在 Offline Session Idle 内刷新；启用 Offline Session Max Limited 时持续刷新仍受最大寿命限制；启用 Revoke Refresh Token 时旧离线 token 不可复用。WorkBuddy 的具体参数不可见，不能套用默认天数。
4. 因此更正昨日台账中的绝对结论：“根因就是周期性批量清扫”“与刷新频率完全无关”“唯一存活探针”均超过证据边界。当前可确认的是服务端提前拒绝部分会话，本地重放属于另一个应消除的风险。设备头差异没有被证明会导致吊销，不能把头部调整作为已证实的续命措施。

## 外部来源（本轮重新读取）

- [Keycloak Offline Access](https://www.keycloak.org/docs/latest/server_admin/index.html#_offline-access)：Idle/Max、一次性 RT 与保存新 RT 的官方机制；并非 WorkBuddy realm 配置证明。
- [社区 #296](https://github.com/misakano7545/workbuddy2api-panel/issues/296)：有持续保活仍批量失效及新签发 token 提前 401 的报告；维护者也报告自身账号未遭遇某一波，不能外推为全网统一周期。
- [社区 #22](https://github.com/yreidev/workbuddy2api-panel/issues/22)：同类 12153 症状，根因信息有限。
- [WorkBuddy 加固 PR #5](https://github.com/luode0320/cpa-workbuddy-plugin/pull/5)：截至本轮仍 OPEN，head `d535d5c63269c53089ae277dfdeded664013b3f5`。最新 WorkBuddy provider 发布件仍为 `workbuddy-provider-v1.0.2`；仓库 `releases/latest` 属其他 provider，不能据此升级。
- [插件固定源码](https://github.com/sciman-top/cpa-workbuddy-plugin/blob/d535d5c63269c53089ae277dfdeded664013b3f5/workbuddy/keepalive.go)：核对按账号单飞和 `markSessionDead` 文案。
- [多进程重复续期风险](https://github.com/magpie-community/plugins/issues/332)：进程内锁不覆盖其他持有方。社区互引的分析不等于独立实测。

## 当前处置与验证边界

保留现有单一持有方、串行有界续期、刷新前磁盘复核、刷新后读回及 429 停止；不加刷新频率、不改设备身份或出口、不增加重试。已失效会话由账号本人重新登录，无法在没有上游支持的情况下自动恢复。

完整 `cpa_aliyun_guardrails.ps1 -Observe` 退出 1：在保活段前被路由哈希与 zcode 配置差异阻断。工作区有并行改动，未将其认定为本事故根因，也未执行完整 Apply。之后通过共用 `Invoke-LauncherRemoteCommand` 合并只读探针，独立核对插件、日志及保活 dry-run，命令退出 0。日志仅输出脱敏片段与汇总，不读取或输出完整凭据。

本轮只证明当前插件加载、历史失效及本地观测状态；未进行新的 OAuth live 请求，未取得长期持续在线验收。当前目标仍为 PARTIAL：没有证据支持承诺彻底消除所有重登。需要服务方披露吊销原因或支持更稳定的正式认证方式，才能关闭服务端因素。

回滚：仅撤销本轮 runbook 更正及本文件；无生产回滚动作。昨日插件备份路径见 12-07 原台账，本轮不触碰。

## 后续客户端修复：配置漂移不得遮蔽健康告警

用户追问后继续检查，确认 `-Observe` 的 config-hardening Python 返回非零时会被 `set -e` 提前终止，后面的保活健康及重登提示完全不执行。已改为记录 `DRIFT_FAIL=1` 后继续；最终仍返回漂移失败，不把异常伪装为成功。

新增执行真实 Bash 控制流的回归，分别注入检查成功/失败：两者都必须走到后续告警，最终退出码分别为 0/1。相关集 `24 passed, 4 subtests passed`，改动测试文件 Ruff check/format 通过。21:05 实机 `-Observe` 返回 `ALIYUN_CPA_OBSERVE=OK`，4 项投影匹配、4 枚 `assumed_alive`；期间其他操作重建了容器（运行约 2 分钟），不再沿用上一快照的无重启断言。

全仓门禁未通过：首次停在并行抓包隔离改动的格式检查；Runtime 门禁为 `3 failed, 2025 passed, 32 skipped, 942 subtests passed`，失败均位于其他工作新增的 `test_cpa_capture_isolation.py`。未吸收或修复该切片。本次 wrapper 修复在本机执行并已向真实主机发出只读观察，不需要安装脚本或重启生产。

## 连续授权后的插件修复与部署（22:55）

### 已确认的两个客户端缺陷

1. `refreshTokensSingleFlight` 先查进程缓存、后读磁盘。已有 `oldRT -> rotatedRT` 缓存时，用户重新登录写入第三个 RT，迟到的 oldRT 请求仍可拿到旧 rotatedRT，再覆盖新登录。修复为磁盘优先；等待旧 flight 后及上游响应后再次核对磁盘；保活持久化前若凭据已变化则拒绝旧写入。这些检查减少并发窗口，但并非跨进程文件 CAS，也不能替代单一持有方。
2. `markSessionDead` 只写 note，scheduler、内部 fallback 和 executor 都未持续排除该会话，且 auth.parse 重建 note 可能抹去警告。修复为 `session_dead_refresh_sha256` 绑定确切 RT 的摘要，保留到 provider storage；metadata 给 scheduler 排除，内部 fallback 与两个 executor 最终拦截。进程内同步拒绝状态以覆盖 watcher 延迟；不改人工 `disabled`。同 UID 重登后 RT 不同，旧摘要自然失效，不形成账号永久禁用。

### 可复现源码与测试

- 基础 revision：`sciman-top/cpa-workbuddy-plugin@d535d5c63269c53089ae277dfdeded664013b3f5`。
- 本仓补丁：`scripts/patches/workbuddy-v1.0.2-hardened-session-generation.patch`。隔离 checkout 位于 `outputs/workbuddy-session-fix`；补丁可用 `git apply` 施加到该固定 revision。
- WSL Ubuntu-24.04、Go `1.26.10`（生产宿主二进制同版本），`go test -race -timeout 6m -count=1 ./...` 最终退出 0：`ok .../workbuddy 190.055s`；`go vet ./...` 退出 0。
- 新回归覆盖磁盘重登优先于旧缓存、标记磁盘往返、健康候选优先于死候选、流式/非流式入口拒绝、同 UID 新 token 恢复。全量重复运行曾被既有测试生成的 `workbuddy/data/workbuddy-failover.json` 污染；移到隔离输出保留后，原失败单测和全量均通过。未改生产行为绕过测试。
- 构建：`CGO_ENABLED=1 go build -trimpath -buildmode=c-shared -ldflags "-s -w -X main.version=1.0.2-hardened.2" -o dist/workbuddy-provider.so .`。
- 新 `.so` SHA-256：`a5a9201330d8261beec6173ba0e76b83b0570086cdaffe514298b95a883e8038`。
- 相同生产镜像下，`--network none` + 空认证目录隔离加载成功；没有挂载真实凭据。首次隔离配置误用 config-version 2 被拒，改为生产 schema 8 后通过；网络/只读 KV 警告属于隔离条件，不作为业务通过证据。

### 真实部署与验收

- 预演与执行脚本：`outputs/workbuddy-session-deploy-20261208.ps1`（默认只读预演，`-Apply` 写入）。真实执行前检查旧/新 hash；持有维护锁和 admission `requests.lock`，锁内再次确认全部车道 `inflight=0 pending=0`；备份后原子替换并重建单个 CPA 容器；失败自动恢复旧插件。不覆盖任何认证文件。
- 备份：`/opt/cliproxyapi-cn/backups/20261208T145526.880777013Z-session-generation/workbuddy-provider.so`。
- 结果：`PLUGIN_SESSION_GENERATION_DEPLOYED`；镜像 ID 保持 `sha256:2acc9671f20486cbad68fde48175a74871e25bd097d044d3795852c7afb025e6`，config hash 未变，日志注册 `1.0.2-hardened.2`。
- 22:55 部署后 `-Observe`：`ALIYUN_CPA_OBSERVE=OK`、4 项 MATCH、4 枚 assumed_alive、needs_relogin=0；cron/logrotate 存在。
- 单次零重试业务验收：`deepseek-v4.1-flash` 经 admission 返回 HTTP 200，SSE `[DONE]`，内容含 PONG，耗时 0.81s。仅证明这一条受控请求成功。
- **尚无长期在线证明**：没有人为构造真实账号吊销；死会话阻断及重登恢复以隔离回归验证。服务端吊销策略仍未知，已失效会话依然需要本人重登。

最终本仓 `scripts/run_gates.ps1 -RunParallel` 退出 0：`2030 passed, 32 skipped, 942 subtests passed`（89.96s），catalog/build、Bandit、Ruff/format、Mypy 均通过。此前其他切片失败已由并行工作处理；本轮不将它们归为 WorkBuddy 修复内容。

23:05 中断恢复后的只读复验：容器持续运行约 10 分钟，`ALIYUN_CPA_OBSERVE=OK`、4 项 MATCH、4 枚 assumed_alive、needs_relogin=0；未追加 OAuth 刷新或对话请求。补丁反向应用检查与文档检查再次通过。

### 最后独立复核追加的兼容性修复

独立复核确认两个遗漏：扁平/第三方凭据解析未提取死亡摘要；磁盘采纳分支先于死亡检查返回成功，可能将磁盘已标死的 token 交给宿主并丢失摘要。补充三种格式统一读取摘要，并在各磁盘采纳阶段拒绝已确认死亡的代际（含与内存 RT 相同的情况）。新增两组回归，定向 `go test -race` 与 `go vet` 通过；相同生产镜像无网络、空凭据隔离加载 `1.0.2-hardened.3` 成功。

### 最终构建与生产验收（23:15）

- 最终完整竞态测试 `go test -race -timeout 6m -count=1 ./...` 退出 0：`ok .../workbuddy 190.128s`。此结果覆盖上述最后两处修复；`go vet` 与定向竞态测试也通过。
- 最终构建版本 `1.0.2-hardened.3`，沿用上述构建命令并替换版本参数；SHA-256 为 `68a862cf6ccb2651aed146a07d585ca368a1990cbbc689441e060278192d6231`。本仓补丁已包含最后两处修复。
- 23:15 在维护锁及 admission 排空锁内，确认各车道空闲后备份并原子替换 h2；部署退出 0，镜像 ID 与配置 hash 未变。h2 备份：`/opt/cliproxyapi-cn/backups/20261208T151507.617911248Z-session-generation/workbuddy-provider.so`，SHA-256 `a5a9201330d8261beec6173ba0e76b83b0570086cdaffe514298b95a883e8038`。
- 新容器注册日志确认 `version=1.0.2-hardened.3`；生产 `.so` 读回 hash 与最终构建相符，`RestartCount=0`（仅新容器计数）。
- 部署后 `-Observe` 退出 0：`ALIYUN_CPA_OBSERVE=OK`、4 项投影 MATCH、4 枚 `assumed_alive`、`needs_relogin=0`；此为磁盘及本地状态观察，没有强制刷新账号。
- 最终构建一次零重试业务请求：`deepseek-v4.1-flash` 经 admission 返回 HTTP 200、SSE `[DONE]`、PONG，耗时 0.75s。没有追加重试或逐号探测。
- 验证分层：源码/测试及可复现补丁通过；生产文件投影与宿主加载通过；一次受控业务请求通过；长期自然在线仍未验收，无法从单发成功推导全部账号可续期。

回滚插件：在维护/排空锁内，从所选备份原子恢复 `/opt/cliproxyapi-cn/plugins/workbuddy-provider.so`，执行 `docker compose -f /opt/cliproxyapi-cn/compose.yml up -d --force-recreate --pull never`，核对 hash、注册版本和就绪。回退本次 h3 至 h2 使用 `20261208T151507.617911248Z-session-generation` 备份并核对 `a5a92013…`；回退整套今日插件修改至昨日 h1 使用 `20261208T145526.880777013Z-session-generation` 备份并核对 `e57b87ea…`。只回退插件，不回退认证目录或整份配置。

Git 交付过程：部署验收时工作区存在其他并行改动，`main` 与 `origin/main` 分叉，因此当时尚未提交或推送。随后用户明确授权提交、合并、清理和推送；WorkBuddy 修复与桌面容量诊断分开提交，合并两端历史。runbook 一处冲突经用户确认保留两侧说明，并将升级前“死号仍可调度”更新为 h3 的实际行为。主仓本地及远端原本均只有 `main`，只有主工作目录，没有辅助分支或工作树需要删除；保留主工作目录及 `main`。推送前重新验证合并结果，最终远端交付状态以 Git 读回结果为准。
