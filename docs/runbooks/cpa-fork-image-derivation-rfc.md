# RFC：把 fork 二进制收进派生子镜像（2026-11-09）

**状态**：已实施（2026-11-09，用户授权后落地；回执
[20261109-bwg-cpa-fork-image-convergence.md](../change-evidence/20261109-bwg-cpa-fork-image-convergence.md)）。
2026-11-19 时的生产 = 派生镜像 `cli-proxy-api-fork:v8.0.79-gemini-raw`（换芯回执
[20261119-bwg-cpa-v8079-swap.md](../change-evidence/20261119-bwg-cpa-v8079-swap.md)），
bind-mount 已移除，`CLIProxyAPI-patched` 保留为只读留档。实施偏差（source 门禁降为
报告项、tag+hash 门禁替代 digest 钉定、canary 扩展为 fork 时代全拒）见回执 §4。
换代链：v8.0.75（2026-11-16）→ v8.0.77（2026-11-18/19，台账 `3555bfb`）→ v8.0.78
（2026-11-19，image_id `7bb4b400…`，binary `bf1e8fb5…`）→ v8.0.79
（2026-11-19，image_id `1d6eafc5…`，binary `ec1ad20c…`）。

**决策定案（2026-11-09，用户明确）**：§7 的"是否推送私有 registry"一项，
用户已答复 **不做**。镜像只存在于 bwg 本地；换机或重建按
[build-fork-image-20261109.ps1](../../outputs/build-fork-image-20261109.ps1)
重放构建（基线按 index digest 钉定、产物二进制与 OCI 标签双断言）。
若将来确需跨机分发，优先用 `docker save | zstd` + sha256 清单（文件哈希即身份，
无常驻服务、无凭据、不占监听端口），而不是新建 registry。
启用 registry 的三个前置条件见
[registry 决策台账](../change-evidence/20261109-bwg-registry-decision-and-rollback-identity.md) §5。

## 2026-12-16 更新：移植+门禁脚本化（cpa_fork_port.ps1）与门纪律收窄

移植/门禁此前是六步链里唯一没有脚本的两步（三路合并、双树全量 Go 门都靠会话内
现写命令），是每代 5–10 分钟的手工成本和两类返工（陈旧合并基、门禁摘要漏
`[build failed]`）的来源。现已收进 `scripts/cpa_fork_port.ps1`，六步链成为：
**port（本脚本）→ rebuild → upload-binary → BuildImage → SwapBwg →（sync-image）→
SwapAliyun**。脚本把以下过程教训固化：

- **合并基 = 纯净 from tag + 现役补丁**（不依赖任何可复用分支）。12-16 的
  v8.1.28 首版从陈旧 `main` 出发把旧函数名带回移植树——补丁派生基在构造上
  不可能陈旧。
- 纯净树 `git -c core.autocrlf=false archive` 导出，`rsync -a --delete
  --exclude=/.git` 入合并仓（上游删文件传播；12-15 rsync 吞 `.git` 的坑封死）。
- 导出补丁先过 **REPRO_IDENTICAL**（重放到全新纯净 to 树、与合并树逐字节一致，
  12-14 纪律）再跑门。
- **门纪律（收窄，经用户 2026-12-16 授权）**：默认只在**合并树**跑全量
  `go test ./internal/... ./sdk/... ./cmd/...`；有失败才对失败包**隔离串行**
  （`-p 1 -count=1`）复跑并对照纯净 to 树同包——只在合并树失败的仍是我方
  回归（MERGED_UNIQUE_FAILURES 阻断），串行复跑转绿的记 FLAKY_ISOLATED_OK，
  纯净侧同样失败的判 PRISTINE_CONTAINED（上游侧，不阻塞）。**发布不足 24
  小时的新鲜 tag 仍加 `-FullPristineGate`**（12-13 规则保留为显式开关）。
  与 12-13「两树各跑全量」相比判别力不变（比较的是失败集合），但零失败代省
  一整棵树的冷跑。失败摘要按包级 `^FAIL` 行提取（`[build failed]` 不再漏）。
- 缓存复用：门与构建共用本地持久缓存 `~/.cache/vps-ssh-launcher/cpa-fork-go`
  （与 `cpa_fork_rebuild.ps1` 本地站点一致），跨代不再重下模块、全量重编译。
- **vet 只查叠层触及的包**（2026-12-17，v8.1.29 首跑后修正）：用
  `git apply --numstat` 取导出补丁触及的 Go 文件所在的包（合并树里仍持有 Go
  源码的才算），对合并树跑 `go vet <这些包>`；这个范围内的发现都是我方的，
  `OVERLAY_VET_FAILED` 直接阻断。首跑曾用全树 `go vet ./...`：两棵树各跑一遍
  约 85 秒，唯一发现是上游自带的 `internal/pluginhost/host_test.go` copylocks，
  中途版本靠纯净树对照（`PRISTINE_VET_CONTAINED`）容忍它，收窄后对照分支随之
  删除。范围与 `cpa_fork_rebuild.ps1` 的 vet 一致；`go test` 默认 vet 子集仍在
  下面的门里全树运行，叠层把别的包搞坏会以 `[build failed]` 出现在失败包列表。
