# Aliyun WorkBuddy CN 离线会话掉线根因修复与保活升级留证（2026-12-07）

**性质**：真实远端写入 + 根因修复（redaction-first）。时间均为 UTC（投影 `-Apply` `12:10:53Z`，首次受控保活 `12:11:10Z–12:12:22Z`，`-Observe` 与单发探针 `12:12:35Z–12:12:40Z`）。
**授权**：用户指令（2026-12-07）授权按推荐方案连续自动修复并优化，直至完成全部任务。

## 根因定位

> **2026-12-07 更正**：下文第 1 条的因果表述（“服务端回收长期未执行 refresh 的离线会话”）已被同日指纹对账推翻，请勿据此解释掉线；第 2 条的时间线实测仍然有效。12153 的根因是上游对 CN 离线会话的周期性批量吊销，与刷新间隔无关，定时刷新的作用是服务端确认的存活探针而非续命。证据与处置见[根因复核台账](20261207-workbuddy-cn-session-revocation-root-cause.md)。

1. **保活策略与 Keycloak Offline Session 机制失配**：
   - WorkBuddy CN 使用 Keycloak OIDC 离线会话（`typ: "Offline"`，`access_exp=28d`、`refresh_exp=30d`）。Keycloak 服务端会回收长期未执行 `/v2/plugin/auth/token/refresh` 的离线会话（`12153: Offline user session not found` + APISIX `401 Authorization Required`）；日常业务接口（`credits sweep`、`checkin`、`active ping`、对话）只携带 `accessToken`，无法重置离线会话活跃时间。
   - 本仓护栏将插件 `token_keepalive` 设为 `false` 后，外置脚本 `scripts/remote/cpa_workbuddy_keepalive.py` 仅按 `remaining <= --lead-days (7d)` 判断到期，导致前 21 天完全不刷新；且 Aliyun cron 沿用默认值 `max_per_run=2`。
2. **实机证伪与时间线**：
   - 12-06 迁至 Aliyun 的 5 枚老账号（`a6c9af95`/`b08fc269`/`d4599529`/`da431861`/`eb624ce3`，`access_iat` 为 `12-03` 至 `12-04 20:46Z`）在 `12-06 14:26Z`（`22:26` CST）仍全部成功，于 `12-06 15:26Z`（`23:26` CST）同一窗口全部报 `401`，单发 `keepalive` 确认为 `session dead (12153)`；12-06 `12:40Z` 新登录的 4 枚账号（`072197f7`/`297fa82d`/`6eba391d`/`9ed5b37e`）全部存活。

## 改动与投影

- **`scripts/remote/cpa_workbuddy_keepalive.py`**：新增 `--max-age-hours`（默认 `12`），基于 `accessToken` JWT `iat`/`auth_time` 判定距上次刷新时间；默认 `max_per_run=20`、`delay_seconds=15.0`、`jitter_seconds=900`，按 `expired -> within_lead_window -> max_age_exceeded(最久优先)` 排序。
- **`scripts/cpa_aliyun_guardrails.ps1`**：将 `/etc/cron.d/cpa-workbuddy-keepalive-cn` 升级为 `20 4,16 * * *`（每 12 小时），显式传入 `--max-age-hours 12 --lead-days 7 --max-per-run 20 --delay-seconds 15 --jitter-seconds 900`，并在 `-Observe` 校验 cron 调度。
- **`scripts/cpa_workbuddy_keepalive_cron.ps1` & `tests/test_cpa_workbuddy_keepalive.py`**：同步参数默认值并补充 `max_age_hours` 与排序回归测试。
- **Aliyun 投影（`-Apply`）**：备份 `/root/cpa-aliyun-guardrails-backup-20261207T121053.020205057Z`，4 项 `PROJECTION_HASH_VERIFIED`（含 `cpa-workbuddy-keepalive.py` `bfad84179d49`、`cpa-admission.py` `7c67e4305746`），`KEEPALIVE_CRON_INSTALLED`、`ALIYUN_GUARDRAILS_APPLIED`。

## 验证证据

- **首次受控保活刷新**：`072197f7`/`297fa82d`/`6eba391d`/`9ed5b37e` **4/4 `status=refreshed`**（`age=0.0h`、`access_exp=2027-01-04`、`refresh_exp=2027-01-06`）；`b08fc269`/`d4599529`/`da431861`/`eb624ce3` 确认为 `session-dead` 并由插件标记 `Session dead (12153): re-login required`。
- **Aliyun `-Observe`**：`ALIYUN_CPA_OBSERVE=OK`（4 项 hash `MATCH`、`keepalive_cron=PRESENT`、4 枚存活号 `fresh`、5 枚失效号 `session_dead_marked`、`due=0`）。
- **单发端到端探针**：`deepseek-v4.1-flash` 经 `127.0.0.1:8318` 返回 `HTTP 200`、`PONG`、`0.71s`。
- **本地门禁**：`scripts/run_gates.ps1 -RunParallel` 退出码 `0`（`2005 passed, 32 skipped, 933 subtests passed`；`bandit`/`ruff`/`mypy` 172 files 全绿）；`scripts/check_docs.py` `PASS`。

