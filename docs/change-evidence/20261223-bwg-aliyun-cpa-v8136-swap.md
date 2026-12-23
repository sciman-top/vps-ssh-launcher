# 2026-12-23 CPA v8.1.36 双机换芯（bwg → aliyun）回执

**性质**：真实远端写入的脱敏留证。时间均为 UTC。用户当日指令（任务原文）：
"在 bwg/aliyun VPS 上直接更新、升级 CPA/插件等的最新版"——构成 AGENTS.md B 节
要求的 CPA 升级人工确认；逐台串行、零并行触发。

## 一、上游采纳面（v8.1.34 → v8.1.36，19 commits / 97 files +9939/−820）

- v8.1.35：纯性能（codex ws 帧复用、session ID 派生免请求级分配、Antigravity
  请求分类免全量 payload 拷贝、错误日志流式化）。
- v8.1.36：Claude Opus/Sonnet 5.6（registry 纯增量，claude 车道退役零影响）+
  Claude CLI 指纹基线 2.1.354；**Antigravity Unified OAuth（CLI 1.6.1+）、
  双客户端刷新、`X-Aicode-Account-Track: consumer` 头（#9245）**；codex
  Responses doc 流式（免全量序列化）与未命中 payload 规则免快照；日志头
  确定性序；模型表确定性排序；request ownership/session identity 派生零拷贝化
  （#9231/#9232，语义保持，identity 测试断言 legacy digest parity）。
- 风控/缓存语义零反向变化：缓存键、冷却、admission、插件 ABI 均未触碰。
- 插件上游（luode0320/cpa-workbuddy-plugin）：workbuddy 最新 = v1.2.2（现役
  hardened.1 基底，零动作）；traework 最新 = v1.0.9（现役 1.0.9-hardened.1，
  12-22 换装，零动作）。**本代零插件重建**。

## 二、port（三路合并 + 门禁）

- 输入：v8.1.34 叠层 `0a515382`（13 文件）→ 目标 v8.1.36；交叠仅
  `config_types.go`（上游仅注释行）与 `codex_executor_stream.go`。
- `MERGE_CONFLICTS`（exit 30）一处：`codex_executor_stream.go` 主调用行——
  叠层侧捕获 GetBody+旧 `doCodexRequest(…, upstreamBody, …)` vs 上游侧
  `doCodexRequestWithDoc(…, doc, …)`。手工裁决（脚本预设回路，WSL merge 树内
  精确替换后 conclude merge）：保留捕获+吸收上游 doc 流式主调用；resend 终调用
  平移为 `doCodexRequestWithDoc(…, resend, doc, …)`（zstd 拒收回退与主调用同构）
  + GetBody nil 守卫（防非重放 body panic）+ `errors` import。
- 复跑导出与门禁（镜像 port payload 步骤）：`PATCH_EXPORTED sha=d8a807bc…`
  （69,859 字节，LF）；`REPRO_IDENTICAL`；`OVERLAY_VET_OK`（config/executor/
  helps/thinking 4 包）；合并树全量仅 `internal/util` 失败，隔离串行复跑仍败且
  纯净 v8.1.36 同败（`TestInPlaceByteWritesAreReviewed`：上游 #9231
  identity.go 新增 `copy(r.scratch[:], s)` 未登记
  `reviewedInPlaceByteWrites`——上游 tag 自带，`PRISTINE_CONTAINED` 不阻断）；
  纯净全量 `PRISTINE_GATE_DONE rc=1 fails=1 baseline_only=true`。
- 代际清单 `outputs/cpa-generation-v8.1.36.json`（Write-CpaGeneration 共享库，
  port 段含手工裁决 note）。

## 三、构建与 BWG 换芯

- rebuild（本地 WSL go1.26.10，持久缓存热态）：叠层测试
  `OVERLAY_TESTS_OK`，binary
  `7467ce6e218cf0156ba478b41ec5492af203d53372b278c942224476cf083757`
  （`CLIProxyAPI-8.1.36-daily-cap-overload-retry-hold-bound`）。
- upload-binary：gzip 29.0MB → `/var/tmp/cpa-v8.1.36-fork-provenance/`，
  `BINARY_UPLOAD_VERIFIED_OK`（远端解压 sha 核验）。
- BuildImage（bwg）：base `eceasy/cli-proxy-api:v8.1.36@sha256:cc04dd9b…`，
  `BOOKWORM_SMOKE_OK`、`OVERLAY_IDENTITY_OK` →
  `cli-proxy-api-fork:v8.1.36-daily-cap-overload-retry-hold-bound`
  （id `sha256:e33b9206…`，fork label `7467ce6e…`）。
