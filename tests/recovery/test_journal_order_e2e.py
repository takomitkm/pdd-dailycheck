"""V3-A §10 Journal 顺序端到端测试：Intent 先于设备动作写入（派发前持久化）。

在 run_once 层验证（用 FakeDevice + 真 Journal）：
- 点亮动作执行时，journal 里已存在该 intent（先记账后开枪）；
- 动作后进程异常 → 未决意图可被识别（unresolved）；
- 无 gateway 的旧路径也已修正为先记账（§5 修复）。
"""

from __future__ import annotations

from pddcheck.cli.bootstrap import PipelineConfig, build_recovery
from pddcheck.device import FakeDevice
from pddcheck.notify import NotificationSender
from pddcheck.storage import DailyStore, Journal
from pddcheck.workflow.flow import RunDeps, run_once
from pddcheck.workflow.verify import VerifyObservation, VerifyStage


class OrderProbeDevice(FakeDevice):
    """execute 时快照 journal 的未决状态，证明 intent 已先落盘。"""

    def __init__(self, journal, **kw) -> None:
        super().__init__(**kw)
        self._journal = journal
        self.intent_persisted_at_execute = False
        self.executed_ids = []

    def execute(self, intent, point=None):
        self.intent_persisted_at_execute = (
            len(self._journal.unresolved_intents()) > 0
            and any(e.payload.get("action_id") == intent.action_id
                    for e in self._journal.unresolved_intents()))
        self.executed_ids.append(intent.action_id)
        return super().execute(intent, point)


def _after(n=3):
    return (VerifyObservation(VerifyStage.AFTER_DIRECT, after_count=n),)


def _make(tmp_path, *, wire_gateway=True, device=None):
    journal = Journal(tmp_path / "journal" / "a.jsonl")
    dev = device or OrderProbeDevice(journal, now_ns=lambda: 1_000_000)
    store = DailyStore(tmp_path / "runs", tmp_path / "pause")
    deps = RunDeps(
        device=dev, screen=_Screen({"before_count": 4, "tap_point": (1, 1)}, _after(3)),
        store=store, journal=journal,
        notifier=NotificationSender(transport=lambda u, t: (200, '{"code":0}')),
        endpoint=None, evidence_dir=str(tmp_path / "ev"), business_date="2026-12-05",
        run_id="run-1", now_ns=lambda: 1_000_000, force=True)
    if wire_gateway:
        cfg = PipelineConfig(business_date="2026-12-05", run_id="run-1",
                             evidence_dir=str(tmp_path / "ev"), endpoint=None, specs={})
        gw, sup = build_recovery(dev, journal, cfg, now_ns=lambda: 1_000_000,
                                 checkpoint_root=tmp_path)
        deps.gateway = gw
        deps.supervisor = sup
    return deps, dev, journal


class _Screen:
    def __init__(self, facts, obs) -> None:
        self._f = facts
        self._o = obs
        self._last_raw_text = facts.get("raw_text", "")
    def light_facts(self):
        return dict(self._f)
    def post_tap_observations(self, stage=VerifyStage.AFTER_DIRECT):
        return self._o


class TestJournalOrderE2E:
    def test_intent_persisted_before_execute_with_gateway(self, tmp_path):
        deps, dev, journal = _make(tmp_path, wire_gateway=True)
        run_once(deps)
        assert dev.intent_persisted_at_execute        # §5：先记账后开枪

    def test_intent_persisted_before_execute_legacy(self, tmp_path):
        # 无 gateway（47 案基线形状）：旧路径也应先记账（§5 修复）。
        deps, dev, journal = _make(tmp_path, wire_gateway=False)
        run_once(deps)
        assert dev.intent_persisted_at_execute

    def test_unresolved_visible_after_crash(self, tmp_path):
        # 动作后进程异常：intent 已落盘、receipt 未落 → unresolved 可见。
        deps, dev, journal = _make(tmp_path, wire_gateway=True)
        # 在 execute 返回后、receipt 写入前模拟崩溃：intent 已记账、receipt 没落。
        class CrashAfterExecute(FakeDevice):
            def execute(self, intent, point=None):
                super().execute(intent, point)
                raise RuntimeError("simulated crash right after dispatch")
        dev2 = CrashAfterExecute(now_ns=lambda: 1_000_000)
        deps2, _dev2, journal2 = _make(tmp_path, wire_gateway=True, device=dev2)
        try:
            run_once(deps2)
        except Exception:
            pass
        # 未决意图（intent 无确认回执）可被识别。
        unresolved = journal2.unresolved_intents()
        assert len(unresolved) >= 1
        assert unresolved[0].payload["action_id"].startswith("run-1-light")

    def test_unknown_execution_preserves_unresolved(self, tmp_path):
        # UNKNOWN 回执不算确认：未决保留（§2.2 跨崩溃保护）。
        dev = FakeDevice(now_ns=lambda: 1_000_000)
        dev.inject_failure("lost_response")
        deps, dev, journal = _make(tmp_path, wire_gateway=True, device=dev)
        run_once(deps)
        assert len(journal.unresolved_intents()) >= 1


