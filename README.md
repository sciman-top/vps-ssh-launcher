# vps-ssh-launcher

<p align="center">
  <strong>⚡ Windows-first 的高效 SSH 启动器 · 声明式 VPS 维护控制平面 · 生产级 AI 网关防护工具栈</strong>
</p>

<p align="center">
  <a href="README.en.md">English Documentation</a> | <a href="#-为什么选择-vps-ssh-launcher">特性优势</a> | <a href="#-快速上手">快速上手</a> | <a href="#-三大核心能力架构">核心架构</a> | <a href="#-声明式维护控制平面-vps-maint">控制平面</a> | <a href="#-生产级-ai-网关防护-cpa-guardrails">AI 网关守护</a> | <a href="#-运行手册导航">手册导航</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Platform-Windows%20%7C%20Linux-0078D6?logo=windows" alt="Platform">
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python" alt="Python">
  <img src="https://img.shields.io/badge/PowerShell-7%2B-5391FE?logo=powershell" alt="PowerShell">
  <img src="https://img.shields.io/badge/SSH%20Core-Paramiko%205.x-green" alt="Paramiko">
  <img src="https://img.shields.io/badge/Code%20Style-Ruff-black?logo=ruff" alt="Ruff">
  <img src="https://img.shields.io/badge/Type%20Check-Mypy-blue" alt="Mypy">
  <img src="https://img.shields.io/badge/Security-Bandit-red" alt="Bandit">
</p>

---

## 📖 简介

`vps-ssh-launcher` 是一个专为 Windows 与多环境运维打造的 **Python/PowerShell SSH 启动器、声明式 VPS 维护控制平面与生产级 AI 网关（CLIProxyAPI）防护工具栈**。

它旨在解决 Windows 环境下管理少量 VPS 时的命令转义混乱、凭据安全边界脆弱、批量操作易误伤、缺乏声明式版本回滚机制，以及运维高并发 AI API 网关时频繁遭遇的“429 迷局”与账号风控问题。

> [!TIP]
> **本仓定义了三条清晰独立的产品边界**：
> 1. **通用 SSH 启动器**：告别 Windows 引号转义地狱，提供文件级纯净传输、SOCKS5 隧道、超时保活与白名单安全并发诊断。
> 2. **声明式 VPS 维护控制平面 (`vps-maint`)**：遵循 `State -> Inventory -> Plan -> Apply -> Receipt` 闭环，支持 Xray 与 Docker 容器精准 Pin、环境指纹防漂移与自动回滚。
> 3. **AI 网关防护与调度栈 (CPA Guardrails)**：专为 CLIProxyAPI 生产部署打造，首创四层 429 故障精准归因、四独立 Lane 并发管控、零停机可逆账号隔离与系统排他锁保护。

---

## ✨ 为什么选择 vps-ssh-launcher？

针对日常 Linux VPS 运维与 AI 网关搭建中的典型痛点，`vps-ssh-launcher` 提供了开箱即用的工程化解法：

| 运维痛点 | 传统方式面临的问题 | vps-ssh-launcher 的解法 |
| --- | --- | --- |
| **Windows 下的命令“转义地狱”** | CMD / PowerShell 的引号、管道（`\|`）、`&&`、换行在 SSH 转发中频频崩坏 | **原生 `-CommandFile` 支持**：将复杂 Shell 写入本地 UTF-8 文件，通过内置 Base64/分块传输引擎纯净直达远端，告别转义冲突 |
| **凭据泄露与命令误伤** | 配置文件意外提交到 Git；批量并发操作导致多台机器一并宕机 | **凭据物理隔离 + 严格只读白名单**：真实凭据只留本地 `%APPDATA%`；默认均为只读探针；`-RunAll` 并发模式仅允许白名单只读诊断命令；`zz`/`bwg` 代理栈变更强制串行并经脚本自动验收外网畅通后放行，`aliyun`/`bwg` CPA 升级等高危变更强制人工确认 |
| **服务升级缺乏确定性与回滚保障** | 依赖一键脚本盲目升级，遇到环境变动或配置冲突无法回滚 | **声明式维护控制平面 (`vps-maint`)**：基于 SQLite 的状态跟踪，强制精确版本/镜像 SHA-256 Pin，执行前核对事实指纹（Fingerprint），失败全自动原子回滚 |
| **AI 网关与多账号并发“429 迷局”** | 客户端返回 429，分不清是本机限流、Nginx 限制、队列超时还是上游封禁 | **四层 429 智能故障归因**：结合请求等待预算与访问日志，按层定位根因；四条物理隔离的 Admission Lane，单模超载不波及全局 |
| **高价值 OAuth 账号封号连带风险** | 测试新模型或突发流量导致唯一 ChatGPT/Claude/Gemini 账号被全局封禁 | **零停机可逆账号隔离（Quarantine）**：一键将高危账号从可路由目录中安全隔离，保留凭据且无需重启服务，杜绝无节制重试引发连带风险 |
| **多任务 Crontab 冲突与被冲刷** | 自动化运维脚本互相打架，或第三方脚本重写 crontab 导致定时任务丢失 | **系统级分布式排他锁 + `/etc/cron.d/`**：统一持有 `/run/vps-ssh-launcher-maintenance.lock` 互斥锁，定时任务独立落盘，免疫配置重写 |

---

## 🏛️ 三大核心能力架构

```text
+---------------------------------------------------------------------------------+
|                         Local Host (Windows / Linux)                            |
|                                                                                 |
|  +-----------------------+  +-------------------------+  +-------------------+  |
|  |  Universal Launcher   |  |   Declarative Control   |  |   CPA Gateway     |  |
|  |                       |  |   Plane (vps-maint)     |  |   Guardrails      |  |
|  |  • run.cmd            |  |  • Inventory (Readonly) |  |  • 429 Triage     |  |
|  |  • connect.ps1        |  |  • Plan (Fingerprint)   |  |  • Risk Audit     |  |
|  |  • -CommandFile       |  |  • Apply (Pin/Rollback) |  |  • Lane Admission |  |
|  |  • -RunAll (Safe)     |  |  • Receipts (SQLite)    |  |  • Quarantine     |  |
|  +-----------+-----------+  +------------+------------+  +---------+---------+  |
|              |                           |                         |            |
|              +---------------------------+-------------------------+            |
|                                          |                                      |
|                       Local Auth: %APPDATA%/target.json                         |
|                       Paramiko 5.x / SOCKS5 / SSH Agent                         |
+------------------------------------------+--------------------------------------+
                                           |  Encrypted SSH (Base64/Chunked)
                                           v
+---------------------------------------------------------------------------------+
|                              Remote Linux VPS                                   |
|                                                                                 |
|    [ Unified Maintenance Lock: /run/vps-ssh-launcher-maintenance.lock (flock) ] |
|                                                                                 |
|  +---------------------------+  +---------------------+  +-------------------+  |
|  | Core Services             |  | AI Gateway (CPA)    |  | Scheduled Tasks   |  |
|  | • Xray / sing-box         |  | • Nginx (TLS 8443)  |  | (/etc/cron.d/)    |  |
|  | • Docker Compose Stacks   |  | • Admission (8318)  |  | • Kernel Updates  |  |
|  | • v2ray-agent (Pinned)    |  | • CPA Daemon (8317) |  | • Monthly Apt     |  |
|  +---------------------------+  +---------------------+  +-------------------+  |
+---------------------------------------------------------------------------------+
```

### 模块边界与功能落地矩阵

SSH 核心按职责拆分；现有命令、退出码和 `ssh_tool.py` 入口保持兼容。
新增代码直接使用所属能力模块，`cli.py` 中的公开函数重导出用于兼容已有 Python 调用方。
包初始化只加载共享契约，调用 `main()` 时才加载 CLI。
launcher 单测按模块落位：`test_config.py` / `test_connection.py` / `test_execution.py` /
`test_batch.py` 对应四个能力模块，`test_ssh_tool.py` 只保留 CLI 解析、`main()` 与兼容
导入面，共享替身与 patch 助手在 `tests/launcher_fakes.py`；新增测试写入对应文件。

