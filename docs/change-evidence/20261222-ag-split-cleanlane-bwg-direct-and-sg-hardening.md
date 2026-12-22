# 2026-12-22 ag-split clean 车道切 bwg 直连 + ECS 安全组双池/收紧（受控实战验收）

关联 runbook：`docs/runbooks/frp-aliyun-home-relay.md`（拓扑：受控客户端 → ECS:52443 → frps ← BWG frpc → BWG:127.0.0.1:443）。
本页记录一次真实远端变更（ECS 安全组）与本机分流/看门狗/入口修复的脱敏收据。敏感值（root 密码、VLESS UUID、REALITY publicKey/shortId、frps token）不入库。

## 背景与根因

- 2026-12-21 17:04（frps journal 最后一条用户连接）起，ag-split clean 车道（ECS:52443 frp 中继）静默死亡：
  走 10810 的 google/gstatic/googleapis 全部超时，Cockpit 版本清单查询失败，agy 无法升级（1.5.25 < 统一授权门槛 1.5.28）。
- 排除法收敛：ECS 服务端全健康（frps active、27000/52443 双监听、BWG frpc 控制连接在线、fail2ban 零封禁、
  iptables INPUT 全空、磁盘 45%）；zz 出口虽可达 Google TLD（antigravity.google/dns.google 204/200）但被 Google 主边缘
  （google.com/googleapis.com）拒绝且 REALITY 高频握手后易被阻断，不可作 clean 替代。
- **根因 = Office 电信宽带出口按目的地多池漂移**：frps journal 显示 12-21 前来源为 183.6.86.26（183.6.0.0/16 放行池内）；
  12-22 实测出口已分布到 183.6.58.61 / 183.6.28.142（ipip/cip）与 183.236.10.134（sshd journal，去往 ECS 的出口）——
  52443 安全组只有 183.6.0.0/16，出口漂到 183.236.x 后 TCP 层即被 SG 丢弃，车道静默死亡且无任何监控覆盖。
- 次生发现：SSH(22) System 规则仍对 0.0.0.0/0 开放，`120.48.112.221` 等持续爆破 root（fail2ban 累计 274 次失败）；
  RDP(3389) 亦全网开放（Ubuntu 无 RDP，纯扫描面）。

## 变更

