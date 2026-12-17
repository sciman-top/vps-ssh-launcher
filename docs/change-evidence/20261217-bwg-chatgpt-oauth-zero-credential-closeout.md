# BWG ChatGPT OAuth 清零态对账 + 残留清理（2026-12-17）

**性质**：真实远端写入的证据留档（redaction-first）。时间均为 UTC。用户自行删除凭证一次；
本任务远端写入一次（残留清理，备份先行）。零回滚、零服务重启。

## 裁决与授权

1. **凭证删除（用户操作）**：用户 2026-12-17 经 CPAMC 管理面板删除 BWG 唯一 ChatGPT OAuth
   凭证 `codex-1c3cf6c3-…-plus.json`。实证：容器 gin 日志 `04:31:51Z DELETE
   /v8/management/credentials → 200`，紧跟 GET 复读；24h 窗内唯一一次 DELETE。时间线：
   12-12 首删 → 12-14 重挂 → 12-15 上游吊销（第二例）→ 12-16 重登恢复 → 本次二度删除。
2. **收口授权（用户，2026-12-17）**：按 AI 推荐连续执行——残留清理=做；catalog 摘名=判否
   零动作；aliyun 对账=只读。

## 只读对账（删除后五面，全净）

| 面 | 结果 |
|---|---|
| 删除事件 | gin 日志 `04:31:51Z DELETE → 200`（唯一一次） |
| auth 面 | `/opt/cliproxyapi/auth` 无 codex json；仅余 7 个 workbuddyai + `kv.db` + 两项残留（见下） |
| admission 面 | `chatgpt-risk.json` 干净形 `{"hold_reason": null, "not_before": 0, "version": 1}`；近 2h `lane_hold_latched` 0 条；healthz hold=null |
| 容器面 | `RestartCount=0`（12-16 15:33Z 起），热态一致 |
| 邻面 | zhipu/workbuddy/traework 全绿；`gpt-6.2-astra`/`gpt-6-astra` 走 direct API key，不受影响；aliyun QQ watchdog GPT 回切 canary 自带 30min 门控自吸收 |

纪律执行：未对 `gpt-6-luna` 等 OAuth 名发任何实弹探针（清零态=勿再探，12-12 判据）；
`/v1/models` 仅无 key 直探一次（401 `Missing API key`=门控非异常）。

## 摘名判否（manifest 保留 5 名声明：luna/6.1-sol/6.1-terra/6.2-sol/6.3-astra）

1. `cpa_catalog_check.py` 为纯仓内一致性检查（manifest ↔ 夹具 ↔ 入口点互查；`live_aliases`
   亦从 manifest 推导），不连远端 live 目录——声明保留即门禁恒绿。
2. [目录变更清单](../runbooks/cpa-catalog-change-checklist.md) 前置铁律：目录退役须用户显式
   指令；凭证删除 ≠ 目录指令。
3. claude-oauth 先例（10-20）：路由摘出 manifest 发生在账号封停 + 用户指令，本车道有重登
   恢复路径且用户有 12-14 重挂先例——保留声明使重挂=放回凭证即热加载，零配置。
4. 摘名事务重量级（full gates + 夹具四面手改），对自愈降级态不成比例（R5/R6）。
   12-12→12-14 同态存活 2 天并顺利完成 v8.1.24 换芯。

## 事务：残留清理（唯一远端写入，`10:35:10Z`）

对象两项（清单见 12-17 对账）：

- `codex-1c3cf6c3-…-plus.json.lock`——0 字节旧锁文件（2026-10-12 遗留，跨两代凭证存活）。
- `.codex-refresh/`——OAuth 刷新 worker 的 receipt 快照目录：10 个哈希名子目录各含一个小
  `receipt` 文件（40–4107 字节），日期 11-12→12-15 与历次凭据世代/吊销事件吻合；最新一件
  43h 前（12-15 15:29Z，即第二例吊销恢复窗）。

守卫双过：① auth 目录无 codex json；② 目录内最新文件 mtime > 24h。随后：

- 备份：`/opt/cliproxyapi/backup-chatgpt-oauth-leftovers-20261217T103510Z.tar`（22 项，
  sha256 `9db5193a…`，0600，位于 auth 目录外不触发 watcher）。
- 删除两项；20 秒复生检查=零复生；healthz `status=ok`、`RestartCount=0`、近 3m 容器日志
  无异常行。

## aliyun 对账（只读，`10:31Z`）

`/opt/cliproxyapi/auth` 无任何 codex/chatgpt 条目、无 `.codex-refresh`——双机凭据面一致清零，
无需动作。

## 现行态与回滚

- 现行态：chatgpt-oauth 车道=无凭据清零态在役（可选降级态）；manifest 与夹具保留 5 名声明，
  门禁不受影响；admission 对该车道请求按无上游 fail-closed。重挂=凭证文件放回即热加载
  （12-14 先例零配置）；届时 hold 门按 12-16 契约核对（hold 释放前不得换芯）。
- 回滚：`tar -C /opt/cliproxyapi/auth -xf /opt/cliproxyapi/backup-chatgpt-oauth-leftovers-20261217T103510Z.tar`
  （root；无需重启，20s 窗已证零复生、daemon 不依赖两残留项）。
- 5 名的 catalog 摘名保持开放=用户裁决项，仅在未来决定长期放弃该车道时按目录变更清单执行。
