# 2026-12-31 双机 CPA 第三轮深度审查修复、跨机 Session 亲和、v8.1.43 调优与串行部署留证

**性质**：真实远端写入与受控实战验收留证（redaction-first）。时间均为 UTC（北京时间 +8h）。严格按 `aliyun -> bwg` 串行执行，零并行写两台；受控实战仅发 2 发零重试最小探针。
**授权**：用户明确授权按深度审查建议连续自动修复、投影部署与验收直至完成全部任务。

## 一、代码与配置变更摘要（提交 `930b5a5b`）

1. **准入网关熔断、信封与清洗补齐（`scripts/remote/cpa-admission.py`、`scripts/remote/cpa-admission-integrity-pin.txt`、`scripts/cpa_client_payload_audit.py`）**：
   - 修复 `oauth_risk_signal()` 中包装态 WorkBuddy `11140`（`upstream 403: {"code":11140,...}`）未检查 `upstream_code == 11140` 导致封号漏挂起 `account_restricted` 的 fail-open 缺陷。
   - 修复 `capacity_scope()` 中非流式 HTTP 200 正常回答正文提及 `RESOURCE_EXHAUSTED` 误触发 `antigravity-oauth` 车道熔断的误报缺陷（仅提取到协议错误对象或非 `2xx` 状态码时扫描原始响应体）。
   - 修复 `antigravity_envelope()` 调用 `protocol_errors(body)` 漏传 `"antigravity-oauth"` 导致 prose 包装 429 丢失 `account` / `quota_group` 作用域的问题；在 `STANDING_RESTRICTION_REASONS` 补齐 `AI_POLICY_REQUIRED`、`UNSUPPORTED_CLIENT`。
   - 扩展 `neutralize_agent_identity_text()` 覆盖原生 Gemini `:generateContent` / `:streamGenerateContent`（含 `request` 包装），严格跳过 `thought` / `thoughtSignature` / `thought_signature` 分片；同步扩展 `cpa_client_payload_audit.py`。
   - 在 `filter_upstream_request_headers()` 与审计头表中补齐跨生态 `x-goog-*` / `x-gemini-*`（非 Google 车道）与 `openai-beta` / `openai-organization` / `openai-project`（非 OpenAI 车道）剥离，同时保留 `x-session-id` / `x-client-request-id` / `x-openai-subagent`。
   - 完整性 pin 换代至 `7601db4b8664c0f845288e758a6523e2702a4d580c79a91f355eea401ef8d65c`。
2. **跨机 Session 亲和、策略防漂移与 `v8.1.43` / Trae 调优（`scripts/remote/cpa-guardrail-apply.sh`、`scripts/remote/cpa_policy.py`、`scripts/cpa_aliyun_guardrails.ps1`）**：
   - BWG 委托槽 `aliyun-cn-cpa` 注入 `headers: {"x-session-id": "$CPA-SESSION-ID", "x-client-request-id": "$X-Client-Request-Id"}` 并加策略校验，打通 BWG → Aliyun 跨机压缩后 Session 亲和与缓存复用。
   - 新增 `_runtime_safety_override_issues()` fail-closed 漂移门禁：拦截显式设置的 `codex.header-defaults.user-agent`、`antigravity.signature-cache-enabled: false`、`server.kv-store.disabled: true`、`requests.passthrough-headers: true`。
   - 启用并 pin `v8.1.43` Antigravity 原生选项：`refresh-mode: "lazy"`（消除空闲号后台定时 `/token` 刷新噪音）与 `gzip-request-min-bytes: 1024`（压缩大上下文上传，自带 415 自动回退）；修正 `tos-pause-window` 上游默认值注释（上游 `v8.1.43` 默认实为 `"0"`）。
   - Aliyun `traework-provider` 插件关闭主动生成式心跳 `active_ping_enabled: false` 并纳入 `-Observe` 强校验。

## 二、分层验证证据

