# 2026-12-03 BWG CPA 防请求级 429 架构加固与离线审计闭环

- **目标主机**：`bwg`（`cli-proxy-api-fork:v8.1.13-daily-cap-envelope`，`config.yaml` 单文件 bind-mount）
- **证据层级**：`repo_verified -> filesystem_projected -> host_loaded -> controlled_live`（离线真实客户端回放 + 严格 doctor + 容器内挂载一致性 + 零告警日志 + 公网单次受控流式验收；自然流量 `live_accepted` 未建立，不外推为长期上游风控免疫）
- **备份目录**：
  - Admission 代际切换备份：`/opt/cliproxyapi/backups/20261203T125523.577437954Z-admission-429def-20261203`、`/opt/cliproxyapi/backups/20261203T130833.026919630Z-admission-429def-20261203`
  - Guardrails 全量投影备份：`/root/cpa-guardrails-backup-20261203T125546.057392464Z`

## 变更摘要

1. **跨生态请求头隔离扩展**（`scripts/remote/cpa-admission.py`）：
   - `filter_upstream_request_headers()` 由仅覆盖 `chatgpt-oauth` 扩展至 `antigravity-oauth`、`workbuddy-oauth`、`workbuddy-intl-oauth`、`zcode-start-plan`；按车道剥离跨生态指纹头（`anthropic-beta`、`x-claude-*`、`x-stainless-*`、`x-codex-*`、`x-openai-internal-*`、`x-zcode-*` 及非原生 `User-Agent`/`Originator`），保留 `/v1/messages` 协议头 `anthropic-version` 与各原生车道透传。
2. **预处理不变量与空壳裁剪**（`scripts/remote/cpa-admission.py`）：
   - 在身份句/计费头清洗前统一执行零宽/不可见字符剥离与非 ASCII 空白归一化（`preprocess_sanitize_text`）；清洗后裁剪空元数据标签壳与纯空白文本块；将 `antigravity-oauth` 的 `system` 角色纳入前置清洗（仍保留 Antigravity 原生自介）。
   - 同步更新 `scripts/remote/cpa-admission-integrity-pin.txt`（`a0b46724… -> a5560bba…`）。
3. **退役失效零宽混淆字段**（`scripts/remote/cpa_policy.py`、`scripts/remote/cpa-guardrail-apply.sh`）：
   - 将 `oauth.providers.antigravity.sensitive-words` 钉定为空列表 `[]`，消除 U+200B 零宽注入对前缀缓存的扰动；保留已实证的 `sensitive-patterns-replace`、`sensitive-words-replace` 与 `oauth.request-scoped-errors`。
4. **Go RE2 真实编译校验与客户端升级前离线回环审计门禁**（`scripts/cpa_client_payload_audit.py`、`tests/test_cpa_request_429_defense.py`）：
   - 通过本机 Go 工具链（`regexp.Compile`）校验全部托管正则（`checked=6`, `failures=[]`）。
   - 提供零外发回环抓包（`--capture-loopback`）、模拟清洗、幂等性校验（`f(f(x)) == f(x)`）、0 指纹泄露断言与升级基线 diff。

## 验证证据（脱敏）

- **本地全量门禁**：`pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/run_gates.ps1 -RunParallel` → `1937 passed, 30 skipped, 905 subtests passed`（`catalog`、`build`、`bandit`、`ruff`、`mypy` 168 files 全部通过）。
- **Go RE2 真实引擎校验**：`scripts/cpa_client_payload_audit.py --validate-policy-re2` → `{"engine": "go-re2", "checked": 6, "failures": []}`。
- **投影预检**：`scripts/cpa_bwg_guardrails.ps1 -Profile bwg -AuditProjection` → `CPA_PROJECTION_AUDIT=PASS`。
- **BWG 事务上线**：
  - `outputs/deploy-admission-429-defense-20261203.ps1` → `ADMISSION_SWAP_OK pin=a5560bba…`
  - `scripts/cpa_bwg_guardrails.ps1 -Profile bwg -Apply` → `GUARDRAILS_APPLIED`, `READY_STATUS=200`, `HEALTH_OK`
- **BWG 严格验收**：
  - `scripts/cpa_bwg_guardrails.ps1 -Profile bwg` → `DOCTOR_CONTRACT_OK`
  - 单文件 bind-mount 一致性：宿主机与容器内 `/CLIProxyAPI/config.yaml` SHA-256 均为 `36c880bef6e54af7…`（`match=True`），`antigravity.sensitive-words=[]`。
  - 重载后容器日志 `0` 配置告警、`0` 正则编译报错；`cpa-admission` 日志 `0` 错误。
- **真实客户端零外发回环抓包与二次收紧**：
  - 本机真实 Claude Code 首轮完整请求（`88,948` 字节，零外部 AI 发包）捕获至 `outputs/baseline-claude-code-20261203.json`；发现并补齐 `x-app` 与 `anthropic-dangerous-direct-browser-access` 跨车道剥离，Admission pin 升级至 `9fd1e8e1…` 并在 BWG 复跑严格 doctor 通过（`DOCTOR_CONTRACT_OK`）。
  - 全部非原生车道（`antigravity-oauth`、`workbuddy-oauth`、`zcode-start-plan`、`chatgpt-oauth`）模拟清洗均通过 `idempotent=True`、`leak_count=0`。
- **受控线上单次流式验收（`controlled_live`）**：
  - `scripts/cpa_stream_acceptance.py --model gpt-6-luna`（公网网关，单次零重试）→ `result=PASS`、`http_status=200`、`retries=0`、`header_ms=632`、`completed_ms=7606`、`request_id=bbf3c39e0ee046e0bacec4945eaf88ef`、`failures=[]`。

## 回滚入口

- 恢复 Admission 代际：从 `/opt/cliproxyapi/backups/20261203T125523.577437954Z-admission-429def-20261203` 还原 `cpa-admission.py`、`cpa_request_guard.py` 与 `cpa-admission.sha256` 并在排它 `requests.lock` 下重启 `cpa-admission`。
- 恢复 Guardrails 与 `config.yaml`：从 `/root/cpa-guardrails-backup-20261203T125546.057392464Z` 还原配置与脚本并在排它 drain 下重建容器。
