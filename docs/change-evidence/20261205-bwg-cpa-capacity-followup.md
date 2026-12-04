# 2026-12-05 BWG CPA capacity 只读复核

## 目标与边界

用户授权连续排查并修复桌面端先输出简短说明、随后出现 `Selected model is at capacity` 的问题。本轮只读检查 BWG、现行仓库和本机客户端的重试配置；未修改凭据、模型、出口、身份头、冷却或线上服务，未发送上游模型探针。

## 当前证据

- `scripts/cpa_bwg_guardrails.ps1 -Observe` 返回 `DOCTOR_CONTRACT_OBSERVE_OK`。运行镜像为 `cli-proxy-api-fork:v8.1.15-daily-cap`，运行二进制哈希与镜像一致，投影文件 MATCH。该结果只证明观测契约，不是上游可用性验收。
- 现行策略为 `request-retry=0`、`max-retry-credentials=1`、模型级冷却、`disable-codex-cloaking=true`，Codex OAuth 凭据计数为 1。现役本机 provider 未单独声明请求或流重试预算，不应从另一 provider 的配置推断其生效值。
- 本机旧 Cockpit 请求数据库近 6 小时无样本，不能据此宣布桌面端恢复。
- admission journal 中，同一客户端关联标记下，UTC 2026-12-04 17:02:14 有可见文本的响应完成，17:02:30 工具调用完成，17:02:38 下一次请求以 `capacity` 失败。失败请求 `first_text_ms=na`、4 个 SSE 事件、末事件 `response.failed`。北京时间对应 12 月 5 日 01:02。
- 另一关联链在 UTC 18:04 至 18:05 多次完成工具调用，18:05:44 下一次请求容量失败；18:11:14 工具调用再次完成，18:12:22 文本响应完成。这说明窗口内成功与失败交替，不能把一次恢复解释为长期稳定。
- 保留的三份容量转储分别在文件时间 02:04:58、02:05:44、02:12:34 记录 `service_unavailable_error / server_is_overloaded`，嵌套 `retry-after` 分别为 324、320、344 秒。转储文件名与 journal 时间使用不同表示，以上通过同秒对应关联，未把文件名默认当成 UTC。
- `scripts/cpa_error_dump_forensics.py --ssh-profile bwg`：5 份保留转储中 3 份容量错误全部 recognised，其余为 `translation_failed` 和 `model_not_found`，不能混算容量。有限保留样本不能证明所有历史错误都被覆盖。

## 判定与处置

已关联实例符合“先前模型调用输出说明并完成，后续模型调用在可见文本前被上游拒绝”，没有证据证明该实例为同一条流输出两句话后发生传输截断。客户端关联标记不是唯一会话标识，结论限于日志能支持的请求链。

当前没有发现需要修改容量识别、转发或冷却的独立失败模式。保留上游等待窗口，不新增自动重试，不清冷却，不换账号、模型或身份头。上游容量供给及可能的账号调度差异不能由这份日志定论，也不能由本地调参消除。

## 命令与最低验证

```powershell
pwsh -NoProfile -File scripts/cpa_bwg_guardrails.ps1 -Observe
./.venv/Scripts/python.exe scripts/cpa_failure_triage.py --hours 6
./.venv/Scripts/python.exe scripts/cpa_error_dump_forensics.py --ssh-profile bwg
./.venv/Scripts/python.exe -m pytest tests/test_cpa_admission.py -k 'codex_overload or model_cooldown' -q
```

上述命令退出码均为 0；回归结果为 `7 passed, 394 deselected`。额外单次 SSH 查询读取 admission journal，临时响应段提取程序仅回传错误码、类型、等待秒数，未回传请求正文或凭据；本机临时程序已删除。

## 停止与回滚

### 用户 direct 与切回 CPA 的自然现场

用户提供会话 `01a24275-053e-75b1-850f-0a446032c6ea` 的截图并授权只读核对。原始 rollout 的 03:08:17（北京时间，下同）设置为 `model_provider_id=openai`、`gpt-6.1-sol/medium`，03:08:30 输出说明，03:08:31 工具发现返回；随后至 03:20 无新模型产出。截图显示 capacity 和重连 2/5，03:14:35、03:20:31 的限额更新相隔约 356 秒，但缺少 direct 原始错误头，不能直接据此认定等待期限。03:24:47 才切为 `codex_local_access`。这支持官方 provider 路径也有同形症状，但未比对两条路径的账号身份，不是同账号严格 A/B。

