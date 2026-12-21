# Aliyun WorkBuddy `1.2.0-hardened.3` 死号静默上线与 BWG 旧保活 Cron 清理（2026-12-21）

**性质**：真实远端写入的脱敏留证。时间均为 UTC（括号注明北京时间）。单次授权连续执行，零回滚。

## 背景

- 2026-12-18 与 2026-12-19 17:26–18:26（UTC+8）Aliyun 上 4 枚 WorkBuddy CN 会话分两批全部被服务端提前吊销（`12153: Offline user session not found`），各自距 12-08 重登约 10–11 天。
- 只读彻查本机（Cockpit Tools SQLite 与 WorkBuddy 客户端）及 BWG（`/opt/cliproxyapi/auth/` 与近 7 天容器日志），确认零第二持有方、零旧 RT 重放。
- 排查同时发现两处可优化点：
  1. BWG 已禁用 `workbuddy-provider` 且无现役 CN 凭据，但 `/etc/cron.d/vps-launcher-workbuddy-keepalive` 仍在每天空跑；
  2. Aliyun 上已标 `session_dead` 的 WorkBuddy 账号仍会被每小时 `credits sweep`、每 4 小时 `active ping` / `checkin` 与动态模型发现持续打上游 401。

## 变更清单

### 1. BWG 旧保活 Cron 卸载能力与实机清理

- **本地改动**：`scripts/cpa_workbuddy_keepalive_cron.ps1` 新增 `-Remove` 开关（与 `-Apply` 互斥；持共享维护锁 `/run/vps-ssh-launcher-maintenance.lock` 先备份再原子删除 cron、logrotate 与 helper 脚本，保留历史日志），`tests/test_cpa_workbuddy_keepalive.py` 新增回归测试（24 passed, 7 subtests passed）。
- **实机执行**（BWG，`10:38:25Z`）：
  - 备份：`/root/cpa-workbuddy-keepalive-remove-backup-20261221T103825.377713713Z`
  - 结果：`WORKBUDDY_KEEPALIVE_CRON_REMOVED`
  - 复验：`script=MISSING`、`cron=MISSING`、`logrotate=MISSING`、`mgmt_key=PRESENT mode=600`。
- **回滚**：从上述备份目录还原 `keepalive-script`、`cron-file`、`logrotate-file`，或执行 `scripts/cpa_workbuddy_keepalive_cron.ps1 -Profile bwg -Apply`。

### 2. Aliyun WorkBuddy 插件 `1.2.0-hardened.3`（死号静默）

- **补丁**：新增第 3 层叠层补丁 `scripts/patches/workbuddy-v1.2.0-hardened-dead-session-quiet.patch`（SHA-256 `08490b3a8f52f6cf9bc5d2b1c8ea5f36cdc8ce4532ee443db3835bf4390d9ab8`），覆盖 `credits_sweep.go`、`watchdog.go`、`active_ping.go`、`checkin.go`、`models.go` 与新增测试 `session_dead_quiet_test.go`。
- **顺手修复**：`scripts/cpa_plugin_rollout.ps1` 第 100 行 PowerShell 变量插值语法错误（`$candidate:` → `${candidate}:`）。
- **构建与测试**（WSL Ubuntu-24.04、Go `1.26.10`、纯净 `workbuddy-provider-v1.2.0` LF `git archive`）：
  - `go vet ./...` 通过；
  - `go test -race -timeout 6m -count=1 ./...` 通过（`166.603s`）；
  - 产物 `workbuddy-provider-1.2.0-hardened.3.so` SHA-256 `a4ca85d3bc77f071c551a537ebc9108e1efeb71e1185ad5a3a23beef8bc35460`（8,554,368 字节）。
- **暂存、隔离加载与换装**（Aliyun，`10:47Z–10:48Z`）：
  - 暂存：`/root/cpa-plugins-20261221/workbuddy-provider.so` SHA 复核一致（部署后已清理暂存目录）。
  - 隔离加载（生产镜像 `cli-proxy-api-fork:v8.1.31-daily-cap-overload-retry-hold-bound`、`--network none`、空凭据）：`version=1.2.0-hardened.3`、`REGISTRATIONS_MATCHED=1/1`、`FAULT_LINES=0`、`PLUGIN_ERROR_LINES=0`。
  - Swap 预演 & `-Apply`：维护锁与 admission 排空锁内 `ALL_LANES_IDLE`；旧件备份 `/opt/cliproxyapi-cn/backups/20261221T104804.322046275Z-wb-dead-session-quiet-120h3`（旧 SHA `5594365b…`）；`PLUGINS_PARAMETERIZED_DEPLOYED … config_unchanged=1 image_unchanged=1`。