| 落点 | 职责 | 增删功能时的对应验证 |
| --- | --- | --- |
| `vps_ssh_launcher/contracts.py` | 默认值、退出码、远端客户端协议 | 检查所有消费者及兼容性 |
| `vps_ssh_launcher/config.py` | 本地配置、profile 选择、认证优先级 | 配置错误、CLI 覆盖、相对密钥路径 |
| `vps_ssh_launcher/connection.py` | SSH 生命周期、主机密钥、连接重试 | 严格信任、失败清理、只重试瞬时网络错误 |
| `vps_ssh_launcher/socks5.py` | 独立的 SOCKS5 CONNECT 握手与失败清理 | IPv4/IPv6/域名、截断响应、SSH 字节流对齐 |
| `vps_ssh_launcher/safe_files.py` | 私有原子文件原语（维护状态与收据落盘） | `tests/test_safe_files.py` 的原子写与替换 |
| `vps_ssh_launcher/execution.py` | 命令提交、stdout/stderr 排空、超时与捕获上限 | 双流、UTF-8 分段、空闲/总超时、关闭通道 |
| `vps_ssh_launcher/batch.py` | 只读准入、并发上限、逐主机结果与汇总 | 写命令拒绝、输出限额、失败分类、稳定汇总 |
| `vps_ssh_launcher/cli.py` | 参数解析、动作分派、终端错误与退出码 | 命令行兼容、入口错误映射 |
| `vps_ssh_launcher/windows_acl.py` | Windows 本机凭据文件的 DACL 检查与收紧 | ACL 拒绝、继承权限收敛、公开目标加载 |
| `vps_ssh_launcher/windows_ctypes.py` | 延迟加载 Windows ctypes API，保持 Linux 配置入口可导入 | 跨平台导入、原生 ACL 调用、错误映射 |
| `vps_ssh_launcher/platform_utils.py` / `scripts/audit_cli.py` | 共享终端编码降级适配；远端脚本不依赖该层 | CP936 报告不中断、CLI 兼容、脚本可独立导入 |
| `vps_ssh_launcher/maintenance_cli.py` | `vps-maint` 参数、动作分派、结果输出与 apply 入口锁 | `tests/test_maintenance.py` 的 CLI 流程 |
| `vps_ssh_launcher/maintenance/commands.py` | 维护命令共享的策略、目标配置、真实 SSH opt-in 准入与退出码常量 | policy/profile 范围、target 缺失、integration 前置拒绝 |
| `vps_ssh_launcher/maintenance/apply.py` | apply 编排：结果判定、busy 对账、attempt 记账与中断收据 | `tests/test_maintenance.py` 的 apply 状态机 |
| `vps_ssh_launcher/maintenance/workflow.py` | 复核单台主机计划、执行 adapter 并逐步落盘 | 连接失败、结果标记、adapter 中断与客户端关闭 |
| `vps_ssh_launcher/maintenance/` | 策略、inventory、计划、状态、adapter、收据与无人值守约束 | `tests/test_maintenance.py` 中对应资源的计划/执行/回滚 |
| `vps_ssh_launcher/maintenance/resources.py` | 统一登记资源的 pin 校验、升级计划和命令构建 | 新增/删除资源的配置→计划→执行联动 |
| `vps_ssh_launcher/maintenance/fingerprint.py` | 规范 JSON 与 inventory 身份指纹，不依赖 SSH | volatile telemetry 不改变身份；监听器变化须重建计划 |
| `vps_ssh_launcher/maintenance/planner.py` / `transitions.py` / `models.py` | 计划构建、状态转换与状态契约 | profile 范围、未知状态拒绝、终态单调推进 |
| `vps_ssh_launcher/maintenance/state.py` / `state_store.py` / `state_codec.py` | 计划持久化 facade、SQLite 私有存储与 JSON/行校验 | 历史计划兼容、状态回退拒绝、私有数据库 |
| `vps_ssh_launcher/maintenance/state_automation.py` | 自动化尝试账本、远端启动标记、忙碌恢复与退款 | attempt 记账、并发忙碌恢复、收据状态 |
| `vps_ssh_launcher/maintenance/inventory_protocol.py` | 固定远端探针命令、事实白名单与有界解析 | 探针输出、未知字段丢弃、事实指纹边界 |
| `vps_ssh_launcher/maintenance/xray.py` / `docker.py` | 各资源的 pin schema、升级判断、命令与回滚 | 对应资源的计划、执行、失败恢复 |
| `vps_ssh_launcher/maintenance/pins.py` / `adapters.py` | 共享 pin 校验 / 注册表分派与结果判定 | 未注册资源拒绝、成功/回滚标记 |
| `scripts/cpa_bwg_guardrails.ps1` | CPA 参数准入、模板加载、哈希与投影、动作分派 | PowerShell 加载、源码漂移、原参数行为 |
| `scripts/remote/cpa-guardrail-*.sh` | doctor、apply、路径轮换、OAuth 停用与隔离/恢复模板 | Bash 语法、模板加载、对应操作的 fixture |
| `scripts/launcher_transport.py` | 审计工具共享的本地自举传输：argv 预算、payload 编码与 `ssh_tool.py` 调用顺序 | 预算超限在本地失败、两种编码形状、被投影到主机的运行时不得导入本层 |
| `scripts/dependency_audit.py` | 快照门禁解释器实际安装的包并审计（`pip-audit --no-deps`）；排除 pip/setuptools/wheel 与本仓 editable | `-RunDependencyAudit` 覆盖 dev 与传递依赖，不只是 `requirements.txt` |
| `scripts/lib/project_environment.ps1` | Windows 进程环境、Python 解析、用户数据根目录（`Get-LauncherUserDataRoot` / `Resolve-LauncherUserDataPath`）与共享远程传输 | `test_launcher_user_data.py` 的路径一致性、`test_ci_meta.py` 的传输契约 |
| `scripts/` 与 `scripts/remote/` | 本地运维入口和按字节部署的远端运行时 | `tests/` 对应领域测试、投影清单和回滚 |

### 工作树行尾（回归实测）

`core.autocrlf=true` 在这个 Windows 检出上会把部分 `eol=lf` 文件写成 CRLF。**不要**据此改 `.gitattributes`：

- `Path.read_text()` 与 `git show` 都做 universal-newline 转换，所以文档/测试里的多行字符串断言不受影响；
- 受字节影响的只有直接读字节的路径（投影、`sha256sum`），而它们本来就会 LF 归一或重新检出；
- 本地若要让工作树与属性一致，逐文件 `git checkout -- <path>` 即可，**不会**产生内容 diff。

依赖方向为 `CLI/维护入口 -> 能力模块 -> contracts`；维护领域直接调用配置、连接和
执行模块。能力模块不导入 CLI，配置模块不建立 SSH 连接；Windows ACL 模块不依赖配置
语义，配置层保留兼容重导出。新增业务调用优先使用已有
公开接口；跨功能调用配置能力使用 `resolve_auth_for_entry()` 和 `coerce_port()`。
该依赖方向由 `tests/test_ci_meta.py` 的结构契约测试锁定。

功能增删遵循现有路径：

1. SSH 功能在对应能力模块实现，只有新增用户选项或动作时才改 CLI；沿原入口补充行为测试。
2. 新增维护资源按 `maintenance/resources.py` 文件头注释的四步走：资源模块实现
   `normalize_pin()` / `plan_upgrade()` / `build_from_pin()` → 注册表 `ResourceSpec` →
   `maintenance/inventory_protocol.py` 探针 facts → 计划/执行/回滚测试。
   config、planner 和 adapter 从同一注册表分派，不再分别维护资源分支或名单。
   远端写入需有版本或 hash pin、备份、结果复验与回滚；未知资源保持拒绝执行。
3. 删除维护资源先清理本机策略和调度中的引用，保留历史 SQLite 计划的读取与终态拒绝逻辑；
   删除本地入口不代表已卸载远端 cron、service 或 wrapper，远端卸载需独立授权。
4. CPA 文件按源码哈希投影。拆分远端文件时必须一起更新投影清单、部署目的路径、导入、
   doctor 哈希检查与回滚；本地重构不自动部署到 VPS。
   `cpa-guardrail-*.sh` 是由 PowerShell 加载并替换占位符的命令模板，不能直接当部署脚本运行。
   新增模板须登记入口的 `$guardrailTemplates` 并加入加载器参数集合；该表自动纳入
   Apply 的干净源码检查与准备期间的哈希漂移检查。缺失或空模板阻断准备。
   模板文件保持 LF；原入口、严格 doctor、五个远端写入开关及逐台授权语义保持不变。
5. Python 子包仅在 `vps_ssh_launcher/` 下扩展，由 `pyproject.toml` 限定包名前缀自动发现；
   子包须有 `__init__.py`，构建 wheel 后核对模块及入口完整性。测试统一放在 `tests/` 目录
   （pytest `testpaths = ["tests"]` 只收集该目录，天然排除独立上游 checkout）。
   保持 `scripts/run_gates.ps1` 与 CI 的检查范围一致。
6. 新的 PowerShell wrapper 复用 `scripts/lib/` 下的用户数据路径、远程传输、TLS 与防火墙共享
   契约，不自写重复实现。任何 target/policy/known_hosts/运行日志路径都从
   `Get-LauncherUserDataRoot` 或 `Resolve-LauncherUserDataPath` 派生，不自行拼接
   `$env:APPDATA`/`$env:LOCALAPPDATA`（该规则必须与 Python `config.app_config_dir()` 一致）；
   `scripts/lib/project_environment.ps1` 的
   `Invoke-LauncherRemoteCommand` 已内置 CRLF 归一、base64 单发、超限分块临时文件
   传输与可选超时（行为契约见 `tests/test_ci_meta.py`）。不得把 heredoc 塞回
   `lib/`，否则 `$remoteCommand` 与宿主函数的注入语义会混淆。
7. 新增 `vps-maint` 子命令时，在 `maintenance_cli.py` 登记 parser 与动作适配；共用策略、
   target 和 integration 准入放 `maintenance/commands.py`；远端事务仍在
   `maintenance/workflow.py`，状态转换用 `maintenance.transitions.updated_plan()`；
   退出码沿用入口文件
   头声明。流程测试进 `tests/test_maintenance.py`。
8. 新增本地运维/审计工具放 `scripts/<域>_<名>.py` 并配对 `tests/test_<域>_<名>.py`；
   审计输出复用 `scripts/audit_cli.py`，不复制终端编码适配。需要把自身投送到远端执行的
   工具复用 `scripts/launcher_transport.py`（argv 预算、payload 编码、`ssh_tool.py` 参数
   顺序），不要另写一份。远端运行时不得导入这两个本地层；Ruff/Bandit 与 pytest 清单自动
   纳入该目录，无需改门禁或 `pyproject.toml`。被字节投影到主机的脚本（如
   `cpa_status.py`）必须在函数内延迟导入该层，模块级导入会让主机端启动即失败。
9. 测试优先行为断言。对 `.ps1`/sh 的源码字符串断言（`assertIn` on `read_text()`）
   只有在该切片无法用行为证明时才接受，且必须与至少一条行为断言配对——直接执行
   片段、用 `Invoke-LauncherRemoteCommand`/`ssh_tool.py` stub 或跑真实入口。只锁字面量
   的断言会在重构时误报、在回归时漏报，`tests/test_cpa_guardrails_script.py` 的
   `pwsh`/`subprocess` 同伴测试是现成样板。

### 覆盖率与慢测试（opt-in）

全量门禁不默认跑覆盖率：本仓套件以契约测试为主，行覆盖率的绝对值不构成通过判据。
当前基线（2026-11-14，Windows）：`vps_ssh_launcher` 约 91%（当日补测前为 84%），缺口集中在
仅 POSIX 可达的权限分支（chmod/flock/symlink）与 Windows ctypes 惰性加载。新增代码若落在已覆盖模块里，
先跑一次 `-RunCoverage` 看新分支是否被行为测试碰到，再决定要不要补测试。
需要“哪些分支没被任何行为测试碰到”的证据时：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File scripts/run_gates.ps1 -Profile Full -RunCoverage
```

它只追加 `--cov=vps_ssh_launcher --cov=scripts` 与 `term-missing` 报告，不设阈值、不阻断。
慢测试按需用 `pytest -q --durations=15 --durations-min=3` 定位（当前最长单例约 11s，全量约 4.5 分钟）；
Full gate 可按需用 `-RunParallel` 启用 xdist；worker 使用独立 TEMP。普通并行门禁只运行一次；需要等价性证据时追加 `-ProveParallel`。

### 后续维护优先级

以下工作有明确的结构证据，但会触及远端单文件投影、哈希或安装身份，须作为独立切片
审批与验证；当前本地规范化不把它们误报为已完成：

1. `scripts/remote/cpa-admission.py` 目前仍是一个数千行的单文件运行时。拆分前须先设计
   package staging、import、integrity check、unit `ExecStart` 和 rollback 的同一事务，
   使现有单体入口仍可作为兼容 facade；每拆一次都需验证远端 hash/doctor 合同。
2. `scripts/remote/cpa_policy.py`、`cpa-health.py` 与其大型测试同样优先按纯规则、I/O
   适配和 CLI 分层，避免在同一改版同时改变语义与部署协议。
3. `scripts/proxy_hardening_drift.ps1` / `proxy_lane_acceptance.ps1` 的远端 Bash heredoc
   可按只读车道拆分，但必须保持 `HARDENING_DRIFT=NONE|<lane,...>`、退出 3 和恢复
   dispatcher 的公开合同；只做本地文件拆分不足以证明主机执行等价。

核心变更运行一次完整本地门禁；普通文档或 script 使用受影响的最低充分验证。
门禁只有本次显式传入 `-RunIntegration` 才启用真实 SSH，并在结束或失败时恢复进程环境；
直接运行 integration 测试仍使用其环境变量 opt-in。

---

## ⚡ 快速上手

```powershell
.\run.cmd
```

首次运行会在 `%APPDATA%\vps-ssh-launcher\target.json` 自动创建配置模板并退出。填写真实主机信息后再次运行：

```powershell
# 连通性探测
.\run.cmd -Profile example

