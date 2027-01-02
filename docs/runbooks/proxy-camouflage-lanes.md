# 代理伪装与备用传输 lane

本 runbook 记录 BWG/ZZ 上已经审查过的可选投影入口（当前清单见"当前入口"
一节，新增车道时随节更新，不在此处钉计数）。它们只处理
nginx 静态伪装页（含 stock `50x.html` 与模板制作残留清理）、REALITY shortId 列表、
额外的 Hysteria2 obfs 入站、Hysteria2 base 的 masquerade、nginx 指纹、XHTTP TLS
前置（含 zz 变体）、CDN 回落与跨机证书同步、聚合订阅分发与 REALITY 的第二主机名；
另以独立 nftables 表建立默认拒绝防火墙和 UDP 端口跳跃；不修改
v2ray-agent/vasma 上游源码，不轮换 Reality 密钥、UUID、Hysteria2 认证密码或证书。

回环健康检查必须通过系统/显式 CA 及部署证书的 hostname 校验，并在私有目录
生成临时校验材料；`curl -k` 的证书失败、证书/密钥不匹配和未知 SNI 均不能算健康。
这些改动只减少假阳性与自伤封禁，不能保证 IP、端口或账户长期可用。

## 当前入口

- `scripts/nginx_camouflage_site.ps1`：把 vasma 已生成的 `/usr/share/nginx/html/en`
  伪装页提升到静态根目录。默认只读；`-Apply` 备份整个静态根、运行 `nginx -t`
  并验证根 `index.html` hash。
- `scripts/reality_shortid_harden.ps1`：从 Xray 和 sing-box 的源配置中移除空
  REALITY shortId，保留至少一个非空 shortId；Apply 后执行配置检查、重载服务并
  复验源配置。vasma 重新生成配置后需要重新读取该状态。
- `scripts/reality_params_harden.ps1`：把每个 REALITY 入站的 `minClientVer` 置空、
  `maxTimeDiff` 归零。这两个字段只在 AEAD 之后生效，拦不住探测，却会把合成
  ClientHello 送进回落路径；vasma 每次重装写回 `1.8.2/70000`。默认只读；`-Apply`
  备份整份 `xray/conf`、整目录 `xray run -test`、重启 xray 并回读复核，失败回滚。
  不碰 shortIds（订阅里已发布，换值须与订阅重发同批）。
- `scripts/reality_alt_sni_lane.ps1`：给在线 REALITY 入站追加第二个 `serverNames`
  主机名（默认 bwg `static.sciman.top`），并由 conf.d 的独立 vhost 用同一张通配符
  证书终止 TLS。主 SNI 仍排第一，已发布的节点和客户端不受影响。前提是该名字已有
  DNS A 记录指向本机，脚本对未解析或解析到别处直接拒绝。Apply 备份配置、`nginx -t`
  与 `xray -test` 通过后才 reload/restart，并用带新 SNI 的真实握手取一次出口 IP
  作为验收，失败自动回滚。它只扛“精确主机名被 SNI 封锁”：IP 封锁仍靠 CDN 车道，
  整段域名封锁需要另有一个独立注册域，脚本不解决。
- `scripts/hysteria2_obfs_lane.ps1`：在主机现有 Hysteria2 之外增加独立 UDP
  obfs 入站，默认端口 `8444`（zz 原生车道与 bwg 双核加装后的 Hysteria2 均适用；
  presence-gated，无 hysteria2 的主机自动 `not_applicable`）。认证口令沿用 base
  Hysteria2 用户，salamander 使用独立的 CSPRNG v2 口令；首次 Apply 自动生成并保存到
  `%APPDATA%\vps-ssh-launcher\<profile>-hysteria2-obfs-password-v2.txt`。Apply 会备份源片段
  和 merged 配置，运行 sing-box merge/check、重启服务并确认基础 `443` 与 obfs
  端口都在监听。dry-run 不创建、不改写也不修改口令文件 ACL；Apply 先在目标目录生成
  私有临时件并完成 ACL 校验，远端成功后才原子替换正式文件，远端失败则回收临时件。
  远端成功但本地发布仍失败时会保留该私有暂存件并在错误中给出路径，避免现场已换新口令
  而本机没有可恢复副本；修复本地问题后可由操作者核对并重新投影。
- `scripts/hysteria2_masquerade_lane.ps1`：用于 BWG/ZZ，把 Hysteria2 base `443`
  的未认证探测代理到各自现有的 nginx 伪装 vhost，并投影 `97_` info 日志片段；
  默认目标分别是 BWG `fq.sciman.top:33387` 与 ZZ `zz.sciman.top:12378`。
  obfs 车道不做 masquerade，因为 salamander 会在协议层之前拒绝未混淆报文。
- `scripts/nginx_tls_stealth.ps1`：`server_tokens off` 去掉 `Server: nginx/<版本>`，
  并给**每个对外 TLS 端口**加 `ssl_reject_handshake on` 的 `default_server`，让未知 SNI
  握手失败而不是回本域名证书。端口来自 `scripts/lib/proxy_tls_ports.py`，它同时读在线
  REALITY 配置（bwg `33387`、zz `35622`）与 `conf.d` 里实际服务这些端口的 snippet，
  所以订阅/伪装端口（zz `12378`）也在覆盖范围内。只 `nginx -s reload`，不重启服务；
  Apply 后必须同时验证真 SNI 仍可用、未知 SNI 被拒、`Server` 头无版本，任一不满足即回滚。
  **2026-11-15 审查发现 zz `12378` 一直缺失**：旧推导只看 REALITY target，`12378` 不是
  target，于是它对任意 SNI 都回 `CN=zz.sciman.top`，而真实网站会回 `unrecognized_name`，
  一个 ClientHello 就能把这台主机归为代理——同一时刻漂移门仍报 `stealth=applied`。
  现在 `reality_alt_sni_lane.ps1` 的备用 vhost 端口也用同一份推导，并在该名已被别的
  vhost 占用时 `REFUSE standby_name_already_owned`，不再重复写 `server_name`。
- `scripts/xhttp_nginx_front.ps1`：把 XHTTP TLS 车道从裸 Xray 监听改为
  `dokodemo 0.0.0.0:<公开端口> → 127.0.0.1:15994(nginx) → 127.0.0.1:<inbound>`。公开端口必须
  留在 Xray 的 `inbounds[1]` 上：vasma 用 `inbounds[1].port` 取订阅端口，菜单重配还会重写
  这个 dokodemo；若 nginx 直接占用公开端口，重配时两者抢端口会把 xray 启不起来。nginx 在
  回环端口用同一证书终止 TLS、未知路径回落伪装页、未知 SNI 拒绝，`location ^~ <path>` 反代
  到内层（内层降为 `security: none`）。客户端订阅字段不变。生成物由单一模板渲染并与远端
  文件逐字节比对，模板变化会报 `xhttp_front_template=stale` 并按 drift 重写；只有入站 JSON
  真的变化（或 xray 不在跑）才 restart xray，纯模板修正只 reload nginx。前置不再转发
  `X-Real-IP` / `X-Forwarded-For`：内层入站没有 `sockopt.trustedXForwardedFor`，转发会被
  Xray 忽略并给每个请求写一条 warning 到 `error.log`。从旧版“nginx 直占公开端口”迁移时
  还要 restart 一次 nginx 才能真正释放端口。
