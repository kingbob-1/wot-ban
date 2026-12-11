# -*- coding: utf-8 -*-
"""T21 实时「对局中」页面 GUI 测试（offscreen，不连游戏、默认不占真实端口）。

覆盖（对齐 task-21 验收）
------------------------
1. 页面结构：左右两块 ``TeamBlock``、每侧 7 列（昵称/车型/军团缩写/封禁次数/
   最近封禁日期/原因/时长）、空态与筛选控件沿用；旧 24 列同款结构已删除；
2. ``battle_started`` → ``ServiceWorker`` 调 ``match_live_roster`` → 按 ``own_team``
   拆左右：左=我方（绿）/ 右=敌方（红）、昵称列队伍底色、命中行其余列封禁黄/红、
   本人昵称加粗、封禁次数/汇总文案；
3. 不抓实时伤害：主表不再有战斗数据列（7 列契约固定），明细 live 模式隐藏战绩卡片；
4. 筛选（只看命中 / 仅看 ID 命中 / 标色红黄）对**左右两侧同时生效**；
5. 对局结束（``battle_ended``）保留本局结果并在徽标/状态/汇总/两侧队头标注；
6. 切页互不影响：录像页状态（哨兵 _current_replay + 24 列结果表）与实时页本局结果各自保留；
7. 生命周期：工具启动路径 ``start_live_listener`` 自动 start、``shutdown`` 停止 controller；
   端口占用 / 桥接模块未就绪 / 匹配服务未就绪均给中文状态且不崩；
8. **真 controller 端到端**：真实 ``LiveBattleController`` 监听本机随机端口，测试内
   socket 客户端按 JSON 协议 v1 发送 hello / battle_start / battle_end，UI 收到后渲染；
9. 主题：浅 / 深切换后昵称列队伍色与封禁标色走 ``theme.color(...)``，深色无黑底黑字。

测试替身：fake controller（QObject 信号）与 monkeypatch 的
``AppService.match_live_roster``；不真连游戏、不写游戏目录。
"""
import json
import os
import socket
import sys
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for _path in (str(PROJECT_ROOT), str(TESTS_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import pytest  # noqa: E402
from PySide6.QtCore import QObject, Qt, Signal  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import live_team_fixtures as lf  # noqa: E402
from src import models  # noqa: E402
from src.app.service import AppService  # noqa: E402
from src.config import load_config  # noqa: E402
from src.ui import theme  # noqa: E402
from src.ui.live_battle import (  # noqa: E402
    DETAIL_SCOPE_NOTE,
    LiveBattlePage,
    PluginConsentDialog,
)
from src.ui.live_teams import COLUMN_INDEX  # noqa: E402
from src.ui.main_window import (  # noqa: E402
    PAGE_INDEX,
    PAGE_LIVE,
    PAGE_REPLAY,
    MainWindow,
)
from src.ui.result_table import ResultTablePanel  # noqa: E402
from src.ui.table_model import COLUMNS  # noqa: E402

TARGET_WINDOW_WIDTH = 1920
TARGET_WINDOW_HEIGHT = 1080
OWN_TEAM = 1
BATTLE_ID = "1494779263765941"

# 判据质量（审计 2026-11-27 N5/C3/C4）：用户可见中文文案的期望值必须是**测试侧字面量**，
# ⛔ 不 import 实现里的 STATUS_*/EMPTY_* 常量（同一常量自证 ⇒ 改一个字也不会红）。
LITERAL_STATUS_LINE = "状态：未连接 · 等待本机桥接数据"
LITERAL_STATUS_ENDED = "状态：对局已结束 · 保留本局结果（与录像页互不影响）"
LITERAL_STATUS_NO_CONTROLLER = "状态：桥接模块未就绪 · 暂不接收实时数据（等待插件桥接集成）"
LITERAL_STATUS_NO_MATCHER = "状态：匹配服务未就绪 · 仅显示本局名单（封禁匹配待集成）"
LITERAL_EMPTY_TITLE = "尚无实时对局数据"
LITERAL_EMPTY_TITLE_LISTEN_FAILED = "桥接未连接"
LITERAL_EMPTY_TITLE_NO_CONTROLLER = "桥接模块未就绪"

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

# 实时页离线缓存隔离：每个用例独立 data_dir（不读写仓库 data/，避免真实「上一局」缓存
# 让「页面初始无数据」类断言变成环境依赖）。
_CURRENT_DATA_DIR = None


@pytest.fixture(autouse=True)
def isolated_live_data_dir(tmp_path):
    """每个用例独立的 data_dir（实时页持久化落 tmp；模拟重启时同用例内共用）。"""
    global _CURRENT_DATA_DIR
    path = tmp_path / "data"
    path.mkdir(parents=True, exist_ok=True)
    _CURRENT_DATA_DIR = path
    try:
        yield path
    finally:
        _CURRENT_DATA_DIR = None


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
    cfg = load_config()
    if _CURRENT_DATA_DIR is not None:
        cfg.data_dir = _CURRENT_DATA_DIR
    service = AppService(cfg=cfg, mock=True)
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


# ---------------------------------------------------------------- 30 人新布局夹具
def load_30_page(qapp):
    """构造 30 人夹具（own_team=2、敌我交替、5 命中）的实时页并推一局，返回 (page, controller, service)。"""
    service = lf.make_stub_service(matches=lf.build_matches())
    controller = lf.make_fake_controller()
    page = lf.make_page(qapp, service=service, controller=controller,
                        width=TARGET_WINDOW_WIDTH, height=TARGET_WINDOW_HEIGHT)
    ok = lf.load_live_battle(qapp, page, controller, battle=lf.make_battle(),
                             expected_rows=lf.PLAYER_COUNT)
    if not ok:
        close_page(page)
        raise AssertionError("30 人名册未完成渲染")
    return page, controller, service


def cell_bg(block, row: int, column: int):
    model = block.model
    return model.data(model.index(row, column), Qt.ItemDataRole.BackgroundRole)


def color_hex(value) -> str:
    if value is None:
        return ""
    try:
        return QColor(value).name().lower()
    except Exception:  # noqa: BLE001
        return ""


def row_by_nickname(page, block, nickname: str) -> int:
    player = next((item for item in page.get_matches()
                   if str(getattr(item, "nickname", "")) == nickname), None)
    if player is None:
        return -1
    return int(block.model.row_for_player(player))


# ---------------------------------------------------------------- 1) 双队 7 列结构
def test_live_page_structure_is_dual_team_seven_columns(qapp):
    """实时页结构：左右两块 TeamBlock、每侧 7 列（逐字），旧 24 列同款结构已删除。"""
    page = make_page(qapp)
    try:
        panel = page.teams_panel
        assert hasattr(panel, "own_block") and hasattr(panel, "enemy_block")
        assert panel.own_block.side == "own" and panel.enemy_block.side == "enemy"
        for block in (panel.own_block, panel.enemy_block):
            assert block.model.columnCount() == 7
            titles = [block.model.headerData(index, Qt.Orientation.Horizontal)
                      for index in range(block.model.columnCount())]
            assert titles == lf.EXPECTED_COLUMN_TITLES, titles
            assert block.table.objectName() == "TeamTable"
        assert page.id_only_check.text() == "仅看 ID 命中"
        assert page.hits_only_check.text() == "只看命中"
        assert page.level_combo.count() == 3
        assert page.count_label.text() == "—" and page.summary_label.text() == "—"
        assert page.empty_title.text() == LITERAL_EMPTY_TITLE
        assert panel.stack.currentIndex() == 0
        # 旧 24 列同款接口已随改版删除（避免误导后续代码/测试）
        for legacy_attr in ("model", "table", "table_panel", "result_title"):
            assert not hasattr(page, legacy_attr), legacy_attr
        assert page.get_matches() == []
        assert page.latest_battle() is None
    finally:
        close_page(page)


# ---------------------------------------------------------------- 2) battle_started → 双队渲染
def test_battle_started_renders_dual_sides_colors_and_summary(qapp):
    """收到 30 人名册：左 15（我方 team=2）/ 右 15（敌方）、昵称列队伍色、
    命中行第 2–7 列封禁色、本人加粗、人数汇总。"""
    page, _controller, _service = load_30_page(qapp)
    try:
        panel = page.teams_panel
        own, enemy = page.get_sides()
        assert (len(own), len(enemy)) == (15, 15)
        assert {item.team for item in own} == {lf.OWN_TEAM}
        assert {item.team for item in enemy} == {lf.ENEMY_TEAM}
        assert panel.own_block.model.rowCount() == 15
        assert panel.enemy_block.model.rowCount() == 15
        assert panel.stack.currentIndex() == 1
        assert panel.count_label.text() == "显示 30 / 30 人"
        summary = panel.summary_label.text()
        for fragment in ("命中 5 人", "ID 确认 3", "昵称匹配 2",
                         "我方 15 人 / 敌方 15 人", "默认按封禁次数降序"):
            assert fragment in summary, fragment
        own_block, enemy_block = panel.own_block, panel.enemy_block
        red_row = row_by_nickname(page, own_block, "PVP_老六")
        self_row = row_by_nickname(page, own_block, lf.SELF_NAME)
        enemy_yellow_row = row_by_nickname(page, enemy_block, "ColdSteel")
        clean_row = row_by_nickname(page, own_block, "Shadow_Knife")
        enemy_clean_row = row_by_nickname(page, enemy_block, "复仇-沃尔特")
        assert color_hex(cell_bg(own_block, clean_row, 0)) == color_hex(theme.color("team_own_bg"))
        assert color_hex(cell_bg(enemy_block, enemy_clean_row, 0)) == \
            color_hex(theme.color("team_enemy_bg"))
        for column in range(1, 7):
            assert color_hex(cell_bg(own_block, red_row, column)) == \
                color_hex(theme.color("red_bg")), column
            assert color_hex(cell_bg(own_block, self_row, column)) == \
                color_hex(theme.color("yellow_bg")), column
            assert color_hex(cell_bg(enemy_block, enemy_yellow_row, column)) == \
                color_hex(theme.color("yellow_bg")), column
            assert cell_bg(own_block, clean_row, column) is None, column
        # 本人昵称加粗（全表仅 1 行）
        bold = []
        for side_block in (own_block, enemy_block):
            for row in range(side_block.model.rowCount()):
                font = side_block.model.data(side_block.model.index(row, 0),
                                             Qt.ItemDataRole.FontRole)
                if font is not None and font.bold():
                    bold.append(side_block.model.player_at(row).nickname)
        assert bold == [lf.SELF_NAME], bold
        # 状态 / 徽标 / 对局信息
        assert "本局数据已就绪" in page.status_text()
        assert page.battle_badge_text() == "本局进行中"
        assert page.get_battle()["map"] == lf.MAP_NAME
        assert page.get_battle()["battle_id"] == lf.BATTLE_ID
    finally:
        close_page(page)


def test_no_combat_columns_and_detail_live_mode(qapp):
    """不抓实时伤害：7 列契约固定（无战斗列/匹配方式列）；车型列来自名册；
    明细 live 模式只隐藏「当局战绩」，「军团档案 / 综合战绩」保留（与录像页同一份卡片）。"""
    page, _controller, _service = load_30_page(qapp)
    try:
        panel = page.teams_panel
        titles = [panel.own_block.model.headerData(index, Qt.Orientation.Horizontal)
                  for index in range(panel.own_block.model.columnCount())]
        assert titles == lf.EXPECTED_COLUMN_TITLES, titles
        joined = " ".join(titles)
        for removed in ("本局效率", "伤害", "射击", "经验", "行驶里程", "匹配方式", "账号ID"):
            assert removed not in joined, removed
        vehicle_column = COLUMN_INDEX["vehicle"]
        for row in range(panel.own_block.model.rowCount()):
            text = panel.own_block.model.data(panel.own_block.model.index(row, vehicle_column),
                                              Qt.ItemDataRole.DisplayRole)
            assert text and text != "—", (row, text)
        detail = page.detail_panel
        assert detail._live_mode is True
        assert detail.battle_card.isHidden() is True
        # 2026-12-01：实时页补上「军团档案 / 综合战绩」两块（用户截图红框要求），
        # 只隐藏没有数据的「当局战绩」；弄红法：把两张卡也 setVisible(False) ⇒ 本条红。
        assert detail.clan_card.isHidden() is False
        assert detail.player_stats_card.isHidden() is False
    finally:
        close_page(page)


def test_detail_panel_shows_records_source_and_batch(qapp):
    """明细面板：封禁记录条数 / 来源批次 / 公告链接 / 档位徽标（与录像页同款字段）。"""
    controller = FakeController()
    page = make_page(qapp, controller=controller)
    try:
        start_and_push(page, controller)
        player = next(item for item in page.get_matches() if item.nickname == "红名玩家01")
        page.teams_panel.select_player(player)
        settle(qapp, 6)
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


def test_replay_page_24_column_contract_unchanged(qapp):
    """原「实时页与录像页逐项一致」测试替换：改版后两页刻意不同款，
    录像页结果表 / result_title / ResultTablePanel 必须零回归。

    2026-12-01 迁移（``04-shell-report`` §10 第 16 条）：外壳改为左侧导航四页后
    ``page_stack.count()`` 由 2 变 4，并额外锁住四页对象与索引（``PAGE_INDEX``）。
    2026-12-01「表格列改造」批次：结果表 24 列 → 11 列（逐局战斗明细列删除、车型
    移到昵称右边），列数期望随结构变更同步为 11（断言强度不变）。
    2026-12-01 第二批：用户点名加回「造成伤害 / 协助盟友造成伤害 / 击毁敌方战车」三列、
    删「备注」列（并进「匹配方式」）⇒ 12 → 14 列，断言强度同样不变。
    """
    window, service = make_window(qapp)
    try:
        assert isinstance(window.table_panel, ResultTablePanel)
        assert window.model.columnCount() == 14
        titles = [window.model.headerData(index, Qt.Orientation.Horizontal)
                  for index in range(window.model.columnCount())]
        assert titles == [column["title"] for column in COLUMNS], titles
        assert window.result_title is not None
        assert window.result_title.text()
        assert window.table.objectName() == "ResultTable"
        # 实时页不再共享录像页的 24 列表格
        assert window.page_stack.count() == 4
        assert window.page_stack.widget(PAGE_INDEX[PAGE_REPLAY]) is window.replay_page
        assert window.page_stack.widget(PAGE_INDEX[PAGE_LIVE]) is window.live_battle_page
        assert not hasattr(window.live_battle_page, "model")
        assert window.live_battle_page.teams_panel is not None
    finally:
        close_window(window, service)


def test_filters_apply_to_both_sides(qapp):
    """筛选对左右两侧同时生效（30 人夹具）：只看命中 左 3/右 2、仅看 ID 左 2/右 1、
    标色红 左 1/右 1、标色黄 左 2/右 1；计数与恢复后行数正确。"""
    page, _controller, _service = load_30_page(qapp)
    try:
        panel = page.teams_panel

        def counts() -> tuple:
            return (panel.own_block.model.rowCount(), panel.enemy_block.model.rowCount())

        panel.hits_only_check.setChecked(True)
        settle(qapp, 6)
        assert counts() == (3, 2)
        assert panel.count_label.text() == "显示 5 / 30 人"
        assert panel.own_block.title_label.isVisible() is True
        assert panel.enemy_block.title_label.isVisible() is True
        panel.hits_only_check.setChecked(False)

        panel.id_only_check.setChecked(True)
        settle(qapp, 6)
        assert counts() == (2, 1)
        assert panel.count_label.text() == "显示 3 / 30 人"
        panel.id_only_check.setChecked(False)

        panel.level_combo.setCurrentIndex(1)  # 红标
        settle(qapp, 6)
        assert counts() == (1, 1)
        assert panel.count_label.text() == "显示 2 / 30 人"

        panel.level_combo.setCurrentIndex(2)  # 黄标
        settle(qapp, 6)
        assert counts() == (2, 1)
        assert panel.count_label.text() == "显示 3 / 30 人"

        panel.level_combo.setCurrentIndex(0)  # 全部
        settle(qapp, 6)
        assert counts() == (15, 15)
        assert panel.count_label.text() == "显示 30 / 30 人"
    finally:
        close_page(page)


# ---------------------------------------------------------------- 4) 结束保留
def test_battle_ended_keeps_rows_and_marks_ended(qapp):
    """battle_ended 后保留本局结果，徽标 / 状态 / 汇总 / 两侧队头标注「对局已结束」。"""
    controller = FakeController()
    page = make_page(qapp, controller=controller)
    try:
        start_and_push(page, controller)
        panel = page.teams_panel
        rows_before = panel.total_count()
        red_player = next(item for item in page.get_matches()
                          if item.nickname == "红名玩家01")
        panel.select_player(red_player)
        settle(qapp, 4)
        controller.push_battle_ended()
        settle(qapp, 6)
        assert panel.total_count() == rows_before == 4
        assert (panel.own_block.model.rowCount(),
                panel.enemy_block.model.rowCount()) == (2, 2)
        assert page.battle_badge_text() == "对局已结束"
        assert page.status_text() == LITERAL_STATUS_ENDED
        assert "对局已结束" in panel.summary_label.text()
        assert "对局已结束" in panel.own_block.meta_label.text()
        assert "对局已结束" in panel.enemy_block.meta_label.text()
        # 选中与明细保留
        assert panel.selected_player() is not None
        assert page.detail_panel.name_label.text() == "红名玩家01"
    finally:
        close_page(page)


# ---------------------------------------------------------------- 5) 切页互不影响
def test_switch_pages_keeps_live_and_replay_state_independent(qapp):
    """录像页结果（哨兵 + 模型行）与实时页本局结果各自保留，切页不互相清空。

    2026-12-01 迁移（``04-shell-report`` §10 第 17 条）：切页入口由顶栏 toggle 改为
    左侧导航（实时对局 / 录像回放）；哨兵与「录像区显隐」断言原样保留。
    """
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
        # 实时页一局数据（4 人小名册：左 2 / 右 2）
        window.sidebar.button(PAGE_LIVE).click()
        settle(qapp)
        assert window.start_live_listener() is True
        controller.push_battle_started()
        assert wait_until(qapp, lambda: bool(window.live_battle_page.get_matches()))
        settle(qapp, 6)
        live_panel = window.live_battle_page.teams_panel
        live_total = live_panel.total_count()
        live_own_rows = live_panel.own_block.model.rowCount()
        assert live_total == 4
        assert live_own_rows == 2
        # 切到「对局中」页时录像区隐藏（纵向空间让给实时页），切回时恢复
        assert window._replay_bar.isVisible() is False
        # 来回切页
        for _ in range(3):
            window.sidebar.button(PAGE_REPLAY).click()   # -> 录像回放页
            settle(qapp)
            assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_REPLAY]
            assert window._replay_bar.isVisible() is True
            assert window._current_replay is sentinel
            assert window.model.rowCount() == replay_rows
            window.sidebar.button(PAGE_LIVE).click()     # -> 实时对局页
            settle(qapp)
            assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_LIVE]
            assert window._replay_bar.isVisible() is False
            assert window.live_battle_page.teams_panel.total_count() == live_total
            assert window.live_battle_page.teams_panel.own_block.model.rowCount() == live_own_rows
            assert window.live_battle_page.get_battle()["battle_id"] == BATTLE_ID
        assert window._current_replay is sentinel
    finally:
        close_window(window, service)


