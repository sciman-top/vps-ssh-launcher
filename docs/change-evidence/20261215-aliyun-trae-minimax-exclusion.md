# Aliyun Trae LF 件换装 + `minimax-m4-highspeed` 摘名（2026-12-15）

**性质**：真实远端写入的证据留档（redaction-first）。时间均为 UTC。两次远端写入，零回滚。

## 裁决与授权

用户 2026-12-15（AskUserQuestion，两项独立裁决）：

1. **Trae LF 件现在单独换装**：把现役 `1.0.6-hardened.1`（`25239f84…`，Windows CRLF 检出的
   源码树构建）换成同一源码、同一版本串的 LF 构建（`8bf89183…`），使现役件与仓内补丁
   `traework-v1.0.6-hardened-session-affinity.patch` 逐字节对应。
2. **`minimax-m4-highspeed` 摘名**：把该名字追加进 manifest `plugin_exclusions.traework-provider`
   墓碑并经护栏 `-Apply` 投影到主机 `oauth.excluded-models.traework-provider`，恢复
   `-Observe = OK`。目录铁律满足：名字由用户主动提出摘除；未声明期间准入一直 404（fail-closed），
   无可用性或安全缺口。

## 事务一：Trae LF 件换装

脚本：`outputs/trae-lf-swap-stage-20261215.ps1` → `outputs/trae-lf-isolated-check-20261215.sh` →
`outputs/trae-lf-swap-deploy-20261215.ps1`（默认预演，`-Apply` 写入）。事务体在维护锁与 admission
排空锁内执行；前置条件=候选件、旧件（`25239f84…`）、WB 件（`5594365b…`）哈希与容器内在役字节数
（8683840，CRLF 构件的判别量）全部核对通过、各车道空闲；失败自动恢复旧件并重建。

| 步骤 | 时间（UTC） | 结果 |
|---|---|---|
| 只读预检 | `17:31:24Z` | `plugins` 目录是 bind mount，容器内 sha=宿主 sha=`25239f84…`；车道全空闲；暂存目录不存在 |
| 暂存 | `17:31Z` | LF 件（8682432 字节）上传到 `/root/cpa-trae-lf-20261215/`，远端 sha256 核对后落位。`STAGE_EXIT=0` |
| 隔离检查 | `17:32:05Z` | 生产镜像、`--network none`、空凭据、只读挂载的临时容器，加载「生产 WB 件 + LF Trae 件」组合：两插件均按预期版本注册，`FAULT_LINES=0`、`PLUGIN_ERROR_LINES=0`、`LEFTOVER_CONTAINERS=0`；`ISOLATED_EXIT=0` |
| 预演 | `17:32:2xZ` | 四项前置条件核对通过、`ALL_LANES_IDLE`、`DRY_RUN_OK` |
| `-Apply` | `17:32:30Z`–`17:32:31Z` | 备份 `/opt/cliproxyapi-cn/backups/20261214T173230.544777134Z-trae-lf-hardened1`；原子替换后 `docker compose up -d --force-recreate --pull never`；就绪后两条注册行（WB `1.2.0-hardened.2`、Trae `1.0.6-hardened.1`）匹配、零故障行、镜像与配置哈希未变；容器内字节=宿主字节=新 sha；`TRAE_LF_DEPLOYED … config_unchanged=1 image_unchanged=1 workbuddy_unchanged=1`，`APPLY_EXIT=0` |

验收（`17:32:51Z`）：经 admission 的受控单发（n=1、零重试）`deepseek-v4.1-flash-trae`
`200`，准入 `waited_ms=61 status=200 successful=true protocol_result=completed upstream_header_ms=1012`；
容器 `restarts=0`、`FAULT_LINES=0`、6 车道无 hold、无冷却。收尾复查（`17:33:20Z`）：宿主与容器内
sha 均为 `8bf89183…`（Trae）与 `5594365b…`（WB，未动）；WB/Trae 启动期动态模型发现与 active ping
正常；暂存目录已清除；两份回滚备份在位（本事务 + 12-14 粘性事务）。

## 事务二：`minimax-m4-highspeed` 摘名

背景：2026-12-14 用户把 Trae 加到第 2 个账号后，插件动态模型发现多发布了这个未声明模型，
`-Observe` 自此报 `catalog_contract undeclared=['minimax-m4-highspeed']`（12-12 目录绊线的预期
行为）；准入对未声明模型一直 404。来源与时间定性（`minimax-look.sh`、模型归属只读核查）：归属
`traework-provider`，与插件换件无关（发现代码未改），发现于账号加入与 16:57Z 容器重建之间的窗口；
是否只属于新账号未区分（插件目录是聚合发现）。

仓库侧（按 [目录变更清单](../runbooks/cpa-catalog-change-checklist.md)）：

- manifest `scripts/remote/cpa_provider_routes.json`：`plugin_exclusions.traework-provider` 追加
  `minimax-m4-highspeed`（条目只追加不删除），note 记 2026-12-15 用户指令。
