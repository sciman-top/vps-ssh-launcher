# 2026-12-10 三台 VPS 性能优化、自动清理落地与 48h 错峰月度维护验收

- **范围**：`bwg`、`aliyun`、`zz`
- **锁与备份机制**：所有远端写入均在 `/run/vps-ssh-launcher-maintenance.lock` 排他锁下先备份后修改，具备 `ERR/HUP/INT/TERM` 回滚。

## 1. 参数优化与空间/内存清理

| 主机 | 磁盘使用率变化 | 内存/服务变化 | 关键持久化配置 | 备份目录 |
| --- | --- | --- | --- | --- |
| `bwg` | `76% (28G/40G) -> 31% (12G/40G)` | 7 项核心服务与 `cli-proxy-api` 容器无中断保持 `active` | `/etc/sysctl.d/99-vps-launcher-bwg.conf`、`51vps-launcher-unattended-tuning`、Docker `json-file` (`10m x 3`) | `/var/backups/bwg-perf-opt.N5s9Qw` |
| `zz` | `29% (5.5G/20G) -> 25% (4.7G/20G)` | 已用内存 `392Mi -> 322Mi`，停用空跑 `docker`/`containerd`/`snapd`，代理服务 `active` | `/etc/sysctl.d/99-vps-launcher-zz.conf` (`tcp_slow_start_after_idle=0`)、`51vps-launcher-unattended-tuning` | `/var/backups/zz-perf-opt.m7wcFR` |
| `aliyun` | `42% (16G/40G) -> 38% (14G/40G)` | 5 项核心服务与 4 个业务容器 `active/healthy`，journald 收紧至 `99.0M` | `/etc/sysctl.d/99-vps-launcher-aliyun-extra.conf`、`journald.conf.d/size-limit.conf` (`100M`) | `/var/backups/aliyun-perf-opt.cY79kh` |

## 2. 长期自动清理与 48h 错峰自动重启

- 修改 [scripts/system_maintenance_cron.ps1](../../scripts/system_maintenance_cron.ps1) 与 [tests/test_maintenance_wrapper_body.py](../../tests/test_maintenance_wrapper_body.py)：
  - 月度维护脚本新增 `apt-get clean`、`prune_verified_build_artifacts`（白名单构建目录 >14 天）、`prune_verified_backup_retention`（`v2ray-agent-core-update.*` / `nginx-camouflage.*` 保留最新 2 份且 >14 天才删）、`prune_verified_docker_build_and_old_cpa_images`（>14 天 Build Cache + 保留容器引用及每仓库最新 2 个 CPA 标签）。
  - 兼容已停用且禁用的 Docker 宿主机（仅当 `docker.service` 为 `active` 或 `enabled` 时才执行 `docker-daemon-preflight` 与容器/镜像清理）。
- 48h 错峰月度维护排期（每日 `unattended-upgrades` 保持禁用自动重启，月度受控窗口全开 `AUTO_REBOOT_ON_MAINT=1 AUTO_REBOOT_DELAY_MIN=15`）：
  - `bwg`：`0 14 1 * *` (UTC，每月 1 日 22:00 CST)
  - `aliyun`：`0 4 3 * *` (CST，每月 3 日 04:00 CST)
  - `zz`：`0 14 5 * *` (UTC，每月 5 日 22:00 CST)

## 3. 受控实战验收结果

- `zz`（`AUTO_REBOOT_ON_MAINT=0`）：`FAILURE_SUMMARY=none`，正确跳过已禁用的 `docker-daemon-preflight`，`xray`/`sing-box`/`nginx`/`fail2ban` 全部 `active`。
- `bwg`（`AUTO_REBOOT_ON_MAINT=0`）：`FAILURE_SUMMARY=none`，`DISK_ROOT_AFTER=/dev/sda3 40G 12G 26G 31% /`，7 项核心服务 `active`，`cli-proxy-api` 容器及 5 个保留镜像完好。
- `aliyun`：已同步投影最新脚本，`syntax-ok` / `logrotate-config-ok`。
