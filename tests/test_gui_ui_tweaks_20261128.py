# -*- coding: utf-8 -*-
"""2026-11-28 用户界面微调验收（本页反馈 6 项；offscreen，不弹窗、不联网）。

对应需求（用户截图标注）：
1. 截图打叉的 1 个按钮（「全部录像」）与 2 行提示语（结果表底部汇总行、底部状态栏
   「已返回录像页」）删除；用户补充「重新检测」按钮也删（有「手动选择游戏目录」就够）；
2. 「最新完整录像」改名「刷新录像」并移到顶栏，录像区「手动选择」同样移入顶栏；
3. 顶栏顺序：刷新录像 / 手动选择 / 实时对局 / 查昵称 / 主题[跟随系统] / 手动选择游戏目录 /
   更新名单（主题整体移到「手动选择游戏目录」左边）；
4. 「实时对局」改为主按钮（Primary，与「刷新录像」一致蓝底），「查昵称」保持常规按钮
   （不再用 Ghost 链接样式）；
5. 蓝底徽标改「完整 · N 人」（去掉「（可核对账号 ID）」括号内容）；
6. 右侧明细面板第一张卡顶部与左侧结果表卡片顶部对齐。

第五轮迭代（2026-11-28）：顶栏「手动选择…」去省略号改名「手动选择」；「对局中」按钮
改名「实时对局」并设 objectName="Primary"（与「刷新录像」一致主题蓝底）。

运行：``pytest tests/test_gui_ui_tweaks_20261128.py -q``。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

from src.app.service import AppService  # noqa: E402
from src.config import load_config  # noqa: E402

# 录像回放页工具条按钮顺序（2026-12-01 外壳改造：原顶栏按钮移到本页右上角；
# 「实时对局」「查昵称」改为左侧导航项，不再是工具条按钮）。
TOOLBAR_BUTTONS = ["刷新录像", "手动选择", "手动选择游戏目录", "更新名单"]


@pytest.fixture(scope="session")
def qapp():
    """会话级 QApplication（offscreen），并应用界面主题。"""
    app = QApplication.instance() or QApplication([])
    from src.ui import theme

    theme.configure_application(app)
    yield app


def _make_window(data_dir=None):
    """构造并显示主窗口。

    ``data_dir`` 非空时把业务配置的 ``data_dir`` 指到该目录 —— 用于**去环境依赖**：
    默认 ``load_config()`` 读的是本机真实数据目录，里面可能有真实使用留下的
    ``live_last_battle.json``，切到实时对局页时会异步触发「恢复上一局」并覆盖状态栏文案
    （见 ``test_statusbar_hidden_20261128`` 的说明）。
    """
    from src.ui.main_window import MainWindow

    cfg = load_config()
    if data_dir is not None:
        cfg.data_dir = Path(data_dir)
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        cfg.db_path = cfg.data_dir / "wotban.db"
    service = AppService(cfg=cfg, mock=True)
    window = MainWindow(service)
    window.resize(1920, 1080)
    window.show()
    return window, service


def _settle(app, rounds: int = 6) -> None:
    for _ in range(rounds):
        app.processEvents()
        time.sleep(0.03)


def _wait_until(app, predicate, timeout_s: float = 30.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    app.processEvents()
    return bool(predicate())


def _close(window, service) -> None:
    try:
        window.shutdown()
    except Exception:  # noqa: BLE001 - 退出阶段不得抛异常
        pass
    window.close()
    service.dispose()


# ---------------------------------------------------------------- 1/3/4 工具条 + 左侧导航
def test_toolbar_buttons_order_and_removals_20261128(qapp):
    """T1（2026-12-01 迁移）：原顶栏 → 录像回放页右上角工具条；两个入口改左侧导航。

    旧断言 → 新断言（同一意图换新结构表达，``04-shell-report`` §10 第 24 条）：
    - 顶栏 6 个按钮按序 ⇒ 工具条 4 个按钮按序（刷新录像 / 手动选择 / 手动选择游戏目录 /
      更新名单），「实时对局」「查昵称」转移到左侧导航 NAV_ORDER；
    - scan_latest / manual 的父控件是顶栏 ⇒ 父控件是工具条（断言原样保留）；
    - 「全部录像」「重新检测」「最新完整录像」不存在 ⇒ 原样保留；
    - 实时对局是 Primary 主按钮、查昵称与「手动选择游戏目录」同 objectName ⇒
      两者都是左侧导航项（``SidebarNav`` + checkable + tooltip），且都不是旧 Ghost 样式；
    - 主题（标签 + 下拉）在「手动选择游戏目录」左边 ⇒ 原样保留（父控件换成工具条）。
    """
    from src.ui.sidebar import NAV_LABELS, NAV_ORDER, PAGE_LIVE, PAGE_SEARCH

    window, service = _make_window()
    try:
        _settle(qapp)
        toolbar = window.manual_game_button.parentWidget()
        toolbar_texts = [button.text() for button in toolbar.findChildren(QPushButton)]
        assert toolbar_texts == TOOLBAR_BUTTONS, toolbar_texts

        # 移入工具条的两个入口：刷新录像（主按钮）/ 手动选择（常规按钮，第五轮去省略号）
        assert window.scan_latest_button.parentWidget() is toolbar
        assert window.manual_button.parentWidget() is toolbar
        assert window.scan_latest_button.text() == "刷新录像"
        assert window.scan_latest_button.objectName() == "Primary"
        assert window.scan_latest_button.toolTip()
        assert window.manual_button.text() == "手动选择"
        assert window.manual_button.toolTip()

        # 打叉 / 用户补充删除的三个入口：属性与界面都不存在
        for name in ("scan_all_button", "redetect_button"):
            assert not hasattr(window, name), name
        all_texts = [button.text() for button in window.findChildren(QPushButton)]
        for text in ("全部录像", "重新检测", "最新完整录像"):
            assert text not in all_texts, (text, all_texts)

        # 第五轮 + 2026-12-01：「实时对局」「查昵称」是左侧导航项（不再占工具条位置），
        # 样式契约从「顶栏 Primary / 常规按钮」改为统一导航项 + 可选中（选中态见 sidebar 用例）
        sidebar = window.sidebar
        # 读侧栏**实际构建顺序**（不从源码常量推导，避免「对调常量仍绿」的死断言）
        nav_keys = list(sidebar.buttons())
        assert nav_keys == ["live", "replay", "analysis", "search"], nav_keys
        assert [sidebar.buttons()[key].text() for key in nav_keys] == [
            "实时对局", "录像回放", "对局分析", "查昵称"]
        assert tuple(nav_keys) == tuple(NAV_ORDER), (nav_keys, NAV_ORDER)
        assert sidebar.button(PAGE_LIVE).text() == NAV_LABELS[PAGE_LIVE] == "实时对局"
        assert sidebar.button(PAGE_SEARCH).text() == NAV_LABELS[PAGE_SEARCH] == "查昵称"
        for key in (PAGE_LIVE, PAGE_SEARCH):
            nav_button = sidebar.button(key)
            assert nav_button.objectName() == "SidebarNav", nav_button.text()
            assert nav_button.objectName() != "Ghost", nav_button.text()
            assert nav_button.objectName() != "Primary", nav_button.text()
            assert nav_button.isCheckable() is True
            assert nav_button.toolTip(), nav_button.text()
        # 已不在录像回放页工具条里
        for key in (PAGE_LIVE, PAGE_SEARCH):
            assert sidebar.button(key) not in toolbar.findChildren(QPushButton)

        # 主题（标签 + 下拉框）位于「手动选择游戏目录」左边
        layout = toolbar.layout()
        widgets = [layout.itemAt(index).widget() for index in range(layout.count())]
        assert window.theme_label.parentWidget() is toolbar
        assert window.theme_combo.parentWidget() is toolbar
        assert widgets.index(window.theme_label) < widgets.index(window.manual_game_button)
        assert widgets.index(window.theme_combo) < widgets.index(window.manual_game_button)
        assert widgets.index(window.theme_label) < widgets.index(window.theme_combo)
    finally:
        _close(window, service)


# ---------------------------------------------------------------- 2 录像区
def test_replay_bar_has_no_scan_entries_20261128(qapp):
    """T2：录像区不再有扫描入口按钮；进度提示语改「刷新录像」。"""
    window, service = _make_window()
    try:
        _settle(qapp)
        replay_bar = window.cancel_button.parentWidget()
        buttons = [button.text() for button in replay_bar.findChildren(QPushButton)]
        assert buttons == ["取消"], buttons  # 取消仅扫描中显示，不是入口
        assert window.cancel_button.isHidden()
        assert "刷新录像" in window.progress_label.text()
        assert "最新完整录像" not in window.progress_label.text()
        assert "刷新录像" in window.empty_hint.text()
    finally:
        _close(window, service)


# ---------------------------------------------------------------- 1 底部状态栏
def test_statusbar_hidden_20261128(qapp, tmp_path):
    """T3：底部状态栏整条隐藏；从「实时对局」返回不再提示「已返回录像页」。

    **去环境依赖（本批次任务 ③ 同类问题，本用例在外壳改造前就因此变红）**：
    旧写法直接用 ``load_config()`` 的真实 ``data_dir``；本机真实数据目录里存着
    ``live_last_battle.json`` ⇒ 切到实时对局页时 ``showEvent`` 会**异步**跑「恢复上一局」
    并把状态栏文案改写成「实时对局数据已就绪（0 人 · 命中 0 人）」，
    于是「已切换到「实时对局」页面」这条切页提示被覆盖 ⇒ 用例随机红（与本机装了什么数据有关）。
    修法：把 ``data_dir`` 指到用例自己的 tmp 空目录（没有任何上一局缓存），
    切页提示就不会被恢复链覆盖 —— 断言强度不变（仍是逐字锁切页提示 + 状态栏隐藏），
    但结果不再依赖本机数据目录里有什么。
    """
    window, service = _make_window(data_dir=tmp_path / "data")
    try:
        _settle(qapp)
        assert window.statusBar().isVisible() is False
        window.show_live_battle_page()
        _settle(qapp)
        # 第五轮：顶栏按钮改名「实时对局」后，面向用户的状态栏提示同步改「实时对局」
        assert "已切换到「实时对局」页面" in window.statusBar().currentMessage(), \
            window.statusBar().currentMessage()
        window.show_replay_page()
        _settle(qapp)
        assert "已返回录像页" not in window.statusBar().currentMessage()
        assert window.statusBar().isVisible() is False
    finally:
        _close(window, service)


# ---------------------------------------------------------------- 4/5/6 查询后的界面状态
def test_after_query_summary_badge_and_alignment_20261128(qapp):
    """T4/T5/T6：汇总行移除（数据仍可读）/ 徽标去括号 / 右侧明细顶部对齐。"""
    window, service = _make_window()
    try:
        _settle(qapp)
        window.auto_start()
        ready = _wait_until(
            qapp,
            lambda: window.capture_ready() and window.model.rowCount() > 0
            and window.model.stats_state() in ("ready", "unavailable"),
            timeout_s=40,
        )
        assert ready, "mock 扫描/查询未就绪"
        _settle(qapp)

        # T4：结果表底部汇总行移除（界面上找不到该文案；内部汇总仍可读）
        assert not hasattr(window, "summary_label")
        visible_labels = [label.text() for label in window.table_panel.findChildren(QLabel)
                          if label.isVisible()]
        assert not [text for text in visible_labels if "本局" in text and "命中" in text], visible_labels
        assert "命中" in window.current_summary_text(), window.current_summary_text()

        # T5：蓝底徽标「完整 · N 人」（无括号内容）
        badge = window.replay_kind_badge.text()
        assert badge.startswith("完整 · "), badge
        assert "（" not in badge and "）" not in badge and "可核对" not in badge, badge

        # T6：右侧明细第一张卡顶部与左侧结果表卡片顶部对齐（允许 2px 边框误差）
        left_top = window.table_panel.mapTo(window, QPoint(0, 0)).y()
        content = window.detail_panel.scroll_area.widget()
        first_card = content.layout().itemAt(0).widget()
        right_top = first_card.mapTo(window, QPoint(0, 0)).y()
        assert abs(right_top - left_top) <= 2, (left_top, right_top)
    finally:
        _close(window, service)
