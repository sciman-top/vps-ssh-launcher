# 2026-12-25 aliyun hy4.1 摘名 + keepalive v8 迁移 + 变体对登记 回执

**性质**：真实远端写入的脱敏留证。时间均为 UTC。用户指令（任务原文）：
"hy4.1-flash/hy4.1-flash-paid摘名。其它问题，你推荐/建议怎样做？授权按你的
推荐/建议自动执行修复和优化，直至完成所有任务。"——构成摘名（用户裁决）
与 keepalive 迁移、变体对登记（推荐项获批）的执行授权。

## 一、摘名事务（hy4.1-flash / hy4.1-flash-paid）

- **归属预判（清单第 2 步，先证后投）**：经 aliyun 管理 API 按凭据查模型面
  （`GET /v0/management/auth-files/models?name=<凭据文件>`——该路由 v8 面为
  `/v8/management/credentials/models`，v0 形状仍可用），三个 workbuddy CN
  凭据的模型面全部含 `hy4.1-flash`/`hy4.1-flash-paid` 且
  `owned_by=workbuddy-provider`；trae 凭据模型面（4 个 `-trae` 名）零
  hy4.1。→ 墓碑只落 `plugin_exclusions.workbuddy-provider`，traework 免
  投（避免 12-16 doubao 式二轮 Apply）。
- **manifest**：两墓碑追加（entries appended, never removed 纪律），
  `plugin_exclusions_note` 与 workbuddy provider note 各追加 2026-12-25
  裁决句；`minimax-m3.1-flash-wb` missing 保持 report-only（WB 上游撤供，
  pin 留任）。
- **派生**：`cpa_catalog_check.py --sync` 零派生漂移
  （`CATALOG_CHECK=PASS`，差异=纯手改三文件）。
- **门禁**：夹具预检 636 passed；full gates 第一轮挂 `lint:format`
  （新测试用例未过 ruff format），格式修复后 receipt **PASS**
  （`outputs/gates/receipts/test.json` 2026-12-24T16:19:08Z，2278 tests）。
- **提交**：`6954e057`（摘名+glm 变体对登记）。
- **aliyun -Apply**（apply 前 journal 近 5 分钟零请求）：
  `ALIYUN_GUARDRAILS_APPLIED`，备份
  `/root/cpa-aliyun-guardrails-backup-20261224T162000.461584587Z`。
- **终验**：`ALIYUN_CPA_OBSERVE=OK`——`/v1/models` 9→7 名
  （`hy4.1-*` 消失）、`undeclared=[]`、会话 3+3 全活、零 ban 信号、
  `credential_placement foreign=none`；
  `missing=['kimi-k3.2-flash-wb','minimax-m3.1-flash-wb']` 均为上游侧
  report-only（kimi 是并行会话 076456a3 刚开的 pin，凭据面暂未供名）。

## 二、WorkBuddy keepalive v0→v8 迁移（推荐项获批）

- **动机**：上游公告 `/v0/management` 将退役（v8.1.37 源码无日期门，v0 组
  仍全量注册；仓内 v0 依赖收敛到 keepalive 单点后本次清零）。
- **迁移形态**（`scripts/remote/cpa_workbuddy_keepalive.py`，工作树改动被
  并行会话一并收进其提交 `f133f143`+`076456a3`）：
  `GET /v8/management/plugins` 取 `runtime_generation`（fail-closed：缺
  plugin 条目/`effective_enabled=false`/generation 缺失或 ≤0 → 整轮
  `WORKBUDDY_KEEPALIVE_ERROR stage=plugin_generation` rc=1，不回退 v0）→
  `POST /v8/management/plugin-routes/workbuddy-provider/plugins/workbuddy-provider/keepalive`
  带 `X-CPA-Plugin-Generation`（+`X-CPA-Plugin-SHA256`）头；逐 run 取代际
  （容器重建会换代，实测两次探针间 generation 已变）。
- **本代关键发现（活体验证抓出）**：scoped 分发的路由键 =
  `managementBasePath + subpath`（`internal/pluginhost/management.go`），
  而 WB 插件注册的是**全 v0 路径**——naive 单段路径
  `/v8/management/plugin-routes/<id>/keepalive` 404
  `plugin_route_not_found`；正确形状需**重复插件自身段**
  `/v8/management/plugin-routes/<id>/plugins/<id>/keepalive`。修复提交
  `4a3ad726`（gates receipt PASS 16:25:13Z）。
- **活体验证**（cron 同款密钥 `/etc/cliproxyapi-cn-mgmt.key`，单发无重试）：
  `GENERATION_OK gen=458255500409 sha=present` →
  `KEEPALIVE_POST code=200 row_status=refreshed` →
  **`V8_KEEPALIVE_VALIDATE=PASS`**（真实刷新一枚 workbuddy 凭据）。
- **测试**：5 个 fake 适配 `headers` 形参 + v8 双端点；新增
  generation 缺失/插件 404 两条 fail-closed 用例；POST 头钉定断言。
  单文件 26/26 绿。
- **部署**：aliyun `-Apply` 两次（摘名轮 + 路径修复轮，备份
  `…T162000…` / `…T162558.670043415Z`）；cron 节奏（每日 3 次
  `20 2,10,18 * * * --apply`）不变，首次真实运行即日常验证面。

## 三、bwg doctor 变体对登记（推荐项获批）

- **glm 两对**（`glm-5.3-flash <== glm-5.3-flash-trae/-wb`，审查依据：
  bwg CN 委派车道上游按基础名回显，7d 156 发、时延/吞吐同 wb 基线、
  单凭据）与 **deepseek 一对**（`deepseek-v4.1-flash <==
  deepseek-v4.1-flash-wb`，同机制——12-22 外部改名后的回显，换芯后首例
  1 发即按机制登记）追加进 `KNOWN_NAME_VARIANT_PATTERN`
  （提交 `6954e057`、`6382ba18`；gates receipts PASS 16:19/16:31Z）。
- 判决语义保持：已登记对仍输出 `WARN_SUBSTITUTION_REVIEWED_PAIR`
  （review-worthy 不消音）；`unknown_pairs` 归零，真降智信号面恢复干净。
- **bwg -Apply ×2**（glm 轮备份
  `/root/cpa-guardrails-backup-20261224T162700.238362954Z`、deepseek 轮
  `…T163219.454453911Z`，均 `READY_STATUS=200`）。终验：
  `runtime_binary_hash=MATCH`、projection-drift 全 MATCH、
  `known=1 unknown=0`（deepseek 对按新表归类）、
  `credential_ban_signals_7d=0`；`DOCTOR_CONTRACT_OBSERVE_FAILED` 仍为
  已知稳态（antigravity `account_restricted` 持久锁），与本事务无关。

## 四、同树并行与仓库收口

- 并行会话同窗完成 kimi-k3.2-flash-wb 开名（`076456a3`，其 -Apply 已先
  行投影）并把本会话未提交的 keepalive 改动分拆收编进 `f133f143`
  （脚本）与 `076456a3`（测试）；本会话按路径 `git add` 收自己的文件，
  未覆盖对方改动。
- 本会话推送：`6954e057`（摘名+glm 登记）、`4a3ad726`（scoped 路径修复）、
  `6382ba18`（deepseek 登记）；origin/main 同步，CI 随 push 触发。
- 挂账：kimi-k3.2-flash-wb 与 minimax-m3.1-flash-wb 两个 missing 为
  WB 上游目录状态（report-only，非本事务引入）；v0 管理面退役若未来
  在 tag 中落地，本仓 v0 依赖已清零（keepalive 是最后一处，已迁）。
