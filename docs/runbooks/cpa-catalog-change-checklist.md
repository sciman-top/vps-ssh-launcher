# CPA 裸名/别名目录变更 Checklist

适用范围：bwg CPA 网关裸名/别名目录的增补、改名、退役
（真源 `scripts/remote/cpa_provider_routes.json`）。本清单把一次目录变更
收敛为照单执行，以本文件为起点，不再考古历史 diff。共享投影会落到 bwg 与
Aliyun 两台主机，事务必须在两台上都收口（见执行顺序第 7 步）。

## 前置铁律（2026-11-14 用户指令）

- **退役/改名只能由用户主动提出**：上游 400 `model_not_found`、503、lane
  冷却等死名信号本身**不构成**退役授权；agent 上限是只读定性（直探上游/
  回环单发）+ 报告证据 + 等用户裁决，不得自动摘名或加墓碑。恢复/增补
  同样由用户发起。

## 先跑本地校验与一键派生同步（零成本）

```
./.venv/Scripts/python.exe scripts/cpa_catalog_check.py --sync --print-derived
```

改完真源 `scripts/remote/cpa_provider_routes.json` 后直接运行 `--sync`：它会自动同步
`cpa-admission.json` 的 lane 名单、`config/codex-model-context-overrides.json`、
`cpa-guardrail-apply.sh` / `cpa-guardrail-doctor.sh` 的内嵌 `expected` 表以及
`tests/cpa_catalog_expectations.py`，随后执行完整校验。`CATALOG_CHECK=PASS` 后只需检查
是否有额外手改点（如新增 provider 路由或自定义 test fixture）。

同一检查已接入 `scripts/run_gates.ps1` 的 `contract:catalog` 腿（毫秒级）。

## 分层事实：哪些手改、哪些派生
  - `oauth_routes[].models`（OAuth lane）或 `providers[].models`（通道槽位）；
  - 排除清单：新 OAuth 名进 `codex_api_key_exclusions`（API-key lane 永不
    抢注），新 API-key 名进 `oauth_exclusions`（OAuth lane 永不抢注）；
    **退役名不删除**，保留在对应排除清单作墓碑（防复用/抢注，readiness
    fail-closed 拦截旧名重现）。
- **派生层（零改动）**：`cpa-health.py`（探针矩阵、expected_models、目录
  门）、`cpa_policy.py`（`EXPECTED_*` 常量与语义校验）、远端 config 的
  `oauth-excluded-models` 与 codex-api-key `excluded-models`（apply 时从
  manifest 派生）、`cpa-acceptance.py` 的生成契约断言。

## 必须同步的手改点

| 文件 | 位置 | 说明 |
| --- | --- | --- |
| `cpa_provider_routes.json` | 路由条目 + 排除清单 | 真源；退役留墓碑 |
| `scripts/remote/cpa-admission.json` | `lanes[].models` | 仅共享账号 lane 名单变化时 |
| `scripts/cpa_bwg_guardrails.ps1` | 两处 `expected` lanes 字典 + `CODEX_OAUTH_ROUTES_READY` 文案 | 独立预言机，**有意保留字面量**，勿改为派生；`cpa_catalog_check.py` 已比对 `cpa-guardrail-apply.sh` / `cpa-guardrail-doctor.sh` 内嵌的 lanes 表与 manifest 是否一致 |
| `cpa_catalog_expectations.py` | `OAUTH_ROUTE_ALIASES` / `ADMISSION_LANE_MODELS` / `PROVIDER_MATRIX_TAIL` | 测试预言机唯一字面量 |
| `tests/test_cpa_guardrails_script.py` / `tests/test_cpa_admission.py` | 仅复核故意变化型夹具（如 `matrix_targets` 里被刻意排除的别名） | 其余断言从常量模块派生 |
| `docs/runbooks/cpa-oauth-luna-slot.md`、`cpa-gateway.md` | 目录描述段落 | 记变更日期 |

## 执行顺序（铁律）

