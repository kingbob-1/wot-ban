# -*- coding: utf-8 -*-
"""T6 军团档案后端测试：官方 API 客户端 / DB 缓存 TTL / 成员命中统计 / service 降级。

覆盖（对齐 task-6）：
- ClanClient：回包解析、无代理 GET 头、超时 10s、application_id=demo、HTTP 403/429 中文降级、
  网络错误最多重试 1 次、相邻请求 ≥2s 限流、非法 clan_id / 已解散军团错误；
- DB 缓存：clans / clan_members 覆盖式 upsert 幂等、24h TTL 新鲜/过期、v2→v3 迁移幂等不丢既有名单；
- 命中统计：有 wgid 精确匹配优先、无 wgid 昵称归一化匹配、永久封号计数（含乱码时长归一化）；
- service.get_clan_profile：缓存命中零请求、TTL 过期重取、force 刷新、网络失败降级（stale / error）、
  非法 ID / mock 模式；能力探测包含 clan；
- 真实 API 冒烟：默认 skip（需显式 ``WOT_BAN_LIVE_CLAN_TEST=1``），避免测试真刷官方接口。

所有客户端测试注入 fake opener；service 测试注入 fake client——默认测试**不发真实网络请求**。
"""
import json
import os
import sqlite3
import sys
import urllib.error
from datetime import datetime, timedelta
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src import models  # noqa: E402
from src.app.service import AppService  # noqa: E402
from src.config import Config, load_config  # noqa: E402
from src.fetcher import clan  # noqa: E402
from src.store import db  # noqa: E402

# ---------------------------------------------------------------- 样本数据
SAMPLE_PAYLOAD = {
    "status": "ok",
    "meta": {"count": 1},
    "data": {
        "38954": {
            "clan_id": 38954,
            "tag": "HARDY",
            "name": "教员的遗志",
            "members_count": 3,
            "is_clan_disbanded": False,
            "renamed_at": None,
            "old_tag": "OLD",
            "members": [
                {"role": "commander", "role_i18n": "军团长", "joined_at": 1700000000,
                 "account_id": 1000000006, "account_name": "红名玩家"},
                {"role": "private", "role_i18n": "成员", "joined_at": 1700000001,
                 "account_id": 7000000001, "account_name": "干净玩家"},
                {"role": "recruit", "role_i18n": "招募成员", "joined_at": 1700000002,
                 "account_id": 7000000002, "account_name": "昵称命中甲"},
            ],
        }
    },
}
SAMPLE_BYTES = json.dumps(SAMPLE_PAYLOAD, ensure_ascii=False).encode("utf-8")

# 名单库样本：红名玩家（有 wgid）+ 同昵称无 ID 历史；昵称命中甲（7天 + 乱码永久）；路人（无关）。
BANS_ROWS = [
    ("2026-11-06", "红名玩家", "永久", 1000000006),
    ("2022-08-09", "红名玩家", "7天", None),
    ("2026-10-21", "昵称命中甲", "7天", None),
    ("2025-01-01", "昵称命中甲", "姘镐箙", None),
    ("2026-09-01", "路人玩家", "7天", None),
]
SOURCE_URL_TEMPLATE = "https://profile.wg.360.cn/wstop/down?day=%s"


# ---------------------------------------------------------------- 造数工具
def _insert_bans(connection, rows) -> None:
    payload = [(day, SOURCE_URL_TEMPLATE % day, nickname, "违规使用脚本", duration, wgid)
               for day, nickname, duration, wgid in rows]
    connection.executemany(
        "INSERT OR IGNORE INTO bans(batch_day, source_type, source_url, nickname, reason, duration, "
        "ban_times, wgid) VALUES(?, 'csv', ?, ?, ?, ?, 1, ?)", payload)
    connection.commit()


def _make_conn(rows=None):
    connection = db.connect(":memory:")
    _insert_bans(connection, BANS_ROWS if rows is None else rows)
    return connection


def _make_service(tmp_path: Path, rows=None) -> AppService:
    cfg = Config(db_path=tmp_path / "clan-cache.db")
    connection = db.connect(cfg.db_path)
    _insert_bans(connection, BANS_ROWS if rows is None else rows)
    connection.close()
    return AppService(cfg=cfg)


