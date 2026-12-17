# CPA 客户端重试归因与本机配置收敛

## 依据与边界

用户要求核查客户端频繁重试及 Antigravity 保护锁是否可解除；此前已授权按建议修复。
本次未发送供应商生成探针、未清除持久锁、未重启 Codex 或 Cockpit。
取证及配置回执 UTC 2026-12-17T16:50Z，即北京时间 2026-12-18 00:50。

BWG 当前 access log 有 69 条外部 503。保留样例为 Responses POST、约 35–52ms
upstream_time、Retry-After 存在；前次聚合间隔中位数 3 秒。日志没有请求身份关联，
不能证明每一条属于同一会话、同一任务或重试，更不能把全部 503 归给一个进程。

本机确认的配置放大路径：Codex 当前 provider `codex_local_access` 指向
`http://localhost:5288/v1`，监听进程为 `cockpit-tools.exe`。原
request_max_retries=1、stream_max_retries=2。两个指向 BWG 的 Cockpit provider
sidecar 原 request-retry=1、streaming.bootstrap-retries=1。这些是可重复发送的
明确预算，不能从静态预算乘积推算实际流量放大倍数。

## 已执行修复

先解析 TOML，预演仅两个字段改变；解析 sidecar JSON 并按 BWG 上游筛选两个文件。
备份后三处写入并逐字节回读：

- `~/.codex/config.toml` 当前 provider request_max_retries、stream_max_retries 均设 0。
- 两个 BWG sidecar 的 request-retry、streaming.bootstrap-retries 均设 0。
- 保留其他渠道、凭据、URL、模型和账号配置。
- 备份目录：`~/.codex/backups/cpa-client-no-replay-20261217T165012Z`。
  其中 `0-config.toml` 为 Codex 原配置；`1-config.json` 对应 sidecar 9778，
  `2-config.json` 对应 sidecar 4163。备份含私有配置，不提交其内容。

回执 `DRY_RUN_OK files=3`、`CONFIG_APPLIED_NO_PROCESS_RESTART`。
filesystem_projected 已验证；未证实 Cockpit sidecar watcher 已加载，现有 Codex
会话也可能保留启动时预算。host_loaded 与自然重试改善均未验收；后续正常开启新会话
再检查。Cockpit 可能在重建配置时覆盖生成文件，本次未修改只读外置源码或伪称永久修复。

## Antigravity 判定

fresh read：持久状态 version=1、not_before=0、hold_reason=account_restricted；
healthz 同样报告人工锁，cooldown_active=false、models=[]、inflight/pending=0。
这证明当前是本地持久复核锁，不证明供应商账号仍受限或已经恢复。
尚无账号恢复证据且当前无模型，维持锁。清锁不等于解封；未来在官方账号恢复、
接入授权明确后，再按事故 runbook 核查 CPA 池停和 admission 两层状态，备份后有界恢复。

## 回滚

无并发写入时，将上述三份备份恢复至各自原路径；若已有后续编辑，先对比并仅恢复本次
四类重试字段，避免覆盖其他设置。配置回滚不证明现有进程已加载，也不要求结束当前会话。
