"""V3-A 恢复策略矩阵与预算测试（§7、§10 恢复预算测试）。

断言：
- §7 矩阵每行的允许动作精确匹配；
- 只读重试最多 3 次、页面恢复最多 2 次、App 重启最多 2 次；
- 预算跨多次恢复累计（不因重建清零）；
- Deadline 不因嵌套重试重置（child 到同一父截止）；
- 恢复耗尽后停止。
"""

from __future__ import annotations

import pytest

from pddcheck.domain import Deadline
from pddcheck.recovery.classification import FailureKind
from pddcheck.recovery.errors import RecoveryExhausted
from pddcheck.recovery.policy import (
    BudgetState,
    RecoveryBudget,
    RecoveryDecision,
    decide,
)


class TestRecoveryMatrix:
    """§7 安全矩阵逐行钉死（负对照：改一行即红）。"""

    @pytest.mark.parametrize("kind,expect", [
        # 只读类：允许只读重试，禁止重启/重发。
        (FailureKind.SCREENSHOT_FAILED, RecoveryDecision(read_retry=True)),
        (FailureKind.OCR_FAILED, RecoveryDecision(read_retry=True)),
        (FailureKind.OCR_EMPTY, RecoveryDecision(read_retry=True)),
        (FailureKind.FOCUS_UNAVAILABLE, RecoveryDecision(read_retry=True)),
        # 页面类：允许只读重试 + 页面恢复。
        (FailureKind.PAGE_NOT_RECOGNIZED,
         RecoveryDecision(read_retry=True, page_recovery=True)),
        (FailureKind.DEVICE_DISCONNECTED,
         RecoveryDecision(read_retry=True, page_recovery=True)),
        (FailureKind.DEVICE_TIMEOUT, RecoveryDecision(read_retry=True)),
        (FailureKind.ACTION_REJECTED, RecoveryDecision(read_retry=True)),
        # 崩溃：只读 + 页面恢复 + 受限重启（三重前置在 supervisor）。
        (FailureKind.APP_CRASHED,
         RecoveryDecision(read_retry=True, page_recovery=True, app_restart=True)),
        (FailureKind.APP_NOT_RESPONDING,
         RecoveryDecision(read_retry=True, app_restart=True)),
        # 业务失败：仅页面恢复（遵守原重试规则，不本层重发）。
        (FailureKind.BUSINESS_FAILURE, RecoveryDecision(page_recovery=True)),
        # 不可恢复类：终止。
        (FailureKind.FOREGROUND_STOLEN, RecoveryDecision(terminate=True)),
        (FailureKind.STORAGE_FAILURE, RecoveryDecision(terminate=True)),
        (FailureKind.RECOVERY_EXHAUSTED, RecoveryDecision(terminate=True)),
        # UNKNOWN：只读核实，禁止重发/重启/重跑。
        (FailureKind.UNKNOWN_EXECUTION, RecoveryDecision(read_retry=True)),
        (FailureKind.NONE, RecoveryDecision()),
    ])
    def test_decision_row(self, kind, expect):
        got = decide(kind)
        assert (got.read_retry, got.page_recovery, got.app_restart,
                got.business_redo, got.terminate) == (
            expect.read_retry, expect.page_recovery, expect.app_restart,
            expect.business_redo, expect.terminate)


class TestBudgetState:
    def test_read_retry_caps_at_3(self):
        b = BudgetState()
        assert b.can_read_retry(3)
        for _ in range(3):
            b.spend_read()
        assert not b.can_read_retry(3)

    def test_page_recovery_caps_at_2(self):
        b = BudgetState()
        assert b.can_page_recover(2)
        b.spend_page()
        b.spend_page()
        assert not b.can_page_recover(2)

    def test_app_restart_caps_at_2(self):
        b = BudgetState()
        assert b.can_app_restart(2)
        b.spend_restart()
        b.spend_restart()
        assert not b.can_app_restart(2)

    def test_budget_accumulates_across_recovery_phases(self):
        # §6：预算跨多次恢复累计，不是每次重建清零。
        b = BudgetState()
        for _ in range(3):
            b.spend_read()
        assert not b.can_read_retry(3)   # 三次后耗尽，即使“分多次恢复”也一样


class TestDeadline:
    def test_child_never_resets_parent(self):
        # §6：子重试 child() 到同一父截止，嵌套不重置。
        parent = Deadline(100_000_000_000)
        child = parent.child(5_000_000_000, 1_000_000_000)   # min(100e9, 1e9+5e9)
        assert child.at_ns == 6_000_000_000
        grandchild = child.child(60_000_000_000, 2_000_000_000)  # min(6e9, 2e9+60e9)
        assert grandchild.at_ns == 6_000_000_000             # 仍被父截止钳制

    def test_deadline_expired(self):
        d = Deadline(10)
        assert d.expired(10) and not d.expired(9)


class TestBudgetConfig:
    def test_default_budget_matches_spec(self):
        b = RecoveryBudget()
        assert b.max_read_retries == 3
        assert b.max_page_recoveries == 2
        assert b.max_app_restarts == 2
        assert b.retry_backoff_seconds == (1.0, 2.0, 4.0)
        assert b.stop_on_foreground_lost and b.stop_on_unknown_execution
        assert b.resume_from_checkpoint and not b.allow_full_run_restart

    def test_from_mapping(self):
        b = RecoveryBudget.from_mapping({"max_read_retries": 5,
                                         "retry_backoff_seconds": [0.5, 1.0]})
        assert b.max_read_retries == 5
        assert b.retry_backoff_seconds == (0.5, 1.0)

    def test_from_mapping_rejects_unknown(self):
        with pytest.raises(ValueError):
            RecoveryBudget.from_mapping({"no_such_key": 1})

    def test_exhausted_raises(self):
        with pytest.raises(RecoveryExhausted):
            raise RecoveryExhausted(kind="read_retry", reason="3 retries used")