- **远端路径只有一种语法**（2026-12-17）：port/rebuild 的 `-StageDir`、rebuild
  的 `-CacheDir`、rollout 的 `-RemoteBinaryPath`/`-RemoteStageDir`、transfer 的
  `--remote-dir` 统一为「段内可带点号（`cpa-v8.1.29-fork-provenance`），但段本身
  不能是 `.` 或 `..`」。此前 port/rebuild 拒绝点号（12-16 首跑的
  `/var/tmp/cpa-port-v8.1.29` 被拒，只能改叫 `v8129`），另外三处却连 `..` 段
  一起接受，而 `ArchiveProvenance` 末尾对 `-RemoteStageDir` 执行 `rm -rf`（现有
  顺序下带 `..` 会先在 `PATCH_MISSING` 退出，属纵深缺口而非事故）。rebuild 成功
  后打印 `STAGE_HINT upload_binary_remote_dir=…`：上传与归档用同一个 `/var/tmp`
  暂存目录，`/root/cpa-<tag>-fork-provenance` 只在归档后才出现，transfer 不收。
- dry-run 校验全部输入（仓内两个 commit、tag→commit 映射、补丁哈希、补丁对
  from 树可应用、本地工具链）；补丁经 base64 进 LF 脚本文件（Win32 argv 上限）。
  导出补丁落 `scripts/patches/`，与 pin 同批提交。

## 2026-12-17 更新：代际清单文件——链步传值不再手工抄日志

12-16 的 v8.1.29 首战里，tag、commit、补丁哈希、binary sha、远端暂存路径、
image id、base digest、旧值、备份目录约十二个值在八次调用之间靠手抄日志传递，
既慢又是错值入口。现改为**一个代际一个清单文件**：
`outputs/cpa-generation-<tag>.json`（`outputs/` 已 gitignore，不入仓），规则唯一
真源在 `scripts/lib/cpa_generation.ps1`，`cpa_fork_transfer.py` 在 Python 侧同构；
`tests/test_cpa_generation.py` 逐条钉死（含真实脚本 resolution 块的回放测试）。

**规则（fail-closed 的便利，不是自动化）**：

- 省略的参数从文件填充；**显式参数永远赢**，与文件矛盾=拒绝（不合并不覆盖）；
  文件值必须通过该参数自己的 `ValidatePattern`。
- 「显式」按 `$PSBoundParameters` 判定，不是「非空」：rebuild 的 `-Overlays`
  哨兵默认、rollout 的 `-Overlays` 现役叠层身份是默认值不是操作者陈述——按非空
  判会让每个省略值都"矛盾"。填充走 `Update-CpaGenerationValue`（`[ref]` 原位，
  绝不用 `''`/`$null` 覆盖）。
- 文件只在**该步 `-Apply` 成功后**获得新值；dry-run 永不写。
- **port 用 `-Replace` 开新代际**：旧文件整体挪到 `.previous`，重移植不可能给
  后续步留下旧叠层的 binary/image。
- **没有步骤会启动另一步**：链仍是一步一调用、各自 dry-run/apply；第二台主机
  永远是独立的人工决定。

**各步写什么**：port → `upstream_tag/upstream_commit/overlays/patch_path/
patch_sha256` + `port{from_tag,from_commit,input_patch,…}`；rebuild →
`binary_sha256/binary_path/remote_dir` + `rebuild{…}`（`-OutDir` 本地产物与
build-manifest 双哈希互证）；rollout → BuildImage 后的五行快照
（`image_id/base_digest/bwg_running{…}`）、swap 后的备份目录（`bwg_swap/aliyun_swap`）、
归档后的 provenance；transfer → 上传后的 `remote_binary_path` 与 `image_sync`。
rollout 的旧值（`OldImageRef/Id/BinarySha`）默认取自 `bwg_running` 快照——显式给
才算操作者陈述，payload 对现网核验。PS7 对参数变量赋值会重跑 `ValidatePattern`
（2026-12-17 实测：缺字段赋 `$null` 直接被拒），所以缺字段一律不赋值。

**下一代的调用序**（rebuild 起值全部跟文件走，仅路径与开关上命令行）：

```
# 步骤 -1（代际起点硬步骤，2026-12-30 起）：插件上游新鲜度核对。
#   12-30 教训：v8.1.41 换芯复用 12-24"上游插件无新版"旧结论，漏掉 traework
#   v1.0.10（12-29 15:50Z 发布，4011 修复），trae 车道多停半天。
#   guardrails -Observe 的 ==plugin-freshness== 段（本地拉 luode0320
#   registry.json 注入远端比对）输出 PLUGIN_UPSTREAM_NEWER 即有新版——
#   有则插件升级与核心换芯同一事务串行做掉，不许引用历史"零重建"结论。
# port 是代际起点，输入必须显式；成功后以 -Replace 开新清单
pwsh scripts/cpa_fork_port.ps1 -FromTag … -FromCommit … -ToTag … -ToCommit … -PatchSha256 … -Overlays … -StageDir /var/tmp/… -Apply
pwsh scripts/cpa_fork_rebuild.ps1 -BuildSite local -OutDir <HG03-work 目录> -Apply      # tag/commit/补丁哈希/叠层从清单读
py  scripts/cpa_fork_transfer.py upload-binary --generation-file outputs/cpa-generation-<tag>.json
pwsh scripts/cpa_fork_rollout.ps1 -Action BuildImage -UpstreamTag v8.1.30 -Apply       # 五行快照入清单
pwsh scripts/cpa_fork_rollout.ps1 -Action SwapBwg   -UpstreamTag v8.1.30 -Apply        # 备份目录入清单
py  scripts/cpa_fork_transfer.py sync-image --generation-file outputs/cpa-generation-<tag>.json    # 仅双机换代需要
pwsh scripts/cpa_fork_rollout.ps1 -Action SwapAliyun -UpstreamTag v8.1.30 -Apply
pwsh scripts/cpa_fork_rollout.ps1 -Action ArchiveProvenance -UpstreamTag v8.1.30 -Apply
```