- **部署后复验**（`10:48:24Z`）：
  - 容器日志确认注册 `workbuddy-provider version=1.2.0-hardened.3` 与 `traework-provider version=1.0.6-hardened.1`；
  - 3 枚已重登 CN 账号动态发现 `20 models`、`WORKBUDDY_SESSION_HEALTH total=3 assumed_alive=3 probe_failed=0 needs_relogin=0`，零 401/故障行；
  - 5 项投影哈希 `MATCH`、`config_hardening=OK`、`credential_ban_signals_7d=0`。
- **回滚**：在维护锁与排空锁内从 `/opt/cliproxyapi-cn/backups/20261221T104804.322046275Z-wb-dead-session-quiet-120h3` 原子恢复 `workbuddy-provider.so`（核对 SHA `5594365b1616bc62e457cdae3b9d0284dadce53789d6ee2c3996f804dd8cd6f6`）并 `docker compose -f /opt/cliproxyapi-cn/compose.yml up -d --force-recreate --pull never`，核对注册版本 `1.2.0-hardened.2`。

## 新发现（待用户裁决，未改动）

- `-Observe` 报 `ALIYUN_CPA_OBSERVE=DRIFT`，唯一漂移项为 `catalog_contract expected_count=8 undeclared=['qwen4-max'] missing=[]`（上游 WorkBuddy CN 动态目录新增模型）。准入层已按 fail-closed 拦截，本次未改动模型目录，留待用户裁决摘名（入 `plugin_exclusions`）或开名。

### 3. Aliyun Trae CN 插件升级 `1.0.8-hardened.1` 与 `-Observe` 健康监测补齐（`11:10Z`）

- **背景**：只读核对发现 Aliyun 上原有 2 枚 Trae CN 账号（`traework-2126930776959564`、`traework-3884995503728436`）在 12-21 `00:00:44`（UTC+8）同时被标记 `Session expired (refresh token dead): re-login required`；现役 `1.0.6-hardened.1` 仅在临期 24h 且按天去重刷新，导致 6–7 天未刷新而错过续期窗口；且 `-Observe` 原无 Trae 会话健康监测。
- **构建与测试**（WSL Ubuntu-24.04、Go `1.26.10`、纯净 LF `traework-provider-v1.0.8` `9b81b59e` + 既有 `traework-v1.0.6-hardened-session-affinity.patch` 零冲突）：
  - 引入上游 `v1.0.7`/`v1.0.8` 的 7–8 小时主动续期（每小时检查网格 + `refreshedAt` 落盘 + 429 分类 + 手动强制刷新），同时保留 6h 滑动会话粘性；
  - `go vet ./...`、`go test -count=1 ./...`（4.58s）通过；
  - LF 产物 `traework-provider-1.0.8-hardened.1.so` SHA-256 `f4bf7c51dde20730a48421f6160e4cc21b3f40540bcf3166ed699f5a2fa62335`（8,690,752 字节）。
- **暂存、隔离加载与换装**（Aliyun，`11:10Z`）：
  - 隔离加载（生产镜像、`--network none`、空凭据）：`version=1.0.8-hardened.1`、`REGISTRATIONS_MATCHED=1/1`、`FAULT_LINES=0`。
  - Swap 预演 & `-Apply`：维护锁与 admission 排空锁内 `ALL_LANES_IDLE`；旧件备份 `/opt/cliproxyapi-cn/backups/20261221T111049.219575727Z-trae-keepalive-108h1`（旧 SHA `8bf89183…`）；`PLUGINS_PARAMETERIZED_DEPLOYED … config_unchanged=1 image_unchanged=1`。已清理 `/root/cpa-plugins-trae-20261221` 暂存目录。
- **观测补齐与部署后复核**：`scripts/cpa_aliyun_guardrails.ps1 -Observe` 新增 `==trae-session-health==` 段落，区分 `access_alive`（Access Token 未过期）、`refresh_dead`（被插件标了 refresh 失败）与 `needs_relogin`（Access Token 已过期或文件损坏）。部署后实测发现：3 枚 Trae CN 账号（含 `19:03` 刚登录仅 8 分钟的新号 `1738751214367913`）在 `19:13:29` 均通过 `active ping`（`doubao-seed-2.2-turbo`）且积分/签到正常，但在 `19:11:51` 的 `[keepalive]` 均报 `refresh token expired`。这证实 3 枚号在 14 天 Access Token 有效期内（12-27 / 12-28 / 01-04）均正常可用，但插件当前对 Trae CN 的上游 refresh 接口调用失败，需待上游修复 refresh 链路或在 14 天到期前人工重登。
- **回滚**：在维护锁与排空锁内自 `/opt/cliproxyapi-cn/backups/20261221T111049.219575727Z-trae-keepalive-108h1` 原子恢复 `traework-provider.so`（核对 SHA `8bf89183172aeacbde27d027839f0673b161a2d6297e9e9baa17db880b9099dd`）并重建 `cli-proxy-api-cn`，核对注册版本 `1.0.6-hardened.1`。

