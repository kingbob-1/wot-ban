# -*- coding: utf-8 -*-
"""PERF 回归判据（task-24）：守住 task-18 的「窗口泄漏清理 + apply_theme 幂等」修复。

背景
----
T9 审计发现：task-18 的 PERF 修复没有自动化判据——把幂等快速路径 / conftest cleanup
撤掉后，现有 94 个 GUI 用例仍全绿（`temp\\...\\theme\\perf_red_1` 实证），无法防退化。
本文件用主题模块的诊断接口与 conftest 的清理函数构造**会随修复回退而变红**的判据。

判据
----
1) 快速路径：同 app / 同 mode 连续两次 ``apply_theme``，第二次必须命中 fast-path
   （``fast_path_hits()`` +1、``applied_count()`` 不增）；
2) 真切换：不同 mode 切换必须真正应用（``applied_count()`` +1、QSS/Palette 变化）；
3) 窗口清理：创建顶层 QWidget 后调用 conftest 的 ``_cleanup_qt_top_level_widgets()``，
   残留顶层窗口必须为 0（不含 QApplication 自身），且连续两轮不累积；
4) 行为不变：浅色/深色 QSS 关键色值与 QPalette Window 色仍在（快速路径不能吞掉切换）；
5) 缓存：``qss_for`` / ``_build_qpalette`` 同主题返回同一对象（构建结果已缓存）。

弄红法
------
- 去掉快速路径（monkeypatch ``theme._theme_styles_already_applied`` 恒 False）→ 判据 1 红；
- 禁用 cleanup（monkeypatch ``conftest._cleanup_qt_top_level_widgets`` 为空操作）→ 判据 3 红。
记录见 ``temp\\wot-ban-iter-20261127\\qa\\perf-fix.md`` 与运行脚本 ``perf_guards_redproof.py``
（弄红用进程内 monkeypatch，**不修改生产代码**）。

运行：``pytest tests/test_perf_guards.py -q``（offscreen，独立可跑、不依赖用例顺序、不占端口）。
"""
import importlib.util
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402
from PySide6.QtGui import QPalette  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QWidget  # noqa: E402

from src.ui import theme  # noqa: E402

CONFTEST_PATH = Path(__file__).resolve().parent / "conftest.py"


# ---------------------------------------------------------------- 测试辅助
def _load_conftest_module():
    """取当前 pytest 会话已加载的 ``tests/conftest.py`` 模块（按文件路径精确匹配）。

    不同 pytest 版本的 conftest 模块名不同（``conftest`` / ``tests.conftest`` / 带
    rootdir 前缀的名字），因此用 ``__file__`` 反查；查不到时用 importlib 显式加载
    （模块名固定，便于弄红脚本 monkeypatch 同一个对象）。
    """
    target = CONFTEST_PATH.resolve()
    for module in list(sys.modules.values()):
        file_path = getattr(module, "__file__", None)
        if not file_path:
            continue
        try:
            resolved = Path(file_path).resolve()
        except OSError:
            continue
        if resolved == target:
            return module
    spec = importlib.util.spec_from_file_location("_wotban_tests_conftest", str(target))
    module = importlib.util.module_from_spec(spec)
    sys.modules["_wotban_tests_conftest"] = module
    spec.loader.exec_module(module)
    return module


def _make_top_level_widgets(count: int) -> list:
    """创建并显示 ``count`` 个顶层窗口（QDialog + QLabel 混合），返回创建的对象。"""
    widgets: list = []
    for index in range(count):
        if index % 2 == 0:
            window = QDialog()
            window.setWindowTitle("perf-guard-dialog-%d" % index)
            window.resize(360, 220)
        else:
            window = QWidget()
            window.setWindowTitle("perf-guard-widget-%d" % index)
            window.resize(280, 180)
        window.show()
        widgets.append(window)
    extra_label = QLabel("perf-guard-top-level-label")
    extra_label.show()
    widgets.append(extra_label)
    return widgets


def _window_title(widget) -> str:
    """安全取窗口标题（对象可能已被删除）。"""
    try:
        return widget.windowTitle() or widget.__class__.__name__
    except RuntimeError:
        return "<deleted>"


# ---------------------------------------------------------------- fixtures
@pytest.fixture(scope="session")
def qapp():
    """会话级 QApplication（offscreen），固定浅色主题基线。"""
    app = QApplication.instance() or QApplication([])
    theme.configure_application(app)
    yield app


@pytest.fixture(autouse=True)
def _restore_light_theme(qapp):
    """每个用例后恢复浅色主题，避免污染其它测试文件。"""
    yield
    theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)


# ---------------------------------------------------------------- 1) 快速路径判据
def test_same_mode_apply_theme_hits_fast_path(qapp):
    """同 app / 同 mode 连续两次 apply_theme：第二次必须命中幂等快速路径。

    弄红：去掉 ``theme._theme_styles_already_applied`` 快速路径后，
    第二次 apply 会再次 ``applied_count() += 1``、``fast_path_hits()`` 不增 → 本用例红。
    """
    # 先落到已知状态（首次可能真应用），再记录基线，保证断言与运行顺序无关。
    theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)
    applied_before = theme.applied_count()
    hits_before = theme.fast_path_hits()
    resolved = theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)
    assert resolved == theme.THEME_MODE_LIGHT
    assert theme.current_theme() == theme.THEME_MODE_LIGHT
    assert theme.applied_count() == applied_before, (
        "同 mode 二次 apply_theme 不应再次全量重刷（applied_count 增长了）")
    assert theme.fast_path_hits() == hits_before + 1, (
        "同 mode 二次 apply_theme 未命中幂等快速路径（fast_path_hits 未 +1）")