1. 按上表完成仓库改动。
2. **秒级预检（2026-12-16 新增，full gates 之前）**：
   - **夹具预检**：`pytest -q tests/test_cpa_catalog_check.py
     tests/test_cpa_workbuddy_realm_pins.py tests/test_cpa_admission.py`。
     `--sync` 故意不覆盖三处**有意保留的字面量夹具**
     （`cpa_catalog_expectations.py` 的 `WORKBUDDY_PLUGIN_MODELS` /
     `WORKBUDDY_PLUGIN_ADMISSION_MODELS`、`test_cpa_workbuddy_realm_pins.py`、
     `test_cpa_catalog_check.py` 两处列表），12-16 开名事务首跑 full 抓出
     3 败后整轮重跑（~6 分钟）；先跑这三个文件把漏改挡在 full 之前。
   - **摘名/退役归属预判**：给未声明名投影排除墓碑**之前**，先用管理 API
     按凭据查模型面（`/v8/management/credentials` 同 handler 的
     `auth-files/models?name=…`），确认**发布者是谁**再投影。机制实证：
     WB 排除账本的在役墓碑全程压制自身目录——"排除投影后仍发布 ⇒ 发布者
     是另一插件"（12-16 `doubao-seed-2.2-turbo` 初投 workbuddy 无效，
     归属修正到 traework 才收口，多花一轮 Apply+容器重建 ~11 分钟）。
3. full gates：`pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/run_gates.ps1 -RunParallel -MaxWorkers 8`
   （目录/config 契约变更必走 full，不做 focused；并行腿缩短 ~2-3x 耗时，且内容哈希收据可复核）。
4. **commit**：`-Apply` 要求干净树（脏树直接 REFUSE）。顺序是
   **commit → apply → doctor**；apply 后再补提交会让 projection-drift 门
   锚不上 HEAD 必 FAIL。
5. `-Apply`：确认 `GUARDRAILS_APPLIED`、`READY_STATUS=200`、备份目录行。
   apply 自带 CPA 容器与 cpa-admission 服务重启。
6. doctor 终验（默认严格模式）：`DOCTOR_CONTRACT_OK`、drift 全 MATCH、
   `MODEL_IDS_UNKNOWN=none`、`catalog_oauth_missing=none`。
7. **另一台主机也要收口（2026-12-17 新增）**：共享投影（admission lane 名单、
   `cpa-admission.json`、`cpa_provider_routes.json`、apply/doctor 内嵌表）由同一份
   HEAD 投影到 bwg 与 Aliyun 两台。只对一台 `-Apply`，另一台会在下一次 doctor 时
   报 `admission-health=FAIL` / `client-model-catalog-contract=FAIL` 加 projection
   MISMATCH，而 healthz 本身是健康的——12-15 摘名、12-16 开名两次都只投影了
   Aliyun，BWG 带着旧表在役到下一次换芯前才被 Observe 发现（换芯预检不查投影
   漂移）。做法：对本机 `-Apply` 之后，对**另一台**跑 `-Observe`
   （`cpa_bwg_guardrails.ps1 -Observe` / `cpa_aliyun_guardrails.ps1 -Observe`，两台
   串行，不并行）；只有报出漂移才对它 `-Apply`。Aliyun 的 `-Apply` 会
   `--force-recreate` 容器，零漂移时不要跑；Aliyun 没有排空锁，`-Apply` 前先看
   journal 近 5 分钟零请求。
8. 定向单发实测：远端 loopback `127.0.0.1:8318`（经 admission 全链），
   用 `scripts/cpa_single_shot_probe.py`（key 在主机上从 `config.yaml`
   读取、不回显、不落本地；默认**一发不重试**，408/429/5xx 不 follow-up；
   期望状态用 `--expect-status`，回显断言用 `--expect-body`——给了
   `--expect-body` 又省略 `--prompt` 时，探针自动要求模型精确回显，reasoning
   模型不会照抄裸 "OK"；验证多个模型时用 `--models m1,m2,m3 --interval 1`
   复用单次 SSH/jump 会话串行一发验收，避免多次跨洋握手）；
   `finish=stop` 且回显模型名正确才算 LIVE_ACCEPTED。
