# -*- coding: utf-8 -*-
"""T1 主题系统测试：浅色 / 深色 / 跟随系统三档。

覆盖（对应 task-1 要求 1/2/3/5/6）
-----------------------------------
1. 模式解析：light / dark / system 合法值、大小写与空白、非法值回退默认；
2. 浅色 QSS 与 v1.0.2 旧 APP_QSS 一致（既有浅色断言不回归）、深色 QSS 与浅色不同
   且覆盖实际用到的全部控件选择器；
3. ``apply_theme`` 运行期即时生效（QSS + QPalette 同时切换，无需重启）；
4. config：``ui_theme`` 默认 system、非法值回退、持久化 roundtrip 保留 archive_dir
   等既有字段与未知字段；
5. 跟随系统：用 monkeypatch 桩替换 ``theme.detect_system_theme``（不依赖本机当前
   是否深色），验 system 解析、colorSchemeChanged 自动跟随、显式模式下不跟随；
6. 深色调色板对比度：关键前景/背景对满足 WCAG 可读阈值（不许黑底黑字）；
7. 主窗口顶栏三档主题控件：切换后立即生效并把 ui_theme 写回配置。

运行：``pytest tests/test_theme.py -q``（offscreen，不会弹窗）。
"""
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication, QPalette  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from src import config as config_module  # noqa: E402
from src.config import (  # noqa: E402
    UI_THEME_DARK,
    UI_THEME_DEFAULT,
    UI_THEME_LIGHT,
    UI_THEME_MODES,
    UI_THEME_SYSTEM,
    Config,
    load_config,
    save_config,
)
from src.ui import theme  # noqa: E402

# 深色 QSS 必须覆盖的控件选择器（对应 task-1 要求 4 的控件清单）。
DARK_REQUIRED_SELECTORS = (
    "QMainWindow, QDialog",       # 主窗口 / QDialog（含首启、数据状态自绘对话框）
    "QFrame#Header",
    "QFrame#Footer",
    "QFrame#Card",
    "QTableView",                 # 结果表 + 明细面板只读表格（QTableWidget 继承）
    "QHeaderView::section",
    "QTableCornerButton::section",
    "QLabel#Title",
    "QLabel#SectionTitle",
    "QLabel#FieldName",
    "QLabel#MetaValue",
    "QLabel#StatsValue",
    "QLabel#DetailName",
    "QLabel#Disclaimer",
    'QLabel#Badge[kind="red"]',
    'QLabel#Badge[kind="yellow"]',
    'QLabel#Badge[kind="complete"]',
    "QPushButton",
    "QPushButton#Primary",
    "QPushButton#Danger",
    "QPushButton#Ghost",
    "QCheckBox",
    "QComboBox",
    "QFrame#ComboPopup",           # 当前对局下拉自绘弹窗
    "QLineEdit",
    "QScrollBar:vertical",
    "QScrollBar:horizontal",
    "QStatusBar",
    "QToolTip",
    "QMenu",
    "QMessageBox",
    "QTextBrowser",
    "QPlainTextEdit",
    "QProgressBar",
)

# 深色下必须仍然可读的前景/背景对（名称, 前景色字段, 背景色字段, 最低对比度）。
DARK_CONTRAST_PAIRS = (
    ("窗口正文", "window_text", "window_bg", 4.5),
    ("卡片次要文字", "muted", "card_bg", 4.5),
    ("卡片弱化文字", "faint", "card_bg", 4.5),
    ("顶栏标题", "title_text", "header_bg", 4.5),
    ("页脚免责声明", "disclaimer_text", "footer_bg", 4.5),
    ("状态栏", "statusbar_text", "statusbar_bg", 4.5),
    ("表头", "header_section_text", "header_section_bg", 4.5),
    ("表格选中行", "table_selection_text", "table_selection_bg", 4.5),
    ("封禁红底文字", "red_text", "red_bg", 4.5),
    ("封禁黄底文字", "yellow_text", "yellow_bg", 4.5),
    ("绿方组头", "group_green_text", "group_green_bg", 4.5),
    ("红方组头", "group_red_text", "group_red_bg", 4.5),
    ("进度条文字", "progress_text", "progress_bg", 4.5),
    ("输入框", "window_text", "input_bg", 4.5),
    ("下拉弹窗", "window_text", "combo_popup_bg", 4.5),
)


