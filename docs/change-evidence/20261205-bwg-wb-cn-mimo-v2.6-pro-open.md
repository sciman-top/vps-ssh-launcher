# BWG CPA：WorkBuddy CN 开放 mimo-v2.6-pro（2026-12-05）

**性质**：仓库契约 + 真实远端写入（release 级留档）。状态=`live_accepted`（受控单发样本）；
证据分层见「验收」与「证据边界」。时间均为 UTC，本地记 2026-12-05。

## 授权

用户指令（2026-12-05 第 1 段）：`CPA上新增开放以下模型路由/映射：Xiaomi MiMo-V2.6-Pro  workbuddy CN`。
第 2 段（用户确认投影部署后）：「授权按你的推荐/建议自动执行修复和优化，直至完成所有任务」。
同一指令中的 `workbuddy CN` 指 realm，CPA 侧客户端面名称取上游 id `mimo-v2.6-pro`
（与 CN 插件动态目录一致，见下）。

## 裁决

| 事项 | 结论 | 依据 |
|---|---|---|
| 开放形态 | 裸 pin `mimo-v2.6-pro`（无 alias） | 对齐 `minimax-m4`（2026-12-04）与 `hy4flash`（2026-11-28）先例：无其他车道声明该名（zhipu=glm 系、chatgpt=gpt 系、antigravity=gemini 系、zsp=glm-start），`oauth_model_aliases` 桥不动 |
| 排除表处置 | `plugin_exclusions.workbuddy-provider` 摘除 `mimo-v2.6-pro` | 该名来自 2026-11-25 部署面快照（append-only 契约的排除项），pin 化后必须离开排除表，否则宿主的 `oauth-excluded-models` 仍会把它挡掉 |
| 车道 | `workbuddy-oauth`（CN，`max_inflight=1`） | `LANE_SOURCES` 的 `plugin` 派生；admission 车道表随 manifest 同步 |
| 上下文窗口 | 先不钉，部署后按**上游实测值**补钉 1,000,000 | 部署前无官方公布值，不猜；部署后 `/v1/models?client_version=0.154.0` 返回该名 `context_window=1000000 / max_context_window=1000000 / max_tokens=128000`（插件 `owned_by=workbuddy-provider` 的真实元数据，非本地推算），据此补 `oauth_settings.workbuddy-provider` 钉 + `config/codex-model-context-overrides.json`（压缩阈值 320000，与同族 1M 模型一致）。见「部署执行」§3 |
| developer-role override | 不加 | 2026-11-17 的 `developer` 角色拒收是 workbuddy 上游的**通用**通道行为（`requests.payload.override` 的 responses→chat 改写针对具体车道模型表），但当前已开 pin 中 `hy4flash`/`minimax-m4` 同样未列入 override 表且在用，先例=不动 |

## 仓库改动（六面中的四面由 `--sync` 派生，两面手改）

- `scripts/remote/cpa_provider_routes.json`（真源）：`plugin_routes[workbuddy-provider/cn].models`
  追加 `mimo-v2.6-pro`；`plugin_exclusions.workbuddy-provider` 摘除该名；route `note` 追加 12-05 条目。
- `scripts/remote/cpa-admission.json`：`workbuddy-oauth` 车道模型表追加（派生）。
- `scripts/remote/cpa-guardrail-apply.sh` / `cpa-guardrail-doctor.sh`：内嵌 `expected` 车道表追加（派生）。
- `tests/cpa_catalog_expectations.py`：`ADMISSION_LANE_MODELS`（派生）+ `WORKBUDDY_PLUGIN_MODELS`、
  `WORKBUDDY_PLUGIN_ADMISSION_MODELS` 手改。
- `tests/test_cpa_workbuddy_realm_pins.py`：CN pin 顺序断言更新 + 新增
  `test_mimo_v2_6_pro_is_a_bare_pin_without_alias_or_exclusion`。
- `tests/test_cpa_catalog_check.py`：CN 车道派生断言更新。

## 验证（最低证明）

- `python scripts/cpa_catalog_check.py` → `CATALOG_CHECK=PASS`；`--print-derived` 显示
  `workbuddy-oauth: [..., 'hy4flash', 'minimax-m4', 'mimo-v2.6-pro']`。
- `pytest tests/test_cpa_catalog_check.py tests/test_cpa_workbuddy_realm_pins.py tests/test_cpa_admission.py
  tests/test_cpa_cache_reset_probe.py` → **437 passed, 3 skipped**（skip 均为 POSIX-only）。
- `pytest tests/test_cpa_status.py tests/test_cpa_guardrails_script.py tests/test_cpa_policy_runtime.py
  tests/test_cpa_admission_credits.py tests/test_cpa_admission_credits_e2e.py` →
  **197 passed, 149 subtests passed**。
- `git diff --check` 干净。
- **未跑** `scripts/run_gates.ps1` 全量（本轮未触及 Python runtime 逻辑，仅契约表与测试）。

## 部署执行（2026-12-05，UTC 04:05–04:09）

授权：用户「授权按你的推荐/建议自动执行修复和优化」。

### 1 投影 `-Apply`

- 本地预检 `-AuditProjection` → `CPA_PROJECTION_AUDIT=PASS evidence=filesystem_projection`
  （apply/doctor 模板均 `READY`）。
- 提交 `8b5c2cf` 后执行 `-Apply` → `GUARDRAILS_APPLIED`，
  备份 `/root/cpa-guardrails-backup-20261205T040455.980198346Z`。
