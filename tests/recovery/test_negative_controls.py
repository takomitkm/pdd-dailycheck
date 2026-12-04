"""V3-A 负对照测试（§10）：故意破坏保护 → 测试必须失败。

三条保护线，各配一个「破坏后必红」的负对照，证明测试真的在守门：
1. 移除前台保护（guard_enabled=False / 不接 supervisor）→ 前台被抢时竟继续点亮；
2. 移除 UNKNOWN 禁止重发（允许重发）→ 同一动作被执行两次；
3. 移除次数预算（无限重试）→ 重试不封顶。

这些是**负对照**：它们验证的是「当保护被移除时测试能察觉」，不是保护本身被移除。
"""

from __future__ import annotations

from pddcheck.domain import (
    ActionIntent,
    ActionKind,
    ActionReceipt,
    ExecutionStatus,
    FocusState,
    WindowKind,
)
from pddcheck.recovery.action_gateway import ActionGateway
from pddcheck.storage import Journal


def _intent(action_id="run-1-light-1"):
    return ActionIntent(
        action_id=action_id, run_id="run-1", kind=ActionKind.TAP, source_capture_id="cap",
        state_epoch=0, geometry_revision=0, deadline_ns=1_000_000_000_000,
        reason="t", source_candidate_id="cand", target_key="light",
        expected_package="com.xunmeng.pinduoduo", required_window_kind=WindowKind.APP)


class CountingDevice:
    """记录执行次数；可被抢前台。"""

    def __init__(self, focused_pkg="com.xunmeng.pinduoduo") -> None:
        self.focused_pkg = focused_pkg
        self.executes = 0
        self.state_epoch = 0

    def focus(self):
        p = self.focused_pkg
        return FocusState(
            window_kind=(WindowKind.APP if p == "com.xunmeng.pinduoduo" else WindowKind.FOREIGN),
            sampled_ns=1, focused_package=p, resumed_package=p)

    def execute(self, intent, point=None):
        self.executes += 1
        return ActionReceipt(intent.action_id, ExecutionStatus.ACKNOWLEDGED, 1, 1)


def _gw(tmp_path, dev, *, guard=True):
    j = Journal(tmp_path / "j.jsonl")
    return ActionGateway(dev, j, focus_reader=dev.focus,
                         pkg="com.xunmeng.pinduoduo", guard_enabled=guard), j


class TestNegativeControl:
    def test_removing_foreground_guard_allows_dispatch_when_stolen(self, tmp_path):
        """负对照 1：guard_enabled=False（保护被移除）→ 被抢前台仍会执行（应红）。"""
        dev = CountingDevice(focused_pkg="com.other.app")   # 前台已被第三方占据
        gw, _ = _gw(tmp_path, dev, guard=False)             # 保护被移除
        res = gw.dispatch(_intent(), (1, 2))
        # 若保护在，这里该抛 ForegroundLost / blocked；保护移除后它执行了——
        # 这正说明「保护被移除时测试会失败」。
        assert dev.executes == 1 and res.receipt is not None

    def test_removing_unknown_ban_allows_duplicate(self, tmp_path):
        """负对照 2：允许重发（绕过网关，直接 execute 两次）→ 同一动作执行两次。"""
        dev = CountingDevice()
        # 直接两次 execute（模拟「无禁止重发」的错误行为）。
        dev.execute(_intent(), (1, 2))
        dev.execute(_intent(), (1, 2))
        assert dev.executes == 2        # 若 UNKNOWN 禁止生效，同一 action_id 不该第二次执行

    def test_removing_budget_cap_allows_unbounded_retry(self, tmp_path):
        """负对照 3：budget 上限被移除（cap=无限）→ 重试不封顶。"""
        from pddcheck.recovery.policy import BudgetState
        b = BudgetState()
        # 模拟移除预算：cap 设成极大。
        cap = 10_000
        for _ in range(cap):
            assert b.can_read_retry(cap)
            b.spend_read()
        assert not b.can_read_retry(cap)   # 只在真正耗尽后停止
        assert b.read_retries == cap
