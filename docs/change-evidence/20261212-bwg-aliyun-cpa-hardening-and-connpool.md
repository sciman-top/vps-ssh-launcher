# BWG + Aliyun 双机 CPA 护栏对齐与跨洋连接池投影留证（2026-12-12）

**性质**：真实远端写入留证（redaction-first）。时间均为 UTC。
**授权**：用户指令（2026-12-12）授权连续自动修复与优化；多机按 `AGENTS.md` 逐台执行，Aliyun 复验通过后经 AskUserQuestion 获用户确认"联网与 Aliyun 正常，继续执行 BWG -Apply 投影与复验"后再操作 BWG。

## 变更摘要（提交 `1d52ad0c`）

- **`scripts/cpa_aliyun_guardrails.ps1`（Aliyun 护栏与 BWG 对齐）**：
  - `routing.retry.max-retry-credentials` 从 `3` 收敛为 `1`（消除多 CN OAuth 账号同请求扇出连坐风险）。
  - 补齐并钉定 `routing.force-model-prefix: true`、`routing.cooldown.disable-cooling: false`、`routing.cooldown.save-cooldown-status: false`、`requests.streaming.bootstrap-retries: 0`、`requests.tls-handshake-timeout-seconds: 15`、`oauth.auth-auto-refresh-workers: 1`。
  - `zhipu-plan` 补齐 `request-retry: 0`、`disable-cooling: false`、`support-prompt-cache-key: false` 与 `connection-pool: {}`（启用 HTTP keep-alive 连接复用）。
  - `-Observe` 同步补齐对上述全部硬约束（含 `server.shutdown-timeout`、`routing.session-affinity-rebind-on`）的漂移检测。
- **`scripts/remote/cpa-guardrail-apply.sh` & `scripts/remote/cpa_policy.py`（BWG→Aliyun 跨洋委派连接池）**：
  - `aliyun-cn-cpa` 委派槽位补齐 `connection-pool: {}`、`disable-cooling: false`、`support-prompt-cache-key: false`，消除每次委派请求的跨太平洋 TCP+TLS 握手延迟，并在 `cpa_policy.py` 补齐策略校验。
- **回归测试**：`tests/test_cpa_workbuddy_keepalive.py` 与 `tests/test_cpa_policy_runtime.py` 新增锁死上述不变量的回归测试。
- **本地全量门禁**：`pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/run_gates.ps1 -RunParallel` 全绿（`CATALOG_CHECK=PASS`、`bandit`、`ruff`、`format`、`mypy` 175 files、`2048 passed, 32 skipped, 954 subtests passed` in `93.64s`）。

## 逐台投影与复验

### 1. Aliyun（先执行）

- **Apply 前只读基线**（`13:35:24Z`）：4/4 投影 `MATCH`，`config_hardening=DRIFT:routing.force-model-prefix,routing.cooldown,routing.retry,requests.streaming,requests.tls-handshake-timeout-seconds`（验证新增门禁命中真实漂移），4 枚 WorkBuddy CN 凭据全 `fresh`，`wb_sweep=OK`，`fail2ban_cpa_cn=OK`。
- **Apply 执行**（`13:35:41Z`）：`scripts/cpa_aliyun_guardrails.ps1 -Profile aliyun -Apply` → 备份 `/root/cpa-aliyun-guardrails-backup-20261212T133541.036231887Z`、4 项 `PROJECTION_HASH_VERIFIED`、`CN_CONFIG_HARDENING_APPLIED`、`CADDY_RELOADED_OK`、`FAIL2BAN_CPA_CN_READY`、`cli-proxy-api-cn` 重建启动、`ALIYUN_GUARDRAILS_APPLIED`。
- **Apply 后复验**（`13:35:57Z`）：`scripts/cpa_aliyun_guardrails.ps1 -Profile aliyun -Observe` → **`ALIYUN_CPA_OBSERVE=OK`**（`config_hardening=OK`、4/4 `MATCH`、`models_count=5`、`assumed_alive:4 probe_failed:0 needs_relogin:0`、`fail2ban_cpa_cn=OK`、`container_mem=61.83MiB / 384MiB`）。

