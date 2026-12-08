# 保留 ChatGPT OAuth 的容量故障复核（2026-12-08）

授权范围：保留现有 OAuth，连续修复、优化容量错误链路。此次只读读取 BWG
运行配置、admission journal、容器日志及保留转储的响应错误结构；未发送生成探针，
未修改凭据、冷却、并发或重试预算，未重启桌面或远端服务。

## 现场与效果

观测截至北京时间 21:08:54，筛选起点为 12-07 23:32:25（参数收紧后）。
保留 journal 中该范围的实际 ChatGPT 请求开始于 12-08 20:48:50；因此这里不能
声称覆盖完整一天的全部使用，也不将该小样本外推为稳定成功率。

- 运行配置读回 `overload-retry={enabled:true,max-attempts:1,initial-delay:4s}`。
- CPA `running`，启动时间 `2026-12-07T15:32:21Z`，重启计数 0；admission active。
- 17 条上游结果：11 条 `successful=true protocol_result=completed`，6 条 capacity。
  luna 为 8/11 完成、3/11 capacity；terra 为 3/6 完成、3/6 capacity。
- 容器日志有 9 个不同请求的握手期重试。以同一容器请求 ID 关联最终访问日志、
  并以模型、时间与 admission 终态复核：3 次最终完成，6 次预算耗尽后容量失败。
  HTTP 200 自身不视为成功。这里是自然请求中的实际挽救证据，不能引用昨天
  “32% 降至约 10%”的独立失败假设作为实测结果。
- 另有 luna `model_cooldown` 拒绝 9 次、排队客户端离开 1 次。部分 luna 请求
  排队 12–73 秒；terra 的本窗口请求排队为 0–6 毫秒。当前已有辅助模型 luna
  单槽限制及主模型优先队列，没有证据支持提高总并发或取消预留槽。
- 保留响应的结构确认 `response.failed`、`code=server_is_overloaded`、
  `error.headers.retry-after=374`；另一非 SSE 错误也携带 302 秒期限。只输出
  结构与期限，不保存请求正文、账号标识、凭据或原始转储。
- 21:02 快照两模型分别剩余 77/37 秒冷却，lane 本身未冷却、无 hold；随后
  terra 再次被上游拒绝，期限重新增加。不是清除冷却即可修好的本地死锁。

## 现行保护与版本边界

线上 admission SHA-256 为
`7c67e4305746a8f9358952e8e8f1affbeb519913b37b89222fb89cfae52e83e5`，
与 12-07 的 HTTP 502 等非 SSE 错误期限传递修复一致。当前仓库已被另一个任务
更新，其 admission 差异仅为空模型列表兼容，不属于本任务；未为消除哈希差异
而投影其他任务的更改。

定向验证：

```powershell
.venv/Scripts/python.exe -m pytest tests/test_cpa_admission.py -q -k "codex_overload or non_200_codex or chatgpt_oauth_reserves_slot or queued_request_leaves_when_new_cooldown or queued_stream_delivers_queue_timeout"
```

退出码 0，`6 passed, 404 deselected`。覆盖嵌套期限/模型隔离、首次拒绝/非 200
拒绝的客户端期限、主模型预留槽与优先排队、排队遇新冷却以及超时终态。
该测试证明仓内行为；线上对应修复另以已部署版本和自然流量取证。

## 裁决与停止条件

已证明握手期缓解正在实际工作，但仍有显著容量拒绝，不能声称故障已根治或
自然使用验收通过。本次未发现有证据的新网关缺陷，不为制造改动提高预算、
删除冷却、改写模型或更换账号。客户端运行时是否读取当前配置另需桌面证据；
磁盘配置正确不能外推为桌面已加载。

桌面只读复核：当前 provider 为 `codex_local_access`，
`request_max_retries=0`、`stream_max_retries=2`、
`stream_idle_timeout_ms=300000`、`wire_api=responses`。默认模型为
`gpt-6-astra`，不能据此推断用户报错时选用的模型。
`cockpit_provider_health.py --json` exit 1：没有 HTTP/stream 重试放大
finding；仍有其他渠道明文 HTTP、目录与并发路由清单不一致等非本事件 finding，
故不声称全局健康通过。`cpa_failure_triage.py --hours 24 --json` exit 0、
本地 sidecar 数据 0 条，其自身声明 current health unverified；该数据库
不能观察直达公网 CPA 的请求，不能替代远端取证。

收口：`scripts/check_docs.py` 为 `DOCS_CHECK=PASS (42 documents)`；
`git diff --check` exit 0。没有运行代码变更，Full gate 不适用；替代验证为
上述 6 个行为测试、运行版本读回和自然流量关联。未修改并发任务的文件。