1. **本机 ag-split**（`D:\TOOL\v2rayN\ag-split\`，非仓库管理面）：
   - `config.json` clean 出站由 `8.163.41.198:52443`（clone 中继）改为 `fq.sciman.top:443`（bwg 主节点直连，
     同 UUID/REALITY 参数，取自 v2rayN 节点库 `bwg--reality-vision`）；路由结构恢复原版（Google/OpenAI → clean）。
     备份 `config.json.bak-20261222-cleanlane`（ECS 中继版，恢复即回切中继）。期间过渡态（Google/OpenAI 全量 → upstream）已被本终态取代。
   - `ensure-split.ps1` 新增 5b 节：热备安全组车道 TCP 直连探针（`CloneLaneHost`/`CloneLanePort` 参数化，
     默认 8.163.41.198:52443，6s 超时；失败 → `pending=1` 红牌 + lane-alert）。备份 `ensure-split.ps1.bak-20261222-sgprobe`。
2. **ECS 安全组 `sg-7xvbkqr0gesr40mtbbpo`**（用户控制台操作，本机无阿里云凭据）：
   - 52443 新增 `183.236.0.0/16`（与既有 183.6.0.0/16 并存，两条独立规则）。
   - SSH(22) System 全网规则收紧为四来源：183.6.0.0/16、183.236.0.0/16、144.34.229.116/32（bwg，看门狗探针）、
     38.244.39.84/32（zz，维护通道）。
   - 删除 RDP(3389) 全网规则。443/80 全网开放为 REALITY 伪装站设计，未动；27000 仅 bwg /32，未动。
3. **仓库 `vps-ssh-launcher`**（main 工作树，未提交）：
   - `connect.cmd:17`：`-Command "$script=…; exit $LASTEXITCODE" %*` → `-File "%CONNECT_SCRIPT%" %*`。
     pwsh 7 会把 -Command 串后的 CLI 参数续接回命令文本（`$args` 永远为空），run.cmd 因此每次 ParserError；
     `-File` 原生透传 argv 与退出码。
   - `tests/test_connect_entrypoints.py`：旧字符串断言（锁定坏实现）替换为新契约断言
     （`-File "%CONNECT_SCRIPT%" %*` 在位、全文禁 `-Command`）+ 行为回归测试
     （cmd.exe 以控制台原样调用包装器，`-Command "hostname && uptime"` 单参数存活、exit 7 透传）。
   - `docs/runbooks/frp-aliyun-home-relay.md`：安全组表述由 /32 更新为双池现状 + SSH/3389 收紧记录。
4. **agy**：1.5.25 → 1.6.1（官方 manifest `antigravity-cli-auto-updater-*.us-central1.run.app`，
   SHA512 与 manifest 核对一致；旧版 `%LOCALAPPDATA%\agy\bin\agy.exe.bak-1.5.25`）。

## 验收证据

- **主用 clean（bwg 直连）**：经 10810 google/generate_204 = 204（0.75s）、install.ps1 = 200、dns.google = 200；baidu 200（direct 车道）。
- **热备中继（clone）live_accepted**：SG 修改后 TCP 52443 直连 True；临时 Xray 探针（clone 凭据，端口 10811）
  google/generate_204 = 204（0.59s）、install.ps1 = 200（0.6s）。
- **看门狗**：手动一轮「热备安全组车道可达: 8.163.41.198:52443 TCP（clone 兜底在位）」+「结果：全部就绪」；计划任务下轮自动生效。
- **SSH 三路**：Office 直连 / 经 10810（clean→bwg）/ 经 zz 探针车道，banner 全通；`lastb` 于 SG 收紧（17:52:44）后归零。
- **agy**：`--version` = 1.6.1；SHA512 = manifest 值。
- **仓库**：`tests/test_connect_entrypoints.py` 8 passed（含新行为回归）；docs `git diff --check` 干净、`DOCS_CHECK=PASS`。

## 回滚

- ag-split 主配置：`copy config.json.bak-20261222-cleanlane config.json` + `Stop-ScheduledTask`/`Start-ScheduledTask AgSplitEgress`（勿 Stop-Process，非管理员杀不动 S4U 进程）。
- 看门狗：`copy ensure-split.ps1.bak-20261222-sgprobe ensure-split.ps1`（下轮自动生效）。
- ECS 安全组：控制台删除 183.236.0.0/16 或回退 22 来源（本次均为控制台操作，API 自动化见 RAM 方案备档）。
- agy：`agy.exe.bak-1.5.25` 改回 `agy.exe`。
- 仓库：`git -C D:\CODE\vps-ssh-launcher checkout -- connect.cmd tests/test_connect_entrypoints.py docs/runbooks/frp-aliyun-home-relay.md`。

## 遗留与边界

- 出口再漂出两池时：ensure-split 5b 三分钟内红牌，处置 = 控制台为 52443 增补新池 /16（主用不受影响）。
- 结构性选项（用户决策，未实施）：52443 放行 0.0.0.0/0 可整类消灭漂移风险（REALITY 无键回落伪装站，暴露面与 bwg/zz 的 443 同构），但偏离现行最小暴露口径。
- clone 热备车道仅有 TCP 层监控；深层（frps/frpc/REALITY）依赖 frpc `Restart=on-failure` 自愈，无 e2e 探针。
- Office 网络对出站 SSH:22 的 DPI RST 注入（见 2026-11-20 收据）今日仍复现：直连 SSH banner RST 时改走 zz 探针车道。
- RAM 子账号 `sg-operator`（SecurityGroup Action 白名单，无 DeleteSecurityGroup、无 SourceIp 条件）方案已备档未实施，为日后安全组自动化路径。
- vps-ssh-launcher 改动（connect.cmd / tests / runbook）在 main 工作树未提交，提交与推送由用户决定。
- gen-config.py 引用的 PROMPT.md 不存在（历史遗留引用），ag-split 目录新增 README.md 记录架构与事故纪要。
