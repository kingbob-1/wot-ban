# -*- coding: utf-8 -*-
"""录像回放页右侧玩家详情栏「横向滚动条」回归测试（2026-12-02 / 任务 T7）。

用户反馈：录像回放页右侧详情栏（封禁记录 / 军团档案 / 当局战绩）出现横向滚动条，
要求**去掉横向滚动条、保留纵向滚动条**。

判据（每条都写了「弄红法」，改坏后必须变红）
-----------------------------------------------
1. 明细栏 ``QScrollArea`` 水平策略 = ``ScrollBarAlwaysOff``；
   **弄红**：删掉 ``widgets.PlayerDetailPanel._build_ui`` 里的
   ``scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)``
   ⇒ 策略回到 ``ScrollBarAsNeeded``、断言红。
2. 横向滚动条不可见且 ``maximum() == 0``（内容真的按视口收敛，不是靠策略硬压）；
   **弄红**：把 ``record_hint`` / ``name_label`` 的 ``setWordWrap(True)`` 去掉
   ⇒ 内容最小宽度顶到 522px+、``maximum() > 0``、断言红。
   在三种宽度下都验：430（最小窗口 1280 下明细栏下限）/ 494（默认 1920 窗口 26%）/ 640（大窗）。
3. 纵向滚动仍然可用（内容高于视口时出现、能滚到底）；
   **弄红**：把内容布局的伸缩项去掉 / 强制 ``setMinimumHeight`` 巨大 ⇒ 断言红。
4. 明细栏内部两张表（封禁记录 / 军团命中成员）自己也不冒横向滚动条；
   **弄红**：把 ``CLAN_HIT_TABLE_WIDTHS`` 改回 354 合计、封禁表列宽改回 374 合计 ⇒ 断言红。
5. 主窗口（默认 1920×1080、mock 数据）真实驱动后，右侧明细栏同样没有横向滚动条。

运行：``pytest tests/test_gui_detail_scrollbar.py -q``（offscreen，不弹窗、不联网）。
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from src import models  # noqa: E402
from src.ui import theme  # noqa: E402
from src.ui.player_panels import PlayerPanelsView  # noqa: E402
from src.ui.widgets import PlayerDetailPanel  # noqa: E402

# 明细栏宽度三档：430 = 主窗口 ``_apply_splitter_sizes`` 的下限（最小窗口 1280 时取到）；
# 494 ≈ 默认 1920×1080 窗口下 26% 分给明细栏；640 = 拉宽 / 4K 窗口。
PANEL_WIDTHS = (430, 494, 640)
LONG_NICKNAME = "我要成为像海贼王一样的男人" * 2  # 26 个字符：真实长昵称的极端值


@pytest.fixture(scope="session")
def qapp():
    """会话级 QApplication（offscreen），并应用主题基线。"""
    app = QApplication.instance() or QApplication([])
    theme.configure_application(app)
    yield app


@pytest.fixture(autouse=True)
def restore_light_theme(qapp):
    yield
    theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)


# ---------------------------------------------------------------- 造数（零网络）
def make_record(day: str, reason: str, duration: str, ban_times: int, wgid=None):
    return models.BanRecord(batch_day=day, nickname=LONG_NICKNAME, reason=reason,
                            duration=duration, ban_times=ban_times, wgid=wgid,
                            source_url="https://example.invalid/notice/%s" % day)


def make_player(nickname: str = LONG_NICKNAME):
    return models.MatchedPlayer(
        nickname=nickname, dbid=7200000000, clan_abbrev="HARDY", clan_id=38954, team=1,
        tank="japan:J20_Type_2605", ban_count=3, match_type=models.MATCH_TYPE_ID,
        level=models.LEVEL_RED,
        records=[
            make_record("2026-11-06", "使用违规插件（自动瞄准）", "永久", 3, wgid=1000000006),
            make_record("2026-10-21", "违规使用脚本", "7天", 1),
            make_record("2025-01-01", "恶意组队", "30天", 2),
        ],
    )


def make_stats():
    """16 项当局战绩全给值（含长车名「E-100 坦克歼击车」——修复前它把网格列撑宽）。"""
    return models.BattlePlayerStats(
        dbid=7200000000, nickname=LONG_NICKNAME, team=1,
        tank="E-100 坦克歼击车", tank_code="G104_E100_TD",
        combat=12345, damage=9876, kills=5, xp=1234, shots=12, piercings=9, spotted=3,
        capture_points=100, hits_received=8, potential_damage=15000, damage_blocked=4200,
        vehicles_damaged=6, assisted_damage=2345, defense_points=60, mileage=3100,
    )


def make_clan_profile():
    """用真实 T6 ``build_clan_profile`` + 内存名单库造军团档案（零网络，命中成员表可见）。"""
    from src.fetcher.clan import (ClanInfo, ClanMember, build_clan_profile, CLAN_STATUS_CACHED)
    from src.store import db

    conn = db.connect(":memory:")
    try:
        for batch_day, nickname, wgid in (("2026-11-06", "红名玩家", 1000000006),
                                          ("2026-10-21", "昵称命中甲", None)):
            conn.execute(
                "INSERT OR IGNORE INTO bans(batch_day, source_type, nickname, reason, duration,"
                " ban_times, wgid) VALUES(?, 'csv', ?, '违规使用脚本', '永久', 1, ?)",
                (batch_day, nickname, wgid),
            )
        conn.commit()
        members = [
            ClanMember(account_id=1000000006, account_name="红名玩家", role="commander"),
            ClanMember(account_id=7000000002, account_name="昵称命中甲", role="private"),
            ClanMember(account_id=7000000003, account_name="干净玩家", role="recruit"),
        ]
        info = ClanInfo(clan_id=38954, tag="HARDY", name="教员的遗志",
                        members_count=len(members), fetched_at="2026-11-26T20:00:00+08:00",
                        members=members)
        return build_clan_profile(conn, info, status=CLAN_STATUS_CACHED, stale=False,
                                  error="", source="cache", ttl_hours=24.0)
    finally:
        conn.close()


def fill_panel(panel, player=None):
    """填充一张「最宽组合」的明细面板：长昵称 + 3 条封禁记录 + 军团命中 + 16 项战绩。"""
    player = player or make_player()
    panel.set_player(player, {("id", 7200000000): make_stats()}, "ready")
    panel.show_clan_profile(make_clan_profile())


def make_panel(qapp, width: int = 494, height: int = 1000) -> PlayerDetailPanel:
    panel = PlayerDetailPanel()
    panel.resize(width, height)
    panel.show()
    qapp.processEvents()
    fill_panel(panel)
    settle(qapp)
    return panel


def settle(qapp, rounds: int = 8) -> None:
    for _ in range(rounds):
        qapp.processEvents()
        time.sleep(0.01)


def close_panel(panel) -> None:
    panel.close()
    panel.deleteLater()
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


# ---------------------------------------------------------------- 1) 水平策略
def test_detail_panel_horizontal_scrollbar_always_off(qapp):
    """明细栏水平策略固定 ``ScrollBarAlwaysOff``（与「对局分析」页同一口径）。

    弄红法：删掉 ``PlayerDetailPanel._build_ui`` 里的
    ``scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)``
    ⇒ 策略回到 ``ScrollBarAsNeeded``，本断言红。
    """
    panel = make_panel(qapp, 494)
    try:
        scroll = panel.scroll_area
        assert scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        # 垂直保持默认 AsNeeded（不能被顺手改成 AlwaysOn / AlwaysOff）
        assert scroll.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
        assert scroll.widgetResizable() is True
    finally:
        close_panel(panel)


# ---------------------------------------------------------------- 2) 三档宽度都不出现
@pytest.mark.parametrize("width", PANEL_WIDTHS)
def test_detail_panel_never_shows_horizontal_scrollbar(qapp, width):
    """430 / 494 / 640 三档明细栏宽度：横向滚动条不可见，且内容按视口收敛（maximum==0）。

    弄红法（任一即可让本用例红）：
    - 去掉 ``record_hint.setWordWrap(True)`` ⇒ 内容最小宽度 522px、``maximum() > 0``；
    - 去掉 ``name_label.setWordWrap(True)`` ⇒ 长昵称把内容最小宽度顶到 515px；
    - 去掉战绩值 ``value_label.setWordWrap(True)`` ⇒ 长车名把当局战绩卡撑到 462px。
    """
    panel = make_panel(qapp, width)
    try:
        scroll = panel.scroll_area
        content = scroll.widget()
        hbar = scroll.horizontalScrollBar()
        viewport_w = scroll.viewport().width()

        assert hbar.isVisible() is False, "右侧明细栏不应出现横向滚动条（宽=%d）" % width
        assert hbar.maximum() == 0, (
            "内容仍比视口宽 %d px（宽=%d，内容最小宽度=%d）"
            % (hbar.maximum(), width, content.minimumSizeHint().width())
        )
        assert content.minimumSizeHint().width() <= viewport_w, (
            "内容最小宽度 %d > 视口 %d" % (content.minimumSizeHint().width(), viewport_w)
        )
        # 内容实际宽度被限制在视口内（没有裁切）
        assert content.width() <= viewport_w
    finally:
        close_panel(panel)


# ---------------------------------------------------------------- 3) 纵向仍可用
def test_detail_panel_vertical_scrollbar_still_usable(qapp):
    """垂直滚动条保持正常：内容高于视口时出现、能滚到底；横向仍然没有。

    弄红法：给内容布局加巨大 ``addSpacing`` / 把内容 ``setMinimumHeight`` 压到很小
    ⇒ 垂直条不再出现或 ``maximum() == 0``，本用例红。
    """
    panel = make_panel(qapp, 494, height=520)
    try:
        scroll = panel.scroll_area
        vbar = scroll.verticalScrollBar()
        hbar = scroll.horizontalScrollBar()
        assert scroll.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
        assert vbar.isVisible() is True, "内容高于视口时应出现垂直滚动条"
        assert vbar.maximum() > 0
        vbar.setValue(vbar.maximum())
        qapp.processEvents()
        assert vbar.value() == vbar.maximum(), "垂直滚动条应能滚到底"
        assert hbar.isVisible() is False
        assert hbar.maximum() == 0
    finally:
        close_panel(panel)


# ---------------------------------------------------------------- 4) 内部两张表
def test_detail_panel_inner_tables_have_no_horizontal_scrollbar(qapp):
    """封禁记录表 / 军团命中成员表自己也不冒横向滚动条（明细栏最窄 430 时）。

    弄红法：把 ``CLAN_HIT_TABLE_WIDTHS`` 改回 ``[76, 50, 44, 32, 88, 64]``（合计 354），
    或把封禁记录列宽改回 ``[88, 104, 50, 40, 92]``（合计 374）⇒ 两张表的
    ``horizontalScrollBar().maximum() > 0``，本用例红。
    """
    panel = make_panel(qapp, 430)
    try:
        record_hbar = panel.record_table.horizontalScrollBar()
        assert record_hbar.isVisible() is False
        assert record_hbar.maximum() == 0, "封禁记录表内部仍有横向滚动范围 %d" % record_hbar.maximum()

        assert panel.clan_hit_table.isVisible() is True, "军团命中成员表应已展示"
        clan_hbar = panel.clan_hit_table.horizontalScrollBar()
        assert clan_hbar.isVisible() is False
        assert clan_hbar.maximum() == 0, "军团命中成员表内部仍有横向滚动范围 %d" % clan_hbar.maximum()
    finally:
        close_panel(panel)


# ---------------------------------------------------------------- 5) 查昵称页同一份容器
def test_search_page_panels_view_horizontal_scrollbar_always_off(qapp):
    """「查昵称」页右侧容器（同为明细卡片）同一口径：水平 AlwaysOff、垂直 AsNeeded。

    弄红法：删掉 ``PlayerPanelsView._build_ui`` 里的 ``setHorizontalScrollBarPolicy``
    ⇒ 本用例红。
    """
    view = PlayerPanelsView()
    view.resize(430, 800)
    view.show()
    qapp.processEvents()
    try:
        scroll = view.scroll_area
        assert scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        assert scroll.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
        assert scroll.widgetResizable() is True
        assert scroll.horizontalScrollBar().isVisible() is False
    finally:
        view.close()
        view.deleteLater()
        qapp.processEvents()


# ---------------------------------------------------------------- 6) 主窗口真机（mock）
def _wait_until(app, predicate, timeout_s: float = 40.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    app.processEvents()
    return bool(predicate())


def test_main_window_replay_page_detail_panel_no_horizontal_scrollbar(qapp, tmp_path):
    """主窗口 1920×1080 + mock 数据：录像回放页右侧明细栏没有横向滚动条、垂直条正常。

    端到端复核（与截图验收同一路径）；弄红法同第 1/2 条。
    """
    from src.app.service import AppService
    from src.config import load_config
    from src.ui.main_window import MainWindow

    cfg = load_config()
    cfg.data_dir = Path(tmp_path) / "data"
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    cfg.db_path = cfg.data_dir / "wotban.db"
    service = AppService(cfg=cfg, mock=True)
    window = MainWindow(service)
    window.resize(1920, 1080)
    window.show()
    try:
        window.auto_start()
        ready = _wait_until(
            qapp,
            lambda: window.capture_ready() and window.model.rowCount() > 0
            and window.model.stats_state() in ("ready", "unavailable"),
        )
        assert ready, "mock 扫描 / 查询未就绪"
        settle(qapp, 10)

        hit_row = None
        for row in range(window.model.rowCount()):
            player = window.model.row_object(row)
            if player is not None and getattr(player, "is_hit", False):
                hit_row = row
                break
        assert hit_row is not None, "mock 结果里应有命中行"
        window.table.selectRow(hit_row)
        settle(qapp, 10)

        panel = window.detail_panel
        scroll = panel.scroll_area
        hbar = scroll.horizontalScrollBar()
        vbar = scroll.verticalScrollBar()
        assert panel.width() >= 430, "明细栏宽度应不小于下限 430（实测 %d）" % panel.width()
        assert scroll.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        assert hbar.isVisible() is False, "录像回放页右侧明细栏不应出现横向滚动条"
        assert hbar.maximum() == 0, (
            "内容比视口宽 %d px（明细栏宽=%d）" % (hbar.maximum(), panel.width())
        )
        # 明细内容（封禁记录 / 军团档案 / 当局战绩 / 综合战绩）高于视口：垂直滚动条正常
        assert vbar.maximum() > 0, "明细内容应可纵向滚动"
    finally:
        try:
            window.shutdown()
        except Exception:  # noqa: BLE001 - 退出阶段不得抛异常
            pass
        window.close()
        service.dispose()
        qapp.processEvents()
