# CPA 用户原文保真与 CN 指标修复部署（2026-12-14）

授权：用户要求保留所有现有 OAuth 账号及 API key 渠道，并授权按审查建议连续修复、优化。跨主机写入仍按项目约定逐台执行，下一台须待用户确认前一台联网正常。

## 仓库验证

- 修复提交：`7f3629b5`。普通 user 素材不再做身份句替换；既有 handoff 兼容路径保留，并同步独立审计器。自然流量及缓存审计工具支持显式 `--journal-unit cpa-admission-cn`。
- 完整门禁：退出码 0，`2126 passed, 32 skipped, 973 subtests passed`；静态检查、目录契约与文档检查通过。POSIX 与真实 SSH integration 跳过不作线上证明。
- 候选 admission SHA256：`07bbf6119d80d8deb39de03c17d06b481f1ae114eca423fae77edbd4f81b9143`。

## Aliyun：已投影并验证宿主加载

- 只读预检确认旧源码与 pin 均为 `525468fe981bb1c9d5a671f05af15dc769172dcba8571b3ef4f3bdddd4f7be9b`，service 使用直接 Python 入口，请求锁为 `/run/cpa-admission/requests.lock`。
- 事务：`outputs/deploy-user-preservation-20261214.ps1` 默认预演；预演 `DRY_RUN_OK` 后以 `-Apply` 执行。共享维护锁和请求排空锁内备份、替换源码与 pin、重启 admission，并验证健康、车道姿态和配置/凭据文件哈希。
- 备份：`/root/cpa-user-preservation-20261213T165051Z`（UTC）。北京时间为 2026-12-14 00:50:51。
- 结果：`DEPLOY_OK host=aliyun accounts_and_channels=UNCHANGED holds=UNCHANGED inprocess=PASS`。5 份 OAuth 凭据文件及渠道配置保持原样，未读取或输出凭据内容；未修改限额、风险锁、CPA core 或插件。
- Observe：5 项投影 `MATCH`、`config_hardening=OK`、8 模型目录无缺失/额外项、`ALIYUN_CPA_OBSERVE=OK`。CN 自然流量审计退出码 0。
- 部署态进程内模拟通过普通用户翻译素材保真；未发真实生成探针，因此不声称新版本已完成生成级或自然业务验收。
- 回滚：维护锁与请求排空锁下，从上述备份恢复 `cpa-admission.py` 至 `/opt/cliproxyapi-cn/`、`cpa-admission.sha256` 至 `/etc/vps-ssh-launcher/`，重启 `cpa-admission-cn.service`，再核对哈希、healthz 与 Observe。事务失败路径自带此恢复和健康复验；本次未触发回滚。

## BWG：用户确认后完成换代，严格 Doctor 保留未通过项

- `outputs/deploy-bwg-user-preservation-20261214.ps1 -DryRun` 返回 `ADMISSION_IDLE_OK`、`ADMISSION_INTEGRITY_OK`、`DRY_RUN_OK`；候选与上述 SHA 一致。
- 用户确认 Aliyun 联网正常后，执行源码、request guard 代际与 pin 的备份换代。返回 `ADMISSION_SWAP_OK`，新 pin 与候选一致，完整性检查两次通过；未触发回滚。
- 备份：`/opt/cliproxyapi/backups/20261213T171638.729881116Z-admission-20261214-user`（UTC；北京时间 2026-12-14 01:16:38）。恢复时在维护锁与请求排空锁下，将备份的 `cpa-admission.py`、`cpa_request_guard.py`、`cpa-admission.sha256` 分别还原到 `/opt/cliproxyapi/`、`/usr/local/libexec/`、`/etc/vps-ssh-launcher/`，重启 admission，复验完整性与 healthz。事务自带失败恢复。
- 宿主复验：运行二进制哈希一致、admission integrity/health 均 OK、投影比对全部 MATCH、`POLICY_OK`、`semantic-policy=OK`。部署态源码进程内模拟 `INPROCESS_PRESERVATION=PASS`，三条 CN 车道普通用户翻译素材逐字保留；自然流量审计退出码 0。
- 严格 Doctor 退出码 1，不能记为全通过：除既有 Antigravity 锁外，`MODEL_IDS_UNKNOWN=gpt-6-luna,gpt-6.1-sol,gpt-6.1-terra,gpt-6.2-sol,gpt-6.3-astra`。投影清单本身 MATCH，目录差异来源未归因。期间共享仓出现独立提交 `f9dead9f`、`2a135e48`，涉及生产补丁/验收；本次未吸收其工作、未擅自增删模型或重写渠道配置。此目录项需独立协调处理。
- Antigravity 既有 `account_restricted` 人工复核锁保持；现有 OAuth 和 API key 渠道均保留，未解锁、删除、轮换或新增渠道。
- 本轮完成边界为双机文件投影、服务加载与部署态源码模拟。未执行真实生成探针，未证明新版本自然业务验收；严格 Doctor 的目录差异仍未闭环。

