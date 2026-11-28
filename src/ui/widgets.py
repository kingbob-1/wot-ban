# -*- coding: utf-8 -*-
"""界面组件：右侧明细面板、名单库状态对话框、可滚动下拉框。

- ``PlayerDetailPanel``：选中玩家的封禁记录 + 当局战绩 + 综合战绩点查；
- ``DataStatusDialog``：名单库状态页（批次数 / 条数 / 更新时间 / wgid 覆盖 / 缺失批次）；
- ``ScrollableComboBox``：弹窗最多显示 N 行、超出部分用竖向滚动条查看的下拉框。
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Optional

try:
    from PySide6.QtCore import QPoint, Qt, Signal
    from PySide6.QtGui import QColor, QGuiApplication
    from PySide6.QtWidgets import (
        QAbstractItemView,
        QApplication,
        QComboBox,
        QDialog,
        QDialogButtonBox,
        QFrame,
        QGridLayout,
        QHBoxLayout,
        QHeaderView,
        QLabel,
        QListView,
        QPushButton,
        QScrollArea,
        QSizePolicy,
        QTableWidget,
        QTableWidgetItem,
        QVBoxLayout,
        QWidget,
    )
except ImportError:  # 便于无 PySide6 环境下静态检查
    Qt = None  # type: ignore[assignment]
    Signal = None  # type: ignore[assignment]
    QColor = None  # type: ignore[assignment]
    QDialog = QFrame = QWidget = object  # type: ignore[assignment]

try:
    from .. import models
    from ..app.service import format_iso_text
    from . import theme
    from .table_model import (
        format_combat_int,
        match_label,
        team_display,
        vehicle_display,
    )
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from src import models
    from src.app.service import format_iso_text
    from src.ui import theme
    from src.ui.table_model import (
        format_combat_int,
        match_label,
        team_display,
        vehicle_display,
    )


# F2：BanRecord.source_type -> 界面文案（官方 CSV/xlsx/JSON）。
SOURCE_TYPE_LABELS = {
    models.SOURCE_TYPE_CSV: "官方 CSV 名单",
    models.SOURCE_TYPE_XLSX: "官方 XLSX 公告",
    models.SOURCE_TYPE_JSON: "官方 JSON（含 wgid）",
    models.SOURCE_TYPE_EXTERNAL: "外部来源",
}

# F4：综合战绩口径（盒子 index 近 1500 场标准局，非官方数据）。
PLAYER_STATS_SCOPE = "偶游盒子 · 最近 1500 场标准局 · 仅供参考、非官方数据"

# ---------------------------------------------------------------- T7 军团档案
# 固定口径 / 免责小字（与 src/fetcher/clan.py 的 CLAN_MATCH_NOTE、README 免责一致）。
CLAN_SCOPE_NOTE = (
    "口径：官方只提供当前成员快照（退团 / 入团时成员数会变）；「历史命中」= 成员个人历史上过封禁名单，"
    "不代表在军团期间被封，也不代表军团整体违规。"
)
CLAN_MATCH_NOTE_UI = (
    "名单库仅最新一期 100 条记录带账号 ID，其余按昵称匹配，可能同名误报；"
    "命中成员明细已标注匹配方式，请勿据此判定军团整体违规。"
)
# partial 录像不解析账号 / 军团 ID：禁止按军团缩写猜测。
CLAN_NO_ID_HINT = (
    "该玩家没有可用军团 ID（partial 录像不解析账号 / 军团 ID；无军团玩家也没有 ID），"
    "无法查询军团档案；不按军团缩写猜测。"
)
CLAN_SELECTED_HINT = "未查询：点「查询军团档案」按需联网（缓存优先，官方公开数据只读）"
CLAN_NO_PLAYER_HINT = "未选择玩家：选中一名玩家后可查询其军团档案"
CLAN_QUERY_BUTTON_TEXT = "查询军团档案"
CLAN_REFRESH_BUTTON_TEXT = "刷新军团档案"
CLAN_QUERY_LOADING_TEXT = "查询中…"
CLAN_REFRESH_LOADING_TEXT = "刷新中…"
# T6 结果状态里带「军团成员数据」的三种（其余状态只展示失败 / 空态原因）。
CLAN_DATA_STATUSES = ("ok", "cached", "stale")
CLAN_HIT_COLUMNS = ("昵称", "角色", "封禁次数", "永久", "最近日期", "匹配方式")
CLAN_HIT_TABLE_WIDTHS = [76, 50, 44, 32, 88, 64]
CLAN_MATCH_TYPE_LABELS = {
    models.MATCH_TYPE_ID: "ID 精确",
    models.MATCH_TYPE_NICKNAME: "昵称匹配",
}
# 军团档案状态 -> 主题语义色（深色主题下取到的是亮色文字，避免黑底黑字）。
CLAN_STATUS_COLOR_ROLES = {
    "danger": "danger_text",
    "warning": "warning_text",
    "loading": "muted",
    "hint": "muted",
    "ok": "muted",
    "cached": "muted",
    "muted": "muted",
}


def normalize_clan_id(value: Any) -> Optional[int]:
    """把任意值归一为正整数军团 ID；缺失 / 非法（含 0 / 负数 / 布尔）返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        clan_id = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return clan_id if clan_id > 0 else None


def player_clan_id(player: Any) -> Optional[int]:
    """取玩家可查询的军团 ID（正整数）；缺失 / 非法返回 None（partial 录像没有 clan_id）。"""
    if player is None:
        return None
    return normalize_clan_id(getattr(player, "clan_id", None))


def _table_item(text: str, align: Any = None, color: Any = None) -> Any:
    """构造只读表格单元格。"""
    item = QTableWidgetItem(str(text))
    item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
    if align is not None:
        item.setTextAlignment(align)
    if color is not None:
        item.setForeground(color)
    return item


def _plain_table(columns: list, stretch_last: bool = True, widths: Optional[list] = None) -> Any:
    """构造统一风格的只读表格。

    widths 给出时按固定列宽 + 最后一列拉伸（避免内容撑宽右侧明细面板）；
    未给出时用 ResizeToContents。
    """
    table = QTableWidget(0, len(columns))
    table.setHorizontalHeaderLabels(columns)
    table.verticalHeader().setVisible(False)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    header = table.horizontalHeader()
    if widths:
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for index, width in enumerate(widths):
            if 0 <= index < len(columns):
                table.setColumnWidth(index, width)
    else:
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    if stretch_last:
        header.setStretchLastSection(True)
    table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    return table


# 当前对局下拉框弹窗最多显示的行数（更多内容用滚动条查看）。
COMBO_VISIBLE_ROWS = 15


