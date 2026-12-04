# BWG CPA 升级 v8.1.14（daily-cap）+ minimax-m4 开名（2026-12-04）

**性质**：真实远端写入 + release 级证据留档（redaction-first）。时间均为 UTC
（开名手术 `SURGERY_APPLIED_OK=2026-12-04T04:24:04Z`，换芯
`SWAP_OK=2026-12-04T04:25:38Z`，本地记 2026-12-04）。
**授权**：用户指令（2026-12-04）两段——①
"https://github.com/router-for-me/CLIProxyAPI/releases/tag/v8.1.14，你自主在bwg VPS上调用/执行本项目的个人 VPS 自动化维护功能，直接更新/升级CPA/插件/zcode-start-plan等的最新版……注意防范多个OAuth账号的封号、限流、降智等的风险/风控，优化缓存命中率、TPS/TTFT/E2E、清洗提示词/特征等"；②
"CPA上新增开放模型路由映射：MiniMax-M4 workbuddy CN"。①的构建路径三选一提问用户未答，
按推荐项（BWG 低内存适配构建）执行并在本台账留档为会话裁量。

## 裁决

| 事项 | 结论 | 依据 |
|---|---|---|
| CPA v8.1.14 | 升级（daily-cap 单叠层零冲突重放） | 上游 `c5e4a6d6`（v8.1.13 之上 8 提交，47 文件 +4812/−317）：插件 OAuth 凭据持久化统一 .json 文件名、Claude 429 透传 anthropic-ratelimit 头、TTFT 记录解析合并插件流事件（workbuddy 车道测量保真正向）、Home LCP 失败路由释放恢复凭据 failover（OAuth 车道风控正向）、Claude ClientHello X25519MLKEM768（车道已退役=休眠）、Claude 工具参数缓冲+Codex service_tier 归一、#8730 Windows 测试修复；`internal/config` 零改动=零新配置键 |
| 叠层状态 | 保留 `daily-cap`（7 文件 +443 行） | patch 触达文件与上游增量**零文件交集**；`git apply --check` 于纯净 v8.1.14 树 rc=0（本地 scratch 与 BWG dry-run 双验）；`per-credential-daily-cap: 150` 与 wire 计数语义完整生效 |
| WorkBuddy CN 插件 | 维持已验签 `0.21.41`（`70b71b23`） | `luode0320/cpa-workbuddy-plugin` CHANGELOG 最新 `1.0.1 (2026-12-03)`（模型发现修复）；该 1.0.x 线=作者 12-01 重建孤儿 main 统一重标版、CI 取消、GitHub Releases 无验签产物，维持 12-02/12-03"无可用验签新版不动"裁决 |
| zcode-start-plan | 维持 `4.9.1` | `TriDefender/zcode-api` latest 仍 `v4.9.1`（2026-11-20）；车道链路健康，仅上游起步套餐余额耗尽（见验收表） |
| minimax-m4 处置（同日两转） | 先排除后开名（均为显式契约动作） | 晨间动态目录出现未审批 `minimax-m4` → readiness fail-closed（`LOCAL_CONTRACT_FAILED` exit 20）→ 按 step-5（12-02）先例入 `plugin_exclusions` 并投影恢复 13 模型（`08e21210`）；同日用户指令改为开名 → 六面齐改摘除+裸 pin（`5f7a6a51`）：manifest `plugin_routes`/`plugin_exclusions` 摘除与双注、`cpa-admission.json` workbuddy-oauth 车道表、`cpa-guardrail-apply.sh`/`cpa-guardrail-doctor.sh` 内嵌车道表、`tests/cpa_catalog_expectations.py` 双 loader、三个测试面；focused 580 passed + `CATALOG_CHECK=PASS` |
| 开名形态 | 裸 pin `minimax-m4`（无 alias） | 无其他车道声明该名（zhipu=glm 系、chatgpt=gpt 系、antigravity=gemini 系、zsp=glm-start）；对齐 hy4flash（11-28）裸 pin 先例；`oauth_model_aliases` 桥不动 |
| 低内存构建（会话裁量，留档） | 一次性事务镜像原配方，三处增量 | BWG `MemAvailable≈1500MB <` 仓内 `cpa_fork_rebuild.ps1` 门限 1756MB（11-22 全局 OOM 事故防护，**未改仓内门**）；增量=①容器内 `GOMEMLIMIT=950MiB + -p 2` 压峰值 ②cap 下限 1100MB（宿主保护式 cap=avail-256 不变）③GOCACHE 置于源卷共享 test/build 两跑；失败模式被 memcg 包底（只杀构建容器）；dry-run 全部 vet/test 门先行验证方案 |
| 外置参考源 | 登记仓未动；工作参考=仓内 outputs 裸克隆 | `D:\CODE\external\CLIProxyAPI` 停 v8.0.45 且 DENY ACL 在位（reference_only 强制层），本会话未改其 ACL/内容；`outputs/cpa-v8114-merge/upstream.git`（blob:none 裸克隆，v8.1.13=`2609fdf2`/v8.1.14=`c5e4a6d6` 双 tag 验证）作为 rebase 工作源 |
| 新配置项评估（R5） | 零新增，维持默认 | 上游增量无 config 面；`skip-refresh-on-tos-violation`/kv-store TTL/rebind-on-models 等既有默认全部维持 |