# ---------------------------------------------------------------- 5.5) 上一局持久化（需求5）
def test_switch_pages_back_keeps_last_battle_in_memory(qapp):
    """场景A：实时页显示一局 → 返回录像 → 再切回，仍显示上一局（内存保留、不重载清空）。

    2026-12-01 迁移（``04-shell-report`` §10 第 18 条）：切页入口由顶栏 toggle 改为
    左侧导航；「内存已有本局 ⇒ 走保留而不是恢复缓存」的断言原样保留。
    """
    controller = FakeController()
    window, service = make_window(qapp, controller=controller)
    try:
        window.sidebar.button(PAGE_LIVE).click()
        settle(qapp)
        assert window.start_live_listener() is True
        controller.push_battle_started()
        assert wait_until(qapp, lambda: bool(window.live_battle_page.get_matches()))
        settle(qapp, 6)
        page = window.live_battle_page
        matches_before = [item.nickname for item in page.get_matches()]
        rows_before = page.teams_panel.total_count()
        assert rows_before == 4 and matches_before == [raw["name"] for raw in RAW_PLAYERS]
        for _ in range(3):
            window.sidebar.button(PAGE_REPLAY).click()   # -> 录像回放页
            settle(qapp)
            assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_REPLAY]
            window.sidebar.button(PAGE_LIVE).click()     # -> 实时对局页
            settle(qapp, 6)
            assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_LIVE]
            assert page.get_battle()["battle_id"] == BATTLE_ID
            assert [item.nickname for item in page.get_matches()] == matches_before
            assert page.teams_panel.total_count() == rows_before
        # 内存已有本局 ⇒ 切页回来走「保留」而不是「恢复缓存」，状态行不得出现恢复标注
        assert "已恢复上一局" not in page.status_text(), page.status_text()
        assert "本局数据已就绪" in page.status_text()
    finally:
        close_window(window, service)


