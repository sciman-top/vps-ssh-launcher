# BWG CPA 补丁修复与收敛（2026-12-03）

## 授权与范围

用户授权按审计建议连续修复和优化。只处理 Unicode 保真、daily-cap 计数、
envelope-effort 冗余和通用重建入口；并行会话配置写安全改动未纳入本次投影。

## 仓库验证

- Unicode：只在规范化视图匹配身份句/计费行，再替换原文对应片段；普通 ZWJ emoji、
  ZWNJ 文本、全角空格路径与代码字面量保持。相关 pytest 404 passed / 3 platform skips。
- v8.1.13 精确源码锚 `2609fdf2c93df26c4178528166f14f9248c4f1b2`：无自有 effort 源码
  补丁的 thinking/helps 行为测试各连续三次通过。摘除适配源码，保留行为测试。
- daily-cap：四个 generation HTTP 发送点前原子检查/占用，覆盖 unary、Claude unary、
  initial stream 与 continuation；内部重试逐次计数。并发、UTC rollover、凭据隔离与
  loopback 重试/续轮测试通过，`go test -race -run TestAntigravityDailyCap` 通过。
  删除发送检查的变异版本使重试发送 4 次、续轮发送 32 次，回归测试均失败；恢复后各为 1。
- config/thinking/helps/cache/pluginhost 包与 executor daily-cap/failover/signature/401/
  continuation 定向测试通过。本机 WSL Go 1.26.10 构建，未在内存不足的 BWG 编译。
- 通用重建入口新增明确 patch+SHA+overlay 模式，保留 legacy Gemini port；11 项测试、
  PowerShell AST/Bash syntax 与实际 BWG dry-run 通过。dry-run 校验 tag/commit、补丁应用、
  工具链 digest；未执行生产主机编译。

## 生产投影与验收（UTC）

- admission：`2026-12-03T13:26` 投影 SHA
  `5c8a55f5e92f2d7994fb12b6d88b6d4ccb28d5b2376b7f35d06206b55f813e07`；
  `ADMISSION_INTEGRITY_OK`、`HOST_UNICODE_PRESERVATION_OK`、服务健康通过。
  备份 `/opt/cliproxyapi/backups/20261203T132616-unicode-preservation`。
  首次事务因检查器路径错误已自动回滚并核对旧哈希，修正为实际 systemd 路径后成功。
- 镜像：`cli-proxy-api-fork:v8.1.13-daily-cap-wire`，ID
  `sha256:8a4977fc8f458e25edec3569c82f355c8a8486fad98159d636f8629c2896ddd4`。
- binary SHA `b4555913ea0e1b561aa31d973e4a7fdbb7d42d83893e1b7b1582ab09fb12fdde`；
  当前补丁 `scripts/patches/cpa-v8.1.13-daily-cap.patch` SHA
  `232838ca8cc4e6f9540226c74bfd7c844b8170086e92ade5e9dd9f450705e5e5`。
- 镜像基底 digest `sha256:d25dbd8f1cfbca77a361bacdf8d17351e4daeaf32f8b65f6000d2bf412f3a16a`，
  Bookworm smoke、镜像内二进制读回、OCI 标签均通过。
- dry-run → backup → drain → recreate → hash/readiness → disabled-set unchanged →
  `SWAP_OK=2026-12-03T13:27:38Z`。配置和插件哈希不变，INTL closed-dark，五车道无新增
  hold/cooldown。备份 `/opt/cliproxyapi/backups/20261203T132710.443687863Z-swap-v8113-to-wire`。
- 两次受控单发（Antigravity `gemini-4-hydrogen-xhigh` 与 WorkBuddy `deepseek-v4.1-flash`）
  均 HTTP 200、`PONG`、SSE `[DONE]`，零重试。后置 readiness/integrity 通过，restarts=0。
- 来源归档 `/root/cpa-v8113-wire-provenance`（补丁与 build-manifest.json）。

## 最终收口

并行会话停止后，最终代码锚 `d492dbf`（含本任务 `6fee7a5` / `be830c9` 及并行
安全修复 `7ec754c`）工作树干净，已与 origin/main 同步。再次执行
`pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/run_gates.ps1 -Profile Full -RunParallel`
退出 0：1953 passed、32 skipped、914 subtests passed；catalog/build/hotspot/lint/type 均通过。
跳过原因为平台 API/权限与未启用真实 SSH integration；Linux writer 的补证见并行安全回执。

`2026-12-03T13:46:49Z` 起的最新严格 doctor 退出 0，`DOCTOR_CONTRACT_OK`；
当前镜像仍为 daily-cap-wire、binary hash MATCH、admission integrity OK、受管文件 MATCH。
生产 temporary build/dry-run/upload 目录已按精确路径校验后删除，来源归档与备份保留；
清理后 readiness 为 HEALTH_OK。本轮未重复受控模型调用。

## 边界与回滚

计数仍为进程内 UTC 日状态，重启清零；不含 OAuth refresh、目录与 CountTokens。
不宣称长期账号安全、性能提升或自然流量验收。当前达到 repo/投影/host/controlled-live。

镜像回滚：在维护与 requests 排空锁内恢复上述换芯备份的 compose.yml 和 fork-binary.sha256，
执行 `docker compose up -d --force-recreate --pull never`，复核旧镜像 ID、binary、readiness。
admission 回滚：恢复其备份的 cpa-admission.py、cpa-admission.sha256 与 cpa_request_guard.py
到原安装路径，重启 cpa-admission.service 并验证 integrity/health。仓库 ledger 同步旧 SHA。
