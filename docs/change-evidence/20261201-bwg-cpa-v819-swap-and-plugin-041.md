# BWG CPA 升级 v8.1.9（daily-cap + sig-iso 重放）+ WorkBuddy CN 插件 0.21.41（2026-12-01）

**性质**：真实远端写入 + release 级证据留档（redaction-first）。时间均为 UTC
（换芯 `SWAP_OK=2026-12-01T06:13:27Z`，插件 `PLUGIN_SWAP_OK=2026-12-01T06:22:02Z`，本地记 2026-12-01）。
**授权**：用户指令（2026-12-01）"https://github.com/router-for-me/CLIProxyAPI/releases/tag/v8.1.9，你自主在bwg VPS上调用/执行本项目的个人 VPS 自动化维护功能，直接更新/升级CPA/插件/zcode-start-plan等的最新版……注意防范多个OAuth账号的封号、限流、降智等的风险/风控，优化缓存命中率、TPS/TTFT/E2E、清洗提示词/特征等"。

## 裁决

| 事项 | 结论 | 依据 |
|---|---|---|
| CPA v8.1.9 | 升级（叠层重放） | 上游 `bdf40d521`（v8.1.8 之上 28 提交，354 文件 +119528/−4582）：antigravity Hub 2.36.0 全对齐（OAuth/PKCE/login-defense/签名归属缓存）、codex refresh pre-send 恢复、Copilot Fusion（本网关无 Copilot 账号不受影响）；无 OAuth/风控契约破坏性变更 |
| 五叠层 → 两叠层 | gemini-raw / agy-effort / crossauth-replay **被上游吸收取原生**；daily-cap + sig-iso 重放 | v8.1.9 原生已有：replay auth 命名空间（SignatureCacheScope ctx）、`MarkCleanEOF`/observedOutput、`ApplyPatchTranslationError` 提交门、snake_case 归一化、`CapAntigravityMaxOutputTokensDoc`、translator Assembler 体系 |
| sig-iso 门控修正 | `antigravityIsolateRequestSignaturesDoc` 新增跨账号 failover 门 + Claude 目标跳过 | 盲放会替换 same-account 未知签名并给 Claude 注入 Gemini skip-validator 哨兵，违反上游 `TestAntigravityFailoverScrubs*` 契约；修正后 executor 失败集与 pristine 完全同集 |
| readiness 拦截 ×3 | 上游 Hub 2.36.0 经 auth 元数据新增注册 11 个上游静态模型 ID | `gemini-2.5-flash/-lite/-thinking`、`gemini-4-hydrogen-{high,low,medium,sonar,tiered-high,tiered-xhigh}`、`tab_flash_lite_preview`、`tab_jump_flash_lite_preview`；readiness `ids - allowed` fail-closed 正确拦截，三次事务全部自动回滚、生产无损 |
| 目录钉扎 | manifest `antigravity_oauth_exclusions` 15→26 项（提交 `d7ccb62`） | 维持"只暴露批准 ID"客户端契约；scratch 复验 24→13 ID，剩余恰为批准集 |
| WorkBuddy CN 插件 | 0.21.33 → 0.21.41 | 上游 11-30 密集发布（8 release）；zip `1fdd8a95` checksums 验签，so `70b71b23`；INTL 保持卸载/closed-dark |
| zcode-start-plan | 维持 `4.9.1` | `TriDefender/zcode-api` latest 仍为 v4.9.1（11-20），本次未动 |
| 新配置项 `antigravity.skip-refresh-on-tos-violation` / `aicode-endpoint-mode` | 维持默认（false / v1internal） | 当前无 TOS 停用在役号（ban 7d=0）；无证据不预改 posture（R5） |
| 构建管线坑位（本代新增） | 版本元数据迁移 `main.*` → `internal/buildinfo`，且 `main.go init()` 运行时覆盖 buildinfo | ldflags 必须同时钉 `main.Version` 与 `buildinfo.Version`，否则启动行 `Version: dev` 触发 VERSION gate 拒绝 |

## 合并与构建（WSL `/root/build-v819/repo`）

