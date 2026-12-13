# BWG+Aliyun 握手扣帧时限（v8.1.24 同 tag 自修）与 ChatGPT 车道目录恢复：双机换芯收口（2026-12-14）

**性质**：真实远端写入留证（redaction-first）。时间均为 UTC；本文不含任何凭据、令牌或能力路径。
**终态**：双机在役 `cli-proxy-api-fork:v8.1.24-daily-cap-overload-retry-hold-bound`（二进制
`b8fde7c5…`）；ChatGPT 车道 5 名声明恢复（用户裁决）；BWG/Aliyun 换芯、投影、Observe、
受控单发全部通过，零回滚。

**授权**：12-12 深审把本项列为“改不改由用户裁决”的候选；用户 12-13 问“可以现在处理吗？”；
12-14 问“任务已经全部完成？需要投影，模拟/受控实战验收？”，并就目录四选项裁决「恢复
5 名声明」。据此连续执行到收口。

## 上半程结论（17Z 前后，换芯被目录门挡住的阶段）

- 修复做到换芯前一步：补丁、测试、构建门、仓库全量门禁、BWG 暂存与镜像派生全部通过。
- 换芯事务的预演停在就绪预检 `PREFLIGHT_READINESS_FAILED`。原因不在本修复：用户
  `2026-12-13 16:28Z` 重挂 ChatGPT OAuth 后，目录重新长出 12-12 晚摘除的 5 个模型名，
  readiness 目录门按设计 fail-closed（exit 20）。
- 当时在役仍为上一代（二进制 `4742db1e…`），零行为变化。下半程见「目录恢复落地」与
  「双机投影与换芯」。

## 改动（`2a135e48`）

- `scripts/patches/cpa-v8.1.24-daily-cap-overload-retry.patch`：sha `cac1cc13…` →
  `b6dc03ad8aaa0b412df6d98511fe65af26acec350ecbcdee442b98eac2467fdf`。13 个 diff 头里只有
  `codex_overload_retry.go` 与其测试两个文件变化，其余 11 个逐字节不变。叠层身份
  `daily-cap+overload-retry+hold-bound`。
- **行为**：握手扣帧另受墙钟上限 `codexOverloadSniffMaxHold = 5s`，自本次尝试首次读取上游
  起算。上限内到达的 `server_is_overloaded` 仍在 CPA 内重发；上限之后到达的改为原样流内投递
  （与非握手帧之后的拒绝同一行为），admission 的冷却镜像不变。改善的是首字节/响应头时间，
  不是首 token 时间。
- **实现**：上游读取移入独立 goroutine。给响应体设读超时会永久废掉该响应体；上游自带的
  `StreamBootstrapTimeout` 只在下一行到达时才检查，上游静默时不触发。
- 同提交：`scripts/cpa_fork_rollout.ps1` 的 `-Overlays` 默认值、`scripts/patches/README.md`、
  `docs/runbooks/cpa-fork-image-derivation-rfc.md`。

## 本地验证

- **导出路径先复现再改**：WSL 内以真实上游提交 `e465cf4f` 为基叠现役补丁，导出的 diff 与仓内
  补丁逐字节相同（`REPRO_IDENTICAL`），再在其上改动并提交（`efbfce4`）。新补丁贴纯净
  v8.1.24 树零冲突，产物与开发树逐字节一致。
- **叠层定向测试 26 个全过**（原 20 + 新 6）：新增覆盖时限值、静默扣帧按时限放行且后续字节
  原样有序、时限内仍嗅到拒绝、`Close` 结束静默等待且不泄漏 goroutine、上游正常结束与传输
  错误两种收尾、经 `ExecuteStream` 的端到端（5.00s 在时限处交出流）。
- `-race` 干净；时序敏感的 4 个单测连跑 30 轮无抖动；`internal/runtime/executor` 整包全量通过。
- 仓库全量门禁：`2126 passed, 32 skipped, 973 subtests passed`，`CATALOG_CHECK=PASS`，
  ruff / ruff format / mypy（175 文件）通过。

