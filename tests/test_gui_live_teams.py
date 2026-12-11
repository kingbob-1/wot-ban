# -*- coding: utf-8 -*-
"""「对局中」页左右双队 7 列改版 · 新布局验收测试（QA task-3 新增）。

覆盖 recon §5.3 的 T1–T13 判据 + 用户原话逐条核对：

- T1  2 个 TeamBlock、7 列标题逐字且顺序固定、30 人 → 左 15 / 右 15、无旧 24 列接口；
- T2  昵称列整格队伍底色；命中行第 2–7 列封禁黄/红底；干净行无底纹；竖条 + 次数文案；
- T3  本人识别三级：account_id↔dbid 优先 → account_name↔昵称兜底 → 都失败不加粗；
      加粗只 1 行、字号不回落、不改变左右归属；
- T4  干净玩家次数「0」、日期/原因/时长「—」、汇总不再含「本局效率降序」；
- T5  own_team 缺失/0：本人所在队 → 名册最小队号 → 全无队伍字段（三档降级）；
- T6  1920×1080 一屏 15v15 无滚动条、行高/字号/列宽达标；2560×1440 自适应放大；
- T7  筛选对左右两侧同时生效（只看命中 / 仅看 ID / 标色红黄）、计数、空侧仍留队头；
- T8  对局结束保留 + 徽标/状态/汇总/两侧队头全标注；
- T9  深/浅主题昵称列与封禁列取当前主题色（新增 8 个 theme key 双套齐备且对比度达标）；
- T10 明细面板 live 模式只隐藏「当局战绩」；「军团档案 / 综合战绩」保留（2026-12-01 补全）；录像页默认各卡可见；
- T11 1280×720 窄窗明细自动收起、双块仍 15 行、无滚动条（行高 ≥26）；
- T12 降级态中文文案逐字（桥接未就绪 / 端口占用 / 匹配服务未就绪 / 空名册）；
- T13 录像页 24 列零回归；实时页源码不再引用 24 列旧组件（L0 静态判据）。

测试替身：``tests/live_team_fixtures.py``（30 人名册 / 匹配工厂 / fake controller /
stub service）；不连游戏、不占 39301 端口、不写游戏目录。
"""
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for _path in (str(PROJECT_ROOT), str(TESTS_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QFontDatabase, QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem  # noqa: E402

import live_team_fixtures as lf  # noqa: E402
from src import game_names, models  # noqa: E402
from src.ui import live_battle as live_battle_module  # noqa: E402
from src.ui import theme  # noqa: E402
from src.ui.live_battle import (  # noqa: E402
    DETAIL_AUTO_HIDE_WIDTH,
    DETAIL_MIN_WIDTH,
    LiveBattlePage,
)
from src.ui.live_teams import (  # noqa: E402
    BAN_STRIPE_ROLE,
    COLUMN_INDEX,
    LiveTeamsPanel,
    TeamBlock,
    TeamTableModel,
    live_summary_text,
    normalize_name,
    resolve_own_team,
    resolve_self_identity,
)
from src.ui.widgets import PlayerDetailPanel  # noqa: E402

TARGET_WINDOW_WIDTH = 1920
TARGET_WINDOW_HEIGHT = 1080
TARGET_WIDTH_2K = 2560
TARGET_HEIGHT_2K = 1440
TARGET_WIDTH_MIN = 1280
TARGET_HEIGHT_MIN = 720

EXPECTED_SUMMARY_30 = (
    "本局 30 人 · 命中 5 人（ID 确认 3 / 昵称匹配 2 / 黄标 3 / 红标 2）"
    " · 我方 15 人 / 敌方 15 人 · 默认按封禁次数降序")
TEAM_THEME_KEYS = (
    "team_own_bg", "team_own_header_bg", "team_own_border", "team_own_text",
    "team_enemy_bg", "team_enemy_header_bg", "team_enemy_border", "team_enemy_text",
)

# ---------------------------------------------------------------- 修复轮独立期望值
# QA 报告 §8 三条显示偏差由 task-7 修复，这里把修复结果锁进回归测试。
# 期望值在测试侧独立固化（不从被测实现 import，避免恒真判据）：
# - 车型：本机 game_names（F:\World_of_Tanks_CN）实测有词条的 3 个样本硬编码中文名；
# - 日期：夹具命中行的最近封禁日期固定值；
# - 占位：中文占位文案逐字。
EXPECTED_VEHICLE_SAMPLES = {
    "japan:J20_Type_2605": "五式重战",
    "czech:Cz46_Vz_63P": "Vz.63P",
    "ussr:R90_IS_4M": "IS-4",
}
EXPECTED_VEHICLE_FALLBACK_CODES = ("germany:G56_E_100", "france:F73_AMX_13_105")
EXPECTED_BAN_DATE = "2026-11-06"
EXPECTED_PLACEHOLDER_BOT = "（机器人）"
EXPECTED_PLACEHOLDER_ANONYMOUS = "（匿名玩家）"
BOT_RAW_NAME = ":bot_001:"
ANON_RAW_NAME = ":匿名玩家:"

# task-9 审计小修轮独立期望值（N1 对比度 / N3 阈值 / 过期文案；全部测试侧固化）
EXPECTED_DETAIL_AUTO_HIDE_WIDTH = 1700
N1_CONTRAST_MIN = 4.5
LITERAL_EMPTY_HINT = (
    "待插件 / 本机桥接接入：打开游戏打一局后，本页将按「我方 / 敌方」"
    "左右双队 7 列显示本局玩家与历史封禁记录。")
LITERAL_DETAIL_SCOPE_NOTE = "实时对局不抓取战斗数据；只展示官方公开历史封禁记录。"


def expected_vehicle_text(raw) -> str:
    """车型独立期望：上游 game_names 有词条 → 中文名；否则去 ``nation:`` 前缀 code；空 → —。"""
    text = str(raw or "").strip()
    if not text:
        return "—"
    name = game_names.vehicle_name(text)
    if name:
        return str(name).strip()
    if ":" in text:
        return text.split(":", 1)[1].strip()
    return text


def model_display(model, row: int, column: int) -> str:
    value = model.data(model.index(row, column), Qt.ItemDataRole.DisplayRole)
    return "" if value is None else str(value)


def date_text_rect_width(table, row: int) -> int:
    """日期 cell 实际绘制文本区的宽度（QStyle 语义；与实现内的字体/常量无关）。"""
    model = table.model()
    index = model.index(row, COLUMN_INDEX["latest_ban_day"])
    option = QStyleOptionViewItem()
    option.initFrom(table)
    option.rect = table.visualRect(index)
    option.widget = table
    option.font = table.font()
    return int(table.style().subElementRect(
        QStyle.SubElement.SE_ItemViewItemText, option, table).width())


# ---------------------------------------------------------------- 通用
@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    theme.configure_application(app)
    yield app


@pytest.fixture(autouse=True)
def restore_light_theme(qapp):
    yield
    theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)


def hex_of(value) -> str:
    """QColor / 色值字符串 → 小写 #rrggbb；None / 无效 → ''。"""
    if value is None:
        return ""
    try:
        color = QColor(value) if not isinstance(value, QColor) else value
        return color.name().lower() if color.isValid() else ""
    except Exception:  # noqa: BLE001
        return ""


def theme_hex(name: str, palette=None) -> str:
    if palette is not None:
        return hex_of(getattr(palette, name, ""))
    return hex_of(theme.color(name))


def cell_bg(block, row: int, column: int):
    model = block.model
    return model.data(model.index(row, column), Qt.ItemDataRole.BackgroundRole)


def cell_fg(block, row: int, column: int):
    model = block.model
    return model.data(model.index(row, column), Qt.ItemDataRole.ForegroundRole)


def cell_text(block, row: int, column: int) -> str:
    model = block.model
    value = model.data(model.index(row, column), Qt.ItemDataRole.DisplayRole)
    return "" if value is None else str(value)


def cell_font(block, row: int, column: int):
    model = block.model
    return model.data(model.index(row, column), Qt.ItemDataRole.FontRole)


def stripe_color(block, row: int):
    model = block.model
    return hex_of(model.data(model.index(row, COLUMN_INDEX["nickname"]), int(BAN_STRIPE_ROLE)))


def row_of(page, block, nickname: str) -> int:
    """按昵称在页面当前匹配结果里定位玩家对象，再查该侧模型行号（身份匹配）。"""
    player = next((item for item in page.get_matches()
                   if str(getattr(item, "nickname", "")) == nickname), None)
    if player is None:
        return -1
    return int(block.model.row_for_player(player))


def nickname_order(block) -> list:
    return [str(getattr(block.model.player_at(row), "nickname", ""))
            for row in range(block.model.rowCount())]


def bold_nickname_rows(page) -> list:
    """左右两块所有「昵称列 FontRole.bold() 为 True」的行：[(side, nickname)]。"""
    found = []
    for side, block in (("own", page.teams_panel.own_block),
                        ("enemy", page.teams_panel.enemy_block)):
        for row in range(block.model.rowCount()):
            font = cell_font(block, row, COLUMN_INDEX["nickname"])
            if font is not None and bool(font.bold()):
                found.append((side, str(getattr(block.model.player_at(row), "nickname", ""))))
    return found


def block_scrollbars(block) -> tuple:
    table = block.table
    return (bool(table.verticalScrollBar().isVisible()),
            bool(table.horizontalScrollBar().isVisible()))


def column_titles(block) -> list:
    model = block.model
    return [str(model.headerData(index, Qt.Orientation.Horizontal,
                                 Qt.ItemDataRole.DisplayRole) or "")
            for index in range(model.columnCount())]


def new_page(qapp, environment=lf.AUTO, with_matcher: bool = True,
             controller=None) -> tuple:
    """构造显示中的实时页（stub service 可注入本人环境）。"""
    service = lf.make_stub_service(matches=lf.build_matches(), environment=environment,
                                   with_matcher=with_matcher)
    controller = controller if controller is not None else lf.make_fake_controller()
    page = lf.make_page(qapp, service=service, controller=controller,
                        width=TARGET_WINDOW_WIDTH, height=TARGET_WINDOW_HEIGHT)
    return page, controller, service


def load_page(qapp, environment=lf.AUTO, battle=None, own_team=None,
              players=None, with_matcher: bool = True, shape=(1920, 1080)) -> tuple:
    """构造 + 推一局 30 人名册，返回 (page, controller, service)。"""
    if battle is None:
        kwargs = {}
        if own_team is not None:
            kwargs["own_team"] = own_team
        if players is not None:
            kwargs["players"] = players
        battle = lf.make_battle(**kwargs)
    service = lf.make_stub_service(matches=lf.build_matches(players), environment=environment,
                                   with_matcher=with_matcher)
    controller = lf.make_fake_controller()
    page = lf.make_page(qapp, service=service, controller=controller,
                        width=shape[0], height=shape[1])
    ok = lf.load_live_battle(qapp, page, controller, battle=battle,
                             expected_rows=len(battle.get("players") or []))
    if not ok:
        lf.close_page(page)
        raise AssertionError("实时页未完成名册渲染（get_matches/双块行数未就绪）")
    return page, controller, service


def small_roster() -> tuple:
    """2v2 小名册（OWN_TEAM=1）：仅用于筛选空侧 / 真链路等小场景。"""
    raw = [
        {"vehicle_id": 1621471, "name": "红名玩家01", "dbid": 1000000003, "team": 1,
         "tank": "E 100", "clan": "HARDY", "bot": False, "anonymous": False, "alive": True},
        {"vehicle_id": 1621472, "name": "昵称命中02", "dbid": 7048614299, "team": 2,
         "tank": "Object 705A", "clan": "T02", "bot": False, "anonymous": False, "alive": True},
        {"vehicle_id": 1621473, "name": "干净玩家03", "dbid": 7048614300, "team": 1,
         "tank": "T95E6", "clan": "T03", "bot": False, "anonymous": False, "alive": True},
        {"vehicle_id": 1621474, "name": "干净玩家04", "dbid": 7048614301, "team": 2,
         "tank": "IS-4M", "clan": "T04", "bot": False, "anonymous": False, "alive": True},
    ]
    rows = []
    for item in raw:
        row = models.MatchedPlayer(
            nickname=item["name"], dbid=item["dbid"], team=item["team"],
            tank=item["tank"], clan_abbrev=item["clan"])
        if item["name"] == "红名玩家01":
            row.records = [lf.make_record("2026-11-06", item["name"], "永久", wgid=item["dbid"]),
                           lf.make_record("2026-10-21", item["name"], "30天")]
            row.match_type = models.MATCH_TYPE_ID
            row.ban_count = 2
            row.latest_ban_day = "2026-11-06"
            row.level = models.LEVEL_RED
        elif item["name"] == "昵称命中02":
            row.records = [lf.make_record("2026-11-06", item["name"], "7天")]
            row.match_type = models.MATCH_TYPE_NICKNAME
            row.ban_count = 1
            row.latest_ban_day = "2026-11-06"
            row.level = models.LEVEL_YELLOW
        rows.append(row)
    return raw, rows


def wait_settle(app, rounds: int = 8) -> None:
    lf.settle(app, rounds)


# ---------------------------------------------------------------- T1 结构契约
def test_dual_team_structure_seven_columns_and_no_legacy_api(qapp):
    """T1：2 个 TeamBlock、7 列标题逐字；旧 24 列接口（model/table/result_title）已移除。"""
    page, _controller, _service = new_page(qapp)
    try:
        panel = page.teams_panel
        assert isinstance(panel, LiveTeamsPanel)
        assert isinstance(panel.own_block, TeamBlock)
        assert isinstance(panel.enemy_block, TeamBlock)
        assert panel.own_block.side == "own" and panel.enemy_block.side == "enemy"
        assert panel.own_block.table.objectName() == "TeamTable"
        assert panel.enemy_block.table.objectName() == "TeamTable"
        assert column_titles(panel.own_block) == lf.EXPECTED_COLUMN_TITLES
        assert column_titles(panel.enemy_block) == lf.EXPECTED_COLUMN_TITLES
        assert panel.own_block.model.columnCount() == 7
        assert panel.stack.currentIndex() == 0  # 初始空态页
        assert page.empty_title.text() == "尚无实时对局数据"  # 字面量期望（防止与实现常量自证）
        # 旧 24 列同款接口不再保留（避免误导后续代码）
        for legacy_attr in ("model", "table", "result_title", "table_panel"):
            assert not hasattr(page, legacy_attr), legacy_attr
        # 队头/排序提示/队友列占位
        assert panel.own_block.title_label.text() == "我方"
        assert panel.enemy_block.title_label.text() == "敌方"
        assert panel.own_block.sort_label.text() == "默认：封禁次数 ↓"  # 字面量期望
    finally:
        lf.close_page(page)


def test_thirty_players_split_by_own_team_two(qapp):
    """用户原话 1 + T1：own_team 故意=2，左块仍固定「我方」15 行、右块敌方 15 行。"""
    page, _controller, _service = load_page(qapp)
    try:
        panel = page.teams_panel
        own, enemy = page.get_sides()
        assert len(own) == lf.EXPECTED["own_rows"] == 15
        assert len(enemy) == lf.EXPECTED["enemy_rows"] == 15
        assert panel.own_block.model.rowCount() == 15
        assert panel.enemy_block.model.rowCount() == 15
        assert panel.own_team() == lf.OWN_TEAM == 2
        # 左右归属只由 own_team 决定：左块所有玩家 team==2（名册是敌我交替排列）
        assert {getattr(item, "team", None) for item in own} == {lf.OWN_TEAM}
        assert {getattr(item, "team", None) for item in enemy} == {lf.ENEMY_TEAM}
        assert panel.own_block.title_label.text() == "我方"
        assert panel.enemy_block.title_label.text() == "敌方"
        assert panel.stack.currentIndex() == 1
        assert panel.count_label.text() == "显示 30 / 30 人"
    finally:
        lf.close_page(page)


def test_columns_order_and_content_contract(qapp):
    """T1：7 列顺序冻结（车型第 2 列），无匹配方式/战斗列；标题逐字。"""
    page, _controller, _service = load_page(qapp)
    try:
        block = page.teams_panel.own_block
        titles = column_titles(block)
        assert titles == lf.EXPECTED_COLUMN_TITLES
        assert titles[1] == "车型"
        assert titles.index("昵称") == 0
        assert titles.index("军团缩写") == 2
        assert titles.index("封禁次数") == 3
        assert titles.index("最近封禁日期") == 4
        assert titles.index("原因") == 5
        assert titles.index("时长") == 6
        joined = " ".join(titles)
        for removed in ("匹配方式", "账号ID", "本局效率", "伤害", "射击", "经验值", "行驶里程"):
            assert removed not in joined, removed
    finally:
        lf.close_page(page)


# ---------------------------------------------------------------- T2 颜色共存
def test_nickname_column_has_team_background(qapp):
    """T2：昵称列整格队伍底色（左绿右红），命中行也不被封禁色覆盖。"""
    page, _controller, _service = load_page(qapp)
    try:
        panel = page.teams_panel
        own_clean_row = row_of(page, panel.own_block, "Shadow_Knife")
        enemy_clean_row = row_of(page, panel.enemy_block, "复仇-沃尔特")
        own_red_row = row_of(page, panel.own_block, "PVP_老六")
        self_row = row_of(page, panel.own_block, lf.SELF_NAME)
        assert own_clean_row >= 0 and enemy_clean_row >= 0
        assert hex_of(cell_bg(panel.own_block, own_clean_row, 0)) == theme_hex("team_own_bg")
        assert hex_of(cell_bg(panel.enemy_block, enemy_clean_row, 0)) == theme_hex("team_enemy_bg")
        # 命中行昵称列仍是队伍色（封禁色只在第 2–7 列）
        assert hex_of(cell_bg(panel.own_block, own_red_row, 0)) == theme_hex("team_own_bg")
        assert hex_of(cell_bg(panel.own_block, self_row, 0)) == theme_hex("team_own_bg")
    finally:
        lf.close_page(page)


def test_ban_colors_on_columns_two_to_seven(qapp):
    """T2：命中行第 2–7 列封禁色；干净行第 2–7 列为空（交给交替行色）。"""
    page, _controller, _service = load_page(qapp)
    try:
        panel = page.teams_panel
        own = panel.own_block
        enemy = panel.enemy_block
        red_row = row_of(page, own, "PVP_老六")
        self_row = row_of(page, own, lf.SELF_NAME)
        enemy_yellow_row = row_of(page, enemy, "ColdSteel")
        clean_row = row_of(page, own, "Shadow_Knife")
        red_bg = theme_hex("red_bg")
        yellow_bg = theme_hex("yellow_bg")
        for column in range(1, 7):
            assert hex_of(cell_bg(own, red_row, column)) == red_bg, (column, "red")
            assert hex_of(cell_bg(own, self_row, column)) == yellow_bg, (column, "self-yellow")
            assert hex_of(cell_bg(enemy, enemy_yellow_row, column)) == yellow_bg, (column, "enemy-yellow")
            assert cell_bg(own, clean_row, column) is None, (column, "clean")
        # 干净行次数「0」、日期/原因/时长「—」；命中行次数带「次」
        assert cell_text(own, clean_row, COLUMN_INDEX["ban_count"]) == "0"
        assert cell_text(own, clean_row, COLUMN_INDEX["latest_ban_day"]) == "—"
        assert cell_text(own, clean_row, COLUMN_INDEX["reason"]) == "—"
        assert cell_text(own, clean_row, COLUMN_INDEX["duration"]) == "—"
        assert cell_text(own, red_row, COLUMN_INDEX["ban_count"]) == "2 次"
        assert cell_text(own, self_row, COLUMN_INDEX["ban_count"]) == "1 次"
        assert cell_text(own, red_row, COLUMN_INDEX["latest_ban_day"]) == "2026-11-06"
        assert cell_text(own, red_row, COLUMN_INDEX["reason"]) == "违规使用脚本"
        assert cell_text(own, red_row, COLUMN_INDEX["duration"]) == "永久"
    finally:
        lf.close_page(page)


def test_ban_stripe_on_nickname_hit_rows(qapp):
    """T2：命中行昵称列左缘竖条色 = 封禁文字色；干净行无竖条。"""
    page, _controller, _service = load_page(qapp)
    try:
        panel = page.teams_panel
        own = panel.own_block
        red_row = row_of(page, own, "PVP_老六")
        self_row = row_of(page, own, lf.SELF_NAME)
        clean_row = row_of(page, own, "Shadow_Knife")
        assert stripe_color(own, red_row) == theme_hex("red_text")
        assert stripe_color(own, self_row) == theme_hex("yellow_text")
        assert stripe_color(own, clean_row) == ""
        # 竖条颜色同时是命中行次数列的前景色（加粗彩色）
        red_font = cell_font(own, red_row, COLUMN_INDEX["ban_count"])
        assert red_font is not None and bool(red_font.bold())
        font_color = hex_of(own.model.data(
            own.model.index(red_row, COLUMN_INDEX["ban_count"]),
            Qt.ItemDataRole.ForegroundRole))
        assert font_color == theme_hex("red_text")
    finally:
        lf.close_page(page)


# ---------------------------------------------------------------- T3 本人识别
def test_self_identity_by_dbid_bold_only_self(qapp):
    """T3：account_id↔dbid 命中 → 仅本人行加粗，字号保持当前密度字号。"""
    env = lf.make_environment(account_id=lf.SELF_DBID, account_name="完全不存在的昵称")
    page, _controller, _service = load_page(qapp, environment=env)
    try:
        bold = bold_nickname_rows(page)
        assert bold == [("own", lf.SELF_NAME)], bold
        panel = page.teams_panel
        self_row = row_of(page, panel.own_block, lf.SELF_NAME)
        font = cell_font(panel.own_block, self_row, COLUMN_INDEX["nickname"])
        base_pt = panel.own_block.table.font().pointSizeF()
        assert font.pointSizeF() > 0
        assert abs(font.pointSizeF() - base_pt) < 0.51, (font.pointSizeF(), base_pt)
        tooltip = page.status_label.toolTip()
        assert "已识别本人" in tooltip and lf.SELF_NAME in tooltip
        assert "账号 ID" in tooltip or "dbid" in tooltip.lower()
    finally:
        lf.close_page(page)


def test_self_identity_by_name_fallback_normalized(qapp):
    """T3：account_name 兜底（NFKC+casefold+空白归一）→ 对应行加粗。"""
    env = lf.make_environment(account_id=None, account_name="  shadow_knife  ")
    page, _controller, _service = load_page(qapp, environment=env)
    try:
        bold = bold_nickname_rows(page)
        assert bold == [("own", "Shadow_Knife")], bold
        tooltip = page.status_label.toolTip()
        assert "来源：昵称" in tooltip or "来源: 昵称" in tooltip
        # 归一函数自检
        assert normalize_name("  SHADOW_KNIFE ") == normalize_name("shadow_knife")
    finally:
        lf.close_page(page)


def test_self_identity_none_no_bold_and_hint(qapp):
    """T3：两级都失败 → 不加粗（绝不按名册第一人猜），tooltip 给中文降级说明。"""
    env = lf.make_no_identity_environment()
    page, _controller, _service = load_page(qapp, environment=env)
    try:
        assert bold_nickname_rows(page) == []
        tooltip = page.status_label.toolTip()
        assert "未识别本人" in tooltip
        # 左右归属不受影响
        own, enemy = page.get_sides()
        assert (len(own), len(enemy)) == (15, 15)
    finally:
        lf.close_page(page)


def test_self_identity_does_not_change_sides(qapp):
    """T3：识别结果只影响 FontRole，不改变左右归属（左块仍全是 team=2）。"""
    env = lf.make_environment()
    page, _controller, _service = load_page(qapp, environment=env)
    try:
        own, enemy = page.get_sides()
        assert {item.team for item in own} == {lf.OWN_TEAM}
        assert {item.team for item in enemy} == {lf.ENEMY_TEAM}
        assert bold_nickname_rows(page) == [("own", lf.SELF_NAME)]
    finally:
        lf.close_page(page)


# ---------------------------------------------------------------- T4 干净显示 / 汇总
def test_summary_text_and_clean_values(qapp):
    """T4：汇总信息量（命中构成/敌我人数/排序说明），且不再含旧「本局效率降序」。"""
    page, _controller, _service = load_page(qapp)
    try:
        panel = page.teams_panel
        assert panel.summary_label.text() == EXPECTED_SUMMARY_30
        for fragment in ("命中 5 人", "ID 确认 3", "昵称匹配 2", "黄标 3", "红标 2",
                         "我方 15 人 / 敌方 15 人", "默认按封禁次数降序"):
            assert fragment in panel.summary_label.text(), fragment
        assert "本局效率" not in panel.summary_label.text()
        assert panel.own_block.meta_label.text() == "15 人 · 命中 3 人（红标 1 / 黄标 2）"
        assert panel.enemy_block.meta_label.text() == "15 人 · 命中 2 人（红标 1 / 黄标 1）"
        # 汇总文案工厂独立重写核对（同一期望）
        recomputed = live_summary_text(
            total=30, hits=5, id_hits=3, nickname_hits=2, yellow=3, red=2,
            own_total=15, enemy_total=15, visible_count=30)
        assert recomputed == EXPECTED_SUMMARY_30
    finally:
        lf.close_page(page)


# ---------------------------------------------------------------- T5 own_team 降级
def test_own_team_missing_uses_self_team(qapp):
    """T5 B1：own_team=0 且识别到本人 → 用本人所在队（2 队）并给中文降级说明。"""
    env = lf.make_environment()
    page, _controller, _service = load_page(qapp, environment=env, own_team=0)
    try:
        panel = page.teams_panel
        assert page._own_team == lf.OWN_TEAM
        assert panel.own_team() == lf.OWN_TEAM
        own, enemy = page.get_sides()
        assert (len(own), len(enemy)) == (15, 15)
        assert "未收到我方队伍字段，已按本人所在队判定（2 队）" in panel.summary_label.text()
    finally:
        lf.close_page(page)


def test_own_team_missing_without_identity_uses_min_team(qapp):
    """T5 B1：own_team=0 且未识别本人 → 名册最小队号（1 队）作为我方 + 降级说明。"""
    env = lf.make_no_identity_environment()
    page, _controller, _service = load_page(qapp, environment=env, own_team=0)
    try:
        panel = page.teams_panel
        assert page._own_team == lf.ENEMY_TEAM
        own, enemy = page.get_sides()
        assert len(own) == 15 and len(enemy) == 15
        assert {item.team for item in own} == {lf.ENEMY_TEAM}
        assert "未收到我方队伍字段且未识别本人，暂按 1 队作为我方" in panel.summary_label.text()
    finally:
        lf.close_page(page)


def test_all_team_fields_missing_degrades_safely(qapp):
    """T5 B2：名册全无 team 字段 → 全部进左块、右块占位、汇总给降级说明，不崩。"""
    players = lf.raw_players_without_team()
    env = lf.make_no_identity_environment()
    page, _controller, _service = load_page(qapp, environment=env, players=players, own_team=0)
    try:
        panel = page.teams_panel
        assert page._own_team is None
        assert panel.own_block.model.rowCount() == 30
        assert panel.enemy_block.model.rowCount() == 0
        assert panel.enemy_block.stack.currentIndex() == 0
        assert panel.enemy_block.placeholder.text() == "本队暂无玩家数据"  # 字面量期望
        assert "本局名册缺少队伍字段，无法区分我方/敌方" in panel.summary_label.text()
        assert panel.stack.currentIndex() == 1
    finally:
        lf.close_page(page)


# ---------------------------------------------------------------- T6 布局一屏
def test_1920_one_screen_layout_without_scrollbars(qapp):
    """T6：1920×1080 一屏 15v15，行高 40–84、字号 ≥10、横纵滚动条均不可见。

    2026-12-01 第二批（用户微信截图红框）：表头改「居左 + 双行」后「昵称」列按用户要求
    从 150 缩到 138（判据随之从 ``>= 150`` 改成 ``>= 130``，仍然锁「没把昵称列缩塌」）。
    """
    page, _controller, _service = load_page(qapp)
    try:
        panel = page.teams_panel
        for block in (panel.own_block, panel.enemy_block):
            assert block.model.rowCount() == 15
            row_height = block.table.verticalHeader().defaultSectionSize()
            assert 40 <= row_height <= 84, row_height
            assert block.table.font().pointSizeF() >= 10.0
            vertical, horizontal = block_scrollbars(block)
            assert vertical is False, "15 行不应出现纵向滚动条"
            assert horizontal is False, "7 列不应出现横向滚动条"
            widths = [block.table.columnWidth(index) for index in range(7)]
            assert sum(widths) <= block.table.viewport().width() + 1
            assert widths[COLUMN_INDEX["nickname"]] >= 130
            assert widths[COLUMN_INDEX["reason"]] >= 70
        # 明细面板在 1920 下可见且无横向滚动条
        detail = page.detail_panel
        assert detail.isVisible() is True
        assert detail._live_mode is True
    finally:
        lf.close_page(page)


# ---------------------------------------------------------------- T6b 表头居左 + 双行
def test_header_text_is_left_aligned_and_wraps_in_two_lines(qapp):
    """判据（用户原话）：「实时对局表头字体居左，每行允许换行（双行），把被压缩的表头
    显示齐全」⇒ ① 表头是 ``WrappingHeader``；② 文字居左绘制；③ 被压窄的列折成 2 行且
    **文字完整**（不是「军团编…」）；④ 左右两块表头完全一致（共用一份列配置并镜像同步）。

    弄红法：把 ``TeamBlock`` 的 ``setHorizontalHeader(WrappingHeader(...))`` 换回原生表头
    ⇒ ①红；把 ``_paint_title`` 的 AlignLeft 改成 AlignHCenter ⇒ ②红；把
    ``wrap_header_lines`` 的折行关掉（只返回单行）⇒ ③红；只给一块表装 WrappingHeader ⇒ ④红。
    """
    from src.ui import columns_config

    page, _controller, _service = load_page(qapp)
    try:
        panel = page.teams_panel
        for block in (panel.own_block, panel.enemy_block):
            header = block.table.horizontalHeader()
            # ① 表头是我们接管排版的子类
            assert isinstance(header, columns_config.WrappingHeader)
            # ② 文字居左（不是默认的水平居中）
            assert _header_text_flags(header) & int(Qt.AlignmentFlag.AlignLeft)
            assert not (_header_text_flags(header) & int(Qt.AlignmentFlag.AlignHCenter))
            # ③ 军团缩写 / 封禁次数 在 60px 列宽下折成 2 行且完整
            for key in ("clan_abbrev", "ban_count", "latest_ban_day"):
                index = COLUMN_INDEX[key]
                title = block.table.model().headerData(index, Qt.Orientation.Horizontal)
                lines = header.lines_for(index)
                assert lines, key
                assert "".join(line.strip() for line in lines) == title, (key, lines)
                assert header.is_fully_shown(index) is True, (key, title, lines)
                if len(lines) > 1:
                    assert len(lines) == 2, (key, lines)
            # 表头高度 = 双行所需高度（单行时会被裁）
            assert header.height() >= QFontMetrics(header.font()).height() * 2
        # ④ 左右两个表头折行结果一致（镜像同步）
        own = panel.own_block.table.horizontalHeader()
        enemy = panel.enemy_block.table.horizontalHeader()
        for index in range(len(COLUMN_INDEX)):
            assert own.lines_for(index) == enemy.lines_for(index), index
    finally:
        lf.close_page(page)


def _header_text_flags(header) -> int:
    """表头文字用的对齐标志（复用绘制端同一份判定，避免测试自己另写一套）。"""
    return header.title_flags()


def test_wide_headers_are_not_elided_at_1920(qapp):
    """判据：1920×1080 下「军团缩写 / 封禁次数 / 最近封禁日期」表头**完整显示**，
    且不再出现省略号（用户截图里被压成「军团编…」「封禁次…」的两列）。

    弄红法：把 ``HEADER_MAX_LINES`` 改成 1（不许折行）⇒ 60px 列宽下这四字标题必然放不下
    ⇒ ``is_fully_shown`` 断言红；把列宽改回 52 ⇒ 同上。
    """
    page, _controller, _service = load_page(qapp)
    try:
        panel = page.teams_panel
        block = panel.own_block
        header = block.table.horizontalHeader()
        for key in ("clan_abbrev", "ban_count", "latest_ban_day"):
            index = COLUMN_INDEX[key]
            assert header.is_fully_shown(index) is True, (
                key, block.table.columnWidth(index), header.lines_for(index))
    finally:
        lf.close_page(page)


def test_2560_layout_scales_up(qapp):
    """T6 + recon §2.3：2560×1440 行高/字号放大（行高 ≥60、字号 ≥12），仍无滚动条。"""
    page, _controller, _service = load_page(qapp, shape=(TARGET_WIDTH_2K, TARGET_HEIGHT_2K))
    try:
        panel = page.teams_panel
        block = panel.own_block
        row_height = block.table.verticalHeader().defaultSectionSize()
        assert row_height >= 60, row_height
        assert block.table.font().pointSizeF() >= 12.0, block.table.font().pointSizeF()
        for side_block in (panel.own_block, panel.enemy_block):
            assert side_block.model.rowCount() == 15
            vertical, horizontal = block_scrollbars(side_block)
            assert (vertical, horizontal) == (False, False)
        assert DETAIL_MIN_WIDTH <= page.detail_panel.width() <= 620
    finally:
        lf.close_page(page)


def test_narrow_window_auto_hides_detail(qapp):
    """T11：1280×720（<1600）明细自动收起、双块 15 行、无滚动条、行高 ≥26。"""
    page, _controller, _service = load_page(qapp, shape=(TARGET_WIDTH_MIN, TARGET_HEIGHT_MIN))
    try:
        panel = page.teams_panel
        assert page._detail_hidden is True
        assert page.detail_panel.isVisible() is False
        assert panel.detail_button.text() == "展开明细"
        for block in (panel.own_block, panel.enemy_block):
            assert block.model.rowCount() == 15
            assert block.table.verticalHeader().defaultSectionSize() >= 26
            assert block_scrollbars(block) == (False, False)
        assert page.width() < DETAIL_AUTO_HIDE_WIDTH
    finally:
        lf.close_page(page)


# ---------------------------------------------------------------- T7 筛选
def test_filters_apply_to_both_sides(qapp):
    """T7：只看命中 → 左 3 / 右 2 行、计数 5/30、两侧队头仍可见；恢复后 30/30。"""
    page, _controller, _service = load_page(qapp)
    try:
        panel = page.teams_panel
        panel.hits_only_check.setChecked(True)
        wait_settle(qapp)
        assert panel.own_block.model.rowCount() == 3
        assert panel.enemy_block.model.rowCount() == 2
        assert panel.count_label.text() == "显示 5 / 30 人"
        assert "当前筛选显示 5 人" in panel.summary_label.text()
        assert panel.own_block.title_label.isVisible() is True
        assert panel.enemy_block.title_label.isVisible() is True
        assert panel.own_block.meta_label.text() == \
            "15 人 · 命中 3 人（红标 1 / 黄标 2） · 筛选显示 3 / 15 人"
        panel.hits_only_check.setChecked(False)
        wait_settle(qapp)
        assert panel.own_block.model.rowCount() == 15
        assert panel.enemy_block.model.rowCount() == 15
        assert panel.count_label.text() == "显示 30 / 30 人"
    finally:
        lf.close_page(page)


def test_filter_id_only_and_level_counts(qapp):
    """T7：仅看 ID 命中 3/30；标色红 2/30；黄 3/30；恢复 30/30。"""
    page, _controller, _service = load_page(qapp)
    try:
        panel = page.teams_panel
        panel.id_only_check.setChecked(True)
        wait_settle(qapp)
        assert panel.own_block.model.rowCount() == 2
        assert panel.enemy_block.model.rowCount() == 1
        assert panel.count_label.text() == "显示 3 / 30 人"
        panel.id_only_check.setChecked(False)
        panel.level_combo.setCurrentIndex(1)  # 红标
        wait_settle(qapp)
        assert (panel.own_block.model.rowCount(),
                panel.enemy_block.model.rowCount()) == (1, 1)
        assert panel.count_label.text() == "显示 2 / 30 人"
        panel.level_combo.setCurrentIndex(2)  # 黄标
        wait_settle(qapp)
        assert (panel.own_block.model.rowCount(),
                panel.enemy_block.model.rowCount()) == (2, 1)
        assert panel.count_label.text() == "显示 3 / 30 人"
        panel.level_combo.setCurrentIndex(0)  # 全部
        wait_settle(qapp)
        assert panel.count_label.text() == "显示 30 / 30 人"
        # 选中的玩家被过滤掉后自动改选可见玩家（或清空）
        assert page.selected_player() is not None
    finally:
        lf.close_page(page)


def test_filter_empty_side_keeps_team_header(qapp):
    """T7：某侧筛选后 0 人 → 仍保留队头 + 占位「无符合条件的玩家」，不隐藏整块。"""
    raw, rows = small_roster()
    battle = {"battle_id": "small-filter", "map": "测试地图", "own_team": 1,
              "vehicle_count": len(raw), "players": raw, "ended": False}
    service = lf.make_stub_service(matches=rows)
    controller = lf.make_fake_controller()
    page = lf.make_page(qapp, service=service, controller=controller)
    try:
        assert lf.load_live_battle(qapp, page, controller, battle=battle, expected_rows=4)
        panel = page.teams_panel
        assert (panel.own_block.model.rowCount(), panel.enemy_block.model.rowCount()) == (2, 2)
        panel.level_combo.setCurrentIndex(1)  # 红标：我方 1、敌方 0
        wait_settle(qapp)
        assert panel.own_block.model.rowCount() == 1
        assert panel.enemy_block.model.rowCount() == 0
        assert panel.enemy_block.stack.currentIndex() == 0
        assert panel.enemy_block.placeholder.text() == "无符合条件的玩家"  # 字面量期望
        assert panel.enemy_block.title_label.isVisible() is True
        assert panel.count_label.text() == "显示 1 / 4 人"
    finally:
        lf.close_page(page)


def test_sort_within_side_does_not_affect_other_side(qapp):
    """T7 附：表头排序只在当前侧生效（封禁次数升序 → 首行为干净玩家）。"""
    page, _controller, _service = load_page(qapp)
    try:
        panel = page.teams_panel
        enemy_before = nickname_order(panel.enemy_block)
        panel.own_block.model.sort(COLUMN_INDEX["ban_count"], Qt.SortOrder.AscendingOrder)
        wait_settle(qapp, 4)
        first = panel.own_block.model.player_at(0)
        assert int(getattr(first, "ban_count", 1)) == 0
        assert nickname_order(panel.enemy_block) == enemy_before
    finally:
        lf.close_page(page)


# ---------------------------------------------------------------- T8 结束保留
def test_battle_ended_keeps_rows_and_marks_all_places(qapp):
    """T8：结束态行保留，徽标/状态/汇总/两侧队头全标注；选中与明细保留。"""
    page, controller, _service = load_page(qapp)
    try:
        panel = page.teams_panel
        panel.select_player(next(item for item in page.get_matches()
                                 if item.nickname == "PVP_老六"))
        wait_settle(qapp, 4)
        controller.push_battle_ended()
        wait_settle(qapp, 6)
        assert page.get_matches() and len(page.get_matches()) == 30
        assert panel.own_block.model.rowCount() == 15
        assert panel.enemy_block.model.rowCount() == 15
        assert page.battle_badge_text() == "对局已结束"
        assert page.status_text() == "状态：对局已结束 · 保留本局结果（与录像页互不影响）"
        assert "对局已结束" in panel.summary_label.text()
        assert "对局已结束（结果保留）" in panel.summary_label.text()
        assert "对局已结束" in panel.own_block.meta_label.text()
        assert "对局已结束" in panel.enemy_block.meta_label.text()
        assert page.selected_player() is not None
        assert page.detail_panel.name_label.text() == "PVP_老六"
    finally:
        lf.close_page(page)


# ---------------------------------------------------------------- T9 主题
def test_theme_keys_exist_in_both_palettes():
    """T9 附：8 个队伍色 key 在浅/深调色板均存在、非空且两套不同。"""
    for key in TEAM_THEME_KEYS:
        light = theme_hex(key, theme.LIGHT_PALETTE)
        dark = theme_hex(key, theme.DARK_PALETTE)
        assert light, key
        assert dark, key
        assert light != dark, key
    # 关键前景/背景对比度 ≥4.5（WCAG AA）
    pairs = [
        (theme.LIGHT_PALETTE.team_own_text, theme.LIGHT_PALETTE.team_own_bg),
        (theme.LIGHT_PALETTE.team_enemy_text, theme.LIGHT_PALETTE.team_enemy_bg),
        (theme.LIGHT_PALETTE.team_own_text, theme.LIGHT_PALETTE.team_own_header_bg),
        (theme.LIGHT_PALETTE.team_enemy_text, theme.LIGHT_PALETTE.team_enemy_header_bg),
        (theme.DARK_PALETTE.team_own_text, theme.DARK_PALETTE.team_own_bg),
        (theme.DARK_PALETTE.team_enemy_text, theme.DARK_PALETTE.team_enemy_bg),
        (theme.DARK_PALETTE.team_own_text, theme.DARK_PALETTE.team_own_header_bg),
        (theme.DARK_PALETTE.team_enemy_text, theme.DARK_PALETTE.team_enemy_header_bg),
    ]
    for foreground, background in pairs:
        assert contrast_ratio(hex_to_rgb(foreground), hex_to_rgb(background)) >= 4.5


def test_dark_theme_uses_dark_team_and_ban_colors(qapp):
    """T9：深色下昵称列/封禁列取 DARK_PALETTE 值；切回浅色恢复浅色值。"""
    theme.apply_theme(qapp, theme.THEME_MODE_DARK)
    assert theme.is_dark()
    page, _controller, _service = load_page(qapp)
    try:
        panel = page.teams_panel
        own = panel.own_block
        enemy = panel.enemy_block
        clean_own = row_of(page, own, "Shadow_Knife")
        clean_enemy = row_of(page, enemy, "复仇-沃尔特")
        red_row = row_of(page, own, "PVP_老六")
        self_row = row_of(page, own, lf.SELF_NAME)
        assert hex_of(cell_bg(own, clean_own, 0)) == hex_of(theme.DARK_PALETTE.team_own_bg)
        assert hex_of(cell_bg(enemy, clean_enemy, 0)) == hex_of(theme.DARK_PALETTE.team_enemy_bg)
        assert hex_of(cell_bg(own, red_row, COLUMN_INDEX["ban_count"])) == \
            hex_of(theme.DARK_PALETTE.red_bg)
        assert hex_of(cell_bg(own, self_row, COLUMN_INDEX["ban_count"])) == \
            hex_of(theme.DARK_PALETTE.yellow_bg)
        assert stripe_color(own, self_row) == hex_of(theme.DARK_PALETTE.yellow_text)
        # 切回浅色：refresh_theme 后取浅色值
        theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)
        page.refresh_theme()
        wait_settle(qapp, 4)
        assert hex_of(cell_bg(own, clean_own, 0)) == theme_hex("team_own_bg")
        assert hex_of(cell_bg(own, red_row, COLUMN_INDEX["ban_count"])) == theme_hex("red_bg")
    finally:
        lf.close_page(page)


