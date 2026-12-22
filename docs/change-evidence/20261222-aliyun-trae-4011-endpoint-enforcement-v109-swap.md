# 2026-12-22 Trae 车道 4011 端点执法定性 + traework v1.0.9-hardened.1 换装收口

**性质**：真实远端写入的证据留档（redaction-first）。时间均为 UTC+8 上下文内注明。两次远端写入（插件换装、护栏投影），零回滚。

## 背景与定性

- 12-21 换芯日挂账「trae 车道完成生成级验收未拿到」，当时归因"全号上游配额/日帽耗尽、等窗口复位"。**该归因已于本日证伪修正**（记忆 `cpa-v8134-swap-20261221` History 行留痕）。
- 用户 12-22 报告"trae 好像又全都掉号了"。只读探针（单会话合并，凭据零落上下文）定性：
  - 48h 日志 **0 条 401/invalid_grant/unauthorized**——三号（`1738…`/`3884…`/`2126…`）认证全部存活，**不是掉号**；
  - 全部失败为 **HTTP 200 + 流内 error 文案 "exceeded the rate limit"**（即上游 4011），最早 `2026-12-21 23:34:31`（active ping 三号同中），**跨午夜 19h+ 不复位**；
  - 实弹三发：`deepseek-v4.1-flash-trae` 500（1.2s 慢拒）、`glm-5.3-flash-trae` 60s 无响应、`mimo-v2.6-pro-trae` 500（50s 慢拒）；wb 对照 `hy4flash` 200 'pong' 1.0s；
  - admission `traework-risk.json` hold 已过期（车道开、打上去就撞墙）。