class ScrollableComboBox(QComboBox):
    """下拉框：弹窗最多显示 ``visible_rows`` 行，超出部分用竖向滚动条查看。

    背景（2026-11-19 实测）：应用级 QSS 会让 Qt 的 QComboBox 弹窗退化成「菜单式」——
    弹窗铺满整屏、``maxVisibleItems`` 失效、只有菜单式滚动箭头而没有滚动条。这里改用
    独立的 ``Qt.Popup`` 窗口 + ``QListView`` 自绘弹窗：复用下拉框自身的数据模型与
    item delegate，选中项同步 ``currentIndex``，点击外部 / Esc 自动关闭，外观由主题 QSS 控制。
    """

    def __init__(self, visible_rows: int = COMBO_VISIBLE_ROWS, parent: Any = None) -> None:
        super().__init__(parent)
        self.visible_rows = max(1, int(visible_rows))
        self.setMaxVisibleItems(self.visible_rows)  # 键盘 / 无障碍语义保持一致
        self._popup: Any = None
        self._list: Any = None

    # ------------------------------------------------------------ 弹窗构建
    def _ensure_popup(self) -> None:
        """惰性构建弹窗（复用 QComboBox 的模型与 item delegate）。"""
        if self._popup is not None:
            return
        popup = QFrame(self, Qt.WindowType.Popup)
        popup.setObjectName("ComboPopup")
        popup.setFrameShape(QFrame.Shape.NoFrame)
        layout = QVBoxLayout(popup)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        view = QListView(popup)
        view.setObjectName("ComboPopupList")
        view.setUniformItemSizes(True)
        view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        view.setModel(self.model())
        try:
            view.setItemDelegate(self.itemDelegate())
        except Exception:  # noqa: BLE001 - 取不到 delegate 时退回默认渲染
            pass
        view.clicked.connect(self._on_popup_index_activated)
        view.activated.connect(self._on_popup_index_activated)
        layout.addWidget(view)
        self._popup = popup
        self._list = view

    def popup_height(self) -> int:
        """弹窗内容高度：最多 ``visible_rows`` 行的像素高度（含边框）。"""
        self._ensure_popup()
        view = self._list
        row_height = 0
        model = view.model() if view is not None else None
        if model is not None and model.rowCount() > 0:
            row_height = int(view.sizeHintForRow(0))
        if row_height <= 0:
            row_height = max(18, self.fontMetrics().height() + 12)
        rows = max(1, min(self.count(), self.visible_rows))
        # +4 像素余量：sizeHintForRow 在弹出前的估算可能比实际行高小 1~2 px，
        # 余量保证最后一行不被裁切、也不误触发滚动条。
        return row_height * rows + 2 * int(view.frameWidth()) + 4

    # ------------------------------------------------------------ 弹出 / 收起
    def showPopup(self) -> None:  # noqa: N802 - Qt 命名
        """显示弹窗；已显示时再次触发则收起（点击切换）。"""
        if self._popup is not None and self._popup.isVisible():
            self.hidePopup()
            return
        if self.count() <= 0:
            return
        self._ensure_popup()
        view = self._list
        height = self.popup_height()
        width = max(320, self.width())
        anchor = self.mapToGlobal(QPoint(0, self.height()))
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            width = min(width, available.width())
            height = min(height, available.height())
            if anchor.y() + height > available.bottom():
                anchor.setY(max(available.top(), self.mapToGlobal(QPoint(0, 0)).y() - height))
            anchor.setX(max(available.left(), min(anchor.x(), available.right() - width)))
        self._popup.setFixedSize(width, height)
        self._popup.move(anchor)
        model = view.model()
        current = max(0, self.currentIndex())
        if model is not None and 0 <= current < model.rowCount():
            index = model.index(current, 0)
            view.setCurrentIndex(index)
            view.scrollTo(index)
        self._popup.show()
        self._popup.raise_()
        view.setFocus()

    def hidePopup(self) -> None:  # noqa: N802 - Qt 命名
        """收起弹窗（不改变当前选中）。"""
        if self._popup is not None:
            self._popup.hide()

    def _on_popup_index_activated(self, index: Any) -> None:
        """弹窗里点选 / 回车选中一项：同步 ``currentIndex`` 并收起。"""
        if index is not None and index.isValid():
            self.setCurrentIndex(index.row())
        self.hidePopup()

    def clear(self) -> None:
        """清空选项前先收起弹窗，避免弹窗展示已清空的模型。"""
        self.hidePopup()
        super().clear()

    def hideEvent(self, event: Any) -> None:  # noqa: N802 - Qt 命名
        """下拉框自身被隐藏时顺带收起弹窗。"""
        self.hidePopup()
        super().hideEvent(event)

    def wheelEvent(self, event: Any) -> None:  # noqa: N802 - Qt 命名
        """弹窗打开时吞掉滚轮事件，避免误改当前对局（滚动请在弹窗内操作）。"""
        if self._popup is not None and self._popup.isVisible():
            event.accept()
            return
        super().wheelEvent(event)


# 当局战绩字段（盒子 battledetail 同款顺序）：(战绩字段, 展示名)。
# 「坦克」显示游戏车名（盒子 tank_title 优先，缺失时用 game_names 兜底）。
BATTLE_FIELDS = [
    ("tank", "坦克"),
    ("combat", "本局效率"),
    ("xp", "经验值"),
    ("shots", "射击"),
    ("piercings", "击穿"),
    ("damage", "造成伤害"),
    ("hits_received", "被击中"),
    ("potential_damage", "受到的潜在伤害"),
    ("damage_blocked", "装甲抵消伤害"),
    ("spotted", "发现敌人"),
    ("vehicles_damaged", "击伤敌方战车"),
    ("kills", "击毁敌方战车"),
    ("assisted_damage", "协助盟友造成伤害"),
    ("capture_points", "占领敌方基地点数"),
    ("defense_points", "保卫基地防御点数"),
    ("mileage", "行驶里程"),
]
# 每行展示 2 组「字段名 + 值」：紧凑多列，同时保证长车名（如「E-100坦克歼击车」）
# 不会把明细面板撑出横向滚动条（否则标题行右上角「刷新」按钮会被挤出可视区）。
BATTLE_FIELDS_PER_ROW = 2


