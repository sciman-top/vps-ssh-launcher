# 2026-12-30 CPA v8.1.41 双机换芯（bwg → aliyun）回执

**性质**：真实远端写入的脱敏留证。时间均为 UTC。用户当日指令（任务原文）：
"授权按你的推荐/建议连续自动修复和优化，直至完成所有任务"，其时本人的推荐第 1 项
即"换芯 v8.1.41：候选已收齐，授权后走换芯事务（先核插件与 ABI v2 兼容）"——
构成 AGENTS.md B 节要求的 CPA 升级人工确认；逐台串行、零并行触发。

## 一、上游采纳面（v8.1.37 → v8.1.41，四 tag 12-25/27/28/30）

- **#9280 fix(antigravity)**：Unified OAuth scoped refresh 对齐 + refusal fallback +
  Account-Track 守卫（12-24 换芯挂账的"下代候选"之一）；`86f3327eb`/`e87fbc62e`/
  `76f546d37` 把 account-track 处理收进 sdk 并放行 configured proxy；`4c87b054c`
  systemInstruction 归一保留未转义 HTML 字符。
- **#9313 feat(session)**：从官方 Antigravity CLI systemInstruction 提取会话 ID
  （`a78e23ba2`）。
- **#9322 fix(auth)**（`91168178b`，v8.1.39）：主动刷新不能延长有效期时按剩余寿命
  比例退避——多账号刷新风暴面收窄（12-18 观察项"同批导入账号同窗刷新"的上游侧
  缓解第一步；批内错峰仍在途 #9132）。
- **插件面**：`97b97f22` #9130 会话绑定重启后恢复 + `5032d8e7` 原生 ABI v2 host。
  **注意**：恢复是插件侧 opt-in capability（`SessionBindingRestorer`），现役
  WB `1.2.2-hardened.1` / Trae `1.0.9-hardened.2` 基底未声明——本代 host 升级
  零破坏、恢复收益待插件换代（"容器重建不再冷启活跃会话"在本代**尚未生效**）。
- 其他：`6cbfa06e` CF 1010→请求级故障（上游官方修复，本栈 12-17 起有 admission
  UA 剥离自保）；`1f5fe7cce` usage 暴露逐 attempt 上游目标（降智归因新变量）；
  `ba140c4da` Codex compaction 完成后停止账号回退；claude cloak 对齐族
  （`18107b36f`/`84cdca5a2`/`a1acccd48`，车道退役零现网影响）。
- **ABI 兼容预核**：`internal/pluginabi`/`internal/pluginapi` 两包相对 v8.1.37
  零 diff；host 只拒"插件比 host 新"，能力=版本下限+旗标式 → **现役插件零重建**。
- 缓存/冷却/admission 语义零反向变化。

## 二、port（三路合并 + 门禁）

- 输入：v8.1.37 叠层 `681dfe2c`（13 文件）→ 目标 v8.1.41（`ca3da71e2`）。上游
  交叠 3 文件：`config_types.go`/`config_v8.go`（`a1acccd48` claude min-native-version，
  纯插入）与 `antigravity_executor_stream.go`（`c4d071d1c` emitChunk
  `PairedTerminalError` 机械改写+通道缓冲 1→2）——均与叠层 hunk 不同区域。
- **`MERGE_CLEAN` 零冲突**（ort 自动归并，无需手工裁决，上一代的手工并集裁决点
  本次无冲突直接并）；`REPRO_IDENTICAL`；`OVERLAY_VET_OK`（config/executor/helps/
  thinking 4 包）；`MERGED_GATE_OK`；`-FullPristineGate` 纯净 v8.1.41 全量
  **rc=0 fails=0**——上游已修 #9231 家族，连续三代（v8.1.36/37/…）的
  `internal/util PRISTINE_CONTAINED` 判例本代不再需要。
