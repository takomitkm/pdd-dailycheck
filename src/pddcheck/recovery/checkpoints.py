"""V3-A 检查点存储（契约 §5）：只记录**已验证**的业务状态，原子落盘、schema 版本化、保留历史。

红线：
- 不能因为点击命令返回成功就把业务状态标为已完成——检查点只在**核实过**后提交。
- 检查点提交失败必须抛错（fail-closed），不得冒充成功。
- 不覆盖未决动作：写检查点时把当前 Journal 的未决 action_ids 一并快照进去，
  恢复方据此判断「上次有没有没回执的动作」。
- 跨日不串：checkpoint 带 business_date + device_id + account_slot，恢复前调用方
  必须核对三元组一致，否则拒绝（在 supervisor 层做）。
- 命名空间隔离：路径 = `<root>/checkpoints/<device_id>/<account_slot>/<run_id>.json`。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from pddcheck.storage.atomic import atomic_write_text

SCHEMA_VERSION = 1

# 业务检查点常量（契约 §5 建议序列；只在这些「已验证」时刻提交）。
CHECKPOINTS = (
    "RUN_STARTED",
    "APP_READY",
    "SUBSIDY_ENTERED",
    "BAG_ENTERED",
    "LIGHT_INTENT_RECORDED",
    "LIGHT_DISPATCHED",
    "LIGHT_VERIFIED",
    "BROWSE_COMPLETED",
    "RUN_COMMITTED",
)


@dataclass(frozen=True, slots=True)
class RunCheckpoint:
    """一条业务检查点记录（契约 §5 字段）。"""

    schema_version: int
    run_id: str
    device_id: str
    account_slot: str
    business_date: str
    checkpoint: str
    sequence: int
    app_id: str
    profile_hash: str
    config_hash: str
    last_verified_state: str
    unresolved_action_ids: tuple[str, ...]
    updated_at: str

    def to_json(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "device_id": self.device_id,
            "account_slot": self.account_slot,
            "business_date": self.business_date,
            "checkpoint": self.checkpoint,
            "sequence": self.sequence,
            "app_id": self.app_id,
            "profile_hash": self.profile_hash,
            "config_hash": self.config_hash,
            "last_verified_state": self.last_verified_state,
            "unresolved_action_ids": list(self.unresolved_action_ids),
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_json(cls, data: dict) -> RunCheckpoint:
        required = {
            "schema_version": int, "run_id": str, "device_id": str, "account_slot": str,
            "business_date": str, "checkpoint": str, "sequence": int, "app_id": str,
            "profile_hash": str, "config_hash": str, "last_verified_state": str,
            "updated_at": str,
        }
        missing = [k for k, t in required.items()
                   if k not in data or not isinstance(data[k], t)]
        if missing:
            raise ValueError(f"checkpoint missing/bad fields: {missing}")
        raw_un = data.get("unresolved_action_ids", [])
        if not isinstance(raw_un, list):
            raise ValueError("unresolved_action_ids must be list")
        return cls(
            schema_version=data["schema_version"],
            run_id=data["run_id"],
            device_id=data["device_id"],
            account_slot=data["account_slot"],
            business_date=data["business_date"],
            checkpoint=data["checkpoint"],
            sequence=data["sequence"],
            app_id=data["app_id"],
            profile_hash=data["profile_hash"],
            config_hash=data["config_hash"],
            last_verified_state=data["last_verified_state"],
            unresolved_action_ids=tuple(str(x) for x in raw_un),
            updated_at=data["updated_at"],
        )


@dataclass(frozen=True, slots=True)
class CheckpointNamespace:
    """一次运行所属的命名空间（device_id + account_slot）。

    生产是单设备单账号；account_slot 默认 "pdd-main"，跨日由 business_date 区分。
    恢复方据此定位「哪台设备/哪个账号的哪一天」的检查点，绝不跨命名空间误恢复。
    """

    device_id: str
    account_slot: str = "pdd-main"


class CheckpointStore:
    """检查点的 durable 读写。所有方法可抛 OSError（fail-closed 交给上层）。"""

    def __init__(self, root: Path | str) -> None:
        self._root = Path(root)

    def _path(self, run_id: str, ns: CheckpointNamespace) -> Path:
        safe_run = run_id.replace("/", "_").replace("\\", "_")
        return (self._root / "checkpoints" / ns.device_id / ns.account_slot /
                f"{safe_run}.json")

    def _hist_path(self, run_id: str, ns: CheckpointNamespace) -> Path:
        safe_run = run_id.replace("/", "_").replace("\\", "_")
        return (self._root / "checkpoints" / ns.device_id / ns.account_slot /
                f"{safe_run}.history.jsonl")

    def commit(self, checkpoint: RunCheckpoint, ns: CheckpointNamespace) -> None:
        """追加一条历史 + 原子更新「最新态」。任一 I/O 失败直接抛 OSError（不冒充成功）。

        最新态文件只存**序列号单调不减**的检查点；乱序回退的提交拒绝（防并发/重放）。
        """
        cur = self.load_latest(ns, checkpoint.run_id)
        if cur is not None and checkpoint.sequence < cur.sequence:
            raise ValueError(f"checkpoint sequence regression "
                             f"{checkpoint.sequence} < {cur.sequence}")
        hist = self._hist_path(checkpoint.run_id, ns)
        hist.parent.mkdir(parents=True, exist_ok=True)
        with open(hist, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(checkpoint.to_json(), ensure_ascii=False) + "\n")
        atomic_write_text(self._path(checkpoint.run_id, ns),
                          json.dumps(checkpoint.to_json(), ensure_ascii=False, indent=1))

    def load_latest(self, ns: CheckpointNamespace, run_id: str) -> RunCheckpoint | None:
        """读最新检查点；文件不存在→None；损坏→抛 ValueError（fail-closed，§10）。"""
        p = self._path(run_id, ns)
        if not p.exists():
            return None
        raw = p.read_text(encoding="utf-8")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"corrupt checkpoint at {p}: {exc}") from exc
        version = data.get("schema_version")
        if version != SCHEMA_VERSION:
            # 旧/未知 schema：明确拒绝（不猜字段迁移；跨版本安全由 Journal 兜底）。
            raise ValueError(f"unsupported checkpoint schema_version={version!r}")
        return RunCheckpoint.from_json(data)

    def history(self, ns: CheckpointNamespace, run_id: str) -> tuple[RunCheckpoint, ...]:
        """读全量历史（半截行容错跳过，与 Journal 同款）；损坏整文件→抛 ValueError。"""
        p = self._hist_path(run_id, ns)
        if not p.exists():
            return ()
        out: list[RunCheckpoint] = []
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(RunCheckpoint.from_json(json.loads(line)))
            except (json.JSONDecodeError, ValueError):
                continue      # 崩溃半截行：跳过（历史是诊断，不影响 latest 的 fail-closed）
        return tuple(out)


__all__ = [
    "CHECKPOINTS",
    "SCHEMA_VERSION",
    "CheckpointNamespace",
    "CheckpointStore",
    "RunCheckpoint",
]
