# BWG CPA 握手期过载重试上线与开启（2026-12-07）

**性质**：真实远端写入 + release 级证据留档（redaction-first）。时间均为 UTC
（WSL 编译 `13:56:27Z–14:01:15Z`，BWG 镜像构建 `14:14:23Z–14:14:31Z`，BWG 换芯
`14:16:01Z–14:16:05Z`，护栏 `-Apply`（关闭态）`14:19Z`，护栏 `-Apply`（开启）
`14:25:41Z`，受控单发 `14:29:08Z`；本地记 2026-12-07）。
**授权**：用户指令（2026-12-07）"授权按你的推荐/建议连续自动修复和优化，直至完成所有任务。"
其推荐项 B = 对订阅 GPT 的握手期过载拒绝做有界窗内重试；该项明确标注会推翻既往
"不增上游接触"的裁决，须用户点头。

## 裁决

| 事项 | 结论 | 依据 |
|---|---|---|
| 根因 | OpenAI 上游对 chatgpt-oauth 车道逐发容量裁定，网关侧不可根治 | 72h journal（12-04 12:00Z→12-07 11:49Z）：188 发到达上游，123 成、61 发 `server_is_overloaded`（32.4%），另 4 发客户端断开；每个活跃半小时桶均在 20–38%，无错峰规律；同主机同时段 astra 960 发、deepseek 178 发、glm 约 210 发容量失败为 0；openai/codex #56346/#43337/#64598/#64986 仍开、无官方回复 |
| 处置 | fork 叠层：握手期过载在同一凭据上有界重发 | 失败流形状（5 份保留转储）：`response.created → response.in_progress → response.metadata → event: error(server_is_overloaded)`，拒绝帧紧随握手、其间无任何生成事件；同秒一成一败说明逐发独立 |
| 与既往"关闭 bootstrap 扣帧"的关系 | 不冲突，重试的扣帧更窄 | 2026-09-28 关闭 `stream-bootstrap-buffering` 是因为它扣到首个生成事件（首字节晚 9–10s）；本叠层只扣握手帧，遇到第一个非握手帧立即放行 |

## 叠层内容

- 补丁 `scripts/patches/cpa-v8.1.17-daily-cap-overload-retry.patch`
  （`3d0bc53ab4d4904ca73a242535f64e4ef6a9e5318553cb4c234432db86a0045e`，55005 字节，13 个 diff 头）：
  已评审的 daily-cap 叠层（六个文件与 `cpa-v8.1.17-daily-cap.patch` 逐字节一致）+ 过载重试。
- 实现：`CodexExecutor.ExecuteStream`（SSE 路径）拿到 200 响应后，由握手嗅探体逐帧读取。
  握手帧暂存；遇到过载拒绝帧返回 `*codexOverloadSniffedError`（下游尚未收到任何字节）；
  遇到任何非握手帧立即放行并把暂存字节原样交还，此后纯透传。重试循环在过载时退避后
  用 `httpReq.GetBody()` + 克隆的头重发同一请求；预算耗尽返回上游扣帧路径同款的过载错误。
- 配置：`upstream.codex.overload-retry`（`enabled` / `max-attempts` / `initial-delay` /
  `max-delay`），上游默认关闭；`max-attempts` 默认 2、上限 4；`initial-delay` 默认 2s，
  逐次翻倍，未设 `max-delay` 时上限 30s。
- 不重放的保证：嗅探在第一个非握手帧处结束；任何输出、工具调用、推理增量出现后不再重试。
  非过载的终态失败（策略、鉴权）原样流内投递。
- **实证测试抓到的缺陷**：新键最初未在 `internal/config/config_v8.go` 登记，
  `upstream.codex.overload-retry` 被静默丢弃（读回 `Enabled:false`）。该迁移表按结构体叶子
  字段映射，须为每个叶子登记规范路径与旧扁平路径；`TestCodexOverloadRetryYAMLRoundTrip`
  与 `TestCodexOverloadRetryMigratesFromLegacyCodexPath` 钉住。

## 构建与镜像

- 纯净基线：`v8.1.17`（`b2e9927fc1f8be7e4c801f1bec58a8fe6c2a3f00`）；源码包 sha
  `86a62b1ca990fa9caf6cf71a1b281c12b5cac6bf50b4c40d762d9f758ec9f9c2`（与上一代相同）。
