# -*- coding: utf-8 -*-
"""T7 军团档案卡片 GUI 测试：明细面板卡片 + 口径 / 免责小字 + 主题联动 + 主窗口接线。

覆盖（对齐 task-7 验收）
------------------------
1. 卡片固定口径 / 免责小字：官方只有当前成员快照；历史命中 = 成员个人历史、不代表军团违规；
   昵称匹配可能同名误报始终展示；
2. partial 录像 / 无军团玩家：没有 clan_id 时禁用查询，不按军团缩写猜测；
3. 成功态：军团名 / 缩写 / 成员数 / 历史命中人数 / 其中永久 / 数据时间 + 命中成员明细
   （昵称 / 角色 / 封禁次数 / 永久 / 最近日期 / 匹配方式）+ profile.message + matched_by 标注；
4. 降级：cached（未联网）/ stale（过期缓存 + 失败原因 + 数据仍在）/ error（无缓存给中文原因）；
5. loading / 防重复点击 / 查询完成后按钮变「刷新军团档案」；
6. 切换玩家 / 清空不残留旧军团数据；同一军团重复刷新不丢结果；
7. 主题：状态行颜色走 theme.color(...) 且监听 THEME_NOTIFIER.changed，深色实际渲染像素可读；
8. 主窗口接线：点按钮走 ServiceWorker 后台线程（不阻塞 UI）、首次 force=False、刷新 force=True、
   不自动请求；失败 / worker 异常中文降级且不弹模态框；查询中切换玩家丢弃过期结果、会话缓存复用；
   partial 玩家禁用查询。

测试用 T6 真实 ``build_clan_profile``（内存 SQLite 名单库）造契约数据，**零网络**；
主窗口用 mock AppService + monkeypatch ``get_clan_profile`` 注入结果。

运行：``pytest tests/test_gui_clan.py -q``（offscreen，不弹窗）。
"""
import os
import sys
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from src import models  # noqa: E402
from src.app.service import AppService, ServiceError  # noqa: E402
from src.config import load_config  # noqa: E402
from src.fetcher import clan as clan_module  # noqa: E402
from src.fetcher.clan import (  # noqa: E402
    CLAN_SOURCE_API,
    CLAN_SOURCE_CACHE,
    CLAN_STATUS_CACHED,
    CLAN_STATUS_EMPTY,
    CLAN_STATUS_ERROR,
    CLAN_STATUS_INVALID,
    CLAN_STATUS_OK,
    CLAN_STATUS_STALE,
    ClanInfo,
    ClanMember,
    build_clan_profile,
)
from src.store import db  # noqa: E402
from src.ui import theme  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402
from src.ui.widgets import (  # noqa: E402
    CLAN_MATCH_NOTE_UI,
    CLAN_NO_ID_HINT,
    CLAN_QUERY_BUTTON_TEXT,
    CLAN_REFRESH_BUTTON_TEXT,
    CLAN_SCOPE_NOTE,
    PlayerDetailPanel,
    player_clan_id,
)

TARGET_WINDOW_WIDTH = 1920
TARGET_WINDOW_HEIGHT = 1080
CLAN_ID = 38954
CLAN_OTHER_ID = 998877
CLAN_TAG = "HARDY"
CLAN_NAME = "教员的遗志"
CLAN_FETCHED_AT = "2026-11-26T20:00:00+08:00"

# 内存名单库种子：红名玩家按 wgid 精确命中（永久）；昵称命中甲按昵称命中 2 条（无永久）；
# 干净玩家 / 闲聊玩家不命中。
CLAN_BAN_ROWS = (
    ("2026-11-06", "红名玩家", "永久", 1000000006),
    ("2026-10-21", "昵称命中甲", "7天", None),
    ("2025-01-01", "昵称命中甲", "30天", None),
    ("2026-09-01", "路人玩家", "7天", None),
)
CLAN_MEMBERS = (
    ClanMember(account_id=1000000006, account_name="红名玩家", role="commander"),
    ClanMember(account_id=7000000002, account_name="昵称命中甲", role="private"),
    ClanMember(account_id=7000000003, account_name="干净玩家", role="recruit"),
    ClanMember(account_id=7000000004, account_name="闲聊玩家", role="reservist"),
)


# ---------------------------------------------------------------- 通用
def wait_until(app, predicate, timeout_s: float = 15.0) -> bool:
    """驱动 Qt 事件循环直到条件成立或超时。"""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return bool(predicate())


def settle(app, rounds: int = 4) -> None:
    """让布局 / 信号处理跑完。"""
    for _ in range(rounds):
        app.processEvents()
        time.sleep(0.02)


@pytest.fixture(scope="session")
def qapp():
    """会话级 QApplication（offscreen），并应用主题基线。"""
    app = QApplication.instance() or QApplication([])
    theme.configure_application(app)
    yield app


@pytest.fixture(autouse=True)
def restore_light_theme(qapp):
    """每个用例后恢复浅色主题，避免污染其它 GUI 测试。"""
    yield
    theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)


