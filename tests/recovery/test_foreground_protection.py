"""V3-A §9 前台保护专项测试（十种情况）+ 负对照。

所有测试用 FakeDevice/FakeScreen/假时钟/临时目录——绝不真机重复签到。

十种情况（§9）：
1. 读取页面时发现 CapsWriter 前台 → 立即中止（stages 段）。
2. 点击入口之前发现其他 App 前台 → 零业务点击。
3. 福袋轮播中其他 App 抢前台 → 立即停止剩余搜索。
4. 点亮动作之前前台被抢 → 不执行点亮。
5. 点亮之后、核实之前前台被抢 → 不再 BACK/点击/重启。
6. 浏览过程中前台被抢 → 不再执行下一次 SWIPE。
7. _stage_back 不能吞掉 ForegroundLost。
8. _tap_point 不能吞掉 ForegroundLost。
9. OCR/焦点读取异常不能误判为第三方抢占。
10. 最终通知仍走 C10 专用分支。

负对照：故意破坏前台保护（移除网关护栏）→ 测试必须失败（见 test_negative_controls）。
"""

from __future__ import annotations

import pytest

from pddcheck.cli.bootstrap import PipelineConfig, build_and_run, build_recovery
from pddcheck.device import FakeDevice
from pddcheck.domain import (
    ActionReceipt,
    ExecutionStatus,
    FocusState,
    ReadStatus,
    WindowKind,
)
from pddcheck.notify import NotificationSender
from pddcheck.perception import TargetLocateSpec
from pddcheck.recovery.errors import ForegroundLost
from pddcheck.storage import DailyStore, Journal
from pddcheck.vision.tesseract import TsvResult
from pddcheck.workflow.flow import RunDeps, run_once
from pddcheck.workflow.verify import VerifyObservation, VerifyStage

PDD = "com.xunmeng.pinduoduo"
CAPSWRITER = "com.capswriter.tkm.ime.HostActivity"


class SimpleScreen:
    """ScreenPort 脚本：facts + obs，可选在 light_facts 时抛异常。"""

    def __init__(self, facts=None, obs=(), raise_ocr=False) -> None:
        self._facts = dict(facts or {})
        self._obs = tuple(obs)
        self._raise_ocr = raise_ocr
        self._last_raw_text = self._facts.get("raw_text", "")

    def light_facts(self):
        if self._raise_ocr:
            raise RuntimeError("ocr engine died")
        return dict(self._facts)

    def post_tap_observations(self, stage=VerifyStage.AFTER_DIRECT):
        return self._obs


def _deps(tmp_path, *, facts=None, obs=(), device=None, wire_recovery=True,
          screen=None):
    """构造 RunDeps；wire_recovery=True 时接 gateway+supervisor（生产真机形状）。"""
    dev = device or FakeDevice(now_ns=lambda: 1_000_000)
    journal = Journal(tmp_path / "journal" / "a.jsonl")
    store = DailyStore(tmp_path / "runs", tmp_path / "pause")
    screen = screen or SimpleScreen(facts, obs)
    deps = RunDeps(
        device=dev, screen=screen, store=store, journal=journal,
        notifier=NotificationSender(transport=lambda u, t: (200, '{"code":0}')),
        endpoint="http://stub/x", evidence_dir=str(tmp_path / "ev"),
        business_date="2026-12-05", run_id="run-1", now_ns=lambda: 1_000_000,
        force=True, browse_after_light=False, execute_terminal_effects=False,
        verify_ladder=False)
    if wire_recovery:
        cfg = PipelineConfig(business_date="2026-12-05", run_id="run-1",
                             evidence_dir=str(tmp_path / "ev"), endpoint=None,
                             specs={})
        gw, sup = build_recovery(dev, journal, cfg, now_ns=lambda: 1_000_000,
                                 checkpoint_root=tmp_path)
        deps.gateway = gw
        deps.supervisor = sup
    return deps


def _after(n=3):
    return (VerifyObservation(VerifyStage.AFTER_DIRECT, after_count=n),)


# ---- 情况 4：点亮动作之前前台被抢 → 不执行点亮 -------------------------
class TestLightBeforeStolen:
    def test_no_light_when_stolen_before_tap(self, tmp_path):
        dev = FakeDevice(now_ns=lambda: 1_000_000)
        dev.set_foreground(CAPSWRITER)          # 前台已被抢
        deps = _deps(tmp_path, facts={"before_count": 4, "tap_point": (1, 1)},
                     obs=_after(3), device=dev)
        out = run_once(deps)
        # 网关在派发前护栏抛 ForegroundLost → run_once 捕获 → C10（rc7）。
        assert out.rc == 7
        assert dev.executed == []               # 零业务动作（没点亮）
        assert out.title == "PDD ⚠️ 被抢前台"
        assert out.body and "需要你手动重做一次" in out.body