## 构建身份

| 项 | 值 |
| --- | --- |
| 上游 | `v8.1.24` / `e465cf4fd982a9cedbe16ed7312f46dc16d1c530` |
| 补丁 | `b6dc03ad…`（上） |
| 叠层 | `daily-cap+overload-retry+hold-bound` |
| 二进制 | `b8fde7c501aa5e6a44d1b5e049e922f11a1206e1ff57c6dfa5423628aec27d65` |
| 构建站 | local-wsl `go1.26.10`，`cpa_fork_rebuild.ps1 -BuildSite local -Apply` |
| 版本串 | `v8.1.24, Commit: e465cf4f…+daily-cap+overload-retry+hold-bound, BuiltAt 2026-12-13T17:07:51Z` |

构建门：`PATCH_APPLIED_OK` → `OVERLAY_TESTS_OK`（`17:07:51Z`，config / thinking / helps / cache /
pluginhost 整包 + executor 叠层定向）→ `BUILT_SHA=b8fde7c5…`（`17:08:51Z`）。

## BWG 暂存与镜像派生

- 上传：`BINARY_UPLOAD_VERIFIED_OK`，三件落 `/var/tmp/cpa-v8124-holdbound-fork-output`。
- `BuildImage` 预演（`17:16:09–10Z`）：`BASE_DIGEST_OK`、`FORK_BINARY_SHA_OK`、
  `BOOKWORM_SMOKE_OK`、`OVERLAY_IDENTITY_OK`、`DRY_RUN_OK`。
- `BuildImage -Apply`（`17:16:35Z`）：`BUILT_BINARY_SHA_OK`、`BUILD_OK`。镜像
  `cli-proxy-api-fork:v8.1.24-daily-cap-overload-retry-hold-bound` =
  `sha256:09b4797c95dcbe53b360cdc45172b79aa5aa524eb419e02f01712e2a68fefe0b`，基底
  `eceasy/cli-proxy-api:v8.1.24@sha256:ddb01105…`，OCI 标签 `fork-binary.sha256` / `fork.overlays`
  与上表一致。此步不动在役容器。

## 换芯预演（`SwapBwg` dry-run，`17:19:04Z`）

镜像引用与 ID、基底 digest、OCI 标签、候选二进制、在役二进制基线（`4742db1e…`）、磁盘、
车道健康逐项通过，最后 `PREFLIGHT_READINESS_FAILED`（exit 10）。未改任何文件或容器。
事务的 `wait_readiness` 就是 `cpa-health.py readiness`，目录门不恢复，换芯必回滚。

## 修复前基线（单发，`17:21Z`）

经 `127.0.0.1:8317` 直连（这些模型名当前被 admission 判为未声明，走不了 8318），
`gpt-6.1-terra`、`effort=high`、推理题，一发不重试：

- HTTP `200`；响应头与首字节同在 `6.676s`，三帧一起到达（`response.created`、
  `response.in_progress`、`response.output_item.added`）；下一帧（推理摘要）在 `16.476s`；
  全程 `137.8s`、92 帧。容器日志 `200 | 2m17s`，无 `overload rejection` 行，即没有发生内部重试。
- **判读**：这一发的旧扣帧在 `6.676s` 被一个非握手帧结束，没有落到 15s 心跳。单发样本分不出
  “握手早到被扣住”与“握手 6.7s 才到”，不能据此量化收益。
- **心跳出处**：`requests.streaming = {keepalive-seconds: 15, send-keepalive-before-ft: true}`。
- **对照面**：中继车道（`lane=passthrough`，`gpt-6-astra`，走 `OpenAICompatibilityExecutor`，
  没有扣帧）自 `16:20Z` 的 201 发里，首字节 47 发在 15s 心跳、148 发在 5–15s、6 发小于 5s。
  该车道的首字节由上游决定，本修复不改变它，勿归因到扣帧。
