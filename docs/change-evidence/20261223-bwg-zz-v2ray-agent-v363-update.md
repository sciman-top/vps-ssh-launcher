# 2026-12-23 bwg + zz v2ray-agent / vasma 脚本升级至 v3.6.3

## 摘要

- 变更目标：将仓库固定源与 `bwg`、`zz` 两台 VPS 上的 `/etc/v2ray-agent/install.sh`（`/usr/bin/vasma`）从 `v3.5.45` 升级至上游最新 `v3.6.3`，并同步刷新两台 VPS 的 `xray` / `sing-box` 内核周更 wrapper `VasmaSha256` pin。
- 执行方式：按 runbook 与双机串行边界，先审查上游 `v3.6.1-v3.6.3` 差异，更新仓内 pin 与契约测试；先完成 `bwg` 投影、升级、kernel pin 同步与复验确认正常后，再执行 `zz`。
- 上游源：
  - Repository: `https://github.com/mack-a/v2ray-agent`
  - Commit: `20875d5272fdc6338601b147172d05eda693aed4` (`v3.6.3`, 2026-12-23)
  - `install.sh` SHA-256: `af2e7870a64cf3afd0fc98b1577af91040b81cb03451bf21ae9b384fb160f664` (`550202` bytes)

## 上游破坏性更新评估

对比 `v3.5.45` (`527e5c21`) 与 `v3.6.3` (`20875d52`) 的 `install.sh` 源码：

- 主要改动集中于：重装/核心切换配置清理、Xray 与 sing-box 路径隔离、双核共存逻辑、sing-box 黑名单与分流规则执行顺序、跨核心账号迁移/回滚，以及 `v3.6.3` 规则匹配避免不必要 DNS 查询。
- 本仓自动化链路依赖的 `coreVersionManageMenu`、`xrayVersionManageMenu`、`singBoxVersionManageMenu`、`installCronTLS` 均为 0 行改动；`menu` 仅版本号变更；`cronFunction` 中 `RenewTLS` 分支未改动（仅 `UpdateGeo` 新增 `$coreInstallType == 1` 保护）。
- `vps-launcher-v2ray-agent-update.sh` 仅原子替换 `/etc/v2ray-agent/install.sh`，不执行安装器、不修改代理配置、不重启服务；升级脚本本身不会触发 `v3.6.x` 的重装/清理流程。

## 逐台执行与验证证据

### 1. `bwg`（先执行并复验）

- 投影新版 updater：`RUNTIME_VERIFY_OK` / `UPDATER_PROJECTED`，备份 `/var/backups/v2ray-agent-script-update-deploy.1MOLcQ`，`UPDATER_SHA256=de649da0f626e7aa42bdea91bb024decc3b85c9b42d528059c939b480f61681f`。
- 脚本更新与无变化回放：
  - `--check`: `CHECK_UPDATE_AVAILABLE` + `SERVICES_OK`
  - `--apply`: `APPLIED backup=/var/backups/v2ray-agent-script-update.6iQXIK sha=af2e7870a64cf3afd0fc98b1577af91040b81cb03451bf21ae9b384fb160f664 version=v3.6.3` + `SERVICES_OK`
  - 二次 `--apply`: `NO_CHANGE` + `SERVICES_OK`
- 内核 wrapper `VasmaSha256` 同步重投影：
  - `xray` (`v26.11.9`): `APPLY_BACKUP_DIR=/var/backups/v2ray-agent-maint.0C8uzT`
  - `sing-box` (`v1.14.4`): `APPLY_BACKUP_DIR=/var/backups/v2ray-agent-maint.0tNs8x`
  - `pin_freshness`: `auto_update_xray.sh` 与 `auto_update_singbox.sh` 均为 `vasma_pin=fresh binary_pin=fresh`。
- 伪装首页恢复与全量受控实战验收：
  - `nginx_camouflage_site.ps1 -Profile bwg -Apply`: `CAMOUFLAGE_APPLIED`，`APPLY_BACKUP_DIR=/var/backups/nginx-camouflage.dLadyq`，`ROOT_INDEX_SHA=f73eb0c205ab5fc26440de63f5ee4ab873c568c1023faee7110da3ab8364247c`。
  - 锁忙负路径演练：`flock -x /run/vps-ssh-launcher-maintenance.lock` 下执行 updater 返回 `LOCK_BUSY_RC=75`，`SHA_UNCHANGED=yes`。
  - 内核周更 wrapper 无变更实战回放：`auto_update_xray.sh` 与 `auto_update_singbox.sh` 均通过新 `v3.6.3` 锚点与 hash 校验，输出 `pinned ... version and hash already match; skip reinstall`。
  - `proxy_lane_acceptance.ps1 -Profile bwg`: 全部 8 条车道（`reality-xray`、`reality-xray-alt`、`reality-fallback`、`xhttp-reality`、`xhttp-tls`、`cdn-ws`、`hysteria2-base`、`hysteria2-obfs`）均 `PASS`，`ACCEPTANCE_RESULT=PASS`。
  - `proxy_hardening_drift.ps1 -Profile bwg`: `HARDENING_DRIFT=NONE`（`v2ray_updater=script-ok`、`v2ray_updater_cron=ok`、`v2ray_install=ok`、`camouflage=ok`、`stealth=applied`、`cdn_edge=200`）。