## 构建与镜像（BWG 隔离 Docker 构建，低内存适配）

- 纯净基线：`v8.1.14`（`c5e4a6d61331dc9f5fde088a11f76b75a49db96b`，GitHub ref API 锚核验）。
  叠层 patch `scripts/patches/cpa-v8.1.14-daily-cap.patch`（SHA `aa1414cb…`，23064 字节），
  本地 scratch（blob:none 裸克隆 worktree）三方 rebase 产物。
- 二进制：`Version=v8.1.14`、`Commit=c5e4a6d6+daily-cap`、SHA
  `ffad5ce01d51976529f80b1a4d71842e3461a909fd064b1392537e866c2bceef`（`golang:1.26.10-bookworm@sha256:5de7c99e…`
  RepoDigest 双验）。低内存下测试门两轮全绿：`./internal/config` 10.5s、`./internal/thinking`、
  `./internal/runtime/executor/helps` 15.1s、`./internal/cache`、`./internal/pluginhost` 30.8s、
  executor 定向 `TestAntigravityDailyCap|TestAntigravityFailoverScrub|TestAntigravitySignature` ok。
- 镜像：`cli-proxy-api-fork:v8.1.14-daily-cap` = `sha256:f6f7604c20aa6ac313c16e7b229c9ee229b2c0d1459ab79e60f59bc40ac257c5`，
  基底 `eceasy/cli-proxy-api:v8.1.14@sha256:45f5b4c2…`（Hub tag digest 双验），
  `GLIBC≤2.36` 无违例、`BOOKWORM_SMOKE_OK`、`BUILT_BINARY_SHA_OK`、OCI 标签
  （base.digest/fork-binary.sha256/fork.overlays=daily-cap/upstream.tag=v8.1.14）全验。
- 溯源归档：`/root/cpa-v8114-fork-provenance`（patch `aa1414cb…` + build-manifest `003c67bf…` + SHA256SUMS，
  双端哈希核验）；临时目录 `/root/cpa-v8114-fork`、`/root/cpa-v8114-image-build` 精确路径清理，
  根分区 13G 可用（67%）。

## minimax-m4 开名手术（reviewed config surgery）

- 排除投影是 append-only 契约：manifest 摘除不回删宿主行，须手术摘行（11-28 hy4flash 换挂先例）。
  顺序=guardrails `-Apply`（新契约六面投影）→ config.yaml 摘除唯一
  `    - minimax-m4` 行（python inode 保联编辑，inode `525343` 全程不变，docker bind 安全）→
  容器重启 → 目录验证。
- **三次自动回滚全部干净复位**（备份 `/opt/cliproxyapi/backups/20261204T042133…` /
  `…042205…` / `…042232…`，回滚 SHA/readiness 三验三过；均为深夜零在途窗口）：
  ①②事务脚本缺陷——重启后单次读启动日志（新进程版本行未及打印）与持排空锁读
  `/v1/models`（admission 对持锁窗口合法回答 `maintenance_in_progress`）。
  修正=版本行 30s 重试环 + readiness 后先 `flock -u` 放排空锁再验目录。
- 终态 `SURGERY_APPLIED_OK`（`04:24:04Z`，备份 `20261204T042401.995941591Z-minimax-m4-open`）：
  config SHA `f9bf78fb…`→`f25b7460…`（=排除前基线字节），目录 **14 模型**含 `minimax-m4`。
- 新路由受控实战（单发零重试）：`minimax-m4` chat 流式 HTTP 200、`PONG`、`SERVED=minimax-m4`
  （无名字替换）、TTFT 上游首字节 **917ms**、`usage_in=205 usage_cached=192`（首探即 93.7% 命中）、
  `waited_ms=5`；readiness 后置 OK，车道 IDLE。

