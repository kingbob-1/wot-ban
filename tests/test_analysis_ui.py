# -*- coding: utf-8 -*-
"""对局分析页界面层测试（``src/ui/analysis_page.py`` + ``src/ui/chart_widgets.py``）。

与 ``tests/test_analysis_page.py`` 的分工
----------------------------------------
- ``test_analysis_page.py``：**服务层口径**（``get_battle_hit_series`` /
  ``get_analysis_snapshot`` 的真实库 / 临时库断言）；
- 本文件：**界面层**——图表基座的纯函数、各图表的几何与断线、页面的异步 / 三态 /
  纵向滚动与「绝不横向滚动」、深浅色重绘。

所有用例都在 offscreen 下跑（不弹窗、不联网、不读真实库），数据来自
``make_snapshot()`` 造的**结构完整**快照（键与 ``AppService.get_analysis_snapshot``
一致，见 ``tmp\\wotban-audit\\22-analysis-s0.md`` §2）。

运行：``runtime\\python.exe -m pytest tests/test_analysis_ui.py -q``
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
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from src.ui import analysis_page as ap  # noqa: E402
from src.ui import chart_widgets as cw  # noqa: E402
from src.ui import theme  # noqa: E402

# ---------------------------------------------------------------- 夹具
@pytest.fixture(scope="session")
def qapp():
    """会话级 QApplication（offscreen）+ 浅色主题基线。"""
    app = QApplication.instance() or QApplication([])
    theme.configure_application(app)
    yield app


@pytest.fixture(autouse=True)
def restore_light_theme(qapp):
    """每个用例结束恢复浅色，避免污染其它 GUI 测试。"""
    yield
    theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)


def pump(app, rounds: int = 4) -> None:
    """驱动事件循环若干轮（异步取数 / 布局 / 重绘都需要）。"""
    for _ in range(rounds):
        app.processEvents()


def mean_luma(pixmap) -> float:
    """图片平均亮度（0–255）：判断深浅色是否真的换了。"""
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_RGB32)
    total = 0.0
    count = 0
    for y in range(0, image.height(), 7):
        for x in range(0, image.width(), 7):
            color = image.pixelColor(x, y)
            total += color.red() * 0.299 + color.green() * 0.587 + color.blue() * 0.114
            count += 1
    return total / max(1, count)


# ---------------------------------------------------------------- 快照构造
def make_month(month: str, *, empty: bool = False, n: int = 400, n30: int = 320,
               rate30: float = 90.0, per100: float = 8.0, strict: float = 5.5) -> dict:
    """一月一行，字段与 ``analysis_agg._monthly_from_battles`` 一致。"""
    return {
        "month": month, "year": int(month[:4]),
        "n": 0 if empty else n, "slots": 0 if empty else n * 30,
        "hit_battles": 0 if empty else int(n * rate30 / 100.0),
        "hit_battle_pct": 0.0 if empty else rate30,
        "hits": 0 if empty else int(n * per100 * 30 / 100.0),
        "hits_per_100_slots": 0.0 if empty else per100,
        "hits_per_battle": 0.0 if empty else 2.5,
        "strict_hits": 0 if empty else int(n * strict * 30 / 100.0),
        "strict_hit_battles": 0 if empty else int(n * 0.7),
        "strict_hits_per_100_slots": 0.0 if empty else strict,
        "n30": 0 if empty else n30,
        "slots30": 0 if empty else n30 * 30,
        "hit_battles30": 0 if empty else int(n30 * rate30 / 100.0),
        "hit_rate30_pct": 0.0 if empty else rate30,
        "hits30": 0 if empty else n30 * 2,
        "strict_hits30": 0 if empty else n30,
        "hits_per_battle30": 0.0 if empty else 2.7,
        "empty": bool(empty),
    }


def default_months() -> list:
    """25 个有数据的月 + 2026-02~07 连续 6 个空月（复刻真实库的空档形态）。"""
    months = []
    for year in (2024, 2025):
        for month in range(1, 13):
            key = "%d-%02d" % (year, month)
            if key < "2024-05":
                continue
            months.append(make_month(key, rate30=88.0 + (month % 7), per100=7.0 + month / 10.0,
                                     strict=5.0 + month / 12.0))
    for month in range(1, 13):
        key = "2026-%02d" % month
        empty = 2 <= month <= 7
        months.append(make_month(key, empty=empty, rate30=86.0 + month / 3.0,
                                 per100=8.0 - month / 8.0, strict=5.0 - month / 20.0))
    return months


def make_ban_counts(*, empty: bool = False) -> dict:
    """封禁次数分布快照块（结构 = ``AppService.get_analysis_snapshot`` 的 ``ban_counts``）。

    默认值对齐 2026-12-01 真实库基线（用户核对过）：过滤后 305,031 个昵称 /
    322,896 条；1/2/3/4/≥5 次 = 288,187 / 15,846 / 975 / 23 / 0；封神榜并列 4 次。
    """
    buckets = [0, 0, 0, 0, 0] if empty else [288187, 15846, 975, 23, 0]
    nicknames = sum(buckets)
    top = [] if empty else [
        {"nickname": "1665", "count": 4, "last_day": "2023-08-30",
         "last_reason": "违规使用插件"},
        {"nickname": "7UP零度", "count": 4, "last_day": "2023-08-30",
         "last_reason": "违规使用插件"},
        {"nickname": "???????宏哥", "count": 4, "last_day": "2023-08-30",
         "last_reason": "违规使用插件"},
    ]
    return {
        "scope": "all",
        "records_raw": 0 if empty else 322957,
        "nicknames_raw": 0 if empty else 305056,
        "records": 0 if empty else 322896,
        "nicknames": nicknames,
        "bucket_starts": [1, 2, 3, 4, 5],
        "buckets": buckets,
        "bucket_pct": [round(value * 100.0 / nicknames, 2) if nicknames else 0.0
                       for value in buckets],
        "bucket_records": [0, 0, 0, 0, 0] if empty else [288187, 31692, 2925, 92, 0],
        "max_count": 0 if empty else 4,
        "top": top,
        "filtered": {"excel_records": 0 if empty else 54,
                     "excel_nicknames": 0 if empty else 23,
                     "empty_records": 0 if empty else 2,
                     "empty_nicknames": 0 if empty else 1,
                     "single_digit_records": 0 if empty else 5,
                     "single_digit_nicknames": 0 if empty else 1},
        "dropped": [] if empty else [
            {"nickname": "#NAME?", "count": 32, "reason": "Excel 公式错误值"},
            {"nickname": "0", "count": 5, "reason": "单个数字"},
        ],
        "gap": {"question_records": 0 if empty else 722,
                "question_nicknames": 0 if empty else 638,
                "empty_records": 0 if empty else 2,
                "empty_nicknames": 0 if empty else 1,
                "records": 0 if empty else 724,
                "nicknames": 0 if empty else 639,
                "share_pct": 0.0 if empty else 0.22,
                "wgid_records": 0, "wgid_total": 200},
        "suspicious": {"digits_nicknames": 0 if empty else 311,
                       "digits_records": 0 if empty else 360,
                       "questions_nicknames": 0 if empty else 638,
                       "questions_records": 0 if empty else 722,
                       "items": [], "total": 0, "min_count": 2, "why": "保留"},
        "note": "按原始昵称聚合（同名不同人无法区分）",
    }


def make_snapshot(*, months=None, demo: bool = False, empty: bool = False,
                  battles: int = 13033, hits: int = 33010) -> dict:
    """结构完整的整页快照（不读库；数字是示例值，不是真实库结论）。"""
    months = [] if empty else (default_months() if months is None else months)
    n30 = sum(int(item.get("n30") or 0) for item in months)
    slots = sum(int(item.get("slots") or 0) for item in months)
    hit_battles = sum(int(item.get("hit_battles") or 0) for item in months)
    strict_battles = sum(int(item.get("strict_hit_battles") or 0) for item in months)
    strict_hits = sum(int(item.get("strict_hits") or 0) for item in months)
    total_battles = 0 if empty else battles
    total_hits = 0 if empty else hits

    def _pct(part, whole, digits=2):
        return round(float(part) * 100.0 / float(whole), digits) if whole else 0.0

    totals = {
        "battles": total_battles,
        "slots": 0 if empty else 359134,
        "hit_battles": 0 if empty else 11178,
        "hit_battle_pct": 0.0 if empty else 85.77,
        "hits": total_hits,
        "hits_per_100_slots": 0.0 if empty else 9.19,
        "hits_per_battle": 0.0 if empty else 2.533,
        "id_hits": 0 if empty else 6,
        "nickname_hits": total_hits if not empty else 0,
        "peak_hits": 0 if empty else 17,
        "peak_battles": 0 if empty else 3,
        "peak_examples": [],
        "strict_hits": 0 if empty else 22940,
        "strict_hit_battles": 0 if empty else 9251,
        "strict_hit_battle_pct": 0.0 if empty else 70.98,
        "strict_hits_per_100_slots": 0.0 if empty else 6.39,
        "strict_hits_per_battle": 0.0 if empty else 1.76,
        "strict_id_hits": 0 if empty else 6,
        "strict_nickname_hits": 0 if empty else 22934,
        "standard": {
            "battles": 0 if empty else n30,
            "slots": 0 if empty else n30 * 30,
            "hit_battles": 0 if empty else int(n30 * 0.905),
            "hit_battle_pct": 0.0 if empty else 90.5,
            "hits": 0 if empty else int(n30 * 2.81),
            "hits_per_battle": 0.0 if empty else 2.81,
            "hits_per_100_slots": 0.0 if empty else 9.36,
            "strict_hits": 0 if empty else int(n30 * 1.9),
            "strict_hit_battles": 0 if empty else int(n30 * 0.74),
            "strict_hit_battle_pct": 0.0 if empty else 74.2,
        },
    }
    bins = [0] * 18
    bins[0], bins[1], bins[2], bins[3], bins[4] = 997, 2400, 2100, 1882, 1265
    bins[5], bins[6], bins[7], bins[8], bins[9] = 780, 420, 240, 155, 111
    bins[10], bins[11], bins[12], bins[17] = 70, 40, 25, 3
    bin_total = sum(bins)
    buckets = {"zero": bins[0], "one_to_three": sum(bins[1:4]), "four": bins[4],
               "five_to_nine": sum(bins[5:10]), "ten_plus": sum(bins[10:])}
    distribution = {
        "standard30": {
            "bins": bins, "overflow": 0, "n": 0 if empty else bin_total,
            "hits_total": 0 if empty else 29433, "mean": 2.81, "median": 2,
            "p25": 1, "p75": 4, "max": 17,
            "buckets": buckets,
            "bucket_pct": {key: round(value * 100.0 / bin_total, 2)
                           for key, value in buckets.items()},
            "note": "离散计数直方图，箱宽 = 1 人",
        },
    }
    distribution["all"] = dict(distribution["standard30"])
    distribution["epic60"] = dict(distribution["standard30"])
    tanks = [
        {"code": "ELC EVEN 90", "name": "ELC EVEN 90", "hit_rows": 992,
         "hit_share_pct": 3.01, "all_rows": 4847, "all_share_pct": 1.35, "lift": 2.23},
        {"code": "59式", "name": "59式", "hit_rows": 802, "hit_share_pct": 2.43,
         "all_rows": 5134, "all_share_pct": 1.43, "lift": 1.70},
        {"code": "蟋蟀15", "name": "“蟋蟀”15", "hit_rows": 551, "hit_share_pct": 1.67,
         "all_rows": 7039, "all_share_pct": 1.96, "lift": 0.85},
    ]
    batches = [
        {"day": "2020-08-14", "n": 13543, "cumulative": 13543},
        {"day": "2021-10-25", "n": 93561, "cumulative": 161304},
        {"day": "2022-06-30", "n": 8000, "cumulative": 169304},
        {"day": "2026-11-25", "n": 151, "cumulative": 322957},
    ]
    by_year = [
        {"year": 2020, "n": 13543, "reasons": {"脚本": 1639, "插件": 9533, "其他违规": 2371},
         "shares": {"脚本": 12.1, "插件": 70.4, "其他违规": 17.5}},
        {"year": 2021, "n": 176570, "reasons": {"脚本": 154059, "插件": 10947, "其他违规": 11564},
         "shares": {"脚本": 87.2, "插件": 6.2, "其他违规": 6.6}},
        {"year": 2024, "n": 14292, "reasons": {"脚本": 2229, "插件": 12063, "其他违规": 0},
         "shares": {"脚本": 15.6, "插件": 84.4, "其他违规": 0.0}},
    ]
    snapshot = {
        "schema": "analysis_snapshot_v2",
        "demo": bool(demo),
        "generated_at": "2026-12-01T19:00:00+08:00",
        "range": {
            "key": "all", "label": "全部", "start": "2024-05-12", "end": "2026-11-30",
            "reference": "2026-11-30", "battles": total_battles,
            "months": len(months), "months_with_data":
                sum(1 for item in months if not item.get("empty")),
            "empty": bool(empty),
        },
        "meta": {"duration_ms": 43.5, "cached": True, "standard_player_count": 30,
                 "distribution_bins": 18, "tank_top_n": 15, "tank_min_hit_rows": 100,
                 "player_top_n": 10, "range_keys": ["all", "12m", "6m", "90d"],
                 "scope": {"kpi": "range", "monthly": "range", "distribution": "range",
                           "players": "range", "tanks": "all", "bans": "all"}},
        "totals": totals,
        "monthly": months,
        "distribution": distribution,
        "tanks": [] if (empty or demo) else tanks,
        "tank_meta": {"top_n": 15, "min_hit_rows": 100, "tanks_total": 980,
                      "tanks_above_threshold": 72, "scope": "all",
                      "note": "车型维度按全期样本"},
        "bans": {
            "total": 0 if (empty or demo) else 322957, "batch_count": 0 if (empty or demo) else 4,
            "first_day": "" if (empty or demo) else "2020-08-14",
            "last_day": "" if (empty or demo) else "2026-11-25",
            "batches": [] if (empty or demo) else batches,
            "by_year": [] if (empty or demo) else by_year,
            "reasons": {"脚本": 157927, "插件": 32543, "其他违规": 13935},
            "reason_shares": {"脚本": 48.9, "插件": 10.1, "其他违规": 4.3},
            "wgid_records": 200, "mojibake_records": 1363,
            "note": "原因已归一为 3 类",
        },
        "ban_counts": make_ban_counts(empty=empty or demo),
        "players": {
            "distinct_nicknames": 0 if (empty or demo) else 17203,
            "with_dbid": 0 if (empty or demo) else 9545,
            "dbid_accounts": 0 if (empty or demo) else 9545,
            "repeats": {"once": 10070, "ge2": 7133, "ge5": 1030, "ge10": 186},
            "top": [] if (empty or demo) else [
                {"nickname": "碉堡的小锤子", "battles": 35, "has_dbid": True,
                 "reason": "脚本", "reason_counts": {"脚本": 1, "插件": 0, "其他违规": 0},
                 "reason_exact": True},
                {"nickname": "送钱机器", "battles": 30, "has_dbid": True,
                 "reason": "脚本", "reason_counts": {"脚本": 1, "插件": 0, "其他违规": 0},
                 "reason_exact": True},
                {"nickname": "莫是鸢鸟空城在", "battles": 26, "has_dbid": True,
                 "reason": "插件", "reason_counts": {"脚本": 0, "插件": 1, "其他违规": 0},
                 "reason_exact": True},
            ],
            "by_team": {"team1": 16136, "team2": 16802, "other": 0,
                        "team1_pct": 49.0, "team2_pct": 51.0, "total": 32938,
                        "note": "数据库不存录像者所在队伍"},
            "note": "按规范化昵称归并",
        },
        "quality": {
            "battles": total_battles, "undated_battles": 0,
            "partial_battles": 1541, "complete_battles": 11492, "partial_pct": 11.82,
            "player_rows": 359134, "dbid_rows": 11492, "dbid_coverage_pct": 3.2,
            "dbid_accounts": 9545, "tank_rows": 348627, "tank_coverage_pct": 97.08,
            "wgid_records": 200, "wgid_coverage_pct": 0.06,
            "users_prefix": {"records": 463, "nicknames": 463, "with_wgid": 0},
            "strict_basis": {"hits": total_hits, "id_hits": 6,
                             "strict_hits": 0 if empty else 22940,
                             "strict_nickname_hits": 0 if empty else 22934,
                             "gap_hits": 0 if empty else 10070,
                             "strict_share_pct": 0.0 if empty else 69.49},
            "notes": {"hit": "ID 优先 + 昵称兜底", "strict": "严格口径是下限，不是真值",
                      "interval": "不是统计置信区间", "partial": "partial 局只可能昵称命中",
                      "reason": "官方公告原因，已归一为 3 类", "tank": "车型取全期样本",
                      "team": "只给两侧计数", "range": "基准 = 库内最近一局日期"},
        },
    }
    return snapshot


class FakeService:
    """服务替身：实现 ``get_analysis_snapshot``，可选延时 / 报错 / 记录调用。"""

    is_mock = False
    mode = "real"

    def __init__(self, snapshots=None, *, error: Exception = None, delay: float = 0.0,
                 default=None) -> None:
        self.snapshots = dict(snapshots or {})
        self.default = default
        self.error = error
        self.delay = float(delay)
        self.calls: list = []

    def get_analysis_snapshot(self, range_key: str = "all") -> dict:
        self.calls.append(str(range_key))
        if self.delay:
            time.sleep(self.delay)
        if self.error is not None:
            raise self.error
        snapshot = self.snapshots.get(str(range_key), self.default)
        if snapshot is None:
            raise AssertionError("未预置范围快照：%s" % range_key)
        return snapshot


def build_page(service=None, width: int = 1672, height: int = 930):
    page = ap.AnalysisPage(service)
    page.resize(width, height)
    page.show()
    return page


def load_page(service=None, width: int = 1672, height: int = 930):
    """建页 + 等取数完成（大多数用例的公共前奏）。"""
    page = build_page(service, width, height)
    if service is not None:
        assert page.wait_until_loaded(30000), "后台取数超时"
    return page


# ---------------------------------------------------------------- S1 图表基座
def test_axis_scale_is_integer_and_strictly_above_peak():
    """Y 轴整数量程：顶线 = 步长 × 格数、严格高于峰值、格数 ≥ 3。

    弄红：把 ``_scale_with_steps`` 的 ``top <= peak`` 改成 ``<``（峰值贴顶）或把
    ``AXIS_STEPS`` 换成浮点步长（整数刻度断言失败）。
    """
    assert cw.axis_scale(0) == (4.0, 1.0, 4)
    for peak in range(1, 41):
        top, step, ticks = cw.axis_scale(peak)
        assert step == int(step) and step >= 1, "人数刻度必须是整数步长：%s" % (peak,)
        assert top == step * ticks, "顶线必须正好等于步长 × 格数：%s" % (peak,)
        assert top > peak, "顶线必须严格高于峰值（峰点不贴顶）：%s" % (peak,)
        assert ticks >= 3, "格数太少会看不出起伏：%s" % (peak,)


def test_nice_scale_allows_half_steps():
    """浮点量程（每 100 席位）：步长取自 FLOAT_STEPS，顶线仍严格高于峰值。

    弄红：把 ``nice_scale`` 里的 ``FLOAT_STEPS`` 换成整数步长 —— 12.84 会被抬到
    16（步长 4），断言 ``step < 5`` 失败。
    """
    top, step, ticks = cw.nice_scale(12.84)
    assert top > 12.84
    assert top == pytest.approx(step * ticks)
    assert step in cw.FLOAT_STEPS
    assert step <= 5.0
    assert cw.nice_scale(0) == (4.0, 1.0, 4)


def test_segment_runs_break_on_empty_months():
    """空月断线：连续有数据的月份才连成一段。

    弄红：把 ``segment_runs`` 改成「遇到空月继续连」—— 下面会返回 1 段。
    """
    assert cw.segment_runs([True, True, False, True]) == [(0, 1), (3, 3)]
    assert cw.segment_runs([False, False]) == []
    assert cw.segment_runs([True, True, True]) == [(0, 2)]


def test_x_tick_indices_keep_first_and_last():
    """X 轴刻度：至少首尾两点，宽度越小标签越少。"""
    wide = cw.x_tick_indices(1000, 1800)
    narrow = cw.x_tick_indices(1000, 200)
    assert wide[0] == 0 and wide[-1] == 999
    assert narrow[0] == 0 and narrow[-1] == 999
    assert len(narrow) < len(wide)
    assert cw.x_tick_indices(1, 900) == [0]
    assert cw.x_tick_indices(0, 900) == []


# ---------------------------------------------------------------- S1 趋势双面板
def test_trend_chart_breaks_lines_on_empty_months(qapp):
    """空月必须断线：25+6 个月的序列里 2026-02~07 为空 ⇒ 两段折线、空档文案。

    弄红：把 ``TrendChart._paint_series`` 里按 ``segment_runs`` 分段改回"一条 path
    连到底"，``segments()`` 会变成 1，本用例直接红。
    """
    chart = cw.TrendChart()
    chart.resize(1500, 560)
    chart.set_monthly(default_months())
    assert chart.month_count() == len(default_months())
    assert chart.segments(cw.PANEL_A) == 2
    assert chart.segments(cw.PANEL_B) == 2
    assert chart.empty_months() == ["2026-02", "2026-03", "2026-04",
                                   "2026-05", "2026-06", "2026-07"]
    assert chart.gap_text() == "26-02~26-07 无录像"
    # 空月没有坐标点（调用方据此跳过）
    empty_index = [index for index, item in enumerate(chart.months())
                   if item.get("month") == "2026-03"][0]
    assert chart.y_at(cw.PANEL_A, chart.months()[empty_index].get("hit_rate30_pct")) == \
        chart.panel_rect(cw.PANEL_A).bottom()
    chart.deleteLater()


def test_trend_chart_axis_and_geometry(qapp):
    """面板 A 固定 0–100%（步长 25），面板 B 按峰值取量程；坐标符合比例。

    弄红：把面板 A 的量程改成自动 —— ``axis_top("a")`` 不再是 100、格数不再是 4。
    """
    chart = cw.TrendChart()
    chart.resize(1500, 560)
    chart.set_monthly(default_months())
    assert chart.axis_top(cw.PANEL_A) == 100.0
    assert chart.axis_step(cw.PANEL_A) == 25.0
    assert chart.axis_ticks(cw.PANEL_A) == 4
    peak_b = max(float(item.get("hits_per_100_slots") or 0) for item in chart.months())
    assert chart.axis_top(cw.PANEL_B) > peak_b   # 峰值必须不贴顶
    rect_a = chart.panel_rect(cw.PANEL_A)
    rect_b = chart.panel_rect(cw.PANEL_B)
    assert rect_a.bottom() < rect_b.top(), "两个面板不能重叠"
    assert chart.strip_rect().top() > rect_b.bottom()
    # 0% 在底线、100% 在顶线；x 按月份等距
    assert chart.y_at(cw.PANEL_A, 0) == pytest.approx(rect_a.bottom())
    assert chart.y_at(cw.PANEL_A, 100) == pytest.approx(rect_a.top())
    first_x = chart.point_at(cw.PANEL_A, 0)[0]
    second_x = chart.point_at(cw.PANEL_A, 1)[0]
    assert second_x - first_x == pytest.approx(rect_a.width() / (chart.month_count() - 1))
    chart.deleteLater()


def test_trend_chart_hover_and_annotations(qapp):
    """悬停四行给出月份 / A / B 全口径 / B 严格口径；端点有直接标注。

    弄红：把 ``hover_lines`` 里的严格口径行删掉 —— 断言失败。
    """
    chart = cw.TrendChart()
    chart.resize(1500, 560)
    chart.set_monthly(default_months())
    lines = chart.hover_lines(0)
    assert lines[0][1] is True
    assert "2024-01" not in lines[0][0]
    assert "全部" in lines[0][0]
    assert lines[1][0].startswith("A 有命中局")
    assert "B 全口径" in lines[2][0]
    assert "严格口径" in lines[3][0] and "下限" in lines[3][0]
    empty_index = [index for index, item in enumerate(chart.months())
                   if item.get("empty")][0]
    empty_lines = chart.hover_lines(empty_index)
    assert "无录像" in empty_lines[0][0]
    annotations = chart.annotation_texts()
    assert any(text.endswith("%") for text in annotations), annotations
    assert any("严格" in text for text in annotations), annotations
    chart.deleteLater()


def test_trend_chart_empty_state(qapp):
    """没有月度数据时画居中空态，不抛异常（整页另有空态）。"""
    chart = cw.TrendChart()
    chart.resize(900, 400)
    chart.set_monthly([])
    assert chart.has_data() is False
    assert chart.month_count() == 0
    chart.set_empty_text(ap.FILTER_EMPTY_TITLE)
    assert chart.empty_text() == ap.FILTER_EMPTY_TITLE
    pixmap = chart.grab()
    assert pixmap.width() == 900 and pixmap.height() == 400
    chart.deleteLater()


# ---------------------------------------------------------------- S1 KPI 条
def test_kpi_strip_matches_snapshot_totals(qapp):
    """5 张 KPI 卡的数字全部来自快照 totals（不重算、不改口径）。

    弄红：把第 2 卡改成 ``strict_hit_battle_pct`` —— 期望的 85.8% 变成 71.0%。
    """
    strip = cw.KpiStrip()
    strip.resize(1600, 96)
    strip.set_snapshot(make_snapshot())
    values = strip.value_texts()
    assert values[0] == "13,033 局"
    assert values[1] == "85.8%"
    assert values[2] == "9.19"
    assert values[3] == "2.53 人/局"
    assert values[4] == "71.0%–85.8%"
    cards = strip.cards()
    assert cards[0].sub1_text() == "2024-05-12 ~ 2026-11-30"
    assert "11,178" in cards[1].sub1_text()
    assert "90.5%" in cards[1].sub2_text()
    assert "6.39" in cards[2].sub2_text()
    assert "17 人" in cards[3].sub2_text() and "3 局" in cards[3].sub2_text()
    assert "不是统计置信区间" in cards[4].sub2_text()
    assert cards[4].range_bar is not None
    assert cards[4].range_bar.value_span() == (70.98, 85.77)
    strip.deleteLater()


def test_kpi_strip_tolerates_missing_or_empty_snapshot(qapp):
    """快照缺字段 / 空库时 KPI 显示占位短横，绝不抛异常（空库首启不能崩）。"""
    strip = cw.KpiStrip()
    strip.set_snapshot({})
    assert strip.value_texts()[0] == "0 局"
    assert strip.value_texts()[1] == "—"
    strip.set_snapshot(None)
    assert strip.value_texts()[4] == "—–—"
    strip.deleteLater()


# ---------------------------------------------------------------- S1 页面：异步 / 三态
def test_page_loads_snapshot_asynchronously(qapp):
    """取数走后台线程：``loading`` 先为真（骨架页），完成后切到内容页。

    弄红：把 ``_start_load`` 改回同步调用 —— 刷新后 ``loading`` 立刻为假、
    ``calls`` 已 +1，第一条断言就红。
    """
    service = FakeService({"all": make_snapshot()}, delay=0.15)
    page = build_page(service)
    page.refresh()
    assert page.loading is True
    assert page.stack.currentWidget() is page.skeleton_page
    assert page.wait_until_loaded(30000)
    pump(qapp)
    assert service.calls == ["all"], "取数必须恰好发生一次（在后台线程里）"
    assert page.loading is False
    assert page.stack.currentWidget() is page.scroll
    assert page.snapshot is not None
    assert page.loaded_range_key() == "all"
    page.close()
    page.deleteLater()


def test_page_refresh_does_not_requery_same_range(qapp):
    """同一范围已加载 ⇒ ``refresh()`` 不再查库（切页回来不该再等 1.6 秒）。

    弄红：把 ``refresh`` 里的 ``self._snapshot_key == key`` 早退删掉 —— ``calls`` 变 2。
    """
    service = FakeService({"all": make_snapshot()})
    page = load_page(service)
    assert service.calls == ["all"]
    page.refresh()
    page.wait_until_loaded(30000)
    assert service.calls == ["all"], "同范围重复 refresh 不得再查库"
    page.reload()
    page.wait_until_loaded(30000)
    assert service.calls == ["all", "all"], "reload() 必须强制重取"
    page.close()
    page.deleteLater()


def test_page_range_switch_queries_that_range(qapp):
    """切范围 = 换 ``range_key`` 重新取数，并把新快照填进图。

    弄红：把 ``_on_range_changed`` 改成只改下拉不取数 —— ``calls`` 不会记录 ``6m``。
    """
    snapshots = {"all": make_snapshot(),
                 "6m": make_snapshot(months=[make_month("2026-%02d" % m) for m in range(6, 12)])}
    service = FakeService(snapshots)
    page = load_page(service)
    page.set_range_key("6m")
    assert page.wait_until_loaded(30000)
    assert service.calls == ["all", "6m"]
    assert page.range_key() == "6m"
    assert page.trend_chart.month_count() == 6
    page.close()
    page.deleteLater()


def test_page_stale_result_is_discarded(qapp):
    """快速切范围时旧请求晚到 ⇒ 丢弃（否则图会显示上一个范围的数）。

    弄红：把 ``_on_loaded`` 里的 ``key != self.range_key()`` 早退删掉 —— 最终
    ``loaded_range_key()`` 会回到 ``all``，断言失败。
    """
    snapshots = {"all": make_snapshot(), "90d": make_snapshot()}
    service = FakeService(snapshots, delay=0.05)
    page = build_page(service)
    page.set_range_key("90d")
    # 第一次取数还在跑时立刻改回 all（模拟"点太快"）
    page.set_range_key("all")
    page.wait_until_loaded(30000)
    assert page.loaded_range_key() == "all"
    page.close()
    page.deleteLater()


def test_page_error_shows_notice_and_keeps_layout(qapp):
    """取数失败：顶部错误条 + 整页错误空态，不崩、不白屏、可重试。

    弄红：把 ``_apply_view`` 里的 ``self.notice.setVisible`` 去掉 —— 错误条不可见。
    """
    service = FakeService({}, error=RuntimeError("数据库被占用：locked"))
    page = load_page(service)
    assert page.last_error and "locked" in page.last_error
    assert page.notice.isVisible() is True
    assert "锁定" not in page.notice_label.text()   # 原文照搬，不翻译
    assert "locked" in page.notice_label.text()
    assert page.stack.currentWidget() is page.empty_page
    assert page.empty_title.text() == ap.ERROR_TITLE
    page.close()
    page.deleteLater()


def test_page_without_service_shows_error(qapp):
    """``service=None``：报「尚未连接数据服务」，不抛异常。"""
    page = load_page(None)
    assert page.last_error == ap.NO_SERVICE_ERROR
    assert page.stack.currentWidget() is page.empty_page
    page.close()
    page.deleteLater()


def test_page_empty_snapshot_shows_empty_state(qapp):
    """空库（``range.empty``）：整页空态 + 引导去刷新录像。"""
    page = load_page(FakeService({"all": make_snapshot(empty=True)}))
    assert page.stack.currentWidget() is page.empty_page
    assert page.empty_title.text() == ap.EMPTY_TITLE
    assert "刷新录像" in page.empty_hint.text()
    assert page.empty_action.isVisible() is False
    page.close()
    page.deleteLater()


def test_page_never_shows_horizontal_scrollbar(qapp):
    """**绝不横向滚动**：1920（内容宽 1672）与窄窗 1200 下横向滚动条范围都为 0。

    弄红：把 ``_build_scroll`` 的 ``ScrollBarAlwaysOff`` 改成 ``AsNeeded`` 且给内容设
    ``setMinimumWidth(2000)`` —— 横向范围 > 0。
    """
    page = load_page(FakeService({"all": make_snapshot()}), width=1672, height=930)
    pump(qapp)
    assert page.horizontal_scroll_width() == 0
    assert page.scroll.horizontalScrollBar().isVisible() is False
    page.resize(1200, 900)
    pump(qapp)
    assert page.horizontal_scroll_width() == 0
    page.resize(1920, 1080)
    pump(qapp)
    assert page.horizontal_scroll_width() == 0
    page.close()
    page.deleteLater()


def test_page_renders_in_light_and_dark(qapp):
    """深浅色两档都能画，且整页平均亮度差异显著（色值硬编码时必红）。

    弄红：把 ``chart_widgets.theme_color`` 改成返回固定 ``#2563eb`` 之外还硬编码底色，
    两张图亮度差会小于 120。
    """
    page = load_page(FakeService({"all": make_snapshot()}), width=1672, height=930)
    pump(qapp)
    theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)
    pump(qapp)
    light = mean_luma(page.grab())
    theme.apply_theme(qapp, theme.THEME_MODE_DARK)
    pump(qapp)
    dark = mean_luma(page.grab())
    assert light > 190, "浅色主题底色应接近白（实测 %.1f）" % light
    assert dark < 90, "深色主题底色应接近深蓝灰（实测 %.1f）" % dark
    assert light - dark > 120, "深浅色差异过小（%.1f vs %.1f）" % (light, dark)
    page.close()
    page.deleteLater()


def test_page_theme_signal_repaints_charts(qapp):
    """订阅 ``THEME_NOTIFIER``：广播后自绘图表拿到新色（不重启也换肤）。

    弄红：把 ``_connect_theme`` 里 connect 那行删掉 —— 广播后 ``refresh_theme`` 不被调用。
    """
    page = load_page(FakeService({"all": make_snapshot()}), width=1672, height=930)
    pump(qapp)
    calls = []
    original = page.trend_chart.refresh_theme
    page.trend_chart.refresh_theme = lambda: (calls.append(1), original())[1]
    theme.apply_theme(qapp, theme.THEME_MODE_DARK)
    pump(qapp)
    assert calls, "主题广播必须触发图表重绘"
    theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)
    pump(qapp)
    page.close()
    page.deleteLater()


def test_page_range_options_and_labels(qapp):
    """时间范围四项与用户拍板一致（全部 / 近 12 个月 / 近 6 个月 / 近 90 天）。"""
    page = build_page(None)
    labels = [page.range_combo.itemText(index) for index in range(page.range_combo.count())]
    keys = [page.range_combo.itemData(index) for index in range(page.range_combo.count())]
    assert labels == ["全部", "近 12 个月", "近 6 个月", "近 90 天"]
    assert keys == ["all", "12m", "6m", "90d"]
    assert page.range_key() == "all"
    page.close()
    page.deleteLater()


def test_page_trend_footer_states_empty_month_rule(qapp):
    """趋势图注必须写明「空月断线不补零」与「严格口径是下限」。

    弄红：把 ``_update_trend_texts`` 里的 gap 分支删掉 —— 图注不再提断线。
    """
    page = load_page(FakeService({"all": make_snapshot()}), width=1672, height=930)
    footer = page.trend_card.footer_text()
    assert "断线" in footer or "断开" in footer
    assert "不补零" in footer
    assert "下限" in footer
    assert "不是统计置信区间" in footer
    assert "10,473" not in footer   # 造的数据不是真实库口径，别把示例数字当结论
    page.close()
    page.deleteLater()


def test_page_content_taller_than_viewport_scrolls_vertically(qapp):
    """整页比视口高 ⇒ 允许纵向滚动；滚动到底不改变横向范围（仍为 0）。"""
    page = load_page(FakeService({"all": make_snapshot()}), width=1672, height=700)
    pump(qapp)
    assert page.content_height() > page.viewport_height()
    assert page.vertical_scroll_max() > 0
    bar = page.scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    pump(qapp)
    assert page.horizontal_scroll_width() == 0
    page.close()
    page.deleteLater()


# ---------------------------------------------------------------- S2 直方图
def test_histogram_bins_and_bar_geometry(qapp):
    """18 根柱（0–17 人）、合计 = n、柱长与频数成正比、柱间留 1 px。

    弄红：把 ``HistogramChart.bar_rect`` 的高度改成固定值 —— 柱高不再与频数成比例。
    """
    chart = cw.HistogramChart()
    chart.resize(1100, 320)
    chart.set_distribution(make_snapshot()["distribution"]["standard30"])
    assert chart.bar_count() == 18
    assert len(chart.bins()) == 18
    assert sum(chart.bins()) == chart.total(), "18 个箱的频数必须合计 = n"
    assert 10000 <= chart.total() <= 11000
    top = chart.bar_rect(1)
    low = chart.bar_rect(9)
    assert chart.bins()[1] > chart.bins()[9]
    assert top.height() > low.height()
    # 柱高比例 = 频数比例（同一尺子）
    assert top.height() / low.height() == pytest.approx(
        chart.bins()[1] / chart.bins()[9], rel=1e-6)
    # 柱间 1 px：相邻柱之间正好是 HISTOGRAM_GAP
    assert chart.bar_rect(1).left() - chart.bar_rect(0).right() == pytest.approx(
        cw.HISTOGRAM_GAP)
    assert chart.bins()[0] == 997 and chart.bins()[17] == 3
    chart.deleteLater()


def test_histogram_mean_and_median_markers(qapp):
    """均值 / 中位数竖线位置 = 对应的人数 × 箱宽（不是固定摆位）。

    弄红：把 ``value_x`` 里的 ``value + 0.5`` 去掉 —— 竖线整体左移半箱。
    """
    chart = cw.HistogramChart()
    chart.resize(1100, 320)
    chart.set_distribution(make_snapshot()["distribution"]["standard30"])
    rect = chart.plot_rect()
    slot = rect.width() / 18.0
    assert chart.mean_x() == pytest.approx(rect.left() + slot * (2.81 + 0.5))
    assert chart.median_x() == pytest.approx(rect.left() + slot * (2 + 0.5))
    assert chart.mean_x() > chart.median_x(), "均值 2.81 必须在中位数 2 右侧"
    lines = chart.hover_lines(0)
    assert "0 人" in lines[0][0] and "997" in lines[0][0] and "9.5%" in lines[0][0]
    chart.deleteLater()


# ---------------------------------------------------------------- S3 横条 / 堆叠 / 面积
def test_hbar_bar_width_proportional_to_value(qapp):
    """横条长度与数值成正比、Top1 高亮、行内竖标位置 = marker 值。

    弄红：把 ``bar_rect`` 的宽度改成固定值 —— 3.01% 与 1.67% 的条一样长。
    """
    snap = make_snapshot()
    rows = [{"label": item["name"], "value": item["hit_share_pct"],
             "value_text": "%.2f%%" % item["hit_share_pct"],
             "marker": item["all_share_pct"], "highlight": index == 0}
            for index, item in enumerate(snap["tanks"])]
    chart = cw.HBarChart()
    chart.resize(1400, 420)
    chart.set_rows(rows)
    assert chart.row_count() == 3
    first = chart.bar_rect(0)
    second = chart.bar_rect(1)
    assert first.width() / second.width() == pytest.approx(3.01 / 2.43, rel=1e-6)
    assert first.width() == pytest.approx(chart.bar_width(3.01))
    # 行高固定、行序自上而下
    assert chart.row_rect(0).top() < chart.row_rect(1).top() < chart.row_rect(2).top()
    # 条尾文字在条形右侧，不会压住条形
    assert chart.bars_rect().right() + 6.0 <= chart.width()
    chart.deleteLater()


def test_hbar_value_labels_never_clipped(qapp):
    """**条尾标签一个字符都不许裁**（用户截图红框：`24 局 · 插件 2 条 + 脚本 1 条` 右半截没了）。

    判据：条尾文字的实际像素宽 + 起点 ≤ 控件右边界；数值列宽度 ≥ 最长文字宽。
    弄红：把 ``HBAR_VALUE_WIDTH`` 写死回去（或 ``value_width`` 恒等 150）——
    1920 宽下「我的视角」最长的条尾标签右边界会越过 ``chart.width()``。
    """
    from PySide6.QtGui import QFontMetrics

    long_rows = [
        {"label": "碉堡的小锤子", "value": 35.0,
         "value_text": "35 局 · 插件 2 条 ＋ 脚本 1 条", "highlight": True},
        {"label": "送钱机器", "value": 30.0, "value_text": "30 局 · 脚本"},
        {"label": "莫是鸢鸟空城在", "value": 26.0, "value_text": "26 局 · 插件"},
    ]
    chart = cw.HBarChart()
    chart.resize(900, 420)
    chart.set_rows(long_rows)
    metrics = QFontMetrics(chart.font_of(cw.AXIS_FONT_PT, bold=True))
    widest = max(metrics.horizontalAdvance(row["value_text"]) for row in long_rows)
    assert chart.value_width() >= widest + 6.0, "数值列必须够放下最长标签"
    for index in range(chart.row_count()):
        text = chart.value_text(index)
        start = chart.bar_rect(index).right() + 6.0
        assert start + metrics.horizontalAdvance(text) <= chart.width() + 0.5, \
            "第 %d 行标签右边界越过控件：%r" % (index, text)
    # 长条（占满条区）时最容易被裁：单独验一次
    top_bar = chart.bar_rect(0)
    assert top_bar.right() + 6.0 + metrics.horizontalAdvance(chart.value_text(0)) \
        <= chart.width() + 0.5
    chart.deleteLater()


def test_page_players_labels_fit_at_1920(qapp):
    """1920×1080 实际页面里「我的视角」每一条条尾标签都完整可见（验收判据）。

    弄红：把 ``HBarChart.value_width`` 改回常量 150 ⇒ 最长那条标签右边界越界、红。
    """
    from PySide6.QtGui import QFontMetrics

    snapshot = make_snapshot()
    snapshot["players"]["top"] = [
        {"nickname": "碉堡的小锤子_很长的名字", "battles": 35, "has_dbid": True,
         "reason": "插件 2 条 ＋ 脚本 1 条"},
        {"nickname": "送钱机器", "battles": 30, "has_dbid": True, "reason": "脚本"},
    ]
    page = load_page(FakeService({"all": snapshot}), width=1920, height=1080)
    pump(qapp)
    chart = page.player_chart
    metrics = QFontMetrics(chart.font_of(cw.AXIS_FONT_PT, bold=True))
    assert chart.row_count() == 2
    for index in range(chart.row_count()):
        text = chart.value_text(index)
        start = chart.bar_rect(index).right() + 6.0
        assert start + metrics.horizontalAdvance(text) <= chart.width() + 0.5, \
            "第 %d 行条尾标签被裁：%r（起点 %.1f / 宽 %.1f / 控件宽 %d）" % (
                index, text, start, metrics.horizontalAdvance(text), chart.width())
    page.close()
    page.deleteLater()


# ---------------------------------------------------------------- S5 对数柱状（封禁次数）
def test_log_bar_chart_uses_log_axis(qapp):
    """封禁次数分布：**对数纵轴**（用户明确「别线性画成 1 次那根柱顶天」）。

    判据：
    - 轴顶 = 10 的整数次幂且严格高于峰值（288,187 → 1,000,000）；
    - 288,187 的柱高 ≈ 5.46/6（对数），**不足绘图区 95%**（线性下会是 100% 顶天）；
    - y_at(1) 落在底线、y_at(10^5) 在 5/6 高度（对数刻度）；
    - 0 人的桶没有柱子（高度 0）。
    弄红：把 ``ratio_of`` 换成线性（amount / top）⇒ 第一条与第三条断言同时红。
    """
    render = [
        {"label": "1 次", "value": 288187, "share_pct": 94.48},
        {"label": "2 次", "value": 15846, "share_pct": 5.19},
        {"label": "3 次", "value": 975, "share_pct": 0.32},
        {"label": "4 次", "value": 23, "share_pct": 0.01},
        {"label": "≥5 次", "value": 0, "share_pct": 0.0},
    ]
    chart = cw.LogBarChart()
    chart.resize(900, 340)
    chart.set_bars(render)
    rect = chart.plot_rect()
    assert chart.bar_count() == 5
    assert chart.axis_top() == 1e6
    assert chart.axis_powers() == [1.0, 10.0, 100.0, 1000.0, 10000.0, 100000.0, 1000000.0]
    heights = [chart.bar_rect(index).height() for index in range(5)]
    assert heights[0] < rect.height() * 0.95, "对数轴下第一根柱不能顶天"
    assert heights[0] > heights[1] > heights[2] > heights[3] > 0
    assert heights[4] == 0, "0 人的桶不画柱子"
    assert heights[0] / rect.height() == pytest.approx(5.4595 / 6.0, abs=0.01)
    assert chart.y_at(1) == pytest.approx(rect.bottom())
    assert rect.bottom() - chart.y_at(1e5) == pytest.approx(rect.height() * 5.0 / 6.0)
    assert chart.y_at(1e6) == pytest.approx(rect.top())
    lines = " ".join(text for text, _bold in chart.hover_lines(0))
    assert "1 次" in lines and "288,187 人" in lines and "94.5%" in lines
    chart.deleteLater()


def test_page_ban_counts_card_bars_and_top10(qapp):
    """第 6 块：封禁次数分布 5 根柱 + 封神榜 Top（第一名高亮、带最近日期与原因）。

    弄红：把 ``_update_ban_counts_texts`` 里的 ``highlight_index`` 删掉 ⇒ 高亮断言红；
    把桶标签改成 0 起 ⇒ 标签断言红。
    """
    page = load_page(FakeService({"all": make_snapshot()}), width=1920, height=1080)
    pump(qapp)
    chart = page.ban_count_chart
    assert chart.bar_count() == 5
    assert [chart.bar_label(index) for index in range(5)] == [
        "1 次", "2 次", "3 次", "4 次", "≥5 次"]
    assert [chart._value(index) for index in range(5)] == [288187, 15846, 975, 23, 0]
    card = page.ban_counts_card
    assert card.number() == 6
    assert "1 次" in card.title_text() and "4 次" in card.title_text()
    assert "对数" in card.subtitle_label.text()
    footer = card.footer_text()
    assert "已排除 61 条" in footer, "过滤必须写在图注里（不许悄悄过滤）"
    assert "Excel" in footer and "问号" in footer and "永久性数据缺口" in footer
    assert "同名不同人无法区分" in footer
    lines = page.ban_count_top.lines()
    assert lines[0].startswith("1. ") and "1665" in lines[0] and "4 次" in lines[0]
    assert "2023-08-30" in lines[0] and "违规使用插件" in lines[0]
    assert lines[1].startswith("2. ")
    labels = page.ban_count_top._lines
    assert labels[0].objectName() == "MetaValue", "第一名要高亮（复用既有 QSS）"
    assert all(label.objectName() == "StatsHint" for label in labels[1:])
    assert "封神榜" in page.ban_count_top.title_label.text()
    page.close()
    page.deleteLater()


def test_page_ban_counts_card_demo_and_empty(qapp):
    """演示数据 / 空库：第 6 块显示空态，不伪造数字。

    弄红：mock 时仍把桶当真实数据画 ⇒ ``has_data()`` 为 True、空态文案消失。
    """
    demo = load_page(FakeService({"all": make_snapshot(demo=True)}), width=1672, height=900)
    assert demo.ban_count_chart.has_data() is False
    assert ap.DEMO_DIMENSION_TEXT in demo.ban_counts_card.title_text()
    assert demo.ban_count_top.lines() == ["当前没有可统计的名单记录。"]
    demo.close()
    demo.deleteLater()
    empty = load_page(FakeService({"all": make_snapshot(empty=True)}), width=1672, height=900)
    assert empty.ban_count_chart.has_data() is False
    empty.close()
    empty.deleteLater()


def test_hbar_elides_long_labels():
    """长车型 / 昵称名按像素截断（左侧类别列可以截断，条尾数值列不许截）。

    弄红：把 ``elide`` 改成直接返回原文 —— 截断后的文字长度不变。
    """
    from PySide6.QtGui import QFont, QFontMetrics

    metrics = QFontMetrics(QFont(theme.FONT_FAMILY, 9))
    long_text = "超级无敌特别长的车型名称 ELC EVEN 90 特别版"
    short = cw.elide(metrics, long_text, 60.0)
    assert short != long_text
    assert short.endswith("…")
    assert cw.elide(metrics, "59式", 200.0) == "59式"


def test_stacked100_rows_sum_to_100(qapp):
    """每行三段合计 100%（标准化的意义就在这），段宽 = 占比 × 条区宽度。

    弄红：把 ``segment_rect`` 的宽度改用绝对条数 —— 段宽不再按 100% 归一。
    """
    chart = cw.Stacked100Chart()
    chart.resize(700, 320)
    chart.set_rows(make_snapshot()["bans"]["by_year"])
    assert chart.row_count() == 3
    bars = chart.bars_rect()
    for index, state in enumerate(chart.rows()):
        total = sum(float(state["shares"].get(name) or 0) for name in chart.reason_order())
        assert total == pytest.approx(100.0, abs=0.05), "每行必须合计 100%：%s" % (state,)
        widths = sum(chart.segment_rect(index, name).width() for name in chart.reason_order())
        assert widths == pytest.approx(bars.width(), rel=1e-6)
    # 2021 脚本 87.2% 是最宽的一段
    script = chart.segment_rect(1, "脚本")
    plugin = chart.segment_rect(1, "插件")
    assert script.width() > plugin.width()
    chart.deleteLater()


def test_stacked100_reason_colors_follow_theme(qapp):
    """三类原因的颜色固定（脚本=accent / 插件=warning / 其他=muted），且跟随主题。

    弄红：把 ``reason_color`` 改成硬编码 ``#2563eb`` —— 深色下不再等于 accent 色值。
    """
    chart = cw.Stacked100Chart()
    theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)
    light_script = chart.reason_color("脚本").name()
    light_plugin = chart.reason_color("插件").name()
    light_other = chart.reason_color("其他违规").name()
    assert light_script == theme.color("accent").lower()
    assert light_plugin == theme.color("warning_text").lower()
    assert light_other == theme.color("muted").lower()
    assert len({light_script, light_plugin, light_other}) == 3, "三色必须互不相同"
    theme.apply_theme(qapp, theme.THEME_MODE_DARK)
    assert chart.reason_color("脚本").name() != light_script
    assert chart.reason_color("脚本").name() == theme.color("accent").lower()
    chart.deleteLater()


def test_area_chart_real_dates_and_monotonic_cumulative(qapp):
    """面积图用**真实批次日期**做横轴（不是等距序号），累计单调不减、纵轴从 0 起。

    弄红：把 ``x_at`` 改成按序号等距 —— 2021-10-25 之后的大空档会被压缩掉，
    首末间距比例断言失败。
    """
    batches = [
        {"day": "2020-08-14", "n": 13543, "cumulative": 13543},
        {"day": "2021-10-25", "n": 93561, "cumulative": 161304},
        {"day": "2022-06-30", "n": 8000, "cumulative": 169304},
        {"day": "2026-11-25", "n": 151, "cumulative": 322957},
    ]
    chart = cw.AreaChart()
    chart.resize(900, 320)
    chart.set_batches(batches)
    rect = chart.plot_rect()
    assert chart.total() == 322957
    assert chart.axis_top() > 322957
    assert chart.y_at(0) == pytest.approx(rect.bottom())
    # 日期跨度决定 x：2020-08-14 → 2026-11-25 共 2294 天，第 2 批在第 437 天
    assert chart.x_at(0) == pytest.approx(rect.left())
    assert chart.x_at(3) == pytest.approx(rect.right())
    ratio = (chart.x_at(1) - rect.left()) / rect.width()
    assert ratio == pytest.approx(437.0 / 2294.0, rel=1e-3)
    # 累计单调 ⇒ 屏幕 y 单调不升
    ys = [chart.point_at(index)[1] for index in range(4)]
    assert all(ys[i] >= ys[i + 1] for i in range(3))
    chart.deleteLater()


def test_area_chart_annotations_start_peak_end(qapp):
    """只标起点 / 单批峰值 / 终点三处（不给每个批次贴数值）。"""
    chart = cw.AreaChart()
    chart.resize(900, 320)
    chart.set_batches(make_snapshot()["bans"]["batches"])
    texts = [text for text, _x, _y in chart.annotations()]
    assert len(texts) == 3
    assert texts[0].startswith("起点")
    assert "单批" in texts[1]
    assert "批" in texts[2]
    assert chart.batch_count() == 4
    chart.deleteLater()


# ---------------------------------------------------------------- S3 页面接线
def test_page_tank_card_plan_b_no_judgement(qapp):
    """车型卡（用户 2026-12-01 拍板方案 B）：只摆事实，**不做超配/低配判断、不给倍数**。

    判据（三条都能失败）：
    - 正文标题直接回答「这是被封禁的人开的车，还是我开这台车遇到的人」——
      弄红：把标题改回结论句（含「超配」）⇒ 第一条断言红；
    - 条形标签只给占比这个事实、行内不再有基线标记 ⇒ 弄红：把 ``marker`` / ``lift``
      加回 rows ⇒ 「×」/「倍数」断言红；
    - 右侧补充说明放**口径与门槛**，不放结论 ⇒ 弄红：把结论句塞回去 ⇒ 断言红。
    """
    page = load_page(FakeService({"all": make_snapshot()}), width=1672, height=900)
    assert page.tank_chart.row_count() == 3
    assert page.tank_card.title_text() == "我遇到的封禁玩家在开什么车"
    rows = page.tank_chart.rows()
    assert [row["value_text"] for row in rows] == ["3.01%", "2.43%", "1.67%"]
    assert all("marker" not in row for row in rows), "方案 B 去掉分母基线，不再画竖标"
    joined = " ".join([
        page.tank_card.title_label.text(), page.tank_card.title_text(),
        page.tank_card.subtitle_label.text(), page.tank_card.footer_text(),
        " ".join(page.tank_note.lines()),
        " ".join(str(row.get("value_text") or "") for row in rows),
        " ".join(" ".join(str(item) for item in (row.get("extra") or [])) for row in rows),
        " ".join(text for row in rows for text, _bold in page.tank_chart.hover_lines(
            rows.index(row))),
    ])
    for word in ("超配", "低配", "倍数", "×", "异常", "值得注意"):
        assert word not in joined, "方案 B 不许出现判断词：%s" % word
    notes = " ".join(page.tank_note.lines())
    assert "不是你开这台车遇到了多少人" in notes, "必须一句话说清口径（用户看不懂旧图）"
    assert "分母" in notes and "≥ 100" in notes.replace(",", "")
    assert "全期" in page.tank_card.subtitle_label.text()
    page.close()
    page.deleteLater()


def test_page_ban_card_demo_shows_dimension_notice(qapp):
    """演示数据：名单库 / 车型区显示「演示数据不提供该维度」，绝不伪造数字。

    弄红：mock 时仍把 ``bans.batches`` 当真实数据画 —— 空态文案消失。
    """
    page = load_page(FakeService({"all": make_snapshot(demo=True)}), width=1672, height=900)
    assert page.ban_area.has_data() is False
    assert page.ban_stack.has_data() is False
    assert page.tank_chart.has_data() is False
    assert ap.DEMO_DIMENSION_TEXT in page.ban_card.title_label.text()
    assert ap.DEMO_DIMENSION_TEXT in page.tank_card.title_label.text()
    assert page.mode_badge.text() == ap.DEMO_BADGE
    page.close()
    page.deleteLater()


def test_responsive_columns_reflow_between_two_and_one(qapp):
    """两列容器：宽 ⇒ 并排，窄 ⇒ 上下堆叠（任何宽度都不出横向滚动条）。

    弄红：把 ``reflow`` 里的断点判断删掉 —— 窄窗仍然并排、右列被挤到 0 宽。
    """
    left = cw.HistogramChart()
    right = cw.InsightPanel()
    columns = ap.ResponsiveColumns(left, right, breakpoint=1200)
    columns.resize(1600, 400)
    assert columns.reflow(1600) is True          # 宽 ⇒ 两列
    assert columns.is_two_column() is True
    assert columns.grid.itemAtPosition(0, 1) is not None
    columns.resize(900, 400)
    assert columns.reflow(900) is True           # 窄 ⇒ 单列
    assert columns.is_two_column() is False
    assert columns.grid.itemAtPosition(1, 0) is not None
    assert columns.grid.itemAtPosition(0, 1) is None
    assert columns.reflow(900) is False          # 同宽度重复调用不重排
    assert columns.reflow(1600) is True
    assert columns.is_two_column() is True
    columns.deleteLater()


# ---------------------------------------------------------------- S4 我的视角 / 组装
def test_page_players_card_top10_and_repeats(qapp):
    """我的视角：Top 10 行进图、标题写「最高 N 局」、洞察写重复分布与「两侧」计数。

    弄红：把 ``_update_players_texts`` 的 ``top[:10]`` 改成 ``top[:1]`` —— 行数断言失败。
    """
    page = load_page(FakeService({"all": make_snapshot()}), width=1672, height=900)
    assert page.player_chart.row_count() == 3
    assert "35" in page.player_card.title_label.text()
    lines = " ".join(page.player_insight.lines())
    assert "≥2 次" in lines and "≥10 次" in lines
    assert "两侧" in lines, "库里没有录像者队伍 ⇒ 只能写「两侧」"
    assert "敌我 48" not in lines.replace("不写敌我", ""), "不许把「两侧」写成敌我结论"
    page.close()
    page.deleteLater()


def test_page_quality_card_has_four_lines(qapp):
    """口径与质量：四行常驻（命中口径 / partial / 名单覆盖 / 不可用字段）。

    弄红：把 ``quality_lines`` 减到 3 行 —— 断言失败。
    """
    page = load_page(FakeService({"all": make_snapshot()}), width=1672, height=900)
    lines = [label.text() for label in page.quality_lines]
    assert len(lines) == 4
    assert all(text.strip() for text in lines), "四行都要有内容，不能空着"
    assert "严格口径" in lines[0] and "下限" in lines[0]
    assert "partial" in lines[1]
    assert "名单覆盖" in lines[2]
    assert "用户_" in lines[3] and "地图" in lines[3]
    page.close()
    page.deleteLater()


def test_page_never_shows_account_id(qapp):
    """**不显示 dbid**：任何标签 / 图注 / 悬停里都不出现账号 ID。

    弄红：把 ``players.top[].has_dbid`` 换成把账号 ID 拼进行文字 —— 本用例红。
    """
    snapshot = make_snapshot()
    snapshot["players"]["top"][0]["dbid"] = 7050476471   # 快照里即使有也不许显示
    page = load_page(FakeService({"all": snapshot}), width=1672, height=900)
    texts = [page.tank_card.footer_text(), page.player_card.footer_text(),
             page.ban_card.footer_text(), page.summary_label.text()]
    texts += [label.text() for label in page.quality_lines]
    texts += [str(line) for row in page.player_chart.rows() for line in row.get("extra", [])]
    texts += [page.player_card.title_label.text()]
    joined = " ".join(texts)
    assert "7050476471" not in joined
    assert "dbid=" not in joined
    hover = " ".join(text for text, _bold in page.player_chart.hover_lines(0))
    assert "7050476471" not in hover
    page.close()
    page.deleteLater()


def test_page_block_order_matches_plan(qapp):
    """整页块序（从上到下）：KPI → 趋势 → 分布 → 车型 → 名单库 → 封禁次数分布 →
    我的视角 → 口径与质量；序号 = 页面顺序（用户 2026-12-01 要求）。

    弄红：把 ``_build_distribution_card()`` 挪到趋势之前 ⇒ 顺序断言失败；
    把新图挪到名单库之前 ⇒ ``BLOCK_ORDER`` 与布局顺序对不上、序号断言失败。
    """
    page = load_page(FakeService({"all": make_snapshot()}), width=1672, height=900)
    layout = page._content_layout
    widgets = [layout.itemAt(index).widget() for index in range(layout.count())]
    order = [type(widget).__name__ for widget in widgets if widget is not None]
    assert order[0] == "KpiStrip"
    cards = [widget for widget in widgets if isinstance(widget, ap.ChartCard)]
    assert cards == [page.trend_card, page.distribution_card, page.tank_card,
                     page.ban_card, page.ban_counts_card, page.player_card,
                     page.quality_card]
    # 布局顺序与 BLOCK_ORDER 一一对应（kpi 之外）
    assert [ap.BLOCK_ORDER[index] for index, widget in enumerate(cards, start=1)] == [
        "trend", "distribution", "tanks", "bans", "ban_counts", "players", "quality"]
    page.close()
    page.deleteLater()


def test_block_numbers_are_numbered_stably(qapp):
    """序号对照表：连续、唯一、可按序号点活；前 5 块序号不因新增图而变。

    弄红：把 ``BLOCK_ORDER`` 里的 ``ban_counts`` 挪到 ``tanks`` 前面 ⇒ 前 5 块断言红；
    把两个块写成同一个键 ⇒ 唯一性断言红。
    """
    page = build_page(None)
    table = page.block_titles()
    assert [item[0] for item in table] == list(range(1, len(table) + 1))
    assert len({item[1] for item in table}) == len(table), "块 key 必须唯一"
    assert all(item[2] for item in table), "每块都要有中文名（对照表给人看）"
    assert [item[1] for item in table] == list(ap.BLOCK_ORDER)
    # 用户 2026-12-01 的约定：前 5 块不动，新图插在第 6 位
    assert [item[1] for item in table[:6]] == [
        "kpi", "trend", "distribution", "tanks", "bans", "ban_counts"]
    assert table[5][0] == 6 and table[6][0] == 7 and table[7][0] == 8
    page.close()
    page.deleteLater()


def test_every_card_title_starts_with_number(qapp):
    """每张图表卡的标题前都有序号；KPI 条自己带一行编号标题。

    弄红：把任一 ``ChartCard`` 的 ``number`` 设成 0 ⇒ 标题前缀断言红；
    把 ``KpiStrip.set_header`` 删掉 ⇒ ``header_text()`` 变空串、红。
    """
    page = load_page(FakeService({"all": make_snapshot()}), width=1920, height=1080)
    for key, card in (("trend", page.trend_card),
                      ("distribution", page.distribution_card),
                      ("tanks", page.tank_card), ("bans", page.ban_card),
                      ("ban_counts", page.ban_counts_card),
                      ("players", page.player_card), ("quality", page.quality_card)):
        number = ap.BLOCK_NUMBER[key]
        assert card.number() == number, key
        assert card.title_label.text().startswith("%d. " % number), key
        assert card.title_label.text() == "%d. %s" % (number, card.title_text())
    assert page.kpi.header_text() == "1. %s" % ap.BLOCK_TITLES["kpi"]
    assert ap.BLOCK_TITLES["kpi"].startswith("总览指标")
    page.close()
    page.deleteLater()


def test_page_charts_fit_inside_content_width(qapp):
    """1920 宽度下每张图都完整落在内容宽度内（没有任何图横向溢出 / 被裁）。

    弄红：给任一图表设 ``setMinimumWidth(3000)`` —— 横向范围 > 0、本用例红。
    """
    page = load_page(FakeService({"all": make_snapshot()}), width=1920, height=1080)
    pump(qapp)
    content_width = page.content.width()
    assert page.horizontal_scroll_width() == 0
    for widget in (page.trend_chart, page.dist_chart, page.tank_chart, page.ban_area,
                   page.ban_stack, page.ban_count_chart, page.player_chart):
        assert widget.width() > 200, "%s 宽度异常：%d" % (widget.objectName(), widget.width())
        assert widget.width() <= content_width + 1
        assert widget.height() >= widget.minimumHeight()
    page.close()
    page.deleteLater()


# ==================== END OF UI TESTS ====================