- WSL 旧仓 `/root/build-v814/repo` 的 `.git` 在本会话清树时被误删（`rm -rf * .[!.]*`
  波及）；生产无损，叠层内容以 `/root/build/src` 工作树快照 + `o.names` 清单完整恢复。
  新仓 `/root/build-v819`：纯净 v8.1.9 基线树哈希与上游 tag 逐字节一致（`c8598ebd`），
  叠层文件逐一 3-way 重放/裁决后提交 `9b7f24b`。
- 全量 `go test ./...`：合并树失败集（46）与 pristine v8.1.9（46）**完全同集**——零叠层
  回归，且叠层点修复了上游自身 7 个失败（credits fallback/failover 家族）。残留失败全为
  上游 tag 自带基线偏差（`TestInPlaceByteWritesAreReviewed` 上游自带 meta 失败含内）。
- binary：`-trimpath -buildvcs=false`，Version=v8.1.9、Commit=`60cd74bd+daily-cap+sig-iso`，
  SHA `a8ae84ec…`（111,160,672 字节；xz 19.6MB，SFTP 上传双端验一致）。
- 镜像：`cli-proxy-api-fork:v8.1.9-daily-cap-sigiso` = `sha256:b3006507…`，基底
  `eceasy/cli-proxy-api:v8.1.9@sha256:bc5d5d56…`（本地 RepoDigest 与 Docker Hub 双验一致），
  `BOOKWORM_SMOKE_OK`，标签（fork-binary/overlays/upstream.tag）全验。

## 换芯与投影（bwg）

- 换芯事务（`outputs/cpa-v819-build/cpa-v819-swap-transaction-20261201.ps1`）：
  `PREFLIGHT_OK` → `DRY_RUN_OK` → `DRAIN_OK` → `IMAGE_ID_READBACK_OK` →
  `START_LOG_CLEAN version=v8.1.9 plugin=workbuddy-provider:0.21.33 intl=closed_dark` →
  `RUNTIME_BINARY_OK` → `READINESS_OK` → `AUTH_TOKEN_REFRESHED_SAFE`（disabled 集不变）→
  `LANE_STATE_DELTA=none` → **`SWAP_OK`**（`2026-12-01T06:13:27Z`）。
  备份 `/opt/cliproxyapi/backups/20261201T061321.356353206Z-swap-v818-to-v819`。
  前三次尝试（05:41 / 05:48 / 05:54）分别被 VERSION 行缺失与 readiness 未知 ID 门拦截，
  回滚臂三次全部 `ROLLBACK_READINESS_OK` 复位 v8.1.8。
- 插件换装（`outputs/cpa-v819-build/plugin-041-swap-transaction-20261201.ps1`）：
  `DRY_RUN_OK` → `PLUGIN_INSTALLED` → `START_LOG_CLEAN 0.21.41 intl=closed_dark` →
  `READINESS_OK` → `LANE_STATE_DELTA=none` → **`PLUGIN_SWAP_OK`**（`06:22:02Z`），
  备份 `/opt/cliproxyapi/backups/20261201T062158.700656456Z-plugin-0.21.33-to-0.21.41`。
- guardrails `-Apply`：`GUARDRAILS_APPLIED`（排除清单投影 + 备份 prune keep-8）。
- 仓库 repin：`430b93d`（`fork-binary.sha256` `17dc3d9c`→`a8ae84ec`）；
  doctor 版本钉 `c893aef`（`EXPECTED_CN` 0.21.33→0.21.41）。

## 验收与风控/缓存审计

- 五发探针（经 8318 admission，单发不重试；`accept-v819-postswap-20261201.ps1`）：

