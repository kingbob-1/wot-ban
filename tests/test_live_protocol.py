# -*- coding: utf-8 -*-
"""对局中实时协议测试（JSON Lines v1 解码/校验/防御）。"""

import json

import pytest

from src.live import protocol


def test_encode_decode_battle_start_roundtrip():
    payload = {
        "v": 1,
        "type": "battle_start",
        "battle_id": "b-1",
        "map": "费舍尔湾",
        "own_team": 2,
        "players": [
            {"vehicle_id": 1, "name": "玩家甲", "dbid": 1000000003, "team": 2, "tank": "E 100", "clan": "TST"}
        ],
        "vehicle_count": 1,
    }
    line = protocol.encode_message(payload).strip()
    message = protocol.decode_message(line)
    assert message["type"] == protocol.TYPE_BATTLE_START
    assert message["battle_id"] == "b-1" and message["own_team"] == 2
    player = message["players"][0]
    assert player["name"] == "玩家甲" and player["dbid"] == 1000000003 and player["tank"] == "E 100"


def test_line_decoder_split_chunks_and_empty_lines():
    decoder = protocol.LineDecoder()
    assert decoder.feed(b'{"v":1,"type":"hello","mod":') == []
    lines = decoder.feed(b'"wotban_bridge","mod_version":"0.1.1"}\n\n{"v":1,')
    assert len(lines) == 1
    assert json.loads(lines[0].decode("utf-8"))["type"] == "hello"
    lines = decoder.feed(b'"type":"battle_end","battle_id":"b","reason":"fini"}\n')
    assert len(lines) == 1


def test_line_decoder_oversize_raises():
    decoder = protocol.LineDecoder(max_line_bytes=16)
    with pytest.raises(protocol.ProtocolError):
        decoder.feed(b"0123456789abcdefghij")


@pytest.mark.parametrize(
    "raw",
    [
        b"not-json",
        b"[]",
        b'{"v":2,"type":"hello"}',
        b'{"v":1,"type":"unknown"}',
        b'{"v":1,"type":"battle_start","players":"bad"}',
    ],
)
def test_decode_invalid_raises(raw):
    with pytest.raises(protocol.ProtocolError):
        protocol.decode_message(raw)


def test_battle_start_sanitize_and_repr_defense():
    raw = protocol.encode_message(
        {
            "v": 1,
            "type": "battle_start",
            "battle_id": "b-2",
            "players": [
                {"name": "旧版", "dbid": 1, "tank": "<items.vehicles.VehicleType object at 0x0000000164A27C78>"},
                {"name": "<items.vehicles.Player object at 0x1234>", "dbid": 2},
                {"name": "", "dbid": 0},
                "not-a-dict",
            ],
        }
    ).strip()
    message = protocol.decode_message(raw)
    players = message["players"]
    assert len(players) == 2  # 空名 + 0 ID 被丢弃，非 dict 被丢弃
    assert players[0]["tank"] == ""  # 对象 repr 被清空
    assert players[1]["name"] == ""
    assert players[1]["anonymous"] is False  # dbid=2 有账号 ID → 非匿名


def test_battle_end_and_heartbeat():
    end = protocol.decode_message(
        protocol.encode_message({"v": 1, "type": "battle_end", "battle_id": "b-3", "reason": "arena_gone"}).strip()
    )
    assert end["reason"] == "arena_gone"
    beat = protocol.decode_message(
        protocol.encode_message({"v": 1, "type": "heartbeat", "battle_id": "b-3", "seq": 7}).strip()
    )
    assert beat["seq"] == 7
    assert "heartbeat" in protocol.summarize_message(beat)
