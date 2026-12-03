# CPA 429 离线审计与配置事务补强（2026-12-03）

## 范围与结果

提交 `7ec754c` 撤除 Antigravity system 层裸词替换表，保留强锚定身份句；
离线模拟改为按 v8.1.13 源码核对的 Go regexp 执行夹具。
回环捕获只落脱敏回执，正文在内存审计，所有头值遮盖；拒绝无效/超限请求并限制等待时间。
升级审计出现结构差异返回非零，必须审查后更新基线。历史回执不证明新规则效果。
配置写入补持久化、相同内容免重写、并发修改检查，重启后验证容器挂载字节。
此事务有备份、排空和重启，不宣称单文件 bind-mount 的无中断热重载。

## 验证

- Full 门禁退出 0：1953 passed、32 skipped、914 subtests passed。
- Windows 跳过的 Linux writer 检查在 WSL 独立运行：3 passed。
- Go 托管规则：6 checked、0 failures。
- 已有真实 Claude Code 首轮样本在五条非原生车道离线重放：均 idempotent=true、leak_count=0。
  本轮不新增真实 AI 上游请求；已知规则零命中不等于未知指纹全部消失。
- `-AuditProjection` 退出 0，`CPA_PROJECTION_AUDIT=PASS`。
- BWG `-Apply` 退出 0，`GUARDRAILS_APPLIED`、`config-mount-bytes=MATCH`、
  `READY_STATUS=200`、`HEALTH_OK`。
- strict doctor 退出 0，`DOCTOR_CONTRACT_OK`。
- 后置只读查询：容器配置哈希与宿主一致、sensitive-words-replace={}、
  request-retry=0、max-retry-credentials=1。
- 部署后 5 分钟、最多 1500 行日志读回 97 行：所检查的正则/配置加载错误均为 0。

## 证据边界与回滚

达到 repo_verified、filesystem_projected 和受控 host_loaded；未新增自然流量 live_accepted 结论。
管理面仅有哈希密钥可用，未尝试认证，管理接口内存配置对齐仍未验证。
Go 夹具不代替生产 translator/executor 回放；客户端全进程出站隔离不是回环监听器能保证的。
本轮复用历史首轮样本，不证明新客户端版本已完成隔离抓包和升级放行。

备份 `/root/cpa-guardrails-backup-20261203T134325.490285277Z`。
恢复时在维护与请求排空锁内按既有 guardrail rollback 恢复该备份配置和投影脚本，
重启 CPA，复核挂载字节、readiness、策略与严格 doctor；不清理风险/冷却状态。
Git 回滚仅撤本轮切片，不能代替远端恢复。

## 后续受控实战复验

用户要求补齐模拟/受控实战后，对当前镜像 `v8.1.13-daily-cap-wire` fresh read：
配置挂载哈希一致、裸词表为空、request-retry=0、max-retry-credentials=1，admission 健康且
Antigravity 未处冷却。通过本机 8318 admission 发出一次最小正向请求：
`gemini-4-hydrogen-xhigh`、要求回复 PONG；HTTP 200、预期文本匹配、SSE `[DONE]`、
无流错误、耗时 3081ms、retries=0，达到这一路径的 controlled_live。
未发送未清洗负向样本，也未制造真实 429 验证风控分类。
后置 admission 健康；10 分钟最多 1500 行窗口读回 143 行，所检查的正则/配置加载错误均为 0。
管理接口内存态仍未读到（只有哈希密钥）；受控成功不证明长期安全或自然流量验收。
