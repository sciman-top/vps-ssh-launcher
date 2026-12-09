# 2026-12-09 Aliyun VPS 全链自动化维护部署与宿主机参数优化

- **日期**: 2026-12-09
- **目标主机**: `aliyun`（单机，Ubuntu 24.04.5 LTS，时区 `Asia/Shanghai CST +0800`）
- **真值层级**: `repo_verified` + `live_accepted`（实机 `-Apply` 与 `Observe`/`RunNow` 全链复验通过）
- **性质**: 真实远端写入 + 仓内维护能力扩展（脱敏留证）

## 1. 背景与基线排查发现

在 `aliyun` 实机只读探查中确认以下既成事实与缺口：

- **已有良好基线（保留不动）**：`BBR` + `fq` 已开启、`vm.swappiness = 10`（`99-qq-bot-sysctl.conf`）、`ip_local_port_range = 20000 60999`（`90-frp-aliyun.conf`）、`journald` 已限额 `SystemMaxUse=300M`、2 GiB Swap 与 `cpa-workbuddy-keepalive-cn` 定时保活均正常运行。
- **待补齐缺口**：
  1. `linux-image-generic` 内核元包缺失（`kernel_meta_tracking=missing`），运行内核停留在 `6.8.0-100-generic`，无法跟随安全更新升级至最新候选内核 `6.8.0-155.155`。
  2. 宿主机旧版 `qq-codex-bot-system-maintenance.timer` 使用私有锁 `/run/lock/qq-codex-bot-system-maintenance.lock`，未接入统一维护锁 `/run/vps-ssh-launcher-maintenance.lock`，且不校验 `cli-proxy-api-cn`、`caddy`、`cpa-admission-cn`、`frps` 与 `fail2ban`。
  3. `/etc/docker/daemon.json` 仅配置 `registry-mirrors`，缺少 `json-file` 日志轮转上限（`max-size` / `max-file`）。
  4. `unattended-upgrades` 未开启自动清理过期内核/无用依赖并显式锁定禁止自动重启；`vm.vfs_cache_pressure` 与 TCP keepalive 仍为默认值。

## 2. 仓内变更与实机落地

- **`scripts/system_maintenance_cron.ps1`**：
  - 扩展 `[ValidateSet("bwg", "zz", "aliyun")]`，`aliyun` 默认调度按本地 CST 设为 `0 4 1 * *`（每月 1 日 04:00 CST，避开 02:20 保活、06:00 unattended-upgrades 与白天业务）；`bwg`/`zz` 默认 `0 14 1 * *` 保持不变。
  - 在 `verify_proxy_services()` 中增补已启用 `cpa-admission-cn.service` 与 `frps.service` 的维护后活性复验；剥离原文件误带 UTF-8 BOM。
  - 实机 `-Profile aliyun -Apply` 部署 `/usr/local/sbin/monthly-maintenance.sh`、`/etc/cron.d/vps-launcher-monthly-maintenance` 与 `/etc/logrotate.d/vps-launcher-monthly-maintenance`（备份目录 `/var/backups/v2ray-agent-maint.XwuWBU`）。
- **`scripts/aliyun_host_tuning.ps1`**（新增，默认只读，`-Apply` 持统一维护锁、带备份与 `ERR/HUP/INT/TERM` 回滚）：
  - `/etc/sysctl.d/99-vps-launcher-aliyun.conf`：`vm.vfs_cache_pressure=50`、`net.core.netdev_max_backlog=4096`、`net.ipv4.tcp_keepalive_time=600`、`tcp_keepalive_intvl=30`、`tcp_keepalive_probes=5`。
  - `/etc/apt/apt.conf.d/51vps-launcher-unattended-tuning`：开启 `Remove-Unused-Kernel-Packages` 与 `Remove-Unused-Dependencies`，锁定 `Automatic-Reboot "false"`。
  - `/etc/docker/daemon.json`：保留 `registry-mirrors`，补齐 `log-driver: json-file` 与 `log-opts: {"max-size": "10m", "max-file": "3"}`，仅执行 `systemctl reload docker`（SIGHUP，不重启运行中容器）。
  - 确认 `/etc/cron.d/vps-launcher-monthly-maintenance` 就绪后停用并禁用旧重复定时器 `qq-codex-bot-system-maintenance.timer`（保留原脚本与 unit 文件供回滚）。
  - 实机 `-Profile aliyun -Apply` 通过（备份目录 `/var/backups/aliyun-host-tuning.uu0G5n`）。
