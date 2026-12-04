"""V3-A 动作网关测试（§5、§10 Journal 测试）：先记账后开枪、写失败零动作、UNKNOWN 保留。

核心断言：
- Intent 必须先于设备动作写入（§5 顺序修正）；
- Intent 写失败时设备零动作（StorageHalt，fail-closed）；
- UNKNOWN_EXECUTION 不得清除（journal 保留未决 intent）；
- 前台被抢（STOLEN）→ ForegroundLost 穿透、零动作；
- 焦点读不到（FOCUS_UNAVAILABLE）→ 不派发、blocked，不误判被抢。
"""

from __future__ import annotations

import pytest

from pddcheck.domain import (
    ActionIntent,
    ActionKind,
    ActionReceipt,
    ExecutionStatus,
    FocusState,
    WindowKind,
)
from pddcheck.recovery.action_gateway import ActionGateway
from pddcheck.recovery.errors import ForegroundLost, StorageHalt
from pddcheck.storage import Journal


def _intent(kind=ActionKind.TAP, action_id="run-1-light-1"):
    return ActionIntent(
        action_id=action_id, run_id="run-1", kind=kind, source_capture_id="cap",
        state_epoch=0, geometry_revision=0, deadline_ns=1_000_000_000_000,
        reason="t", source_candidate_id="cand", target_key="light",
        expected_package="com.xunmeng.pinduoduo", required_window_kind=WindowKind.APP)


class RecordingDevice:
    """记录派发，模拟回执。"""

    def __init__(self, receipt=None, focused_pkg="com.xunmeng.pinduoduo",
                 focus_raises=False) -> None:
        self.receipt = receipt or ActionReceipt("r", ExecutionStatus.ACKNOWLEDGED, 1, 1)
        self.executed = []
        self.focused_pkg = focused_pkg
        self.focus_raises = focus_raises
        self.state_epoch = 0

    def execute(self, intent, point=None):
        self.executed.append((intent, point))
        return self.receipt

    def focus(self):
        if self.focus_raises:
            raise RuntimeError("focus down")
        return FocusState(
            window_kind=(WindowKind.APP if self.focused_pkg == "com.xunmeng.pinduoduo"
                         else WindowKind.FOREIGN),
            sampled_ns=1, focused_package=self.focused_pkg,
            resumed_package=self.focused_pkg)


def _gw(tmp_path, dev, *, persist=True, guard=True):
    j = Journal(tmp_path / "j.jsonl")
    gw = ActionGateway(dev, j, focus_reader=dev.focus,
                       pkg="com.xunmeng.pinduoduo", persist_business=persist,
                       guard_enabled=guard)
    return gw, j


class FailingJournal:
    """record_* 抛 OSError（模拟落盘失败）；record 调用计数。"""

    def __init__(self) -> None:
        self.calls = 0

    def record_intent(self, action_id, kind, detail):
        self.calls += 1
        raise OSError("disk full")

    def record_receipt(self, action_id, status, error_code):
        self.calls += 1
        raise OSError("disk full")

    def unresolved_intents(self):
        return ()


class TestJournalOrder:
    def test_intent_before_execute(self, tmp_path):
        dev = RecordingDevice()
        gw, j = _gw(tmp_path, dev)
        gw.dispatch(_intent(), (1, 2))
        # §5：intent 必须先于 device 执行落盘。
        entries = j.entries()
        assert entries[0].kind == "intent" and entries[0].payload["action_id"] == "run-1-light-1"
        assert entries[1].kind == "receipt"
        assert len(dev.executed) == 1

    def test_intent_write_failure_zero_device_actions(self, tmp_path):
        dev = RecordingDevice()
        fj = FailingJournal()
        gw = ActionGateway(dev, fj, focus_reader=dev.focus,
                           pkg="com.xunmeng.pinduoduo")
        with pytest.raises(StorageHalt):
            gw.dispatch(_intent(), (1, 2))
        assert dev.executed == []                        # 零设备动作（fail-closed）
        assert fj.calls == 1                             # 只尝试记 intent，没到 receipt

    def test_receipt_write_failure_after_execute_halts(self, tmp_path):
        class ReceiptFailJournal(FailingJournal):
            def record_intent(self, action_id, kind, detail):
                self.calls += 1                          # intent 成功

        dev = RecordingDevice()
        j = ReceiptFailJournal()
        gw = ActionGateway(dev, j, focus_reader=dev.focus,
                           pkg="com.xunmeng.pinduoduo")
        with pytest.raises(StorageHalt):
            gw.dispatch(_intent(), (1, 2))
        assert len(dev.executed) == 1                    # 动作已发（intent 成功）
        assert j.calls == 2                              # intent+receipt 都尝试过；receipt 落盘失败穿透