### 2. BWG（用户确认联网正常后执行）

- **Apply 执行**（`13:37:38Z`）：`scripts/cpa_bwg_guardrails.ps1 -Profile bwg -Apply` → 备份 `/root/cpa-guardrails-backup-20261212T133738.795334061Z`、17 项 `PROJECTION_HASH_VERIFIED`、`config-mount-bytes=MATCH`、`HEALTH_OK`、`READY_STATUS=200`、`models=7`、`GUARDRAILS_APPLIED`。
- **Apply 后复验**（`13:38:07Z`）：`scripts/cpa_bwg_guardrails.ps1 -Profile bwg -Observe` → `POLICY_OK`、`semantic-policy=OK`、`admission-integrity=OK`、`admission-health=OK`、`runtime_binary_hash=MATCH`（`v8.1.23-daily-cap-overload-retry`）、17/17 投影 `MATCH`、`credential_ban_signals_7d=0`、`model_substitution=OK`、`tls-cert=OK`（余 88 天）、全部 `syntax=OK`；唯一预期红灯为既有 `lane-hold=HELD antigravity-oauth:account_restricted`。

## 受控实战验收（生成级，零自动重试，2026-12-12 `14:04Z`）

- **Aliyun 本机（`127.0.0.1:8318`）**：
  - `glm-5.3-flash`（`zhipu-plan` 连接池冷连接）：HTTP `200`、`served=glm-5.3-flash`、`finish=length`、`1.384s`。
  - `glm-5.3-flash`（`zhipu-plan` 连接池热连接）：HTTP `200`、`served=glm-5.3-flash`、`finish=length`、**`0.906s`**（热连接复约省 `0.48s`）。
  - `deepseek-v4.1-flash`（WorkBuddy CN，`max-retry-credentials=1`）：HTTP `200`、`served=deepseek-v4.1-flash`、`finish=stop`、`'pong'`、**`0.767s`**。
- **BWG 本机（`127.0.0.1:8318`，经 `aliyun-cn-cpa` 跨洋委派至 Aliyun）**：
  - `glm-5.3-flash`（跨洋冷连接）：HTTP `200`、`served=glm-5.3-flash`、`finish=length`、`2.105s`。
  - `glm-5.3-flash`（跨洋热连接）：HTTP `200`、`served=glm-5.3-flash`、`finish=length`、**`1.030s`**（跨洋连接池复用节省约 `1.07s`）。
  - `deepseek-v4.1-flash`（跨洋热连接委派 WorkBuddy CN）：HTTP `200`、`served=deepseek-v4.1-flash`、`finish=stop`、`'pong'`、**`0.961s`**（此前无连接池基线为 `1.6s–2.14s`）。
- **边界**：全程未触碰 `HELD` 的 `antigravity-oauth` 与退役的 `chatgpt-oauth`/`claude-oauth` 车道；所有请求均在宿主本地回环 `8318` 经 admission 单发执行、零重试。
- **GitHub CI 回执**：`CI` run `48980509680`（`1d52ad0c`）与 `Documentation checks` run `48980860983`（`0718d399`）均 `success`。

## 回滚入口

- **Aliyun**：在维护锁下自 `/root/cpa-aliyun-guardrails-backup-20261212T133541.036231887Z` 恢复 `config.yaml` 等文件，并重启 `cli-proxy-api-cn` 与 `cpa-admission-cn.service`。
- **BWG**：在维护锁下自 `/root/cpa-guardrails-backup-20261212T133738.795334061Z` 恢复 `config.yaml` 与投影文件，并按 `cpa_bwg_guardrails.ps1 -Observe` 复验。
- Git 回滚不能代替远端恢复。