## 回滚

- 从 `/root/cpa-aliyun-guardrails-backup-20261207T121053.020205057Z` 或 `/root/cpa-aliyun-guardrails-backup-20261207T122727.731370329Z` 还原 `/opt/cliproxyapi-cn/config.yaml`、`Caddyfile`、`cpa-admission.*`、`cpa_provider_routes.json` 并按需恢复原 cron；本地代码以 Git 回退对应提交。

## 增补优化：防风控拟人化与锁/日志加固（12:25Z–12:27Z）

- **`cpa_workbuddy_keepalive.py`**：`_acquire_fleet_lock` 由直接失败改为有界短等（默认 `60s`、每 `5s` 重试）；新增 `--delay-jitter-seconds`（默认 `20.0`），账号间随机延迟 `10s–30s`；默认 `--max-age-hours` 调为 `16`。
- **Aliyun 调度与轮转**：cron 改为每 8 小时分批错峰（`20 2,10,18 * * *`、`--max-age-hours 16 --max-per-run 5 --delay-seconds 10 --delay-jitter-seconds 20 --jitter-seconds 900`），并配置 `/etc/logrotate.d/cpa-workbuddy-keepalive-cn`。
- **门禁与实机复验**：`scripts/run_gates.ps1 -RunParallel` 退出码 `0`（`2007 passed, 32 skipped, 933 subtests passed`）；Aliyun `-Apply`（备份 `/root/cpa-aliyun-guardrails-backup-20261207T122727.731370329Z`，`cpa-workbuddy-keepalive.py` `45052731165d`）与 `-Observe` 均通过（`keepalive_cron=PRESENT`、`keepalive_logrotate=PRESENT`、`ALIYUN_CPA_OBSERVE=OK`）。

## 二次深挖根因与双层彻底加固（13:06Z–13:29Z）

### 新增根因核实（实机 + 上游源码 + 社区对照）

1. **插件无单飞刷新与跨 watcher 窗口 RT 重放**：`workbuddy-provider v1.0.2` 的 `keepalive.go:refreshOneAuth` 与 `oauth.go:handleRefreshAuth` 均无按账号 UID 的 single-flight 互斥与近期轮换缓存；外置保活写盘后、CPA 宿主异步 file watcher 重载前的窗口内，若宿主携旧 RT 触发 `MethodAuthRefresh` 或并发刷新命中同账号，一次性 RT 重放会直接触发 `12153` 整会话吊销（对照社区 `workbuddy2api-panel#215`、`wokbuddy-demon#184`、`workbuddy-manager#515`）。
2. **插件三路径协议指纹偏离官方客户端**：`refreshCall` 明文发送 `X-Auth-Refresh-Source: workbuddy-provider`（暴露第三方插件 ID）且缺失 `X-User-Id`/`X-Domain`/`X-Product`/`X-IDE-*`/设备头；`billingHeaders`（每小时 credits sweep / 每 4 小时 checkin）未调 `commonHeaders`（退化为 Go 默认 UA、缺设备头，对照 `workbuddy-manager#514`）；`backendHeaders`（chat）同样缺账号级稳定 `X-Machine-ID`/`X-Session-ID`。
3. **外置保活细节缺口与平台批次吊销边界**：原脚本缺 `429` 本轮熔断（防 `workbuddy-manager#489` 式 429 级联）、`jwt_iat_timestamp` 回退静态 `auth_time`（缺 `iat` 时会退化为每 8h 永续强刷）、缺刷新前磁盘变化复核与脱敏 `sid`/`rt_jti`/`at_jti` 留痕；同时结合 [2026-12-07 根因复核台账](20261207-workbuddy-cn-session-revocation-root-cause.md) 与社区 `workbuddy-manager#516`，除本地可控诱因外，上游仍会周期性批量吊销 CN 离线会话（与出口 IP、刷新频次无关），客户端无法阻止，必须通过 `WORKBUDDY_SESSION_HEALTH` 显性暴露重登需求并严守单方持证。

### 改动、构建与实机投影