9. push（`main == origin`）；真实远端写入按需在 `docs/change-evidence/`
   留脱敏记录。

## 已知坑

- apply 前的 doctor 基线里 `admission-health=FAIL` /
  `client-model-catalog-contract=FAIL` 可能只是"工作区已改、远端未投影"的
  预期差异；上游目录先出现新名时 `MODEL_IDS_UNKNOWN` fail-closed 拦截属按
  设计。先对照最近收尾证据再判断，不要带病 -Apply。
- doctor 的 `catalog_oauth_missing` 按排序输出，不是 manifest 序。
- **Aliyun（CN CPA）目录绊线（2026-12-12）**：`scripts/cpa_aliyun_guardrails.ps1 -Observe`
  的 `==config-hardening==` 段按同一契约比对 `/v1/models` 与 manifest 为本机声明的
  名字。`catalog_contract undeclared=[...]` 非空 → `config_hardening=DRIFT:catalog_undeclared:<名字>`、
  `ALIYUN_CPA_OBSERVE=DRIFT`、退出码 1；`missing`（已声明但未发布）只报告。同段另有两行
  **只报告不拦**：`plugin_contract undeclared_enabled=[...]`（已 `enabled: true` 但
  `plugin_routes` 未声明的插件）与 `oauth_settings_drift=`（manifest 已清空而主机仍留
  `oauth.settings.codex/antigravity`，下次 `-Apply` 按 manifest 投影清掉）。
  背景：2026-12-12 当日早些时候 admission 对没有车道归属的模型是无帽直通
  （`cpa-admission.py` 的 `requested_lane` 返回 `None`），插件动态目录冒出的
  新名字在开名事务完成前不受该 lane 的 RPM/并发/冷却/持久锁约束。同日已改为
  运行期拒绝未声明模型（见 [cpa-gateway.md](cpa-gateway.md)「未声明模型本地
  拒绝」）；这条绊线仍是更早的一道发现面——`-Observe` 在你登录凭据时就报出
  未声明的名字，不必等第一个请求撞上 404。新 provider 接入前先在 manifest
  声明 `plugin_routes`（含 `admission_lane`）并补 lane，再登录凭据。
- OAuth 别名在 health 目录门里天生 optional：上游撤名 = `not_listed`
  优雅降级不红；上游新增未声明名 = fail-closed。
- doctor 探针目录契约（`test_cpa_doctor_luna_state_*`）直接消费 guardrails
  内嵌 Python 块，改 `CODEX_OAUTH_ROUTES_READY` 附近逻辑后必须跑
  `tests/test_cpa_guardrails_script.py` 全量而非单测。
- `tests/test_cpa_guardrails_script.py` 中 policy 负例排除清单与夹具目录
  文本同形，编辑锚点须带三行上下文。
- **受管 codex 组加模需先文件级扩 `requests.payload`**：apply 只校验该段
  不生成（缺段/顺序错即 semantic_policy FAIL 回滚）。条目必须按 policy
  派生的 **sorted 模型名序**排列（`==` 比较列表序敏感，`[muse, haiku]`
  会被 `[haiku, muse]` 期望拒绝）；扩段写入磁盘即可，随后的 -Apply 事务
  备份含该改动并自带容器重启，无需手动 docker restart。claude 族同受该
  钉死段约束，且在 `EXPECTED_PAYLOAD_TOOL_RULES` 里共有 **三处** claude
  追加，顺序均敏感：`override` 列表追加一条带 `exist` 门 `thinking.type`
  的 binding-controls 注入（`drop_block` +
  `betas=["thinking-binding-controls-2026-08-01"]`）；`filter` 列表先追加
  `safeguards` / `context_management` /
  `messages.#(output_config)#.output_config` 三个删除参数，再追加一条条件
  条目（match `messages.@reverse.0.role=="assistant"` → 删 `messages.-1`）。
  三处都要逐字段对齐，只补删除参数会 semantic_policy FAIL。