@pytest.fixture(scope="module")
def qapp():
    """会话内单例 QApplication（offscreen）。"""
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def restore_light_theme(qapp):
    """每个用例结束后恢复浅色主题，避免污染 test_gui 的浅色断言。"""
    yield
    theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)


# ---------------------------------------------------------------- 颜色工具（独立实现）
def _relative_luminance(hex_color: str) -> float:
    """WCAG 2.x 相对亮度（测试内独立实现，不复用被测代码）。"""
    value = hex_color.lstrip("#")
    channels = []
    for index in (0, 2, 4):
        channel = int(value[index:index + 2], 16) / 255.0
        channels.append(channel / 12.92 if channel <= 0.03928
                        else ((channel + 0.055) / 1.055) ** 2.4)
    red, green, blue = channels
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast_ratio(foreground: str, background: str) -> float:
    """WCAG 对比度：(L1+0.05)/(L2+0.05)。"""
    lighter = max(_relative_luminance(foreground), _relative_luminance(background))
    darker = min(_relative_luminance(foreground), _relative_luminance(background))
    return (lighter + 0.05) / (darker + 0.05)


# ---------------------------------------------------------------- 1) 模式解析
def test_theme_modes_contract():
    """三档模式常量、中文标签与默认值契约。"""
    assert UI_THEME_MODES == ("light", "dark", "system")
    assert (theme.THEME_MODE_LIGHT, theme.THEME_MODE_DARK, theme.THEME_MODE_SYSTEM) == (
        "light", "dark", "system")
    assert theme.THEME_MODE_DEFAULT == "system" == UI_THEME_DEFAULT
    assert theme.THEME_MODE_LABELS == {"light": "浅色", "dark": "深色", "system": "跟随系统"}


def test_normalize_theme_mode_accepts_aliases_and_falls_back():
    """合法值（含大小写 / 空白）规范化；非法值回退默认 system。"""
    assert theme.normalize_theme_mode("light") == "light"
    assert theme.normalize_theme_mode(" DARK ") == "dark"
    assert theme.normalize_theme_mode("System") == "system"
    for invalid in (None, "", "auto", "深色", "darkk", 123, [], {"mode": "dark"}):
        assert theme.normalize_theme_mode(invalid) == "system", invalid


def test_resolve_theme_explicit_modes_ignore_system(monkeypatch):
    """显式 light / dark 不读系统；system 才走系统探测。"""
    monkeypatch.setattr(theme, "detect_system_theme", lambda: "dark")
    assert theme.resolve_theme("light") == "light"
    assert theme.resolve_theme("dark") == "dark"
    assert theme.resolve_theme("system") == "dark"
    assert theme.resolve_theme("invalid") == "dark"  # 非法值回退 system -> 跟随系统
    monkeypatch.setattr(theme, "detect_system_theme", lambda: "light")
    assert theme.resolve_theme("system") == "light"
    monkeypatch.setattr(theme, "detect_system_theme", lambda: None)
    assert theme.resolve_theme("system") == "light"  # 未知系统主题默认浅色


# ---------------------------------------------------------------- 2) QSS 两套
def test_light_qss_is_v102_compatible():
    """浅色 QSS 保持 v1.0.2 原样：关键浅色色值仍在、不含深色专用选择器。"""
    light = theme.qss_for("light")
    assert theme.APP_QSS == light  # 兼容旧常量名
    for token in ("#eef1f6", "#fff7ed", "#9a3412", "#e0f2fe", "#2563eb", "#f3f6fb",
                  "#dbeafe", "selection-background-color: transparent"):
        assert token in light, token
    # 结果表动态色（QSS 之外由 table_model 取色）保持 v1.0.2 原值。
    assert theme.LIGHT_PALETTE.red_bg == theme.COLOR_RED_BG == "#ffd9d9"
    assert theme.LIGHT_PALETTE.yellow_bg == theme.COLOR_YELLOW_BG == "#fff3c4"
    assert theme.LIGHT_PALETTE.recorder_bg == theme.COLOR_RECORDER_BG == "#e0f2fe"
    assert theme.LIGHT_PALETTE.red_text == theme.COLOR_RED_TEXT == "#b91c1c"
    assert theme.LIGHT_PALETTE.yellow_text == theme.COLOR_YELLOW_TEXT == "#92400e"
    # 深色专用选择器不得出现在浅色 QSS（保证既有浅色渲染零变化）。
    for dark_only in ("QLineEdit", "QMenu", "QTextBrowser", "QScrollBar:horizontal", "#1e293b"):
        assert dark_only not in light, dark_only


