# -*- coding: utf-8 -*-
"""pytest 公共 fixture / 路径设置。"""

from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

import pytest

# 单测禁止写用户数据目录：关闭 mod 自有文件日志（游戏内默认开启，见 mod README）。
os.environ.setdefault("WOTBAN_BRIDGE_LOG_FILE", "0")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MOD_CLIENT_DIR = PROJECT_ROOT / "mod" / "wotban_bridge" / "src" / "res" / "scripts" / "client"
for path in (str(PROJECT_ROOT), str(MOD_CLIENT_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

# 测试用最小库结构与数据：独立手写（不 import 生产建表逻辑），保证期望值独立于实现。
SCHEMA_SQL = """
CREATE TABLE bans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_day TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'csv',
    source_url TEXT,
    nickname TEXT NOT NULL,
    reason TEXT,
    duration TEXT,
    ban_times INTEGER NOT NULL DEFAULT 1,
    wgid INTEGER,
    raw_sheet TEXT,
    raw_nickname TEXT,
    fetched_at TEXT,
    credibility TEXT
);
CREATE TABLE aliases (
    account_id INTEGER NOT NULL,
    nickname TEXT NOT NULL,
    first_seen TEXT,
    last_seen TEXT,
    source TEXT,
    PRIMARY KEY (account_id, nickname)
);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT);
"""

BAN_ROWS = [
    # (batch_day, nickname, reason, duration, ban_times, wgid)
    ("2026-10-21", "BadGhost", "使用违规插件", "永久", 2, 555001),
    ("2026-11-06", "badghost", "使用脚本", "7天", 1, None),
    ("2024-01-30", "MojibakeGuy", "插件违规", "姘镐箙", 1, None),
    ("2026-04-08", "AliasMan", "挂机脚本", "第1次封禁", 1, None),
    ("2025-05-07", "OldName", "违规插件", "永久封禁", 1, 888001),
    ("2026-01-20", "MultiBanner", "使用违规插件", "永久", 1, None),
    ("2026-02-09", "MultiBanner", "使用违规插件", "永久封禁", 2, None),
    ("2026-03-20", "HonestPlayer", "", "", 1, None),
]

META_ROWS = [
    ("record_count", "8"),
    ("latest_day", '"2026-11-06"'),
    ("last_update_at", '"2026-11-23T18:07:57+08:00"'),
]

ALIAS_ROWS = [
    (777001, "AliasMan"),
    (777001, "OldAliasName"),
]


def create_ban_db(path: Path) -> Path:
    connection = sqlite3.connect(str(path))
    try:
        connection.executescript(SCHEMA_SQL)
        connection.executemany(
            "INSERT INTO bans(batch_day, nickname, reason, duration, ban_times, wgid) VALUES (?,?,?,?,?,?)",
            BAN_ROWS,
        )
        connection.executemany("INSERT INTO aliases(account_id, nickname) VALUES (?,?)", ALIAS_ROWS)
        connection.executemany("INSERT INTO meta(key, value) VALUES (?,?)", META_ROWS)
        connection.commit()
    finally:
        connection.close()
    return path


@pytest.fixture()
def ban_db(tmp_path: Path) -> Path:
    return create_ban_db(tmp_path / "test_wotban.db")