- **Layer 1（本仓保活与护栏加固）**：
  - `scripts/remote/cpa_workbuddy_keepalive.py`：保留 `WORKBUDDY_SESSION_HEALTH` 汇总，新增 `429`/限流即刻熔断本轮（`rate_limited_abort`）、去除 `auth_time` 回退改为 `access_iat -> refresh_iat -> mtime`、刷新前重读磁盘防重放（`changed_since_scan`）、刷新前后脱敏 `sid`/`rt_jti`/`at_jti` 审计留痕与 `rt_rotated` 核验。
  - `scripts/cpa_aliyun_guardrails.ps1` & `scripts/cpa_workbuddy_keepalive_cron.ps1` & `tests/test_cpa_workbuddy_keepalive.py`：`-Observe` 与 `-Apply` 显式传入 `--max-age-hours 16 --lead-days 7 --max-per-run 5`，同步 BWG cron 模板默认值与 `--delay-jitter-seconds`，新增 3 组回归测试。
  - **本仓全量门禁**：`scripts/run_gates.ps1 -RunParallel` 退出码 `0`（`2018 passed, 32 skipped, 935 subtests passed`；`CATALOG_CHECK=PASS`、`bandit`/`ruff`/`mypy` 172 files 全绿）。
  - **Aliyun 无重启投影（`-Apply -KeepaliveOnly`）**：备份 `/root/cpa-aliyun-guardrails-backup-20261207T132042.128224444Z`，`cpa-workbuddy-keepalive.py` SHA `ebbc97940f65` 校验一致，`ALIYUN_GUARDRAILS_APPLIED keepalive_only=1 restart=none`。
- **Layer 2（插件 `workbuddy-provider` `1.0.2-hardened` 修复与上游 PR）**：
  - Fork 分支 `sciman-top/cpa-workbuddy-plugin@fix/workbuddy-session-hardening`（commit `d535d5c`）实现按账号 UID 单飞 + 近期轮换缓存 + 磁盘预读/12153 采纳兜底、三路径统一 `X-Machine-ID`/`X-Session-ID` 与真实客户端头、移除 `workbuddy-provider` 刷新头泄漏、独立区分 HTTP 429 与非 5xx `12153`；已向上游提交 PR `luode0320/cpa-workbuddy-plugin#5`。
  - 隔离 Linux `amd64` 构建（GitHub Actions `ubuntu-24.04` + `go1.26.0` 官方 `build.yml`，run `47829041412`，`Test (workbuddy)` 全绿）：zip SHA-256 `acd8b0c287d40edba688f4e67730a265a637079a5064af9e6acc3b6b7874b807`，`workbuddy-provider.so`（8,543,680 bytes）SHA-256 `e57b87ea3d2cad3101813df28e2ed819c080186bce49d3b1b5571be739800225`。
  - **Aliyun 原子换装**：备份旧 `1.0.2` `.so`（SHA `e01843c7...`）至 `/opt/cliproxyapi-cn/backups/20261207T132701.358271021Z-plugin-102-to-102hardened/workbuddy-provider.so`；重建 `cli-proxy-api-cn` 后日志读回 `plugin registered plugin_id=workbuddy-provider plugin_name=workbuddy-provider version=1.0.2-hardened`，5/5 账号 `models: dynamic discovery ok: 18 models`。

### 实机复验与回滚入口

- **Aliyun `-Observe`**：`ALIYUN_CPA_OBSERVE=OK`（4 项 hash `MATCH`、`config_hardening=OK`、`models_count=9`、`keepalive_cron=PRESENT`、`workbuddy_session_health=assumed_alive:5 probe_failed:0 needs_relogin:0`）。
- **三路径单发受控验收（零重试）**：
  - Chat（`backendHeaders` + 设备头）：`deepseek-v4.1-flash` → `HTTP 200`、`0.97s`、`content='PONG'`。
  - Billing（`billingHeaders` + 客户端/设备头）：`workbuddy-297fa82d` → `HTTP 200`、`0.60s`、`has_credits=True`。
  - Refresh（`refreshHeaders` + 单飞）：`workbuddy-297fa82d` → `HTTP 200`、`0.22s`、`status=refreshed`、`rt_before=fd997296-60a` → `rt_after=656b4c18-4dd`（`rt_rotated=True`、`at_rotated=True`）。
- **回滚入口**：
  - 插件回退：自 `/opt/cliproxyapi-cn/backups/20261207T132701.358271021Z-plugin-102-to-102hardened/workbuddy-provider.so` 原子拷回 `/opt/cliproxyapi-cn/plugins/workbuddy-provider.so` 并执行 `docker compose -f /opt/cliproxyapi-cn/compose.yml up -d --force-recreate --pull never`。
  - 保活脚本回退：自 `/root/cpa-aliyun-guardrails-backup-20261207T132042.128224444Z` 还原 `/opt/cliproxyapi-cn/cpa-workbuddy-keepalive.py` 与 cron，本地代码以 Git 回退对应提交。
