# BWG + Aliyun CPA v8.1.29 双机换芯（2026-12-16，首次全程使用版本化移植/构建链）

**性质**：真实远端写入的证据留档（redaction-first）。时间均为 UTC。双机各自成事务、严格顺序执行，零并行写两台。

## 结果速览

| 主机 | 起点代 | 终点代 | 状态 |
|---|---|---|---|
| BWG | v8.1.28 fork（`d5d8c24f`/镜像 `c2879c2f`） | **v8.1.29**（binary `21a0ccf7`，镜像 `d51250f1`，base `sha256:7cda7d89…`） | SWAP_OK→pin 提交→Observe 全绿→单发探针 exit 0 |
| Aliyun | 同上 | **v8.1.29**（同镜像） | SWAP_OK（`plugin_pattern_matched=true`）→ Observe=OK（9/0/[]）→ 三发终验全绿 |

- 叠层补丁 `cpa-v8.1.29-daily-cap-overload-retry.patch`（sha `1497a3c7…`），叠层身份不变
  `daily-cap+overload-retry+hold-bound`。与 28 版唯一正文差异=两个交叠文件的 hunk 行号顺移
  （`internal/config/config_v8.go` 的 `buildV8Paths` 表 +1 条、`codex_executor_stream.go` import +1）。
- **插件不重建**：v8.1.29 插件 ABI 纯增量（schema 13→15，session binding advisor/outcome
  observer 均 opt-in；host 只拒「插件 schema > host」，`rpc_client.go:145`），WB
  `1.2.0-hardened.2`（`5594365b…`）与 Trae LF `1.0.6-hardened.1`（`8bf89183…`）原样在役，
  事务断言 `plugin_pattern_matched=true` 实证。
- 本代为 **`cpa_fork_port.ps1`/`cpa_fork_rebuild.ps1`（持久缓存）/gzip 上传/单发探针** 的
  首次实战：port 全程 7 分钟（含纯净树全量基线），构建 2m21s（冷构建约 5 分钟），上传
  gzip 线上 28.2MB（87.6MB 原始，省约 3 分钟）。

## 移植与门禁（本地，无远端写入）

- 外置仓 fetch 至 v8.1.29（`be4991ff`，2026-12-16 当日发布）。增量 110 文件 +14747/−451：
  codex Responses 可选 MP4 上传/服务端视频读（默认关，本部署不开）、
  `client.codex.extra-user-agents`（**入站**客户端 UA 识别，出站 cloak 不变）、插件 ABI
  v14/v15、home 心跳保活、GPT-6.2 native web search=元数据旗标（模型 id 零增删）、
  `/v8/management/config.yaml` 原始读 + v8 插件路由（同信任域，纯增量）。
- `cpa_fork_port.ps1 -FullPristineGate`（tag 发布 <24h 纪律）：
  `MERGE_CLEAN` → `REPRO_IDENTICAL` → vet 门抓到**上游自带**的
  `internal/pluginhost/host_test.go:1684` copylocks（纯净 v8.1.29 同报错）→ 首跑脚本按
  旧逻辑阻断，随即修复为**与测试门同款裁决纪律**（`PRISTINE_VET_CONTAINED` 随上游走，
  仅合并树独有才阻断；`5789a617`）→ 复跑：`PRISTINE_VET_CONTAINED` → 合并树全量仅
  `internal/home` rc=1 → 隔离串行复跑全绿（`FLAKY_ISOLATED_OK`，新 home 心跳测试的时序
  敏感族）→ 纯净树全量基线 `rc=0 fails=0` → `PATCH_WRITTEN`。`go test` 默认 vet 子集
  不含 copylocks，测试与构建不受影响。
- 本地构建 `-BuildSite local`（持久缓存 `~/.cache/vps-ssh-launcher/cpa-fork-go`，零模块
  下载）：binary `21a0ccf7…`，`OVERLAY_TESTS_OK`。

## BWG（2026-12-16 15:27–15:36Z）

- 换芯前发现 **BWG 投影落后于 12-16 目录事务**（`cpa_provider_routes.json`、
  `cpa-admission.json` MISMATCH + doctor 期望的 workbuddy 模型集含 `deepseek-v4.1-flash-1214`
  而在役配置没有 → `admission-health=FAIL`；healthz 实测 `status=ok`、chatgpt hold_reason=null，
  运行时无恙——12-16 目录事务只投影了 Aliyun 的同型落差点）。护栏 `-Apply` 刷新投影后
  Observe：`runtime_binary_hash=MATCH`、`admission-health=OK`、投影零漂移，仅余两处既有
  有意 hold（antigravity 锁道 + claude 墓碑）=文档基线。
- BuildImage dry-run：base `eceasy/cli-proxy-api:v8.1.29 @ sha256:7cda7d89…`（与 Hub API
  digest 核对）、`BOOKWORM_SMOKE_OK`、`OVERLAY_IDENTITY_OK` → `-Apply` `BUILD_OK` 镜像
  `sha256:d51250f1…`。