PowerShell 三脚本的位置也可用 `-GenerationFile` 显式指定；不指定时按
`-UpstreamTag` 推 `outputs/cpa-generation-<tag>.json`（tag 缺失又无显式路径=拒绝）。
transfer **没有默认路径**：不给 `--generation-file` 就完全不读文件，所有值须显式。
审计仍以各步 stdout 与 `docs/change-evidence/` 为准，文件只是便利输入。

## 2026-12-09 更新：参数化六步链首次复跑（v8.1.19）与同边界归并约定

标准六步链原样复跑成功（回执
[20261209-bwg-aliyun-cpa-v8119-swap.md](../change-evidence/20261209-bwg-aliyun-cpa-v8119-swap.md)），
零脚本改动。两点沉淀：

- **同边界归并顺序**：上游在我方 hunk 同一 HTTP dispatch 边界插入新调用时，
  3-way 合并的归并顺序固定为「我方门禁行（如 `enforceAntigravityDailyCap`）
  在前、上游记账行（如 `RecordAntigravityBusinessExecutionAttempt`）紧随」——
  门禁拦截即无上游业务尝试，语义保真。归并后除冲突文件外与其余 hunk 逐字节
  比对（旧新补丁 diff 除 index 行外应只剩插入与行号顺移）。
- **pin 提交时序**：doctor 期望值取 **HEAD blob** 的
  `scripts/remote/fork-binary.sha256`（`Get-HeadBlobText`），换芯后先提交
  pin 再跑 guardrails Observe，否则 `runtime_binary_hash=MISMATCH`（12-08、
  12-09 两代同序复证）。

## 2026-12-13 更新：v8.1.24——发布不足一小时的新鲜 tag 先过全量门

六步链第五次零脚本改动复跑（回执
[20261213-bwg-aliyun-cpa-v8124-swap.md](../change-evidence/20261213-bwg-aliyun-cpa-v8124-swap.md)）。
本代上游 tag 发布仅约 30 分钟、40 提交 / 222 文件（`sdk/cliproxy` 与
`internal/runtime/executor` 的大重构），所以在标准构建门之外先跑全量 Go 测试门。
**此后发布不足 24 小时的 tag 都照此办理。**

- **全量门的做法**：纯净新 tag 与合并树各跑 `go test ./internal/... ./sdk/... ./cmd/...`，
  比较失败集合——只在合并树失败的才是我方回归。本代合并树独有失败为零
  （合并树 37,656 通过 / 43 失败，纯净树 38,106 / 45）。
- **两棵树并行会制造假失败**：`sdk/cliproxy` 的服务生命周期测试在
  `listen tcp 127.0.0.1:0` 上报 `address already in use`（42 例），
  `internal/discovery` 的 mDNS 广播名被另一棵树的同名测试抢占。失败的包必须
  **隔离串行**重跑，并带上一代纯净树做对照；本代三棵树隔离复跑全绿。
- **合并仓的 `git add -A` 会漏掉上游自己 ignore 的跟踪文件**（`AGENTS.md`、
  `CLAUDE.md`、`docs/sdk-*.md`、`auths/.gitkeep`）：与 GitHub tarball 做内容级比对时
  显示 “Only in tarball”，不是源码差异。结论看 Go 源码与 `go.mod` / `go.sum` 是否
  逐字节一致。
- **测试树里不要跑 `go mod download all`**：它会把 `go.sum` 从 312 行补到 365 行。
  判等价就拿合并仓里的提交 blob 比。
- **`CredentialConfigPaths()`**：上游把 OAuth/上游前缀表从 `buildV8Paths()` 里导出成
  独立函数，`buildV8Paths()` 仍消费它。overload-retry 的四个叶子登记随 hunk 落在
  新函数里，`TestCodexOverloadRetryYAMLRoundTrip` 继续钉住；换芯后管理面读回
  `overload-retry={enabled:true,max-attempts:1,initial-delay:4s}` 复证。
- **插件隔离加载**：v8 插件宿主要求 `plugins.configs.<id>.enabled: true` 且 `dir` 用
  默认相对路径 `plugins`。写成绝对路径或漏掉逐插件声明时，宿主不加载也不报错
  （没有 `plugin registered` 行，启动日志里没有任何插件行）。插件的联合更新与
  hardened 层移植见 [cpa-workbuddy-plugin.md](cpa-workbuddy-plugin.md)。
- `SwapAliyun` 的就绪检查是内联的 `/v1/models ≥ -MinModels`，不是
  `cpa-health.py readiness`；后者只部署在 BWG，在 Aliyun 上调用返回 2 属探针错误。
- 本机 WSL 的全量门脚本：`set -e` 下任何可能无匹配的 `grep`/`head` 管道都会提前
  终止脚本（SIGPIPE 或退出码 1），汇总类脚本不要开 `set -e`。
