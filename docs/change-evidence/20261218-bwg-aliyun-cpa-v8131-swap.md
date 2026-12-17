# BWG + Aliyun 双机 CPA 升级 v8.1.31（daily-cap+overload-retry+hold-bound）留证（2026-12-18）

**性质**：真实远端写入 + release 级证据留档（redaction-first）。时间均为 UTC（本地记 2026-12-18 CST）。
**授权**：用户指令（2026-12-18）"https://github.com/router-for-me/CLIProxyAPI/releases/tag/v8.1.31，你在bwg/aliyun VPS上直接更新、升级CPA/插件等的最新版……授权按你的推荐/建议连续自动修复和优化，直至完成所有任务。"

## 裁决

| 事项 | 结论 | 依据 |
|---|---|---|
| CPA v8.1.31 | BWG + Aliyun 逐台升级至同源 `cli-proxy-api-fork:v8.1.31-daily-cap-overload-retry-hold-bound` | 上游 `4bcc50d0f164888104a1b64a79bb95dd3a459965`（v8.1.29 之上增量含插件 Native ABI v2 / ABI v1 兼容、Schema v16 `session_binding_restorer`、Cloudflare 403 `1010` 与 `405` 请求级故障归类、`routing.cooldown.status-code`、延迟调度扫描优化）。`cpa_fork_port.ps1 -FullPristineGate` 零冲突导出 `scripts/patches/cpa-v8.1.31-daily-cap-overload-retry.patch`（`6c97f096…`），`REPRO_IDENTICAL`、`OVERLAY_VET_OK` 与合并树独有失败为零 |
| 插件状态 | Aliyun 维持 `workbuddy-provider:1.2.0-hardened.2` 与 `traework-provider:1.0.6-hardened.1`（BWG 禁用/委派） | `v8.1.31` 保留 ABI v1 兼容；Aliyun 换芯启动日志确认两款插件正常注册且 `models_count=8` |
| 投影与护栏 | `cpa_bwg_guardrails.ps1 -AuditProjection` 与 `-Apply` 通过 | `CPA_PROJECTION_AUDIT=PASS`、`GUARDRAILS_APPLIED`；`scripts/remote/fork-binary.sha256` 更新为 `5c91a3d4…` |

## 构建与逐台换芯

- **本地 WSL 构建**：`scripts/cpa_fork_rebuild.ps1 -UpstreamTag v8.1.31 -BuildSite local -Apply`（`go1.26.10 linux/amd64`，glibc 2.39），`OVERLAY_TESTS_OK`，输出二进制 sha `5c91a3d4ea35e0f4623fd4b6359a50e42df11366d95f142ca1777c494c42f568`。
- **BWG 镜像与换芯**：基镜像 `eceasy/cli-proxy-api:v8.1.31@sha256:27cdb192e540f4886da2835cdb13c308f64e2f5b01e5b168a7c0cfbd4482c8aa`，派生 `cli-proxy-api-fork:v8.1.31-daily-cap-overload-retry-hold-bound`（`sha256:1e4d1c9b1746ddaffc1bb7ba9108b4d9a8fc9fd9f88bf42b615935326b67dcf7`）。`SwapBwg` 备份 `/opt/cliproxyapi/backups/20261217T182201.772970288Z-swap-to-v8.1.31` → `SWAP_OK` → `ArchiveProvenance` `PROVENANCE_OK`。
- **Aliyun 同步与换芯**：`cpa_fork_transfer.py sync-image` 双端校验加载 `sha256:1e4d1c9b…` → `SwapAliyun` 备份 `/opt/cliproxyapi-cn/backups/20261217T182339.749888237Z-swap-to-v8.1.31` → `SWAP_OK` → `ALIYUN_CPA_OBSERVE=OK`。

## 回滚

- **BWG**：在维护锁与排空锁下自 `/opt/cliproxyapi/backups/20261217T182201.772970288Z-swap-to-v8.1.31` 恢复 `compose.yml` 为 `cli-proxy-api-fork:v8.1.29-daily-cap-overload-retry-hold-bound`（`sha256:d51250f110659090e180a026e2be21ec5915b8b2192a9896d7e418cdf384d433`）并 `docker compose up -d --force-recreate --pull never`。
- **Aliyun**：在维护锁与排空锁下自 `/opt/cliproxyapi-cn/backups/20261217T182339.749888237Z-swap-to-v8.1.31` 恢复 `/opt/cliproxyapi-cn/compose.yml` 为 `cli-proxy-api-fork:v8.1.29-daily-cap-overload-retry-hold-bound`（`sha256:d51250f110659090e180a026e2be21ec5915b8b2192a9896d7e418cdf384d433`）并 `docker compose up -d --force-recreate --pull never`。