def _expire_cache(service: AppService, clan_id: int = 38954) -> None:
    """把军团缓存时间改成 48 小时前（模拟 TTL 过期）。"""
    connection = service._thread_conn()
    old = (datetime.now().astimezone() - timedelta(hours=48)).isoformat(timespec="seconds")
    connection.execute("UPDATE clans SET fetched_at = ? WHERE clan_id = ?", (old, clan_id))
    connection.commit()


class _FakeResponse:
    """urllib response 替身。"""

    def __init__(self, payload=None, status: int = 200) -> None:
        self.status = status
        if payload is None:
            payload = SAMPLE_BYTES
        self._raw = payload if isinstance(payload, bytes) else json.dumps(
            payload, ensure_ascii=False).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def read(self):
        return self._raw


class FakeOpener:
    """按顺序返回预设响应 / 抛异常；记录请求对象、超时、URL。"""

    def __init__(self, items) -> None:
        self.items = list(items)
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append((request, timeout))
        if not self.items:
            return _FakeResponse()
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, tuple):
            status, payload = item
            return _FakeResponse(payload, status=status)
        return _FakeResponse(item)


class FakeClanClient:
    """service 层 clan 客户端替身（记录调用次数；可注入异常）。"""

    def __init__(self, info=None, error=None) -> None:
        self.info = info
        self.error = error
        self.calls = 0
        self.requested_ids = []

    def fetch_clan_info(self, clan_id):
        self.calls += 1
        self.requested_ids.append(clan_id)
        if self.error is not None:
            raise self.error
        return self.info


def _sample_info() -> clan.ClanInfo:
    return clan.parse_clan_payload(SAMPLE_PAYLOAD, 38954)


def _install_fake_client(monkeypatch, service: AppService, client) -> FakeClanClient:
    monkeypatch.setattr(service, "_make_clan_client", lambda module: client)
    return client


def _no_rate_limit(monkeypatch, service: AppService) -> None:
    monkeypatch.setattr(service, "_wait_clan_rate_limit", lambda: None)


# ---------------------------------------------------------------- 1. config
def test_config_clan_defaults():
    """军团 API 配置项默认值 + app_version=1.2.1（保留 ui_theme 主题改动）。

    ``app_version`` 断言**等价迁移**：发版成员把 ``Config.app_version`` 从 1.1.0 提到
    1.2.0（``src/config.py`` 是唯一真源），断言强度不变（仍是「配置版本号 == 定稿版本」），
    只是跟随真源值。弄红法不变：把 ``Config.app_version`` 改成别的值即红。
    """
    cfg = Config()
    assert cfg.app_version == "1.2.1"
    assert cfg.ui_theme == "system"                      # theme-dev 的默认值未被覆盖
    assert cfg.wg_clan_application_id == "demo"
    assert cfg.wg_clan_timeout_s == 10.0
    assert cfg.wg_clan_request_interval_s >= clan.CLAN_MIN_INTERVAL_S
    assert cfg.wg_clan_cache_ttl_hours == 24.0
    assert cfg.wg_clan_max_attempts == 1
    assert "{application_id}" in cfg.wg_clan_url_template
    assert "{clan_id}" in cfg.wg_clan_url_template
    assert "api.wotgame.cn" in cfg.wg_clan_url_template
    assert "application_id=demo" not in cfg.wg_clan_url_template  # 参数由模板填充，不写死
    # 请求头不携带任何身份信息 / 本机数据
    headers = cfg.clan_headers()
    assert headers["Accept"].startswith("application/json")
    assert "Cookie" not in headers and "Authorization" not in headers


def test_config_clan_file_override_keeps_ui_theme(tmp_path):
    """配置文件可覆盖军团配置项，同时 ui_theme 等既有字段照常生效。"""
    path = tmp_path / "config.local.json"
    path.write_text(json.dumps({
        "ui_theme": "dark",
        "wg_clan_cache_ttl_hours": 1.5,
        "wg_clan_timeout_s": 8,
        "wg_clan_application_id": "my-app",
    }), encoding="utf-8")
    cfg = load_config(path, auto_detect=False, verbose=False)
    assert cfg.ui_theme == "dark"
    assert cfg.wg_clan_cache_ttl_hours == 1.5
    assert cfg.wg_clan_timeout_s == 8.0
    assert cfg.wg_clan_application_id == "my-app"