本次没有运行态变更，无需远端回滚。既有补丁的回滚见
[12-07 上线记录](20261207-bwg-cpa-handshake-overload-retry.md)。

## 后续：桌面运行时与后台来源核实（同日 22:30）

本轮继续只读，无外部生成探针、无配置变更或进程重启。

- `ChatGPT.exe` / 本地 app-server 在北京时间 20:48 启动。进程参数未携带
  `request_max_retries` / `stream_max_retries` 覆盖项。配置随后还有写入，
  不能仅凭启动时刻断言所有当前值都已加载。
- 桌面日志中检出的 reconnect 是 `hostId=durable` 的云聊天登录连接重试，
  不是 CPA 模型 SSE 重试。不能据此调 CPA 的重连参数。
- 远端保留请求的头部元数据确认一组 Terra 错误来源为
  `thread_source=memory_consolidation`、`turn_trigger=memory_consolidation`。
  与 journal 同一客户端请求 hash 对齐后，20:50:20 容量失败至 20:56:26
  下一次准入间隔约 366 秒；20:57:26 失败至 21:03:27 约 360 秒；21:03:44
  失败至 21:10:00 约 375 秒。期限分别约 364/359/374 秒。
  **运行中的该条链路已证明按上游期限等待**，没有发现短退避耗尽窗口的缺陷。
  其他来源仍不可外推，但“不知道桌面是否遵守任何期限”的缺口已被实际行为补齐。
- 本机今天的 session 元数据抽查均为 Astra，但后续保留转储也出现用户恢复任务
  的 Sol 请求，不能将这项抽查升级为“今天用户从未用 OAuth”。同理，早先
  17 次总体请求不是用户主对话的失败率，应保持原始分母名称。
- 当前配置 `generate_memories=false/use_memories=true/features.memories=true`。
  官方当前 schema 明确前者只控制新线程的记忆模式；当前启动源码仍调用
  phase1 与 phase2。它解释了为何后台整理仍可能发生，不证明已安装版本的
  所有内部实现一致，也不证明后台整理是主对话容量错误的根因。

落实的优化为修正 runbook 的归因流程，避免把云连接重试、后台整理、主对话
与单请求重试混为一谈。本轮不关闭用户记忆、不迁移后台模型、不放大重试。
当前无新的运行态修复候选；频繁容量错误仍未达到自然使用验收。

## 主对话关联补证（同日 22:36）

本地 rollout 元数据与桌面日志关联用户线程及同一 turn（不保存正文）：
北京时间 21:54:31 切至 Sol 并开始；远端同一客户端请求 hash 的前三个
上游结果在 21:55:03、21:55:17、21:55:40 均为 `completed/tool_call`。
第四个请求 `92047b073b124d45b509a56f379f1568` 于 21:55:41 准入，
21:56:14 返回 `capacity=true protocol_result=capacity response.failed`，
排队仅 2 毫秒。桌面 21:58:20 明确记
`Sending turn interrupt callSite=interruptConversationSelf reason=user-stop`，
rollout 同时记 `turn_aborted reason=interrupted`。至中止前远端没有同 hash
的下一次请求。此前预期的“主对话重连耗尽”未在此案例中发生；停止前仍未
产生恢复结果，不能把中止算成缺失终态故障或恢复成功。

本轮补齐一条主对话的失败与最终状态关联，但该轮被中止，不能证明等待完整
期限后是否恢复。不得为凑验收在用户会话自动重发或制造多轮探针。当前没有
新的客户端/网关修复依据，不能持续无边界改参来承诺消除上游容量失败。

## 用户明确等待偏好后：关闭桌面长重连等待（同日 22:39）

用户说明“等待太久而不得不停止，因为通常等完期限后仍持续失败”，现有连续
修复授权适用于消除这段自动等待。执行前预演：只改当前公网 provider 的
`stream_max_retries`，从 2 改为 0；HTTP 重试仍为 0，服务器握手期 1 次/4 秒
缓解、OAuth 凭据、模型和冷却均保留。作用域是该 provider 的所有模型；代价
是普通传输截断也不再自动恢复，需要手动重发，不保证上游请求本身耗时缩短。

- 本机修改前逐字节备份：
  `C:\Users\sciman\.codex\config.toml.capacity-failfast-backup-20261208T223902`。
  写入前再次比对原始字节，TOML 结构对比证明唯一变化为
  `model_providers.codex_local_access.stream_max_retries: 2 -> 0`。
- `cockpit_provider_health.py` 删除“零流重试必定不健康”的告警，保留 0–2
  整数预算、HTTP 零重试及同网关多 provider 重试互斥检查。原表驱动测试验证
  合法零重试被接受且非法预算仍被拒绝。attach runbook 同步实际取舍。
