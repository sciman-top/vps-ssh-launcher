# 2026-12-31 双机 CPA 第二轮深度审查修复、弃用账号残留清理与串行部署留证

**性质**：真实远端写入与受控实战验收留证（redaction-first）。时间均为 UTC（北京时间 +8h）。严格按 `aliyun -> bwg` 串行执行，零并行写两台；受控实战仅发 2 发零重试最小探针。
**授权**：用户指令（2026-12-31）明确要求清除已弃用 OAuth / API key 账号及其残留记录（仅保留 `aliyun`/`bwg` CPA 界面现存账号，且未来重登单账号），并授权按审查建议连续自动修复、投影部署与验收至收口。

## 一、代码与配置变更摘要（提交 `fd51426e`、`6428309f`）

1. **准入网关稳定性、SSE 观测与错误信封修复（`scripts/remote/cpa-admission.py`、`scripts/remote/cpa-admission-integrity-pin.txt`）**：
   - 修复 `RequestGuardBroker.acquire()` 在持有非重入 `threading.Lock` 期间调用 `self.start()` 引发的自死锁（拆出 `_start_locked()`）。
   - 修复 `StreamErrorProbe._observe_output_text()` 在标准两段式 Chat Completions SSE 尾包空 delta 时丢弃 `finish_reason`（`stop`/`length`/`content_filter`/`tool_calls`）的缺陷，同时保留 `reasoning_only` 判定语义。
   - 补齐协议错误信封与容量/风险分类：Trae 裸 JSON `4011`/`9074` 与 WorkBuddy `6008`/`14003`/`14018` 纳入 lane 容量冷却，WorkBuddy `11128`/`11158` 入解析；ChatGPT 顶层 `{"detail": ...}` 纳入解析；Antigravity 解包 `upstream 403:` 文本包裹并识别 `UNSUPPORTED_LOCATION`/`LOCATION_NOT_ELIGIBLE`（落 `authentication_required`，不误升 TOS）。
   - 全局补剥 CDN/代理头（`cf-*`/`true-client-ip`/`x-client-ip`）、浏览器 Client Hints/Fetch Metadata（`sec-ch-ua*`/`sec-fetch-*`）及内部追踪头 `x-cockpit-instance-id`；`_LIBRARY_CLIENT_HEADER_TOKENS` 补齐 `undici`/`bun/`/`deno/`/`reqwest`；无车道 passthrough 剥离 `system`/`developer` 动态 `x-anthropic-billing-header` 以保护前缀缓存；修复纯空白 content part 误删边界。
   - 完整性 pin 换代至 `e1e136e82d8950b012492f836838722a576a6a8b1c0c9274dd63b4ed09456077`。
2. **策略、保活、状态与审计脚本修复**：
   - `scripts/remote/cpa_policy.py` 与 `scripts/remote/cpa-guardrail-apply.sh`：修复 `lint_source()` `node.name` → `node.func.id`；修复 `sensitive-patterns-replace` 规则遗漏 `(?:[ \t]+code)?` 并放行自上一代受管规则平滑升级；`_admission_config_issues()` 补齐 `requests_per_minute` / `min_interval_seconds` / `mirror_probe_interval_seconds` 正数强校验。
   - `scripts/cpa_status.py`：修复 `--remote-serve` 透传 `layout`；过滤 `disabled: true` 凭据；多凭据池部分冷却/耗尽时准确报 `CRED_DEGRADED`。
   - `scripts/remote/cpa_workbuddy_keepalive.py`：修复 `HTTPError` 保留有界响应体并在非 200 分支提取 `error`/`message`，确保包裹限流触发批量熔断。
   - `scripts/cpa_natural_traffic_audit.py` & `scripts/cpa_cache_reset_probe.py`：新增多模型共享 lane 聚合 60s 突发告警；`cpa_cache_reset_probe.py` 过滤 `lane_probe`；`--ssh-profile aliyun` 自动默认 `cpa-admission-cn`。
   - `scripts/remote/cpa-guardrail-doctor.sh`、`scripts/cpa_aliyun_guardrails.ps1`、`scripts/cpa_admission_risk_audit.py`、`scripts/cpa_client_payload_audit.py`：Codex 凭据统计过滤 `disabled: true`；`KNOWN_NAME_VARIANT_PATTERN` 补齐 `kimi-k3.2-flash`/`minimax-m3.1-flash` 的 `-wb`/`-trae` 变体对；收紧 Trae `4011` 日志正则并修正变量拼写；`_catalog_set` 补齐 `codex_api_key_routes`/`claude_api_key_routes`；同步载荷审计头表。

## 二、双机现存账号盘点与 BWG 弃用残留清理