def test_restart_restores_last_battle_from_disk_and_rematches(qapp, isolated_live_data_dir):
    """场景B：关闭软件重开 → 切到实时对局页仍显示上一局，并按名册重新跑封禁匹配。

    判据（弄红法）：删掉落盘 / load 恢复分支 ⇒ 重启后 get_matches() 空、battle_id 缺失 ⇒ 红。
    """
    data_dir = isolated_live_data_dir
    controller = FakeController()
    window, service = make_window(qapp, controller=controller)
    try:
        window.live_battle_button.click()
        settle(qapp)
        assert window.start_live_listener() is True
        controller.push_battle_started()
        assert wait_until(qapp, lambda: bool(window.live_battle_page.get_matches()))
        settle(qapp, 6)
        controller.push_battle_ended()
        settle(qapp, 6)
        assert window.live_battle_page.battle_badge_text() == "对局已结束"
        cache = data_dir / "live_last_battle.json"
        assert cache.is_file(), "对局结束也应落盘（重启后仍是「已结束」状态）"
        # 运行产物在 data_dir 内（data/ 已被 .gitignore 覆盖）
        assert cache.parent == data_dir
        record = json.loads(cache.read_text(encoding="utf-8"))
        assert record["schema"] == 1
        assert record["battle_id"] == BATTLE_ID
        assert record["ended"] is True
        assert [item["name"] for item in record["players"]] == [raw["name"] for raw in RAW_PLAYERS]
    finally:
        close_window(window, service)

    # 模拟重启：全新 MainWindow + 全新 fake controller（latest_battle 为空）+ 同 cfg data_dir；
    # 不启动监听、不推新局，只能靠磁盘缓存恢复。
    restarted, restarted_service = make_window(qapp, controller=FakeController())
    try:
        assert restarted.live_battle_page.latest_battle() is None
        restarted.live_battle_button.click()
        settle(qapp, 6)
        page = restarted.live_battle_page
        assert wait_until(qapp, lambda: bool(page.get_matches()), timeout_s=20), \
            "重启后应按缓存名册重新跑封禁匹配"
        settle(qapp, 6)
        assert page.get_battle()["battle_id"] == BATTLE_ID
        assert page.get_battle()["map"] == RAW_BATTLE["map"]
        assert [item.nickname for item in page.get_matches()] == [raw["name"] for raw in RAW_PLAYERS]
        assert "已恢复上一局" in page.status_text(), page.status_text()
        assert "对局已结束" in page.status_text(), page.status_text()
        assert page.battle_badge_text() == "对局已结束"
        assert page.teams_panel.total_count() == 4
        own, enemy = page.get_sides()
        assert (len(own), len(enemy)) == (2, 2)
        summary = page.teams_panel.summary_label.text()
        assert "命中 2 人" in summary, summary
        assert "对局已结束" in summary, summary
    finally:
        close_window(restarted, restarted_service)


