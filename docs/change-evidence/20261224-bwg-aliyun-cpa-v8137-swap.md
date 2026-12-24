# 2026-12-24 CPA v8.1.37 双机换芯（bwg → aliyun）回执

**性质**：真实远端写入的脱敏留证。时间均为 UTC。用户当日指令（任务原文）：
"在 bwg/aliyun VPS 上直接更新、升级 CPA/插件等的最新版"——构成 AGENTS.md B 节
要求的 CPA 升级人工确认；逐台串行、零并行触发。

## 一、上游采纳面（v8.1.36 → v8.1.37，13 commits / 68 files +2915/−578）

- **#9281 fix(antigravity,gemini)：兄弟签名旁路修复 + 流诊断**——OpenAI Chat
  Completions 翻译面的 `skip_thought_signature_validator` 兜底注入收窄到每个
  model turn 首个 functionCall part（保留合法 Gemini 兄弟签名）；request_id 经
  `internal/util` 共享助手贯穿签名清洗/thinking/antigravity replay 日志；
  `ExecuteStream` 首块前取消按阶段（headers/frame/backoff/auth-refresh）记录
  诊断且不把上游失败误报成客户端取消。Agy/Gemini 车道未来重登直接受益。
- fix(auth)：凭据分类（AuthKind/AuthSourceKind）与元数据更新同步（读路径
  `MetadataMu` 读锁，含 race 测试）。
- fix(claude)：派生确定性 prompt ID 按凭据+会话隔离（claude 车道退役，零现网
  影响）。
- Copilot/Devin 目录扩展（Gemini Helium、capability 发现；无车道，latent）。
- 社区面：发布（12-23 18:26 +0800）至今上游 issues 无 v8.1.37 回归报告；
  main 在途候选留档——#9292/#9293 Gemini↔Claude thoughtSignature 翻译丢签
  （已修未发版）、#9280 Unified OAuth 刷新对齐、#9297 openai-compat 可选
  gzip 请求压缩（bwg→aliyun 委派车道 266K 级请求体的带宽候选）。
- 插件上游（luode0320/cpa-workbuddy-plugin）：workbuddy 最新 = v1.2.2（现役
  hardened.1 基底）；traework 最新 = v1.0.9（现役 1.0.9-hardened.1）。近期
  新 tag 均为未安装的其它 provider（shangtang/zcode/xiaohuanxiong 等）。
  **本代零插件重建**。
- 风控/缓存语义零反向变化：缓存键、冷却、admission、插件 ABI 均未触碰。

## 二、port（三路合并 + 门禁）

- 输入：v8.1.36 叠层 `d8a807bc`（13 文件）→ 目标 v8.1.37；上游交叠 3 文件
  （`antigravity_executor_execute.go`/`antigravity_executor_stream.go`/
  `codex_executor_stream.go`），均为 `…Context(ctx,…)` 机械改名与取消诊断
  插桩。
- dry-run `DRY_RUN_OK`；正式合并 `MERGE_CONFLICTS`（exit 30）一处：
  `antigravity_executor_stream.go` 续流腿 `tracedClient.Do` 前插入点——叠层
  daily-cap 守卫 vs 上游 `currentPhase/currentHTTPStatus` 赋值（#9281 相位
  跟踪）。手工裁决（WSL merge 树内精确锚点替换，`outputs/port-v8137-resolve.py`
  一次性脚本）：**两侧取并集**，daily-cap 守卫在前、上游相位赋值紧随其后
  `Do` 前；`gofmt` 干净。
