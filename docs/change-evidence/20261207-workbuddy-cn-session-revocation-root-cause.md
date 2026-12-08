# WorkBuddy CN 会话批量掉线根因复核与健康真相投影留证（2026-12-07）

> **2026-12-08 结论边界更正**：本文保留原始取证与操作记录，但“周期性批量吊销”“与刷新频率无关”等定性尚无官方配置或服务端事件证明。加固后又发生一波失效；Keycloak 官方说明 Idle/Max 与一次性 RT 均可能影响会话。以 [12-08 复核](20261208-workbuddy-cn-session-followup.md) 的根因分层和边界为准，不能把同步失效直接当作固定周期清扫证明。

**性质**：根因复核 + 真实远端写入（仅 Aliyun 保活脚本/cron/logrotate，零重启）。时间均为 UTC（Aliyun 首次只读探测 `12:15Z`，bwg 归档指纹对账 `12:4xZ`，零重启投影 `13:00:37Z`，`-Observe` 复验 `13:00:55Z`）。
**授权**：用户指令（2026-12-07）“WorkBuddy CN 经常掉线要重新登录，深挖根因彻底修复”。

## 结论

同日并行会话的 [keepalive 修复台账](20261207-aliyun-workbuddy-keepalive-fix.md) 把 12153 归因为“长期未 refresh 被回收离线会话”。本次取证**不支持这一归因**：

- **刷新频率不是判据**。12-06 迁到 Aliyun 的 5 枚凭据，其 refresh token 指纹与 bwg 归档件逐枚相同（`bfac460bea`/`a035f4a680`/`2adf474614`/`a969a2a137`/`9e213fade3`），即迁移后没有任何 CPA 实例轮换过它们；其中 `b08fc269` 距上次签发仅 41.7 小时即被吊销，而它在 12-04/05 那一波里活过了同样的时长。11 月登录的会话 28–31 天不刷新仍然存活。
- **主机与出口不是判据**。死亡同时发生在 bwg（美国出口）与 Aliyun（国内出口）。
- **本机第二持有方不是这 5 枚的死因**。本机 Cockpit Tools 账号库自 12-03 18:10Z 起未变，其中 4 枚从未进入该库。

**根因 = 上游对 CN realm 离线会话的周期性批量吊销**（12153 “Offline user session not found” / “invalid_grant: refresh token revoked”）。社区在同期多部署独立记录了同一现象与波次（见下），结论一致：与登录时长、出口 IP、刷新频率、是否暂停使用均无关；重登可恢复；会话清扫无法由客户端预防。

社区来源（仅作查证输入）：`misakano7545/workbuddy2api-panel#296`（11-27 / 12-01 / 12-04 / 12-07 四波；“每天保活 + 余额刷新全程没停，一起灭”；“刚签发 32 分钟的 token 也被 401”）、`yreidev/workbuddy2api-panel#22`（12-07 “12153 session dead”）。**官方文档未能查证**：WebSearch 与网页阅读配额已耗尽（12-16 重置），CPA 上游 issue 检索 `12153` / `Offline user session` 零命中。

## 本仓的三个可操作缺口（客户端侧）

上游清扫无法阻止，但以下三项让清扫的后果比必要程度更重：

1. **单一持有方被破坏**（12-05 已实锤，本次确认仍是风险）：WorkBuddy 的 refresh token 是单次轮换型，同一会话被两方持有时，旧 token 再次使用即吊销整个会话（12153）。社区同题：`magpie-community/plugins#332`、`yetone/magpie#8763`。
2. **死亡不可见**：JWT `exp` 仍在未来，管理面显示正常；保活助手此前按 `fresh` 判定，只有到期前 7 天才会触碰。9 枚 CN 号在约 3 天内全部死亡，期间 `-Observe` 始终报 OK。
3. **探测延迟**：插件 `markSessionDead` 只写 `note`、不写 `disabled`（上游 manual-toggle-only 策略），定时探活间隔 4 小时（`active_ping.go` `defaultActivePingInterval`），期间死号仍可能被调度命中。

## 本次改动

