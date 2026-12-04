"""pddcheck.recovery：V3-A 故障恢复监督层。

分层（契约 §1）：
- errors         —— 终止信号（BaseException 子类，穿透 except Exception）；
- classification —— 纯函数故障分类（FailureKind + 焦点裁决）；
- action_gateway —— 唯一安全动作派发（先记账后开枪 + 前台护栏）；
- checkpoints    —— 已验证业务状态检查点（原子、版本化、命名空间隔离）；
- policy         —— §7 安全矩阵 + §6 预算；
- supervisor     —— run 级协调（只读重试 / 崩溃受限重启 / 检查点提交）。

本层不实现 PDD 业务状态机——业务决策唯一来源仍是 workflow。
"""

from pddcheck.recovery.action_gateway import ActionGateway, DispatchResult
from pddcheck.recovery.checkpoints import (
    CHECKPOINTS,
    CheckpointNamespace,
    CheckpointStore,
    RunCheckpoint,
)
from pddcheck.recovery.classification import (
    NON_RECOVERABLE,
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
    RecoveryHalt,
    StorageHalt,
    UnresolvedAction,
)
from pddcheck.recovery.policy import BudgetState, RecoveryBudget, decide
from pddcheck.recovery.supervisor import RecoverySupervisor, SupervisorConfig

__all__ = [
    # errors
    "RecoveryHalt",
    "ForegroundLost",
    "FocusUnavailable",
    "UnresolvedAction",
    "StorageHalt",
    "RecoveryExhausted",
    # classification
    "FailureKind",
    "FocusVerdict",
    "verdict_from_focus",
    "classify_reject",
    "classify_receipt",
    "classify_crash",
    "classify_exception",
    "decide",
    "NON_RECOVERABLE",
    # gateway
    "ActionGateway",
    "DispatchResult",
    # checkpoints
    "CHECKPOINTS",
    "RunCheckpoint",
    "CheckpointNamespace",
    "CheckpointStore",
    # policy
    "RecoveryBudget",
    "BudgetState",
    # supervisor
    "RecoverySupervisor",
    "SupervisorConfig",
]
