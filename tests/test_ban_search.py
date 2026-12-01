# -*- coding: utf-8 -*-
"""T2 名单检索测试（范围收窄版 2026-11-27）：昵称/账号 ID 检索 + 分组展示 + 时长展示归一化。

覆盖（对齐 task-2 rev3 收窄后的要求）：
- 查询：exact / prefix / contains 三级匹配与排序（exact 优先，同档按最近批次 / 记录数降序）；
- LIKE 特殊字符 ``%`` / ``_`` / ``\\`` 转义；全角 / 大小写 / NFKC 规范化；纯数字 ID 与回退；
- 记录：按封禁日期降序返回，字段含批次日 / 原因 / 时长 / 来源链接（UI 直接消费）；
- 同一昵称多条记录归为一行展示（仅展示便利，不做「玩家去重」功能断言）；
- 分页 limit/offset/truncated 与候选记录上限；空关键词 / 空库 / 数据库异常；
- duration 乱码**展示层**归一化（姘镐箙 / 姘镐箙灏佺<U+E6E6> -> 永久），不做永久统计/筛选；
- service 层中文错误、线程安全、mock 模式；真实库只读冒烟（无库自动 skip；
  T15 防抖：冷页缓存抖动不计入断言，**预热后量热态 ≤1s**）。

真库只读口径：``data/wotban.db`` 一律用 ``sqlite3`` URI ``mode=ro`` 打开，绝不写入。
"""
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src import models  # noqa: E402
from src.app.service import AppService, ServiceError  # noqa: E402
from src.config import Config, load_config  # noqa: E402
from src.store import bans, db  # noqa: E402

DEFAULT_REASON = "违规使用脚本"
SOURCE_URL_TEMPLATE = "https://profile.wg.360.cn/wstop/down?day=%s"


# ---------------------------------------------------------------- 造数工具
def _make_conn(rows: list):
    """内存名单库 + 批量插入；rows 项 = ``(batch_day, nickname, duration[, wgid[, reason]])``。"""
    conn = db.connect(":memory:")
    _insert_bans(conn, rows)
    return conn


def _insert_bans(conn, rows: list) -> None:
    payload = []
    for item in rows:
        batch_day, nickname, duration = item[0], item[1], item[2]
        wgid = item[3] if len(item) > 3 else None
        reason = item[4] if len(item) > 4 else DEFAULT_REASON
        payload.append((batch_day, SOURCE_URL_TEMPLATE % batch_day, nickname, reason, duration, wgid))
    conn.executemany(
        "INSERT OR IGNORE INTO bans(batch_day, source_type, source_url, nickname, reason, "
        "duration, ban_times, wgid) VALUES(?, 'csv', ?, ?, ?, ?, 1, ?)",
        payload,
    )
    conn.commit()


def _make_service(tmp_path: Path, rows: list) -> AppService:
    """临时库 + AppService（真实模式：本仓库数据模块齐全）。"""
    cfg = Config(db_path=tmp_path / "service-search.db")
    conn = db.connect(cfg.db_path)
    _insert_bans(conn, rows)
    conn.close()
    return AppService(cfg=cfg)


# 排序 / 三级匹配 / 记录降序 用同一份数据集。
SORT_ROWS = [
    # exact 组：3 条记录（验证记录按封禁日期降序返回）
    ("2020-08-14", "幽灵猎手", "7天"),
    ("2022-05-01", "幽灵猎手", "7天"),
    ("2026-11-06", "幽灵猎手", "7天"),
    # prefix 组
    ("2026-10-21", "幽灵猎手2号", "永久"),
    ("2024-03-27", "幽灵猎手2号", "7天"),
    # contains 组
    ("2025-01-01", "老幽灵猎手", "30天"),
    # 排序：同档按最近批次日期降序
    ("2026-09-01", "测试甲", "7天"),
    ("2026-08-01", "测试乙", "7天"),
    ("2026-02-01", "测试丙", "7天"),
    ("2022-01-01", "测试丁", "7天"),
    # 排序：最近批次日相同时按记录数降序
    ("2026-03-01", "排序甲", "7天"),
    ("2025-03-01", "排序甲", "7天"),
    ("2026-03-01", "排序乙", "7天"),
]