- 远端读回：`CN_PINS=…,minimax-m4,mimo-v2.6-pro`、`MIMO_IN_EXCL=false`、
  `LANE_MODELS=…,mimo-v2.6-pro`、workbuddy-provider 排除表 14 项（宿主行仍在，见 §2）。

### 2 reviewed config surgery（摘除陈旧排除行）

- 排除投影是 append-only 契约：`-Apply` 不回删宿主行，宿主 `config.yaml:194` 仍有
  `    - mimo-v2.6-pro`（`    workbuddy-provider:` 通道下，inode `525343`）。
- 事务内断言：单行唯一、通道必须是 `workbuddy-provider:`、post-parse 该名消失、
  YAML diff 路径严格等于 `[('oauth','excluded-models','workbuddy-provider')]`。
  **首次 dry-run 被自己的通道断言拦下**（初版按 2 空格缩进找同级键，实际块是 4 空格），
  修正后 `SURGERY_DRY_RUN=OK` 才 apply——这条断言正是为了防止摘错通道的排除行。
- `SURGERY_APPLIED_OK`：inode `525343` 保联（docker bind 安全），
  SHA `f25b7460…`→`eaa51b9f…`，备份
  `/opt/cliproxyapi/backups/20261205T040617.038048Z-mimo-v2.6-pro-open/config.yaml`。

### 3 上下文钉定（部署后按实测补钉）

- 重启后 `/v1/models?client_version=0.154.0` 已返回 `context_window=1000000`
  / `max_context_window=1000000` / `max_tokens=128000`，无 `auto_compact_token_limit`。
- 据此在 manifest `oauth_settings.workbuddy-provider` 增加
  `mimo-v2.6-pro: max-context-length 1000000`，`--sync` 派生
  `config/codex-model-context-overrides.json`（压缩阈值 320000）；提交 `cfb296b`，
  再次 `-Apply` → `GUARDRAILS_APPLIED`（`models=15`），
  备份 `/root/cpa-guardrails-backup-20261205T040838.252095279Z`，无需再重启。

### 4 重启

`docker compose restart cli-proxy-api`：`v8.1.15` / `Commit 720de54a…+daily-cap`，
`plugin registered workbuddy-provider version=1.0.2`，`PANIC_FATAL_LINES=0`。

## 验收

| 层 | 结果 |
|---|---|
| 目录 | `/v1/models` **14 → 15**，`mimo-v2.6-pro` 在册、`owned_by=workbuddy-provider` |
| 客户端上下文 | 该名返回真实元数据；补钉后 `ctx/max=1000000` 与 manifest 一致 |
| admission | journal `lane_admit lane=workbuddy-oauth model=mimo-v2.6-pro` → `upstream_result status=200 successful=true protocol_result=completed` |
| 受控实战单发（零重试） | chat 流式 **HTTP 200**、`PONG`、`finish_reason=stop`、`[DONE]` 终止、`sse_terminal_seen=true`、TTFT `1078ms`、`waited_ms=2`、`model` 回显未被替换；`usage_in=15 usage_out=3` |
| strict doctor | **`DOCTOR_CONTRACT_OK`**；`MODEL_IDS_UNKNOWN=none`、`MODEL_CONTEXT_DRIFT/MISSING/UNREADABLE=none`、`projection-drift` 全 `MATCH` |
| 本地门禁 | `CATALOG_CHECK=PASS`；定向 pytest 420 passed / 3 skipped；`check_docs.py` PASS |

**证据边界**：以上为单发受控样本 + 目录/投影/契约面，未宣称自然流量长期表现或账号安全验收；
缓存命中需后续自然流量观察（探针样本量太小不具统计意义）。

## 既有观察项（非本次引入）

`-Observe` 报 `DOCTOR_CONTRACT_OBSERVE_FAILED`，唯一判负来源是 `admission-health=FAIL`：
该门要求 `/var/lib/cpa-admission/<lane>-risk.json` 内嵌 `state` 快照（`cooldown_scope`/
`strict_backoff`/`state_persisted`…），而五个 lane 的状态文件现存形态都是扁平的
`{version, not_before, hold_reason}`，且四条 `oauth_lane` 均为 `posture=OPEN`。
部署后的 strict doctor 的 `==admission==` 段是 `OK`（非 observe 路径），故这是
`-Observe` 与状态文件版本之间的契约差，不是本次投影引起，也未在本次改动。
其余观察值：`admission_request_guard_refusal_reasons=flock/maintenance_busy:31`
（来自本轮自身的维护锁窗口）、`admission_lane_rejects_24h=11`（`model_cooldown:10`，
全在 `chatgpt-oauth`）、`model_substitution` 1 条既有 `hydrogen→hydrogen-xhigh` 评审对。

## 回滚

1. **config.yaml**：`cp -a /opt/cliproxyapi/backups/20261205T040617.038048Z-mimo-v2.6-pro-open/config.yaml`
   回写（inode 已保联，可直接 `cat >`）+ `docker compose restart cli-proxy-api`
   → 回到 `mimo-v2.6-pro` 被排除态（14 模型）。
2. **投影面**：revert `8b5c2cf`、`cfb296b` 后重跑 `-Apply`；注意 `--sync` 只同步 pin，
   不会把 `mimo-v2.6-pro` 自动写回 `plugin_exclusions`（需手改回填）。
3. **上下文钉**：`cfb296b` 单独 revert 即撤掉钉定；不影响路由可用性。
4. Git 回滚不能替代远端恢复，两者须分别执行。
