# BWG + Aliyun 双机 CPA admission 未声明模型拒绝与封号信号留证落地（2026-12-12）

**性质**：真实远端写入留证（redaction-first）。时间均为 UTC；本记录不含任何凭据、令牌或能力路径。
**授权**：用户指令（2026-12-12）"授权按你的推荐/建议连续自动修复和优化，直至完成所有任务"，对应同日深审报告的裁决项 1–4 与 6；多机按 `AGENTS.md` 逐台执行，BWG 复验通过后才操作 Aliyun。

## 变更摘要

- `049a4770` cpa: refuse undeclared models in admission and cover every model route
  - admission 启动时从同目录 manifest 派生已声明模型集合；请求命名的模型既不属于任何 lane
    又未声明时本地返回 `404 model_undeclared`（`upstream_contacted=false`），journal 记
    `lane_reject lane=undeclared reason=model_undeclared`。
  - `requested_model` 的路径集合补齐到上游 v8.1.23 全部带顶层 `model` 的 JSON 端点；原生
    Gemini 路径的 `models/<名>` 前缀归一为裸名。
  - 完整性 pin 随本提交换代（`06c3a05a…` → `5e648fd8…`）。
- `9d51ddaf` cpa: keep per-credential ban evidence across container recreation
  - 四处容器重建路径在 `compose up` 前调用 `harvest_credential_ban_signals`；doctor 与
    Aliyun `-Observe` 读取「在役日志 + 账本」。
- `88e8d790` docs：连接池留证文档的机制表述更正、BWG 复验红灯补记、握手扣帧下代候选挂账。
- 本地门禁：`scripts/run_gates.ps1 -RunParallel` 两次全绿——`049a4770` 前
  `2083 passed, 32 skipped, 957 subtests passed`，`9d51ddaf` 前
  `2087 passed, 32 skipped, 957 subtests passed`。

对在役目录的影响：零。BWG 发布 7 个模型、Aliyun 5 个，均为已声明集合的子集
（`MODEL_IDS_UNKNOWN=none`、`catalog_contract undeclared=[]`）。

## 逐台执行与复验

### 1. BWG（先执行）

- **换代前只读预检**：在役脚本、已装 pin、request guard 内嵌哈希三处一致且等于上一代
  `06c3a05a…`；admission 与 manifest 哈希等于仓库 HEAD；无残留暂存文件；近 60 分钟
  admission 零请求、近 6 小时无上游调用。
- **reviewed deploy 预演**（`-DryRun`）：`ADMISSION_IDLE_OK`、`ADMISSION_INTEGRITY_OK`、
  `DRY_RUN_OK baseline=06c3a05a… candidate=5e648fd8… no_swap=true`。
- **reviewed deploy 执行**（`15:49:13Z`，事务内排他流量锁排空）：备份
  `/opt/cliproxyapi/backups/20261212T154912.734640181Z-admission-20261212b`，
  `ADMISSION_INTEGRITY_OK` ×2，`ADMISSION_SWAP_OK pin=5e648fd8…`。
- **换代后验证**：三件套一致（`5e648fd8…`）、`ADMISSION_INTEGRITY_OK`、启动零错误、
  healthz ok；`trae-solo-undefined` → `404 model_undeclared`、`upstream_contacted=False`、
  `0.03s`，journal `lane_reject lane=undeclared`。
- **doctor**：投影 17/17 `MATCH`、`admission-integrity=OK`、`admission-health=OK`、
  `MODEL_IDS_UNKNOWN=none`、`admission_lane_reject_reasons=model_cooldown:2,model_undeclared:1`。
- **`-Apply`**（`16:09:23Z`，为投影新版 `cpa-auto-update.sh`）：备份
  `/root/cpa-guardrails-backup-20261212T160923.010223420Z`、17 项
  `PROJECTION_HASH_VERIFIED`、`HEALTH_OK`、`READY_STATUS=200`、`GUARDRAILS_APPLIED`。