# ---------------------------------------------------------------- 造数：真实 T6 契约
def make_clan_profile(clan_id: int = CLAN_ID, status: str = CLAN_STATUS_CACHED,
                      stale: bool = False, error: str = "", with_members: bool = True):
    """用 T6 ``build_clan_profile`` + 内存 SQLite 名单库造真实契约数据（零网络）。"""
    conn = db.connect(":memory:")
    try:
        for batch_day, nickname, duration, wgid in CLAN_BAN_ROWS:
            conn.execute(
                "INSERT OR IGNORE INTO bans(batch_day, source_type, nickname, reason, duration, "
                "ban_times, wgid) VALUES(?, 'csv', ?, '违规使用脚本', ?, 1, ?)",
                (batch_day, nickname, duration, wgid),
            )
        conn.commit()
        members = list(CLAN_MEMBERS) if with_members else []
        info = ClanInfo(clan_id=clan_id, tag=CLAN_TAG, name=CLAN_NAME,
                        members_count=len(members), fetched_at=CLAN_FETCHED_AT,
                        members=members)
        source = CLAN_SOURCE_API if status == CLAN_STATUS_OK else CLAN_SOURCE_CACHE
        return build_clan_profile(conn, info, status=status, stale=stale, error=error,
                                  source=source, ttl_hours=24.0)
    finally:
        conn.close()


def make_clan_player(clan_id=CLAN_ID, nickname="测试玩家", dbid=7200000000,
                     clan_abbrev=CLAN_TAG, ban_count=0):
    """构造结果表风格玩家对象（MatchedPlayer）。"""
    return models.MatchedPlayer(
        nickname=nickname, dbid=dbid, clan_abbrev=clan_abbrev, clan_id=clan_id,
        team=1, tank="japan:J20_Type_2605", ban_count=ban_count,
    )


def make_panel(qapp) -> PlayerDetailPanel:
    """构造并展示明细面板（展示后 isHidden()/像素采样才可信）。"""
    panel = PlayerDetailPanel()
    panel.resize(460, 1000)
    panel.show()
    qapp.processEvents()
    return panel


def close_panel(panel) -> None:
    panel.close()
    panel.deleteLater()
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


def selected_texts(panel) -> dict:
    """军团卡片关键字段当前展示文案。"""
    return {key: label.text() for key, label in panel.clan_values.items()}


def set_player(panel, player) -> None:
    panel.set_player(player, {}, "ready", "", recorder_team=1)


# ---------------------------------------------------------------- 1) 固定口径 / 免责小字
def test_clan_card_shows_fixed_scope_and_same_name_notice(qapp):
    """卡片始终展示口径 / 免责小字：当前成员快照、不代表军团违规、昵称匹配可能同名误报。"""
    panel = make_panel(qapp)
    try:
        player = make_clan_player()
        set_player(panel, player)
        # 固定口径小字（与 task-7 要求 4 逐条对应）
        scope = panel.clan_scope_label.text()
        assert "官方只提供当前成员快照" in scope, scope
        assert "不代表在军团期间被封" in scope, scope
        assert "不代表军团整体违规" in scope, scope
        notice = panel.clan_notice_label.text()
        assert "昵称匹配" in notice and "可能同名误报" in notice, notice
        assert panel.clan_scope_label.text() == CLAN_SCOPE_NOTE
        assert panel.clan_notice_label.text() == CLAN_MATCH_NOTE_UI
        # 尚未查询：字段为「—」、缩写先用录像缩写占位、按钮可点、提示按需联网
        values = selected_texts(panel)
        assert values["name"] == "—" and values["members"] == "—"
        assert values["tag"] == CLAN_TAG
        assert panel.clan_query_button.text() == CLAN_QUERY_BUTTON_TEXT
        assert panel.clan_query_button.isEnabled()
        assert "按需联网" in panel.clan_status_label.text()
        # 命中明细表默认隐藏（查询后才有内容）
        assert panel.clan_hit_table.isHidden()
    finally:
        close_panel(panel)


# ---------------------------------------------------------------- 2) 无账号 ID 禁用
def test_clan_card_without_clan_id_disabled_and_no_guess(qapp):
    """partial 录像 / 匿名玩家**没有任何账号 ID**：禁用查询、不按军团缩写猜测。

    2026-12-01 口径统一（Lead 要求）：只有「账号 ID 与军团 ID 都拿不到」才是本用例；
    有账号 ID（名册 dbid 或封禁记录 wgid）时按钮可用（见 ``tests/test_player_panels.py``
    的 ``test_clan_card_uses_roster_dbid_when_no_clan_id`` /
    ``test_clan_card_uses_ban_record_wgid_when_roster_lacks_id``）。
    """
    panel = make_panel(qapp)
    try:
        emitted = []
        panel.clan_profile_requested.connect(lambda player, force: emitted.append((player, force)))
        player = make_clan_player(clan_id=None, clan_abbrev=CLAN_TAG, dbid=None)
        assert player_clan_id(player) is None
        set_player(panel, player)
        assert panel.clan_status_label.text() == CLAN_NO_ID_HINT
        assert "partial" in panel.clan_status_label.text()
        assert "不按军团缩写猜测" in panel.clan_status_label.text()
        assert not panel.clan_query_button.isEnabled()
        assert panel.clan_query_button.text() == CLAN_QUERY_BUTTON_TEXT
        # 没有可用军团 ID 时不展示旧缩写（避免让人误以为可按缩写猜军团）；也不得因此发起查询
        assert selected_texts(panel)["tag"] == "—"
        panel.clan_query_button.click()
        qapp.processEvents()
        assert emitted == [], "无账号 ID 时不得发起查询（更不得按缩写猜）"
        # 清空后同样禁用
        panel.clear()
        assert not panel.clan_query_button.isEnabled()
        assert panel.clan_status_label.text() == "未选择玩家：选中一名玩家后可查询其军团档案"
    finally:
        close_panel(panel)