- `cpa_catalog_check.py --sync`：`CATALOG_SYNC=OK (0 files updated)`、`CATALOG_CHECK=PASS`——派生面
  （admission lane 名单、overrides、guardrail 内嵌表、测试预言机）零改动，摘名不触 lane 目录。
- full gates 与提交（见下方执行顺序段）。

远端投影（`scripts/cpa_aliyun_guardrails.ps1`，顺序 commit → apply → doctor）：

- apply 的 `plugin_exclusions` 合并块（`cpa-guardrail-apply.sh:2202+`）对主机
  `oauth.excluded-models.traework-provider` 只追加 manifest 新条目、不删除主机既有行；
  apply 会重启 CPA 容器与 cpa-admission 服务（清单铁律注明）。
- 预演：不带 `-Apply` 跑一遍只读 Observe（`17:39:27Z`），记录投影前基线：
  `cpa_provider_routes.json MISMATCH got=7fcff254… want=605b35ee…`（本地已改、远端未投影的预期差异）
  与 `catalog_contract undeclared=['minimax-m4-highspeed']`，其余全 MATCH/OK。
- `-Apply`（`17:40:05Z`，`APPLY_EXIT=0`）：备份
  `BACKUP_DIR=/root/cpa-aliyun-guardrails-backup-20261214T174005.470667088Z`；5 项投影
  `PROJECTION_HASH_VERIFIED`（`cpa_provider_routes.json` sha 落为 `605b35eee2c1…`）；
  `CN_CONFIG_HARDENING_APPLIED` → caddy reload、fail2ban 就绪；CPA 容器与 cpa-admission 服务按
  事务需要重建（容器 `17:40:07Z` 启动）；保活扫描 4 账号全 fresh；`ALIYUN_GUARDRAILS_APPLIED`。
- 终验（`17:40:53Z`，只读）：`-Observe` → 5 项 drift 全 `MATCH`、`models_count=8`、
  `catalog_contract expected_count=8 undeclared=[] missing=[]`、`ALIYUN_CPA_OBSERVE=OK`
  （退出码 0，12-14 以来首次恢复）；主机 `oauth.excluded-models.traework-provider` 20 项、含
  `minimax-m4-highspeed`（只追加，既有行未动）；容器 `restarts=0`、`FAULT_LINES=0`、
  6 车道无 hold、无冷却；`/v1/models` 已不含该名（`has_minimax=False`），容器日志零 minimax 行。
- doctor 终验（清单第 5 步）= `platform_na`：CN 主机没有 BWG 式的 doctor 脚本（`find /opt/cliproxyapi-cn
  /usr/local/bin -name '*doctor*'` 无结果）；`-Observe` 的 config-hardening / catalog / projection
  各段覆盖同一门面，替代验证即上两项。
- 定向单发实测（清单第 6 步，`17:53:02Z`，n=1、零重试、经 `127.0.0.1:8318`）：WB
  `deepseek-v4.1-flash` 与 Trae `deepseek-v4.1-flash-trae` 各一发，admission 均
  `status=200 successful=true protocol_result=completed`（waited 4ms / 3ms）；Trae 探针
  `http=200 dt=0.92s finish=stop content=PONG echo_model=deepseek-v4.1-flash`（回显模型名正确）。
  重建后容器 `restarts=0`、两插件注册行 `1.2.0-hardened.2` / `1.0.6-hardened.1`、启动期动态发现与
  active ping 正常、`MODEL_IDS_UNKNOWN` 零行、6 车道无 hold/冷却。**摘名事务 LIVE_ACCEPTED。**
- BWG：不涉及。traework 插件与该排除表只在 Aliyun（CN 车道），BWG 的 guardrails 不含
  traework-provider 通道。
- CI：提交 `4eb59a4c` 首跑 `Tests (windows-latest, Python 3.11)` 红——
  `test_temp_cleanup_guard.py::test_blocked_cleanup_returns_and_leaks_instead_of_hanging`
  计时敏感断言（泄漏目录的 `exists()` 竞态）；该测试文件本次未触碰、本地连跑 3 次全过，
  `gh run rerun --failed` 后同作业转绿，定性为共享 runner 偶发，与既有「ZCode/CI 环境性失败
  勿当回归」口径一致。终态 CI 5/5 success、Documentation checks success。

## 回滚

- 事务一：维护锁与排空锁内从 `/opt/cliproxyapi-cn/backups/20261214T173230.544777134Z-trae-lf-hardened1`
  恢复 `traework-provider.so`（sha `25239f84…`）并重建容器。
- 事务二：从 manifest `plugin_exclusions.traework-provider` 移除该条目需走同一条用户裁决流程
  （铁律：条目不自动删除）；主机侧排除行的清除同 2026-11-28 / 2026-12-04 的"reviewed config
  surgery"事务模板。投影前的备份由 guardrails apply 自带。
- 本地构建、门与事务日志在仓外 `HG03-work\cpa-review-20261214\out\`（`deploy-lf-*.log` 等）。