# ---------------------------------------------------------------- 2. schema 迁移
def test_schema_v3_tables_and_idempotent(tmp_path):
    """v3 新增 clans/clan_members；重复 init_schema 幂等且不丢既有数据。

    现行 ``SCHEMA_VERSION = 4``（v4 = replays 模式字段三列，见 src/store/db.py）。
    新建库的版本落点：``meta.schema_version`` 与 ``PRAGMA user_version`` 都必须是 4。
    """
    path = tmp_path / "schema-v3.db"
    connection = db.connect(path)
    try:
        assert db.SCHEMA_VERSION == 4
        assert len(db.EXPECTED_TABLES) == 14
        tables = db.list_tables(connection)
        for name in ("clans", "clan_members"):
            assert name in tables
        for name in ("bans", "replays", "battle_players", "battle_stats", "player_stats"):
            assert name in tables
        assert db.get_meta(connection, db.META_SCHEMA_VERSION) == 4
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 4
        _insert_bans(connection, BANS_ROWS)
        before = connection.execute("SELECT COUNT(*) AS n FROM bans").fetchone()["n"]
        for _ in range(3):
            db.init_schema(connection)
        assert connection.execute("SELECT COUNT(*) AS n FROM bans").fetchone()["n"] == before
        assert db.get_meta(connection, db.META_SCHEMA_VERSION) == 4
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 4
    finally:
        connection.close()


def test_migration_from_v2_legacy_preserves_bans(tmp_path):
    """模拟 schema_version=2 旧库：迁移到现行版本（4）只增表/补列，既有名单一条不丢。"""
    legacy = tmp_path / "legacy-v2.db"
    raw = sqlite3.connect(str(legacy))
    try:
        raw.executescript(
            "CREATE TABLE bans (id INTEGER PRIMARY KEY AUTOINCREMENT, batch_day TEXT NOT NULL, "
            "source_type TEXT NOT NULL DEFAULT 'csv', source_url TEXT, nickname TEXT NOT NULL, "
            "reason TEXT, duration TEXT, ban_times INTEGER NOT NULL DEFAULT 1, wgid INTEGER, "
            "raw_sheet TEXT, raw_nickname TEXT, fetched_at TEXT, credibility TEXT);"
            "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT);"
            "CREATE TABLE replay_arena_map (replay_path TEXT PRIMARY KEY, arena_id TEXT NOT NULL);"
            "CREATE TABLE battlelog_anchor (nickname TEXT NOT NULL, page INTEGER NOT NULL, "
            "newest_time TEXT, oldest_time TEXT, entry_count INTEGER, updated_at TEXT, "
            "PRIMARY KEY (nickname, page));"
            "CREATE TABLE battlelog_cap (nickname TEXT PRIMARY KEY, cap_page INTEGER, "
            "oldest_time TEXT, newest_time TEXT, updated_at TEXT);"
        )
        raw.execute("INSERT INTO bans(batch_day, source_type, nickname) VALUES('2026-11-06','csv','玩家甲')")
        raw.execute("INSERT INTO bans(batch_day, source_type, nickname) VALUES('2026-10-21','csv','玩家乙')")
        raw.execute("INSERT INTO meta(key, value) VALUES('schema_version', '2')")
        raw.commit()
    finally:
        raw.close()
    connection = db.connect(legacy)
    try:
        assert db.SCHEMA_VERSION == 4
        assert db.get_meta(connection, db.META_SCHEMA_VERSION) == 4
        # 老库迁移后版本落点同样是 4（与新建库一致，程序才能靠版本判断结构是否匹配）
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 4
        tables = db.list_tables(connection)
        for name in ("clans", "clan_members", "replay_arena_map", "battlelog_anchor", "battlelog_cap"):
            assert name in tables, "迁移后缺少表: %s" % name
        assert connection.execute("SELECT COUNT(*) AS n FROM bans").fetchone()["n"] == 2
        for _ in range(2):
            db.init_schema(connection)
        assert connection.execute("SELECT COUNT(*) AS n FROM bans").fetchone()["n"] == 2
        assert db.get_meta(connection, db.META_SCHEMA_VERSION) == 4
    finally:
        connection.close()


