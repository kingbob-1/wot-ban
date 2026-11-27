# -*- coding: utf-8 -*-
"""结果表公共构建（录像结果页 / 实时「对局中」页共用）。

背景（T21）
-----------
用户 2026-11-27 新需求：工具内「对局中」页面要做真实实时显示，且**显示与已有录像
结果页一模一样**（同一套结果表列 / 红绿分组 / 黄红标色 / 排序 / 筛选 / 人数汇总 /
明细面板）。为避免两处复制粘贴后漂移，本模块把「查询结果」区域整体抽成
``ResultTablePanel``：录像页与实时页各自实例化一份，共用同一模型（
``PlayerTableModel``）、同一列宽/字体/表头/委托/筛选控件与空态/汇总结构。

职责边界
--------
- 本模块只负责 **结果表区域的构建与通用视图操作**（筛选应用、汇总、空态、
  跨列组头、选中查询、胜负平标题）；业务数据获取（录像查询 / 实时匹配）由
  主窗口与 ``LiveBattlePage`` 各自负责；
- 颜色全部走 ``theme.color(...)`` 动态取值（浅 / 深 / 跟随系统三档自动适配）；
- 不提供任何 ToolTipRole（沿用第二轮反馈口径）。

对外属性（与原主窗口 ``_build_table_area`` 完全同名，保证既有代码/测试兼容）：
``model`` / ``table`` / ``stack`` / ``empty_title`` / ``empty_hint`` /
``result_title`` / ``id_only_check`` / ``hits_only_check`` / ``level_combo`` /
``count_label`` / ``summary_label``。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Optional

try:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QFont, QFontMetrics
    from PySide6.QtWidgets import (
        QAbstractItemView,
        QCheckBox,
        QComboBox,
        QFrame,
        QHBoxLayout,
        QHeaderView,
        QLabel,
        QStackedWidget,
        QStyle,
        QStyledItemDelegate,
        QStyleOptionViewItem,
        QTableView,
        QVBoxLayout,
        QWidget,
    )
except ImportError:  # 便于无 PySide6 环境下静态检查
    Qt = None  # type: ignore[assignment]
    QColor = QFont = QFontMetrics = None  # type: ignore[assignment]
    QCheckBox = QComboBox = QLabel = QStackedWidget = QTableView = object  # type: ignore[assignment]
    QFrame = QWidget = object  # type: ignore[assignment]
    QHBoxLayout = QHeaderView = QVBoxLayout = object  # type: ignore[assignment]
    QStyle = None  # type: ignore[assignment]
    QAbstractItemView = object  # type: ignore[assignment]
    QStyledItemDelegate = object  # type: ignore[assignment]
    QStyleOptionViewItem = None  # type: ignore[assignment]

try:
    from .. import models
    from . import theme
    from .table_model import COLUMNS, COLUMN_INDEX, PlayerTableModel
except ImportError:  # 直接以脚本方式运行时的兜底
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from src import models  # type: ignore[no-redef]
    from src.ui import theme  # type: ignore[no-redef]
    from src.ui.table_model import COLUMNS, COLUMN_INDEX, PlayerTableModel  # type: ignore[no-redef]

# 「查询结果」标题行：本局胜负平文案（胜绿 / 平橙 / 负红，见 src/ui/theme.py 的 QSS 模板）。
RESULT_TITLE_BASE = "查询结果"
OUTCOME_KIND_MAP = {"胜利": "victory", "胜": "victory", "平局": "draw", "平": "draw",
                    "失败": "defeat", "负": "defeat"}
OUTCOME_TITLE_KINDS = ("victory", "draw", "defeat", "loading")

# 结果表行高 / 字号（小字号 + 紧凑行高）：30 人 + 2 组头 = 32 行，在 1920×1080
# 默认窗口下一屏显示且不出现垂直滚动条；60 人（62 行）保留垂直滚动条，视口约 30 名玩家。
RESULT_FONT_POINT_SIZE = 7.5
RESULT_ROW_HEIGHT = 24
RESULT_HEADER_HEIGHT = 26

# 录像页空态默认文案（实时页传入自己的中性空态文案）。
RESULT_EMPTY_TITLE = "暂无对局数据"
RESULT_EMPTY_HINT = "请先点击「最新完整录像」扫描录像；也可以「手动选择…」单个 .wotreplay 文件。"

# 标色筛选：索引 -> 模型 level 值。
LEVEL_FILTER_LABELS = ["全部", "红标（≥2 次）", "黄标（1 次）"]
LEVEL_FILTER_VALUES = ("all", "red", "yellow")


def summary_text_for_matches(matches: list, visible_count: Optional[int] = None,
                             is_partial: bool = False) -> str:
    """按录像页同款口径生成「人数汇总」文案（实时页用：数据来自 MatchedPlayer 列表）。

    与主窗口 ``_refresh_summary`` 逐字同格式：本局 N 人 · 命中 X 人（ID 确认 … /
    昵称匹配 … / 黄标 … / 红标 …）[· partial 说明][· 当前筛选显示 N 人][· 默认排序说明]。
    """
    rows = list(matches or [])
    total = len(rows)
    hits = sum(1 for item in rows if getattr(item, "is_hit", False))
    id_hits = sum(1 for item in rows if getattr(item, "match_type", "") == models.MATCH_TYPE_ID)
    nickname_hits = sum(1 for item in rows
                        if getattr(item, "match_type", "") == models.MATCH_TYPE_NICKNAME)
    yellow = sum(1 for item in rows if getattr(item, "level", "") == models.LEVEL_YELLOW)
    red = sum(1 for item in rows if getattr(item, "level", "") == models.LEVEL_RED)
    text = ("本局 %d 人 · 命中 %d 人（ID 确认 %d / 昵称匹配 %d / 黄标 %d / 红标 %d）"
            % (total, hits, id_hits, nickname_hits, yellow, red))
    if is_partial:
        text += " · partial 录像：仅昵称匹配（同昵称视为同一人，计入黄/红）"
    visible = total if visible_count is None else int(visible_count)
    if visible != total:
        text += " · 当前筛选显示 %d 人" % visible
    text += " · 默认按封禁次数降序 → 本局效率降序 → 伤害降序（None 置后）"
    return text


class ResultRowDelegate(QStyledItemDelegate):
    """结果表行委托：选中行叠加半透明主色，保留模型背景色（封禁黄/红、本人浅蓝）。

    Qt 默认选中高亮会整块盖掉 ``BackgroundRole``；这里把 ``State_Selected`` 从基类
    绘制选项中移除（底纹仍按模型背景色绘制），再叠加一层半透明蓝作为选中提示，
    从而「选中不盖掉封禁红黄底色 / 本人行浅蓝底色」（第二轮反馈）。
    叠加色与透明度走 ``theme`` 动态取值：深色主题换成更亮的半透明蓝，保证选中可见。
    """

    SELECTION_ALPHA = 46  # 兼容旧值；实际透明度由主题调色板 selection_overlay_alpha 决定

    def paint(self, painter: Any, option: Any, index: Any) -> None:
        if QStyleOptionViewItem is None:
            return
        opt = QStyleOptionViewItem(option)
        # 按普通行绘制：底纹来自 model.BackgroundRole（封禁黄/红 / 本人浅蓝）。
        opt.state = opt.state & ~QStyle.StateFlag.State_Selected
        super().paint(painter, opt, index)
        if QColor is not None and (option.state & QStyle.StateFlag.State_Selected):
            palette = theme.current_palette()
            tint = QColor(theme.color("selection_overlay_color") or theme.COLOR_ACCENT)
            tint.setAlpha(int(getattr(palette, "selection_overlay_alpha", self.SELECTION_ALPHA)))
            painter.save()
            painter.fillRect(option.rect, tint)
            painter.restore()


class ResultTablePanel(QFrame):
    """「查询结果」区域：标题 + 筛选 + 空态/结果表 + 人数汇总（录像页 / 实时页共用）。"""

    def __init__(self, title_base: str = RESULT_TITLE_BASE,
                 empty_title: str = RESULT_EMPTY_TITLE,
                 empty_hint: str = RESULT_EMPTY_HINT,
                 parent: Any = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.model = PlayerTableModel(self)
        self._title_base = str(title_base or RESULT_TITLE_BASE)
        self._outcome_label = ""
        self._outcome_kind = ""
        self._build_ui(empty_title, empty_hint)

    # ------------------------------------------------------------ 构建界面
    def _build_ui(self, empty_title: str, empty_hint: str) -> None:
        """构建卡片：筛选行 / 空态与结果表页 / 底部汇总（与录像页原布局逐项一致）。"""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 6)
        layout.setSpacing(6)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(10)
        # 「查询结果」标题行：异步战绩到达后追加「· 平局 14v6」并染色（需求 4）。
        # 第二轮用户反馈：查询结果区域（标题 / 筛选控件 / 表格）一律不设悬停提示。
        self.result_title = QLabel(self._title_base)
        self.result_title.setObjectName("SectionTitle")
        filter_row.addWidget(self.result_title)
        self.id_only_check = QCheckBox("仅看 ID 命中")
        self.hits_only_check = QCheckBox("只看命中")
        filter_row.addWidget(self.id_only_check)
        filter_row.addWidget(self.hits_only_check)
        level_name = QLabel("标色")
        level_name.setObjectName("FieldName")
        filter_row.addWidget(level_name)
        self.level_combo = QComboBox()
        self.level_combo.addItems(list(LEVEL_FILTER_LABELS))
        self.level_combo.setFixedWidth(130)
        filter_row.addWidget(self.level_combo)
        filter_row.addStretch(1)
        self.count_label = QLabel("—")
        self.count_label.setObjectName("MetaHint")
        filter_row.addWidget(self.count_label)
        layout.addLayout(filter_row)

        self.stack = QStackedWidget()
        empty_widget = QWidget()
        empty_layout = QVBoxLayout(empty_widget)
        empty_layout.setContentsMargins(0, 40, 0, 40)
        empty_layout.setSpacing(10)
        empty_layout.addStretch(1)
        self.empty_title = QLabel(empty_title)
        self.empty_title.setObjectName("EmptyState")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_hint = QLabel(empty_hint)
        self.empty_hint.setObjectName("EmptyHint")
        self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_hint.setWordWrap(True)
        empty_layout.addWidget(self.empty_title)
        empty_layout.addWidget(self.empty_hint)
        empty_layout.addStretch(1)
        self.stack.addWidget(empty_widget)

        self.table = QTableView()
        self.table.setObjectName("ResultTable")
        # 选中行半透明叠加：不盖掉封禁黄/红底色与本人行浅蓝底色。
        self.table.setItemDelegate(ResultRowDelegate(self.table))
        self.table.setModel(self.model)
        self.table.setSortingEnabled(True)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(RESULT_ROW_HEIGHT)
        self.table.verticalHeader().setMinimumSectionSize(18)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setStretchLastSection(False)
        header.setSortIndicatorShown(True)
        header.setFixedHeight(RESULT_HEADER_HEIGHT)
        header.setMinimumSectionSize(28)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        # 结果表 7.5pt 小字号（24 列 + 30 人一屏）；代码设置兜底 QSS 字体（跨平台字体度量差异）。
        if QFont is not None:
            table_font = QFont(theme.FONT_FAMILY)
            table_font.setPointSizeF(RESULT_FONT_POINT_SIZE)
            self.table.setFont(table_font)
            header.setFont(table_font)
        for index, column in enumerate(COLUMNS):
            self.table.setColumnWidth(index, column["width"])
        # 表头标题逐字完整显示兜底：列宽不小于「标题文字宽度 + 内边距」（字体度量差异时自动加宽）。
        if QFontMetrics is not None:
            metrics_font = QFont(theme.FONT_FAMILY) if QFont is not None else header.font()
            if QFont is not None:
                metrics_font.setPointSizeF(RESULT_FONT_POINT_SIZE)
            metrics = QFontMetrics(metrics_font)
            for index, column in enumerate(COLUMNS):
                need = metrics.horizontalAdvance(column["title"]) + 6
                if need > self.table.columnWidth(index):
                    self.table.setColumnWidth(index, need)
        header.setSectionResizeMode(COLUMN_INDEX["reason"], QHeaderView.ResizeMode.Stretch)
        header.setSortIndicator(COLUMN_INDEX["ban_count"], Qt.SortOrder.DescendingOrder)
        self.stack.addWidget(self.table)
        layout.addWidget(self.stack, 1)

        self.summary_label = QLabel("—")
        self.summary_label.setObjectName("MetaHint")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

    # ------------------------------------------------------------ 通用视图操作
    def apply_filters(self) -> int:
        """按当前筛选控件应用过滤，刷新人数标签并返回可见玩家数。"""
        level_index = self.level_combo.currentIndex()
        level = LEVEL_FILTER_VALUES[level_index] if 0 <= level_index < len(LEVEL_FILTER_VALUES) else "all"
        self.model.apply_filters(
            id_only=self.id_only_check.isChecked(),
            hits_only=self.hits_only_check.isChecked(),
            level=level,
        )
        self.update_count()
        return self.model.player_row_count()

    def update_count(self) -> None:
        """人数标签：「显示 X / Y 人」（与录像页同款）。"""
        self.count_label.setText(
            "显示 %d / %d 人" % (self.model.player_row_count(), self.model.total_player_count()))

    def show_empty(self, title: str, hint: str) -> None:
        """显示空态页（中文标题 + 说明）。"""
        self.empty_title.setText(str(title))
        self.empty_hint.setText(str(hint))
        self.stack.setCurrentIndex(0)

    def show_table(self) -> None:
        """切换到结果表页。"""
        self.stack.setCurrentIndex(1)

    def set_summary(self, text: str) -> None:
        """设置底部人数汇总文案。"""
        self.summary_label.setText(str(text or "—"))

    def set_outcome_title(self, label: str, score: str = "", kind: str = "") -> None:
        """更新「查询结果」标题行：胜利绿 / 平局橙 / 失败红；加载中灰色占位。"""
        self._outcome_label = label or ""
        self._outcome_kind = kind or ""
        if label:
            text = "%s · %s" % (self._title_base, label)
            if score:
                text += " %s" % score
        elif kind == "loading":
            text = "%s · 战绩加载中…" % self._title_base
        else:
            text = self._title_base
        self.result_title.setText(text)
        self.result_title.setProperty("outcome", kind if kind in OUTCOME_TITLE_KINDS else "")
        style = self.result_title.style()
        style.unpolish(self.result_title)
        style.polish(self.result_title)
        self.result_title.update()

    def outcome_text(self) -> str:
        """「查询结果」标题行当前文案（测试 / 截图脚本用）。"""
        return self.result_title.text()

    def apply_group_spans(self) -> None:
        """组头行跨列合并（跨全部列），不参与排序 / 明细联动。"""
        self.table.clearSpans()
        column_count = len(COLUMNS)
        for row in range(self.model.rowCount()):
            if self.model.is_group_row(row):
                self.table.setSpan(row, 0, 1, column_count)

    def refresh_theme(self) -> None:
        """主题切换后刷新模型颜色（黄/红/本人蓝/组头色均走 theme 动态取值）。"""
        try:
            self.model.refresh_theme()
        except Exception:  # noqa: BLE001 - 退出阶段不得抛异常
            return
        try:
            self.table.viewport().update()
        except Exception:  # noqa: BLE001
            pass

    def selected_player(self) -> Any:
        """当前选中行的玩家对象（组头 / 未选中返回 None）。"""
        index = self.table.currentIndex()
        if not index.isValid() or self.model.is_group_row(index.row()):
            return None
        return self.model.row_object(index.row())

    def select_player(self, player: Any) -> int:
        """按玩家对象选中其行；不可见时选中第一行玩家（返回模型行号，-1 表示无）。"""
        row = self.model.row_for_player(player) if player is not None else -1
        if row < 0:
            row = self.model.first_player_row()
        if row >= 0:
            self.table.setCurrentIndex(self.model.index(row, 0))
            self.table.selectRow(row)
        return row

    def select_first_player(self) -> int:
        """选中第一名玩家行（跳过组头行）；没有玩家返回 -1。"""
        return self.select_player(None)


def main(argv: list) -> int:
    """自检：不创建 QApplication，验证列契约与汇总口径（独立运行入口）。"""
    import time

    start = time.time()
    base_path = "."
    print("[1/3] 结果表公共构建自检（base_path=%r）：列数=%d 标题=%s"
          % (base_path, len(COLUMNS), "、".join(column["title"] for column in COLUMNS[:6])))
    from src import models

    matches = [
        models.MatchedPlayer(nickname="命中甲", dbid=7000000001, team=1, match_type=models.MATCH_TYPE_ID,
                             ban_count=2, level=models.LEVEL_RED, records=[]),
        models.MatchedPlayer(nickname="命中乙", dbid=7000000002, team=2,
                             match_type=models.MATCH_TYPE_NICKNAME, ban_count=1,
                             level=models.LEVEL_YELLOW, records=[]),
        models.MatchedPlayer(nickname="干净丙", dbid=7000000003, team=2),
    ]
    print("[2/3] 汇总文案=%s" % summary_text_for_matches(matches, visible_count=2))
    print("[3/3] 标题基名=%s；筛选项=%s；行高=%d；自检完成，耗时 %.2f 秒"
          % (RESULT_TITLE_BASE, "/".join(LEVEL_FILTER_LABELS), RESULT_ROW_HEIGHT,
             time.time() - start))
    return 0


if __name__ == "__main__":
    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main(sys.argv[1:]))