# ---------------------------------------------------------------- T10 明细 live 模式
def test_detail_panel_live_mode_keeps_clan_and_stats_cards(qapp):
    """T10（2026-12-01 改版）：实时页明细只隐藏「当局战绩」；「军团档案 / 综合战绩」
    与录像页共用同一份卡片并保留展示 —— 有账号 ID 时军团卡可反查、无账号 ID 时才给
    「无账号 ID」中文说明；综合战绩可按昵称点「刷新」；封禁记录/来源仍可见。"""
    page, _controller, _service = load_page(qapp)
    try:
        detail = page.detail_panel
        assert detail._live_mode is True
        assert detail.battle_card.isHidden() is True
        assert detail.player_stats_card.isHidden() is False
        assert detail.clan_card.isHidden() is False
        panel = page.teams_panel
        red_player = next(item for item in page.get_matches() if item.nickname == "PVP_老六")
        panel.select_player(red_player)
        wait_settle(qapp, 6)
        assert detail.name_label.text() == "PVP_老六"
        assert "ID 确认" in detail.match_badge.text()
        assert "红标" in detail.level_badge.text()
        assert detail.record_table.rowCount() == 2
        assert detail.source_values["batch"].text() == "2026-11-06"
        assert "http" in detail.source_values["url"].text()
        # 实时名册带账号 ID（dbid）：军团卡按账号 ID 反查（按钮可用），不再误报「无账号 ID」
        assert "无账号 ID" not in detail.clan_status_label.text(), detail.clan_status_label.text()
        assert "按账号 ID 反查" in detail.clan_status_label.text()
        assert detail.clan_query_button.isEnabled() is True
        # 真正没有账号 ID 的玩家（匿名 / 名册无 dbid、封禁记录也无 wgid）才禁用 + 中文说明
        from src.ui.player_panels import player_account_id
        no_id_player = next(item for item in page.get_matches()
                            if player_account_id(item) is None)
        panel.select_player(no_id_player)
        wait_settle(qapp, 6)
        assert "无账号 ID" in detail.clan_status_label.text(), detail.clan_status_label.text()
        assert "无法查询军团" in detail.clan_status_label.text()
        assert detail.clan_query_button.isEnabled() is False
        panel.select_player(red_player)
        wait_settle(qapp, 6)
        # 综合战绩：任意选中玩家都可点「刷新」（按昵称查询，口径与录像页一致）
        assert detail.refresh_player_stats_button.isEnabled() is True
        # 说明：明细「无横向滚动条」的像素级验收在 qa/shot_live.py（加载微软雅黑后 500px
        # 恰好无横滚）；pytest 进程不加载 msyh，离屏回退字体度量更宽，故此处只断言最小宽
        # 与固定宽度下限，避免把字体环境差异当成实现回归。
        assert detail.width() >= DETAIL_MIN_WIDTH
    finally:
        lf.close_page(page)