## 换芯事务（bwg）

- `PREFLIGHT_OK` → `BACKUP_READY` → `DRAIN_OK` → `IMAGE_ID_READBACK_OK` →
  `START_LOG_CLEAN version=v8.1.14 plugin=workbuddy-provider:0.21.41 intl=closed_dark` →
  `RUNTIME_BINARY_OK sha=ffad5ce0…` → `READINESS_OK` → `AUTH_TOKEN_REFRESHED_SAFE`
  （`disabled_set_unchanged=true`）→ `LANE_STATE_DELTA=none` → **`SWAP_OK`**
  （`2026-12-04T04:25:38Z`，零回滚一次通过）。
- 备份：`/opt/cliproxyapi/backups/20261204T042533.228448047Z-swap-v8113wire-to-v8114`。
- 仓库 repin：`scripts/remote/fork-binary.sha256` → `ffad5ce0…`（`4ceaf3fa`）。

## 验收与风控/缓存审计

- **五车道单发探针**（经 `127.0.0.1:8318` admission，单发不重试）：

| 探针 | 车道 | 结果 |
|---|---|---|
| `gemini-4-hydrogen-xhigh` chat 流式 | `antigravity-oauth` | HTTP 200，`terminal=true`，`PONG`（TTFT 2269ms） |
| `deepseek-v4.1-flash` chat 流式（插件 0.21.41） | `workbuddy-oauth` | HTTP 200，`terminal=true`，`PONG`（TTFT 484ms） |
| `glm-5.4` Responses（含 developer 项） | `zhipu-coding-plan` | HTTP 200，`completed`，`GLM54_OK`（IN=33/OUT=6） |
| `gpt-6.2-sol` Responses（effort=low） | `chatgpt-oauth` | HTTP 200，`completed`，`GPT62_OK`（IN=13/OUT=7，TTFT 6752ms 与 sol 既往形态一致） |
| `glm-5.3-flash-start` Responses | `zcode-start-plan` | HTTP 502：上游起步套餐余额耗尽（文案更新为 "Your Start Plan balance is insufficient…"，`code=1005`），admission 记 `capacity=false` 车道未锁，既有姿态非本代回归 |

- **cache-canary**：chat `hit_ratio=0.9956`（4096/4114）、responses `0.9959`（4096/4113）——
  与 v8.1.6–v8.1.13 七代持平，**缓存零回退**；上游 v8.1.14 无缓存路径改动。
- **容器日志**：`PANIC_FATAL_COUNT=0`；唯一 1 条 `[error]` 为 zsp 探针 502 访问日志；
  五车道验收后全部 `LANE_IDLE`。
- **strict doctor**（`4ceaf3fa` repin 后）：**`DOCTOR_CONTRACT_OK`**，updater/health/
  health_runtime/policy/admission/compose/nginx 语法全 OK；既有单账号
  `model_substitution`（hydrogen 名变体）观察项与上代同形非池级退化。
- **风控/清洗姿态零动作**：v8.1.14 增量无清洗/风控配置面；OAuth 刷新失败持久化修复、
  Home LCP failover 恢复、403 TOS 信封感知均为上游侧风控正向；宿主侧
  `cpa_policy.py`/`cpa-admission.py` 清洗（身份句中性化、异源头剥离、车道冷却镜像）未动；
  daily-cap=150 继续生效。判否项（缩短冷却/加探针/多账号/缓存凭证亲和改动/压缩阈值）零重开。

## 回滚

- **CPA 镜像**：compose.yml 自备份 `…042533…` 恢复 `cli-proxy-api-fork:v8.1.13-daily-cap-wire`
  （`sha256:8a4977fc…`）+ `docker compose up -d --force-recreate --pull never`；仓库
  `fork-binary.sha256` 回 `b4555913…` 后复跑 `scripts/cpa_bwg_guardrails.ps1 -Profile bwg`。
- **minimax-m4**：自备份 `…042401…` 的 config.yaml inode 保联回写+重启即回到 13 模型排除态；
  仓内 revert `5f7a6a51` 需同步摘除 `plugin_routes`/车道表六面（catalog 门会强制一致）。
- **源码锚**：`/root/cpa-v8114-fork-provenance`（patch+manifest+SHA256SUMS）。

## 证据边界

minimax-m4 开名与五车道探针为 `controlled_live`（单发受控样本）；cache-canary 为
定点合成流量；doctor 为目录/投影/语法契约。未宣称自然流量或长期账号安全验收；
本轮全部远端写入集中在 04:19–04:27Z 维护锁窗口内完成。