- 构建站点=本地 WSL：`scripts/cpa_fork_rebuild.ps1 -BuildSite local -Apply`
  （`go1.26.10 linux/amd64`，glibc 2.39）。构建门 `OVERLAY_TESTS_OK`
  （config / thinking / helps / cache / pluginhost 全绿；executor 定向测试含过载重试测试）。
  构建门的 executor 定向正则已扩展到 `TestCodexOverloadRetry|TestCodexHandshakeSniffingBody`，
  否则新测试只被编译、不被执行。
- 二进制 sha：`b1695ef6e8850c46626100774d40c1d652364311db4d19f6c85927e2f3116329`；
  `GLIBC > 2.36` 符号 0 个（最高 `GLIBC_2.34`），`__isoc23_*` 0 个。
- 派生镜像：`cli-proxy-api-fork:v8.1.17-daily-cap-overload-retry` =
  `sha256:d8476ac5439fad0096d34225a8dde834090e05d2fbfc58bae304556a8960e831`；基底
  `eceasy/cli-proxy-api:v8.1.17@sha256:e82783f73cfa5032d0b8f6c028117574b2d1c2ddca22b3f00aff41708d3e03ac`，
  与运行中镜像的基底摘要一致（`base_matches_running=yes`）；`BOOKWORM_SMOKE_OK`、
  `OVERLAY_IDENTITY_OK`、`BUILT_BINARY_SHA_OK`。
- 仓内提交：`794707e`（叠层 + 仓库接入 + pin）、`95a2bd4`（策略翻转开启）；
  `scripts/run_gates.ps1 -RunParallel` 两次均退出码 0（`2019 passed, 32 skipped`）。

## 上线事务（BWG）

1. **上传**：SFTP 至 `/var/tmp/cpa-v8117-overload-retry-output/`，远端 sha 校验
   `BINARY_UPLOAD_VERIFIED_OK`。
2. **换芯（关键关闭态）**：干跑 `PREFLIGHT_OK` → `DRY_RUN_OK`；执行
   备份 `/opt/cliproxyapi/backups/20261207T141601.134145696Z-swap-v8117-dailycap-to-overload-retry`
   → `DRAIN_OK` → `IMAGE_ID_READBACK_OK` → `OVERLAY_STAMP_SEEN` → `START_LOG_CLEAN
   version=v8.1.17 overlays=daily-cap+overload-retry` → `RUNTIME_BINARY_OK` →
   `READINESS_OK` → `AUTH_BYTES_UNCHANGED` → `LANE_STATE_DELTA=none` → `SWAP_OK`。零回滚。
3. **护栏 `-Apply`（关闭态）**：备份 `/root/cpa-guardrails-backup-20261207T141917.108365836Z`，
   17 项 `PROJECTION_HASH_VERIFIED`，`config-mount-bytes=MATCH`，`READY_STATUS=200`，
   `GUARDRAILS_APPLIED`。
4. **doctor（关闭态）**：`runtime_binary_hash=MATCH`、`POLICY_OK`、`semantic-policy=OK`、
   `admission-integrity=OK`。剩余 FAIL 均与本代无关：`model-input-modalities` /
   `model-max-context-length` / `model-context-catalog`（并行会话当日新开模型的上下文钉值未收尾）、
   `lane-hold`（antigravity-oauth `account_restricted` 的预期 fail-closed 告警）。
5. **护栏 `-Apply`（开启）**：备份 `/root/cpa-guardrails-backup-20261207T142541.122158761Z`，
   17 项 `PROJECTION_HASH_VERIFIED`，`READY_STATUS=200`，`GUARDRAILS_APPLIED`；生效时刻
   `14:25:48Z`。读回 `overload-retry={'enabled': True, 'max-attempts': 2, 'initial-delay': '2s'}`，
   同组 `stream-bootstrap-buffering` 仍为 `False`；容器内二进制仍为 `b1695ef6…`，
   `restarts=0`，无 `panic`/`fatal error`，`cpa-admission` active。

## 受控实战

**公网全链单发**（`scripts/cpa_stream_acceptance.py --model gpt-6.1-sol --timeout 90`，
`14:29:08.973Z`，经现役 `codex_local_access` provider，零重试）：
`result=PASS`、HTTP 200、`completed_ms=14359`、`data_event_count=9`、`text_matches=true`、
`retries=0`、`capacity_marker=false`。服务器侧 admission 记为
`model=gpt-6.1-sol capacity=false protocol_result=completed sse_events=9`，与客户端一致。

## 同日附带修复：doctor 的三项模型上下文红灯

关闭态 doctor 剩余的三项 FAIL（`model-input-modalities`、`model-max-context-length`、
`model-context-catalog`）自 2026-12-06 CN 迁移起存在，与本叠层无关，一并修复
（提交 `308e5f9`，护栏 `-Apply` 备份
`/root/cpa-guardrails-backup-20261207T150322.566412495Z`）：

