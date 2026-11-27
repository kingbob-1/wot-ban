# -*- coding: utf-8 -*-
"""JSON Lines 协议解码/校验测试。"""

from __future__ import annotations

import json

import pytest

from bridge import protocol


def test_encode_decode_hello_roundtrip():
    payload = {"v": 1, "type": "hello", "mod": "wotban_bridge", "mod_version": "0.1.0", "ts": 1.5}
    encoded = protocol.encode_message(payload)
    assert encoded.endswith(b"\n")
    decoded = protocol.decode_message(encoded.strip())
    assert decoded["type"] == "hello"
    assert decoded["mod_version"] == "0.1.0"
    assert decoded["v"] == 1


def test_line_decoder_split_chunks():
    decoder = protocol.LineDecoder()
    lines = decoder.feed(b'{"v":1,"type":"hello","mod":')
    assert lines == []
    lines = decoder.feed(b'"x","mod_version":"1"}\n{"v":1,"type":')
    assert len(lines) == 1
    assert json.loads(lines[0].decode("utf-8"))["type"] == "hello"
    lines = decoder.feed(b'"heartbeat","battle_id":"b1","seq":2}\n')
    assert len(lines) == 1
    assert json.loads(lines[0].decode("utf-8"))["type"] == "heartbeat"


def test_line_decoder_skips_empty_lines():
    decoder = protocol.LineDecoder()
    assert decoder.feed(b"\n\r\n") == []


def test_line_decoder_oversize_raises():
    decoder = protocol.LineDecoder(max_line_bytes=8)
    with pytest.raises(protocol.ProtocolError):
        decoder.feed(b"0123456789")


@pytest.mark.parametrize(
    "raw",
    [
        b"not json",
        b"[]",
        b'{"v":2,"type":"hello"}',
        b'{"v":1,"type":"unknown"}',
        b'{"v":1,"type":"battle_start","players":"bad"}',
    ],
)
def test_decode_invalid_raises(raw):
    with pytest.raises(protocol.ProtocolError):
        protocol.decode_message(raw)


def test_battle_start_player_sanitize():
    raw = json.dumps(
        {
            "v": 1,
            "type": "battle_start",
            "battle_id": "b-1",
            "map": "map_x",
            "own_team": 1,
            "players": [
                {"vehicle_id": "12", "name": "  Player " + "x" * 200, "dbid": "abc", "team": "2", "tank": 5},
                "not-a-dict",
            ],
        }
    ).encode("utf-8")
    message = protocol.decode_message(raw)
    assert message["battle_id"] == "b-1"
    assert message["own_team"] == 1
    assert len(message["players"]) == 1
    player = message["players"][0]
    assert player["vehicle_id"] == 12
    assert player["dbid"] == 0
    assert player["team"] == 2
    assert player["tank"] == "5"
    assert len(player["name"]) == 64
    assert message["vehicle_count"] == 1


def test_battle_end_and_summary():
    encoded = protocol.encode_message({"v": 1, "type": "battle_end", "battle_id": "b-9", "reason": "arena_gone"})
    message = protocol.decode_message(encoded.strip())
    assert message["reason"] == "arena_gone"
    summary = protocol.summarize_message(message)
    assert "battle_end" in summary and "arena_gone" in summary
