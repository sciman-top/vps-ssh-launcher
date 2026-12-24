# 2026-12-25 bwg/aliyun 双机开名 `kimi-k3.2-flash-wb`（WorkBuddy CN）

**性质**：真实远端写入留证。裁决=用户 2026-12-24 指令「开名 Kimi-K3.2-Flash-wb（WorkBuddy CN）」（前置铁律满足：开名由用户发起；用户标题式指令按上游发现名小写约定归一为 `kimi-k3.2-flash-wb`，与 12-22 口径一致）。时间 UTC+8。

## 仓库侧变更（提交 `076456a3`，15 文件）

- manifest `cpa_provider_routes.json`：`plugin_routes[workbuddy-provider].models` += `kimi-k3.2-flash`（CN pin，排序位）；`oauth_model_aliases[workbuddy-provider]` += `kimi-k3.2-flash→kimi-k3.2-flash-wb`；`plugin_exclusions[workbuddy-provider]` 摘 `kimi-k3.2-flash`（12-22 留置的 wb 侧裸名墓碑解除转钉，与 trae 侧 12-22 开名同形）；`oauth_settings[workbuddy-provider]` += `kimi-k3.2-flash` `max-context-length=1000000`（沿兄弟 1M 假设，无上游数据）；`workbuddy_developer_role_override.models` += `kimi-k3.2-flash-wb`；两条 note 叙事记日期。
- 手改字面量：`cpa_policy.py` `aliyun_cn_models` 委派槽期望集 += `kimi-k3.2-flash-wb`；`cpa-guardrail-apply.sh` aliyun-cn-cpa 委派槽模型集 += 同名（带 1M 钉窗，wb 项随 manifest 钉窗契约）。
- 免改面：`cpa-admission.py` `_NON_OPENAI_AGENT_MESSAGE_MODEL_PREFIXES`（`kimi-` 前缀 12-22 已在）。
- 派生面（`--sync` 5 文件）：`cpa-admission.json` workbuddy-oauth lane models、`codex-model-context-overrides.json`（slug `kimi-k3.2-flash-wb` 1M/auto-compact 320000）、`cpa-guardrail-apply.sh`/`cpa-guardrail-doctor.sh` 内嵌 expected lanes 表、`tests/cpa_catalog_expectations.py` ADMISSION_LANE_MODELS。
- 手改夹具（--sync 有意不覆盖）：`cpa_catalog_expectations.py` WORKBUDDY_PLUGIN_MODELS/ADMISSION_MODELS、`test_cpa_workbuddy_realm_pins.py`（wb pin 列表、12-22 开名测试 kimi wb 墓碑断言翻转+新别名断言、fork bridge 集合）、`test_cpa_catalog_check.py` 两列表、`test_cpa_admission.py` agent-message 归一化 parametrize += `kimi-k3.2-flash-wb`、`test_cpa_guardrails_script.py` freeze 别名表（**顺序敏感**：manifest wb 别名列表按夹具位序插入 kimi，先追加末位会红）、`test_cpa_policy_runtime.py` delegated 列表、`test_cpa_workbuddy_keepalive.py` aliyun CN payload 期望。
- 文档：README 车道表 wb 行、`cpa-gateway.md` WorkBuddy AUP 行目录叙事（CN 目录三名→四名）。
- 门禁：precheck 首轮抓出 3 处漏改夹具（freeze/delegation_slot/aliyun payload）→ 修复后三夹具预检绿；full gates `-RunParallel`：`CATALOG_CHECK=PASS` + 静态腿全绿 + **2246 passed / 32 skipped / 990 subtests**（log `outputs/gates-kimi-wb-20261224.log`）。

## 同批携带提交（并行会话 WIP，经用户裁决后由本事务代提交）

`scripts/remote/cpa_workbuddy_keepalive.py`（keepalive v8 管理面迁移 WIP）在 aliyun `-Apply` 的无条件投影面上，工作树不干净则投影未提交改动。用户裁决「先单独提交再 Apply」：

- `f133f143` feat(cpa): move workbuddy keepalive refresh to the v8 scoped plugin route（该文件属会话「CLIProxyAPI 多账号风控防范与缓存优化」的工作成果，本事务按原样提交以保投影可追溯；aliyun apply `PROJECTION_HASH_VERIFIED sha=0b71139e…` 与 HEAD 一致）。
- `f98627b4` docs(cpa): record the 12-24 glm delegated-echo name variant pair review。
- **遗留观察点**：该 doc 声称 glm 两对已登记进 doctor `KNOWN_NAME_VARIANT_PATTERN`，但仓内 pattern（`cpa-guardrail-doctor.sh:3645`）仍只有 gemini 族——登记落地属风控会话自己的收口面，本事务未代做。

## 远端事务（两写零回滚）