# ---------------------------------------------------------------- 3) 成功态渲染
def test_clan_success_profile_renders_counts_members_and_notes(qapp):
    """成功态：契约字段逐项渲染 + 命中成员简表 + message + matched_by 标注。"""
    panel = make_panel(qapp)
    try:
        set_player(panel, make_clan_player())
        profile = make_clan_profile(status=CLAN_STATUS_OK)
        # 独立期望值（不 import 同源计算）：名单种子 → 命中 2 人 / 其中永久 1 人
        assert (profile.hits, profile.permanent_hits, profile.members_count) == (2, 1, 4)
        panel.show_clan_profile(profile)

        values = selected_texts(panel)
        assert values["name"] == CLAN_NAME
        assert values["tag"] == CLAN_TAG
        assert values["members"] == "4 人"
        assert values["hits"].startswith("2 人") and "2/4" in values["hits"]
        assert values["permanent"] == "1 人"
        assert values["fetched"] == "11-26 20:00"
        # profile.message（含口径声明）必须原样展示
        assert panel.clan_message_label.text() == profile.message
        assert "官方" in panel.clan_message_label.text()
        assert "不代表军团整体违规" in panel.clan_message_label.text()
        # matched_by：账号 ID 精确 1 + 仅昵称匹配 1（同名误报提示）
        note = panel.clan_match_note.text()
        assert "账号 ID 精确匹配 1 人" in note, note
        assert "仅昵称匹配 1 人（可能同名误报）" in note, note
        assert not panel.clan_match_note.isHidden()
        # 命中成员明细：按封禁次数降序（昵称命中甲 2 条在前，红名玩家 1 条在后）
        table = panel.clan_hit_table
        assert not table.isHidden() and table.rowCount() == 2
        headers = [table.horizontalHeaderItem(i).text() for i in range(table.columnCount())]
        assert headers == ["昵称", "角色", "封禁次数", "永久", "最近日期", "匹配方式"]
        assert table.item(0, 0).text() == "昵称命中甲"
        assert table.item(0, 1).text() == "成员"
        assert table.item(0, 2).text() == "2"
        assert table.item(0, 3).text() == "0"
        assert table.item(0, 4).text() == "2026-10-21"
        assert table.item(0, 5).text() == "昵称匹配"
        assert "同名" in table.item(0, 5).toolTip(), table.item(0, 5).toolTip()
        assert table.item(1, 0).text() == "红名玩家"
        assert table.item(1, 1).text() == "军团长"
        assert table.item(1, 2).text() == "1"
        assert table.item(1, 3).text() == "1"
        assert table.item(1, 4).text() == "2026-11-06"
        assert table.item(1, 5).text() == "ID 精确"
        # 成功后可刷新（force=True 语义）
        assert panel.clan_query_button.isEnabled()
        assert panel.clan_query_button.text() == CLAN_REFRESH_BUTTON_TEXT
        assert not panel.is_clan_loading()
    finally:
        close_panel(panel)


# ---------------------------------------------------------------- 4) cached / stale / error
def test_clan_cached_status_marks_offline_and_refresh(qapp):
    """cached：明确「本次未联网」，数据仍完整展示，按钮为刷新。"""
    panel = make_panel(qapp)
    try:
        set_player(panel, make_clan_player())
        panel.show_clan_profile(make_clan_profile(status=CLAN_STATUS_CACHED))
        status = panel.clan_status_label.text()
        assert "缓存" in status and "未联网" in status, status
        assert "刷新军团档案" in status
        assert selected_texts(panel)["name"] == CLAN_NAME
        assert panel.clan_query_button.text() == CLAN_REFRESH_BUTTON_TEXT
    finally:
        close_panel(panel)