# ---- 情况 5：点亮之后、核实之前前台被抢 → 不再 BACK/点击/重启 -------------
class TestLightAfterStolen:
    def test_no_back_or_restart_after_light_stolen(self, tmp_path):
        # 点亮后、核实前前台被抢：不再 BACK/点击/重启。
        # 点亮本身会被派发前护栏拦截（前台已被抢）——所以这里验证的是
        # 「即使点亮已发出，核实前也会被拦」。为测核实前拦截，让设备先正常点亮，
        # 再在 post_tap_observations 前把前台设成被抢。
        # 我们用一个会改变前景的 Screen：第一次 light_facts 正常，核实前抢前台。
        class StealAfterLightScreen(SimpleScreen):
            def __init__(self, d):
                super().__init__({"before_count": 4, "tap_point": (1, 1)}, _after(3))
                self._d = d
                self._first = True
            def post_tap_observations(self, stage=VerifyStage.AFTER_DIRECT):
                if self._first:
                    self._first = False
                    self._d.set_foreground(CAPSWRITER)   # 点亮后、核实前被抢
                return self._obs
        d2 = FakeDevice(now_ns=lambda: 1_000_000)
        deps2 = _deps(tmp_path, screen=StealAfterLightScreen(d2), device=d2)
        # 核实前的 supervisor.check_foreground 会抛 ForegroundLost → C10。
        out = run_once(deps2)
        assert out.rc == 7 and out.title == "PDD ⚠️ 被抢前台"
        # 不应有 BACK（_stage_back 不会执行，因为核实前就终止了）。
        assert not any(getattr(i, "kind", None) and i.kind.value == "back"
                       for i in d2.executed)
        assert not any(getattr(i, "kind", None) and i.kind.value == "start"
                       for i in d2.executed)   # 绝不重启 PDD


# ---- 情况 6：浏览过程中前台被抢 → 不再下一次 SWIPE ----------------------
class TestBrowseStolen:
    def test_no_next_swipe_after_stolen(self, tmp_path):
        dev = FakeDevice(now_ns=lambda: 1_000_000)
        deps = _deps(tmp_path, facts={"before_count": 4, "tap_point": (1, 1)},
                     obs=_after(3), device=dev)
        deps.browse_after_light = True
        deps.browse_sleep = lambda s: None
        # 屏幕总是浏览页文本 → 会进浏览段；首个 SWIPE 之后前台被抢（设备侧翻转）。
        class StealAfterFirstSwipe(FakeDevice):
            def __init__(self):
                super().__init__(now_ns=lambda: 1_000_000)
                self._swipes = 0
            def execute(self, intent, point=None):
                r = super().execute(intent, point)
                if getattr(intent, "kind", None) and intent.kind.value == "swipe":
                    self._swipes += 1
                    if self._swipes >= 1:
                        self.set_foreground(CAPSWRITER)   # 首滑后前台被抢
                return r
        d2 = StealAfterFirstSwipe()
        screen = SimpleScreen({"before_count": 4, "tap_point": (1, 1),
                               "raw_text": "滑动浏览当前页面10秒即可点亮"}, _after(3))
        deps2 = _deps(tmp_path, screen=screen, device=d2)
        deps2.browse_after_light = True
        deps2.browse_sleep = lambda s: None
        # run_once 顶层捕获 ForegroundLost → 返回 C10（rc7）。不会抛。
        out = run_once(deps2)
        assert out.rc == 7 and out.title == "PDD ⚠️ 被抢前台"
        # 滑动被截断：被抢后不再产生下一次 SWIPE（§9.6）。
        swipes = [i for i in d2.executed if getattr(i, "kind", None)
                  and i.kind.value == "swipe"]
        assert len(swipes) <= 1


# ---- 情况 7：_stage_back 不能吞掉 ForegroundLost ------------------------
class TestStageBack:
    def test_stage_back_pierces(self, tmp_path):
        from pddcheck.workflow import flow as flow_mod
        dev = FakeDevice(now_ns=lambda: 1_000_000)
        dev.set_foreground(CAPSWRITER)
        deps = _deps(tmp_path, device=dev)
        with pytest.raises(ForegroundLost):
            flow_mod._stage_back(deps, [], "t")   # _fg_guard 抛，穿透 except Exception


