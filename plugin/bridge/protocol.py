# -*- coding: utf-8 -*-
"""桥接服务侧 JSON Lines 协议：解码、校验、日志摘要。

协议版本 v1（与 mod 侧 wotban_bridge/protocol.py 对应，字段契约见设计文档）。
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List

PROTOCOL_VERSION = 1

TYPE_HELLO = "hello"
TYPE_BATTLE_START = "battle_start"
TYPE_HEARTBEAT = "heartbeat"
TYPE_BATTLE_END = "battle_end"

SUPPORTED_TYPES = (TYPE_HELLO, TYPE_BATTLE_START, TYPE_HEARTBEAT, TYPE_BATTLE_END)
MAX_LINE_BYTES = 1 << 20


class ProtocolError(ValueError):
    """协议不合法（调用方应丢弃该行并记日志，不中断连接）。"""


def encode_message(payload: Dict[str, Any]) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")


class LineDecoder:
    """把 TCP 字节流切成完整的 JSON 行。"""

    def __init__(self, max_line_bytes: int = MAX_LINE_BYTES):
        self._buffer = bytearray()
        self._max_line = max_line_bytes

    def feed(self, chunk: bytes) -> List[bytes]:
        lines: List[bytes] = []
        if not chunk:
            return lines
        self._buffer.extend(chunk)
        while True:
            index = self._buffer.find(b"\n")
            if index < 0:
                break
            line = bytes(self._buffer[:index])
            del self._buffer[: index + 1]
            line = line.strip()
            if line:
                lines.append(line)
        if len(self._buffer) > self._max_line:
            self._buffer = bytearray()
            raise ProtocolError("line exceeds %d bytes" % self._max_line)
        return lines


def _as_text(value: Any, limit: int = 96) -> str:
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    text = text.strip()
    return text[:limit]


def _looks_like_object_repr(text: str) -> bool:
    """防御：旧版 mod 可能把对象 repr 当车名发上来（真机 2026-11-27 事故）。"""
    if not text:
        return False
    lowered = text.lower()
    if not text.startswith("<"):
        return False
    return ("object at 0x" in lowered) or lowered.startswith("<class ") or lowered.startswith("<items.")


def _clean_field(value: Any, limit: int = 96) -> str:
    text = _as_text(value, limit)
    return "" if _looks_like_object_repr(text) else text


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_bool(value: Any) -> bool:
    return bool(value)


def decode_message(line: bytes) -> Dict[str, Any]:
    """字节行 → 校验后的消息 dict；不合法抛 ProtocolError。"""
    try:
        data = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ProtocolError("invalid json: %r" % (exc,)) from exc
    if not isinstance(data, dict):
        raise ProtocolError("message is not an object")
    message = validate_message(data)
    return message


def validate_message(data: Dict[str, Any]) -> Dict[str, Any]:
    version = _as_int(data.get("v"), 0)
    if version != PROTOCOL_VERSION:
        raise ProtocolError("unsupported protocol version: %r" % (data.get("v"),))
    message_type = _as_text(data.get("type"), 32)
    if message_type not in SUPPORTED_TYPES:
        raise ProtocolError("unsupported message type: %r" % (message_type,))
    message: Dict[str, Any] = {
        "v": PROTOCOL_VERSION,
        "type": message_type,
        "ts": float(data.get("ts") or 0.0),
    }
    if message_type == TYPE_HELLO:
        message["mod"] = _as_text(data.get("mod"), 48)
        message["mod_version"] = _as_text(data.get("mod_version"), 24)
    elif message_type == TYPE_BATTLE_START:
        message["battle_id"] = _as_text(data.get("battle_id"), 64)
        message["map"] = _as_text(data.get("map"), 64)
        message["own_team"] = _as_int(data.get("own_team"), 0)
        players = data.get("players")
        if not isinstance(players, list):
            raise ProtocolError("battle_start.players must be a list")
        message["players"] = [_validate_player(item) for item in players if isinstance(item, dict)]
        declared = _as_int(data.get("vehicle_count"), 0)
        message["vehicle_count"] = declared if declared else len(message["players"])
    elif message_type == TYPE_HEARTBEAT:
        message["battle_id"] = _as_text(data.get("battle_id"), 64)
        message["seq"] = _as_int(data.get("seq"), 0)
    elif message_type == TYPE_BATTLE_END:
        message["battle_id"] = _as_text(data.get("battle_id"), 64)
        message["reason"] = _as_text(data.get("reason"), 32) or "unknown"
    return message


def _validate_player(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "vehicle_id": _as_int(raw.get("vehicle_id"), 0),
        "name": _clean_field(raw.get("name"), 64),
        "dbid": _as_int(raw.get("dbid"), 0),
        "team": _as_int(raw.get("team"), 0),
        "tank": _clean_field(raw.get("tank"), 64),
        "clan": _clean_field(raw.get("clan"), 32),
        "bot": _as_bool(raw.get("bot")),
        "anonymous": _as_bool(raw.get("anonymous")),
        "alive": _as_bool(raw.get("alive", True)),
    }


def summarize_message(message: Dict[str, Any]) -> str:
    """一行日志摘要（不含完整名册，避免日志膨胀）。"""
    message_type = message.get("type")
    if message_type == TYPE_BATTLE_START:
        return "battle_start battle_id=%s map=%s players=%d own_team=%s" % (
            message.get("battle_id"),
            message.get("map"),
            len(message.get("players", [])),
            message.get("own_team"),
        )
    if message_type == TYPE_BATTLE_END:
        return "battle_end battle_id=%s reason=%s" % (message.get("battle_id"), message.get("reason"))
    if message_type == TYPE_HELLO:
        return "hello mod=%s version=%s" % (message.get("mod"), message.get("mod_version"))
    return "heartbeat battle_id=%s seq=%s" % (message.get("battle_id"), message.get("seq"))


def iter_player_names(players: Iterable[Dict[str, Any]]) -> List[str]:
    return [player.get("name", "") for player in players]
