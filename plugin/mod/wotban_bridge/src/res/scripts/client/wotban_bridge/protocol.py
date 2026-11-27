# -*- coding: utf-8 -*-
"""JSON Lines 协议：模组 → 本机桥接服务（127.0.0.1 TCP）。

协议版本 v1，一行一个 UTF-8 JSON 对象，以 \\n 结尾。字段约定见项目
docs/设计文档-对局封禁标识插件.md「JSON 协议」一节。此模块只做消息构造与编码，
不做网络 I/O（网络见 client.py）。
"""

from __future__ import absolute_import

import json
import time

TYPE_HELLO = "hello"
TYPE_BATTLE_START = "battle_start"
TYPE_HEARTBEAT = "heartbeat"
TYPE_BATTLE_END = "battle_end"

_TEXT_MAX = 96


def to_text(value, default=u""):
    """把任意值转成 unicode 文本；py2 的 str/unicode 与 py3 的 str/bytes 都兼容。"""
    if value is None:
        return default
    try:
        if isinstance(value, bytes):
            for encoding in ("utf-8", "gbk"):
                try:
                    return value.decode(encoding)
                except UnicodeDecodeError:
                    continue
            return value.decode("utf-8", "replace")
        if not isinstance(value, str):
            value = str(value)
        return value
    except Exception:
        return default


def clean_text(value, limit=_TEXT_MAX, default=u""):
    """去空白、截断的短文本字段。"""
    text = to_text(value, default)
    text = text.strip()
    if len(text) > limit:
        text = text[:limit]
    return text


def clean_int(value, default=0):
    """把值转成 int；失败返回 default。"""
    try:
        return int(value)
    except Exception:
        return default


def clean_bool(value, default=False):
    try:
        return bool(value)
    except Exception:
        return default


def looks_like_object_repr(text):
    """对象 repr 防御：真机事故里 tank 被写成 `<items.vehicles.VehicleType object at 0x...>`。"""
    if not text:
        return False
    lowered = text.lower()
    if not text.startswith(u"<"):
        return False
    return (u"object at 0x" in lowered) or lowered.startswith(u"<class ") or lowered.startswith(u"<items.")


def clean_field(value, limit=_TEXT_MAX, default=u""):
    """清洗普通文本字段，并拒绝对象 repr（绝不把对象 repr 写进协议）。"""
    text = clean_text(value, limit, default)
    if looks_like_object_repr(text):
        return default
    return text


def sanitize_player(raw):
    """把名册里的一名玩家压成协议允许的纯 JSON 基础类型。"""
    return {
        "vehicle_id": clean_int(raw.get("vehicle_id"), 0),
        "name": clean_field(raw.get("name")),
        "dbid": clean_int(raw.get("dbid"), 0),
        "team": clean_int(raw.get("team"), 0),
        "tank": clean_field(raw.get("tank")),
        "clan": clean_field(raw.get("clan"), 32),
        "bot": clean_bool(raw.get("bot")),
        "anonymous": clean_bool(raw.get("anonymous")),
        "alive": clean_bool(raw.get("alive")),
    }


def build_hello(config):
    return {
        "v": config.PROTOCOL_VERSION,
        "type": TYPE_HELLO,
        "mod": config.MOD_NAME,
        "mod_version": config.MOD_VERSION,
        "ts": round(time.time(), 3),
    }


def build_battle_start(config, battle):
    players = []
    for raw in battle.get("players", []):
        try:
            players.append(sanitize_player(raw))
        except Exception:
            continue
    return {
        "v": config.PROTOCOL_VERSION,
        "type": TYPE_BATTLE_START,
        "battle_id": clean_text(battle.get("battle_id"), 64),
        "map": clean_text(battle.get("map")),
        "own_team": clean_int(battle.get("own_team"), 0),
        "vehicle_count": len(players),
        "players": players,
        "ts": round(time.time(), 3),
    }


def build_heartbeat(config, battle_id, seq):
    return {
        "v": config.PROTOCOL_VERSION,
        "type": TYPE_HEARTBEAT,
        "battle_id": clean_text(battle_id, 64),
        "seq": clean_int(seq, 0),
        "ts": round(time.time(), 3),
    }


def build_battle_end(config, battle_id, reason):
    return {
        "v": config.PROTOCOL_VERSION,
        "type": TYPE_BATTLE_END,
        "battle_id": clean_text(battle_id, 64),
        "reason": clean_text(reason, 32),
        "ts": round(time.time(), 3),
    }


def encode_line(payload):
    """dict → 一行 UTF-8 字节（含换行符）。"""
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    if not isinstance(text, bytes):
        text = text.encode("utf-8")
    return text + b"\n"
