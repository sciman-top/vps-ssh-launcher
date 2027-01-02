# 2027-01-02 双机 CPA v8.2.0 换芯 + traework 1.0.16-hardened.1 插件升级 + cloak 数据面修正

**性质**：真实远端写入的脱敏留证。时间均为 UTC。用户指令"在 bwg/aliyun 上直接更新、升级 CPA/插件等的最新版"（即 AGENTS.md 要求的 CPA 升级人工确认），串行执行 bwg → aliyun，零并行写两台。

## 一、范围与依据

- 上游基线：`v8.1.43` (`c4aacbfdb`) → `v8.2.0` (`96d7d7bb7`)，11 commits/101 文件。唯一 breaking = **内建 `/v0/management` 端点退役**（PR #9463）；本仓 `cpa_status.py` 与 keepalive 已于 2026-12-24 迁 `/v8/management`，仓内其余 v0 字样均为注释/历史夹具，零影响。
- 风控正向吸收：codex cloak 默认 `0.154.0→0.180.0`（`c56f8f375`，本仓策略门禁禁止显式 UA 覆盖、换芯即生效）；**Antigravity 瞬态 404/gRPC-5 NOT_FOUND 从 12h 模型冷却改为微重试+递增退避**（`49b2593c6`，并修重启后持锁）；claude 连续性、codex/gemini compaction usage 校验、pluginhost 模型优先级刷新重仲裁。
- **上游自带缺陷（本代修正）**：`c56f8f375` 升级 cloak 常量与全部测试断言到 `0.180.0`，漏改数据文件 `internal/registry/models/models.json`（4 处 `gpt-5.6-luna` 条目仍 `0.154.0`，且该文件 range 内零变更）→ per-model `override_header` 运行时压住常量，指纹刷新不落地。处置 = 叠层新增一枚 models.json hunk（14 文件），上游修复后下代去化。
- `pluginabi`/`pluginapi` 相对 v8.1.43 零 diff → 现役插件零重建安全（ABI 预核）。
- 插件：traework 上游 `v1.0.12–v1.0.16`（12-31→01-01 五连发，模板 release 无 changelog，commit 级审读）：移除上下文裁剪/转录截断（`4b6346c`）、默认开 Max 上下文 + `create_agent_task __max` 档（`efbd35c`）及协议字段补齐（`1e216d6`）、超 768KiB 请求体 variables 去重（`97eaae1`）、user_input 256KiB 准入红线去重收紧（`a6001c4`）——请求形态对齐官方客户端，收窄"插件窄带通道"风控面（4011 同族）。workbuddy 上游无新版（registry 1.2.2 = 现役基底）。

## 二、port 与叠层（14 文件）

- 输入补丁 `cpa-v8.1.43-daily-cap-overload-retry.patch`（13 文件）+ models.json hunk → `scripts/patches/cpa-v8.2.0-daily-cap-overload-retry.patch`，导出 sha `c42ef1ff7dbe2c55cd0d6009e7d021a25e66af54cb942a70ef79d8a6fae05a30`。
- port 第三轮（前两轮：首轮未含 hunk 已可 PORT_OK 但 cloak 数据面不落地；二轮 hunk 由 `diff -u` 生成缺 `@@` 头报 garbage 作废，改 `git diff --no-index` 重生成）：
  - 交叠 2 文件（`antigravity_executor_execute.go`/`_stream.go`，上游 404 微重试 × daily-cap 守卫不同区域）`MERGE_CLEAN`；`REPRO_IDENTICAL`；`OVERLAY_VET_OK`（4 包）。
  - 合并树全量仅 `internal/home` 时序抖动 → `FLAKY_ISOLATED_OK`（串行复跑绿）；registry/executor 因 models.json hunk 在合并树转绿。
  - `-FullPristineGate`（tag 发布 ~32h，新鲜 tag 纪律加跑）：纯净 `rc=1 fails=2 baseline_only=true`（registry+executor 上游自带不一致，`PRISTINE_CONTAINED` 不阻断）。

## 三、串行执行与回滚点

