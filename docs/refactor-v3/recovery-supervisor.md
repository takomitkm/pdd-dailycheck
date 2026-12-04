# V3-A Recovery Supervisor（故障恢复监督器）

状态：本阶段（V3-A）实现完毕，离线验证全绿；真机验证项见「未真机验证」一节，
**不得**当作真机已验证。

关联：
[recovery-state-machine.md](recovery-state-machine.md) ·
[adr-001-recovery-policy.md](adr-001-recovery-policy.md) ·
[recovery-acceptance.md](recovery-acceptance.md) ·
[../refactor-v2/architecture-contracts.md](../refactor-v2/architecture-contracts.md) ·
[../../contracts/changes.md](../../contracts/changes.md)（C10、C11）。

## 1. 目标与非目标

Recovery Supervisor 是一个**独立于业务状态机**的恢复决策层，位于 RunCoordinator 与
Existing Workflow 之间：

```text
RunCoordinator (bootstrap.build_and_run)
      |
      v
RecoverySupervisor
      |
      +-- FailureClassifier      （classification.py）
      +-- RecoveryPolicy         （policy.py，§7 矩阵 + §6 预算）
      +-- CheckpointStore        （checkpoints.py）
      +-- ActionGateway          （action_gateway.py，含 ActionJournal 写入）
      +-- RecoveryExecutor       （supervisor 内的受限重启/只读重试）
      |
      v
Existing Workflow（flow.py / stages.py，仍是业务决策的唯一来源）
```

职责：
1. 识别执行过程中的故障并分类（不把所有异常塞进 APP_CRASHED）；
2. 判断能否恢复、该重试读取 / 恢复页面 / 重启 App / 终止；
3. 限制每种恢复行为的次数（预算）；
4. 保存可持久化检查点；
5. 恢复时核实上次动作执行结果（Journal 未决索引）；
6. 保证业务动作不因恢复而意外重复；
7. 保证前台被第三方 App 抢走时**立即终止**。

非目标（V3-A 不做）：iOS/Appium/Airtest/Midscene、多机调度、Redis/Kafka/Celery、
重写业务状态机、修改签到步骤/成功判据/通知文案、LLM 决定点击、整段 `run_once()`
裸重跑。

## 2. 依赖方向（契约 §1）

`recovery` 是业务层的一部分，只依赖 `domain`、`storage`（内部件）与标准库，
**绝不** import `device`/`vision`/`cli`/第三方设备库。测试 `tests/contracts/
test_boundaries.py` 已把 `recovery` 纳入扫描。

- `errors.py` 只依赖标准库。
- `classification.py` 只依赖 `recovery.errors`（域内）。
- `action_gateway.py` 依赖 `domain`（ActionKind/Receipt/ExecutionStatus）+ `storage.Journal`
  + 内部 `classification`。设备/焦点经**注入的 `focus_reader` 回调**，不直接 import device。
- `checkpoints.py` 依赖 `storage.atomic`。
- `policy.py` / `supervisor.py` 依赖 `domain`（Deadline）+ 同层。

## 3. 前台保护（§2.1，最高优先级不变量）

### 3.1 三态焦点裁决

`classification.verdict_from_focus(fs, pkg)` 把 FocusState 规范成三种裁决：

| 条件 | 裁决 | 语义 |
|---|---|---|
| `focused_package == pkg` | **PDD** | 前台仍是拼多多（即使 resumed 是第三方，focused 优先） |
| `focused_package != pkg`（有值） | **STOLEN** | 第三方确占前台（focused 优先，**绝不用 resumed==pkg 覆盖**） |
| focused 缺失，resumed 非 pkg | **STOLEN** | 无 focused 时用 resumed 兜底判抢占 |
| focused+resumed 皆无 | **UNAVAILABLE** | 读不到 ≠ 被抢；有界只读重试，禁止业务动作 |

关键红线：「焦点暂时读不到」是 `FOCUS_UNAVAILABLE`，**不是** `FOREGROUND_STOLEN`，
**不是** `APP_CRASHED`。OCR/截图/焦点读取异常绝不误判成抢占（测试
`test_read_error_not_stolen`、`test_focus_unavailable_not_stolen`）。

