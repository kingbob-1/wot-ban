# -*- coding: utf-8 -*-
"""2026-12-10 修复批次 · ui-b 切片判据（对局分析页 / 图表 / 查昵称 / 结果表 / 列配置）。

对应审计 ``temp/audit-20261210/ui-b.md``（P0-1 + P1-1…P1-7 + 三处用户可见文案）。
每条用例的 docstring 都写了「弄红法」= 把哪一行实现改坏会让它变红；
期望值（文案串 / 测量次数）在用例里**独立重写**，不 import 被测实现里的常量。

运行：``pytest tests/test_fix_20261210_ui_b.py -q``（offscreen、不读真实库、不触网）。
"""
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402
from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QFontMetrics as RealQFontMetrics  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from src import models  # noqa: E402
from src.ui import analysis_page as ap  # noqa: E402
from src.ui import ban_search  # noqa: E402
from src.ui import chart_widgets as cw  # noqa: E402
from src.ui import result_table as rt  # noqa: E402
from src.ui import table_model as tm  # noqa: E402


# ---------------------------------------------------------------- 公共夹具 / 工具
@pytest.fixture(scope="module")
def qapp():
    """复用会话里的 QApplication（Qt offscreen；不新建第二个实例）。"""
    app = QApplication.instance() or QApplication([])
    yield app


def pump(app, rounds: int = 4) -> None:
    """把事件队列跑几轮（让后台线程信号 / 定时器落地）。"""
    for _ in range(rounds):
        app.processEvents()
        time.sleep(0.01)


def mini_snapshot(months: int = 6) -> dict:
    """结构够画整页的最小快照（不读库、不触网；字段缺失处页面走空态）。"""
    return {
        "demo": False,
        "range": {"battles": 120, "start": "2026-01-01", "end": "2026-12-01",
                  "months_with_data": months, "empty": False},
        "totals": {"battles": 120, "hits": 12,
                   "standard": {"battles": 60, "hit_battle_pct": 50.0}},
        "monthly": [{"month": "2026-%02d" % month,
                     "hits_per_100_slots": 5.0, "n30": 30,
                     "hit_rate30_pct": 40.0, "empty": False}
                    for month in range(1, 1 + months)],
        "distribution": {"standard30": {"bins": [1, 2, 3], "max": 1, "mean": 1.2,
                                        "median": 1, "n": 6}},
        "meta": {"duration_ms": 1.0, "cached": False},
    }


class ScriptedService:
    """按 range_key 返回快照 / 抛错的服务替身（记录调用顺序，可加延时）。"""

    is_mock = False
    mode = "real"

    def __init__(self, snapshots=None, errors=(), delay: float = 0.0) -> None:
        self.snapshots = dict(snapshots or {})
        self.errors = set(errors or ())
        self.delay = float(delay)
        self.calls: list = []

    def get_analysis_snapshot(self, range_key: str = "all") -> dict:
        key = str(range_key)
        self.calls.append(key)
        if self.delay:
            time.sleep(self.delay)
        if key in self.errors:
            raise RuntimeError("名单库被占用：locked")
        return self.snapshots[key]


def make_page(service=None, width: int = 1400, height: int = 900):
    page = ap.AnalysisPage(service)
    page.resize(width, height)
    page.show()
    return page


def _forbidden_in_source(source: str, tokens) -> list:
    """静态源码里出现过的旧说法（返回命中清单，便于断言时看到是哪一个）。"""
    return [token for token in tokens if token in source]


# ================================================================ P0-1
# 分析页：加载中切时间范围 ⇒ 请求不能丢、_loading 必须复位（不能永久骨架屏）
def test_p0_switch_range_while_loading_never_sticks_on_skeleton(qapp):
    """在飞时连切两次范围：最终必须拿到数据（不能永久 loading / 骨架屏）。

    弄红（改坏 ``_start_load`` / ``_on_loaded`` 任一处）：
    - 把 ``_start_load`` 的 pending 分支改回 ``return``（丢请求），或
    - 把 ``_on_loaded`` 的 ``self._finish_load()`` 移到 key 判断之后
    ⇒ 旧结果晚到时 ``_loading`` 不复位，``wait_until_loaded`` 超时返回 False、本用例红。
    """
    service = ScriptedService({"all": mini_snapshot(), "6m": mini_snapshot(6),
                               "90d": mini_snapshot(3)}, delay=0.12)
    page = make_page(service)
    try:
        # 首次取数（all）还在飞时连续切两次范围
        page.set_range_key("6m")
        page.set_range_key("90d")
        assert page.wait_until_loaded(8000), "切范围后永久停在骨架屏（P0 回归）"
        pump(qapp)
        assert page.loading is False
        assert page.loaded_range_key() == "90d"
        assert page.snapshot is not None
        assert page.stack.currentWidget() is page.scroll
        assert page.stack.currentWidget() is not page.skeleton_page
        assert page.last_error == ""
        # 在飞 / pending 期间不允许丢请求：最终一定问过 90d
        assert service.calls[-1] == "90d"
    finally:
        page.close()
        page.deleteLater()