- SwapBwg 预演 `PREFLIGHT_OK`+`DRY_RUN_OK`（15:33:16Z）→ **`-Apply` 15:33:38–40Z
  `SWAP_OK`**：`BACKUP_READY /opt/cliproxyapi/backups/20261216T153336.345416282Z-swap-to-v8.1.29`、
  `DRAIN_OK`、`IMAGE_ID_READBACK_OK`、`START_LOG_CLEAN version=v8.1.29`、`RUNTIME_BINARY_OK
  21a0ccf7…`、`READINESS_OK`、`AUTH_BYTES_UNCHANGED`、`LANE_STATE_DELTA=none`。
- pin 提交（pin+补丁+patches README 同批）→ Observe `runtime_binary_hash=MATCH`、
  `admission-health=OK` → `ArchiveProvenance` `PROVENANCE_OK`（暂存已清）→
  **单发探针（`scripts/cpa_single_shot_probe.py` 首战）`gpt-6-luna` `200`/`stop`/1.4s，
  `waited_ms=2`，`echo="OK"`，exit 0**。live_accepted。
  （首发散探针 `--expect-body OK` 对裸 "OK" prompt 报 `body_match=false` 为模型措辞
  非网关缺陷；探针 prompt 改为要求精确回显后稳定 exit 0——探针用法沉淀：
  reasoning 模型验收用「Reply with exactly: OK」。）

## Aliyun（2026-12-16 15:35–15:40Z）

- 镜像经 `sync-image` 三段哈希验证送达（106.5MB，`IMAGE_SYNC_OK`）。
- SwapAliyun 预演 `PREFLIGHT_OK`+`DRY_RUN_OK`（15:37:55Z）→ **`-Apply` 15:38:08–13Z
  `SWAP_OK`**：备份 `/opt/cliproxyapi-cn/backups/20261216T153808.346162139Z-swap-to-v8.1.29`、
  `DRAIN_OK`、`IMAGE_ID_READBACK_OK`、`START_LOG_CLEAN version=v8.1.29
  plugin_pattern_matched=true`（WB `1.2.0-hardened.2` 注册行匹配）、`RUNTIME_BINARY_OK`、
  `READINESS_OK`、`AUTH_BYTES_UNCHANGED`、`LANE_STATE_DELTA=none`。
- Observe：**`ALIYUN_CPA_OBSERVE=OK`、`catalog_contract expected_count=9 undeclared=[]
  missing=[]`**（12-16 目录事务态完整承接）、`credential_placement foreign_enabled=none`。
- 三发终验（经 8318，一发不重试）：`deepseek-v4.1-flash`（workbuddy）**`200`/`stop`/755ms
  echo="OK"**；`deepseek-v4.1-flash-trae`（traework）**`200`/`stop`/3.5s echo="OK"**；
  墓碑名 `doubao-seed-2.2-turbo` **`404` fail-closed**——目录绊线在新核上实弹验证。
  live_accepted。

## 本仓变更

- `5789a617` fix(cpa)：port vet 门裁决纪律（纯净树对照，`PRISTINE_VET_CONTAINED`/
  `MERGED_UNIQUE_VET_FAILURES`）+ RFC runbook 补记 + 测试钉面。
- pin 批次：`scripts/remote/fork-binary.sha256` → `21a0ccf7…`、
  `scripts/patches/cpa-v8.1.29-daily-cap-overload-retry.patch`（`1497a3c7…`）、
  `scripts/patches/README.md` 当前补丁段改写（28 版降为溯源对照）。
- v8.1.29 无目录/lane/manifest 变更，无夹具同步面（`--sync` 零派生）。
- **本地 Full gates 判读**：静态腿（lint:ruff/lint:format/type:mypy）全绿；test-lane 在
  run_gates 上下文 2 次对同 3 个测试红
  （`test_cpa_guardrails_script zcode_sidecar_credential_age`、
  `test_reality_shortid_harden` 两条），同参数独立全量复跑
  `pytest -q -n auto --dist loadfile --max-worker-restart 3 tests/` **全绿
  2152 passed/32 skipped/984 subtests**，3 测试串行复跑亦全绿 → Git Bash 子进程族的
  环境/顺序敏感（非回归，与 ZCode 会话 DACL 族同判）。**权威绿=CI**。

## 回滚入口

- BWG：备份 `/opt/cliproxyapi/backups/20261216T153336.345416282Z-swap-to-v8.1.29`；
  镜像指回 `cli-proxy-api-fork:v8.1.28-daily-cap-overload-retry-hold-bound`
  （`sha256:c2879c2f…`）+ `docker compose up -d --force-recreate`，凭据/配置未动
  （`AUTH_BYTES_UNCHANGED` 为证）。
- Aliyun：备份 `/opt/cliproxyapi-cn/backups/20261216T153808.346162139Z-swap-to-v8.1.29`，同上。
- 代码面：pin 批次与 `5789a617` 逐提交可 revert。