- `cpa_fork_rollout.ps1` 的 `-ExpectedPluginPattern` 默认值跟踪 Aliyun 现役 WorkBuddy 插件
  版本：2026-12-13 起为 `1\.2\.0-hardened\.1`，2026-12-14 会话粘性叠层上线后改为
  `1\.2\.0-hardened\.2`。插件换代或回滚时，默认值与 `tests/test_cpa_fork_rollout.py`
  里的对应标记一并改，否则 `SwapAliyun` 的就绪断言会误判。

## 2026-12-14 更新：同 tag 自修（握手扣帧时限）与叠层身份

上游不变（仍 `v8.1.24` / `e465cf4f`），只改我方叠层：握手期过载重试的扣帧加 5s 墙钟
上限（行为、取舍与实现见 [scripts/patches/README.md](../../scripts/patches/README.md)）。

- **自修用新叠层身份，不走 `-SameTagRebuild`**：镜像 tag 与 build commit 串随叠层身份走
  （`daily-cap+overload-retry+hold-bound` →
  `cli-proxy-api-fork:v8.1.24-daily-cap-overload-retry-hold-bound`），旧镜像保留原 tag
  作回滚锚点；`OVERLAY_IDENTITY_OK` 的子串匹配对新身份照常成立。
- **补丁改法**：WSL 里以真实上游 tag 提交为基（`git init` + `git fetch --depth 1`），
  先叠现役补丁并提交，`git diff <上游提交> fork` 必须逐字节等于仓内补丁（本次
  `REPRO_IDENTICAL`），再在其上改并提交；导出用同一条 `git diff`，`index` 行自然正确。
  用 GitHub tarball 初始化的仓库导不出可信的 `index` 行。
- **扣帧只发生在 `sniff()`**：`codexHandshakeSniffingBody.Read` 有多少给多少，从不扣；
  测试直接调 `Read` 会得到"第一帧立刻返回"的假象，必须照生产顺序先 `sniff()` 再读。
- **构建门的测试名**：`cpa_fork_rebuild.ps1` 的 executor 测试是 `-run` 正则
  （`TestCodexOverloadRetry|TestCodexHandshakeSniffingBody` 等），新测试的名称前缀必须
  落在正则里，否则只被编译不被执行；该正则被 `tests/test_cpa_policy_runtime.py` 钉住。
- **BWG 换芯的 `wait_readiness` 就是 `cpa-health.py readiness`**：目录门因未声明模型
  fail-closed（exit 20）时换芯必回滚，先处置目录再换芯。
- **WSL 脚本不要在带 `set -e` 的汇总段里用 `diff`/`grep` 管道**：文件不同即退出码 1，
  脚本会静默中断在半途（本次的提交已落盘、后续校验没跑）。

## 2026-12-11 更新：v8.1.20 零冲突复跑与三项新沉淀

六步链零脚本改动第三次复跑成功（回执
[20261211-bwg-aliyun-cpa-v8120-swap.md](../change-evidence/20261211-bwg-aliyun-cpa-v8120-swap.md)）。本代上游增量 3 提交/66 文件（主体=新增
Google AI Ultra OAuth 车道），与我方叠层无同边界交叠：重叠文件
`config_types.go`/`config_v8.go` ort 自动合并零冲突，新旧补丁除 index 行与
两处 hunk 头行号顺移外逐字节一致——同边界归并约定（12-09 节）本代无适用点。

- **GitHub tarball 字节 sha 跨日不稳定**：同 tag 两次下载（不同日/不同工具）
  得到不同 gzip 字节（`092214fb…` → `aca15cb4…` / `4deceee2…`）。**不要跨代
  复用 tarball 字节 sha 做基线断言**；等价性改判「内容级」：外置仓
  `git -c core.autocrlf=false archive v8.1.19` 与解包树 `diff -rq` 全等
  （注意本机全局 autocrlf 会污染 archive 输出，必须显式 `-c core.autocrlf=false`），
  当次下载 sha 只入当次台账。
- **cache-canary 阈值**：智谱隐式缓存的最小可缓存前缀 ≈4096 tokens，
  glm-5.3-flash 同体两连发 filler 3439/3979 tokens 时 sample2 恒 `cached=0`
  （探针形状问题非缓存回归）；prompt=4429 时 sample2 `hit_ratio=0.9971`。
  **canary 判缓存前必须 prompt>4096**。
- **pin 时序约定第三次复证**：换芯 → 提交 pin → Observe；
  `runtime_binary_hash=MATCH`（HEAD blob 读取）。

## 2026-12-08 更新：全链交付与双机换芯参数化沉淀

此前仅有第一步二进制构建收进了 `scripts/cpa_fork_rebuild.ps1`，后续 5 步（SFTP 上传、BWG 镜像派生、BWG 换芯、同源镜像同步 Aliyun、Aliyun 换芯与溯源归档）逐代在未入库的 `outputs/` 里手工复制改常量，容易因模型数缩减、加固插件版本名变化或跨代/同 tag 基底检查分叉而踩坑。

现已沉淀为两个受测、零硬编码版本的标准脚本：

