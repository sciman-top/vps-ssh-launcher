# Aliyun 插件事务：会话粘性叠层 WB `1.2.0-hardened.2` + Trae `1.0.6-hardened.1`（2026-12-14）

**性质**：真实远端写入的证据留档（redaction-first）。时间均为 UTC。单次远端写入，零回滚。

背景：多账号风控复审（[多账号手册](../runbooks/cpa-model-account-multi-channel.md)）发现两个 CN
插件在 `scheduler_mode: session` 下的粘性窗口自首次分配起固定 1h、命中不续期，而网关核心的
`routing.session-affinity-ttl: 6h` 是滑动窗口。上游 WorkBuddy 至 v1.2.2、Trae 至 v1.0.8 均未修，
也没有配置开关。WorkBuddy CN 已有 4 个账号；用户 `15:47Z` 把 Trae 加到 2 个（`15:50Z` 只读确认
两枚均 enabled），两条插件车道都成了多账号池。

**授权**：用户说明“ChatGPT 账号只有一个，不能增加”，新增 Trae 账号后询问 hardened.2 是否部署；
代理给出推荐与三步计划（暂存 → 生产镜像内隔离检查 → 预演 / `-Apply`，部署后同批次更新仓内补丁
与文档），用户回复“确认授权”。**未授权也未执行**：模型目录变更、Antigravity 解锁、BWG 侧任何写入。

## 裁决

| 事项 | 结论 | 依据 |
|---|---|---|
| WorkBuddy `1.2.0-hardened.2` | 部署 | 粘性改为自会话最近一次 pick 起算的 6h 滑动，命中续期；与核心同一契约。gofmt 相对基线零新增、`go vet`、`go test -race -count=1 ./...` 通过（166.9s） |
| Trae `1.0.6-hardened.1` | 与 WorkBuddy 同一窗口部署 | Trae 已是 2 账号，问题在两边都已成立；基底选现役上游 v1.0.6（单变量：只改粘性，不混入 v1.0.7 / v1.0.8 的内置续期改动）。一次重建换两件，只付一次在途流中断与启动期上游调用的代价 |
| `minimax-m4-highspeed` | 不动，报请用户裁决 | 模型退役 / 开名仅由用户主动提出；准入已对它 404（fail-closed），无可用性或安全缺口 |
| Trae 件改用 LF 构建 | 推迟到下一次因别的事由的重建 | 现役件与 LF 构建机器码相同，只差构建元数据；单独重建一次不值 |

## 构建与门禁（本地 WSL Ubuntu-24.04、Go 1.26.10，授权前完成）

- **WorkBuddy**：`wb-src` = hardened.1 构建输入 + 3 个文件改动（`session_auth.go`、
  `session_auth_test.go` 加 2 条测试、`scheduler.go` 注释）。gofmt 脏文件 13 个=上游基线、零新增；
  `go vet ./...` 通过；`go test -race -timeout 6m -count=1 ./...` 通过（166.9s）。
  `CGO_ENABLED=1 go build -trimpath -buildmode=c-shared -ldflags "-s -w -X main.version=1.2.0-hardened.2"`
  → sha256 `5594365b1616bc62e457cdae3b9d0284dadce53789d6ee2c3996f804dd8cd6f6`，8554368 字节。
- **Trae**：两条新测试在纯净 v1.0.6 上失败（`NEGATIVE_CONTROL_RC=1`，阴性对照成立）。gofmt 脏文件
  19 个=上游基线、零新增；`go vet ./...` 通过；不带竞态全量通过（基线亦通过）。带竞态：基线与候选
  都是 6 个失败，失败集逐项相同；按文件行号归并后的竞态点都是同 4 处（`host_bridge.go:151` 对
  `watchdog.go`、`host_bridge.go:872`、两个超时测试的 Cleanup），候选零新增；告警条数基线 8、
  候选 7，属时序浮动。会话路由测试单独带竞态通过。
  `-ldflags "-s -w -X main.version=1.0.6-hardened.1"` → sha256
  `25239f84755562170896e4f89ff2882487e1881c1e7f1368bdc7e63af84f31f9`，8683840 字节。

## 溯源（部署后 `2026-12-15 01:05Z–01:15Z` 本地核对）

