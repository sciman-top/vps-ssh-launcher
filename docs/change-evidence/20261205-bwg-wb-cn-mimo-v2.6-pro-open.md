# BWG CPA：WorkBuddy CN 开放 mimo-v2.6-pro（2026-12-05）

**性质**：仓库内契约（契约面）改动，**未做远端写入**。状态=`filesystem_projected`；
远端部署与 live 验收待执行（见「未执行与回滚」）。

## 授权

用户指令（2026-12-05）：`CPA上新增开放以下模型路由/映射：Xiaomi MiMo-V2.6-Pro  workbuddy CN`。
同一指令中的 `workbuddy CN` 指 realm，CPA 侧客户端面名称取上游 id `mimo-v2.6-pro`
（与 CN 插件动态目录一致，见下）。

## 裁决

| 事项 | 结论 | 依据 |
|---|---|---|
| 开放形态 | 裸 pin `mimo-v2.6-pro`（无 alias） | 对齐 `minimax-m4`（2026-12-04）与 `hy4flash`（2026-11-28）先例：无其他车道声明该名（zhipu=glm 系、chatgpt=gpt 系、antigravity=gemini 系、zsp=glm-start），`oauth_model_aliases` 桥不动 |
| 排除表处置 | `plugin_exclusions.workbuddy-provider` 摘除 `mimo-v2.6-pro` | 该名来自 2026-11-25 部署面快照（append-only 契约的排除项），pin 化后必须离开排除表，否则宿主的 `oauth-excluded-models` 仍会把它挡掉 |
| 车道 | `workbuddy-oauth`（CN，`max_inflight=1`） | `LANE_SOURCES` 的 `plugin` 派生；admission 车道表随 manifest 同步 |
| 上下文窗口 | **不加 `max-context-length` 钉定** | Xiaomi MiMo 官方未公布 V2.6-Pro 窗口；不猜值。代价=该名不带客户端上下文元数据（doctor `==client-model-context==` 对缺失元数据的模型按硬失败处理，见「未执行与回滚」1） |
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

## 未执行与回滚

1. **远端部署未执行**：需要走 12-04 的 reviewed config surgery 顺序（guardrails `-Apply` 投影 →
   config.yaml 摘除陈旧 `    - mimo-v2.6-pro` 排除行 → 容器重启 → `/v1/models` 验证）。
   这是真实远端写入，未在本轮授权窗口内执行。
2. **上下文钉定待补**：若 /v1/models 为该名返回 context 元数据而 manifest 无钉，
   doctor `==client-model-context==` 会以 `MODEL_CONTEXT_UNREADABLE` 失败关闭；届时以官方公布的
   窗口值补 `oauth_settings.workbuddy-provider` + `config/codex-model-context-overrides.json` 两处。
3. **回滚（仓库）**：revert 本提交即可；`plugin_exclusions` 的 `mimo-v2.6-pro` 条目需**手改回填**——
   `--sync` 只同步 pin，不会自动把摘除项写回排除表。
4. **回滚（远端，部署后）**：自备份的 config.yaml 回写 + 重启即回到排除态（13/14 模型基线由当次
   备份决定）；Git 回滚不能替代远端恢复。
