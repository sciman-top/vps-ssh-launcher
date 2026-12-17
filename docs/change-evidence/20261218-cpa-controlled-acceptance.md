# CPA 投影复核与最小受控验收

用户要求继续投影、模拟和受控实战验收。本次复用已有部署，仅核验当前投影并执行最小生成验收。
未发现远端文件漂移，因此无需重复部署。执行前 Aliyun Observe 通过，BWG admission 健康，
各目标 lane 无 hold、冷却或在途请求才允许发送。保留 Antigravity 人工复核锁。

## 模拟与文件投影

`python -m pytest tests/test_cpa_admission.py -q -k "developer_notice_compatibility_preserves_other_lanes or proxy_strips_antigravity_model_switch or deep_audit_20261218_header_cache_and_lane_preservation or overload_refusal or non_200_codex_overload"`
返回 `15 passed, 471 deselected`。覆盖 developer 保真、HTTP 转发、请求头及过载拒绝退避。

双机当前 admission SHA 均为
`006e121377a411e597c535598f5f19cc36f2431a7cbcd5af328534c624ee2e24`，
与仓库当前 pin 一致。Aliyun 五项投影 MATCH，`ALIYUN_CPA_OBSERVE=OK`。
BWG 十七项投影 MATCH、runtime binary MATCH、admission-health OK，整体 doctor
仍为 `DOCTOR_CONTRACT_OBSERVE_FAILED`，报告 Antigravity `account_restricted`。

本机当前 Codex provider `codex_local_access` 的 request_max_retries 与
stream_max_retries 均为 0。端口 9778、4163 对应生成配置的 request-retry 和
streaming.bootstrap-retries 均为 0。5288 监听进程为 cockpit-tools，未发现
cockpit-cliproxy.exe 进程。仅凭监听和启动时间无法确认内部配置加载，故客户端
host_loaded 仍未验收，未为此重启当前应用。

## 受控生成结果

调用本地临时脚本 `outputs/accept-normal-generation-20261218.ps1`，使用远端本机
admission 入口。凭据仅在远端读取，输出仅含状态和计数。每路一次、无自动重试，
提示为受控测试的 2+2 短问答，stream=true、max_tokens=2048。

| 主机与请求模型 | HTTP / finish / SSE终态 | 非空输出 / 日志关联 | 耗时 | request ID |
| --- | --- | --- | --- | --- |
| Aliyun glm-5.3-flash | 200 / stop / DONE | 是 / 是 | 1.227s | `9e277007f836431eaaefe9b66b654c7d` |
| Aliyun deepseek-v4.1-flash-trae | 200 / stop / DONE | 是 / 是 | 0.976s | `cb8e9befba884e35bc69e5375c30255e` |
| BWG deepseek-v4.1-flash，经 CN 委派 | 200 / stop / DONE | 是 / 是 | 0.722s | `2c17f72d782c4374add7650e9f34d764` |

三项均 `CONTROLLED_ACCEPTANCE=PASS`。Trae 返回模型名 deepseek-v4.1-flash，
与既有声明别名一致。该测试检查生成协议和输出存在性，没有评分答案正确性，
不能证明复杂任务质量、长上下文保真、缓存命中率或长期风控安全。
这些请求的 ID 明确属于受控样本，后续自然流量统计须排除它们，现有审计器未必自动识别。

原始脱敏回执保存在 ignored outputs 下的 `acceptance-aliyun-observe-20261218.log`、
`acceptance-bwg-observe-20261218.log`、`acceptance-aliyun-generation-20261218.log` 与
`acceptance-bwg-generation-20261218.log`。本次未变更服务或配置，无新增回滚事务。
远端服务层投影与已启用三条渠道的 controlled-live 验收通过，客户端加载与自然效果继续待验。