def test_dark_qss_differs_and_covers_used_widgets():
    """深色 QSS 与浅色不同，且覆盖实际用到的全部控件选择器。"""
    light = theme.qss_for("light")
    dark = theme.qss_for("dark")
    assert dark != light
    assert len(dark) > len(light) > 5000
    for selector in DARK_REQUIRED_SELECTORS:
        assert selector in dark, "深色 QSS 缺少控件：%s" % selector
    # 深色下不得再出现浅色页脚 / 卡片 / 表格底色。
    for light_color in ("#eef1f6", "#fff7ed", "#f3f6fb", "#ffd9d9", "#fff3c4"):
        assert light_color not in dark, light_color


# ---------------------------------------------------------------- 3) 运行期即时生效
def test_apply_theme_switches_style_and_palette_immediately(qapp):
    """apply_theme 切浅色/深色：QSS 与 QPalette 同时变化（无需重启）。"""
    theme.apply_theme(qapp, "light")
    assert theme.current_theme() == "light"
    assert qapp.styleSheet() == theme.qss_for("light")
    assert qapp.palette().color(QPalette.ColorRole.Window).name() == "#efefef"

    theme.apply_theme(qapp, "dark")
    assert theme.current_theme() == "dark"
    assert theme.requested_theme() == "dark"
    assert qapp.styleSheet() == theme.qss_for("dark")
    assert qapp.palette().color(QPalette.ColorRole.Window).name() == "#0f172a"
    assert qapp.palette().color(QPalette.ColorRole.WindowText).name() == "#e5e7eb"
    # 切换回浅色也立即生效（幂等，可反复切）
    theme.apply_theme(qapp, "light")
    assert qapp.styleSheet() == theme.qss_for("light")


def test_apply_theme_invalid_mode_falls_back_to_system(qapp, monkeypatch):
    """非法模式回退默认「跟随系统」（桩：系统深色 -> 实际深色）。"""
    monkeypatch.setattr(theme, "detect_system_theme", lambda: "dark")
    resolved = theme.apply_theme(qapp, "neon")
    assert resolved == "dark"
    assert theme.requested_theme() == "system"
    assert theme.current_theme() == "dark"


def test_configure_application_forces_light_legacy(qapp, monkeypatch):
    """兼容旧入口 configure_application：始终浅色（既有测试的固定基线）。"""
    monkeypatch.setattr(theme, "detect_system_theme", lambda: "dark")
    theme.configure_application(qapp)
    assert theme.current_theme() == "light"
    assert theme.requested_theme() == "light"
    assert qapp.styleSheet() == theme.qss_for("light")


# ---------------------------------------------------------------- 4) config 持久化
def test_config_ui_theme_default_and_invalid_fallback():
    """Config.ui_theme 默认 system；非法值回退默认；合法值规范化。"""
    assert Config().ui_theme == UI_THEME_DEFAULT == "system"
    assert Config(ui_theme="dark").ui_theme == "dark"
    assert Config(ui_theme="  LIght ").ui_theme == "light"
    for invalid in ("neon", "", None, 42, ["dark"]):
        assert Config(ui_theme=invalid).ui_theme == "system", invalid
    assert config_module.normalize_ui_theme("system") == "system"
    assert config_module.normalize_ui_theme("bogus") == "system"


def test_config_ui_theme_roundtrip_preserves_existing_fields(tmp_path):
    """ui_theme 持久化 roundtrip：保留 archive_dir 等既有字段与未知字段。"""
    path = tmp_path / "config.local.json"
    path.write_text(json.dumps({
        "archive_dir": "custom_archive",
        "ui_theme": "dark",
        "future_field": "keep-me",
    }, ensure_ascii=False), encoding="utf-8")

    cfg = load_config(path, auto_detect=False, verbose=False)
    assert cfg.ui_theme == "dark"
    assert Path(cfg.archive_dir).name == "custom_archive"

    cfg.ui_theme = "light"
    save_config(cfg, path)

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["ui_theme"] == "light"
    assert Path(data["archive_dir"]).name == "custom_archive"
    assert data["future_field"] == "keep-me"  # 未知字段写入时保留，不整体覆盖

    reloaded = load_config(path, auto_detect=False, verbose=False)
    assert reloaded.ui_theme == "light"
    assert Path(reloaded.archive_dir).name == "custom_archive"


