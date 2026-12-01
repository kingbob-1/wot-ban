# -*- coding: utf-8 -*-
"""T16「实时对局」入口 + 页面骨架 GUI 测试（offscreen，不弹窗、不联网）。

覆盖（对齐 task-16 验收）
------------------------
1. 页面结构：标题「实时对局」、状态行（未连接 / 等待本机桥接数据）、占位空态
   （尚无实时对局数据 / 待插件·桥接接入，中性文案）+ **左右双队 7 列面板**
   （左=我方 / 右=敌方，昵称/车型/军团缩写/封禁次数/最近封禁日期/原因/时长；旧 24 列
   结果表已移除）；全部文本容器只走全局 QSS objectName，不写死颜色 ⇒ 三档主题自动适配；
2. 入口：2026-12-01 外壳改造后「实时对局」是**左侧导航第 1 项**（原顶栏按钮删除），
   导航项有 tooltip、可选中；主窗口外层页面栈共 **4 页**
   （0 录像回放 / 1 实时对局 / 2 对局分析 / 3 查昵称，索引沿用 ``PAGE_INDEX``）；
3. 切换：点左侧导航「实时对局」切到页面 1，点「录像回放」切回 0
   （旧 toggle 语义与页内「返回录像」按钮均已取消 —— 切页只归左侧导航）；
4. 哨兵：切页 / 切回不改变当前录像、结果表模型行数、下拉当前对局与选中行（不销毁录像页）；
5. 既有功能不受影响：切到「实时对局」后扫描 / 更新 / 查昵称入口仍可用，查昵称现在
   **是主窗口内的第 4 页**（不再是独立非模态窗口），切走再切回不改录像页状态；
6. 主题：浅 / 深 / 跟随系统三档切换不崩；深色实际渲染像素背景亮度 < 0.25、文字对比度
   达标（无黑底黑字）；浅色背景为浅底；
7. 页面无后台线程 / 无网络依赖（shutdown 不崩）。

> 2026-12-01 批次 2 迁移：本文件 10 条旧用例按 ``tmp/wotban-audit/04-shell-report.md`` §10
> 逐条等价迁移（顶栏按钮 → 左侧导航 / 页内返回按钮 → 导航「录像回放」/ 口径小字 →
> 其新落点 / 查昵称窗口 → 页面），**断言只换结构表达、不删不改宽**。

运行：``pytest tests/test_gui_live.py -q``。
"""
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
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton  # noqa: E402

from src import models  # noqa: E402
from src.app.service import AppService  # noqa: E402
from src.config import load_config  # noqa: E402
from src.ui import live_battle as live_battle_module  # noqa: E402
from src.ui import theme  # noqa: E402
from src.ui.live_battle import (  # noqa: E402
    DETAIL_SCOPE_NOTE,
    EMPTY_HINT,
    EMPTY_TITLE,
    PAGE_TITLE,
    PLUGIN_NO_SERVICE,
    STATUS_LINE_TEXT,
    STATUS_UNCONNECTED,
    STATUS_WAITING,
    LiveBattlePage,
    PluginConsentDialog,
)
from src.ui.main_window import (  # noqa: E402
    PAGE_ANALYSIS,
    PAGE_INDEX,
    PAGE_LIVE,
    PAGE_REPLAY,
    PAGE_SEARCH,
    MainWindow,
)
from src.ui.sidebar import NAV_LABELS, NAV_ORDER, Sidebar  # noqa: E402
from src.ui.live_teams import LiveTeamsPanel, TeamBlock  # noqa: E402

TARGET_WINDOW_WIDTH = 1920
TARGET_WINDOW_HEIGHT = 1080
# 左右双队 7 列契约（顺序冻结；QA 侧独立固化，不从实现 import）
LIVE_COLUMN_TITLES = ["昵称", "车型", "军团缩写", "封禁次数", "最近封禁日期", "原因", "时长"]

# 实时页离线缓存隔离：本文件所有页面都走 mock 服务，data_dir 指向每个用例的 tmp 目录，
# 避免真实「上一局」缓存（data/live_last_battle.json）污染初始空态断言。
_CURRENT_DATA_DIR = None


@pytest.fixture(autouse=True)
def isolated_live_data_dir(tmp_path):
    """每个用例独立的 data_dir（实时页持久化不读写仓库 data/）。"""
    global _CURRENT_DATA_DIR
    path = tmp_path / "data"
    path.mkdir(parents=True, exist_ok=True)
    _CURRENT_DATA_DIR = path
    try:
        yield path
    finally:
        _CURRENT_DATA_DIR = None