### 4. Aliyun Trae CN 续期 `ClientID` 错配根因修复 `1.0.8-hardened.2`（`11:26Z`）

- **根因定位**：`browserlogin.go` 浏览器授权登录使用 `browserLoginClientID = "en1oxy7wnw8j9n"`（TRAE SOLO），而 `keepalive.go` 写死了旧 Trae IDE 的 `oauthClientID = "ono9krqynydwx5"`，导致上游 `ExchangeToken` 返回 `refresh token is not matched to the client`，插件随后把所有浏览器登录的 Trae CN 账号误标为 `session-dead`。
- **补丁与测试**：新增第 2 层叠层补丁 `scripts/patches/traework-v1.0.8-hardened-keepalive-client-id.patch`（SHA-256 `0f85207da5c0cb7cdb7956dc053122deb261a02d07bf044994fd46c36ecc6f1e`）：`keepaliveExchange` 在明确收到 `refresh token is not matched to the client` 时自动切换备用 ClientID（仅此错误触发，对 401/403/429 零重试），命中后持久化 `oauthClientId` 供后续单包直达，并自动清除残留的假死 `note`。`go vet ./...`、`go test -count=1 ./...`（4.71s）与定向 `-race`（1.06s）全通过；LF 产物 `1.0.8-hardened.2` SHA-256 `9799601eda52e047d7a87e85fb438762bbbe0a76f855191404e68f90ebea9223`（8,690,752 字节）。
- **隔离加载与换装**（Aliyun，`11:26Z`）：
  - 隔离加载（生产镜像、`--network none`、空凭据）：`version=1.0.8-hardened.2`、`REGISTRATIONS_MATCHED=1/1`、`FAULT_LINES=0`。
  - Swap 预演 & `-Apply`：备份 `/opt/cliproxyapi-cn/backups/20261221T112632.803432102Z-trae-keepalive-clientid-108h2`（旧 SHA `f4bf7c51…`）；`PLUGINS_PARAMETERIZED_DEPLOYED … config_unchanged=1 image_unchanged=1`。已清理暂存目录。
- **实机续期验收**（`11:27:34Z` / 北京 `19:27:34`）：
  - 启动首轮自动保活输出 `[keepalive] daily run: refreshed=3 failed=0 session_dead=0 total=3`；
  - 3 枚 Trae CN 账号全部持久化 `oauthClientId=en1oxy7wnw8j9n`、`refreshedAt=2026-12-21T11:27:34Z`、假死 `note` 自动清空、JWT 有效期全部续至 `2027-01-04 19:27:34+08`；
  - 同期 3 枚 WorkBuddy CN 账号全部 `active ping success`。
- **回滚**：在维护锁与排空锁内自 `/opt/cliproxyapi-cn/backups/20261221T112632.803432102Z-trae-keepalive-clientid-108h2` 原子恢复 `traework-provider.so`（核对 SHA `f4bf7c51dde20730a48421f6160e4cc21b3f40540bcf3166ed699f5a2fa62335`）并重建 `cli-proxy-api-cn`，核对注册版本 `1.0.8-hardened.1`。

## 受控实战验收（`live_accepted`，`12:27Z` / 北京 `20:27`）

经 Aliyun 本机回环 admission `127.0.0.1:8318`，各发 1 次零重试最小 `PONG` 请求（间隔 6s）：

| 渠道 / 模型 | HTTP | 耗时 | `served_model` | `finish_reason` | 内容 | Token | 结果 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| WorkBuddy `deepseek-v4.1-flash` | `200` | `0.50s` | `deepseek-v4.1-flash` | `stop` | `PONG` | `12 / 2` | **`LIVE_ACCEPTED`** |
| Trae `deepseek-v4.1-flash-trae` | `200` | `1.23s` | `deepseek-v4.1-flash` | `stop` | `PONG` | `38 / 13` | **`LIVE_ACCEPTED`** |

- 验收后 `/healthz`：`status=ok`，全部 6 条车道 `hold_reason=null`、无冷却、无异常。
