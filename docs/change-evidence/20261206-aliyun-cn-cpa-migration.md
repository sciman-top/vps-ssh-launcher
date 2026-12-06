# Aliyun 独立国内车道 CPA 部署与 BWG 单一 Key 串联留证（2026-12-06）

**性质**：真实远端写入 + 跨机迁移留证（redaction-first）。时间均为 UTC（打包传输 `10:12Z–10:13Z`，Aliyun 上线与公网验收 `10:15Z–10:17Z`，BWG 停用本地 CN 凭据 `10:18Z`，BWG 串联投影与端到端验收 `10:24Z–10:25Z`）。
**授权**：用户指令（2026-12-06）确认保留 `qq-codex-bot`、迁移 5 枚存活 WorkBuddy CN 凭据与 Zhipu/ZCode 至 Aliyun、采用方案 1 + 方案 3（Aliyun 独立可用 + 接入 BWG 单一 Key），并授权连续自动落地与优化。

## 架构与落点

- **Aliyun（国内直连三车道，保留 `qq-codex-bot` 与 `frps`）**：
  - `/opt/cliproxyapi-cn/`：`cli-proxy-api-fork:v8.1.16-daily-cap`（`mem_limit: 384m`，`127.0.0.1:8317`）+ `workbuddy-provider:1.0.2`（`scheduler_mode: session`、`retry_on_4xx: 0`、仅 5 枚存活 CN 凭据 `a6c9af95`/`b08fc269`/`d4599529`/`da431861`/`eb624ce3`）+ `zhipu-plan` + `zcode-start-plan`。
  - `/opt/zcode-start-plan/` 与 `zcode-start-plan.service`：仅监听 `docker0` 网桥 `172.17.0.1:18082`，不对公网监听。
  - `cpa-admission-cn.service`（`127.0.0.1:8318`）：运行 `cpa-admission.py`（`0091cefd…`），对 `workbuddy-oauth` 实施 `min_interval_seconds: 4` + `requests_per_minute: 10` 平滑限流。
  - Caddy 入口（`/opt/qq-codex-bot/caddy/Caddyfile`，备份 `Caddyfile.bak.20261206T101650Z`）：`num01ren.top` 尚未配置 A 记录，故先复用已解析并持有有效 ZeroSSL 证书的 `qq.sciman.top`（`:443`）+ 高熵随机路径前缀（关闭 gzip、`flush_interval -1` 保 SSE 零缓冲），`admin-ui` 仍保留独立 `handle` 块与 gzip。
- **BWG（境外主网关 + 单一 Key 委派国内车道）**：
  - 备份并停用 BWG 本地已迁移的 5 枚 WorkBuddy CN 凭据（`/opt/cliproxyapi/backups/20261206T101839Z-wb-cn-migrated-to-aliyun`，标 `disabled: true` / `migrated_to_aliyun_20261206`），并停止/禁用 BWG 本地 `zcode-start-plan.service`，确保双端零并发持证。
  - 在 BWG 本机写入脱敏环境文件 `/etc/cliproxyapi-aliyun-cn.env`（`0600 root:root`，不入库），经仓内提交 `276e7b5`（`cpa_policy.py`、`cpa-guardrail-apply.sh`、`cpa-guardrail-doctor.sh`）将 `aliyun-cn-cpa` 投影为高优先级（`priority: 10`、`request-retry: 0`）受控上游。

## 验证证据

- **本地门禁**：`scripts/cpa_bwg_guardrails.ps1 -AuditProjection` `PASS`；`scripts/run_gates.ps1 -RunParallel` 退出码 0（`2003 passed, 32 skipped, 931 subtests passed`）。
- **Aliyun 公网直连单发验收（方案 3）**：
  - 未鉴权 `/v1/models`：`HTTP 401`；鉴权 `/v1/models`：`HTTP 200`（9 模型齐备）。
  - 5 枚 WorkBuddy CN 凭据 `active ping success`（国内 IP）。
  - `deepseek-v4.1-flash`：`HTTP 200`、`PONG`、`0.93s`。
  - `glm-5.4`（Zhipu）：`HTTP 200`、`PONG`、`1.77s`。
  - `glm-5.3-flash-start`（ZCode）：`0.42s` 正常抵达上游（返回上游既成 502 基线，零内部鉴权错）。
  - 实机资源：`cli-proxy-api-cn` 仅占 `47 MiB / 384 MiB`（12.24%），Aliyun 系统可用内存仍余 `909 MiB`，`caddy`/`astrbot`/`napcat`/`frps` 全部健康。
