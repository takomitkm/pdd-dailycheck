# ADR-001：Recovery 层的策略与终止信号设计

- 状态：已采纳（V3-A）
- 日期：2026-12-05
- 决策者：本工作区（依据任务规格 + 现有代码行为基线自行裁决）
- 关联：recovery-supervisor.md、recovery-state-machine.md、
  contracts/changes.md（C10 保留、C11 新增）

## 背景

系统要在不降低现有安全性的前提下引入故障恢复层，同时：
1. 前台被第三方 App 抢走必须立即终止（最高优先级，且扩展到整个执行过程，不止
   StageFailure 路径）；
2. UNKNOWN_EXECUTION 绝不自动重发；
3. 禁止把整段 `run_once()` 裸包成重试循环；
4. 不重写 PDD 业务状态机；
5. 保留现有 47 案行为基线 + 双分辨率回归 + C10 通知不退化。

关键约束是现有代码里大量 `except Exception` 是为「单个收尾/救场动作的技术失败不污染
业务结果（I11）」写的——前台抢占若用普通 `Exception` 表达，就会被这些层吞掉，
退化成「继续点下一枪」。

## 决策

### D1：ForegroundLost / FocusUnavailable / UnresolvedAction / StorageHalt /
RecoveryExhausted 全部派生自 **BaseException**，不是 Exception。

**理由**：任务 §2.1 明确要求 ForegroundLost「穿透所有普通异常处理层」。用 BaseException
是 Python 表达「这是必须冒泡的控制流信号，不是可恢复错误」的规范手段（KeyboardInterrupt
同构）。结构性保证「不会被 except Exception 吞」，无需要求每处 except 都改成
`except Exception as e:  if isinstance(e, RecoveryHalt): raise`——那种做法易漏、
且违背「不破坏现有 except 语义」。

**代价**：测试里 `pytest.raises(ForegroundLost)` 必须指定具体类型；`except Exception`
不再捕获它们（这正是目的）。已在 test_classification 加结构断言证明。

### D2：单一通知来源——ForegroundLost 汇入既有 C10 路径，不新建终止/通知分支。

**方案**：`run_once` 把业务区（点前终态→点亮→核实）包进 `try/except ForegroundLost`；
命中后改写 `stage_rc=7 + fg_intruder`，落到**既有** terminal_plan + `render_notification`
的 foreground_lost 分支。StageFailure 路径继续走 bootstrap 原有的 focus 检查（升级为
`verdict_from_focus`）。两者汇入同一 C10 通知文案（逐字保留 `PDD ⚠️ 被抢前台`）。

**理由**：任务「不得自行实现另一套业务状态机」「不修改用户指定的通知文案」「走现有
C10 专用通知分支」。复用既有终止/通知核 = 零文案漂移、零第二套状态机。

**被否方案**：在 recovery 层自己发通知/返回自己的 outcome —— 会造成两套通知路径、
两套终态收尾，违反「原有 Workflow 是业务决策唯一来源」。

### D3：三态焦点裁决（PDD / STOLEN / UNAVAILABLE），focused 优先、resumed 仅兜底。

**理由**：§2.1 红线——「不得以 resumed==PDD 覆盖已确认的第三方 focused 窗口」
「焦点读不到 = FOCUS_UNAVAILABLE 不是被抢」。`verdict_from_focus` 把这条规则编码成
唯一函数，gateway/supervisor/bootstrap 全部复用它，避免各处判据漂移。

### D4：先记账后开枪统一到 ActionGateway，并修复 legacy 路径的顺序 bug。

**理由**：§5 指出旧 `flow.run_once` 是 `execute→record_intent→record_receipt`（错序）。
统一走网关；但为不破坏 47 案基线（不注入 gateway 的旧单测），legacy 分支也改成
「先 record_intent 再 execute」。两条路都满足「动作发送后崩溃 → journal 留未决意图」。

### D5：UNKNOWN 回执不算「已解决」，改 `Journal.unresolved_intents`。

**理由**：§2.2 要求 UNKNOWN 跨崩溃/跨 run 保留、绝不因重启清除。旧实现里只要有 receipt
就算 resolved——UNKNOWN 会被误判已解决。改为只有 ACKNOWLEDGED/REJECTED 算解决。

**影响面核对**：现有 `test_storage.py` 的 unresolved 断言是「a2 完全没有 receipt」，
新语义下仍为未决，逐字通过；无测试断言 UNKNOWN 已 resolved。

### D6：预算计数存在 run 级 Supervisor 实例（一次 run 只建一次）；deadline 用 domain.Deadline。

**理由**：§6「不能因为每次重启都重新构造 Supervisor 而清空次数」→ 计数挂在实例上；
「嵌套重试不重置预算」→ 复用已实现 `Deadline.child()` 的 min 语义，不自造。

### D7：崩溃重启三重前置（无第三方前台 ∧ 无未决业务动作 ∧ pid 不在 ∧ 预算内）。

**理由**：§4.C/§8「禁止仅因焦点不是 PDD 就 force-stop 再打开」「UNKNOWN 不得以重启清除」。
`pid_of()` 提供进程存在性证据；未决检查来自 journal；第三方前台检查来自 verdict。

### D8：恢复层旁路化（gateway/supervisor 为 None 时逐字旧行为）。

**理由**：任务要求「保留 47 基线业务语义」「新增恢复机制不能让 C10 退化」同时
「不降低现有安全性」。把新护栏做成「注入才生效」，基线不注入=零回归；生产注入=新护栏。
`guard_enabled=False`（无 focus 能力设备，如旧 FakeAdb）也让网关退化为直通，
保证 `_cmd_run` 接线测试不受影响。

### D9：总时间预算取 600 s。

**理由**：见 recovery-supervisor.md §7.1（systemd 1500 s − 正常/异常路径实测构成）。
恢复只在异常时叠加，600 s 不挤占生产可用运行时间。**真机未压测**，标为待验。

## 后果

- 正面：前台抢占/UNKNOWN 的保护成为结构性保证（BaseException + 单一网关 + 单一裁决函数），
  而非散落的 if；47 基线与 C10 零回归由「旁路 + 复用既有核」保证。
- 代价：恢复信号是 BaseException，调用方必须显式 `except ForegroundLost`/
  `except RecoveryHalt`；新增 recovery 包与文档。
- 边界：SUBSIDY/BAG 的自动「从检查点续跑」只提供了原语与门禁，未接入调用方自动循环
  （属后续阶段），V3-A 交付的是「可恢复故障在预算内恢复 + 不可靠靠故障可靠终止 +
  抢占立即停 + 不确定动作绝不盲目重复」，不含业务续跑自动化。