- **WorkBuddy**：临时 git 仓取纯净 `workbuddy-provider-v1.2.0`，应用已入库的
  `workbuddy-v1.2.0-hardened-session-generation.patch` 后的树与 `1.2.0-hardened.1` 构建输入逐文件相同；
  再应用本次新增的 `workbuddy-v1.2.0-hardened-session-affinity.patch`（sha
  `ae8ccd4986bf481aa0c5cc7e4bc8f78a1c20ae41b8a8438d1cca586f28353f86`）后的树与 `wb-src` 逐文件相同；
  全新克隆里依次应用两层补丁后用同一配方重建，sha `5594365b…`，**与部署件逐字节一致**。
- **Trae**：候选树去掉 CR 后与纯净 `traework-provider-v1.0.6` 只差 `session_auth.go` 与
  `session_auth_test.go` 两个文件、无多余文件；新增 `traework-v1.0.6-hardened-session-affinity.patch`
  （sha `cdb0d07e50aeb2083d384504dc0a686f7816aa295d7bb55cc469b462422ce430`）对纯净树零冲突。
  **部署件的字节身份依赖行尾**：候选源码树是 Windows CRLF 检出，CRLF 树两次构建均得 `25239f84…`；
  对纯净树应用补丁后按 LF 构建两次均得
  `8bf89183172aeacbde27d027839f0673b161a2d6297e9e9baa17db880b9099dd`（8682432 字节）。
  段级比对（去掉 `.note.go.buildid`）：LF 源码 + CRLF `panel.html` 的交叉构建与部署件在 `.text`、
  `.rodata`、`.data*`、`.noptrdata`、`.go.buildinfo`、`.go.module`、重定位表上逐字节相同，差异只在
  cgo 生成符号名的源码哈希（`_cgoexp_90805da3a105_…` 对 `_cgoexp_a8971b8dfda0_…`）、GNU build-id
  及其引起的符号表差异；LF 件另少 1412 个内嵌 `panel.html` 的 CR。结论：现役件在语义上就是这份
  补丁，换上 `8bf89183…` 后才与补丁逐字节对应。

## 事务

| 步骤 | 时间（UTC） | 结果 |
|---|---|---|
| 暂存 | `16:56:09Z` | `outputs/plugins-session-affinity-stage-20261214.ps1`：两件流式上传到 `/root/cpa-plugins-20261214/`，远端 sha256 核对后落位。`STAGE_EXIT=0` |
| 隔离检查 | `16:56:26Z` | `outputs/plugins-isolated-check-20261214.sh`：生产镜像、`--network none`、空凭据、只读挂载的临时容器。两条注册行 `version=1.0.6-hardened.1` / `version=1.2.0-hardened.2`；`FAULT_LINES=0`、`PLUGIN_ERROR_LINES=0`。`ISOLATED_EXIT=1`，见下 |
| 预演 | `16:57:04Z` | `ALL_LANES_IDLE`；`PLUGIN_SWAP_PREVIEW workbuddy=6e238fb4…->5594365b… traework=8da029b2…->25239f84…`；`DRY_RUN_OK`；`PREVIEW_EXIT=0` |
| `-Apply` | `16:57:19Z`–`16:57:23Z` | 维护锁 + admission 排空锁内再次确认空闲；备份 `/opt/cliproxyapi-cn/backups/20261214T165719.249049825Z-plugins-session-affinity`（旧件 WB `6e238fb4…`、Trae `8da029b2…`，sha 复核通过）；原子替换两件后 `docker compose up -d --force-recreate --pull never`；就绪后两条注册行匹配、零故障行、镜像与配置哈希未变。`PLUGINS_SESSION_AFFINITY_DEPLOYED … config_unchanged=1 image_unchanged=1`；`APPLY_EXIT=0` |

`ISOLATED_EXIT=1` 的说明：所有判定行均为 OK，退出码 1 来自脚本末尾一段在 `pipefail` 下零匹配的
`grep | head`，发生在临时容器已删除之后；遗留的 `/var/tmp/plugins-isolated-aliyun-20261214` 目录经
只读核对后清除（`LEFTOVER_CONTAINERS=0`）。生产容器在预演通过前未被触碰。

## 验收