class PlayerDetailPanel(QWidget):
    """右侧明细面板：玩家信息 + 封禁记录 + 军团档案 + 当局战绩 + 综合战绩点查。

    - 当局战绩：按盒子 battledetail 字段顺序展示（坦克 / 本局效率 / 经验值 /
      射击 / 击穿 / 造成伤害 / 被击中 / 受到的潜在伤害 / 装甲抵消伤害 / 发现敌人 /
      击伤敌方战车 / 击毁敌方战车 / 协助盟友造成伤害 / 占领敌方基地点数 /
      保卫基地防御点数 / 行驶里程），坦克显示游戏车名；
    - 阵营按「绿方 = 录像者本人所在队」口径展示；
    - 综合战绩：选中玩家只展示已缓存结果（只读 peek，零网络）；标题行右上角单个
      「刷新」按钮手动强制刷新（force_refresh=True），任意选中玩家均可点击；
    - 军团档案（T7）：展示军团名 / 缩写 / 成员数 / 历史命中人数 / 其中永久封禁人数 /
      数据时间 + 命中成员明细；只在点「查询 / 刷新军团档案」时按需联网（主窗口
      ``ServiceWorker`` 后台线程），partial 录像没有军团 ID 时禁用查询、不按缩写猜测。
    """

    player_stats_refresh_requested = Signal(object) if Signal is not None else None
    # (player, force)：force=False 缓存优先查询 / force=True 强制联网刷新。
    clan_profile_requested = Signal(object, bool) if Signal is not None else None

    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self._player = None
        self._records: list = []
        self._current_source_url = ""
        self._recorder_team: Any = None
        # 实时「对局中」页模式：True 时隐藏「当局战绩 / 综合战绩 / 军团档案」三张卡
        # （实时名册没有战斗数据与军团 ID，三卡恒为「—」）；默认 False ⇒ 录像页行为零变化。
        self._live_mode = False
        # T7 军团档案卡片状态：玩家 / 已展示结果 / 是否查询中 / 状态语义（主题取色用）。
        self._clan_player: Any = None
        self._clan_profile: Any = None
        self._clan_loading = False
        self._clan_status_kind = "hint"
        self._clan_theme_signal: Any = None
        self._build_ui()
        self._connect_theme()
        self.clear()

    # ------------------------------------------------------------ 构建
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)
        self.scroll_area = scroll

        content = QWidget()
        layout = QVBoxLayout(content)
        # 2026-11-28：顶部内边距 14 → 0，让右侧明细第一张卡顶部与左侧结果表卡片顶部
        # 对齐（用户截图标注「主区域右侧顶部没有对齐，留出了一些空间」）。
        layout.setContentsMargins(14, 0, 14, 14)
        layout.setSpacing(10)
        scroll.setWidget(content)

        # 玩家头部
        header_card = QFrame()
        header_card.setObjectName("Card")
        header_layout = QVBoxLayout(header_card)
        header_layout.setContentsMargins(14, 12, 14, 12)
        header_layout.setSpacing(6)
        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        self.name_label = QLabel("未选择玩家")
        self.name_label.setObjectName("DetailName")
        self.match_badge = theme.make_badge("—", "none")
        self.level_badge = theme.make_badge("未命中", "none")
        name_row.addWidget(self.name_label)
        name_row.addWidget(self.match_badge)
        name_row.addWidget(self.level_badge)
        name_row.addStretch(1)
        header_layout.addLayout(name_row)
        self.sub_label = QLabel("在左侧结果表中点击一行查看明细")
        self.sub_label.setObjectName("DetailSub")
        self.sub_label.setWordWrap(True)
        header_layout.addWidget(self.sub_label)
        layout.addWidget(header_card)

        # 封禁记录
        record_card = QFrame()
        record_card.setObjectName("Card")
        record_layout = QVBoxLayout(record_card)
        record_layout.setContentsMargins(14, 12, 14, 12)
        record_layout.setSpacing(8)
        self.record_title = QLabel("封禁记录")
        self.record_title.setObjectName("SectionTitle")
        record_layout.addWidget(self.record_title)
        self.record_table = _plain_table(
            ["批次日期", "原因", "时长", "次数", "来源类型"],
            widths=[88, 104, 50, 40, 92],
        )
        self.record_table.horizontalHeader().setStretchLastSection(False)
        self.record_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.record_table.setMinimumHeight(150)
        self.record_table.itemSelectionChanged.connect(self._on_record_selected)
        record_layout.addWidget(self.record_table)

        # F2：选中记录的来源明细（批次 / 类型 / 抓取时间 / 公告链接，可点击或复制）
        source_grid = QGridLayout()
        source_grid.setHorizontalSpacing(14)
        source_grid.setVerticalSpacing(4)
        self.source_values = {}
        source_fields = [
            ("batch", "来源批次"),
            ("type", "来源类型"),
            ("fetched", "抓取时间"),
            ("url", "来源公告"),
        ]
        for index, (key, label) in enumerate(source_fields):
            name_label = QLabel(label)
            name_label.setObjectName("FieldName")
            value_label = QLabel("—")
            value_label.setObjectName("StatsHint")
            value_label.setWordWrap(True)
            self.source_values[key] = value_label
            row = index // 2
            column = (index % 2) * 2
            source_grid.addWidget(name_label, row, column)
            source_grid.addWidget(value_label, row, column + 1)
        self.source_values["url"].setOpenExternalLinks(True)
        self.source_values["url"].setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction
        )
        record_layout.addLayout(source_grid)
        copy_row = QHBoxLayout()
        self.copy_source_button = QPushButton("复制来源链接")
        self.copy_source_button.setObjectName("Ghost")
        self.copy_source_button.setEnabled(False)
        self.copy_source_button.clicked.connect(self._copy_source_url)
        copy_row.addWidget(self.copy_source_button)
        copy_row.addStretch(1)
        record_layout.addLayout(copy_row)
        self.source_hint = QLabel("")
        self.source_hint.setObjectName("StatsHint")
        self.source_hint.setWordWrap(True)
        record_layout.addWidget(self.source_hint)

        self.record_hint = QLabel("未命中任何历史封禁记录")
        self.record_hint.setObjectName("EmptyHint")
        record_layout.addWidget(self.record_hint)
        layout.addWidget(record_card)

        # T7：军团档案（当前成员快照 + 成员个人历史命中统计；只在点按钮时按需联网）
        self.clan_card = self._build_clan_card()
        layout.addWidget(self.clan_card)

        # 当局战绩（盒子同款明细，紧凑多列）
        self.battle_card = QFrame()
        self.battle_card.setObjectName("Card")
        battle_layout = QVBoxLayout(self.battle_card)
        battle_layout.setContentsMargins(14, 12, 14, 12)
        battle_layout.setSpacing(8)
        battle_title = QLabel("当局战绩（本局，来自偶游盒子）")
        battle_title.setObjectName("SectionTitle")
        battle_layout.addWidget(battle_title)
        self.battle_grid = QGridLayout()
        self.battle_grid.setHorizontalSpacing(12)
        self.battle_grid.setVerticalSpacing(3)
        self.battle_values = {}
        for index, (key, label) in enumerate(BATTLE_FIELDS):
            name_label = QLabel(label)
            name_label.setObjectName("FieldName")
            value_label = QLabel("—")
            value_label.setObjectName("StatsValue")
            self.battle_values[key] = value_label
            row = index // BATTLE_FIELDS_PER_ROW
            column = (index % BATTLE_FIELDS_PER_ROW) * 2
            self.battle_grid.addWidget(name_label, row, column)
            self.battle_grid.addWidget(value_label, row, column + 1)
        battle_layout.addLayout(self.battle_grid)
        layout.addWidget(self.battle_card)

        # 综合战绩（缓存优先展示 + 标题行右上角单个「刷新」按钮）
        self.player_stats_card = QFrame()
        self.player_stats_card.setObjectName("Card")
        player_layout = QVBoxLayout(self.player_stats_card)
        player_layout.setContentsMargins(14, 12, 14, 12)
        player_layout.setSpacing(8)
        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        # 标题单行（口径细节放 tooltip），给右上角「刷新」按钮留出稳定位置。
        player_title = QLabel("综合战绩（偶游盒子 · 近 1500 场）")
        player_title.setObjectName("SectionTitle")
        player_title.setWordWrap(False)
        player_title.setToolTip("数据口径：%s。盒子 index 为近 1500 场标准局统计，非官方数据。" % PLAYER_STATS_SCOPE)
        self.player_title = player_title
        # 第二轮反馈：合并为单个「刷新」按钮，放标题行右上角（不再单独一行）。
        self.refresh_player_stats_button = QPushButton("刷新")
        self.refresh_player_stats_button.setObjectName("Ghost")
        self.refresh_player_stats_button.setEnabled(False)
        self.refresh_player_stats_button.setToolTip(
            "强制刷新综合战绩（force_refresh=True，忽略当日缓存重新点查）：%s" % PLAYER_STATS_SCOPE
        )
        # 兼容旧引用（截图 / 自检脚本）：旧「查看综合战绩」按钮已合并，别名指向同一个刷新按钮。
        self.player_stats_button = self.refresh_player_stats_button
        title_row.addWidget(player_title)
        title_row.addStretch(1)
        title_row.addWidget(self.refresh_player_stats_button)
        player_layout.addLayout(title_row)
        self.player_stats_meta = QLabel("")
        self.player_stats_meta.setObjectName("StatsHint")
        self.player_stats_meta.setWordWrap(True)
        player_layout.addWidget(self.player_stats_meta)
        self.player_grid = QGridLayout()
        self.player_grid.setHorizontalSpacing(18)
        self.player_grid.setVerticalSpacing(6)
        self.player_values = {}
        player_fields = [("combat_power", "效率"), ("win_rate", "胜率"), ("avg_damage", "场均伤害"),
                         ("battles_hint", "出战场次")]
        for index, (key, label) in enumerate(player_fields):
            name_label = QLabel(label)
            name_label.setObjectName("FieldName")
            value_label = QLabel("—")
            value_label.setObjectName("StatsValue")
            self.player_values[key] = value_label
            row = index // 2
            column = (index % 2) * 2
            self.player_grid.addWidget(name_label, row, column)
            self.player_grid.addWidget(value_label, row, column + 1)
        player_layout.addLayout(self.player_grid)
        layout.addWidget(self.player_stats_card)
        layout.addStretch(1)

        self.refresh_player_stats_button.clicked.connect(self._on_player_stats_refresh_clicked)

    def _build_clan_card(self) -> Any:
        """构建「军团档案」卡片：标题行（查询 / 刷新按钮）+ 关键字段 + 命中成员 + 口径小字。"""
        clan_card = QFrame()
        clan_card.setObjectName("Card")
        clan_layout = QVBoxLayout(clan_card)
        clan_layout.setContentsMargins(14, 12, 14, 12)
        clan_layout.setSpacing(8)

        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        self.clan_title = QLabel("军团档案")
        self.clan_title.setObjectName("SectionTitle")
        self.clan_title.setToolTip(
            "按玩家所在军团 ID 查询官方公开的当前成员快照，并用本地名单库统计成员个人历史命中；"
            "只在点击「查询 / 刷新」时联网（只读 GET，相邻请求间隔 ≥2 秒）"
        )
        self.clan_query_button = QPushButton(CLAN_QUERY_BUTTON_TEXT)
        self.clan_query_button.setObjectName("Ghost")
        self.clan_query_button.setToolTip(
            "查询该玩家军团的官方公开成员快照（缓存优先，无缓存时联网；只读，不自动请求）"
        )
        self.clan_query_button.setEnabled(False)
        title_row.addWidget(self.clan_title)
        title_row.addStretch(1)
        title_row.addWidget(self.clan_query_button)
        clan_layout.addLayout(title_row)

        # 关键字段（2 列 3 行）：军团名 / 缩写、成员数 / 数据时间、历史命中 / 其中永久。
        self.clan_values = {}
        clan_fields = [
            ("name", "军团名"),
            ("tag", "军团缩写"),
            ("members", "成员数"),
            ("fetched", "数据时间"),
            ("hits", "历史命中人数"),
            ("permanent", "其中永久封禁"),
        ]
        clan_grid = QGridLayout()
        clan_grid.setHorizontalSpacing(14)
        clan_grid.setVerticalSpacing(4)
        for index, (key, label) in enumerate(clan_fields):
            name_label = QLabel(label)
            name_label.setObjectName("FieldName")
            value_label = QLabel("—")
            value_label.setObjectName("StatsValue")
            value_label.setWordWrap(True)
            self.clan_values[key] = value_label
            row = index // 2
            column = (index % 2) * 2
            clan_grid.addWidget(name_label, row, column)
            clan_grid.addWidget(value_label, row, column + 1)
        clan_layout.addLayout(clan_grid)

        # 状态行：未查询 / loading / 成功 / 缓存 / 过期降级 / 失败原因（颜色走 theme 动态取值）。
        self.clan_status_label = QLabel(CLAN_SELECTED_HINT)
        self.clan_status_label.setObjectName("StatsHint")
        self.clan_status_label.setWordWrap(True)
        clan_layout.addWidget(self.clan_status_label)

        # 命中成员明细（可简表）：昵称 / 角色 / 封禁次数 / 永久 / 最近封禁日期 / 匹配方式。
        self.clan_hit_table = _plain_table(list(CLAN_HIT_COLUMNS), widths=CLAN_HIT_TABLE_WIDTHS)
        self.clan_hit_table.setMinimumHeight(92)
        self.clan_hit_table.setMaximumHeight(150)
        self.clan_hit_table.setVisible(False)
        clan_layout.addWidget(self.clan_hit_table)
        self.clan_hit_hint = QLabel("")
        self.clan_hit_hint.setObjectName("EmptyHint")
        self.clan_hit_hint.setWordWrap(True)
        self.clan_hit_hint.setVisible(False)
        clan_layout.addWidget(self.clan_hit_hint)

        # 后端统一提示（profile.message，含口径声明）+ 匹配方式标注（昵称匹配可能同名误报）。
        self.clan_message_label = QLabel("")
        self.clan_message_label.setObjectName("StatsHint")
        self.clan_message_label.setWordWrap(True)
        clan_layout.addWidget(self.clan_message_label)
        self.clan_match_note = QLabel("")
        self.clan_match_note.setObjectName("WarnHint")
        self.clan_match_note.setWordWrap(True)
        self.clan_match_note.setVisible(False)
        clan_layout.addWidget(self.clan_match_note)

        # 固定口径 / 免责小字（始终展示，满足「官方只有当前快照 / 不代表军团违规 / 可能同名误报」）。
        self.clan_scope_label = QLabel(CLAN_SCOPE_NOTE)
        self.clan_scope_label.setObjectName("StatsHint")
        self.clan_scope_label.setWordWrap(True)
        clan_layout.addWidget(self.clan_scope_label)
        self.clan_notice_label = QLabel(CLAN_MATCH_NOTE_UI)
        self.clan_notice_label.setObjectName("StatsHint")
        self.clan_notice_label.setWordWrap(True)
        clan_layout.addWidget(self.clan_notice_label)

        self.clan_query_button.clicked.connect(self._on_clan_query_clicked)
        return clan_card

    # ------------------------------------------------------------ 交互
    def _on_player_stats_refresh_clicked(self) -> None:
        if self._player is not None and self.player_stats_refresh_requested is not None:
            self.player_stats_refresh_requested.emit(self._player)

    # ------------------------------------------------------------ 更新
    def set_live_mode(self, enabled: bool = True) -> None:
        """切换实时「对局中」页模式：隐藏当局战绩 / 综合战绩 / 军团档案三张无数据卡片。

        - 默认 ``False``：录像页行为与既有测试零变化；
        - 实时页构造后显式 ``set_live_mode(True)``；不改变 ``set_player()`` 现有行为。
        """
        self._live_mode = bool(enabled)
        visible = not self._live_mode
        for card in (getattr(self, "battle_card", None),
                     getattr(self, "player_stats_card", None),
                     getattr(self, "clan_card", None)):
            if card is not None:
                card.setVisible(visible)

    def clear(self) -> None:
        """清空为初始空态。"""
        self._player = None
        self._records = []
        self._recorder_team = None
        self.name_label.setText("未选择玩家")
        self.sub_label.setText("在左侧结果表中点击一行查看明细")
        self.record_title.setText("封禁记录")
        self.record_table.setRowCount(0)
        self._clear_record_source()
        self.record_hint.setText("未命中任何历史封禁记录")
        self.record_hint.setVisible(True)
        for label in self.battle_values.values():
            label.setText("—")
        self._reset_player_stats()
        self.refresh_player_stats_button.setEnabled(False)
        # T7：军团档案回到「未选择玩家」空态（切换玩家 / 清空不残留旧军团的查询结果）。
        self._clan_player = None
        self._clear_clan_profile(no_clan_id=False)
        theme.set_badge(self.match_badge, "—", "none")
        theme.set_badge(self.level_badge, "未命中", "none")

    def set_player(self, player: Any, stats_map: dict, stats_state: str, stats_message: str = "",
                   recorder_team: Any = None) -> None:
        """展示选中玩家的封禁记录与当局战绩（阵营按「绿方 = 本人队」口径）。"""
        self._player = player
        self._recorder_team = recorder_team
        if player is None:
            self.clear()
            return
        stats = self._stats_for(player, stats_map)
        self.name_label.setText(player.nickname or "（无昵称）")
        sub_parts = []
        sub_parts.append("账号 ID：%s" % (player.dbid if player.dbid else "—（partial 录像无 ID）"))
        sub_parts.append("军团：%s" % (player.clan_abbrev or "—"))
        sub_parts.append("坦克：%s" % vehicle_display(player, stats))
        sub_parts.append("阵营：%s" % team_display(getattr(player, "team", None), recorder_team))
        self.sub_label.setText("　·　".join(sub_parts))

        label_text = match_label(player)
        if label_text == "ID 确认":
            theme.set_badge(self.match_badge, label_text, "id")
        elif label_text == "仅昵称匹配":
            theme.set_badge(self.match_badge, label_text, "partial")
        elif label_text == "昵称匹配":
            theme.set_badge(self.match_badge, label_text, "nick")
        else:
            theme.set_badge(self.match_badge, "未命中", "none")
        if player.level == models.LEVEL_RED:
            theme.set_badge(self.level_badge, "红标 · %d 次封禁" % int(player.ban_count or 0), "red")
        elif player.level == models.LEVEL_YELLOW:
            theme.set_badge(self.level_badge, "黄标 · %d 次封禁" % int(player.ban_count or 0), "yellow")
        else:
            theme.set_badge(self.level_badge, "未命中", "none")

        self._fill_records(player)
        self._fill_battle(player, stats_map, stats_state)
        self._reset_player_stats()
        # 第二轮反馈：任意选中玩家都可点「刷新」（不再限制必须命中封禁名单）；
        # 未命中玩家的请求若被数据层拒绝，界面按返回的中文提示优雅展示。
        self.refresh_player_stats_button.setEnabled(True)
        # T7：军团档案随选中玩家重建（同一军团保留已加载结果，不同军团清空，partial 录像禁用）。
        self._reset_clan_profile(player)

    def _fill_records(self, player: Any) -> None:
        records = list(player.records or [])
        self._records = records
        self.record_title.setText("封禁记录（%d 条）" % len(records))
        self.record_table.setRowCount(len(records))
        for row, record in enumerate(records):
            type_label = SOURCE_TYPE_LABELS.get(
                str(record.source_type or "").lower(), str(record.source_type or "—")
            )
            tooltip = (
                "来源批次：%s\n来源类型：%s\n抓取时间：%s\n公告链接：%s"
                % (record.batch_day or "—", type_label, record.fetched_at or "—",
                   record.source_url or "—")
            )
            items = [
                _table_item(record.batch_day or "—"),
                _table_item(record.reason or "—"),
                _table_item(record.duration or "—"),
                _table_item(str(record.ban_times or 1)),
                _table_item(type_label),
            ]
            for column, item in enumerate(items):
                item.setToolTip(tooltip)
                self.record_table.setItem(row, column, item)
        self.record_hint.setText("未命中任何历史封禁记录" if not records else
                                 "共 %d 条记录，按封禁日期降序；选中一条可查看来源批次 / 公告链接 / 抓取时间"
                                 % len(records))
        self.record_hint.setVisible(True)
        if records:
            self.record_table.blockSignals(True)
            self.record_table.selectRow(0)
            self.record_table.blockSignals(False)
            self._show_record_source(0)
        else:
            self._clear_record_source()

    # ------------------------------------------------------------ F2 来源信息
    def _on_record_selected(self) -> None:
        """封禁记录表选中行变化：刷新来源明细。"""
        self._show_record_source(self.record_table.currentRow())

    def _show_record_source(self, row: int) -> None:
        """显示某条封禁记录的来源批次 / 类型 / 抓取时间 / 公告链接。"""
        if not (0 <= row < len(self._records)):
            self._clear_record_source()
            return
        record = self._records[row]
        type_label = SOURCE_TYPE_LABELS.get(
            str(record.source_type or "").lower(), str(record.source_type or "—")
        )
        self.source_values["batch"].setText(record.batch_day or "—")
        self.source_values["type"].setText(type_label)
        self.source_values["fetched"].setText(format_iso_text(record.fetched_at))
        url = record.source_url or ""
        if url:
            self.source_values["url"].setText('<a href="%s">查看来源公告</a>' % url)
            self.source_values["url"].setToolTip(url)
            self.copy_source_button.setEnabled(True)
        else:
            self.source_values["url"].setText("—")
            self.source_values["url"].setToolTip("")
            self.copy_source_button.setEnabled(False)
        self._current_source_url = url

    def _clear_record_source(self) -> None:
        """清空来源明细区。"""
        for key in ("batch", "type", "fetched", "url"):
            if key in getattr(self, "source_values", {}):
                self.source_values[key].setText("—")
                self.source_values[key].setToolTip("")
        self._current_source_url = ""
        if hasattr(self, "copy_source_button"):
            self.copy_source_button.setEnabled(False)
        if hasattr(self, "source_hint"):
            self.source_hint.setText("")

    def _copy_source_url(self) -> None:
        """复制当前记录的来源公告链接到剪贴板。"""
        url = self._current_source_url
        if not url:
            self.source_hint.setText("当前记录没有可复制的来源公告链接")
            return
        if QApplication is not None:
            QApplication.clipboard().setText(url)
        self.source_hint.setText("已复制来源公告链接：%s" % url)

    # ------------------------------------------------------------ T7 军团档案
    def _connect_theme(self) -> None:
        """主题切换（含「跟随系统」）后重刷军团状态颜色（自定义取色走 theme 动态取值）。"""
        notifier = getattr(theme, "THEME_NOTIFIER", None)
        changed = getattr(notifier, "changed", None)
        self._clan_theme_signal = changed
        if changed is None:
            return
        try:
            changed.connect(self._on_theme_changed)
        except (RuntimeError, TypeError):
            self._clan_theme_signal = None

    def _on_theme_changed(self, resolved: str = "") -> None:
        """主题切换回调：军团状态行颜色按新主题语义色重刷（深色下取亮色文字）。"""
        try:
            self._apply_clan_theme_colors()
        except RuntimeError:  # 面板已销毁
            pass

    def _apply_clan_theme_colors(self) -> None:
        """按状态语义取 theme.color(...) 给军团状态行着色（浅 / 深主题都保证可读）。"""
        label = getattr(self, "clan_status_label", None)
        if label is None or QColor is None:
            return
        role = CLAN_STATUS_COLOR_ROLES.get(getattr(self, "_clan_status_kind", "muted"), "muted")
        value = theme.color(role)
        if not value:
            label.setStyleSheet("")
            return
        try:
            label.setStyleSheet("color: %s;" % QColor(value).name())
        except (TypeError, ValueError):  # 非法色值不影响业务
            label.setStyleSheet("")

    def _set_clan_status(self, text: str, kind: str = "muted") -> None:
        """更新军团状态行文案 + 主题语义色（danger / warning / loading / hint / muted）。"""
        self._clan_status_kind = kind or "muted"
        self.clan_status_label.setText(str(text or ""))
        self._apply_clan_theme_colors()

    def is_clan_loading(self) -> bool:
        """军团档案查询是否在进行中（主窗口恢复缓存时避免覆盖 loading 文案）。"""
        return bool(getattr(self, "_clan_loading", False))

    def player_has_clan_id(self) -> bool:
        """当前选中玩家是否有可查询的军团 ID（partial 录像 / 无军团玩家为 False）。"""
        return player_clan_id(self._clan_player) is not None

    def _on_clan_query_clicked(self, _checked: bool = False) -> None:
        """点「查询 / 刷新军团档案」：只发请求信号；联网由主窗口后台线程执行（不阻塞 UI）。"""
        if self._clan_player is None or player_clan_id(self._clan_player) is None:
            return
        if self.is_clan_loading() or self.clan_profile_requested is None:
            return
        # 已展示过结果 -> 刷新（force=True 强制联网）；首次查询走缓存优先（force=False）。
        force = self._clan_profile is not None
        self.clan_profile_requested.emit(self._clan_player, bool(force))

    def set_clan_loading(self, refresh: bool = False) -> None:
        """军团档案查询中：禁用按钮 + loading 文案（防重复点击）。"""
        self._clan_loading = True
        if self.player_has_clan_id():
            self.clan_query_button.setEnabled(False)
        self.clan_query_button.setText(
            CLAN_REFRESH_LOADING_TEXT if refresh else CLAN_QUERY_LOADING_TEXT
        )
        self._set_clan_status(
            "正在查询军团档案（只读联网，通常 1-10 秒；不阻塞其它操作）…", "loading"
        )

    def show_clan_profile(self, profile: Any) -> None:
        """展示 ``ClanProfile``（ok / cached / stale 有数据；error / empty / invalid 只有原因）。"""
        if profile is None:
            self.show_clan_profile_error("军团档案查询返回空结果")
            return
        self._clan_loading = False
        self._clan_profile = profile
        status = str(getattr(profile, "status", "") or "")
        has_data = status in CLAN_DATA_STATUSES
        if has_data:
            self._fill_clan_values(profile)
            self._fill_clan_hit_members(profile)
        else:
            for label in self.clan_values.values():
                label.setText("—")
            self._update_clan_abbrev_value()
            self.clan_hit_table.setRowCount(0)
            self.clan_hit_table.setVisible(False)
            self.clan_hit_hint.setText("")
            self.clan_hit_hint.setVisible(False)
        self.clan_message_label.setText(str(getattr(profile, "message", "") or ""))
        self._fill_clan_match_note(profile, has_data)
        self._set_clan_status(
            self._clan_status_text(profile, has_data), self._clan_status_kind_for(profile)
        )
        if self.player_has_clan_id():
            self.clan_query_button.setEnabled(True)
            self.clan_query_button.setText(
                CLAN_REFRESH_BUTTON_TEXT if has_data else CLAN_QUERY_BUTTON_TEXT
            )
        else:
            self.clan_query_button.setEnabled(False)
            self.clan_query_button.setText(CLAN_QUERY_BUTTON_TEXT)

    def show_clan_profile_error(self, message: str) -> None:
        """后台线程异常 / 空结果等意外失败的降级展示（不弹模态框，按钮恢复可用）。"""
        self._clan_loading = False
        self.clan_hit_hint.setText("")
        self.clan_hit_hint.setVisible(False)
        self.clan_match_note.setText("")
        self.clan_match_note.setVisible(False)
        text = str(message or "").strip() or "军团档案查询失败（接口异常）"
        self._set_clan_status("查询失败：%s" % text, "danger")
        if self.player_has_clan_id():
            self.clan_query_button.setEnabled(True)
            self.clan_query_button.setText(
                CLAN_REFRESH_BUTTON_TEXT if self._clan_profile is not None
                else CLAN_QUERY_BUTTON_TEXT
            )
        else:
            self.clan_query_button.setEnabled(False)

    def _reset_clan_profile(self, player: Any) -> None:
        """选中玩家变化时刷新军团卡片；同一军团保留已加载结果（避免明细重刷丢结果）。"""
        new_id = player_clan_id(player)
        old_id = player_clan_id(self._clan_player)
        self._clan_player = player
        if new_id is None:
            self._clear_clan_profile(no_clan_id=True)
            return
        if new_id == old_id:
            # 同一军团（含同一玩家的明细重复刷新）：保留 loading / 已展示数据。
            if self._clan_profile is None and not self._clan_loading:
                self._update_clan_abbrev_value()
            return
        self._clear_clan_profile(no_clan_id=False)

    def _clear_clan_profile(self, no_clan_id: bool = False) -> None:
        """清空军团卡片（切换玩家 / 关闭 / partial 无 ID 时调用，不残留旧数据）。"""
        self._clan_profile = None
        self._clan_loading = False
        for label in self.clan_values.values():
            label.setText("—")
        self.clan_hit_table.setRowCount(0)
        self.clan_hit_table.setVisible(False)
        self.clan_hit_hint.setText("")
        self.clan_hit_hint.setVisible(False)
        self.clan_message_label.setText("")
        self.clan_match_note.setText("")
        self.clan_match_note.setVisible(False)
        if no_clan_id:
            self.clan_query_button.setEnabled(False)
            self.clan_query_button.setText(CLAN_QUERY_BUTTON_TEXT)
            self._set_clan_status(CLAN_NO_ID_HINT, "warning")
            return
        self.clan_query_button.setText(CLAN_QUERY_BUTTON_TEXT)
        if self._clan_player is None:
            self.clan_query_button.setEnabled(False)
            self._set_clan_status(CLAN_NO_PLAYER_HINT, "hint")
            return
        self._update_clan_abbrev_value()
        self.clan_query_button.setEnabled(True)
        self._set_clan_status(CLAN_SELECTED_HINT, "hint")

    def _update_clan_abbrev_value(self) -> None:
        """未查询前：军团缩写先用录像里的缩写占位（不据此猜测军团 ID）。"""
        abbrev = str(getattr(self._clan_player, "clan_abbrev", "") or "")
        self.clan_values["tag"].setText(abbrev or "—")

    def _fill_clan_values(self, profile: Any) -> None:
        """填充军团名 / 缩写 / 成员数 / 数据时间 / 历史命中 / 其中永久封禁。"""
        name = str(getattr(profile, "name", "") or "")
        tag = str(getattr(profile, "tag", "") or "")
        if not tag:
            tag = str(getattr(self._clan_player, "clan_abbrev", "") or "")
        members = int(getattr(profile, "members_count", 0) or 0)
        hits = int(getattr(profile, "hits", 0) or 0)
        permanent = int(getattr(profile, "permanent_hits", 0) or 0)
        hit_text = "%d 人" % hits
        rate_text = str(getattr(profile, "hit_rate_text", "") or "")
        if rate_text and rate_text != "—":
            hit_text += " · 命中率 %s" % rate_text
        self.clan_values["name"].setText(name or "—")
        self.clan_values["tag"].setText(tag or "—")
        self.clan_values["members"].setText("%d 人" % members if members else "—")
        self.clan_values["hits"].setText(hit_text)
        self.clan_values["permanent"].setText("%d 人" % permanent)
        self.clan_values["fetched"].setText(
            format_iso_text(getattr(profile, "fetched_at", "")) or "—"
        )

    def _fill_clan_hit_members(self, profile: Any) -> None:
        """渲染命中成员明细（昵称 / 角色 / 封禁次数 / 永久 / 最近日期 / 匹配方式）。"""
        hit_members = list(getattr(profile, "hit_members", []) or [])
        table = self.clan_hit_table
        table.setRowCount(len(hit_members))
        for row, member in enumerate(hit_members):
            match_type = str(getattr(member, "match_type", "") or "")
            match_label = CLAN_MATCH_TYPE_LABELS.get(match_type, "—")
            account_id = getattr(member, "account_id", None)
            tooltip = "账号 ID：%s\n匹配方式：%s" % (
                account_id if account_id else "—",
                "昵称匹配（同名不同人存在误报可能）" if match_type == models.MATCH_TYPE_NICKNAME
                else "账号 ID 精确匹配")
            cells = [
                str(getattr(member, "account_name", "") or "—"),
                str(getattr(member, "role_label", "") or "—"),
                str(int(getattr(member, "ban_count", 0) or 0)),
                str(int(getattr(member, "permanent_count", 0) or 0)),
                str(getattr(member, "latest_ban_day", "") or "—"),
                match_label,
            ]
            for column, text in enumerate(cells):
                item = _table_item(text)
                item.setToolTip(tooltip)
                table.setItem(row, column, item)
        table.setVisible(bool(hit_members))
        self.clan_hit_hint.setVisible(not hit_members)
        self.clan_hit_hint.setText(
            "" if hit_members else "本次未发现命中成员：当前成员个人历史上均未上过封禁名单"
        )

    def _fill_clan_match_note(self, profile: Any, has_data: bool) -> None:
        """命中方式标注：昵称匹配可能同名误报（matched_by 计数）。"""
        if not has_data:
            self.clan_match_note.setText("")
            self.clan_match_note.setVisible(False)
            return
        matched = dict(getattr(profile, "matched_by", {}) or {})
        id_count = int(matched.get(models.MATCH_TYPE_ID, 0) or 0)
        nick_count = int(matched.get(models.MATCH_TYPE_NICKNAME, 0) or 0)
        if not (id_count or nick_count):
            self.clan_match_note.setText("")
            self.clan_match_note.setVisible(False)
            return
        parts = []
        if id_count:
            parts.append("账号 ID 精确匹配 %d 人" % id_count)
        if nick_count:
            parts.append("仅昵称匹配 %d 人（可能同名误报）" % nick_count)
        self.clan_match_note.setText("命中成员匹配方式：" + " / ".join(parts))
        self.clan_match_note.setVisible(True)

    @staticmethod
    def _clan_status_text(profile: Any, has_data: bool) -> str:
        """军团档案状态行文案（成功 / 缓存 / 过期降级 / 失败 / 空态，含中文原因）。"""
        status = str(getattr(profile, "status", "") or "")
        error = str(getattr(profile, "error", "") or "")
        fetched = format_iso_text(getattr(profile, "fetched_at", ""))
        if status == "ok":
            return "已从官方公开 API 获取最新成员快照（只读 GET）"
        if status == "cached":
            ttl = float(getattr(profile, "ttl_hours", 24.0) or 0.0) or 24.0
            return ("命中本地缓存（%.0f 小时内有效，本次未联网）；"
                    "如需最新请点「刷新军团档案」" % ttl)
        if status == "stale":
            return ("接口失败，已降级展示过期缓存（数据时间 %s）；原因：%s"
                    % (fetched, error or "接口不可用"))
        if status == "error":
            return "查询失败（无可用缓存）：%s" % (error or "接口不可用")
        if status == "invalid":
            return "无法查询：%s" % (error or "军团 ID 非法")
        if status == "empty":
            return "暂无军团档案数据：%s" % (error or "接口无数据")
        return "军团档案查询完成"

    @staticmethod
    def _clan_status_kind_for(profile: Any) -> str:
        """状态 -> 主题语义色类别（stale 用 warning、error 用 danger、其余 muted）。"""
        status = str(getattr(profile, "status", "") or "")
        if status == "stale":
            return "warning"
        if status == "error":
            return "danger"
        if status == "invalid":
            return "warning"
        return "muted"

    def _stats_for(self, player: Any, stats_map: dict) -> Any:
        """按 dbid 优先、昵称兜底取某玩家的当局战绩对象。"""
        dbid = getattr(player, "dbid", None)
        stats = stats_map.get(("id", int(dbid))) if dbid is not None else None
        if stats is None and getattr(player, "nickname", None):
            stats = stats_map.get(("nick", player.nickname))
        return stats

    @staticmethod
    def _stat_value(stats: Any, name: str) -> Any:
        """取当局战绩字段（dataclass / dict 均可）；缺失返回 None。"""
        if stats is None:
            return None
        if isinstance(stats, dict):
            return stats.get(name)
        return getattr(stats, name, None)

    def _fill_battle(self, player: Any, stats_map: dict, stats_state: str) -> None:
        """当局战绩：按盒子字段顺序填充；缺失显示「—」，加载中显示「…」。"""
        stats = self._stats_for(player, stats_map)
        placeholder = "…" if stats_state == "loading" else "—"
        for key, _label in BATTLE_FIELDS:
            if key == "tank":
                # 坦克始终显示车名（盒子 tank_title 优先，其次 game_names 兜底）。
                self.battle_values["tank"].setText(vehicle_display(player, stats))
                continue
            if stats is None:
                self.battle_values[key].setText(placeholder)
                continue
            value = self._stat_value(stats, key)
            if key == "combat":
                self.battle_values[key].setText(format_combat_int(value))
            else:
                self.battle_values[key].setText(self._fmt_plain(value))

    # ------------------------------------------------------------ 综合战绩
    def _reset_player_stats(self) -> None:
        """综合战绩区回到「未查询」空态（不发请求）。"""
        for label in self.player_values.values():
            label.setText("—")
        self.player_stats_meta.setText("")

    def set_player_stats_loading(self, refresh: bool = False) -> None:
        """综合战绩请求中（手动查看 / 强制刷新时调用）。"""
        for label in self.player_values.values():
            label.setText("…")
        if refresh:
            self.player_stats_meta.setText("正在刷新综合战绩（force_refresh=True，忽略当日缓存）…")
        else:
            self.player_stats_meta.setText("正在读取综合战绩（缓存优先）…")

    def show_player_stats(self, result: Any, from_cache: bool = False) -> None:
        """展示综合战绩结果（PlayerStatsResult）；含数据更新时间 / 缓存时间。"""
        if result is None or not getattr(result, "available", False):
            self._reset_player_stats()
            message = getattr(result, "message", "") if result is not None else ""
            if message:
                self.player_stats_meta.setText(message)
            return
        stats = result.stats
        self.player_values["combat_power"].setText(self._fmt(getattr(stats, "combat_power", None)))
        win_rate = getattr(stats, "win_rate", None)
        self.player_values["win_rate"].setText("%.1f%%" % float(win_rate) if win_rate is not None else "—")
        self.player_values["avg_damage"].setText(self._fmt(getattr(stats, "avg_damage", None)))
        self.player_values["battles_hint"].setText(self._fmt(getattr(stats, "battles_hint", None)))
        meta_parts = []
        update_time = format_iso_text(getattr(stats, "update_time", None))
        fetched_at = format_iso_text(getattr(stats, "fetched_at", None))
        if update_time and update_time != "—":
            meta_parts.append("数据更新时间：%s" % update_time)
        if from_cache:
            # 选中玩家只读缓存展示：标注缓存时间并提示手动刷新（不发请求）。
            if fetched_at and fetched_at != "—":
                meta_parts.append("缓存于 %s（点刷新更新）" % fetched_at)
        elif fetched_at and fetched_at != "—":
            meta_parts.append("缓存时间：%s" % fetched_at)
        message = getattr(result, "message", "") or ""
        if "缓存" in message and not from_cache:
            meta_parts.append("缓存命中")
        self.player_stats_meta.setText(" ｜ ".join(meta_parts))

    def _fmt(self, value: Any) -> str:
        if value is None:
            return "—"
        try:
            number = float(value)
        except (TypeError, ValueError):
            return str(value)
        if abs(number - round(number)) < 0.05:
            return "{:,}".format(int(round(number)))
        return "{:,.1f}".format(number)

    def _fmt_plain(self, value: Any) -> str:
        """紧凑数字（不加千分位，贴近盒子原始展示）；None -> —。"""
        if value is None:
            return "—"
        try:
            number = float(value)
        except (TypeError, ValueError):
            return str(value)
        if abs(number - round(number)) < 0.05:
            return str(int(round(number)))
        return "%.1f" % number