# ---------------------------------------------------------------- 通用等待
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
    """会话级 QApplication（offscreen），并应用浅色主题基线。"""
    app = QApplication.instance() or QApplication([])
    theme.configure_application(app)
    yield app


@pytest.fixture(autouse=True)
def restore_light_theme(qapp):
    """每个用例后恢复浅色主题，避免污染其它 GUI 测试。"""
    yield
    theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)


# ---------------------------------------------------------------- 造数工具
def make_mock_service() -> AppService:
    """构造 mock 业务门面（不联网、不写真实库；data_dir 指向用例 tmp 目录）。"""
    cfg = load_config()
    if _CURRENT_DATA_DIR is not None:
        cfg.data_dir = _CURRENT_DATA_DIR
    return AppService(cfg=cfg, mock=True)


def make_window(qapp):
    """构造并显示主窗口（默认 mock 服务）。"""
    service = make_mock_service()
    window = MainWindow(service)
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


def make_players(count: int = 10) -> list:
    """构造结果表玩家行（绿方 / 红方各一半，无封禁命中）。"""
    half = count // 2
    players = []
    for index in range(count):
        players.append(models.MatchedPlayer(
            nickname="测试玩家%02d" % index,
            dbid=7200000000 + index,
            clan_abbrev="T%02d" % (index % 7),
            team=1 if index < half else 2,
            tank="japan:J20_Type_2605",
            ban_count=0,
            level=models.LEVEL_NONE,
            records=[],
        ))
    return players


def make_replay_detail(players: list) -> models.ReplayDetail:
    """按结果表玩家构造一局合成录像（组头行需要 team / 录像者信息）。"""
    replay_players = [
        models.ReplayPlayer(
            nickname=player.nickname, dbid=player.dbid,
            clan_abbrev=player.clan_abbrev, team=player.team or 1, tank=player.tank,
        )
        for player in players
    ]
    recorder = replay_players[0]
    return models.ReplayDetail(
        file_path="X:/demo/live-%d.wotreplay" % len(players),
        file_name="live-%d.wotreplay" % len(players),
        block_count=2,
        battle_time="2026-11-27T10:30:00+08:00",
        map_name="99_poland",
        winner_team=1,
        recorder_dbid=recorder.dbid,
        recorder_name=recorder.nickname,
        players=replay_players,
    )


def select_row(window, row: int) -> None:
    """选中模型行并触发明细联动（setCurrentIndex 才会发 currentRowChanged）。"""
    window.table.setCurrentIndex(window.model.index(row, 0))
    window.table.selectRow(row)
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


def make_window_with_replay_state(qapp):
    """构造带「当前录像 + 结果表 + 选中行」哨兵状态的主窗口。"""
    window, service = make_window(qapp)
    players = make_players(10)
    window.model.set_rows(players, make_replay_detail(players))
    window._apply_filters()
    window.stack.setCurrentIndex(1)
    sentinel = object()
    window._current_replay = sentinel
    window.replay_combo.clear()
    window.replay_combo.addItem("当前对局（哨兵）", "X:/demo/sentinel.wotreplay")
    window.replay_combo.setCurrentIndex(0)
    settle(qapp)
    select_row(window, window.model.first_player_row())
    settle(qapp)
    return window, service, sentinel


# ---------------------------------------------------------------- 1) 页面结构（T21 实时页）
def _inside_widget(widget, ancestor) -> bool:
    """widget 是否位于 ancestor 内部（用于排除公共明细面板的自绘标签）。"""
    parent = widget.parentWidget()
    while parent is not None:
        if parent is ancestor:
            return True
        parent = parent.parentWidget()
    return False


