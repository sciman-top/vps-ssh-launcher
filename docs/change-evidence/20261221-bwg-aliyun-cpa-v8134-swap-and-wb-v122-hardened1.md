# BWG/Aliyun CPA fork v8.1.34 双机换芯 + WB 插件 1.2.2-hardened.1 + qwen4-max 摘名（2026-12-21）

**性质**：真实远端写入的脱敏留证。时间均为 UTC。用户当日三项裁决（AskUserQuestion）：换芯 v8.1.34、WB 插件迁 v1.2.2、qwen4-max 摘名。单次授权连续执行，零回滚。

## 一、上游 delta 审读（v8.1.31→v8.1.34，44 commits / 270 文件，无 breaking）

与本部署车道直接相关：codex 缓存键吃会话头（v8.1.32）、codex cloak 遵循配置 UA（v8.1.32）、antigravity 陈旧 Claude tool replay 身份拒绝（#9131）、openai duplex WS quota 429 → replay 1012 + 冷却记录（v8.1.34）、auth 可用性按尝试起始代序排序与 standby 门放行强制刷新（v8.1.34）、`-check-config` 只读预检、shutdown 排空 usage 队列、translator 跳过非活动插件钩子。latent：GPT-6.2 Astra 配置更新（astra 车道已开名，正向无害）、Claude ML-DSA（车道退役）、插件 ABI `host.model.catalog` 只读回调（本栈 schema 13 纯增量在役，不重建）。

## 二、port：v8.1.31 → v8.1.34（新鲜 tag 全量门纪律）

- 输入：`v8.1.31`/`4bcc50d0f164888104a1b64a79bb95dd3a459965` → `v8.1.34`/`d5188c8374c4d56b4981921ce016b9be9680dd3b`，叠层身份不变 `daily-cap+overload-retry+hold-bound`，输入补丁 sha `6c97f096…`。
- **本代唯一归并适配（重要）**：上游 v8.1.32 起 `helps.StreamRequestClient.Do`（"release request buffers during streaming"）在 `Client.Do` 返回时把 `req.GetBody` 换成恒返回 `io.ErrClosedPipe` 的闭包；我方握手期过载重试的 resend 在首次 Do 之后才调 `httpReq.GetBody()`，全量门抓出两个失败（`TestCodexOverloadRetryRetriesHandshakeOverloadAndServesTheSameRequest` closed pipe / `TestCodexOverloadRetryReportsTheOverloadOnceTheBudgetIsSpent` attempts=1）。修复 = 在首次 `doCodexRequest` 前捕获原始 GetBody 闭包、resend 改用捕获版并统一走 `StreamRequestClient`。port 脚本按设计以 `MERGED_UNIQUE_FAILURES` 阻断首跑（exit 30），修复后定向+全量门收口。
- 门禁：`MERGE_CLEAN`（三路合并零冲突）→ `REPRO_IDENTICAL`（tracked 内容逐字节；合并仓工作树的 AGENTS.md/CLAUDE.md/auths/docs 草稿为上游 ignore 文件残留，非源码差异）→ `OVERLAY_VET_OK`（4 包）→ 合并树全量 `./internal/... ./sdk/... ./cmd/...`：修复后合并树独有失败为零（`cmd/server` 并行窗 `bind: address already in use` 属 runbook 记载的端口抖动族，`FLAKY_ISOLATED_OK`，两树串行复跑全绿）。
- 导出补丁 `scripts/patches/cpa-v8.1.34-daily-cap-overload-retry.patch`（sha `0a515382cd62e3bbb29a963ceee4a02c6f943a2d2a8ff80ae5652314cd324486`，1697 行/13 diff 头，与 v8.1.31 版同文件集）。

## 三、换芯链（逐台串行）