# 执行远端单行命令
.\run.cmd -Profile example -Command "uname -a"
```

> [!NOTE]
> `run.cmd` 是 `connect.cmd` 的短别名；底层端到端调用链为：
> ```text
> run.cmd -> connect.cmd -> connect.ps1 -> ssh_tool.py -> vps_ssh_launcher/cli.py
> ```

### 告别 Windows 引号与转义地狱：`-CommandFile`

复杂命令不要直接放进 cmd 参数。先把远端 Shell 命令写入 UTF-8 文件，再传文件路径；
文件内容可包含管道、`&&`、多层引号和多行脚本，cmd 转发链只需处理简单路径，由内置 Base64/分块传输引擎无损直达远端：

```powershell
@'
printf '%s\n' "quoted" | grep quoted && echo 'done'
'@ | Set-Content -LiteralPath .\remote-command.sh -Encoding utf8NoBOM

.\run.cmd -Profile example -CommandFile .\remote-command.sh
```

直接使用 `connect.ps1` 时也可传 `-CommandFile <路径>`；`-CommandFile` 与 `-Command` 互斥。简单单行命令仍可直接使用 `-Command`。

### 超时机制与长命令保护

- `--command-timeout <秒>`（默认 `60`）：idle 超时控制。命令提交阶段受此限制，开始输出后按“无输出空闲”计时，有输出自动续期；`0` 表示禁用。
- `--command-hard-timeout <秒>`（默认 `0`）：从命令提交开始计算的绝对上限；`0` 表示禁用。
- 静默长命令（如慢模型生成、漫长编译）必须显式调大或置 `0`，否则 60 秒即被本地掐断。

---

## ⚙️ 配置与安全模型

### 查找顺序与物理隔离

1. `%APPDATA%\vps-ssh-launcher\target.json`（**主真源**，免除误提 Git 风险）
2. 仓库根 `target.json`（仅保留旧版兼容）

### 配置文件示例 (`target.json`)

```json
{
  "profiles": {
    "example": {
      "host": "YOUR_VPS_IP",
      "port": 22,
      "user": "root",
      "password_env": "VPS_EXAMPLE_PASSWORD",
      "socks5": "127.0.0.1:10808"
    }
  },
  "default": "example"
}
```

### 凭据与安全规范

> [!IMPORTANT]
> 严禁在代码、日志、文档或 Pull Request 中提交或记录真实 `target.json`、明文密码、私钥文件、Token、订阅地址或包含敏感回显的控制台日志。

- **多重认证支持**：支持环境变量 `password_env`、本地 `password`、私钥路径 `key`、运行时 `-Key` 及 `-AllowAgent`（SSH Agent 代理）。运行时指定参数优先级高于配置文件。相对密钥路径按配置文件所在目录解析。
- **管道安全输入**：支持 `--password-stdin`，从 stdin 读取一行密码，彻底避免明文密码出现在系统进程列表中。
- **SOCKS5 隧道集成**：支持 `socks5` 字段（如 `"127.0.0.1:10808"` 或 `{"host": "::1", "port": 1080}`）。配置后 SSH 连接底层通过 SOCKS5 代理打通，主机密钥比对与 `known_hosts` 仍严格绑定真实目的地址。Python CLI 支持 `--socks5 <host:port>` 与 `--no-socks5` 互斥参数，可在单次命令中覆盖 profile 的代理设置或临时强制直连。
- **SSH 跳板（jump host）**：profile 支持 `jump` 字段，值必须是同一 `target.json` 内的另一个 profile 名（如 `"jump": "bwg"`）。配置后该 profile 的 SSH 连接经跳板 profile 的 `direct-tcpip` 通道转发，跳板腿使用跳板 profile 自己的凭据与严格主机密钥校验，目标腿仍绑定目标自己的身份与凭据；`jump` 与 `socks5` 互斥，跳板链禁止成环（`a→b→a` 拒绝）。Python CLI 支持 `--jump <profile>` 与 `--no-jump` 互斥参数，可在单次命令中换跳板或临时强制直连；`--run-all`（batch）与 `vps-maint` inventory/apply 自动继承 profile 的 `jump` 设置。逐机差异（如某台机器对同一 profile 需要跳板、另一台直连）落在各自的运行态 `target.json`，仓库不保存该文件。
- **主机密钥校验**：CLI 与 `connect.ps1` 默认采用严格校验，拒绝未知或已变更的主机密钥；只有显式使用 `--allow-unknown-host-key` / `-AllowUnknownHostKey` 才启用 TOFU，首次接受的密钥写入用户目录的 `known_hosts`，以后密钥变动仍 Fail-Closed 拒连。
- **本机配置私密性**：加载用户目录或旧版仓库中的 `target.json` 时会核验本机读取权限；Windows 上必要时收敛父目录继承的宽读 ACL，仍不能安全私密化时拒绝加载。非默认端口的主机密钥使用标准 `[host]:port` 形式持久化，旧的 host-only 记录仍可继承，但不会静默放宽已固定的主机身份。

---

## 📋 命令行参数与退出码

### 常用 CLI 参数一览

| 参数 | 行为 |
|---|---|
| `-Config <path>` | 指定配置文件 |
| `-Profile <name>` | 选择 profile |
| `-Command <text>` | 执行远端命令；省略时只检查连接 |
| `-CommandFile <path>` | 从本地 UTF-8 文件提交远端 Shell，规避 Windows 引号转义冲突 |
| `-CommandTimeout <seconds>` | idle timeout，默认 `60`，`0` 表示禁用 |
| `-CommandHardTimeout <seconds>` | 绝对 timeout，默认 `0` 表示禁用 |
| `-Key <path>` | 使用指定私钥 |
| `--password-stdin` | 从 stdin 读取一行 SSH 密码，避免密码出现在进程列表；优先使用此方式 |
| `-AllowAgent` | 使用 SSH Agent |
| `-StrictHostKeyChecking` | 显式要求严格校验；默认已启用。与 `-AllowUnknownHostKey` 互斥 |
| `-AllowUnknownHostKey` | 显式启用 TOFU，仅在首次连接时记录未知密钥；后续密钥变化 fail-closed |
| `-RunAll` | 并发执行所有 profile；实现层只接受白名单诊断命令，写入与变更操作拒绝执行 |
| `-AllowGlobalBootstrap` | 明确允许向非隔离 Python 安装依赖 |
| `-Verbose` | 输出调试日志 |

### 标准化退出码

| 退出码 | 含义说明 | 处置方向 |
|:---:|---|---|
| `0` | 成功完成 (Success) | 正常结束 |
| `1` | SSH 鉴权失败 / 认证错误 | 检查密码、私钥、SSH Agent 或远端权限 |
| `2` | 本地配置解析错误 (Config Error) | 检查 `target.json` 语法、缺少 Profile 或字段类型 |
| `3` | 连接超时 (Connect Timeout) | 检查网络连通性、安全组/防火墙或 SOCKS5 代理状态 |
| `4` | 底层网络错误 (Network Error) | 检查 DNS 解析、端口监听或路由不可达 |
| `5` | 本地命令驱动 / 远端超时 / 内部错误 | 检查空闲超时配额或本地驱动管道 |
| `0-255` | 远端命令原生退出码 | SSH 建连成功后，`run` 会原样透传远端命令退出码 |

SSH 建连成功后，`run` 会原样返回远端退出码 `0-255`。`-RunAll` 会按 profile 输出结果与失败分类，并以最大退出码作为进程退出码。注意 `-RunAll` 的聚合退出码混合了两个命名空间：本地类别码 `1-5`（认证/配置/超时等）与远端命令码 `0-255`，按最大值返回，因此本地网络错误（`4`）可能被更大的远端码掩盖；需要区分时逐 profile 看失败分类输出。

单机 `run` 会增量输出 stdout/stderr，长命令不再等到退出后一次性回显；`-RunAll` 为保持各 profile 输出不交错，会在内存中按流最多保留 64K 字符，超出部分继续排空但不再累积。即使启用 `-Verbose`，远端命令正文也不会写入调试日志。

### 安全并发诊断：`-RunAll` 白名单机制

`-RunAll` 的固定诊断命令为 `uptime`、`uname`/`uname -a`、`df`/`df -h`/`df -Pk`、
`free`/`free -h`/`free -m`、`hostname`、`id`、`whoami`、`pwd`、`true`、`test`、
`ss -ltn`/`ss -ltnp`、`ps aux`、`docker ps`/`docker images`/`docker version`；另允许
`systemctl cat|is-active|is-enabled|show|status <literal-unit...>`。其他命令即使可读也应
通过单机 `run` 执行，避免多用途命令的写入参数绕过批量边界。

---

## 🐍 环境要求与运行时解析

### 解释器解析优先级

1. `VPS_SSH_LAUNCHER_PYTHON`
2. `.venv\Scripts\python.exe`
3. PATH 中的 `python`

### PowerShell 7+ 强制约束

`connect.cmd` 要求 PowerShell 7；可用 `VPS_SSH_LAUNCHER_POWERSHELL` 指定已批准的启动器，不再静默回退到 Windows PowerShell 5.1。共用的 Windows 环境与 Python 解析位于 `scripts/lib/project_environment.ps1`。

### Paramiko 5.x 现代 SSH 核心

如果缺少 Paramiko，或现有版本与 `requirements-runtime.lock` 中唯一的精确 pin 不一致，`connect.ps1` 只会在隔离环境中按该锁文件安装或升级。命中全局 Python 时默认拒绝，除非显式传 `-AllowGlobalBootstrap`。探针通过的版本会缓存在配置目录的 `paramiko-probe.cache`（键含解释器身份、运行时锁戳与 Paramiko 发行目录存在性），避免每次调用都额外启动一个 Python 进程；任何不一致都会重新执行探针，缓存不会绕过安装或升级路径。

运行时依赖固定在已验证的 Paramiko 5.x；完整依赖和发行文件哈希见 `requirements-runtime.lock`。该主版本移除了不安全的 RSA/SHA-1 签名及部分旧密钥、KEX 和 GSSAPI 兼容路径；仍依赖这些算法的旧主机应先升级 SSH 配置，不通过降级客户端恢复连接。真实主机的密钥和算法兼容性需单独验收。

## 开发与验证

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements-dev.lock
.\.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
```

