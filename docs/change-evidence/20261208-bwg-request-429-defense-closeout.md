# 2026-12-08 BWG 请求级 429 治理补强

## 范围与变更

用户授权审计后连续修复、优化及验证。本轮沿用 admission 与 CPA 原生规则，
不增加敏感词表或网关，不修改生产配置、凭据、冷却、重试参数或运行中服务。

- `cpa_client_payload_audit.py` 的采集回执增加审计器、策略与 admission 的
  SHA-256 指纹。缺失或不匹配时离线审计返回非零；采集中源文件变化拒绝产出回执。
- 新增 `cpa_client_capture_isolation.ps1`：默认预演，管理员 Apply 创建按程序的
  非回环 IPv4/IPv6 Block；精确规则归属与 ActiveStore 读回、重复执行、失败清理及 Remove。
  Windows 显式 Block 优先于 Allow，旧 Block Any + Allow loopback 方案停止使用。
- 更新 runbook 与行为测试。其他会话的 WorkBuddy、目录退役和投影改动不纳入本次变更。

## 线上只读核查

- BWG CPA v8.1.17，upstream `b2e9927fc1f8be7e4c801f1bec58a8fe6c2a3f00`，
  overlay `daily-cap+overload-retry`。
- 生产二进制 SHA-256：`b1695ef6e8850c46626100774d40c1d652364311db4d19f6c85927e2f3116329`，
  与隔离测试构建 manifest 一致。
- `/opt/cliproxyapi/config.yaml` 为 Docker 单文件 bind-mount。
  宿主/容器字节一致，配置 SHA-256 为
  `d2ba3f7e820eca5b6bdd64c8282cd6265fede821bfba99ee2748987cb2c9a730`。
- 单次管理接口内存读回：`routing/oauth/requests` 与磁盘一致。管理密钥仅在服务端
  内存读取，不输出；无认证重试。health 为 ok；15 分钟最多 3000 行日志实际 361 行，
  配置/正则错误特征计数为 0，不能以此替代规则命中测试。
- `request-retry=0`、`max-retry-credentials=1`、亲和 TTL 6h、quota 重绑，
  Antigravity 裸 429 stop-and-cooldown 保持。单请求凭据上限不等于所有分支仅一次 HTTP。

## 零 AI 外发验证

- 精确构建源 HEAD `be3c4b3f45a96c353aab9c8ef5039b08dd4779f3`，
  Go 1.26.10，GOPROXY=off/GOSUMDB=off/GOTOOLCHAIN=local，mock RoundTripper。
  executor/conductor 的请求级错误、凭据上限、TPU 微重试及 Codex overload 测试通过。
- 生产裸 429 形状加入 TPU retry marker，stop/stop-and-cooldown × unary/stream
  四例均一次 wire attempt；Codex HTTP 403/429 两例均一次发送。主代理重新运行六例通过。
- stop 优先于 Antigravity 同凭据内部 retry；stop 不冷却，stop-and-cooldown 冷却当前
  凭据模型状态。Codex HTTP 200 握手内 server_is_overloaded 是独立机制，当前配置
  max-attempts=1 表示允许额外一次、initial-delay=4s，不能表述为全局零重发。
- 7 条托管正则真实 Go RE2 编译通过。
- Linux 临时文件执行生产 writer 函数：重复执行无 inode/mtime 变化、文件 fsync→rename→
  目录 fsync、注入 replace 失败保留原配置且清除候选，三例通过。未写生产配置。
  现有生产单文件挂载写入采用备份、原子替换后排空重启及挂载哈希校验，属于重启事务，
  不宣称为保留 inode 的热重载；本轮不替换这一既有事务。

## 当前客户端采集

- Claude Code 2.1.332：14 tools、21 headers、1 模板摘要；Codex CLI 0.174.0：
  8 tools、17 headers、2 模板摘要。空临时配置、虚拟密钥、hooks/MCP 子进程关闭，
  采集器仅回环监听不转发；三个防火墙 profile 启用，两个 CLI 可执行文件非回环阻断。
- 六条车道均 leak_count=0、idempotent=true，只代表已登记模式。原生车道保真测试通过。
- 与 12 月 5 日基线相比，两者均有一份模板摘要变更；门禁返回非零，未自动批准基线。
  临时配置/工作目录等动态模板值可能影响摘要；脱敏回执不能还原内容，需受控人工审查。
- 其他会话修改策略后，初次回执正确判为 source_changed；最终重新采集两份指纹均 matched。
- 防火墙规则全部清理 remaining=0；采集临时目录已清理。未操作 Codex App。
- 本机 Codex MCP 中 node_repl、t3 启用，cua_repl 关闭。没有实证指向某个工具描述触发
  拒绝，本轮不删除工具或修改技能；临时配置采集不代表当前 App 全部工具清单。

## 门禁与证据边界

Full 门禁的 catalog/build/bandit/ruff/format/mypy 通过（173 source files）；
测试 2029 passed、32 skipped、942 subtests passed，唯一失败为文档引用未跟踪临时路径。
删除该引用后，精确失败用例复验通过，check_docs 42 documents 通过，git diff --check 通过。
不将这份组合证据表述为一次无失败的 Full receipt。Windows 跳过的 Linux writer 通过
上述目标 Linux 临时文件验证补证；其余平台/权限及真实 SSH integration 跳过保留原边界。

运行态 admission 与 policy 整体哈希不同于并发目录退役后的仓库；本轮对清洗相关
17 个函数/规则源段逐项哈希比较一致，未吸收或投影其他会话的目录改动。
repo_verified 与当前客户端 capture-time 验证完成；生产配置与内存对齐只证明已检查的
运行快照；本轮无新生产部署、无自然请求级 429 风险免疫或长期缓存收益声明。

## 回滚

本地撤回本次审计器、隔离脚本、测试与文档改动；旧回执仍可作历史证据，但不得自动
通过当前门禁。临时规则用相同 Program/Tag 的 Remove 精确撤销；无远端写入需要回滚。

## 受控实战补充（2026-12-08 22:37 北京时间）

- 本轮新增审计器与防火墙脚本为本机工具，不在 VPS projectionDoctorTargets 中；
  均已实际调用，不需要远端投影或生产重启。
- fresh read 确认 Antigravity 车道模型列表为空，故不向旧模型发包。仅对当前启用的
  workbuddy-oauth/deepseek-v4.1-flash 执行一次最小正向请求；预先清洗与审计通过，
  无负向样本、无自动重试。
- request ID `954f0667a3734bb2be9d079210387902`：HTTP 200、3482 ms、PONG、
  stop_reason=end_turn；同请求服务端 upstream_result status=200、successful=true、
  protocol_result=completed。后置 health=ok。此为受控正向业务验收，不能替代拒绝计数模拟。
- 重新核验 27 tests / 17 subtests、Ruff、Mypy、docs 与 diff 检查通过。
- Git fetch 后 main 与 origin/main 分叉（ahead 2/behind 3），远端三提交属于其他
  WorkBuddy 会话。保留双方内容，不为本次闭环自动合并、推送或投影这些改动。