# ---------------------------------------------------------------- 3. ClanClient
def test_client_parses_payload_and_request_shape():
    """官方回包解析 + 请求形态：无代理 GET、application_id=demo、超时 10s、只带公开参数。"""
    opener = FakeOpener([SAMPLE_BYTES])
    client = clan.ClanClient(config=Config(), opener=opener, interval=2.0)
    info = client.fetch_clan_info(38954)
    assert isinstance(info, clan.ClanInfo)
    assert info.clan_id == 38954
    assert info.tag == "HARDY"
    assert info.name == "教员的遗志"
    assert info.member_total == 3
    assert [member.account_id for member in info.members] == [1000000006, 7000000001, 7000000002]
    assert info.members[0].role == "commander"
    assert info.members[0].role_label == "军团长"
    assert client.request_count == 1
    assert client.last_status == 200
    assert opener.requests, "应发起一次请求"
    request, timeout = opener.requests[0]
    url = request.full_url
    assert "application_id=demo" in url and "clan_id=38954" in url
    assert "api.wotgame.cn" in url
    assert timeout == 10.0
    assert request.get_header("User-agent")
    assert not request.get_header("Cookie")


@pytest.mark.parametrize("bad_id", [None, "", "abc", 0, -1, True, "38.954"])
def test_client_invalid_clan_id(bad_id):
    """非法军团 ID：中文错误且不发请求。"""
    opener = FakeOpener([])
    client = clan.ClanClient(config=Config(), opener=opener)
    with pytest.raises(clan.ClanApiError) as info:
        client.fetch_clan_info(bad_id)
    assert info.value.kind == "invalid"
    assert "军团 ID 非法" in str(info.value)
    assert client.request_count == 0
    assert opener.requests == []


def test_client_http_403_chinese_error_no_retry():
    """HTTP 403：中文降级提示，默认不重试（只 1 次请求）。"""
    opener = FakeOpener([urllib.error.HTTPError("https://api.wotgame.cn/x", 403, "Forbidden", None, None)])
    client = clan.ClanClient(config=Config(), opener=opener)
    with pytest.raises(clan.ClanApiError) as info:
        client.fetch_clan_info(38954)
    assert info.value.kind == "http" and info.value.status_code == 403
    assert "403" in str(info.value) and "限流" in str(info.value)
    assert client.request_count == 1


def test_client_http_429_chinese_error():
    """HTTP 429：提示共享 demo key 请求过于频繁。"""
    opener = FakeOpener([urllib.error.HTTPError("https://api.wotgame.cn/x", 429, "Too Many", None, None)])
    client = clan.ClanClient(config=Config(), opener=opener)
    with pytest.raises(clan.ClanApiError) as info:
        client.fetch_clan_info(38954)
    assert info.value.status_code == 429
    assert "请求过于频繁" in str(info.value) or "共享限流池" in str(info.value)


def test_client_network_error_retry_once_when_configured():
    """配置 max_attempts=2 时：网络错误重试 1 次（总 2 次请求），成功返回。"""
    sleeps = []
    clock = [0.0]
    opener = FakeOpener([
        urllib.error.URLError("timed out"),
        SAMPLE_BYTES,
    ])
    client = clan.ClanClient(config=Config(), opener=opener, max_attempts=2,
                             sleep=lambda seconds: sleeps.append(seconds),
                             clock=lambda: clock[0])
    info = client.fetch_clan_info(38954)
    assert info.clan_id == 38954
    assert client.request_count == 2
    assert len(opener.requests) == 2
    assert sleeps and sleeps[0] >= clan.CLAN_MIN_INTERVAL_S


def test_client_network_error_default_no_retry():
    """默认 max_attempts=1：网络错误立即降级，不重试。"""
    opener = FakeOpener([urllib.error.URLError("timed out")])
    client = clan.ClanClient(config=Config(), opener=opener)
    with pytest.raises(clan.ClanApiError) as info:
        client.fetch_clan_info(38954)
    assert info.value.kind == "network"
    assert "联网失败" in str(info.value)
    assert client.request_count == 1


