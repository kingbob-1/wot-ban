# -*- coding: utf-8 -*-
"""对局中监听服务测试（后台线程 TCP，真实 socket；不启游戏、不写游戏目录）。

除原有「收消息 / 容错 / 端口 / 停止」外，新增**回环 token 鉴权**（协议 v2）用例：
伪造 token 必须被拒、v2 缺 token 必须被拒、老插件 v1 必须显式降级（不是静默放行）。
"""

import json
import socket
import time

import pytest

from src.live import protocol
from src.live.server import DEFAULT_LIVE_PORT, EVENT_AUTH_REJECTED, EVENT_AUTH_WARNING, LiveBattleServer

TOKEN = "0123456789abcdef0123456789abcdef"
WRONG_TOKEN = "ffffffffffffffffffffffffffffffff"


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


def battle_payload(**overrides):
    payload = {
        "v": 2,
        "type": "battle_start",
        "battle_id": "live-auth",
        "map": "费舍尔湾",
        "own_team": 2,
        "players": [{"vehicle_id": 1, "name": "玩家甲", "dbid": 1, "team": 2}],
        "vehicle_count": 1,
        "token": TOKEN,
    }
    payload.update(overrides)
    return payload


# 测试卫生（2026-12-01 修）：默认 token provider 会去读**真实游戏目录**里的
# `mods\<版本>\wotban_bridge.token`。本机装过插件后，这个文件就存在了 ⇒「服务端没有 token」
# 这类用例会因为机器状态而红（实测 22:59 插件装好、之后 test_server_without_token_marks_no_auth_on_v2
# 开始失败）。凡是要验证「无 token」的用例，一律注入确定的空 provider，不读机器上的游戏目录。
def _no_token_provider():
    return ""


@pytest.fixture()
def server():
    events = []
    instance = LiveBattleServer(
        port=free_port(),
        token_provider=_no_token_provider,
        on_message=lambda kind, payload: events.append((kind, payload)),
    )
    ok, message = instance.start()
    assert ok, message
    instance.events = events
    yield instance
    instance.stop()


# ============================================================ 原有：收发 / 容错 / 生命周期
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


# ============================================================ 鉴权：放行
def test_server_accepts_valid_token_battle():
    """带正确 token 的 v2 消息必须正常进入业务链路（不能把鉴权做成"全拦"）。"""
    events = []
    instance = LiveBattleServer(
        port=free_port(), token=TOKEN, on_message=lambda kind, payload: events.append((kind, payload))
    )
    ok, message = instance.start()
    assert ok, message
    try:
        client = socket.create_connection(("127.0.0.1", instance.port), timeout=5)
        try:
            send(client, battle_payload())
            assert wait_until(lambda: instance.latest_battle() is not None)
            assert instance.latest_battle()["battle_id"] == "live-auth"
            assert instance.auth_mode() == protocol.AUTH_MODE_TOKEN
            assert instance.stats()["auth"]["accepted"] == 1
            assert instance.stats()["auth"]["rejected"] == 0
        finally:
            client.close()
    finally:
        instance.stop()


# ============================================================ 鉴权：拒绝（关键判据）
def test_server_rejects_forged_token():
    """**关键用例**：伪造 token 的名册必须被丢在地上、不进业务链路。

    弄红：把 ``src/live/protocol.py::tokens_equal`` 里的 ``hmac.compare_digest`` 改成恒 ``True``
    （或 ``verify_auth`` 的 mismatch 分支返回 ``ok=True``）⇒ 本条 ``latest_battle() is None``
    断言必红。
    """
    events = []
    instance = LiveBattleServer(
        port=free_port(), token=TOKEN, on_message=lambda kind, payload: events.append((kind, payload))
    )
    ok, message = instance.start()
    assert ok, message
    try:
        client = socket.create_connection(("127.0.0.1", instance.port), timeout=5)
        try:
            send(client, battle_payload(token=WRONG_TOKEN))
            assert wait_until(lambda: instance.stats()["auth"]["rejected"] == 1)
            time.sleep(0.2)  # 给业务链路留出「万一被放行」的窗口，让断言真的来得及红
            assert instance.latest_battle() is None
            assert not any(kind == "battle_start" for kind, _ in events)
            assert any(kind == EVENT_AUTH_REJECTED for kind, _ in events)
            rejected = [payload for kind, payload in events if kind == EVENT_AUTH_REJECTED][0]
            assert rejected["reason"] == protocol.AUTH_REJECT_MISMATCH
        finally:
            client.close()
    finally:
        instance.stop()


