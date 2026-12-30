# 2026-12-30 traework v1.0.10-hardened.1 升级：agent-v3 主通道修复 Trae 4011

**性质**：真实远端写入的脱敏留证。时间均为 UTC。用户指令（任务原文）："trae 插件
没有修复上游 4011 的问题吗？昨天说了，本地官方客户端是能正常的，只能 CPA 上插件
出问题。你可以参考社区反馈了解"——修正了 12-30 早间"上游限速既有条件、网关无动作
面"的误判（官方客户端同账号正常即证伪），并授权 pursuing 修复。

## 一、根因链（12-29 取证 + 12-30 用户修正）

- 插件 v1.0.9 族走**窄带通道** `/api/ide/v2/llm_raw_chat`（及更旧的
  `/api/agent/v3/llm_utils_chat`），Trae 风控对该通道返回 `200 + 4011
  ABNORMAL_ACCOUNT_LIMIT`；官方桌面端主对话走 **agent 主通道**（create_agent_task
  族，携带 X-Helios / X-Medusa 准入头）。同账号官方客户端正常 ⇒ 非账号限速，
  是插件通道形态问题。12-29 的版本头 A/B（raw_ide_version）已证伪，与通道问题无关。
- 12-30 的"上游限速既有条件"定性**作废**（误判原因：仅凭 4011 文案与跨凭据复现，
  未对照官方客户端通道差异；runbook/记忆均已更正）。

## 二、上游修复（luode0320/cpa-workbuddy-plugin）

- `traework-provider-v1.0.10`（2026-12-29T15:50Z，在本会话 12-29 收口之后约 9h）：
  `2bd36486` "[TraeWork agent-v3主通道] 改用 create_agent_task 修复 4011/U002"
  ——新增 `agent_v3.go` 主通道构造与 SSE 回译、`failure_class.go` U002 访问拒绝
  分类、流式分片工具参数合并；`rawchat.go` 降级为特殊形态兜底（无精确模型名时保留
  旧 llm_utils_chat 形态）。registry 指向 Release 资产（多平台 .so/.dll/.dylib）。