def test_p0_refresh_while_loading_is_not_swallowed(qapp):
    """加载中点「刷新」必须真的再取一次数（旧实现会被 ``if self._loading: return`` 吞掉）。

    弄红：把 ``_start_load`` 的 pending 分支改回 ``return``（丢请求）
    ⇒ "6m" 永远查不到、页面停在骨架屏，``wait_until_loaded`` 超时 / 断言红。
    """
    service = ScriptedService({"all": mini_snapshot(), "6m": mini_snapshot(6)},
                              delay=0.08)
    page = make_page(service)
    try:
        page.set_range_key("6m")     # 在飞时切范围（旧实现丢请求）
        page.reload()                # 而且此时点「刷新」也不能被吞
        assert page.wait_until_loaded(8000), "加载中切范围 + 刷新后永久停在骨架屏"
        pump(qapp)
        assert page.loading is False
        assert page.loaded_range_key() == "6m"
        assert service.calls == ["all", "6m"], "刷新 / 切范围的请求不能丢：%s" % service.calls
        assert page.snapshot is not None
    finally:
        page.close()
        page.deleteLater()


def test_p0_stale_failure_does_not_trap_page_in_loading(qapp):
    """旧请求**失败**且范围已变：失败结果照样要复位 loading，并补发当前范围。

    弄红：把 ``_on_failed`` 的 ``self._finish_load()`` 挪到 key 判断之后
    ⇒ ``_loading`` 永远为 True、页面永久骨架屏，本用例 ``wait_until_loaded`` 超时。
    """
    service = ScriptedService({"all": mini_snapshot(), "90d": mini_snapshot(3)},
                              errors=("all",), delay=0.08)
    page = make_page(service)
    try:
        page.set_range_key("90d")           # all 的请求马上会失败，但范围已切到 90d
        assert page.wait_until_loaded(8000), "失败结果晚到时页面卡在 loading"
        pump(qapp)
        assert page.loading is False
        assert page.loaded_range_key() == "90d"
        assert page.last_error == "", "过期请求的失败不该留在当前范围上"
        assert page.stack.currentWidget() is page.scroll
    finally:
        page.close()
        page.deleteLater()


# ================================================================ P1-6
# 分析页高度自校正：定时器归页面所有、轮数上限收敛到一处
def test_analysis_page_sync_timers_are_owned_and_stopped_on_close(qapp):
    """高度自校正定时器是页面自有的 QTimer，关窗时必须停掉（不留迟到回调）。

    弄红：把 ``_schedule_sync`` 改回 ``QTimer.singleShot`` 裸调度（没有 ``_sync_timer``）
    ⇒ 第一句 ``AttributeError``；或删掉 ``closeEvent`` 里的 ``stop()`` ⇒ 关窗后仍 active。
    """
    page = make_page(None)
    try:
        assert page._sync_timer is not None, "自校正定时器必须由页面持有"
        assert page._sync_timer.parent() is page
        page._schedule_sync()
        assert page._sync_timer.isActive() is True
        assert page._sync_delay_timer.isActive() is True
        page.close()
        assert page._sync_timer.isActive() is False, "关窗后不得再有迟到的高度回调"
        assert page._sync_delay_timer.isActive() is False
    finally:
        page.deleteLater()