ID_ROWS = [
    # 有 ID 的最新记录 + 同昵称无 ID 历史记录（按昵称归为一行展示）
    ("2026-11-06", "红名玩家", "永久", 1000000006),
    ("2022-08-09", "红名玩家", "永久", None),
    ("2021-10-25", "红名玩家", "7天", None),
    # 纯数字昵称：wgid 未命中时回退昵称检索用
    ("2026-11-06", "123456789", "7天", None),
    ("2026-11-06", "玩家123", "7天", None),
]

SPECIAL_ROWS = [
    ("2026-11-06", "100%_玩家", "永久"),
    ("2025-11-06", "100%_玩家", "7天"),
    ("2026-11-06", "a_b", "7天"),
    ("2026-11-06", "a\\b", "7天"),
    ("2026-11-06", "普通玩家", "7天"),
]

FULLWIDTH_ROWS = [
    # 真实库里全角字母常与半角下划线 / 数字混排（GLOB 兜底要能命中）
    ("2026-11-06", "ＲＥ_1000000006", "永久"),
    ("2026-11-06", "GhostShell", "7天"),
]


@pytest.fixture()
def conn():
    connection = _make_conn(SORT_ROWS)
    yield connection
    connection.close()


# ---------------------------------------------------------------- 1. 三级匹配与排序
def test_exact_prefix_contains_order(conn):
    """exact < prefix < contains：exact 即使记录更少也排第一。"""
    result = bans.search_bans(conn, "幽灵猎手")
    assert result.total_players == 3
    assert [player.match_mode for player in result.players] == [
        models.BAN_SEARCH_MODE_EXACT,
        models.BAN_SEARCH_MODE_PREFIX,
        models.BAN_SEARCH_MODE_CONTAINS,
    ]
    assert [player.nickname for player in result.players] == [
        "幽灵猎手", "幽灵猎手2号", "老幽灵猎手",
    ]
    assert result.match_mode == models.BAN_SEARCH_MODE_EXACT


def test_sort_by_recent_batch_day_desc(conn):
    """同档排序：最近封禁批次日期降序。"""
    result = bans.search_bans(conn, "测试")
    assert [player.nickname for player in result.players] == [
        "测试甲", "测试乙", "测试丙", "测试丁",
    ]
    days = [player.latest_batch_day for player in result.players]
    assert days == sorted(days, reverse=True)


def test_sort_by_record_count_when_same_latest_day(conn):
    """同档且最近批次日相同时：记录数降序。"""
    result = bans.search_bans(conn, "排序")
    assert [player.nickname for player in result.players] == ["排序甲", "排序乙"]
    assert result.players[0].record_count > result.players[1].record_count


def test_records_sorted_by_batch_day_desc(conn):
    """每组返回的记录按封禁日期降序（同日期 id 降序）；记录字段含批次 / 原因 / 时长 / 来源链接。"""
    result = bans.search_bans(conn, "幽灵猎手")
    exact = result.players[0]
    assert [record.batch_day for record in exact.records] == [
        "2026-11-06", "2022-05-01", "2020-08-14",
    ]
    for player in result.players:
        days = [record.batch_day for record in player.records]
        assert days == sorted(days, reverse=True)
    first = exact.records[0]
    assert isinstance(first, models.BanRecord)
    assert first.nickname == "幽灵猎手"
    assert first.reason == DEFAULT_REASON
    assert first.duration == "7天"
    assert "wstop/down" in (first.source_url or "")


def test_model_contract_fields():
    """模型契约：UI 需要的字段齐全 + 匹配方式中文标签。"""
    hit_fields = set(models.BanPlayerHit.__dataclass_fields__)
    assert {"nickname", "matched_nickname", "wgid", "record_count", "first_batch_day",
            "latest_batch_day", "durations", "records", "match_mode"} <= hit_fields
    record_fields = set(models.BanRecord.__dataclass_fields__)
    assert {"batch_day", "nickname", "reason", "duration", "source_url", "wgid"} <= record_fields
    result_fields = set(models.BanSearchResult.__dataclass_fields__)
    assert {"players", "total_players", "total_records", "limit", "offset",
            "truncated", "message"} <= result_fields
    assert models.BAN_SEARCH_MODE_LABELS[models.BAN_SEARCH_MODE_EXACT] == "昵称完全匹配"
    assert models.BAN_SEARCH_MODE_LABELS[models.BAN_SEARCH_MODE_ID] == "账号 ID 精确命中"


