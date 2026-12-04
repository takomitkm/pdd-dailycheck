"""V3-A 动作网关（契约 §2.2、§5）：把「先记账后开枪」与前台护栏统一到一处。

替代原先散落在 flow / bootstrap 各处、各写各的 `device.execute(intent, pt)` +
`journal.record_*` 手序。本模块是**唯一**派发设备变更动作的安全通道：

1. **先记账后开枪**（§5 修正）：业务动作在 `device.execute` 之前必须把 intent 落 Journal。
   Journal 写失败 → StorageHalt（穿透），绝不允许「先操作再补记」或「异常静默放行」。
2. **前台护栏**（§2.1）：业务动作派发前读焦点。STOLEN → ForegroundLost（穿透）；
   UNAVAILABLE → 不派发、返回 blocked 让上层有界只读重试；PDD → 放行。
3. **回执分诊**（§2.1/§2.2）：REJECTED 且 `wrong_window_*` → 重新读焦点区分「被抢」
   vs「读不到」vs「纯门禁拒绝」；UNKNOWN → 保留未决 intent、绝不重发。

网关只依赖 DevicePort / Journal / 一个 focus_reader（读焦点），不认识 PDD 业务页型。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pddcheck.domain import ActionKind, ActionReceipt, ExecutionStatus
from pddcheck.recovery.classification import (
    FailureKind,
    FocusVerdict,
    classify_reject,
    verdict_from_focus,
)
from pddcheck.recovery.errors import ForegroundLost, StorageHalt

# 需要前台护栏的业务动作（生命周期动作 START/STOP/HOME/WAKE/DISMISS 不拦前台，
# 否则收尾/唤醒自己会把自己挡死；但 STOP/HOME 仍走记账之外的路径，这里不记账）。
_BUSINESS_KINDS = frozenset({ActionKind.TAP, ActionKind.SWIPE, ActionKind.BACK})


@dataclass(frozen=True, slots=True)
class DispatchResult:
    """一次受控派发的结果。

    - receipt=None 且 blocked=True：动作**未发出**（前台未确认 PDD），上层可只读重试；
    - receipt 非空：已发出并记账回执；failure_kind 指示 UNKNOWN / 门禁拒绝等。
    """

    intent_id: str
    receipt: ActionReceipt | None
    failure: FailureKind = FailureKind.NONE
    verdict: FocusVerdict | None = None
    blocked: bool = False
    notes: tuple[str, ...] = field(default=())

    @property
    def dispatched(self) -> bool:
        return self.receipt is not None and not self.blocked


class ActionGateway:
    """唯一的安全动作派发通道。

    focus_reader:  () -> FocusState|None —— 读一次真实焦点（生产=device.focus，
                   读失败返回 None，网关据此判 UNAVAILABLE）。
    journal:       Journal|None —— 为 None 时跳过记账（dry-run / 纯基线单测；
                   生产必须给，否则 §5 不成立）。
    persist_business: 是否对业务动作记账（dry-run 时 False）。
    """

    def __init__(self, device, journal, focus_reader, *, pkg: str,
                 persist_business: bool = True, journal_detail=None,
                 guard_enabled: bool = True) -> None:
        self._device = device
        self._journal = journal
        self._focus = focus_reader
        self._pkg = pkg
        self._persist_business = persist_business
        self._journal_detail = journal_detail or (lambda intent, point: {})
        # guard_enabled=False：设备没有 focus 能力（旧 FakeAdb/无焦点后端）——
        # 护栏整体跳过，行为与旧 device.execute 逐字一致（47 案基线）。
        self._guard_enabled = guard_enabled

    # ---- 焦点护栏 ---------------------------------------------------
    def read_verdict(self) -> FocusVerdict:
        if not self._guard_enabled:
            return FocusVerdict("pdd", package=self._pkg)   # 无焦点能力：按 PDD 放行
        try:
            fs = self._focus()
        except Exception:                     # noqa: BLE001 — 读失败=读不到，不是被抢
            return FocusVerdict("unavailable", window_kind="read_error")
        if fs is None:
            return FocusVerdict("unavailable")
        return verdict_from_focus(fs, self._pkg)

    def _guard(self) -> FocusVerdict:
        v = self.read_verdict()
        if v.is_stolen:
            # §2.1 最高优先级：命中即穿透，绝不落一个业务动作。
            raise ForegroundLost(v.package or "unknown", reason="pre-dispatch focus check")
        return v

    def assert_foreground(self) -> FocusVerdict:
        """只读前台断言（供 dispatch 之外的护栏点调用，如 run_once 点亮前/核实前）。

        STOLEN → ForegroundLost（穿透）；其余返回裁决（UNAVAILABLE/PDD）交调用方决策。
        guard 未启用时恒返回 PDD（无焦点能力设备不拦）。
        """
        if not self._guard_enabled:
            return FocusVerdict("pdd", package=self._pkg)
        v = self.read_verdict()
        if v.is_stolen:
            raise ForegroundLost(v.package or "unknown", reason="read-side foreground check")
        return v

    # ---- 记账 -------------------------------------------------------
    def _record_intent(self, intent, point, detail=None) -> None:
        if not self._journal or not self._persist_business:
            return
        payload = detail if detail is not None else (self._journal_detail(intent, point) or {})
        try:
            self._journal.record_intent(intent.action_id, intent.kind.value, payload)
        except OSError as exc:
            # §5：intent 没落盘就禁止开枪；StorageHalt 穿透，不静默放行。
            raise StorageHalt(reason=f"record_intent failed: {exc}") from exc

    def _record_receipt(self, intent, receipt) -> None:
        if not self._journal or not self._persist_business:
            return
        try:
            self._journal.record_receipt(intent.action_id, receipt.status.value,
                                         receipt.error_code)
        except OSError as exc:
            # 动作已发但回执没落——比「没记账就开枪」轻，但同样不能让恢复误判：
            # 这里仍按 fail-closed 穿透（上层会保守处理该未决/未知）。
            raise StorageHalt(reason=f"record_receipt failed: {exc}") from exc

    # ---- 派发 -------------------------------------------------------
    def dispatch(self, intent, point=None, detail=None) -> DispatchResult:
        kind = getattr(intent, "kind", None)
        is_business = kind in _BUSINESS_KINDS

        verdict: FocusVerdict | None = None
        if is_business:
            verdict = self._guard()
            if not verdict.is_pdd:
                # FOCUS_UNAVAILABLE：不派发，返回 blocked（有界只读重试在 policy 层）。
                return DispatchResult(intent.action_id, None,
                                      failure=FailureKind.FOCUS_UNAVAILABLE,
                                      verdict=verdict, blocked=True,
                                      notes=("焦点未确认 PDD，暂缓业务动作",))

        if is_business:
            self._record_intent(intent, point, detail)      # §5：先记账（开枪前的 epoch）

        receipt = self._device.execute(intent, point)

        if is_business:
            self._record_receipt(intent, receipt)            # 后记账回执

        # 回执分诊：wrong_window_* 必须重新读焦点区分被抢/读不到/纯拒绝（§2.1）。
        failure = FailureKind.NONE
        if receipt.status is ExecutionStatus.REJECTED:
            if receipt.error_code in ("wrong_window_package", "wrong_window_kind"):
                recheck = self.read_verdict()
                failure = classify_reject(receipt.error_code, recheck)
                if recheck.is_stolen:
                    raise ForegroundLost(recheck.package or "unknown",
                                         reason=f"execute rejected {receipt.error_code}")
            else:
                failure = classify_reject(receipt.error_code, verdict)
        elif receipt.status is ExecutionStatus.UNKNOWN_EXECUTION:
            # §2.2：保留未决 intent（已记账），网关层绝不重发；交由 policy 转只读核实/终止。
            failure = FailureKind.UNKNOWN_EXECUTION
        return DispatchResult(intent.action_id, receipt, failure=failure,
                              verdict=verdict,
                              notes=() if is_business else ("生命周期动作，未记账",))


__all__ = ["ActionGateway", "DispatchResult"]