def test_clan_stale_profile_keeps_cache_data_and_marks_expired(qapp):
    """stale（无网降级）：过期标注 + 失败原因，同时保留缓存数据与命中明细。"""
    panel = make_panel(qapp)
    try:
        set_player(panel, make_clan_player())
        error = "联网失败（超时或连接异常）：timed out；请稍后重试（离线时仅可展示已有缓存）"
        profile = make_clan_profile(status=CLAN_STATUS_STALE, stale=True, error=error)
        assert profile.stale is True
        panel.show_clan_profile(profile)
        status = panel.clan_status_label.text()
        assert "降级展示过期缓存" in status, status
        assert "timed out" in status and "数据时间 11-26 20:00" in status
        # 数据不丢（缓存快照 + 当前名单命中统计）
        values = selected_texts(panel)
        assert values["name"] == CLAN_NAME and values["members"] == "4 人"
        assert values["hits"].startswith("2 人")
        assert panel.clan_hit_table.rowCount() == 2
        # profile.message 自带降级前缀 + 口径声明
        assert "网络请求失败" in panel.clan_message_label.text()
        assert "不代表军团整体违规" in panel.clan_message_label.text()
    finally:
        close_panel(panel)


def test_clan_error_profile_shows_reason_then_recovers(qapp):
    """error（无缓存）：中文原因 + 固定口径仍在；后续成功查询可恢复正常展示。"""
    panel = make_panel(qapp)
    try:
        set_player(panel, make_clan_player())
        error = "联网失败：<urlopen error timed out>；请检查网络后重试（离线时仅可展示已有缓存）"
        panel.show_clan_profile(
            make_clan_profile(status=CLAN_STATUS_ERROR, with_members=False, error=error))
        status = panel.clan_status_label.text()
        assert "查询失败（无可用缓存）" in status, status
        assert "urlopen error timed out" in status
        values = selected_texts(panel)
        assert values["name"] == "—" and values["members"] == "—" and values["hits"] == "—"
        assert panel.clan_hit_table.rowCount() == 0 and panel.clan_hit_table.isHidden()
        assert "暂无军团档案数据" in panel.clan_message_label.text() or \
            "urlopen error timed out" in panel.clan_message_label.text()
        # 固定口径 / 免责小字不因失败消失
        assert "官方只提供当前成员快照" in panel.clan_scope_label.text()
        assert "可能同名误报" in panel.clan_notice_label.text()
        # 失败后仍可重试；补一次成功查询恢复数据
        assert panel.clan_query_button.isEnabled()
        assert panel.clan_query_button.text() == CLAN_QUERY_BUTTON_TEXT
        panel.show_clan_profile(make_clan_profile(status=CLAN_STATUS_OK))
        assert selected_texts(panel)["name"] == CLAN_NAME
        assert panel.clan_hit_table.rowCount() == 2
        # empty / invalid 状态也给中文原因
        panel.show_clan_profile(make_clan_profile(
            status=CLAN_STATUS_EMPTY, with_members=False, error="演示模式（mock）：军团档案需连接真实名单库与网络"))
        assert "暂无军团档案数据" in panel.clan_status_label.text()
        panel.show_clan_profile(make_clan_profile(
            status=CLAN_STATUS_INVALID, with_members=False, error="军团 ID 非法：请输入纯数字军团 ID（如 38954）"))
        assert "无法查询" in panel.clan_status_label.text()
    finally:
        close_panel(panel)


# ---------------------------------------------------------------- 5) loading / 防重复
def test_clan_loading_disables_button_and_blocks_duplicate_request(qapp):
    """查询中：按钮禁用 + loading 文案；重复点击不得重复发请求。"""
    panel = make_panel(qapp)
    try:
        emitted = []
        panel.clan_profile_requested.connect(lambda player, force: emitted.append((player, force)))
        player = make_clan_player()
        set_player(panel, player)
        panel.set_clan_loading(refresh=False)
        assert panel.is_clan_loading()
        assert not panel.clan_query_button.isEnabled()
        assert panel.clan_query_button.text() == "查询中…"
        assert "正在查询军团档案" in panel.clan_status_label.text()
        panel.clan_query_button.click()
        panel._on_clan_query_clicked()
        qapp.processEvents()
        assert emitted == [], "loading 中不得重复发起请求"
        # 结果到达：恢复按钮 + 刷新文案
        panel.show_clan_profile(make_clan_profile(status=CLAN_STATUS_OK))
        assert not panel.is_clan_loading()
        assert panel.clan_query_button.isEnabled()
        assert panel.clan_query_button.text() == CLAN_REFRESH_BUTTON_TEXT
        # 刷新中：再点一次也不重复发
        panel.set_clan_loading(refresh=True)
        assert panel.clan_query_button.text() == "刷新中…"
        panel.clan_query_button.click()
        qapp.processEvents()
        assert emitted == []
        # 首次点击 -> signal(player, force=False)；展示过结果后点击 -> force=True
        panel.show_clan_profile(make_clan_profile(status=CLAN_STATUS_OK))
        panel.clan_query_button.click()
        qapp.processEvents()
        assert len(emitted) == 1 and emitted[0][0] is player and emitted[0][1] is True
        panel._clear_clan_profile(no_clan_id=False)
        panel.clan_query_button.click()
        qapp.processEvents()
        assert len(emitted) == 2 and emitted[1][1] is False
    finally:
        close_panel(panel)


