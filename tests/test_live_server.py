# -*- coding: utf-8 -*-
"""对局中监听服务测试（后台线程 TCP，真实 socket；不启游戏、不写游戏目录）。"""

import socket
import time

import pytest

from src.live import protocol
from src.live.server import DEFAULT_LIVE_PORT, LiveBattleServer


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


def send(sock, payload):
    sock.sendall(protocol.encode_message(payload))


@pytest.fixture()
def server():
    events = []
    instance = LiveBattleServer(port=free_port(), on_message=lambda kind, payload: events.append((kind, payload)))
    ok, message = instance.start()
    assert ok, message
    instance.events = events
    yield instance
    instance.stop()


def test_server_receives_battle_and_end(server):
    client = socket.create_connection(("127.0.0.1", server.port), timeout=5)
    try:
        send(client, {"v": 1, "type": "hello", "mod": "wotban_bridge", "mod_version": "0.1.1"})
        send(
            client,
            {
                "v": 1,
                "type": "battle_start",
                "battle_id": "live-1",
                "map": "费舍尔湾",
                "own_team": 2,
                "players": [
                    {"vehicle_id": 1, "name": "玩家甲", "dbid": 1, "team": 2, "tank": "E 100", "clan": "TST"},
                    {"vehicle_id": 2, "name": ":匿名玩家:", "dbid": 0, "team": 1, "anonymous": True},
                ],
                "vehicle_count": 2,
            },
        )
        assert wait_until(lambda: server.latest_battle() is not None)
        battle = server.latest_battle()
        assert battle["battle_id"] == "live-1" and battle["map"] == "费舍尔湾"
        assert len(battle["players"]) == 2 and battle["ended"] is False
        send(client, {"v": 1, "type": "heartbeat", "battle_id": "live-1", "seq": 1})
        send(client, {"v": 1, "type": "battle_end", "battle_id": "live-1", "reason": "arena_gone"})
        assert wait_until(lambda: (server.latest_battle() or {}).get("ended") is True)
        assert wait_until(lambda: any(kind == "battle_start" for kind, _ in server.events))
        assert any(kind == "battle_end" for kind, _ in server.events)
        assert server.latest_battle()["end_reason"] == "arena_gone"
    finally:
        client.close()


def test_server_tolerates_garbage_lines(server):
    client = socket.create_connection(("127.0.0.1", server.port), timeout=5)
    try:
        client.sendall(b"garbage\n")
        send(client, {"v": 99, "type": "hello"})
        send(client, {"v": 1, "type": "battle_start", "battle_id": "live-2", "players": [{"name": "A", "dbid": 2}]})
        assert wait_until(lambda: (server.latest_battle() or {}).get("battle_id") == "live-2")
    finally:
        client.close()


def test_server_port_conflict_returns_chinese_error():
    first = LiveBattleServer(port=free_port())
    ok, _ = first.start()
    assert ok
    try:
        second = LiveBattleServer(port=first.port)
        ok2, message = second.start()
        assert ok2 is False
        assert "端口" in message and str(first.port) in message
        assert "占用" in message
        second.stop()
    finally:
        first.stop()


def test_server_stop_and_restart():
    server = LiveBattleServer(port=free_port())
    ok, _ = server.start()
    assert ok and server.is_running
    server.stop()
    assert not server.is_running
    ok2, _ = server.start(free_port())
    assert ok2 and server.is_running
    server.stop()


def test_default_port_constant():
    assert DEFAULT_LIVE_PORT == 39301