# ---------------------------------------------------------------- 2. LIKE 转义 / 特殊字符
def test_like_special_chars_escaped(monkeypatch):
    """LIKE 转义判据（T25 防恒真）：转义函数独立期望值 + 未转义会误命中的真实查询。

    旧版本只断言 ``search_bans`` 的最终命中数：``_aggregate_search_groups`` 里的
    「关键词必须包含于规范昵称」自检会把未转义 LIKE 的误命中再次过滤掉，所以**删掉转义仍绿**
    （T9 审计查出的恒真判据）。现在补两类能弄红的判据：
    1) 直接比对 ``_like_escape`` 输出与按「SQLite LIKE + ``ESCAPE '\\'``」语义**独立手写**的期望值；
    2) 端到端用例：把候选上限压到 2，让未转义通配符先吃掉「最近但不含关键词」的无关行，
       转义正确时含 ``%`` / ``_`` 的昵称仍能命中；未转义则真实命中被候选上限裁掉 -> 命中 0。
    弄红法：把 ``src/store/bans.py::_like_escape`` 改成原样返回（或删掉 SQL 里的 ``ESCAPE``）——
    本测试立即红；恢复后绿（隔离副本记录见任务报告）。
    """
    # (1) 转义函数独立期望值：期望值按 LIKE 语义手写，不用被测函数生成，避免自证恒真。
    assert bans._like_escape("%") == r"\%"
    assert bans._like_escape("_") == r"\_"
    assert bans._like_escape(r"a\b") == r"a\\b"
    assert bans._like_escape("100%_玩家") == r"100\%\_玩家"
    assert bans._like_escape("正常昵称") == "正常昵称"
    assert bans._like_escape("") == ""

    # (2) 常规语义：% / _ 按字面量匹配，不当通配符。
    connection = _make_conn(SPECIAL_ROWS)
    try:
        percent = bans.search_bans(connection, "%")
        assert percent.total_players == 1, "只有昵称含字面 % 的玩家应命中"
        assert percent.players[0].nickname == "100%_玩家"

        underscore = bans.search_bans(connection, "_")
        assert underscore.total_players == 2, "只有昵称含字面 _ 的玩家应命中（100%_玩家 / a_b）"
        assert sorted(player.nickname for player in underscore.players) == ["100%_玩家", "a_b"]

        prefix = bans.search_bans(connection, "100%_玩")
        assert prefix.players[0].match_mode == models.BAN_SEARCH_MODE_PREFIX
        assert prefix.players[0].nickname == "100%_玩家"
    finally:
        connection.close()

    # (3) 端到端「未转义会误命中」用例：真实命中记录 id 最小（最早），无关行更新（id 更大）；
    #     候选上限压到 2 时，未转义的 LIKE '%%%' / '%_%' 会命中全部行并按 id 倒序裁掉真实命中。
    monkeypatch.setattr(bans, "BAN_SEARCH_CANDIDATE_CAP", 2)
    percent_rows = [("2020-01-01", "100%玩家", "7天")]
    percent_rows += [("2026-03-%02d" % (index + 1), "无关新昵称%02d" % index, "7天")
                    for index in range(5)]
    connection = _make_conn(percent_rows)
    try:
        percent = bans.search_bans(connection, "%")
        assert percent.total_players == 1, "转义正确时应命中字面 % 昵称（未转义会被候选上限裁成 0）"
        assert percent.players[0].nickname == "100%玩家"
        assert percent.candidate_capped is False
    finally:
        connection.close()

    underscore_rows = [("2020-01-01", "a_b", "7天")]
    underscore_rows += [("2026-04-%02d" % (index + 1), "无关新昵称B%02d" % index, "7天")
                        for index in range(5)]
    connection = _make_conn(underscore_rows)
    try:
        underscore = bans.search_bans(connection, "_")
        assert underscore.total_players == 1, "转义正确时应命中字面 _ 昵称（未转义会被候选上限裁成 0）"
        assert underscore.players[0].nickname == "a_b"
        assert underscore.candidate_capped is False
    finally:
        connection.close()


def test_like_backslash_escaped():
    """反斜杠昵称可按字面量精确查询。"""
    connection = _make_conn(SPECIAL_ROWS)
    try:
        result = bans.search_bans(connection, "a\\b")
        assert result.total_players == 1
        assert result.players[0].nickname == "a\\b"
        assert result.players[0].match_mode == models.BAN_SEARCH_MODE_EXACT
    finally:
        connection.close()


