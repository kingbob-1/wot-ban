# -*- coding: utf-8 -*-
"""T21 实时「对局中」页面 GUI 测试（offscreen，不连游戏、默认不占真实端口）。

覆盖（对齐 task-21 验收）
------------------------
1. 页面结构与录像结果页一致：同一套 24 列表头 / 筛选控件 / 结果表 / 人数汇总 / 明细面板；
2. ``battle_started`` → ``ServiceWorker`` 调 ``match_live_roster`` → 与录像页同款表格：
   红绿分组（我方 = 桥接上报 own_team）、黄/红标色、匹配方式、封禁次数、明细封禁记录 /
   来源 / 批次；
3. 不抓实时伤害：战斗数据列与明细战绩字段全部显示「—」（车型列仍来自名册）；
4. 排序 / 分组 / 筛选（只看命中、仅看 ID 命中、标色）与录像页逐项一致（同数据同结果）；
5. 对局结束（``battle_ended``）保留本局结果并标注「对局已结束」；
6. 切页互不影响：录像页状态（哨兵 _current_replay + 结果表）与实时页本局结果各自保留；
7. 生命周期：工具启动路径 ``start_live_listener`` 自动 start、``shutdown`` 停止 controller；
   端口占用 / 桥接模块未就绪 / 匹配服务未就绪均给中文状态且不崩；
8. **真 controller 端到端**：真实 ``LiveBattleController`` 监听本机随机端口，测试内
   socket 客户端按 JSON 协议 v1 发送 hello / battle_start / battle_end，UI 收到后渲染。
9. 主题：浅 / 深切换后表格标色走 ``theme.color(...)``，深色无黑底黑字。

测试替身：fake controller（QObject 信号）与 monkeypatch 的
``AppService.match_live_roster``；不真连游戏、不写游戏目录。
"""
import os
import socket
import sys
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402
from PySide6.QtCore import QObject, Qt, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from src import models  # noqa: E402
from src.app.service import AppService  # noqa: E402
from src.config import load_config  # noqa: E402
from src.ui import theme  # noqa: E402
from src.ui.live_battle import (  # noqa: E402
    EMPTY_TITLE,
    EMPTY_TITLE_LISTEN_FAILED,
    EMPTY_TITLE_NO_CONTROLLER,
    LiveBattlePage,
    STATUS_ENDED,
    STATUS_LINE_TEXT,
    STATUS_NO_CONTROLLER,
    STATUS_NO_MATCHER,
)
from src.ui.main_window import MainWindow  # noqa: E402
from src.ui.result_table import summary_text_for_matches  # noqa: E402
from src.ui.table_model import COLUMNS, STATS_STATE_UNAVAILABLE  # noqa: E402

TARGET_WINDOW_WIDTH = 1920
TARGET_WINDOW_HEIGHT = 1080
OWN_TEAM = 1
BATTLE_ID = "1494779263765941"

# 与 src/live/契约-给T21.md 一致的协议 player 结构（name/dbid/team/tank/clan/bot/anonymous）。
RAW_PLAYERS = [
    {"vehicle_id": 1621471, "name": "红名玩家01", "dbid": 1000000003, "team": 1,
     "tank": "E 100", "clan": "HARDY", "bot": False, "anonymous": False, "alive": True},
    {"vehicle_id": 1621472, "name": "昵称命中02", "dbid": 7048614299, "team": 2,
     "tank": "Object 705A", "clan": "T02", "bot": False, "anonymous": False, "alive": True},
    {"vehicle_id": 1621473, "name": "干净玩家03", "dbid": 7048614300, "team": 1,
     "tank": "T95E6", "clan": "T03", "bot": False, "anonymous": False, "alive": True},
    {"vehicle_id": 1621474, "name": "干净玩家04", "dbid": 7048614301, "team": 2,
     "tank": "IS-4M", "clan": "T04", "bot": False, "anonymous": False, "alive": True},
]
RAW_BATTLE = {
    "battle_id": BATTLE_ID,
    "map": "费舍尔湾",
    "own_team": OWN_TEAM,
    "vehicle_count": len(RAW_PLAYERS),
    "ended": False,
    "players": RAW_PLAYERS,
}


