# V3-A 恢复状态机

本文件描述 Recovery Supervisor 的**恢复层**状态转移，不替代 Workflow 的业务状态机
（业务决策唯一来源仍是 flow/stages）。恢复层只在「发生故障」时接管决策。

## 状态

```text
RUNNING                正常推进（业务 workflow 拥有）
READ_RETRY             只读重试中（重读焦点/截图/OCR/XML）
PAGE_RECOVER           页面恢复中（BACK/重观察，经前台护栏）
CRASH_CONFIRM          收集崩溃证据（pid/focus/epoch/上次观察）
RESTART                受限重启 PDD（三重前置全过才进）
RESUME_PROVE           重启后重新证明业务状态（新焦点/截图/识别，禁复用旧观察）
HALT_FOREGROUND        前台被第三方抢占 → 终止（最高优先级）
HALT_UNKNOWN           动作结果未知 → 只读核实或终止，禁止重发/重启清除
HALT_STORAGE           检查点/Journal 落盘失败 → 终止，禁止新动作
HALT_EXHAUSTED         恢复预算/总截止耗尽 → 终止
TERMINAL               终态（既有 C10/rc 通知 + 11-18 关 app 收尾）
```

## 转移图

```text
              +---------------- 故障证据 ----------------+
              |                                          |
RUNNING --(focus==STOLEN)--> HALT_FOREGROUND ------------|--> TERMINAL (C10)
   |                        (BaseException 穿透所有 except)
   |
   +--(读只读操作异常)--> READ_RETRY --成功--> RUNNING
   |        ^                  |预算/截止耗尽
   |        +---child deadline-+--> HALT_EXHAUSTED --> TERMINAL
   |
   +--(页面/页型异常)--> PAGE_RECOVER(经前台护栏) --恢复失败--> RUNNING/业务失败
   |
   +--(REJECTED: wrong_window_*)--> 重新读焦点
   |        STOLEN?--> HALT_FOREGROUND
   |        PDD?  --> ACTION_REJECTED（纯门禁，交业务处理）
   |        UNAVAILABLE?--> READ_RETRY
   |
   +--(UNKNOWN_EXECUTION)--> HALT_UNKNOWN
   |        (intent 保留未决，禁止重发/禁止重启清除)
   |
   +--(journal/checkpoint 写失败)--> HALT_STORAGE
   |        (禁止派发未执行的新业务动作)
   |
   +--(崩溃证据：pid 不在 + 无第三方 + 无未决 + 预算内)
            --> CRASH_CONFIRM --> RESTART --> RESUME_PROVE --> RUNNING(从检查点续)
            (任一前置不满足 --> 拒绝重启 --> RUNNING/终止)

READ_RETRY / PAGE_RECOVER / RESTART 各自消耗预算计数（跨同一次 run 累计，不重置）
```

## 不变量（转移必须始终成立）

| ID | 不变量 | 守护点 |
|---|---|---|
| R1 | 确认第三方前台 ⇒ 唯一出路 HALT_FOREGROUND→TERMINAL(C10)，零业务动作 | gateway `_guard`/`assert_foreground`、supervisor `check_foreground`、StageRunner guard、flow 顶层闸 |
| R2 | UNKNOWN 回执 ⇒ intent 永久未决，任何转移都不得重发它 | `journal.unresolved_intents` 排除 unknown；`try_crash_restart` 未决即拒 |
| R3 | 派发业务动作前 intent 必已落盘 | `ActionGateway.dispatch` 先 `record_intent` |
| R4 | intent 落盘失败 ⇒ 不执行设备动作 | `record_intent` OSError→StorageHalt |
| R5 | 恢复动作计数只增不减，超预算 ⇒ HALT_EXHAUSTED | BudgetState 由 run 级 Supervisor 持有 |
| R6 | 任何子重试继承父 deadline，不得重置 | `Deadline.child()`（min） |
| R7 | 重启仅在「无第三方前台 ∧ 无未决 ∧ 进程确实不在」时发生 | `try_crash_restart` 三重前置 |
| R8 | 焦点读不到 ≠ 被抢 ≠ 崩溃 | `verdict_from_focus` 三态 |
| R9 | 检查点只记已验证状态；写失败 fail-closed | `supervisor.commit`（RUN_COMMITTED 例外降级 note） |
| R10 | 恢复层不改变业务成功判据/通知文案/终态收尾策略 | 仅复用既有 terminal_plan + render_notification |

## 与 47 案基线的关系

无 gateway/supervisor 注入（基线单测不注入）时，恢复层完全旁路：
flow/stages 行为与改造前**逐字一致**。恢复状态机只在生产真机路径
（`build_recovery` 检测到 device 具备 focus 能力）才激活。
