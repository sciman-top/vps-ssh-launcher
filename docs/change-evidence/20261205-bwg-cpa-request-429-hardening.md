# 2026-12-05 BWG CPA 防请求级 429 架构收紧与离线全管线审计

- **目标主机**：`bwg`（`cli-proxy-api-fork:v8.1.15-daily-cap`，`config.yaml` 单文件 bind-mount，未重启 CPA 容器，未改动任何账号冷却/风险状态）
- **证据层级**：`repo_verified -> filesystem_projected -> host_loaded -> controlled_live`（全量并行门禁 + Go RE2 编译校验 + 真实 Claude Code 样本五车道离线回放 + 排空原子换代 + 严格 doctor + 主机级 `nobody` 函数与回环 HTTP 端到端模拟 + 公网网关单发零重试受控正向实战；不外推为自然流量 `live_accepted` 或长期上游风控免疫）
- **代码提交**：`362dfa2`（`fix(cpa): harden non-claude anthropic headers, nested shell idempotence, and full-pipeline audit`）
- **事务脚本**：`outputs/deploy-admission-429-hardening-20261205.ps1`
- **备份目录**：`/opt/cliproxyapi/backups/20261205T045950.894634378Z-admission-429hardening-20261205`

## 变更摘要

1. **跨生态请求头白名单收紧**（`scripts/remote/cpa-admission.py`）：
   - 非 Claude 车道（`antigravity-oauth`、`workbuddy-oauth`、`workbuddy-intl-oauth`、`zcode-start-plan`）由仅剥离两条硬编码 `anthropic-*` 改为允许 `/v1/messages` 协议头 `anthropic-version`、统一剥离其余所有 `anthropic-*` 与 `x-anthropic-*`；`chatgpt-oauth` 同步补齐 `x-anthropic-*` 剥离；`claude-oauth` 原生透传保持不变。
2. **嵌套空元数据壳与行首不可见字符空块幂等修复**（`scripts/remote/cpa-admission.py`）：
   - 将 `_EMPTY_METADATA_TAG_SHELL` 接入 `_replace_normalized_matches` 的有界不动点剥离（最多 4 轮），一次调用即收敛嵌套标签壳（如 `<system-reminder><billing-header>...</billing-header></system-reminder>`）与含零宽/非 ASCII 空白的空壳，严格满足 `f(f(x)) == f(x)`，且未命中区域的 ZWJ Emoji、ZWNJ 与全角空格保持字节原样。
   - 删除类规则向行首/行尾吸收紧邻的零宽/不可见字符，并在 `rewrite_content()` 中裁剪清洗后仅剩不可见字符与空白的幽灵文本块，避免残留 `\ufeff` / `\u200b` 扰动前缀缓存。
   - 同步更新 `scripts/remote/cpa-admission-integrity-pin.txt`（`6f440c51… -> 33a5d130…`）。
3. **离线全三步生产管线对齐、头值审计与内存态比对助手**（`scripts/cpa_client_payload_audit.py`、`tests/test_cpa_request_429_defense.py`）：
   - `simulate_and_audit_request()` 对齐线上三步顺序（`strip_antigravity_model_switch_items` -> `normalize_antigravity_developer_context` -> `neutralize_agent_identity_text` -> Antigravity CPA `systemInstruction` Go RE2），并对全管线执行两遍幂等断言。
   - 补齐非原生车道异构 `User-Agent`/`Originator` 值泄露审计、任意非 `anthropic-version` 的 `anthropic-*`/`x-anthropic-*` 头审计、`workbuddy-*`/`zcode-start-plan` 的 `empty_metadata_shell` 审计，以及 `/responses` `<model_switch>` 残留审计。
   - `collect_policy_regex_items()` 扩展扫描 `config.yaml` 中 `api-keys.*[].request-scoped-errors` 正则；新增脱敏管理接口内存态键级比对函数 `compare_management_memory_policy()`（显式处理 Go `omitempty` 零值缺键语义，不回显密钥）。
4. **CPA 配置层只读核验（零冗余变更）**：
   - `config.yaml`、`cpa_policy.py` 与 `cpa-guardrail-apply.sh` 已满足全部修订约束（`request-retry=0`、`max-retry-credentials=1`、`streaming.bootstrap-retries=0`、`antigravity.connection-pool` 按凭据启用、`sensitive-words=[]`、`sensitive-words-replace={}`、`sensitive-patterns-replace` 5 条、`oauth.request-scoped-errors` 2 通道、`atomic_write` + 并发修改检测 + 排空重启 + 挂载字节校验），未做无依据改动。

## 验证证据（脱敏）

- **本地全量并行门禁**：`pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/run_gates.ps1 -RunParallel` → `CATALOG_CHECK=PASS`、`build`、`bandit`、`ruff`、`mypy`（170 files）全部通过，pytest **`1976 passed, 32 skipped, 926 subtests passed`**。
- **Go RE2 真实编译校验**：`python scripts/cpa_client_payload_audit.py --validate-policy-re2` → `{"engine": "go-re2", "checked": 7, "failures": []}`。
- **真实客户端离线五车道回放**：`outputs/baseline-claude-code-20261203.json` 在 `antigravity-oauth`、`workbuddy-oauth`、`workbuddy-intl-oauth`、`zcode-start-plan`、`chatgpt-oauth` 五条非原生车道全部 `idempotent=true`、`leak_count=0`、`pass2_stats={}`。
- **投影预检**：`scripts/cpa_bwg_guardrails.ps1 -Profile bwg -AuditProjection` → `CPA_PROJECTION_AUDIT=PASS`。
- **BWG 排空原子换代**：
  - DryRun：`DRY_RUN_OK baseline=6f440c51… candidate=33a5d130… no_swap=true`
  - Apply：`ADMISSION_SWAP_OK pin=33a5d130… backup=/opt/cliproxyapi/backups/20261205T045950.894634378Z-admission-429hardening-20261205`
