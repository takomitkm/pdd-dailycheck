"""V3-A 恢复策略（契约 §4、§6、§7）：把安全矩阵和预算落成可判定、可门禁的表。

本模块是**决策表 + 预算配置**，不自己跑恢复动作——真正的动作由 RecoverySupervisor
执行，而它能做什么、做几次，全由这里回答。矩阵的每个单元都是代码里的布尔，测试直接
对表断言（§7 要求「落实为代码和测试」）。

预算口径（§6）：
- read_retry / page_recovery / app_restart 各自计数，跨同一次 run 累计（不是每次
  重建 Supervisor 就清零——所以计数存在 Supervisor 实例，Supervisor 在 run 内只建一次）。
- deadline 用 domain.Deadline：所有子重试 child() 到同一父截止，嵌套不重置（§6）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pddcheck.recovery.classification import FailureKind


@dataclass(frozen=True, slots=True)
class RecoveryDecision:
    """某故障类别「允许做哪些恢复动作」的行记录（§7 矩阵的一行）。"""

    read_retry: bool = False        # 只读重试（重读焦点/截图/OCR）
    page_recovery: bool = False     # BACK / 页面证明恢复（经前台护栏）
    app_restart: bool = False       # 重启 PDD（仅在无第三方前台 + 无未决 + 有预算时）
    business_redo: bool = False     # 重新执行业务动作（几乎永远 False）
    terminate: bool = False         # 直接终止（不可恢复类）


# §7 矩阵：故障 → 允许动作。业务重发列除「遵守原重试规则」外一律 False——
# 真正的 LIGHT/TAKE 重发闸门在 UNKNOWN 不可重发规则里，不放行到这里。
_MATRIX: dict[FailureKind, RecoveryDecision] = {
    FailureKind.SCREENSHOT_FAILED:   RecoveryDecision(read_retry=True),
    FailureKind.OCR_FAILED:          RecoveryDecision(read_retry=True),
    FailureKind.OCR_EMPTY:           RecoveryDecision(read_retry=True),
    FailureKind.FOCUS_UNAVAILABLE:   RecoveryDecision(read_retry=True),
    FailureKind.PAGE_NOT_RECOGNIZED: RecoveryDecision(read_retry=True, page_recovery=True),
    FailureKind.DEVICE_DISCONNECTED: RecoveryDecision(read_retry=True, page_recovery=True),
    FailureKind.DEVICE_TIMEOUT:      RecoveryDecision(read_retry=True),
    FailureKind.ACTION_REJECTED:     RecoveryDecision(read_retry=True),
    # PDD 自身崩溃：只读检查允许；重启需 supervisor 的三重前置条件；按检查点决定重做。
    FailureKind.APP_CRASHED:         RecoveryDecision(read_retry=True, page_recovery=True,
                                                       app_restart=True),
    FailureKind.APP_NOT_RESPONDING:  RecoveryDecision(read_retry=True, app_restart=True),
    # 业务失败（StageFailure 等）：遵守原有重试规则（不在本层重发），允许页面恢复。
    FailureKind.BUSINESS_FAILURE:    RecoveryDecision(page_recovery=True),
    # 不可恢复类：
    FailureKind.FOREGROUND_STOLEN:   RecoveryDecision(terminate=True),
    FailureKind.UNKNOWN_EXECUTION:   RecoveryDecision(read_retry=True),   # 仅只读核实
    FailureKind.STORAGE_FAILURE:     RecoveryDecision(terminate=True),
    FailureKind.RECOVERY_EXHAUSTED:  RecoveryDecision(terminate=True),
    FailureKind.NONE:                RecoveryDecision(),
}


def decide(kind: FailureKind) -> RecoveryDecision:
    """查表：该故障允许哪些恢复动作（§7）。"""
    return _MATRIX.get(kind, RecoveryDecision(terminate=True))


@dataclass(frozen=True, slots=True)
class RecoveryBudget:
    """恢复预算配置（§6 建议初值）。生产默认值。"""

    enabled: bool = True
    max_read_retries: int = 3
    max_page_recoveries: int = 2
    max_app_restarts: int = 2
    retry_backoff_seconds: tuple[float, ...] = (1.0, 2.0, 4.0)
    stop_on_foreground_lost: bool = True
    stop_on_unknown_execution: bool = True
    resume_from_checkpoint: bool = True
    allow_full_run_restart: bool = False        # §2.3 禁止整段 run_once 重跑
    # 总时间预算（秒）：所有恢复共享。生产 systemd TimeoutStartSec=25min（1500s）。
    # 现有真机一轮（含浏览 15s + 最终 20×(滑+1s) ≈ 40s + 各段等待）实测远低于此；
    # 恢复只在异常时叠加，取 600s 上限——既不挤占 1500s 主预算，又给有界重试留足余量。
    total_recovery_seconds: float = 600.0

    @classmethod
    def from_mapping(cls, data: dict) -> RecoveryBudget:
        keys = {f for f in cls.__dataclass_fields__}
        unknown = set(data) - keys
        if unknown:
            raise ValueError(f"unknown recovery keys: {sorted(unknown)}")
        backoff = data.get("retry_backoff_seconds")
        if backoff is not None and not isinstance(backoff, (list, tuple)):
            raise ValueError("retry_backoff_seconds must be a list/tuple")
        fields = dict(data)
        if backoff is not None:
            fields["retry_backoff_seconds"] = tuple(float(x) for x in backoff)
        return cls(**fields)


@dataclass
class BudgetState:
    """一次 run 内的预算消耗计数（Supervisor 持有、跨该 run 所有恢复累计，§6）。"""

    read_retries: int = 0
    page_recoveries: int = 0
    app_restarts: int = 0
    log: list[str] = field(default_factory=list)

    def can_read_retry(self, cap: int) -> bool:
        return self.read_retries < cap

    def can_page_recover(self, cap: int) -> bool:
        return self.page_recoveries < cap

    def can_app_restart(self, cap: int) -> bool:
        return self.app_restarts < cap

    def spend_read(self) -> None:
        self.read_retries += 1

    def spend_page(self) -> None:
        self.page_recoveries += 1

    def spend_restart(self) -> None:
        self.app_restarts += 1


__all__ = ["BudgetState", "RecoveryBudget", "RecoveryDecision", "decide"]