TLS-XHTTP 订阅节点固定发布 `mode=packet-up`，REALITY-XHTTP 保持 `mode=auto`，服务端
仍为 `mode:auto` 以兼容旧客户端。依据：上游 #6797（xmux 连接/OOM 泄漏）已在
v26.10.17 随 x/net 升级修复并包含于现网 26.10.31，但 #7296（XHTTP server 关闭序列
化）仍是未合并 draft；2026-11-09 同机重复探测中，zz 的 `stream-one` 多次出现连续
超时，而两机 `packet-up` 各 `10/10` 成功——经验证据仍然支持 packet-up。该选择牺牲
少量请求聚合效率换取独立故障域的稳定性，不代表 XHTTP 已通过中国运营商自然流量验收。
  drift 门禁同时要求受管 XHTTP 服务端入站仍为 `mode:auto`；服务端漂移会报
  `xhttp_front=server-mode`，不会继续把固定客户端模式当作有效契约。

- `scripts/cdn_fallback_lane.ps1`：在 bwg 上新增 Cloudflare 兜底车道。客户端连
  `cdn.sciman.top:2087`（任意播边缘），CF 以 Full/strict 回源 `2087`，源站 nginx 用通配符
  证书终止 TLS 并把随机路径 `/l7kcDNws` 反代到 `127.0.0.1:45989` 的 VLESS+WS 入站，其余
  路径回落伪装页。DNS 记录由 `-Apply` 通过 acme.sh 里的 CF token 建/改成橙云；token 只有
  DNS 权限，改不了 SSL 模式，所以首次应用要确认 zone 是 Full/Full (strict)。该车道不进
  vasma 订阅，客户端链接另存为 `%APPDATA%\vps-ssh-launcher\cdn-lane-client.txt`。Xray 26
  已把 WebSocket 标记为弃用（尚未移除）；迁移到 XHTTP 需先单独验证 CF 的 SSE/长连接行为，
  触发条件是 Xray 正式移除 WS，或该车道实测速率不可接受。
  2026-10-31 实测（`cdnx.sciman.top:2096` 临时拓扑，已清理）：同一边缘端口伪装页 `200`，
  而 XHTTP `mode=auto` 与 `mode=packet-up` 均为 `000`——**XHTTP 不能走 Cloudflare**，
  原因是 CF 会缓冲/重整请求体，破坏 XHTTP 的流式 POST + 长 GET 时序。另外 CF 只代理
  `443/2053/2083/2087/2096/8443`，其它端口边缘直接 `530`。因此 CDN 侧只保留这一条 WS
  车道，不加第二条传输，也不加第二个边缘端口（用户 2026-10-31 决策）。
  无 CF API token 时，橙云判定不再采用“解析结果不等于源站 IP”这一弱条件；脚本读取
  Cloudflare 官方 `ips-v4`，要求所有 A 记录均落在其发布网段内。网段获取失败记为
  `unverified`，非 CF 地址记为 `not-proxied`，两者都不会被报告为健康。
- `scripts/cdn_origin_cert_sync.ps1`：zz 的 acme 账号没有 Cloudflare DNS token，
  无法自行签发通配证书，CDN 回源继续使用 bwg `*.sciman.top` 的副本。该脚本从 bwg
  读取证书/私钥，校验证书覆盖 `zzcdn.sciman.top` 且公私钥匹配，备份 zz 旧文件后
  原子替换、`nginx -t`、reload，并用 `openssl s_client` 证明 2087 实际返回新叶子；
  默认只读，`-Apply` 才写；先比对 bwg/zz 的 DER 叶子与 zz 实际服务叶子，一致时不
  传输私钥。bwg 的 `*.sciman.top` 由
  `/etc/cron.d/vps-launcher-v2ray-agent-renewtls` 每日 01:30 自动续期，zz 的副本不在
  该 cron 管辖内，因此本机任务 `VPS-SshLauncher-ZZ-CertSync` 每日 20:10 以 `-Apply`
  运行；`tls-expiry` 仍会在 14 天内到期时报警。私钥只出现在 base64 远程载荷中，
  输出只有 SHA-256 指纹。
- `scripts/firewall_baseline.ps1`：维护独立的 `inet vps_launcher_guard` 表，不改写
  vasma/Docker 规则。INPUT 默认 drop，首条规则丢弃带 IP options 的 IPv4 TCP 包
  （`meta l4proto tcp ip hdrlength > 5 drop`，CVE-2026-98432 的 Ubuntu 官方 nftables
  缓解；noble 尚无修复内核前必须保持），随后只放行当前公开 TCP/UDP 服务、SSH、loopback、
  ICMP 和 DHCP；PREROUTING 将 UDP `20000-20999` 重定向到 obfs `8444`，OUTPUT 对主机自身
  发往本机公网地址的跃点探针做同路径 hairpin。systemd oneshot 负责开机重放，drift
  比较完整规则文件，并把 `nft -j` 实时 INPUT 规则与契约逐条比对；除 policy drop 外，
  TCP/UDP 端口集合、规则顺序和任何额外 accept 规则也必须完全一致，避免“规则文件没变、
  但 live 表多放行 22 端口”仍报 applied。`zz` 的单域名证书 `zz.sciman.top` 走
  Let's Encrypt HTTP-01 standalone 续签，默认被 `vps_launcher_guard` 丢弃 `tcp/80`；
  `scripts/v2ray_agent_renewtls_cron.ps1` 仅在 `zz` 续签窗口按 handle 临时放行
  `tcp dport 80`，并在返回与 `status_on_exit` `trap` 中精确删除，不得永久开放 80 端口。

所有入口都使用 `/run/vps-ssh-launcher-maintenance.lock`，Apply 前先备份，失败时
尝试恢复并输出 `ROLLBACK_VERIFIED` 或 `ROLLBACK_FAILED`。不应并行执行它们，也不应
把 read-only 输出解释为客户端活体验收。

SSH 通道断开时远程 Bash 会收到 `HUP`；事务型入口把它与 `INT`/`TERM` 同等处理，
在回滚入口马上解除全部 signal trap，写入和复验成功后再解除一次，避免回滚重入或
“已成功但后被挂断又回滚”。CDN 门禁比较完整渲染模板，而不是只看 HSTS/404 等少数
幸存行，因此丢失 `default_server`、`ssl_reject_handshake`、流式超时或 WS Upgrade
指令都会变成 `cdn-fallback` 漂移。

## 车道与订阅汇总

| 主机 | 车道 | 公开端口 | 在订阅中 | 对应漂移族 |
| --- | --- | --- | --- | --- |
| bwg | VLESS+REALITY+Vision | TCP 443 | 是 | reality-shortid / reality-target / nginx-stealth |
| bwg | VLESS+REALITY+XHTTP | TCP 21470 | 是 | 同上 + xray-port-collision |
| bwg | VLESS+TLS+XHTTP（nginx 前置） | TCP 10094（dokodemo→15994→45988） | 是 | xhttp-front |
| bwg | Hysteria2 base | UDP 443 | 是 | hysteria2-masquerade |
| bwg | Hysteria2 obfs | UDP 8444 | 否（手工配置） | hysteria2-obfs |
| bwg | CDN VLESS+WS（Cloudflare） | TCP 2087（CF 边缘，回源 2087） | 否（手工配置） | cdn-fallback |
| bwg | 备用 SNI（`static.sciman.top`，复用 443/21470 入站） | 同端口，仅换 SNI | 是（`reality-vision-alt` 节点） | reality-alt-sni |
| bwg | 合并订阅（7 节点） | 静态文件 `/s/merged/<token>`（33387 与 2087 均可取） | 是（替代手工导入） | merged-sub |
| zz | VLESS+REALITY+Vision（xray） | TCP 443 | 是 | reality-shortid / reality-target / nginx-stealth |
| zz | VLESS+REALITY+XHTTP（xray） | TCP 21470 | 是 | 同上 + xray-port-collision |
| zz | VLESS+TLS+XHTTP（nginx 前置） | TCP 10094（dokodemo→15994→45988） | 是 | xhttp-front |
| zz | Hysteria2 base | UDP 443 | 是 | hysteria2-masquerade |
| zz | Hysteria2 obfs | UDP 8444 | 否（手工配置） | hysteria2-obfs |
| zz | CDN VLESS+WS（Cloudflare） | TCP 2087（CF 边缘，回源 2087） | 否（手工配置） | cdn-fallback |
| zz | 备用 SNI（`static-zz.sciman.top`，复用 443/21470 入站） | 同端口，仅换 SNI | 是（`zz-reality-vision-alt` 节点） | reality-alt-sni |
| zz | 合并订阅（7 节点） | 静态文件 `/s/merged/<token>`（12378 与 2087 均可取） | 是（替代手工导入） | merged-sub |