`requirements-dev.lock` is generated from `pyproject.toml` and
`requirements-dev.in`. Refresh it with
`uv pip compile pyproject.toml requirements-dev.in --all-extras --universal
--generate-hashes --output-file requirements-dev.lock` when dependency
declarations change. Keep the default annotations: they are what makes a
refreshed lock reviewable against the declarations that pulled each pin in. Refresh the runtime lock with
`uv pip compile pyproject.toml --universal --generate-hashes
--output-file requirements-runtime.lock`.

根目录的 `requirements.txt` 仅作为旧版 `pip install -r` 入口，转发到带哈希的
`requirements-runtime.lock`；新的可复现安装应直接使用对应的 lock 文件。

快速反馈时只运行本次受影响的测试，例如：

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_cpa_admission.py
```

默认 Full 已运行全量 pytest；若后续会运行该门禁，不要先单独运行全量 pytest -q。

统一本地门禁：

```powershell
.\scripts\run_gates.ps1
```

默认 profile 是 `Auto`：按 `git diff` 选档——触及 `vps_ssh_launcher/`、`scripts/`、入口脚本、`pyproject.toml` 或 CI 工作流即等同 `Full`；纯测试/文档改动走 `Focused`；文档-only 只跑 `git diff --check` 与 `scripts/check_docs.py`；工作树无改动且无未推送提交时报告 `NoChanges`，不重复运行完整门禁（未推送提交按同一规则选档）；任何未识别路径一律按 `Full` 处理。`-Profile Full` 仍可显式指定。

`Full` 只执行一次必要证明，按 fail-fast 排序：catalog 一致性检查（`contract:catalog`，排最前）、安装后导入、Bandit、Ruff lint/format、Mypy，最后 pytest（`Resolve-TestLanePlan` 始终把测试腿收尾执行，便宜的静态问题在秒级暴露而不是烧完整个 suite）。它覆盖 `vps_ssh_launcher/` 的真实实现，不重复运行同一组 unittest，也不重复叠加第二套类型检查器。使用 `-RunParallel` 时 pytest 只跑一次并行 suite；只有显式追加 `-ProveParallel` 才会再跑一次串行复核。门禁也覆盖 `scripts/`（含 `scripts/remote/` 远端运行时）：它们进 Ruff check / Bandit（`hotspot:bandit-scripts` 只对 Medium 及以上失败，因为该目录的 Low 发现是"shell 出去调本地二进制 + 在一次性 fixture 上断言"的结构性产物）；`ruff format --check` 覆盖 scripts 全树，mypy 只覆盖顶层脚本，原因见 `scripts/run_gates.ps1` 内注释。

pytest 的测试清单只在 `pyproject.toml` 维护；静态门禁自动发现 `tests/` 下的测试模块，现有测试核对两者范围一致。`scripts/` 不再同时作为单文件和目录重复传入检查器；Mypy 使用 `--explicit-package-bases` 统一导入路径，无需为流式验收脚本另设排除。PowerShell 语法检查在一个进程中解析所有维护脚本。

CI 将静态门禁在一个组合中运行一次。Runtime 在 Windows/Linux 的 Python 3.11 组合运行完整 suite 并使用 `-RunParallel`；Python 3.13 组合运行核心 launcher 兼容性 smoke，覆盖配置、连接、执行和 CLI 入口，避免重复支付两套完整 suite 的成本。需要单独选择范围时可使用 `-FullScope Static` 或 `-FullScope Runtime`；本地默认 `FullScope All`。

在删除被安全策略阻断的宿主上（例如本机注入的 safe-delete shim），每个临时目录清理都会耗满 `conftest.py` 的预算，把测试步从几分钟拖到十几分钟，并在 `faulthandler_timeout` 处反复 dump 栈。可显式降低预算换墙钟时间，**断言与覆盖面完全不变**：

```powershell
$env:VPS_SSH_LAUNCHER_TEMP_CLEANUP_BUDGET_SECONDS = "0.5"
.\scripts\run_gates.ps1
```

超时被泄漏的临时目录会在 session 结束时列名，不影响测试结论。

日常修改可先按文件范围运行 `Focused` profile；它会运行指定的测试，以及 Ruff lint（`ruff check`）、Ruff 格式检查（`ruff format --check`）和 Mypy，不运行 Bandit、依赖审计或真实 SSH：

```powershell
.\scripts\run_gates.ps1 `
  -Profile Focused `
  -FocusPath tests/test_cpa_admission.py,scripts/remote/cpa-admission.py