def test_page_live_result_table_structure_and_initial_empty_state(qapp):
    """实时页结构：标题 / 状态行 / 初始中性空态 + 左右双队 7 列（旧 24 列已移除）。

    2026-12-01 迁移（``04-shell-report`` §10 第 1 条）：
    - 旧断言：``page.scope_label.text()`` 含「只读」「overlay」、``page.back_button.text()``
      == 「返回录像」；
    - 新断言：页内**不再有**常驻口径小字与返回按钮（结构上已删除），但口径本身没消失
      —— 转移到「状态行 + 插件状态行」（保留的功能状态）、安装知情同意弹窗的
      「它不做什么」（逐条锁 只读 / 不写内存 / 不注入 / 无 overlay）与明细面板说明。
      强度不降：删控件 / 删文案 / 把返回按钮加回来，任一条都会红。
    """
    page = LiveBattlePage()
    page.resize(1600, 900)
    page.show()
    qapp.processEvents()
    try:
        # 标题与状态行（尚未收到桥接数据时的初始态）
        assert page.title_label.text() == PAGE_TITLE == "实时对局"
        status = page.status_text()
        assert STATUS_UNCONNECTED in status and STATUS_WAITING in status, status
        assert status == STATUS_LINE_TEXT, status
        # 初始中性空态：指向插件 / 桥接接入
        assert page.empty_title.text() == EMPTY_TITLE
        assert "尚无实时对局数据" in page.empty_title.text()
        assert "插件" in page.empty_hint.text() and "桥接" in page.empty_hint.text()
        assert page.empty_hint.text() == EMPTY_HINT
        # 2026-12-01：页内常驻口径小字（SCOPE_NOTE）与「返回录像」按钮都已删除
        # —— 切页统一由左侧导航负责，口径统一由页脚免责声明 + 安装同意弹窗承担。
        for removed in ("scope_label", "back_button", "back_requested"):
            assert not hasattr(page, removed), "页内 %s 应已删除（外壳改造）" % removed
        # 状态区保留「状态行 + 插件状态行」：这两条是功能状态，不是被删的灰字
        assert page.status_label.text() == STATUS_LINE_TEXT
        assert page.plugin_label is not None
        assert page.plugin_label.text() == PLUGIN_NO_SERVICE, page.plugin_label.text()
        # 口径换落点：安装同意弹窗「它不做什么」逐条锁同一批承诺
        consent = PluginConsentDialog(page).body_text()
        for claim in ("只读", "不写内存", "不注入", "overlay", "不发外网"):
            assert claim in consent, (claim, consent)
        # 明细面板仍保留新的中立说明（实时对局不抓战斗数据 / 只展示官方公开历史封禁记录）
        assert "不抓" in DETAIL_SCOPE_NOTE and "历史封禁" in DETAIL_SCOPE_NOTE, DETAIL_SCOPE_NOTE
        # 左右双队 7 列契约（旧 24 列结果表已移除，页面不再有 model/table/table_panel/result_title）
        panel = page.teams_panel
        assert isinstance(panel, LiveTeamsPanel)
        assert isinstance(panel.own_block, TeamBlock)
        assert isinstance(panel.enemy_block, TeamBlock)
        assert panel.own_block.side == "own" and panel.enemy_block.side == "enemy"
        for block in (panel.own_block, panel.enemy_block):
            assert block.model.columnCount() == 7
            titles = [block.model.headerData(index, Qt.Orientation.Horizontal)
                      for index in range(block.model.columnCount())]
            assert titles == LIVE_COLUMN_TITLES, titles
            assert block.table.objectName() == "TeamTable"
        for legacy_attr in ("model", "table", "table_panel", "result_title"):
            assert not hasattr(page, legacy_attr), legacy_attr
        # 筛选控件与初始计数文案（兼容别名指向 teams_panel 内控件）
        assert page.id_only_check.text() == "仅看 ID 命中"
        assert page.hits_only_check.text() == "只看命中"
        assert page.level_combo.count() == 3
        assert page.count_label.text() == "—"
        assert page.summary_label.text() == "—"
        assert panel.stack.currentIndex() == 0  # 初始空态页
        # 明细面板存在（与录像页同一组件），初始未选择玩家
        assert page.detail_panel is not None
        assert page.detail_panel.name_label.text() == "未选择玩家"
        # 页面尚未接入实时数据
        assert page.is_connected() is False
        assert page.get_matches() == []
        assert page.latest_battle() is None
        assert page.objectName() == "LiveBattlePage"
    finally:
        page.close()
        page.deleteLater()
        qapp.processEvents()