订阅发布由 vasma 托管（菜单 `7→6→y`，salt 复用、URL 不变）；bwg 现为
3×VLESS + 1×Hysteria2 共 4 个核心车道，zz 也已完成同构（含 2026-11-01 补齐的
第二 SNI）。公开 XHTTP 端口必须留在
xray 的 dokodemo 上：vasma 用 `inbounds[1].port` 取订阅端口，nginx 直占公开端口
会在菜单重配时与 xray 抢端口。

## 合并订阅（按主机生成 6/7 节点一个 URL）

vasma 只发布它自己管理的入站，所以 Hysteria2 obfs（8444）和 Cloudflare 车道永远
不在它的订阅里；不使用合并订阅时才需要额外手工导入。`scripts/merged_subscription_lane.ps1`
从在线配置读凭据，把主机当前的全部活动车道合成一份 base64 列表，写到共享静态根
`/usr/share/nginx/html/s/merged/<token>`，由现成 vhost 的 `location /` 直接服务，
不改 vasma 的 nginx 文件、不动订阅盐：

- 直连入口：`https://fq.sciman.top:33387/s/merged/<token>`
- CDN 入口：`https://cdn.sciman.top:2087/s/merged/<token>`（源站 IP 被封时仍可取）
- 第二直连入口：`https://static.sciman.top:33387/s/merged/<token>`（精确封锁主 SNI 时仍可取）

`<token>` 由本机生成并保存在 `%APPDATA%\vps-ssh-launcher\merged-sub-token.txt`，
完整 URL（三入口各一行）落在同目录 `merged-subscription-url.txt`（含全部凭据，勿外发）。
主入口受 **IP 封锁** 影响时，CDN 入口通常仍可取；若只是域名或端口的精确封锁，第二直连
入口是本地恢复路径，三者不是同一个故障域的替代品。应用：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\merged_subscription_lane.ps1 -Profile bwg -Apply
```

vasma 重装或菜单重配可能轮换 UUID / Hysteria2 口令，旧列表会静默失效，因此漂移门禁
的 `merged-sub` 校验准确的节点数（设备异结构变化的 6/7 节点，不放宽为“至少 6”）、
UUID 和第二 SNI 节点；`merged-sub-fetch` 再从直连回环下载一次，并验证 Hysteria2 URL
的认证口令没有在 URI 导入中丢失。两者任一失败都重跑上面的 Apply。节点标签只用 ASCII
的 `--reality-vision` / `--reality-vision--alt` / `--xhttp-reality` / `-hy2-obfs` 等格式。
**标签与 URI 里不能出现可被当作版本号的数字**：V2Ray 系客户端（含 Rust/Go 内核）把
第一次出现的 `-([0-9]+)` 当成节点版本，按 `-` 切分时会被改写成 `[版本]` 前缀，已见 v2rayN
实测；Hysteria2 obfs URI 因此固定写成 `:8444/?…`（尾部斜杠），让 `-<payload>/?` 后的
预版本字段为空，密码首字符即使是数字也不被判成版本号。

日常 `scripts/vps_maintenance.ps1` 的 BWG 只读观察也运行 lane acceptance，并显式使用
`-PublicName fq.sciman.top -RealityPublicPort 443`。因此它同时检查回环与客户端实际
使用的公网 REALITY 路径；这仍是本机发起的受控握手，不证明外部成员网络可达、长期质量
或自然客户端已通过验收。zz 的日常入口不会把上述 BWG 参数带到另一台主机。

## zz 同构 bwg（2026-10-31）

zz 原本只有 sing-box（REALITY 22752 + Hysteria2 443/8444）。为与 bwg 同构补齐了：

- `xray` 与 bwg 同版本（两台现为 26.10.31，binary sha `cc4b84d3…`）安装在
  `/etc/v2ray-agent/xray`，服务启用；
  REALITY Vision 走 `dokodemo 443 → 127.0.0.1:45987`，`target=zz.sciman.top:35622`。
- XHTTP REALITY 在 `21470`（路径 `/zzxHTTP`），XHTTP TLS 在 `10094`，内层
  `127.0.0.1:45988`，由 `scripts/zz_xhttp_nginx_front.ps1` 管理
  （`vps-launcher-zz-xhttp-front.conf`，dokodemo tag `zz-xhttp-front`）。
- sing-box 只保留 Hysteria2 443/8444；原 REALITY 入站已移出并备份。
- vasma 订阅由 `scripts/zz_subscription_republish.ps1 -Profile <bwg|zz>` 原地重写（salt 文件名不变，
  URL 不变）：同时更新 `subscribe_local/default/<email>` 和客户端实际下载的
  `subscribe/default/<md5(email+salt)>`，REALITY 节点从 22752 指向 443，并补回
  nginx 前置后的 XHTTP TLS 节点（10094）。只写本地文件会让 URL 一直返回旧节点：
  2026-11-01 审查发现线上仍是 10 月 4 日的 2 节点列表（REALITY 指向退役的 22752），
  修复后 `-Apply` 输出 `zz_sub_nodes=5 tls_node=1`、`zz_sub_http=200`。vasma 菜单
  重配后需重跑；`clashMeta` / `sing-box` 两种订阅仍由 vasma 自己生成，本车道不重写。
- CDN 车道：`zzcdn.sciman.top:2087`，回源证书用从 bwg 同步的通配证书
  `/etc/v2ray-agent/tls/cdn.zz.sciman.top.crt`。

**三级子域陷阱**：Cloudflare 通用证书只覆盖 `*.sciman.top`（一层），所以
`cdn.zz.sciman.top` 在边缘就会握手失败（schannel `SEC_E_ILLEGAL_MESSAGE`），与回源
无关。zz 的 CDN 主机名必须是二级子域（当前用 `zzcdn.sciman.top`）。另注意 CF 源站
加密模式为「完全（严格）」，源站证书必须覆盖该主机名，故不能用只含 `zz.sciman.top`
的单域证书。

zz 的合并订阅写入 `merged-subscription-url-zz.txt`，直连入口
`https://zz.sciman.top:12378/s/merged/<token>`，CDN 入口
`https://zzcdn.sciman.top:2087/s/merged/<token>`，第二直连入口
`https://static-zz.sciman.top:12378/s/merged/<token>`。

### zz 备用 SNI 补齐（2026-11-01）

bwg 的 REALITY 入站同时接受 `fq.sciman.top` 与 `static.sciman.top`，zz 之前只有单一
`zz.sciman.top`：一旦 GFW 精确封锁该主机名，zz 的 5 条直连车道同时失效，只剩 CDN。
2026-11-01 已补上 zz 的第二 SNI：先在 Cloudflare 给 `static-zz.sciman.top` 建一条
灰云（DNS-only）A 记录指向 zz 公网 IP，再 `reality_alt_sni_lane.ps1 -Profile zz -Apply`
（REALITY 握手 + 客户端出口取一次作验收），随后 `merged_subscription_lane.ps1
-Profile zz -Apply` 重新发布；原有六个基础节点保留，再追加
`zz-reality-vision-alt`，合并订阅因此从 6 个节点变为 7 个。
这与 bwg 的 `static.sciman.top` 是对称结构；两个名字都在同一张通配证书覆盖范围内。

