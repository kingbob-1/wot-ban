# -*- coding: utf-8 -*-
"""端到端测试：TCP 名册 → BridgeService → 只读 wotban.db → 命中 JSON/文件。

不启动游戏、不写 wot-ban 目录：测试库与输出目录都在 pytest tmp_path 下。
"""

from __future__ import annotations

import hashlib
import json
import socket
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

from bridge import protocol
from bridge.config import Config
from bridge.service import BridgeService


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_config(tmp_path: Path, db_path: Path, port: int = 0) -> Config:
    config = Config(
        port=port,
        db_path=str(db_path),
        refetch_interval=30.0,
        report_dir=str(tmp_path / "output"),
        log_dir=str(tmp_path / "log"),
    )
    return config.resolve()


def make_battle_start(players: List[Dict[str, Any]], battle_id: str = "e2e-battle-1") -> Dict[str, Any]:
    return {
        "v": 1,
        "type": "battle_start",
        "battle_id": battle_id,
        "map": "e2e_map",
        "own_team": 1,
        "vehicle_count": len(players),
        "players": players,
        "ts": time.time(),
    }


def roster_players() -> List[Dict[str, Any]]:
    return [
        {"vehicle_id": 1, "name": "BadGhost", "dbid": 1001, "team": 1, "tank": "tank_a", "clan": "TST", "bot": False, "anonymous": False, "alive": True},
        {"vehicle_id": 2, "name": "RenamedGuy", "dbid": 777001, "team": 2, "tank": "tank_b", "clan": "", "bot": False, "anonymous": False, "alive": True},
        {"vehicle_id": 3, "name": "HonestPlayer2", "dbid": 1004, "team": 1, "tank": "tank_c", "clan": "", "bot": False, "anonymous": False, "alive": True},
        {"vehicle_id": 4, "name": ":匿名玩家:", "dbid": 0, "team": 2, "tank": "tank_d", "clan": "", "bot": False, "anonymous": True, "alive": True},
    ]


def wait_until(predicate, timeout: float = 5.0, interval: float = 0.05) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def test_service_end_to_end(ban_db: Path, tmp_path: Path):
    digest_before = file_sha256(ban_db)
    config = make_config(tmp_path, ban_db)
    service = BridgeService(config)
    events: List[str] = []
    service.subscribe(lambda kind, payload: events.append(kind))
    assert service.start() is True
    try:
        port = service.bound_port
        assert port > 0
        sock = socket.create_connection(("127.0.0.1", port), timeout=5.0)
        try:
            # 1) 垃圾行 / 坏协议不得让服务崩溃
            sock.sendall(b"garbage-not-json\n")
            sock.sendall(b'{"v":99,"type":"hello"}\n')
            # 2) hello + 名册
            sock.sendall(protocol.encode_message({"v": 1, "type": "hello", "mod": "wotban_bridge", "mod_version": "0.1.0"}))
            sock.sendall(protocol.encode_message(make_battle_start(roster_players())))
            report = service.wait_for_report(0, timeout=20.0)
            assert report is not None, "no battle report received"
            assert report["battle_id"] == "e2e-battle-1"
            assert report["matched_count"] == 2
            names = {hit["name"] for hit in report["hits"]}
            assert names == {"BadGhost", "RenamedGuy"}
            ghost = next(hit for hit in report["hits"] if hit["name"] == "BadGhost")
            assert ghost["ban"]["times"] == 3
            assert ghost["ban"]["permanent"] is True
            renamed = next(hit for hit in report["hits"] if hit["name"] == "RenamedGuy")
            assert "alias" in renamed["matched_by"]
            assert report["anonymous_count"] == 1
            assert report["index"]["records"] == 8
            # 3) 落盘结果可被「对局中」页面跨进程消费
            latest_file = Path(config.report_dir_resolved) / "latest_report.json"
            assert latest_file.is_file()
            latest = json.loads(latest_file.read_text(encoding="utf-8"))
            assert latest["report_sequence"] == report["report_sequence"]
            history_file = Path(config.report_dir_resolved) / "battle_reports.jsonl"
            assert len(history_file.read_text(encoding="utf-8").strip().splitlines()) >= 1
            # 4) 对局结束事件
            sock.sendall(protocol.encode_message({"v": 1, "type": "battle_end", "battle_id": "e2e-battle-1", "reason": "arena_gone"}))
            assert wait_until(lambda: service.last_battle_end() is not None)
            assert service.last_battle_end()["reason"] == "arena_gone"
            # 5) 订阅者收到事件
            assert "battle_report" in events
            # 6) 只读：库文件未被改动
            assert file_sha256(ban_db) == digest_before
        finally:
            sock.close()
    finally:
        service.stop()
    assert service.is_running is False


def test_service_second_instance_same_port_fails(ban_db: Path, tmp_path: Path):
    first = BridgeService(make_config(tmp_path, ban_db))
    assert first.start() is True
    try:
        second = BridgeService(make_config(tmp_path / "second", ban_db, port=first.bound_port))
        assert second.start() is False
        second.stop()
    finally:
        first.stop()


def test_service_handles_missing_db(tmp_path: Path):
    missing = tmp_path / "missing.db"
    config = make_config(tmp_path, missing)
    service = BridgeService(config)
    assert service.start() is True
    try:
        sock = socket.create_connection(("127.0.0.1", service.bound_port), timeout=5.0)
        try:
            sock.sendall(protocol.encode_message(make_battle_start(roster_players(), battle_id="missing-db")))
            assert wait_until(lambda: service.latest_report() is not None or service.last_battle_end() is not None, timeout=3.0) is False
        finally:
            sock.close()
    finally:
        service.stop()
