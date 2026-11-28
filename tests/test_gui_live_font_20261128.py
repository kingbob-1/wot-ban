# -*- coding: utf-8 -*-
"""2026-11-28「对局中」表格正文字号 / 清晰度改版验收（offscreen）。

背景：用户反馈默认分辨率下表格正文发虚、像被缩放。排查结论：文字本体 11pt 在 150% 系统
缩放（devicePixelRatio=1.5）下渲染偏小偏柔（且 15 逻辑 px 对应 22.5 设备 px）；视频页其它
文字（筛选 / 队头 / 明细）也据此把三档字号整体 +1 档，并保证**逻辑像素为偶数**（150%/200%
缩放下设备像素为整数），同时重排列宽保证日期 / 原因 / 时长不被省略。

判据：
F1  三档字号：1920 → 12pt、2560 → 13.5pt、1280 → 10.5pt（左右两侧一致）；
F2  三档字号的逻辑像素均为偶数（14 / 16 / 18px ⇒ DPR 1.5 下设备像素 21 / 24 / 27 整数）；
F3  表头字体跟随正文且为粗体；
F4  1920 下「最近封禁日期 / 原因 / 时长」三列正文不被省略号截断（日期完整 YYYY-MM-DD）；
F5  QSS 三档 density 规则与代码字号一致（12pt / 13.5pt / 10.5pt）。

运行：``pytest tests/test_gui_live_font_20261128.py -q``。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent
for _path in (str(PROJECT_ROOT), str(TESTS_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QFontDatabase, QFontInfo, QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem  # noqa: E402

import live_team_fixtures as lf  # noqa: E402
from src.ui import theme  # noqa: E402
from src.ui.live_teams import COLUMN_INDEX  # noqa: E402

TARGET_1920 = (1920, 1080)
TARGET_2K = (2560, 1440)
TARGET_MIN = (1280, 720)
EXPECTED_BODY_PT = {TARGET_1920: 12.0, TARGET_2K: 13.5, TARGET_MIN: 10.5}
EXPECTED_BODY_PX = {TARGET_1920: 16, TARGET_2K: 18, TARGET_MIN: 14}


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    for path in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc"):
        if os.path.isfile(path):
            QFontDatabase.addApplicationFont(path)
    theme.configure_application(app)
    yield app


def _load(qapp, shape):
    service = lf.make_stub_service(matches=lf.build_matches())
    controller = lf.make_fake_controller()
    page = lf.make_page(qapp, service=service, controller=controller,
                        width=shape[0], height=shape[1])
    battle = lf.make_battle()
    ok = lf.load_live_battle(qapp, page, controller, battle=battle,
                             expected_rows=len(battle.get("players") or []))
    if not ok:
        lf.close_page(page)
        raise AssertionError("实时页未完成名册渲染")
    return page, controller, service


def _cell_text_rect(table, row: int, column: int) -> int:
    """单元格正文可用宽度（QStyle 语义，含当前字号 / 内边距）。"""
    option = QStyleOptionViewItem()
    option.font = table.font()
    option.rect = table.visualRect(table.model().index(row, column))
    return table.style().subElementRect(
        QStyle.SubElement.SE_ItemViewItemText, option, table).width()


# ---------------------------------------------------------------- F1/F2/F3
def test_live_table_font_sizes_and_dpi_alignment_20261128(qapp):
    """F1/F2/F3：三档字号 +1 档、逻辑像素为偶数、表头跟随且粗体。"""
    for shape, expected_pt in EXPECTED_BODY_PT.items():
        page, _controller, _service = _load(qapp, shape)
        try:
            qapp.processEvents()
            for block in (page.teams_panel.own_block, page.teams_panel.enemy_block):
                font = block.table.font()
                assert abs(float(font.pointSizeF()) - expected_pt) < 0.01, (
                    shape, font.pointSizeF(), expected_pt)
                pixel_size = int(QFontInfo(font).pixelSize())
                assert pixel_size == EXPECTED_BODY_PX[shape], (
                    shape, pixel_size, EXPECTED_BODY_PX[shape])
                # 设备像素整数前提：150% 缩放（DPR 1.5）下 偶数逻辑 px × 1.5 = 整数设备 px
                assert pixel_size % 2 == 0, (shape, pixel_size)
                header_font = block.table.horizontalHeader().font()
                assert abs(float(header_font.pointSizeF()) - expected_pt) < 0.01, (
                    shape, header_font.pointSizeF())
                assert header_font.bold() is True
                # 模型加粗字体（本人 / 命中次数）从同一字号克隆
                base_font = block.model._base_font
                assert abs(float(base_font.pointSizeF()) - expected_pt) < 0.01, (
                    shape, base_font.pointSizeF())
        finally:
            lf.close_page(page)


# ---------------------------------------------------------------- F4
def test_live_table_reason_date_duration_not_elided_20261128(qapp):
    """F4：1920 下 日期 / 原因 / 时长 三列正文完整显示（不出现省略号）。"""
    page, _controller, _service = _load(qapp, TARGET_1920)
    try:
        qapp.processEvents()
        for block in (page.teams_panel.own_block, page.teams_panel.enemy_block):
            table = block.table
            metrics = QFontMetrics(table.font())
            for column in (COLUMN_INDEX["latest_ban_day"], COLUMN_INDEX["reason"],
                           COLUMN_INDEX["duration"]):
                for row in range(block.model.rowCount()):
                    text = str(table.model().data(
                        table.model().index(row, column), Qt.ItemDataRole.DisplayRole) or "")
                    if not text:
                        continue
                    width = _cell_text_rect(table, row, column)
                    elided = metrics.elidedText(text, Qt.TextElideMode.ElideRight, width)
                    assert elided == text, (column, row, text, elided, width)
    finally:
        lf.close_page(page)


# ---------------------------------------------------------------- F5
def test_live_table_qss_density_font_sizes_20261128(qapp):
    """F5：QSS 三档 density 字号规则与代码一致（防止 QSS 与代码字号漂移）。"""
    qss = theme.qss_for(theme.THEME_MODE_LIGHT)
    for density, size in (("compact", "10.5pt"), ("normal", "12pt"), ("large", "13.5pt")):
        assert 'QTableView#TeamTable[density="%s"] {\n    font-size: %s;' % (
            density, size) in qss, density
        assert 'QTableView#TeamTable[density="%s"] QHeaderView::section {\n    font-size: %s;' % (
            density, size) in qss, density
    assert theme.qss_for(theme.THEME_MODE_DARK)
