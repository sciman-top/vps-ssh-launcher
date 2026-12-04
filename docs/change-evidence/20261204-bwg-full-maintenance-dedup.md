# 2026-12-04 BWG 全链自动化维护实测与编排去重优化

- **日期**: 2026-12-04
- **目标主机**: `bwg`（单机）
- **真值层级**: `repo_verified` + `live_accepted`（`Observe` 与 `RunNow` 均已实机复验）
- **变更范围**: 仅本机编排脚本与单测（不涉及远端投影或 `/etc/cron.d/` 改动）

## 1. 背景与远端维护结果

执行 `bwg_full_maintenance.ps1` 的 `Observe` 与 `RunNow` 两条全链，结果均通过（`FULL_CHAIN_OK`）：

- **优化前 `Observe`**（`run_id=20261204T065856Z-80c17e62`，532s）：`control-plane-plan`、`DOCTOR_CONTRACT_OK`、`HARDENING_DRIFT=NONE`、`ACCEPTANCE_RESULT=PASS`（11/11 车道），内核/脚本 pin 均为 `fresh`。
- **优化前 `RunNow`**（`run_id=20261204T070934Z-e095e6c9`，578s）：
  - `system-maintenance-run-now`（`monthly-maintenance.sh`）：完成 2 个 apt 包升级（`2 upgraded -> 0 upgraded`，`package-state-change=changed`，`REBOOT_REQUIRED=none`，`FAILURE_SUMMARY=none`）。
  - `v2ray-agent-update-run-now`：固定 commit SHA-256 校验一致（`NO_CHANGE` / `SERVICES_OK`）。
  - 维护后 CPA doctor、抗封锁漂移与 11/11 车道验收全部 `PASS`。

## 2. 发现的问题与代码优化

实测暴露 `scripts/bwg_full_maintenance.ps1` 存在显著重复 SSH 探针（原 `Observe` 重复跑 4 次 `cpa-doctor`、3 次 `proxy-hardening-drift`、2 次 `proxy-lane-acceptance`、2 次 `control-plane-plan` 与完全重复的 `vasma-singbox-read`），且汇总 JSON 缺少步骤与总耗时统计：

- `scripts/vps_maintenance.ps1`：新增 `-PlanOnly` 开关（与 `-Apply` / `-AutoApply` / `-VerifyHealth` / `-LaneAcceptance` 互斥），供编排器仅执行 `vps-maint plan --live-inventory`，跳过附带观察项且不覆盖全量观察台账 `latest-bwg-observe.json`。
- `scripts/bwg_full_maintenance.ps1`：
  - `control-plane-plan` 与 `control-plane-final-inventory` 传入 `-PlanOnly`。
  - 合并 `vasma-xray-read` / `vasma-singbox-read` 为单次 `vasma-kernel-read`（只读模式下单次探针已覆盖双核脚本、cron、pin 与日志）。
  - `Observe` 模式在无远端写入时显式运行一次 `proxy-lane-acceptance` 并跳过 post-mutation 复跑；`RunNow` 保留完整 post 校验链（`cpa-doctor-post -> proxy-hardening-post -> proxy-lane-acceptance -> control-plane-final-inventory`）。
  - 汇总 JSON 新增单步与顶层 `duration_seconds`。
- `tests/test_maintenance_cron_family.py`：新增 `-PlanOnly` 冲突参数行为测试，并更新全链契约断言。

## 3. 验证与前后耗时对比

| 验证项 | 优化前 | 优化后 | 结论 |
| --- | ---: | ---: | --- |
| `Observe` 实机全链（`bwg`） | 532s（`control-plane-plan` 164s） | **242.56s**（`control-plane-plan` 8.27s，-54.4%） | `FULL_CHAIN_OK`（`run_id=20261204T072325Z-ed3ebe58`） |
| `RunNow` 实机全链（`bwg`） | 578s（`control-plane-plan` 155s） | **349.33s**（`control-plane-plan` 6.99s，-39.6%） | `FULL_CHAIN_OK`（`run_id=20261204T075649Z-2e58c632`） |
| 完整本地并行门禁（`scripts/run_gates.ps1 -RunParallel`） | — | `1960 passed, 36 skipped, 916 subtests passed` | `PASS` |

## 4. 回滚入口

- 本地脚本变更：`git revert <commit>` 或 `git checkout -- scripts/bwg_full_maintenance.ps1 scripts/vps_maintenance.ps1 tests/test_maintenance_cron_family.py`。
- 远端主机无新增投影文件；本次 apt 维护变更已由 `monthly-maintenance.sh` 记入 `/var/log/monthly-maintenance.log` 且 `REBOOT_REQUIRED=none`。
