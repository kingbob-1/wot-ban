# -*- coding: utf-8 -*-
"""T5 昵称查询窗口 GUI 测试：非模态入口 + 分组结果 + 复制 + 空态 + 主题联动。

覆盖（对齐 task-5 rev4）
-----------------------
1. 结果表列契约 / 展示辅助（时长归一化、账号 ID 占位、组头文案）；
2. 真实 AppService 契约链路（内存/临时库）：按昵称检索 → 组头分组 + 逐条记录展示，
   标注「昵称匹配可能同名不同人」，状态行含命中计数；
3. 复制：复制昵称 / 复制整行 / Ctrl+C；
4. 空态：初始提示、空关键词本地校验、未命中、mock 演示模式、名单库为空；
5. 错误：ServiceError 中文提示回填、查询按钮恢复可用；
6. 分页：truncated 时「加载更多」按 offset 追加；
7. 主窗口集成：顶栏「查昵称」打开非模态窗口（单实例复用），关闭后主界面
   当前录像 / 结果表 / 选中行状态不变；
8. 主题联动：深色下实际渲染像素对比度可读（无黑底黑字）、主题切换后组头行重渲染。

运行：``pytest tests/test_gui_search.py -q``（offscreen，不弹窗）。
"""
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from src import models  # noqa: E402
from src.app.service import AppService, ServiceError  # noqa: E402
from src.config import Config, load_config  # noqa: E402
from src.store import db  # noqa: E402
from src.ui import theme  # noqa: E402
from src.ui.ban_search import (  # noqa: E402
    SAME_NAME_NOTICE,
    SEARCH_COLUMNS,
    BanSearchDialog,
    display_duration,
    display_wgid,
    group_row_text,
    record_row_cells,
)

TARGET_WINDOW_WIDTH = 1920
TARGET_WINDOW_HEIGHT = 1080
SOURCE_URL_TEMPLATE = "https://profile.wg.360.cn/wstop/down?day=%s"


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


def wait_dialog_idle(dialog, app, timeout_s: float = 20.0) -> bool:
    """等待窗口内查询 / 名单库状态两个后台 worker 结束。"""
    return wait_until(
        app,
        lambda: not dialog.is_searching() and dialog._status_worker is None,
        timeout_s=timeout_s,
    )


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
def make_record(batch_day: str, nickname: str, duration: str = "7天",
                wgid=None, reason: str = "违规使用脚本") -> models.BanRecord:
    """构造一条封禁记录。"""
    return models.BanRecord(
        batch_day=batch_day, nickname=nickname, reason=reason, duration=duration,
        wgid=wgid, source_url=SOURCE_URL_TEMPLATE % batch_day,
    )


def make_hit(nickname: str, records: list, wgid=None,
             match_mode: str = models.BAN_SEARCH_MODE_EXACT) -> models.BanPlayerHit:
    """按记录集合构造一个昵称分组。"""
    days = [str(record.batch_day) for record in records if record.batch_day]
    durations = [display_duration(record.duration) for record in records]
    return models.BanPlayerHit(
        nickname=nickname,
        matched_nickname=nickname,
        wgid=wgid,
        record_count=len(records),
        first_batch_day=min(days) if days else None,
        latest_batch_day=max(days) if days else None,
        durations=durations,
        match_mode=match_mode,
        records=records,
    )


def make_result(players: list, keyword: str = "", total_players=None, total_records=None,
                truncated: bool = False, message: str = "", mock: bool = False,
                elapsed_ms: float = 12.5) -> models.BanSearchResult:
    """构造 BanSearchResult（契约字段齐全）。"""
    total_players = len(players) if total_players is None else int(total_players)
    total_records = (sum(len(player.records) for player in players)
                     if total_records is None else int(total_records))
    return models.BanSearchResult(
        keyword=keyword, players=players, total_players=total_players,
        total_records=total_records, message=message, mock=mock,
        truncated=truncated, elapsed_ms=elapsed_ms,
    )


def insert_bans(db_path: Path, rows: list) -> None:
    """往临时库插入名单行（rows = (batch_day, nickname, duration[, wgid])）。"""
    conn = db.connect(db_path)
    try:
        payload = []
        for item in rows:
            batch_day, nickname, duration = item[0], item[1], item[2]
            wgid = item[3] if len(item) > 3 else None
            payload.append((batch_day, SOURCE_URL_TEMPLATE % batch_day, nickname,
                            "违规使用脚本", duration, wgid))
        conn.executemany(
            "INSERT OR IGNORE INTO bans(batch_day, source_type, source_url, nickname, reason, "
            "duration, ban_times, wgid) VALUES(?, 'csv', ?, ?, ?, ?, 1, ?)",
            payload,
        )
        conn.commit()
    finally:
        conn.close()