class DataStatusDialog(QDialog):
    """名单库状态页：批次数 / 条数 / 更新时间 / wgid 覆盖 / 缺失批次 / 上次检查时间。

    同时承载 M6 数据管理入口：打开数据目录 / 打开日志目录 / 清空名单库 / 重建名单库。
    """

    clear_requested = Signal() if Signal is not None else None
    rebuild_requested = Signal() if Signal is not None else None
    open_data_dir_requested = Signal() if Signal is not None else None
    open_log_dir_requested = Signal() if Signal is not None else None

    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("名单库状态")
        self.resize(1000, 640)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel("名单库状态")
        title.setObjectName("SectionTitle")
        layout.addWidget(title)
        self.summary_label = QLabel("—")
        self.summary_label.setObjectName("SubTitle")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(24)
        self.grid.setVerticalSpacing(8)
        self.values = {}
        fields = [
            ("batch_count", "批次数"),
            ("record_count", "库内条数"),
            ("official", "官方源（物理行）"),
            ("range", "覆盖区间"),
            ("latest", "最新批次"),
            ("wgid", "wgid 覆盖"),
            ("missing", "缺失批次"),
            ("last_check", "上次检查"),
            ("last_update", "上次更新"),
            ("replays", "录像索引"),
        ]
        for index, (key, label) in enumerate(fields):
            name_label = QLabel(label)
            name_label.setObjectName("FieldName")
            value_label = QLabel("—")
            value_label.setObjectName("MetaValue")
            self.values[key] = value_label
            row = index // 4
            column = (index % 4) * 2
            self.grid.addWidget(name_label, row, column)
            self.grid.addWidget(value_label, row, column + 1)
        layout.addLayout(self.grid)

        self.official_note_label = QLabel("")
        self.official_note_label.setObjectName("MetaHint")
        self.official_note_label.setWordWrap(True)
        layout.addWidget(self.official_note_label)

        self.db_label = QLabel("")
        self.db_label.setObjectName("MetaHint")
        self.db_label.setWordWrap(True)
        layout.addWidget(self.db_label)

        # v0.2：本机环境（游戏目录 / 录像目录 / 我的账号 / 最近对局）
        env_title = QLabel("本机环境")
        env_title.setObjectName("SectionTitle")
        layout.addWidget(env_title)
        env_grid = QGridLayout()
        env_grid.setHorizontalSpacing(24)
        env_grid.setVerticalSpacing(6)
        self.env_values = {}
        env_fields = [
            ("game", "游戏目录"),
            ("game_source", "游戏目录来源"),
            ("replay", "录像目录"),
            ("account", "我的账号"),
            ("last_battle", "最近对局"),
        ]
        for index, (key, label) in enumerate(env_fields):
            name_label = QLabel(label)
            name_label.setObjectName("FieldName")
            value_label = QLabel("—")
            value_label.setObjectName("MetaValue")
            value_label.setWordWrap(True)
            self.env_values[key] = value_label
            row = index // 3
            column = (index % 3) * 2
            env_grid.addWidget(name_label, row, column)
            env_grid.addWidget(value_label, row, column + 1)
        layout.addLayout(env_grid)
        self.env_hint = QLabel("")
        self.env_hint.setObjectName("StatsHint")
        self.env_hint.setWordWrap(True)
        layout.addWidget(self.env_hint)

        self.batch_table = _plain_table(["批次日", "来源", "记录数", "带 wgid 记录"])
        self.batch_table.horizontalHeader().setStretchLastSection(False)
        for index in range(4):
            self.batch_table.horizontalHeader().setSectionResizeMode(
                index, QHeaderView.ResizeMode.Stretch
            )
        layout.addWidget(self.batch_table, 1)

        self.message_label = QLabel("数据来源：官方公开名单归档（本地 SQLite）；历史封禁不代表当前违规。")
        self.message_label.setObjectName("StatsHint")
        self.message_label.setWordWrap(True)
        layout.addWidget(self.message_label)

        self.action_label = QLabel("")
        self.action_label.setObjectName("LoadingHint")
        self.action_label.setWordWrap(True)
        layout.addWidget(self.action_label)

        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        self.open_data_button = QPushButton("打开数据目录")
        self.open_log_button = QPushButton("打开日志目录")
        self.clear_button = QPushButton("清空名单库")
        self.clear_button.setObjectName("Danger")
        self.rebuild_button = QPushButton("重建名单库")
        self.rebuild_button.setObjectName("Primary")
        self.close_button = QPushButton("关闭")
        for button in (self.open_data_button, self.open_log_button, self.clear_button,
                       self.rebuild_button):
            button_row.addWidget(button)
        button_row.addStretch(1)
        button_row.addWidget(self.close_button)
        layout.addLayout(button_row)

        self.open_data_button.clicked.connect(self._emit_open_data)
        self.open_log_button.clicked.connect(self._emit_open_log)
        self.clear_button.clicked.connect(self._emit_clear)
        self.rebuild_button.clicked.connect(self._emit_rebuild)
        self.close_button.clicked.connect(self.accept)

    # ------------------------------------------------------------ 信号
    def _emit_open_data(self) -> None:
        if self.open_data_dir_requested is not None:
            self.open_data_dir_requested.emit()

    def _emit_open_log(self) -> None:
        if self.open_log_dir_requested is not None:
            self.open_log_dir_requested.emit()

    def _emit_clear(self) -> None:
        if self.clear_requested is not None:
            self.clear_requested.emit()

    def _emit_rebuild(self) -> None:
        if self.rebuild_requested is not None:
            self.rebuild_requested.emit()

    # ------------------------------------------------------------ 状态填充
    def set_status(self, status: Any) -> None:
        """填充状态数据（AppService.get_data_status 返回值）。"""
        self.summary_label.setText(getattr(status, "message", "—"))
        self.values["batch_count"].setText(str(getattr(status, "batch_count", 0)))
        record_text = getattr(status, "record_count_text", None)
        self.values["record_count"].setText(
            record_text if record_text else "{:,}".format(int(getattr(status, "record_count", 0)))
        )
        official_count = int(getattr(status, "official_record_count", 0) or 0)
        self.values["official"].setText("{:,} 条".format(official_count) if official_count else "—")
        self.values["range"].setText("%s ~ %s" % (
            getattr(status, "first_batch_day", "") or "—", getattr(status, "latest_batch_day", "") or "—"))
        self.values["latest"].setText(getattr(status, "latest_batch_day", "") or "—")
        self.values["wgid"].setText(getattr(status, "wgid_coverage_text", "—"))
        self.values["missing"].setText(getattr(status, "missing_text", "无"))
        self.values["last_check"].setText(format_iso_text(getattr(status, "last_check_at", "")))
        self.values["last_update"].setText(format_iso_text(getattr(status, "last_update_at", "")))
        replay_count = int(getattr(status, "replay_index_count", 0) or 0)
        self.values["replays"].setText("{:,} 个".format(replay_count) if replay_count else "—")
        official_note = getattr(status, "official_note", "")
        self.official_note_label.setText(("口径说明：%s。" % official_note) if official_note else "")
        self.db_label.setText("数据库：%s" % (getattr(status, "db_path", "") or "—"))
        batches = list(getattr(status, "batches", []) or [])
        self.batch_table.setRowCount(len(batches))
        for row, batch in enumerate(batches):
            self.batch_table.setItem(row, 0, _table_item(batch.get("batch_day", "—")))
            self.batch_table.setItem(row, 1, _table_item(str(batch.get("source_type", "")).upper()))
            self.batch_table.setItem(row, 2, _table_item("{:,}".format(int(batch.get("records", 0))),
                                                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
            self.batch_table.setItem(row, 3, _table_item("{:,}".format(int(batch.get("wgid_records", 0))),
                                                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))

    def set_action_message(self, text: str) -> None:
        """显示数据管理操作进度 / 结果。"""
        self.action_label.setText(text)

    def set_environment(self, env: Any) -> None:
        """填充「本机环境」区（v0.2 自动探测结果）。"""
        if env is None:
            for label in self.env_values.values():
                label.setText("—")
            self.env_hint.setText("")
            return
        self.env_values["game"].setText(getattr(env, "game_dir_text", "—"))
        self.env_values["game_source"].setText(getattr(env, "game_dir_source", "") or "—")
        self.env_values["replay"].setText(str(getattr(env, "replay_dir", "") or "—"))
        self.env_values["account"].setText(getattr(env, "account_text", "—"))
        self.env_values["last_battle"].setText(format_iso_text(getattr(env, "last_battle_time", "")))
        self.env_hint.setText(getattr(env, "message", "") or "")

    def set_actions_enabled(self, enabled: bool) -> None:
        """数据管理操作执行期间禁用按钮。"""
        self.clear_button.setEnabled(enabled)
        self.rebuild_button.setEnabled(enabled)
        self.open_data_button.setEnabled(enabled)
        self.open_log_button.setEnabled(enabled)


# ---------------------------------------------------------------- 首次使用流程弹窗
class _FirstRunDialogBase(QDialog):
    """首次使用流程的自绘弹窗基类（QDialog + 项目 theme 样式）。

    硬要求（用户 2026-11-19 拍板）：
    - **软件内自绘弹窗**：QDialog + 项目 theme 配色，不用 QMessageBox / 系统级消息框；
    - **无提示音**：不调用 ``QApplication.beep()``，也不依赖任何系统警告声；
    - 模态、相对主窗口居中；关闭窗口等同「暂不开始」。
    """

    def __init__(self, parent: Any = None, title: str = "", heading: str = "",
                 body: str = "", primary_text: str = "继续",
                 secondary_text: str = "暂不开始", consent_text: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(640)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 20)
        layout.setSpacing(12)
        self.heading_label = QLabel(heading)
        self.heading_label.setObjectName("SectionTitle")
        self.heading_label.setWordWrap(True)
        layout.addWidget(self.heading_label)
        self.body_label = QLabel(body)
        self.body_label.setObjectName("MetaHint")
        self.body_label.setWordWrap(True)
        layout.addWidget(self.body_label)
        self.error_label = QLabel("")
        self.error_label.setObjectName("LoadingHint")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)
        if consent_text:
            self.consent_label = QLabel(consent_text)
            self.consent_label.setObjectName("StatsHint")
            self.consent_label.setWordWrap(True)
            layout.addWidget(self.consent_label)
        else:
            self.consent_label = None
        button_row = QHBoxLayout()
        button_row.setSpacing(10)
        button_row.addStretch(1)
        self.secondary_button = QPushButton(secondary_text)
        self.secondary_button.setObjectName("Ghost")
        self.secondary_button.clicked.connect(self.reject)
        button_row.addWidget(self.secondary_button)
        self.primary_button = QPushButton(primary_text)
        self.primary_button.setObjectName("Primary")
        self.primary_button.setDefault(True)
        self.primary_button.clicked.connect(self.accept)
        button_row.addWidget(self.primary_button)
        layout.addLayout(button_row)

    def set_error(self, message: str) -> None:
        """显示失败原因（首次使用更新失败后重试弹窗用；无系统提示音）。

        消息若已带「更新失败：」/「更新名单失败：」前缀则不再重复加前缀，
        避免出现「更新失败：更新名单失败：…」双前缀。
        """
        text = str(message or "").strip()
        if text and not (text.startswith("更新失败：")
                         or text.startswith("更新名单失败：")):
            text = "更新失败：%s" % text
        self.error_label.setText(text)
        self.error_label.setVisible(bool(text))

    def _center_on_parent(self) -> None:
        """相对主窗口居中（失败时不影响弹窗显示）。"""
        parent = self.parentWidget()
        if parent is None:
            return
        try:
            geometry = parent.frameGeometry()
            self.adjustSize()
            self.move(geometry.center() - self.rect().center())
        except Exception:  # noqa: BLE001
            pass

    def exec_centered(self) -> int:
        """模态显示（居中；返回值同 QDialog.exec：1=Accepted / 0=Rejected）。"""
        self._center_on_parent()
        return int(self.exec())


class FirstRunScanDialog(_FirstRunDialogBase):
    """首次使用弹窗①：用途/本地数据/免责声明 + 开始扫描录像（点击即视为同意使用）。"""

    def __init__(self, parent: Any = None) -> None:
        super().__init__(
            parent,
            title="首次使用 · 开始扫描录像",
            heading="欢迎使用坦克世界封号案底查询工具",
            body=(
                "本软件全本地运行：扫描本机 .wotreplay 录像并与官方历史封禁名单比对，"
                "不上传任何数据、无遥测、不联网查询玩家。\n\n"
                "历史封禁记录 ≠ 当前违规 / 当前开挂，仅供个人自查与观战复盘；"
                "严禁用于挂人、网络暴力、骚扰或任何处罚依据。\n\n"
                "首次使用需要先扫描录像建立索引（本机约 12,851 个录像，"
                "冷启动约 1–3 分钟，期间可随时取消）。"
            ),
            primary_text="开始扫描录像",
            secondary_text="暂不开始",
            consent_text="点击「开始扫描录像」即表示你已阅读并同意使用本软件。",
        )
        self.dialog_kind = "first_run_scan"


class FirstRunUpdateDialog(_FirstRunDialogBase):
    """首次使用弹窗②：说明下载 360 官方公开封禁名单（只读低频）+ 开始更新名单。"""

    def __init__(self, parent: Any = None, error_message: str = "") -> None:
        super().__init__(
            parent,
            title="首次使用 · 下载官方封禁名单",
            heading="名单库为空：需要下载 360 官方公开封禁名单",
            body=(
                "将从 360 官方公开接口只读、低频下载历史封禁名单（约 5–6 分钟）；"
                "遇官方风控（403/412/429/503）会立即中止并给出中文提示，不绕过风控。\n\n"
                "名单数据只保存在本机，不上传、不导出；历史记录不代表当前违规，"
                "非官方处罚依据。"
            ),
            primary_text="开始更新名单",
            secondary_text="稍后再说",
            consent_text="下载完成前请保持网络畅通；更新期间可点「取消」中止。",
        )
        self.dialog_kind = "first_run_update"
        if error_message:
            self.set_error(error_message)


def main(argv: list) -> int:
    """自检：打印组件类信息（不创建 QApplication）。"""
    import time

    start = time.time()
    base_path = "."
    print("[1/2] 界面组件自检（base_path=%r）：PlayerDetailPanel / DataStatusDialog" % base_path)
    print("      免责声明=%s" % theme.DISCLAIMER_TEXT[:30])
    print("[2/2] 组件自检完成，耗时 %.2f 秒" % (time.time() - start))
    return 0


if __name__ == "__main__":
    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main(sys.argv[1:]))