# ---------------------------------------------------------------- 3. 数字 ID / 回退 / 全角大小写
def test_numeric_keyword_wgid_search():
    """纯数字且长度合理 -> wgid 精确查；记录按日期降序并带来源链接。"""
    connection = _make_conn(ID_ROWS)
    try:
        result = bans.search_bans(connection, "1000000006")
        assert result.keyword_kind == models.BAN_SEARCH_KEYWORD_ID
        assert result.match_mode == models.BAN_SEARCH_MODE_ID
        assert result.total_players == 1
        player = result.players[0]
        assert player.wgid == 1000000006
        assert player.records
        assert [record.batch_day for record in player.records] == [
            "2026-11-06", "2022-08-09", "2021-10-25",
        ]
        assert [record.wgid for record in player.records].count(1000000006) == 1
        assert "wstop/down" in (player.records[0].source_url or "")
    finally:
        connection.close()


def test_numeric_keyword_fallback_to_nickname():
    """wgid 未命中时回退昵称检索（message 说明），纯数字昵称可精确命中。"""
    connection = _make_conn(ID_ROWS)
    try:
        result = bans.search_bans(connection, "123456789")
        assert result.keyword_kind == models.BAN_SEARCH_KEYWORD_ID
        assert result.total_players == 1
        assert result.players[0].nickname == "123456789"
        assert result.players[0].match_mode == models.BAN_SEARCH_MODE_EXACT
        assert "未找到账号 ID" in result.message
    finally:
        connection.close()


def test_short_numeric_keyword_is_nickname():
    """长度不足 5 位的纯数字按昵称检索（否则「123」会被误当账号 ID）。"""
    connection = _make_conn(ID_ROWS)
    try:
        result = bans.search_bans(connection, "123")
        assert result.keyword_kind == models.BAN_SEARCH_KEYWORD_NICKNAME
        assert result.total_players == 2
        assert [player.match_mode for player in result.players] == [
            models.BAN_SEARCH_MODE_PREFIX, models.BAN_SEARCH_MODE_CONTAINS,
        ]
    finally:
        connection.close()


def test_fullwidth_and_ascii_case_normalized():
    """全角 / 半角混排昵称与 ASCII 大小写经规范化后仍按 exact 命中。"""
    connection = _make_conn(FULLWIDTH_ROWS)
    try:
        halfwidth = bans.search_bans(connection, "RE_1000000006")
        assert halfwidth.total_players == 1
        assert halfwidth.players[0].nickname == "ＲＥ_1000000006"
        assert halfwidth.players[0].match_mode == models.BAN_SEARCH_MODE_EXACT

        fullwidth = bans.search_bans(connection, "ＲＥ_1000000006")
        assert fullwidth.players[0].match_mode == models.BAN_SEARCH_MODE_EXACT

        lower_case = bans.search_bans(connection, "ghostshell")
        assert lower_case.players[0].nickname == "GhostShell"
        assert lower_case.players[0].match_mode == models.BAN_SEARCH_MODE_EXACT
    finally:
        connection.close()


# ---------------------------------------------------------------- 4. duration 展示层归一化
@pytest.mark.parametrize("raw,expected", [
    ("永久", "永久"),
    ("永久封禁", "永久"),
    ("永封", "永久"),
    ("永 久", "永久"),
    ("姘镐箙", "永久"),                     # 真实库 1,257 条（「永久」GBK 误读）
    ("姘镐箙灏佺\ue6e6", "永久"),           # 真实库 106 条（「永久封禁」GBK 误读 + 私用区）
    ("7日", "7天"),
    ("封禁7天", "7天"),
    ("7 天", "7天"),
    ("30日", "30天"),
    ("封禁30天", "30天"),
    ("第1次封禁", "第1次封禁"),
    ("", ""),
    (None, ""),
])
def test_normalize_duration_display(raw, expected):
    """时长展示层归一化：乱码 / 同义写法收敛，未知写法保留原文。"""
    assert bans.normalize_duration(raw) == expected


