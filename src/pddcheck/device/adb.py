"""adb 设备适配（T06）：显式 serial、严格 PNG 解码、焦点分类保留三态。

runner 可注入（测试用假进程）；生产路径是 subprocess.run。
绝不自动选「第一台在线设备」——serial 必须显式给出（T06.2）。
"""

from __future__ import annotations

import re
import struct
import subprocess
import time
from dataclasses import dataclass

from pddcheck.domain import (
    ActionIntent,
    ActionReceipt,
    Capture,
    ExecutionStatus,
    FocusState,
    InvalidDomain,
    WindowKind,
)

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_FOCUS = re.compile(r"mCurrentFocus=.*?\s([\w.]+)/([\w.$]+)\}")
_RESUMED = re.compile(r"mResumedActivity.*?\s([\w.]+)/([\w.$]+)\}")


class AdbError(RuntimeError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


class PngDecodeError(AdbError):
    pass


def png_size(data: bytes) -> tuple[int, int]:
    """严格 PNG 头解码：magic + 首个 IHDR 的宽高。坏图/截断 → PngDecodeError。"""
    if len(data) < 24 or not data.startswith(PNG_MAGIC):
        raise PngDecodeError("png_bad_magic", f"len={len(data)}")
    length, ctype = struct.unpack(">I4s", data[8:16])
    if ctype != b"IHDR" or length != 13:
        raise PngDecodeError("png_no_ihdr", str(ctype))
    width, height = struct.unpack(">II", data[16:24])
    if width <= 0 or height <= 0:
        raise PngDecodeError("png_bad_dimensions", f"{width}x{height}")
    return width, height


@dataclass(frozen=True, slots=True)
class Completed:
    rc: int
    out: bytes
    err: bytes


def _subprocess_runner(argv, timeout_s):
    # adb 不在 PATH / 进程超时都收敛成 Completed，绝不让 FileNotFoundError
    # 冒到上层（旧脚本在这里是 rc69「找不到 adb」；生产预检会先拦，单测关掉预检）
    try:
        p = subprocess.run(argv, capture_output=True, timeout=timeout_s, check=False)
    except FileNotFoundError as exc:
        return Completed(127, b"", str(exc).encode("utf-8", "replace"))
    except subprocess.TimeoutExpired:
        return Completed(124, b"", b"timeout")
    return Completed(p.returncode, p.stdout, p.stderr)


class AdbDevice:
    def __init__(self, serial: str, *, runner=None, timeout_s: float = 20.0,
                 pkg: str = "com.xunmeng.pinduoduo", now_ns=None,
                 home_activity: str | None = None,
                 launch_activity: str | None = None,
                 connect_retries: int = 1,
                 connect_retry_wait_s: float = 2.0) -> None:
        if not serial:
            raise AdbError("serial_required", "必须显式指定设备 serial，禁止自动选第一台")
        self.serial = serial
        self.pkg = pkg
        # home_activity：启动失败时的兜底组件（也是「已在首页」的匹配口径，由 stages 用）
        self.home_activity = home_activity
        # launch_activity：冷启动入口（旧脚本 L1426 `am start -n "$PKG/$HOME_ACT"`，
        # HOME_ACT=MainFrameActivity——PDD 自己再跳到 HomeActivity）。
        # 11-10 rc7 根因：此前把裸类名（且是 HomeActivity）直接塞给 `am start -n`，
        # 缺 `包名/` 前缀 → am 解析不出组件 → 冷启动从来没成功过，只有手机恰好在
        # PDD 页时才「碰巧」跑通（ensure_ready 提前返回、压根没调 start）。
        self.launch_activity = launch_activity
        self._run = runner or _subprocess_runner
        self._timeout_s = timeout_s
        # 重连预算（旧 ensure_device 4 轮；默认 1 = 既有调用方/单测行为不变）
        self._connect_retries = connect_retries
        self._connect_retry_wait_s = connect_retry_wait_s
        # 真实单调时钟（纳秒）；领域对象要求时间戳 >= 1
        self._now = now_ns or (lambda: time.monotonic_ns())
        self.state_epoch = 0
        self.tap_width = 0
        self.tap_height = 0

    # ---- 基础 -------------------------------------------------------
    def _adb(self, *args: str) -> Completed:
        return self._run(["adb", "-s", self.serial, *args], self._timeout_s)

    def connect(self, *, retries: int | None = None,
                retry_wait_s: float | None = None) -> str:
        """探测连接；retries>1 时按旧 ensure_device 的口径重连（2026-11-19 迁移）。

        旧脚本（L647-659）：`adb start-server` + 4× `timeout 15 adb connect` +
        sleep 2，全失败才 rc2。这里同一语义：失败先补一次 `adb connect <serial>`
        （只对 TCP serial 有意义），等 retry_wait_s 再 get-state。
        默认 1 = 不重试（单测/既有调用方行为不变）；生产用 4。
        """
        last: AdbError | None = None
        retries = self._connect_retries if retries is None else retries
        retry_wait_s = self._connect_retry_wait_s if retry_wait_s is None else retry_wait_s
        for attempt in range(max(1, retries)):
            try:
                return self._connect_once()
            except AdbError as exc:
                last = exc
                if exc.code in ("unauthorized", "serial_required"):
                    raise                       # 授权/没 serial：重试也没用
                if attempt + 1 >= max(1, retries):
                    break
                if ":" in self.serial:
                    self._adb("connect", self.serial)
                time.sleep(retry_wait_s)
        assert last is not None
        raise last

    def _connect_once(self) -> str:
        c = self._adb("get-state")
        state = c.out.decode("utf-8", "replace").strip()
        if c.rc != 0:
            raise AdbError("adb_failed", c.err.decode("utf-8", "replace")[:200])
        if state == "unauthorized":
            raise AdbError("unauthorized", "设备未授权 USB 调试")
        if state == "offline":
            raise AdbError("offline", "设备离线")
        if state != "device":
            raise AdbError("bad_state", state)
        self.state_epoch += 1
        # 连接后立即探测一次 tap 尺寸（生产 11-09 教训：StageRunner 路径不调
        # capture()，tap_width/height 一直 0×0，比例手势/几何全走回退值）。
        try:
            s = self._adb("exec-out", "screencap", "-p")
            if s.rc == 0:
                w, h = png_size(s.out)
                if w > 0 and h > 0:
                    self.tap_width, self.tap_height = w, h
        except Exception:
            pass                       # 探测失败不阻断连接；后续 capture 会再更新
        return state

    # ---- 观测 -------------------------------------------------------
    def focus(self) -> FocusState:
        c = self._adb("shell", "dumpsys", "window")
        text = c.out.decode("utf-8", "replace")
        m = _FOCUS.search(text)
        if not m:
            # 无斜杠焦点（如 Window{c485e35 u0 StatusBar}）：仍按状态栏识别；其余未知
            if "StatusBar" in text or "NotificationShade" in text:
                return FocusState(window_kind=WindowKind.STATUSBAR, sampled_ns=self._now())
            return FocusState(window_kind=WindowKind.UNKNOWN, sampled_ns=self._now())
        pkg, act = m.group(1), m.group(2)
        kind = self._classify(pkg, act, text)
        resumed = _RESUMED.search(text)
        return FocusState(window_kind=kind, sampled_ns=self._now(),
                          focused_package=pkg, focused_activity=act,
                          resumed_package=resumed.group(1) if resumed else None)

    def screenshot_bytes(self) -> bytes:
        """只读取一帧像素（PNG bytes）；坏图抛 AdbError（不拿旧值凑）。干跑/测量用。

        2026-11-23 教训（tap 几何自愈）：connect 探测那刻若被横屏 app（如崩铁
        timer 04:00/游戏）占前台，tap_width/height 会冻成 1280×720；PDD 拉起后
        屏幕回竖屏 720×1280，但 stages 路径不调 capture()，**没有任何机制刷新
        几何**——当天所有「比例→像素」换算（锚点偏移/坐标兜底）全按横屏空间算
        （实测锚点 y=318+dy×720、bag 兜底 (178,503)，与 run.log 逐条吻合）。
        所以每帧读像素都顺手校准：png_size 本来就要解码，刷新零成本。
        capture() 的更新保持不变（它是权威口径）；这里只是把同一事实提前到
        StageRunner 实际走的读帧路径上。
        """
        c = self._adb("exec-out", "screencap", "-p")
        if c.rc != 0:
            raise AdbError("screencap_failed", c.err.decode("utf-8", "replace")[:200])
        w, h = png_size(c.out)              # 严格解码校验（坏图抛，不拿旧值凑）
        if w > 0 and h > 0 and (w, h) != (self.tap_width, self.tap_height):
            self.tap_width, self.tap_height = w, h
        return c.out

    def pid_of(self) -> int | None:
        """app 主进程号（pidof）；进程不在/读不到 → None。

        收尾验证用（11-18 铁律「确保关掉了」）：force-stop 后 pid 必须消失，
        还在就是没关掉。读不到与「没有进程」同待遇——验证放行只认明确的空。
        """
        c = self._adb("shell", "pidof", self.pkg)
        if c.rc != 0:
            return None                     # pidof 无命中 rc=1：进程确实不在
        text = c.out.decode("utf-8", "replace").strip()
        if not text:
            return None
        try:
            return int(text.split()[0])
        except ValueError:
            return None

    def execute_stop_raw(self) -> None:
        """裸 force-stop：不走 intent 校验（epoch/deadline 会拒掉崩溃时刻的动作）。

        只给 _cmd_run 的异常兜底用（11-18 铁律：崩溃也不能把 PDD 留在手机上）。
        失败抛 AdbError，由调用方决定吞不吞。
        """
        c = self._adb("shell", "am", "force-stop", self.pkg)
        if c.rc != 0:
            raise AdbError("force_stop_failed", c.err.decode("utf-8", "replace")[:200])

    def _classify(self, pkg: str, act: str, text: str) -> WindowKind:
        if "keyguard" in act.lower() or "StatusBar" in pkg:
            return WindowKind.KEYGUARD if "keyguard" in act.lower() else WindowKind.STATUSBAR
        if pkg == self.pkg:
            return WindowKind.APP
        if "NotificationShade" in act or "StatusBar" in text:
            return WindowKind.STATUSBAR
        return WindowKind.FOREIGN

    def read_hierarchy(self) -> str:
        # 真机坑（T18a 实测）：`uiautomator dump /dev/tty` 在部分机型返回空，
        # 必须 dump 到文件再读。先试标准路径，空则回退文件法。
        c = self._adb("shell", "uiautomator", "dump", "/dev/tty")
        text = c.out.decode("utf-8", "replace")
        if c.rc == 0 and "<hierarchy" in text:
            return text
        remote = "/sdcard/pddcheck-dump.xml"
        d = self._adb("shell", "uiautomator", "dump", remote)
        if d.rc != 0:
            raise AdbError("hierarchy_failed",
                           d.err.decode("utf-8", "replace")[:200] or d.out.decode("utf-8", "replace")[:200])
        cat = self._adb("exec-out", "cat", remote)
        text = cat.out.decode("utf-8", "replace")
        if "<hierarchy" not in text:
            raise AdbError("hierarchy_empty", "dump 文件里没有 <hierarchy>")
        self._adb("shell", "rm", "-f", remote)     # 清理，别在手机上留垃圾
        return text

    def capture(self) -> Capture:
        t0 = self._now()
        fb = self.focus()
        c = self._adb("exec-out", "screencap", "-p")
        if c.rc != 0:
            raise AdbError("screencap_failed", c.err.decode("utf-8", "replace")[:200])
        w, h = png_size(c.out)                    # 严格解码：坏图当场抛，不拿旧尺寸凑
        self.tap_width, self.tap_height = w, h
        t1 = self._now()
        fa = self.focus()
        return Capture(
            run_id="adb", capture_id=f"cap-{t1}", state_epoch=self.state_epoch,
            capture_started_ns=t0, capture_finished_ns=t1,
            focus_before=fb, focus_after=fa,
            tap_width=w, tap_height=h, rotation=0,
            screenshot_encoding="png", capture_transport="adb",
            screenshot_width=w, screenshot_height=h,
        )

    # ---- 动作 -------------------------------------------------------
    def execute(self, intent: ActionIntent,
                point: tuple[int, ...] | None = None) -> ActionReceipt:
        now = self._now()
        if intent.state_epoch != self.state_epoch:
            return ActionReceipt(intent.action_id, ExecutionStatus.REJECTED, now, now,
                                 "epoch_stale")
        if now > intent.deadline_ns:
            return ActionReceipt(intent.action_id, ExecutionStatus.REJECTED, now, now,
                                 "deadline_exceeded")
        # 坐标缺失是调用方错误：派发前就拒绝，绝不发一个瞎点的动作
        if intent.kind.value == "tap" and (not point or len(point) != 2):
            return ActionReceipt(intent.action_id, ExecutionStatus.REJECTED, now, now,
                                 "tap_point_missing")
        if intent.kind.value == "swipe" and (not point or len(point) < 4):
            return ActionReceipt(intent.action_id, ExecutionStatus.REJECTED, now, now,
                                 "swipe_point_missing")
        # 动作前前台校验（T06.6 安全护栏）：业务动作必须落在预期包/窗口上，否则拒绝。
        # 真机干跑证实：裸坐标在错页会「命中」——这一层是最后防线。
        if intent.kind.value in ("tap", "swipe", "back"):
            try:
                fs = self.focus()
            except Exception:
                return ActionReceipt(intent.action_id, ExecutionStatus.REJECTED, now, now,
                                     "focus_unavailable")
            if intent.expected_package and fs.focused_package != intent.expected_package:
                return ActionReceipt(intent.action_id, ExecutionStatus.REJECTED, now, now,
                                     "wrong_window_package")
            if intent.required_window_kind is not None and fs.window_kind is not intent.required_window_kind:
                return ActionReceipt(intent.action_id, ExecutionStatus.REJECTED, now, now,
                                     "wrong_window_kind")
        try:
            c = self._dispatch(intent, point)
        except (OSError, subprocess.TimeoutExpired) as exc:
            # 超时/进程层失败：可能已发出也可能没发出——按 UNKNOWN 处理，不重发
            return ActionReceipt(intent.action_id, ExecutionStatus.UNKNOWN_EXECUTION,
                                 now, self._now(), "transport_uncertain", str(exc)[:200])
        if c.rc != 0:
            return ActionReceipt(intent.action_id, ExecutionStatus.UNKNOWN_EXECUTION,
                                 now, self._now(), "adb_rc", c.err.decode("utf-8", "replace")[:200])
        return ActionReceipt(intent.action_id, ExecutionStatus.ACKNOWLEDGED, now, self._now())

    def _launch_components(self) -> list[str]:
        """`am start -n` 的候选组件（**必须 `包名/Activity`**）。

        旧脚本 L1426 先 `$PKG/$HOME_ACT`（MainFrameActivity）、失败再退 `HOME_ACT_ALT`
        （HomeActivity）。裸类名或已带 `/` 的串都归一化成完整组件；去重。
        """
        comps: list[str] = []
        for act in (self.launch_activity, self.home_activity):
            if not act:
                continue
            comp = act if "/" in act else f"{self.pkg}/{act}"
            if comp not in comps:
                comps.append(comp)
        return comps

    def _dispatch(self, intent: ActionIntent, point: tuple[int, ...] | None) -> Completed:
        k = intent.kind.value
        if k == "tap":
            if not point or len(point) != 2:
                raise AdbError("tap_point_missing", "TAP 需要显式 (x, y)")
            return self._adb("shell", "input", "tap", str(point[0]), str(point[1]))
        if k == "swipe":
            if not point or len(point) < 4:
                raise AdbError("swipe_point_missing", "SWIPE 需要 (x1,y1,x2,y2[,dur])")
            # 按压时长：旧脚本 BROWSE_DUR=800ms 才计入浏览时长（300ms 无效）；
            # 点 (x1,y1,x2,y2,dur) 五元组可自定义，缺省 800。
            dur = point[4] if len(point) >= 5 else 800
            return self._adb("shell", "input", "swipe",
                             *(str(v) for v in point[:4]), str(dur))
        if k == "back":
            return self._adb("shell", "input", "keyevent", "KEYCODE_BACK")
        if k == "home":
            return self._adb("shell", "input", "keyevent", "KEYCODE_HOME")
        if k == "wake":
            return self._adb("shell", "input", "keyevent", "KEYCODE_WAKEUP")
        if k == "dismiss_keyguard":
            return self._adb("shell", "wm", "dismiss-keyguard")
        if k == "start":
            comps = self._launch_components()
            if not comps:
                raise AdbError("home_activity_missing", "必须显式 HOME_ACT 启动，禁止 monkey")
            last: Completed | None = None
            for comp in comps:
                last = self._adb("shell", "am", "start", "-n", comp)
                blob = (last.out or b"") + (last.err or b"")
                # am start 可能 rc=0 但打印 Error（组件解析不到）——两个都查
                if last.rc == 0 and b"Error" not in blob:
                    return last
            return last if last is not None else Completed(1, b"", b"no_component")
        if k == "stop":
            return self._adb("shell", "am", "force-stop", self.pkg)
        raise InvalidDomain(f"未知动作 {k}")
