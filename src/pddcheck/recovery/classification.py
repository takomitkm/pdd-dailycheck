"""V3-A 故障分类（契约 §3）：给真实证据、给唯一的 FailureKind，绝不把一切塞进 APP_CRASHED。

分类是**纯函数**——只吃结构化证据（焦点裁决、回执 error_code、异常类型），不碰设备。
调用方（ActionGateway / RecoverySupervisor / workflow 护栏）先采集证据，再来这里查表。

三条最容易被混、也最致命的界线，本模块用类型强制分开：
- FOREGROUND_STOLEN（第三方抢前台）≠ FOCUS_UNAVAILABLE（读不到焦点）≠ APP_CRASHED（PDD 自崩）。
- UNKNOWN_EXECUTION（动作已发、结果未知）是一条独立类，既不是拒绝也不是崩溃。
- OCR 空结果（OCR_EMPTY）≠ OCR 引擎异常（OCR_FAILED）≠ 页面认不出（PAGE_NOT_RECOGNIZED）。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class FailureKind(StrEnum):
    """恢复层的故障类别（契约 §3 表）。"""

    FOREGROUND_STOLEN = "foreground_stolen"     # 第三方 App 抢占前台（§2.1 最高优先级）
    FOCUS_UNAVAILABLE = "focus_unavailable"      # 焦点读不到（≠被抢；有界只读重试）
    DEVICE_DISCONNECTED = "device_disconnected"  # ADB 设备断连
    DEVICE_TIMEOUT = "device_timeout"            # 设备操作超时
    SCREENSHOT_FAILED = "screenshot_failed"      # 截图失败
    OCR_FAILED = "ocr_failed"                    # OCR 引擎异常
    OCR_EMPTY = "ocr_empty"                      # OCR 成功但没识别到文字
    PAGE_NOT_RECOGNIZED = "page_not_recognized"  # 当前页面无法识别
    APP_CRASHED = "app_crashed"                  # PDD 进程确认异常退出
    APP_NOT_RESPONDING = "app_not_responding"    # PDD 进程在但确认无法正常响应
    ACTION_REJECTED = "action_rejected"          # 动作被安全门禁拒绝
    UNKNOWN_EXECUTION = "unknown_execution"      # 动作执行状态未知（绝不自动重发）
    BUSINESS_FAILURE = "business_failure"        # 业务页面/步骤失败（含 StageFailure）
    STORAGE_FAILURE = "storage_failure"          # 检查点/Journal 落盘失败
    RECOVERY_EXHAUSTED = "recovery_exhausted"    # 恢复预算耗尽
    NONE = "none"                                # 无故障


# AdbDevice.execute() 的 REJECTED error_code → 类别（§2.1：wrong_window_* 需重新读焦点区分）。
_REJECT_CODE_KIND: dict[str, FailureKind] = {
    "wrong_window_package": FailureKind.FOREGROUND_STOLEN,   # 需再读焦点确证，见 classify_reject
    "wrong_window_kind": FailureKind.FOREGROUND_STOLEN,       # 同上（foreign/keyguard/statusbar）
    "focus_unavailable": FailureKind.FOCUS_UNAVAILABLE,
    "epoch_stale": FailureKind.ACTION_REJECTED,
    "deadline_exceeded": FailureKind.ACTION_REJECTED,
    "tap_point_missing": FailureKind.ACTION_REJECTED,
    "swipe_point_missing": FailureKind.ACTION_REJECTED,
    "duplicate_action_id": FailureKind.ACTION_REJECTED,
    "io_error": FailureKind.DEVICE_DISCONNECTED,
}

# UNKNOWN 回执 error_code → 是否可能只是设备侧问题（不改变 UNKNOWN 的绝不重发语义）。
_UNKNOWN_CODES = frozenset({"transport_uncertain", "adb_rc", "server_restart", "lost_response"})


@dataclass(frozen=True, slots=True)
class FocusVerdict:
    """焦点采集的规范化结论（供 guard 与分类共享）。

    - STOLEN：确认 focused_package 是第三方（或 focused 缺失但 resumed 是第三方）。
    - UNAVAILABLE：完全读不到焦点（focused 与 resumed 都 None）或焦点类型 UNKNOWN 且无包名。
    - PDD：焦点确认在 PDD 上。
    """

    state: str                       # "pdd" | "stolen" | "unavailable"
    package: str | None = None        # STOLEN 时的抢占包名
    window_kind: str | None = None    # 原始 WindowKind.value（诊断）

    @property
    def is_pdd(self) -> bool:
        return self.state == "pdd"

    @property
    def is_stolen(self) -> bool:
        return self.state == "stolen"

    @property
    def is_unavailable(self) -> bool:
        return self.state == "unavailable"


def verdict_from_focus(fs, pkg: str) -> FocusVerdict:
    """从 FocusState + 期望包名得规范焦点裁决（§2.1 优先级规则）。

    规则（严格按任务口径）：
    1. focused_package 有值 → 等于 pkg 判 PDD；否则判 STOLEN（**focused 优先，
       绝不用 resumed==pkg 覆盖已确认的第三方 focused 窗口**）。
    2. focused_package 缺失 → 用 resumed_package 兜底：有值且非 pkg 判 STOLEN；
       等于 pkg 视为 PDD（这是唯一允许 resumed 顶上的场景——focused 本就缺失）；
    3. 两者皆无（UNKNOWN 窗口且无包名）→ UNAVAILABLE（读不到，不是被抢）。
    """
    kind = getattr(getattr(fs, "window_kind", None), "value", getattr(fs, "window_kind", None))
    focused = getattr(fs, "focused_package", None)
    resumed = getattr(fs, "resumed_package", None)
    if focused:
        if focused == pkg:
            return FocusVerdict("pdd", package=focused, window_kind=kind)
        return FocusVerdict("stolen", package=focused, window_kind=kind)
    if resumed:
        if resumed == pkg:
            return FocusVerdict("pdd", package=resumed, window_kind=kind)
        return FocusVerdict("stolen", package=resumed, window_kind=kind)
    # focused 与 resumed 都读不到：即便 window_kind 是 foreign/statusbar 也不足以
    # 断言「哪个第三方在前台」——按 FOCUS_UNAVAILABLE 处理（有界只读重试）。
    return FocusVerdict("unavailable", package=None, window_kind=kind)


def classify_reject(error_code: str | None, verdict: FocusVerdict | None = None
                    ) -> FailureKind:
    """REJECTED 回执的类别。

    wrong_window_package / wrong_window_kind 只说明「执行器当时看到的窗口不对」，
    到底是第三方抢了前台还是只是焦点暂时读不到，**必须靠重新读焦点的确证裁决 verdict**
    （§2.1）。verdict 为 None（没复查）时保守归 FOCUS_UNAVAILABLE，不误判 STOLEN。
    其余 error_code 走 _REJECT_CODE_KIND 直查。
    """
    if error_code in ("wrong_window_package", "wrong_window_kind"):
        if verdict is not None and verdict.is_stolen:
            return FailureKind.FOREGROUND_STOLEN
        if verdict is not None and verdict.is_pdd:
            return FailureKind.ACTION_REJECTED      # 复查后仍在 PDD：纯门禁拒绝
        return FailureKind.FOCUS_UNAVAILABLE
    if error_code in _UNKNOWN_CODES:
        return FailureKind.UNKNOWN_EXECUTION
    return _REJECT_CODE_KIND.get(error_code or "", FailureKind.ACTION_REJECTED)


def classify_receipt(receipt, *, verdict: FocusVerdict | None = None):
    """按回执 status 分派到 reject / unknown 两类判据（回执对象 duck）。"""
    from pddcheck.domain import ExecutionStatus
    status = getattr(receipt, "status", None)
    code = getattr(receipt, "error_code", None)
    if status is ExecutionStatus.REJECTED:
        return classify_reject(code, verdict)
    if status is ExecutionStatus.UNKNOWN_EXECUTION:
        return FailureKind.UNKNOWN_EXECUTION
    return FailureKind.NONE


def classify_crash(*, pid: int | None, verdict: FocusVerdict,
                   had_pending: bool) -> FailureKind:
    """PDD 是否真的崩了（§4.C）。需要多重证据，绝不单凭「焦点不是 PDD」下崩溃结论。

    返回：
    - APP_CRASHED：pid 读不到（进程不在）且**没有第三方抢占**（verdict 非 stolen）
      且能确认设备仍连着（调用方保证——断连走 DEVICE_*，不进这里）。
    - FOCUS_UNAVAILABLE：焦点也读不清，证据不足以判崩溃——保守不定性。
    - NONE：进程还在，没崩。
    pending（未决动作）不改变「崩没崩」，但会阻止恢复后重发，调用方单独处理。
    """
    if verdict.is_stolen:
        # 第三方在前台，与「PDD 自己崩」是两回事；交给 guard 的 STOLEN 路径优先。
        return FailureKind.NONE
    if pid is None and not verdict.is_unavailable:
        # 进程不在且焦点能读到（说明还在 PDD 窗口层/无第三方）→ PDD 自崩
        return FailureKind.APP_CRASHED
    if pid is None and verdict.is_unavailable:
        return FailureKind.FOCUS_UNAVAILABLE
    return FailureKind.NONE


def classify_exception(exc: BaseException) -> FailureKind:
    """把异常归类。RecoveryHalt 子类直接映射自己的类；其余归 BUSINESS/UNKNOWN。"""
    from pddcheck.recovery.errors import (
        FocusUnavailable,
        ForegroundLost,
        RecoveryExhausted,
        StorageHalt,
        UnresolvedAction,
    )
    if isinstance(exc, ForegroundLost):
        return FailureKind.FOREGROUND_STOLEN
    if isinstance(exc, FocusUnavailable):
        return FailureKind.FOCUS_UNAVAILABLE
    if isinstance(exc, UnresolvedAction):
        return FailureKind.UNKNOWN_EXECUTION
    if isinstance(exc, StorageHalt):
        return FailureKind.STORAGE_FAILURE
    if isinstance(exc, RecoveryExhausted):
        return FailureKind.RECOVERY_EXHAUSTED
    return FailureKind.BUSINESS_FAILURE


# 不可恢复类别（命中即终止，绝不重启 PDD / 绝不重跑 run_once）。
NON_RECOVERABLE = frozenset({
    FailureKind.FOREGROUND_STOLEN,
    FailureKind.UNKNOWN_EXECUTION,
    FailureKind.STORAGE_FAILURE,
})

__all__ = [
    "NON_RECOVERABLE",
    "FailureKind",
    "FocusVerdict",
    "classify_crash",
    "classify_exception",
    "classify_receipt",
    "classify_reject",
    "verdict_from_focus",
]
