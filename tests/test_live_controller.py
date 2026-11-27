# -*- coding: utf-8 -*-
"""LiveBattleController 契约测试（信号/方法/状态；不依赖 Qt 事件循环）。"""

import socket
import time

import pytest
from PySide6.QtCore import Qt

from src.live import LiveBattleController, protocol


def free_port() -> int:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def wait_until(predicate, timeout=5.0, interval=0.05):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def test_controller_contract_full_flow():
    events = {"started": [], "ended": [], "status": []}
    controller = LiveBattleController()
    direct = Qt.ConnectionType.DirectConnection
    controller.battle_started.connect(lambda payload: events["started"].append(payload), direct)
    controller.battle_ended.connect(lambda payload: events["ended"].append(payload), direct)
    controller.status_changed.connect(lambda text: events["status"].append(text), direct)

    assert controller.is_running() is False
    assert controller.latest_battle() is None
    assert controller.start(free_port()) is True
    assert controller.is_running() is True
    assert controller.status() == "listening:%d" % controller.port
    assert events["status"][-1] == "listening:%d" % controller.port
    # 幂等
    assert controller.start() is True

    client = socket.create_connection(("127.0.0.1", controller.port), timeout=5)
    try:
        client.sendall(
            protocol.encode_message(
                {
                    "v": 1,
                    "type": "battle_start",
                    "battle_id": "ctl-1",
                    "map": "锡默尔斯多夫",
                    "own_team": 1,
                    "players": [{"name": "玩家乙", "dbid": 5, "team": 1, "tank": "T-62A"}],
                    "vehicle_count": 1,
                }
            )
        )
        assert wait_until(lambda: bool(events["started"]))
        battle = controller.latest_battle()
        assert battle["battle_id"] == "ctl-1" and battle["players"][0]["name"] == "玩家乙"
        client.sendall(
            protocol.encode_message({"v": 1, "type": "battle_end", "battle_id": "ctl-1", "reason": "mock_end"})
        )
        assert wait_until(lambda: bool(events["ended"]))
        assert events["ended"][-1]["reason"] == "mock_end"
        assert controller.latest_battle()["ended"] is True
    finally:
        client.close()
    controller.stop()
    assert controller.is_running() is False
    assert controller.status() == "stopped"
    assert events["status"][-1] == "stopped"


def test_controller_port_conflict_status_is_chinese():
    first = LiveBattleController()
    second = LiveBattleController()
    port = free_port()
    statuses = []
    second.status_changed.connect(lambda text: statuses.append(text), Qt.ConnectionType.DirectConnection)
    assert first.start(port) is True
    try:
        assert second.start(port) is False
        assert statuses and statuses[-1].startswith("error:")
        assert "端口" in statuses[-1]
        assert second.is_running() is False
    finally:
        first.stop()
        second.stop()


def test_controller_latest_battle_is_copy():
    controller = LiveBattleController()
    assert controller.start(free_port()) is True
    client = socket.create_connection(("127.0.0.1", controller.port), timeout=5)
    try:
        client.sendall(
            protocol.encode_message(
                {"v": 1, "type": "battle_start", "battle_id": "copy-1", "players": [{"name": "A", "dbid": 1}]}
            )
        )
        assert wait_until(lambda: controller.latest_battle() is not None)
        battle = controller.latest_battle()
        battle["players"].append({"name": "HACK"})
        assert len(controller.latest_battle()["players"]) == 1
    finally:
        client.close()
        controller.stop()