def test_search_result_duration_display_normalized():
    """检索结果的 durations 展示为归一化值；records 内保留原始库值（只做展示层转换）。"""
    rows = [
        ("2026-11-06", "乱码玩家", "姘镐箙"),
        ("2025-01-01", "乱码玩家", "姘镐箙灏佺\ue6e6"),
        ("2024-01-01", "乱码玩家", "7天"),
    ]
    connection = _make_conn(rows)
    try:
        result = bans.search_bans(connection, "乱码玩家")
        player = result.players[0]
        assert player.durations == ["永久", "7天"]
        raw_values = [record.duration for record in player.records]
        assert "姘镐箙" in raw_values and "姘镐箙灏佺\ue6e6" in raw_values
    finally:
        connection.close()


# ---------------------------------------------------------------- 5. 分页 / 上限 / 空库 / 异常
def test_pagination_contract():
    """limit/offset 只截断分组数；total_players 是全部命中数，truncated 表示还有更多。"""
    rows = [("2026-11-%02d" % (index + 1), "测试玩家%02d" % index, "7天") for index in range(5)]
    connection = _make_conn(rows)
    try:
        page1 = bans.search_bans(connection, "测试玩家", limit=2)
        assert page1.limit == 2 and page1.offset == 0
        assert page1.total_players == 5 and len(page1.players) == 2
        assert page1.truncated is True
        assert [player.nickname for player in page1.players] == ["测试玩家04", "测试玩家03"]

        page2 = bans.search_bans(connection, "测试玩家", limit=2, offset=2)
        assert [player.nickname for player in page2.players] == ["测试玩家02", "测试玩家01"]
        assert page2.truncated is True

        page3 = bans.search_bans(connection, "测试玩家", limit=2, offset=4)
        assert [player.nickname for player in page3.players] == ["测试玩家00"]
        assert page3.truncated is False

        clamped = bans.search_bans(connection, "测试玩家", limit=9999)
        assert clamped.limit == models.BAN_SEARCH_MAX_LIMIT
    finally:
        connection.close()


def test_candidate_cap_truncation(monkeypatch):
    """候选记录上限：超宽关键词只取最近记录，并标记 candidate_capped / truncated。"""
    rows = [("2026-11-%02d" % (index + 1), "上限测试%d" % index, "7天") for index in range(5)]
    connection = _make_conn(rows)
    monkeypatch.setattr(bans, "BAN_SEARCH_CANDIDATE_CAP", 2)
    try:
        result = bans.search_bans(connection, "上限测试")
        assert result.candidate_capped is True
        assert result.truncated is True
        assert result.total_records == 2
        assert "上限" in result.message
    finally:
        connection.close()


def test_empty_library_returns_empty_result():
    """空库：返回空结果 + 中文提示，不抛异常。"""
    connection = db.connect(":memory:")
    try:
        result = bans.search_bans(connection, "任意昵称")
        assert result.total_players == 0
        assert result.total_records == 0
        assert result.players == []
        assert result.match_mode == models.BAN_SEARCH_MODE_NONE
        assert "未找到" in result.message
        assert result.truncated is False
    finally:
        connection.close()


def test_empty_and_invalid_keyword_raise():
    """空 / 纯空白 / 超长关键词 -> ValueError（中文提示）。"""
    connection = _make_conn(SORT_ROWS)
    try:
        for keyword in ("", "   ", "\t\n", None):
            with pytest.raises(ValueError):
                bans.search_bans(connection, keyword)
        with pytest.raises(ValueError):
            bans.search_bans(connection, "长" * (models.BAN_SEARCH_MAX_KEYWORD_LEN + 1))
        with pytest.raises(ValueError):
            bans.search_bans(connection, "测试", limit="abc")
        with pytest.raises(ValueError):
            bans.search_bans(connection, "测试", offset="abc")
    finally:
        connection.close()


def test_store_sql_error_propagates():
    """数据库异常由 store 原样抛出（service 层负责转中文 ServiceError）。"""
    connection = db.connect(":memory:")
    connection.close()
    with pytest.raises(sqlite3.Error):
        bans.search_bans(connection, "任意昵称")