def test_analysis_page_sync_pass_cap_has_single_source(qapp):
    """补算轮数上限只在 ``_schedule_sync`` 一处把关：额度用完就停，外部触发重置。

    弄红：把 ``_schedule_sync`` 里的 ``elif ... > SYNC_MAX_PASSES: return`` 删掉
    ⇒ 额度用完后仍排定时器，第二条断言红。
    """
    page = make_page(None)
    try:
        assert int(ap.SYNC_MAX_PASSES) == 4, "轮数上限必须是显式常量（原来散在魔数里）"
        # 建页 / resize 已经排过一轮定时器，先清干净再看「额度用完以后不再排」
        page._sync_timer.stop()
        page._sync_delay_timer.stop()
        page._sync_pass = int(ap.SYNC_MAX_PASSES) + 1
        page._schedule_sync(reset=False)
        assert page._sync_timer.isActive() is False, "连补到上限后不许再排定时器"
        page._schedule_sync(reset=True)     # 外部触发的量必须重新给满额度
        assert page._sync_timer.isActive() is True
        assert page._sync_pass == 0
    finally:
        page.close()
        page.deleteLater()


# ================================================================ P1-1 / P1-2
# 结果表 data() 热路径：颜色 / 字体复用，展示值缓存，game_names 模块缓存
def _player(index: int, *, level=None, ban_count=0, team=1, dbid=None, tank="A-20"):
    return models.MatchedPlayer(nickname="测试%02d" % index, dbid=dbid, team=team,
                                tank=tank,
                                match_type=models.MATCH_TYPE_NICKNAME,
                                ban_count=ban_count,
                                level=level or models.LEVEL_NONE, records=[])


def _model_with_rows(rows, recorder_team=1):
    model = tm.PlayerTableModel()
    model.set_rows(rows, recorder_team=recorder_team)
    model.set_stats(tm.STATS_STATE_READY, {})
    return model


def _row_of(model, nickname):
    for row in range(model.rowCount()):
        player = model.row_object(row)
        if player is not None and player.nickname == nickname:
            return row
    raise AssertionError("模型里找不到行：%s" % nickname)


def test_table_model_reuses_background_color_instances(qapp):
    """``data(BackgroundRole)`` 复用同一个 QColor 实例（原来每格 new 一个）。

    弄红：把 ``_background`` 改回 ``QColor(theme.color(...))``（每次新建）⇒ 身份断言红。
    """
    rows = [_player(1, level=models.LEVEL_YELLOW, ban_count=1),
            _player(2, level=models.LEVEL_RED, ban_count=2),
            _player(3)]
    model = _model_with_rows(rows)
    row = _row_of(model, "测试01")
    index = model.index(row, 0)
    first = model.data(index, tm._ROLE_BACKGROUND)
    second = model.data(index, tm._ROLE_BACKGROUND)
    assert first is not None and first.name().lower() == tm.theme.COLOR_YELLOW_BG
    assert first is second, "同一格的底色必须是缓存的同一个对象（不是每格 new QColor）"
    other = model.data(model.index(_row_of(model, "测试02"), 0), tm._ROLE_BACKGROUND)
    assert other is not None and other is not first


def test_table_model_reuses_bold_font_instance(qapp):
    """``data(FontRole)`` 复用同一个加粗 QFont（原来每格 new 一个 QFont）。

    弄红：把 ``_font`` 里的 ``self._bold()`` 改回每次 ``QFont()`` ⇒ 身份断言红。
    """
    rows = [_player(1, level=models.LEVEL_RED, ban_count=2), _player(2)]
    model = _model_with_rows(rows)
    row = _row_of(model, "测试01")
    # 命中玩家的「封禁次数」「匹配方式」两列都走加粗分支（同一实例必须复用）
    first = model.data(model.index(row, tm.COLUMN_INDEX["ban_count"]), tm._ROLE_FONT)
    second = model.data(model.index(row, tm.COLUMN_INDEX["match_type"]), tm._ROLE_FONT)
    assert first is not None and first.bold() is True
    assert first is second, "加粗字体必须复用同一实例"


def test_table_model_theme_switch_rebuilds_cached_colors(qapp, monkeypatch):
    """切主题（``refresh_theme``）后缓存的 QColor 必须重建（缓存得有失效口）。

    弄红：把 ``refresh_theme`` 里的 ``self._clear_style_cache()`` 删掉
    ⇒ 第二次断言仍是旧色值，红。
    """
    rows = [_player(1, level=models.LEVEL_YELLOW, ban_count=1)]
    model = _model_with_rows(rows)
    index = model.index(_row_of(model, "测试01"), 0)

    monkeypatch.setattr(tm.theme, "color", lambda name: "#102030")
    model.refresh_theme()
    assert model.data(index, tm._ROLE_BACKGROUND).name().lower() == "#102030"

    monkeypatch.setattr(tm.theme, "color", lambda name: "#405060")
    model.refresh_theme()
    assert model.data(index, tm._ROLE_BACKGROUND).name().lower() == "#405060"