| 时间（UTC） | 检查 | 结果 |
|---|---|---|
| `16:57:49Z` | 稳定性复查 | 容器 running，`16:57:20Z` 启动，`restarts=0`、`oom=false`；在役两件 sha = 新值；两条注册行匹配；`FAULT_LINES=0`；WorkBuddy 4 个账号动态模型发现成功；6 条车道无 hold、无冷却 |
| `16:58Z`–`17:01Z` | 模型目录 | `/v1/models` 经准入返回 9 个（原 8 个）；`minimax-m4-highspeed` 的 `owned_by=traework-provider`。容器日志与 journald 无该名字的行，准入无针对它的请求 |
| `17:02:44Z` | 受控单发（n=1、零重试、经 `127.0.0.1:8318`） | WB `deepseek-v4.1-flash`：`http=200 dt=2.27s finish=stop content=PONG prompt=10 completion=2`，准入 `waited_ms=56 status=200 successful=true protocol_result=completed`；Trae `deepseek-v4.1-flash-trae`：`http=200 dt=1.54s finish=stop content=PONG prompt=36 completion=11`，准入 `waited_ms=7 status=200 protocol_result=completed`。响应形状与 12-13 的验收一致 |
| `17:02Z` | 探针后状态 | `restarts=0`、`FAULT_LINES=0`、`healthz_status=ok`、6 车道 `inflight=0`、无 hold、无冷却 |
| `17:03:01Z` | `-Observe` | `ALIYUN_CPA_OBSERVE=DRIFT`（退出码 1），**唯一漂移项** `catalog_contract expected_count=8 undeclared=['minimax-m4-highspeed'] missing=[]`。其余全部正常：5 项投影 `MATCH`、`config_hardening=OK`、`plugin_contract undeclared_enabled=[]`、`credential_placement foreign_enabled=none`、保活扫描 4 个账号全部 fresh、`needs_relogin=0`、封号信号 0 |

## 未声明模型 `minimax-m4-highspeed`

- 来源：用户 `15:47Z` 新增的第 2 个 Trae 账号，经 Trae 插件的动态模型发现发布；插件发现代码本次
  未改（与上游 v1.0.6 相同）。`15:09Z` 的 Observe 还是 8 个模型，账号加入后变成 9 个；它是只属于
  新账号的清单还是 Trae 上游对所有账号新增，没有区分。
- 现状：准入对未声明模型返回 404（12-12 起的运行期拒绝），`-Observe` 的目录绊线报 `DRIFT`。
  无可用性或安全缺口，但每次 Observe 都会带这一项，会掩盖之后的其它漂移。
- 待用户裁决：摘名 = manifest `plugin_exclusions.traework-provider` 追加后经护栏 `-Apply` 投影（会
  重建容器）；开名 = `plugin_routes.traework-provider.models` 加准入车道与派生面，走
  [目录变更清单](../runbooks/cpa-catalog-change-checklist.md)。代理未做任何目录改动。

## 回滚

在维护锁与排空锁内从上述备份原子恢复 `/opt/cliproxyapi-cn/plugins/` 下的两件
（WB sha `6e238fb4a6979990ae23ef0ec4799cacc928f40c629a31b6c9188d329f7bd65d`、
Trae sha `8da029b22849b8a64701eea8d630e31d17cbeb836d6ad71b9ed9f228a193cfd0`），执行
`docker compose -f /opt/cliproxyapi-cn/compose.yml up -d --force-recreate --pull never`，核对注册版本
`1.2.0-hardened.1` / `1.0.6` 与就绪；同批把 `scripts/cpa_fork_rollout.ps1` 的 `-ExpectedPluginPattern`
默认值与 `tests/test_cpa_fork_rollout.py` 的标记改回 `1.2.0-hardened.1`。只回退插件，不动认证目录与配置。

## 未验证项与边界

- 滑动续期在真实长会话（同一会话持续超过 1 小时）上的效果没有实测：自然流量很薄，插件也不打
  粘性命中的日志行。上线后的缓存命中率变化短期内无法度量。
- 容器重建会掐断在途流；重建后 WorkBuddy 插件对每个账号各发一次动态模型发现与 active ping
  （12-13 实录，本次 4 个账号），Trae 插件同样有启动期动态模型发现。
- 本地日志、构建与门脚本在仓外 `HG03-work\cpa-review-20261214\`（`out\deploy-*.log`、
  `export-patches.log`、`trae-provenance*.log`）。
