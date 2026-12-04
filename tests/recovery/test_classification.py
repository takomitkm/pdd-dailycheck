"""V3-A 故障分类测试（§10 分类测试）：必须区分崩溃/被抢/读不到，空 OCR 与引擎失败等。

核心断言（契约 §3）：
- PDD 崩溃 ≠ 第三方 App 抢占（FOREGROUND_STOLEN vs APP_CRASHED）。
- 焦点读不到 ≠ 前台抢占（FOCUS_UNAVAILABLE，绝不误判 STOLEN）。
- OCR 空结果 ≠ OCR 引擎失败（OCR_EMPTY vs OCR_FAILED）。
- ADB 断连 ≠ 业务失败（DEVICE_DISCONNECTED vs BUSINESS_FAILURE）。
"""

from __future__ import annotations

import pytest

from pddcheck.domain import (
    ActionReceipt,
    ExecutionStatus,
    FocusState,
    WindowKind,
)
from pddcheck.recovery.classification import (
    FailureKind,
    FocusVerdict,
    classify_crash,
    classify_exception,
    classify_receipt,
    classify_reject,
    verdict_from_focus,
)
from pddcheck.recovery.errors import (
    FocusUnavailable,
    ForegroundLost,
    RecoveryExhausted,
    StorageHalt,
    UnresolvedAction,
)


def _fs(pkg=None, resumed=None, kind=WindowKind.FOREIGN):
    return FocusState(window_kind=kind, sampled_ns=1,
                      focused_package=pkg, resumed_package=resumed)


class TestVerdictFromFocus:
    def test_confirmed_third_party_focused_is_stolen(self):
        v = verdict_from_focus(_fs(pkg="com.capswriter.tkm.ime"), "com.xunmeng.pinduoduo")
        assert v.is_stolen and v.package == "com.capswriter.tkm.ime"

    def test_focused_none_uses_resumed_for_stolen(self):
        v = verdict_from_focus(_fs(pkg=None, resumed="com.wechat"), "com.xunmeng.pinduoduo")
        assert v.is_stolen and v.package == "com.wechat"

    def test_focused_is_pdd_wins_over_foreign_resumed(self):
        # 关键：focused 已确认 PDD，绝不用 resumed==第三方覆盖（§2.1）。
        v = verdict_from_focus(_fs(pkg="com.xunmeng.pinduoduo",
                                   resumed="com.other"), "com.xunmeng.pinduoduo")
        assert v.is_pdd

    def test_third_party_focused_never_overridden_by_pdd_resumed(self):
        """§2.1 红线：focused=第三方 + resumed=PDD 必须判 STOLEN——
        绝不能以 resumed==PDD 覆盖已确认的第三方前台窗口。

        （变异 M5：把「focused 非 pkg」分支改成「resumed==pkg 也算 PDD」会让本测试红。）
        """
        v = verdict_from_focus(_fs(pkg="com.capswriter.tkm.ime", resumed="com.xunmeng.pinduoduo"),
                               "com.xunmeng.pinduoduo")
        assert v.is_stolen and v.package == "com.capswriter.tkm.ime"

    def test_both_missing_is_unavailable_not_stolen(self):
        v = verdict_from_focus(_fs(pkg=None, resumed=None, kind=WindowKind.UNKNOWN),
                               "com.xunmeng.pinduoduo")
        assert v.is_unavailable and not v.is_stolen

    def test_resumed_pdd_is_pdd(self):
        v = verdict_from_focus(_fs(pkg=None, resumed="com.xunmeng.pinduoduo",
                                   kind=WindowKind.UNKNOWN), "com.xunmeng.pinduoduo")
        assert v.is_pdd