- **`-Apply` 后 doctor**：投影 17/17 `MATCH`、`runtime_binary_hash=MATCH`、
  `admission-integrity=OK`、`admission-health=OK`、`credential_ban_ledger_files=0`。
  红灯两盏，均为既有项且与当日 `14:26Z` 基线相同：`lane-hold=FAIL`
  （`antigravity-oauth:account_restricted`）与 `heartbeat-cpa-update=FAIL`
  （`04:01:48Z` 定时任务的陈旧失败，见连接池留证文档的更正段；未手动重跑）。

### 2. Aliyun（BWG 复验通过后执行）

- **Apply 前只读预检**：主机为上一代 admission（`06c3a05a…`）；残留 pin 基线
  `oauth.settings.codex` 3 名、`antigravity` 1 名；近 60 分钟 2 个自然请求、近 5 分钟零请求、
  各 lane `inflight=0`；近 30 分钟容器日志无登录/授权活动。
- **`-Apply`**（`16:12:42Z`）：备份 `/root/cpa-aliyun-guardrails-backup-20261212T161242.786904542Z`、
  4 项 `PROJECTION_HASH_VERIFIED`（admission `5e648fd8…`）、`CN_CONFIG_HARDENING_APPLIED`、
  `KEEPALIVE_CRON_INSTALLED`、`CADDY_RELOADED_OK`、`FAIL2BAN_CPA_CN_READY`、
  容器 Recreate→Recreated→Started、`WORKBUDDY_SESSION_HEALTH total=4 assumed_alive=4`、
  `ALIYUN_GUARDRAILS_APPLIED`。
- **`-Observe`**（Apply 后约 20 秒）：`ALIYUN_CPA_OBSERVE=OK`、4/4 `MATCH`、
  `config_hardening=OK`、**`oauth_settings_drift=none`**（残留 pin 已清）、
  `catalog_contract expected_count=5 undeclared=[] missing=[]`、
  `plugin_contract undeclared_enabled=['traework-provider']`（只报告，未变）、
  `credential_ban_signals_7d=0`、`credential_ban_ledger_files=0`（重建前的留存已执行，
  旧容器无信号行）。`wb_sweep=NO_DATA` 为容器刚重建的瞬态。
- **上线后验证**：`5e648fd8…` 在役、服务 active、启动零错误、healthz ok、容器重建后
  `[workbuddy] credits sweep done` 已出现、容器 `[error]`/panic 行为 0；
  `trae-solo-undefined` → `404 model_undeclared`、`upstream_contacted=False`、`0.03s`。

## 受控实战验收（生成级，零自动重试）

全部经各主机本地回环 `127.0.0.1:8318` 由 admission 单发执行。

| 主机 | 模型 | 结果 | 时间 |
| --- | --- | --- | --- |
| BWG | `deepseek-v4.1-flash`（workbuddy-oauth，经 `aliyun-cn-cpa` 委派） | HTTP `200`、`served=deepseek-v4.1-flash`、`finish=stop`、`'OK'`、`0.81s` | `15:51:05Z` |
| BWG | `glm-5.3-flash`（zhipu-coding-plan） | HTTP `429`、上游 `code=1308`"已达到 5 小时的使用上限，限额将在 2026-12-13 03:03:36 重置"；admission `lane_admit` 后如实转发并判 `capacity=true` | `15:49:43Z` |
| Aliyun | `deepseek-v4.1-flash`（workbuddy-oauth） | HTTP `200`、`served=deepseek-v4.1-flash`、`finish=stop`、`'OK'`、`0.44s` | `16:13:35Z` |

- `glm-5.3-flash` 的 `429` 是 zhipu 套餐自身的 5 小时额度耗尽，与本次改动无关：请求已被
  新一代 admission 正常放行并转发，上游原文返回。按纪律一发不重试，该模型在 BWG 上的
  `200` 完成证据留待额度重置后的自然流量或下一次验收。
