# BWG + Aliyun CPA v8.1.27 / v8.1.28 双代换芯 + /v0→v8 管理面迁移（2026-12-15/16）

**性质**：真实远端写入的证据留档（redaction-first）。时间均为 UTC。双机各自成事务、严格顺序执行，零并行写两台。

## 结果速览（终态，12-16 全部收口）

| 主机 | 起点代 | 终点代 | 状态 |
|---|---|---|---|
| BWG | v8.1.24 fork（b8fde7c5） | **v8.1.28**（binary `d5d8c24f`，镜像 `c2879c2f`；途经 v8.1.27=`fac865a1`/`09ec065d`） | 两代 SWAP_OK→全验收→溯源 OK；chatgpt hold 已按 drain 契约释放 |
| Aliyun | v8.1.24 fork（b8fde7c5） | **v8.1.28**（binary `d5d8c24f`，镜像 `c2879c2f`） | SWAP_OK→护栏 Apply→单发 200×3 车道→目录事务后 Observe=OK（9/0/[]） |

补丁 `scripts/patches/cpa-v8.1.27-…patch` 与 `cpa-v8.1.28-…patch` **逐字节同 sha**（`c03b3ae8…`）：上游 27→28 的 56 文件增量与本叠层 13 个 diff 头零交叠。叠层身份不变 `daily-cap+overload-retry+hold-bound`。

## 预检与移植（本地，无远端写入）

- 外置仓 fetch 至 v8.1.27（`466d4c96`）/ v8.1.28（`d5c7cba2`）。上游增量评估：v8.1.24→27=156 文件（与叠层交集仅 2 个 config 注册文件，零冲突自动合并）；v8.1.27→28=56 文件（交集 **0**）。`sdk/pluginapi` 双代零 diff=插件 ABI 稳定，**插件不重建**（WB `1.2.0-hardened.2` sha `5594365b…`、Trae LF `1.0.6-hardened.1` sha `8bf89183…` 原样在役）。上游 24→27 无叠层吸收面，正向吸收与 latent 项见 `scripts/patches/README.md` 当前两段。
- 移植配方=runbook 2026-11-26 三路合并（纯净旧 tag → 生产树 → 纯净新 tag）。24→27 零冲突；唯一正文差异=`codex_overload_retry_config_test.go` 两处调用点随上游改名 `normalizeConfigLayout(3参)`→`NormalizeConfigLayoutSilent(2参)`（归一化核心迁往新文件 `config_normalization.go`）。
- **过程教训（已修正）**：28 的首版合并误从 `main`（修复前的 v8.1.27 合并结果）出发，把旧函数名带回移植树——被门禁的 `internal/config [build failed]` 当场抓获，改从修复后的 `merged2` 分支重并后干净。合并基必须在「已含最新叠层修复」的分支上，勿信 `main` 指针。
- 全量 Go 门 `./internal/... ./sdk/... ./cmd/...`（隔离串行）：
  - v8.1.27：纯净树冷缓存首跑 5 个时序敏感失败；同内容合并树复跑 115 包全绿、合并树独有失败 0。
  - v8.1.28：纯净树 2 个环境抖动（SIWC 回调监听拒连、heartbeat finalization——SIWC 与 27 代两侧出现过的同源竞态）；合并树 116 包全绿、零失败。
- 本地构建（`-BuildSite local`，go1.26.10）：v8.1.27 binary `fac865a1…`、v8.1.28 binary `d5d8c24f…`；manifest（tarball sha、构建站、glibc）齐备，`DRY_RUN_OK`×2、`DRY_RUN_MEM would_hold=yes`×2。

## BWG：v8.1.24 → v8.1.27（2026-12-15）

- 换芯前 Observe 基线：容器/二进制/投影全对；`projection-drift`（12-15 摘名只投影了 Aliyun，BWG manifest 旧哈希 `7fcff254…`）与 `model_substitution=WARN_SUBSTITUTION_ELEVATED`（7 天 45 次 `glm-5.3-flash` 实服 `glm-5.3-flash-wb` 请求，全部集中在单一 `auth_index=411162a7524a7a39`；该凭据已不在现注册表=期间被重挂/移除，doctor 注明无法区分名字回显与档位回退）两处红灯定性为既有/观察项；`lane-hold=FAIL` 为既有两处有意 hold。
- SwapBwg 预演 `PREFLIGHT_OK`+`DRY_RUN_OK`（15:25:03Z）→ **`-Apply` 15:25:27–30Z `SWAP_OK`**：`DRAIN_OK`、`IMAGE_ID_READBACK_OK 09ec065d…`、`START_LOG_CLEAN`、`RUNTIME_BINARY_OK fac865a1…`、`READINESS_OK`、`AUTH_BYTES_UNCHANGED`、`LANE_STATE_DELTA=none`。回滚备份 `/opt/cliproxyapi/backups/20261215T152525.993975978Z-swap-to-v8.1.27`。
- pin 提交 `d1d4618b`（pin+补丁+patches README 同提交）→ 护栏 `-Apply` 刷新投影（清掉 manifest drift）→ Observe：`runtime_binary_hash=MATCH`、drift 全清、替换告警随日志窗清零；唯一 FAIL 仍为既有 lane-hold。
- 受控单发（经 8318，`gpt-6-luna`，一发不重试）→ **HTTP 401**；同 key `/v1/models` 200（网关层认证无恙）。归因（容器日志+admission journal）见下段。admission 随即 `lane_hold_latched reason=authentication_required`，后续请求本地拒 `operator_review_required retry_after=300`（零上游放大）。
- `ArchiveProvenance` `PROVENANCE_OK`（15:30:57Z，暂存已清）。

