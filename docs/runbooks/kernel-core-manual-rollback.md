# 代理内核人工回滚（xray / sing-box）

wrapper 的自动回滚只覆盖升级事务内检测到的失败（版本/SHA-256/配置测试/
服务复验任一不过 → 从 `/var/backups/v2ray-agent-core-update.XXXXXX`
恢复二进制并报告 `ROLLBACK_VERIFIED`）。本页处理事务之外的人工回滚：升级
复验通过、cron 也报成功，但事后发现连接质量、路由或兼容性问题。

以下命令以 systemd 为例；OpenRC 主机将 `systemctl is-active/restart/start`
替换为对应的 `rc-service <unit> status/restart/start`，并保持同样的配置测试和
端口复验顺序。

## 前置

- 取共享锁（`exec 9>/run/vps-ssh-launcher-maintenance.lock; flock -n 9`）；
  两台主机的内核 wrapper、源脚本 updater 与月度维护 wrapper 均持统一新锁。
  zz 的原有 15 分钟受控自动重启策略已经由
  `system_maintenance_cron.ps1 -PreserveAutoReboot` 精确迁移并保留。
- 找到上次 `-Apply` 输出的 `APPLY_BACKUP_DIR`（默认
  `/var/backups/v2ray-agent-core-update.<10位随机>`，目录内是升级前二进制）。
- 逐台纪律（仅 `zz` / `bwg` 代理栈）：单机执行、第二条 SSH 复验、通过脚本自动验收外网畅通（`scripts/proxy_lane_acceptance.ps1 -Profile <bwg|zz>` 返回 `ACCEPTANCE_RESULT=PASS`）后即可自动推进下一台，无需人工确认网络。

## xray 回滚步骤

1. 记录现状（证据）：

   ```bash
   /etc/v2ray-agent/xray/xray version | head -1
   sha256sum /etc/v2ray-agent/xray/xray
   systemctl is-active xray
   ```

2. 恢复备份二进制并重启：

   ```bash
   systemctl stop xray
   cp -a /var/backups/v2ray-agent-core-update.<dir>/xray /etc/v2ray-agent/xray/xray
   systemctl start xray
   ```

3. 复验（第二条 SSH）：`xray run -test -confdir /etc/v2ray-agent/xray/conf`
   通过、`systemctl is-active xray` active、`ss -ltn` 端口在位、代理连通。
4. 收尾：把 wrapper 的 pin 改回旧版本号 + 旧二进制 SHA-256（重新
   `-Apply` 投影 wrapper），否则下个周五 cron 会把刚回滚的版本又升上去。

## sing-box 回滚步骤

1. 记录现状：`/etc/v2ray-agent/sing-box/sing-box version`、
   `systemctl is-active sing-box`、`sha256sum` 同上。
2. 恢复备份二进制与配置目录：

   ```bash
   systemctl stop sing-box
   cp -a /var/backups/v2ray-agent-core-update.<dir>/sing-box \
     /etc/v2ray-agent/sing-box/sing-box
   rm -rf /etc/v2ray-agent/sing-box/conf
   cp -a /var/backups/v2ray-agent-core-update.<dir>/conf \
     /etc/v2ray-agent/sing-box/conf
   systemctl start sing-box
   ```

   新 wrapper 的 `APPLY_BACKUP_DIR` 包含 `conf/`；如果旧备份没有该目录，先
   停止服务并从单独的配置备份恢复，禁止用空目录覆盖现网配置。
3. **配置是源片段与合并产物**：vasma 的 sing-box 安装/升级菜单会经
   `singBoxMergeConfig` 删除并重建 `conf/config.json`。恢复后先按
   [sing-box 配置迁移](singbox-core-update-migration.md) 的反向方向确认旧格式，
   再用旧二进制重建并检查：

   ```bash
   /etc/v2ray-agent/sing-box/sing-box merge config.json \
     -C /etc/v2ray-agent/sing-box/conf/config/ \
     -D /etc/v2ray-agent/sing-box/conf/
   /etc/v2ray-agent/sing-box/sing-box check \
     -c /etc/v2ray-agent/sing-box/conf/config.json
   ```

   不能只回滚 merged `config.json`；`conf/config/` 下的源片段才是下次 vasma
   合并的输入。