- `scripts/cpa_fork_transfer.py`：`upload-binary`（本地三件套 SHA-256 校验 + SFTP `known_hosts` RejectPolicy 上传 + 远端校验）与 `sync-image`（`docker save | gzip -1` + 三段 SHA-256 校验 + 目标机 `docker load` 与 Image ID 校验）。
- `scripts/cpa_fork_rollout.ps1`：默认 dry-run、`-Apply` 才写远端；`-Action BuildImage | SwapBwg | SwapAliyun | ArchiveProvenance`。跨上游版本升级默认启用 Docker Hub digest 交叉校验 + `-ExpectedBaseDigest` 钉定；同 tag 换叠层传 `-SameTagRebuild` 维持运行中基底等值门。`SwapAliyun` 参数化 `-MinModels`（默认 5）与 `-ExpectedPluginPattern`（默认匹配 `1.0.2` 及 `1.0.2-hardened.*`），避免误判回滚。

标准六步换代工作流（严格先 BWG 验收通过，再 Aliyun，禁止并行写两台）：

```powershell
# 1) 本地 WSL 构建二进制（Git Bash 调 pwsh 须前置 MSYS_NO_PATHCONV=1 防 /var/tmp 被改写）
pwsh -NoProfile -File ./scripts/cpa_fork_rebuild.ps1 `
  -UpstreamTag v8.1.18 -UpstreamCommit <40-hex-commit> `
  -PatchPath ./scripts/patches/cpa-v8.1.18-daily-cap-overload-retry.patch `
  -PatchSha256 <patch-sha256> -Overlays 'daily-cap+overload-retry' `
  -StageDir /var/tmp/cpa-v8118-fork-build -BuildImage golang:1.26.10-bookworm -BuildSite local -Apply

# 2) 上传二进制、build-manifest.json 与补丁至 BWG 临时 stage
python ./scripts/cpa_fork_transfer.py upload-binary `
  --binary-path <local-binary> --binary-sha256 <bin-sha> `
  --patch-path ./scripts/patches/cpa-v8.1.18-daily-cap-overload-retry.patch --patch-sha256 <patch-sha> `
  --overlays 'daily-cap+overload-retry' --remote-dir /var/tmp/cpa-v8118-fork-output

# 3) BWG 派生签名镜像（先省去 -Apply 干跑，再加 -Apply；同 tag 换叠层加 -SameTagRebuild）
pwsh -NoProfile -File ./scripts/cpa_fork_rollout.ps1 -Action BuildImage `
  -UpstreamTag v8.1.18 -Overlays 'daily-cap+overload-retry' `
  -BinarySha256 <bin-sha> -RemoteBinaryPath /var/tmp/cpa-v8118-fork-output/CLIProxyAPI-8.1.18-daily-cap-overload-retry -Apply

# 4) BWG 换芯事务（先干跑，再加 -Apply；成功后立即 ArchiveProvenance、更新 fork-binary.sha256 并跑 BWG Observe + 受控单发）
pwsh -NoProfile -File ./scripts/cpa_fork_rollout.ps1 -Action SwapBwg `
  -UpstreamTag v8.1.18 -Overlays 'daily-cap+overload-retry' `
  -OldImageRef <old-ref> -OldImageId <old-id> -OldBinarySha <old-sha> `
  -NewImageId <new-id> -NewBinarySha <bin-sha> -ExpectedBaseDigest <base-digest> `
  -RemoteBinaryPath /var/tmp/cpa-v8118-fork-output/CLIProxyAPI-8.1.18-daily-cap-overload-retry -Apply

pwsh -NoProfile -File ./scripts/cpa_fork_rollout.ps1 -Action ArchiveProvenance `
  -UpstreamTag v8.1.18 -UpstreamCommit <40-hex-commit> -Overlays 'daily-cap+overload-retry' `
  -ImageId <new-id> -BinarySha256 <bin-sha> -PatchSha256 <patch-sha> `
  -RemoteStageDir /var/tmp/cpa-v8118-fork-output -Apply

# 5) BWG 全链验收通过后，同源镜像同步至 Aliyun
python ./scripts/cpa_fork_transfer.py sync-image `
  --image-ref cli-proxy-api-fork:v8.1.18-daily-cap-overload-retry --expected-image-id <new-id>

# 6) Aliyun 换芯事务（先干跑，再加 -Apply；随后跑 cpa_aliyun_guardrails.ps1 -Observe 与受控单发）
pwsh -NoProfile -File ./scripts/cpa_fork_rollout.ps1 -Action SwapAliyun `
  -UpstreamTag v8.1.18 -Overlays 'daily-cap+overload-retry' `
  -OldImageRef <ali-old-ref> -OldImageId <ali-old-id> -OldBinarySha <ali-old-sha> `
  -NewImageId <new-id> -NewBinarySha <bin-sha> -Apply
```

## 2026-12-03 更新：明确补丁输入的重建入口

当前生产身份以 `scripts/remote/fork-binary.sha256` 与最新换芯回执为准；下文旧版本名是历史记录。
二进制重建统一使用 `scripts/cpa_fork_rebuild.ps1`，支持两种互斥输入：

- 当前补丁：`-PatchPath`、`-PatchSha256`、`-Overlays`，明确指定本地补丁和身份。
- 旧 Gemini port：保留 `-PortSha256`，仍读取 `outputs/cpa-gemini-raw-<tag>.tar.gz`。