1. **bwg 护栏投影**（16:01Z）：`GUARDRAILS_APPLIED`、`READY_STATUS=200`，备份 `/root/cpa-guardrails-backup-20261224T160151.963706989Z`；投影面漂移恰为本事务三件（policy.py/routes/admission.json）。apply 前观察：`MODEL_IDS_UNKNOWN=none`。
2. **aliyun 护栏投影**（16:09Z）：前置 journal 近 5 分钟零请求核验通过（`grep -c` = 0）；`ALIYUN_GUARDRAILS_APPLIED`，备份 `/root/cpa-aliyun-guardrails-backup-20261224T160956.742395945Z`；容器重建；keepalive 投影哈希验签 = HEAD。
3. 顺序说明：checklist 常规是本机 Apply→另一台 Observe→漂移才 Apply；本事务因 aliyun 腿被 WIP 阻塞先走 bwg（bwg 脏树守卫覆盖投影源、WIP 不在其清单），用户裁决后 aliyun 补齐——两台均实际 Apply，符合「事务必须在两台上都收口」。

## 双机 doctor 终验

- **bwg**：`admission-health=OK`、投影 drift 全 MATCH、`MODEL_ALIAS_CONFIG=OK`（含 `workbuddy-provider:kimi-k3.2-flash→kimi-k3.2-flash-wb`）、`MODEL_IDS` 含 `kimi-k3.2-flash-wb`、`MODEL_IDS_UNKNOWN=none`、`MODEL_CONTEXT_MISSING=none`。
- **aliyun**：drift 5/5 MATCH（含 keepalive）、`config_hardening=OK`、`oauth_settings_drift=none`。
- **`DOCTOR_CONTRACT_OBSERVE_FAILED` 双机仍报**——驱动项全部为既有基线，非本事务引入（apply 前同判）：
  - bwg：`lane-hold=HELD antigravity-oauth:account_restricted` + claude-oauth 墓碑惰性 + `catalog_oauth_missing` chatgpt 五名（12-12 删号史后的目录缺席态）；
  - aliyun：`undeclared=['hy4.1-flash','hy4.1-flash-paid']`（wb 上游新名，12-24 v8.1.37 换芯挂账，待用户目录裁决）。

## 验收（单发零重试，`cpa_single_shot_probe.py` 经 admission 全链）

| 名 | 入口 | 结果 |
|---|---|---|
| `deepseek-v4.1-flash-wb` | aliyun loopback | 200 finish=stop（634ms）——apply 重启后 wb 道本体健康 ✓ |
| `deepseek-v4.1-flash-wb` | bwg loopback（跨洋委派） | 200 finish=stop（738ms）✓ |
| `kimi-k3.2-flash-wb` | aliyun loopback | **400 fail-closed（声明未发布）** |
| `kimi-k3.2-flash-wb` | bwg loopback（委派传播） | 400 fail-closed ✓ 拒绝面干净 |
| `minimax-m3.1-flash-wb` | aliyun loopback | 400（12-22 既有挂账未变） |

## 挂账

- **`kimi-k3.2-flash-wb` 声明未发布**：配置面完备（pin+别名+settings 1M+developer override+委派槽+admission lane+context override），唯 wb 上游动态目录当前不含 `kimi-k3.2-flash`（traework 上游在役的 `kimi-k3.2-flash-trae` 不受影响，实测仍列）。与 12-22 `minimax-m3.1-flash-wb` 同款：上游目录回归即自动 200，无需再投影；Observe `missing` 只报告不拦。如需改挂 trae-only 或摘回，属新的用户裁决。
  - **归属核验（CI 绿后追加，v8 管理面单发只读）**：`GET /v8/management/credentials/models?name=<凭据文件名>`（注意 v0 的 `auth-files/models` 在 v8 为 404，且 `name` 吃完整文件名 `workbuddy-*.json` 非显示 id）逐凭据查三个 wb 账号：上游模型面**均为同 4 名** `deepseek-v4.1-flash-wb` / `glm-5.3-flash-wb` / `hy4.1-flash` / `hy4.1-flash-paid`——kimi 任何拼写缺席、minimax-m3.1 同缺席。挂账定性由 doctor `missing` 推断升级为上游目录当面核验。
- `hy4.1-flash`/`hy4.1-flash-paid` 上游新名未声明（12-24 换芯挂账；同日并行会话已按用户裁决推进墓碑，见其台账与 [[cpa-hy41-retire-keepalive-v8-20261224]]，本事务未动）。

## 回滚

- `git revert 076456a3` → 两台 `-Apply` 反向重投影；墓碑恢复=回滚后 wb 侧 exclusions 自动随投影回归。
- bwg 备份 `/root/cpa-guardrails-backup-20261224T160151.963706989Z`；aliyun 备份 `/root/cpa-aliyun-guardrails-backup-20261224T160956.742395945Z`。
- 代提交的两笔（`f133f143`/`f98627b4`）属风控会话工作面，回滚裁决归该会话/用户，不随本事务 revert。