def make_real_search_service(tmp_path: Path, rows: list) -> AppService:
    """临时库 + 真实 AppService（走 task-2 的 search_bans 契约）。"""
    cfg = Config(project_root=PROJECT_ROOT, db_path=tmp_path / "gui-search.db")
    insert_bans(cfg.db_path, rows)
    return AppService(cfg=cfg)


SEARCH_ROWS = [
    # exact 组：3 条历史记录（验证组头 + 记录按日期降序展开）
    ("2020-08-14", "幽灵猎手", "7天"),
    ("2022-05-01", "幽灵猎手", "7天"),
    ("2026-11-06", "幽灵猎手", "永久", 1000000006),
    # prefix 组
    ("2026-10-21", "幽灵猎手2号", "永久"),
    ("2024-03-27", "幽灵猎手2号", "30天"),
    # 不相关
    ("2026-11-06", "普通玩家", "7天"),
]


# ---------------------------------------------------------------- 假服务（契约替身）
class _FakeSearchService:
    """契约替身：只实现 UI 需要的 ``search_bans`` / ``get_data_status``。"""

    def __init__(self, results=None, error=None, status=None) -> None:
        self.results = list(results or [])
        self.error = error
        self.status = status or SimpleNamespace(available=True, record_count=322806,
                                                batch_count=114)
        self.calls: list = []

    def search_bans(self, keyword, limit=None, offset=0):
        self.calls.append({"keyword": keyword, "limit": limit, "offset": offset})
        if self.error is not None:
            raise self.error
        if not self.results:
            return make_result([], keyword=str(keyword))
        index = min(len(self.calls) - 1, len(self.results) - 1)
        return self.results[index]

    def get_data_status(self):
        return self.status

    def dispose(self):
        return None


def open_search_dialog(service, qapp, title_query: str = "") -> BanSearchDialog:
    """创建并显示查询窗口，等名单库状态读取完成后返回。"""
    dialog = BanSearchDialog(service)
    dialog.resize(1280, 800)
    dialog.show()
    qapp.processEvents()
    wait_dialog_idle(dialog, qapp, timeout_s=10.0)
    if title_query:
        dialog.input_edit.setText(title_query)
        dialog.start_search()
        wait_dialog_idle(dialog, qapp)
    return dialog


def close_search_dialog(dialog) -> None:
    """关闭窗口并等待后台线程退出（避免 QThread 析构崩溃 / 跨用例对象残留）。"""
    dialog.shutdown()
    dialog.close()
    dialog.deleteLater()
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


# ---------------------------------------------------------------- 1) 展示辅助
def test_search_columns_and_display_helpers():
    """列契约与展示辅助：时长乱码归一化、账号 ID 占位、组头文案、Tab 整行。"""
    assert SEARCH_COLUMNS == ("昵称", "账号 ID", "批次日期", "原因", "时长", "来源")
    assert display_duration("姘镐箙") == "永久"
    assert display_duration("7天") == "7天"
    assert display_duration(None) == "—"
    assert display_wgid(None) == "—"
    assert display_wgid(1000000006) == "1000000006"

    records = [make_record("2026-11-06", "测试玩家", duration="姘镐箙", wgid=1000000006),
               make_record("2022-01-01", "测试玩家", duration="7天")]
    hit = make_hit("测试玩家", records, wgid=1000000006)
    text = group_row_text(hit)
    assert "测试玩家" in text and "2 条封禁记录" in text and "2026-11-06" in text
    cells = record_row_cells(hit, records[0])
    assert len(cells) == len(SEARCH_COLUMNS)
    assert cells[1] == "1000000006" and cells[4] == "永久" and cells[5].startswith("https://")