- **公布值偏小**：BWG 上的 WorkBuddy CN 模型经 `aliyun-cn-cpa` 兼容通道委派到 Aliyun。
  `oauth.settings.workbuddy-provider` 的 `max-context-length: 1000000` 只作用于插件自行注册的模型，
  不作用于兼容通道，因此该通道对 `deepseek-v4.1-flash`、`hy4flash`、`mimo-v2.6-pro` 公布默认的
  272000。投影器现在只为清单钉了值的模型在委派通道写入同一钉值；清单未钉的
  （`glm-5.3-flash-wb`、`glm-5.4-wb`、`minimax-m4`）保持不钉，清单仍是公布值的唯一来源。
- **比较基准错位**：两项检查把主机上**全部**兼容通道与清单**全部** `providers` 做全等比较，
  而委派通道由投影器在清单之外追加，并取代了清单里的 `zhipu-plan`、`zcode-start-plan`
  两个通道（策略对委派通道另有专门校验：主机、单一密钥、精确模型集合）。两项比较现在以
  "清单中未被委派的通道"对"主机上非委派的通道"。投影前用 doctor 脚本内真实的比较程序对
  远端配置做过模拟：两项均 PASS。
- 结果：`model-input-modalities=OK`、`MODEL_CONTEXT_DRIFT=none`、`MODEL_CONTEXT_MISSING=none`、
  `MODEL_IDS_UNKNOWN=none`。doctor 此后唯一剩余的 FAIL 为 `lane-hold`
  （antigravity-oauth `account_restricted` 的预期告警）。
- 新增测试 `test_delegation_slot_stays_out_of_the_manifest_equality_checks`：对投影器里委派通道
  的模型字面量求值，逐模型比对清单钉值，并钉住两项比较的范围。

## 证据边界

- **已证明**：新键经部署所用的配置布局被二进制正确解析并生效（否则 `-Apply` 后的读回与
  单发不可能同时成立）；开启后公网全链端到端正常；关闭态与开启态两次 doctor 的自有项全绿；
  单元测试覆盖重试成功、预算耗尽、默认关闭、输出后绝不重放、退避可被取消、退避翻倍与上限、
  嗅探体字节原样放行、线上过载形状识别、非过载失败原样投递、超预算握手放行。
- **自然流量实战（开启后约 11 分钟，未发额外探针）**：`chatgpt-oauth` 车道迎来两个真实请求，
  两条设计路径各被触发一次：

  | 时间 (UTC) | admission 记录 | CPA 容器日志 | 判读 |
  |---|---|---|---|
  | 14:36:55 | `completed`，`capacity=false`，184 个事件 | 22:36:08 本地 `overload rejection before any output (attempt 1), retrying in 2s` | **首发在握手期被拒 → 2s 后重发一次 → 成功**。客户端收到完整回复，未触发模型冷却；开启前这会是一次失败加约 5 分钟冷却 |
  | 14:37:35 | `capacity=true`，`status=200`，`first_text_ms=na`，24 个事件后 `response.failed` | 无重试告警 | 拒绝不在握手嗅探范围内（非握手帧已出现，或握手超出嗅探预算），按设计**不重放**，原样流内投递 |

  期间 `lane_reject lane=chatgpt-oauth` 为 0，容器无 `panic`/`fatal error`，`restarts=0`。
  样本仅 2 个请求，足以证明重试路径在真实流量中生效，不足以估计成功率的变化；
  `capacity=true` 占比的下降须在更长的窗口上观察。
- **不构成**：不等于上游过载概率改变；不等于账号风险为零。该重试不遵守上游的
  retry-after 提示，对上游的接触量高于开启前（每次被拒最多多 2 发）。
- executor 整包测试在整包并发下有一次 `TestHomeCodexTerminalStreamFailureUsesFreshDispatchOnNextRequest`
  于 300s 超时；该测试走 WebSocket 执行器与 Home 调度，不经过本叠层改动的 SSE 路径，
  单独运行在带补丁与不带补丁的树上均通过（A/B，各约 0.08s），非本叠层引入。

## 同日收紧：重试预算调整为 `max-attempts=1`、`initial-delay=4s`