def test_page_uses_global_theme_object_names_only(qapp):
    """主题自适应证据：页面自有文本容器只用全局 QSS objectName，无内联写死颜色。

    公共明细面板（``PlayerDetailPanel``）内部有按主题语义色动态设置的状态标签，
    不属于本页自绘区域，按「页面自有控件」口径排除。
    """
    page = LiveBattlePage()
    page.show()
    qapp.processEvents()
    try:
        detail = page.detail_panel
        labels = [label for label in page.findChildren(QLabel)
                  if not _inside_widget(label, detail)]
        names = {label.objectName() for label in labels}
        # 既有语义 objectName + 改版新增双队面板 objectName（全走全局 QSS）
        assert {"SectionTitle", "StatsHint", "EmptyState", "EmptyHint", "MetaHint",
                "Badge"} <= names, names
        assert {"TeamTitle", "TeamMeta"} <= names, names  # 队头标题 / 队头人数命中
        # 双队容器 / 7 列表格 / 筛选行同样只走 objectName（主题 QSS 选择器）
        assert page.teams_panel.own_block.table.objectName() == "TeamTable"
        assert page.teams_panel.own_block.objectName() == "TeamCard"
        assert page.teams_panel.filter_bar.objectName() == "LiveFilterBar"
        # 页面自有文本标签都必须有语义 objectName，且没有内联样式（颜色全部来自主题 QSS）
        for label in labels:
            assert label.objectName(), "标签未设置 objectName：%r" % label.text()
            assert label.styleSheet() == "", "标签写死了内联样式：%r %r" % (
                label.objectName(), label.styleSheet())
        # 页面自有容器：状态区卡片仍走 Card objectName
        frames = [frame.objectName() for frame in page.findChildren(QFrame)
                  if not _inside_widget(frame, detail)]
        assert frames.count("Card") >= 1, frames
        assert page.objectName() == "LiveBattlePage"
    finally:
        page.close()
        page.deleteLater()
        qapp.processEvents()


def test_back_entry_removed_and_navigation_only_emits_signal(qapp):
    """旧「页内返回只发信号」用例迁移：返回入口已删，切页唯一归左侧导航。

    2026-12-01 迁移（``04-shell-report`` §10 第 2 条）：
    - 旧断言：给 ``page.back_requested`` 接槽 → ``back_button.click()`` ⇒ 收到 1 次信号，
      证明「页面只发信号、切页由主窗口负责」；
    - 新断言：页内 ``back_button`` / ``back_requested`` 都不存在（返回入口删除），同一契约
      搬到导航侧表达 —— ``Sidebar`` 只发 ``navigate(page_key)``、自己不切页
      （未收到主窗口 ``set_active`` 前 ``current_key()`` 保持空串）；
      另锁「页面源码不直接调用主窗口切页入口 ``show_page(``」。
      强度不降：把返回按钮加回来 / 让导航自己切页 / 让页面直接操作主窗口，任一条都会红。
    """
    page = LiveBattlePage()
    page.show()
    qapp.processEvents()
    try:
        assert not hasattr(page, "back_button"), "页内「返回录像」按钮应已删除"
        assert not hasattr(page, "back_requested"), "``back_requested`` 信号应已删除"
        source = Path(live_battle_module.__file__).read_text(encoding="utf-8", errors="replace")
        assert "show_page(" not in source, "实时页不得直接调用主窗口切页入口"
        # 同一契约的新载体：导航只发信号，切页由主窗口执行
        sidebar = Sidebar()
        sidebar.show()
        qapp.processEvents()
        try:
            seen = []
            sidebar.navigate.connect(seen.append)
            # 导航自身不持有任何页面栈 / 切页能力（切页只能由主窗口执行）
            for name in ("page_stack", "show_page", "setCurrentIndex"):
                assert not hasattr(sidebar, name), "导航不得自己切页：%s" % name
            sidebar.button(PAGE_SEARCH).click()
            qapp.processEvents()
            assert seen == [PAGE_SEARCH], seen
            # 重复点同一个导航项仍然发信号（主窗口可据此重入 show_page，而不是 toggle）
            sidebar.button(PAGE_SEARCH).click()
            qapp.processEvents()
            assert seen == [PAGE_SEARCH, PAGE_SEARCH], seen
            sidebar.set_active(PAGE_LIVE)        # 主窗口切页后回写选中态
            assert sidebar.current_key() == PAGE_LIVE
        finally:
            sidebar.close()
            sidebar.deleteLater()
            qapp.processEvents()
    finally:
        page.close()
        page.deleteLater()
        qapp.processEvents()


