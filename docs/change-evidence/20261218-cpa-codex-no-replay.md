# BWG Codex 过载重发例外关闭

依据用户确认 GLM 为 Coding Plan，以及“其它授权按你的推荐/建议自动执行修复和优化”，
将 BWG `upstream.codex.overload-retry.enabled` 从 true 改为 false。先前 4 秒后的一次
重发可能早于上游等待提示；现在原始过载交由 admission 冷却。关闭状态下的预算参数
保留，fork 二进制不变。GLM 保留并发 3、30 RPM，不虚构 TPM 或支出预算。

## 执行

回执 UTC `2026-12-17T16:39:20Z`，即北京时间 2026-12-18 00:39:20。
使用共享传输 `Invoke-LauncherRemoteCommand`，BWG 单机事务，维护锁、请求排空锁、
旧 policy SHA 检查和候选语义 diff 断言。预演 `DRY_RUN_OK`，正式 `ADMISSION_IDLE_OK`。
备份 config.yaml 与 cpa_policy.py 后写入，重启 `cli-proxy-api`，未重启 admission。
配置解析后仅 enabled 改变；YAML 序列化会改变排版。

- 执行器：本地 ignored `outputs/deploy-codex-no-replay-20261218.ps1`。
- 执行器 SHA256：`3733d2e0ec5f8e067befaee1507ca1477fcc26181c1a42e82a9d0fec89e96900`。
- 备份：`/opt/cliproxyapi/backups/20261217T163920.451500018Z-codex-no-replay`。
- 正式回执：`HEALTH_OK`、`POLICY_OK`、`NO_REPLAY_APPLIED`。
- 容器启动时间：`2026-12-17T16:39:20.721380801Z`。
- 二进制 SHA256：`21a0ccf73c1a34eec884a860dd9c6f9cef56ec7ff8b0150eac26edb0ed2767cd`。
- 镜像 digest：`sha256:d51250f110659090e180a026e2be21ec5915b8b2192a9896d7e418cdf384d433`。
- 新 policy 文件 SHA256：`73105bbbb96b8669535815d8720018038e3df4588613ca5f693c41a1dfc0c9bf`。

## 分层验证

| 层级 | 证据与边界 |
| --- | --- |
| repo_verified | Full 门禁 2203 passed、32 skipped、987 subtests passed；配置期望、apply 与 fixture 一致 |
| filesystem_projected | 部署校验 host/container config SHA 相同，policy 校验通过；代码提交 084da524 后最终 Observe 的 17 项全部 MATCH |
| host_loaded | 核心重启后 readiness HEALTH_OK、语义 policy OK、二进制 MATCH；未进行过载重发实测 |
| controlled-live | 未发送供应商生成请求，避免额外消耗和账号探测 |
| natural/live acceptance | 未来 OAuth 接入、缓存收益、质量与长期账号健康未验收 |

BWG `DOCTOR_CONTRACT_OBSERVE_FAILED` 中的 Antigravity `account_restricted` 持久锁
是既有状态，保留。提交前 policy 对旧 HEAD 的预期差异已在提交后复验消除。不得把 readiness 外推为总体 doctor
通过。保留窗口内 invalidated_oauth_token 与 served/requested 告警不证明当前账号封禁或降智。

Aliyun 串行只读复验 `ALIYUN_CPA_OBSERVE=OK`，未写配置、未重启、keepalive dry-run
`refreshed=0`。现有账号、API key、出口、UA、亲和、冷却与目录均保留。

## 回滚入口

若变更导致经证实的故障，先持有 `/run/vps-ssh-launcher-maintenance.lock` 与
`/run/cpa-admission/requests.lock` 的排他锁并确认排空，使用上述备份中的 config.yaml、
cpa_policy.py 恢复 `/opt/cliproxyapi/` 同名文件，重启 `cli-proxy-api`，复验
`python3 /opt/cliproxyapi/cpa-health.py readiness` 及备份策略。不得释放现有账号持久锁。
仓库策略须与恢复后的目标同步，Git 回滚本身不能恢复主机。事务已安装失败恢复 trap，
本次未触发回滚；未通过故意制造生产故障验证回滚路径。