- 复跑导出与门禁（镜像 port payload 步骤，`outputs/port-v8137-mirror.sh`）：
  `MERGE_CONCLUDED`（18c96e5）→ `PATCH_EXPORTED sha=681dfe2c…`（69,725 字节，
  LF；与 v8.1.36 版 13 文件集同构，增量 7 行=hunk 偏移+续流点并入上游 2 行）；
  `REPRO_IDENTICAL`；`OVERLAY_VET_OK`（config/executor/helps/thinking 4 包）；
  合并树全量仅 `internal/util` 失败且纯净 v8.1.37 同败（#9231 家族
  `TestInPlaceByteWritesAreReviewed` 延续，`PRISTINE_CONTAINED` 不阻断）；
  纯净全量 `rc=1 fails=1 baseline_only=true`。
- 代际清单 `outputs/cpa-generation-v8.1.37.json`（port 段含手工裁决 note，
  因脚本未整体走完由 `Write-CpaGeneration -Replace` 补写）。

## 三、构建与 BWG 换芯

- rebuild（本地 WSL go1.26.10，持久缓存热态）：叠层测试 `OVERLAY_TESTS_OK`，
  binary `2ebc636558b3216b77d3272bd3555ff520be8266ce33a24e04ccffe23954958a`
  （`CLIProxyAPI-8.1.37-daily-cap-overload-retry-hold-bound`）。
- upload-binary：gzip 29.0MB（sha `5f506330…`）→
  `/var/tmp/cpa-v8.1.37-fork-provenance/`，`BINARY_UPLOAD_VERIFIED_OK`（远端
  解压 sha 核验）。
- BuildImage（bwg）：base `eceasy/cli-proxy-api:v8.1.37@sha256:d071d69c…`，
  `BOOKWORM_SMOKE_OK`、`OVERLAY_IDENTITY_OK` →
  `cli-proxy-api-fork:v8.1.37-daily-cap-overload-retry-hold-bound`
  （id `sha256:d8395fe0…`，fork label `2ebc6365…`）。
- SwapBwg：dry-run 确认现网 = v8.1.36（e33b9206/7467ce6e）→ **`SWAP_OK`
  `2026-12-24T15:11:51Z`**：`READINESS_OK`、`RUNTIME_BINARY_OK sha=2ebc6365…`、
  `AUTH_BYTES_UNCHANGED`、`LANE_STATE_DELTA=none`、start log clean
  （workbuddy=delegated_disabled、intl=closed_dark）。备份
  `/opt/cliproxyapi/backups/20261224T151147.247079532Z-swap-to-v8.1.37`。
- BWG 受控单发验收：`glm-5.3-flash`（zhipu-coding-plan）一发零重试
  `200 / stop / body_match=true / 2.40s`，journal `lane_admit` 干净
  （waited_ms=0）。
- Observe（15:14Z 段）：容器 v8.1.37 在役 restart=0、全 ban 信号 0、语法全
  OK、admission 完整性 OK、`model_substitution_warnings_7d=0`（容器重建归零）；
  `runtime_binary_hash=MISMATCH` 为**预期收口前状态**（doctor 按设计读 HEAD
  已提交 pin，换芯提交后转 MATCH）；`DOCTOR_CONTRACT_OBSERVE_FAILED` =
  已知稳态（`antigravity-oauth` `account_restricted` 持久锁 + claude-oauth
  tombstone），与本代换芯无关（12-18 起记录在案）。

## 四、镜像同步与 aliyun 换芯

- sync-image：`IMAGE_SYNC_OK`（108.2MB tar 经本地中继，bwg 导出 sha
  `5bb5337a…`，目标镜像 id 与 bwg 侧一致 `sha256:d8395fe0…`）。
- SwapAliyun：dry-run 确认现网 = v8.1.36 → **`SWAP_OK`
  `2026-12-24T15:20:08Z`**：`START_LOG_CLEAN version=v8.1.37
  plugin_pattern_matched=true`（WB `1.2.2-hardened.1` 注册行）、
  `RUNTIME_BINARY_OK sha=2ebc6365…`、`READINESS_OK`（一次过）、
  `AUTH_BYTES_UNCHANGED`、`LANE_STATE_DELTA=none`。备份
  `/opt/cliproxyapi-cn/backups/20261224T152004.032976144Z-swap-to-v8.1.37`。
