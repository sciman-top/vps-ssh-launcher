# 2026-12-31 BWG / Aliyun CPA v8.1.43 换芯记录

## 范围与依据
- 用户指令：`https://github.com/router-for-me/CLIProxyAPI/releases/tag/v8.1.43` 升级双机 CPA 与插件，并排除 `-paid` 后缀模型。
- 上游基线：`v8.1.41` (`ca3da71e2d62c4a08c41539b24cbb854a0c85db5`) -> `v8.1.43` (`c4aacbfdb7c41613685b4f5be3c5f8c1686c6708`)。
  - 新增 3 个功能提交：`4192c0e5b`（插件模型目录热刷新 API/SDK，`#9433`）、`1db26aa90`（Antigravity Hub fallback/changelist 更新至 `2.43.1`，`#9447`）、`c4aacbfdb`（SDK 共享 OAuth 重授权逻辑，`#9454`）。
- 叠层补丁：`daily-cap+overload-retry+hold-bound`，13 个补丁文件与 `v8.1.41..v8.1.43` 零重叠。
  - 补丁：`scripts/patches/cpa-v8.1.43-daily-cap-overload-retry.patch`
  - 补丁 SHA-256：`d44ef426f24656ac5e5189ff3eb595c96de832821e4b4eb97c6b8812f1ca69f3`
  - 本地 WSL Go 1.26.10 构建产物 SHA-256：`a2652868fe8e41fd366579081e2076a517eedf2b876412861be6faff784a8c67`
  - 派生镜像：`cli-proxy-api-fork:v8.1.43-daily-cap-overload-retry-hold-bound`
  - Base digest：`sha256:f81318c6c6cefa5150a3e1887e584b65ce52a5d3edfb0bd7842f91566ecf0dc7`
  - 派生镜像 ID：`sha256:d98345676ad2a18df2d820f13aa14d896da12ecd5d798490fd345ab3305290c1`

## 串行执行与回滚点
1. **BWG** (`cli-proxy-api`)
   - `DRAIN_OK`、`IMAGE_ID_READBACK_OK`、`RUNTIME_BINARY_OK`、`READINESS_OK`、`AUTH_BYTES_UNCHANGED`、`LANE_STATE_DELTA=none`、`SWAP_OK`。
   - 备份：`/opt/cliproxyapi/backups/20261231T102809.259757087Z-swap-to-v8.1.43`
   - 归档：`PROVENANCE_OK`（BWG `/` 剩余 22G / 43%）。
2. **Aliyun** (`cli-proxy-api-cn`)
   - `IMAGE_SYNC_OK` -> `DRAIN_OK`、`START_LOG_CLEAN version=v8.1.43 plugin_pattern_matched=true`、`RUNTIME_BINARY_OK`、`READINESS_OK`、`AUTH_BYTES_UNCHANGED`、`LANE_STATE_DELTA=none`、`SWAP_OK`。
   - 备份：`/opt/cliproxyapi-cn/backups/20261231T103426.192120802Z-swap-to-v8.1.43`
   - 插件在役：`workbuddy-provider 1.2.2-hardened.1`、`traework-provider 1.0.11-hardened.1`（均 `state=OK`）。

## 附带修复与验收
- `-paid` 排除：`deepseek-v4.1-flash-paid` 与 `glm-5.3-flash-paid` 经 Aliyun `/v1/models` 归属核实均为 `workbuddy-provider`，已记入 `scripts/remote/cpa_provider_routes.json` 的 `plugin_exclusions.workbuddy-provider`；换芯后 Aliyun `-Observe` 回读 `catalog_contract expected_count=9 undeclared=[] missing=[]`、`ALIYUN_CPA_OBSERVE=OK`。
- `scripts/remote/cpa-guardrail-doctor.sh`：`KNOWN_NAME_VARIANT_PATTERN` 补齐 `deepseek-v4.1-flash <== deepseek-v4.1-flash-trae`。
- 本地校验：`git diff --check`、`CATALOG_CHECK=PASS`、`DOCS_CHECK=PASS`。

## 回滚入口
- BWG / Aliyun 分别按上述备份目录回滚 compose 镜像声明与 `fork-binary.sha256`（BWG），重启前须持维护锁与 admission drain。