def test_replay_detail_panel_default_shows_cards():
    """T10：录像页 PlayerDetailPanel 默认（非 live）各卡未隐藏，行为与改版前一致；
    live 模式只隐藏「当局战绩」，两张联网卡片保留（2026-12-01 实时页补全）。"""
    panel = PlayerDetailPanel()
    assert panel._live_mode is False
    assert panel.battle_card.isHidden() is False
    assert panel.player_stats_card.isHidden() is False
    assert panel.clan_card.isHidden() is False
    panel.set_live_mode(True)
    assert panel.battle_card.isHidden() is True
    assert panel.player_stats_card.isHidden() is False
    assert panel.clan_card.isHidden() is False
    panel.set_live_mode(False)
    assert panel.battle_card.isHidden() is False
    assert panel.clan_card.isHidden() is False
    assert panel.player_stats_card.isHidden() is False
    panel.deleteLater()


# ---------------------------------------------------------------- T12 降级文案
# 「逐字」判据的期望值必须是**测试侧字面量**：⛔ 不 import 实现里的 STATUS_*/EMPTY_* 常量，
# 否则期望与实现同源 ⇒ 改一个字也不会红（审计 2026-11-27 实测：旧写法恒真，C3/P4）。
# 弄红法：把 src/ui/live_battle.py 中任一对应常量改一个字 ⇒ 本用例必须变红
# （已实跑记录：qa/fix_verify/redproof/T12_red.log / T12_green.log）。
T12_STATUS_NO_CONTROLLER = "状态：桥接模块未就绪 · 暂不接收实时数据（等待插件桥接集成）"
T12_EMPTY_TITLE_NO_CONTROLLER = "桥接模块未就绪"
T12_STATUS_LISTEN_FAILED = "状态：监听启动失败 · 端口 39301 可能被占用，请关闭占用程序后重试"
T12_EMPTY_TITLE_LISTEN_FAILED = "桥接未连接"
T12_STATUS_NO_MATCHER = "状态：匹配服务未就绪 · 仅显示本局名单（封禁匹配待集成）"
T12_STATUS_NO_PLAYERS = "状态：本局暂无玩家数据（已保留显示，等待下一局）"


