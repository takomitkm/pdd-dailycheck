"""V3-A 检查点存储测试（§10 检查点测试）。

断言：
- 每个检查点可序列化和恢复；
- 损坏文件 fail-closed（抛 ValueError，不静默）；
- 旧/未知 schema 有明确拒绝策略；
- 不同 device/account 不会互相污染；
- 恢复后不能重复执行已确认的业务动作（未决动作快照在检查点里，见 supervisor 测试）。
"""

from __future__ import annotations

import json

import pytest

from pddcheck.recovery.checkpoints import (
    CheckpointNamespace,
    CheckpointStore,
    RunCheckpoint,
)


def _cp(checkpoint="APP_READY", seq=1, unresolved=("a1",)):
    return RunCheckpoint(
        schema_version=1, run_id="run-1", device_id="SERIAL1", account_slot="pdd-main",
        business_date="2026-12-05", checkpoint=checkpoint, sequence=seq,
        app_id="com.xunmeng.pinduoduo", profile_hash="pdd-v1", config_hash="cfg1",
        last_verified_state="ready", unresolved_action_ids=unresolved,
        updated_at="2026-12-05T10:00:00+0800")


NS = CheckpointNamespace(device_id="SERIAL1", account_slot="pdd-main")
NS2 = CheckpointNamespace(device_id="SERIAL1", account_slot="other")


class TestSerialize:
    def test_roundtrip(self, tmp_path):
        store = CheckpointStore(tmp_path)
        cp = _cp()
        store.commit(cp, NS)
        loaded = store.load_latest(NS, "run-1")
        assert loaded == cp
        assert loaded.checkpoint == "APP_READY"
        assert loaded.unresolved_action_ids == ("a1",)

    def test_history_kept(self, tmp_path):
        store = CheckpointStore(tmp_path)
        store.commit(_cp(checkpoint="RUN_STARTED", seq=1), NS)
        store.commit(_cp(checkpoint="APP_READY", seq=2, unresolved=()), NS)
        hist = store.history(NS, "run-1")
        assert [c.checkpoint for c in hist] == ["RUN_STARTED", "APP_READY"]
        assert store.load_latest(NS, "run-1").checkpoint == "APP_READY"


class TestFailClosed:
    def test_corrupt_file_raises(self, tmp_path):
        store = CheckpointStore(tmp_path)
        store.commit(_cp(), NS)
        p = (tmp_path / "checkpoints" / NS.device_id / NS.account_slot / "run-1.json")
        p.write_text("{not json", encoding="utf-8")
        with pytest.raises(ValueError):
            store.load_latest(NS, "run-1")

    def test_old_schema_rejected(self, tmp_path):
        store = CheckpointStore(tmp_path)
        p = (tmp_path / "checkpoints" / NS.device_id / NS.account_slot / "run-1.json")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"schema_version": 0, "checkpoint": "X"}),
                     encoding="utf-8")
        with pytest.raises(ValueError):
            store.load_latest(NS, "run-1")

    def test_missing_fields_rejected(self, tmp_path):
        store = CheckpointStore(tmp_path)
        p = (tmp_path / "checkpoints" / NS.device_id / NS.account_slot / "run-1.json")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"schema_version": 1, "checkpoint": "X"}),
                     encoding="utf-8")
        with pytest.raises(ValueError):
            store.load_latest(NS, "run-1")

    def test_none_when_missing(self, tmp_path):
        store = CheckpointStore(tmp_path)
        assert store.load_latest(NS, "run-absent") is None


class TestNamespaceIsolation:
    def test_different_account_no_cross_pollution(self, tmp_path):
        store = CheckpointStore(tmp_path)
        store.commit(_cp(), NS)
        # 另一 account_slot 读不到（不会误恢复他人状态）。
        assert store.load_latest(NS2, "run-1") is None
        assert store.history(NS2, "run-1") == ()

    def test_sequence_regression_rejected(self, tmp_path):
        store = CheckpointStore(tmp_path)
        store.commit(_cp(seq=2), NS)
        with pytest.raises(ValueError):
            store.commit(_cp(seq=1), NS)      # 乱序回退提交拒绝

    def test_half_line_in_history_tolerated(self, tmp_path):
        store = CheckpointStore(tmp_path)
        store.commit(_cp(seq=1), NS)
        store.commit(_cp(checkpoint="APP_READY", seq=2, unresolved=()), NS)
        hist_path = (tmp_path / "checkpoints" / NS.device_id / NS.account_slot
                     / "run-1.history.jsonl")
        with open(hist_path, "a", encoding="utf-8") as fh:
            fh.write('{"schema_version": 1, "checkpo')   # 崩溃半截行
        hist = store.history(NS, "run-1")
        assert len(hist) == 2 and hist[-1].checkpoint == "APP_READY"


class TestUnresolvedSnapshot:
    def test_unresolved_preserved_in_checkpoint(self, tmp_path):
        store = CheckpointStore(tmp_path)
        cp = _cp(unresolved=("run-1-light-123",))
        store.commit(cp, NS)
        loaded = store.load_latest(NS, "run-1")
        assert loaded.unresolved_action_ids == ("run-1-light-123",)
