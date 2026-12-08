# Aliyun WorkBuddy CN 第三波批量吊销复核与 sweep 401 可见性留证（2026-12-08）

**性质**：只读取证 + 单发受控探针（零远端持久写入、零重启）。时间均为 UTC（本机 ff 整合操作机 18 提交 `02:15Z`，Aliyun 只读探针 `02:26Z`，深探针+单发刷新判别 `02:30Z`，`-Observe` 复验 `02:39Z`）。
**授权**：用户指令（2026-12-08）"阿里云 CPA 上的 workbuddy cn 是不是又有几个账号掉线，要重新登录？深挖根因，彻底修复。要尽量地保持长期在线"。

## 结论

1. **掉线确认**：5 枚 CN 凭据中 4 枚被上游吊销（`072197f7`/`297fa82d`/`6eba391d`/`9ed5b37e`），单发 mgmt keepalive POST（各一次、零重试）全部返回 `status=session-dead`（12153），只能由账号本人在管理面重登；唯一存活 `b08fc269` 同一探针返回 `status=refreshed`（rt 正常轮换，探针后 `fresh` 28d）。JWT `exp` 均未过期（文件层 `remaining≈27.4d`），管理面此前显示 `status=active`——僵尸态。
2. **死亡窗口（sweep 时间线，UTC）**：12-07 13:28Z sweep `refreshed=5 failed=0`（硬化插件换装后首扫全绿）→ 14:28Z–15:28Z 出现 `disabled=2` 抖动并于 16:28Z 自恢复（成因未查明，疑似管理面手动操作，期间刷新未受影响）→ 19:28Z 仍 `refreshed=5 failed=0` → 20:00:52Z 签到首现 401 → 20:28Z 起 sweep `refreshed=1 failed=4` 持续至探针时。**4 枚在 19:28Z–20:00Z 约 30 分钟窗口内同时死亡。**
3. **吊销选择特征（两波合并，n=9/9 单调）**：wave2 幸存者会龄 7.5h（12-07 12:29Z 重登、从未机器刷新），受害者 31.3h（12-06 12:40Z 同批登录，其中 `297fa82d` 13:29Z 曾受控刷新一次）；wave1（12-06 15:26Z，见 [12-07 根因复核](20261207-workbuddy-cn-session-revocation-root-cause.md)）受害者 41.7–73h、幸存者 2.8h。**两波存活均与会龄单调一致**；"机器刷新标记死亡"假说被 wave1 证伪（受害者从未被轮换仍全灭），刷新无害性亦未证实——16h max-age 探针与 [12-07 不变量](../runbooks/cpa-workbuddy-plugin.md)维持不变，本次**未**采纳"停用主动刷新"方案（年龄与刷新状态在全部样本中共线，无法区分）。
4. **检测链经真实事件补验通过**（12-07 台账"未验证"项闭环）：单发探针返回 `session-dead` 后，插件在 auth 文件写入 note → dry-run `reason=session_dead_marked` → `WORKBUDDY_SESSION_HEALTH needs_relogin=4` → `-Observe` 追加 `WORKBUDDY_RELOGIN_REQUIRED count=4`。
5. **暴露的可见性缺口与修复**：死号期间（12-08 02:20Z cron）健康行仍报 `assumed_alive=5`——文件级健康要等刷新探针跑过才翻转，而探针受 max-age 节流。修复：`-Observe` 新增 `==wb-sweep-recent==`（直读容器日志 26h 内 `credits sweep` 尾 6 行；末行 `failed>0` 时输出 `WORKBUDDY_SWEEP_401_SUSPECTED`），按需可见延迟从 ≤24h 降到 ≤1h，零上游增量流量（sweep 本就每小时在跑）。

## 改动

- `scripts/cpa_aliyun_guardrails.ps1`：observe heredoc 在会话健康块与 fail2ban 之间插入 `==wb-sweep-recent==` 块（`docker logs --since 26h` + `WORKBUDDY_SWEEP_401_SUSPECTED`）。observe 为本地生成、即传即执行的远端脚本，**无需任何远端持久化投影**。
- `tests/test_cpa_workbuddy_keepalive.py`：新增 `test_observe_surfaces_hourly_sweep_401`（钉扎 sweep 块存在、位于 fail2ban 之前、`--since 26h`）。