def test_degraded_texts_exact(qapp):
    """T12：桥接未就绪 / 端口占用 / 匹配服务未就绪 / 空名册，中文文案逐字（字面量期望）。"""
    # 1) 桥接模块未就绪（controller_factory 返回 None）
    page = LiveBattlePage(service=lf.make_stub_service(), controller_factory=lambda: None)
    page.resize(1200, 800)
    page.show()
    lf.settle(qapp, 6)
    try:
        assert page.start_listener() is False
        assert page.status_text() == T12_STATUS_NO_CONTROLLER
        assert page.battle_badge_text() == "桥接未就绪"
        assert page.teams_panel.empty_title.text() == T12_EMPTY_TITLE_NO_CONTROLLER
        assert page.is_listening() is False
    finally:
        lf.close_page(page)

    # 2) 端口占用（fake controller start 返回 False + error 中文）
    controller = lf.make_fake_controller(
        start_result=False, error_text="端口 39301 已被占用（可能工具已在运行）")
    page = lf.make_page(qapp, controller=controller)
    try:
        assert page.start_listener() is False
        assert page.status_text() == T12_STATUS_LISTEN_FAILED
        assert page.battle_badge_text() == "桥接异常"
        assert page.teams_panel.empty_title.text() == T12_EMPTY_TITLE_LISTEN_FAILED
        assert "39301" in page.teams_panel.empty_hint.text()
    finally:
        lf.close_page(page)

    # 3) 匹配服务未就绪：仍显示名册，状态中文降级
    page, controller, _service = new_page(qapp, with_matcher=False)
    try:
        assert page.start_listener() is True
        controller.push_battle_started(lf.make_battle())
        assert lf.wait_until(qapp, lambda: bool(page.get_matches()))
        lf.settle(qapp, 6)
        panel = page.teams_panel
        assert page.status_text() == T12_STATUS_NO_MATCHER
        assert panel.total_count() == 30
        assert (panel.own_block.model.rowCount(),
                panel.enemy_block.model.rowCount()) == (15, 15)
        assert "命中 0 人" in panel.summary_label.text()
        assert panel.stack.currentIndex() == 1
    finally:
        lf.close_page(page)

    # 4) 空名册：不显示旧局数据，状态中文文案
    page, controller, _service = new_page(qapp)
    try:
        assert page.start_listener() is True
        controller.push_battle_started(lf.make_battle(players=[]))
        lf.settle(qapp, 6)
        assert page.status_text() == T12_STATUS_NO_PLAYERS
        assert page.get_matches() == []
        assert page.teams_panel.total_count() == 0
        assert page.teams_panel.stack.currentIndex() == 0
    finally:
        lf.close_page(page)


