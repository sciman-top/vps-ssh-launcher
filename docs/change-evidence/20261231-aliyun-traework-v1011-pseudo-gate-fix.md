# 2026-12-31 traework v1.0.11-hardened.1 升级：修复零重试模式下伪完成闸门误杀正常短答

**性质**：真实远端写入的脱敏留证。时间均为 UTC（日志时间戳为 CST +08:00）。用户授权连续自动修复 `aliyun` 上 `-trae` 调用不可用问题。

## 一、根因（实机日志 + 插件源码双重证实）

1. **OAuth 凭据本身正常**：3 个 `traework` 账号 `disabled=false`、`cooling_down=false`、`test_failed=false`，积分充足，`active ping`（`doubao-seed-2.2-turbo`）每 4 小时全绿。
2. **故障直接原因**：
   - `2026-12-31 17:15:30` 与 `17:17:14` CST 两次调用 `deepseek-v4.1-flash-trae` 均已收到上游流式输出（`ttft_ms=1905`、`chunks=68`/`28`、`gate_ms=817`），但随后触发：
     `[traework] exec stream async pseudo retry: ... attempt=1 chunks=68`
     `[traework] exec stream async pool exhausted: ... err=upstream account pool exhausted after 1 attempt(s)`
   - 源码 `traework/stream.go` 中 `isPseudoCompletion` 对 `inputChars >= 20000` 且 `content+reasoning < 600`（无 `tool_calls`）的正常 `done` 短流直接判伪并扣留 `pending` 分片。
   - `aliyun` 上 `traework-provider` 配置 `retry_on_4xx: 0`（`ctx.Budget == 0`），导致 `executor.go` 在 `attempt >= ctx.Budget` 时**不换号也不重试，直接丢弃真实响应并报 `pool exhausted`**，同时误记健康账号 `noteForcedAccountFailureForModel`（面板显示 `failed: 1` 但 `test_failed=false`、`active ping` 绿）。
3. **顺带吸收上游修复**：`luode0320/cpa-workbuddy-plugin` 于 2026-12-30 发布 `traework-provider-v1.0.11`（`bcaf7a20`），修复 `agent-v3` 长上下文请求体转义膨胀触发 `403 access_rejected [U002]`（按完整 `json.Marshal` 字节数约束 460 KiB 并保留尾部；U002 包装为 `400 invalid_request_error`）。

## 二、构建 `1.0.11-hardened.1`（WSL `go1.26.10 linux/amd64`）

- 基线：上游 `traework-provider-v1.0.11` LF 树。
- 叠层补丁：
  1. `scripts/patches/traework-v1.0.6-hardened-session-affinity.patch`（干净套用）
  2. `scripts/patches/traework-v1.0.9-hardened-ping-and-raw-headers.patch`（干净套用）
  3. 新增 `scripts/patches/traework-v1.0.11-hardened-no-pseudo-gate-without-retry.patch`：`traeStreamPumpContext` 增加向后兼容字段 `DisablePseudoGate bool`，`executor.go` 在 `ctx.Budget <= 0` 时设为 `true`（零重试单发模式禁用缓冲闸门与判伪丢弃，保留 `Budget > 0` 原有防伪语义）；附 2 条回归测试。
- 验证：`gofmt` 干净、`go vet ./...` 通过、`go test -count=1 ./...` 通过（`4.677s`）。
- 编译：`CGO_ENABLED=1 go build -buildmode=c-shared -trimpath -ldflags='-s -w -X main.version=1.0.11-hardened.1'`。
- 产物：`traework-provider.so` `8,780,896` 字节，SHA-256 `03c38c47c31f64ea06c46a5189776f8ee04f8e4490b434af9aaa0d1f5c94c4e2`。

## 三、部署（`scripts/cpa_plugin_rollout.ps1` 三段锁）

- `Stage`：`STAGED bytes=8780896 sha=03c38c47…`
- `IsolatedCheck`（`cli-proxy-api-fork:v8.1.41-daily-cap-overload-retry-hold-bound` `--network none`）：`REGISTRATIONS_MATCHED=1/1`、`version=1.0.11-hardened.1`、`FAULT_LINES=0`、`PLUGIN_ERROR_LINES=0`、`LEFTOVER_CONTAINERS=0`。
- `Swap -Apply`：`ALL_LANES_IDLE` → 备份 `/opt/cliproxyapi-cn/backups/20261231T100810.327605061Z-trae-v1011-hardened-1` → 原子替换 + 单容器重建 → `PLUGINS_PARAMETERIZED_DEPLOYED config_unchanged=1 image_unchanged=1`。
- 注：首次尝试误用 `-buildmode=plugin` 编出 13M 产物，被 `IsolatedCheck` 拦截，未触及生产容器；随后按 `Makefile` 改用 `-buildmode=c-shared` 重编通过。

## 四、受控实机复验（127.0.0.1:8317，单发零重试）

- **长输入短回复精确复现场景**：`deepseek-v4.1-flash-trae`（`prompt_len=25266` 字符 > `20000` 阈值，要求仅答 `PONG`）→ `status=200 elapsed=2.84s chunks=84 finish=stop err=None text='PONG'`。
- **健康对照**：`glm-5.3-flash-trae`（`prompt_len=33`）→ `status=200 elapsed=1.57s chunks=12 finish=stop err=None text='PONG'`。
- **日志指纹**：两发均为 `exec stream async done: ... attempt=1`，零 `gate delay`、零 `pseudo retry`、零 `pool exhausted`；`pluginhost` 注册为 `traework-provider version=1.0.11-hardened.1` 与 `workbuddy-provider version=1.2.2-hardened.1`。

## 五、回滚

维护锁 + 排空锁内自 `/opt/cliproxyapi-cn/backups/20261231T100810.327605061Z-trae-v1011-hardened-1` 恢复旧 `traework-provider.so`（`2615460bbc11382e1378159f32d2727f086a0aa4b60db5bd62aff9b9dab2ecc6`）并重建 `cli-proxy-api-cn`。

## 六、`-paid` 重复变体摘名与 `-Observe` 终验

- **用户裁决**：将 WorkBuddy CN 动态目录新增的 `deepseek-v4.1-flash-paid` 与 `glm-5.3-flash-paid` 加入墓碑（重复现有 `-wb` pin）。
- **变更**：`scripts/remote/cpa_provider_routes.json` 的 `plugin_exclusions.workbuddy-provider` 追加两项墓碑并补记 2026-12-31 说明；`python scripts/cpa_catalog_check.py --sync` → `CATALOG_SYNC=OK` / `CATALOG_CHECK=PASS`。
- **投影**：`scripts/cpa_aliyun_guardrails.ps1 -Apply` → `ALIYUN_GUARDRAILS_APPLIED`，备份 `/root/cpa-aliyun-guardrails-backup-20261231T102639.091733048Z`。
- **终验**：`scripts/cpa_aliyun_guardrails.ps1 -Observe` → **`ALIYUN_CPA_OBSERVE=OK`**：
  - `models_count=9`，`catalog_contract expected_count=9 undeclared=[] missing=[]`
  - `projection-hashes` 全部 `MATCH`
  - `workbuddy_session_health=assumed_alive:3 probe_failed:0 needs_relogin:0`
  - `trae_session_health=total:3 access_alive:3 probe_failed:0 refresh_dead:0 needs_relogin:0 disabled:0`
  - `credential_ban_signals_7d=0`、`trae_ratelimit_4011_lines_7d=0`
  - `plugin_freshness`：`workbuddy-provider=1.2.2-hardened.1`（OK）、`traework-provider=1.0.11-hardened.1`（OK）