1. **rebuild**（本地 WSL `go1.26.10`，持久缓存热态）：`OVERLAY_TESTS_OK` → binary `CLIProxyAPI-8.2.0-daily-cap-overload-retry-hold-bound` sha `72371952f3a09416b289dc10fdda7f479ec2f0800f7c079a0196e77f13c50d0e`。
2. **transfer**：`BINARY_TRANSPORT_GZ_OK` 29.3MB，远端解压后 sha 复核 `BINARY_UPLOAD_VERIFIED_OK`。
3. **BuildImage**（bwg）：`BUILT_BINARY_SHA_OK`，镜像 `cli-proxy-api-fork:v8.2.0-daily-cap-overload-retry-hold-bound` id `sha256:33ab0a833db99dbf49df1829fe131b93dc1ecb88d449b622dfdb102a2d3613f4`，base `eceasy/cli-proxy-api:v8.2.0@sha256:00fd104c159b…`（hub digest 当次核对）。
4. **SwapBwg**（`09:49:45Z`）：首轮在 auth 字节核对步骤失败——`/opt/cliproxyapi/auth/*.json` 零匹配（12-31 deprecated OAuth cleanup 后 BWG 常态零凭据），空 glob 致 `sha256sum` 退 1 被当硬错；**脚本 bug 已修**（`scripts/cpa_fork_rollout.ps1` 四处 auth glob 加 `2>/dev/null || true`，空目录=空清单比对、语义不变）。**首轮在 drain 之前失败，容器未动**；遗留一个孤儿部分备份目录（时间戳 `20270102T0948xx` 邻域，仅含 image-ref 等 3 个小文件，无敏感物）。第二轮全链 `PREFLIGHT_OK → BACKUP_READY /opt/cliproxyapi/backups/20270102T094945.470704249Z-swap-to-v8.2.0 → DRAIN_OK → IMAGE_ID_READBACK_OK → OVERLAY_STAMP_SEEN → START_LOG_CLEAN version=v8.2.0 → RUNTIME_BINARY_OK → READINESS_OK → AUTH_BYTES_UNCHANGED（空目录）→ LANE_STATE_DELTA=none → SWAP_OK`。
5. **sync-image**：`IMAGE_SYNC_OK`（108.8MB，id 一致）。
6. **SwapAliyun**（`09:56:18Z`）：全链同上，`START_LOG_CLEAN version=v8.2.0 plugin_pattern_matched=true`（WB 1.2.2-hardened.1 注册匹配），备份 `/opt/cliproxyapi-cn/backups/20270102T095616.984312111Z-swap-to-v8.2.0`。
7. **ArchiveProvenance**：`PROVENANCE_OK`（bwg 磁盘 38%）。

## 四、traework 1.0.16-hardened.1 构建与部署

- 补丁链：`v1.0.6` session-affinity（原样）→ `traework-v1.0.16-hardened-ping-and-raw-headers.patch`（移植自 v1.0.9 版，sha `89fd2255664a897b996332f8da651fb81cb06275c972617eda0a7ff829f54c6d`：上游 1.0.13 在 `defaultTraeConfig` 字面量与 `applyConfigLines` 插入 `MaxModeEnabled`/`max_mode_enabled`，两处 hunk 重排——字面量按 gofmt 对齐到 `ActivePingEnabled` 最长键、cases 插到 `max_mode_enabled` 之后）→ `v1.0.11` no-pseudo-gate（原样，含回归测试）。
- 构建 `scripts/cpa_plugin_build.ps1`（`-ModuleSubdir traework`，LF 树）：`GOFMT_PATCHED_FILES_CLEAN`、`PLUGIN_VET_OK`、`PLUGIN_TEST_OK`、`BUILD_OK` sha `06d964b38b3c8d2d69184a1103933cba3ba24441c608124c621b48b9974b4177`（8,776,672B）。
- rollout（`09:58:08Z`）：`STAGED` → IsolatedCheck（隔离容器跑 `v8.2.0` fork 镜像 `--network none`）：`REGISTRATIONS_MATCHED=1/1 version=1.0.16-hardened.1`、`FAULT_LINES=0`、`PLUGIN_ERROR_LINES=0` → `ALL_LANES_IDLE` → `PLUGINS_PARAMETERIZED_DEPLOYED config_unchanged=1 image_unchanged=1`，备份 `/opt/cliproxyapi-cn/backups/20270102T095808.460396580Z-plugins-parameterized`。插件**未声明 `SessionBindingRestorer`**（#9130 恢复收益仍待插件侧 opt-in）。

## 五、验收