def test_server_rejects_v2_without_token():
    """v2 却没 token ⇒ 拒绝（老插件应当发 v1，发 v2 就必须自证身份）。"""
    instance = LiveBattleServer(port=free_port(), token=TOKEN)
    ok, message = instance.start()
    assert ok, message
    try:
        client = socket.create_connection(("127.0.0.1", instance.port), timeout=5)
        try:
            payload = battle_payload()
            payload.pop("token")
            send(client, payload)
            assert wait_until(lambda: instance.stats()["auth"]["rejected"] == 1)
            time.sleep(0.2)
            assert instance.latest_battle() is None
            assert instance.stats()["auth"]["last_reject"] == protocol.AUTH_REJECT_MISSING
        finally:
            client.close()
    finally:
        instance.stop()


# ============================================================ 鉴权：降级（不许静默）
def test_server_legacy_v1_is_accepted_but_marked_no_auth(server):
    """老插件（v1，无 token）：放行 + **必须**标「无鉴权模式」并发出告警事件。"""
    client = socket.create_connection(("127.0.0.1", server.port), timeout=5)
    try:
        send(client, {"v": 1, "type": "battle_start", "battle_id": "live-legacy",
                      "players": [{"name": "旧插件", "dbid": 7}]})
        assert wait_until(lambda: (server.latest_battle() or {}).get("battle_id") == "live-legacy")
        assert server.auth_mode() == protocol.AUTH_MODE_NO_AUTH
        assert "无鉴权" in server.auth_note()
        assert any(kind == EVENT_AUTH_WARNING for kind, _ in server.events)
        warning = [payload for kind, payload in server.events if kind == EVENT_AUTH_WARNING][0]
        assert warning["reason"] == protocol.AUTH_OK_LEGACY
    finally:
        client.close()


def test_server_without_token_marks_no_auth_on_v2(server):
    """服务端没有 token（未装插件 / 删了 token 文件）：v2 也放行，但状态必须是无鉴权。"""
    client = socket.create_connection(("127.0.0.1", server.port), timeout=5)
    try:
        send(client, battle_payload())
        assert wait_until(lambda: (server.latest_battle() or {}).get("battle_id") == "live-auth")
        assert server.auth_mode() == protocol.AUTH_MODE_NO_AUTH
        assert server.token_present() is False
        assert server.stats()["auth"]["rejected"] == 0
        assert server.stats()["auth"]["accepted"] == 1
        warning = [payload for kind, payload in server.events if kind == EVENT_AUTH_WARNING][0]
        assert warning["reason"] == protocol.AUTH_OK_SERVER_NO_TOKEN
    finally:
        client.close()


def test_server_uses_token_provider():
    """token 由 provider 提供（默认 provider 走 plugin_install；这里注入假 provider 便于验证）。"""
    calls = []

    def provider():
        calls.append(1)
        return TOKEN

    instance = LiveBattleServer(port=free_port(), token_provider=provider)
    ok, message = instance.start()
    assert ok, message
    try:
        client = socket.create_connection(("127.0.0.1", instance.port), timeout=5)
        try:
            send(client, battle_payload())
            assert wait_until(lambda: instance.latest_battle() is not None)
            assert instance.auth_mode() == protocol.AUTH_MODE_TOKEN
            assert calls, "启动/连接时必须调用 token provider"
        finally:
            client.close()
    finally:
        instance.stop()


def test_server_provider_failure_degrades_without_crash():
    """provider 抛异常 ⇒ 按无 token 降级（监听不能因为读 token 失败而崩）。"""

    def broken_provider():
        raise OSError("模拟 token 文件不可读")

    instance = LiveBattleServer(port=free_port(), token_provider=broken_provider)
    ok, message = instance.start()
    assert ok, message
    try:
        assert instance.token_present() is False
        assert instance.auth_mode() in (protocol.AUTH_MODE_NO_AUTH, protocol.AUTH_MODE_UNKNOWN)
    finally:
        instance.stop()


def test_server_never_leaks_token_in_stats():
    """``stats()`` 只报「有没有 token」，绝不能把 token 本身吐到界面/日志里。"""
    instance = LiveBattleServer(port=free_port(), token=TOKEN)
    ok, message = instance.start()
    assert ok, message
    try:
        dumped = json.dumps(instance.stats(), ensure_ascii=False, default=str)
        assert TOKEN not in dumped
        assert instance.stats()["auth"]["token_present"] is True
        assert instance.stats()["auth"]["protocol_version"] == protocol.PROTOCOL_VERSION
    finally:
        instance.stop()