- 群体级前后对比留给 admission journal：目录恢复后、换芯前先积累自然流量的 `upstream_header_ms`
  分布，换芯后再比，另补一发同形探针。

## ChatGPT OAuth 重挂后的现网状态（只读，`17:39Z`）

- 凭据目录多了一枚 `codex` 类型凭据（未禁用，`16:28:32Z` 经容器内的 codex 登录回调写入）。
  其余为既有文件：7 枚全禁用的 WorkBuddy INTL、`.db` 令牌库、`.lock`。
- 目录 15 个 id，`MODEL_IDS_UNKNOWN=gpt-6-luna,gpt-6.1-sol,gpt-6.1-terra,gpt-6.2-sol,gpt-6.3-astra`
  （`owned_by=openai`）——正是 `c5bef890` 在 12-12 晚摘除的五个。
- readiness exit 20（`LOCAL_CONTRACT_FAILED`）。admission 在本地拒绝这些名字：
  `16:22:59Z–17:34:31Z` 共 8 发 `404 model_undeclared`（`gpt-6.1-terra` 6、`gpt-6-luna` 1、
  `gpt-6.3-astra` 1），未触上游。
- admission `chatgpt-oauth` 车道：`models=[]`、24 RPM、`max_inflight=2`，无 hold、无冷却；
  `chatgpt-risk.json` 干净。
- 每日更新器下一次（`04:00Z`）会记 `DEFER: no-update readiness failed; image unchanged`（与
  `2026-12-12T04:01:48Z` 那行同理），doctor 的 `client-model-catalog-contract` 在目录对齐前为红。
- 容器 `[error]`/panic 0 行、封号账本 0 文件。

## 阻塞与待裁决（已解除）

- **目录处置是用户发起的事务**（[目录变更清单](../runbooks/cpa-catalog-change-checklist.md) 前置
  铁律：恢复与退役同样由用户提出）。同一件事在另一会话的留证
  [20261214-cpa-user-preservation.md](20261214-cpa-user-preservation.md) 里有独立的只读归因，
  结论一致（来源是 `16:28:32Z` 新挂的 codex 凭据），两处指向同一个裁决。**用户裁决：恢复**
  （2026-12-14，四选项单选，选「恢复 5 名声明（AI 推荐）」）。以下各节记录裁决后的执行，
  本节保留为当时的决策记录。

## 目录恢复落地（`ad8be6d5`，2026-12-14 22:21–22:38Z）

用户裁决后按清单执行：

- **真源**：`cpa_provider_routes.json` 还原 `chatgpt-plus-oauth` 路由 5 名与
  `oauth_settings.codex` 4 条钉值（逐字节取自 `c5bef890^`）。
- **派生**：`cpa_catalog_check.py --sync` 更新 5 个派生文件（`CATALOG_SYNC=OK`、
  `CATALOG_CHECK=PASS`）。首跑点名的四个 CHOICE_SITES 入口点手动扩为并集
  （车道 5 名 + 幸存探针三元组），默认值回车道首名 `gpt-6-luna`：
  `cpa_recovery_workflow.ps1`、`cpa_reset_event_bridge.ps1`、`hg03_contract.py`、
  `cpa_stream_acceptance.py`。
- **退役态夹具修复**（第一轮 full gates 3 例失败 → 修复 → 重跑全绿）：
  - `test_cpa_admission.py::test_config_rejects_admission_model_route_drift`：车道重新
    有名后，漂移夹具从”向空车道加名”改回”从有车道的配置侧摘名”（原版形状）。
  - `test_cpa_health_doctor.py::test_cpa_health_prepared_gpt6_models_are_optional_until_cataloged`：
    摘名提交把 404 目标从字面量 `gpt-6-luna`（在 matrix 内）改成 `unlisted_alias`
    （被 matrix 刻意排除，永远打不中——404 分支死了）。修复为取 `OAUTH_ROUTE_ALIASES[0]`
    （列表内首个 OAuth 别名），断言同步；404 分支的覆盖目标注释里钉住”目标必须在
    matrix 内”这条教训。
  - 两处 runbook（`cpa-gateway.md` 车道清单、`cpa-oauth-luna-slot.md` scope 段）记变更日期。