def test_table_model_caches_display_values_per_player(qapp, monkeypatch):
    """「车型」列展示值按玩家缓存：同一格反复取只算一次（含车名映射）。

    弄红：把 ``_display_value`` 改回直接 ``return self._compute_display_value(...)``
    ⇒ 调用次数 = 取数次数（20 次），断言红。
    """
    rows = [_player(index, tank="T-%d" % index) for index in range(1, 6)]
    model = _model_with_rows(rows)
    # 盒子战绩不可用 ⇒ 车型列走 game_names 映射（审计里的主路径）
    model.set_stats(tm.STATS_STATE_UNAVAILABLE, {})

    calls = {"n": 0}
    real = tm.vehicle_display

    def counting(player, stats=None):
        calls["n"] += 1
        return real(player, stats)

    monkeypatch.setattr(tm, "vehicle_display", counting)
    column = tm.COLUMN_INDEX["vehicle"]
    for _ in range(4):
        for row in model.player_rows():
            model.data(model.index(row, column), tm._ROLE_DISPLAY)
    assert calls["n"] == len(rows), (
        "每个玩家的车型只该算一次（缓存失效口 = set_rows / set_stats / _rebuild），实际 %d"
        % calls["n"])


def test_game_names_module_lookup_is_cached(qapp, monkeypatch):
    """``_game_names_module()`` 首次解析后走模块级缓存（原来每格 try-import 两遍）。

    弄红：删掉 ``table_model`` 里的 ``_GAME_NAMES_MODULE`` 缓存（每次重新 import）
    ⇒ 第二次调用仍触发 import，断言的计数不变不成立。
    """
    import builtins

    real_import = builtins.__import__
    counter = {"n": 0}

    def counting_import(name, globals=None, locals=None, fromlist=(), level=0):
        if fromlist and "game_names" in tuple(fromlist):
            counter["n"] += 1
        return real_import(name, globals, locals, fromlist, level)

    tm._reset_game_names_cache()
    try:
        monkeypatch.setattr(builtins, "__import__", counting_import)
        tm._game_names_module()
        after_first = counter["n"]
        assert after_first >= 1, "首次解析必须真的 import 一次（否则判据没有意义）"
        for _ in range(5):
            tm._game_names_module()
        assert counter["n"] == after_first, "第二次起必须命中模块级缓存，不再 import"
    finally:
        tm._reset_game_names_cache()


# ================================================================ P1-3
# 图表悬停：只有悬停项变化才重绘
class _CountingTrendChart(cw.TrendChart):
    """记录 ``update()`` 次数的趋势图（判据只看“要不要重绘”，不看绘制内容）。"""

    def __init__(self):
        super().__init__()
        self.updates = 0

    def update(self, *args):
        self.updates += 1
        return super().update(*args)


class _CountingHBarChart(cw.HBarChart):
    def __init__(self):
        super().__init__()
        self.updates = 0

    def update(self, *args):
        self.updates += 1
        return super().update(*args)


def _mouse_move(widget, x: float, y: float) -> None:
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(x, y), QPointF(x, y),
                        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier)
    widget.mouseMoveEvent(event)


def test_trend_chart_hover_repaints_only_when_index_changes(qapp):
    """趋势图同一项内移动鼠标不重绘，跨到另一项才重绘一次。

    弄红：把 ``ChartWidget.mouseMoveEvent`` 的无条件 ``self.update()`` 改回来
    ⇒ 第二次（同项内）位移也 +1，第二条断言红。
    """
    chart = _CountingTrendChart()
    chart.resize(1200, 560)
    chart.set_monthly(mini_snapshot()["monthly"])
    plot = chart.plot_rect()
    x_same = plot.left() + plot.width() * 0.72
    x_next = plot.left() + plot.width() * 0.92
    assert chart.index_at_x(x_same) == chart.index_at_x(x_same + 1), \
        "判据前提：这两个 x 必须落在同一项内"
    assert chart.index_at_x(x_next) != chart.index_at_x(x_same)
    _mouse_move(chart, x_same, 120.0)
    after_first = chart.updates
    _mouse_move(chart, x_same + 1.0, 121.0)      # 同一项内：不该重绘
    assert chart.updates == after_first, "同一悬停项内移动不得整幅重绘"
    _mouse_move(chart, x_next, 120.0)            # 换一项：必须重绘
    assert chart.updates == after_first + 1
    chart.deleteLater()