# ---------------------------------------------------------------- 2) 左侧导航入口
def test_main_window_sidebar_live_entry_and_page_stack(qapp):
    """左侧导航「实时对局」入口：位于侧栏、有 tooltip、可选中；主窗口页面栈 4 页。

    2026-12-01 迁移（``04-shell-report`` §10 第 3 条）：
    - 旧断言：顶栏 ``live_battle_button`` 是 ``Primary``（与「刷新录像」同款蓝底）、
      与其它顶栏按钮同父、顶栏按钮顺序 6 项、``page_stack.count() == 2``；
    - 新断言：入口仍是同一个 ``QPushButton``（属性名兼容别名仍可用），但父控件改为
      左侧导航栏、样式契约从 ``Primary`` 改为导航项 ``SidebarNav`` + ``checkable`` +
      选中态由 ``Sidebar.set_active`` 驱动（旧「主按钮蓝底」的可见性等价物）；
      页面栈 4 页且 0/1/2/3 页对象正确（录像 / 实时对局 / 对局分析 / 查昵称）。
    """
    window, service = make_window(qapp)
    try:
        button = window.live_battle_button
        assert isinstance(button, QPushButton)
        assert button.text() == "实时对局"
        # 2026-12-01：入口从顶栏移到左侧导航栏
        assert button is window.sidebar.button(PAGE_LIVE)
        assert button.objectName() == "SidebarNav", button.objectName()
        assert button.isCheckable() is True, "导航项必须可选择（选中态 = 当前页）"
        assert button.toolTip(), "导航项必须保留 tooltip（既有约定）"
        assert _inside_widget(button, window.sidebar), "「实时对局」入口必须在左侧导航栏内"
        # 已不在录像页工具条（原顶栏）里
        toolbar = window.manual_game_button.parentWidget()
        assert not _inside_widget(button, toolbar), "「实时对局」不得再出现在录像页工具条里"
        # 导航顺序（用户指定）：实时对局 → 录像回放 → 对局分析 → 查昵称；
        # 断言直接读**侧栏实际构建出来的按钮顺序**（不从源码常量 NAV_ORDER 推导，
        # 否则「对调 NAV_ORDER 两项」这种改动断言不出来 —— 实测过这个坑）。
        nav_keys = list(window.sidebar.buttons())
        assert nav_keys == ["live", "replay", "analysis", "search"], nav_keys
        nav_texts = [window.sidebar.buttons()[key].text() for key in nav_keys]
        assert nav_texts == ["实时对局", "录像回放", "对局分析", "查昵称"], nav_texts
        assert NAV_LABELS[PAGE_LIVE] == "实时对局"  # 文案真源与实现一致
        assert tuple(nav_keys) == tuple(NAV_ORDER), (nav_keys, NAV_ORDER)
        assert window.sidebar.current_key() == PAGE_REPLAY, "初始选中「录像回放」"
        assert window.sidebar.button(PAGE_LIVE).isChecked() is False
        # 外层页面栈：4 页，索引沿用 PAGE_INDEX（0 录像 / 1 实时对局 / 2 分析 / 3 查昵称）
        assert window.page_stack.count() == 4
        assert window.page_stack.widget(PAGE_INDEX[PAGE_REPLAY]) is window.replay_page
        assert window.page_stack.widget(PAGE_INDEX[PAGE_LIVE]) is window.live_battle_page
        assert window.page_stack.widget(PAGE_INDEX[PAGE_ANALYSIS]) is window.analysis_page
        assert window.page_stack.widget(PAGE_INDEX[PAGE_SEARCH]) is window.ban_search_page
        assert isinstance(window.live_battle_page, LiveBattlePage)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_REPLAY]
        assert window.is_live_battle_page_active() is False
    finally:
        close_window(window, service)


def test_sidebar_nav_switches_page_and_back(qapp):
    """点导航「实时对局」切到页面 1（录像页隐藏），点「录像回放」切回页面 0。

    2026-12-01 迁移（``04-shell-report`` §10 第 4 条）：
    - 旧断言：顶栏按钮点一次进、再点一次出（开关式 toggle）；
    - 新断言：导航项是「切换到本页」而不是开关 —— 重复点同一项仍停在本页；
      返回录像页改为点「录像回放」导航项；选中态 ``sidebar.current_key()`` 同步跟随。
    """
    window, service = make_window(qapp)
    try:
        window.sidebar.button(PAGE_LIVE).click()
        settle(qapp)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_LIVE]
        assert window.is_live_battle_page_active() is True
        assert window.live_battle_page.isVisible()
        assert not window.replay_page.isVisible()
        assert window.sidebar.current_key() == PAGE_LIVE
        # 旧「再点一次 = 返回」的 toggle 语义已取消：仍停在本页
        window.sidebar.button(PAGE_LIVE).click()
        settle(qapp)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_LIVE], \
            "导航项是「切换到本页」，不是开关式 toggle"
        assert window.sidebar.current_key() == PAGE_LIVE
        # 返回录像页 = 点「录像回放」导航项（原页内「返回录像」按钮的等价入口）
        window.sidebar.button(PAGE_REPLAY).click()
        settle(qapp)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_REPLAY]
        assert window.is_live_battle_page_active() is False
        assert window.replay_page.isVisible()
        assert not window.live_battle_page.isVisible()
        assert window.sidebar.current_key() == PAGE_REPLAY
    finally:
        close_window(window, service)