| 层级 | 证据 |
| --- | --- |
| `repo_verified` | Full 并行门禁 `scripts/run_gates.ps1 -RunParallel` 全绿：`CATALOG_CHECK=PASS`、`build`、`bandit`、`ruff`、`mypy`（183 files, 0 issues）、**`2259 passed, 32 skipped, 990 subtests passed`**（`exit=0`）；`cpa_client_payload_audit.py --validate-policy-re2` 返回 `checked=7, failures=[]`；`cpa_bwg_guardrails.ps1 -AuditProjection` 返回 `CPA_PROJECTION_AUDIT=PASS`。 |
| `filesystem_projected` | Aliyun `-Apply` 5/5 `PROJECTION_HASH_VERIFIED`（`cpa-admission.py sha=7601db4b8664`、`cpa-admission.sha256 sha=6c9b1f16a7e4`）；BWG Admission 原子换代（同步 `cpa-admission.py`、`cpa-admission.sha256` 与 `/usr/local/libexec/cpa_request_guard.py` 代际指纹 `SOURCE_SHA256`）返回 `ADMISSION_INTEGRITY_OK` + `ADMISSION_SWAP_OK pin=7601db4b8664…`，随后 BWG `-Apply` 17/17 `PROJECTION_HASH_VERIFIED`、`config-mount-bytes=MATCH`、`READY_STATUS=200`、`GUARDRAILS_APPLIED`。 |
| `host_loaded` | Aliyun `ALIYUN_CPA_OBSERVE=OK`（5/5 `MATCH`、`admission_cn_integrity=OK`、`config_hardening=OK`、`active_ping_enabled: false`、`models_count=9`、`workbuddy_session_health=assumed_alive:3`、`trae_session_health=total:3 access_alive:3`、`credential_ban_signals_7d=0`、`fail2ban_cpa_cn=OK`）；BWG `-Observe` 显示 `POLICY_OK`、`semantic-policy=OK`、`admission-integrity=OK`、`admission-health=OK`、`lane-hold=OK`（全部 6 条车道 `OPEN`）、`model_substitution_unknown_pairs=0`、`credential_ban_signals_7d=0`、`syntax=OK`（仅余 `v8.1.43` 换芯既有的 `runtime-binary-hash` 基线差异）。 |
| `controlled-live` | 经 `scripts/cpa_single_shot_probe.py --profile bwg` 发 2 发零重试跨机单发实测（BWG `8318` → Aliyun CN）：`glm-5.3-flash-wb` `HTTP 200` / `finish_reason=stop` / `6785ms`（`waited_ms=5`）；`deepseek-v4.1-flash-trae` `HTTP 200` / `finish_reason=stop` / `2460ms`（`waited_ms=2`）— 均为 **`LIVE_ACCEPTED`**。 |

## 三、串行部署与回滚入口

1. **Aliyun（`2026-12-31T13:44Z`）**：
   - 备份目录：`/root/cpa-aliyun-guardrails-backup-20261231T134442.143115319Z`。
   - 回滚：维护锁下自备份恢复 `config.yaml`、`cpa-admission.py`、`cpa-admission.sha256` 等并重启 `cli-proxy-api-cn` 与 `cpa-admission-cn.service`，复验 `-Observe`。
2. **BWG（`2026-12-31T13:47Z–13:48Z`）**：
   - Admission 换代备份：`/opt/cliproxyapi/backups/20261231T134716.255593710Z-admission-20261231-deep-audit-r3`（含旧版 `cpa-admission.py`、`cpa-admission.sha256`、`cpa_request_guard.py`）；
   - 护栏投影备份：`/root/cpa-guardrails-backup-20261231T134833.857199626Z`。
   - 回滚：维护锁下自备份恢复 `cpa-admission.py`、`cpa_request_guard.py`、`cpa-admission.sha256`、`cpa_policy.py` 与 `config.yaml`，重启 `cpa-admission.service` 与 `cli-proxy-api` 容器并复验；Git 回滚不能代替远端恢复。
