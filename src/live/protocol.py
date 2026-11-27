# -*- coding: utf-8 -*-
"""对局中实时桥接协议（JSON Lines v1，工具内嵌监听）。

协议契约见 ``wot-ban/plugin/docs/JSON协议-v1.md``（mod v0.1.1 起）：
一行一个 UTF-8 JSON 对象，类型 ``hello`` / ``battle_start`` / ``heartbeat`` / ``battle_end``；
本模块只做解码与校验，网络 I/O 在 ``server.py``，Qt 封装在 ``controller.py``。
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

PROTOCOL_VERSION = 1

TYPE_HELLO = "hello"
TYPE_BATTLE_START = "battle_start"
TYPE_HEARTBEAT = "heartbeat"
TYPE_BATTLE_END = "battle_end"

SUPPORTED_TYPES = (TYPE_HELLO, TYPE_BATTLE_START, TYPE_HEARTBEAT, TYPE_BATTLE_END)
MAX_LINE_BYTES = 1 << 20


class ProtocolError(ValueError):
    """协议不合法（调用方丢弃该行并继续监听，不中断连接）。"""


def encode_message(payload: Dict[str, Any]) -> bytes:
    """dict → 一行 UTF-8 字节（含换行；mock/测试用）。"""
    return (json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")


class LineDecoder:
    """TCP 字节流 → 完整 JSON 行。"""

    def __init__(self, max_line_bytes: int = MAX_LINE_BYTES) -> None:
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
            line = bytes(self._buffer[:index]).strip()
            del self._buffer[: index + 1]
            if line:
                lines.append(line)
        if len(self._buffer) > self._max_line:
            self._buffer = bytearray()
            raise ProtocolError("单行超过 %d 字节上限" % self._max_line)
        return lines


def _as_text(value: Any, limit: int = 96) -> str:
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    return text.strip()[:limit]


def _looks_like_object_repr(text: str) -> bool:
    """旧版 mod 可能把对象 repr 当字段发上来（真机 0.1.0 事故）；接收端一律清空。"""
    if not text or not text.startswith("<"):
        return False
    lowered = text.lower()
    return ("object at 0x" in lowered) or lowered.startswith("<class ") or lowered.startswith("<items.")


def _clean_text(value: Any, limit: int = 96) -> str:
    text = _as_text(value, limit)
    return "" if _looks_like_object_repr(text) else text


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    return bool(value)


def _validate_player(raw: Dict[str, Any]) -> Dict[str, Any]:
    dbid = _as_int(raw.get("dbid"), 0)
    return {
        "vehicle_id": _as_int(raw.get("vehicle_id"), 0),
        "name": _clean_text(raw.get("name"), 64),
        "dbid": dbid,
        "team": _as_int(raw.get("team"), 0),
        "tank": _clean_text(raw.get("tank"), 64),
        "clan": _clean_text(raw.get("clan"), 32),
        "bot": _as_bool(raw.get("bot")),
        "anonymous": _as_bool(raw.get("anonymous")) or dbid == 0,
        "alive": _as_bool(raw.get("alive", True), True),
    }


def validate_message(data: Dict[str, Any]) -> Dict[str, Any]:
    version = _as_int(data.get("v"), 0)
    if version != PROTOCOL_VERSION:
        raise ProtocolError("协议版本不支持：%r（工具支持 v%d）" % (data.get("v"), PROTOCOL_VERSION))
    message_type = _as_text(data.get("type"), 32)
    if message_type not in SUPPORTED_TYPES:
        raise ProtocolError("未知消息类型：%r" % (message_type,))
    message: Dict[str, Any] = {"v": PROTOCOL_VERSION, "type": message_type, "ts": float(data.get("ts") or 0.0)}
    if message_type == TYPE_HELLO:
        message["mod"] = _as_text(data.get("mod"), 48)
        message["mod_version"] = _as_text(data.get("mod_version"), 24)
    elif message_type == TYPE_BATTLE_START:
        message["battle_id"] = _as_text(data.get("battle_id"), 64)
        message["map"] = _as_text(data.get("map"), 64)
        message["own_team"] = _as_int(data.get("own_team"), 0)
        players = data.get("players")
        if not isinstance(players, list):
            raise ProtocolError("battle_start.players 必须是数组")
        normalized = []
        for item in players:
            if isinstance(item, dict):
                player = _validate_player(item)
                if player["name"] or player["dbid"]:
                    normalized.append(player)
        message["players"] = normalized[:64]
        message["vehicle_count"] = _as_int(data.get("vehicle_count"), 0) or len(message["players"])
    elif message_type == TYPE_HEARTBEAT:
        message["battle_id"] = _as_text(data.get("battle_id"), 64)
        message["seq"] = _as_int(data.get("seq"), 0)
    elif message_type == TYPE_BATTLE_END:
        message["battle_id"] = _as_text(data.get("battle_id"), 64)
        message["reason"] = _as_text(data.get("reason"), 32) or "unknown"
    return message


def decode_message(line: bytes) -> Dict[str, Any]:
    try:
        data = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ProtocolError("JSON 解析失败：%r" % (exc,)) from exc
    if not isinstance(data, dict):
        raise ProtocolError("消息必须是 JSON 对象")
    return validate_message(data)


def summarize_message(message: Dict[str, Any]) -> str:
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