## ChatGPT 凭据事故（BWG，与换芯无关；挂账用户侧）

- 容器日志：`token refresh failed with status 401: "Your refresh token has been invalidated. Please try signing in again." code=refresh_token_invalidated`；执行层 `401 … provider=codex model=gpt-6-luna auth_file=codex-1c3cf6c3-…-plus.json err="Encountered invalidated oauth token"`。
- 定性：OpenAI 服务端吊销 refresh token（**11-21 首例同型事件的第二例**；该凭据 12-14 16:28Z 重挂，CPA 侧 token 文件未过期、刷新窗正常）。admission fail-closed 按设计锁道。
- 恢复路径（先例）：**用户重登该凭据 + 释放 hold（缺一不可）**。`max-retry-credentials=1`，无凭据维度放大面。
- 连带：**BWG 的 v8.1.28 换芯被事务门 `HOLD_PRESENT chatgpt-oauth=authentication_required` 拒绝**（换芯不得在未决 hold 下重建容器——设计内保护，不绕过）。BWG 暂停 28 号腿。

### ChatGPT 车道恢复 + BWG v8.1.28 补腿（2026-12-16，用户重登后）

- 重登后只读核验：凭据 `type=codex disabled=False status=active`（name_sha12=`9ae433158335`）；admission 5 分钟零 lane 事件（重启安全）。
- **hold 释放事务**（drain 契约，11-21/11-22 先例手筋）：形状断言（`{"hold_reason": "authentication_required", …}`）→ 备份 `chatgpt-risk.json.bak-<ts>` → `systemctl stop cpa-admission` → 写干净态 `{"hold_reason": null, …}`（600/nobody:nogroup）→ start → healthz `hold_reason=None persisted=True` → **受控单发 `gpt-6-luna` `200`/'OK'/1.68s**（`waited_ms=2`）。恢复完成。
- **SwapBwg v8.1.28**：预演 `PREFLIGHT_OK`+`DRY_RUN_OK`（12:25:35Z）→ **`-Apply` 12:25:55–26:01Z `SWAP_OK`**：`IMAGE_ID_READBACK_OK c2879c2f…`、`START_LOG_CLEAN version=v8.1.28`、`RUNTIME_BINARY_OK d5d8c24f…`、`READINESS_OK`、`AUTH_BYTES_UNCHANGED`、`LANE_STATE_DELTA=none`。回滚备份 `/opt/cliproxyapi/backups/20261216T122555.663353731Z-swap-to-v8.1.28`。**HOLD_PRESENT 门放行证实**（hold 清零后事务可用）。
- pin 提交 → Observe：`runtime_binary_hash=MATCH`，lane-hold 仅余 antigravity 锁道+claude 墓碑两处既有有意 hold；`ArchiveProvenance` `PROVENANCE_OK` → **换芯后单发 `gpt-6-luna` `200`/'OK'/1.0s**（`waited_ms=5`）。live_accepted。

## Aliyun：v8.1.24 → v8.1.28（2026-12-16）

