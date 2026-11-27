# -*- coding: utf-8 -*-
"""对局中名册数据转换：协议 player dict → 战局 dict / 匹配用玩家对象。

- ``battle_from_message``：给 UI（T21）的稳定结构 ``{battle_id, map, own_team, players, received_at}``；
- ``to_match_players``：转成 ``models.ReplayPlayer``，供 ``AppService.match_live_roster`` /
  ``src.match.matcher`` 复用录像同一套双档匹配（不抓伤害/战绩，battle 数据字段保持默认）。
"""

from __future__ import annotations

import time
from typing import Any, Dict, Iterable, List

try:
    from .. import models
except ImportError:  # 直接以脚本方式运行时兜底
    from src import models


def battle_from_message(message: Dict[str, Any]) -> Dict[str, Any]:
    """校验后的 ``battle_start`` 消息 → 供 UI 消费的战局 dict（字段只增不改名）。"""
    players = list(message.get("players") or [])
    return {
        "battle_id": message.get("battle_id", ""),
        "map": message.get("map", ""),
        "own_team": int(message.get("own_team") or 0),
        "players": players,
        "vehicle_count": len(players),
        "received_at": time.time(),
        "ended": False,
    }


def to_match_players(players: Iterable[Dict[str, Any]]) -> List[Any]:
    """协议 player dict → ``models.ReplayPlayer``（matcher 所需字段）。"""
    result = []
    for raw in players or []:
        if not isinstance(raw, dict):
            continue
        dbid = raw.get("dbid") or 0
        try:
            dbid_value = int(dbid) or None
        except (TypeError, ValueError):
            dbid_value = None
        result.append(
            models.ReplayPlayer(
                nickname=raw.get("name") or None,
                dbid=dbid_value,
                clan_abbrev=raw.get("clan") or None,
                clan_id=None,
                team=raw.get("team") or None,
                tank=raw.get("tank") or None,
            )
        )
    return result


def summarize_battle(battle: Dict[str, Any]) -> Dict[str, Any]:
    """战局摘要（UI 顶栏 / 日志用）：人数、匿名数、机器人。"""
    players = list((battle or {}).get("players") or [])
    return {
        "battle_id": (battle or {}).get("battle_id", ""),
        "map": (battle or {}).get("map", ""),
        "players_total": len(players),
        "anonymous_count": sum(1 for player in players if player.get("anonymous")),
        "bot_count": sum(1 for player in players if player.get("bot")),
    }