- **门禁**：`2126 passed, 32 skipped, 973 subtests passed`（第一轮 rc=1 3 失败，修复后
  rc=0），`CATALOG_CHECK=PASS`、`DOCS_CHECK=PASS`、ruff/mypy 全过。提交 `ad8be6d5` 推送
  （顺带带上另一会话已提交的留证 `352f5b30`）。

## 双机投影与换芯（22:39–22:47Z，逐台执行）

### BWG

- **`-Apply`**（`22:39:22Z`）：备份 `/root/cpa-guardrails-backup-20261213T223922.145104989Z`、
  17 项 `PROJECTION_HASH_VERIFIED`、`HEALTH_OK`、`READY_STATUS=200`、`GUARDRAILS_APPLIED`。
- **doctor**：`MODEL_IDS_UNKNOWN=none`、`catalog_oauth_missing=none`、投影 17/17 `MATCH`、
  `admission-integrity=OK`、`admission-health=OK`；唯一红灯 `lane-hold=FAIL`
  （antigravity `account_restricted`，12-06 以来的既有预期态）。readiness 目录门解除。
- **SwapBwg 预演**（`22:40:41Z`）：`PREFLIGHT_OK` + `DRY_RUN_OK`（本事务此前 `17:19Z`
  停在 `PREFLIGHT_READINESS_FAILED`，目录对齐后放行——目录门即换芯门的实证）。
- **SwapBwg `-Apply`**（`22:41:04–07Z`）：备份
  `/opt/cliproxyapi/backups/20261213T224102.584530572Z-swap-to-v8.1.24`、`DRAIN_OK`、
  `IMAGE_ID_READBACK_OK`、`RUNTIME_BINARY_OK b8fde7c5…`、`READINESS_OK`、`SWAP_OK`，
  零回滚。
- **pin**：`scripts/remote/fork-binary.sha256` → `b8fde7c5…`，提交 `a4b5c200` 推送。
  **Observe**：`runtime_binary_hash=MATCH`、drift 全 MATCH（doctor rc=1 仍只有 antigravity
  既有红灯）。
- **受控单发**（`22:42:13–55Z`，经 8318 admission 全链，一发不重试）：
  `lane_admit lane=chatgpt-oauth model=gpt-6-luna waited_ms=4` → HTTP `200`、
  `upstream_header_ms=1505`、`upstream_first_byte_ms=1506`、47 帧、
  `sse_last_event=response.completed`、总时长 41.7s。这一发上游握手来得快（1.5s），
  扣帧即时放行——快回合零额外延迟，与设计一致；上限只在上游静默时兜底（Go 测试
  `5.00s` 放行实证），15s 形态的改善由后续自然流量分布体现。
- **溯源归档**：`ArchiveProvenance` 首跑撞同 tag 上一代目录（脚本 fail-closed 拒绝）；
  上一代改名为 `/root/cpa-v8124-fork-provenance-daily-cap-overload-retry` 保留后重跑，
  新代归档 `cpa-v8.1.24-daily-cap-overload-retry-hold-bound.patch`（`b6dc03ad…`）+
  `build-manifest.json`，暂存已清（`PROVENANCE_OK`）。

### Aliyun

- **sync-image**：`IMAGE_SYNC_OK`（106.1MB，三段哈希验证）。
- **SwapAliyun 预演**（`22:45:38Z`）`PREFLIGHT_OK` + `DRY_RUN_OK`；**`-Apply`**
  （`22:45:52–56Z`）：备份
  `/opt/cliproxyapi-cn/backups/20261213T224551.645332368Z-swap-to-v8.1.24`、`DRAIN_OK`、
  `RUNTIME_BINARY_OK b8fde7c5…`、`READINESS_OK`、`SWAP_OK`，零回滚。
