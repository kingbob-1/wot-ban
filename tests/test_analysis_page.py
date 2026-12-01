# -*- coding: utf-8 -*-
"""「对局分析」服务层 + 端到端测试（``AppService`` → ``AnalysisPage``）。

与 ``tests/test_analysis_ui.py`` 的分工
--------------------------------------
- 本文件：**服务层口径**（``get_battle_hit_series``）+ **端到端**（真服务 + 真临时库
  → 页面异步取数 → 图上有数）；页面内部逻辑（基座 / 各图 / 三态 / 滚动）在
  ``test_analysis_ui.py``。
- 旧版的 ``HitTrendChart`` 单点测试已随页面重做删除（图表基座移到
  ``src/ui/chart_widgets.py``，几何与量程判据见 ``test_analysis_ui.py``）。

运行：``runtime\\python.exe -m pytest tests/test_analysis_page.py -q``
（offscreen，不弹窗、不联网、不读真实库）
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from src.app.service import AppService  # noqa: E402
from src.config import Config  # noqa: E402
from src.store import db  # noqa: E402
from src.ui import analysis_page as ap  # noqa: E402
from src.ui import theme  # noqa: E402


# ---------------------------------------------------------------- 夹具 / 工具
@pytest.fixture(scope="session")
def qapp():
    """会话级 QApplication（offscreen）+ 浅色主题基线。"""
    app = QApplication.instance() or QApplication([])
    theme.configure_application(app)
    yield app


@pytest.fixture(autouse=True)
def restore_light_theme(qapp):
    """每个用例结束恢复浅色，避免污染其它 GUI 测试。"""
    yield
    theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)


def _build_dirty_bans_db(db_path: Path) -> None:
    """造一个专测「封禁次数分布」的库：脏值 + 真案底混在名单里（1 局 + 若干名单）。

    ``#NAME?`` 2 条、``0`` 3 条（都要被过滤）；``1665`` 3 条、``???????宏哥`` 2 条、
    ``甲玩家`` 1 条（都要保留，其中 1665 应排第一）。
    """
    conn = db.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO replays(id, path, battle_time, map, parse_status, player_count)"
            " VALUES(1, 'C:/replays/1.wotreplay', '2026-01-01T10:00:00+08:00',"
            " '04_himmelsdorf', 'ok', 30)")
        conn.execute(
            "INSERT INTO battle_players(replay_id, dbid, nickname, team)"
            " VALUES(1, 900000001, '1665', 1)")
        bans = [
            ("2020-08-14", "#NAME?", "违规使用插件", None),
            ("2020-10-09", "#NAME?", "违规使用插件", None),
            ("2021-01-27", "0", "违规使用插件", None),
            ("2021-07-15", "0", "违规使用插件", None),
            ("2022-03-01", "0", "违规使用插件", None),
            ("2022-03-29", "1665", "违规使用插件", 900000001),
            ("2023-03-29", "1665", "违规使用插件", None),
            ("2023-08-30", "1665", "违规使用插件", None),
            ("2022-02-22", "???????宏哥", "违规使用插件", None),
            ("2023-02-08", "???????宏哥", "违规使用插件", None),
            ("2024-01-10", "甲玩家", "违规使用脚本", None),
        ]
        for batch_day, nickname, reason, wgid in bans:
            conn.execute(
                "INSERT INTO bans(batch_day, source_type, nickname, reason, duration,"
                " ban_times, wgid) VALUES(?, 'csv', ?, ?, '永久', 1, ?)",
                (batch_day, nickname, reason, wgid))
        conn.commit()
    finally:
        conn.close()


def _build_hit_db(db_path: Path) -> None:
    """造一个最小库：3 局（完整命中 / partial 命中 / 无命中）+ 名单记录。"""
    conn = db.connect(db_path)
    try:
        replays = [
            (1, "2026-01-01T10:00:00+08:00", "04_himmelsdorf", "ok", 3),
            (2, "2026-01-02T10:00:00+08:00", "05_prohorovka", "partial", 3),
            (3, "2026-01-03T10:00:00+08:00", "07_lakeville", "ok", 2),
        ]
        for replay_id, battle_time, map_code, status, players in replays:
            conn.execute(
                "INSERT INTO replays(id, path, battle_time, map, parse_status, player_count) "
                "VALUES(?, ?, ?, ?, ?, ?)",
                (replay_id, "C:/replays/%d.wotreplay" % replay_id, battle_time, map_code,
                 status, players))
        players = [
            # 第 1 局：ID 命中（wgid）+ 昵称规范化命中（全角/大小写与名单不同）+ 未命中
            (1, 900000001, "ID命中者", 1),
            (1, None, "ＮＩＣＫ　Ｈｉｔ", 1),
            (1, 700000001, "路人甲", 2),
            # 第 2 局（partial，无 dbid）：靠昵称命中一人
            (2, None, "nick hit", 1),
            (2, None, "路人乙", 2),
            (2, None, "路人丙", 2),
            # 第 3 局：同名不同 ID → 昵称匹配仍算命中（与主流程 BanIndex.lookup 口径一致）
            (3, 700000003, "nick hit", 1),
            (3, 700000004, "路人丁", 2),
        ]
        for replay_id, dbid, nickname, team in players:
            conn.execute(
                "INSERT INTO battle_players(replay_id, dbid, nickname, team) VALUES(?, ?, ?, ?)",
                (replay_id, dbid, nickname, team))
        bans = [
            ("2024-03-27", "复核编号 1", "违规使用脚本", "永久", 900000001),
            ("2021-10-25", "Nick Hit", "违规使用插件", "7天", None),
        ]
        for batch_day, nickname, reason, duration, wgid in bans:
            conn.execute(
                "INSERT INTO bans(batch_day, source_type, nickname, reason, duration, ban_times, wgid) "
                "VALUES(?, 'csv', ?, ?, ?, 1, ?)",
                (batch_day, nickname, reason, duration, wgid))
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------- 1. 服务层口径
def test_service_series_counts_hits(tmp_path):
    """服务层口径：ID 命中 + 昵称规范化命中 + partial 局 + 排序 + limit + complete_only。

    弄红：把 ``normalize_nickname`` 的 casefold 去掉 —— 第 2 局的 "nick hit" 不再命中。
    """
    db_path = tmp_path / "analysis.db"
    _build_hit_db(db_path)
    service = AppService(cfg=Config(project_root=PROJECT_ROOT, db_path=db_path))
    assert not service.is_mock
    series = service.get_battle_hit_series()
    assert [item["replay_id"] for item in series] == [1, 2, 3], "必须按对局时间升序"
    first, second, third = series
    assert (first["hit_count"], first["hit_id_count"], first["hit_nickname_count"]) == (2, 1, 1)
    assert first["player_count"] == 3
    assert first["partial"] is False and first["parse_status"] == "ok"
    # partial 局：只有昵称命中（"nick hit" ← 名单 "Nick Hit"，靠 casefold 规范化才命中）
    assert (second["hit_count"], second["hit_id_count"], second["hit_nickname_count"]) == (1, 0, 1)
    assert second["partial"] is True
    # 同名昵称但 dbid 不同 → 昵称匹配仍然算命中（同工具主流程口径一致）
    assert (third["hit_count"], third["hit_id_count"], third["hit_nickname_count"]) == (1, 0, 1)
    assert third["map_code"] == "07_lakeville"
    # limit 取最近 N 局；complete_only 排除 partial 局
    assert [item["replay_id"] for item in service.get_battle_hit_series(limit=2)] == [2, 3]
    complete = service.get_battle_hit_series(complete_only=True)
    assert [item["replay_id"] for item in complete] == [1, 3]
    service.dispose()


def test_service_series_empty_db(tmp_path):
    """空库：服务返回空列表（页面据此显示空态），不抛异常。"""
    db_path = tmp_path / "empty.db"
    conn = db.connect(db_path)
    conn.close()
    service = AppService(cfg=Config(project_root=PROJECT_ROOT, db_path=db_path))
    assert service.get_battle_hit_series() == []
    assert service.get_battle_hit_series(complete_only=True) == []
    service.dispose()


def test_service_mock_series_is_deterministic():
    """演示模式：返回确定性演示序列（标 demo=True），且同样支持 limit / complete_only。

    弄红：把 mock 序列改成随机 —— 两次调用的 hit_count 列表不一致。
    """
    service = AppService(mock=True)
    first = service.get_battle_hit_series()
    second = service.get_battle_hit_series()
    assert first and len(first) == 90
    assert all(item["demo"] is True for item in first)
    assert [item["hit_count"] for item in first] == [item["hit_count"] for item in second]
    assert len(service.get_battle_hit_series(limit=10)) == 10
    assert all(not item["partial"] for item in service.get_battle_hit_series(complete_only=True))


# ---------------------------------------------------------------- 2. 端到端（真服务 → 页面）
def test_page_loads_snapshot_from_real_service(tmp_path, qapp):
    """端到端：真 ``AppService`` + 临时库 → 页面异步取数 → KPI / 趋势 / 分布有数。

    弄红：把 ``refresh()`` 里的取数改为 ``get_battle_hit_series``（旧接口）——
    KPI 首位不再是「3 局」。
    """
    db_path = tmp_path / "page.db"
    _build_hit_db(db_path)
    service = AppService(cfg=Config(project_root=PROJECT_ROOT, db_path=db_path))
    try:
        page = ap.AnalysisPage(service)
        page.resize(1672, 930)
        page.show()
        assert page.wait_until_loaded(60000), "后台取数超时"
        qapp.processEvents()
        snapshot = page.snapshot
        assert snapshot is not None
        assert snapshot["totals"]["battles"] == 3
        assert page.kpi.value_texts()[0] == "3 局"
        assert page.trend_chart.month_count() >= 1
        assert page.trend_chart.month_count() == len(snapshot["monthly"])
        assert page.horizontal_scroll_width() == 0
        assert page.last_error == ""
        page.close()
        page.deleteLater()
    finally:
        service.dispose()


def test_page_ban_counts_filters_dirty_and_keeps_real_records(tmp_path, qapp):
    """端到端：脏值不进分布与封神榜，真案底（哪怕昵称长得怪）留在榜上。

    库里有：``#NAME?`` 2 条、``0`` 3 条（过滤）、``1665`` 3 条 / ``???????宏哥`` 2 条
    / ``甲玩家`` 1 条（保留）。期望：3 个昵称 / 6 条记录、桶 [1,1,1,0,0]、
    第一名 ``1665``（3 次）。

    弄红：把 ``ban_nickname_state`` 的 ``single_digit`` 分支删掉 ⇒ ``0`` 进榜、
    第一名变 ``0``（3 条并列时按昵称字典序 0 在前）、分布断言红。
    """
    db_path = tmp_path / "ban_counts.db"
    _build_dirty_bans_db(db_path)
    service = AppService(cfg=Config(project_root=PROJECT_ROOT, db_path=db_path))
    try:
        page = ap.AnalysisPage(service)
        page.resize(1920, 1080)
        page.show()
        assert page.wait_until_loaded(60000), "后台取数超时"
        qapp.processEvents()
        counts = page.snapshot["ban_counts"]
        assert counts["nicknames"] == 3 and counts["records"] == 6
        assert counts["buckets"] == [1, 1, 1, 0, 0]
        assert counts["filtered"]["excel_records"] == 2
        assert counts["filtered"]["single_digit_records"] == 3
        assert page.ban_count_chart.bar_count() == 5
        assert [page.ban_count_chart._value(index) for index in range(5)] == [1, 1, 1, 0, 0]
        lines = page.ban_count_top.lines()
        assert lines[0].startswith("1. 1665"), "过滤后第一名是 1665（真案底）"
        assert "3 次" in lines[0]
        joined = " ".join(lines)
        assert "#NAME?" not in joined and "0 ——" not in joined
        assert "???????宏哥" in joined, "用户拍板：带问号的真记录要留在榜上"
        footer = page.ban_counts_card.footer_text()
        assert "已排除 5 条" in footer, "过滤条数要写在图注里（2 条 Excel + 3 条单个数字）"
        assert page.ban_count_chart.bar_count() == 5
        assert page.horizontal_scroll_width() == 0
        page.close()
        page.deleteLater()
    finally:
        service.dispose()


def test_page_mock_service_marks_demo_data(tmp_path, qapp):
    """演示模式：徽标显示「演示数据」，且车型 / 名单库显示「不提供该维度」。

    弄红：把 ``_update_badge`` 的 demo 判断去掉 —— 徽标显示「真实数据」（很危险）。
    """
    service = AppService(mock=True)
    try:
        page = ap.AnalysisPage(service)
        page.resize(1672, 930)
        page.show()
        assert page.wait_until_loaded(60000)
        qapp.processEvents()
        assert page.mode_badge.text() == ap.DEMO_BADGE
        assert (page.snapshot or {}).get("demo") is True
        assert page.tank_chart.has_data() is False
        assert page.ban_area.has_data() is False
        assert ap.DEMO_DIMENSION_TEXT in page.tank_card.title_label.text()
        page.close()
        page.deleteLater()
    finally:
        service.dispose()


def test_page_empty_database_shows_guidance(tmp_path, qapp):
    """空库端到端：整页空态 + 引导文案（不白屏、不抛异常）。"""
    db_path = tmp_path / "fresh.db"
    conn = db.connect(db_path)
    conn.close()
    service = AppService(cfg=Config(project_root=PROJECT_ROOT, db_path=db_path))
    try:
        page = ap.AnalysisPage(service)
        page.resize(1672, 930)
        page.show()
        assert page.wait_until_loaded(60000)
        qapp.processEvents()
        assert page.stack.currentWidget() is page.empty_page
        assert page.empty_title.text() == ap.EMPTY_TITLE
        assert "刷新录像" in page.empty_hint.text()
        page.close()
        page.deleteLater()
    finally:
        service.dispose()