def test_client_business_error_payload():
    """官方 status=error：转中文错误（不重试）。"""
    error_payload = json.dumps({"status": "error", "error": {"code": 404, "message": "CLAN_NOT_FOUND"}}).encode("utf-8")
    opener = FakeOpener([error_payload])
    client = clan.ClanClient(config=Config(), opener=opener)
    with pytest.raises(clan.ClanApiError) as info:
        client.fetch_clan_info(38954)
    assert info.value.kind == "api"
    assert "CLAN_NOT_FOUND" in str(info.value)
    assert client.request_count == 1


def test_client_disbanded_clan():
    """已解散军团（is_clan_disbanded=true）给中文错误。"""
    payload = json.loads(json.dumps(SAMPLE_PAYLOAD))
    payload["data"]["38954"]["is_clan_disbanded"] = True
    opener = FakeOpener([payload])
    client = clan.ClanClient(config=Config(), opener=opener)
    with pytest.raises(clan.ClanApiError) as info:
        client.fetch_clan_info(38954)
    assert "已解散" in str(info.value)


def test_client_rate_limit_min_interval():
    """相邻请求间隔强制 ≥2s（配置 0.5s 也夹紧）。"""
    sleeps = []
    now = [0.0]

    def fake_sleep(seconds):
        sleeps.append(round(seconds, 3))
        now[0] += seconds

    client = clan.ClanClient(config=Config(), opener=FakeOpener([]),
                             interval=0.5, sleep=fake_sleep, clock=lambda: now[0])
    assert client.interval == clan.CLAN_MIN_INTERVAL_S
    client._wait_turn()
    client._wait_turn()
    assert sleeps == [clan.CLAN_MIN_INTERVAL_S]


# ---------------------------------------------------------------- 4. DB 缓存 / TTL
def test_cache_roundtrip_upsert_idempotent():
    """缓存写入/回读：clans upsert 一行、clan_members 覆盖式快照不膨胀。"""
    connection = _make_conn()
    try:
        info = _sample_info()
        assert clan.save_cached_clan(connection, info) is True
        for _ in range(3):
            clan.save_cached_clan(connection, info)
        summary = db.clan_cache_summary(connection)
        assert summary == {"clans": 1, "clan_members": 3}
        cached = clan.load_cached_clan(connection, 38954)
        assert cached is not None and cached.from_cache is True
        assert cached.tag == "HARDY" and cached.member_total == 3
        # 缓存回读按 account_id 升序（DB 固定顺序，与 API 返回顺序无关）
        assert [member.account_id for member in cached.members] == [1000000006, 7000000001, 7000000002]

        smaller = _sample_info()
        smaller.members = smaller.members[:1]
        smaller.members_count = 1
        smaller.name = "教员的遗志（新）"
        clan.save_cached_clan(connection, smaller)
        summary = db.clan_cache_summary(connection)
        assert summary == {"clans": 1, "clan_members": 1}
        assert clan.load_cached_clan(connection, 38954).name == "教员的遗志（新）"
        assert db.get_clan(connection, 99999) is None
        assert clan.load_cached_clan(connection, 99999) is None
    finally:
        connection.close()


def test_cache_ttl_fresh_and_expired():
    """24h TTL 判定：23h 前新鲜、25h 前过期；不可解析时间视为过期。"""
    now = datetime.now().astimezone()
    fresh = (now - timedelta(hours=23)).isoformat(timespec="seconds")
    expired = (now - timedelta(hours=25)).isoformat(timespec="seconds")
    assert clan.is_cache_fresh(fresh, 24.0) is True
    assert clan.is_cache_fresh(expired, 24.0) is False
    assert clan.is_cache_fresh("", 24.0) is False
    assert clan.is_cache_fresh(None, 24.0) is False
    assert clan.is_cache_fresh(fresh, 0) is False
    assert 22.5 <= (clan.cache_age_hours(fresh) or 0) <= 23.5
    assert clan.cache_age_hours("not-a-date") is None