def test_hbar_chart_hover_repaints_only_when_row_changes(qapp):
    """横向条形图同一行内移动鼠标不重绘，换行才重绘一次。

    弄红：把 ``HBarChart.mouseMoveEvent`` 的无条件 ``self.update()`` 改回来 ⇒ 红。
    """
    chart = _CountingHBarChart()
    chart.resize(900, 420)
    chart.set_rows([{"label": "车型%d" % index, "value": 10.0 - index}
                    for index in range(6)])
    bars = chart.bars_rect()
    step = chart.row_height()
    y_same = bars.top() + step * 2.2
    y_next = bars.top() + step * 4.2
    assert chart.index_at_pos(QPointF(10.0, y_same)) == chart.index_at_pos(
        QPointF(10.0, y_same + 1.0)), "判据前提：两个 y 必须落在同一行内"
    _mouse_move(chart, 100.0, y_same)
    after_first = chart.updates
    _mouse_move(chart, 101.0, y_same + 1.0)
    assert chart.updates == after_first, "同一行内移动不得整幅重绘"
    _mouse_move(chart, 100.0, y_next)
    assert chart.updates == after_first + 1
    chart.deleteLater()


# ================================================================ P1-4
# HBarChart：每帧 O(N²) 文本测量 ⇒ 每份数据只量一遍
class _CountingFontMetrics:
    """包一层 ``QFontMetrics``，数「建了几次 + 量了几次字宽」。"""

    instances = 0
    advances = 0

    def __init__(self, *args, **kwargs):
        type(self).instances += 1
        self._real = RealQFontMetrics(*args, **kwargs)

    def horizontalAdvance(self, text, *args):     # noqa: N802 - Qt 命名
        type(self).advances += 1
        return self._real.horizontalAdvance(text, *args)


def test_hbar_measures_value_text_once_per_dataset(qapp, monkeypatch):
    """条形图几何 / 绘制反复取值时不再重复测量文本（原来每帧约 4N² 次）。

    弄红：删掉 ``HBarChart._value_text_w`` 缓存（``value_text_width`` 每次重测）
    ⇒ 循环里的测量次数持续增长，第二条断言红。
    """
    rows = [{"label": "车型%02d" % index, "value": float(20 - index)}
            for index in range(12)]
    chart = cw.HBarChart()
    chart.resize(900, 460)
    chart.set_rows(rows)
    monkeypatch.setattr(cw, "QFontMetrics", _CountingFontMetrics)
    _CountingFontMetrics.instances = 0
    _CountingFontMetrics.advances = 0

    chart.bars_rect()
    first = _CountingFontMetrics.advances
    assert first == len(rows), "第一遍几何计算应恰好每行量一次（实际 %d）" % first

    for _ in range(3):
        chart.bars_rect()
        for index in range(len(rows)):
            chart.row_rect(index)
            chart.bar_rect(index)
    assert _CountingFontMetrics.advances == first, "几何反复取值不得再测量文本"

    chart.set_rows(rows)          # 数据变化 ⇒ 缓存作废，重新量一遍
    chart.bars_rect()
    assert _CountingFontMetrics.advances == first + len(rows)
    chart.deleteLater()


# ================================================================ P1-5
# 结果表列宽：字体度量 / 最小列宽缓存（resize 与拖列边界是逐像素热路径）
def test_result_table_header_metrics_cached_across_resizes(qapp, monkeypatch):
    """多次 resize 不再重新新建 QFontMetrics / 重量 14 列表头。

    弄红：删掉 ``_header_metrics`` 的缓存（每次新建）或 ``_min_widths_cache``
    ⇒ resize 循环里 ``created`` 递增，断言红。
    """
    created = {"n": 0}
    real_metrics = rt.QFontMetrics

    def counting_metrics(*args, **kwargs):
        created["n"] += 1
        return real_metrics(*args, **kwargs)

    monkeypatch.setattr(rt, "QFontMetrics", counting_metrics)
    panel = rt.ResultTablePanel()
    try:
        panel.resize(1200, 700)
        created["n"] = 0
        for width in (1240, 1280, 1200, 1260):
            panel.resize(width, 700)
            panel._fit_widths()
        assert created["n"] == 0, "resize / 铺满列宽不得重新量字体（实际新建 %d 个）" % created["n"]
        mins = panel._min_column_widths()
        assert mins and mins == panel._min_column_widths()
        assert created["n"] == 0, "最小列宽也必须按字体缓存"
    finally:
        panel.close()
        panel.deleteLater()


