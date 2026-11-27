# -*- coding: utf-8 -*-
"""名单匹配 / 归一化 / 只读性测试（独立测试库，期望值手写）。"""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path

import pytest

from bridge.lookup import BanIndex, classify_duration, normalize_name, repair_mojibake


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_players() -> list:
    return [
        {"vehicle_id": 1, "name": "BadGhost", "dbid": 1001, "team": 1, "tank": "tank_a", "clan": "TST"},
        {"vehicle_id": 2, "name": "RenamedGuy", "dbid": 777001, "team": 2, "tank": "tank_b", "clan": ""},
        {"vehicle_id": 3, "name": "NewNick", "dbid": 888001, "team": 2, "tank": "tank_c", "clan": ""},
        {"vehicle_id": 4, "name": "HonestPlayer2", "dbid": 1004, "team": 1, "tank": "tank_d", "clan": ""},
        {"vehicle_id": 5, "name": ":匿名玩家:", "dbid": 0, "team": 1, "tank": "tank_e", "clan": "", "anonymous": True},
        {"vehicle_id": 6, "name": "MojibakeGuy", "dbid": 1006, "team": 2, "tank": "tank_f", "clan": ""},
        {"vehicle_id": 7, "name": "BADGHOST", "dbid": 0, "team": 1, "tank": "tank_g", "clan": ""},
    ]


def test_normalize_name_basic():
    assert normalize_name("BadGhost") == "badghost"
    assert normalize_name("  Bad Ghost  ") == "bad ghost"
    assert normalize_name("ＢadGhost") == "badghost"  # NFKC 全角
    assert normalize_name("Bad\u200bGhost") == "badghost"  # 零宽字符
    assert normalize_name(None) == ""


def test_repair_mojibake():
    assert repair_mojibake("姘镐箙") == "永久"
    assert repair_mojibake("永久") == "永久"
    assert repair_mojibake("7天") == "7天"
    assert repair_mojibake("") == ""


def test_classify_duration():
    assert classify_duration("永久")["permanent"] is True
    assert classify_duration("永久封禁")["permanent"] is True
    assert classify_duration("姘镐箙")["permanent"] is True
    assert classify_duration("7天")["kind"] == "7d"
    assert classify_duration("第1次封禁")["kind"] == "strike_1"
    assert classify_duration("")["kind"] == "unknown"


def test_lookup_exact_and_counts(ban_db: Path):
    index = BanIndex(str(ban_db))
    report = index.lookup(make_players())
    assert report["players_total"] == 7
    # BadGhost / BADGHOST（大小写不敏感同一人）/ RenamedGuy(alias) / NewNick(wgid) / MojibakeGuy
    assert report["matched_count"] == 5
    by_name = {hit["name"]: hit for hit in report["hits"]}
    assert "HonestPlayer2" not in by_name
    ghost = by_name["BadGhost"]
    assert ghost["ban"]["records"] == 2
    assert ghost["ban"]["times"] == 3
    assert ghost["ban"]["permanent"] is True
    assert ghost["ban"]["latest_day"] == "2026-11-06"
    assert ghost["matched_by"] == ["nickname"]
    assert ghost["confidence"] == "medium"
    # 大小写不敏感：BADGHOST 命中同一摘要
    assert by_name["BADGHOST"]["ban"]["times"] == 3
    # 乱码 duration 被修复并识别为永久
    mojibake = by_name["MojibakeGuy"]
    assert mojibake["ban"]["latest_duration"] == "永久"
    assert mojibake["ban"]["permanent"] is True
    # 永久记录排在前面
    assert report["hits"][0]["ban"]["permanent"] is True


def test_lookup_alias_and_wgid(ban_db: Path):
    index = BanIndex(str(ban_db))
    report = index.lookup(make_players())
    by_name = {hit["name"]: hit for hit in report["hits"]}
    alias_hit = by_name["RenamedGuy"]
    assert "alias" in alias_hit["matched_by"]
    assert alias_hit["confidence"] == "high"
    assert alias_hit["ban"]["display_name"] == "AliasMan"
    wgid_hit = by_name["NewNick"]
    assert "dbid" in wgid_hit["matched_by"]
    assert wgid_hit["ban"]["permanent"] is True


def test_snapshot(ban_db: Path):
    index = BanIndex(str(ban_db))
    index.ensure_fresh(force=True)
    snapshot = index.snapshot()
    assert snapshot["records"] == 8
    assert snapshot["latest_batch_day"] == "2026-11-06"
    assert snapshot["wgid_rows"] == 2
    assert snapshot["load_seconds"] >= 0.0


def test_reload_after_db_change(ban_db: Path):
    index = BanIndex(str(ban_db))
    index.ensure_fresh(force=True)
    before = index.snapshot()["records"]
    connection = sqlite3.connect(str(ban_db))
    try:
        connection.execute(
            "INSERT INTO bans(batch_day, nickname, reason, duration, ban_times) VALUES (?,?,?,?,?)",
            ("2026-11-06", "FreshBanned", "违规插件", "永久", 1),
        )
        connection.commit()
    finally:
        connection.close()
    # 文件 mtime/size 变化应触发重建
    assert index.ensure_fresh() is True
    assert index.snapshot()["records"] == before + 1
    report = index.lookup([{"vehicle_id": 9, "name": "FreshBanned", "dbid": 0, "team": 1}])
    assert report["matched_count"] == 1


def test_lookup_is_readonly(ban_db: Path):
    digest_before = file_sha256(ban_db)
    index = BanIndex(str(ban_db))
    index.lookup(make_players())
    index.lookup([{"name": "MultiBanner", "dbid": 0}])
    assert file_sha256(ban_db) == digest_before


def test_missing_db_raises(tmp_path: Path):
    index = BanIndex(str(tmp_path / "not_exists.db"))
    with pytest.raises(FileNotFoundError):
        index.ensure_fresh(force=True)


def test_lookup_empty_roster(ban_db: Path):
    index = BanIndex(str(ban_db))
    report = index.lookup([])
    assert report["matched_count"] == 0
    assert report["players_total"] == 0