## 验证

- 聚焦：`pytest tests/test_cpa_workbuddy_keepalive.py` 16 passed + 2 subtests（含新增）。
- 实机 `-Observe`（`02:39Z`）：4 项 `drift=MATCH`、`config_hardening=OK`、`models_count=9`、`workbuddy_session_health=assumed_alive:1 needs_relogin:4`、`WORKBUDDY_SWEEP_401_SUSPECTED failed_last=4`、`fail2ban_cpa_cn=OK`、`ALIYUN_CPA_OBSERVE=OK workbuddy_needs_relogin=4`；容器 `Up 13 hours`（12-07 13:27Z 换装后未重启）。
- 全量门禁：`scripts/run_gates.ps1 -RunParallel` 退出码 0（`2021 passed, 32 skipped, 939 subtests passed`；`CATALOG_CHECK=PASS`，bandit/ruff/mypy 全绿）。
- 外部核对：`luode0320/cpa-workbuddy-plugin` `main` 仍无 hardening 合入（`08bf9048`），fork 分支 `fix/workbuddy-session-hardening`（`d535d5c`）在位，PR #5 未合并；WebFetch/网页读取配额耗尽（12-16 重置），官方文档未能进一步查证。

## 处置（待用户）

- 管理面（`cpa.num01ren.top/management.html`）重登 4 枚：`072197f7`/`297fa82d`/`6eba391d`/`9ed5b37e`，`login_region=cn`，不重建容器；重登后号自动回 `assumed_alive`，无需清 note。单一持有方纪律照旧（本机/Cockpit 勿触碰）。
- 重登后可跑 `scripts/cpa_aliyun_guardrails.ps1 -Profile aliyun -Observe` 复验（预期 `needs_relogin=0`、`wb_sweep=OK`）。

## 验收增补：用户重登一号与受控实战验收（02:51Z–02:56Z）

- 用户于管理面重登 `072197f7`（token `02:51:30Z` 签发，sid `9dfb35cb`→`67be437b`），并**删除**其余 3 枚死号（`297fa82d`/`6eba391d`/`9ed5b37e`；`-Observe` dry-run `scanned=2`，auth 目录仅存 2 枚）。
- 受控验收（全部单发、零重试）：`RELOGIN_PROBE` mgmt keepalive POST → `status=refreshed`（服务端确认存活，RT 正常轮换）；经 `127.0.0.1:8318` admission 单发 `deepseek-v4.1-flash` 对话 → `HTTP 200`、`PONG`、`0.80s`。
- `-Observe`（`02:55:21Z`）：`workbuddy_session_health=assumed_alive:2 needs_relogin:0`、`WORKBUDDY_SWEEP_401_SUSPECTED failed_last=4`（10:28 CST 末扫，为删除前窗口）、4 项投影 `MATCH`、`ALIYUN_CPA_OBSERVE=OK`。
- 池现状：`total=2`（`072197f7` + `b08fc269`，均 active/fresh 28d）。3 枚删除是否为终局处置待用户确认；若需恢复池深度，在管理面重新登录即可（文件随登录再生）。

## 长期在线边界（维持 12-07 结论并补强）

上游对 CN 离线会话的周期性批量吊销不可由客户端预防；两波数据显示**年轻会话（<~8h）幸存、老年会话被扫**的年龄相关性，但样本不足以钉死选择算法。可持续的客户端策略 = 保持池深度 + 死号即检即重登（sweep 可见性已补）+ 单一持有方；对可用性有硬要求时应降低对单 realm 依赖，而非加大保活力度。

## 回滚

本地 `git revert` 对应提交即可；observe 块为无状态远端执行，无远端恢复面。本次单发探针对 4 枚死号未产生可逆影响（会话本已吊销），对 `b08fc269` 完成一次常规轮换（原 rt 已被新 rt 取代，旧 token 不再有效属正常轮换语义）。