# ---------------------------------------------------------------- 6. Service 层契约
def test_service_search_contract(tmp_path):
    """service 返回可被 UI 直接渲染的 BanSearchResult（类型 / 字段 / 排序 / 耗时）。"""
    service = _make_service(tmp_path, SORT_ROWS)
    try:
        result = service.search_bans("幽灵猎手", limit=10)
        assert isinstance(result, models.BanSearchResult)
        assert result.mock is False
        assert result.keyword == "幽灵猎手"
        assert result.limit == 10 and result.offset == 0
        assert result.total_players == 3
        assert isinstance(result.players[0], models.BanPlayerHit)
        assert isinstance(result.players[0].records[0], models.BanRecord)
        assert [player.match_mode for player in result.players] == [
            models.BAN_SEARCH_MODE_EXACT,
            models.BAN_SEARCH_MODE_PREFIX,
            models.BAN_SEARCH_MODE_CONTAINS,
        ]
        assert result.players[0].records
        assert result.players[0].records[0].source_url
        assert result.message
        assert result.elapsed_ms >= 0.0
        assert result.truncated is False
    finally:
        service.dispose()


def test_service_empty_keyword_and_paging_errors(tmp_path):
    """空关键词 / 非法 limit / 非法 offset / 超长关键词 -> 中文 ServiceError。"""
    service = _make_service(tmp_path, SORT_ROWS)
    try:
        with pytest.raises(ServiceError):
            service.search_bans("")
        with pytest.raises(ServiceError):
            service.search_bans("   ")
        with pytest.raises(ServiceError):
            service.search_bans(None)
        for bad_limit in (0, -1, models.BAN_SEARCH_MAX_LIMIT + 1, "abc"):
            with pytest.raises(ServiceError):
                service.search_bans("测试", limit=bad_limit)
        with pytest.raises(ServiceError):
            service.search_bans("测试", offset=-5)
        with pytest.raises(ServiceError):
            service.search_bans("测试", offset="abc")
        with pytest.raises(ServiceError) as info:
            service.search_bans("长" * (models.BAN_SEARCH_MAX_KEYWORD_LEN + 1))
        assert "关键词过长" in str(info.value)
    finally:
        service.dispose()


def test_service_empty_library(tmp_path):
    """空库 service 检索：空结果 + 提示，不抛异常。"""
    service = _make_service(tmp_path, [])
    try:
        result = service.search_bans("不存在的玩家")
        assert result.total_players == 0
        assert result.players == []
        assert "未找到" in result.message
    finally:
        service.dispose()


def test_service_db_error_wrapped_as_service_error(tmp_path):
    """数据库异常 -> ServiceError（中文提示含「查询名单失败」）。"""
    service = _make_service(tmp_path, SORT_ROWS)
    try:
        service._local.conn = db.connect(":memory:")
        service._local.conn.close()
        with pytest.raises(ServiceError) as info:
            service.search_bans("幽灵猎手")
        assert "查询名单失败" in str(info.value)
    finally:
        service.dispose()


def test_service_mock_mode():
    """mock 模式：返回空结果 + 演示提示（不读真实库），空关键词仍报错。"""
    service = AppService(mock=True)
    try:
        result = service.search_bans("任意昵称")
        assert isinstance(result, models.BanSearchResult)
        assert result.mock is True
        assert result.players == []
        assert "演示" in result.message
        with pytest.raises(ServiceError):
            service.search_bans("")
    finally:
        service.dispose()


def test_service_thread_safety(tmp_path):
    """多线程并发检索：每线程独立连接，结果一致、无异常。"""
    service = _make_service(tmp_path, SORT_ROWS)
    try:
        def worker() -> models.BanSearchResult:
            return service.search_bans("测试", limit=10)

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = [future.result() for future in [pool.submit(worker) for _ in range(8)]]
        assert {result.total_players for result in results} == {4}
        assert all(len(result.players) == 4 for result in results)
        assert {result.players[0].nickname for result in results} == {"测试甲"}
    finally:
        service.dispose()


# ---------------------------------------------------------------- 7. 真实库只读冒烟
# 真实库只读验证：显式 opt-out 测试隔离（conftest 的 _isolate_real_user_data 会给默认
# 用例把 data_dir / db_path 改到 tmp；这两条要的正是**真实**库里那 32 万条数据）。
# 只读保障：连接走 URI ``mode=ro``，任何写入都会被 SQLite 拒绝；本文件的 REAL_DB_PATH
# 在 import（收集期）时从真实配置取路径，只读不写，不建库。
# T15 防抖：322k 全表 LIKE 在并行全量大套件 + 冷页缓存下首次可能 >1s（实测偶发 1714ms）；
# 性能口径是「热态单次 ≤1s」，因此计时断言一律先预热一次、只量第二次热态结果。
REAL_DB_PATH = Path(load_config(auto_detect=False, verbose=False).db_path)
_REAL_DB_MISSING = not REAL_DB_PATH.is_file()