class TestClassifyReject:
    def test_wrong_window_with_stolen_verdict_is_stolen(self):
        v = FocusVerdict("stolen", package="com.other")
        assert classify_reject("wrong_window_package", v) is FailureKind.FOREGROUND_STOLEN

    def test_wrong_window_with_pdd_verdict_is_pure_reject(self):
        v = FocusVerdict("pdd")
        assert classify_reject("wrong_window_kind", v) is FailureKind.ACTION_REJECTED

    def test_wrong_window_without_recheck_is_unavailable(self):
        # 没重新读焦点确证 → 保守判 FOCUS_UNAVAILABLE，不误判 STOLEN（§2.1）。
        assert classify_reject("wrong_window_package", None) is FailureKind.FOCUS_UNAVAILABLE

    def test_focus_unavailable_code(self):
        assert classify_reject("focus_unavailable", None) is FailureKind.FOCUS_UNAVAILABLE

    def test_epoch_stale_is_reject(self):
        assert classify_reject("epoch_stale", None) is FailureKind.ACTION_REJECTED

    def test_io_error_is_disconnect(self):
        assert classify_reject("io_error", None) is FailureKind.DEVICE_DISCONNECTED

    def test_unknown_transport_is_unknown_execution(self):
        assert classify_reject("transport_uncertain", None) is FailureKind.UNKNOWN_EXECUTION

    def test_unknown_adb_rc_is_unknown_execution(self):
        assert classify_reject("adb_rc", None) is FailureKind.UNKNOWN_EXECUTION


class TestClassifyReceipt:
    def test_acknowledged_is_none(self):
        r = ActionReceipt("a1", ExecutionStatus.ACKNOWLEDGED, 1, 1)
        assert classify_receipt(r) is FailureKind.NONE

    def test_unknown_execution_stays_unknown(self):
        r = ActionReceipt("a1", ExecutionStatus.UNKNOWN_EXECUTION, 1, 1, "lost_response")
        assert classify_receipt(r) is FailureKind.UNKNOWN_EXECUTION

    def test_rejected_with_stolen_verdict(self):
        r = ActionReceipt("a1", ExecutionStatus.REJECTED, 1, 1, "wrong_window_package")
        v = FocusVerdict("stolen", package="com.x")
        assert classify_receipt(r, verdict=v) is FailureKind.FOREGROUND_STOLEN


class TestClassifyCrash:
    def test_crash_needs_pid_gone_and_no_stolen(self):
        v = FocusVerdict("pdd")
        assert classify_crash(pid=None, verdict=v, had_pending=False) is FailureKind.APP_CRASHED

    def test_stolen_is_never_crashed(self):
        v = FocusVerdict("stolen", package="com.x")
        assert classify_crash(pid=None, verdict=v, had_pending=True) is FailureKind.NONE

    def test_pid_alive_is_not_crashed(self):
        v = FocusVerdict("pdd")
        assert classify_crash(pid=1234, verdict=v, had_pending=False) is FailureKind.NONE

    def test_unavailable_focus_is_not_crash(self):
        v = FocusVerdict("unavailable")
        assert classify_crash(pid=None, verdict=v, had_pending=False) is FailureKind.FOCUS_UNAVAILABLE


class TestClassifyException:
    def test_foreground_lost_maps(self):
        assert classify_exception(ForegroundLost("com.x")) is FailureKind.FOREGROUND_STOLEN

    def test_focus_unavailable_maps(self):
        assert classify_exception(FocusUnavailable()) is FailureKind.FOCUS_UNAVAILABLE

    def test_unresolved_maps_to_unknown(self):
        assert classify_exception(UnresolvedAction(("a",))) is FailureKind.UNKNOWN_EXECUTION

    def test_storage_halt_maps(self):
        assert classify_exception(StorageHalt()) is FailureKind.STORAGE_FAILURE

    def test_exhausted_maps(self):
        assert classify_exception(RecoveryExhausted()) is FailureKind.RECOVERY_EXHAUSTED

    def test_plain_exception_is_business(self):
        assert classify_exception(ValueError("x")) is FailureKind.BUSINESS_FAILURE

    def test_recovery_halt_is_not_caught_by_except_exception(self):
        # §2.1 核心：ForegroundLost 必须穿透 `except Exception`。
        caught = False
        try:
            try:
                raise ForegroundLost("com.x")
            except Exception:
                caught = True          # 若被吞，说明它错误地是 Exception 子类
        except ForegroundLost:
            pass                       # 期待它穿透到外层——外层能精确捕获
        assert not caught
        # 同时它能被自己的类型精确捕获（终止路径用）。
        with pytest.raises(ForegroundLost):
            raise ForegroundLost("com.x")