**背景与授权**：用户评估"每次被拒最多多发 2 次、无视上游约 5 分钟 retry-after 提示"的
唯一 Plus 账号增量风控代价后，授权按推荐折中方案收紧预算（2026-12-07 23:27 CST）：
仅保留 1 次握手期重试并将等待拉长至 4s，避免 2s→4s 连续两连撞，同时在 ~32% 过载率下
仍保留约三分之二的恢复收益（单轮理论过载率 ~32% → ~10%）。

- **仓内变更**（提交 `c19b011`）：`scripts/remote/cpa_policy.py`、
  `scripts/remote/cpa-guardrail-apply.sh`、`tests/script_validation_support.py`、
  `tests/test_cpa_policy_runtime.py`、`docs/runbooks/cpa-failure-triage.md` 同步更新为
  `enabled: True, max-attempts: 1, initial-delay: "4s"`；二进制与镜像不变。
- **`repo_verified`**：`scripts/run_gates.ps1 -RunParallel` 退出码 0
  （`CATALOG_CHECK=PASS`、`bandit`、`ruff`、`mypy` 172 文件、
  `2020 passed, 32 skipped, 941 subtests passed`）；`scripts/check_docs.py` 通过（42 documents）。
- **BWG 空窗投影（`15:32:13Z`）**：投影前确认 5 条车道全部 `inflight=0, pending=0`；
  执行 `scripts/cpa_bwg_guardrails.ps1 -Profile bwg -Apply`：
  备份 `/root/cpa-guardrails-backup-20261207T153213.932897979Z`、17 项
  `PROJECTION_HASH_VERIFIED`、`config-mount-bytes=MATCH`、`READY_STATUS=200`、
  `GUARDRAILS_APPLIED`（退出码 0）。
- **`filesystem_projected` + `host_loaded`**：
  - 磁盘 `/opt/cliproxyapi/config.yaml` 与容器运行时 `/v0/management/config` 双双读回
    `overload-retry={'enabled': True, 'max-attempts': 1, 'initial-delay': '4s'}`、
    `stream-bootstrap-buffering=False`；
  - 容器 `cli-proxy-api` `status=running`、`restarts=0`、`started=2026-12-07T15:32:21Z`、
    `runtime_binary_hash=MATCH`，近 5m 日志 `panic|fatal error` 为 0；
  - `cpa-admission` `active running`、`NRestarts=0`，`chatgpt-oauth` `inflight=0`、
    `pending=0`、`hold_reason=null`、`cooldown_active=false`；
  - `-Observe` 体检：17/17 项 `==projection-drift==` `MATCH`、`POLICY_OK`、
    `semantic-policy=OK`、`admission-integrity=OK`、`admission-health=OK`、
    `oauth_codex_files=1`、`oauth_monitor=OK`、`credential_ban_signals_7d=0`；
    唯一剩余 FAIL 为既有的 `antigravity-oauth:account_restricted`。
- **证明边界**：遵循最小探测纪律，本次参数收紧未发送外部 OpenAI 生成探针；
  实际成功率变化与长期账号风险仍需在自然流量窗口上持续观察。

## 回滚

- **仅关闭重试**（最快，约 1 分钟）：把 `EXPECTED_CODEX["overload-retry"]["enabled"]`
  与 `cpa-guardrail-apply.sh` 的写入值改回 `False`（同提交改对应测试与夹具），
  车道空窗时 `scripts/cpa_bwg_guardrails.ps1 -Profile bwg -Apply`。二进制与镜像不变。
  或使用开启前的护栏备份 `/root/cpa-guardrails-backup-20261207T142541.122158761Z`
  （如需仅撤回收紧恢复 `2 / 2s`，则自 `/root/cpa-guardrails-backup-20261207T153213.932897979Z`
  恢复或回退提交 `c19b011` 后 `-Apply`）。
- **退回上一代二进制**：在维护锁与排空锁下自
  `/opt/cliproxyapi/backups/20261207T141601.134145696Z-swap-v8117-dailycap-to-overload-retry`
  恢复 `compose.yml` 为 `cli-proxy-api-fork:v8.1.17-daily-cap`
  （`sha256:2acc9671f20486cbad68fde48175a74871e25bd097d044d3795852c7afb025e6`）并
  `docker compose up -d --force-recreate --pull never`；上一代二进制不识别
  `overload-retry` 键，回退后须同时把该键从策略与配置中移除，仓内
  `fork-binary.sha256` 回退至 `54cd004c5330f353ad78ac5556259d80f808789e0b5c4b1e15d28d0635b054af`
  （Git 回滚不能替代远端恢复）。
- Aliyun 未变更：仍为 `cli-proxy-api-fork:v8.1.17-daily-cap`，无 chatgpt-oauth 车道。