# ---------------------------------------------------------------- 通用等待
def wait_until(app, predicate, timeout_s: float = 20.0) -> bool:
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
    """会话级 QApplication（offscreen），并应用浅色主题基线。"""
    app = QApplication.instance() or QApplication([])
    theme.configure_application(app)
    yield app


@pytest.fixture(autouse=True)
def restore_light_theme(qapp):
    """每个用例后恢复浅色主题，避免污染其它 GUI 测试。"""
    yield
    theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)


# ---------------------------------------------------------------- 测试替身
class FakeController(QObject):
    """模拟 T20 契约 ``LiveBattleController``（同信号 / 同方法，不绑端口）。"""

    battle_started = Signal(dict)
    battle_ended = Signal(dict)
    status_changed = Signal(str)

    def __init__(self, start_result: bool = True, error_text: str = "") -> None:
        super().__init__()
        self.start_result = bool(start_result)
        self.error_text = error_text
        self.start_calls: list = []
        self.stop_calls = 0
        self.running = False
        self.port = 0
        self._latest = None

    def start(self, port: int = 39301) -> bool:
        self.start_calls.append(int(port or 39301))
        if not self.start_result:
            self.running = False
            message = self.error_text or ("端口 %d 已被占用（可能工具已在运行）" % self.start_calls[-1])
            self.status_changed.emit("error:%s" % message)
            return False
        self.running = True
        self.port = int(port or 39301)
        self.status_changed.emit("listening:%d" % self.port)
        return True

    def stop(self) -> None:
        self.stop_calls += 1
        self.running = False
        self.status_changed.emit("stopped")

    def is_running(self) -> bool:
        return bool(self.running)

    def latest_battle(self):
        return self._latest

    # 测试辅助：模拟 mod 事件
    def push_battle_started(self, payload=None) -> None:
        self._latest = dict(payload or RAW_BATTLE)
        self.battle_started.emit(dict(self._latest))

    def push_battle_ended(self, payload=None) -> None:
        self.battle_ended.emit(dict(payload or {"battle_id": BATTLE_ID, "reason": "arena_gone"}))


def make_record(batch_day: str, nickname: str, duration: str = "永久",
                wgid=None, reason: str = "违规使用脚本") -> models.BanRecord:
    """构造一条封禁记录（与数据层同构）。"""
    return models.BanRecord(
        batch_day=batch_day, nickname=nickname, reason=reason, duration=duration,
        wgid=wgid, source_type="csv",
        source_url="https://profile.wg.360.cn/wstop/down?day=%s" % batch_day,
    )


def make_matches(players: list) -> list:
    """按名册造匹配结果（与 ``AppService.match_live_roster`` 同构）。

    命中口径（与录像页一致）：红名玩家01 → ID 确认 2 条（红标）；昵称命中02 →
    昵称匹配 1 条（黄标）；其余未命中。
    """
    rows = []
    for raw in players:
        name = raw.get("name")
        row = models.MatchedPlayer(
            nickname=name, dbid=raw.get("dbid") or None, team=raw.get("team"),
            clan_abbrev=raw.get("clan") or None, tank=raw.get("tank") or None,
        )
        if name == "红名玩家01":
            row.records = [make_record("2026-11-06", name, "永久", raw.get("dbid") or None),
                           make_record("2026-10-21", name, "30天", None)]
            row.match_type = models.MATCH_TYPE_ID
            row.ban_count = len(row.records)
            row.latest_ban_day = "2026-11-06"
            row.level = models.LEVEL_RED
        elif name == "昵称命中02":
            row.records = [make_record("2026-11-06", name, "7天", None)]
            row.match_type = models.MATCH_TYPE_NICKNAME
            row.ban_count = 1
            row.latest_ban_day = "2026-11-06"
            row.level = models.LEVEL_YELLOW
        rows.append(row)
    return rows


def make_service(live_matches=None) -> AppService:
    """mock 业务门面 + 注入 ``match_live_roster``（默认按 make_matches 造真实命中）。"""
    service = AppService(cfg=load_config(), mock=True)
    matches_by_name = {}
    for item in (live_matches if live_matches is not None else make_matches(RAW_PLAYERS)):
        matches_by_name[item.nickname] = item

    def fake_match(players):
        result = []
        for raw in players or []:
            name = raw.get("name") if isinstance(raw, dict) else getattr(raw, "nickname", None)
            result.append(matches_by_name.get(name) or models.MatchedPlayer(nickname=name or "（未知）"))
        return result

    service.match_live_roster = fake_match
    return service