- 两台主机的 `model_undeclared` 拒绝均未触上游，不消耗任何额度。
- **GitHub CI 回执**：`c097b282` 的 `CI` run `48996468446`（Static gates + Windows/Ubuntu ×
  Python 3.11/3.13 四个测试作业，5/5 `success`）与 `Documentation checks` run
  `48996468417`（`success`）。留存函数与证据函数的 bash 行为测试因此在 Linux 上也实际执行过。

## 回滚入口

- **BWG admission 换代**：回滚必须走另一次 reviewed deploy 事务（不得用普通 `-Apply`），
  源文件与 pin 取自 `/opt/cliproxyapi/backups/20261212T154912.734640181Z-admission-20261212b`
  （`cpa-admission.py`、`cpa_request_guard.py`、`cpa-admission.sha256` 三件同换）。
- **BWG 投影**：在维护锁下自 `/root/cpa-guardrails-backup-20261212T160923.010223420Z`
  恢复 `config.yaml` 与投影文件，并按 `scripts/cpa_bwg_guardrails.ps1 -Observe` 复验。
- **Aliyun**：在维护锁下自 `/root/cpa-aliyun-guardrails-backup-20261212T161242.786904542Z`
  恢复 `config.yaml` 等文件，并重启 `cli-proxy-api-cn` 与 `cpa-admission-cn.service`。
  回滚会把已退役车道的 `oauth.settings` 残留 pin 一并带回。
- Git 回滚不能代替远端恢复。

## 未做与边界

- `traework-provider` 插件保持 `enabled: true`、manifest 零声明：其模型在凭据登录后被
  admission 拒绝（`model_undeclared`），直到按目录清单声明 lane。未做它的接入、指纹或关键词配置。
- 未覆盖的模型端点：第二轮已处理，见文末「第二轮」。
- `oauth.settings.workbuddy` 的 4 条 INTL 旧条目不在 manifest 投影范围内，未触碰。
- 部署发生在 `15:49Z–16:13Z`（北京时间 23:49–00:13），以事务自带的排他流量锁与
  "近 60 分钟零请求"的 journal 证据作为空闲依据，而非操作者当面报告。

## 第二轮（`d800947e`，`16:41Z–16:44Z`）：续段日帽与不可读的图像编辑

**改动**（本地门禁 `2095 passed, 32 skipped, 957 subtests passed`；pin `5e648fd8…` → `c865a70a…`）：

- **流内日帽不再升级为车道级冷却。** fork 在每次上游发送前执行日帽，续段撞帽时 429 落在
  已发头的 200 流里；上游给流内错误帧打的是通用 `rate_limit_exceeded` 错误码，admission 的
  车道容量标记据此判为 `scope=lane`，健康的同车道凭据一起被拒。非流式路径对同一文案早已
  判为单凭据轮换。现流内探针采用同一消息判定（`antigravity_credential_switch_message`），
  该事件不参与容量判定；真实的限额文案仍判 `lane`（对照测试）。今天车道被锁且零凭据，
  属潜伏缺陷。
- **`/v1/images/edits` 回 `415 model_not_readable`。** 该端点的模型名在表单字段里，admission
  读不到，按压缩体 (`415 unsupported_content_encoding`) 的同一先例在读取请求体之前拒绝；
  JSON 的 `/v1/images/generations` 不受影响。
- **websocket 更正**：`/v1/live`、`/v1/realtime*` 与 `/v1/responses` 的升级传输不是绕过而是
  不支持——admission 转发时剥掉 `Upgrade`/`Connection` 逐跳头。runbook 此前把它写成未覆盖。
- **补丁文案对钉**：`test_daily_cap_message_is_pinned_between_the_fork_patch_and_admission`
  从 patches README 指定的现役构建补丁里渲染日帽文案，断言 admission 仍识别它（非流式与
  流内两条路径）。此前补丁与 admission 各写各的字面量，没有任何测试相连。