- 三车道受控单发（各一发零重试）：`glm-5.3-flash`（zhipu Plan）
  `200/stop/PONG/1.78s`；`deepseek-v4.1-flash-wb`（WB）
  `200/stop/PONG/0.47s`；`deepseek-v4.1-flash-trae`（trae）
  `200/stop/PONG/1.18s`——**3/3 PASS**。
- Observe（15:21Z 段）：`credential_ban_signals_7d=0`、
  `credential_placement foreign=none`、WB×3+Trae×3 会话全活、
  `plugin_contract undeclared_enabled=[]`、fail2ban OK；`wb_sweep=NO_DATA`
  为容器重建后瞬态。`catalog_contract undeclared=['hy4.1-flash',
  'hy4.1-flash-paid'] missing=['minimax-m3.1-flash-wb']` 与换芯前**完全
  同构**（见下"挂账"）——非本次引入。`ALIYUN_CPA_OBSERVE=DRIFT` 仅由该
  目录裁决挂账驱动。
- ArchiveProvenance（`15:21:14Z`）：`PROVENANCE_OK`，patch+build-manifest+
  SHA256SUMS 归档 `/root/cpa-v8137-fork-provenance`，`/var/tmp` staging
  清理（bwg 磁盘 42%）。
- **验收矩阵终态**：模拟=合并树全量 Go 门+纯净全量门+`REPRO_IDENTICAL`+
  `BOOKWORM_SMOKE_OK`（dry-run 与 build 双跑）；受控实战=BWG zhipu 1 发 +
  aliyun zhipu/WB/trae 3 发全 `200/stop`（生成级完成，零重试）；插件注册行
  live start log 验证（零插件重建）；pin 提交后 `runtime_binary_hash=MATCH`
  见本仓后续提交。

## 五、仓库收口

- `scripts/patches/cpa-v8.1.37-daily-cap-overload-retry.patch`（sha
  `681dfe2c…`）+ README 首段新条目（v8.1.36 条目标注取代）。
- `scripts/remote/fork-binary.sha256` → `2ebc6365…`（与换芯同批提交，Observe
  读 HEAD）。
- 代际清单 `outputs/cpa-generation-v8.1.37.json`。
- 挂账（均非本次引入，待用户裁决/上游动作）：
  1. **aliyun 目录两项新未声明名** `hy4.1-flash`/`hy4.1-flash-paid`——WB CN
     上游目录在 12-23→24 间把 12-22 裁决退役的 `hy4flash` 改名续形并新增
     paid 变体（墓碑按 provider 键只匹配旧名）；`minimax-m3.1-flash-wb`
     （12-22 刚开的 pin）同期被上游目录撤下。开名或摘名走目录变更清单
     （`cpa-catalog-change-checklist.md`）六面同步。
  2. **bwg substitution 新 WARN 对**：`glm-5.3-flash <== glm-5.3-flash-trae/-wb`
     （委派车道上游回显基础名；7d 156 发，单凭据 `411162a7`）。属已知命名
     回显形态而非降智实据，但 doctor `known-name-variant` 表未登记——登记
     （`cpa-guardrail-doctor.sh` 的 `KNOWN_NAME_VARIANT_PATTERN` 追加两对）
     待用户裁决。
  3. 上游 `internal/util` 自带失败用例随 v8.1.38+ 修复评估（连代
     PRISTINE_CONTAINED 判例）。

## 六、同树并行

本次收口时有并行会话在编辑换芯链工具（`scripts/cpa_fork_rebuild.ps1`
`-UpstreamRepo`/`-SkipOverlayTests` 候选）与目录清单文档——按路径 `git add`
只收本次五个文件（新补丁、README、pin、本台账），互不妨碍；本地 Full gates
若在对方 WIP 文件上报红，以本提交 CI 为权威（CI 检出的是不含对方 WIP 的
提交树）。