# ---------------------------------------------------------------- 6) 切换 / 清空不残留
def test_clan_switch_player_or_clear_leaves_no_residue(qapp):
    """切换玩家 / 清空不残留旧军团数据；同一军团重复刷新保留结果。"""
    panel = make_panel(qapp)
    try:
        player_a = make_clan_player(clan_id=CLAN_ID, nickname="甲")
        set_player(panel, player_a)
        panel.show_clan_profile(make_clan_profile(status=CLAN_STATUS_OK))
        assert selected_texts(panel)["name"] == CLAN_NAME
        # 切到不同军团的玩家：字段 / 命中表 / message 全部清空
        player_b = make_clan_player(clan_id=CLAN_OTHER_ID, nickname="乙", clan_abbrev="OTHR")
        set_player(panel, player_b)
        values = selected_texts(panel)
        assert values["name"] == "—"
        assert values["members"] == "—" and values["hits"] == "—"
        assert values["tag"] == "OTHR", "应回退到新玩家的录像缩写"
        assert panel.clan_hit_table.rowCount() == 0 and panel.clan_hit_table.isHidden()
        assert panel.clan_message_label.text() == ""
        assert panel.clan_query_button.text() == CLAN_QUERY_BUTTON_TEXT
        # 同一玩家再次 set_player（战绩异步刷新会触发）：保留已展示数据
        set_player(panel, player_a)
        assert selected_texts(panel)["name"] == "—"  # 切回后是新空态（不同军团 -> 重置）
        panel.show_clan_profile(make_clan_profile(status=CLAN_STATUS_OK))
        set_player(panel, player_a)
        assert selected_texts(panel)["name"] == CLAN_NAME, "同一军团重复刷新不得丢结果"
        # 清空（关闭详情）：禁用 + 空态
        panel.clear()
        assert not panel.clan_query_button.isEnabled()
        assert selected_texts(panel)["name"] == "—"
        assert panel.clan_message_label.text() == ""
        assert panel.clan_hit_table.rowCount() == 0
    finally:
        close_panel(panel)


# ---------------------------------------------------------------- 7) 主题
def test_clan_status_color_follows_theme_notifier(qapp):
    """状态行颜色走 theme.color(...)；THEME_NOTIFIER.changed 后按新主题重刷（深色亮色文字）。"""
    panel = make_panel(qapp)
    try:
        set_player(panel, make_clan_player())
        theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)
        qapp.processEvents()
        panel.show_clan_profile(make_clan_profile(
            status=CLAN_STATUS_ERROR, with_members=False, error="联网失败：超时"))
        light_style = panel.clan_status_label.styleSheet().lower()
        assert light_style == "color: %s;" % theme.color("danger_text").lower()
        # 切深色：通知器回调更新为深色 danger（亮红），不是黑底黑字
        theme.apply_theme(qapp, theme.THEME_MODE_DARK)
        qapp.processEvents()
        dark_style = panel.clan_status_label.styleSheet().lower()
        assert dark_style == "color: %s;" % theme.color("danger_text").lower()
        assert dark_style != light_style
        assert theme.color("danger_text") == theme.DARK_PALETTE.danger_text
        # stale -> warning 语义色；成功 -> muted
        panel.show_clan_profile(make_clan_profile(
            status=CLAN_STATUS_STALE, stale=True, error="联网失败：超时"))
        assert panel.clan_status_label.styleSheet().lower() == \
            "color: %s;" % theme.color("warning_text").lower()
        panel.show_clan_profile(make_clan_profile(status=CLAN_STATUS_OK))
        assert panel.clan_status_label.styleSheet().lower() == \
            "color: %s;" % theme.color("muted").lower()
        # 切回浅色：颜色跟随（无陈旧深色值）
        theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)
        qapp.processEvents()
        assert panel.clan_status_label.styleSheet().lower() == \
            "color: %s;" % theme.color("muted").lower()
    finally:
        close_panel(panel)


def _region_contrast(image, rect: tuple) -> tuple:
    """区域实际渲染像素：背景 = 最多颜色；前景 = 对比度最高文字色。"""
    left, top, width, height = rect
    colors: dict = {}
    right = min(image.width() - 1, left + width - 1)
    bottom = min(image.height() - 1, top + height - 1)
    for y in range(max(0, top), bottom + 1):
        for x in range(max(0, left), right + 1):
            color = image.pixelColor(x, y)
            key = (color.red(), color.green(), color.blue())
            colors[key] = colors.get(key, 0) + 1
    assert colors, "采样区域超出截图范围：%s" % (rect,)
    bg, _count = max(colors.items(), key=lambda item: item[1])
    best = None
    for rgb, count in colors.items():
        if rgb == bg or count < 2:
            continue
        ratio = ((max(_relative_luminance(rgb), _relative_luminance(bg)) + 0.05)
                 / (min(_relative_luminance(rgb), _relative_luminance(bg)) + 0.05))
        if best is None or ratio > best[1]:
            best = (rgb, ratio)
    assert best is not None, "区域只有单一颜色：%s" % (rect,)
    return bg, best[0], best[1]