# ---------------------------------------------------------------- 2) 真实契约链路
def test_search_dialog_grouped_records_with_real_service(qapp, tmp_path):
    """真实 AppService：查询 → 组头分组 + 记录逐条展示 + 同名提示 + 命中计数。"""
    service = make_real_search_service(tmp_path, SEARCH_ROWS)
    dialog = None
    try:
        dialog = open_search_dialog(service, qapp, title_query="幽灵猎手")
        assert dialog.stack.currentIndex() == 1, "有结果时应显示结果表"
        table = dialog.table
        # 2 个昵称分组（exact 3 条 + prefix 2 条）+ 5 条记录 = 7 行
        assert table.rowCount() == 7, table.rowCount()
        assert table.columnCount() == len(SEARCH_COLUMNS)
        assert [table.horizontalHeaderItem(i).text() for i in range(len(SEARCH_COLUMNS))] == \
            list(SEARCH_COLUMNS)
        # 组头行跨列合并 + 文案含昵称 / 记录数 / 最近批次
        assert table.columnSpan(0, 0) == len(SEARCH_COLUMNS)
        group_text = table.item(0, 0).text()
        assert "幽灵猎手" in group_text and "3 条封禁记录" in group_text
        assert "2026-11-06" in group_text
        # 组内记录行：昵称 / 账号 ID / 批次 / 原因 / 时长 / 来源
        record_nickname = table.item(1, 0).text()
        assert record_nickname == "幽灵猎手"
        assert table.item(1, 1).text() == "1000000006"
        assert table.item(1, 2).text() == "2026-11-06"
        assert table.item(1, 3).text() == "违规使用脚本"
        assert table.item(1, 4).text() == "永久"
        assert table.item(1, 5).text().startswith("https://")
        # 「昵称匹配可能同名不同人」标注
        assert dialog.notice_label.text() == SAME_NAME_NOTICE
        assert "同名不同人" in dialog.notice_label.text()
        # 状态行与底部汇总
        assert "命中" in dialog.status_label.text()
        assert "昵称分组" in dialog.summary_label.text()
        # 名单库状态（后台读取）
        assert "名单库" in dialog.library_label.text()
        # 加载更多按钮：未截断时不显示
        assert dialog.more_button.isHidden()
    finally:
        if dialog is not None:
            close_search_dialog(dialog)
        service.dispose()