### 3.2 立即终止机制

`ForegroundLost` 派生自 **`BaseException`**（非 `Exception`）。这样它能穿透
`flow._stage_back` / `_tap_point` / `_browse_after_light` / `bootstrap` 锚点供给器里的
`except Exception`——这些 except 是为「单个收尾/救场动作的技术失败不污染业务结果」写的，
绝不能把前台抢占当普通失败吞掉（§9.7/§9.8）。这是 Python 用 BaseException 承载
KeyboardInterrupt/SystemExit 的同款纪律。

命中 ForegroundLost 后（§2.1 禁止清单全部满足）：
- 立即中止业务流程（gateway 派发前/后护栏 + StageRunner guard + flow 顶层闸）；
- 不再点击 / 滑动 / BACK / 重入入口 / 重启 PDD / 重跑签到；
- 记录实际抢占包名；
- 走现有 **C10** 专用通知分支（标题 `PDD ⚠️ 被抢前台`，正文「今天没完成…需手动重做」）。

C10 不退化（§1.1 边界从「仅 StageFailure 路径」扩展到整个执行过程）：
- 旧 bootstrap 的 StageFailure 后焦点检查保留并升级为 `verdict_from_focus`；
- `flow.run_once` 新增业务区顶层 `except ForegroundLost` → 改写 rc=7 + 抢占包名，
  落入既有 terminal_plan + C10 通知，**不新增第二套终止/通知路径**；
- `build_and_run` 末尾兜底 `except ForegroundLost`（run_once 若未在内层收敛）→
  转 C10 终态；
- 终态收尾沿用既有 11-18 铁律（force-stop + pidof 验证 + HOME），恢复机制
  **不在 C10 终止后追加启动/BACK/业务点击**。

### 3.3 检测覆盖点（§9）

| 路径 | 护栏 |
|---|---|
| StageRunner 每个读页 / 业务 tap/swipe/back | `_read_guarded` / `_act_guarded` → guard 回调 |
| run_once 点亮一枪（派发前） | gateway `_guard()`（STOLEN 抛；UNAVAILABLE 不派发返回 blocked） |
| 点亮后、核实前 | `supervisor.check_foreground()` + `_verify_after_light` 末尾 `_fg_guard` |
| 浏览段每次 SWIPE 前 | `_browse_after_light` 循环内 `_fg_guard` |
| `_stage_back` / `_tap_point` 入口 | `_fg_guard` |
| 收尾 `_final_scroll` | 仅 rc=0 成功路径触发；被抢已转 rc=7，不进入 |

无 gateway/supervisor（47 案行为基线）时，上述护栏全部退化为旧行为——**逐字不变**，
这是本阶段「不降低现有安全性」同时「不破坏 47 基线」的实现方式。

## 4. UNKNOWN_EXECUTION（§2.2，绝不自动重发）

```text
点击立即点亮 → ADB 已发送 → 连接中断 → 无回执
```

无法判断点击成功与否时：
- 网关仍记 intent（先记账）、再执行、再记 UNKNOWN 回执；
- `Journal.unresolved_intents()` 把 `unknown_execution` 回执**排除在已解决之外**
  （只有 ACKNOWLEDGED/REJECTED 算解决）→ intent 始终「未决」；
- 跨进程、跨日、跨版本、回滚后读同一份 journal，未决保留（测试
  `test_unknown_never_cleared_by_new_run`）；
- supervisor 重启前检查 `has_unresolved_business()`，有未决 → 拒绝重启（测试
  `test_restart_blocked_by_unresolved_action`）。

本机只保证「可追踪 + 防重复发送」，不宣称远端动作 exactly-once。

## 5. ActionGateway（§5：先记账后开枪）

唯一的安全设备动作派发通道，替代原先散落在 flow / bootstrap 各处的
`device.execute()` + `journal.record_*` 手序：

1. 业务动作派发**前** `record_intent`（落盘失败 → StorageHalt 穿透，绝不允许
   「先操作再补记」或「捕获异常静默放行」）；
