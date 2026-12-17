# CPA developer 指令保真修复双机部署

用户已明确授权按审查建议自动执行修复与优化。源代码提交为 `dac138f6`，仅将两个
Antigravity developer 兼容 helper 限定到 `antigravity-oauth`。其他车道保留原请求字节。
参考 [完整审查](../runbooks/cpa-model-account-multi-channel.md)。

## 执行与证据时间

本机任务日期为 2026-12-18。远端回执原样为 2026-12-17T16:06–16:09Z，换算北京时间
2026-12-18 00:06–00:09。以下采用回执原始 UTC 时间，未修改主机时钟。

按 Aliyun → BWG 串行执行。使用共享远程传输入口，排他维护锁及 requests 排空锁，
旧源码与 pin 一致性检查、候选编译检查、备份、失败恢复 trap、重启及最终健康断言。
Aliyun dry-run 返回 `DRY_RUN_OK`。BWG dry-run 返回 `DRY_RUN_BUSY`，随后正式事务在
30 秒排空窗口内取得锁并确认 `ADMISSION_IDLE_OK`，完成切换。

执行脚本保存在本地 ignored outputs，未把带源码 payload 的临时部署器加入仓库。

| 本地脚本 | SHA256 |
| --- | --- |
| `outputs/deploy-admission-aliyun-preservation-20261218.ps1` | `b9d55af8c65a4d9ead779c1843c293079b95eac8f3ac01e3b82b66cd10c3cc7b` |
| `outputs/deploy-admission-preservation-20261218.ps1` | `006b5ed82bfbec4b1a9f198de65ab725d3bcb9202d4b4d17469b9a11d3155b86` |

## 变更与验证

旧 admission SHA 为 `3881e4e2dc44ed34a099bab2d022d88b346f4a4eb3e25ab3291b26223ea069c4`，
新 SHA 为 `ea7c00f943a27049b7f3c0fe3a1566fafedcba9138f06ac562e88cfd64a6d41e`。

| 层级 | Aliyun | BWG |
| --- | --- | --- |
| repo_verified | 复用 Full 2198 passed、32 skipped、987 subtests passed，以及定向 498 passed、3 skipped | 同一候选 |
| filesystem_projected | 5 项 MATCH，源码及 pin 一致 | 17 项 MATCH，源码、pin 及请求 guard 代际一致 |
| host_loaded | `cpa-admission-cn` 重启后完整性与 healthz 通过，Observe OK | `cpa-admission` 重启后完整性与 healthz 通过，doctor admission-health OK |
| controlled-live | 本次未发供应商生成请求 | 本次未发供应商生成请求 |
| natural/live acceptance | 待后续自然使用验证缓存、指令遵循和质量 | 待后续自然使用验证缓存、指令遵循和质量 |

复验命令为 `scripts/cpa_aliyun_guardrails.ps1 -Observe` 及
`scripts/cpa_bwg_guardrails.ps1 -Observe`，均由 `pwsh -NoProfile -File` 调用。
Aliyun 输出 `ALIYUN_CPA_OBSERVE=OK`，8 模型目录和 ownership 一致，WB/Trae
持久风险状态可用。BWG 二进制 hash MATCH，容器保持原 started 时间，admission 与 nginx
语法通过。总结果为 `DOCTOR_CONTRACT_OBSERVE_FAILED`，对应既有 Antigravity
`account_restricted` 人工复核锁。历史 token invalidated 台账和 Trae 名称别名告警仍需按
审查文档的作用域解释。

本次只重启 admission。保留供应商冷却和账号状态，WB/Trae lane 仍为并发 1、10 RPM、
最小间隔 4 秒。Admission 重启可能重置内存 RPM 窗口并使变动后的提示前缀首次缓存失配，
供应商侧额度和持久 hold 继续约束请求。

## 备份与回滚

Aliyun 备份目录为
`/opt/cliproxyapi-cn/backups/20261217T160637.067758234Z-admission-20261218-developer-preservation`，
包含 `cpa-admission.py` 与 `cpa-admission.sha256`。
BWG 备份目录为
`/opt/cliproxyapi/backups/20261217T160719.685549586Z-admission-20261218-developer-preservation`，
另含 `cpa_request_guard.py`。

回滚时先取得维护锁与排空锁，恢复各备份文件到原路径。Aliyun 源码路径为
`/opt/cliproxyapi-cn/cpa-admission.py`，BWG 为 `/opt/cliproxyapi/cpa-admission.py`。
pin 均恢复至 `/etc/vps-ssh-launcher/cpa-admission.sha256`，BWG guard 恢复至
`/usr/local/libexec/cpa_request_guard.py`。分别执行对应完整性检查后，重启
`cpa-admission-cn` 或 `cpa-admission`，确认 healthz 和 Observe。回滚仓库源码时须同步
恢复 pin，避免下一次投影重新覆盖。此次无需触发回滚。