### 备用入口必须通过主机名校验（2026-11-09）

第二直连入口是"主 SNI 被精确封锁"时的恢复路径，因此它的证书必须覆盖自己的名字。
2026-11-09 审查发现 zz 的这一条**一直是坏的**：`static-zz.sciman.top:12378` 落在
`zz.sciman.top` 单域证书的 vhost 上，`curl -k` 返回 200，而任何做主机名校验的
客户端都以 `no alternative certificate subject name matches` 失败。也就是说
"主名字被封时去用备用入口"这一步会直接失败。同一次审查还确认：大多数车道的
TLS 1.2 cipher 集合来自 nginx 全局默认，与 vasma vhost 显式列出的三个 ECDHE 套件
不一致——按 IP:端口 探测就能把这些"伪装站"与"代理前端"分开。该项已在本批收敛，
见下文"已收敛与被放弃的指纹"。

修复：

- `reality_alt_sni_lane.ps1` 在把备用名字挂到 REALITY 回落端口之外，还在订阅端口
  生成 `/etc/nginx/conf.d/vps-launcher-alt-sni-sub.conf`（同一张证书、同一静态根，
  不新增代理和凭据面）。幂等短路现在要求两个 vhost 都在位，否则只补 vhost、不重启
  xray；验收判据是 `alt_sni_standby_handshake=ok`（`openssl x509 -checkhost`
  而非"握手成功"）。失败回滚会删掉本次新建的该文件。
- `merged_subscription_lane.ps1` 发布前用系统 CA 库做一次真实 GET，输出
  `merged_sub_standby_verify=verified|unverified`；不会用 `-k` 掩盖失败。
- 漂移门禁新增 `alt_standby_vhost` 与 `merged_sub_standby` 两行判据。bwg 的回落端口
  就是订阅端口（33387），因此那里报 `not-needed same-as-fallback`；zz 报
  `alt_standby_vhost=ok port=12378`。任一不满足都归入 `reality-alt-sni` 漂移，
  `proxy_hardening_lane_recover.ps1` 可直接重放该车道。


## 漂移门禁（vasma 重装后必查）

vasma 重装或菜单里重新配置协议时，`initXrayConfig`/`initSingBoxConfig`/`nginxBlog`
会重新生成 06/07 源配置和静态根，把空 shortId 与默认页装回去。此时 Xray/sing-box
服务照常 active、订阅照常可用，**没有任何告警**，只有主动探测面变宽了。

```powershell
pwsh -NoProfile -File .\scripts\proxy_hardening_drift.ps1 -Profile bwg   # 或 zz
```

判据是最后一行 `HARDENING_DRIFT=NONE`（退出 0）；出现
`HARDENING_DRIFT=camouflage,reality-shortid,reality-params,reality-target,reality-flow,reality-alt-sni,nginx-stealth,xhttp-front,xray-port-collision,hysteria2-obfs,hysteria2-masquerade,cdn-fallback,merged-sub,merged-sub-fetch,vasma-sub,tls-expiry,stale-firewall,firewall-baseline,host-security`
的任一子集即退出 3，
按列出的 lane 名重跑对应 `-Apply`。该脚本只读，不获取锁、不重启服务，可安全放进
日常巡检；它已接入 `scripts/vps_maintenance.ps1` 的 observe 路径，因此
`VPS-SshLauncher-BWG-Observe` 每日 20:00 会跑一次漂移门禁和车道验收（BWG 含公网
`fq.sciman.top:443`，同时保留 loopback 检查），
漂移或验收非 PASS 会让任务以非零退出，并在
`%LOCALAPPDATA%\vps-ssh-launcher\maintenance-runs\*.log` 留下 `HARDENING_DRIFT=`
与 `ACCEPTANCE_RESULT=` 判据行。`-Apply`/`-AutoApply` 路径不跑这两项，避免给计划内的
远端写入叠加额外耗时。`hysteria2-masquerade` 会同时校验唯一的 UDP 443 base inbound、精确的
profile 默认 HTTPS 目标和 `rewrite_host=true`；若曾用 `-MasqueradeUrl` 指定自定义目标，
巡检时也必须传同一个 `-MasqueradeUrl`，否则会按默认目标报告漂移。

`host-security` 校验当前主机对 `CVE-2026-98432`（IPv4 TCP use-after-free，CVSS 9.8）
的缓解姿态。**2026-11-10 核实：Ubuntu 24.04 至今没有任何修复版内核**——6.8.0-149
仍被上游标为 vulnerable，本车道早期“-149 即修复”的阈值是假阳性，已废除。真实的
缓解是两层叠加：Xray ≥26.10.31 的应用层 MPTCP 缓解（`net.mptcp.enabled=0` 同时在
运行时与 sysctl 持久化），加上 guard 表 INPUT 首条的 IP-options drop（Ubuntu 官方
nftables 缓解）。两层齐备输出 `kernel_cve_2026_98432=vulnerable` +
`ip_options_drop=present` 并判 `host_security=ok`；nft 规则或任一应用层控制缺失即
drift。内核补丁仍是根治：Ubuntu 发布 noble 修复 ABI 后，把 drift 脚本里的
`noble_fixed_abi` 设为该版本，再按单机维护流程更新内核、受控重启并复验；恢复入口
不自动重启服务。

zz 另有 `VPS-SshLauncher-ZZ-Drift` 每日 20:30 运行同一门禁，日志写
`%LOCALAPPDATA%\vps-ssh-launcher\maintenance-runs\drift-zz-*.log`，退出码即任务结果。
任务带 `-Apply` 时只把具名漂移交给 `proxy_hardening_lane_recover.ps1`，后者复用已
有硬化入口的锁、备份和回滚，并在最后重跑门禁；健康主机只输出
`RECOVERY_RESULT=NONE`，不会重启服务。`reality-target`、`reality-flow`、
`xray-port-collision`、`cdn-fallback`、`tls-expiry` 仍需人工决策，自动入口不会盲改。它当前是 Interactive
登录态任务（登出时不运行）；提权后可改为 S4U，与 BWG 的
`VPS-SshLauncher-BWG-Observe` 对齐。

`vasma-sub` 解码 `/etc/v2ray-agent/subscribe/default/*`（客户端真正下载的那一份），
要求 TCP REALITY 节点端口等于在线 dokodemo 的公开端口，并在存在 nginx XHTTP 前置时
要求列表里出现 `security=tls&type=xhttp` 节点。它专门拦“本地文件改对了、对外 URL
仍是旧列表”的半发布状态；两机按需用 `zz_subscription_republish.ps1 -Profile <bwg|zz> -Apply`
修复。该脚本保留历史文件名以兼容既有恢复入口，但已按 profile 动态生成节点名和状态。

`merged-sub-fetch` 是 `merged-sub` 的补充而非重复：前者验文件中的凭据和节点完整性，
后者真实请求 `/s/merged/<token>`，避免 URL 200 但客户端导入不了、或 Hy2
URL 的 userinfo 被截断而仅靠节点数仍判绿。直连回环被封不会让门禁从主机外部探测失败；
公网、中国网络的切换仍由 `proxy_lane_acceptance.ps1 -PublicName` 和真实客户端负责。

`tls-expiry` 从 `nginx -T` 收集所有 `ssl_certificate`，14 天内到期即漂移。它覆盖
REALITY 回落站、XHTTP 前置、CDN 回源和 Hysteria2 共用的证书。zz 的 CDN 回源证书
`/etc/v2ray-agent/tls/cdn.zz.sciman.top.crt` 是从 bwg 同步的通配证书副本，zz 本机的
`renewtls` 只续 `zz.sciman.top`，所以 bwg 通配证书续期后要把新的 crt/key 同步到 zz；
`tls-expiry` 只提前报警，不会自动跨机复制。

