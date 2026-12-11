# -*- coding: utf-8 -*-
"""数据层修复回归（2026-12-10 审计 core-b 的 P0 + P1）。**只新增，不改既有测试。**

对应审计报告 ``temp\\audit-20261210\\core-b.md``：

- **P0-1** wgid 回补键 `IS NULL` vs 空串 / 唯一键用原始文本（「永久」vs「永久封禁」）
  ⇒ 同一次封禁被插成两行（黄变红）。修法：规范化去重键（``normalize_duration`` +
  ``normalize_reason``）+ 写库即归一 + wgid 回补在 Python 里按归一键比较后按主键 UPDATE。
- **P1-1** schema 版本护栏在 DDL / ``PRAGMA user_version`` 之后才判（新版库被降级标记）。
- **P1-2** 名单索引构建的峰值内存（``fetchall`` 32 万行）与 ``wgid_records`` 重复累加。
- **P1-3** ``matcher._as_index()`` 缺参时静默打开默认库建索引（连接永不关闭）。
- **P1-4** ``update.ensure_fresh`` 自建连接没有 ``finally: close()``。
- **P1-5** 网络层缺 ``http.client.HTTPException`` 兜底（半截响应穿出重试与分类）。
- **P1-6** 下载的 CSV 先落盘后解析：一页 HTML 会被永久当成该期名单。
- **P1-7** ``replace_clan_members`` 失败不回滚：DELETE 会被后续 commit 带出去。
- **P1-8** 扫描命中缓存的路径仍是 3 条 SQL/文件 + 无条件重写 aliases。
- **P2-1**（顺手）``BanIndex.reload()`` 不重置 ``wgid_records``（每 reload 翻一倍）。

纪律
----
- 全部用 ``:memory:`` 或 ``tmp_path``；**不碰真实 data\\wotban.db**（conftest 另有硬护栏）；
- 每条用例的「弄红法」写在 docstring 里：故意改坏实现 ⇒ 该用例必须变红；
- 期望值独立重写（不 import 被测实现去自证），例如时长/行数用字面量断言。
"""
import json
import sqlite3
import struct
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import Config  # noqa: E402
from src.fetcher import clan as clan_module  # noqa: E402
from src.fetcher import client as client_module  # noqa: E402
from src.fetcher import net_errors  # noqa: E402
from src.fetcher import update as update_module  # noqa: E402
from src.match import matcher  # noqa: E402
from src.models import (  # noqa: E402
    LEVEL_YELLOW,
    MATCH_TYPE_ID,
    ReplayDetail,
    ReplayPlayer,
)
from src.replay import scanner  # noqa: E402
from src.store import bans, db  # noqa: E402

CSV_HEADER = "封禁昵称,封禁原因,封禁时长,封禁日期\n"
NOW = datetime(2026, 11, 18, 12, 0, 0).astimezone()