```powershell
$patch = './scripts/patches/<reviewed-overlay>.patch'
$sha = (Get-FileHash -LiteralPath $patch -Algorithm SHA256).Hash.ToLowerInvariant()
pwsh -NoProfile -File ./scripts/cpa_fork_rebuild.ps1 `
  -UpstreamTag v8.1.13 -UpstreamCommit 2609fdf2c93df26c4178528166f14f9248c4f1b2 `
  -PatchPath $patch -PatchSha256 $sha -Overlays daily-cap `
  -StageDir /var/tmp/cpa-reviewed-output `
  -BuildImage golang:1.26.10-bookworm@sha256:<reviewed-builder-digest>
# 核对 DRY_RUN_OK 后，以相同参数加 -Apply 编译；不会换芯。
```

两种模式在本地先核对输入 SHA，再核对上游 tag→commit；dry-run 与 apply 均在隔离源码树
验证并应用输入。补丁模式使用 `git apply --check` 后再应用，不容许模糊匹配；旧 port 在
解包前验证路径与类型，拒绝越界路径、符号链接及非 translator 包文件。指定 builder digest
时两种模式都读回核验；apply 强制提供 digest。

补丁模式覆盖 config/thinking/helps/cache/pluginhost 包与 executor 的 daily-cap、failover scrub、
签名定向测试，旧 port 保留 translator vet/test。依赖使用 `-mod=readonly`，构建同时写入
`main.*` 与 `internal/buildinfo.*` 的版本身份。保留动态内存护栏与事务锁；内存不足时停止，
改用本地构建，不提高生产主机内存占用。产物落在 `-StageDir`，镜像派生与换芯仍是独立事务。

## 2026-11-16 更新：二进制重建已参数化

不再需要一次性脚本。一次上游换芯现在是三步，每步都可重放：

```powershell
# 1) 用目标 tag 重建二进制（脚本自带 tag→commit 核对、tarball 哈希、移植产物校验、
#    go vet + translator 测试、清理构建目录）
 pwsh -NoProfile -File .\scripts\cpa_fork_rebuild.ps1 `
   -UpstreamTag v8.0.75 -UpstreamCommit c19787b25262b5e6e46a9e8da62f4333e7e478bc `
   -PortSha256 <sha of outputs/cpa-gemini-raw-<tag>.tar.gz> `
   -StageDir /root/cpa-v8075-gemini-raw-build `
   -BuildImage golang:1.26.10-bookworm@sha256:<index-digest> -Apply

# 2) 派生镜像（base 按 index digest 钉定，构建后读回标签）
 pwsh -NoProfile -File .\outputs\build-fork-image-20261109.ps1 -UpstreamTag v8.0.75 `
   -BaseDigest <digest> -BinarySha256 <binary sha> `
   -ForkBinaryPath /root/cpa-v8075-gemini-raw-build/CLIProxyAPI-8.0.75-gemini-raw -Apply

# 3) 换芯事务（drain + 备份 + 回滚 + 后置断言），脚本形如
#    outputs/cpa-v8075-swap-20261116.sh
```

**移植（patch → port）**：原补丁写于 v8.0.61，对新 tag 往往不再逐字可应用。不要用模糊匹配
让它自己决定落点：把补丁对目标 tag 做一次 **3 路合并**，把结果收成
`outputs/cpa-gemini-raw-<tag>.tar.gz`（**只许包含 translator 包**，脚本会拒绝越界条目），
并在回执里记下移植后文件哈希。原始补丁继续作为移植的源保留。

**两条硬边界**：

`-Apply` 必须显式传入带 digest 的 `-BuildImage`。只给 tag 的 dry-run 会输出
本地 `BUILD_IMAGE_ID`；生产重建还会从 `RepoDigests` 回读该引用，tag 被重指向
或本地镜像不匹配时拒绝编译。该门禁只绑定工具链输入，不证明源码、补丁、镜像
制成品或宿主业务已验收。

1. `scripts/remote/fork-binary.sha256` 必须与二进制在**同一提交**更新——doctor 用它判断
   "容器里跑的到底是不是台账说的那个"，漏更新会以 `runtime_binary_hash=MISMATCH` 阻断。
2. 构建目录**不要**放 `/root`：2026-11-16 实测该机 overlayfs 上，连续两步编译会对尚未出现的
   文件报 `no such file or directory`；构建脚本改用 `/var/tmp/cpa-fork-build-<tag>` 并在成功后删除。

## 2026-11-23 更新：构建车道内存护栏（2 GB 主机硬边界）

bwg 主机只有 **2 GB RAM + 1 GB swap**，常态已用 ~630 MB（MemAvailable ~1.4 GB），
而本仓 `cpa_fork_rebuild.ps1` 曾给构建容器固定 `--memory=1900m`——**容器上限高于
主机可供量**，深编译阶段溢出容器 memcg 后由内核**全局** OOM 收编：2026-11-22 16:56
实测被杀的是构建自己的 `compile` 进程（945 MB RSS），但下一个受害者可能是 nginx/CPA。
现护栏（脚本内，dry-run 不经过）：

- 构建容器上限 = `min(1900m, MemAvailable − 256m)`（`/proc/meminfo` 读数，已计入
  可回收页缓存；两个 docker run 同用一值）；
- 折算后 `< 1500m` 直接拒跑（`BUILD_MEM_REFUSED`，exit 20）——实测编译+链接需求
  ≥1.4 GB anon，强行缩限只会在容器内 OOM 失败，拒跑给出
  "本地构建或先腾主机内存"的指引；