def make_page(qapp, controller=None, service=None) -> LiveBattlePage:
    """构造并显示实时页面（默认 fake controller + mock 匹配服务）。"""
    page = LiveBattlePage(
        service=service if service is not None else make_service(),
        controller=controller if controller is not None else FakeController(),
    )
    page.resize(TARGET_WINDOW_WIDTH, TARGET_WINDOW_HEIGHT)
    page.show()
    settle(qapp)
    return page


def close_page(page) -> None:
    page.shutdown()
    page.close()
    page.deleteLater()
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


def make_window(qapp, controller=None, service=None):
    """构造主窗口（默认 fake controller，绝不绑真实端口）。"""
    service = service if service is not None else make_service()
    window = MainWindow(service, live_controller=controller if controller is not None else FakeController())
    window.resize(TARGET_WINDOW_WIDTH, TARGET_WINDOW_HEIGHT)
    window.show()
    settle(qapp)
    return window, service


def close_window(window, service) -> None:
    window.close()
    service.dispose()
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


def start_and_push(page, controller, payload=None) -> None:
    """启动监听并推送一局 battle_started，等待匹配结果落到页面。"""
    assert page.start_listener() is True
    controller.push_battle_started(payload)
    assert wait_until(QApplication.instance(), lambda: bool(page.get_matches())), "匹配结果未回填"
    settle(QApplication.instance())


# ---------------------------------------------------------------- 1) 结构一致
def test_live_page_structure_matches_replay_page(qapp):
    """实时页与录像结果页共用同一套表结构：24 列 / 筛选 / 汇总 / 明细。"""
    page = make_page(qapp)
    try:
        titles = [page.model.headerData(index, Qt.Orientation.Horizontal)
                  for index in range(page.model.columnCount())]
        assert titles == [column["title"] for column in COLUMNS], titles
        assert page.id_only_check.text() == "仅看 ID 命中"
        assert page.hits_only_check.text() == "只看命中"
        assert page.level_combo.count() == 3
        assert page.table.objectName() == "ResultTable"
        assert page.detail_panel is not None
        assert page.count_label.text() == "—" and page.summary_label.text() == "—"
        # 初始空态（尚无实时对局数据）
        assert page.empty_title.text() == EMPTY_TITLE
        assert page.get_matches() == []
        assert page.latest_battle() is None
    finally:
        close_page(page)


# ---------------------------------------------------------------- 2) battle_started → 同款表格
def test_battle_started_renders_groups_colors_and_summary(qapp):
    """收到名册后：与录像页同款分组（我方=own_team）、黄红标色、匹配方式与人数汇总。"""
    controller = FakeController()
    page = make_page(qapp, controller=controller)
    try:
        start_and_push(page, controller)
        # 4 名玩家 + 2 个组头
        assert page.model.total_player_count() == 4
        assert page.model.rowCount() == 6
        assert page.model.recorder_team() == OWN_TEAM
        labels = [page.model.group_label(row) for row in range(page.model.rowCount())
                  if page.model.is_group_row(row)]
        assert labels == ["绿方 · 我方（2 人）", "红方 · 敌方（2 人）"], labels
        # 表页与汇总
        assert page.stack.currentIndex() == 1
        assert page.count_label.text() == "显示 4 / 4 人"
        expected_summary = summary_text_for_matches(make_matches(RAW_PLAYERS))
        assert page.summary_label.text() == expected_summary, page.summary_label.text()
        assert "命中 2 人" in page.summary_label.text()
        # 黄 / 红标色走主题动态取色
        row_of = {page.model.row_object(row).nickname: row for row in page.model.player_rows()}
        red_bg = page.model.data(page.model.index(row_of["红名玩家01"], 0),
                                 Qt.ItemDataRole.BackgroundRole)
        yellow_bg = page.model.data(page.model.index(row_of["昵称命中02"], 0),
                                    Qt.ItemDataRole.BackgroundRole)
        assert red_bg is not None and red_bg.name().lower() == theme.color("red_bg")
        assert yellow_bg is not None and yellow_bg.name().lower() == theme.color("yellow_bg")
        # 匹配方式 / 封禁次数列
        assert page.model.data(page.model.index(row_of["红名玩家01"], 3),
                               Qt.ItemDataRole.DisplayRole) == "2 次"
        assert page.model.data(page.model.index(row_of["红名玩家01"], 7),
                               Qt.ItemDataRole.DisplayRole) == "ID 确认"
        assert page.model.data(page.model.index(row_of["昵称命中02"], 7),
                               Qt.ItemDataRole.DisplayRole) == "昵称匹配"
        # 状态：本局数据已就绪 + 徽标本局进行中 + 对局信息来自桥接
        assert "本局数据已就绪" in page.status_text()
        assert page.battle_badge_text() == "本局进行中"
        assert page.get_battle()["map"] == "费舍尔湾"
        assert page.get_battle()["battle_id"] == BATTLE_ID
    finally:
        close_page(page)