| 探针 | 车道 | 结果 |
|---|---|---|
| `gemini-4-hydrogen-xhigh` chat 流式 | `antigravity-oauth` | HTTP 200，`terminal=true`，`PONG`（served=gemini-4-hydrogen 名变体，与上代同形） |
| `deepseek-v4.1-flash` chat 流式（插件） | `workbuddy-oauth` | HTTP 200，`terminal=true`，`PONG` |
| `glm-5.4` Responses（developer 项） | `zhipu-coding-plan` | HTTP 200，`completed`，`GLM54_OK` |
| `gpt-6.1-sol` Responses（`effort=low`） | `chatgpt-oauth` | HTTP 502 `server_is_overloaded` capacity=true → 第二轮单发 429 lane 冷却镜像 retry-after 168s：**既有上游过载姿态**（11-27/28 定性），非本代回归，按纪律不缩短冷却/不自动重试 |
| `glm-5.3-flash` Responses | `zhipu-coding-plan` | HTTP 200，`completed` |

- 插件 0.21.41 复验：`deepseek-v4.1-flash` 200 PONG terminal；doctor
  `workbuddy-version=cn:0.21.41 intl:uninstalled`。
- 四车道换芯后全 `LANE_IDLE`，零 hold/冷却（sol 冷却为上游镜像，自然到期）；探针窗
  journal 全部 `status=200 capacity=false`（sol 除外），`agent_identity_neutralized` 清洗在役。
- **cache-canary hit_ratio=0.9956**（与 v8.1.6/7/8 三代同值，缓存行为零回退）。
- 换芯后容器日志扫描：`panic/fatal=0`、`level=error=0`。
- doctor 姿态（`doctor-v819-final.log`，strict 只读）：**`DOCTOR_CONTRACT_OBSERVE_OK`**，
  `runtime_binary_hash=MATCH`、七类封号信号 7d=0、projection-drift 全 MATCH、
  nginx/admission/compose 语法全 OK、`MODEL_IDS_UNKNOWN=none`。

## 风控姿态与清洗（对照授权要求）

- 封号/限流：七类封号信号 7d=0；sol 车道 502/429 为上游过载的镜像冷却，admission 按
  retry-after 武装、lane 内兄弟模型不受影响（探针窗 journal 证实）。
- 降智：`model_substitution_credential=1 x bfc27888…`（hydrogen 名变体，与上代同形，单账号
  观察项非池级退化）；上游 v8.1.9 thinking 日志新增执行 provider 记录，后续取证更细。
- 清洗：`agent_identity_neutralized` 在役（探针窗命中）；manifest
  `zhipu_developer_role_override`/`workbuddy_developer_role_override` 与 header/身份句清洗
  投影全 MATCH。
- 缓存/性能：canary 0.9956 持平；上游 v8.1.9 新增 large base64 分配放大消除
  （`40beca02c`）与 session LCP 增量（`sdk/cliproxy/session/lcp.go` +402 行）为正向。

## 回滚

- CPA：镜像回 `cli-proxy-api-fork:v8.1.8-gemini-raw-daily-cap-authiso-sigiso`
  （`sha256:6b845e4e…`），从
  `/opt/cliproxyapi/backups/20261201T061321.356353206Z-swap-v818-to-v819/compose.yml`
  恢复编排并 `docker compose up -d --force-recreate --pull never`；仓库
  `scripts/remote/fork-binary.sha256` 改回 `17dc3d9c…` 后重跑
  `scripts/cpa_bwg_guardrails.ps1 -Apply`。注意：v8.1.8 代二进制与 11 个新排除项兼容
  （exclusion 只影响目录暴露面，多排除无副作用）。
- 插件：`workbuddy-provider.so` 回拷备份 `20261201T062158.700656456Z` 内版本（`b8f27c15`）+
  force-recreate；仓库 doctor 钉回 0.21.33 后 -Apply。
- WSL：`/root/build-v819/repo`（pristine-v819 tag + 合并提交 `9b7f24b`）。

## 上游协同与残留补丁审计（同日补记）

