# Codex desktop 网关车道按机 attach Runbook

适用：新机部署、重装、或目录链漂移后，把本机 ChatGPT desktop（Cockpit 托管）
收敛到项目标准形态。机制背景与目录变更流程见
[codex-model-catalog-change.md](codex-model-catalog-change.md)；钉值真源是
`config/codex-model-context-overrides.json`。参考机 2026-10-28 实测收敛。

## 标准形态（目标态）

- **车道**：fq.sciman.top 公网网关 API-key attach（desktop 经 CPA，OAuth 账号
  单一消费方；desktop 直接 OAuth 登录同一账号=第二消费者 P0，仅分时段临时用）。
- **config.toml 钉值**（顶层）：`model_context_window = 1000000`、
  `model_auto_compact_token_limit = 900000`、`request_max_retries = 0`，
  现役 `codex_local_access` 的 `stream_max_retries = 0`（2026-12-08 用户选择
  容量失败及时返回，避免每次重连等待数分钟）；同网关对照
  `fq_sciman_top` 保持 `0`。请求级重试必须为 0（Codex 5xx 不读
  `Retry-After`）；流重试也会按容量错误的期限等待，并非只吸收传输截断，不能在两个 provider
  同时开启，进程级故障时最多一个进入重连预算。2026-11-01 隔离 A/B 用
  Codex CLI 0.166.0-alpha.5.1 确认：同一中途截断，`0` 只发 1 次并直接失败，
  `2` 自动 Reconnecting 一次并完成。`0` 的代价是普通断流也需手动重发，
  不改变上游容量或模型冷却。改值由后续会话加载，不为此重启；旧会话须另核对。
- **实验开关**：cockpit「当前 Codex 配置」勾选 experimental_mode = true（写
  `[features.context_management]`，完全重启 desktop 生效）；「上下文管理」
  实例缺省 1M/900K；「模型管理」开启。
- **实例清单**（模型管理列表，值=manifest；CPA 暂不提供的模型保留行，
  回归后自动跟随）：gpt-6.1-sol 500K/450K；glm-5.3、glm-5.3-flash、
  deepseek-v4.1-flash、gemini-3.8-flash-high 1M/900K（按需）；
  gpt-6-astra、gpt-6-luna、gpt-6.1-terra、gpt-5.6-terra 272K/244,800（gpt-5.6-luna 已于
  2026-11-20 退役；gpt-6.1-terra 2026-11-26 退役后于 2026-12-07 重新开放）。
  gemini-4-*（argon/hydrogen/neon）已于 2026-11-24 随第四例 TOS 退役，
  实例行可删；gemini-3.8-flash-high 同日先行退役后经用户指令复名保留
  （车道唯一 flash 档，上游无裸名 gemini-3.8-flash）。默认模型按操作者偏好（参考机为 gpt-6-luna）。
- **指针**：`model_catalog_json = "cockpit-model-catalog.json"`（托管名，
  1.3.74/1.3.75 同名）。`cockpit-native-speed-models.json` 不是它的改名：
  那是「原生极速」车道的产物，与托管目录互斥（见坑位 7）。

## 坑位（2026-10-28 参考机实证，cockpit 1.3.74）

1. **网关 attach 翻指针**：`[Codex Switch]` 到 `codex_apikey_*` 会把
   `model_catalog_json` 钉回退役静态快照 `fq-model-context-catalog.json`
   （sync 脚本已死，该文件永不再更新=目录冻结）。每次 attach 后必查指针；
   翻回则改回托管名并再切道一次。普通 launch 的 sanitize 不改写指针。
2. **重建数据源=cockpit 供应商快照**：attach 前先在供应商管理器对该网关
   "从上游获取+保存"刷新 `modelCatalog`，否则已退役模型（如 beam-free）
   会借尸还魂。
3. **实例清单外的模型按官方内置模板套值**（如 gpt-5.6-terra max=872000 →
   verify MISMATCH）：需钉值的模型必须都在实例清单里。
4. **meta 版本戳**：`cockpit-model-catalog.meta.json` 与文件 hash 不一致会
   触发启动期无窗口重建；勿手改 meta，切道重建即一致。
5. cockpit 运行中勿手改 `codex_model_providers.json`；`account_store.sqlite`
   凭据列是加密信封勿碰；`-Apply` 直修已退役（git 16e547f 可找回），实例 UI
   是唯一编辑器。
6. 旧会话跨车道续发报 rustponsesapi / invalid_id（rs_A:rs_B）= Codex Desktop
   缺陷（openai/codex #57633、#52052），新会话即解，勿按配置故障排查。
7. **原生极速与托管目录互斥**（2026-10-28 第二机源码级实证，cockpit 1.3.75）：
   「启动速度」选 ultrafast 后，实例启动把 CLI bundled 目录原样导出为
   `cockpit-native-speed-models.json` 并接管指针（只补 ultrafast 速度层，
   不含任何钉值）；api-key 车道的托管目录同步在指针非托管名时直接短路，
   托管文件同时被清理——钉值结构性失效（实例清单文件仍在但不生效）。
   bundled 值可能与网关 clamp 冲突（gpt-6.1-terra bundled=500K vs 网关
   272K），默认模型长会话有过早填满风险。恢复托管+钉值：cockpit 速度选回
   标准 → 经 cockpit 完全重启 desktop（指针被清，网关激活时按供应商快照+
   账户窗口表重建托管目录）。verify 在该车道报
   `LANE_CATALOG=native-speed-bundled` + `CONTEXT_VERIFY=NOT_APPLICABLE`，
   属车道语义非漂移。

## 验收（只读）

```powershell
pwsh -NoProfile -File scripts/verify-codex-model-context.ps1
```

- 期望 `LANE_CATALOG=cockpit-managed` + `CONTEXT_VERIFY=PASS`；CPA 目录波动
  期间 gpt-6.1-sol 可 `CONTEXT_SKIPPED`（#5639/#5770，自愈）。gpt-reserve 已于
  2026-11-04 退役（2026-11-14 用户指令"以后不用"后补全双墓碑：
  `oauth_exclusions` + `codex_api_key_exclusions`，与 `gpt-6-sol` /
  `codex-auto-review` 同批永久排除），不再出现在 CPA 目录，校验脚本应将其视为
  `CONTEXT_SKIPPED`。
- 另核：指针=托管名；meta hash 一致；config 四钉值在位；desktop picker 可见
  gpt-6.1-terra（272K）。
- runbook 勘误或新坑位按两机闭环（fetch→review→integrate→work→focused
  verify→commit→…→push）回写本仓；本机桌面配置本身不入库。
