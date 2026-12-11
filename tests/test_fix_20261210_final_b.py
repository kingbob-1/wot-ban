# -*- coding: utf-8 -*-
"""2026-12-10 收尾批次 · fix-final-b 判据（图表静态层缓存 / 列宽去抖）。

补齐独立审计 ``temp/audit-20261210/audit-fix.md`` 指出的两条「只修了一半」：

* **ui-b P1-3**：``ChartWidget.paintEvent`` 原来每帧全量重画（坐标轴 / 网格 / 标题 /
  柱子 / 折线）。现在这些**不随 hover 变化**的部分画进 ``QPixmap`` 静态层，hover 只画
  高亮层；失效点 = ``set_*`` 数据接口 / ``resizeEvent`` / ``refresh_theme`` / DPI 变化。
* **ui-b P1-5**：``ColumnLayoutBinder._on_section_resized`` 与
  ``ResultTablePanel.resizeEvent`` 原来「每像素重算 + 14 次 setColumnWidth」。
  现在都改成单次 ``QTimer`` 去抖（列宽 150ms / 铺满 150ms）。

每条用例的 docstring 都写了「弄红法」= 把哪一处实现改坏会让它变红；
测量口径（另一条**独立**计数路径）写在用例里，不 import 被测实现里的常量。

运行：``pytest tests/test_fix_20261210_final_b.py -q``
（offscreen、不读真实库、不触网、不写仓库里的 ``config.local.json``）。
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
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from src.ui import chart_widgets as cw  # noqa: E402
from src.ui import columns_config  # noqa: E402
from src.ui import result_table as rt  # noqa: E402

# 结果表列 key（测试侧字面量；不从被测实现 import，避免「同源恒真」）。
NICKNAME_KEY = "nickname"
NICKNAME_LOGICAL_INDEX = 0        # table_model.COLUMNS 第 1 列就是昵称
RESIZE_STEPS = 20                 # 「连续 20 次」= 模拟拖窗口 / 拖列边界 20 个像素
DEBOUNCE_WAIT_MS = 400            # 去抖窗口 150ms 的宽松等待（含机器抖动）


# ---------------------------------------------------------------- 公共夹具 / 工具
@pytest.fixture(scope="module")
def qapp():
    """复用会话里的 QApplication（offscreen；不新建第二个实例）。"""
    app = QApplication.instance() or QApplication([])
    from src.ui import theme

    theme.configure_application(app)
    yield app


@pytest.fixture
def temp_store(tmp_path):
    """临时配置文件上的列布局存储（⛔ 绝不碰仓库真实 config.local.json）。"""
    return columns_config.ColumnLayoutStore(config_path=tmp_path / "config.local.json")


def pump(app, rounds: int = 4) -> None:
    """把事件队列跑几轮（定时器 / 布局需要）。"""
    for _ in range(rounds):
        app.processEvents()
        time.sleep(0.01)


def months(count: int = 6) -> list:
    """月度序列（结构够画趋势双面板；含一个空月，覆盖断线路径）。"""
    rows = []
    for index in range(count):
        if index == 2:
            rows.append({"month": "2026-%02d" % (index + 1), "empty": True, "n": 0,
                         "hit_rate30_pct": 0.0, "hits_per_100_slots": 0.0,
                         "strict_hits_per_100_slots": 0.0})
            continue
        rows.append({"month": "2026-%02d" % (index + 1), "n": 40,
                     "hit_rate30_pct": 40.0 + index, "n30": 30,
                     "hits_per_100_slots": 5.0 + index,
                     "strict_hits_per_100_slots": 3.0 + index})
    return rows


def paint_call_counter(chart):
    """给某个图表实例装一个「真的画了静态层」的计数器（包一层 ``paint_chart``）。"""
    calls = []
    original = chart.paint_chart

    def counting_painter(painter):
        calls.append(1)
        return original(painter)

    chart.paint_chart = counting_painter
    return calls


# ---------------------------------------------------------------- 1) P1-3 静态层缓存
def test_trend_chart_static_layer_is_painted_once_and_reused(qapp):
    """判据：同一份数据 + 同一尺寸下反复重绘，静态层**只画一次**、返回同一个位图。

    弄红法：把 ``_ensure_static_pixmap`` 的缓存判断改成恒不命中（例如开头加
    ``self._static_dirty = True``）⇒ 第二次 ``grab()`` 的 ``static_render_count()``
    从 1 变成 2、位图对象也不再是同一个 ⇒ 本用例红。
    """
    chart = cw.TrendChart()
    try:
        chart.resize(900, 420)
        chart.set_monthly(months())
        chart.grab()                                   # 第一次：建静态层
        first = chart.static_pixmap()
        assert chart.static_render_count() == 1, chart.static_render_count()
        assert first is not None and not first.isNull()

        for _ in range(5):
            chart.grab()                               # 反复重绘（等价于 update 风暴）
        assert chart.static_render_count() == 1, "同尺寸同数据必须命中缓存"
        assert chart.static_pixmap() is first, "命中缓存时要复用同一个 QPixmap 对象"
    finally:
        chart.deleteLater()


def test_static_layer_invalidated_by_data_size_theme_and_dpi(qapp):
    """判据：四条失效路径各自**恰好**触发一次静态层重建（数据 / 尺寸 / 主题 / DPI）。

    弄红法：任一失效点漏掉（``set_monthly`` 不调 ``_invalidate_static`` /
    去掉 ``resizeEvent`` 的作废 / ``refresh_theme`` 只 ``update()`` / 缓存键里不带
    ``devicePixelRatioF``）⇒ 该断言数不变 ⇒ 本用例红。
    """
    chart = cw.TrendChart()
    try:
        chart.resize(900, 420)
        chart.set_monthly(months())
        chart.grab()
        assert chart.static_render_count() == 1

        # ① 数据接口
        chart.set_monthly(months(8))
        chart.grab()
        assert chart.static_render_count() == 2, "set_monthly 必须作废静态层"

        # ② 尺寸
        chart.resize(1000, 420)
        chart.grab()
        assert chart.static_render_count() == 3, "尺寸变化必须作废静态层"
        chart.resize(1000, 420)                        # 同尺寸不再作废
        chart.grab()
        assert chart.static_render_count() == 3, "尺寸没变就不该重建"

        # ③ 主题
        chart.refresh_theme()
        chart.grab()
        assert chart.static_render_count() == 4, "refresh_theme 必须作废静态层"

        # ④ DPI（换到 200% 缩放的屏 / 改显示缩放）
        chart.devicePixelRatioF = lambda: 2.0          # 模拟换屏
        chart.grab()
        assert chart.static_render_count() == 5, "DPI 变化必须作废静态层"
        chart.grab()
        assert chart.static_render_count() == 5, "DPI 没再变就继续命中"
    finally:
        chart.deleteLater()


def test_hover_repaints_only_the_overlay_not_the_static_layer(qapp):
    """判据：悬停（同项内移动 / 跨项切换 / 清空）一律**不重画静态层**，只画高亮层。

    判据口径与实现无关：包一层 ``paint_chart`` 数「真的画了静态内容」的次数，
    另外包一层 ``paint_hover`` 数「高亮层被画过」的次数（后者必须 > 0，否则说明
    悬停提示整个丢了 —— 不能用「什么都不画」来满足缓存）。

    弄红法：把 ``paintEvent`` 改回 ``self.paint_chart(painter)``（全量重绘）⇒
    悬停时 ``paint_chart`` 计数继续增长 ⇒ 本用例红。
    """
    chart = cw.TrendChart()
    try:
        chart.resize(900, 420)
        chart.set_monthly(months())
        chart.grab()
        static_painter = paint_call_counter(chart)
        hover_painter = paint_call_counter_hover(chart)

        chart.set_hover_index(1)
        chart.grab()
        chart.set_hover_index(1)                       # 同一项重复设置
        chart.grab()
        chart.set_hover_index(4)                       # 跨项
        chart.grab()
        chart.clear_hover()
        chart.grab()

        assert not static_painter, "悬停不得重画静态层（实际重画 %d 次）" % len(static_painter)
        assert len(hover_painter) >= 2, "高亮层必须真的画过（否则悬停提示丢了）"
    finally:
        chart.deleteLater()


def paint_call_counter_hover(chart):
    """给某个图表实例装一个「高亮层被画过」的计数器（包一层 ``paint_hover``）。"""
    calls = []
    original = chart.paint_hover

    def counting_painter(painter):
        calls.append(1)
        return original(painter)

    chart.paint_hover = counting_painter
    return calls


# 每个图表子类各自的「灌数据」入口（键 = 类名，值 = (类, setter 名, 数据工厂)）。
CHART_CASES = {
    "TrendChart": lambda: (cw.TrendChart, "set_monthly", months()),
    "HistogramChart": lambda: (cw.HistogramChart, "set_distribution",
                               {"bins": [1, 3, 5, 2], "max": 5, "mean": 2.0,
                                "median": 2, "n": 11}),
    "HBarChart": lambda: (cw.HBarChart, "set_rows",
                          [{"label": "车型 %d" % index, "value": 10 + index}
                           for index in range(6)]),
    "LogBarChart": lambda: (cw.LogBarChart, "set_bars",
                            [{"label": "%d 次" % (index + 1), "value": 100 * (index + 1)}
                             for index in range(5)]),
    "Stacked100Chart": lambda: (cw.Stacked100Chart, "set_rows",
                                [{"year": "202%d" % index, "n": 100,
                                  "share_script": 40.0, "share_plugin": 35.0,
                                  "share_other": 25.0} for index in range(4)]),
    "AreaChart": lambda: (cw.AreaChart, "set_batches",
                          [{"day": "2026-%02d-01" % (index + 1),
                            "n": 1000 + index, "cumulative": 1000 * (index + 1)}
                           for index in range(6)]),
}


@pytest.mark.parametrize("case", sorted(CHART_CASES))
def test_every_chart_subclass_caches_static_layer(qapp, case):
    """判据：**全部** 6 个手绘图表都走静态层（不是只有趋势图）。

    每类：建图 → 灌数据 → 首画 1 次 → 反复画仍 1 次 → 悬停仍 1 次 → 换数据变 2 次。

    弄红法：某子类的 ``set_*`` 忘了调 ``_invalidate_static``（换数据不重建）或
    ``paintEvent`` 退回全量重绘（反复画就涨）⇒ 对应断言红。
    """
    chart_class, setter_name, payload = CHART_CASES[case]()
    chart = chart_class()
    try:
        chart.resize(700, 360)
        setter = getattr(chart, setter_name)
        setter(payload)
        chart.grab()
        assert chart.static_render_count() == 1, "%s 首画应恰好建一次静态层" % case
        chart.grab()
        chart.grab()
        assert chart.static_render_count() == 1, "%s 同数据同尺寸必须命中缓存" % case
        if chart.item_count() > 0:
            chart.set_hover_index(0)
            chart.grab()
            assert chart.static_render_count() == 1, "%s 悬停不得重画静态层" % case
        setter(payload)
        chart.grab()
        assert chart.static_render_count() == 2, "%s 换数据必须作废静态层" % case
    finally:
        chart.deleteLater()


def test_empty_chart_does_not_build_static_layer(qapp):
    """判据：没有数据时走「空态文案」那条路，不建静态层（空态本来就不该缓存）。

    弄红法：把 ``paintEvent`` 里的 ``if not self.has_data()`` 分支删掉 ⇒ 空图也会
    建静态层，``static_render_count()`` 从 0 变 1 ⇒ 本用例红。
    """
    chart = cw.HBarChart()
    try:
        chart.resize(600, 300)
        chart.set_rows([])
        pixmap = chart.grab()                          # 不抛异常、能出图
        assert pixmap.width() == 600 and pixmap.height() == 300
        assert chart.static_render_count() == 0, "空态不该建静态层"
        assert chart.static_pixmap() is None
    finally:
        chart.deleteLater()


# ---------------------------------------------------------------- 2) P1-5 列宽去抖
def test_column_resize_debounce_coalesces_20_pixel_steps(qapp, temp_store):
    """判据：连续 20 次拖列边界（每像素一次）⇒ **只结算 1 次**列宽重算，且落盘取最后一个宽。

    计数桩：包一层 ``binder._apply_widths``（宿主回调，去抖结算时才会被调）。

    弄红法：把 ``ColumnLayoutBinder._on_section_resized`` 改回「收到事件就
    ``_apply_widths`` + ``_after_apply``」⇒ 结算次数从 1 变成 20 ⇒ 本用例红。
    """
    panel = rt.ResultTablePanel(layout_store=temp_store)
    try:
        panel.resize(1249, 700)
        panel.show()
        panel.show_table()
        pump(qapp, 3)
        binder = panel._layout
        applied = []
        original = binder._apply_widths
        binder._apply_widths = lambda widths: (applied.append(dict(widths)), original(widths))[1]
        header = panel.table.horizontalHeader()
        for step in range(RESIZE_STEPS):
            header.resizeSection(NICKNAME_LOGICAL_INDEX, 120 + step)
        assert not applied, "拖拽过程中不得结算（实际结算 %d 次）" % len(applied)
        assert binder._pending_resize.get(NICKNAME_KEY) == 120 + RESIZE_STEPS - 1
        binder.flush()
        assert len(applied) == 1, "20 次连续拖拽只该结算 1 次（实际 %d 次）" % len(applied)
        assert binder.custom_widths().get(NICKNAME_KEY) == 120 + RESIZE_STEPS - 1
        # 落盘也是最后一个宽（flush 已把去抖的宽一起结算并写进配置）
        saved = temp_store.load(columns_config.PAGE_REPLAY_RESULT) or {}
        assert (saved.get("widths") or {}).get(NICKNAME_KEY) == 120 + RESIZE_STEPS - 1
    finally:
        panel.close()
        panel.deleteLater()


def test_column_resize_debounce_ignores_duplicate_and_unchanged_events(qapp, temp_store):
    """判据：重复 / 没变的 ``sectionResized`` 不排队、不结算（只认「真的变了」的那一次）。

    Qt 自己的 ``resizeSection`` 在同宽度时不发信号，但**别的路径**会重复发：
    表头重新布局 / 两张表共用同一个 binder（实时页）/ 用户拖出去又拖回原位。
    这里直接给绑定对象投递信号（``_on_section_resized`` 就是它连到
    ``sectionResized`` 的槽），覆盖两种情况：

    ① 同一个待结算宽度重复投递 ⇒ 只排队一次、只结算一次；
    ② 投递的宽度 == **已保存的**自定义宽 ⇒ 不排队、不结算。

    弄红法：删掉 ``_on_section_resized`` 里那两行「跳过」判断
    （``_pending_resize.get(key) == width`` / ``_custom_widths.get(key) == width``）
    ⇒ ② 会排队并结算一次 ⇒ 本用例红。
    """
    panel = rt.ResultTablePanel(layout_store=temp_store)
    try:
        panel.resize(1249, 700)
        panel.show()
        panel.show_table()
        pump(qapp, 3)
        binder = panel._layout
        header = panel.table.horizontalHeader()
        # 先做一次真实拖拽并结算，把昵称列变成「已保存的自定义宽 150」
        header.resizeSection(NICKNAME_LOGICAL_INDEX, 150)
        binder.flush()
        assert binder.custom_widths().get(NICKNAME_KEY) == 150

        applied = []
        original = binder._apply_widths
        binder._apply_widths = lambda widths: (applied.append(dict(widths)), original(widths))[1]

        # ① 同一个待结算宽重复投递
        binder._on_section_resized(NICKNAME_LOGICAL_INDEX, 150, 160)
        binder._on_section_resized(NICKNAME_LOGICAL_INDEX, 150, 160)
        assert binder._pending_resize.get(NICKNAME_KEY) == 160
        binder.flush()
        assert len(applied) == 1, "重复投递同一个宽只该结算 1 次（实际 %d 次）" % len(applied)

        # ② 投递的宽度 == 已保存的自定义宽（没变）
        binder._on_section_resized(NICKNAME_LOGICAL_INDEX, 160, 160)
        assert not binder._pending_resize, "宽度没变就不该排队"
        binder.flush()
        assert len(applied) == 1, "宽度没变不该再结算（实际 %d 次）" % len(applied)
        assert binder.custom_widths().get(NICKNAME_KEY) == 160
    finally:
        panel.close()
        panel.deleteLater()


def test_result_table_resize_debounce_coalesces_20_pixel_steps(qapp, temp_store):
    """判据：连续 20 次窗口 resize（每像素一次）⇒ 只按最终视口宽铺 **1 次**列宽。

    计数桩：``ResultTablePanel.fit_widths_count()``（每次真的按视口宽重算才 +1）。

    弄红法：把 ``ResultTablePanel.resizeEvent`` 改回直接 ``self._fit_widths()``
    ⇒ 重算次数从 1 变成 20 ⇒ 本用例红。
    """
    panel = rt.ResultTablePanel(layout_store=temp_store)
    try:
        panel.resize(1249, 700)
        panel.show()
        panel.show_table()
        pump(qapp, 4)
        baseline = panel.fit_widths_count()
        for step in range(RESIZE_STEPS):
            panel.resize(1249 + step, 700)             # 每个像素一次 resizeEvent
        assert panel.fit_widths_count() == baseline, "resize 风暴期间不得逐次重算"
        QTest.qWait(DEBOUNCE_WAIT_MS)                  # 等去抖到点（真实事件循环）
        assert panel.fit_widths_count() == baseline + 1, \
            "20 次 resize 只该重算 1 次（实际 %d 次）" % (panel.fit_widths_count() - baseline)
        # 去抖到点后仍然「铺满且不出横向滚动条」（不是靠不干活换取性能）
        pump(qapp, 2)
        viewport = panel.table.viewport().width()
        widths = panel.current_column_widths()
        assert sum(widths.values()) == viewport, (sum(widths.values()), viewport)
        assert panel.table.horizontalScrollBar().maximum() == 0
    finally:
        panel.close()
        panel.deleteLater()


def test_flush_pending_widths_settles_immediately(qapp, temp_store):
    """判据：``flush_pending_widths()`` 立刻结算（切页 / 测试用的确定性入口）。

    弄红法：把 ``flush_pending_widths`` 里的 ``timer.stop()`` 删掉 ⇒ 定时器到点后
    又铺一次，重算次数变成 2 ⇒ 本用例红。
    """
    panel = rt.ResultTablePanel(layout_store=temp_store)
    try:
        panel.resize(1400, 700)
        panel.show()
        panel.show_table()
        pump(qapp, 4)
        baseline = panel.fit_widths_count()
        panel.resize(1500, 700)
        widths = panel.flush_pending_widths()          # 立刻结算
        assert widths, "应当按新视口宽算出列宽"
        assert panel.fit_widths_count() == baseline + 1
        pump(qapp, 2)
        assert panel.fit_widths_count() == baseline + 1, "定时器已被停掉，不得再铺一次"
    finally:
        panel.close()
        panel.deleteLater()
