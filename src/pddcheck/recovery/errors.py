"""V3-A 恢复层的终止信号与内部错误（契约 §2.1、§2.2）。

关键设计：`RecoveryHalt` 及其子类**派生自 BaseException 而非 Exception**。
理由——现有 workflow 的辅助方法（`flow._stage_back` / `_tap_point` /
`_browse_after_light` / `_final_scroll` / `bootstrap` 的锚点/裁片供给器）里大量
`except Exception` 只用于「单个收尾/救场动作失败不污染业务结果」。前台被抢与
UNKNOWN 重发闸属于**必须穿透这些吞异常层的终止信号**，所以它们绝不能是
Exception 的子类——否则就会被就地吞掉，退化成「继续点下一枪」。这与 Python 用
BaseException 承载 KeyboardInterrupt/SystemExit 的同款纪律。

- `ForegroundLost`：确认第三方 App 抢前台（§2.1 最高优先级）。命中即终止业务，
  走 C10 专用通知，禁止 BACK/重入/重启 PDD/重跑签到。
- `FocusUnavailable`：焦点读不到（≠被抢）。只允许有界只读重试，禁止业务动作。
- `UnresolvedAction`：派发业务动作前存在未决 LIGHT/TAKE（§2.2 绝不自动重发）。
- `StorageHalt`：Journal / Checkpoint 落盘失败。禁止派发尚未执行的业务动作，
  不得先操作再补记。
- `RecoveryExhausted`：恢复预算耗尽（§6）。
"""

from __future__ import annotations


class RecoveryHalt(BaseException):
    """恢复层终止信号基类：刻意继承 BaseException，穿透所有 `except Exception`。

    子类只应被 run_once 顶层 / build_and_run 的恢复协调层显式捕获，不得被
    workflow 内部的「动作失败不挡业务」式 except 吞掉。
    """


class ForegroundLost(RecoveryHalt):
    """确认前台被第三方 App 抢占（focused_package 非 PDD 且非未知）。

    `intruder_package` 为读到的实际抢占包名（供 C10 通知记录）。命中后：
    立即中止业务、零后续点击/滑动/BACK/重启 PDD/重跑签到。
    """

    def __init__(self, intruder_package: str, *, reason: str = "") -> None:
        super().__init__(f"foreground stolen by {intruder_package}"
                         + (f" ({reason})" if reason else ""))
        self.intruder_package = intruder_package
        self.reason = reason


class FocusUnavailable(RecoveryHalt):
    """当前焦点无法读取（UNKNOWN / 读失败）。

    这不等于「被抢前台」——只在有界只读重试预算内尝试重新读清；无法确认前台时
    禁止任何业务动作。
    """

    def __init__(self, *, reason: str = "") -> None:
        super().__init__("focus unavailable: " + (reason or "unreadable"))
        self.reason = reason


class UnresolvedAction(RecoveryHalt):
    """存在未决业务动作（intent 无 receipt），禁止再派发同类可能生效动作。"""

    def __init__(self, action_ids: tuple[str, ...], *, reason: str = "") -> None:
        super().__init__(f"unresolved actions: {list(action_ids)}"
                         + (f" ({reason})" if reason else ""))
        self.action_ids = tuple(action_ids)
        self.reason = reason


class StorageHalt(RecoveryHalt):
    """检查点 / Journal 落盘失败：fail-closed，禁止派发新业务动作。"""

    def __init__(self, *, reason: str = "") -> None:
        super().__init__("storage halt: " + (reason or "write failed"))
        self.reason = reason


class RecoveryExhausted(RecoveryHalt):
    """恢复预算（次数 / 总时间）耗尽。"""

    def __init__(self, *, kind: str = "", reason: str = "") -> None:
        super().__init__(f"recovery exhausted[{kind}]: " + (reason or "budget spent"))
        self.kind = kind
        self.reason = reason


__all__ = [
    "FocusUnavailable",
    "ForegroundLost",
    "RecoveryExhausted",
    "RecoveryHalt",
    "StorageHalt",
    "UnresolvedAction",
]