# ---------------------------------------------------------------- 5. 成员命中统计
def test_summarize_members_hits_and_permanent():
    """成员命中：wgid 精确优先、无 wgid 昵称归一化匹配、永久数含乱码时长归一化。"""
    connection = _make_conn()
    try:
        info = _sample_info()
        summary = clan.summarize_clan_members(connection, info.members)
        assert summary["scanned"] == 3
        assert summary["hits"] == 2
        assert summary["permanent_hits"] == 2
        assert summary["total_records"] == 4
        assert summary["matched_by"] == {models.MATCH_TYPE_ID: 1, models.MATCH_TYPE_NICKNAME: 1}
        by_name = {member.account_name: member for member in summary["members"]}
        red = by_name["红名玩家"]
        assert red.match_type == models.MATCH_TYPE_ID
        assert red.ban_count == 2          # wgid 最新 1 条 + 同昵称历史 1 条
        assert red.permanent_count == 1
        assert red.latest_ban_day == "2026-11-06"
        nickname_hit = by_name["昵称命中甲"]
        assert nickname_hit.match_type == models.MATCH_TYPE_NICKNAME
        assert nickname_hit.ban_count == 2
        assert nickname_hit.permanent_count == 1   # 姘镐箙 -> 永久
        clean = by_name["干净玩家"]
        assert clean.match_type == models.MATCH_TYPE_NONE
        assert clean.ban_count == 0 and clean.permanent_count == 0
    finally:
        connection.close()


def test_build_profile_sorting_and_message():
    """结果组装：命中成员按封禁次数/日期排序，message 带口径声明与统计。"""
    connection = _make_conn()
    try:
        info = _sample_info()
        clan.save_cached_clan(connection, info)
        cached = clan.load_cached_clan(connection, 38954)
        profile = clan.build_clan_profile(connection, cached, status=clan.CLAN_STATUS_CACHED,
                                          source=clan.CLAN_SOURCE_CACHE, ttl_hours=24.0)
        assert isinstance(profile, clan.ClanProfile)
        assert profile.status == clan.CLAN_STATUS_CACHED
        assert profile.hits == 2 and profile.permanent_hits == 2
        assert profile.members_count == 3 and profile.members_scanned == 3
        assert profile.hit_rate_text == "2/3（66.7%）"
        assert [member.account_name for member in profile.hit_members] == ["红名玩家", "昵称命中甲"]
        assert "当前成员" in profile.message
        assert "不代表军团整体违规" in profile.message
        assert "昵称匹配" in profile.message
    finally:
        connection.close()


# ---------------------------------------------------------------- 6. service.get_clan_profile
def test_service_cache_hit_no_second_request(tmp_path, monkeypatch):
    """第一次请求后写缓存；第二次直接命中缓存，不再请求。"""
    service = _make_service(tmp_path)
    _no_rate_limit(monkeypatch, service)
    fake = _install_fake_client(monkeypatch, service, FakeClanClient(info=_sample_info()))
    try:
        first = service.get_clan_profile(38954)
        assert first.status == clan.CLAN_STATUS_OK
        assert first.source == clan.CLAN_SOURCE_API
        assert first.hits == 2 and first.permanent_hits == 2
        assert first.tag == "HARDY" and first.members_count == 3
        assert fake.calls == 1
        assert first.fetched_at
        summary = db.clan_cache_summary(service._thread_conn())
        assert summary == {"clans": 1, "clan_members": 3}

        second = service.get_clan_profile(38954)
        assert second.status == clan.CLAN_STATUS_CACHED
        assert second.source == clan.CLAN_SOURCE_CACHE
        assert second.hits == 2
        assert fake.calls == 1, "缓存命中不应二次请求"
    finally:
        service.dispose()


def test_service_ttl_expired_refetch(tmp_path, monkeypatch):
    """缓存超过 24h：再次查询重新请求并刷新缓存。"""
    service = _make_service(tmp_path)
    _no_rate_limit(monkeypatch, service)
    fake = _install_fake_client(monkeypatch, service, FakeClanClient(info=_sample_info()))
    try:
        assert service.get_clan_profile(38954).status == clan.CLAN_STATUS_OK
        _expire_cache(service)
        result = service.get_clan_profile(38954)
        assert result.status == clan.CLAN_STATUS_OK
        assert fake.calls == 2
    finally:
        service.dispose()


def test_service_force_refresh(tmp_path, monkeypatch):
    """force=True 跳过缓存直接请求。"""
    service = _make_service(tmp_path)
    _no_rate_limit(monkeypatch, service)
    fake = _install_fake_client(monkeypatch, service, FakeClanClient(info=_sample_info()))
    try:
        service.get_clan_profile(38954)
        result = service.get_clan_profile(38954, force=True)
        assert result.status == clan.CLAN_STATUS_OK
        assert result.source == clan.CLAN_SOURCE_API
        assert fake.calls == 2
    finally:
        service.dispose()


