# -*- coding: utf-8 -*-
"""AppService.match_live_roster 测试（复用双档匹配 + aliases；临时库，不碰真实数据）。"""

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.app.service import AppService  # noqa: E402
from src.config import Config  # noqa: E402
from src.models import (  # noqa: E402
    LEVEL_NONE,
    LEVEL_RED,
    LEVEL_YELLOW,
    MATCH_TYPE_ID,
    MATCH_TYPE_NICKNAME,
    MATCH_TYPE_NONE,
)
from src.store import db  # noqa: E402


def make_service(tmp_path: Path) -> AppService:
    db_path = tmp_path / "live_test.db"
    connection = db.connect(str(db_path))
    try:
        rows = [
            ("2026-11-06", "LIVE_ID_HIT", "违规使用脚本", "永久", 1000000006),
            ("2024-03-27", "LIVE_NICK_HIT", "违规使用插件", "7天", None),
            ("2021-10-25", "LIVE_YELLOW", "违规使用脚本", "永久", None),
        ]
        for day, nickname, reason, duration, wgid in rows:
            connection.execute(
                "INSERT INTO bans(batch_day, source_type, nickname, reason, duration, ban_times, wgid) "
                "VALUES(?, 'csv', ?, ?, ?, 1, ?)",
                (day, nickname, reason, duration, wgid),
            )
        connection.commit()
    finally:
        connection.close()
    cfg = Config()
    cfg.db_path = db_path
    service = AppService(cfg=cfg, mock=False)
    return service


def test_match_live_roster_id_nickname_none(tmp_path):
    service = make_service(tmp_path)
    players = [
        {"vehicle_id": 1, "name": "LIVE_ID_HIT", "dbid": 1000000006, "team": 1, "tank": "E 100", "clan": "TST"},
        {"vehicle_id": 2, "name": "LIVE_NICK_HIT", "dbid": 7000000002, "team": 2, "tank": "T-62A", "clan": ""},
        {"vehicle_id": 3, "name": "LIVE_YELLOW", "dbid": 0, "team": 2, "tank": "", "clan": ""},
        {"vehicle_id": 4, "name": "路人玩家", "dbid": 7000000004, "team": 1, "tank": "M 40", "clan": ""},
    ]  # type: ignore[assignment]
    matched = service.match_live_roster(players)
    assert len(matched) == 4
    by_name = {item.nickname: item for item in matched}
    id_hit = by_name["LIVE_ID_HIT"]
    assert id_hit.match_type == MATCH_TYPE_ID
    assert id_hit.ban_count == 1 and id_hit.level == LEVEL_YELLOW
    assert id_hit.dbid == 1000000006
    assert id_hit.team == 1 and id_hit.tank == "E 100" and id_hit.clan_abbrev == "TST"
    assert id_hit.latest_ban_day == "2026-11-06"
    nick_hit = by_name["LIVE_NICK_HIT"]
    assert nick_hit.match_type == MATCH_TYPE_NICKNAME and nick_hit.level == LEVEL_YELLOW
    assert nick_hit.partial is False
    assert by_name["LIVE_YELLOW"].match_type == MATCH_TYPE_NICKNAME
    none_hit = by_name["路人玩家"]
    assert none_hit.match_type == MATCH_TYPE_NONE and none_hit.level == LEVEL_NONE and none_hit.ban_count == 0


def test_match_live_roster_alias_grouping(tmp_path):
    """aliases 表按 DBID 归并：对局昵称与名单昵称不同也可 ID 归集（沿用 matcher 口径）。"""
    service = make_service(tmp_path)
    service._thread_conn().execute(
        "INSERT INTO aliases(account_id, nickname) VALUES(?, ?)", (1000000006, "LIVE_ID_HIT")
    )
    service._thread_conn().commit()
    # 清掉本线程索引缓存，确保 aliases 后重建（索引本身不缓存 aliases，但保持干净）
    service._invalidate_cache()
    matched = service.match_live_roster([{"name": "LIVE_ID_HIT", "dbid": 1000000006, "team": 1}])
    assert matched[0].match_type == MATCH_TYPE_ID


def test_match_live_roster_mock_returns_empty(tmp_path):
    service = make_service(tmp_path)
    service._mock = True
    assert service.match_live_roster([{"name": "A", "dbid": 1}]) == []