def _open_real_db_readonly() -> sqlite3.Connection:
    """真实库只读打开（URI mode=ro；任何写入都会被 SQLite 拒绝）。"""
    uri = "file:%s?mode=ro" % REAL_DB_PATH.as_posix()
    connection = sqlite3.connect(uri, uri=True, timeout=15.0)
    connection.row_factory = sqlite3.Row
    return connection


def _search_bans_warm(connection, keyword, limit=10):
    """先预热一次（不计时、不断言），再返回第二次（热态）检索结果 —— T15 防抖。

    为什么不放宽到「冷查 ≤2s」：那会掩盖真实退化（一次 1.9s 的退化也会绿）。
    预热后热态仍要求 ≤1s：若实现真的变慢（新增全表扫描 / 丢掉索引 / 聚合膨胀），
    热态同样会慢，≤1s 断言照样变红；冷页缓存 / 并行 IO 这类环境抖动只影响第一次。
    """
    bans.search_bans(connection, keyword, limit=limit)
    return bans.search_bans(connection, keyword, limit=limit)


@pytest.mark.real_user_data  # 显式 opt-out 隔离：要读真实库（只读 URI，绝不写）
@pytest.mark.skipif(_REAL_DB_MISSING, reason="本机没有 data/wotban.db，跳过真实库只读冒烟")
def test_real_db_readonly_store_smoke():
    """真实库（322,806 条）只读：宽关键词检索热态 ≤1s、合成账号 ID 检索分支、绝不写入。

    T15：计时断言用 ``_search_bans_warm`` 先预热（冷页缓存/并行 IO 抖动不计入），
    只校验第二次热态 ``elapsed_ms``——真实性能退化仍会被抓住（见 helper docstring）。
    账号 ID 已脱敏：ID 精确检索分支用合成 ID（真实库中不存在）验证可用性与 0 命中，
    不依赖真实公开名单样本里的具体账号。
    """
    connection = _open_real_db_readonly()
    try:
        with pytest.raises(sqlite3.OperationalError):
            connection.execute(
                "INSERT INTO bans(batch_day, source_type, nickname) VALUES('1999-01-01', 'csv', '写测试')")
        # 账号 ID 精确检索路径：合成 ID（不属于真实库）→ ID 分支可用、回退昵称后 0 命中
        by_id = bans.search_bans(connection, "1000000006")
        assert by_id.keyword_kind == models.BAN_SEARCH_KEYWORD_ID
        assert by_id.match_mode == models.BAN_SEARCH_MODE_NONE
        assert by_id.total_players == 0
        assert "未找到账号 ID" in by_id.message

        broad = _search_bans_warm(connection, "永", limit=20)
        assert len(broad.players) == 20
        assert broad.total_players >= 20
        assert broad.elapsed_ms < 1000.0, "热态宽关键词查询超 1s（冷启动抖动已被预热排除）"
    finally:
        connection.close()


@pytest.mark.real_user_data  # 显式 opt-out 隔离：用真实库只读连接做 service 层冒烟
@pytest.mark.skipif(_REAL_DB_MISSING, reason="本机没有 data/wotban.db，跳过真实库只读冒烟")
def test_real_db_readonly_service_smoke():
    """真实库只读 + service 层：注入只读连接后检索（不写库；T15 预热后量热态 ≤1s）。"""
    cfg = load_config(auto_detect=False, verbose=False)
    connection = _open_real_db_readonly()
    service = AppService(cfg=cfg)
    try:
        service._local.conn = connection
        service.search_bans("夕阳落满山头", limit=10)  # T15 预热：冷页缓存抖动不计入断言
        result = service.search_bans("夕阳落满山头", limit=10)
        assert result.mock is False
        assert result.total_players >= 1
        player = result.players[0]
        assert player.nickname == "夕阳落满山头"
        assert player.match_mode == models.BAN_SEARCH_MODE_EXACT
        assert player.wgid is not None
        assert player.records and player.records[0].source_url
        assert bans.normalize_duration(player.records[0].duration) == "永久"
        assert result.elapsed_ms < 1000.0, "service 热态查询超 1s（冷启动抖动已被预热排除）"
        assert result.message
    finally:
        service._local.conn = None
        connection.close()
        service.dispose()