- 导出补丁 `scripts/patches/cpa-v8.1.41-daily-cap-overload-retry.patch`
  （sha `d44ef426f24656ac5e5189ff3eb595c96de832821e4b4eb97c6b8812f1ca69f3`，
  69,725 字节 / 13 文件，与上代同构同大小=hunk 偏移级增量）。

## 三、构建与 BWG 换芯

- rebuild（本地 WSL go1.26.10，持久缓存热态）：叠层测试 `OVERLAY_TESTS_OK`
  （6 包全 ok），binary
  `111ac11822b9f67d93937df70cd19873664a3ed56b9646d8ecb6fdceef7ab72c`
  （`CLIProxyAPI-8.1.41-daily-cap-overload-retry-hold-bound`）。
- upload-binary：gzip 29.1MB（sha `6dba3005…`）→ `/var/tmp/cpa-v8.1.41-fork-provenance/`，
  `BINARY_UPLOAD_VERIFIED_OK`。
- BuildImage（bwg）：base `eceasy/cli-proxy-api:v8.1.41@sha256:46474397…`
  （Docker Hub digest 交叉校验 `BASE_DIGEST_OK`；操作者预取值与脚本拉取值一致），
  `BOOKWORM_SMOKE_OK`、`OVERLAY_IDENTITY_OK` →
  `cli-proxy-api-fork:v8.1.41-daily-cap-overload-retry-hold-bound`
  （id `sha256:8386d115…`，fork label `111ac118…`）。
- SwapBwg：dry-run 确认现网 = v8.1.37（d8395fe0/2ebc6365）→ **`SWAP_OK`
  `2026-12-30T13:44:25Z`**：`BACKUP_READY`、`DRAIN_OK`、`IMAGE_ID_READBACK_OK`、
  `START_LOG_CLEAN`（workbuddy=delegated_disabled、intl=closed_dark）、
  `RUNTIME_BINARY_OK sha=111ac118…`、`READINESS_OK`、`AUTH_BYTES_UNCHANGED`、
  `LANE_STATE_DELTA=none`。备份
  `/opt/cliproxyapi/backups/20261230T134420.537844617Z-swap-to-v8.1.41`。
- BWG 受控单发验收：`glm-5.3-flash`（zhipu-coding-plan）一发零重试
  `200 / stop / body_match=true / 2.62s / waited_ms=0`，journal `lane_admit` 干净。
- Observe（13:48–13:50Z 段）：投影 17/17 MATCH；ban 信号 7d=0；语法全 OK；
  `model_substitution_unknown_pairs=0`；`runtime_binary_hash=MISMATCH got=111ac118…`
  为**钉值提交前预期态**（doctor 读 HEAD pin，本批提交后翻 MATCH）；
  `DOCTOR_CONTRACT_OBSERVE_FAILED` = 已知稳态（antigravity `account_restricted`
  持锁 + claude-oauth tombstone，12-18 起在案），与本代换芯无关。

## 四、镜像同步与 aliyun 换芯

- sync-image：`IMAGE_SYNC_OK`（108.5MB tar 经本地中继，目标镜像 id 与 bwg 侧一致
  `sha256:8386d115…`）。
- SwapAliyun：dry-run 确认现网 = v8.1.37 → **`SWAP_OK` `2026-12-30T13:53:04Z`**：
  `START_LOG_CLEAN version=v8.1.41 plugin_pattern_matched=true`（WB
  `1.2.2-hardened.1` 注册行）、`RUNTIME_BINARY_OK sha=111ac118…`、`READINESS_OK`
  （一次过）、`AUTH_BYTES_UNCHANGED`、`LANE_STATE_DELTA=none`。备份
  `/opt/cliproxyapi-cn/backups/20261230T135258.860366966Z-swap-to-v8.1.41`。
- 三车道受控单发（各一发零重试）：
  - `glm-5.3-flash`（zhipu Plan）`200/stop/PONG/1.80s`——PASS；
  - `deepseek-v4.1-flash-wb`（WB）`200/stop/PONG/0.48s`——PASS；
  - `deepseek-v4.1-flash-trae`（trae）`500/249ms`——见下节定性。