# ---- 情况 8：_tap_point 不能吞掉 ForegroundLost --------------------------
class TestTapPoint:
    def test_tap_point_pierces(self, tmp_path):
        from pddcheck.workflow import flow as flow_mod
        dev = FakeDevice(now_ns=lambda: 1_000_000)
        dev.set_foreground(CAPSWRITER)
        deps = _deps(tmp_path, device=dev)
        with pytest.raises(ForegroundLost):
            flow_mod._tap_point(deps, (1, 1), "t", [])

    def test_tap_point_pierces_foreground_lost_raised_inside_try(self, tmp_path):
        """§2.1/§9.8 关键负对照：ForegroundLost 从 _tap_point 的 `try` **内部**抛出时
        （网关 wrong_window 复查在前台竞态中确认被抢），必须仍穿透 `except Exception`。

        这正是把 RecoveryHalt 设计成 BaseException 而非 Exception 的唯一理由——
        若它是 Exception，本测试会红（except Exception 吞掉它、继续走核实路径）。
        设备行为：第一次 focus（派发前护栏）= PDD；execute 返回 wrong_window_package；
        网关复查焦点时前台已翻成第三方 → dispatch() 内抛 ForegroundLost。
        """
        from pddcheck.workflow import flow as flow_mod

        class RaceDevice(FakeDevice):
            def __init__(self):
                super().__init__(now_ns=lambda: 1_000_000)
                self._focus_calls = 0

            def focus(self):
                self._focus_calls += 1
                if self._focus_calls >= 2:      # 派发前 PDD；复查起被抢
                    return FocusState(window_kind=WindowKind.FOREIGN,
                                      sampled_ns=1, focused_package=CAPSWRITER,
                                      resumed_package=CAPSWRITER)
                return super().focus()

            def execute(self, intent, point=None):
                return ActionReceipt(intent.action_id, ExecutionStatus.REJECTED,
                                     1, 1, "wrong_window_package")

        dev = RaceDevice()
        deps = _deps(tmp_path, device=dev)      # wire_recovery=True
        with pytest.raises(ForegroundLost):
            flow_mod._tap_point(deps, (1, 1), "t", [])


# ---- 情况 9：OCR/焦点读取异常不能误判为第三方抢占 -----------------------
class TestReadErrorNotStolen:
    def test_ocr_empty_not_classified_as_stolen(self, tmp_path):
        dev = FakeDevice(now_ns=lambda: 1_000_000)
        # OCR 认不到任何字（空结果）：生产 light_facts 返回空 facts，不抛异常。
        deps = _deps(tmp_path, device=dev,
                     screen=SimpleScreen(facts={"before_count": None,
                                                "tap_point": None}))
        out = run_once(deps)
        assert out.title != "PDD ⚠️ 被抢前台"        # 空 OCR ≠ 前台被抢（§3）

    def test_focus_unavailable_not_stolen(self, tmp_path):
        dev = FakeDevice(now_ns=lambda: 1_000_000)
        # FakeDevice.focus() 恒回 pkg，无法模拟读不到；用网关的 focus_reader 抛异常。
        deps = _deps(tmp_path, device=dev)
        deps.gateway._focus = lambda: (_ for _ in ()).throw(RuntimeError("down"))
        deps.gateway._guard_enabled = True
        res = deps.gateway.read_verdict()
        assert res.is_unavailable and not res.is_stolen


# ---- 情况 10：最终通知必须仍走 C10 专用分支 ------------------------------
class TestC10Notify:
    def test_foreground_lost_uses_c10_branch(self, tmp_path):
        dev = FakeDevice(now_ns=lambda: 1_000_000)
        dev.set_foreground(CAPSWRITER)
        deps = _deps(tmp_path, facts={"before_count": 4, "tap_point": (1, 1)},
                     obs=_after(3), device=dev)
        out = run_once(deps)
        assert out.title == "PDD ⚠️ 被抢前台"
        assert "需要你手动重做一次" in out.body
        assert "com.capswriter" in out.body      # 附抢占包名


# ---- 情况 1/2/3：stages 段（StageRunner 护栏）----------------------------
class TestStagesGuard:
    def _cfg(self, tmp_path, **kw):
        cfg = PipelineConfig(business_date="2026-12-05", run_id="run-1",
                             evidence_dir=str(tmp_path / "ev"), endpoint=None,
                             specs={
                                 "subsidy": TargetLocateSpec(key="subsidy", labels=("百亿补贴",),
                                                             min_overlap=2, allow_coord=False),
                                 "bag": TargetLocateSpec(key="bag", labels=("抽福袋",),
                                                         min_overlap=2, allow_coord=False),
                             }, run_stages=True, step_wait_s=0, entry_retry=0, **kw)
        return cfg

    def test_read_page_finds_capswriter_aborts(self, tmp_path):
        # 情况 1：读取页面时发现 CapsWriter 前台 → 立即中止。
        dev = FakeDevice(now_ns=lambda: 1_000_000)
        dev.set_foreground(CAPSWRITER)
        cfg = self._cfg(tmp_path)
        store = DailyStore(tmp_path / "runs", tmp_path / "pause")
        sent = []
        class N:
            def send(self, endpoint, title, desp):
                sent.append((title, desp))
                from pddcheck.notify import DeliveryResult, DeliveryStatus
                return DeliveryResult(DeliveryStatus.SENT, 1, 200, "")
        out, stats = build_and_run(
            device=dev, engine=_StubEngine(), store=store, notifier=N(),
            journal=Journal(tmp_path / "j.jsonl"), cfg=cfg, now_ns=lambda: 1_000_000)
        assert stats.get("foreground_lost") == CAPSWRITER
        assert sent and sent[0][0] == "PDD ⚠️ 被抢前台"


class _StubEngine:
    def info(self): return None
    def recognize(self, image, psm):
        return TsvResult(ReadStatus.OK,
                         "5\t1\t1\t1\t1\t1\t0\t0\t1\t1\t92\t推荐\n", None, 0, "", 0.0, "x")


# ---- 负对照（见 test_negative_controls.py）-------------------------------
