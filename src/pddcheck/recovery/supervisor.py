"""V3-A 恢复监督器（契约 §1、§4、§8）：把分类、策略、预算、检查点、网关编排成一层。

职责边界（红线）：
- **不重写 PDD 业务状态机**——业务决策唯一来源仍是 workflow（flow / stages）。
  本层只做「出了故障后：能不能恢复、恢复几次、从哪儿继续、什么时候必须终止」。
- 前台被抢 → 立即穿透（不在此层吞、不重启 PDD、不重跑签到）。
- UNKNOWN 执行 → 不在此层重发；转只读核实或终止。
- 崩溃重启 → 只有 §8 三重前置全过（确认 APP_CRASHED + 无第三方前台 + 无未决业务动作）
  且预算/截止允许才做；重启后必须重新建立焦点/截图/识别，**禁止复用旧坐标/旧观察**。

恢复后的续跑与 §2.3 禁止的「run_once 裸重跑」的区别（ADR-001 详述）：本层只在
**已证明本轮尚未派发任何有业务效果的动作**（无未决 intent、且最后检查点在
LIGHT_INTENT_RECORDED 之前）时才允许重启后重进——此时重跑没有「已完成业务动作被
重复执行」的风险，因为根本没有业务动作发生过。任一有业务效果可能已发生 → 绝不重跑。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from pddcheck.domain import Deadline
from pddcheck.recovery.action_gateway import ActionGateway
from pddcheck.recovery.checkpoints import CheckpointStore, RunCheckpoint
from pddcheck.recovery.classification import (
    NON_RECOVERABLE,
    FailureKind,
    FocusVerdict,
    classify_exception,
)
from pddcheck.recovery.errors import (
    ForegroundLost,
    RecoveryExhausted,
    StorageHalt,
    UnresolvedAction,
)
from pddcheck.recovery.policy import BudgetState, RecoveryBudget, decide


@dataclass(frozen=True, slots=True)
class SupervisorConfig:
    """一次运行绑定给 Supervisor 的静态身份（写入检查点）。"""

    run_id: str
    business_date: str
    app_id: str
    profile_hash: str
    config_hash: str


class RecoverySupervisor:
    """run 级恢复协调器。整轮 run 只建一次实例（预算据此累计，§6）。"""

    def __init__(self, *, device, gateway: ActionGateway, journal,
                 checkpoints: CheckpointStore | None, ns, cfg: SupervisorConfig,
                 budget: RecoveryBudget, deadline: Deadline, now_ns: Callable[[], int],
                 sleep: Callable[[float], None] = time.sleep,
                 pid_of: Callable[[], int | None] | None = None,
                 restart: Callable[[], None] | None = None) -> None:
        self.device = device
        self.gateway = gateway
        self.journal = journal
        self.checkpoints = checkpoints
        self.ns = ns
        self.cfg = cfg
        self.budget = budget
        self.deadline = deadline
        self.now_ns = now_ns
        self._sleep = sleep
        self._pid_of = pid_of
        self._restart = restart
        self.state = BudgetState()
        self._seq = 0
        self.last_verdict: FocusVerdict | None = None
        self.restarts_done = 0

    # ---- 时间预算 ---------------------------------------------------
    def expired(self) -> bool:
        return self.deadline.expired(self.now_ns())

    def _child_deadline(self, limit_s: float) -> Deadline:
        return self.deadline.child(int(limit_s * 1_000_000_000), self.now_ns())

    def _backoff(self, spent: int) -> float:
        seq = self.budget.retry_backoff_seconds
        if not seq:
            return 0.0
        return seq[min(spent, len(seq) - 1)]

    # ---- 前台护栏 ---------------------------------------------------
    def check_foreground(self) -> FocusVerdict:
        """读焦点并裁决。STOLEN→穿透 ForegroundLost；UNAVAILABLE→返回让上层重试。"""
        v = self.gateway.read_verdict()
        self.last_verdict = v
        if v.is_stolen:
            raise ForegroundLost(v.package or "unknown", reason="supervisor focus check")
        return v

    # ---- 检查点 -----------------------------------------------------
    def commit(self, checkpoint: str, verified_state: str) -> None:
        """提交一条**已验证**检查点。无 checkpoint store 时跳过；落盘失败→StorageHalt。"""
        if self.checkpoints is None:
            return
        self._seq += 1
        unresolved = ()
        if self.journal is not None:
            try:
                unresolved = tuple(e.payload.get("action_id", "")
                                   for e in self.journal.unresolved_intents())
            except OSError as exc:
                raise StorageHalt(reason=f"journal read for checkpoint: {exc}") from exc
        cp = RunCheckpoint(
            schema_version=1, run_id=self.cfg.run_id, device_id=self.ns.device_id,
            account_slot=self.ns.account_slot, business_date=self.cfg.business_date,
            checkpoint=checkpoint, sequence=self._seq, app_id=self.cfg.app_id,
            profile_hash=self.cfg.profile_hash, config_hash=self.cfg.config_hash,
            last_verified_state=verified_state, unresolved_action_ids=unresolved,
            updated_at=time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime()))
        try:
            self.checkpoints.commit(cp, self.ns)
        except OSError as exc:
            raise StorageHalt(reason=f"checkpoint write: {exc}") from exc
        except ValueError as exc:
            raise StorageHalt(reason=f"checkpoint invalid: {exc}") from exc

    def has_unresolved_business(self) -> tuple[str, ...]:
        if self.journal is None:
            return ()
        try:
            return tuple(e.payload.get("action_id", "")
                         for e in self.journal.unresolved_intents())
        except OSError as exc:
            raise StorageHalt(reason=f"journal read unresolved: {exc}") from exc

    def prior_unresolved_same_cycle(self) -> tuple[str, ...]:
        """**同一活动周期**（同 run_id 命名空间 = 同一 business_date 的签到周期）内
        的未决业务动作。

        run_id = `run-<business_date>`（app.py 定），action_id = `<run_id>-<kind>-<ns>`。
        日签到的「逻辑效果」按天重置，所以：
        - 同一 business_date 内（崩溃后当天 --force 重试共用 run_id）→ 未决 LIGHT/TAKE
          必须阻断新枪（§2.2「绝不自动重发」、跨进程/回滚换 ActionId 不能绕过）；
        - 跨日的旧未决 → **保留、不清除**（§2.2「跨日期…保留未决动作的安全约束」、
          契约 §10「不能自动按日期清除 UNKNOWN」），但它是**另一天的另一活动周期**，
          不阻断今天的新一枪（否则会永久 brick 每日签到；§5「跨日期不能误恢复昨天的业务」）。
        本 run 此刻尚未 record 自己的 intent，故同命名空间命中的只可能是本轮之前的未决。
        """
        prefix = f"{self.cfg.run_id}-"
        return tuple(aid for aid in self.has_unresolved_business() if aid.startswith(prefix))

    def assert_no_prior_unresolved(self) -> None:
        """派发新的业务动作**前**的门禁（契约 §10 / 任务 §2.2）。

        只看同一活动周期（同 run_id 命名空间）内的未决；跨日旧未决保留但不阻断。
        """
        prior = self.prior_unresolved_same_cycle()
        if prior:
            raise UnresolvedAction(prior, reason="same-cycle unresolved; do not re-send")

    # ---- 只读重试（§4.A）-------------------------------------------
    def read_with_retry(self, op: Callable[[], object], *, kind: FailureKind) -> object:
        """对只读操作（截图/焦点/OCR/XML）做有界重试。继承父 deadline，不重置。

        op 抛异常即视为该类只读故障，按预算退避重试；预算/截止耗尽 → RecoveryExhausted。
        重试绝不改变设备业务状态（调用方只提供只读 op）。
        """
        decision = decide(kind)
        if not decision.read_retry:
            return op()
        attempt = 0
        while True:
            if self.expired():
                raise RecoveryExhausted(kind="deadline", reason="read retry after deadline")
            try:
                return op()
            except (ForegroundLost, UnresolvedAction, StorageHalt, RecoveryExhausted):
                raise                       # 终止信号绝不当作可重试只读故障
            except Exception as exc:
                cls = classify_exception(exc)
                if cls in NON_RECOVERABLE:
                    raise
                if not self.state.can_read_retry(self.budget.max_read_retries):
                    raise RecoveryExhausted(kind="read_retry", reason=f"read failed: {exc}")
                self.state.spend_read()
                self._sleep(self._backoff(self.state.read_retries - 1))
                attempt += 1

    # ---- PDD 崩溃 + 受限重启（§4.C、§8）---------------------------
    def try_crash_restart(self, *, verdict: FocusVerdict) -> bool:
        """确认崩溃后的**唯一**安全重启入口。返回 True=已安全重启并重新确认前台在 PDD。

        三重前置（缺一不可）：
        1. 焦点裁决非 STOLEN（有第三方在前台 → 交 guard 的终止路径，这里绝不重启）；
        2. 无未决业务动作（LIGHT/TAKE 结果未知 → 绝不重启重跑，§2.2）；
        3. 进程确实不在（pid_of→None）且预算/截止允许（§6）。
        重启后重新读焦点确认回到 PDD（第三方可能趁重启抢前台 → 再判一次）。
        """
        if not self.budget.enabled:
            return False
        if verdict.is_stolen:
            return False
        decision = decide(FailureKind.APP_CRASHED)
        if not decision.app_restart:
            return False
        if self.has_unresolved_business():
            return False
        if not self.state.can_app_restart(self.budget.max_app_restarts):
            return False
        if self.expired():
            return False
        if self._pid_of is not None and self._pid_of() is not None:
            # 进程还在 → 不是「崩溃退出」，不许 force-stop 掩盖定位错误（§4.C）
            return False
        if self._restart is None:
            return False
        self.state.spend_restart()
        self.restarts_done += 1
        self._restart()
        # 重启后重新建立焦点（禁止复用重启前观察）；若被第三方抢 → 穿透终止。
        self.check_foreground()
        return True


__all__ = ["RecoverySupervisor", "SupervisorConfig"]