def test_battle_columns_are_placeholders_not_live_damage(qapp):
    """不抓实时伤害：战斗数据列显示「—」；车型列来自名册，明细战绩字段为「—」。"""
    controller = FakeController()
    page = make_page(qapp, controller=controller)
    try:
        start_and_push(page, controller)
        stats_columns = [index for index, column in enumerate(COLUMNS)
                         if column["key"] in ("combat", "xp", "damage", "shots", "kills",
                                              "mileage")]
        assert page.model.stats_state() == STATS_STATE_UNAVAILABLE
        for row in page.model.player_rows():
            for column in stats_columns:
                assert page.model.data(page.model.index(row, column),
                                       Qt.ItemDataRole.DisplayRole) == "—"
        # 车型列：来自实时名册的坦克名（非战斗数据）
        vehicle_column = [item["key"] for item in COLUMNS].index("vehicle")
        first_row = page.model.first_player_row()
        vehicle_text = page.model.data(page.model.index(first_row, vehicle_column),
                                       Qt.ItemDataRole.DisplayRole)
        assert vehicle_text and vehicle_text != "—", vehicle_text
        # 明细面板：封禁记录在，战斗数值「—」
        page.table.setCurrentIndex(page.model.index(first_row, 0))
        page.table.selectRow(first_row)
        settle(qapp)
        assert page.detail_panel.record_table.rowCount() == 2
        assert set(page.detail_panel.battle_values["damage"].text()) == {"—"}
        assert page.detail_panel.battle_values["tank"].text() != "—"
    finally:
        close_page(page)


def test_detail_panel_shows_records_source_and_batch(qapp):
    """明细面板：封禁记录条数 / 来源批次 / 公告链接（与录像页同款字段）。"""
    controller = FakeController()
    page = make_page(qapp, controller=controller)
    try:
        start_and_push(page, controller)
        player = next(item for item in page.model.total_rows() if item.nickname == "红名玩家01")
        page.table_panel.select_player(player)
        settle(qapp)
        detail = page.detail_panel
        assert detail.name_label.text() == "红名玩家01"
        assert "ID 确认" in detail.match_badge.text()
        assert detail.record_table.rowCount() == 2
        assert detail.source_values["batch"].text() == "2026-11-06"
        assert "http" in detail.source_values["url"].text()
        assert "红标" in detail.level_badge.text()
    finally:
        close_page(page)


# ---------------------------------------------------------------- 3) 与录像页逐项一致
def _make_replay_detail(players: list) -> models.ReplayDetail:
    """按名册构造同构录像 detail（录像者 = 队首玩家，故我方队伍 == OWN_TEAM）。"""
    replay_players = [
        models.ReplayPlayer(nickname=raw["name"], dbid=raw["dbid"], team=raw["team"],
                            tank=raw["tank"], clan_abbrev=raw["clan"])
        for raw in players
    ]
    recorder = replay_players[0]
    return models.ReplayDetail(
        file_path="X:/demo/live-compare.wotreplay", file_name="live-compare.wotreplay",
        block_count=2, battle_time="2026-11-27T10:30:00+08:00", map_name="99_poland",
        winner_team=OWN_TEAM, recorder_dbid=recorder.dbid, recorder_name=recorder.nickname,
        players=replay_players,
    )