## 后续受控实战：首条失败即停，不能判为验收完成

- 用户追问投影、模拟与受控实战后，执行 `outputs/accept-user-preservation-20261214.ps1 -Profile aliyun`。预检确认候选 SHA 一致、目标车道无 hold/cooldown/在途请求，配置为单请求零重试及单凭据上限 1。
- Aliyun `glm-5.3-flash` 单发原文复制任务：HTTP 200、`finish=length`、SSE `[DONE]` 已到，但未输出目标完整原文，结果 **FAIL**。request ID：`d531c16a8f9f4ac88f0ed0799950cce9`；约 2.632s；实际尝试 1、重试 0。
- 只读关联 journal 确认 `lane=zhipu-coding-plan`、`usage_in=44`、`usage_out=128`、`protocol_result=completed`，说明输出达到探针设置的 128-token 上限。推理和可见回答共享预算可能导致本次截断，但未进一步读取响应内容确定归因，不能断言服务或模型降级。
- 按失败即停纪律未运行计划中的后续 Trae / BWG 生成探针，未增加预算后自动重试，未改账号、渠道或冷却。后续如继续，应将扩大输出预算作为新的明确验收方案，保留本次失败，不以新结果覆盖它。
- 目录只读比较确认 BWG core 8317 与 admission 8318 同时返回相同的 5 个额外 GPT 名称；`ai.input.im` API 渠道配置仅声明两款 GPT，因此目录异常位于 core 宣告层，具体凭据/注册来源仍待归因。admission 具有未声明模型请求拒绝分支，本轮未对这些名称发生成请求。
- 当前状态：双机投影和部署态模拟完成；受控生成验收失败且停止；长期自然业务验收未完成；严格 Doctor 的风险锁与目录差异仍保留。

## 目录差异归因补记（2026-12-13 17:20–17:25Z，另一会话只读核实）

- **来源**：BWG 认证目录在 `16:28:32Z` 新写入 1 枚 `codex` 类型凭据（用户重挂 ChatGPT 账号）。`16:23Z` 的 Observe 还是 `MODEL_IDS_UNKNOWN=none`，凭据写入后才出现这 5 个名字；目录里没有其他新增类型的凭据，`ai.input.im` 渠道只声明两款 GPT。据此归因为 core 随这枚凭据注册并公布的名字，不是清单或 admission 声明的结果；没有直接跟到 core 的注册路径。`oauth.settings.codex` 仍是摘名后的空列表，`chatgpt-oauth` 车道的 `models` 也为空。
- **处置现状（实测）**：经 admission 请求 `gpt-6.3-astra` 与 `gpt-6-luna`，均 `404 model_undeclared`、`upstream_contacted=false`，12ms 内本地拒绝，journal 记 `lane_reject lane=undeclared reason=model_undeclared`。这枚新挂的凭据不会经这些名字被消耗；其余 3 个名字未逐个发请求。
- **待裁决**：这 5 个名字对客户端可见但不可用。要用，须按开名事务逐个裁决（清单 `models`、车道映射、admission 车道声明）；不想看到，则在 core 侧排除。本次未增删任何模型，BWG 严格 Doctor 在裁决前会继续因 `client-model-catalog-contract=FAIL` 退出码 1。
- 换代后健康（只读）：Aliyun 自 `16:50:51Z` 起经 admission 2 发全 `200`；BWG 在跨过 `17:16:39Z` 重启的 30 分钟窗口内 journal 31 发全 `200`、零拒绝（窗口含换代前的请求，未按重启时刻切分）。两台 admission 服务 `NRestarts=0`。以上都是自然流量，两台均未为此补记发真实生成请求。