- **`-Apply`** 投影恢复后的 manifest（`22:46:08Z`）：备份
  `/root/cpa-aliyun-guardrails-backup-20261213T224608.076714956Z`、
  `ALIYUN_GUARDRAILS_APPLIED`。**`-Observe`**：`ALIYUN_CPA_OBSERVE=OK`、5 项 `MATCH`、
  `config_hardening=OK`、`catalog_contract expected_count=8 undeclared=[] missing=[]`
  （Aliyun 无 codex 凭据，声明名的缺席是设计内 optional）、`oauth_settings_drift=none`、
  `credential_ban_signals_7d=0`；`wb_sweep=NO_DATA` 为容器刚重建的瞬态。
- **受控单发**（`22:46:55Z`，经 8318，`deepseek-v4.1-flash` workbuddy 车道）：HTTP `200`、
  首字节 `266ms`、`finish=stop`、回显 `'OK'`、总 485ms。live_accepted。

## 首字节前后对比口径

- 结构性证据：Go 套件（静默上游 5.00s 在时限处放行握手、时限内仍嗅到拒绝、`Close`
  不泄漏）+ 本轮双机换芯后的单发零回归（BWG 快回合 1.5s 即放行）。
- 群体级证据（15s→≤5s）留给 admission journal 的自然流量 `upstream_header_ms` 分布：
  修复前群体基线是 README 记录的两日 62 发恒 `15004–15026ms`；换芯后让自然流量积累，
  不为此追加探针（探测纪律）。

## 回滚入口

- **目录**：`git revert ad8be6d5` + 双机各自护栏 `-Apply`（把摘名态再投影回去）。
- **BWG 换芯**：自 `/opt/cliproxyapi/backups/20261213T224102.584530572Z-swap-to-v8.1.24`
  恢复 `compose.yml`（旧镜像 `cli-proxy-api-fork:v8.1.24-daily-cap-overload-retry`，
  镜像仍在本地）并 `compose up -d --force-recreate --pull never`，`fork-binary.sha256`
  回退为 `4742db1e…`（`git show 2a135e48:scripts/remote/fork-binary.sha256`）。
- **Aliyun 换芯**：自 `/opt/cliproxyapi-cn/backups/20261213T224551.645332368Z-swap-to-v8.1.24`
  同法恢复；Aliyun 护栏自 `/root/cpa-aliyun-guardrails-backup-20261213T224608.076714956Z`；
  BWG 护栏自 `/root/cpa-guardrails-backup-20261213T223922.145104989Z`。
- 上一代 fork 溯源保留在 `/root/cpa-v8124-fork-provenance-daily-cap-overload-retry`。
- Git 回滚不能代替远端恢复。

## 未做与边界

- **中断面**：换芯事务与目录 `-Apply` 都在排他流量锁内重建/重启容器。admission 的请求锁是
  非阻塞共享锁，排他锁被占期间新请求被拒绝而非排队，每个窗口约半分钟（本轮 BWG 实测
  22:41:04 预检→22:41:07 就绪，约 3 秒排空 + 重建）。`17:39Z` 时中继车道仍有活跃流量
  （80 分钟 201 发），换芯时机经用户裁决后执行。
- 上限 5s 是补丁常量，调整须重建 fork。它是首字节与”仍能拦下的过载拒绝”之间的取舍。
- 本机 WSL 的开发树 `/var/tmp/cpa-sniff-hold` 与产物目录 `/var/tmp/cpa-v8124-holdbound-output`
  保留到本轮收口后可清。
- 换芯后的 30 分钟稳定性窗未单独站岗：双机 `SWAP_OK` 后各自容器 `[error]`/panic 0 行、
  doctor/Observe 全绿、单发 live_accepted；后续以自然流量与每日 04:00Z 更新器（届时
  readiness 应恢复 `OK`）为持续验证面。