- **`scripts/remote/cpa_workbuddy_keepalive.py`**：每次运行输出一行 `WORKBUDDY_SESSION_HEALTH`（`total / assumed_alive / probe_failed / needs_relogin / disabled / unusable` 及需重登的文件名前缀）。分桶只依据服务端确认的信号（`note` 含 12153、refresh token 过期、顶层 `test_failed`），`assumed_alive` 刻意不叫 alive——JWT 未过期不构成会话存活的证据。有刷新被拒的运行会重扫一次以报告运行后真相。文档字符串改正了根因表述。
- **`scripts/cpa_aliyun_guardrails.ps1`**：
  - `-Observe` 解析健康行，输出 `workbuddy_session_health=…`；存在需重登账号时追加 `WORKBUDDY_RELOGIN_REQUIRED count= ids= action=…`，并在 `ALIYUN_CPA_OBSERVE=OK` 后追加 ` workbuddy_needs_relogin=N`。这是观察项而非漂移门：需重登只能由账号本人处理，不应让无关维护失败。
  - `-Apply -KeepaliveOnly`：只投影保活脚本与 cron/logrotate，不重建 CPA 容器、不重启 admission、不动 Caddy/Fail2Ban。保活脚本是独立 cron 程序，无需重启网关；重建会掐断在途流并丢弃进行中的 OAuth 登录状态。
  - 备份加入保活脚本、cron 与 logrotate；cron 与 logrotate 文件同名，备份名加 `cron.d-` / `logrotate.d-` 前缀以免互相覆盖。
- **`tests/test_cpa_workbuddy_keepalive.py`**：新增健康分桶、单条健康行位置、`-Observe` 抬升、`-KeepaliveOnly` 零重启顺序、备份不覆盖的断言。

## 验证

- 本地：`pytest tests/test_cpa_workbuddy_keepalive.py` 12 passed + 2 subtests；相关集 `-k "workbuddy or aliyun or keepalive or guardrail"` 147 passed / 1 skipped（POSIX 专用）；ruff check / format、mypy、bandit 对改动文件全绿。内嵌 bash here-string（observe 161 行、apply 231 行）与 Python heredoc 均通过语法解析；`-Observe` 的解析逻辑以三种样例健康行实跑验证。
- Aliyun 零重启投影（两次，均未重建容器）：
  - `13:00:37Z`：备份 `/root/cpa-aliyun-guardrails-backup-20261207T130037.461961946Z`，保活脚本 `3270fdf0adf7`。
  - `13:08:43Z`（含备份同名修复）：备份 `/root/cpa-aliyun-guardrails-backup-20261207T130843.158089823Z`，保活脚本 `b39a07f3f09e`；备份内 `cron.d-…` 与 `logrotate.d-…` 两份内容已分别核对。
- 并行会话随后在同一文件上追加了刷新前磁盘复核、`429` 中止与指纹日志，并再次经零重启路径投影；`13:22Z` `-Observe` 复验：4 项 `MATCH`（保活脚本 `ebbc97940f65`）、`ALIYUN_CPA_OBSERVE=OK`、`WORKBUDDY_SESSION_HEALTH total=5 assumed_alive=5 needs_relogin=0`。容器 `created/started=2026-12-07T12:27:29Z`、`restarts=0`，自始至终未重启。
- **未验证**：健康行在真实吊销事件中的表现（当前 5 枚均健康）；下次 cron（`20 2,10,18 * * *`）的首次实际运行——日志里尚无 `13:00Z` 之后的运行记录。
- 同日按用户授权改写了 runbook 文首“核心不变量”：删除“长期不调用 refresh 会被销毁离线会话”的因果与“严禁跨出口搬运存量会话”的禁令（迁移号死亡是上游清扫所致，同一时刻未迁移的 4 枚同样死亡），保留并补全了定时刷新、磁盘复核、`429` 中止与单一持有方约束。

## 回滚

自 `/root/cpa-aliyun-guardrails-backup-20261207T130037.461961946Z` 恢复 `cpa-workbuddy-keepalive.py`（本次改动前的 `45052731165d…`，不含并行会话的后续追加）；或本地 revert 对应提交后再次 `-Apply -KeepaliveOnly`。无需重启任何服务。

## 处置手册

1. **掉线时**：`scripts/cpa_aliyun_guardrails.ps1 -Observe`，读 `WORKBUDDY_RELOGIN_REQUIRED` 的 `ids`。这些号只能由账号本人在 Aliyun 管理面重登（`login_region=cn`）；agent 不代登录。
2. **重登时**：不要重建容器（会丢弃登录状态）。重登后号会自动回到 `assumed_alive`，无需清除 note。
3. **单一持有方**：Aliyun 托管的号不要在本机 Cockpit Tools / WorkBuddy 客户端登录、刷新或切号；bwg 侧保持 WorkBuddy 插件禁用、凭据归档。
4. **不要**以提高刷新频率、更换出口、提前降频来应对 12153——本台账与社区数据均表明无效。
5. **容量预期**：CN 车道会周期性损失部分或全部账号直至重登，这是上游行为。对可用性有硬要求时，应降低对单 realm 的依赖，而不是加大保活力度。