- **`scripts/aliyun_full_maintenance.ps1`**（新增，对标 `bwg_full_maintenance.ps1`）：
  - 支持 `-Mode Observe|RunNow` 与 `-RunIntegration`，串联 `cpa_aliyun_guardrails.ps1 -Observe`、`system_maintenance_cron.ps1 -Profile aliyun`、`aliyun_host_tuning.ps1 -Profile aliyun` 与（`RunNow` 时）`/usr/local/sbin/monthly-maintenance.sh` 及全量后置复验。
- **`tests/test_maintenance_cron_family.py`**：补齐 `aliyun` profile、CST 默认调度、宿主机调优安全/锁契约与全链编排行为测试。

## 3. 验收证据

- **实机全链 `RunNow`**（`run_id=20261209T155157Z-427a1d7f`，耗时 `2m11s`）：
  - `FULL_CHAIN_OK mode=RunNow profile=aliyun`。
  - `monthly-maintenance.sh` 完成 `linux-image-generic` 安装与 14 个 apt 包升级（`14 upgraded -> 0 upgraded`、`package-state-change=changed`、`kernel_meta_tracking=installed`、`FAILURE_SUMMARY=none`）。
  - `KERNEL_REBOOT_REQUIRED=pending running=6.8.0-100-generic installed=6.8.0-155-generic`，`REBOOT_REQUIRED=pending`（自动重启已禁用，待用户在低峰窗口择机重启以启用 `6.8.0-155-generic`）。
  - 后置复验：`ALIYUN_CPA_OBSERVE=OK`（4/4 投影 `MATCH`、`config_hardening=OK`、5 模型齐备、4 枚 WorkBuddy CN 凭据 `assumed_alive=4`、`fail2ban_cpa_cn=OK`）、`ALIYUN_HOST_TUNING_STATE=OK`（`docker`/`fail2ban`/`cron`/`frps`/`cpa-admission-cn` 全部 `active`，4 个容器零重启持续健康，可用内存 `905Mi`）。
- **本地验证**：
  - 全量并行门禁 `pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/run_gates.ps1 -RunParallel` 退出码 0（`CATALOG_CHECK=PASS`、`mypy` 175 源文件无错、`ruff`/`bandit` 通过、`2044 passed, 32 skipped, 954 subtests passed`）；`scripts/check_docs.py` 与 `git diff --check` 通过。
- **用户授权重启与新内核复验（2026-12-10 00:28–00:31 CST）**：
  - 按用户指令执行单机重启并运行 `scripts/aliyun_full_maintenance.ps1 -Mode Observe -RunIntegration`（`run_id=20261209T162929Z-fc18317d`，耗时 `20s`）：`FULL_CHAIN_OK mode=Observe profile=aliyun`。
  - 确认运行内核已切换为 `running_kernel=6.8.0-155-generic`、`reboot_required=none`、`ALIYUN_HOST_TUNING_STATE=OK`（`sysctl`/`unattended`/`docker log-opts`/停用旧定时器重启后均持久化生效）、`ALIYUN_CPA_OBSERVE=OK`，全部 5 项系统服务与 4 个容器均正常拉起（`caddy`/`astrbot`/`napcat` 全部 `healthy`）。
  - 公网端到端受控单发探活（`https://cpa.num01ren.top`，零重试）：`deepseek-v4.1-flash` 返回 `HTTP 200`、`PONG`、`1.04s`。

## 4. 回滚入口

- **远端系统维护回滚**：从 `/var/backups/v2ray-agent-maint.XwuWBU` 还原，或删除 `/etc/cron.d/vps-launcher-monthly-maintenance`、`/usr/local/sbin/monthly-maintenance.sh` 与 `/etc/logrotate.d/vps-launcher-monthly-maintenance`。
- **远端宿主机参数与定时器回滚**：从 `/var/backups/aliyun-host-tuning.uu0G5n` 恢复 `/etc/docker/daemon.json`、删除 `/etc/sysctl.d/99-vps-launcher-aliyun.conf` 与 `/etc/apt/apt.conf.d/51vps-launcher-unattended-tuning`、执行 `sysctl --system` 与 `systemctl reload docker`，并按需 `systemctl enable --now qq-codex-bot-system-maintenance.timer`。
- **本地代码回滚**：撤销 `scripts/system_maintenance_cron.ps1`、`scripts/aliyun_host_tuning.ps1`、`scripts/aliyun_full_maintenance.ps1`、`tests/test_maintenance_cron_family.py` 与本留证文档的本次切片。