- 我方 12-29 提交的 [PR #7](https://github.com/luode0320/cpa-workbuddy-plugin/pull/7)
  （active ping / IDE 头可配置化 + 4011 复现报告）仍 open 未合——上游以自己的
  agent-v3 方案修复，PR 保留作对照。

## 三、构建 1.0.10-hardened.1（本地 WSL go1.26.10）

- 输入：上游 v1.0.10 LF 树（GitHub tag tarball，git init 基线提交）+ **既有两枚
  hardened 补丁原样套用、零手工移植**（`git apply --check` 通过，仅 hunk 偏移
  2/18 行）：session-affinity（6h 滑动粘性，与 `routing.session-affinity-ttl`
  同契约）+ ping 静音/版本头可配置化。
- gofmt 门=相对上游基线零新增（pristine v1.0.10 自带 8 个脏文件，均不在补丁触点
  集；补丁触点 6 文件全部 gofmt 干净）→ `GOFMT_OK baseline_only=true`。
- `go vet` OK；`go test -count=1 ./...` 单包 5.0s 全过（含新增滑动粘性/ping 开关
  测试）。
- 产物：`traework-provider.so` SHA-256
  `2615460bbc11382e1378159f32d2727f086a0aa4b60db5bd62aff9b9dab2ecc6`（8,785,024
  字节，LF），嵌入版本串 `1.0.10` + `1.0.10-hardened.1`。
- 构建脚本 `HG03-work/cpa-review-20261214/trae-v1010-hardened-build.sh`（幂等：
  先 reset/clean 基线树再套补丁；两处教训已入脚本注释：git apply 须在仓库根执行、
  补丁不幂等须先复位）。

## 四、部署（scripts/cpa_plugin_rollout.ps1 三段锁内）

- plan：traework-provider `a6b96c0c…`（现役，远端 sha256 复核一致）→
  `2615460b…`，version `1.0.10-hardened.1`。
- Stage 字节校验 → IsolatedCheck（生产镜像 `cli-proxy-api-fork:v8.1.41-…` 隔离
  容器 `--network none`：`REGISTRATIONS_MATCHED=1/1`、`version=1.0.10-hardened.1`、
  `FAULT_LINES=0`、`LEFTOVER_CONTAINERS=0`）→ Swap：维护锁+排空锁
  `ALL_LANES_IDLE` → 备份
  `/opt/cliproxyapi-cn/backups/20261230T145527.971648826Z-plugins-parameterized`
  → 原子替换 → 单容器重建 → `PLUGINS_PARAMETERIZED_DEPLOYED config_unchanged=1
  image_unchanged=1`。
- 启动注册行：`traework-provider version=1.0.10-hardened.1` +
  `workbuddy-provider version=1.2.2-hardened.1`。

## 五、受控实战验收

- **4/4 全过**（各一发零重试，200/stop/PONG）：`deepseek-v4.1-flash-trae` 1.88s
  （该模型自 12-29 01:02Z 以来首个 200）、`glm-5.3-flash-trae` 1.88s、
  `kimi-k3.2-flash-trae` 2.76s、`minimax-m3.1-flash-trae` 2.91s。
- ping 重启后复验：`deepseek-v4.1-flash-trae` 200/stop/PONG 1.64s。
- `-Observe`：`ALIYUN_CPA_OBSERVE=OK`、目录 9/9、`plugin_contract undeclared=[]`、
  `credential_ban_signals_7d=0`、**`trae_ratelimit_4011_lines_7d=0`**；
  `trae_session_health probe_failed:1` 见下节（自愈中）。

## 六、active ping 重新启用（12-29 停用裁决的合法收口）

- v1.0.10 的 `test_failed` 旗**唯一清除器**是定时活跃 ping 成功
  （`active_ping.go` set=定时测试失败且有积分 / clear=定时测试成功）；生产停用
  ping 会让 12-29 打上的滞留旗永久排除该凭据（车道容量 2/3）。
- 昨天停用的理由——ping 走旧窄带通道被 4011 拒（15×4011 放大风险暴露）——在
  v1.0.10 上消失：ping 改走 `buildTraeRequestSpec` → 精确模型名/解析后模型名进
  agent-v3 主通道，与业务同通道同形态。
- 处置：原 inode 翻 `active_ping_enabled: false → true`（备份
  `/opt/cliproxyapi-cn/backups/20261230T1500Z-trae-ping-re-enable/config.yaml`）
  → 容器重启（journal 近 3 分钟零 lane_admit 安全窗）→ 双插件注册行正常 →
  deepseek-trae 复验 200。滞留旗（`traework-2126930776959564`）由下一定时 ping
  周期自愈清除（≤4h），`probe_failed=1` 为预期中间态。

## 七、操作记录与注意事项

- **凭据面进入转录的一次失误**：核查 `test_failed` 时误用 `grep -h` 整行输出，
  把一枚 traework 凭据 JSON（含 token/refresh token/设备指纹）打进会话转录。
  值未入仓/未入档/未复述；该 token 族随插件例常刷新轮换（refresh 周期约 14 天，
  refresh token 长效至 2027-06）。后续凭据检查一律字段级提取（python json 读取
  布尔字段），不整行输出。
- 教训入构建脚本注释：git apply 须在仓库根执行（补丁路径 `traework/…` 相对根）；
  补丁不幂等，重跑前必须 reset/clean 基线树。

## 八、回滚

- 插件：维护锁+排空锁内自
  `/opt/cliproxyapi-cn/backups/20261230T145527.971648826Z-plugins-parameterized`
  恢复 `traework-provider.so`（`a6b96c0c…`）并重建容器。
- 配置：自 `/opt/cliproxyapi-cn/backups/20261230T1500Z-trae-ping-re-enable/config.yaml`
  原 inode 覆写回 `active_ping_enabled: false` 并重启。

## 九、遗留

- PR #7 未合（上游已另行修复）；留观即可，不催不撤。
- `probe_failed=1`（traework-2126930776959564）预期在 ≤4h 内由定时 ping 清除；
  下次 `-Observe` 应归零。若 24h 后仍为 1，按
  `docs/runbooks/cpa-ban-throttle-incident-response.md` 排查该凭据。
- 本地构建树 `/var/tmp/trae-v1010-src`（WSL）与 `HG03-work/cpa-review-20261214/out/`
  产物为溯源副本。