- 单发探针（一发零重试）：BWG `glm-5.3-flash` 200/stop/body_match；Aliyun `deepseek-v4.1-flash-trae`+`glm-5.3-flash-wb` 200/stop/body_match（换芯后），插件升级后 `deepseek/glm/kimi/minimax` 四个 `-trae` 模型 200/stop/body_match（Max 上下文默认路径无权益报错）。
- **跨机委派路径受控实战**：`--profile bwg` 单发 `glm-5.3-flash-wb`（BWG 8318 → Aliyun CN，双端 v8.2.0）→ 200/stop/body_match，BWG admission `lane_admit workbuddy-oauth waited_ms=6`。
- **长输入短回复伪闸门回归**：`deepseek-v4.1-flash-trae` 单发 23,825 字符提示词（>20000 阈值，1.0.11 事故触发形态）→ 200/`PONG`/1586ms——no-pseudo-gate 叠层在 1.0.16 基底实战成立。（首发 60,854 字符超 Win32 单参数 32K 上限未达线，属本会话操作失误，非探针失败。）
- 投影：两次换芯 `config_unchanged=1`（无需重投影）；`cpa_bwg_guardrails.ps1 -AuditProjection` → `CPA_PROJECTION_AUDIT=PASS evidence=filesystem_projection`；aliyun `-Observe` projection-hashes 全 MATCH。
- `ALIYUN_CPA_OBSERVE=OK`：目录 9/9、`plugin_freshness traework installed=1.0.16-hardened.1 upstream=1.0.16 state=OK`（DRIFT 清零）、WB×3/Trae×3 会话全存活、`credential_ban_signals_7d=0`、`trae_ratelimit_4011_lines_7d=0`、admission integrity OK；`wb_sweep` 重建后短暂 `NO_DATA`，次轮整点已 `OK`（瞬态自愈核销）。
- BWG `-Observe`：唯一红 = `runtime_binary_hash`（doctor 钉值仍指已提交的 v8.1.41 值——12-31 批即存在的欠账），本批更新 `scripts/remote/fork-binary.sha256` 后翻 MATCH；其余段全绿。
- 门禁：`test_daily_cap_message_is_pinned`（README 解析链）与 keepalive/429 测试腿绿；Full gates 2258 passed + 1 环境性失败（`test_proxy_tls_contract` 并行时序，单测/全文件复跑绿、与本批零交集）；CI `cf0ff8c6` success。

## 六、本批仓内修复清单

1. `scripts/cpa_fork_rollout.ps1`：四处 auth glob 空目录兜底（BWG 零凭据为常态）。
2. `scripts/remote/fork-binary.sha256`：`111ac118…` → `72371952…`（补 12-31 批欠账 + 本代钉值）。
3. `scripts/patches/README.md`：CPA 当前段更新为 v8.2.0（首反引号补丁名=测试解析锚）、补 v8.1.43 历史段（12-31 批漏写）；traework 当前段更新为 1.0.16-hardened.1；「Trae 插件现役补丁」节改为历史判据注记。
4. `scripts/remote/cpa-guardrail-doctor.sh`：`client_version=0.154.0` 探针 → `0.180.0`。
5. 新增 `scripts/patches/traework-v1.0.16-hardened-ping-and-raw-headers.patch`。

## 七、回滚入口

- CPA：维护锁 + admission drain 内自备份目录恢复 compose 镜像声明与 `fork-binary.sha256`（BWG `/opt/cliproxyapi/backups/20270102T094945…`、Aliyun `/opt/cliproxyapi-cn/backups/20270102T095616…`）并重启容器，复验 `-Observe`。
- 插件：自 `/opt/cliproxyapi-cn/backups/20270102T095808…` 恢复旧 `traework-provider.so`（`03c38c47…`）并重建 `cli-proxy-api-cn`。
- Git 回滚不能代替远端恢复。

## 八、挂账

- 参考仓登记真源 `sciman-top/cpa-multi-plugins` 已 404（gh 认证下亦不可解析）；clone origin（`mmqz/...`）同死。本次审读经公有上游 `luode0320/cpa-workbuddy-plugin` 显式 URL fetch 完成。manifest 上游字段改登记待用户裁决。
- CPAMC 面板（fq.sciman.top:28317）以 `%APPDATA%` 存量 basic auth 访问 401，待用户自验；v8.2.0 起 `/v0/management` 内建端点移除，旧版面板（仍调 v0）需换 v8-aware 版本。
- Antigravity 404 微重试为上游行为，本代未做独立探针（车道零凭据，latent）。