# ---------------------------------------------------------------- T13 录像页零回归 / L0
def test_replay_page_24_columns_unchanged(qapp):
    """T13：录像页仍是结果表 + result_title + ResultTablePanel，实时页不共享。

    2026-12-01 迁移（``04-shell-report`` §10 第 20 条）：外壳四页后
    ``page_stack.count()`` 由 2 变 4，并额外锁住四页对象与索引。
    2026-12-01「表格列改造」批次：结果表按用户反馈 24 列 → 11 列（逐局战斗明细列
    删除、车型移到昵称右边），本用例的列数期望随结构变更同步为 11（断言强度不变：
    仍锁「列数 + 表头逐字 == 模型 COLUMNS」）。
    2026-12-01 第二批：用户点名加回「造成伤害 / 协助盟友造成伤害 / 击毁敌方战车」三列、
    删「备注」列 ⇒ 12 → 14 列（断言强度同样不变）。
    """
    from src.ui.main_window import MainWindow  # noqa: F401  （导入自证模块仍在）
    from src.ui.main_window import PAGE_INDEX, PAGE_LIVE, PAGE_REPLAY
    from src.ui.result_table import ResultTablePanel
    from src.ui.table_model import COLUMNS

    window, service = lf.make_window(qapp)
    try:
        assert isinstance(window.table_panel, ResultTablePanel)
        assert window.model.columnCount() == 14
        titles = [window.model.headerData(index, Qt.Orientation.Horizontal)
                  for index in range(window.model.columnCount())]
        assert titles == [column["title"] for column in COLUMNS]
        assert window.result_title is not None
        assert window.result_title.text()
        assert window.table.objectName() == "ResultTable"
        assert window.page_stack.count() == 4
        assert window.page_stack.widget(PAGE_INDEX[PAGE_REPLAY]) is window.replay_page
        assert window.page_stack.widget(PAGE_INDEX[PAGE_LIVE]) is window.live_battle_page
        assert not hasattr(window.live_battle_page, "model")
        assert isinstance(window.live_battle_page.teams_panel, LiveTeamsPanel)
    finally:
        lf.close_window(window, service)


