# -*- coding: utf-8 -*-
"""对局结果存储测试（文件落盘 / 订阅 / 历史 / 等待）。"""

from __future__ import annotations

import json
import time
from pathlib import Path

from bridge.result_store import ResultStore


def sample_report(battle_id: str = "b-1") -> dict:
    return {
        "battle_id": battle_id,
        "map": "map_x",
        "own_team": 1,
        "players_total": 3,
        "matched_count": 1,
        "hits": [{"name": "BadGhost", "ban": {"times": 2, "permanent": True}}],
        "index": {"records": 8},
    }


def test_publish_latest_and_history(tmp_path: Path):
    store = ResultStore(str(tmp_path), history_limit=3)
    stored = store.publish(sample_report("b-1"))
    assert stored["report_sequence"] == 1
    assert store.latest()["battle_id"] == "b-1"
    assert store.latest()["stored_at"] > 0
    latest_file = tmp_path / "latest_report.json"
    assert latest_file.is_file()
    assert json.loads(latest_file.read_text(encoding="utf-8"))["battle_id"] == "b-1"
    history_file = tmp_path / "battle_reports.jsonl"
    assert history_file.is_file()
    assert len(history_file.read_text(encoding="utf-8").strip().splitlines()) == 1
    assert not list(tmp_path.glob("*.tmp"))


def test_history_limit(tmp_path: Path):
    store = ResultStore(str(tmp_path), history_limit=3)
    for index in range(5):
        store.publish(sample_report("b-%d" % index))
    history = store.history()
    assert len(history) == 3
    assert [item["battle_id"] for item in history] == ["b-2", "b-3", "b-4"]
    assert store.latest()["battle_id"] == "b-4"


def test_wait_for_report(tmp_path: Path):
    store = ResultStore(str(tmp_path), write_latest_report=False, write_history_jsonl=False)
    started = time.time()
    assert store.wait_for_report(0, timeout=0.2) is None
    assert time.time() - started >= 0.2
    store.publish(sample_report("b-9"))
    assert store.wait_for_report(0, timeout=1.0)["battle_id"] == "b-9"
    assert store.wait_for_report(1, timeout=0.1) is None


def test_subscribe_and_battle_end(tmp_path: Path):
    store = ResultStore(str(tmp_path), write_latest_report=False, write_history_jsonl=False)
    events = []
    callback = lambda kind, payload: events.append(kind)  # noqa: E731 - 测试内联回调
    store.subscribe(callback)
    store.publish(sample_report())
    store.note_battle_end({"battle_id": "b-1", "reason": "arena_gone"})
    assert store.last_battle_end()["reason"] == "arena_gone"
    store.unsubscribe(callback)
    store.publish(sample_report("b-2"))
    assert events == ["battle_report", "battle_end"]


def test_status(tmp_path: Path):
    store = ResultStore(str(tmp_path))
    status = store.status()
    assert status["has_report"] is False
    store.publish(sample_report())
    status = store.status()
    assert status["has_report"] is True
    assert status["latest_sequence"] == 1
    assert status["history_size"] == 1