**BWG**：换代前三件套一致且等于 `5e648fd8…`，近一小时的请求均为本轮探针与 doctor；
`-DryRun` → `DRY_RUN_OK baseline=5e648fd8… candidate=c865a70a…`；
reviewed deploy（`16:41:28Z`）→ 备份
`/opt/cliproxyapi/backups/20261212T164128.775192827Z-admission-20261213`、
`ADMISSION_SWAP_OK pin=c865a70a…`。换代后：三件套一致、`ADMISSION_INTEGRITY_OK`、启动零错误、
healthz ok；`trae-solo-undefined` → `404 model_undeclared`（回归无碍）；
`/v1/images/edits`（multipart，车道模型名）→ `415 model_not_readable`、`upstream_contacted=False`；
`deepseek-v4.1-flash` → HTTP `200`、`finish=stop`、`'OK'`、`2.07s`（`16:41:56Z`）。
doctor：投影 17/17 `MATCH`、`admission-integrity=OK`、`admission-health=OK`、
`MODEL_IDS_UNKNOWN=none`，红灯仍只有既有的 `lane-hold` 与 `heartbeat-cpa-update`。

**Aliyun**：Apply 前预检 `oauth.settings.codex=[]`、`antigravity=[]`，近 5 分钟零请求，
无登录活动；`-Apply`（`16:42:54Z`）→ 备份
`/root/cpa-aliyun-guardrails-backup-20261212T164254.125406770Z`、4 项
`PROJECTION_HASH_VERIFIED`（admission `c865a70a…`）、容器重建启动、
`WORKBUDDY_SESSION_HEALTH total=4 assumed_alive=4`、`ALIYUN_GUARDRAILS_APPLIED`。
`-Observe` → `ALIYUN_CPA_OBSERVE=OK`、4/4 `MATCH`、`oauth_settings_drift=none`、
`catalog_contract undeclared=[]`。上线后：`cpa-admission-cn` active（`00:42:56 CST`）、
启动零错误、容器 `[error]`/panic 行为 0；未声明 → `404 model_undeclared`；
`/v1/images/edits` → `415 model_not_readable`；`deepseek-v4.1-flash` → HTTP `200`、
`finish=stop`、`'OK'`、`0.51s`（`16:43:18Z`）。

**回滚入口（第二轮）**：BWG 自
`/opt/cliproxyapi/backups/20261212T164128.775192827Z-admission-20261213` 以另一次 reviewed deploy
事务恢复上一代三件套（`5e648fd8…`）；Aliyun 自
`/root/cpa-aliyun-guardrails-backup-20261212T164254.125406770Z` 恢复并重启容器与
`cpa-admission-cn.service`。

**边界**：`/v1/images/edits` 现在不再经网关提供（此前零流量、无声明模型支持）；
要在网关上提供图像编辑，先给 `requested_model` 补表单字段解析。Aliyun 新容器启动约 1 分钟时
日志里尚无 `credits sweep done`（`wb_sweep=NO_DATA` 为瞬态）。

**GitHub CI 回执**：`b3a88fb2`（承载 `d800947e`）的 `CI` run `48999389187`（Static gates +
Windows/Ubuntu × Python 3.11/3.13，5/5 `success`）与 `Documentation checks` run
`48999389309`（`success`）。补丁文案对钉测试因此在四个平台上各跑过一遍。回执补记提交
`46e9714a` 为纯文档，只触发 `Documentation checks`（run `49000114348`，`success`）。

**部署后复查**（`16:59Z`，BWG 换代后 18 分钟、Aliyun 重建后 17 分钟；只读，不发上游请求）：