# =============================================================== 公共小件
def _write_csv(path: Path, lines: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((CSV_HEADER + lines).encode("utf-8-sig"))
    return path


def _write_wgid_json(path: Path, day: str, items: list) -> Path:
    """写一期 wgid JSON（结构同官方接口：data.items + data.date + data.days）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "meta": {"date": day, "fetched_at": "2026-11-06T10:00:00+08:00",
                 "source_url": "https://profile.wg.360.cn/wstop/index"},
        "data": {"date": day, "days": [day], "count": len(items), "items": items},
        "raw": "",
    }, ensure_ascii=False), encoding="utf-8")
    return path


def _ban_rows(conn) -> list:
    return [tuple(row) for row in
            conn.execute("SELECT id, nickname, reason, duration, wgid, source_type "
                         "FROM bans ORDER BY id")]


# =============================================================== P0-1
def test_p0_wgid_backfills_row_with_empty_duration(tmp_path):
    """A 型（静默丢 ID）：CSV 时长缺失入库为 ''，JSON 同条 duration=None ⇒ 必须补上 ID 且仍 1 行。

    弄红：把 ``import_wgid_file`` 换回 ``... WHERE reason IS ? AND duration IS ?``（旧实现）
    ⇒ ``'' IS NULL`` 为假 ⇒ wgid 补不上、库里 wgid 仍为 NULL（本条红）。
    """
    conn = db.connect(":memory:")
    try:
        _write_csv(tmp_path / "csv" / "2026-11-06.csv",
                   "测试昵称A,违规使用脚本,,2026-11-06\n")
        period = bans.import_csv_file(conn, tmp_path / "csv" / "2026-11-06.csv", "2026-11-06",
                                      source_url="https://example.invalid/down?day=2026-11-06")
        assert period.inserted == 1
        _write_wgid_json(tmp_path / "wgid" / "2026-11-06.json", "2026-11-06", [
            {"id": 1, "nickname": "测试昵称A", "reason": "违规使用脚本", "duration": None,
             "day": "2026-11-06", "wgid": 7058019922}])
        wgid_period = bans.import_wgid_file(conn, tmp_path / "wgid" / "2026-11-06.json")
        assert wgid_period.wgid_updated == 1
        assert wgid_period.inserted == 0
        rows = _ban_rows(conn)
        assert len(rows) == 1, "同一次封禁被插成了两行：%s" % (rows,)
        assert rows[0][4] == 7058019922, "wgid 没有回填到空时长行：%s" % (rows,)
        assert rows[0][3] == ""            # 时长仍为空（不编默认值）
    finally:
        conn.close()


def test_p0_wgid_backfills_row_with_original_wording(tmp_path):
    """B 型（黄变红）：CSV 时长「永久封禁」、JSON 写「永久」⇒ 归一后同一封禁，只许 1 行、1 条记录。

    弄红：把入库/回补的 ``normalize_duration`` 去掉（用原始文本做键）⇒ 两行 ⇒
    ``BanIndex.lookup`` 归集 2 条 ⇒ level 由黄变红，本条两个断言同时红。
    """
    conn = db.connect(":memory:")
    try:
        _write_csv(tmp_path / "csv" / "2026-11-08.csv",
                   "测试昵称C,违规使用脚本,永久封禁,2026-11-08\n")
        bans.import_csv_file(conn, tmp_path / "csv" / "2026-11-08.csv", "2026-11-08")
        _write_wgid_json(tmp_path / "wgid" / "2026-11-08.json", "2026-11-08", [
            {"id": 2, "nickname": "测试昵称C", "reason": "违规使用脚本", "duration": "永久",
             "day": "2026-11-08", "wgid": 7058019944}])
        wgid_period = bans.import_wgid_file(conn, tmp_path / "wgid" / "2026-11-08.json")
        assert wgid_period.inserted == 0
        rows = _ban_rows(conn)
        assert len(rows) == 1, "同一次封禁因措辞差异被插成两行：%s" % (rows,)
        assert rows[0][4] == 7058019944
        # 用户可见结果：仍是一条封禁记录 => 黄（不是红）
        index = bans.load_ban_index(conn)
        detail = ReplayDetail(file_path="demo.wotreplay", block_count=2, players=[
            ReplayPlayer(nickname="测试昵称C", dbid=7058019944, team=1)])
        matched = matcher.match_replay(detail, index)[0]
        assert matched.match_type == MATCH_TYPE_ID
        assert matched.ban_count == 1
        assert matched.level == LEVEL_YELLOW
    finally:
        conn.close()


def test_p0_wgid_lenient_when_json_lacks_duration(tmp_path):
    """JSON 只给 ID、缺时长（None）时按「昵称 + 原因」定位，不得因为时长对不上而新插一行。

    弄红：把 ``_match_wgid_row`` 里「记录缺字段不参与比较」改回严格等值 ⇒ 插出第 2 行（本条红）。
    """
    conn = db.connect(":memory:")
    try:
        _write_csv(tmp_path / "csv" / "2026-11-07.csv",
                   "测试昵称B,违规使用脚本,永久,2026-11-07\n")
        bans.import_csv_file(conn, tmp_path / "csv" / "2026-11-07.csv", "2026-11-07")
        _write_wgid_json(tmp_path / "wgid" / "2026-11-07.json", "2026-11-07", [
            {"id": 3, "nickname": "测试昵称B", "reason": "违规使用脚本", "duration": None,
             "day": "2026-11-07", "wgid": 7058019933}])
        period = bans.import_wgid_file(conn, tmp_path / "wgid" / "2026-11-07.json")
        assert period.inserted == 0
        assert bans.count_bans(conn) == 1
        assert _ban_rows(conn)[0][4] == 7058019933
    finally:
        conn.close()


def test_p0_wgid_ambiguous_is_reported_not_inserted(tmp_path):
    """同名同日两行（原因不同）、JSON 缺原因/时长 ⇒ 无法唯一定位：不补 ID、不插新行，但要计数。

    弄红：删掉 ``ambiguous`` 分支（改成「没匹配就插入」）⇒ 库内变 3 行，本条红。
    """
    conn = db.connect(":memory:")
    try:
        _write_csv(tmp_path / "csv" / "2026-11-09.csv",
                   "歧义玩家,违规使用脚本,永久,2026-11-09\n"
                   "歧义玩家,违规使用插件,7天,2026-11-09\n")
        bans.import_csv_file(conn, tmp_path / "csv" / "2026-11-09.csv", "2026-11-09")
        _write_wgid_json(tmp_path / "wgid" / "2026-11-09.json", "2026-11-09", [
            {"id": 4, "nickname": "歧义玩家", "reason": None, "duration": None,
             "day": "2026-11-09", "wgid": 7058019955}])
        period = bans.import_wgid_file(conn, tmp_path / "wgid" / "2026-11-09.json")
        assert period.ambiguous == 1
        assert period.inserted == 0 and period.wgid_updated == 0
        assert bans.count_bans(conn) == 2
        assert [row[4] for row in _ban_rows(conn)] == [None, None]
    finally:
        conn.close()


def test_p0_reimport_is_idempotent_for_legacy_raw_rows(tmp_path):
    """升级兼容：存量行是原始写法（「永久封禁」），用新代码重复导入同一期 ⇒ 不新增行。

    弄红：把 ``_insert_records`` 里 ``_existing_normalized_keys`` 预筛去掉 ⇒ 归一值
    「永久」与存量原文「永久封禁」不同键 ⇒ 新增 1 行（本条红）。
    """
    conn = db.connect(":memory:")
    try:
        conn.execute(
            "INSERT INTO bans(batch_day, source_type, nickname, reason, duration, ban_times) "
            "VALUES('2026-11-10', 'csv', '旧库玩家', '违规使用脚本', '永久封禁', 1)")
        conn.commit()
        _write_csv(tmp_path / "csv" / "2026-11-10.csv",
                   "旧库玩家,违规使用脚本,永久封禁,2026-11-10\n")
        period = bans.import_csv_file(conn, tmp_path / "csv" / "2026-11-10.csv", "2026-11-10")
        assert period.inserted == 0
        assert bans.count_bans(conn) == 1
        # 新库首次导入写的是归一值（唯一索引的键 = 业务去重键）
        fresh = db.connect(":memory:")
        try:
            bans.import_csv_file(fresh, tmp_path / "csv" / "2026-11-10.csv", "2026-11-10")
            assert fresh.execute(
                "SELECT duration FROM bans WHERE nickname = '旧库玩家'").fetchone()[0] == "永久"
        finally:
            fresh.close()
    finally:
        conn.close()


# =============================================================== P1-1
def _make_newer_db(path: Path, version: int = 5) -> None:
    """造一个「比程序新」的库：只有 meta 表 + schema_version，没有业务表。"""
    raw = sqlite3.connect(str(path))
    try:
        raw.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
        raw.execute("INSERT INTO meta(key, value, updated_at) VALUES('schema_version', ?, 'x')",
                    (json.dumps(version),))
        raw.execute("PRAGMA user_version = %d" % version)
        raw.commit()
    finally:
        raw.close()


def test_p1_schema_guard_runs_before_ddl_and_version_write(tmp_path):
    """用旧程序打开新版库：必须在跑 DDL / 改 user_version **之前**报错。

    弄红：把 ``init_schema`` 里的 ``ensure_supported_schema`` 挪回 DDL 之后（旧顺序）⇒
    报错时 ``user_version`` 已被改成 4、``bans`` 表已被建出来，本条两个断言都红。
    """
    path = tmp_path / "newer.db"
    _make_newer_db(path, version=5)
    with pytest.raises(RuntimeError) as excinfo:
        db.connect(path)
    assert "schema_version" in str(excinfo.value)
    raw = sqlite3.connect(str(path))
    try:
        assert raw.execute("PRAGMA user_version").fetchone()[0] == 5, "版本标记被降级改写了"
        assert raw.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0] == "5"
        assert raw.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='bans'"
        ).fetchone()[0] == 0, "护栏拦截前已经跑了建表 DDL"
    finally:
        raw.close()


def test_p1_connect_closes_connection_when_schema_setup_fails(tmp_path, monkeypatch):
    """``db.connect`` 建表失败时必须关闭刚打开的连接（否则泄漏句柄）。

    弄红：删掉 ``connect`` 里的 ``try/except: conn.close()`` ⇒ 本用例的 spy.closed 为 False。
    """
    real_connect = sqlite3.connect
    spies = []

    class _SpyConnection:
        def __init__(self, conn):
            self._conn = conn
            self.closed = False

        def __getattr__(self, name):
            return getattr(self._conn, name)

        def close(self):
            self.closed = True
            self._conn.close()

    def fake_connect(*args, **kwargs):
        spy = _SpyConnection(real_connect(*args, **kwargs))
        spies.append(spy)
        return spy

    monkeypatch.setattr(db.sqlite3, "connect", fake_connect)

    def boom(conn):
        raise RuntimeError("建表失败（模拟）")

    monkeypatch.setattr(db, "init_schema", boom)
    with pytest.raises(RuntimeError):
        db.connect(tmp_path / "broken.db")
    assert spies and spies[0].closed is True


# =============================================================== P1-2 / P2-1
def test_p2_ban_index_reload_resets_wgid_records():
    """``BanIndex.reload()`` 必须重置 ``wgid_records``（旧实现每 reload 翻一倍）。

    弄红：去掉 ``reload`` 开头的 ``self.wgid_records = 0`` ⇒ 第二次 reload 后是 6（本条红）。
    """
    conn = db.connect(":memory:")
    try:
        for index in range(3):
            conn.execute(
                "INSERT INTO bans(batch_day, source_type, nickname, reason, duration, ban_times, wgid) "
                "VALUES('2026-11-06', 'csv', ?, '违规使用脚本', '永久', 1, ?)",
                ("玩家%d" % index, 7050000000 + index))
        conn.commit()
        index = bans.load_ban_index(conn)
        assert index.wgid_records == 3
        index.reload()
        assert index.wgid_records == 3, "reload 后 wgid_records 没有归零（会随 reload 翻倍）"
        assert index.total_records == 3
        assert index.days == ["2026-11-06"]
    finally:
        conn.close()


# =============================================================== P1-3
def test_p1_match_replay_requires_index_or_conn():
    """``matcher.match_replay`` 两个参数都空时必须抛 ValueError（不许静默打开默认库建索引）。

    弄红：把 ``_as_index`` 改回 ``return load_ban_index(conn)``（conn=None ⇒ 开默认库）
    ⇒ 调用不抛异常，本条红（且会静默建一份 65 MB 索引）。
    """
    detail = ReplayDetail(file_path="demo.wotreplay", block_count=2,
                          players=[ReplayPlayer(nickname="路人", dbid=7000000001)])
    with pytest.raises(ValueError) as excinfo:
        matcher.match_replay(detail)
    assert "ban_index" in str(excinfo.value)
    with pytest.raises(ValueError):
        matcher.match_players([ReplayPlayer(nickname="路人")])


def test_p1_match_accepts_index_like_object_and_conn():
    """传 conn（没有索引）仍然可用；鸭子类型索引（有 lookup）也仍然接受（契约不变）。"""
    conn = db.connect(":memory:")
    try:
        conn.execute(
            "INSERT INTO bans(batch_day, source_type, nickname, reason, duration, ban_times, wgid) "
            "VALUES('2026-11-06', 'csv', '连接玩家', '违规使用脚本', '永久', 1, 7050000009)")
        conn.commit()
        detail = ReplayDetail(file_path="demo.wotreplay", block_count=2,
                              players=[ReplayPlayer(nickname="连接玩家", dbid=7050000009)])
        assert matcher.match_replay(detail, conn=conn)[0].ban_count == 1
        real_index = bans.load_ban_index(conn)

        class _IndexLike:
            def lookup(self, dbid, nickname):
                return real_index.lookup(dbid, nickname)

        assert matcher.match_replay(detail, _IndexLike())[0].ban_count == 1
    finally:
        conn.close()


# =============================================================== P1-4
class _SpyConnection:
    """连接替身：记录 close() 是否被调用（其余属性转发给真实连接）。"""

    def __init__(self, conn):
        self._conn = conn
        self.closed = False

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def close(self):
        self.closed = True
        self._conn.close()


def test_p1_ensure_fresh_closes_connection_it_opened(tmp_path, monkeypatch):
    """``ensure_fresh(conn=None)`` 自己开的连接必须关（旧实现没有 finally，默认调用会漏连接）。

    弄红：删掉 ``ensure_fresh`` 末尾的 ``finally: if owns_conn: conn.close()`` ⇒
    spy.closed 为 False，本条红。
    """
    archive = _seed_archive(tmp_path)
    cfg = _config(tmp_path, archive)
    real_connect = db.connect
    spies = []

    def fake_connect(*args, **kwargs):
        spy = _SpyConnection(real_connect(*args, **kwargs))
        spies.append(spy)
        return spy

    monkeypatch.setattr(db, "connect", fake_connect)
    client = FakeClient(_index_text("2026-11-01", ["2026-11-01"], _items("2026-11-01", ["种子玩家甲"])))
    result = update_module.ensure_fresh(None, now=NOW, cfg=cfg, client=client)
    assert result.ok, result.errors
    assert spies, "ensure_fresh 没有走 db.connect（用例前提不成立）"
    assert all(spy.closed for spy in spies), "ensure_fresh 自建的连接没有关闭"


# =============================================================== P1-5
def test_p1_http_exception_is_classified_as_protocol_error():
    """``http.client.HTTPException``（IncompleteRead/BadStatusLine）必须单独归类且可重试。

    弄红：删掉 ``net_errors._detect_kind`` 里的 HTTPException 分支 ⇒ 归到 unknown（本条红）。
    """
    import http.client

    for exc in (http.client.IncompleteRead(b"partial"),
                http.client.BadStatusLine("\r\n"),
                http.client.LineTooLong("header")):
        diagnosis = net_errors.classify_exception(
            exc, url="https://profile.wg.360.cn/wstop/index")
        assert diagnosis.kind == net_errors.KIND_HTTP_PROTOCOL, diagnosis.to_dict()
        assert "截断" in diagnosis.label or "格式异常" in diagnosis.label
        assert diagnosis.suggestions, "必须给出下一步建议"
        assert diagnosis.retryable is True, "半截响应属于可重试错误"


class _RaisingOpener:
    """opener 替身：每次 open 都抛同一个异常（不联网）。"""

    def __init__(self, error):
        self.error = error
        self.calls = 0

    def open(self, request, timeout=None):
        self.calls += 1
        raise self.error


class _FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def sleep(self, seconds):
        self.sleeps.append(round(float(seconds), 3))
        self.now += float(seconds)

    def clock(self):
        return self.now


def test_p1_client_retries_http_exception_with_diagnosis(tmp_path):
    """名单客户端遇到半截响应：按配置重试，最终 FetchError 带分类结论（不是裸英文异常）。

    弄红：删掉 ``client._open_once`` 的 ``except http.client.HTTPException`` ⇒ 异常原样冒出
    （``get_bytes`` 不重试、不抛 FetchError），本条红。
    """
    import http.client

    clock = _FakeClock()
    opener = _RaisingOpener(http.client.IncompleteRead(b"part"))
    client = client_module.RateLimitedClient(cfg=_config(tmp_path, tmp_path / "archive"),
                                             sleep=clock.sleep, clock=clock.clock, opener=opener)
    with pytest.raises(client_module.FetchError) as excinfo:
        client.get_bytes("https://profile.wg.360.cn/wstop/index")
    assert opener.calls == client.retries == 3
    diagnosis = excinfo.value.diagnosis
    assert diagnosis is not None and diagnosis.kind == net_errors.KIND_HTTP_PROTOCOL
    assert "响应被截断" in str(excinfo.value)


def test_p1_clan_client_wraps_http_exception_as_chinese_error(tmp_path):
    """军团客户端遇到半截响应：抛中文 ``ClanApiError``（kind=network），不穿出英文异常。

    弄红：删掉 ``clan._request_once`` 的 HTTPException 分支 ⇒ IncompleteRead 原样冒出，本条红。
    """
    import http.client

    clock = _FakeClock()
    client = clan_module.ClanClient(config=_config(tmp_path, tmp_path / "archive"),
                                    opener=_RaisingOpener(http.client.IncompleteRead(b"x")),
                                    sleep=clock.sleep, clock=clock.clock)
    with pytest.raises(clan_module.ClanApiError) as excinfo:
        client.fetch_clan_info(38954)
    assert excinfo.value.kind == "network"
    assert "截断" in str(excinfo.value)


class _HttpBrokenClient:
    """更新流程的假客户端：get_text 抛 http.client.IncompleteRead（模拟半截响应）。"""

    def __init__(self, error):
        self.error = error

    def get_text(self, url, params=None):
        raise self.error

    def get_bytes(self, url, params=None):  # pragma: no cover - 本用例走不到下载分支
        raise self.error


def test_p1_update_survives_http_exception(tmp_path):
    """更新检查遇到半截响应：返回失败结果（中文提示），不把异常抛给调用方。

    弄红：把 ``ensure_fresh`` 的 except 元组去掉 ``http.client.HTTPException`` ⇒
    IncompleteRead 直接穿出，``pytest.raises`` 之外的 assert 全部走不到，本条红。
    """
    import http.client

    archive = _seed_archive(tmp_path)
    cfg = _config(tmp_path, archive)
    conn = db.connect(cfg.db_path)
    try:
        seed = FakeClient(_index_text("2026-11-01", ["2026-11-01"], _items("2026-11-01", ["种子玩家甲"])))
        update_module.ensure_fresh(conn, now=NOW, cfg=cfg, client=seed)
        result = update_module.ensure_fresh(
            conn, now=NOW + timedelta(hours=7), force=True, cfg=cfg,
            client=_HttpBrokenClient(http.client.IncompleteRead(b"x")))
        assert result.ok is False
        assert result.message and "失败" in result.message
        assert any("更新名单失败" in error for error in result.errors)
    finally:
        conn.close()


# =============================================================== P1-6
class FakeClient:
    """更新流程假客户端：index 文本 + 按批次日返回 CSV 字节；可整体注入异常。"""

    def __init__(self, index_text="", csv_map=None, error=None):
        self.index_text = index_text
        self.csv_map = dict(csv_map or {})
        self.error = error
        self.text_calls = 0
        self.byte_calls = 0

    def get_text(self, url, params=None):
        self.text_calls += 1
        if self.error is not None:
            raise self.error
        return self.index_text

    def get_bytes(self, url, params=None):
        self.byte_calls += 1
        if self.error is not None:
            raise self.error
        return self.csv_map[url.rsplit("day=", 1)[-1]]


def _index_text(date, days, items):
    return json.dumps({"data": {"date": date, "days": days, "count": len(items),
                                "items": items}}, ensure_ascii=False)


def _items(date, names, with_wgid=True):
    """构造 index items；``with_wgid=False`` 时不带 ID（本组用例只想验 CSV 校验，不引入 ID 补录行）。"""
    return [{"id": index + 1, "nickname": name, "reason": "违规使用脚本", "duration": "永久",
             "day": date, "wgid": (7050000000 + index) if with_wgid else None}
            for index, name in enumerate(names)]


def _csv_bytes(names, day):
    return (CSV_HEADER + "".join("%s,违规使用脚本,永久,%s\n" % (name, day)
                                 for name in names)).encode("utf-8-sig")


def _seed_archive(tmp_path: Path) -> Path:
    """本地归档：1 期 CSV + 同批 wgid JSON（模拟本机已有 archive）。"""
    archive = tmp_path / "archive"
    (archive / "csv").mkdir(parents=True, exist_ok=True)
    (archive / "csv" / "2026-11-01.csv").write_bytes(
        _csv_bytes(["种子玩家甲", "种子玩家乙"], "2026-11-01"))
    _write_wgid_json(archive / "wgid" / "2026-11-01.json", "2026-11-01",
                     _items("2026-11-01", ["种子玩家甲", "种子玩家乙"]))
    return archive


def _config(tmp_path: Path, archive) -> Config:
    return Config(project_root=tmp_path, archive_dir=Path(archive),
                  db_path=tmp_path / "wotban-fix.db", data_dir=tmp_path, log_dir=tmp_path)


def test_p1_bad_csv_response_is_not_archived(tmp_path):
    """官方返回 200 + 一页 HTML：不许落盘成该期名单，要明确报失败；重试拿到好内容后成功。

    弄红：把 ``update._import_new_day`` 改回「先 ``save_csv_bytes`` 再解析」⇒ 坏文件被永久
    归档、``result.ok`` 为 True（本条红）；之后每次更新都复用坏文件（永不重下）。
    """
    archive = _seed_archive(tmp_path)
    cfg = _config(tmp_path, archive)
    conn = db.connect(cfg.db_path)
    try:
        seed = FakeClient(_index_text("2026-11-01", ["2026-11-01"],
                                      _items("2026-11-01", ["种子玩家甲"])))
        update_module.ensure_fresh(conn, now=NOW, cfg=cfg, client=seed)
        rows_before = bans.count_bans(conn)

        broken = FakeClient(
            _index_text("2026-11-15", ["2026-11-15", "2026-11-01"],
                        _items("2026-11-15", ["新批玩家甲"], with_wgid=False)),
            csv_map={"2026-11-15": b"<html><body>maintenance</body></html>"})
        result = update_module.ensure_fresh(conn, now=NOW + timedelta(hours=7), force=True,
                                            cfg=cfg, client=broken)
        assert result.ok is False, "坏内容被当成更新成功"
        assert "CSV" in result.message
        assert not (Path(archive) / "csv" / "2026-11-15.csv").exists(), "坏内容被永久归档了"
        assert bans.count_bans(conn) == rows_before

        good = FakeClient(
            _index_text("2026-11-15", ["2026-11-15", "2026-11-01"],
                        _items("2026-11-15", ["新批玩家甲"], with_wgid=False)),
            csv_map={"2026-11-15": _csv_bytes(["新批玩家甲", "新批玩家乙"], "2026-11-15")})
        result = update_module.ensure_fresh(conn, now=NOW + timedelta(hours=9), force=True,
                                            cfg=cfg, client=good)
        assert result.ok, result.errors
        assert (Path(archive) / "csv" / "2026-11-15.csv").is_file()
        assert bans.count_bans(conn) == rows_before + 2
    finally:
        conn.close()


def test_p1_existing_bad_archive_csv_is_reported(tmp_path):
    """归档里已经存在的坏 CSV（历史误落盘）：不许静默当成「本期无新增」，要报「不可用」。

    弄红：去掉 ``_import_new_day`` 里既存文件的解析校验 ⇒ ``result.ok`` 为 True（本条红）。
    """
    archive = _seed_archive(tmp_path)
    (Path(archive) / "csv" / "2026-11-15.csv").write_bytes(b"<html>old garbage</html>")
    cfg = _config(tmp_path, archive)
    conn = db.connect(cfg.db_path)
    try:
        seed = FakeClient(_index_text("2026-11-01", ["2026-11-01"],
                                      _items("2026-11-01", ["种子玩家甲"])))
        update_module.ensure_fresh(conn, now=NOW, cfg=cfg, client=seed)
        rows_before = bans.count_bans(conn)
        client = FakeClient(_index_text("2026-11-15", ["2026-11-15", "2026-11-01"],
                                        _items("2026-11-15", ["新批玩家甲"], with_wgid=False)))
        result = update_module.ensure_fresh(conn, now=NOW + timedelta(hours=7), force=True,
                                            cfg=cfg, client=client)
        assert result.ok is False
        assert "归档" in result.message and "CSV" in result.message
        assert client.byte_calls == 0, "归档已有文件时不应下载，但坏文件必须报错"
        assert bans.count_bans(conn) == rows_before
    finally:
        conn.close()


# =============================================================== P1-7
def test_p1_replace_clan_members_rolls_back_on_failure():
    """军团成员覆盖写失败时必须回滚：DELETE 不能被下一次 commit 带出去（否则档案显示 0 人）。

    弄红：删掉 ``replace_clan_members`` 的 savepoint 回滚 ⇒ 后续 ``set_meta`` 的 commit 会把
    挂起的 DELETE 提交掉，成员行变 0（本条红）。
    """
    conn = db.connect(":memory:")
    try:
        assert db.save_clan(conn, 38954, tag="T", name="军团", members_count=2) is True
        assert db.replace_clan_members(conn, 38954, [
            {"account_id": 1, "account_name": "甲", "role": "commander"},
            {"account_id": 2, "account_name": "乙", "role": "private"},
        ]) == 2
        # 让这次覆盖写注定失败：INSERT 一律 ABORT（DELETE 已经执行）
        conn.execute("CREATE TRIGGER fail_clan_members BEFORE INSERT ON clan_members "
                     "BEGIN SELECT RAISE(ABORT, 'boom'); END")
        conn.commit()
        written = db.replace_clan_members(conn, 38954, [
            {"account_id": 3, "account_name": "丙", "role": "private"}])
        assert written == 0
        # 任意下一次 commit（这里用 set_meta）不得把挂起的 DELETE 带出去
        db.set_meta(conn, "rollback_probe", 1)
        rows = conn.execute("SELECT account_id FROM clan_members WHERE clan_id = 38954 "
                            "ORDER BY account_id").fetchall()
        assert [row[0] for row in rows] == [1, 2], "覆盖写失败后成员快照被清空（DELETE 未回滚）"
    finally:
        conn.close()


# =============================================================== P1-8
MAGIC = bytes.fromhex("12323411")
RECORDER_DBID = 1000000004


def _replay_meta(battle_time="15.11.2026 00:42:32", players=None):
    players = players or [("玩家甲", 1, "uk:GB134_Gryphon"), ("玩家乙", 2, "germany:G42_Maus")]
    vehicles = {}
    for index, (name, team, vehicle_type) in enumerate(players, start=1):
        vehicles[str(index)] = {"name": name, "clanAbbrev": "K-G", "team": team,
                                "vehicleType": vehicle_type}
    return {
        "clientVersionFromXml": "坦克世界 v.2.4.1.1 #994",
        "dateTime": battle_time,
        "mapName": "02_malinovka",
        "battleType": 1,
        "playerID": RECORDER_DBID,
        "playerName": "测试玩家",
        "vehicles": vehicles,
    }


def _replay_results(dbid_names=None):
    dbid_names = dbid_names or [(RECORDER_DBID, "玩家甲"), (RECORDER_DBID + 1, "玩家乙")]
    players, vehicles = {}, {}
    for index, (dbid, name) in enumerate(dbid_names, start=1):
        players[str(dbid)] = {"name": name, "realName": name, "team": 1 if index == 1 else 2}
        vehicles[str(index)] = [{"accountDBID": dbid}]
    return [{"arenaUniqueID": 10973119249944463, "players": players, "vehicles": vehicles,
             "common": {"duration": 900, "winnerTeam": 1, "arenaTypeID": 2}}]


def _write_replay(path: Path, results=None) -> Path:
    """写一个可解析的合成录像（完整局 = meta + results 两个数据块）。"""
    blocks = [json.dumps(_replay_meta(), ensure_ascii=False).encode("utf-8")]
    if results is not None:
        blocks.append(json.dumps(results, ensure_ascii=False).encode("utf-8"))
    payload = MAGIC + struct.pack("<I", len(blocks))
    for block in blocks:
        payload += struct.pack("<I", len(block)) + block
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload + b"\x00" * 32)
    return path


def _scan_config(tmp_path: Path, replay_dir: Path) -> Config:
    return Config(project_root=tmp_path, replay_dir=replay_dir,
                  db_path=tmp_path / "scan.db")


def test_p1_cached_scan_uses_one_query_and_writes_nothing(tmp_path):
    """增量缓存命中：每文件只 1 条 replays 查询，且不再产生任何写入（aliases 也不重写）。

    弄红：把 ``find_cached`` 换回「SELECT id -> load_detail(SELECT * -> SELECT battle_players)」
    两条读 SQL，或让缓存命中仍走 ``ON CONFLICT DO UPDATE`` 写 aliases ⇒ 断言分别变红。
    """
    replay_dir = tmp_path / "replays"
    _write_replay(replay_dir / "20261115_0042_complete.wotreplay", _replay_results())
    cfg = _scan_config(tmp_path, replay_dir)
    conn = db.connect(":memory:")
    try:
        first = scanner.scan_replays(config=cfg, conn=conn)
        assert first.stats.parsed == 1 and first.stats.cached == 0
        assert conn.execute("SELECT COUNT(*) AS n FROM aliases").fetchone()["n"] == 2

        statements = []
        conn.set_trace_callback(statements.append)
        changes_before = conn.total_changes
        second = scanner.scan_replays(config=cfg, conn=conn)
        conn.set_trace_callback(None)
        assert second.stats.cached == 1
        replays_reads = [sql for sql in statements if "FROM replays" in sql]
        assert len(replays_reads) == 1, "缓存命中路径仍在跑多条 replays 查询：%s" % replays_reads
        assert conn.total_changes == changes_before, "缓存命中仍在写库（aliases 被无条件重写）"
        assert second.stats.aliases_written == 2  # 语义 =「确保就绪的条数」，不虚报新增
    finally:
        conn.close()


def test_p1_cached_scan_repairs_missing_aliases(tmp_path):
    """缓存命中也必须能补历史缺口（aliases 被清空时）——语义不是「直接跳过」。

    弄红：把缓存命中改成「完全不调用 upsert_aliases」⇒ 本用例红（aliases 补不回来）。
    """
    replay_dir = tmp_path / "replays"
    _write_replay(replay_dir / "20261115_0042_complete.wotreplay", _replay_results())
    cfg = _scan_config(tmp_path, replay_dir)
    conn = db.connect(":memory:")
    try:
        scanner.scan_replays(config=cfg, conn=conn)
        conn.execute("DELETE FROM aliases")
        conn.commit()
        assert conn.execute("SELECT COUNT(*) AS n FROM aliases").fetchone()["n"] == 0
        result = scanner.scan_replays(config=cfg, conn=conn)
        assert result.stats.cached == 1
        assert conn.execute("SELECT COUNT(*) AS n FROM aliases").fetchone()["n"] == 2
    finally:
        conn.close()