# ---------------------------------------------------------------- 3) 复制
def test_search_copy_nickname_and_row(qapp, tmp_path):
    """复制昵称 / 复制整行 / Ctrl+C。"""
    service = make_real_search_service(tmp_path, SEARCH_ROWS)
    dialog = None
    try:
        dialog = open_search_dialog(service, qapp, title_query="幽灵猎手")
        table = dialog.table
        clipboard = QApplication.clipboard()
        # 组头行：复制昵称
        table.selectRow(0)
        qapp.processEvents()
        assert dialog.copy_nickname_button.isEnabled() and dialog.copy_row_button.isEnabled()
        assert dialog.copy_nickname()
        assert clipboard.text() == "幽灵猎手"
        # 记录行：复制昵称 + 复制整行（Tab 分隔 6 列）
        table.selectRow(1)
        qapp.processEvents()
        assert dialog.copy_nickname()
        assert clipboard.text() == "幽灵猎手"
        assert dialog.copy_current_row()
        row_text = clipboard.text()
        assert len(row_text.split("\t")) == len(SEARCH_COLUMNS)
        assert "2026-11-06" in row_text and "永久" in row_text
        # Ctrl+C 等价复制整行
        clipboard.setText("sentinel")
        QTest.keyClick(table, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        qapp.processEvents()
        assert clipboard.text() != "sentinel"
        assert "幽灵猎手" in clipboard.text()
    finally:
        if dialog is not None:
            close_search_dialog(dialog)
        service.dispose()


# ---------------------------------------------------------------- 4) 空态
def test_search_empty_keyword_local_validation(qapp, tmp_path):
    """空关键词：本地中文提示，不发起后台查询。"""
    service = make_real_search_service(tmp_path, SEARCH_ROWS)
    dialog = None
    try:
        dialog = open_search_dialog(service, qapp)
        dialog.input_edit.setText("   ")
        assert dialog.start_search() is False
        qapp.processEvents()
        assert dialog._search_worker is None
        assert "请输入要查询的昵称或账号 ID" in dialog.status_label.text()
        assert dialog.stack.currentIndex() == 0
    finally:
        if dialog is not None:
            close_search_dialog(dialog)
        service.dispose()


def test_search_no_result_empty_state(qapp, tmp_path):
    """未命中：中文空态 + 保留同名不同人说明。"""
    service = make_real_search_service(tmp_path, SEARCH_ROWS)
    dialog = None
    try:
        dialog = open_search_dialog(service, qapp, title_query="绝无此昵称XYZ")
        assert dialog.stack.currentIndex() == 0
        assert dialog.empty_title.text() == "未找到匹配记录"
        assert "未找到" in dialog.empty_hint.text()
        assert "同名不同人" in dialog.empty_hint.text() or "账号 ID" in dialog.empty_hint.text()
    finally:
        if dialog is not None:
            close_search_dialog(dialog)
        service.dispose()


def test_search_mock_mode_empty_state(qapp, tmp_path):
    """mock 演示模式：给出可解释的空态（名单检索需连接真实名单库）。"""
    service = AppService(cfg=load_config(), mock=True)
    dialog = None
    try:
        dialog = open_search_dialog(service, qapp, title_query="测试玩家")
        assert dialog.stack.currentIndex() == 0
        assert "演示模式" in dialog.empty_title.text()
        assert "真实名单库" in dialog.empty_hint.text()
    finally:
        if dialog is not None:
            close_search_dialog(dialog)
        service.dispose()


def test_search_library_empty_state(qapp):
    """名单库为空：打开即给「先更新名单」中文空态。"""
    fake = _FakeSearchService(status=SimpleNamespace(available=False, record_count=0,
                                                     batch_count=0))
    dialog = None
    try:
        dialog = BanSearchDialog(fake)
        dialog.resize(1280, 800)
        dialog.show()
        qapp.processEvents()
        wait_dialog_idle(dialog, qapp, timeout_s=10.0)
        assert dialog.empty_title.text() == "名单库为空"
        assert "更新名单" in dialog.empty_hint.text()
        assert "名单库为空" in dialog.library_label.text()
    finally:
        if dialog is not None:
            close_search_dialog(dialog)


# ---------------------------------------------------------------- 5) 错误
def test_search_service_error_shows_chinese_message(qapp):
    """ServiceError：中文错误回填状态行 / 空态，按钮恢复可用。"""
    fake = _FakeSearchService(error=ServiceError("数据库连接不可用，无法检索名单"))
    dialog = None
    try:
        dialog = BanSearchDialog(fake)
        dialog.resize(1280, 800)
        dialog.show()
        qapp.processEvents()
        wait_dialog_idle(dialog, qapp, timeout_s=10.0)
        dialog.input_edit.setText("任意昵称")
        dialog.start_search()
        wait_dialog_idle(dialog, qapp)
        assert "查询名单失败" in dialog.status_label.text()
        assert "数据库连接不可用" in dialog.status_label.text()
        assert dialog.stack.currentIndex() == 0
        assert dialog.query_button.isEnabled()
    finally:
        if dialog is not None:
            close_search_dialog(dialog)


# ---------------------------------------------------------------- 6) 分页
def test_search_load_more_appends_next_page(qapp):
    """truncated=true：显示「加载更多」，点击后按 offset 追加下一组分页。"""
    page1_group = make_hit("分页甲", [make_record("2026-11-06", "分页甲")])
    page2_group = make_hit("分页乙", [make_record("2026-10-21", "分页乙")])
    page1 = make_result([page1_group], keyword="分页", total_players=2, total_records=2,
                        truncated=True, message="命中 2 条匹配记录（2 个昵称分组）")
    page2 = make_result([page2_group], keyword="分页", total_players=2, total_records=2,
                        truncated=False, message="命中 2 条匹配记录（2 个昵称分组）")
    fake = _FakeSearchService(results=[page1, page2])
    dialog = None
    try:
        dialog = BanSearchDialog(fake)
        dialog.resize(1280, 800)
        dialog.show()
        qapp.processEvents()
        wait_dialog_idle(dialog, qapp, timeout_s=10.0)
        dialog.input_edit.setText("分页")
        dialog.start_search()
        wait_dialog_idle(dialog, qapp)
        assert dialog.more_button.isVisible()
        assert dialog.table.rowCount() == 2  # 1 组头 + 1 记录
        dialog.load_more()
        wait_dialog_idle(dialog, qapp)
        assert fake.calls[-1]["offset"] == 1
        assert dialog.table.rowCount() == 4  # 两组各 2 行
        assert dialog.more_button.isHidden()
        assert "共 2 个昵称分组" in dialog.summary_label.text()
    finally:
        if dialog is not None:
            close_search_dialog(dialog)


# ---------------------------------------------------------------- 7) 主窗口集成
def make_mock_service() -> AppService:
    """构造 mock 业务门面。"""
    return AppService(cfg=load_config(), mock=True)


def test_header_entry_opens_search_page_and_keeps_main_state(qapp):
    """「查昵称」入口：切到主窗口内的查询页（单实例常驻）；切走不改变当前录像 / 结果表 / 选中行。

    2026-12-01 迁移（``04-shell-report`` §10 第 22 条）：
    - 旧断言：点入口 ⇒ ``window._ban_search_dialog`` 是非模态 ``BanSearchDialog`` 窗口、
      父窗口是主窗口、关掉它主界面状态不变；
    - 新断言：``window._ban_search_dialog`` **不存在**（弹窗已经被页面取代），点入口 ⇒
      ``page_stack`` 切到第 4 页 ``window.ban_search_page``（``BanSearchPage``），
      该页常驻主窗口内部（``window() is window``，不是独立顶层窗口 ⇒ 等价于「非模态」）、
      再点一次仍是同一实例（不重复创建）；切回录像回放页后主界面状态一字不变。
    """
    from src.ui.ban_search import BanSearchPage
    from src.ui.main_window import PAGE_INDEX, PAGE_REPLAY, PAGE_SEARCH, MainWindow

    service = make_mock_service()
    window = MainWindow(service)
    window.resize(TARGET_WINDOW_WIDTH, TARGET_WINDOW_HEIGHT)
    window.show()
    try:
        settle(qapp)
        # 造一个「当前录像 + 结果 + 选中行」的既有状态（哨兵对象，不触发业务）。
        recorder_sentinel = object()
        window._current_replay = recorder_sentinel
        window.stack.setCurrentIndex(1)
        before = (window._current_replay, window.stack.currentIndex(),
                  window.model.rowCount(), window.table.currentIndex().row())
        # 入口存在且文案正确（左侧导航第 4 项，兼容别名仍指向同一控件）
        assert window.ban_search_button.text() == "查昵称"
        assert window.ban_search_button is window.sidebar.button(PAGE_SEARCH)
        assert not hasattr(window, "_ban_search_dialog"), "查昵称弹窗应已被页面取代"
        window.ban_search_button.click()
        qapp.processEvents()
        page = window.ban_search_page
        assert isinstance(page, BanSearchPage)
        assert window.page_stack.currentWidget() is page
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_SEARCH]
        assert page.isVisible(), "点击「查昵称」应切到查询页并显示"
        assert page.window() is window, "查询页是主窗口内的一页，不是独立顶层窗口（等价「非模态」）"
        # 再点一次：同一个页面实例（常驻，不重复创建）
        window.ban_search_button.click()
        qapp.processEvents()
        assert window.ban_search_page is page
        assert window.page_stack.currentWidget() is page
        # 切回录像回放页：主界面状态不变
        window.sidebar.button(PAGE_REPLAY).click()
        settle(qapp)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_REPLAY]
        after = (window._current_replay, window.stack.currentIndex(),
                 window.model.rowCount(), window.table.currentIndex().row())
        assert after == before, "切走查询页不得改变主界面当前录像 / 结果 / 选中行"
        assert window._current_replay is recorder_sentinel
        assert window.isVisible()
    finally:
        window.close()
        service.dispose()