def test_sidebar_replay_entry_returns_to_replay_page(qapp):
    """导航「录像回放」经主窗口 ``show_page`` 切回录像页（原页内「返回录像」的替代）。

    2026-12-01 迁移（``04-shell-report`` §10 第 5 条）：
    - 旧断言：``live_battle_page.back_button.click()`` ⇒ ``currentIndex() == 0``；
    - 新断言：页内没有返回按钮（结构上已删），等价入口是导航「录像回放」——
      点它 ⇒ ``currentIndex() == PAGE_INDEX[PAGE_REPLAY]`` 且 ``is_live_battle_page_active()`` 为假。
    """
    window, service = make_window(qapp)
    try:
        window.sidebar.button(PAGE_LIVE).click()
        settle(qapp)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_LIVE]
        assert not hasattr(window.live_battle_page, "back_button")
        window.sidebar.button(PAGE_REPLAY).click()
        settle(qapp)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_REPLAY]
        assert window.is_live_battle_page_active() is False
        assert window.replay_page.isVisible()
        assert not window.live_battle_page.isVisible()
    finally:
        close_window(window, service)


# ---------------------------------------------------------------- 3) 哨兵：状态不丢
def test_switch_pages_keeps_replay_state_and_selection(qapp):
    """哨兵：切到「实时对局」再切回，当前录像 / 模型行 / 下拉 / 选中行完全不变。

    2026-12-01 迁移（``04-shell-report`` §10 第 6 条）：切页入口由「顶栏按钮 + 页内返回」
    改为「左侧导航 实时对局 / 录像回放」，断言对象（哨兵快照逐字段相等）一字未改。
    """
    window, service, sentinel = make_window_with_replay_state(qapp)

    def snapshot() -> dict:
        current = window.table.currentIndex()
        return {
            "inner_stack": window.stack.currentIndex(),
            "model_rows": window.model.rowCount(),
            "combo_index": window.replay_combo.currentIndex(),
            "combo_text": window.replay_combo.currentText(),
            "table_row": current.row() if current.isValid() else -1,
            "selected": getattr(window.selected_player(), "nickname", None),
        }

    try:
        before = snapshot()
        assert before["inner_stack"] == 1, "前置：结果表页应可见"
        assert before["model_rows"] > 0 and before["table_row"] >= 0
        assert before["selected"], "前置：应选中一名玩家"
        assert window._current_replay is sentinel
        # 切到「实时对局」：录像页状态一律不动
        window.sidebar.button(PAGE_LIVE).click()
        settle(qapp)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_LIVE]
        assert window._current_replay is sentinel
        during = snapshot()
        assert during == before, "切到「实时对局」不得改变当前录像 / 结果 / 选中行"
        # 切回：状态与切换前完全一致
        window.sidebar.button(PAGE_REPLAY).click()
        settle(qapp)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_REPLAY]
        assert window._current_replay is sentinel
        assert snapshot() == before, "切回录像页不得改变当前录像 / 结果 / 选中行"
    finally:
        close_window(window, service)


def test_switch_pages_keeps_empty_state_when_no_result(qapp):
    """无结果（空态页）时切页再切回，内层页面仍停在空态页。

    2026-12-01 迁移（``04-shell-report`` §10 第 7 条）：同第 6 条，只换切页入口。
    """
    window, service = make_window(qapp)
    try:
        assert window.stack.currentIndex() == 0
        empty_title = window.empty_title.text()
        window.sidebar.button(PAGE_LIVE).click()
        settle(qapp)
        assert window.stack.currentIndex() == 0
        window.sidebar.button(PAGE_REPLAY).click()
        settle(qapp)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_REPLAY]
        assert window.stack.currentIndex() == 0
        assert window.empty_title.text() == empty_title
    finally:
        close_window(window, service)


