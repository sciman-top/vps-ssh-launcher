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

## 补验：撤空整词表之后（2026-12-03 15:53Z–16:10Z）

只读探针加一次受控正向请求，零远端写入、零负向发包。

- **自然流量**：`cpa_natural_traffic_audit.py --ssh-profile bwg --hours 3` 与 journal 26 小时窗
  一致显示 Antigravity 车道没有自然请求。撤表投影（13:43Z）后只有 13:53Z 一发合成探针
  （输入 39 token，200）；26 小时内该车道共 5 发探针，其中 12-02 22:26Z 的
  `403 PERMISSION_DENIED / VALIDATION_REQUIRED` 来自 v8.1.12 换芯验收的旧凭据
  （见该日台账），与撤表无关。结论：无回归证据，未取得自然流量验收。
- **strict doctor**（15:57Z）：`DOCTOR_CONTRACT_OK`、投影全 MATCH、7 天封号信号 0。
- **离线回放**：用 `simulate_and_audit_request` 回放本机 17 个真实 Codex Desktop 会话
  （三种基础提示词，载荷 59KB–815KB），全部幂等、身份句泄露 0。`instructions` 的裸厂商词
  3 → 1；developer 项清洗后仍有 27–28 个，user 文本 16–17 个。整词表若在，会改写
  `instructions` 的 1 个与 developer 项的全部 27–28 个（路径类 4、代码类 7、标题类 1）。
- **受控实战（真实 Desktop 形状，单发不重试）**：样本取自本机 rollout 重建（19 个标准
  条目，无 tools 定义，1 处疑似敏感串已脱敏），经公网网关 → admission → `antigravity-oauth`：
  `request_id=84081f5fd9434385a45a4e645104f027`，HTTP 200，`response.completed`，
  usage input 17,944（cached 0）/ output 582，6.3s；journal 为
  `antigravity_identity_user_text system_parts=1` → `lane_admit` → `upstream_result status=200`。
  n=1，不外推长期安全。
- **管理接口内存态（键级语义比对）**：`GET /v0/management/config` 200（10,550 字节、
  142 个扁平键）：`oauth-request-scoped-errors.antigravity` = 429 `stop-and-cooldown` 与
  503 `stop`，`.codex` = 429 `stop`；`antigravity.sensitive-patterns-replace` 4 条；
  `antigravity.sensitive-words` 与 `sensitive-words-replace` 缺键（omitempty，等价空表）；
  `request-retry=0`、`max-retry-credentials=1`、`session-affinity*`、
  `transient-error-cooldown-seconds=30`、`tos-pause-window=2h`、
  `per-credential-daily-cap=150` 均与策略一致；`streaming.bootstrap-retries` 缺键
  （零值被省略，由磁盘态与 doctor 把关）。上一节"内存态仍未读到"至此销账。
- **未做**：线级（二进制出站）回放；`scripts/remote/cpa_policy.py:173-174` 注释修正
  （会制造投影漂移、须 `-Apply`，网关当时有活跃会话）；自然流量验收（车道空转）。