- v8.1.28 镜像（`c2879c2f…`）经 `sync-image` 三段哈希验证送达（106.2MB，`IMAGE_SYNC_OK`）。
- SwapAliyun 预演 `PREFLIGHT_OK`+`DRY_RUN_OK`（11:32:30Z，v8.1.24 基线逐项核对）→ **`-Apply` 11:32:44–49Z `SWAP_OK`**：`IMAGE_ID_READBACK_OK c2879c2f…`、`START_LOG_CLEAN version=v8.1.28 plugin_pattern_matched=true`（WB `1.2.0-hardened.2` 注册行匹配）、`RUNTIME_BINARY_OK d5d8c24f…`、`READINESS_OK`、`AUTH_BYTES_UNCHANGED`、`LANE_STATE_DELTA=none`。回滚备份 `/opt/cliproxyapi-cn/backups/20261216T113244.421900351Z-swap-to-v8.1.28`。
- 护栏 `-Apply`（11:33Z）`ALIYUN_GUARDRAILS_APPLIED`：投影 manifest+keepalive；**迁移后的 keepalive 首跑即用 `/v8/management/credentials` 完成扫描**（4 账号全 fresh≈9h、token 剩余 27.6d、`assumed_alive=4 needs_relogin=0`、`WORKBUDDY_KEEPALIVE_RESULT status=noop`）——v0→v8 迁移在 CN 主机实弹验证通过。
- **Observe=DRIFT（目录绊线，非换芯回归）→ 已由用户裁决收口（12-16）**：`catalog_contract undeclared=['deepseek-v4.1-flash-1214','doubao-seed-2.2-turbo']`（12-15 为 8/0/0）。WB 插件动态发现扩容（启动日志 4 账号各 `dynamic discovery ok: 18 models`）。
  - **开名 `deepseek-v4.1-flash-1214`**（用户指令）：workbuddy CN `plugin_routes[].models` 追加裸名 pin（无别名，无其它车道认领，minimax-m4 12-04 先例）；`--sync` 派生 4 面（admission lanes/护栏双表/测试预言机）+ 3 处有意字面量夹具随改（首跑 full gates 抓出 3 处漏改，2125 过/3 败→补后 2128 过/0 败）。
  - **摘名 `doubao-seed-2.2-turbo`**（用户指令"不开"）：先按初判投影到 `plugin_exclusions.workbuddy-provider`——Apply 后容器重建但仍发布；归属修正（WB 排除账本 15 项在役墓碑全程压制自身目录=机制实证，发布者只能是 traework 动态目录，其账本仅有大写旧 Doubao-Seed-2.1 族）→ 追加 `plugin_exclusions.traework-provider` 同款墓碑（workbuddy 项留作防御性墓碑），提交 `catalog(cpa): tombstone … (attribution fix)`。
  - 投影后 **Observe=`ALIYUN_CPA_OBSERVE=OK`、`catalog_contract expected_count=9 undeclared=[] missing=[]`**。
  - 终验两发（经 8318，一发不重试）：`deepseek-v4.1-flash-1214` **`200`/'OK'/902ms**（`lane_admit waited_ms=6`）；`doubao-seed-2.2-turbo` **`404 model_undeclared`**/1.4ms（`lane_reject`，零上游）。live_accepted。
- 受控单发（经 8318，`deepseek-v4.1-flash` workbuddy 车道，一发不重试，19:34:14+08）：**HTTP `200`、`finish=stop`、回显 `'OK'`、总 690ms**，admission `waited_ms=5`。live_accepted。
- 收尾验收（19:38+08，同一会话两发）：**Trae 车道** `deepseek-v4.1-flash-trae` `200`、`finish=stop`、1.3s、`lane_admit lane=traework-oauth waited_ms=5`；**未声明名 fail-closed** `deepseek-v4.1-flash-1214` → `404 model_undeclared`、总 1.3ms、journal `lane_reject lane=undeclared reason=model_undeclared`（"No upstream request was sent"）——目录绊线在新核上实弹验证。

## 本仓 /v0→v8 管理面迁移（配合上游 2027-01-01 退役预告）

- 事实核据：`GET /v8/management/credentials` 与 `/v0/management/auth-files` 是同一 `ListAuthFiles` handler（`server_management_v8.go:58`），响应形状全等；插件自定义端点（`/v0/management/plugins/.../keepalive`）按上游 README 不受退役影响、不改。
- 变更（提交 `b4d1ee6a`）：`scripts/cpa_status.py`、`scripts/remote/cpa_workbuddy_keepalive.py` 改走 v8 路径；`tests/test_cpa_workbuddy_keepalive.py` 断言同步。受影响 pytest 94 项全绿（21+7 subtests、73）。
- 投影落地：BWG `cpa_status_deploy.ps1 -Deploy`（源 sha `d0811e0e…` 推送=在役一致、服务 active）；Aliyun 经上述护栏 -Apply 随换芯窗口投影。

## 回滚入口

- BWG：现行役 v8.1.28（备份 `…122555Z-swap-to-v8.1.28`；上一代 v8.1.27 备份 `…152525Z-swap-to-v8.1.27` 与 v8.1.24 备份在位）。chatgpt hold 释放备份 `chatgpt-risk.json.bak-<ts>` 在 `/var/lib/cpa-admission/`。
- Aliyun：v8.1.28 备份 `…113244Z-swap-to-v8.1.28`（回 v8.1.24 按 compose 镜像指回+`docker compose up -d --force-recreate`，凭据/配置未动，`AUTH_BYTES_UNCHANGED` 为证）。
- 代码面：本仓逐提交可 revert；补丁/README/pin 同提交纪律保持。
- 其他裁决留痕：**access key 不轮换**（用户指令 12-16；此前探针输出漏显一枚 agt_gw_ 族 key，未落仓未复用，风险面=本地 transcript）。