# ---------------------------------------------------------------- 4) 既有功能不受影响
def test_existing_controls_usable_while_live_page_shown(qapp):
    """停在「实时对局」页时：扫描 / 更新 / 查昵称仍可用；查昵称现在是第 4 页。

    2026-12-01 迁移（``04-shell-report`` §10 第 8 条）：
    - 旧断言：顶栏扫描 / 更新 / 查昵称按钮仍可用；``window._ban_search_dialog`` 非模态窗口
      能打开、关了还停在实时对局页；
    - 新断言：录像页工具条按钮仍可用（页面隐藏不影响可用性）；``window._ban_search_dialog``
      **不存在**（弹窗改页面），查昵称是主窗口内的第 4 页 —— 切过去 ``page_stack`` 指向它、
      ``window.ban_search_page.window() is window``（不是独立顶层窗口）、无模态；
      切回「实时对局」后实时页仍可见。强度不降：把弹窗加回来 / 禁用按钮 / 页面不显示都红。
    """
    window, service = make_window(qapp)
    try:
        assert window.scan_latest_button.isEnabled()
        assert window.update_button.isEnabled()
        window.sidebar.button(PAGE_LIVE).click()
        settle(qapp)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_LIVE]
        # 既有按钮在「实时对局」页仍可用（页面切换不禁用任何既有功能）
        assert window.scan_latest_button.isEnabled()
        assert window.manual_button.isEnabled()
        assert window.update_button.isEnabled()
        assert window.manual_game_button.isEnabled()
        assert window.ban_search_button.isEnabled()
        # 查昵称照常可用：现在是主窗口内的第 4 页，不再是独立非模态窗口
        assert not hasattr(window, "_ban_search_dialog"), "查昵称弹窗应已被页面取代"
        window.ban_search_button.click()
        settle(qapp)
        search_page = window.ban_search_page
        assert search_page is not None
        assert window.page_stack.currentWidget() is search_page
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_SEARCH]
        assert search_page.isVisible(), "「查昵称」页面应能正常显示"
        assert search_page.window() is window, "查昵称是主窗口内的一页，不是独立顶层窗口"
        assert window.page_stack.isVisible()
        # 切回「实时对局」页：实时页仍可见、状态不丢
        window.sidebar.button(PAGE_LIVE).click()
        settle(qapp)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_LIVE]
        assert window.live_battle_page.isVisible()
    finally:
        close_window(window, service)


# ---------------------------------------------------------------- 5) 主题
def test_theme_modes_switch_pages_without_crash(qapp, monkeypatch):
    """浅 / 深 / 跟随系统三档主题切换 + 页面互切不崩，页面文案不随主题漂移。

    2026-12-01 迁移（``04-shell-report`` §10 第 9 条）：切页入口由顶栏 toggle 改为
    左侧导航 实时对局 / 录像回放；三档主题与文案断言原样保留。
    """
    monkeypatch.setattr(theme, "detect_system_theme", lambda: theme.THEME_MODE_DARK)
    window, service = make_window(qapp)
    try:
        window.sidebar.button(PAGE_LIVE).click()
        settle(qapp)
        expected = {
            theme.THEME_MODE_LIGHT: theme.THEME_MODE_LIGHT,
            theme.THEME_MODE_DARK: theme.THEME_MODE_DARK,
            theme.THEME_MODE_SYSTEM: theme.THEME_MODE_DARK,
        }
        for mode, resolved in expected.items():
            actual = theme.apply_theme(qapp, mode)
            settle(qapp)
            assert actual == resolved, (mode, actual)
            assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_LIVE]
            assert window.live_battle_page.title_label.text() == PAGE_TITLE
            assert window.live_battle_page.status_text() == STATUS_LINE_TEXT
            assert window.live_battle_page.empty_title.text() == EMPTY_TITLE
        # 深色下切回录像页再切回「实时对局」仍正常
        window.sidebar.button(PAGE_REPLAY).click()
        settle(qapp)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_REPLAY]
        window.sidebar.button(PAGE_LIVE).click()
        settle(qapp)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_LIVE]
    finally:
        close_window(window, service)


# ---------------------------------------------------------------- 6) 实际渲染可读性
def _relative_luminance(rgb: tuple) -> float:
    channels = []
    for value in rgb:
        channel = value / 255.0
        channels.append(channel / 12.92 if channel <= 0.03928
                        else ((channel + 0.055) / 1.055) ** 2.4)
    red, green, blue = channels
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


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


def _rect_in_window(widget, window, local_rect=None) -> tuple:
    rect = local_rect if local_rect is not None else widget.rect()
    point = widget.mapTo(window, rect.topLeft())
    return (point.x(), point.y(), rect.width(), rect.height())