# ================================================================ P1-7
# 表头排序：纯重排不再整表 reset（选中行 / 明细面板不能丢）
def test_sort_keeps_selected_player_and_group_spans(qapp):
    """点表头排序后，选中的玩家仍是同一个（明细联动不会被清空）。

    弄红：把 ``_rebuild`` 改回无条件 ``beginResetModel/endResetModel``（丢掉
    ``_apply_layout`` 的持久索引搬迁）⇒ ``currentIndex`` 失效、``selected_player()``
    变 None，本用例红。
    """
    rows = [_player(index, ban_count=(index % 3), dbid=7000000 + index,
                    level=(models.LEVEL_YELLOW if index % 3 else models.LEVEL_NONE),
                    team=(1 if index < 6 else 2))
            for index in range(1, 13)]
    panel = rt.ResultTablePanel()
    try:
        panel.resize(1400, 800)
        panel.show()
        panel.model.set_rows(rows, recorder_team=1)
        panel.apply_group_spans()
        pump(qapp)
        picked = rows[3]
        picked_row = _row_of(panel.model, picked.nickname)
        panel.table.setCurrentIndex(panel.model.index(picked_row, 0))
        panel.table.selectRow(picked_row)
        pump(qapp)
        assert panel.selected_player() is picked

        panel.model.sort(tm.COLUMN_INDEX["ban_count"], Qt.SortOrder.DescendingOrder)
        pump(qapp)
        assert panel.selected_player() is picked, "排序后选中行必须仍指向同一个玩家"
        assert panel.table.selectionModel().currentIndex().isValid()
        # 组头跨列合并没有被排序打乱（纯重排不触发 modelReset，span 仍要正确）
        group_rows = [row for row in range(panel.model.rowCount())
                      if panel.model.is_group_row(row)]
        assert len(group_rows) == 2
        for row in group_rows:
            assert panel.table.columnSpan(row, 0) == len(tm.COLUMNS)
    finally:
        panel.close()
        panel.deleteLater()


# ================================================================ 文案（主人定稿 2026-12-10）
LIBRARY_OPS_SOURCE = (PROJECT_ROOT / "src" / "ui" / "library_ops.py").read_text(
    encoding="utf-8")


def test_library_ops_wording_says_import_not_download():
    """首次使用流程的用户可见文案：名单是**本地归档导入**，不是联网下载 5–6 分钟。

    弄红：把任意一句改回「下载官方封禁名单 / 约 5–6 分钟」⇒ 断言红。
    """
    stale = _forbidden_in_source(
        LIBRARY_OPS_SOURCE,
        ("下载官方封禁名单", "下载官方公开封禁名单", "等待确认下载", "已跳过名单下载",
         "约 5–6 分钟", "5-6 分钟"))
    assert stale == [], "library_ops.py 里还有旧口径：%s" % stale
    for expected in (
        "首次使用需要先扫描录像并导入官方封禁名单：请按弹窗提示操作。",
        "首次使用还需要导入官方公开封禁名单：请按弹窗提示操作。",
        "首次使用：等待确认导入官方封禁名单…",
        "首次使用：已跳过名单导入（下次启动会再次提示）",
        "首次使用：正在从包内归档导入官方名单（本地读取，不联网）…",
    ):
        assert expected in LIBRARY_OPS_SOURCE, "缺少定稿文案：%s" % expected


def test_ban_search_empty_hint_matches_import_wording():
    """查昵称页「名单库为空」提示：导入归档（几秒到十几秒）+ 之后才联网增量。"""
    expected = ("本地名单库还没有数据：请先在主界面点击「更新名单」导入官方名单"
                "（便携包自带归档，首次几秒到十几秒；之后才联网增量），完成后再回来查询。")
    assert ban_search.LIBRARY_EMPTY_HINT == expected
    stale = _forbidden_in_source(ban_search.LIBRARY_EMPTY_HINT,
                                 ("下载官方名单", "5-6 分钟", "5–6 分钟"))
    assert stale == [], "查昵称页空库提示还是旧口径：%s" % stale