def test_corrupt_cache_file_does_not_crash_page(qapp, isolated_live_data_dir):
    """缓存损坏：切到实时对局页不崩、按空态处理（不显示脏数据、不抛异常）。"""
    (isolated_live_data_dir / "live_last_battle.json").write_text(
        "{broken json", encoding="utf-8")
    window, service = make_window(qapp, controller=FakeController())
    try:
        window.live_battle_button.click()
        settle(qapp, 6)
        page = window.live_battle_page
        assert page.get_battle() == {}
        assert page.get_matches() == []
        assert page.teams_panel.total_count() == 0
        assert page.status_text() == LITERAL_STATUS_LINE, page.status_text()
        assert page.empty_title.text() == LITERAL_EMPTY_TITLE
        assert page.battle_badge_text() == "未连接"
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
        assert window.live_battle_page.status_text() == LITERAL_STATUS_LINE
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
        assert page.empty_title.text() == LITERAL_EMPTY_TITLE_LISTEN_FAILED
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
        assert page.status_text() == LITERAL_STATUS_NO_CONTROLLER
        assert page.empty_title.text() == LITERAL_EMPTY_TITLE_NO_CONTROLLER
        assert page.is_listening() is False
    finally:
        close_page(page)


def test_missing_match_service_shows_roster_only(qapp):
    """匹配服务未就绪：左右双队仍显示本局名册（未命中），状态给中文降级说明。"""
    controller = FakeController()
    page = LiveBattlePage(service=SimpleNamespace(cfg=None), controller=controller)
    page.resize(1200, 800)
    page.show()
    settle(qapp)
    try:
        assert page.start_listener() is True
        controller.push_battle_started()
        settle(qapp, 6)
        panel = page.teams_panel
        assert panel.total_count() == 4
        assert (panel.own_block.model.rowCount(),
                panel.enemy_block.model.rowCount()) == (2, 2)
        assert page.status_text() == LITERAL_STATUS_NO_MATCHER
        assert "命中 0 人" in panel.summary_label.text()
        # 降级仍显示本局名单（表格页），不弹空态
        assert panel.stack.currentIndex() == 1
    finally:
        close_page(page)