## 用户继续授权后的验收补记

- 保留原 128-token 失败。用户指示继续后，以独立方案 `outputs/accept-user-preservation-budget2048-20261214.ps1` 将输出上限调整为 2048，其余原文复制判据不变；不是自动重试循环。
- Aliyun GLM 新请求 HTTP 200、`finish=stop`、SSE `[DONE]`、journal 关联均成立，耗时约 5.597s；但 `exact_user_material=false`，业务判据仍 **FAIL**。request ID：`6fd4ccf7f7c14a11b1125a7aa9c0ff73`。尝试 1、重试 0；后续 Trae/BWG 生成探测没有执行。未保存具体响应文字，无法判断差异是附加说明、格式、拒绝还是品牌词变化，不作归因。
- 两次结果表明不能把首条失败仅归因于预算。模型逐字复制是端到端行为判据，不能独立定位 admission 是否修改了请求，也不能以完整 SSE 终止替代该业务判据。
- 为区分网关改写与模型输出，执行 `outputs/simulate-user-forwarding-20261214.ps1`，分别加载两台主机已部署源码与配置，启动临时 loopback admission 和假上游，不调用生产 CPA core 或外部服务，不读取凭据、不写持久风险状态。GLM、WorkBuddy DeepSeek、Trae DeepSeek 三条路径各一次：双机共六项 `ISOLATED_FORWARDING=PASS`，每项 `fake_upstream_calls=1`、`user_material_exact=true`、`production_upstream_calls=0`。两个源码 SHA 均匹配 `07bbf611…`。
- 此证据证明部署源码在实际 HTTP handler 转发路径保留用户素材；它不是正在运行的生产进程抓包，也不证明 CPA core/plugin 和真实模型输出逐字等价。
- 按项目 A.7，两次业务验收冲突后停止生成探测并澄清最终标准。账号、渠道、模型路由、风险锁均未改动；目录模型的开通或隐藏也尚未获得具体选择。

## 分离判据后的普通生成验收（2026-12-14）

- 用户授权按建议继续，将“部署源码转发用户素材保真”与“真实模型普通生成及流式协议完成”分开验收；此前两次逐字复制失败仍保留，未改记为通过。
- 执行本地事务 `outputs/accept-normal-generation-20261214.ps1`，先 Aliyun、后 BWG。各车道预检无 hold/cooldown/在途请求，并确认 `request-retry=0`、`max-retry-credentials=1`、`bootstrap-retries=0`。每个模型单发一次，输出上限 2048，失败即停；未修改生产配置、凭据或风险状态。
- Aliyun `glm-5.3-flash`：HTTP 200、`finish=stop`、SSE `[DONE]`、非空正文、journal 关联均成立，**PASS**；耗时约 1.557s；request ID `b18d5933def244928e50770ee77111db`。
- Aliyun `deepseek-v4.1-flash-trae`：上述判据均成立，**PASS**；上游响应模型 `deepseek-v4.1-flash`，耗时约 0.966s；request ID `03c3efa90970420e866d3ec39db3d3c0`。
- BWG `deepseek-v4.1-flash`（WorkBuddy）：上述判据均成立，**PASS**；耗时约 2.148s；request ID `34d91865c51a4afa8191b73868123c2f`。两台脚本执行退出码均为 0，部署源码 SHA 均为 `07bbf6119d80d8deb39de03c17d06b481f1ae114eca423fae77edbd4f81b9143`。
- 验收只检查正文非空，未验证算术答案正确性，因此只能证明基本生成与流式协议可用；上述耗时为单次验收脚本观测值，不能视为稳定 E2E、TTFT 或 TPS 基准。未新增 OpenAI、Antigravity、其他 API key 渠道的实战探测；未消除严格 Doctor 目录差异，也未证明长期自然业务安全、模型质量或不封号。
- 本次用户原文保真修复已完成仓库验证、双机投影、宿主加载、六项隔离转发模拟和三项普通生成验收。全部账号与渠道保留。目录裁决及 Antigravity 人工复核锁按原有边界继续保留，不以本次 PASS 覆盖。