- 定向测试：`pytest tests/test_cockpit_provider_health.py -q`：exit 0，79 passed。
- `scripts/run_gates.ps1 -RunParallel`：exit 0，catalog/build/hotspot/lint/type
  通过，`2030 passed, 32 skipped, 942 subtests passed`。该次门禁包含并发任务
  的工作树，但本任务仅声明自己的文件变化，不吸收其提交或远端部署。
- 当前桌面安装包的 `codex.exe exec --ephemeral`，隔离临时 CODEX_HOME 与
  本地 HTTP fixture（无外部模型请求）：返回 HTTP 200 SSE `response.failed`
  并带 `server_is_overloaded`、`retry-after=320`。实测只发送 1 次请求、2.22 秒
  后 exit 1、输出容量错误、无 Reconnecting，验证零预算不进入 320 秒等待。
  fixture 与临时 home 已清理。
- 本机配置重新解析读回 `request_max_retries=0/stream_max_retries=0`；
  `check_public_gateway_retries` findings 空。文档检查 PASS，diff check exit 0。

证据边界：仓内通过、本机配置已投影、新隔离进程已加载并验证；没有重启
正在使用的桌面，不能保证旧线程已热加载。后续新会话应使用新配置，实际桌面
加载与自然使用验收仍待观察。上游容量拒绝率不因这个变化降低；本次修复目标
是避免失败后连续自动等待数分钟。回滚只将同一键恢复为 2，使用上述备份
核对原值，不整文件覆盖期间新增配置。

## 投影与受控实战复核（同日 23:00）

本次改动落点是本机 Codex provider 配置，不含 VPS 运行脚本；因此无需远端
`-Apply`。本机配置写入及读回已完成，正在运行的旧 app-server 仍为 20:48
启动的进程，不能把配置写入等同其已加载。

用户要求补充受控实战，执行一次：
`scripts/cpa_stream_acceptance.py --model gpt-6.1-sol --timeout 60`。
北京时间 22:59:43 开始，`attempt=1/retries=0`，7.56 秒返回 FAIL（exit 1），
没有文本或完成事件。客户端 HTTP 200 仅为 SSE 包装，不代表成功；工具报
`capacity_marker=false` 也不能否定下述服务器容量归因。

同请求 `4217c4434bc24e1ebf8caa449b847c16` 的远端 journal：
`lane_admit waited_ms=3` → `upstream_result status=503 capacity=true
retry_after=present successful=false protocol_result=capacity`。
因此受控全链业务验收失败，原因仍是上游容量，未再次探测。

证明边界：隔离新进程的零重连行为 PASS、本机投影 PASS；旧桌面会话加载
UNVERIFIED；本次公网受控生成 FAIL；长时自然使用验收未通过。公网探针使用
独立单发工具，不能冒充桌面 provider 的零重连验收。零重连配置的行为证明
仍来自前述当前安装包程序的本地隔离模拟。没有授权或必要性去强制重启正在
使用的桌面来消除这一加载边界。

## 用户重启后自然验收（同日 23:05）

用户明确告知已重启。进程与日志确认 ChatGPT desktop 23:02:12 启动，
本地 app-server 23:02:14 启动、23:02:15 连接成功。启动参数无请求/流重试
覆盖项，当前 provider 仍读回 `request_max_retries=0/stream_max_retries=0`。

不再发生成探针，直接关联重启后的自然请求与本机会话终态：

- `gpt-6.2-sol` 请求 `299c657d6c34427d823bab1520eb6b68`，远端
  23:03:40 准入、23:04:08.530 记 capacity/response.failed；本机对应线程
  23:04:08.163 记 task_complete。两端记录有亚秒时钟/缓冲差，不能据此
  给出毫秒级响应耗时；但该轮在同秒结束，没有等完整数分钟期限。
- `gpt-6.1-terra` 请求 `053d85de8bc947349aa4de865c12513f`，远端
  23:03:46.181 记 status=503/capacity；本机对应线程 23:03:45.819
  记 task_complete，同样同秒结束。本地新进程日志未见 user-stop。
- Sol 的两次本地 model_cooldown 拒绝也即时结束；后续 task_started 属于
  新轮，不能据同 hash 将其误判为同轮自动重连。task_complete 在此只表示
  客户端轮次结束，**不代表生成成功**。

据上述自然错误案例，零流重连已从本机投影提升至桌面实际加载及失败及时
返回的自然行为验证。本次“避免容量错误后多轮长等待”目标已验收；上游容量
失败仍存在，不声称整体 GPT 稳定性恢复或容量错误根治。无需再重启或重复
实战探针。所有凭据、服务端冷却与服务器握手期缓解不变。