### 2. `zz`（确认 `bwg` 正常后执行）

- 投影新版 updater：`RUNTIME_VERIFY_OK` / `UPDATER_PROJECTED`，备份 `/var/backups/v2ray-agent-script-update-deploy.1WhPqw`，`UPDATER_SHA256=de649da0f626e7aa42bdea91bb024decc3b85c9b42d528059c939b480f61681f`。
- 脚本更新与无变化回放：
  - `--check`: `CHECK_UPDATE_AVAILABLE` + `SERVICES_OK`
  - `--apply`: `APPLIED backup=/var/backups/v2ray-agent-script-update.58Arjv sha=af2e7870a64cf3afd0fc98b1577af91040b81cb03451bf21ae9b384fb160f664 version=v3.6.3` + `SERVICES_OK`
  - 二次 `--apply`: `NO_CHANGE` + `SERVICES_OK`
- 内核 wrapper `VasmaSha256` 同步重投影：
  - `xray` (`v26.11.9`): `APPLY_BACKUP_DIR=/var/backups/v2ray-agent-maint.ZWU0E5`
  - `sing-box` (`v1.14.4`): `APPLY_BACKUP_DIR=/var/backups/v2ray-agent-maint.lE8txo`
  - `pin_freshness`: `auto_update_xray.sh` 与 `auto_update_singbox.sh` 均为 `vasma_pin=fresh binary_pin=fresh`。
- 伪装首页恢复与全量受控实战验收：
  - `nginx_camouflage_site.ps1 -Profile zz -Apply`: `CAMOUFLAGE_APPLIED`，`APPLY_BACKUP_DIR=/var/backups/nginx-camouflage.11maMW`，`ROOT_INDEX_SHA=f73eb0c205ab5fc26440de63f5ee4ab873c568c1023faee7110da3ab8364247c`。
  - 锁忙负路径演练：`flock -x /run/vps-ssh-launcher-maintenance.lock` 下执行 updater 返回 `LOCK_BUSY_RC=75`，`SHA_UNCHANGED=yes`。
  - 内核周更 wrapper 无变更实战回放：`auto_update_xray.sh` 与 `auto_update_singbox.sh` 均通过新 `v3.6.3` 锚点与 hash 校验，输出 `pinned ... version and hash already match; skip reinstall`。
  - `proxy_lane_acceptance.ps1 -Profile zz`: 全部 8 条车道（`reality-xray`、`reality-xray-alt`、`reality-fallback`、`xhttp-reality`、`xhttp-tls`、`cdn-ws`、`hysteria2-base`、`hysteria2-obfs`）均 `PASS`，`ACCEPTANCE_RESULT=PASS`。
  - `proxy_hardening_drift.ps1 -Profile zz`: `HARDENING_DRIFT=NONE`（`v2ray_updater=script-ok`、`v2ray_updater_cron=ok`、`v2ray_install=ok`、`camouflage=ok`、`stealth=applied`、`cdn_edge=200`、`stale_firewall=none`、`firewall_baseline=applied`）。

## 回滚入口

- `bwg`:
  - 管理脚本：`/var/backups/v2ray-agent-script-update.6iQXIK/install.sh`
  - 更新器部署：`/var/backups/v2ray-agent-script-update-deploy.1MOLcQ`
  - 内核 wrapper：`/var/backups/v2ray-agent-maint.0C8uzT`、`0tNs8x`
  - 伪装首页：`/var/backups/nginx-camouflage.dLadyq`
- `zz`:
  - 管理脚本：`/var/backups/v2ray-agent-script-update.58Arjv/install.sh`
  - 更新器部署：`/var/backups/v2ray-agent-script-update-deploy.1WhPqw`
  - 内核 wrapper：`/var/backups/v2ray-agent-maint.ZWU0E5`、`lE8txo`
  - 伪装首页：`/var/backups/nginx-camouflage.11maMW`
