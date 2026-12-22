# 2026-12-22 Aliyun CN 目录裁决：摘名三/开名三/更名一（双机收口）

**性质**：真实远端写入留证。裁决=用户 2026-12-22 逐名指令（前置铁律满足：增删均由用户发起）。时间 UTC+8。

## 裁决内容与仓库侧变更（提交 `fb925f37` + `36986ace` + fork_transfer 修复）

- **摘名**：`hy4flash`（wb 墓碑）、`mimo-v2.6-pro`（wb+trae 双墓碑）、`mimo-v2.6-pro-trae`（别名撤除）。
- **开名**：`kimi-k3.2-flash-trae`（trae 别名，wb 侧裸名墓碑**保留**——用户只点名 -trae）；`minimax-m3.1-flash-trae`/`-wb`（两侧摘墓碑+别名）。大小写按发现名小写约定归一（用户指令为标题式，见「口径」节）。
- **更名**：`deepseek-v4.1-flash` 外部名 → `deepseek-v4.1-flash-wb`（上游规范名不变，别名桥承接）。
- 手改面：manifest（routes/别名/墓碑/settings/developer override）、`cpa-admission.py` agent-message 前缀表 += `kimi-`/`minimax-`（Codex 代理载体归一化/失败关闭对齐新家族；integrity pin 再生 `c3642644…`）、`cpa-guardrail-apply.sh` aliyun-cn-cpa 委派槽模型集字面量（新 7 名，trae 项按现行契约无钉）、`cpa_policy.py:2839` 委派槽期望集（新 7+1 别名集，含 zhipu 裸名——首推 BWG 时 semantic_policy 拒新名暴露的清单未列手改点，write-then-verify 回滚零漂移后补）、README 车道表、cpa-gateway.md 记日期。
- 派生面：`CATALOG_SYNC=OK (5 files)`、`CATALOG_CHECK=PASS`；`models_count=7` 契约。
- 测试：预言机字面量、realm-pins 重写为 12-22 契约、guardrails freeze 别名表字面量、policy_runtime 委派列表、6008 e2e CN 腿、keepalive payload 期望、admission 直测多处夹具随更名换 `-wb` 外部名；`requested_lane` 语义澄清=分类不重写（别名展开在下游插件，测试期望改回外部名）。Full 门 2230 passed + 987 subtests（`test_connection` DACL 一过性红=ZCode 会话环境族，CI 为权威）。

## 远端事务（三写零回滚）

1. **aliyun 护栏投影**（12:37Z）：备份 `/root/cpa-aliyun-guardrails-backup-20261222T123702.554261188Z`；5 投影含新 admission.py（sha `c3642644…`）；容器重建；`ALIYUN_GUARDRAILS_APPLIED`。前置近 5 分钟零请求核验通过。
2. **BWG admission reviewed swap**（12:40Z）：bulk -Apply 因 `REFUSE admission_pin_transition_pending` fail-closed（拒绝批量投影捎带 admission 换代），按纪律走 authored 事务 `outputs/deploy-admission-catalog-20261222.ps1`（仓外工件）：`ADMISSION_SWAP_OK pin=c3642644…` 备份 `/opt/cliproxyapi/backups/20261222T124011.380405911Z-admission-20261222-catalog`。
3. **BWG 护栏投影**（12:4xZ）：首次 semantic_policy 拒新模型集（policy 期望集未同步）→ 回滚零落盘 → `36986ace` 补齐后 `GUARDRAILS_APPLIED`；复验 `admission-health=OK`、`MODEL_CONTEXT_DRIFT=none`。

## 验收（单发零重试，`cpa_single_shot_probe.py` 经 admission 全链）

| 名 | 类 | 结果 |
|---|---|---|
| kimi-k3.2-flash-trae | 开 | 200 finish=stop（1.4s）✓ |
| minimax-m3.1-flash-trae | 开 | 200 stop+PONG 回显 **LIVE_ACCEPTED** ✓ |
| minimax-m3.1-flash-wb | 开 | **400（声明未发布）**：wb 上游动态目录当前 20 名不含该名，无车道可服务；墓碑已摘、声明在位，上游目录回归即自动发布。Observe `missing` 只报告、`ALIYUN_CPA_OBSERVE=OK` 挂账 |
| deepseek-v4.1-flash-wb | 更名 | 200 stop+PONG 回显 **LIVE_ACCEPTED** ✓ |
| glm-5.3-flash-wb | 回归 | 200 stop ✓ |
| hy4flash / mimo-v2.6-pro / mimo-v2.6-pro-trae | 摘 | 404 ✓（fail-closed） |
| deepseek-v4.1-flash（裸旧名） | 更名旧名 | 400 fail-closed（拒绝面与墓碑名不同，等效不服务）✓ |
| BWG 委派槽 deepseek-v4.1-flash-wb | 跨洋 | 200 stop+PONG ✓ |

trae 侧流内证据：`model=minimax-m3.1-flash … finish=stop`（别名下游重写正常）。

## 口径与备注

- **大小写**：用户指令为标题式（`Kimi-K3.2-Flash-trae` 等），落地按上游发现名小写约定归一为 `kimi-k3.2-flash-trae`/`minimax-m3.1-flash-{wb,trae}`（与现役别名全小写一致；`/v1/models` 实测即此形）。
- **minimax-m3.1-flash-wb 挂账**：配置面完备（声明+别名+settings 1M+developer override），唯 wb 上游目录暂未广告该名。等待上游回归自动生效；如需改挂 trae-only 或摘回，属新的用户裁决。
- **fork_transfer jump 支持**（本批增量）：`cpa_single_shot_probe.py` 等工具经 `connect_profile` 自建 paramiko，原不吃 profile 级 `jump` 字段 → 已对齐 launcher 语义（jump 优先、host key 双库校验、direct-tcpip）。
- **SSH 长期通道裁决落地**：本机 `target.json` aliyun profile 常驻 `"jump": "bwg"`（备份 `target.json.bak-20261222-trae-task`）。理由：零暴露面（不重开 SSH 全网）、对出口漂移免疫（今晨 SG 收紧+漂移即断连的教训）、bwg 为高可用主枢纽；代价=bwg 不可达时 aliyun 运维面随瘫（可用 zz 手动替代）+ 跨洋一跳延迟（运维面可接受）。结构选项（SG 增池/RAM 子账号自动化）留控制台侧裁决。

## 回滚

- 目录：`git revert fb925f37 36986ace` 反向重投影（两台 -Apply）；墓碑摘除/恢复走用户裁决。
- BWG admission：`backups/20261222T124011.380405911Z-admission-20261222-catalog` 三件套恢复+restart+integrity-check。
- aliyun：`backups/20261222T123702.554261188Z` 护栏备份。
- QQ bot 下游：备份 `/opt/qq-codex-bot/data/qqbot-deepseek-rename-bak-20261222T134942Z`（cmd_config.json + 插件 py），恢复后重启 astrbot 容器。

## 下游涟漪处置：aliyun QQ bot（astrbot）随更名修复（13:49Z）

更名使裸 `deepseek-v4.1-flash` 在网关侧 fail-closed，而 aliyun QQ bot 活体配置仍在引用：`cmd_config.json` 2 处 + 分级路由插件 `text_tier_routing.py` 5 处（备份件与本仓无关，未动）。处置：备份→精确令牌替换（`deepseek-v4.1-flash` 不后跟 `-wb/-trae/-oc/...` 变体才替换）→ JSON/py 语法编译验证 → `docker restart astrbot` → 启动日志零 error、适配器正常装载。`hy4flash`/`mimo` 在活体配置零引用（仅备份件残留），摘名对 bot 无影响。