2. 派发前读焦点裁决：STOLEN → ForegroundLost 穿透（零动作）；UNAVAILABLE → 不派发、
   返回 blocked（有界只读重试在 policy 层）；PDD → 放行；
3. 派发后 `record_receipt`（失败同样 fail-closed）；
4. 回执分诊：REJECTED 且 `wrong_window_package`/`wrong_window_kind` → **重新读焦点**
   区分「被抢」（→ ForegroundLost）vs「纯门禁拒绝」（PDD 已回来）vs「读不到」；
   UNKNOWN → 保留未决、绝不重发。

**§5 修复的旧 bug**：`flow.run_once` 旧代码是 `execute → record_intent → record_receipt`
（开枪后才记账）。若动作已发、进程在 record_intent 前崩溃，未决意图丢失。
现已改为：有 gateway → 走网关；无 gateway → 旧路径但**同样先记账后开枪**
（测试 `test_intent_persisted_before_execute_legacy`）。

## 6. CheckpointStore（§5 检查点）

记录**已验证**的业务状态（不因为点击命令返回成功就标完成）：

| 检查点 | 提交时机 |
|---|---|
| RUN_STARTED | build_recovery（可选） |
| APP_READY / SUBSIDY_ENTERED / BAG_ENTERED | 各阶段确认落地（恢复层，生产路径接线点在 supervisor 内提供，调用方核实后 commit） |
| LIGHT_INTENT_RECORDED / LIGHT_DISPATCHED | 点亮派发前后 |
| LIGHT_VERIFIED | 核实成功（lit 确定） |
| BROWSE_COMPLETED / RUN_COMMITTED | 浏览段 / 标记落盘后 |

要求：
- **原子落盘**（`storage.atomic.atomic_write_text`）；
- **schema 版本化**（当前 1；未知版本拒绝，不猜迁移）；
- **保留历史**（`.history.jsonl` 追加 + 最新态单文件，半截行容错跳过）；
- **不覆盖未决动作**（每次 commit 快照当前 journal 的 unresolved action_ids）；
- **检查点写失败 fail-closed**（StorageHalt；例外：`RUN_COMMITTED` 在日标记已落盘后，
  降级为 note——不因补充状态没写就把真成功的签到改判失败，I11 同款）；
- **跨日期不误恢复**（检查点带 business_date + device_id + account_slot 三元组，
  恢复前调用方必须核对，命名空间隔离测试 `test_different_account_no_cross_pollution`）；
- **sequence 单调不减**（乱序回退提交拒绝）。

## 7. 恢复预算（§6）

`RecoveryBudget`（policy.py）默认：

```toml
[recovery]
enabled = true
max_read_retries = 3
max_page_recoveries = 2
max_app_restarts = 2
retry_backoff_seconds = [1, 2, 4]
stop_on_foreground_lost = true
stop_on_unknown_execution = true
resume_from_checkpoint = true
allow_full_run_restart = false      # §2.3 禁止整段 run_once 重跑
total_recovery_seconds = 600
```

- 每个数字都有实际执行门禁（BudgetState.can_* / spend_*）；超限 → RecoveryExhausted；
- 使用 monotonic `domain.Deadline`；`child()` 保证子预算继承父截止、**嵌套不重置**
  （测试 `test_child_never_resets_parent`）；
- App 重启次数存 Supervisor 实例（一次 run 只建一次实例），跨同一次 run 的全部恢复
  过程累计（测试 `test_restart_limited_to_2_across_recovery`）。

### 7.1 总时间预算取值依据（§6 要求先采集再决定）

- 生产 systemd：`TimeoutStartSec=25min`（1500 s），`OnCalendar 10:00`；
- 真机一轮正常路径实测构成：浏览段 ~15 s + 最终 20 次下滑（每次滑+1 s ≈ 40 s）+
  各段 step_wait（4 s × 多次）+ 冷启动轮询（≤30 s）+ 关 app 两段窗（3 s+6 s）≈
  正常 < 2 min，异常路径（入口/福袋重试耗尽）约 5 min；
