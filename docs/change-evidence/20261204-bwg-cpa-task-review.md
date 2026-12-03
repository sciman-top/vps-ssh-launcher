# 2026-12-04 AG / zcode 请求级 429 任务复审

## 范围与修复

复审 AG `db8cf863-2c83-4db8-8e0d-67f43b3cb433` 的本机 transcript 与
zcode `sess_a1e607ad-2504-4854-bbcc-9ece76452123` 的 rollout，并核对当前源码。
提交 `3d1207b` 修复五项 P2 缺陷：

- 抓包模式原先忽略 `--baseline`，结构变化仍退出 0；现在输出差异并退出 1。
- 国际 WorkBuddy 车道复用国内车道正文泄露检查，避免空检查集误报通过。
- Responses 字符串 `input` 纳入 user 文本审计。
- 未知车道名在模拟入口与 CLI 均拒绝，避免拼写错误跳过清洗和审计。
- 第二 Codex 身份行改为多行行首匹配，保留普通引用及代码字面量；
  admission、CPA 配置镜像与泄露审计一致，已知两种基础提示词仍被处理中和。

原 AG 台账把单次受控请求写为 `live_accepted`，本次改为 `controlled_live`。
不把有限受控样本或 doctor 外推为自然流量、长期安全或质量验收。

## 验证与 BWG 投影

- Full 门禁退出 0：1962 passed、32 skipped、914 subtests passed；静态检查通过。
- 受影响离线测试：469 passed、3 skipped、40 subtests passed。
- Go RE2：7 checked、0 failures；文档检查通过。
- 事务脚本：`outputs/deploy-admission-codex-identity-review-20261204.ps1`。
  dry-run 返回 `DRY_RUN_OK`，旧代际 `5bb278ca…`，新代际 `f9988abe…`。
- Admission 在排空锁内切换成功；备份：
  `/opt/cliproxyapi/backups/20261203T171318.671058774Z-admission-codexreview-20261204`。
- Guardrails `-Apply` 返回 `GUARDRAILS_APPLIED`、`config-mount-bytes=MATCH`、
  `READY_STATUS=200`、`HEALTH_OK`；备份：
  `/root/cpa-guardrails-backup-20261203T171336.658663510Z`。
  重启等待期间出现短暂 loopback connection reset/refused，最终 readiness 与后置 doctor 通过。
- 后置严格 doctor 退出 0：`DOCTOR_CONTRACT_OK`、`admission-integrity=OK`、
  `admission-health=OK`、`POLICY_OK`；投影匹配。
- 以 `nobody` 加载线上 admission 字节，7 个模拟案例及 3 个幂等断言通过：
  两种已知提示、换行上下文、代码字面量保真、三个其他车道不变。
- 磁盘规则与预期一致；部署起有限容器日志窗口 58 行，`invalid regex` 为 0。

## 证据边界与回滚

本轮达到 repo_verified、filesystem_projected 和重启/readiness 支持的 host_loaded；
未新增外部 AI 发包，未重读管理接口内存态，未做二进制出站回放。
此前单次受控请求不证明本轮新规则的 controlled_live。

本轮 24 小时流量工具把 Antigravity 的 7 条请求列为 natural_requests，但 journal 时间
与已有人工受控验收记录吻合，包含 1 次旧凭据 403 和 6 次 200。
该工具只排除显式 lane_probe，不能自动识别所有人工探针，因此不据此建立自然流量验收。

回滚先在请求排空锁内恢复上述 admission 备份三件套并重启服务，再按既有 guardrail
rollback 恢复对应配置与策略备份、重启 CPA，复核挂载字节、完整性与严格 doctor。
不清理账号风险或冷却状态；Git revert 不能代替远端恢复。

## 后续授权验收与 Git 收口（2026-12-04 北京时间）

以下补验取代上文“未重读管理接口内存态”和“未新增外部 AI 发包”的阶段性状态。

- 管理接口短会话单次 GET 200：内存中 5 条 Antigravity 规则与磁盘逐项相等，
  最后一条为本轮 `(?im)^as codex, you are\b`；不输出管理密钥或完整配置。
  前置 health 正常，车道无冷却、无在途请求、无排队。
- 一次正向 Responses SSE 请求经公网网关进入 Antigravity，模型
  `gemini-4-hydrogen-xhigh`，请求同时包含 system/developer 身份行和用户代码引用。
  发包前离线检查泄露 0、幂等、代码引用保持原样。
- 发包时间 `2026-12-03T17:34:37Z`（北京时间 12-04 01:34:37），
  `request_id=16c0ea7b49ed4a47b36a87b29d92e740`，HTTP 200、
  `response.completed`、2471ms、retries=0，输入 112 / 输出 71 token。
- 同请求 journal 明确记录 `antigravity_identity_user_text` 的
  `system_parts=1`、`developer_parts=1`，随后 `status=200 protocol_result=completed`。
  后置 health=ok、inflight=0、pending=0、cooldown_active=false、failure_streak=0。
- 本轮新规则达到此最小请求形状的 controlled_live；未直接捕获二进制出站载荷，
  代码字面量保真依赖同版离线模拟，未据此宣称出站字节或长期自然流量验收。
- Git 清理预演：本地和远端仅 main，worktree 仅主工作区，无打开 PR，
  `git worktree prune --dry-run --verbose` 无输出。修复已进入 main，无待合并或待删除对象；
  保留 main 与主工作区，不执行无目标删除。
