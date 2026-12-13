# CPA 用户原文保真与 CN 指标修复部署（2026-12-14）

授权：用户要求保留所有现有 OAuth 账号及 API key 渠道，并授权按审查建议连续修复、优化。跨主机写入仍按项目约定逐台执行，下一台须待用户确认前一台联网正常。

## 仓库验证

- 修复提交：`7f3629b5`。普通 user 素材不再做身份句替换；既有 handoff 兼容路径保留，并同步独立审计器。自然流量及缓存审计工具支持显式 `--journal-unit cpa-admission-cn`。
- 完整门禁：退出码 0，`2126 passed, 32 skipped, 973 subtests passed`；静态检查、目录契约与文档检查通过。POSIX 与真实 SSH integration 跳过不作线上证明。
- 候选 admission SHA256：`07bbf6119d80d8deb39de03c17d06b481f1ae114eca423fae77edbd4f81b9143`。

## Aliyun：已投影并验证宿主加载

- 只读预检确认旧源码与 pin 均为 `525468fe981bb1c9d5a671f05af15dc769172dcba8571b3ef4f3bdddd4f7be9b`，service 使用直接 Python 入口，请求锁为 `/run/cpa-admission/requests.lock`。
- 事务：`outputs/deploy-user-preservation-20261214.ps1` 默认预演；预演 `DRY_RUN_OK` 后以 `-Apply` 执行。共享维护锁和请求排空锁内备份、替换源码与 pin、重启 admission，并验证健康、车道姿态和配置/凭据文件哈希。
- 备份：`/root/cpa-user-preservation-20261213T165051Z`（UTC）。北京时间为 2026-12-14 00:50:51。
- 结果：`DEPLOY_OK host=aliyun accounts_and_channels=UNCHANGED holds=UNCHANGED inprocess=PASS`。5 份 OAuth 凭据文件及渠道配置保持原样，未读取或输出凭据内容；未修改限额、风险锁、CPA core 或插件。
- Observe：5 项投影 `MATCH`、`config_hardening=OK`、8 模型目录无缺失/额外项、`ALIYUN_CPA_OBSERVE=OK`。CN 自然流量审计退出码 0。
- 部署态进程内模拟通过普通用户翻译素材保真；未发真实生成探针，因此不声称新版本已完成生成级或自然业务验收。
- 回滚：维护锁与请求排空锁下，从上述备份恢复 `cpa-admission.py` 至 `/opt/cliproxyapi-cn/`、`cpa-admission.sha256` 至 `/etc/vps-ssh-launcher/`，重启 `cpa-admission-cn.service`，再核对哈希、healthz 与 Observe。事务失败路径自带此恢复和健康复验；本次未触发回滚。

## BWG：用户确认后完成换代，严格 Doctor 保留未通过项

- `outputs/deploy-bwg-user-preservation-20261214.ps1 -DryRun` 返回 `ADMISSION_IDLE_OK`、`ADMISSION_INTEGRITY_OK`、`DRY_RUN_OK`；候选与上述 SHA 一致。
- 用户确认 Aliyun 联网正常后，执行源码、request guard 代际与 pin 的备份换代。返回 `ADMISSION_SWAP_OK`，新 pin 与候选一致，完整性检查两次通过；未触发回滚。
- 备份：`/opt/cliproxyapi/backups/20261213T171638.729881116Z-admission-20261214-user`（UTC；北京时间 2026-12-14 01:16:38）。恢复时在维护锁与请求排空锁下，将备份的 `cpa-admission.py`、`cpa_request_guard.py`、`cpa-admission.sha256` 分别还原到 `/opt/cliproxyapi/`、`/usr/local/libexec/`、`/etc/vps-ssh-launcher/`，重启 admission，复验完整性与 healthz。事务自带失败恢复。
- 宿主复验：运行二进制哈希一致、admission integrity/health 均 OK、投影比对全部 MATCH、`POLICY_OK`、`semantic-policy=OK`。部署态源码进程内模拟 `INPROCESS_PRESERVATION=PASS`，三条 CN 车道普通用户翻译素材逐字保留；自然流量审计退出码 0。
- 严格 Doctor 退出码 1，不能记为全通过：除既有 Antigravity 锁外，`MODEL_IDS_UNKNOWN=gpt-6-luna,gpt-6.1-sol,gpt-6.1-terra,gpt-6.2-sol,gpt-6.3-astra`。投影清单本身 MATCH，目录差异来源未归因。期间共享仓出现独立提交 `f9dead9f`、`2a135e48`，涉及生产补丁/验收；本次未吸收其工作、未擅自增删模型或重写渠道配置。此目录项需独立协调处理。
- Antigravity 既有 `account_restricted` 人工复核锁保持；现有 OAuth 和 API key 渠道均保留，未解锁、删除、轮换或新增渠道。
- 本轮完成边界为双机文件投影、服务加载与部署态源码模拟。未执行真实生成探针，未证明新版本自然业务验收；严格 Doctor 的目录差异仍未闭环。