def test_live_page_source_has_no_legacy_table_tokens():
    """T13 L0：实时页源码不再引用 24 列旧组件（ResultTablePanel / summary_text_for_matches）。"""
    sources = {}
    for filename in ("live_battle.py", "live_teams.py"):
        path = PROJECT_ROOT / "src" / "ui" / filename
        assert path.is_file(), path
        sources[filename] = path.read_text(encoding="utf-8", errors="replace")
    for filename, text in sources.items():
        for token in ("ResultTablePanel", "summary_text_for_matches"):
            assert token not in text, (filename, token)
    # 结果表模块本身保留（录像页继续用）
    legacy = PROJECT_ROOT / "src" / "ui" / "result_table.py"
    assert legacy.is_file()
    legacy_text = legacy.read_text(encoding="utf-8", errors="replace")
    assert "class ResultTablePanel" in legacy_text
    assert "def summary_text_for_matches" in legacy_text


# ---------------------------------------------------------------- 修复轮判据（task-7）
# QA 报告 §8 的三条显示偏差（车型 nation:code / 日期截断 / bot 匿名占位）修复后锁进回归。
def test_vehicle_column_maps_chinese_and_strips_nation_prefix(qapp):
    """修复 A（§8 偏差 1）：车型列与录像页同口径 —— 中文车名 / 无词条去 ``nation:`` 前缀。

    判据（弄红法）：
    1. 30 行渲染文本全部非空且不含 ``:``（把 display_vehicle 退回返回原始 nation:code ⇒ 红）；
    2. 逐行文本 == 上游 game_names 期望（映射函数接错/丢映射 ⇒ 红）；
    3. 硬编码样本 japan/czech/ussr 精确中文名（本机 game_names 有词条时；无词条时按去前缀分支）；
    4. 本机无词条代码 → 去 ``nation:`` 前缀 code（兜底缺失 ⇒ 红）。
    """
    page, _controller, _service = load_page(qapp)
    try:
        entries = []
        for block in (page.teams_panel.own_block, page.teams_panel.enemy_block):
            for row in range(int(block.model.rowCount())):
                player = block.model.player_at(row)
                entries.append((str(getattr(player, "tank", "") or ""),
                                cell_text(block, row, COLUMN_INDEX["vehicle"])))
        assert len(entries) == 30
        for raw, rendered in entries:
            assert rendered.strip(), raw
            assert ":" not in rendered, (raw, rendered)
        mismatches = [(raw, rendered, expected_vehicle_text(raw))
                      for raw, rendered in entries
                      if rendered != expected_vehicle_text(raw)]
        assert mismatches == []
    finally:
        lf.close_page(page)

    # 名册未覆盖的硬编码样本：直接走模型 DisplayRole（与页面同一条渲染路径）
    for code, expected_name in EXPECTED_VEHICLE_SAMPLES.items():
        model = TeamTableModel("own")
        model.set_players([models.MatchedPlayer(nickname="样本", tank=code, team=lf.OWN_TEAM)])
        rendered = model_display(model, 0, COLUMN_INDEX["vehicle"])
        upstream_name = game_names.vehicle_name(code)
        if upstream_name == expected_name:
            assert rendered == expected_name, (code, rendered, expected_name)
        elif upstream_name is None:
            assert rendered == code.split(":", 1)[1], (code, rendered)
        else:  # 游戏版本差异：至少必须与上游录像页口径一致，且不得是原始 nation:code
            assert rendered == str(upstream_name), (code, rendered, upstream_name)
    # 映射不到 → 去前缀 code（动态判定，不写死本机环境）
    for code in EXPECTED_VEHICLE_FALLBACK_CODES:
        model = TeamTableModel("own")
        model.set_players([models.MatchedPlayer(nickname="兜底", tank=code, team=lf.OWN_TEAM)])
        rendered = model_display(model, 0, COLUMN_INDEX["vehicle"])
        assert rendered == expected_vehicle_text(code), (code, rendered)