`reality-target` 校验 Xray 与 sing-box 两侧 REALITY 的回落目标：`target`/`dest` 的
主机名必须等于 `-MasqueradeUrl` 的主机名，`serverNames`/`server_name` 也必须包含它。
vasma 全量重装会按 `realityServerName:realityDomainPort` 重写这两个字段，若在
“是否使用本域名作为 Reality 目标域名”处答 `n`，它会挑一个随机公网站点，443 上就会用
别人的证书回应 `fq.sciman.top`，既是成人可辨的 REALITY 特征，也让主机变成该站点的
转发器。出现该漂移时重跑一次 vasma 并答 `y`（目标端口即订阅/伪装 vhost 端口），或把
两个来源文件的 `target`/`serverNames` 改回本域名后 `xray run -test` 并重启。端口不做
断言：bwg 回落 `33387`、zz 回落 `35622`，只要主机名一致即可。

`reality-flow` 校验 TCP REALITY 入站每个 user/client 仍带 `flow: xtls-rprx-vision`。
Vision 是 **per-user 的 VLESS 字段**，不是传输层设置：vasma 菜单在 Vision 提示处答 `n`
会留下一个能正常认证、但内层握手退化成普通 TLS 的入站，而这正是上游所说的
“TLS-in-TLS 已经被针对”的特征。两核都要查（xray `settings.clients[].flow`、sing-box
`users[].flow`）。这是 operator decision，`proxy_hardening_lane_recover.ps1` 不盲重放：
重新走 vasma 并在 Vision 提示处答 `y`，或直接在两个源文件里补回字段后 `xray run -test`
再重启。`merged-sub` 同时比对已发布列表里 Vision 节点的 `flow` 与在线入站的实际值，
所以旧版本硬编码 `flow=xtls-rprx-vision` 渲染出来的列表会显形为漂移，而不是静默保留
一个客户端一发包就失败的节点。

REALITY 目标站当前为本域伪装 vhost（bwg `fq.sciman.top:33387`）：同 IP、同证书、
回落页与真实站点完全一致，主动探测者拿不到可区分响应。若未来必须更换 dest，按
官方 README 的判据选：TLS 1.3 + H2、无重定向、离服务器近、非被墙 SNI（被墙域名
作为 serverNames 会在 ClientHello 阶段就被 RST）、支持 OCSP；注意 mldsa65 需要
回落目标证书 >3500 字节。改 dest 属双核联动写操作，须走单机 apply + 验收批次。

### REALITY 参数面复核（2026-11-18）

- **shortId 长度才是熵，不是“非空”**：上游把 hexadecimal shortId 解码进一只零初始化的
  8 字节缓冲，也就是**在右侧补零**（官方文档举例 `aa1234` ≡ `aa12340000000000`），所以
  “短值”并不是另一种 id，而是高位很少的几个字节加一串零的可枚举值。现网两机均为 16
  字符；任何短于 16 的值都等价于“所有用同一模板的客户端共享同一个 shortId”。
  （注：早期本节曾写成 `17` ≡ `1700000000000000`，那是错的——右补齐才是上游语义。）
  漂移门禁新增 `reality_shortid_short=` 输出，双核（xray `shortIds`、
  sing-box `short_id` 字符串或列表）任一出现短值即报 `reality-shortid`；恢复用
  `reality_shortid_harden.ps1` 或直接改成 16 字符并 `xray run -test`。
  **2026-11-18 shortId 轮换：已执行，但当晚被回滚，当前状态是“两台共享同一把钥匙”。**
  轮换曾把两台改成独立随机 id（指纹 `152e768c…` / `6564c544…`），随后同一晚的一次
  vasma 菜单重配与人工修复把配置写回原值（sha256 前缀 `2a7dc072`），订阅也按现值重发，
  因此**现在两台共用的仍是同一个 16 字符 id**。这是已知的剩余风险，不是已完成项；
  待单独窗口处理（见下）。
  验收判据行不再打印 `sid=`，只报端口。轮换用备份在 `/var/backups/reality-shortid-roll-*`。
  再轮换时的唯一正确顺序（每步后都要回读比对 SERVER 与 published）：两台同时改服务端 →
  立即 `zz_subscription_republish.ps1 -Apply` → `merged_subscription_lane.ps1 -Apply` →
  重启 xray → 跑 `proxy_lane_acceptance.ps1` 与漂移门禁。
  **2026-11-18 收尾（重要）**：当晚一次 vasma 菜单重配（07/12 两个 REALITY 入站）
  静默把 shortId 换成新值，随后的人工修复又把它写回原来那个两台共用的旧值
  （sha256 前缀 `2a7dc072`）；期间车道内一次 `reality_shortid_harden` 再覆盖过一次。
  教训是**顺序**：先发布订阅还是先改服务端都会造成客户端与发布物错位，正确顺序只有
  「改服务端 → 立即重发两份订阅 → 重启 → 验收」，且每一步之后都要回读比对
  `SERVER` 与 `published` 是否一致。收尾状态：两台服务端同为旧共用值、两份订阅按
  服务端现值重发、六条公网入口一致、两台 `ACCEPTANCE_RESULT=PASS` 与
  `HARDENING_DRIFT=NONE`。轮换本身**已明确推迟**：客户端刚拿到重发后的列表，
  同一晚再轮换会造成第二次全量断连，须单独安排窗口并做订阅切换。
  部署侧另有一条硬性要求：**按单台顺序执行**，bwg 验收通过后再动 zz。
  **2026-11-19 drift 门禁补盲**：当晚暴露的最后一个盲区是 published 与 conf 的
  shortId 维度没有等价检查（UUID/flow 都有）。门禁现以 `reality-shortid-live` 段
  （按上游右补齐到 16 hex）提取 conf 侧非空 id 集，`merged_sub_shortid=` 与
  `vasma_sub_shortid=` 分别对两份 published 面做集合等价判定，漂移走既有
  `merged-sub` / `vasma-sub` lane 恢复接线；判据行只报 match/mismatch，不打印值。
  **2026-11-19 二次轮换已执行（终态）**：用户裁决当场执行。两台 conf 各自生成独立随机
  16 hex（服务器端 openssl，值不落任何文档/判据行/记忆），四路订阅面重发，双机回环真
  握手、URL 实拉、`merged_sub_shortid=match`/`vasma_sub_shortid=match` 全 PASS。执行
  序列即轮换清单：rotate（备份→sed→restart→443 校验）→ 回环握手 →
  `zz_subscription_republish.ps1 -Apply` ×2 → `merged_subscription_lane.ps1 -Apply` ×2 →
  drift+URL 终验 → 客户端刷订阅。**vasma 会在 xray restart 后自动把其订阅面收敛到新
  conf**（lane 报 applied=no-op 即此信号），merged 静态面必须显式 -Apply；未随订阅走的
  Office clone 节点（bwg-reality-vision 仅改 addr/port）须手动同步新 ShortId。
  备份：`conf/backup-shortid-roll2-*`。至此两台不再共享任何 REALITY 标识符。