def test_main_window_shutdown_stops_search_page_workers(qapp):
    """主窗口 shutdown 会停掉查询页的后台线程（防 QThread 析构崩溃）。

    2026-12-01 迁移（``04-shell-report`` §10 第 23 条）：断言对象由
    ``window._ban_search_dialog`` 改为常驻的 ``window.ban_search_page``；
    「shutdown 后查询 / 名单库状态 worker 都为 None」的判据原样保留。
    """
    from src.ui.main_window import MainWindow

    service = make_mock_service()
    window = MainWindow(service)
    window.resize(TARGET_WINDOW_WIDTH, TARGET_WINDOW_HEIGHT)
    window.show()
    try:
        settle(qapp)
        window.ban_search_button.click()
        qapp.processEvents()
        page = window.ban_search_page
        assert page is not None
        assert not hasattr(window, "_ban_search_dialog")
        assert window.page_stack.currentWidget() is page
        wait_dialog_idle(page, qapp, timeout_s=10.0)
        window.shutdown()
        assert page._search_worker is None and page._status_worker is None
    finally:
        window.close()
        service.dispose()


# ---------------------------------------------------------------- 8) 主题联动
def _region_colors(image, rect: tuple) -> dict:
    """统计矩形区域内颜色像素数（超出图片范围的部分忽略）。"""
    left, top, width, height = rect
    colors: dict = {}
    right = min(image.width() - 1, left + width - 1)
    bottom = min(image.height() - 1, top + height - 1)
    for y in range(max(0, top), bottom + 1):
        for x in range(max(0, left), right + 1):
            color = image.pixelColor(x, y)
            key = (color.red(), color.green(), color.blue())
            colors[key] = colors.get(key, 0) + 1
    return colors