| 步骤 | 结果 |
| --- | --- |
| rebuild（WSL local，go1.26.10，热缓存） | binary `CLIProxyAPI-8.1.34-daily-cap-overload-retry-hold-bound` sha `9b58dc612547a1187bcf91cf7d2724fa2d387857b64a8a0af998ad7241e29a85`，`DRY_RUN_OK`→`BUILT`，代际清单 `outputs/cpa-generation-v8.1.34.json` |
| upload-binary | `BINARY_UPLOAD_VERIFIED_OK`（gzip 28.9MB，双端校验；patch/overlays/upstream 字段因本代绕过 port 步显式传参） |
| BuildImage | base `eceasy/cli-proxy-api:v8.1.34@sha256:f5b2697cf0e36c1194cd2c9ce0ae95525f14a7ba96018df59b9983f7be97af32`，派生 `cli-proxy-api-fork:v8.1.34-daily-cap-overload-retry-hold-bound` id `sha256:95addeeadef12214c46abf01bfbda30559978868cf6c8b287c4be3483b8fe640`，`BOOKWORM_SMOKE_OK`/`OVERLAY_IDENTITY_OK` |
| SwapBwg | 预演 `PREFLIGHT_OK` → `-Apply` `SWAP_OK`，备份 `/opt/cliproxyapi/backups/20261221T151603.163270655Z-swap-to-v8.1.34`，`READINESS_OK` |
| ArchiveProvenance | `PROVENANCE_OK`，stage 清理 |
| BWG 验收 | pin `scripts/remote/fork-binary.sha256`→`9b58dc61…`（提交 3b6456c2）→ Observe：`runtime_binary_hash=MATCH`、admission-health OK、无新 hold；受控单发 glm-5.3-flash（zhipu-coding-plan）`200`/`stop`/`PONG`/1.33s（首发 max_tokens 过小被 reasoning 吃掉报 length，加大后过——12-14 已知的探针形状注意点） |
| sync-image | `IMAGE_SYNC_OK`（108.1MB，双端 sha 校验） |
| SwapAliyun | 预演 `PREFLIGHT_OK` → `-Apply` `SWAP_OK`，备份 `/opt/cliproxyapi-cn/backups/20261221T152150.997178518Z-swap-to-v8.1.34`，`READINESS_OK`（`-ExpectedPluginPattern` 显式传现役 `1\.2\.0-hardened\.3`，见 §五 ValidatePattern 修复） |
| Aliyun 验收 | Observe：五投影哈希 MATCH、WB 3/3 + Trae 3/3 alive、admission hold 全 null、ban signals 7d=0；单发 WB `deepseek-v4.1-flash` `200`/`stop`/`PONG`/0.55s |

**Trae 车道单发 500 定性（非缺陷）**：两发 `deepseek-v4.1-flash-trae` 均在 ~230ms 收到流内限流拒绝（`upstream 200: requests have exceeded the rate limit`），粘性落点均为当日 19:03（UTC+8）新登录的试用档账号 `traework-1738751214367913`。链路全通（传输/认证/插件/翻译都在工作），容量属账号侧试用档限流；WB 探针同窗正常。该号是 12-21 keepalive ClientID 修复后新登录的 3 号之一。

## 四、WB 插件基底 v1.2.0 → v1.2.2（1.2.2-hardened.1）