- **`minClientVer` / `maxTimeDiff` 不是安全参数**：二者只在 AEAD 认证通过后参与判定，
  主动探测方过不了这一步，所以它们拦不住探测；一旦设置，却会把“时钟偏差超过阈值”
  的合成 ClientHello 精确送进回落路径。现网两机参数的 JSON 值是 `minClientVer=1.8.2`
  `maxTimeDiff=70000`（vasma 的 2021 年遗留值），漂移门禁把它们报为
  `reality_minclientver=` / `reality_maxtimediff=`，且**单独成车道** `reality-params`
  （2026-11-18 起）。
  - 恢复入口是 `scripts/reality_params_harden.ps1`（默认只读；`-Apply` 备份整份
    `xray/conf` → 置空两个字段 → 整目录 `xray run -test` → `systemctl restart xray` →
    回读复核，失败 `ROLLBACK_VERIFIED`）。`proxy_hardening_lane_recover.ps1` 的 zz 自动
    恢复已把它映射到 `reality-params`，实测 `RECOVERY_RESULT=RECOVERED lanes=reality-params`。
  - 它不碰 shortIds：shortIds 发布在订阅里，换值必须与 `merged_subscription_lane.ps1`
    重发同批，所以短 shortId 仍留在 `reality-shortid` 车道里等人工/协调处理。
  - 2026-11-18 已对两机 `-Apply`：bwg `07_VLESS_vision_reality_inbounds.json` +
    `12_VLESS_XHTTP_inbounds.json`，zz `07_zz_reality_vision.json` +
    `12_zz_xhttp_reality.json`；两台 `proxy_lane_acceptance.ps1` 均 `ACCEPTANCE_RESULT=PASS`
    （含公网 REALITY、XHTTP 21470/10094、CDN、Hysteria2 base/obfs/跳跃）。
  - **vasma 重装或 sing-box 重装会把它写回 `1.8.2/70000`**，漂移门禁会报
    `HARDENING_DRIFT=reality-params`，重跑上面的 `-Apply` 即可。
- **纯 HTTP 探测面已收敛**：TCP 443 / 21470 收到明文 HTTP 时返回 `400 Bad Request` +
  `Server: nginx` + `248` 字节的居中 `nginx` 页面（两机逐字节一致）。该指纹是判“是否
  nginx 前置”的常用特征。只在 `Server` 版本号已由全局 `server_tokens off` 收敛的层面做了
  补强检查（漂移输出 `camouflage=server-tokens-off|on|unknown`）；把该响应整体改写成
  站点体属于 `ngx_lua` 级改写，现网 nginx 未编译 lua 模块，本轮不做，也不引入新依赖。

## UDP/QUIC 阻断预案

两条 Hysteria2 车道（UDP 443 base + UDP 8444 obfs）对“UDP 被区域性封锁/限速”的
防线分层：

1. **端口级封锁**（只封 443/udp）：8444 obfs 备用车道不受影响，客户端切 obfs 节点。
2. **UDP 全封或 QoS**：回退 TCP 车道（bwg 与 zz 均有 443 REALITY Vision、21470
   REALITY XHTTP、10094 XHTTP TLS），订阅全量可用。
3. **端口跳跃（port hopping）**：`firewall_baseline.ps1` 已把 UDP
   `20000-20999` REDIRECT 到 obfs `8444`；合并订阅的 `*-hy2-obfs` 节点带
   v2rayN 兼容字段 `mport=20000-20999`，同时保留可连接的单一主端口 `8444`。
   v2rayN 当前不解析带逗号的 authority 多端口，使用该形式会整条跳过 obfs 节点。
   它只对“固定 UDP 端口/单端口封锁”有帮助；UDP 整体封锁时仍回退 TCP，且不会与
   Mimic 混用。firewall 规则、systemd 持久化和 live policy 都由
   `firewall-baseline` drift 审计。

### Hysteria2 新混淆与客户端边界

Hysteria2 官方和 sing-box 1.14.4 已支持实验性的 `gecko` 混淆，它会在 salamander
基础上随机分片和填充 QUIC 握手包。现网继续使用兼容面更广的 `salamander`：切换
`gecko` 会改变协议层，所有客户端必须同步升级并支持该类型；在真实客户端矩阵验证前
不应拿生产订阅做实验。若未来观察到“QUIC 握手特征被针对性阻断”，再单独建立第三
obfs 车道并按单机 Apply、负向探测和客户端导入流程验收。

### Cloudflare 端口与地域边界

Cloudflare 官方代理默认支持 2087，但“中国网络（China Network）”只支持 80/443。
现有 CDN 备用入口使用 `:2087`，因此主机侧受控握手、Cloudflare 边缘 200 和 WebSocket
隧道通过，仍不能证明中国运营商网络中的长期可用性。若要提高中国大陆场景覆盖，需要
把客户端入口迁到 Cloudflare 的 443，并引入 Origin Rule/Worker/Tunnel 一类能解耦
“边缘端口”和“源站端口”的机制；这会新增 Cloudflare 配置权限和新的故障域，本轮不做
无证据的网关重构，真实客户端回归仍是验收条件。

## Xray 26.10.31 → 26.11.9（2026-11-18）

两台同步升级，逐台执行：bwg 完成后先做主机侧验收 + zz 作为外部客户端复验，确认通过
再对 zz 换芯。