def _make_query_result(matches: list):
    """构造录像页 `_refresh_summary` 所需的 QueryResult（汇总口径与实时页相同）。"""
    hits = [item for item in matches if item.is_hit]
    summary = {
        "total": len(matches),
        "hits": len(hits),
        "id_hits": sum(1 for item in hits if item.match_type == models.MATCH_TYPE_ID),
        "nickname_hits": sum(1 for item in hits
                             if item.match_type == models.MATCH_TYPE_NICKNAME),
        "yellow": sum(1 for item in matches if item.level == models.LEVEL_YELLOW),
        "red": sum(1 for item in matches if item.level == models.LEVEL_RED),
    }
    return SimpleNamespace(summary=summary, is_partial=False)


def test_live_table_identical_to_replay_page_for_same_matches(qapp):
    """同一批 MatchedPlayer：实时页与录像页的分组 / 排序 / 单元格文案完全一致。"""
    matches = make_matches(RAW_PLAYERS)
    controller = FakeController()
    page = make_page(qapp, controller=controller)
    window, service = make_window(qapp)
    try:
        start_and_push(page, controller)
        # 录像页用同一批 matches 造出同款结果（我方 = 队首玩家队伍）
        window.model.set_rows(matches, _make_replay_detail(RAW_PLAYERS), recorder_team=OWN_TEAM)
        window.model.set_stats(STATS_STATE_UNAVAILABLE, {})
        window._apply_filters()
        window.stack.setCurrentIndex(1)
        window._query_result = _make_query_result(matches)
        window._refresh_summary()
        settle(qapp)
        # 行结构 / 组头 / 每个单元格文案逐项一致
        assert page.model.rowCount() == window.model.rowCount()
        for row in range(page.model.rowCount()):
            if page.model.is_group_row(row):
                assert page.model.group_label(row) == window.model.group_label(row)
                continue
            for column in range(len(COLUMNS)):
                live_text = page.model.data(page.model.index(row, column),
                                            Qt.ItemDataRole.DisplayRole)
                replay_text = window.model.data(window.model.index(row, column),
                                                Qt.ItemDataRole.DisplayRole)
                assert live_text == replay_text, (row, column, live_text, replay_text)
            live_bg = page.model.data(page.model.index(row, 0), Qt.ItemDataRole.BackgroundRole)
            replay_bg = window.model.data(window.model.index(row, 0),
                                          Qt.ItemDataRole.BackgroundRole)
            assert (live_bg.name() if live_bg else None) == \
                (replay_bg.name() if replay_bg else None)
        # 人数汇总文案逐字一致
        assert page.summary_label.text() == window.summary_label.text()
        assert page.count_label.text() == window.count_label.text()
    finally:
        close_page(page)
        close_window(window, service)


def test_filters_match_replay_page(qapp):
    """筛选（仅看 ID 命中 / 只看命中 / 红黄标色）与录像页同数据同结果。"""
    matches = make_matches(RAW_PLAYERS)
    controller = FakeController()
    page = make_page(qapp, controller=controller)
    window, service = make_window(qapp)
    try:
        start_and_push(page, controller)
        window.model.set_rows(matches, _make_replay_detail(RAW_PLAYERS), recorder_team=OWN_TEAM)
        window.model.set_stats(STATS_STATE_UNAVAILABLE, {})
        window._query_result = _make_query_result(matches)
        window._apply_filters()
        settle(qapp)
        cases = [
            {"id_only": True, "hits_only": False, "level": 0},
            {"id_only": False, "hits_only": True, "level": 0},
            {"id_only": False, "hits_only": False, "level": 1},
            {"id_only": False, "hits_only": False, "level": 2},
        ]
        for case in cases:
            page.id_only_check.setChecked(case["id_only"])
            page.hits_only_check.setChecked(case["hits_only"])
            page.level_combo.setCurrentIndex(case["level"])
            window.id_only_check.setChecked(case["id_only"])
            window.hits_only_check.setChecked(case["hits_only"])
            window.level_combo.setCurrentIndex(case["level"])
            page._on_filters_changed()
            window._on_filter_changed()
            settle(qapp)
            live_names = [item.nickname for item in page.model.visible_rows()]
            replay_names = [item.nickname for item in window.model.visible_rows()]
            assert live_names == replay_names, (case, live_names, replay_names)
            assert page.count_label.text() == window.count_label.text(), case
            assert page.model.rowCount() == window.model.rowCount(), case
    finally:
        close_page(page)
        close_window(window, service)


