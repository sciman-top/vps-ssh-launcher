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

代码、宿主配置和远端均无变更，无部署回滚动作。本文件为脱敏事故记录，可独立撤回。证明层级为线上只读观测加相关回归通过；未建立新的 `controlled_live` 或 `live_accepted`，未宣称用户故障已修复。若再次排查，以新失败时间与请求链为输入；不得为等待恢复建立模型心跳或自动重试循环。