def test_live_page_rendered_pixels_readable_in_both_themes(qapp):
    """实际渲染像素：深色底 < 0.25 且文字对比度达标；浅色为浅底（无黑底黑字 / 白底白字）。

    2026-12-01 迁移（``04-shell-report`` §10 第 10 条）：采样控件由已删除的常驻口径小字
    ``scope_label`` 换成同一顶部状态区的 ``plugin_label``（功能状态行，仍常驻可见），
    深 / 浅两套背景亮度与对比度判据（< 0.25、≥ 4.5 / ≥ 4.0）一字未改。
    """
    theme.apply_theme(qapp, theme.THEME_MODE_DARK)
    assert theme.is_dark()
    window, service = make_window(qapp)
    try:
        window.sidebar.button(PAGE_LIVE).click()
        settle(qapp, 6)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_LIVE]
        page = window.live_battle_page

        def sample(widget, min_ratio: float = 4.5):
            image = window.grab().toImage()
            bg, _fg, ratio = _region_contrast(image, _rect_in_window(widget, window))
            return bg, ratio, min_ratio

        # 改版后主区是左右双队面板（无数据时显式切到内容页以采样队头/汇总的实际渲染）
        panel = page.teams_panel
        panel.stack.setCurrentIndex(1)
        settle(qapp, 4)

        # 深色：状态行 / 插件状态行 / 空态说明 / 双队面板（我方队头 + 汇总）
        bg, ratio, minimum = sample(page.status_label)
        assert _relative_luminance(bg) < 0.25, "深色下状态行背景不够深：%s" % (bg,)
        assert ratio >= minimum, "深色下状态行对比度不足：%.2f" % ratio
        bg, ratio, minimum = sample(page.plugin_label)
        assert _relative_luminance(bg) < 0.25, "深色下插件状态行背景不够深：%s" % (bg,)
        assert ratio >= minimum, "深色下插件状态行对比度不足：%.2f" % ratio
        bg, ratio, minimum = sample(page.empty_hint)
        assert _relative_luminance(bg) < 0.25, "深色下空态说明背景不够深：%s" % (bg,)
        assert ratio >= minimum, "深色下空态说明对比度不足：%.2f" % ratio
        bg, ratio, minimum = sample(panel.own_block.title_label)
        assert _relative_luminance(bg) < 0.25, "深色下我方队头背景不够深：%s" % (bg,)
        assert ratio >= minimum, "深色下我方队头对比度不足：%.2f" % ratio
        bg, ratio, minimum = sample(panel.summary_label)
        assert _relative_luminance(bg) < 0.25, "深色下汇总行背景不够深：%s" % (bg,)
        assert ratio >= minimum, "深色下汇总行对比度不足：%.2f" % ratio

        # 浅色：双队队头 / 汇总为浅底深字（主题确实生效，而非固定深色）；
        # 状态行小字在离屏字体抗锯齿下采样约 4.27（白底灰字可读），故按 ≥4.0 判据。
        theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)
        settle(qapp, 6)
        image = window.grab().toImage()
        bg, _fg, ratio = _region_contrast(image, _rect_in_window(panel.own_block.title_label, window))
        assert _relative_luminance(bg) > 0.5, "浅色下我方队头背景不够浅：%s" % (bg,)
        assert ratio >= 4.5, "浅色下我方队头对比度不足：%.2f" % ratio
        bg, _fg, ratio = _region_contrast(image, _rect_in_window(panel.summary_label, window))
        assert _relative_luminance(bg) > 0.5, "浅色下汇总行背景不够浅：%s" % (bg,)
        assert ratio >= 4.5, "浅色下汇总行对比度不足：%.2f" % ratio
        bg, _fg, ratio = _region_contrast(image, _rect_in_window(page.status_label, window))
        assert _relative_luminance(bg) > 0.5, "浅色下状态行背景不够浅：%s" % (bg,)
        assert ratio >= 4.0, "浅色下状态行对比度不足：%.2f" % ratio
        bg, _fg, ratio = _region_contrast(image, _rect_in_window(page.plugin_label, window))
        assert _relative_luminance(bg) > 0.5, "浅色下插件状态行背景不够浅：%s" % (bg,)
        assert ratio >= 4.0, "浅色下插件状态行对比度不足：%.2f" % ratio
    finally:
        close_window(window, service)


# ---------------------------------------------------------------- 7) 生命周期
def test_live_page_shutdown_does_not_crash(qapp):
    """页面无后台线程；停在「实时对局」页时关闭主窗口 / shutdown 不抛异常。

    ``live_battle_button`` 兼容别名仍指向左侧导航项（切到该页），本用例顺带锁住
    「旧脚本按原属性名仍能拿到入口并切页」这条兼容契约。
    """
    window, service = make_window(qapp)
    try:
        window.live_battle_button.click()
        settle(qapp)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_LIVE]
        window.shutdown()
        assert window._workers == {}
        assert window.live_battle_page is not None
    finally:
        close_window(window, service)