- **BWG 单一 Key 串联端到端验收（方案 1）**：
  - `scripts/cpa_bwg_guardrails.ps1 -Profile bwg -Apply`：`GUARDRAILS_APPLIED`、`config-mount-bytes=MATCH`、17 项 `PROJECTION_HASH_VERIFIED`（备份 `/root/cpa-guardrails-backup-20261206T102417.449256627Z`）。
  - 经 BWG 单一 Key 单发探活 `deepseek-v4.1-flash`：`HTTP 200`、`PONG`、`1.26s`；同步核对 Aliyun `cli-proxy-api-cn` 日志确认该请求于 `18:24:51` 由 Aliyun `workbuddy-a6c9af95` 承接并 `200 | 582ms` 返回。
  - `scripts/cpa_bwg_guardrails.ps1 -Profile bwg -Observe`：`POLICY_OK`、`semantic-policy=OK`、`admission-integrity=OK`、`admission-health=OK`、`zcode-sidecar-service=delegated-to-aliyun`（唯一红灯为预期的 `lane-hold-antigravity-oauth=HELD`）。

## 回滚入口

- **BWG 回退**：删除 `/etc/cliproxyapi-aliyun-cn.env`，自 `/opt/cliproxyapi/backups/20261206T101839Z-wb-cn-migrated-to-aliyun` 还原 5 枚 WorkBuddy CN 凭据，启用 `zcode-start-plan.service`，再运行 `scripts/cpa_bwg_guardrails.ps1 -Profile bwg -Apply`（或自 `/root/cpa-guardrails-backup-20261206T102417.449256627Z` 恢复）。
- **Aliyun 回退**：恢复 `/opt/qq-codex-bot/caddy/Caddyfile.bak.20261206T101650Z` 并 `docker exec caddy caddy reload --config /etc/caddy/Caddyfile`，停止 `cpa-admission-cn.service`、`zcode-start-plan.service` 与 `docker compose -f /opt/cliproxyapi-cn/compose.yml down`。

## 增补：`cpa.num01ren.top` 域名切流、远程管理面启用、8 模型收口与 BWG 凭据撤除（10:42Z–10:48Z）

- **独立备案域名切流与管理面**：
  - 验证 `cpa.num01ren.top` 解析至 `8.163.41.198`，Caddy 通过 Let's Encrypt 自动签发正式 TLS 证书；`qq.sciman.top` 恢复为纯 `qq-codex-bot` 站点。
  - `cpa.num01ren.top`（`:443`）提供高熵随机路径 API 入口（关 gzip、`flush_interval -1` 保 SSE 零缓冲）、远程管理面（`/management.html` 开 gzip、`/v0/management/*`、`/v8/management/*`），根路径返回 `404`。
  - Aliyun `/opt/cliproxyapi-cn/config.yaml` 开启 `management.allow-remote: true` 并排除 `hy4flash`，精准暴露 8 模型（`deepseek-v4.1-flash`、`glm-5.3-flash`、`glm-5.3-flash-start`、`glm-5.3-flash-wb`、`glm-5.4`、`glm-5.4-wb`、`mimo-v2.6-pro`、`minimax-m4`）；客户端与管理面明文入口统一保存在 Aliyun 本机 `/opt/cliproxyapi-cn/public-route.json`（`0600`）。
- **BWG 凭据撤除与重新投影**：
  - 将 BWG `/opt/cliproxyapi/auth/` 下全部 9 枚 WorkBuddy CN 凭据归档迁出至 `/opt/cliproxyapi/backups/20261206T104547Z-bwg-wb-cn-archived`（`remaining_cn=0`，7 枚禁用 INTL 凭据完整保留）。
  - 同步 BWG `/etc/cliproxyapi-aliyun-cn.env` 指向 `cpa.num01ren.top` 并运行 `scripts/cpa_bwg_guardrails.ps1 -Profile bwg -Apply`（`GUARDRAILS_APPLIED`，备份 `/root/cpa-guardrails-backup-20261206T104608.120361496Z`）。
- **双端公网受控实战验收**：
  - 公网 `https://cpa.num01ren.top/`：`HTTP 404`；`/management.html`：`HTTP 200`（gzip `1.31 MB`、`3.77s`）；`/v8/management/config`：`HTTP 200`；`/v1/models`：精准 8 模型。
  - 公网直连单发探活：`deepseek-v4.1-flash` `HTTP 200`（`1.85s`）、`glm-5.4` `HTTP 200`（`2.82s`）、`glm-5.3-flash-start` 抵达上游（同 502 基线）。
  - 经 BWG 单一 Key 单发探活：`deepseek-v4.1-flash` `HTTP 200`（`2.09s`），且 BWG `cpa-workbuddy-keepalive.py` 扫描 `scanned=0`。

## 第二次增补：Aliyun 管理面补全 + `hy4flash` 开放 + BWG 彻底去冗余（11:11Z–11:29Z）