- 爆炸半径语义：cap 低于主机可供量后，内存不足只会杀构建容器自身（干净失败），
  不再可能误杀伤主进程。

**纪律**：fork 构建尽量在本地做（v8.1.1 代已实测"本地 git archive + overlay +
vet/test 预验证"可行），bwg 上构建仅在主机空闲窗进行；`outputs/` 里的逐代
overlay 构建脚本属历史记录，下代 fork 若再生成，必须继承本护栏（动态 cap + 1500m
下限），不得回退固定上限。

**2026-12-05 更新：bwg 稳态构建判否，改走 `-BuildSite local`**。主机常态
`MemAvailable ~1.3–1.4 GB` 使 1500m 下限在换芯窗口几乎必然拒跑；v8.1.14 换芯
（2026-12-04）靠一次性脚本绕过，配方未入库。本代实测把"降下限"这条路证否：

- executor 包的**测试二进制单次编译**（该包全部 `_test.go` 合并编译）活跃堆
  >1 GB：`docker top` 见单个 `compile` 进程 RSS≈1.07 GB。在主机稳态允许的 cap
  （1079–1090 MB）下，`GOMEMLIMIT=950MiB` 与 `600MiB` + `-p=1` 两种形状都让构建
  容器顶满 memcg（`memory.events max` 两万余次），主机 `MemAvailable` 跌到
  ~320 MB、PSI `full` 12–26%、swap 多用 ~430 MB；两次均手动中止（只杀隔离构建
  容器，主机即刻恢复，生产容器零影响）。Go 运行时会把堆养到软上限，且 GC 有
  50% CPU 上限，软上限压不住活跃堆；
- 结论：1500m 下限是对的——11-22 记录的"编译+链接 ≥1.4 GB"正是这个编译；bwg
  只在 `MemAvailable ≥ ~1.75 GB` 的空闲窗才能构建。放宽下限的候选已撤回不入库；
- 正道=`scripts/cpa_fork_rebuild.ps1 -BuildSite local`：同一份 bash 载荷以 LF 脚本
  文件在本地 WSL 登录 shell 执行（绕开 Win32 argv 上限），工具链按 `-BuildImage`
  标签的 Go 版本钉定（`GOTOOLCHAIN=local go version` 必须等于
  `go1.x.y linux/amd64`；传 digest 会被拒，因为本地没有镜像可验），不取维护锁、
  不经 memcg 门；输入核验（tag→commit、tarball sha、patch、模块根）与 bwg 站点
  同一份代码，本代两站 dry-run 的 `SOURCE_TARBALL_SHA`/`GOMOD_SHA` 逐项一致；
- 本地产物的 glibc 基线是 WSL 发行版的（Ubuntu 24.04 = 2.39），**派生镜像一步
  在 bwg 上把关**：`ldd` 不得出现 `GLIBC_2.37+`，并在基底镜像内 smoke 运行；
  本代实测二进制最高需求 `GLIBC_2.34`、`__isoc23_*` 符号 0 个；
- manifest 新增 `build_site`、`builder_glibc` 两键；两站 dry-run 都输出
  `DRY_RUN_MEM … would_hold=`（仅预告，bwg apply 按实时读数判定），
  `BUILD_MEM_REFUSED` 的提示指向 `-BuildSite local`；
- bwg 站点的测试与编译两个容器共用构建根下的 `gomodcache`/`gocache`（第二次
  运行复用了首次已下载的模块），随构建根一并清理。

```powershell
pwsh -NoProfile -File ./scripts/cpa_fork_rebuild.ps1 `
  -UpstreamTag v8.1.15 -UpstreamCommit 720de54a1f26acd9dc50b08ae7132ba5ba2fbc80 `
  -PatchPath ./scripts/patches/cpa-v8.1.15-daily-cap.patch -PatchSha256 <patch-sha256> `
  -Overlays daily-cap -StageDir /var/tmp/cpa-reviewed-output `
  -BuildImage golang:1.26.10-bookworm -BuildSite local -Apply
# 产物在 WSL 的 -StageDir 内（二进制 + build-manifest.json）：经 SFTP 送到 bwg 的
# 同名 stage 并校验 sha 后再派生镜像。bwg 站点是默认值：去掉 -BuildSite local，
# 且 -Apply 时 -BuildImage 必须带 digest。
```