- **BWG 后置严格验收**：
  - `scripts/cpa_bwg_guardrails.ps1 -Profile bwg` → `DOCTOR_CONTRACT_OK`、`admission-integrity=OK`、`admission-health=OK`、`POLICY_OK`、`semantic-policy=OK`、17 项受管投影全 `MATCH`、四条开放 OAuth 车道全部 `OPEN`、7 天封号信号 `0`、CPA 容器 `restart=0`。
  - 宿主机与容器内 `/CLIProxyAPI/config.yaml` SHA-256 均为 `cfe4f386b98e678a…`（`config_mount_match=true`）；容器 15 分钟窗日志 `regex_or_config_warnings=0`，`cpa-admission` 10 分钟窗 `admission_errors_10m=0`。
  - 主机级 `nobody` 加载线上 `/opt/cliproxyapi/cpa-admission.py` 实测 7 项新不变量全部通过（`HOST_NOBODY_SIMULATION_OK cases=7`）。
- **宿主回环 HTTP 端到端模拟（零外网发包）**：
  - `outputs/sim-429-hardening-e2e-20261205.ps1` 以 `nobody` 加载线上 `/opt/cliproxyapi/cpa-admission.py` 与 `/opt/cliproxyapi/cpa-admission.json`（临时隔离目录覆盖 state/lock 路径），经真实 `Handler` 对接本地 Mock Upstream 跑 6 组 HTTP 用例全部通过（`HOST_HTTP_E2E_SIMULATION_OK cases=6`）：覆盖 `antigravity-oauth` 三步管线与跨生态头白名单、`workbuddy-oauth` 嵌套/不可见空白空壳与 BOM 计费块裁剪及 `می‌روم` 保真、`chatgpt-oauth` 异构头剥离与原生 `Codex Desktop` 透传，以及 `zcode-start-plan` 跨轮不同 `cch=` 剥离后上游字节完全一致。
- **公网网关单发零重试受控正向实战（`controlled_live`，2026-12-05T05:06:38Z）**：
  - `outputs/accept-429-hardening-live-20261205.py` 发包前先通过离线全管线审计（`pre_audit_ok=true`、`leak_count=0`、`idempotent=true`），随后零重试单发两笔极小 `PONG` 正向请求（绝不发送未清洗负向样本）：
    1. `antigravity-oauth`（`gemini-4-hydrogen-xhigh`，`/v1/responses` SSE，携带跨生态测试头 + 嵌套/BOM 空壳 + Codex 第二身份行 + 代码字面量 + `👩‍💻`）：`HTTP 200`、`request_id=172fc83e0c8f41f18f386406d3d2dfb8`、`header_ms=579.0`、`completed_ms=1922.0`、`pong_matched=true`、`usage_in=88 usage_out=74`、`failures=[]`、`retries=0`；同请求 journal 记录 `protocol_normalized kind=antigravity_identity_user_text developer_parts=1 system_parts=1` -> `lane_admit` -> `upstream_result status=200 protocol_result=completed sse_last_event=response.completed sse_terminal_seen=true`。
    2. `workbuddy-oauth`（`deepseek-v4.1-flash`，`/v1/messages` JSON，携带 `anthropic-version` + 跨生态测试头 + 嵌套/BOM 空壳 + Antigravity 自述句）：`HTTP 200`、`request_id=3d361203110f48b981b38c849320b1d9`、`total_ms=1125.0`、`stop_reason=end_turn`、`pong_matched=true`、`usage_in=25 usage_out=2`、`retries=0`；同请求 journal 记录 `protocol_normalized kind=agent_identity_neutralized system_parts=2 user_parts=1` -> `lane_admit` -> `upstream_result status=200 protocol_result=completed`。
  - 后置验证（`outputs/verify-429-postlive-20261205.ps1`）：`/healthz` `status=ok`，五条受管车道全部 `inflight=0`、`pending=0`、`cooldown_active=false`、`failure_streak=0`；容器日志 `regex_or_config_warnings=0`，`cpa-admission` 10 分钟窗 `admission_level_errors_10m=0`。

## 证据边界与回滚入口

- **边界**：本次未变更 `config.yaml` 或 CPA 镜像，管理接口仍保持 `LOOPBACK_KEYED`（配置仅存哈希密钥，未尝试读取明文管理凭据），未做二进制出站抓包；受控实战为每车道 `n=1` 最小正向请求，不外推为自然流量验收或长期上游风控免疫。
- **回滚入口**：在维护锁与 `/run/cpa-admission/requests.lock` 排空锁下，从 `/opt/cliproxyapi/backups/20261205T045950.894634378Z-admission-429hardening-20261205` 还原 `cpa-admission.py`、`cpa_request_guard.py` 与 `/etc/vps-ssh-launcher/cpa-admission.sha256`，重启 `cpa-admission.service` 并复跑 `cpa-admission-integrity-check` 与 `scripts/cpa_bwg_guardrails.ps1 -Profile bwg`。回滚不得清空账号风险或冷却状态；Git 回滚不能代替远端恢复。