def _relative_luminance(rgb: tuple) -> float:
    channels = []
    for value in rgb:
        channel = value / 255.0
        channels.append(channel / 12.92 if channel <= 0.03928
                        else ((channel + 0.055) / 1.055) ** 2.4)
    red, green, blue = channels
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _rect_in_window(widget, window, local_rect) -> tuple:
    point = widget.mapTo(window, local_rect.topLeft())
    return (point.x(), point.y(), local_rect.width(), local_rect.height())


def test_clan_card_dark_theme_rendered_pixels_readable(qapp):
    """深色主题实际渲染像素：军团卡片背景为深色、文字对比度达标（无黑底黑字）。"""
    theme.apply_theme(qapp, theme.THEME_MODE_DARK)
    assert theme.is_dark()
    service = AppService(cfg=load_config(), mock=True)
    window = MainWindow(service)
    window.resize(TARGET_WINDOW_WIDTH, TARGET_WINDOW_HEIGHT)
    window.show()
    try:
        settle(qapp)
        window.stack.setCurrentIndex(1)
        player = make_clan_player()
        window.model.set_rows([player], _make_replay_detail([player]))
        window._apply_filters()
        settle(qapp)
        select_row(window, window.model.first_player_row())
        settle(qapp)
        window.detail_panel.show_clan_profile(make_clan_profile(status=CLAN_STATUS_OK))
        window.detail_panel.scroll_area.ensureWidgetVisible(window.detail_panel.clan_card)
        settle(qapp, 6)
        image = window.grab().toImage()

        def sample(widget, local_rect=None) -> tuple:
            rect = local_rect if local_rect is not None else widget.rect()
            return _region_contrast(image, _rect_in_window(widget, window, rect))

        # 1) 状态行（muted）
        bg, _fg, ratio = sample(window.detail_panel.clan_status_label)
        assert _relative_luminance(bg) < 0.25, "深色下军团状态行背景不够深：%s" % (bg,)
        assert ratio >= 4.5, "深色下军团状态行文字对比度不足：%.2f" % ratio
        # 2) 固定口径小字
        bg, _fg, ratio = sample(window.detail_panel.clan_scope_label)
        assert _relative_luminance(bg) < 0.25
        assert ratio >= 4.5, "深色下口径小字对比度不足：%.2f" % ratio
        # 3) profile.message
        bg, _fg, ratio = sample(window.detail_panel.clan_message_label)
        assert _relative_luminance(bg) < 0.25
        assert ratio >= 4.5, "深色下 profile.message 对比度不足：%.2f" % ratio
        # 4) 命中成员明细表头 + 单元格
        table = window.detail_panel.clan_hit_table
        assert table.rowCount() == 2
        header = table.horizontalHeader()
        bg, _fg, ratio = sample(header, header.rect().adjusted(0, 0, -header.width() + 260, 0))
        assert _relative_luminance(bg) < 0.25, "深色下命中成员表头背景不够深：%s" % (bg,)
        assert ratio >= 4.5, "深色下命中成员表头对比度不足：%.2f" % ratio
        viewport = table.viewport()
        cell_rect = table.visualRect(table.model().index(0, 0))
        bg, _fg, ratio = sample(viewport, cell_rect)
        assert _relative_luminance(bg) < 0.25, "深色下命中成员单元格背景不够深：%s" % (bg,)
        assert ratio >= 4.5, "深色下命中成员单元格对比度不足：%.2f" % ratio
    finally:
        window.close()
        service.dispose()


# ---------------------------------------------------------------- 主窗口接线造数
def _make_replay_detail(players: list) -> models.ReplayDetail:
    """按结果表玩家构造一局合成录像（含 group 行所需 team 信息）。"""
    replay_players = []
    for index, player in enumerate(players):
        replay_players.append(models.ReplayPlayer(
            nickname=player.nickname, dbid=player.dbid,
            clan_abbrev=player.clan_abbrev, clan_id=player.clan_id,
            team=player.team or 1, tank=player.tank,
        ))
    recorder = replay_players[0]
    return models.ReplayDetail(
        file_path="X:/demo/clan-%d.wotreplay" % len(players),
        file_name="clan-%d.wotreplay" % len(players),
        block_count=2,
        battle_time="2026-11-15T01:08:00+08:00",
        map_name="99_poland",
        winner_team=1,
        recorder_dbid=recorder.dbid,
        recorder_name=recorder.nickname,
        players=replay_players,
    )


def make_window_with_players(qapp, players: list):
    """构造主窗口并注入结果行 / 选中第一名玩家（不发任何真实请求）。"""
    service = AppService(cfg=load_config(), mock=True)
    window = MainWindow(service)
    window.resize(TARGET_WINDOW_WIDTH, TARGET_WINDOW_HEIGHT)
    window.show()
    settle(qapp)
    window.stack.setCurrentIndex(1)
    window.model.set_rows(players, _make_replay_detail(players))
    window._apply_filters()
    settle(qapp)
    select_row(window, window.model.first_player_row())
    settle(qapp)
    return window, service