- Observe（13:55Z 段）：`ALIYUN_CPA_OBSERVE=OK`，投影 5/5 MATCH、
  `admission_cn_integrity=OK`、`oauth_settings_drift=none`、
  **`catalog_contract expected_count=9 undeclared=[] missing=[]`**（12-24 的
  hy4.1 挂账已由 12-24/25 目录手术闭合）、`plugin_contract undeclared_enabled=[]`、
  `credential_placement foreign=none`、`credential_ban_signals_7d=0`、fail2ban OK；
  `wb_sweep=NO_DATA` 为容器重建后已知瞬态。
- ArchiveProvenance（`13:55:31Z`）：`PROVENANCE_OK`，归档
  `/root/cpa-v8141-fork-provenance`，`/var/tmp` staging 清理（bwg 磁盘 42%）。

## 五、trae 车道 500 定性：上游 4011 限速持续（非本代引入）

- 当日北京 08:05（00:05Z）起，Trae 上游对 `deepseek-v4.1-flash` 持续返回
  `200 + 4011 "requests have exceeded the rate limit"`（早于本代换芯 13 小时；
  首例在凭据 `cc0173d9`，12-30 复核台账有记载且已裁决"admission 按文本判容量、
  勿加 4011 标记"）。
- 换芯后探针时间线：21:53:29（+08）单发 lane_admit 放行 → 上游 4011 → 500
  （凭据 `fb8ca7ca`，换芯**前**未打过这发）；21:57:30 第二发半开放行 →
  同 4011 → 500（冷却按设计延长）；21:58:13 第三发 `lane_reject queue_timeout
  retry_after=437`（严格退避保护正常）。
- 结论：**换芯功能面全链路验证通过**（admission 放行 → 插件 1.0.9-hardened.2
  执行 → 上游 → 200+4011 文本 → 容量分类 → 冷却/退避纪律），500 是上游账号池级
  限速的既有环境条件；网关无动作面（12-24 定性勿再提），恢复靠上游窗口自然重置 +
  自然流量验证。**停止主动探针**（探测纪律），不再重试。

## 六、仓库收口

- `scripts/patches/cpa-v8.1.41-daily-cap-overload-retry.patch`（sha `d44ef426…`）
  + README 首段新条目（v8.1.37 条目标注取代）。
- `scripts/remote/fork-binary.sha256` → `111ac118…`（与换芯同批提交，doctor
  Observe 读 HEAD）。
- 代际清单 `outputs/cpa-generation-v8.1.41.json`（本地产物，gitignored）。
- Full gates（本批改动后）：`2246 passed, 32 skipped, 990 subtests passed`，
  进程退出 0（`outputs/full-gates-v8141-swap.log`）。
- **[12-30 深夜补注] "插件零重建"当时的上游核对缺失**：本代换芯未重查
  luode0320 registry，漏掉 `traework v1.0.10`（12-29 15:50Z 发布，4011 主通道
  修复）——任务书原文含"插件"升级。同日深夜已补升 `1.0.10-hardened.1`
  （见 [20261230-aliyun-traework-v1010-agentv3-fix.md](20261230-aliyun-traework-v1010-agentv3-fix.md)）。
  防再发：`cpa_aliyun_guardrails.ps1 -Observe` 新增 `==plugin-freshness==`
  段 + 换芯链 RFC 步骤 -1（插件上游新鲜度核对为代际起点硬步骤）。
- 挂账：
  1. trae 上游 4011 限速（环境条件，见第五节；自然流量跟踪，无网关动作面）。
  2. #9130 会话绑定恢复待 WB/Trae 插件基底换代后评估（现 upstream WB 仍
     v1.2.2、traework 仍 v1.0.9；换代时须带 capability 声明核对）。
  3. 仍在途上游 PR：#9297 gzip、#9132/33/37、#9416/#9421（下次换芯前复核）。