# ---------------------------------------------------------------- 7) 主题
def test_dark_theme_uses_dark_team_and_ban_colors(qapp):
    """深色主题：昵称列队伍底色 + 封禁列黄/红取 DARK_PALETTE 值，切回浅色恢复浅色值。"""
    theme.apply_theme(qapp, theme.THEME_MODE_DARK)
    assert theme.is_dark()
    page, _controller, _service = load_30_page(qapp)
    try:
        panel = page.teams_panel
        own, enemy = panel.own_block, panel.enemy_block
        clean_own = row_by_nickname(page, own, "Shadow_Knife")
        clean_enemy = row_by_nickname(page, enemy, "复仇-沃尔特")
        red_row = row_by_nickname(page, own, "PVP_老六")
        self_row = row_by_nickname(page, own, lf.SELF_NAME)
        ban_column = COLUMN_INDEX["ban_count"]
        assert color_hex(cell_bg(own, clean_own, 0)) == \
            color_hex(theme.DARK_PALETTE.team_own_bg)
        assert color_hex(cell_bg(enemy, clean_enemy, 0)) == \
            color_hex(theme.DARK_PALETTE.team_enemy_bg)
        assert color_hex(cell_bg(own, red_row, ban_column)) == \
            color_hex(theme.DARK_PALETTE.red_bg)
        assert color_hex(cell_bg(own, self_row, ban_column)) == \
            color_hex(theme.DARK_PALETTE.yellow_bg)
        # 切浅色：实时页 refresh 后取浅色值
        theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)
        page.refresh_theme()
        settle(qapp, 6)
        assert color_hex(cell_bg(own, clean_own, 0)) == color_hex(theme.color("team_own_bg"))
        assert color_hex(cell_bg(own, red_row, ban_column)) == color_hex(theme.color("red_bg"))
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
        settle(qapp, 6)
        panel = page.teams_panel
        own, enemy = page.get_sides()
        assert (len(own), len(enemy)) == (2, 2)
        assert panel.total_count() == 4
        assert panel.count_label.text() == "显示 4 / 4 人"
        assert "命中 2 人" in panel.summary_label.text()
        assert page.get_battle()["battle_id"] == BATTLE_ID
        # 结束事件：保留结果并标注已结束
        client.sendall(protocol.encode_message({
            "v": 1, "type": "battle_end", "battle_id": BATTLE_ID,
            "reason": "arena_gone", "ts": time.time()}))
        assert wait_until(qapp, lambda: page.battle_badge_text() == "对局已结束", timeout_s=20)
        assert panel.total_count() == 4
        assert page.status_text() == LITERAL_STATUS_ENDED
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
def test_page_scope_note_moved_to_footer_and_consent(qapp):
    """口径文案：只读本机名册 / 展示官方公开历史记录 / 不做 overlay，不承诺实时伤害。

    2026-12-01 迁移（``04-shell-report`` §10 第 19 条）：
    - 旧断言：页内常驻口径小字 ``page.scope_label.text()`` 逐条含「只读 / 历史封禁 /
      overlay / 伤害」；
    - 新断言：页内那条常驻灰字已删除（``scope_label`` 不存在），同一批口径**没有一个字消失**，
      只是换了三个可见落点，逐条锁死：
      ① 明细面板说明 ``DETAIL_SCOPE_NOTE``（不抓战斗数据 / 只展示官方公开历史封禁记录）；
      ② 安装知情同意弹窗「它不做什么」（只读 / 不写内存 / 不注入 / 无 overlay / 不发外网）；
      ③ 窗口页脚免责声明 ``theme.DISCLAIMER_TEXT``（官方公开历史封禁 / 不代表当前违规 /
         非官方整理 / 不得用于挂人或处罚依据）。
      强度不降：删任何一句口径，或把常驻灰字加回来，任一条都会红。
    """
    page = make_page(qapp)
    try:
        assert not hasattr(page, "scope_label"), "页内常驻口径小字应已删除"
        # ① 明细面板的新中立说明（实时对局不抓战斗数据 / 只展示官方公开历史封禁记录）
        assert "不抓" in DETAIL_SCOPE_NOTE, DETAIL_SCOPE_NOTE
        assert "历史封禁" in DETAIL_SCOPE_NOTE, DETAIL_SCOPE_NOTE
        assert "只展示" in DETAIL_SCOPE_NOTE, DETAIL_SCOPE_NOTE
        # ② 安装同意弹窗：合规边界（不承诺零风险的旧口径已换）+ 不做 overlay
        body = PluginConsentDialog(page).body_text()
        for claim in ("只读", "不写内存", "不注入", "overlay", "不发外网",
                      "不违反官方准则", "不提供任何战斗优势"):
            assert claim in body, (claim, body)
        # ③ 窗口页脚免责声明：历史封禁记录 / 不代表该玩家当前仍在违规 / 非官方口径
        for claim in ("历史封禁记录", "不代表该玩家当前仍在违规", "非官方", "不得用于挂人"):
            assert claim in theme.DISCLAIMER_TEXT, (claim, theme.DISCLAIMER_TEXT)
        # 空态提示文案（未变）
        assert "待插件" in page.empty_hint.text()  # 初始空态提示（字面量片段，替代恒真 or True 死断言）
        assert "同款" in page.empty_hint.text() or "封禁记录" in page.empty_hint.text()
    finally:
        close_page(page)