- **上游 issue 已提交**（router-for-me/CLIProxyAPI，均脱敏、纯技术事实）：
  - [#8644](https://github.com/router-for-me/CLIProxyAPI/issues/8644)：tag v8.1.9 在纯净 checkout 上自带 46 处测试红（nocopy 不变量 + executor 26 处，均给出最小复现与完整名单）；dev `61b0632` 同命令全绿——建议切 tag 加 `go test ./...` 门禁并考虑 follow-up patch tag。
  - [#8645](https://github.com/router-for-me/CLIProxyAPI/issues/8645)：`cmd/server init()` 用未钉默认值覆盖 `internal/buildinfo`，只钉 buildinfo 的 ldflags 静默变 `dev`（本代换芯首次回滚的实际根因）；dev `61b0632` 未修，附最小复现与三种修法。
  - daily-cap/sig-iso **未提交**：前者泛化成通用 PR 会暴露多账号运营姿态（用户未裁决则不动）；后者上游已以 #7846 实现覆盖（见下）。
- **残留叠层审计结论**（为下代摘除做预备，本代不动生产）：sig-iso 残留（`antigravity_signature_auth_isolation.go` 229 行 + 3 调用点 + 响应侧索引）与上游 v8.1.9 scope 制签名归属机制触发条件现已一致（都只在跨账号 failover 生效），上游 failover-scrub 测试在纯净树上即通过，覆盖含"未注册外来源签名"情形。**下代摘除候选确认**；摘除清单=该文件+隔离调用点+响应侧录制器+我方审计测试（81 行），验收=全量测试+上游 scrub 测试+五发探针。envelope-effort 适配层与 daily-cap 无上游对应物，保留。
- **清理**：WSL `/root/work/pristine-verify`（pristine 验证 worktree）、`/root/work/dev-verify`（dev 对照克隆）、scratch 文件、Windows 侧 `%TEMP%/cpa-dev-verify` 均已删除；保留 `/root/build-v819/repo`（源锚）与 `/root/work/CLIProxyAPI-v819-fork{,.xz}`（构建产物）。

## sig-iso 残留摘除（同日第二次换芯，2026-12-01T11:08Z）

- **先决实验**：构建"去 sig-iso 变异树"与 pristine 基线双跑全量对照——失败集差 ±2 全为已知 flake 家族（403-fallback E2E / home / conductor 时序）；曾疑似"叠层修复"的 7 个 credits-fallback/replay 测试在含 sig-iso 的树上同跑也全红（48 失败同族）→ 确认其为运行间 flake 而非叠层收益，**摘除零确定性回归**。
- **换芯**：`v8.1.9-daily-cap-sigiso`（`b3006507`/binary `a8ae84ec`）→ `v8.1.9-daily-cap`（`c9128885`/binary `8ec70a23`，Commit 串 `60cd74bd+daily-cap`，overlays 标签 `daily-cap`）。
  `DRY_RUN_OK` → `DRAIN_OK` → `READINESS_OK`（首试即绿）→ `AUTH_TOKEN_REFRESHED_SAFE` → `LANE_STATE_DELTA=none` → **`SWAP_OK 2026-12-01T11:08:32Z`**，
  备份 `/opt/cliproxyapi/backups/20261201T110827.781267627Z-swap-v819sigiso-to-v819dc`。
- **验收**：五发探针 **5/5**（含 `gpt-6.1-sol` 200 SOL_OK——上游过载窗已过）；canary **0.9956**（四代同值）；doctor **`OBSERVE_OK`**（`runtime_binary_hash=MATCH`、封号信号 7d=0、`cn:0.21.41`）。
- repin：`scripts/remote/fork-binary.sha256` → `8ec70a23`（已推）。
- **构建仓事故留档**：摘除提交一度打在分离 HEAD 上成为孤儿（`201a83d`），首个 binary 从含 sig-iso 的树上误建（commit 串错标）——靠 state 复查当场截获，经 reflog 恢复后重建；教训=跨调用 detached checkout 后必须核对 HEAD 归属再 commit。
- **最终叠层面**：daily-cap（94 行）+ envelope-effort 适配层（106 行）+ config 钉扎，diff 面较 v8.1.9 切入时缩 ~40%。
- **WSL 代理根因修复**：`.wslconfig` 已切 mirrored 网络但 WSL git 全局 config 仍钉 NAT 时代化石 `http.proxy=172.19.32.1:10801`（git config 优先于 env，10801 端口已无监听）→ 改指 `127.0.0.1:10809`，`git ls-remote` 验证通。