def close_window(window, service) -> None:
    window.close()
    service.dispose()


def select_row(window, row: int) -> None:
    """选中模型行并触发明细联动（setCurrentIndex 才会发 currentRowChanged）。"""
    window.table.setCurrentIndex(window.model.index(row, 0))
    window.table.selectRow(row)
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


def row_for_clan(window, clan_id) -> int:
    """按军团 ID 找当前可见玩家行（结果表会按默认排序链重排，不能假设行序）。"""
    for row in window.model.player_rows():
        if player_clan_id(window.model.row_object(row)) == clan_id:
            return row
    return -1


# ---------------------------------------------------------------- 8) 主窗口：按需 + force 语义
def test_main_window_clan_query_on_demand_worker_and_force(qapp, monkeypatch):
    """选中玩家不自动查询；点击走 ServiceWorker 后台线程；首次 force=False、刷新 force=True。"""
    window, service = make_window_with_players(
        qapp, [make_clan_player(clan_id=CLAN_ID, nickname="军团甲", dbid=7210000001)])
    calls = []
    thread_idents = []
    result = make_clan_profile(status=CLAN_STATUS_OK)

    def fake_get_clan_profile(clan_id, force=False):
        calls.append({"clan_id": int(clan_id), "force": bool(force)})
        thread_idents.append(threading.get_ident())
        return result

    main_thread = threading.get_ident()
    try:
        monkeypatch.setattr(service, "get_clan_profile", fake_get_clan_profile)
        settle(qapp)
        # 1) 选中玩家：已经很长时间（无自动查询）
        assert calls == [], "选中玩家不得自动请求军团档案（按需联网）"
        button = window.detail_panel.clan_query_button
        assert button.isEnabled() and button.text() == CLAN_QUERY_BUTTON_TEXT
        # 2) 点击 -> 后台线程请求（主线程不被 fake 阻塞即可证明）
        button.click()
        qapp.processEvents()
        assert window._clan_worker is not None
        assert window.detail_panel.is_clan_loading()
        assert wait_until(qapp, lambda: window._clan_worker is None, timeout_s=15)
        assert calls == [{"clan_id": CLAN_ID, "force": False}]
        assert thread_idents and thread_idents[0] != main_thread, "军团查询必须在后台线程执行"
        values = selected_texts(window.detail_panel)
        assert values["name"] == CLAN_NAME and values["members"] == "4 人"
        assert window.detail_panel.clan_hit_table.rowCount() == 2
        assert "军团档案" in window.statusBar().currentMessage()
        # 3) 再次点击 = 刷新（force=True）
        button.click()
        assert wait_until(qapp, lambda: window._clan_worker is None, timeout_s=15)
        assert calls[-1] == {"clan_id": CLAN_ID, "force": True}
        # 4) 切走再切回同一军团：会话缓存直接展示，不重复联网
        other = make_clan_player(clan_id=CLAN_OTHER_ID, nickname="军团乙", dbid=7210000002)
        first = make_clan_player(clan_id=CLAN_ID, nickname="军团甲", dbid=7210000001)
        window.model.set_rows([first, other], _make_replay_detail([first, other]))
        window._apply_filters()
        settle(qapp)
        select_row(window, window.model.first_player_row())
        settle(qapp)
        before = len(calls)
        rows = window.model.player_rows()
        assert row_for_clan(window, CLAN_OTHER_ID) >= 0
        select_row(window, row_for_clan(window, CLAN_OTHER_ID))
        settle(qapp)
        assert selected_texts(window.detail_panel)["name"] == "—", "查询中切换玩家不得残留旧结果"
        select_row(window, row_for_clan(window, CLAN_ID))
        settle(qapp)
        assert len(calls) == before, "切换玩家 / 会话缓存命中时不得重复联网"
        assert selected_texts(window.detail_panel)["name"] == CLAN_NAME
    finally:
        close_window(window, service)