- **`aliyun`（盘点干净，零弃用凭据）**：保留现役 6 枚 OAuth 凭据（`traework-provider` ×3、`workbuddy-provider` ×3）与 1 个 API key 渠道（`zhipu-plan` / `glm-5.3-flash`）。
- **`bwg`（仅保留现役 `ai.input.im` 与 `aliyun-cn-cpa` 渠道；清除已弃用 OAuth 与历史残留）**：
  - 备份目录：`/opt/cliproxyapi/backups/20261231T122823Z-cleanup-deprecated-oauth-leftovers`（`0700`）
  - 移出 7 枚已停用弃用 WorkBuddy INTL 凭据（`workbuddyai-*.json`，`CLEANED_WORKBUDDY_INTL_AUTH=7`）；
  - 移出历史遗留插件备份 `workbuddy.so.upstream-0.9.58.bak`（`CLEANED_LEGACY_PLUGIN_BAK=1`）；
  - 移出 2 份旧风险快照（`antigravity-risk.json.before-release-20261123T191618Z.json`、`20261124T015941Z.json`）；
  - 重置已归零旧号残留的 `antigravity-risk.json`（原 `account_restricted`）与 `claude-risk.json`（原 `authentication_required`）为 `{"version": 1, "not_before": 0, "hold_reason": null}`。

## 三、分层验证证据

| 层级 | 证据 |
| --- | --- |
| `repo_verified` | Full 并行门禁 `scripts/run_gates.ps1 -RunParallel` 全绿：`CATALOG_CHECK=PASS`、`build`、`bandit`、`ruff`、`ruff format`、`mypy`（183 files）、**`2257 passed, 32 skipped, 990 subtests passed`**（`exit=0`）；`cpa_client_payload_audit.py --validate-policy-re2` 返回 `checked=7, failures=[]`；后续 `6428309f` 经 `tests/test_cpa_guardrails_script.py` **`79 passed, 124 subtests passed`** 验证。 |
| `filesystem_projected` | Aliyun 5/5 `PROJECTION_HASH_VERIFIED`（`cpa-admission.py sha=e1e136e82d89`、`cpa-workbuddy-keepalive.py sha=1f45fa0225b7`）；BWG Admission 换代 `ADMISSION_SWAP_OK pin=e1e136e82d89…` + `-Apply` 17/17 `PROJECTION_HASH_VERIFIED`、`config-mount-bytes=MATCH`、`INTL_AUTH_READBACK disabled=0 of=0`。 |
| `host_loaded` | Aliyun `ALIYUN_CPA_OBSERVE=OK`（5/5 `MATCH`、`admission_cn_integrity=OK`、`config_hardening=OK`、`models_count=9`、`workbuddy_session_health=assumed_alive:3`、`trae_session_health=total:3 access_alive:3`、`fail2ban_cpa_cn=OK`）；BWG `HEALTH_OK`、`READY_STATUS=200`、`lane-hold=OK`（全部 6 条车道 `OPEN`）、`model_substitution_unknown_pairs=0`、`syntax` 与 `fail2ban` 全绿（仅余同日 `v8.1.43` 换芯既有的 `runtime_binary_hash` 基线差异）。 |
| `controlled-live` | 经 `scripts/cpa_single_shot_probe.py --profile bwg` 发 2 发零重试跨机单发实测（BWG `8318` → Aliyun CN）：`glm-5.3-flash-wb` `HTTP 200` / `finish_reason=stop` / `6378ms`（`waited_ms=3`）；`deepseek-v4.1-flash-trae` `HTTP 200` / `finish_reason=stop` / `2297ms`（`waited_ms=4`）— 均为 **`LIVE_ACCEPTED`**。 |

## 四、串行部署与回滚入口

1. **Aliyun（`2026-12-31T12:27Z`）**：
   - 备份目录：`/root/cpa-aliyun-guardrails-backup-20261231T122716.018113528Z`。
   - 回滚：维护锁下自备份目录恢复配置与脚本并重启 `cli-proxy-api-cn` 与 `cpa-admission-cn.service`，复验 `-Observe`。
2. **BWG（`2026-12-31T12:28Z–12:32Z`）**：
   - 弃用清理备份：`/opt/cliproxyapi/backups/20261231T122823Z-cleanup-deprecated-oauth-leftovers`；
   - Admission 换代备份：`/opt/cliproxyapi/backups/20261231T122839.163471886Z-admission-20261231-deep-audit`；
   - 护栏投影备份：`/root/cpa-guardrails-backup-20261231T123236.102747122Z`。
   - 回滚：维护锁与排空锁下分别自上述备份恢复对应凭据/风险文件、`cpa-admission.py`、`cpa_request_guard.py`、`cpa-admission.sha256`、`cpa_policy.py` 与 `config.yaml`，重启对应服务并复验；Git 回滚不能代替远端恢复。