4. `ipv4_only` 路由规则检查：当前 wrapper 会写入并持久保留
   `/etc/v2ray-agent/sing-box/conf/config/99_vps_ssh_launcher_google_ipv4.json`，
   删除旧的全局片段后重新 merge。确认 merged 配置只有一条
   `action: resolve` + `strategy: ipv4_only`，并且带有完整的
   Google/Gemini `domain_suffix` 集；事务外手工操作后也按同样顺序重新 merge
   和 check。
5. 复验同 xray 第 3 步；收尾同样把 pin 改回旧版本并重投影 wrapper。

## wrapper 重投影纪律

- 回滚后立即把 `-Version`/`-InstalledSha256`（`-Sha256` 仍是兼容别名）pin 重置为
  回滚后实际运行的版本，并重新读取 `-VasmaSha256`，再执行：
  `vasma_kernel_update_cron.ps1 -Profile <profile> -Kernel <xray|sing-box>
  -Version <old-version> -InstalledSha256 <old-binary-sha256>
  -VasmaSha256 <current-vasma-sha256> -Apply`；否则 cron 的"latest 漂移
  UNVERIFIED"或重装逻辑会覆盖人工回滚。
- zz 的内核 wrapper 与月度 wrapper 均已收敛到当前仓库模板。月度重投影必须带
  `-PreserveAutoReboot`，安装器会要求既有 cron 精确匹配
  `AUTO_REBOOT_ON_MAINT=1 AUTO_REBOOT_DELAY_MIN=15`；缺失或不匹配时在写入前拒绝。
- vasma 菜单手动操作（sing-box 安装/升级或配置菜单）可能重建合并配置——任何
  事务外手动操作之后都按第 sing-box 步骤 4 重新 merge、check 并复查 `ipv4_only`
  源片段。

## 备份保留与人工清理

- wrapper 每次**真正升级**都会在 `/var/backups/v2ray-agent-core-update.*` 留一份
  "旧二进制 + sing-box 配置目录"快照。升级成功后 wrapper 会按 mtime 保留最新 8 份
  并删除更旧的（`PRUNE scope=core_backups policy=keep_8`），且**永不删除本次刚创建的
  那份**（它在下一次成功升级前仍是回滚源）。失败/回滚路径不触发清理。
- CPA guardrail 的 `-Apply`、`-RotatePath`、OAuth quarantine/restore，以及
  kernel/adapter/system-maintenance 的成功路径都对各自备份家族执行有界保留（keep 8）；
  失败或回滚路径不触发清理。涵盖 `/root/cpa-guardrails-backup-*`、
  `/root/cpa-oauth-quarantine-backup-*`、`/root/cpa-guardrails-path-backup-*`、
  `/var/backups/vps-ssh-launcher-*`、`/var/backups/google-ipv4-routing-*`、
  `/var/backups/v2ray-agent-{maint,script-update,renewtls-deploy}*`。
  strict doctor 的 `==host-hygiene==` 段仍会打印
  `maintenance_backups root=<dir> count=<n>`，用于发现旧版本遗留或清理失败；不要删当前
  事务正在使用的那一份。
- 备份目录增长与"待重启"一起由 `==host-hygiene==` 汇总（`reboot_required=present
  age_days=<n>`，≥30 天另报 `reboot_required_advisory=STALE_REBOOT_PENDING`），
  不再只留在远端日志里。

## 禁止

- 不用 vasma 菜单"再升一次"来修复坏升级：先回滚到已知好版本，再规划变更。
- 不跳过收尾的 pin 重投影：只回滚二进制会让周五 cron 自动升回坏版本。
- 不并行对两台主机执行回滚。

## zz 手动换芯（pin 未命中时）

zz 的 vasma 状态不感知旁路加装的 xray（头部仍显示 `核心: sing-box[运行中]`），
因此内核 wrapper 在 zz 仅 pin 命中时短路跳过。版本变更须受控手动换芯，顺序固定为
**备份 → 停服务 → 换二进制 → sha 验 → 启服务**，备份落
`/var/backups/xray-<ver>-manual-<date>`。

vasma 菜单管道仅对 bwg 有效：zz 的 xray wrapper 已按 profile 硬编码
`MENU_UPDATE_ALLOWED=0`，菜单驱动即 `exit 10 UNVERIFIED`。换芯后必须以匹配 pin
重新投影收口，否则下次 drift 门禁仍报漂移。