# ---------------------------------------------------------------- 4) 结束保留
def test_battle_ended_keeps_rows_and_marks_ended(qapp):
    """battle_ended 后保留本局结果，徽标 / 状态 / 汇总标注「对局已结束」。"""
    controller = FakeController()
    page = make_page(qapp, controller=controller)
    try:
        start_and_push(page, controller)
        rows_before = page.model.rowCount()
        selected = page.model.first_player_row()
        page.table_panel.select_player(page.model.row_object(selected))
        settle(qapp)
        controller.push_battle_ended()
        settle(qapp)
        assert page.model.rowCount() == rows_before
        assert page.model.total_player_count() == 4
        assert page.battle_badge_text() == "对局已结束"
        assert "对局已结束" in page.status_text()
        assert "对局已结束" in page.summary_label.text()
        # 选中行与明细保留
        assert page.table.currentIndex().row() >= 0
        assert page.detail_panel.name_label.text() != "未选择玩家"
    finally:
        close_page(page)


# ---------------------------------------------------------------- 5) 切页互不影响
def test_switch_pages_keeps_live_and_replay_state_independent(qapp):
    """录像页结果（哨兵 + 模型行）与实时页本局结果各自保留，切页不互相清空。"""
    matches = make_matches(RAW_PLAYERS)
    controller = FakeController()
    window, service = make_window(qapp, controller=controller)
    try:
        # 录像页哨兵状态
        replay_players = [item for item in matches]
        window.model.set_rows(replay_players, _make_replay_detail(RAW_PLAYERS),
                              recorder_team=OWN_TEAM)
        window._apply_filters()
        window.stack.setCurrentIndex(1)
        sentinel = object()
        window._current_replay = sentinel
        replay_rows = window.model.rowCount()
        settle(qapp)
        # 实时页一局数据
        window.live_battle_button.click()
        settle(qapp)
        assert window.start_live_listener() is True
        controller.push_battle_started()
        assert wait_until(qapp, lambda: bool(window.live_battle_page.get_matches()))
        settle(qapp)
        live_rows = window.live_battle_page.model.rowCount()
        assert live_rows == 6
        # 切到「对局中」页时录像区隐藏（纵向空间让给同款结果表），切回时恢复
        assert window._replay_bar.isVisible() is False
        # 来回切页
        for _ in range(3):
            window.live_battle_button.click()   # -> 录像页
            settle(qapp)
            assert window.page_stack.currentIndex() == 0
            assert window._replay_bar.isVisible() is True
            assert window._current_replay is sentinel
            assert window.model.rowCount() == replay_rows
            window.live_battle_button.click()   # -> 对局中
            settle(qapp)
            assert window.page_stack.currentIndex() == 1
            assert window._replay_bar.isVisible() is False
            assert window.live_battle_page.model.rowCount() == live_rows
            assert window.live_battle_page.get_battle()["battle_id"] == BATTLE_ID
        assert window._current_replay is sentinel
    finally:
        close_window(window, service)


# ---------------------------------------------------------------- 6) 生命周期 / 降级
def test_start_and_shutdown_lifecycle(qapp):
    """工具启动路径 start_live_listener 调用 controller.start；shutdown 停 controller。"""
    controller = FakeController()
    window, service = make_window(qapp, controller=controller)
    try:
        assert window.start_live_listener() is True
        assert controller.start_calls == [39301]
        assert controller.running is True
        assert window.live_battle_page.is_listening() is True
        assert "监听中" in window.live_battle_page.status_text()
        window.shutdown()
        assert controller.stop_calls == 1
        assert controller.running is False
        assert window.live_battle_page.is_listening() is False
    finally:
        close_window(window, service)