class TestCrossRunUnresolvedGate:
    """契约 §10 / §2.2 门禁（同活动周期 = 同 run_id = 同 business_date 签到周期）：

    - 同一天崩溃留下未决 LIGHT/TAKE → 当天再跑（含 --force，共用 run_id，换 ActionId）
      在派发新枪前必须读到并拒绝——绝不重复发送同类业务动作；
    - 跨日的旧未决 → 保留不清除（§2.2 安全约束），但属另一活动周期，不阻断今天的新枪
      （否则永久 brick 每日签到；§5「跨日期不能误恢复昨天的业务」）。
    """

    def _deps(self, tmp_path, journal, run_id, date, dev):
        from pddcheck.cli.bootstrap import PipelineConfig, build_recovery
        cfg = PipelineConfig(business_date=date, run_id=run_id,
                             evidence_dir=str(tmp_path / "ev"), endpoint=None, specs={})
        gw, sup = build_recovery(dev, journal, cfg, now_ns=lambda: 1_000_000,
                                 checkpoint_root=tmp_path)
        store = DailyStore(tmp_path / "runs", tmp_path / "pause")
        deps = RunDeps(
            device=dev, screen=_Screen({"before_count": 4, "tap_point": (1, 1)}, _after(3)),
            store=store, journal=journal,
            notifier=NotificationSender(transport=lambda u, t: (200, '{"code":0}')),
            endpoint=None, evidence_dir=str(tmp_path / "ev"), business_date=date,
            run_id=run_id, now_ns=lambda: 1_000_000, force=True,
            gateway=gw, supervisor=sup)
        return deps

    def test_same_cycle_force_retry_blocked(self, tmp_path):
        # 当天早些时候崩溃留下未决 LIGHT（同 run_id），现在 --force 再跑：拒绝新枪。
        run = "run-2026-12-06"
        journal = Journal(tmp_path / "journal" / "a.jsonl")
        journal.record_intent(f"{run}-light-500", "tap", {"target": "light"})
        assert len(journal.unresolved_intents()) == 1
        dev = FakeDevice(now_ns=lambda: 1_000_000)
        deps = self._deps(tmp_path, journal, run, "2026-12-06", dev)
        out = run_once(deps)
        assert len(dev.executed) == 0                # 不点新枪
        assert out.rc == 6 and not out.marker_written

    def test_different_action_id_same_cycle_still_blocked(self, tmp_path):
        # §2.2：换一个新 ActionId 也不能绕过（同一天周期内）。
        run = "run-2026-12-06"
        journal = Journal(tmp_path / "journal" / "a.jsonl")
        journal.record_intent(f"{run}-light-999", "tap", {"target": "light"})
        dev = FakeDevice(now_ns=lambda: 1_000_000)
        deps = self._deps(tmp_path, journal, run, "2026-12-06", dev)
        out = run_once(deps)
        assert len(dev.executed) == 0 and out.rc == 6

    def test_cross_day_preserved_but_not_blocking(self, tmp_path):
        # 昨天的未决保留、不清除；但今天是新活动周期，照常跑新枪。
        journal = Journal(tmp_path / "journal" / "a.jsonl")
        journal.record_intent("run-2026-12-05-light-1", "tap", {"target": "light"})
        dev = FakeDevice(now_ns=lambda: 1_000_000)
        deps = self._deps(tmp_path, journal, "run-2026-12-06", "2026-12-06", dev)
        run_once(deps)
        assert len(dev.executed) >= 1                # 今天的新枪照打（另一活动周期）
        # 昨天的未决仍在（绝不因新 run 被清除）。
        assert any(e.payload.get("action_id") == "run-2026-12-05-light-1"
                   for e in journal.unresolved_intents())

    def test_no_prior_unresolved_allows_normal_run(self, tmp_path):
        # 干净态 → 正常派发（门禁不误伤首轮）。
        journal = Journal(tmp_path / "journal" / "a.jsonl")
        dev = FakeDevice(now_ns=lambda: 1_000_000)
        deps = self._deps(tmp_path, journal, "run-clean", "2026-12-06", dev)
        run_once(deps)
        assert len(dev.executed) >= 1
        assert len(dev.executed) >= 1
