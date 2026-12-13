# BWG 握手扣帧时限（v8.1.24 同 tag 自修）：构建与派生完成，换芯待目录裁决（2026-12-14）

**性质**：真实远端写入留证（redaction-first），写入范围限于 BWG 的暂存区上传与镜像派生。
**未换芯**：双机在役二进制、compose、配置与 admission 均未因本项改动。时间均为 UTC；
本文不含任何凭据、令牌或能力路径。

**授权**：12-12 深审把本项列为“改不改由用户裁决”的候选；用户 12-13 问“可以现在处理吗？”，
答可以后动手，并以“继续”确认。生产换芯尚未执行，原因见「阻塞与待裁决」。

## 结论

- 修复做到换芯前一步：补丁、测试、构建门、仓库全量门禁、BWG 暂存与镜像派生全部通过。
- 换芯事务的预演停在就绪预检 `PREFLIGHT_READINESS_FAILED`。原因不在本修复：用户
  `2026-12-13 16:28Z` 重挂 ChatGPT OAuth 后，目录重新长出 12-12 晚摘除的 5 个模型名，
  readiness 目录门按设计 fail-closed（exit 20）。目录怎么处置是用户发起的事务，待裁决。
- 在役：双机仍为 `cli-proxy-api-fork:v8.1.24-daily-cap-overload-retry`（二进制 `4742db1e…`），
  零行为变化。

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

## 阻塞与待裁决

- **目录处置是用户发起的事务**（[目录变更清单](../runbooks/cpa-catalog-change-checklist.md) 前置
  铁律：恢复与退役同样由用户提出）。同一件事在另一会话的留证
  [20261214-cpa-user-preservation.md](20261214-cpa-user-preservation.md) 里有独立的只读归因，
  结论一致（来源是 `16:28:32Z` 新挂的 codex 凭据），两处指向同一个裁决。两个方向：
  1. 恢复 `c5bef890` 摘除的声明——`chatgpt-plus-oauth` 路由 5 名，`oauth_settings.codex` 4 条
     钉值（luna / terra `272000`，6.1-sol / 6.2-sol `500000`）；API-key 侧的排除墓碑一直都在。
  2. 不恢复，移除这枚凭据，回到 12-12 的零凭据状态。
- 批准方向 1 后的顺序：目录事务（manifest → `cpa_catalog_check.py --sync` → CHOICE_SITES 四
  入口点 → full gates → commit）→ BWG `-Apply` → doctor → 积累换芯前的自然流量 → BWG 换芯
  （预演 → `-Apply` → `ArchiveProvenance` → 提交 `fork-binary.sha256` → Observe → 单发）→
  同源镜像同步 Aliyun → Aliyun 换芯 + `-Observe` + 单发。
- **仓库与在役的临时错位**：HEAD 的补丁文件已是新版，而 `scripts/remote/fork-binary.sha256`
  与在役二进制仍是 `4742db1e…` / `cac1cc13…` 那一代。若最终不换芯，把补丁文件回退为
  `git show f9dead9f:scripts/patches/cpa-v8.1.24-daily-cap-overload-retry.patch` 即可。

## 回滚入口

- 现阶段无可回滚：在役二进制、compose、配置、admission 均未改。
- 若放弃本修复，清理暂存即可（均未执行）：
  `rm -rf /var/tmp/cpa-v8124-holdbound-fork-output`、
  `docker image rm cli-proxy-api-fork:v8.1.24-daily-cap-overload-retry-hold-bound`。
- 换芯后的回滚入口届时补记（事务自带备份与自动回滚）。

## 未做与边界

- Aliyun 未触碰。换芯顺序是先 BWG 验收；Aliyun 没有 ChatGPT 凭据，本修复对它只是二进制同源。
- **中断面**：换芯事务与目录 `-Apply` 都在排他流量锁内重建/重启容器。admission 的请求锁是
  非阻塞共享锁，排他锁被占期间新请求被拒绝而非排队，每个窗口约半分钟。`17:39Z` 时中继车道
  仍有活跃流量（80 分钟 201 发），所以换芯时机交用户定。
- 上限 5s 是补丁常量，调整须重建 fork。它是首字节与“仍能拦下的过载拒绝”之间的取舍。
- 本机 WSL 的开发树 `/var/tmp/cpa-sniff-hold` 与产物目录 `/var/tmp/cpa-v8124-holdbound-output`
  保留到换芯收口。
