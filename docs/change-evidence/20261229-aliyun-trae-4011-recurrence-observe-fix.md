# 2026-12-29 Trae 车道 4011 复发定性 + 观测盲区修复

## 现象

Aliyun CPA 管理面板显示 Trae 账号池：`全部 3`、`可用 0`、`测试 3`、`剩余(可用) 0`、`剩余(不可用) 5491`。

## 实测根因（脱敏）

1. **账号状态**：`/opt/cliproxyapi-cn/auth/` 下 3 枚 `traework-*.json`（`1738751214367913` / `2126930776959564` / `3884995503728436`）均 `disabled=false`、`failed_count=0`、`refreshedAt=2026-12-29T08:00:52Z`、`expiredAt=2027-01-12T08:00:52Z`，但全部被写入 **`test_failed=true`**（UI 将其归入“测试”栏、额度计入“剩余(不可用)”）。
2. **日志时间线**：`cli-proxy-api-cn` 中 `[traework] active ping` 共 87 条（72 成功 / 15 次 4011）：
   - 最后一次成功：`2026/12/28 21:12:08`（`doubao-seed-2.2-turbo`）
   - 第一次 4011：`2026/12/29 01:02:12`
   - 持续至 `2026/12/29 17:22:32`（跨日未恢复）；同期 WorkBuddy 3 号全部 `active ping success`。
   - `2026-12-28 13:00Z` 以来无真实业务请求走 Trae，AstrBot 亦无 `-trae` 引用。
3. **业务模型单发验证**（授权后 n=1、零重试）：
   - `POST http://127.0.0.1:8317/v1/chat/completions` (`model=deepseek-v4.1-flash-trae`)
   - 返回 `HTTP 500`：`upstream 200: 4011: We're sorry, your requests have exceeded the rate limit. Please wait and try again later.`
   - 证实并非仅 `active ping` 用的 `doubao-seed-2.2-turbo` 受限，整条 `v1.0.9-hardened.1` 的 `/api/ide/v2/llm_raw_chat` 通道同样命中 `HTTP 200 + 4011`。
   - 副作用观测：该次业务失败写回使 `traework-1738751214367913.json` 的 `test_failed` 字段被清除、`failed_count` `0->1`、`success_count` `1->0`（`disabled` 仍为 `false`）；另外 2 枚保持 `test_failed=true`。
4. **上游状态核查**（只读 GitHub API）：
   - `luode0320/cpa-workbuddy-plugin` 最新 `traework` release 仍为 `traework-provider-v1.0.9`（`7320ef9e`，2026-12-22），暂无新提交或 4011 issue。
   - **未做盲目重登、未盲改 `.so`、未重启容器**（避免触发额外上游探测）。

## 本次修复与优化

- `scripts/cpa_aliyun_guardrails.ps1`：
  - `==trae-session-health==` 新增 `probe_failed` 统计与 `TRAE_PROBE_FAILED` 告警行（基于 `test_failed is True`，与 WorkBuddy 口径对齐；纯观测不 fail observe）。
  - `TRAE_LANE_4011_RATE_LIMITED` 修正过时文案 `fix=traework-plugin>=v1.0.9` -> `classification=upstream-rate-limit-or-protocol fix=verify_upstream_and_plugin_update`。
- `tests/test_cpa_workbuddy_keepalive.py`：同步增加上述观测字段断言。
- `scripts/patches/traework-v1.0.9-hardened-ping-and-raw-headers.patch`（SHA-256 `1509498315a2aba2f5b6fcc9e8d837a3a75d043d4100cbe23604ae2005b59d5f`）：
  - 新增可选配置 `active_ping_enabled`（默认 `true`）、`active_ping_interval_minutes`（默认 `0` = 4h），可在限流期关闭/拉长定时 `active ping`；
  - 新增可选配置 `raw_ide_version` / `raw_ide_version_code`（默认仍为 `3.4.28` / `20261130`），不再硬编码死；
  - `buildTraeRequestSpec` 回退旧 `/api/agent/v3/llm_utils_chat` 时打印 `[traework] raw_chat fallback to llm_utils_chat` 诊断日志；
  - 已叠加 `traework-v1.0.6-hardened-session-affinity.patch` 在 WSL 完成 `go vet`、`go test -count=1 ./...`（5.794s 通过）及 `1.0.9-hardened.2` 构建：`/var/tmp/trae-v109-hardened2/traework-provider.so`（8,711,136 字节，SHA-256 `a6b96c0c74f54623f142b03fdf0fa3ef1d022bf52a798d3439d8a94bd6b11ee0`）。
- 排除假说：使用真实 `defaultAppID`（`6eefa01c-1036-4c7e-9ca5-d891f63bfcd8`）只读请求 `https://trae-api-cn.mchost.guru/api/ide/v1/get_detail_param` 返回 HTTP 200（70 项），5 个在役模型的 `__dev` 档位名全部存在，排除“目录丢失导致静默回退旧端点”。