- **Aliyun 补全**：
  - `Caddyfile` 补齐 `/v1/models`（精确匹配）与 `/v0/resource/plugins/*`（开 gzip），管理面系统信息模型列表与 WorkBuddy 插件面板（`/v0/resource/plugins/workbuddy-provider/panel`）均恢复 `HTTP 200`，裸 `/v1/chat/completions` 保持 `HTTP 404`。
  - 自 Aliyun `oauth.excluded-models.workbuddy-provider` 移除 `hy4flash`，Aliyun 完整暴露全部 9 个国内模型（`deepseek-v4.1-flash`、`glm-5.3-flash`、`glm-5.3-flash-start`、`glm-5.3-flash-wb`、`glm-5.4`、`glm-5.4-wb`、`hy4flash`、`mimo-v2.6-pro`、`minimax-m4`）。
- **BWG 彻底去冗余与插件禁用（提交 `121a6ba`）**：
  - 核实 BWG `/opt/cliproxyapi/auth/` 实际仅存 8 个文件（1 枚 Codex + 7 枚禁用 INTL，0 枚 CN 凭据；此前侧边栏显示 17 为浏览器旧缓存）。
  - 更新 `cpa-guardrail-apply.sh`、`cpa_policy.py`、`cpa-guardrail-doctor.sh`：当 `/etc/cliproxyapi-aliyun-cn.env` 存在时，BWG 移除旧 `zhipu-plan` 与 `zcode-start-plan` 提供商（AI 提供商仅保留 `ai.input.im` 与 `aliyun-cn-cpa` 承接全部 9 个国内模型，保留 3 个 GLM 模型的 `max-context-length: 1000000` 与 `thinking.levels`），并自动禁用 `workbuddy-provider` 插件（`enabled: false`）。
  - 验证：`scripts/run_gates.ps1 -RunParallel` 退出码 0（`2003 passed, 32 skipped, 931 subtests passed`）；BWG `-Apply` `GUARDRAILS_APPLIED`（备份 `/root/cpa-guardrails-backup-20261206T112838.132968572Z`）；BWG `-Observe` 确认 `POLICY_OK`、`17/17 projection-drift=MATCH`、`workbuddy-version=delegated-to-aliyun`、`workbuddy-config=DISABLED`。
  - 经 BWG 单一 Key 端到端单发复验：`glm-5.4` `HTTP 200`（`2.71s`）、`hy4flash` `HTTP 200`（`0.85s`），均经 `cpa.num01ren.top` 路由至 Aliyun 国内出口。

## 第三次增补：Aliyun 全量护栏对齐与一键投影脚本落地（11:54Z–11:59Z）

- **新增仓内一键投影与体检入口**：`scripts/cpa_aliyun_guardrails.ps1`（支持 `-Profile aliyun -Apply` 与 `-Observe`，遵循维护锁可覆写契约 `MAINTENANCE_LOCK_FILE`）。
- **Aliyun 四项差异全部补齐并实机投影**：
  - `config.yaml` 补齐 `routing.session-affinity-subagents: true`、`routing.cooldown.transient-error-cooldown-seconds: 30`、`observability.usage` 固定项，以及 `zcode-start-plan` 的 `max-context-length: 1000000` 与 `thinking.levels: [low, medium, high, xhigh]`（`oauth.request-scoped-errors` 仅属 Antigravity 车道，对 Aliyun 记 `N/A`）。
  - 部署 `/opt/cliproxyapi-cn/cpa-workbuddy-keepalive.py`（同源 `809856af…`）、`/etc/cliproxyapi-cn-mgmt.key`（`0600`）与 `/etc/cron.d/cpa-workbuddy-keepalive-cn`（每日 `04:20 UTC` 共用维护锁执行）。
  - Caddy `cpa.num01ren.top` 新增脱敏 JSON 访问日志（剥离 `Authorization`、`uri`、`tls`，防密钥/随机路径落盘），并启用 Fail2Ban `cpa-cn-gateway`（监控 401/404 暴力扫描，10 分钟 15 次封禁 1 小时；上线 30 秒内即实证自动封禁首个扫描 IP）。
- **验证与回滚**：
  - 本地门禁：`scripts/run_gates.ps1 -RunParallel` 退出码 0（`2003 passed, 32 skipped, 933 subtests passed`）。
  - Aliyun `-Apply`（备份 `/root/cpa-aliyun-guardrails-backup-20261206T115731.540611259Z`）：4 项 `PROJECTION_HASH_VERIFIED`、`ALIYUN_GUARDRAILS_APPLIED`；`-Observe` 返回 `ALIYUN_CPA_OBSERVE=OK`（`config_hardening=OK`、`models_count=9`、`keepalive_cron=PRESENT`、5 枚 CN 账号均 `fresh`、`fail2ban_cpa_cn=OK`、`container_mem=57.81MiB / 384MiB`）。
  - 回滚入口：自 `/root/cpa-aliyun-guardrails-backup-20261206T115731.540611259Z` 恢复 `config.yaml` 与 `Caddyfile`，删除 `/etc/cron.d/cpa-workbuddy-keepalive-cn` 与 `/etc/fail2ban/{filter,jail}.d/cpa-cn-gateway.conf` 并重载服务。