def test_config_ui_theme_from_file_and_invalid_file_value(tmp_path):
    """从 config.local.json 读取 ui_theme；文件里写非法值时回退默认。"""
    path = tmp_path / "config.local.json"
    path.write_text(json.dumps({"ui_theme": "sepia"}), encoding="utf-8")
    cfg = load_config(path, auto_detect=False, verbose=False)
    assert cfg.ui_theme == "system"

    path.write_text(json.dumps({"ui_theme": "dark"}), encoding="utf-8")
    cfg = load_config(path, auto_detect=False, verbose=False)
    assert cfg.ui_theme == "dark"
    assert cfg.to_dict()["ui_theme"] == "dark"  # to_dict 带上新字段（save_config 依据）


# ---------------------------------------------------------------- 5) 跟随系统（桩）
def test_detect_system_theme_reads_qt_style_hints(qapp):
    """detect_system_theme 确实来自 QGuiApplication.styleHints().colorScheme()。"""
    hints = QGuiApplication.styleHints()
    expected = theme._scheme_name(hints.colorScheme())
    assert theme.detect_system_theme() == expected
    assert theme._style_hints() is hints


def test_system_mode_follows_color_scheme_changed(qapp, monkeypatch):
    """「跟随系统」下系统切深浅色自动跟随；显式模式下系统变化不干预。"""
    monkeypatch.setattr(theme, "detect_system_theme", lambda: "light")
    theme.apply_theme(qapp, "system")
    assert theme.requested_theme() == "system"
    assert theme.current_theme() == "light"
    # colorSchemeChanged 已挂上（真机上由 Qt 信号触发本回调）
    assert theme._STATE["watcher"] is not None

    # 系统切到深色：模拟 colorSchemeChanged(Qt.ColorScheme.Dark) 回调。
    monkeypatch.setattr(theme, "detect_system_theme", lambda: "dark")
    theme._on_system_color_scheme_changed(Qt.ColorScheme.Dark)
    assert theme.current_theme() == "dark"
    assert qapp.styleSheet() == theme.qss_for("dark")

    # 信号不带枚举（None）时回退读 styleHints 桩，也能跟随。
    monkeypatch.setattr(theme, "detect_system_theme", lambda: "light")
    theme._on_system_color_scheme_changed(None)
    assert theme.current_theme() == "light"

    # 显式深色模式：系统再变化也不跟随。
    theme.apply_theme(qapp, "dark")
    theme._on_system_color_scheme_changed(Qt.ColorScheme.Light)
    assert theme.current_theme() == "dark"


def test_theme_notifier_emits_resolved_theme(qapp):
    """主题切换广播（主窗口据此刷新自定义取色的结果表）。"""
    seen = []

    def on_changed(resolved):
        seen.append(resolved)

    theme.THEME_NOTIFIER.changed.connect(on_changed)
    try:
        theme.apply_theme(qapp, "dark")
        theme.apply_theme(qapp, "light")
    finally:
        theme.THEME_NOTIFIER.changed.disconnect(on_changed)
    assert seen[-2:] == ["dark", "light"], seen


# ---------------------------------------------------------------- 6) 深色可读性
def test_dark_palette_contrast_meets_wcag():
    """深色关键前景/背景对比度达标；背景为深色系且不存在「前景=背景」。"""
    dark = theme.theme_palette("dark")
    for name, foreground_field, background_field, min_ratio in DARK_CONTRAST_PAIRS:
        foreground = getattr(dark, foreground_field)
        background = getattr(dark, background_field)
        assert foreground.lower() != background.lower(), "%s 出现前景=背景" % name
        ratio = _contrast_ratio(foreground, background)
        assert ratio >= min_ratio, "%s 对比度不足：%.2f < %.1f（%s on %s）" % (
            name, ratio, min_ratio, foreground, background)
    # 深色主背景确实足够暗（不允许出现「深色主题其实是浅底」）
    for background_field in ("window_bg", "card_bg", "table_bg", "footer_bg"):
        assert _relative_luminance(getattr(dark, background_field)) < 0.15, background_field
    # 徽标（8.5pt 小字）各 kind 至少 3:1
    for kind, (background, foreground, _border) in dark.badges.items():
        ratio = _contrast_ratio(foreground, background)
        assert ratio >= 3.0, "徽标 %s 对比度不足：%.2f" % (kind, ratio)