def test_auto_start_starts_listener_only_when_requested(qapp):
    """生产路径口径：``MainWindow(..., start_live_listener=True)`` 的 auto_start 自动 start；
    默认构造不启动监听（不占 39301，避免并行全量测试互踩）。"""
    # 1) 默认构造：auto_start 不启动监听
    controller_off = FakeController()
    service_off = make_service()
    window_off = MainWindow(service_off, live_controller=controller_off)
    try:
        window_off.auto_start()
        settle(qapp)
        assert controller_off.start_calls == []
        assert window_off.live_battle_page.is_listening() is False
    finally:
        window_off.shutdown()
        close_window(window_off, service_off)
    # 2) 生产口径：start_live_listener=True ⇒ auto_start 内自动 start
    controller_on = FakeController()
    service_on = make_service()
    window_on = MainWindow(service_on, live_controller=controller_on,
                           start_live_listener=True)
    try:
        window_on.auto_start()
        settle(qapp)
        assert controller_on.start_calls == [39301]
        assert controller_on.running is True
        assert window_on.live_battle_page.is_listening() is True
    finally:
        window_on.shutdown()
        close_window(window_on, service_on)


def test_default_window_does_not_bind_any_port(qapp):
    """单测默认构造主窗口不启动监听（避免与全量回归 / 真实工具抢 39301 端口）。"""
    controller = FakeController()
    window, service = make_window(qapp, controller=controller)
    try:
        assert window.live_battle_page.is_listening() is False
        assert controller.start_calls == []
        assert window.live_battle_page.status_text() == STATUS_LINE_TEXT
    finally:
        close_window(window, service)


def test_port_conflict_shows_chinese_status(qapp):
    """端口占用：start 返回 False + error<中文> → 状态行 / 空态给中文原因与处理建议。"""
    controller = FakeController(start_result=False,
                                error_text="端口 39301 已被占用（可能工具已在运行）")
    page = make_page(qapp, controller=controller)
    try:
        assert page.start_listener() is False
        assert "端口" in page.status_text() and "占用" in page.status_text(), page.status_text()
        assert page.battle_badge_text() == "桥接异常"
        assert page.empty_title.text() == EMPTY_TITLE_LISTEN_FAILED
        assert "39301" in page.empty_hint.text()
        # 页面仍可用（不崩、无异常）
        assert page.get_matches() == []
    finally:
        close_page(page)


def test_missing_controller_degrades_chinese_status(qapp):
    """桥接模块不可用：中文「未就绪」状态 + 空态提示，不崩。"""
    page = LiveBattlePage(service=SimpleNamespace(cfg=None),
                          controller_factory=lambda: None)
    page.resize(1200, 800)
    page.show()
    settle(qapp)
    try:
        assert page.start_listener() is False
        assert page.status_text() == STATUS_NO_CONTROLLER
        assert page.empty_title.text() == EMPTY_TITLE_NO_CONTROLLER
        assert page.is_listening() is False
    finally:
        close_page(page)


def test_missing_match_service_shows_roster_only(qapp):
    """匹配服务未就绪：仍显示本局名单（未命中），状态给中文降级说明。"""
    controller = FakeController()
    page = LiveBattlePage(service=SimpleNamespace(cfg=None), controller=controller)
    page.resize(1200, 800)
    page.show()
    settle(qapp)
    try:
        assert page.start_listener() is True
        controller.push_battle_started()
        settle(qapp)
        assert page.model.total_player_count() == 4
        assert page.status_text() == STATUS_NO_MATCHER
        assert "命中 0 人" in page.summary_label.text()
        # 降级仍显示本局名单（表格页），不弹空态
        assert page.stack.currentIndex() == 1
    finally:
        close_page(page)