```

`-FocusPath` 可以是 Python 文件或目录。修改源码时请把对应测试显式列入同一命令；单个 `test_*.py` 只运行显式文件。修改 `tests/conftest.py` 或其他测试支持模块时，Focused 会自动扩大为 `pytest tests`，以覆盖收集器和 fixture 影响。只传源码时，Focused 仍执行 Ruff、格式和 Mypy 静态检查。

跑 Full 前可先做秒级预检，把格式漂移、lint 回归和受影响测试的低级失误挡在整条门禁链之前，而不是烧完一轮 4–6 分钟的 Full 才发现：

```powershell
.\scripts\precheck.ps1
```

它只对工作树实际改动的文件运行门禁的最便宜子集：静态腿（`ruff check` / `ruff format --check` / `mypy`）只查改动的 Python 文件；pytest 目标是改动的测试文件加上按文件名词干映射到的 `tests/test_*<stem>*.py`，改到 `tests/conftest.py` 等支持模块时自动扩大为整个 `tests` 树。词干映射刻意朴素，盲区用 `-Tests` 显式补充（例如 `cpa_*_guardrails.ps1` 的测试名是 `test_cpa_guardrails_script.py`，映射不到）。判定只认打印的 `PRECHECK_RESULT=` / `PRECHECK_EXIT=` 标记——输出过管道会丢退出码。预检是过滤器不是门禁，不替代 `run_gates.ps1` 的腿序与 receipt。

### 更快地跑同一条 Full

Full 的墙钟几乎全在 pytest 上：静态腿合计约 4 秒，测试套件约 4–5 分钟，而套件里的 457 次子进程调用占掉约 226 秒。要压缩的是这一段，不是删掉门禁层。

```powershell
.\scripts\run_gates.ps1 -Profile Full -RunParallel
```

默认 4 个工作进程（`-MaxWorkers` 可调，2–32），分发单位是 `--dist loadfile`：测试文件之间不共享内存状态，文件内部才共享 fixture。并行只改变执行方式，不改变断言。

普通并行门禁只运行一次 suite。需要证明与串行等价时显式追加 `-ProveParallel`：`test` 并行跑一次，`test:serial-recheck` 再按单进程跑同一套件，并比对 passed/failed/skipped/errors 等整测试结果。`test:parallel-proof` 是这条串行复核产生的证明收据概念，不会再重复执行第三次完整套件；subtest 断言数可以不同，但整测试结果必须一致。

两条腿全过后结果记到 `outputs/gates/receipts/parallel-proof.json`。之后同一棵树会复用匹配的 test receipt；显式使用 `-ProveParallel` 时，已有 proof receipt 会跳过串行复核。普通 `-RunParallel` 不要求 proof receipt：

```powershell
.\scripts\run_gates.ps1 -Profile Full -RunParallel -ProveParallel -ReuseReceipts
```

`-RunParallel` 是请求而非承诺：解释器里没有 `pytest-xdist` 时自动退回串行，不改变门禁结论。并行运行会给每个 worker 独立 TEMP（`outputs/gates/tmp/run-<id>/<worker>`，收尾删除）；每次 gate 都使用新的 run 目录，旧 worker 的延迟清理不会与新一轮冲突。

### 复用同一份门禁证据

Full 会把测试腿和 Linux 文件系统基线腿结果记成回执，放在 `outputs/gates/receipts/*.json`（本机机器状态，不进版本库）；其他静态腿每次按当前树重新执行。回执只在两件事同时成立时被复用：仓库文件内容树哈希一致，且门禁解释器的运行时指纹与发行包集合一致。改任何文件、切换 Python/平台或升级任何工具都会让回执失效，不会出现"旧证据为新树作保"。

只有依赖文件变化或供应链复核时追加：

```powershell
.\scripts\run_gates.ps1 -RunDependencyAudit
```

这会额外执行 `pip check` 与 `scripts/dependency_audit.py`（对门禁解释器里实际安装的包做审计，含 dev extra 与传递依赖；`pip`/`setuptools`/`wheel` 与本仓 editable 自身排除在外），要求隔离项目 Python。常规 CI 只在静态组合执行依赖审计；Runtime 兼容性矩阵在 Windows/Ubuntu 的 Python 3.11 组合运行完整 suite，在 Python 3.13 组合运行 launcher 核心兼容性 smoke。

## 真实 SSH 集成

默认测试会跳过真实 SSH。显式验收时：

```powershell
$env:VPS_SSH_LAUNCHER_RUN_INTEGRATION = "1"
$env:VPS_SSH_LAUNCHER_INTEGRATION_CONFIG = "$env:APPDATA\vps-ssh-launcher\target.json"
$env:VPS_SSH_LAUNCHER_INTEGRATION_PROFILE = "example"
.\.venv\Scripts\python.exe -m pytest -q tests/test_integration_real_ssh.py
```

也可以通过统一入口传入集成参数：

```powershell
.\scripts\run_gates.ps1 `
  -Profile Integration `
  -RunIntegration `
  -IntegrationConfig "$env:APPDATA\vps-ssh-launcher\target.json" `
  -IntegrationProfile "example"
```

`Integration` profile 只运行 `test_integration_real_ssh.py`；完整本地门禁由普通 CI 负责，避免在真实 SSH workflow 中重复执行。GitHub Actions 的真实 SSH workflow 只运行固定的无副作用 round-trip，不接受自定义远端命令。启用前必须在 `vps-production` Environment 中配置 required reviewer，以及 `VPS_SSH_LAUNCHER_INTEGRATION_TARGET_JSON` 和经过带外核验的 `VPS_SSH_LAUNCHER_INTEGRATION_KNOWN_HOSTS` 两个 environment secrets。临时 runner 强制严格 host-key 校验。

Integration round-trip 的远端命令固定为 `printf vps-ssh-launcher-integration`；该入口没有自定义远端命令参数，避免把集成验收误用为批量远端 Shell 执行器。

真实 SSH、主机在线状态和远端服务效果是独立验收层；本地 gate 通过不能外推为 live accepted。

---

## 🎯 声明式 VPS 维护控制平面 (`vps-maint`)

针对传统运维中“一键脚本盲目执行、无法审计、不可回滚”的痼疾，`vps-maint` 确立了声明式闭环管理：

```text
Policy (TOML) ──> Readonly Inventory ──> Deterministic Plan (SQLite) ──> Controlled Apply ──> Redacted Receipt
```

### 1. 核心流程与标准命令

```powershell
# 1. 从模板复制并初始化本地维护策略
Copy-Item .\maintenance.example.toml "$env:APPDATA\vps-ssh-launcher\maintenance.toml"

# 2. 收集只读资产与环境事实 (Inventory)
$env:VPS_SSH_LAUNCHER_RUN_INTEGRATION = "1"
vps-maint inventory --run-integration --target-config "$env:APPDATA\vps-ssh-launcher\target.json" --output .\inventory.json

# 3. 对比期望状态生成确定性升级计划 (Plan)
vps-maint --config "$env:APPDATA\vps-ssh-launcher\maintenance.toml" plan --inventory-file .\inventory.json

# 4. 查看历史计划与执行状态
vps-maint --config "$env:APPDATA\vps-ssh-launcher\maintenance.toml" history
```

> [!NOTE]
> 真实 inventory 必须显式传入 `--run-integration` 并设置 `$env:VPS_SSH_LAUNCHER_RUN_INTEGRATION = "1"`。CLI 和 `connect.ps1` 默认启用严格 host-key 校验（TOFU 模式需显式指定 `--allow-unknown-host-key` / `-AllowUnknownHostKey`）。状态默认持久化在 `%APPDATA%\vps-ssh-launcher\maintenance.db`（SQLite），收据落盘在 `maintenance-receipts\`；已知格式的密码、私钥和 Token 会在写入前清洗。

### 2. 环境事实指纹防漂移 (Fingerprint Verification)

`vps-maint apply` 默认是 dry-run，即使计划处于 `planned` 状态也不会连接或写入远端。必须同时使用 `--yes --remote-write --run-integration` 并设置 `$env:VPS_SSH_LAUNCHER_RUN_INTEGRATION = "1"`，才会进入单 profile、单主机、串行的远端边界。

执行前会重新收集 inventory 并要求 **Fingerprint 与计划完全一致**：
- **指纹范围**：仅覆盖关键身份 Fact（内核、架构、OS、核心 SHA-256、镜像 Digest、容器清单、监听端口、服务后端、vasma 脚本/源配置哈希和重启要求等）。
- **动态遥测豁免**：磁盘百分比、内存占用等易变遥测不参与指纹计算，良性漂移不会迫使重建计划。
- **防漂移阻断**：若核心身份 Fact 变动，计划立即拒绝执行并要求重新生成，坚决杜绝在未预期环境下执行变更。

### 3. 精准 Pin 与自动回滚保障

- **Xray 核心**：只接受显式版本和 SHA-256 pin，当前通用 adapter 明确只允许 `x86_64/amd64` 的 `Xray-linux-64.zip`；执行下载校验、自动备份、配置测试、重启、状态读回与失败原子回滚。
- **Docker 容器**：非 CPA Docker 只接受绝对 Compose 路径、服务 allowlist 和 image digest pin；执行 Compose config 检查、pull/up、健康度与 digest 读回及失败回滚。
- 任何缺失 pin、fingerprint 漂移、架构不匹配或验证失败均会自动阻断。

升级执行示例（需在策略中配置 `upgrade` 并补齐 pin）：

```powershell
$env:VPS_SSH_LAUNCHER_RUN_INTEGRATION = "1"
vps-maint --config "$env:APPDATA\vps-ssh-launcher\maintenance.toml" plan --live-inventory --run-integration --target-config "$env:APPDATA\vps-ssh-launcher\target.json" --profile bwg --output .\upgrade-plan.json
vps-maint --config "$env:APPDATA\vps-ssh-launcher\maintenance.toml" apply --plan-id <plan-id> --yes --remote-write --run-integration --target-config "$env:APPDATA\vps-ssh-launcher\target.json" --profile bwg
```

### 4. PowerShell 本地计划任务自动化

可安装一个每日 `20:00` 的静默观察任务（仅生成 Plan 与本地日志，不触碰远端 Apply）：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\install_vps_maintenance_task.ps1 -WhatIf
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\install_vps_maintenance_task.ps1
```

若要撤销观察任务：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\install_vps_maintenance_task.ps1 -Remove
```

观察任务每轮在固定路径落一份机器可读台账（RED/GREEN 判定、原因、日志路径、
24h 自然流量审计退出码与 WARN 计数）。S4U 非交互会话无法弹本地通知，该台账
加任务计划程序的非零退出码就是红灯面；交互式手工运行则直接看到抛错：

```text
%LOCALAPPDATA%\vps-ssh-launcher\maintenance-runs\latest-bwg-observe.json
```

bwg 观察轮还会把 CPA 自然流量审计（`cpa_natural_traffic_audit.py --hours 24`：
缓存命中率、SSE p50/p90、车道压力；纯只读观察，其 WARN 行是供人判读的咨询
信号，不改变判定与退出码）追加进当日 `maintenance-runs` 日志。

---

## 🛡️ 生产级 AI 网关防护 (CPA Guardrails)

BWG 上的 CLIProxyAPI (CPA) 经 Nginx TLS 8443 配合高熵随机 capability path 对公网提供 OpenAI 兼容接口。后端服务架构严格分层分流：
- **公网入口**：Nginx (8443) 负责 TLS 终结与前置随机路径鉴权，本地限流拦截返回带 `Retry-After` 的标准 429；
- **准入网关**：`cpa-admission.service` (监听 `127.0.0.1:8318`)，主业务请求必须先经此准入调度；
- **核心容器**：CPA 容器仅绑定本地 `127.0.0.1:8317`，外部无法绕过准入层直达核心。

`scripts/cpa_bwg_guardrails.ps1` 是该主机的统一运维与防线守护脚本（默认只读探测；远端模板真源在 `scripts/remote/cpa-guardrail-*.sh`，不钉行数）。部署架构、路由清单、更新器策略与应急开关详见 [CPA 网关运行手册](docs/runbooks/cpa-gateway.md)。

### 模型可用性与渠道状态一览 (`cpa_status.py`)

只读聚合四个状态面——admission `/healthz` 车道断路器、核心管理 API `auth-files` 每凭据状态/配额/冷却快照、`/var/lib/cpa-admission/*-risk.json` 持久锚、路由清单 model→lane 映射——一次给出"每个模型为什么不可用"的判决行（车道/模型级冷却、配额耗尽、凭据失效、手动 hold），并附 1h 窗口每模型缓存命中率与首字延迟（来自 admission telemetry；token 总量/TPS/费用无无害只读面，边界见脚本头说明，小时级吞吐审计用 `cpa_natural_traffic_audit.py`）。脚本经 ssh_tool 流式自体上机执行，不在远端落盘，从不触碰破坏性的 `usage/queue` 端点：

```powershell
# 每模型可用性 + 渠道健康 + 缓存/首字指标（文本视图）
.\.venv\Scripts\python.exe scripts/cpa_status.py

# 机器可读 JSON
.\.venv\Scripts\python.exe scripts/cpa_status.py --json

# 本机浏览器状态页（127.0.0.1:8642，30s 自动刷新；/json 为原始文档）
.\.venv\Scripts\python.exe scripts/cpa_status.py --serve
```

状态页只绑定 `127.0.0.1`（文档含运维敏感信息且采集路径会拉起 SSH，绝不对外暴露），数据每次刷新经 SSH 实时采集，SSH 抖动时保持最后一份好快照并标注采集错误。

### 1. 四层 429 智能故障归因 (Triage)

在分布式 AI 网关场景中，客户端收到的 `429 Too Many Requests` 可能源自四个完全不同的层级，各层处置方案互斥：
1. **本机客户端限流**：桌面端 / Sidecar 并发超限或未遵守退避窗口；
2. **Nginx 入口速率与连接限制**：未命中白名单或突发过载；
3. **Admission Lane 准入队列限制**：单模型并发达上限（`max_inflight`）或排队超时（120s）；
4. **上游服务商真实熔断**：服务商返回 `Selected model is at capacity`、`429/503` 或账号配额耗尽。

通过 `cpa_failure_triage.py`，结合本地访问日志（`codex_local_access_logs.sqlite`）中的等待预算指纹与远端 doctor 事实，精准区分本地拒绝与上游真实过载：

```powershell
# 只读诊断最近 4 小时的 429 / 慢速根因
.\.venv\Scripts\python.exe scripts/cpa_failure_triage.py --hours 4

# 结合远端 doctor 输出生成 24 小时完整 JSON 归因报告
.\.venv\Scripts\python.exe scripts/cpa_failure_triage.py --hours 24 --doctor outputs/doctor-latest.txt --json
```

详细判别表与闭环调优见 [故障归因与调优手册](docs/runbooks/cpa-failure-triage.md)。

### 2. 共享账号准入风险与契约审计 (Audit)

归因回答“某次请求为何失败”，而契约审计回答：**共享账号 admission 的配置是否自洽安全？对外宣告的模型是否已实质失效？**

```powershell
# 执行 24 小时契约与路由姿态审计
.\.venv\Scripts\python.exe scripts/cpa_admission_risk_audit.py --hours 24

# 快速跳过姿态检查，仅验证清单配置契约
.\.venv\Scripts\python.exe scripts/cpa_admission_risk_audit.py --skip-posture
```

判别口径与职责边界详见 [admission 风险与契约审计](docs/runbooks/cpa-admission-risk-audit.md)。

#### 自然流量分 lane 审计 (Traffic)

按 lane/model 汇总 60s 请求峰值、header/first-byte、完成/容量/断开比例与 SSE
字节速率；只输出聚合值，不输出请求 ID、提示词、正文或凭据。

```powershell
.\.venv\Scripts\python.exe scripts/cpa_natural_traffic_audit.py --ssh-profile bwg --hours 24
.\.venv\Scripts\python.exe scripts/cpa_natural_traffic_audit.py --ssh-profile bwg --hours 24 --json
```

口径与读法见 [故障归因与调优手册](docs/runbooks/cpa-failure-triage.md)。

### 会话内缓存冷重启归因 (`cpa_cache_reset_probe.py`)

本工具按 `client_request_hash` 对照日志中的冷请求。该哈希来自客户端请求头，
会话关联精度取决于客户端是否跨轮复用该头。分类记录客户端实例、请求模型、准入车道的变化，
以及此前有缓存读数的 `warm_to_cold`。日志无法确定上游凭据重绑、缓存驱逐或前缀改写。
命中率只统计同时报告输入 token 和缓存读取 token 的成功请求。
`eligible_cache_hit_ratio` 进一步应用最小前缀长度，`cold_input_tokens` 统计观察到的冷请求输入量。

```powershell
.\.venv\Scripts\python.exe scripts/cpa_cache_reset_probe.py --file adm48.log
.\.venv\Scripts\python.exe scripts/cpa_cache_reset_probe.py --ssh-profile bwg --hours 48 --json
```

当两者差距明显时，先看 `turns_with_usage` 与 `cache_eligible_turns` 的探活占比，
再判断该车道是否真的"缓存很差"。

统一执行工作流入口见 [CPA recovery workflow](docs/runbooks/cpa-recovery-workflow.md)：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\cpa_recovery_workflow.ps1 -Mode Audit
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\cpa_recovery_workflow.ps1 -Mode Triage -Hours 4
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\cpa_recovery_workflow.ps1 -Mode Verify
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\cpa_recovery_workflow.ps1 -Mode ControlledReplay
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\cpa_recovery_workflow.ps1 -Mode WaitCapSimulation
```

### 3. 五大物理隔离 Admission Lane 与模型级熔断

为避免单一模型或单账号异常导致网关全局雪崩，CPA 划分为五条互不干扰的准入泳道：

| 准入泳道 (Lane) | 承载模型标识 | 并发控制 (Inflight / Queue) | 熔断机制与冷却策略 |
|---|---|:---:|---|
| **`chatgpt-oauth`** | `gpt-6-luna`, `gpt-6.1-sol`, `gpt-6.1-terra`, `gpt-6.2-sol`, `gpt-6.3-astra` | `max_inflight=2`<br>`max_pending=4` (120s) | 区分**模型级容量**与**账号级容量**：单个模型超载仅熔断该模型，同账号其他模型仍可服务；支持 `60-900s` 指数退避与 `35s` 半开恢复探测 |
| **`zhipu-coding-plan`** | `glm-5.3-flash` | `max_inflight=3`<br>`max_pending=4` (120s) | 遵循智谱付费 Coding 协议，纯文本模型阻断图像预检（422 Fast-Fail）；支持 86400s 上限与按需半开探测 |
| **`zcode-start-plan`** | （当前空） | `max_inflight=1`<br>`max_pending=4` (120s) | 对接宿主 `zcode-proxy` 桥接边车（`172.17.0.1:18082`），物理隔离夜间/周末免费 Start Plan 与付费 Coding Plan |
| **`antigravity-oauth`** | `gemini-4-hydrogen-xhigh` | `max_inflight=2`<br>`max_pending=4` (120s) | 严格冷却机制：对齐 `RetryInfo.retryDelay` 最长窗口（`mirror_probe=600s`）；叠加单凭据日上限 150、TOS 2h 池级急停与重复拒绝局部暂停 |
| **`workbuddy-oauth`**（CN） | `deepseek-v4.1-flash-wb`, `glm-5.3-flash-wb`, `kimi-k3.2-flash-wb`, `minimax-m3.1-flash-wb` | `max_inflight=1`<br>`max_pending=4` (120s) | 单飞严格限流（`RPM=12`），杜绝并发突发；2026-12-22 用户指令：摘名 `hy4flash`/`mimo-v2.6-pro`（留墓碑）、`deepseek-v4.1-flash` 外部名更名为 `deepseek-v4.1-flash-wb`、开名 `minimax-m3.1-flash-wb`；2026-12-24 用户指令：开名 `kimi-k3.2-flash-wb`（wb 侧裸名墓碑解除转钉）；INTL `workbuddy-ai-provider` 已卸载且凭据保持 `disabled` 暗置，`claude-oauth` 保持退役封存 |
| **`traework-oauth`**（CN） | `deepseek-v4.1-flash-trae`, `glm-5.3-flash-trae`, `kimi-k3.2-flash-trae`, `minimax-m3.1-flash-trae` | `max_inflight=1`<br>`max_pending=4` (120s) | 原生 Trae UA/头白名单 + 身份句中性化；2026-12-22 用户指令：摘名 `mimo-v2.6-pro-trae`、开名 `kimi-k3.2-flash-trae`/`minimax-m3.1-flash-trae`；插件 1.0.9-hardened.1 走 `llm_raw_chat` 通道 |

> [!NOTE]
> 泳道与模型清单的真源是 `scripts/remote/cpa-admission.json` 的 `lanes` 段；本表为判读速查，变更泳道时随 JSON 一并更新。

> [!IMPORTANT]
> **SSE 协议完整性与流式断连保护**：仅当观测到符合协议规范的成功终态（无错误、扫描完整、客户端正常接收）时才计入成功并清除熔断。仅有握手事件或半截 delta 后的 EOF 不算成功，坚决避免将假性 200 误判为恢复。

### 4. 零停机可逆账号隔离 (Quarantine) vs 应急销毁

```powershell
# 1. 严格只读健康检查 (Doctor 门禁)
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg

# 2. 按清单重投影配置 (Apply)
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg -Apply

# 3. 账号可逆隔离 (Quarantine)：从路由目录中移除别名并置标记，保留物理凭据，零停机保护账号
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg -QuarantineOAuthLuna
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg -QuarantineAntigravity
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg -QuarantineClaudeOAuth -QuarantineUserDirective "用户授权隔离"

# 4. 故障排除后安全恢复 (Restore)
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg -RestoreOAuthLuna
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg -RestoreAntigravity
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg -RestoreClaudeOAuth

# 5. 极端应急处置：永久销毁凭据（不可逆）
pwsh -NoProfile -File .\scripts\cpa_bwg_guardrails.ps1 -Profile bwg -DeactivateOAuthLuna
```

> [!TIP]
> 隔离期间 `-Apply` 会自动阻断执行，防止未预期重投影冲掉隔离状态。Claude 订阅隔离采用特有的配置热加载机制，不重启 CPA 守护进程；Luna 与 Antigravity 隔离仅修改排除列表并置标记，完全保留原账号凭据。

### 5. 客户端分流与 Luna 双模式切换

- **流量分流优先级**：DeepSeek 官方 API（低成本/非敏感重负载） > GLM Coding Plan（合规编码任务） > Luna ChatGPT Plus OAuth（高交互/高价值交互） > ai.input.im（备用通道）。
- **Luna 切换模式**：Cockpit 客户端支持在 **Direct OAuth** 与 **Direct BWG API** 之间无缝切换。Direct OAuth 遭遇的容量上限属于 OpenAI 官方当前过载；Direct BWG API 链路则由本仓 Admission 准入层全程守护。
- **本地 Sidecar 守护与端到端健康检查**：
  ```powershell
  # 本地桌面 Sidecar 契约审计与状态验证
  pwsh -NoProfile -File .\scripts\cockpit_sidecar_guardrails.ps1 -Mode Audit
  pwsh -NoProfile -File .\scripts\cockpit_sidecar_guardrails.ps1 -Mode Verify

  # 桌面 Provider 配置与端点匹配检查
  .\.venv\Scripts\python.exe scripts/cockpit_provider_health.py
  ```

---

## ⏰ 计划任务与自动化运维

针对 Linux 运维中常见的定时任务相互打架或被第三方脚本意外冲刷问题，本仓确立了两项铁律：
1. **全局分布式互斥排他锁**：所有计划任务统一持有 `/run/vps-ssh-launcher-maintenance.lock`（通过 `flock -n`），杜绝任务并发冲突。
2. **完全解耦 Root Crontab**：所有计划任务均独立落盘至 `/etc/cron.d/` 独立单元，彻底免疫第三方一键脚本（如 vasma 证书更新）对 crontab 的整表重写与冲刷。

### 1. Xray / sing-box 内核安全周更 (`vasma_kernel_update_cron.ps1`)

每周自动执行核心升级，执行前强校验官方二进制 SHA-256 与 vasma 菜单脚本指纹，升级失败自动原子回滚：

```powershell
# 1. 默认只读检查当前内核与脚本状态
pwsh -NoProfile -File .\scripts\vasma_kernel_update_cron.ps1 -Profile bwg -Kernel xray

# 2. 显式指定经核对的官方版本、架构二进制哈希与脚本指纹，受控投影更新任务
pwsh -NoProfile -File .\scripts\vasma_kernel_update_cron.ps1 -Profile bwg -Kernel xray `
  -Version 26.3.27 -InstalledSha256 <binary-sha256> -VasmaSha256 <script-sha256> -Apply

# bwg 双内核车道：sing-box 与 xray 并存（vasma 混合态），cron 双行分列 14:20/14:30 UTC
pwsh -NoProfile -File .\scripts\vasma_kernel_update_cron.ps1 -Profile bwg -Kernel sing-box `
  -Version 1.14.4 -InstalledSha256 <binary-sha256> -VasmaSha256 <script-sha256> `
  -Schedule '30 14 * * 5' -Apply
```

> [!NOTE]
> 调度落盘于 `/etc/cron.d/vps-launcher-kernel-update`。针对 Google/Gemini 与 Claude 出站，配合 `scripts/google_ipv4_routing.ps1` 实现严格的 `ForceIPv4` / `resolve + ipv4_only` 路由分流与配置备份回滚（该脚本仅 bwg/Xray 车道；sing-box 车道的同清单片段由本脚本投影 `99_vps_ssh_launcher_google_ipv4.json`，两份清单真源同在 `scripts/lib/proxy_google_ipv4_domains.ps1`）。

### 2. v2ray-agent 管理脚本固定 Commit 周更 (`v2ray_agent_script_update_cron.ps1`)

远端 updater 从官方 HTTPS 获取更新，严格校验代码锚点与文件结构，通过 `scripts/remote/v2ray-agent-source-pin.json` 固化审计过的 Git Commit 与文件 SHA-256，坚决拒绝直接拉取未经审计的 `master` 分支：

```powershell
# 1. 读取远端脚本当前 Hash
pwsh -NoProfile -File .\scripts\v2ray_agent_script_update_cron.ps1 -Profile bwg
pwsh -NoProfile -File .\scripts\v2ray_agent_script_update_cron.ps1 -Profile zz

# 2. 部署经过审查的周更定时任务 (每周五 14:40 UTC；先 bwg 后 zz 逐台复验)
pwsh -NoProfile -File .\scripts\v2ray_agent_script_update_cron.ps1 -Profile bwg -InstallSha256 <fresh-sha256> -Apply
pwsh -NoProfile -File .\scripts\v2ray_agent_script_update_cron.ps1 -Profile zz -InstallSha256 <fresh-sha256> -Apply
```

同时配套 `scripts/v2ray_agent_renewtls_cron.ps1`，将原本脆弱的证书自动续期迁移到独立的 `/etc/cron.d/vps-launcher-v2ray-agent-renewtls` 单元中受控执行。

### 3. 月度系统安全维护 (`system_maintenance_cron.ps1`)

每月 1 日执行安全更新与系统清理（`update` + 发行版内核元包安装 + `upgrade --with-new-pkgs` + `autoremove --purge` + 30 天 journal 深度轮转）：
- **内核更新可追踪**：Ubuntu generic 与 Debian amd64 会先确保对应的 `linux-image-generic` / `linux-image-amd64` 元包在位，避免 ABI 包名变化后普通 upgrade 永久漏掉新内核；只读巡检输出 `kernel_meta_tracking`、候选版本与运行内核；
- **重启策略显式**：新内核或其它包需要重启时登记 `KERNEL_REBOOT_REQUIRED=pending` / `REBOOT_REQUIRED=pending`。bwg 不自动重启；zz 仅在 `-PreserveAutoReboot` 校验既有 15 分钟原策略后保留自动重启；
- **更新后服务自愈校验**：更新完成后自动校验 Xray、Nginx、fail2ban 等关键守护进程，确保网络服务持续在线。

```powershell
# 1. 只读巡检系统维护计划
pwsh -NoProfile -File .\scripts\system_maintenance_cron.ps1 -Profile bwg

# 2. 投影月度系统维护定时任务
pwsh -NoProfile -File .\scripts\system_maintenance_cron.ps1 -Profile bwg -Apply

# zz 首次迁移明确保留既有的 15 分钟受控重启策略
pwsh -NoProfile -File .\scripts\system_maintenance_cron.ps1 -Profile zz -PreserveAutoReboot -Apply
```

### 4. 抗封锁硬化（伪装页 / REALITY / nginx 指纹 / Hysteria2）

针对 GFW/运营商主动探测与指纹识别，提供默认只读、`-Apply` 才生效、幂等且带备份回滚的硬化车道。当前入口清单与逐条语义以 [代理伪装与备用传输 lane](docs/runbooks/proxy-camouflage-lanes.md) 为真源；它们都不改上游 vasma，vasma 重装后按 drift 结果重跑即可恢复：

```powershell
$env:VPS_SSH_LAUNCHER_RUN_INTEGRATION = "1"

# a. 伪装页：把 vasma 自带 en/ 企业站提升为 nginx 根，消除 "Welcome to nginx!" 默认页指纹（并清理根目录 stock 50x.html，被 error_page 引用时保留；同时写入同款企业风 404.html 并通过 http 级 error_page 回落，避免未知路径暴露 nginx 默认 "404 Not Found" 页这一主动探测指纹；-Apply 同时投影 /etc/dpkg/dpkg.cfg.d/vps-launcher-camouflage 的 path-exclude，防止月度 nginx 包升级把 stock 页解包回根——2026-11-01 事故的系统性修复，drift 门禁审计该排除文件缺失即报 camouflage 漂移）
pwsh -NoProfile -File .\scripts\nginx_camouflage_site.ps1 -Profile bwg          # 只读
pwsh -NoProfile -File .\scripts\nginx_camouflage_site.ps1 -Profile bwg -Apply

# b. REALITY shortId：剥离服务端空 shortId（订阅只用非空 id，零断连）；漂移门禁同时把短于 16 个十六进制
#    字符的 shortId（上游按 8 字节零填充，等价于 `id` == `id + 000...`，无熵）报为 reality-shortid
pwsh -NoProfile -File .\scripts\reality_shortid_harden.ps1 -Profile zz           # 只读（按主机现存核心树逐树处理；bwg 双核，zz sing-box）
pwsh -NoProfile -File .\scripts\reality_shortid_harden.ps1 -Profile zz -Apply

# b2. REALITY 参数：minClientVer / maxTimeDiff 只在 AEAD 之后生效，拦不住探测，只会把合成
#     ClientHello 送进回落；vasma 重装会写回 1.8.2/70000，漂移门禁报 reality-params
pwsh -NoProfile -File .\scripts\reality_params_harden.ps1 -Profile bwg           # 只读：reality_params=hardened|needs_clear
pwsh -NoProfile -File .\scripts\reality_params_harden.ps1 -Profile bwg -Apply

# c. Hysteria2 obfs 备用车道：认证沿用 base 口令，obfs 使用独立 CSPRNG v2 口令
pwsh -NoProfile -File .\scripts\hysteria2_obfs_lane.ps1 -Profile zz -Port 8444
pwsh -NoProfile -File .\scripts\hysteria2_obfs_lane.ps1 -Profile zz -Port 8444 -Apply
pwsh -NoProfile -File .\scripts\hysteria2_obfs_lane.ps1 -Profile bwg -Port 8444   # bwg 双核加装 hysteria2 后同款车道

# d. Hysteria2 base 伪装：未认证探测回落到 nginx 伪装站，而不是裸协议拒绝
pwsh -NoProfile -File .\scripts\hysteria2_masquerade_lane.ps1 -Profile bwg
pwsh -NoProfile -File .\scripts\hysteria2_masquerade_lane.ps1 -Profile zz
pwsh -NoProfile -File .\scripts\hysteria2_masquerade_lane.ps1 -Profile bwg -Apply
pwsh -NoProfile -File .\scripts\hysteria2_masquerade_lane.ps1 -Profile zz -Apply

# e. nginx 指纹：去掉 Server 版本号，并让 REALITY 回落端口拒绝未知 SNI（端口自动推导）
pwsh -NoProfile -File .\scripts\nginx_tls_stealth.ps1 -Profile bwg              # 只读
pwsh -NoProfile -File .\scripts\nginx_tls_stealth.ps1 -Profile bwg -Apply

# f. XHTTP TLS 前置：公开端口留给 dokodemo（vasma 读它），nginx 在回环终止 TLS 并回落伪装页
pwsh -NoProfile -File .\scripts\xhttp_nginx_front.ps1 -Profile bwg              # 只读
pwsh -NoProfile -File .\scripts\xhttp_nginx_front.ps1 -Profile bwg -Apply

# g. REALITY 第二主机名：所有直连车道共用一个 SNI 时，精确主机名封锁会一次带走五条；
#    追加一个同域名字（默认 static.sciman.top）后客户端换 SNI 即可继续。前提是该名字
#    已有 A 记录指向本机（脚本会先校验解析，不匹配直接拒绝）。
pwsh -NoProfile -File .\scripts\reality_alt_sni_lane.ps1 -Profile bwg            # 只读
pwsh -NoProfile -File .\scripts\reality_alt_sni_lane.ps1 -Profile bwg -Apply

# h. 扩展件（2026-10-31 批次）：CDN 回落 / 聚合订阅 / 订阅重发布 / 证书同步 / 防火墙卫生。
#    每条同样默认只读、-Apply 才写远端、备份优先、失败回滚。
pwsh -NoProfile -File .\scripts\cdn_fallback_lane.ps1 -Profile bwg               # CDN 封 IP 时的 TLS 回落 origin + CF DNS upsert
pwsh -NoProfile -File .\scripts\merged_subscription_lane.ps1 -Profile bwg        # 聚合订阅发布（原子写，逐 lane 读各自 UUID）
pwsh -NoProfile -File .\scripts\zz_subscription_republish.ps1 -Profile bwg      # -Profile 改为 zz 可处理另一台；保留历史文件名
pwsh -NoProfile -File .\scripts\cdn_origin_cert_sync.ps1 -Profile zz             # 跨机证书对同步（默认只读比对，-Apply 才搬运）
pwsh -NoProfile -File .\scripts\stale_firewall_hygiene.ps1 -Profile zz           # 清理已退役 ArgoX 命名 iptables 行（bwg N/A）
pwsh -NoProfile -File .\scripts\firewall_baseline.ps1 -Profile bwg               # 默认 DROP + 精确 allowlist + UDP 20000-20999→8444
pwsh -NoProfile -File .\scripts\firewall_baseline.ps1 -Profile zz
pwsh -NoProfile -File .\scripts\zz_xhttp_nginx_front.ps1 -Profile zz             # 统一前置接管；遗留 vhost 退役收在 -Apply 门内
```

> [!IMPORTANT]
> 逐台执行：一台验证联通正常后再动另一台。obfs 车道已写入合并订阅，客户端刷新订阅即可；
> vasma 原始订阅仍只含它自己管理的入站。`*-hy2-obfs` 使用独立 v2 obfs 口令，旧手工
> 节点需要替换，不能继续沿用与认证口令相同的旧 salt。

硬化之后最重要的一条：vasma 重装/菜单重配会静默还原默认页与空 shortId，而**服务照常运行、订阅照常可用**，所以没有任何告警。用只读漂移门禁定期确认：

```powershell
pwsh -NoProfile -File .\scripts\proxy_hardening_drift.ps1 -Profile bwg   # 只读，有漂移时退出码 3
```

输出单行判据 `HARDENING_DRIFT=NONE`；若为
`HARDENING_DRIFT=camouflage,reality-shortid,reality-target,reality-flow,reality-alt-sni,nginx-stealth,xhttp-front,xray-port-collision,hysteria2-obfs,hysteria2-masquerade,cdn-fallback,merged-sub,merged-sub-fetch,vasma-sub,tls-expiry,stale-firewall,firewall-baseline,google-ipv4,v2ray-updater`
的子集，按名字重跑对应硬化脚本即可恢复（`reality-target`、`reality-flow`、`tls-expiry` 等
是 operator decision，自动 recover 会拒绝盲改）。
`camouflage` 漂移现在同时覆盖“伪装首页”和“品牌化 404”：vasma/nginx 重装若丢掉了
`vps-launcher-camouflage-errors.conf`（http 级 `error_page`）或根目录 `404.html`，未知路径
会退回 nginx 默认 `404 Not Found` 页，漂移门禁将报 `camouflage=404-stock-tell`，重跑本车道即可恢复。

需要同时验证公网 DNS 名和公开端口时，可加 `-PublicName` + `-RealityPublicPort`；脚本会保留 loopback
检查，并额外走 Reality、Hysteria2 base 和 obfs 的公网名路径。BWG 与 ZZ 当前都传 `443`；ZZ
的旧 sing-box `22752` 车道已在同构迁移时退役：

```powershell
pwsh -NoProfile -File .\scripts\proxy_lane_acceptance.ps1 `
  -Profile bwg -PublicName fq.sciman.top -RealityPublicPort 443 `
  -ObfsPasswordFile "$env:APPDATA\vps-ssh-launcher\bwg-hysteria2-obfs-password-v2.txt"

pwsh -NoProfile -File .\scripts\proxy_lane_acceptance.ps1 `
  -Profile zz -PublicName zz.sciman.top -RealityPublicPort 443 `
  -ObfsPasswordFile "$env:APPDATA\vps-ssh-launcher\zz-hysteria2-obfs-password-v2.txt"
```

### 5. BWG 全链一键巡检与即时维护 (`bwg_full_maintenance.ps1`)

串行执行控制面计划、CPA Doctor、脚本校验、抗封锁硬化漂移、系统状态及 IPv4 路由检查，生成标准化脱敏报告：

```powershell
$env:VPS_SSH_LAUNCHER_RUN_INTEGRATION = "1"

# 只读观察模式
pwsh -NoProfile -File .\scripts\bwg_full_maintenance.ps1 -Mode Observe -RunIntegration

# 即时执行维护链 (月度 apt + 脚本更新 + 严格 Doctor + Inventory)
pwsh -NoProfile -File .\scripts\bwg_full_maintenance.ps1 -Mode RunNow -RunIntegration
```

### 6. 高风险安装器边界 (`auto_install.py`)

`auto_install.py` 会驱动远端 `/etc/v2ray-agent/install.sh`，不是健康检查。它默认严格阻断，仅在 Linux 宿主、显式授权、提供脚本 SHA-256 及 `VPS_DOMAIN` 环境变量的前提下人工执行；通用 `select` 提示中的空响应只用于已识别的安装阶段，未知提示不会被盲发回车：

```bash
python -m pip install '.[installer]'
python ./auto_install.py --execute --install-script-sha256 <sha256>
```

---

## 🩺 排障、取证与证据边界

### Windows 进程环境异常排查

当精简宿主或沙箱环境中遭遇 `WinError 10106`（Winsock 目录损坏）、Python 进程无法启动或基础环境变量缺失时，请先遵循 [Windows 进程环境恢复手册](docs/runbooks/windows-process-environment-recovery.md) 进行系统网络套接字修复，切勿盲目归因于脚本逻辑。

### 凭据脱敏与工程化证据链 (Redaction First)

- **脱敏边界**：维护收据与已接入清洗的运行脚本会对已知字段名、Token 形态、私钥块、带凭据 URL 及敏感环境赋值做 redaction-first 处理；无法识别为敏感内容的远端自由文本仍不得粘贴到控制台、提交或外部系统。诊断脚本应限制输出为状态、长度、哈希和固定结构，不能把“经过清洗”外推为任意响应正文都可安全展示。
- **HG-03 证据合同**：`HOME` 负责服务器和本机基线，`OFFICE` 只记录办公室现场证据；热点或远程桌面不能替代办公室本机 WEB/GIT 验收。详见 [HG-03 integration runbook](docs/runbooks/hg03-integration.md)。`scripts/hg03_contract.py` 拒绝无热点确认、无真实业务或无可关联请求的 `live_accepted`，它是本地 schema 校验器，不证明远端或办公室网络已通过。
- **证据分级管理**：例行测试、只读探针与常规巡检结果直接附于 Commit Message 或现有工单中；仅当发生真实远端变更、故障排障或版本 Release 时，才在 `docs/change-evidence/` 生成归档收据。
- 同一任务的 Full、CI 或 lane receipt 只收集一次；修复后先验证真实失败，再做一次最终收口，不重复完整全套。历史追溯用的旧证据应迁往仓外归档或只读归档分支。
- **交接书**：[20261108-bwg-cpa-handoff.md](docs/change-evidence/20261108-bwg-cpa-handoff.md)。接手 CPA 风控/性能工作时**先读这一篇**：它记录当前真实状态、可直接复用的结论、已更正的错误归因、未完成项（P1 arena 碎片 / P2 容器内存记账 / P3 v8.0.60 / P4 客户端行为），以及本会话踩过的操作陷阱与明确的禁止清单。
- **最新增量复审**：[20261115-bwg-cpa-risk-review.md](docs/change-evidence/20261115-bwg-cpa-risk-review.md)。封号潮再起后的只读复审：24h 零账号级信号、6004 的 CN/INTL 跨 realm 扩散量化、缓存命中率的探活人口污染、以及大上下文会话的冷重启形态。**读交接书之后读这一篇**，它只写增量，不推翻交接书。
- **多账号全线复审（最新）**：[20261116-bwg-cpa-multi-account-risk-review.md](docs/change-evidence/20261116-bwg-cpa-multi-account-risk-review.md)。覆盖全部 OAuth lane 与 API key 渠道：凭据计数更正（Antigravity 4 份）、长期日志窗零账号级信号、6004 池化别名放大在 admission 层的收窄修复、Gemini `RESOURCE_EXHAUSTED` 容量缺口、以及 `v8.0.61→v8.0.75` 与首字延迟的对应关系。

---

## 📚 运行手册导航 (Runbooks)

本仓沉淀了 29 篇覆盖 AI 网关运维、客户端防护、VPS 核心设施与故障自愈的详尽实战手册：

| 分类 | 运行手册名称 | 核心关注场景与解决方案 |
|---|---|---|
| **AI 网关防护 (CPA)** | [cpa-gateway.md](docs/runbooks/cpa-gateway.md) | CPA 部署拓扑、Nginx TLS + 随机 Capability 路径配置、严格 Doctor 门禁 |
| | [cpa-failure-triage.md](docs/runbooks/cpa-failure-triage.md) | 四层 429 智能归因、等待预算指纹分析、客户端超时与上游熔断识别 |
| | [cpa-admission-risk-audit.md](docs/runbooks/cpa-admission-risk-audit.md) | 共享账号准入配置自洽性审查、失效路由探针、降智与风控防护 |
| | [cpa-recovery-workflow.md](docs/runbooks/cpa-recovery-workflow.md) | 一站式网关故障恢复工作流（Audit -> Triage -> Verify -> ControlledReplay） |
| | [cpa-ban-throttle-incident-response.md](docs/runbooks/cpa-ban-throttle-incident-response.md) | 遭遇突发封号、大面积 429 触发时的应急响应方案、停流措施与批量封号窗判读 |
| | [cpa-stale-cooldown-recovery.md](docs/runbooks/cpa-stale-cooldown-recovery.md) | 纯内存冷却状态管理与陈旧 Cooldown 强制解除机制 |
| | [cpa-oauth-failure-recovery.md](docs/runbooks/cpa-oauth-failure-recovery.md) | OAuth 凭据失效、刷新失败与容量过载排查手册 |
| | [cpa-oauth-luna-slot.md](docs/runbooks/cpa-oauth-luna-slot.md) | Luna 专用插槽模型映射与多模型协同调度机制 |
| | [cpa-catalog-change-checklist.md](docs/runbooks/cpa-catalog-change-checklist.md) | 模型目录新增、重命名或下线变更清单自检核对表 |
| | [codex-model-catalog-change.md](docs/runbooks/codex-model-catalog-change.md) | Codex 实例目录、模型可见性与上下文适配的变更步骤与回滚 |
| | [cpa-claude-account-risk.md](docs/runbooks/cpa-claude-account-risk.md) | Anthropic 使用条款约束、订阅 OAuth 风险边界与官方 API 替代方案 |
| | [cpa-claude-oauth-attach.md](docs/runbooks/cpa-claude-oauth-attach.md) | Claude OAuth 热加载隔离与事务回滚控制机制 |
| | [cpa-workbuddy-plugin.md](docs/runbooks/cpa-workbuddy-plugin.md) | WorkBuddy 接入规范与 DeepSeek 单飞并发约束 |
| | [cpa-error-dump-forensics.md](docs/runbooks/cpa-error-dump-forensics.md) | 网关异常报错快照转储与网络取证流程 |
| | [cpa-manual-rollback.md](docs/runbooks/cpa-manual-rollback.md) | CPA 部署版本、配置清单与投影环境的人工回滚方案 |
| | [cpa-observed-baselines-and-upstream-log.md](docs/runbooks/cpa-observed-baselines-and-upstream-log.md) | 上游请求基线数据观测与延迟行为基准对照 |
| | [cpa-context-speed-budget.md](docs/runbooks/cpa-context-speed-budget.md) | 上下文长度与吐字速度实测拆解、客户端可调项与已否决的"加速"方案 |
| | [cpa-model-account-multi-channel.md](docs/runbooks/cpa-model-account-multi-channel.md) | 多 OAuth 账号 + 多 API key 渠道组合：封号/限流/降智/吐字四类风险的信号判读、作用域归属与操作纪律 |
| | [cpa-fork-image-derivation-rfc.md](docs/runbooks/cpa-fork-image-derivation-rfc.md) | 派生镜像收敛决策记录、二进制指纹台账与 doctor 运行时一致性门禁（已实施） |
| **客户端与 Sidecar** | [cockpit-sidecar-guardrails.md](docs/runbooks/cockpit-sidecar-guardrails.md) | 本地 Cockpit Sidecar 并发限制、等待上限（45s）与契约验收 |
| | [cockpit-fq-access-mode-options.md](docs/runbooks/cockpit-fq-access-mode-options.md) | 直连与网关访问模式技术选型对比 |
| | [codex-desktop-gateway-attach.md](docs/runbooks/codex-desktop-gateway-attach.md) | Codex 桌面端按机 attach 到自建网关的标准形态、钉值与收敛步骤 |
| **VPS 核心基础设施** | [v2ray-agent-script-update.md](docs/runbooks/v2ray-agent-script-update.md) | v2ray-agent 管理脚本安全更新、Commit 校验与回滚指南 |
| | [proxy-camouflage-lanes.md](docs/runbooks/proxy-camouflage-lanes.md) | REALITY / XHTTP / Hysteria2 / CDN / 订阅分发的硬化、漂移门禁与逐台验收 |
| | [proxy-client-failover.md](docs/runbooks/proxy-client-failover.md) | 按 IP、端口、SNI 故障域切换节点与恢复订阅入口 |
| | [kernel-core-manual-rollback.md](docs/runbooks/kernel-core-manual-rollback.md) | Xray / sing-box 内核异常人工应急回滚指南 |
| | [singbox-core-update-migration.md](docs/runbooks/singbox-core-update-migration.md) | sing-box 1.12+ 架构演进与配置无损迁移指南 |
| | [frp-aliyun-home-relay.md](docs/runbooks/frp-aliyun-home-relay.md) | HOME 宽带 H-frp 中继终态（ECS 27000/52443 + BWG frpc 受控映射）与分层验收 |
| **系统与环境诊断** | [windows-process-environment-recovery.md](docs/runbooks/windows-process-environment-recovery.md) | Windows 进程环境变量丢失、套接字损坏恢复权威指南 |

---

## 🤝 参与贡献与开源协议

欢迎通过 Pull Request 或 GitHub Issue 提交改进建议！在提交代码前，请确保执行本地门禁校验：

```powershell
# 运行完整质量门禁 (静态检查 + 单测 + 格式化)
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_gates.ps1 -Profile Full
```

本项目采用 MIT License 开源协议。