**运行时对照（同一内存面）**：CPA 容器 `mem_limit=512MB`（当前水位 ~33 MB）是
把潜在尖峰转成"容器 OOM 重启（杀流）"而非主机 OOM 的有意设计。上游
[#7946](https://github.com/router-for-me/CLIProxyAPI/issues/7946)（open）报 v8.1.1
大上下文流式内存尖峰 ~2.3 GB：**并发大上下文（320K 试用形状）+ 容器无解释重启
时首查此因**；上游修复落地并随 fork 换代收编前，不要为"防重启"上调 512MB 限制
（那会把爆炸半径还给主机）。

## 2026-11-26 更新：v8.1.4 代的可复用做法

当前生产 = `cli-proxy-api-fork:v8.1.4-gemini-raw-daily-cap-authiso-sigiso`（binary
`424fb393…`，upstream 锚 `38fe9295`）。脚本：
`outputs/build-fork-image-v814-20261126.ps1`、`cpa-v814-swap-transaction-20261126.ps1`、
`cpa-v814-rollback-transaction-20261126.ps1`、`accept-v814-postswap-20261126.ps1`。

- **三方合并不需要旧的 merge 仓**：WSL `/root/build/src` 就是现役二进制的源码树。
  用 `git archive` 导出两个纯净 tag（Windows 侧要加 `-c core.autocrlf=false`，否则
  导出成 CRLF），在一个新仓里按「纯净旧 tag → 生产树 → 纯净新 tag」提交后
  `git merge`，冲突只落在两边都改过的文件上。生产树里有三个文件是 CRLF，提交前
  归一化，否则 git 看到的是整文件差异。
- **全量测试三边对照**（合并树、纯净新 tag、生产树）能把上游抖动与自有回归分开。
- **先 `-Apply`、后换芯**：主机目录里出现清单未声明的模型时，`cpa-health.py`
  readiness 的目录门 fail-closed，换芯脚本的 `wait_readiness` 会失败并回滚。凡是
  同时声明新模型的换代，先把清单投影上去。换芯脚本因此改为事务内快照配置哈希。
- 插件升级可以并进换芯的同一次容器重建：插件按 rename 替换，回滚时连同 compose
  一起还原。WorkBuddy 插件是 `-buildmode=c-shared` 的 C ABI 库，不要求与宿主同
  工具链；换前用 scratch 容器（无网络、最小配置）确认新插件能被新二进制注册。

## 问题

现役 CPA 不是“镜像说了算”，而是 `<image tag> + /opt/cliproxyapi/CLIProxyAPI-patched`
的二元组：compose 用只读 bind mount 把本地 fork 构建盖在镜像内二进制之上。

这条设计带来四个已在 2026-11-08 实际发生的缺点：

1. **镜像 tag 说谎**。容器 `Config.Image` 显示 `v8.0.61`，进程实际跑的是
   `v8.0.59 + 补丁`。任何只看 `docker inspect` 的人（包括我自己第一轮）都会误判。
2. **每日 updater 会静默降级。** `auto-update.sh` 重建容器时，旧二进制继续生效，
   新映像里的修复（message_stop 连接复用、SSE keep-alive、SIWC 刷新）全部不生效，
   而更新日志与 doctor 都会报“已升级”。下一次成熟版本发布时就会踩到。
3. **每次发布版本都要手工重建。** 需先在 `/root` 起 1.9 GB 的 golang 镜像编译，
   再走收敛事务，两步都依赖人工判断。
4. **执行位只在运行时存在。** 备份里的同名可执行文件一旦在 tmpfs 上被还原就会
   `exec format error`（2026-11-08 已实测过一次 exit-126 崩溃循环）。

## 方案：派生镜像 + 显式来源声明

```dockerfile
FROM eceasy/cli-proxy-api:v8.0.61@sha256:fc714b43…
# 唯一差异：用本地 fork 构建替换镜像内二进制。补丁内容见
# outputs/build-cpa-v8061-gemini-raw-20261108.ps1 的 PATCHED_TRANSLATOR_SHA。
COPY --chmod=0755 CLIProxyAPI-fork /CLIProxyAPI/CLIProxyAPI
```

- 构建：在 bwg 上用现有 `golang:1.26.10-bookworm` + 已有的源码缓存目录，
  `docker build` 产出 `cli-proxy-api-fork:v8.0.61-gemini-raw`，再把它的
  **index digest** 钉进 compose。
- compose 去掉 `CLIProxyAPI-patched` 挂载；`/opt/cliproxyapi/CLIProxyAPI-patched`
  降级为“只读留档”，不再被容器引用。
- doctor 增加一条门禁：`runtime-binary-source=image`（compose 中不存在
  `CLIProxyAPI` 的 bind mount），并从容器内读二进制哈希与台账声明比对。
- updater 保持不变（它只改 image 行），但现在改的是**真正会生效**的那一行。

## 收益

- `docker inspect` / updater / doctor 三者对“跑的是什么”给出一致答案。
- updater 的自动升级重新有意义，不再需要人工重建。
- 少一个 75 MB 的可执行文件在`/opt` 上以 bind mount 暴露给容器。

## 风险与回滚

- **风险**：自定义镜像绕开了官方 digest 的可验证性。缓解：Dockerfile 首行钉官方
  index digest，构建后记录派生镜像 digest，并在台账里记录上游 tag、补丁 SHA、
  构建镜像版本；doctor 断言容器二进制哈希等于台账声明值。
- **风险**：下次上游发布时，派生镜像必须在同一事务里重建，否则 compose 指向旧
  派生 tag——这正是我们要用 doctor 门禁抓的情况（tag 与声明不一致即失败）。
- **回滚**：compose 恢复 bind-mount 行 + 恢复 `CLIProxyAPI-patched`，与今天的
  路径逐字节等价；备份目录保留全部历史。

## 需要用户确认的点

1. 是否接受“自定义镜像 = 自建供应链”的取舍（我认为值得，因为现状的静默降级
   风险更高）。
2. ~~是否允许把派生子镜像也推到私有 registry~~ → **已定案：不推**（2026-11-09，用户明确）。
   镜像只存在于 bwg 本地；换机按 `outputs/build-fork-image-20261109.ps1` 重放构建，
   跨机分发用 `docker save` + sha256 清单。