def test_dark_result_table_colors_are_dark_variants(qapp):
    """切深色后结果表黄/红/本人蓝/组头色自动换成深色系（浅色仍为 v1.0.2 原值）。"""
    theme.apply_theme(qapp, "light")
    assert theme.color("red_bg") == theme.COLOR_RED_BG
    assert theme.color("yellow_bg") == theme.COLOR_YELLOW_BG
    assert theme.color("recorder_bg") == theme.COLOR_RECORDER_BG

    theme.apply_theme(qapp, "dark")
    for name in ("red_bg", "yellow_bg", "recorder_bg", "group_green_bg", "group_red_bg"):
        value = theme.color(name)
        assert value and value.lower() != (theme.LIGHT_PALETTE.__dict__[name]).lower(), name
        assert _relative_luminance(value) < 0.15, "%s 不是深色系：%s" % (name, value)
    # 表格行上的深色底 + 深色文字搭配仍需可读
    assert _contrast_ratio(theme.color("red_text"), theme.color("red_bg")) >= 4.5
    assert _contrast_ratio(theme.color("yellow_text"), theme.color("yellow_bg")) >= 4.5
    assert _contrast_ratio(theme.color("window_text"), theme.color("recorder_bg")) >= 4.5
    assert _contrast_ratio(theme.color("group_green_text"),
                           theme.color("group_green_bg")) >= 4.5


# ---------------------------------------------------------------- 7) 主窗口集成
def _make_mock_service():
    """构造 mock 业务门面（与 test_gui 同口径）。"""
    from src.app.service import AppService

    return AppService(cfg=load_config(), mock=True)


def test_main_window_theme_selector_switches_and_persists(qapp, monkeypatch):
    """顶栏「主题」三档：切换后立即生效，并把 ui_theme 写回配置（重启后保持）。"""
    from src.ui.main_window import MainWindow

    saved = {}

    def fake_save_config(cfg, config_path=None):
        saved["ui_theme"] = cfg.ui_theme
        return Path(config_path) if config_path else Path("config.local.json")

    # 主窗口在切换主题时惰性 import save_config -> patch 模块属性即可拦截落盘；
    # 测试不得改写项目真实的 config.local.json。
    monkeypatch.setattr(config_module, "save_config", fake_save_config)

    service = _make_mock_service()
    window = MainWindow(service)
    try:
        assert window.theme_combo.count() == 3
        assert [window.theme_combo.itemData(index) for index in range(3)] == [
            "light", "dark", "system"]
        # 初始选中值 = 配置里的 ui_theme（默认跟随系统）
        assert window.theme_combo.currentData() == service.cfg.ui_theme

        # 切到深色：立即生效 + 写回配置
        window.theme_combo.setCurrentIndex(window.theme_combo.findData("dark"))
        qapp.processEvents()
        assert theme.current_theme() == "dark"
        assert qapp.styleSheet() == theme.qss_for("dark")
        assert service.cfg.ui_theme == "dark"
        assert saved.get("ui_theme") == "dark"

        # 切回浅色：同样立即生效
        window.theme_combo.setCurrentIndex(window.theme_combo.findData("light"))
        qapp.processEvents()
        assert theme.current_theme() == "light"
        assert service.cfg.ui_theme == "light"
        assert saved.get("ui_theme") == "light"
    finally:
        window.close()
        service.dispose()


def test_main_window_initial_theme_from_config(qapp):
    """启动时按配置里的 ui_theme 初始化主题下拉框（跟随系统 / 深色 / 浅色）。"""
    from src.ui.main_window import MainWindow

    for mode in ("dark", "light", "system"):
        service = _make_mock_service()
        service.cfg.ui_theme = mode
        window = MainWindow(service)
        try:
            assert window.theme_combo.currentData() == mode
        finally:
            window.close()
            service.dispose()
