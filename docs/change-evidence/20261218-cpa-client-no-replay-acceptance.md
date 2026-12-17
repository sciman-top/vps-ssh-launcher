# 客户端零重发投影与隔离验收

承接 [配置修复记录](20261218-cpa-client-retry-attribution.md)。用户要求投影及模拟/受控验收。

## 投影复核

fresh read：当前 Codex provider request_max_retries=0、stream_max_retries=0；
两个 BWG sidecar request-retry=0、streaming.bootstrap-retries=0，未被覆盖。
5288 由 cockpit-tools.exe 监听；9778、4163 当前未监听，因此不能声称这两个生产
sidecar 已运行加载。本次未启动它们或重启当前 Codex/Cockpit。
5288 的 /health 返回 404，不能用此路径证明健康或故障。

## 隔离行为验收

本地 ignored 执行器 `outputs/accept-client-no-replay.py`，回执
`outputs/client-no-replay-acceptance/receipt.json`。安装的 cockpit-cliproxy.exe
SHA256 为 `2aa9fcc57e652becedbcdb75e360768159fa35f122bfbc4f2df9147d993924ed`。
副本配置保持上述预算，换为回环模拟服务和虚构密钥，使用独立端口、空 auth 目录。
隔离 Codex 使用独立 CODEX_HOME、虚构密钥、read-only sandbox、ephemeral 会话，
不修改当前主进程环境，不使用真实账号做模型探测。仅终止本次启动的模拟 sidecar。

| 实际程序 | 模拟响应 | 模拟上游收到 POST | 客户端结果 |
| --- | --- | --- | --- |
| 已安装 Cockpit sidecar 副本 | 503 + Retry-After: 2 | 1 | HTTP 503 |
| 已安装 Cockpit sidecar 副本 | SSE response.created 后断开 | 1 | HTTP 200，流未完成 |
| 已安装 Codex 独立会话 | 503 + Retry-After: 2 | 1 | exit 1 |
| 已安装 Codex 独立会话 | SSE response.created 后断开 | 1 | exit 1 |

四项计数断言通过；HTTP 200 不代表流完成。结果证明已安装程序在隔离配置下不重发，
不证明当前 Cockpit 内嵌网关或既有 Codex 会话已采用该配置，也不证明所有错误形态。

首次 sidecar 模拟器遗漏 manifest.providerGateway 的 camelCase baseUrl/apiKey 替换，
两次请求未命中模拟上游，返回 401；该轮作废，不能描述为全程无外网请求。
修正嵌套字段后上述正式四项通过，副本已替换真实上游 URL 与密钥。
这也是不能用“模拟上游收到零次”误判零重发通过的原因。

## 尚未验收

没有通过生产端点发送模型请求，没有解除 Antigravity 账号锁。生产运行加载及自然流量
效果仍待下一次正常启动/新会话验证；本次不以重启正在使用的应用制造验收条件。
生成配置再生后的持久性也未证明，原备份和回滚入口继续适用。