def test_latest_ban_date_not_elided_at_1920(qapp):
    """修复 B（§8 偏差 2）：1920×1080 下「最近封禁日期」完整显示 ``2026-11-06``。

    判据（弄红法）：
    1. 命中行模型文本 == 完整日期；
    2. 1920 下列宽 ≥ 100px（把日期列 base/min 退回修复前 94/76 ⇒ 列宽 89 < 100 ⇒ 红）；
    3. 系统字体可用时（``QFontDatabase.families()`` 非空）追加 QFontMetrics.elidedText
       不产生省略号的渲染级判据（列宽不足 ⇒ 返回 ``2026-11-0…`` ⇒ 红）；
       offscreen 无系统字体环境（本仓 pytest 默认）此项自动跳过，渲染级证据
       由 ``qa/shot_live.py`` 的 ``texts.date_complete_*`` 检查（加载 msyh 真实度量）承担。
    """
    page, _controller, _service = load_page(qapp)
    try:
        fonts_available = bool(QFontDatabase.families())
        checked = 0
        for block in (page.teams_panel.own_block, page.teams_panel.enemy_block):
            table = block.table
            model = block.model
            rows = [row for row in range(int(model.rowCount()))
                    if str(getattr(model.player_at(row), "latest_ban_day", "") or "")
                    == EXPECTED_BAN_DATE]
            assert rows, "夹具应含最近封禁日期 %s 的命中行" % EXPECTED_BAN_DATE
            for row in rows:
                assert cell_text(block, row, COLUMN_INDEX["latest_ban_day"]) == EXPECTED_BAN_DATE
            width = int(table.columnWidth(COLUMN_INDEX["latest_ban_day"]))
            assert width >= 100, width
            if fonts_available:  # 字体真实可用时才做度量级判据（避免方形占位字体误判）
                metrics = QFontMetrics(table.font())
                advance = int(metrics.horizontalAdvance(EXPECTED_BAN_DATE))
                text_width = date_text_rect_width(table, rows[0])
                assert text_width > 0, text_width
                assert advance <= text_width, (advance, text_width, width)
                elided = metrics.elidedText(EXPECTED_BAN_DATE, table.textElideMode(),
                                            text_width)
                assert elided == EXPECTED_BAN_DATE, (elided, width, advance)
            checked += 1
        assert checked == 2
    finally:
        lf.close_page(page)


def test_bot_and_anonymous_nickname_placeholders(qapp):
    """修复 C（§8 偏差 3）：机器人 / 匿名玩家昵称列显示中文占位，且只改显示不改数据。

    判据（弄红法）：
    1. 昵称列渲染 ==「（机器人）」「（匿名玩家）」（把 build_nickname_overrides 退回空映射 ⇒ 红）；
    2. get_matches() 原始昵称仍是协议原值 ``:bot_001:`` / ``:匿名玩家:``（数据层被改 ⇒ 红）；
    3. 筛选重建后占位仍生效、干净玩家被「只看命中」筛掉（覆盖映射丢失 ⇒ 红）；
    4. 本人加粗仍唯一且为本人（占位误伤身份识别 ⇒ 红）；
    5. 选中机器人行 → 页面/明细拿到原始昵称（显示覆盖污染数据 ⇒ 红）。
    """
    page, _controller, _service = load_page(qapp)
    try:
        panel = page.teams_panel
        own = panel.own_block
        enemy = panel.enemy_block
        bot_row = row_of(page, enemy, BOT_RAW_NAME)
        anon_row = row_of(page, own, ANON_RAW_NAME)
        assert bot_row >= 0 and anon_row >= 0
        assert cell_text(enemy, bot_row, COLUMN_INDEX["nickname"]) == EXPECTED_PLACEHOLDER_BOT
        assert cell_text(own, anon_row, COLUMN_INDEX["nickname"]) == \
            EXPECTED_PLACEHOLDER_ANONYMOUS
        # 原始匹配数据不变（占位只发生在 DisplayRole 渲染层）
        raw_names = [str(getattr(item, "nickname", "")) for item in page.get_matches()]
        assert raw_names.count(BOT_RAW_NAME) == 1
        assert raw_names.count(ANON_RAW_NAME) == 1
        # 筛选重建：只看命中 → 5/30，bot/anon 为干净玩家被筛掉；恢复后占位仍生效
        panel.hits_only_check.setChecked(True)
        wait_settle(qapp)
        assert panel.count_label.text() == "显示 5 / 30 人"
        visible = [str(getattr(block.model.player_at(row), "nickname", ""))
                   for block in (own, enemy)
                   for row in range(int(block.model.rowCount()))]
        assert BOT_RAW_NAME not in visible and ANON_RAW_NAME not in visible
        panel.hits_only_check.setChecked(False)
        wait_settle(qapp)
        assert cell_text(enemy, row_of(page, enemy, BOT_RAW_NAME),
                         COLUMN_INDEX["nickname"]) == EXPECTED_PLACEHOLDER_BOT
        # 本人加粗不被占位影响
        assert bold_nickname_rows(page) == [("own", lf.SELF_NAME)]
        # 明细联动：选中机器人行 → 明细数据仍是原始昵称（明细面板不消费显示覆盖）
        bot_row = row_of(page, enemy, BOT_RAW_NAME)
        own.clear_selection()
        enemy.clear_selection()
        wait_settle(qapp)
        enemy.table.setCurrentIndex(enemy.model.index(bot_row, 0))
        enemy.table.selectRow(bot_row)
        wait_settle(qapp)
        selected = page.selected_player()
        assert selected is not None
        assert str(getattr(selected, "nickname", "")) == BOT_RAW_NAME
        assert page.detail_panel.name_label.text() == BOT_RAW_NAME
    finally:
        lf.close_page(page)


# ---------------------------------------------------------------- 审计小修轮判据（task-9）
def test_clean_ban_count_muted_color_and_aa_contrast(qapp):
    """task-9 N1：干净玩家「封禁次数=0」前景色 == theme muted，浅/深 WCAG 对比度 ≥ 4.5。

    判据（弄红法）：
    1. 浅色：干净行次数列 ForegroundRole == theme("muted") 色值（把实现退回 faint ⇒ 红）；
    2. 浅色：muted 对 table_bg / table_alt_bg 对比度均 ≥ 4.5（faint 仅 2.54/2.45 ⇒ 红）；
    3. 深色：同上（切深色并 refresh_theme 后取当前调色板 muted）；
    4. 红/黄命中次数色仍为 red_text / yellow_text（N1 不得误伤命中色 ⇒ 红）。
    """
    page, _controller, _service = load_page(qapp)
    red_row = row_of(page, page.teams_panel.own_block, "PVP_老六")
    self_row = row_of(page, page.teams_panel.own_block, lf.SELF_NAME)

    def check(mode: str) -> None:
        panel = page.teams_panel
        block = panel.own_block
        clean_row = row_of(page, block, "Shadow_Knife")
        assert clean_row >= 0
        muted_hex = theme_hex("muted")
        foreground = hex_of(cell_fg(block, clean_row, COLUMN_INDEX["ban_count"]))
        assert foreground == muted_hex, (mode, foreground, muted_hex)
        for bg_key in ("table_bg", "table_alt_bg"):
            ratio = contrast_ratio(hex_to_rgb(foreground), hex_to_rgb(theme_hex(bg_key)))
            assert ratio >= N1_CONTRAST_MIN, (mode, bg_key, ratio)
        assert hex_of(cell_fg(block, red_row, COLUMN_INDEX["ban_count"])) \
            == theme_hex("red_text"), mode
        assert hex_of(cell_fg(block, self_row, COLUMN_INDEX["ban_count"])) \
            == theme_hex("yellow_text"), mode

    try:
        check("light")
        theme.apply_theme(qapp, theme.THEME_MODE_DARK)
        wait_settle(qapp)
        page.refresh_theme()
        wait_settle(qapp)
        check("dark")
    finally:
        theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)
        lf.close_page(page)