- BWG：三件套一致（`c865a70a…`）、`cpa-admission` 零重启、admission 日志零错误零 5xx、
  healthz ok、账本 0 文件；近 40 分钟 journal 只有本轮探针（未声明拒绝 1 次、
  `deepseek-v4.1-flash` 200 一次）。容器日志唯一的 `[error]` 行是 `10:17:37Z` 的
  `gpt-6.3-astra` 502（`server_is_overloaded`，当日新模型容量饱和的已知记录，早于本轮改动）。
  本轮 BWG 的 `-Apply` 只重启了容器（`StartedAt`=`16:09:29Z`）而没有重建，日志自容器创建起
  累计，这类计数要按时间戳过滤。
- Aliyun：`cpa-admission-cn` 零重启、admission 零错误零 5xx、容器 `[error]`/panic 0 行、
  `credits sweep done` 已出现 1 次（上文 `wb_sweep=NO_DATA` 瞬态已消）、healthz ok、账本 0 文件。
  journal 另有 `16:43:02Z` 一次 `lane=passthrough model=other` 的 200（容器启动 6 秒后），
  判断为 apply 脚本的启动后自检，未逐项核对。

**补充验收**（`17:10–17:11Z`，只读，不发上游请求；逐台执行同一脚本）——此前有三条路径
只有本地测试证据：

- **原生 Gemini 路由的前缀归一（受控实战）**：双机各发三发本地拒绝请求——
  `POST /v1beta/models/models/trae-solo-undefined:generateContent`（带前缀拼写）、同一路径的
  裸名拼写、`POST /v1/alpha/search`——均 `404 model_undeclared`、`upstream_contacted=false`、
  未触上游。journal 三行都是 `lane=undeclared model=trae-solo-undefined`：带前缀的拼写在
  部署字节上被归一为裸名。
- **流内日帽判定（真机进程内，模拟事件）**：真上游打不出这个事件（Antigravity 车道零凭据、
  零模型）；admission 配置强制监听 8318，流量锁与运行回执路径写死在 `/run/cpa-admission`，
  也不能另起隔离实例做端到端。改为在双机上以 `runpy` 加载部署的 `cpa-admission.py` 与生产
  `cpa-admission.json`，只调纯函数（不联网、不写文件）。主机 Python 均为 `3.12.3`；三种
  流内日帽帧均 `scope=None`，对照的普通限额帧 `scope=lane`；非流式日帽 429 判单凭据轮换、
  近似文案不判；`/v1/decisions`、`/v1/alpha/search`、`/v1/videos*`、`/v1/tts` 等九个端点
  均读出模型名。双机 24/24 `PASS`。
- **封号信号留存（真 docker 演练，临时账本目录）**：BWG 用真容器日志演练，「有信号」支写入
  `<容器id前12位>.log`、首字段为 RFC3339 纳秒时间戳、落在 doctor 的 168h 过滤窗内，
  9 天前的旧文件被清；「无信号」支不留文件。Aliyun 当前容器日志没有 `auth_file=` 行，
  「有信号」支无法用真实日志演练，只验到「无信号」与清旧文件两支；该函数四处逐字节相同，
  并已在 Linux CI 用假 docker 覆盖。两机生产账本目录演练前后均为 0 文件，临时目录已删。
- **投影**：同一脚本复核 `cpa-admission.py`、`cpa-admission.json`、`cpa_provider_routes.json`
  在双机的 sha256 均等于 HEAD；自 `d800947e` 起仓库只改过本文档，无需再投影。

**欠账闭合**（`2026-12-13 16:22Z`，只读）：上文欠的 BWG `glm-5.3-flash` `200` 完成证据由自然流量
补齐——自 `d800947e` 换代起，BWG admission journal 里 `zhipu-coding-plan` 车道该模型的
`upstream_result` 共 2 发，均为 `200`，无 429。同次核对：双机在役 admission 已是
`525468fe…`（2026-12-13 Trae CN 接入后的新一代，见同日两份留证），`traework-oauth` 车道
接入以来双机 10 发全 `200`（均为验收探针，尚无自然流量）、零拒绝、零封号信号。