- 根因（上游锚点）：`luode0320/cpa-workbuddy-plugin` **traework v1.0.9**（`7320ef9e`，12-22 09:17）CHANGELOG——Trae 上游对旧对话端点 `/api/agent/v3/llm_utils_chat` 的**所有请求**返回 200+4011，换版本码/UA/设备号/function 均无效；修复=改走 `/api/ide/v2/llm_raw_chat` + 目录 `__dev` 模型名映射 + `config_source:1` + IDE 头组；`streamErrData` 兼容数字 code。
- 社区佐证：[traework2api-panel #34](https://github.com/misakano7545/traework2api-panel/issues/34)——12 月两波收紧（12-10 设备身份形状校验；12-21 23:5x 端点替换波，合法设备号池也中、部分池 ~4h 自愈=渐进 rollout）。**12-21 我方双号重登+新增试用号与执法窗口重叠纯属巧合**（leonsong09 未重登池同窗全灭为反证）。

## 授权

用户 2026-12-22 总授权：「按你的推荐/建议连续自动修复和优化，直至完成所有任务」。覆盖：上游 fetch、构建、换装、摘名投影、仓库工具修复与门禁收口。`kimi-k3.2-flash` 摘名按 minimax 先例（12-15 用户裁决的同型场景）以"恢复 8 名契约"为默认处置执行；**开名永远留给用户逐名裁决**。

## 事务一：traework-provider 1.0.9-hardened.1 构建 + 换装

- 基底：上游 tag `traework-provider-v1.0.9`（`7320ef9e1d6de99b08e6c3791f817d757832ea8e`，LF 树 `git archive` 导出，检出 `/var/tmp/trae-debug-20261221`）。
- 叠层：仅 layer-1 `traework-v1.0.6-hardened-session-affinity.patch`（sha `cdb0d07e…`，对 v1.0.9 树 `apply --check` 零冲突）。**layer-2 `traework-v1.0.8-hardened-keepalive-client-id.patch` 已退役**：其全部语义（`OAuthClientID` 持久化、browser ClientID 回退、假死 note 清理、测试文件 blob `f171a81` 逐字节同源）已随 PR #6（sciman-top 分支，12-22 07:45）进入 v1.0.9。
- 构建：`scripts/cpa_plugin_build.ps1`（**新增 `-ModuleSubdir traework`**，见事务三）；Go 1.26.10 WSL；产物 `HG03-work\cpa-plugins-20261222\traework-provider-1.0.9-hardened.1.so`，SHA-256 `2c2214e31cd47b82d0edbe260c314be1c60c67d762c4d9fb29066bae5dc927c4`（8,702,912 字节）。
- 门：`PLUGIN_VET_OK`；`go test -count=1 ./...` 4.79s 全绿；gofmt patched-files clean；race 门按"相对基线零新增"判例（纯 v1.0.9 树 vs 叠层树各跑全量 `-race`，归一化后候选失败集=基线既有 6 族子集：基线 8 个 DATA RACE/候选 7 个，`NEW_COUNT=0`；判例注意：包级 FAIL 行含耗时会污染朴素 comm 比较，须剥离时长）。
- 隔离检查：生产镜像 `cli-proxy-api-fork:v8.1.34-daily-cap-overload-retry-hold-bound`、`--network none`，注册 `version=1.0.9-hardened.1`，`FAULT_LINES=0`、`PLUGIN_ERROR_LINES=0`。
- 换装（`19:20:16Z`）：维护锁+排空锁内 `ALL_LANES_IDLE` → 备份 `/opt/cliproxyapi-cn/backups/20261222T112016.024712975Z-trae-v109-hardened1-4011fix` → 原子替换（`9799601e…`→`2c2214e3…`）→ 单容器重建；`PLUGINS_PARAMETERIZED_DEPLOYED config_unchanged=1 image_unchanged=1`。
- **验收（补掉 12-21 挂账）**：三 `-trae` 模型受控单发（每模型一发、5s 间隔、零重试）`200 'pong' finish=stop`，TTFB 1.06/1.26/2.37s —— **`TRAE_ACCEPTANCE=3/3`**；wb 对照 `hy4flash` 200；验收窗零 traework 错误行。

## 事务二：`kimi-k3.2-flash` 两侧摘名 + 护栏投影

- 换装后 `-Observe`：`models_count=9`、`catalog_contract undeclared=['kimi-k3.2-flash']`（12-12 目录绊线预期触发）。归属判定：管理密钥面缺失（aliyun 无 `/root/.cpa-management-key`）+ 动态发现不落日志 → 归属无法廉价区分；两侧 provider 均有 kimi 家族墓碑史 → **wb+trae 两侧同加墓碑**（必一必要一惰性；准入本就 404 fail-closed，零可用性影响）。
- 仓库侧：`cpa_provider_routes.json` `plugin_exclusions.{workbuddy,traework}-provider` 各追加 `kimi-k3.2-flash`（19→20 / 22→23）；`cpa_catalog_check.py --sync` → `CATALOG_SYNC=OK (0 files updated)`、`CATALOG_CHECK=PASS`。
- 提交 `f6fa4c09`（含事务三）→ 护栏 `-Apply`（`19:26:17Z`）：备份 `/root/cpa-aliyun-guardrails-backup-20261222T112617.785769237Z`；5 项投影 `PROJECTION_HASH_VERIFIED`；CPA 容器重建。
- 终验（只读+单发）：注册行 `1.0.9-hardened.1`（换装件未受投影重建影响）、`models_count=8` 且 `kimi_present=False`、trae 单发 `200 'pong' 1.10s`、容器 `restarts=0 oom=false`；`-Observe` 全绿 **`ALIYUN_CPA_OBSERVE=OK`**、`catalog_contract undeclared=[] missing=[]`。

## 事务三：仓库工具修复与监控增强（提交 `f6fa4c09`）

- `scripts/cpa_plugin_build.ps1` 新增 `-ModuleSubdir`：luode0320 多插件仓每插件自带 `go.mod`（`traework/` 子目录），go vet/test/build 须在模块根跑，archive/补丁/gofmt 门仍在树根——12-21 的 trae/wb 构建为手工 WSL 构建，本脚本的 go 步骤在此之前从未在真实仓布局上跑通（`tests/test_cpa_plugin_build.py` 为载荷结构断言，未暴露）。本次首跑暴露并修复；测试补 5 条断言。
- `scripts/cpa_aliyun_guardrails.ps1 -Observe` 新增 trae 车道日志健康块：`trae_ratelimit_4011_lines_7d` + `TRAE_LANE_4011_RATE_LIMITED`（零上游请求，复用 `cpa_ban_evidence_168h`；分类标注 `endpoint-enforcement fix=traework-plugin>=v1.0.9`；同 ban 信号语义，不 fail observe）。本次 19h 无感知的直接教训。`tests/test_cpa_guardrails_script.py` 79 passed + 124 subtests。
- 12-21 归因修正：见记忆与上文背景节。

## 访问通道记录（本机运维面）

- 12-22 晨 ECS SG 收紧（`dd2fccb0` 台账）后 SSH(22) 仅四来源；Office 出口漂移出池 + Office DPI 对出站 SSH:22 注入 → 本机直连 aliyun SSH 不可用，xray socks5 直连无效（CN 目标 IP 被 xray 按地理直连路由回 Office 出口）。
- 本次通道：launcher profile 级 `jump` 字段——`target.json` `aliyun.jump="bwg"`（paramiko direct-tcpip 跳板，launcher 原生支持 `connection.py`），备份 `target.json.bak-20261222-trae-task`；**任务收口已还原摘除该字段**。后续如需长期方案：为 aliyun profile 常驻 `jump: bwg` 或把 Office 出口池纳入 SG（结构选项留用户裁决）。
- `cpa_status.py --profile aliyun` 现可经 jump 通道运行（本次未用，四源视图与探针脚本覆盖同面）。

## 回滚

- 事务一：维护锁与排空锁内自 `/opt/cliproxyapi-cn/backups/20261222T112016.024712975Z-trae-v109-hardened1-4011fix` 恢复 `traework-provider.so`（sha `9799601e…`，=1.0.8-hardened.2）并重建容器；本地产物与构建日志在 `HG03-work\cpa-plugins-20261222\`。
- 事务二：`kimi-k3.2-flash` 墓碑移除须走同一条用户裁决流程（铁律：条目不自动删除）；护栏投影备份 `/root/cpa-aliyun-guardrails-backup-20261222T112617.785769237Z`。
- 仓库：`git revert f6fa4c09` 撤工具/监控/墓碑；v1.0.9 产物退役与 layer-2 补丁退役的回退=按 patches/README 配方以 v1.0.8+双补丁重建。

## 遗留与边界

- `kimi-k3.2-flash` 开名与否留用户裁决（当前 404 fail-closed，无可用性影响）。
- 上游执法若再变（raw_chat 端点被替换等）：同一绊线（`-Observe` 目录段 + trae 日志健康块 + active ping WARN）将暴露；修复路径=跟进上游 tag 重建，叠层已减薄至单层。
- 12-21 遗留的「Office 直连 aliyun SSH」结构性问题未动（SG 池/RAM 子账号方案均为用户控制台侧裁决项）。