- 恢复只在异常时**叠加**。取 `total_recovery_seconds=600 s`：与既有异常路径叠加后
  仍 < 1500 s 的 systemd 上限，既不挤占生产任务可用运行时间，又给有界重试留余量。
- **未真机压测恢复路径的实际耗时**（V3-A 只离线验证；真机启用前须复测总时长不触 systemd）。

## 8. App 重启后的恢复（§8，不把重启等同重跑签到）

`supervisor.try_crash_restart(verdict)` 的三重前置（缺一不可）：

1. **焦点非 STOLEN**：有第三方在前台 → 交给 ForegroundLost 终止路径，绝不重启（测试
   `test_restart_blocked_by_stolen_foreground`）；
2. **无未决业务动作**：journal 有未决 LIGHT/TAKE → 绝不重启重跑（§2.2，测试
   `test_restart_blocked_by_unresolved_action`）；
3. **确认进程不在 + 有预算 + 未过截止**：`pid_of()` 返回非 None（进程还在）→ 不是崩溃，
   不许 force-stop 掩盖定位错误（§4.C，测试 `test_restart_blocked_when_pid_alive`）。

重启后：`check_foreground()` 重新建立焦点（禁止复用旧坐标/旧观察）；
业务是否已完成由调用方读检查点判断，supervisor 不发明新的成功证据。

## 9. 失败分类（§3）

`FailureKind`：FOREGROUND_STOLEN / FOCUS_UNAVAILABLE / DEVICE_DISCONNECTED /
DEVICE_TIMEOUT / SCREENSHOT_FAILED / OCR_FAILED / OCR_EMPTY / PAGE_NOT_RECOGNIZED /
APP_CRASHED / APP_NOT_RESPONDING / ACTION_REJECTED / UNKNOWN_EXECUTION /
BUSINESS_FAILURE / STORAGE_FAILURE / RECOVERY_EXHAUSTED / NONE。

分类须有真实证据（`classify_*` 纯函数），关键区分测试在 `test_classification.py`：
- 崩溃（pid 不在 + 无第三方）≠ 抢占（有第三方）≠ 读不到；
- OCR_EMPTY（成功没认到字）与 OCR_FAILED（引擎异常）由调用方按证据区分（两者恢复
  动作相同=只读重试，但类别不同）；
- ADB 断连（io_error）与业务失败（StageFailure → BUSINESS_FAILURE）不同类。

## 10. 未真机验证项（诚实标注）

以下只在 FakeDevice/FakeScreen/假时钟/临时目录上离线验证，**未真机验证**：
- 崩溃受限重启的真实 force-stop + am start + 轮询回前台全链路；
- 恢复路径的实际总耗时（600 s 预算取值待真机复测）；
- ADB 断连有界重连（connect_retries）与恢复层叠加后的真实行为；
- 从可信检查点「续跑」在生产时序下的端到端表现（V3-A 提供了 commit/restore 原语与
  门禁，但把 SUBSIDY_ENTERED/BAG_ENTERED 的自动续跑接入调用方属于后续阶段）。

## 11. 代码位置

- `src/pddcheck/recovery/`：errors / classification / action_gateway / checkpoints /
  policy / supervisor；
- `src/pddcheck/workflow/flow.py`：业务区顶层 ForegroundLost 闸、`_dispatch_light`、
  `_dispatch_action`、`_fg_guard`、RUN_COMMITTED 检查点、legacy 路径记账顺序修正；
- `src/pddcheck/workflow/stages.py`：StageRunner `guard` 回调 + `_read_guarded`/
  `_act_guarded`；
- `src/pddcheck/cli/bootstrap.py`：`build_recovery`、`_make_stage_guard`、
  StageFailure 焦点检查升级、RunDeps 注入、末尾 ForegroundLost 兜底；
- `src/pddcheck/device/fake.py`：`set_foreground`/`set_pid`/`pid_of` 测试钩子；
- `src/pddcheck/storage/journal.py`：`unresolved_intents` 把 UNKNOWN 回执排除在已解决外。