def test_service_network_failure_degrades_to_stale_cache(tmp_path, monkeypatch):
    """请求失败 + 有过期缓存：降级展示缓存（status=stale / stale=True / 中文原因），不抛异常。"""
    service = _make_service(tmp_path)
    _no_rate_limit(monkeypatch, service)
    fake = _install_fake_client(monkeypatch, service, FakeClanClient(info=_sample_info()))
    try:
        assert service.get_clan_profile(38954).status == clan.CLAN_STATUS_OK
        _expire_cache(service)
        fake.error = clan.ClanApiError("联网失败：测试注入的超时", kind="network")
        result = service.get_clan_profile(38954)
        assert result.status == clan.CLAN_STATUS_STALE
        assert result.stale is True
        assert result.source == clan.CLAN_SOURCE_CACHE
        assert "联网失败" in result.error
        assert "过期缓存" in result.message
        assert result.hits == 2 and result.permanent_hits == 2   # 缓存仍可统计
        assert fake.calls == 2
    finally:
        service.dispose()


def test_service_network_failure_without_cache_returns_error_profile(tmp_path, monkeypatch):
    """请求失败且无缓存：返回 status=error 的降级结果（不抛异常）。"""
    service = _make_service(tmp_path)
    _no_rate_limit(monkeypatch, service)
    fake = _install_fake_client(
        monkeypatch, service,
        FakeClanClient(error=clan.ClanApiError("官方军团接口请求过于频繁（HTTP 429）", kind="http")))
    try:
        result = service.get_clan_profile(38954)
        assert result.status == clan.CLAN_STATUS_ERROR
        assert result.stale is False
        assert result.clan_id == 38954
        assert result.hits == 0 and result.hit_members == []
        assert "429" in result.error
        assert result.message
    finally:
        service.dispose()


def test_service_invalid_clan_id(tmp_path, monkeypatch):
    """非法军团 ID：status=invalid，中文提示，不发请求。"""
    service = _make_service(tmp_path)
    _no_rate_limit(monkeypatch, service)
    fake = _install_fake_client(monkeypatch, service, FakeClanClient(info=_sample_info()))
    try:
        for bad in ("abc", "", None, 0, -3):
            result = service.get_clan_profile(bad)
            assert result.status == clan.CLAN_STATUS_INVALID
            assert "军团 ID" in result.error
        assert fake.calls == 0
    finally:
        service.dispose()


def test_service_mock_mode(tmp_path):
    """mock 模式：返回演示降级结果，不读库、不联网。"""
    service = AppService(mock=True)
    try:
        result = service.get_clan_profile(38954)
        assert result.status == clan.CLAN_STATUS_EMPTY
        assert "演示模式" in result.error
        assert result.clan_id == 38954
    finally:
        service.dispose()


def test_service_capability_contains_clan(tmp_path):
    """能力探测包含 clan（UI 据此决定是否显示「军团档案」入口）。"""
    service = _make_service(tmp_path)
    try:
        capabilities = service.capabilities()
        assert "clan" in capabilities
        assert capabilities["clan"]["ready"] is True
        assert "src.fetcher.clan" in capabilities["clan"]["module"]
    finally:
        service.dispose()


# ---------------------------------------------------------------- 7. 真实 API 冒烟（默认跳过）
@pytest.mark.skipif(os.environ.get("WOT_BAN_LIVE_CLAN_TEST") != "1",
                    reason="真实官方 API 冒烟需显式设置 WOT_BAN_LIVE_CLAN_TEST=1（避免测试刷接口）")
def test_real_clan_api_opt_in_smoke():
    """真实官方军团 API 可用性冒烟（仅显式开启；只发 1 次只读 GET）。"""
    cfg = load_config(auto_detect=False, verbose=False)
    client = clan.ClanClient(config=cfg)
    info = client.fetch_clan_info(38954)
    assert info.clan_id == 38954
    assert info.member_total > 0
    assert info.members
    assert info.tag
    assert client.request_count == 1