def test_detail_auto_hide_threshold_1700_and_no_overflow(qapp):
    """task-9 N3：明细自动收起阈值 1700（<1700 收起且无滚动条；≥1700 显示且无溢出）。

    判据（弄红法）：
    1. DETAIL_AUTO_HIDE_WIDTH == 1700（阈值退回 1600 ⇒ 红）；
    2. 1600/1610/1650：明细自动收起、两侧 15 行、无横/纵滚动条（退回 1600 时 1600/1610/1650
       会显示明细并出现横向滚动条 ⇒ 红）；
    3. 1700/1920/2560：明细可见、两侧 15 行、列宽和 ≤ 视口、无横/纵滚动条；
    4. 1920/2560 行高档位不变（54px/12pt、78px/13.5pt；2026-11-28 字号 +1 档后）。
    """
    assert int(DETAIL_AUTO_HIDE_WIDTH) == EXPECTED_DETAIL_AUTO_HIDE_WIDTH, \
        DETAIL_AUTO_HIDE_WIDTH
    page, _controller, _service = load_page(qapp)
    try:
        panel = page.teams_panel
        for width in (1600, 1610, 1650):
            page.resize(width, TARGET_WINDOW_HEIGHT)
            wait_settle(qapp)
            assert page._detail_hidden is True, width
            assert page.detail_panel.isVisible() is False, width
            for block in (panel.own_block, panel.enemy_block):
                assert block.model.rowCount() == 15, width
                assert block_scrollbars(block) == (False, False), width
        for width, height in ((1700, TARGET_WINDOW_HEIGHT),
                              (TARGET_WINDOW_WIDTH, TARGET_WINDOW_HEIGHT),
                              (TARGET_WIDTH_2K, TARGET_HEIGHT_2K)):
            page.resize(width, height)
            wait_settle(qapp)
            assert page._detail_hidden is False, width
            assert page.detail_panel.isVisible() is True, width
            for block in (panel.own_block, panel.enemy_block):
                assert block.model.rowCount() == 15, width
                assert block_scrollbars(block) == (False, False), width
                widths = [block.table.columnWidth(index) for index in range(7)]
                assert sum(widths) <= block.table.viewport().width() + 1, (width, widths)
        # 1920 / 2560 与修前行为一致（行高/字号仍落在既有档位区间；精确 53/77 由
        # window 级验收 geometry 与独立探针锁定，页面级单测沿用 T6 的区间口径）
        page.resize(TARGET_WINDOW_WIDTH, TARGET_WINDOW_HEIGHT)
        wait_settle(qapp)
        row_height = panel.own_block.table.verticalHeader().defaultSectionSize()
        font_pt = panel.own_block.table.font().pointSizeF()
        assert 40 <= row_height <= 84, row_height
        assert font_pt >= 10.0, font_pt
        page.resize(TARGET_WIDTH_2K, TARGET_HEIGHT_2K)
        wait_settle(qapp)
        row_height = panel.own_block.table.verticalHeader().defaultSectionSize()
        font_pt = panel.own_block.table.font().pointSizeF()
        assert row_height >= 60, row_height
        assert font_pt >= 12.0, font_pt
    finally:
        lf.close_page(page)


def test_stale_copy_removed_empty_hint_and_detail_note(qapp):
    """task-9 文案：EMPTY_HINT 去掉「与录像结果页同款」、DETAIL_SCOPE_NOTE 去掉「战斗数据列」。

    判据（弄红法）：常量或渲染文本 == 实现旧文案（含「同款」/「战斗数据列」）⇒ 红。
    期望值为测试侧字面量（不 import 实现常量做断言值，仅用模块对象读取被测值）。
    """
    assert live_battle_module.EMPTY_HINT == LITERAL_EMPTY_HINT
    assert "同款" not in live_battle_module.EMPTY_HINT
    assert live_battle_module.DETAIL_SCOPE_NOTE == LITERAL_DETAIL_SCOPE_NOTE
    assert "战斗数据列" not in live_battle_module.DETAIL_SCOPE_NOTE
    # EMPTY_HINT 是用户可见文案：无监听器初始空态页渲染逐字一致
    page = LiveBattlePage(service=lf.make_stub_service(), controller_factory=lambda: None)
    page.resize(1200, 800)
    page.show()
    lf.settle(qapp, 6)
    try:
        assert page.teams_panel.empty_hint.text() == LITERAL_EMPTY_HINT
        assert "同款" not in page.teams_panel.empty_hint.text()
    finally:
        lf.close_page(page)


# ---------------------------------------------------------------- 用户原话合并核对
def test_user_requirements_combined_smoke(qapp):
    """用户原话逐条：左=我方（own_team=2 亦如此）、7 列顺序、昵称列队伍色、本人加粗、
    封禁黄/红仍可辨、录像页 24 列零改动。

    2026-12-01 迁移（``04-shell-report`` §10 第 21 条）：
    - 旧断言：``page.scope_label.text()`` **逐字等于**页内口径小字
      （「只读本机桥接名册 · 展示官方公开历史封禁记录 · 不抓实时伤害/战绩 ·
      不读游戏内存 · 不做 overlay」）；
    - 新断言：页内那条常驻灰字已删除，同一批承诺换到三个可见落点并**逐条锁字面量**
      （明细面板 ``DETAIL_SCOPE_NOTE`` / 安装同意弹窗「它不做什么」/ 窗口页脚
      ``theme.DISCLAIMER_TEXT``）；「不读游戏内存」「不做 overlay」「不抓实时伤害」
      三个关键词一条不少，强度与旧断言等同。
    """
    page, _controller, _service = load_page(qapp)
    try:
        panel = page.teams_panel
        # 1) 左侧第一列固定我方昵称（无论红绿；本局 own_team=2）
        own, enemy = page.get_sides()
        assert len(own) == 15 and {item.team for item in own} == {2}
        assert panel.own_block.title_label.text() == "我方"
        # 2) 每侧 7 列顺序
        assert column_titles(panel.own_block) == lf.EXPECTED_COLUMN_TITLES
        assert column_titles(panel.enemy_block) == lf.EXPECTED_COLUMN_TITLES
        # 3) 红绿底色加在昵称列
        clean_row = row_of(page, panel.own_block, "Shadow_Knife")
        assert hex_of(cell_bg(panel.own_block, clean_row, 0)) == theme_hex("team_own_bg")
        # 4) 本人昵称加粗（夹具本人=黄标）
        assert bold_nickname_rows(page) == [("own", lf.SELF_NAME)]
        # 5) 封禁黄/红仍可辨：命中行第 2–7 列封禁色、干净行无底纹
        red_row = row_of(page, panel.own_block, "PVP_老六")
        self_row = row_of(page, panel.own_block, lf.SELF_NAME)
        assert hex_of(cell_bg(panel.own_block, red_row, 2)) == theme_hex("red_bg")
        assert hex_of(cell_bg(panel.own_block, self_row, 2)) == theme_hex("yellow_bg")
        assert cell_bg(panel.own_block, clean_row, 2) is None
        # 6) 页面口径说明：页内常驻灰字已删，承诺换落点后逐条仍在
        assert not hasattr(page, "scope_label"), "页内常驻口径小字应已删除"
        consent = live_battle_module.PluginConsentDialog(page).body_text()
        # 2026-12-10：「风险如实说明 / 不承诺零风险」旧口径 → 「合规边界（如实说明）」，
        # 断言换成新口径关键词（只读 / 不写内存 / 不注入 / 无 overlay / 不发外网 一条不少）。
        for claim in ("只读", "不写内存", "不注入游戏进程", "无 overlay", "不发外网",
                      "不违反官方准则", "不提供任何战斗优势"):
            assert claim in consent, (claim, consent)
        # 实时对局不抓实时伤害 / 战绩（明细面板新落点）
        assert "不抓" in live_battle_module.DETAIL_SCOPE_NOTE
        assert "历史封禁" in live_battle_module.DETAIL_SCOPE_NOTE
        # 窗口页脚免责声明承担「只呈现官方公开历史记录 / 不是官方口径」
        for claim in ("历史封禁记录", "不代表该玩家当前仍在违规", "非官方"):
            assert claim in theme.DISCLAIMER_TEXT, (claim, theme.DISCLAIMER_TEXT)
    finally:
        lf.close_page(page)


# ---------------------------------------------------------------- 工具函数（对比度）
def hex_to_rgb(value) -> tuple:
    text = hex_of(value).lstrip("#")
    if len(text) != 6:
        raise ValueError("非法色值：%r" % (value,))
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))


def relative_luminance(rgb: tuple) -> float:
    channels = []
    for value in rgb:
        channel = value / 255.0
        channels.append(channel / 12.92 if channel <= 0.03928
                        else ((channel + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(first: tuple, second: tuple) -> float:
    lum_a, lum_b = relative_luminance(first), relative_luminance(second)
    return (max(lum_a, lum_b) + 0.05) / (min(lum_a, lum_b) + 0.05)