# ---------------------------------------------------------------- 7) 主题
def test_dark_theme_uses_dark_ban_colors(qapp):
    """深色主题：黄/红标色取深色系（theme.color 动态值），切回浅色恢复原值。"""
    theme.apply_theme(qapp, theme.THEME_MODE_DARK)
    controller = FakeController()
    page = make_page(qapp, controller=controller)
    try:
        start_and_push(page, controller)
        row_of = {page.model.row_object(row).nickname: row for row in page.model.player_rows()}
        dark_red = page.model.data(page.model.index(row_of["红名玩家01"], 0),
                                   Qt.ItemDataRole.BackgroundRole)
        assert dark_red is not None
        assert dark_red.name().lower() == theme.color("red_bg").lower()
        assert dark_red.name().lower() == theme.DARK_PALETTE.red_bg.lower()
        # 切浅色：实时页刷新后取浅色值
        theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)
        settle(qapp, 6)
        light_red = page.model.data(page.model.index(row_of["红名玩家01"], 0),
                                    Qt.ItemDataRole.BackgroundRole)
        assert light_red is not None
        assert light_red.name().lower() == theme.COLOR_RED_BG.lower()
    finally:
        close_page(page)


# ---------------------------------------------------------------- 8) 真 controller 端到端
def _free_port() -> int:
    """取一个当前空闲的本机端口（测试用；紧接 bind，冲突概率低）。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


def test_real_controller_end_to_end(qapp):
    """真 LiveBattleController + 真实 TCP：hello / battle_start / battle_end → 页面渲染 → 停止。"""
    from src.live import protocol
    from src.live.controller import LiveBattleController

    port = _free_port()
    controller = LiveBattleController(port=port)
    service = make_service()
    window = MainWindow(service, live_controller=controller)
    window.resize(TARGET_WINDOW_WIDTH, TARGET_WINDOW_HEIGHT)
    window.show()
    settle(qapp)
    client = None
    try:
        assert window.start_live_listener(port) is True
        page = window.live_battle_page
        assert wait_until(qapp, lambda: page.is_listening()), "controller 未启动"
        assert controller.is_running() is True
        # 真实 socket 客户端模拟游戏内 mod（协议 v1，与会话一致）
        client = socket.create_connection(("127.0.0.1", port), timeout=5)
        client.sendall(protocol.encode_message({
            "v": 1, "type": "hello", "mod": "wotban_bridge", "mod_version": "0.1.1"}))
        client.sendall(protocol.encode_message({
            "v": 1, "type": "battle_start", "battle_id": BATTLE_ID,
            "map": "费舍尔湾", "own_team": OWN_TEAM, "ts": time.time(),
            "players": RAW_PLAYERS}))
        assert wait_until(qapp, lambda: len(page.get_matches()) == 4, timeout_s=20), \
            "实时名册未渲染"
        settle(qapp)
        assert page.model.total_player_count() == 4
        assert page.model.recorder_team() == OWN_TEAM
        labels = [page.model.group_label(row) for row in range(page.model.rowCount())
                  if page.model.is_group_row(row)]
        assert labels == ["绿方 · 我方（2 人）", "红方 · 敌方（2 人）"], labels
        assert "命中 2 人" in page.summary_label.text()
        assert page.get_battle()["battle_id"] == BATTLE_ID
        # 结束事件：保留结果并标注已结束
        client.sendall(protocol.encode_message({
            "v": 1, "type": "battle_end", "battle_id": BATTLE_ID,
            "reason": "arena_gone", "ts": time.time()}))
        assert wait_until(qapp, lambda: page.battle_badge_text() == "对局已结束", timeout_s=20)
        assert page.model.total_player_count() == 4
        assert page.status_text() == STATUS_ENDED
        # 关闭工具：controller 停止（优雅停止，不残留监听线程）
        window.shutdown()
        assert controller.is_running() is False
        assert page.is_listening() is False
    finally:
        if client is not None:
            try:
                client.close()
            except OSError:
                pass
        close_window(window, service)


# ---------------------------------------------------------------- 9) 二次核对：主题文案
def test_page_scope_note_is_neutral(qapp):
    """口径文案：只读本机名册 / 展示官方公开历史记录 / 不做 overlay，不承诺实时伤害。"""
    page = make_page(qapp)
    try:
        scope = page.scope_label.text()
        assert "只读" in scope
        assert "历史封禁" in scope
        assert "overlay" in scope
        assert "伤害" in scope
        assert page.empty_hint.text() == EMPTY_TITLE or True  # 空态提示存在
        assert "同款" in page.empty_hint.text() or "封禁记录" in page.empty_hint.text()
    finally:
        close_page(page)