def _relative_luminance(rgb: tuple) -> float:
    channels = []
    for value in rgb:
        channel = value / 255.0
        channels.append(channel / 12.92 if channel <= 0.03928
                        else ((channel + 0.055) / 1.055) ** 2.4)
    red, green, blue = channels
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _region_contrast(image, rect: tuple) -> tuple:
    """区域实际渲染像素：背景=最多颜色，前景=对比度最高文字色。返回 (bg, fg, ratio)。"""
    colors = _region_colors(image, rect)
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


def _rect_in_dialog(widget, dialog, local_rect) -> tuple:
    point = widget.mapTo(dialog, local_rect.topLeft())
    return (point.x(), point.y(), local_rect.width(), local_rect.height())


def test_dark_theme_search_dialog_readable(qapp, tmp_path):
    """深色下查询窗口实际渲染像素：背景为深色、文字对比度达标（无黑底黑字）。"""
    theme.apply_theme(qapp, "dark")
    assert theme.current_theme() == "dark"
    service = make_real_search_service(tmp_path, SEARCH_ROWS)
    dialog = None
    try:
        dialog = open_search_dialog(service, qapp, title_query="幽灵猎手")
        assert dialog.stack.currentIndex() == 1
        dialog.resize(1280, 800)
        qapp.processEvents()
        settle(qapp, 2)
        image = dialog.grab().toImage()
        # 1) 结果表表头
        header = dialog.table.horizontalHeader()
        bg, _fg, ratio = _region_contrast(
            image, _rect_in_dialog(header, dialog, header.rect().adjusted(0, 0, -header.width() + 260, 0)))
        assert _relative_luminance(bg) < 0.25, "深色下表头背景不够深：%s" % (bg,)
        assert ratio >= 4.5, "深色下表头文字对比度不足：%.2f" % ratio
        # 2) 组头行（自定义底色走 theme 动态取值）
        group_bg = theme.color("table_alt_bg")
        item_bg = dialog.table.item(0, 0).background().color().name()
        assert item_bg.lower() == str(group_bg).lower(), (item_bg, group_bg)
        assert _relative_luminance(tuple(int(item_bg[i:i + 2], 16) for i in (1, 3, 5))) < 0.25
        # 3) 记录行单元格文字
        cell_rect = dialog.table.visualRect(dialog.table.model().index(1, 0))
        viewport = dialog.table.viewport()
        bg, _fg, ratio = _region_contrast(
            image, _rect_in_dialog(viewport, dialog, cell_rect))
        assert _relative_luminance(bg) < 0.25, "深色下记录行背景不够深：%s" % (bg,)
        assert ratio >= 4.5, "深色下记录行文字对比度不足：%.2f" % ratio
        # 4) 「同名不同人」提示（WarnHint）
        notice = dialog.notice_label
        if notice.width() > 0:
            bg, _fg, ratio = _region_contrast(
                image, _rect_in_dialog(notice, dialog, notice.rect()))
            assert ratio >= 4.5, "深色下提示文字对比度不足：%.2f" % ratio
    finally:
        if dialog is not None:
            close_search_dialog(dialog)
        service.dispose()


def test_theme_switch_rerenders_group_row(qapp, tmp_path):
    """浅/深主题切换后，组头行自定义底色跟随 theme 动态取值重渲染。"""
    service = make_real_search_service(tmp_path, SEARCH_ROWS)
    dialog = None
    try:
        dialog = open_search_dialog(service, qapp, title_query="幽灵猎手")
        light_bg = dialog.table.item(0, 0).background().color().name()
        assert light_bg.lower() == theme.LIGHT_PALETTE.table_alt_bg.lower()
        theme.apply_theme(qapp, "dark")
        qapp.processEvents()
        dark_bg = dialog.table.item(0, 0).background().color().name()
        assert dark_bg.lower() == theme.DARK_PALETTE.table_alt_bg.lower()
        assert dark_bg.lower() != light_bg.lower()
        theme.apply_theme(qapp, "light")
        qapp.processEvents()
        assert dialog.table.item(0, 0).background().color().name().lower() == light_bg.lower()
    finally:
        if dialog is not None:
            close_search_dialog(dialog)
        service.dispose()