- 上游 `luode0320/cpa-workbuddy-plugin`：traework 最新 = v1.0.8（= 现役基底，零动作）；workbuddy 最新 = v1.2.2（`d0f9f046d646e61480ece0916aab850e6e3a142f`，12-14 发布）。delta = keepalive 统一为每 8h 主动续期 + 24h 临期兜底（与今日 trae 采纳语义对齐）+ authfile/main/usage_config 小改。
- **第 1 层移植**：`workbuddy-v1.2.0-hardened-session-generation.patch` → `scripts/patches/workbuddy-v1.2.2-hardened-session-generation.patch`（sha `96a468f738d0c7031f5e704ba4ad058f6ebcd8a7286223a3a6aded0a447cfaee`）。三路合并 3 个冲突文件裁决：`authfile.go`（我方 session_dead digest 记账 × 上游 refreshedAt 顶层透传，全保留）、`keepalive.go`（保留我方 3 参 persistAuthTokens 防陈旧写 + 吸收上游 `sa.RefreshedAt` 记录行）、`main.go`（storedAuth 结构体两字段全保留）。其余 5 文件 hunk 与旧版逐字节一致。第 2/3 层补丁对 v1.2.2 原样零冲突适用。
- **构建门**（WSL，go1.26.10）：`go vet ./...` + `go test -timeout 6m -count=1 ./...` 通过；`-race` 全量在纯净 v1.2.2 即有既有竞态族（叠层树 `TestSlowConfigUnchangedStaysQuiet` / 纯净树 `TestPruneGrowthLocksRemovesStale`，读写双方均为上游代码 vs 上游测试捕获缓冲——client_version 循环日志 × slow_logging_test、prune 锁测试；与我方三层零交集，逐次触发点不定）。按 trae 1.0.8 先例"相对基线零新增"判放行，阻塞门=vet+非 race 全量。产品 `workbuddy-provider-1.2.2-hardened.1.so` sha `6d8c1aa4707c201af4ceb8a38c157dbf91d40f9f2d09f5e45763f6ea5fd5424e`（8,562,592 字节）。
- **换装**（`cpa_plugin_rollout.ps1`，隔离加载在生产 v8.1.34 镜像）：预演三段全绿 → `-Apply` `PLUGINS_PARAMETERIZED_DEPLOYED`（备份 `/opt/cliproxyapi-cn/backups/20261221T153053.382615320Z-wb-v122-hardened1`，`config_unchanged=1 image_unchanged=1`）；部署后单发 `deepseek-v4.1-flash` `200`/`stop`/`PONG`（live_accepted）。

## 五、脚本修复（本事务顺手收口的三处既有缺陷）

1. `cpa_fork_rollout.ps1` `-ExpectedPluginPattern` 的 `ValidatePattern` 字符类不含 `*`，导致显式传参永远被拒（默认值自身也不满足该模式，仅因默认值不跑校验而存活）。补 `*` 入字符类。
2. `cpa_plugin_rollout.ps1` 隔离检查段的诊断 grep（错误行回显）无 `|| true`：零匹配 + `pipefail` 会在成功路径退出 1——今日 hardened.3 的"死号静默"清空日志后首次触发。
3. 同脚本隔离检查段在 `rm -rf "$STAGE"` 之后才读 `start.log` 做故障行统计，删除后必报 `ISOLATED_FAULT_LINES_PRESENT`。重排为断言先行、清理殿后。

## 六、qwen4-max 摘名（用户裁决）

- 12-21 上午 Observe 发现 WB CN 动态目录新增未声明模型 `qwen4-max`（准入 fail-closed 拦截中）。
- 处置：`scripts/remote/cpa_provider_routes.json` `plugin_exclusions.workbuddy-provider` 追加 `qwen4-max` 墓碑 + note 记录（trae 侧同名自 12-15 已在）；`cpa_aliyun_guardrails.ps1 -Apply` 投影（`CN_CONFIG_HARDENING_APPLIED`，provider_routes 远端 sha 对齐 `6fa02a41053c`，caddy 重载）。
- 终验 Observe：`models_count=8`、`catalog_contract undeclared=[] missing=[]`、`ALIYUN_CPA_OBSERVE=OK`。

## 七、回滚

- **CPA fork**：BWG `docker compose` 恢复备份 `/opt/cliproxyapi/backups/20261221T151603…`（旧镜像 `cli-proxy-api-fork:v8.1.31-…` id `sha256:1e4d1c9b…` binary `5c91a3d4…`）；Aliyun 同构（备份 `/opt/cliproxyapi-cn/backups/20261221T152150…`）。回滚后把 `scripts/remote/fork-binary.sha256` 改回 `5c91a3d4…` 并提交，再跑 Observe。
- **WB 插件**：维护锁+排空锁内从备份 `20261221T153053…` 原子恢复 `workbuddy-provider.so`（核对 sha `a4ca85d3…`）并 `docker compose -f /opt/cliproxyapi-cn/compose.yml up -d --force-recreate --pull never`，核对注册 `1.2.0-hardened.3`；同时把 `cpa_fork_rollout.ps1` 的 `-ExpectedPluginPattern` 默认值与 `tests/test_cpa_fork_rollout.py` 标记改回。
- **摘名**：host 侧 `oauth.excluded-models.workbuddy-provider` 去除 `qwen4-max` 须走 reviewed config surgery；manifest 墓碑按"只追加不删除"原则保留。