# ---------------------------------------------------------------- 9) 主窗口：降级 / 异常
def test_main_window_clan_failure_degrades_and_worker_exception(qapp, monkeypatch):
    """接口返回 error 与后台线程异常两种失败：中文降级到面板，不弹模态框，按钮恢复。"""
    window, service = make_window_with_players(
        qapp, [make_clan_player(clan_id=CLAN_ID, nickname="军团甲", dbid=7210000003)])
    try:
        # 1) 契约内降级：get_clan_profile 本身不抛异常，返回 status=error
        error_profile = make_clan_profile(
            status=CLAN_STATUS_ERROR, with_members=False,
            error="官方军团接口请求过于频繁（HTTP 429）：demo key 为共享限流池；请稍后再试")
        monkeypatch.setattr(service, "get_clan_profile",
                            lambda clan_id, force=False: error_profile)
        window.detail_panel.clan_query_button.click()
        assert wait_until(qapp, lambda: window._clan_worker is None, timeout_s=15)
        status = window.detail_panel.clan_status_label.text()
        assert "查询失败" in status and "HTTP 429" in status, status
        assert window.detail_panel.clan_query_button.isEnabled()
        assert window.detail_panel.clan_query_button.text() == CLAN_QUERY_BUTTON_TEXT
        assert "不代表军团整体违规" in window.detail_panel.clan_scope_label.text()
        # 2) worker 异常（ServiceWorker.failed 路径）：中文降级 + 按钮恢复
        def raise_error(clan_id, force=False):
            raise ServiceError("数据库连接不可用，无法查询军团档案")

        monkeypatch.setattr(service, "get_clan_profile", raise_error)
        window.detail_panel.clan_query_button.click()
        assert wait_until(qapp, lambda: window._clan_worker is None, timeout_s=15)
        status = window.detail_panel.clan_status_label.text()
        assert "查询失败" in status and "数据库连接不可用" in status, status
        assert window.detail_panel.clan_query_button.isEnabled()
        assert window.isVisible()
    finally:
        close_window(window, service)


# ---------------------------------------------------------------- 10) 主窗口：查询中切换丢弃
def test_main_window_switch_player_discards_stale_clan_result(qapp, monkeypatch):
    """查询中切换玩家：旧结果不得写到新玩家卡片（只进缓存）；切回时用缓存且不再联网。"""
    players = [make_clan_player(clan_id=CLAN_ID, nickname="军团甲", dbid=7210000011),
               make_clan_player(clan_id=CLAN_OTHER_ID, nickname="军团乙", dbid=7210000012)]
    window, service = make_window_with_players(qapp, players)
    calls = []
    release = threading.Event()
    profile = make_clan_profile(status=CLAN_STATUS_OK)

    def slow_get_clan_profile(clan_id, force=False):
        calls.append({"clan_id": int(clan_id), "force": bool(force)})
        release.wait(15)
        return profile

    try:
        monkeypatch.setattr(service, "get_clan_profile", slow_get_clan_profile)
        # 先明确选中军团 A 的玩家，再发起查询（结果表默认排序会重排行序）
        select_row(window, row_for_clan(window, CLAN_ID))
        settle(qapp)
        assert window.detail_panel.clan_query_button.isEnabled()
        window.detail_panel.clan_query_button.click()
        qapp.processEvents()
        assert window.detail_panel.is_clan_loading()
        assert wait_until(qapp, lambda: bool(calls), timeout_s=5.0)
        assert calls and calls[-1]["clan_id"] == CLAN_ID
        # 查询未返回时切到另一名玩家（不同军团）
        other_row = row_for_clan(window, CLAN_OTHER_ID)
        assert other_row >= 0
        select_row(window, other_row)
        settle(qapp)
        second = window.selected_player()
        assert player_clan_id(second) == CLAN_OTHER_ID
        release.set()
        assert wait_until(qapp, lambda: window._clan_worker is None, timeout_s=15)
        settle(qapp)
        # 旧军团的 profile（clan_id=CLAN_ID）不得渲染到当前玩家（其他军团）
        target = window._clan_profile_cache.get(CLAN_ID)
        assert target is not None, "结果应写入会话缓存"
        assert selected_texts(window.detail_panel)["name"] == "—", "查询中切换玩家不得残留旧结果"
        assert window.detail_panel.clan_hit_table.rowCount() == 0
        assert window.detail_panel.clan_status_label.text() == \
            "未查询：点「查询军团档案」按需联网（缓存优先，官方公开数据只读）"
        # 切回原玩家：从会话缓存展示，不再联网
        before = len(calls)
        select_row(window, row_for_clan(window, CLAN_ID))
        settle(qapp)
        assert selected_texts(window.detail_panel)["name"] == CLAN_NAME
        assert len(calls) == before, "同一军团会话缓存命中时不得重复联网"
        assert window.detail_panel.clan_query_button.text() == CLAN_REFRESH_BUTTON_TEXT
    finally:
        release.set()
        close_window(window, service)


# ---------------------------------------------------------------- 11) 主窗口：partial 禁用
def test_main_window_partial_player_disables_clan_query(qapp, monkeypatch):
    """partial 录像玩家没有 clan_id：主窗口禁用查询，点击不发请求。"""
    partial_player = make_clan_player(clan_id=None, nickname="partial玩家", dbid=None,
                                      clan_abbrev=CLAN_TAG)
    partial_player.partial = True
    window, service = make_window_with_players(qapp, [partial_player])
    calls = []

    def fake_get_clan_profile(clan_id, force=False):
        calls.append(int(clan_id))
        return make_clan_profile()

    try:
        monkeypatch.setattr(service, "get_clan_profile", fake_get_clan_profile)
        panel = window.detail_panel
        assert not panel.clan_query_button.isEnabled()
        assert "partial" in panel.clan_status_label.text()
        panel.clan_query_button.click()
        qapp.processEvents()
        assert calls == []
        assert window._clan_worker is None
    finally:
        close_window(window, service)
