# 2026-12-04 BWG CPA：Antigravity 车道补齐 Codex 第二身份行

- **目标主机**：`bwg`（v8.1.13 fork；`config.yaml` 单文件 bind-mount）
- **证据层级**：`repo_verified -> filesystem_projected -> host_loaded -> controlled_live`（受控单发；自然流量验收未取得）
- **提交**：`953d552`（规则与测试）；`429f948` 修复一处既有 CI 红，与本变更无关，见文末
- **事务脚本**：`outputs/deploy-admission-codex-identity-line-20261204.ps1`（由 12-03 的模板派生，锚定值全部计算取值，结构校验只含两个 64 位字面量）
- **备份目录**：
  - Admission 代际：`/opt/cliproxyapi/backups/20261203T163211.638682541Z-admission-codexid-20261204`
  - Guardrails 全量投影：`/root/cpa-guardrails-backup-20261203T163235.692986828Z`

## 起因

- 12-03 整词表撤空后的离线回放（17 个真实 Codex Desktop 会话）显示：`instructions` 仍残留
  1 个裸厂商词，即官方基础提示词的第二身份行 `As Codex, you are ...`。该句有两种已知
  措辞（`... a curious, thoughtful collaborator` / `... an excellent communicator`）。
- 上游翻译器把对话开始前的 system/developer 项并入 `systemInstruction`，把对话开始后的
  降级进 user 内容；CPA 层规则只作用于 `request.systemInstruction`。第一身份行此前就因
  同一原因放在 admission，第二行此前只被整词表遮住。

## 变更

1. **admission（主规则，仅 `antigravity-oauth`）**：`_ANTIGRAVITY_CODEX_SECOND_IDENTITY_SENTENCES`
   把子句 `\bas codex, you are\b` 改写为 `As a coding assistant, you are`，保留原句大小写，
   覆盖 system/developer/user 文本。WorkBuddy、起步套餐与 ChatGPT 车道字节不变。
   完整性 pin `5c8a55f5…` → `5bb278ca…`。
2. **CPA 层（纵深）**：`sensitive-patterns-replace` 追加同一条子句规则，现为 5 条；apply
   镜像同步。整词表保持空；`cpa_policy.py` 中仍称整词表为活跃层的注释一并修正。
3. **审计与测试**：`scripts/cpa_client_payload_audit.py` 的 Antigravity 车道泄露检查新增
   `codex_second_identity_line`；新增 3 个测试覆盖两种措辞、大小写、路径保真、车道隔离、
   幂等与端到端计数。

## 验证证据（脱敏）

- **本地 Full 门禁**：`run_gates.ps1 -RunParallel` → `1956 passed, 32 skipped, 914 subtests passed`。
- **Go RE2**：`--validate-policy-re2` → `checked=7, failures=[]`。
- **离线回放**：17 个真实会话、三种基础提示词，`instructions` 裸厂商词全部为 0，泄露 0，幂等。
- **reviewed deploy**：`DRY_RUN_OK baseline=5c8a55f5… candidate=5bb278ca… no_swap=true` →
  `ADMISSION_SWAP_OK pin=5bb278ca…`（16:32:11Z）。
- **投影**：`-Apply` → `GUARDRAILS_APPLIED`，`PROJECTION_HASH_VERIFIED` 全部命中，
  `config-mount-bytes=MATCH`，`READY_STATUS=200`，`HEALTH_OK`（16:32:35Z）。
- **strict doctor**：`DOCTOR_CONTRACT_OK`，`admission-integrity=OK`，投影无漂移，
  各车道 OPEN，7 天封号信号 0。
- **主机级模拟**：以 `nobody` 加载线上 admission 字节执行清洗函数，9 项断言全过
  （两种措辞、小写保形、路径保真、幂等、WorkBuddy 与起步套餐车道不变、端到端计数）。
  磁盘 `config.yaml` 含新规则；容器日志 25 分钟窗内 `invalid regex` 为 0。
- **管理接口内存态**：`GET /v0/management/config` 200，`antigravity.sensitive-patterns-replace`
  为 5 条，第 5 条替换串为 `As a coding assistant, you are`；`oauth-request-scoped-errors` 未变。
- **受控实战（真实 Desktop 形状，单发不重试）**：与 12-03 同一样本（114,661 字节、19 项），
  经公网网关 → admission → `antigravity-oauth`：16:34:17Z HTTP 200，`response.completed`，
  usage input 17,946（cached 0）/ output 103，3.8s；journal 为
  `antigravity_developer_notice model_switch=1` → `antigravity_identity_user_text system_parts=1`
  → `lane_admit` → `upstream_result status=200`。

## 判读要点

- journal 的 `system_parts=1` 与首行中和同计数，不能单独证明第二行已改写。对同一请求体
  用线上同版代码按线上三步顺序（剥 `<model_switch>` → developer 上下文归一 → 身份句
  中和）离线执行，子句残留为 0。
- 样本里携带该子句的 developer 项是 Desktop 切模型重注入的 `<model_switch>` 包，线上第一步
  整项剥离，到不了身份句阶段。离线审计夹具不含这一步，会多报一处。
- 未做：线级（二进制出站）回放；不带 `<model_switch>` 标签的复述项（子代理线程形状）只有
  单测与主机级模拟，未线上触发；自然流量验收（该车道 26 小时内零自然请求）。

## 回滚入口

- Admission：事务脚本失败时自动回滚；手动从上述代际备份还原 `cpa-admission.py`、
  `cpa_request_guard.py` 与 `cpa-admission.sha256`，在排它 `requests.lock` 下重启 `cpa-admission`。
- 配置与策略：`git revert 953d552` 后 `-Apply`（先回滚 admission 代际，再 `-Apply`），
  或按 guardrail rollback 恢复上述投影备份。

## 附：既有 CI 红

`CI / Tests (windows-latest, Python 3.11)` 自 `d492dbf` 起失败于
`test_cpa_apply_config_transform_passes_policy_on_v8_fixture`：`7ec754c` 的 `atomic_write`
调用 `os.fchmod`，该属性在 Windows 上自 Python 3.13 才存在。生产在 Linux 运行该脚本，
不受影响。`429f948` 按仓内既有惯例在测试侧把 `os.fchmod` 打成空操作，生产脚本未改。

另一处独立的红：`CI / Tests (ubuntu-latest, Python 3.11)` 在 `429f948` 上失败于
`test_loopback_capture_redacts_secrets_and_diffs_upgrade_shape`
（`http.client.CannotSendRequest: Request-sent`），同一 job 在 `953d552` 上通过。
自 `615d2d8` 起该测试的重试循环复用同一个 `HTTPConnection`：首次 `connect()` 在监听
线程绑定前被拒（Linux 立即 RST）后，连接状态停在 `Request-sent`，第二次 `request()`
抛出的是 `HTTPException` 子类，不被 `except OSError` 捕获，测试只在监听线程先赢时通过。
复现：监听线程延迟 0.3 s，WSL 自然竞态 3/3、Windows 注入拒绝 2/2 同报错。修复为被拒后
先 `conn.close()` 再重试，修复后 WSL 自然竞态 6/6、Windows 注入 3/3 通过。仅测试代码。