03:36 新轮明确使用 `codex_local_access`。对齐 rollout 与 BWG journal：03:36:48 文本请求 completed，03:37:00 工具调用请求 completed，03:37:02 工具结果返回，03:37:10 下一请求 `capacity=true`、4 个 SSE 事件、`first_text_ms=na`、末事件 response.failed。读取 healthz 时该模型冷却剩余 244 秒，同 lane Luna 请求仍成功。未发生该模型以外的整车道冷却；没有清冷却、额外模型探针或中断用户会话。

切换后现役 TOML provider 两个显式重试键再次缺失，说明此前单次文件修改未能保持到本次切换之后；尚未取得 Cockpit 写入调用跟踪，不能严格归因某个生成函数。检查已知 provider JSON、偏好与实例配置，未找到已验证的 TOML 重试覆盖入口，不添加猜测键或后台纠偏任务。03:39:37 再以候选解析、仅两键结构差异、原始字节备份和写后回读恢复 `request_max_retries=0 / stream_max_retries=0`；备份 `config.toml.capacity-backup-20261205T033937`。当前活跃任务加载情况未验证，下一次 Cockpit 切换可能再次覆盖，故只能声明文件配置修复，不能声明持久生成链修复。备份回滚按两键差异操作。

### 单发与工具续轮受控验收

2026-12-05 北京时间约 02:45，重新读取 `/healthz`：ChatGPT lane 无在途、排队、hold 或模型冷却。经现役公网入口只发一次 `cpa_stream_acceptance.py --model gpt-6.1-sol --timeout 60`，返回 `PASS`、HTTP 200、9 个事件、`completed_ms=7006.494`、文本为预期 pong、`retries=0`，request ID 为 `05085af7e33e48ff81a746d56bd9a20d`。这只是该单发的受控成功。

随后以同模型执行两步确定性函数夹具：首轮强制调用无参数 `capacity_fixture`，正常完成（7179 ms，7 个事件，输出类型 function_call）；把返回的 output 原样纳入历史，附加对应 call_id 的固定函数结果 pong，第二轮禁用工具继续。第二轮在 6493 ms 收到 `service_unavailable_error / server_is_overloaded`，未完成、未输出可见文字。每轮只有一次请求、零重试；失败后停止所有模型探测。临时夹具程序已删除，未持久化模型正文。

结果复现了“第一步成功、续轮失败”，但无同时间无工具对照，不能证明工具历史导致拒绝。该临时探针使用普通 HTTP 客户端，不等于官方桌面客户端完整信封；不据此归因官方客户端。生产 v8.1.15 对应提交 `720de54a1` 的 executor 包含请求转换、reasoning replay 和终态错误转换，尚无证据证明其中某一变换导致本次失败，不修改这些路径。

本机 `codex-cli 0.172.0` 的登录元数据为 API-key 模式，无 OAuth tokens，不能完成“同账号官方直连 vs CPA”有效对照。不复制 VPS OAuth 凭据到本机，不切换现役登录；直连差异仍未验证。该受控失败不能写成故障修复成功，也不以再次探测等待窗口作为验收。

### 后续宿主配置修正

用户继续授权修复后，发现现役 `model_providers.codex_local_access` 未显式配置 `request_max_retries` 和 `stream_max_retries`。顶层同名键不能单独证明 provider 的实际预算。本次在用户目录 `.codex/config.toml` 的该 provider 下显式设置二者为 `0`；未改 endpoint、key、模型或其他表。写入前构造候选并以 TOML 结构比较确认仅两键变化，保存原始字节备份 `config.toml.capacity-backup-20261205T024057`，写后解析回读通过。

这是容量事件期间避免不明确默认重放预算的宿主配置收紧，不是消除上游过载。既有文档为传输截断建议的流重连预算 2 本轮未采用：本批失败是明确容量拒绝，并非已证明的可恢复截断。`pytest tests/test_cockpit_provider_health.py -k retry -q` 为 `1 passed, 78 deselected`；该测试覆盖审计规则，不证明客户端加载。未重启客户端，当前会话是否加载新配置未验证；回滚仅恢复该 provider 的两键到备份值，保留之后的其他修改，不整文件覆盖。

首轮代码、宿主配置和远端均无变更；后续宿主两键修正按上节回滚，远端仍无变更。本文件为脱敏事故记录，可独立撤回。证明层级为线上只读观测、相关回归通过及宿主配置写入回读；未建立新的 `controlled_live` 或 `live_accepted`，未宣称用户故障已修复。若再次排查，以新失败时间与请求链为输入；不得为等待恢复建立模型心跳或自动重试循环。
