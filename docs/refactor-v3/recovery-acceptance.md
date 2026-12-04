# V3-A 恢复验收（Recovery Acceptance）

**验证口径**：以下全部为**离线**验证（FakeDevice / FakeScreen / 假时钟 / tmp_path）。
未在生产手机上执行任何可能导致重复签到的动作。真机相关项见 §6「待真机」。

## 1. 验收线（对应任务最终标准）

> 发生可恢复故障时，系统可在明确预算内恢复；发生不可恢复故障时，系统可靠终止；
> 第三方 App 抢占前台时立即停止；任何不确定的业务动作都不会因自动重启而被盲目重复。

| 验收项 | 证据 | 状态 |
|---|---|---|
| 可恢复故障在预算内恢复 | `test_read_retry_caps_and_exhausts`（3 次后成功）、`test_child_never_resets_parent` | 离线通过 |
| 不可恢复故障可靠终止 | ForegroundLost/UNKNOWN/Storage 穿透测试全绿 | 离线通过 |
| 第三方抢占前台立即停止 | `test_foreground_protection.py` 九项（含 10 情况覆盖）+ 负对照 | 离线通过 |
| 不确定动作绝不盲目重复 | `test_unknown_keeps_unresolved_intent`、`test_restart_blocked_by_unresolved_action` | 离线通过 |

## 2. §9 前台保护十种情况 → 测试映射

| §9 情况 | 测试 | 断言 |
|---|---|---|
| 1 读页面发现 CapsWriter → 中止 | `TestStagesGuard.test_read_page_finds_capswriter_aborts` | foreground_lost 记录 + C10 |
| 2 点入口前其他 App → 零点击 | `TestLightBeforeStolen.test_no_light_when_stolen_before_tap` | `dev.executed==[]` |
| 3 福袋轮播中抢前台 → 停止搜索 | StageRunner guard（`_read_guarded`/`_act_guarded`） | 情况 2 同机制；guard 注入点覆盖 |
| 4 点亮前抢前台 → 不点亮 | `test_no_light_when_stolen_before_tap` | rc=7、零动作 |
| 5 点亮后核实前抢 → 不再 BACK/点击/重启 | `TestLightAfterStolen.test_no_back_or_restart_after_light_stolen` | 无 back、无 start |
| 6 浏览中抢 → 不再下一 SWIPE | `TestBrowseStolen.test_no_next_swipe_after_stolen` | swipes ≤ 1 |
| 7 `_stage_back` 不吞 ForegroundLost | `TestStageBack.test_stage_back_pierces` | pytest.raises |
| 8 `_tap_point` 不吞 ForegroundLost | `TestTapPoint.test_tap_point_pierces` | pytest.raises |
| 9 OCR/焦点异常不误判抢占 | `TestReadErrorNotStolen`（两测） | 非 C10、UNAVAILABLE≠STOLEN |
| 10 最终通知走 C10 分支 | `TestC10Notify.test_foreground_lost_uses_c10_branch` | 标题+正文+包名 |

C10 不退化：旧 `tests/integration/test_stages_wiring.py::
test_stage_failure_with_foreground_lost_notifies_redo` 与
`tests/notify/test_notify.py::test_foreground_lost_overrides_rc_and_lit` 必须仍通过
（全量回归含）。

## 3. §10 分类/预算/Journal/检查点测试清单

- **分类**（`test_classification.py`，24 项）：崩溃≠抢占、读不到≠抢占、
  OCR_EMPTY≠OCR_FAILED、DEVICE_DISCONNECTED≠BUSINESS_FAILURE、
  wrong_window 重读区分、RecoveryHalt 穿透 except Exception。
- **预算**（`test_policy.py`，含矩阵 16 行 parametrize）：只读≤3、页面≤2、重启≤2、
  跨恢复累计、Deadline 不重置、耗尽停止。
- **Journal**（`test_action_gateway.py` + `test_journal_order_e2e.py`）：intent 先于
  设备动作、intent 写失败零动作、崩溃后未决可识别、UNKNOWN 不清除、新 run/跨日不绕过。
- **检查点**（`test_checkpoints.py`，11 项）：序列化往返、损坏 fail-closed、旧 schema
  拒绝、device/account 隔离、sequence 单调、未决快照、恢复后不重发已确认动作。
- **Supervisor**（`test_supervisor.py`）：重启三重前置、重启上限累计、只读重试上限、
  检查点写失败 StorageHalt、前台穿透。

## 4. 负对照（§10 要求：破坏保护 → 测试必须失败）

`test_negative_controls.py`：
1. `test_removing_foreground_guard_allows_dispatch_when_stolen`——guard_enabled=False
   时抢占前台仍会执行（证明「护栏在场时该拦截」确实被测到）；
2. `test_removing_unknown_ban_allows_duplicate`——绕过网关两次执行 = 重复
   （证明网关的未决保护确实生效）；
3. `test_removing_budget_cap_allows_unbounded_retry`——去掉上限则不封顶
   （证明 cap 门禁确实生效）。

## 5. 变异测试（人工注入，确认测试能红）

执行记录见 delivery report / `tests/recovery` 运行日志：
| 注入 | 期望变红的测试 |
|---|---|
| 把 `ForegroundLost` 改回 `Exception` | `test_recovery_halt_is_not_caught_by_except_exception` |
| 把 gateway `_record_intent` 移到 `execute` 之后 | `test_intent_before_execute` |
| `unresolved_intents` 把 unknown 算 resolved | `test_unknown_keeps_unresolved_intent` |
| `try_crash_restart` 去掉未决检查 | `test_restart_blocked_by_unresolved_action` |
| `verdict_from_focus` 用 resumed 覆盖第三方 focused | `test_focused_is_pdd_wins_over_foreign_resumed` |
| flow 顶层去掉 `except ForegroundLost` | 情况 4/5/6/10 全红 |
| StageRunner guard 置 None | `test_stage_back_pierces`/`test_tap_point_pierces` |

## 6. 待真机（不得当作已验证）

- 崩溃受限重启的 force-stop + am start + 轮询回前台全链路；
- 恢复路径叠加后的真实总耗时（600 s 预算取值）；
- ADB 断连有界重连与恢复层组合行为；
- 从 SUBSIDY_ENTERED/BAG_ENTERED 检查点自动续跑的端到端（原语已提供，未接入调用方循环）。

## 7. 全量回归

命令：`python -m pytest tests -p no:cacheprovider`
基线（改造前）：468 passed / 4 skipped / 0 failed。
改造后结果见 delivery report（应 ≥ 基线且 0 failed）。