- SwapBwg：dry-run 确认现网 = v8.1.34（95addeea/9b58dc61）→ **`SWAP_OK`
  `2026-12-23T12:12:50Z`**：`READINESS_OK`、`RUNTIME_BINARY_OK sha=7467ce6e…`、
  `AUTH_BYTES_UNCHANGED`、`LANE_STATE_DELTA=none`、start log clean
  （workbuddy=delegated_disabled、intl=closed_dark）。备份
  `/opt/cliproxyapi/backups/20261223T121246.702067772Z-swap-to-v8.1.36`。
- BWG 受控单发验收：`glm-5.3-flash`（zhipu-coding-plan）一发零重试
  `200 / stop / body_match=true / 4.35s`，journal `lane_admit` 干净
  （waited_ms=0）。
- Observe（12:14Z）：全 ban 信号 0、语法全 OK、admission 完整性 OK；
  `runtime_binary_hash=MISMATCH` 为**预期收口前状态**（doctor 按设计读 HEAD
  已提交 pin，换芯提交后转 MATCH）；`DOCTOR_CONTRACT_OBSERVE_FAILED` =
  已知稳态（`antigravity-oauth` `account_restricted` 持久锁 +
  claude-oauth tombstone），与本代换芯无关（12-18 起记录在案）。

## 四、镜像同步与 aliyun 换芯

- sync-image：`IMAGE_SYNC_OK`（108.2MB tar 经本地中继，bwg 导出 sha `e98afff9…`，
  目标镜像 id 与 bwg 侧一致 `sha256:e33b9206…`）。
- SwapAliyun：dry-run 确认现网 = v8.1.34（95addeea/9b58dc61）→ **`SWAP_OK`
  `2026-12-23T12:22:13Z`**：`START_LOG_CLEAN version=v8.1.36
  plugin_pattern_matched=true`（WB `1.2.2-hardened.1` 注册行）、
  `RUNTIME_BINARY_OK sha=7467ce6e…`、`AUTH_BYTES_UNCHANGED`、
  `LANE_STATE_DELTA=none`。健康步中段一次 `models=3 want>=5` 瞬态
  （容器启动窗目录未充满）被 apply 有界重试吸收，终态 `READINESS_OK`。
  备份 `/opt/cliproxyapi-cn/backups/20261223T122206.482596642Z-swap-to-v8.1.36`。
- Observe（12:23Z，exit 0）：5 项投影全 `MATCH`、`catalog_contract
  undeclared=[] missing=['minimax-m3.1-flash-wb']`（12-22 目录裁决挂账的
  wb 上游目录待供状态，非本次引入）、`plugin_contract undeclared_enabled=[]`、
  `credential_placement foreign=none`、`trae_ratelimit_4011_lines_7d=0`、
  `ALIYUN_CPA_OBSERVE=OK`。当前动态目录 7 名。
- 三车道受控单发（各一发零重试）：`glm-5.3-flash`（zhipu Plan）
  `200/stop/PONG/1.44s`；`deepseek-v4.1-flash-wb`（WB）
  `200/stop/PONG/0.68s`；`deepseek-v4.1-flash-trae`（trae）
  `200/stop/PONG/1.15s`——**3/3 PASS**。
- ArchiveProvenance（`12:33:13Z`）：`PROVENANCE_OK`，patch+build-manifest+SHA256SUMS
  归档 `/root/cpa-v8.1.36-fork-provenance`，`/var/tmp` staging 清理，generation
  `provenance` 段落盘（bwg 磁盘 41%）。
- **验收矩阵终态**：投影=aliyun 5 项 MATCH + bwg projection-drift 全 MATCH +
  pin 提交后 `runtime_binary_hash=MATCH`；模拟=合并树全量 Go 门+纯净全量门+
  `REPRO_IDENTICAL`+`BOOKWORM_SMOKE_OK`（dry-run 与 build 双跑）；受控实战=
  BWG zhipu 1 发 + aliyun zhipu/WB/trae 3 发全 `200/stop`（生成级完成，无
  12-21 式流内拒绝挂账）；插件隔离加载本代不适用（零插件重建，注册行走
  live start log 验证）。CI receipt：commit `4e6d9b6e` 双腿 success
  （`CI` run 51331889748 2m36s、`Documentation checks` run 51331890355）。

## 五、仓库收口

- `scripts/patches/cpa-v8.1.36-daily-cap-overload-retry.patch`（sha `d8a807bc…`，
  与 v8.1.34 版共存留溯源）+ README 首段新条目。
- `scripts/remote/fork-binary.sha256` → `7467ce6e…`（与换芯同批提交，Observe
  读 HEAD）。
- 代际清单 `outputs/cpa-generation-v8.1.36.json`。
- 挂账：上游 `internal/util` 自带失败用例随 v8.1.37+ 修复评估（PRISTINE_CONTAINED
  判例，不阻塞任何门）；`cpa_fork_transfer.py upload-binary` 仍无
  `--upstream-tag/--upstream-commit` 显式参数（port 先行写全 generation 后不触发，
  12-21 已记录）。