class TestUnknownExecution:
    def test_unknown_keeps_unresolved_intent(self, tmp_path):
        dev = RecordingDevice(receipt=ActionReceipt(
            "r", ExecutionStatus.UNKNOWN_EXECUTION, 1, 1, "transport_uncertain"))
        gw, j = _gw(tmp_path, dev)
        gw.dispatch(_intent(), (1, 2))
        unresolved = j.unresolved_intents()
        assert len(unresolved) == 1
        assert unresolved[0].payload["action_id"] == "run-1-light-1"
        # 绝不重发：网关不自动补一枪。
        assert len(dev.executed) == 1

    def test_unknown_never_cleared_by_new_run(self, tmp_path):
        dev = RecordingDevice(receipt=ActionReceipt(
            "r", ExecutionStatus.UNKNOWN_EXECUTION, 1, 1, "lost_response"))
        gw, j = _gw(tmp_path, dev)
        gw.dispatch(_intent(), (1, 2))
        # 新 run 打开同一 journal，未决仍保留（跨 run 索引，§2.2）。
        j2 = Journal(tmp_path / "j.jsonl")
        assert len(j2.unresolved_intents()) == 1


class TestForegroundGuard:
    def test_stolen_before_dispatch_raises_zero_actions(self, tmp_path):
        dev = RecordingDevice(focused_pkg="com.capswriter.tkm.ime")
        gw, j = _gw(tmp_path, dev)
        with pytest.raises(ForegroundLost) as ei:
            gw.dispatch(_intent(), (1, 2))
        assert ei.value.intruder_package == "com.capswriter.tkm.ime"
        assert dev.executed == []                        # 零业务动作
        assert j.unresolved_intents() == ()              # 未派发不记账

    def test_focus_unavailable_blocks_without_dispatch(self, tmp_path):
        dev = RecordingDevice(focus_raises=True)
        gw, j = _gw(tmp_path, dev)
        res = gw.dispatch(_intent(), (1, 2))
        assert res.blocked and res.receipt is None
        assert dev.executed == []                        # 未派发
        assert not res.verdict.is_stolen                 # 读不到 ≠ 被抢（§2.1）

    def test_wrong_window_recheck_distinguishes_stolen(self, tmp_path):
        # execute 报 wrong_window_package，但焦点复查确认第三方 → ForegroundLost。
        dev = RecordingDevice(
            receipt=ActionReceipt("r", ExecutionStatus.REJECTED, 1, 1,
                                  "wrong_window_package"),
            focused_pkg="com.other.app")
        gw, j = _gw(tmp_path, dev)
        with pytest.raises(ForegroundLost):
            gw.dispatch(_intent(), (1, 2))

    def test_wrong_window_recheck_pdd_is_pure_reject(self, tmp_path):
        dev = RecordingDevice(
            receipt=ActionReceipt("r", ExecutionStatus.REJECTED, 1, 1,
                                  "wrong_window_package"),
            focused_pkg="com.xunmeng.pinduoduo")
        gw, j = _gw(tmp_path, dev)
        res = gw.dispatch(_intent(), (1, 2))
        assert res.receipt is not None
        assert not res.blocked
        assert res.failure.value == "action_rejected"


class TestGuardDisabled:
    def test_no_focus_capability_skips_guard(self, tmp_path):
        # 无 focus() 的设备（旧 FakeAdb）→ guard_enabled=False → 放行，逐字旧路径。
        dev = RecordingDevice()
        gw, j = _gw(tmp_path, dev, guard=False)
        res = gw.dispatch(_intent(), (1, 2))
        assert res.receipt is not None and len(dev.executed) == 1