# ---------------------------------------------------------------- 2) 真切换判据
def test_different_mode_switch_really_applies(qapp):
    """不同 mode 切换必须真正应用（不能被子路径吞掉），QSS / QPalette 同步变化。

    弄红：若快速路径把不同 mode 也当「已应用」直接返回，applied_count 不增、QSS 不换 → 本用例红。
    """
    theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)
    applied_before = theme.applied_count()
    hits_before = theme.fast_path_hits()
    light_qss = qapp.styleSheet()
    light_window = qapp.palette().color(QPalette.ColorRole.Window).name()

    assert theme.apply_theme(qapp, theme.THEME_MODE_DARK) == theme.THEME_MODE_DARK
    assert theme.current_theme() == theme.THEME_MODE_DARK
    assert theme.applied_count() == applied_before + 1, "切换到深色必须真正执行一次样式应用"
    assert theme.fast_path_hits() == hits_before, "切换模式不应命中幂等快速路径"
    assert qapp.styleSheet() == theme.qss_for(theme.THEME_MODE_DARK)
    assert qapp.styleSheet() != light_qss, "切换到深色后 QSS 必须变化"
    dark_window = qapp.palette().color(QPalette.ColorRole.Window).name()
    assert dark_window == "#0f172a", dark_window
    assert dark_window != light_window

    # 切回浅色同样必须真应用
    applied_dark = theme.applied_count()
    assert theme.apply_theme(qapp, theme.THEME_MODE_LIGHT) == theme.THEME_MODE_LIGHT
    assert theme.applied_count() == applied_dark + 1, "切回浅色必须真正执行一次样式应用"
    assert qapp.styleSheet() == theme.qss_for(theme.THEME_MODE_LIGHT)
    assert qapp.palette().color(QPalette.ColorRole.Window).name() == light_window


# ---------------------------------------------------------------- 3) 窗口清理判据
def test_cleanup_removes_all_residual_top_level_windows(qapp):
    """创建顶层窗口 → conftest 清理 → 残留顶层窗口必须为 0（不含 QApplication）。

    连续两轮验证不累积；弄红：禁用 conftest cleanup（空操作）后窗口残留 → 本用例红。
    """
    conftest_module = _load_conftest_module()
    cleanup = conftest_module._cleanup_qt_top_level_widgets
    assert callable(cleanup)
    assert QApplication.instance() is qapp, "清理不得影响 QApplication 自身"

    # 第一轮：4 个顶层窗口（3 个窗口 + 1 个顶层 QLabel）
    created = _make_top_level_widgets(3)
    qapp.processEvents()
    assert len(qapp.topLevelWidgets()) >= len(created), (
        "测试前置失败：未能创建顶层窗口（当前 %d 个）" % len(qapp.topLevelWidgets()))
    cleaned = cleanup()
    qapp.processEvents()
    assert cleaned >= len(created), "清理函数返回处理数不足：%d < %d" % (cleaned, len(created))
    assert qapp.topLevelWidgets() == [], (
        "清理后仍有残留顶层窗口：%s"
        % [_window_title(widget) for widget in qapp.topLevelWidgets()])
    # 被清理窗口应不可见或已被销毁（deleteLater 生效后 Python 侧访问会抛 RuntimeError）
    for widget in created:
        try:
            assert not widget.isVisible()
        except RuntimeError:  # C++ 对象已销毁 = 已清理
            pass

    # 第二轮：再次创建并清理，验证跨轮不累积
    created_again = _make_top_level_widgets(2)
    qapp.processEvents()
    assert len(qapp.topLevelWidgets()) >= len(created_again)
    cleaned_again = cleanup()
    qapp.processEvents()
    assert cleaned_again >= len(created_again)
    assert qapp.topLevelWidgets() == []
    # 清理函数本身幂等：无窗口时返回 0 且不报错
    assert cleanup() == 0
    assert QApplication.instance() is qapp


# ---------------------------------------------------------------- 4) 行为不变判据
def test_theme_behavior_unchanged_with_fast_path(qapp):
    """快速路径不得改变主题行为：浅/深 QSS 关键色值、缓存对象、切换后 QSS 生效。"""
    light_qss = theme.qss_for(theme.THEME_MODE_LIGHT)
    dark_qss = theme.qss_for(theme.THEME_MODE_DARK)
    # 缓存：同主题返回同一对象（构建结果复用，避免每测试重建）
    assert theme.qss_for(theme.THEME_MODE_LIGHT) is light_qss
    assert theme.qss_for(theme.THEME_MODE_DARK) is dark_qss
    light_palette = theme._build_qpalette(theme.THEME_MODE_LIGHT)
    dark_palette = theme._build_qpalette(theme.THEME_MODE_DARK)
    if light_palette is not None and dark_palette is not None:
        assert theme._build_qpalette(theme.THEME_MODE_LIGHT) is light_palette
        assert theme._build_qpalette(theme.THEME_MODE_DARK) is dark_palette
        assert light_palette is not dark_palette
    # 关键色值仍在（浅色 v1.0.2 / 深色主题）
    for token in ("#eef1f6", "#dbeafe", "#2563eb"):
        assert token in light_qss, token
    for token in ("#0f172a", "#1e293b", "#3b82f6"):
        assert token in dark_qss, token
    assert dark_qss != light_qss
    # 切换后 application 实际使用对应 QSS（快速路径不得吞掉切换）
    theme.apply_theme(qapp, theme.THEME_MODE_DARK)
    assert qapp.styleSheet() is dark_qss or qapp.styleSheet() == dark_qss
    theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)
    assert qapp.styleSheet() == light_qss