- 包来源：[`v26.11.9` Xray-linux-64.zip](https://github.com/XTLS/Xray-core/releases/tag/v26.11.9)，
  官方 sha256 `b651f7e1d9966ee2c1b1ee1bf8b52c72771824d3065dce96bbc8bcc19ed95f82`（两台各自下载校验一致）。
- 内核二进制 sha256 `e87bce586acdb9136aa5b1f1d9c8db9f1ea1d145b6d86368c7f6f662f9f6a66d`，两台的 kernel wrapper pin（`auto_update_xray.sh` 的 `TARGET_VERSION`/`EXPECTED_SHA256`）已同步重投影。
- 顺序（每台）：`xray run -test -confdir` 通过 → `systemctl stop xray` → `install` 新二进制 →
  sha 复验 → `systemctl start xray` → 端口/服务复验。回滚目录：
  bwg `/var/backups/xray-rollback-26.10.31-20261118T143242Z`、
  zz `/var/backups/xray-rollback-26.10.31-20261118T143710Z`（含旧二进制与整份 conf）。
- 验收：两台 `proxy_lane_acceptance.ps1` 均 `ACCEPTANCE_RESULT=PASS`（含公网 REALITY、
  XHTTP 21470/10094、CDN、Hysteria2 base/obfs/跳跃）；另一台作为外部客户端做 TLS/
  REALITY 握手与伪装页复验；两台 `HARDENING_DRIFT=NONE`；两份合并订阅重发后 7 节点可公网取回。

## 21470 双绑定退役（vasma 重装后必查）

bwg 的 `02_VLESS_TCP_inbounds.json` 与 `12_VLESS_XHTTP_inbounds.json` 曾同时
监听 `21470`。内核按四元组随机分发，导致 XHTTP 客户端偶发命中 TLS inbound。
若漂移门禁输出 `xray-port-collision`，先备份 `02` 文件并改名为
`02_VLESS_TCP_inbounds.json.disabled`，执行 `xray run -test`、单次重启，再用
XHTTP 客户端连续探测；确认 `21470` 仅一个监听后，按 vasma 订阅刷新流程移除旧
VLESSTCP 节点。完整备份、迁移和验收证据见
[20261031 bwg lane review closeout](../change-evidence/20261031-bwg-lane-review-closeout.md)。

## 投影前预演

```powershell
$env:VPS_SSH_LAUNCHER_RUN_INTEGRATION = "1"
$target = "$env:APPDATA\vps-ssh-launcher\target.json"

pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\nginx_camouflage_site.ps1 `
  -Config $target -Profile bwg
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\reality_shortid_harden.ps1 `
  -Config $target -Profile bwg
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\reality_params_harden.ps1 `
  -Config $target -Profile bwg
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\hysteria2_obfs_lane.ps1 `
  -Config $target -Profile zz
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\hysteria2_masquerade_lane.ps1 `
  -Config $target -Profile bwg
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\hysteria2_masquerade_lane.ps1 `
  -Config $target -Profile zz
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\nginx_tls_stealth.ps1 `
  -Config $target -Profile bwg
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\xhttp_nginx_front.ps1 `
  -Config $target -Profile bwg
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\firewall_baseline.ps1 `
  -Config $target -Profile bwg
```

预演应显示 `camouflage=applied`、`shortid_hardening=clean`、`reality_params=hardened` 和
`obfs_lane=already_configured`、`stealth=applied`、`xhttp_front=applied`；若状态不同，
先记录输出和备份路径，再单机 Apply。

## 受控验收

每台主机 Apply 后重新执行 inventory，确认服务状态、配置检查和监听端口；再从授权
客户端执行对应的 REALITY 或 Hysteria2 握手。HTTP `200`、服务 active、配置 hash 或
源片段存在都只能证明低层加载状态，不能替代 `live_accepted`。

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\proxy_lane_acceptance.ps1 `
  -Config $target -Profile bwg -PublicName fq.sciman.top -RealityPublicPort 443 `
  -ObfsPasswordFile "$env:APPDATA\vps-ssh-launcher\bwg-hysteria2-obfs-password-v2.txt"
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\proxy_lane_acceptance.ps1 `
  -Config $target -Profile zz -PublicName zz.sciman.top -RealityPublicPort 443 `
  -ObfsPasswordFile "$env:APPDATA\vps-ssh-launcher\zz-hysteria2-obfs-password-v2.txt"
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\nginx_camouflage_site.ps1 `
  -Config $target -Profile bwg -Apply
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\reality_shortid_harden.ps1 `
  -Config $target -Profile bwg -Apply
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\hysteria2_masquerade_lane.ps1 `
  -Config $target -Profile bwg -Apply
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\hysteria2_masquerade_lane.ps1 `
  -Config $target -Profile zz -Apply
```

`proxy_lane_acceptance.ps1` 的 `-PublicName` 与 `-RealityPublicPort` 会额外通过公网 DNS 名和明确的公开 Reality 端口建立
Reality、Hysteria2 base、Hysteria2 obfs 客户端连接；未提供时只做 loopback 检查。
`-ObfsPasswordFile` 从本机 `%APPDATA%\vps-ssh-launcher\` 下的 profile 专用 v2 文件读取
独立 obfs 口令；没有本机口令文件时，脚本仍会从在线配置提取凭据完成受控握手。
不要把口令写进命令历史或脚本。
同一轮还会输出 `reality-fallback`（未认证探测是否仍返回伪装页 hash）、
`xhttp-reality`（21470）与 `xhttp-tls`（10094，经 dokodemo 包装端口拨号）三条 lane，
因此订阅里的 3 个 VLESS 节点都会被真实握手覆盖，而不是只验 Vision 那一条。
obfs 的 204 成功只证明链路正常；如果正确口令失败，脚本会再用无混淆和故意错误
口令的客户端对照，排除“客户端根本没走 obfs”或“错误口令仍被接纳”的假阳性。
端口跳跃的 `hysteria2-obfs-hop-public` 在 zz 上由主机自身验证；bwg 的直连公网 IP
不支持主机自 hairpin，脚本不把它误报为失败，bwg 必须由另一台主机（例如 zz）作为
外部客户端验收，并用 `firewall_baseline` 的 PREROUTING counter 证明规则命中。
无混淆探测得到 curl 97（UDP/QUIC 可达但无完整响应）属于 `N/A/PARTIAL`，DNS
失败与超时仍按失败处理。
它仍属于从主机发起的受控验收，不等于中国网络下真实客户端或运营商的自然验收。
ZZ 的 Reality 公开端口当前为 `443`，因此该参数应传
`-PublicName zz.sciman.top -RealityPublicPort 443`。旧的 sing-box `22752` 仅保留在迁移
历史中，不能再作为当前验收端口。

ZZ 的 Hysteria2 obfs lane 已纳入漂移门禁（base 存在时缺装即报
`hysteria2-obfs` 漂移）。门禁同时比较源片段和
sing-box 合并后的运行配置：UDP 8444 有监听但运行态丢失 salamander 或口令与源片段
不一致时，输出 `runtime-missing` / `runtime-password-drift`，不会把“端口开着”
当作 “obfs 保护仍生效”。

## 停用服务的防火墙残留

zz 的 ArgoX 临时 tunnel 已于 2026-11-01 停用，但 `/etc/iptables/rules.v4` 和
live iptables 里仍有具名的 `ArgoX PORT` ACCEPT 行（30000–30010、8080）。现在
`firewall_baseline.ps1` 的独立 INPUT 链已默认 DROP，这些旧 ACCEPT 行不会再让
端口公开可达；hygiene lane 仍用于清理失效规则和避免以后切换后端时重新暴露。
`proxy_hardening_drift.ps1` 的 `stale-firewall` 只匹配这些具名行，不推断任意
ACCEPT 规则可删。

```powershell
pwsh -NoProfile -File .\scripts\stale_firewall_hygiene.ps1 -Profile zz
pwsh -NoProfile -File .\scripts\stale_firewall_hygiene.ps1 -Profile zz -Apply
```

入口先确认 `argo` inactive 且 30000–30010/8080 无监听，备份 live 规则与持久化文件，
只删除观察到的具名规则，再用持久化后端写入并在两层复验。不会整表重写、关闭 SSH、
改动 vasma 的 443/8444/21470/10094 规则或主动重启代理服务。回滚目录会打印在
`APPLY_BACKUP_DIR`。


### 验收器的 IPv4 固定（2026-11-09）

`proxy_lane_acceptance.ps1` 的 Xray 探针出站现在写死
`"sockopt": {"domainStrategy": "UseIPv4"}`。原因是 zz 是 NAT 主机：没有全局 IPv6
地址、没有 v6 默认路由，但 `getaddrinfo www.gstatic.com` 在 v4 之后仍返回 8 条 AAAA。
探针客户端用默认 freedom 策略时会选到不可达的 v6 目标，表现为 `curl-exit-35`，并
在轮次间轮换失败车道——看起来像"某条车道坏了"，实际是主机网络属性。

判据差异要分清：`curl-exit-35` 是 SSL 错误，`curl-exit-28` 才是超时。把
`-TimeoutSeconds` 从 12 提到 30 一度被用来解释该现象，但提高后仍复现，说明不是
冷启动超时；该默认值作为独立改进保留，因果解释已撤回。

Hysteria2 探针拨本机回环或本机公网 IP，不解析外部域名，因此不需要该固定。

## 验收判定的 N/A 语义

`proxy_lane_acceptance.ps1` 的 verdict 遵循两级 N/A：真正按主机架构缺席的可选
车道（如 zz 无 XHTTP、无 sing-box 的主机无 Hysteria2）记 `RESULT=N/A` 且不降级，
单机可到 `PASS`；适用于本机但无法探测的车道（REALITY 存在但伪装根缺失、
sing-box 在而 base inbound 缺失）记 `RESULT=N/A` 但触发 `PARTIAL`，使半缺失
状态显形。`FAIL` 恒为真实握手失败或源不可读。

## 主动探测实测与误判边界（2026-11-15）

这一节记录从外部 IP 看到的真实观测面，以及一次**误判**，避免后来者重复它。

**误判：HTTPS 请求返回 `400 Bad Request` 不是缺陷。** 用 .NET `SslStream` 且不指定
ALPN 时它会发 `["http/1.1"]`，而 `subscribe.conf` 的 `http2 on` 优先级高于 ALPN，
nginx 于是用 h2 接入 http/1.1 字节流，返回 HTTP/2 的 400。换成不声明 ALPN 的客户端
（Python `ssl`、Go 默认栈）所有端口都是 `200 OK / 6133` 字节，curl `--http2` 与
`--http1.1` 也都是 200。**所以 `proxy_lane_acceptance.ps1` 那类只发 `http/1.1` ALPN
的客户端拿到的 400 不构成“伪装页不可达”的证据**，验收伪装页必须用 curl 或 Python。

**未知 SNI 的判定同样要注意 ALPN。** `echo | openssl s_client -servername <未知> ` 若
声明了 h2 以外的 ALPN，可能先收到 nginx 的 HTTP/2 应用层错误而不是 TLS 告警，看起来像
“被拒绝”。判定必须看**服务端是否发出证书**：收到 `BEGIN CERTIFICATE` 才是回本域名证书
（坏），握手在证书之前结束才是拒绝（好）。`proxy_hardening_drift.ps1` 与本文所有探测
都按这条口径写。

**443 对外呈现的是普通 Go TLS 栈，不是“浏览器握手”。** REALITY 的非认证分支在
`hs.c` 仍是 `*tls.Conn` 时直接 `io.Copy` 到 dest（XTLS/REALITY `tls.go`），把 Go
`crypto/tls` 的原始字节摊给探测方；它不会以 uTLS 浏览器指纹重新握手，因为那时还没有
`clientHello` 可重放。由此可稳定观测到：443 接受 TLS 1.2（真 REALITY 只做 TLS 1.3）、
443 不回 HTTP/2，而同 IP 的 nginx 端口回。**不要**用“REALITY 出站走浏览器指纹”来反驳
这一点；那是客户端方向的行为。

**`maxTimeDiff` 是探针参数，不是安全参数。** `minClientVer`／`maxTimeDiff` 只在 AEAD
认证通过后才参与判定，探测方过不了这一步，所以它们对主动探测**没有任何作用**，却会把
“时钟偏差超过阈值”的合成 ClientHello 精确送进上面那条 Go 栈路径。`minClientVer` 默认
值在 Xray 2026-07-11 设为 `26.3.27`，又在 2026-09-08（`47cfe99`）连同告警一起回退，
现网 `1.8.2` 是 2021 年的遗留值，既不加固也无收益。

**Hysteria2 与 Cloudflare 互斥。** CF 反向代理只代理 HTTP/HTTPS 的 **TCP** 端口
（80/8080/8880/2052/2082/2086/2095 与 443/2053/2083/2087/2096/8443），整页无 UDP；
UDP 透传只存在于 Enterprise 的 Spectrum。Hysteria 官方 “Can I use a CDN?” 亦为 no。
这条分支不必再论证，Hysteria2 的 443 覆盖只能靠 TCP 车道。

**sing-box 1.14.x 客户端默认仿冒 Chrome QUIC 握手**（`disable_chrome_parrot` 关闭才停），
这是上游唯一的反指纹手段且**在客户端**，服务端无法控制。已知副作用：Ed25519 证书会
握手失败。现网证书为 `id-ecPublicKey`（ECDSA P-256），不受影响；换证书类型前需复查这一条。

**Hysteria2 的 `up_mbps`/`down_mbps` 是每客户端双向硬上限**，Brutal 会被夹到
`min(server, client)`；`ignore_client_bandwidth` 与这两个字段是 sing-box 文档明写的
“Conflict”，二者不可兼得。现网 `100/50` 是有意保留的显式上限，不随本轮变更调整。
## 已收敛与被放弃的指纹

- 裸 XHTTP 监听、nginx 版本头、未知 SNI 回本域名证书三项已由上面两个 lane 收敛；bwg 的
  `10094` 现为 `/`→伪装页 200、其他路径→nginx 404、未知 SNI 拒绝，隧道仍由验收覆盖。
- **TLS 1.2 cipher 面已收敛（2026-11-09）**：此前只有 vasma 的 `subscribe.conf` 写了
  `ssl_ciphers`，其余托管 vhost（alt-SNI、CDN 回源、XHTTP 前置）继承 nginx 默认，实际
  多协商 `ECDHE-ECDSA-AES128-SHA256` / `ECDHE-ECDSA-AES256-SHA384` 两个 CBC 套件，
  同一域名下不同端口呈现两套 TLS 参数，按 IP:端口 一次 ClientHello 即可分组。
  现在四个 lane 统一从 `scripts/lib/proxy_tls_contract.ps1` 渲染列表，与 vasma 写入
  `subscribe.conf` 的内容逐字节一致；两个 REALITY 回落端口与所有 lane 端口实测都是
  同一组 3 个 GCM/ChaCha 套件。`reality_alt_sni_lane.ps1` 的幂等短路会检查该行，
  漂移门禁的 `==tls-cipher-surface==` 逐文件比对渲染值，异常归入 `nginx-stealth`。

- 伪装根的 stock `50x.html` 已纳入 camouflage 车道清理与漂移门禁：`-Apply` 在整根
  备份后移除（被 error_page 引用则保留并声明），vasma/nginx 重装带回即报
  `camouflage` 漂移。
- 站点模板制作残留（`*.psd`、`*.zip`、`psd/`、`__MACOSX/`、`._*`、`.DS_Store`、
  `Thumbs.db`、`Dockerfile`、`README.md`、`manifest.json`、`precache-manifest.*`、
  `*.worker.js`）也属于可辨识的“手工拼装伪装站”特征：主动探测者请求
  `/img/pro.psd`、`/html4.zip`、`/README.md` 之类会直接命中原始素材。camouflage 车道
  在整根备份后把这些**未被任何服务页引用**的残留一并清除（`/s/` 合并订阅目录被
  `--exclude-dir=s` 保护；任何被 `*.html` 或 `en/` 引用的项保留并在
  `residue_kept_referenced` 声明）；漂移门禁输出 `camouflage=residue file=<path>` 并报
  `camouflage` 漂移，vasma 重装重新拉取模板后带回即被巡检发现。

- **未知 SNI 拒绝面覆盖全部 TLS 端口（2026-11-15）**：伪装站、CDN 回源、XHTTP 前置、
  REALITY 回落端口均已拒绝未知 SNI；zz 的订阅端口 `12378` 也曾是缺口（对任意 SNI 回
  `CN=zz.sciman.top`），现已收敛。漂移门禁在派生端口列表之外另有一道**独立下限**：
  从 `nginx -T` 提取全部 TLS 监听端口，逐个探测未知 SNI，未被拒绝即报
  `unknown_sni_answered_unguarded`。已声明的例外只有 `8443`（CPA 网关）与 `28317`
  （CPAMC 面板）：它们按 IP 字面量访问、真实名字回 404/401，强制拒绝会误伤客户端，
  因此以 `unknown_sni_answered_allowed` / `stealth_port_exempt` 明示放行，而不是让该
  车道长期报红。例外清单可用 `VPS_DRIFT_UNKNOWN_SNI_EXEMPT` 覆盖。2026-11-01 已在 bwg
  （`img/pro.psd` + 5 个 `Thumbs.db`）与 zz（`__MACOSX/` 整树、`psd/`、4 个 `html*.zip`、
  `README.md`、`Dockerfile`、`manifest.json`、2 个 `precache-manifest`、2 个
  `*.worker.js`、`img/pro.psd`、5 个 `Thumbs.db`）应用。
- 8443（CPA 网关）与 28317（CPAMC 管理面板）只做了 `server_tokens off`，没有加未知 SNI
  拒绝：它们可能被按 IP 字面量访问，拒绝未知 SNI 会误伤这类客户端。
- REALITY 的 `mldsa65` 保持关闭：官方要求回落目标证书 >3500 字节且支持 X25519MLKEM768，
  当前证书链 3393 字节、OpenSSL 3.0 无 ML-KEM，强行启用反而成了新指纹。
- Hysteria2 的 obfs 口令已与认证口令分离，固定入口 `8444/udp` 仍保留；固定入口是
  base lane 的控制面和回滚入口，跳跃只改变客户端可选的目标端口，不改变服务端监听。
  base 车道 `up/down_mbps 100/50` 仍是显式上限，未在本次变更中调整。