- **失败 apply 不落盘**：write-then-verify 下投影先在暂存字节上校验，
  semantic_policy 失败时磁盘保持原状；此时日志 `ROLLBACK_FAILED` 且无
  `BACKUP_DIR` 行属"无可恢复"的 trap 噪音，不是状态损坏——以远端
  manifest 哈希 + payload 段实测为准。
- 2026-10-16 实测：zen go 端点 Claude 族只走原生 Anthropic Messages
  （`POST /zen/go/v1/messages`，鉴权必须 `x-api-key` 头；`Bearer` 形
  401 `Go requires a credential` 是头形差异非凭据门控——初判曾误读）；
  chat/responses 面 400 `ModelProtocolUnsupported`。python 直探上游（自带
  `Python-urllib/…` 指纹）被 Cloudflare 1010 拦，curl 可达；go 路径
  `GET /models` 用 curl 可读（200）。受管 claude 路由据此钉 UA（见下条
  （4）），故本仓 python 探针不必伪造 UA 也能全链验收。
- **claude 族加模（2026-10-16 落地为 `claude_api_key_routes`）三处硬约束**：
  （1）base-url 停在 `/v1` 之前（`ClaudeExecutor` 自拼
  `{base}/v1/messages?beta=true`，zen 取 `https://opencode.ai/zen/go`）；
  （2）CPA 只对 `api.anthropic.com` 发 `x-api-key`，自定义网关一律发
  `Authorization: Bearer`，所以路由 headers 必须用占位符
  `<slot-api-key>` 声明凭据头，由 -Apply 展开成该 slot 的 `API_KEY_<n>`；
  组头与组密钥不一致、缺该头，或占位符出现在非 claude 族，
  `cpa_policy.py` 直接 FAIL（**只有** claude 族允许该占位符）；
  （3）`count_tokens` 无需适配：非 Anthropic base 一律本地估算
  （`shouldUseClaudeUpstreamTokenCount` 门），上游 404 不可达；
  （4）路由 headers 需钉 `user-agent`（值 `cpa-bwg-gateway/1.0`）：
  api-key 的 Claude 执行路径逐字转发调用方 UA，python 等 bot 形指纹会被
  上游 Cloudflare 1010 拒（403），且失败被 CPA 记为该凭据冷却，连带
  拖垮其他调用方（503 `auth_unavailable`）；codex 执行器对同类上游
  自带"不转发下游 UA"处理（源码注释直指 CF 1010），claude api-key 路径
  尚无，故由清单补齐。
  旁证：`cpa-health.py` 的 claude 探针走 `/v1/messages` 并要求
  `stop_reason=end_turn`；`cpa-acceptance.py` 本地夹具用顶栏
  `claude-api-key` 旧拼写（v8 加载时迁移到 `api-keys.claude`），并在
  收不到夹具密钥头时按 zen 口径回 401，防"投影丢了凭据头"只在真上游暴露。
- **裸名墓碑解除（exclusion→pin）必须配宿主侧 stale 行删除手术
  （2026-12-25 实证）**：排除投影是 append-only，repo 侧摘名**不会**删除
  宿主 `oauth.excluded-models` 旧行——宿主继续压制该名，doctor/registry
  呈 `missing`（只报告），极易误判为"上游未发布"（12-22 minimax-wb 挂账
  误判 3 天、12-24 kimi-wb 同踩，用户桌面目录证据才翻转）。判别手筋：
  容器日志 `[workbuddy] models: dynamic discovery ok: N models` 对照
  凭据模型面（v8=`GET /v8/management/credentials/models?name=<完整凭据
  文件名>.json`；v0 的 `auth-files/models` 在 v8 为 404）——discovery
  有名而 registry 无名=宿主排除行压制，不是上游缺席。手术=备份→原
  inode 删行（结构断言：恰 -N 行、兄弟块不动、写盘前全检）→ journal
  近 5 分钟零请求→重启容器。12-04/05、11-28 的 "reviewed config
  surgery" 即此操作。
- 时序参考：2026-09-30 gpt-6.1-sol 增补从改动到 LIVE_ACCEPTED 约 1 小时，
  其中编辑约 15 分钟，其余是门禁与四轮远端验收往返。