## 部署与受控验收（2026-12-29T11:40Z–11:41Z）

1. **配置备份与写入**：`/opt/cliproxyapi-cn/config.yaml` 备份至 `/opt/cliproxyapi-cn/backups/20261229T114020Z-trae-v109-hardened2-cfg/config.yaml`，原 inode 精确新增 `plugins.configs.traework-provider.active_ping_enabled: false`。
2. **官方 rollout（`scripts/cpa_plugin_rollout.ps1 -Apply`）**：
   - `Stage`：`traework-provider.so`（8,711,136 字节，SHA-256 `a6b96c0c74f54623f142b03fdf0fa3ef1d022bf52a798d3439d8a94bd6b11ee0`）校验通过。
   - `IsolatedCheck`：`REGISTRATIONS_MATCHED=1/1`、`version=1.0.9-hardened.2`、`FAULT_LINES=0`、`PLUGIN_ERROR_LINES=0`、`LEFTOVER_CONTAINERS=0`。
   - `Swap`：维护锁与排空锁内 `ALL_LANES_IDLE` → 备份 `/opt/cliproxyapi-cn/backups/20261229T114056.181335159Z-trae-v109-hardened2` → 原子替换（`2c2214e3…` → `a6b96c0c…`）→ 单容器重建 `cli-proxy-api-cn`；`PLUGINS_PARAMETERIZED_DEPLOYED config_unchanged=1 image_unchanged=1`。
3. **受控实战验收（零新增上游探测）**：
   - 新容器启动注册：`traework-provider version=1.0.9-hardened.2`、`workbuddy-provider version=1.2.2-hardened.1`。
   - 启动后 `[traework] active ping` 计数 = `0`（静音开关生效）。
   - `scripts/cpa_aliyun_guardrails.ps1 -Observe`：`ALIYUN_CPA_OBSERVE=OK`、`models_count=9`、`admission_cn_integrity=OK`、`config_hardening=OK`、`trae_ratelimit_4011_lines_7d=0`、`fail2ban_cpa_cn=OK`；`trae_session_health` 正确报出 `probe_failed:2`。

## 后续对照与社区结论（2026-12-29T14:15Z–14:32Z）

1. **复核实时流量**：`22:13:49` 与 `22:14:50` 两次 `deepseek-v4.1-flash` 真实请求均仍返回 `HTTP 200 + 4011`；`19:40` 部署 `1.0.9-hardened.2` 以来 `[traework] active ping` 计数 = `0`，且无 `raw_chat fallback to llm_utils_chat` 日志。
2. **官方客户端对照**：用户在本机官方 Trae CN（`appVersion = 3.4.42`、`date = 2026-12-21`）实测对话正常，排除账号/额度/token 失效。
3. **版本头 A/B 证伪**：使用 `1.0.9-hardened.2` 热配 `raw_ide_version: "3.4.42"`、`raw_ide_version_code: "20261221"` 重启后单发 `deepseek-v4.1-flash-trae`，仍返回 `HTTP 200 + 4011`；两行临时配置已立即回滚，保持 `active_ping_enabled: false`。
4. **社区结论**：GitHub 同类项目（`dsh-connect-trae`、`Trae2api-hub`、`Trae2api-cn` 等）反馈 `4011`（`ABNORMAL_ACCOUNT_LIMIT`）源于窄带通道（`llm_utils_chat` / `llm_raw_chat`）风控与设备绑定校验（`DeviceProof` / `device_id` / `machine_id`），官方桌面 IDE 主对话走 CN `agent-v5` 主通道。
5. **上游协同**：`luode0320/cpa-workbuddy-plugin` 已关闭 Issues，已提交脱敏 PR [pull/7](https://github.com/luode0320/cpa-workbuddy-plugin/pull/7) 并补充上述对照与 `agent-v5` 线索评论。

## 后续彻底解决建议

1. 业务关键流量不依赖 Trae 逆向 OAuth 池，保留官方 OpenAI 兼容 API 或 WorkBuddy/GLM 作为主力；Trae 维持 `retry_on_4xx: 0` 与 `active_ping_enabled: false`，避免放大风控。
2. 等待上游 `luode0320/cpa-workbuddy-plugin` 跟进 `agent-v5` 主通道或 `DeviceProof` 设备绑定修复后升级。

## 回滚

- **远端插件回滚**：维护锁与排空锁内自 `/opt/cliproxyapi-cn/backups/20261229T114056.181335159Z-trae-v109-hardened2` 恢复 `traework-provider.so`（`2c2214e3…`）并重建 `cli-proxy-api-cn`。
- **远端配置回滚**：自 `/opt/cliproxyapi-cn/backups/20261229T114020Z-trae-v109-hardened2-cfg/config.yaml` 恢复 `config.yaml`（原 inode 覆写）并重启容器。
- **本地回滚**：`git checkout` 本次涉及的仓库文件即可。
