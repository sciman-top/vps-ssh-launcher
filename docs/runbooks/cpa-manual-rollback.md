# CPA 手动回滚与降级（bwg）

自动回滚只覆盖 updater 自己修改的 Compose 镜像声明和 guardrails `-Apply`
涉及的投影文件。本页处理自动机制之外的人工回滚：升级已被 updater 判定
成功但事后验收失败、config.yaml 被误改、镜像需要降级。

## 原则

- updater 策略是"不降级"：自动路径永远不会往回走，降级只能人工执行。
- 一切人工回滚先取锁：与 updater/内核/月度维护共用
  `/run/vps-ssh-launcher-maintenance.lock`（`flock -n`，拿不到锁就改时间窗，
  不排队）。
- 回滚到旧镜像 = 恢复旧 compose（digest 钉死）+ `--pull never`，绝不 `latest`。
- 人工确认与逐台纪律：`aliyun` 与 `bwg` 的 CPA 升级/降级/回滚必须先获人工确认，逐台单机执行并通过第二条 SSH 及 CPA 健康/单发探针复验（`aliyun` 与 `bwg` 之间的 CPA 变更不做并行）。

## 场景 A：升级后验收失败，手动退回旧版本

updater 的备份 compose 保存在 `/opt/cliproxyapi/backups/<ts>-from-<cur>/`，
且只在验证成功后才清理（按目录 mtime 保留最新 8 份）；运行中镜像、这 8 份备份
各自 `image-id` 记录的旧镜像，以及全部 fork 镜像都会按完整 image ID 保护，
不会因只保留目录而失去可用回滚镜像。更旧的备份 ID 不继续占用镜像保留窗口。

1. 找最近的成功更新备份：

   ```bash
   ls -dt /opt/cliproxyapi/backups/*-from-* | head -3
   ```

2. 记录当前状态（回滚证据）：

   ```bash
   docker inspect cli-proxy-api --format '{{.Config.Image}} {{.Image}}'
   sha256sum /opt/cliproxyapi/compose.yml
   ```

3. 恢复备份 compose 并启动（镜像身份由 compose 内 digest 引用 +
   `--pull never` 双重钉死）：

   ```bash
   cp -a /opt/cliproxyapi/backups/<dir>/compose.yml /opt/cliproxyapi/compose.yml
   docker compose -f /opt/cliproxyapi/compose.yml up -d --pull never
   ```

4. 复验：`python3 /opt/cliproxyapi/cpa-health.py readiness` →
   strict doctor（本地跑 guardrails 默认模式）全绿 → 一次 `gpt-6-luna`/
   `glm-5.3-flash` 单发生成确认。
5. 回滚后镜像与旧 compose 一致即完成；不要顺手 prune，等下一轮 updater。

若备份缺少 `image-id`，回滚前先用备份 compose 解析镜像，并核对 Docker 内仍存在
同一完整 ID；不得把可变 tag 的当前指向当作历史回滚证据。目录数超过 8 时，按
`stat -c '%Y %n'` 或 `ls -dt` 找最新备份；不要用字典序猜身份。备份目录、权限、
ID 文件或 compose 有异常时停止人工回滚，不删除来源不明的镜像或目录来“修复”。

## 场景 B：config.yaml 损坏 / provider 配置错误

guardrails `-Apply` 每次在 `/root/cpa-guardrails-backup-<UTC.nano>/`（权限
700）留 `config.yaml` 变更前副本：

1. `ls -dt /root/cpa-guardrails-backup-* | head -3` 选变更前时点。
2. 恢复副本（保持权限）：

   ```bash
   cp -a /root/cpa-guardrails-backup-<dir>/config.yaml /opt/cliproxyapi/config.yaml
   chmod 600 /opt/cliproxyapi/config.yaml
   docker restart cli-proxy-api
   ```

3. config 级 `oauth-excluded-models` 等不走热载，重启是唯一保证。
4. 复验同场景 A 第 4 步。

## 场景 C：投影文件漂移（doctor `==projection-drift==` FAIL）

doctor 锚定 HEAD blob：本地未提交就 `-Apply` 会让全部 projection drift 门 FAIL。处置
不是手改远端文件，而是对齐仓库：

- 远端是真源（比如带外改过）→ 把差异带回仓库、提交后再 `-Apply` 重投影。
- 仓库是真源 → 直接重跑 `-Apply`（写后即验 `PROJECTION_HASH_VERIFIED`）。

## guardrails 的远端写入动作清单

`scripts/cpa_bwg_guardrails.ps1` 仅允许 `bwg`，默认执行严格脱敏 doctor，
`-Observe` 才允许非阻断观察。写入动作：

- `-Apply`：按清单重投影远端文件。
- `-RotatePath`：轮换 capability path。
- `-QuarantineOAuthLuna` / `-RestoreOAuthLuna`
- `-QuarantineAntigravity` / `-RestoreAntigravity`
- `-QuarantineClaudeOAuth` / `-RestoreClaudeOAuth`：保留凭据；Claude 隔离会备份并投影
  marker-aware `cpa_policy.py`，改 provider 排除表并写隔离标记，热加载生效、不重启 CPA。
- `-DeactivateOAuthLuna`：销毁 Codex OAuth 凭据，**不可逆**。

## 禁止

- 不把本页步骤做成定时任务或无人值守流程；降级永远人工个案。
- 不用 `docker compose pull` + `latest` "降级"——那是升级到不确定版本。
- 不在人工回滚中删除或覆盖 `/opt/cliproxyapi/backups/`、`/root/cpa-guardrails-backup-*`；
  成功的 guardrail/updater 事务各自按 keep 8 有界清理，人工回滚只选择并读取需要的
  备份目录。
- 不在回滚窗口触碰 auth JSON（镜像回滚与凭据无关；凭据问题走
  [OAuth 失效恢复](cpa-oauth-failure-recovery.md)）。
