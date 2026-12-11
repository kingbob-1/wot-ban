# -*- coding: utf-8 -*-
"""T4 实时对局页插件安装 UI 测试（offscreen；tmp 假游戏目录/发行目录；不联网、不写真实游戏目录、不占端口）。

覆盖（对齐 task-4 验收）
------------------------
1. 切到「实时对局」页先检测插件状态：
   - 未安装 ⇒ 中文提示（含「安装插件」）+ 按钮可见（Primary 主按钮）；
   - 已安装 ⇒ 按钮隐藏 + 「已安装 · 游戏版本 X」；
   - 无游戏目录 ⇒ 引导「手动选择游戏目录」+ 按钮隐藏；
   - 安装模块不可用 / 检测异常 ⇒ 中文降级、不崩；
   - **三态固定值**（``ok`` / ``not_installed`` / ``mismatch``）用 monkeypatch 把
     ``detect_plugin_state`` 的返回打到常量，完全不读真实游戏目录（见
     ``test_plugin_state_three_reasons_pinned_without_real_game_dir``）；
2. 「安装插件」点击链路（**2026-12-01 起是两道闸**）：
   点「安装插件」→ 只弹**知情同意弹窗**（``page._consent_dialog``，默认「取消」，
   未同意前 worker 为 None、``install_plugin`` 零调用）→ 点「我了解，继续安装」才置忙
   （禁用 + 文本「正在安装…」+ 提示「正在准备插件…」）→ ``ServiceWorker`` 后台调
   ``install_plugin``（monkeypatch 替身，不联网）→
   成功：按钮隐藏 + 成功信息（游戏版本 / 目标路径 / 重启游戏后生效）；
   失败：中文原因回显 + 按钮恢复可再点（重试会再次调用）；
3. 切页（录像回放 ↔ 实时对局）每次都会重新检测（monkeypatch 计数断言）；
4. 安装 worker 与匹配 worker 相互独立：安装期间实时对局渲染 / 监听状态不受影响；
5. 不写真实游戏目录、不真连 GitHub（全部 tmp 假目录 + monkeypatch 替身）。

> 2026-12-01 批次 2 迁移：本文件 5 条红用例按 ``tmp/wotban-audit/04-shell-report.md`` §10
> 逐条等价迁移（「点安装直接开工」→「点安装弹同意窗、点确认才开工」；「顶栏按钮切页」→
> 「左侧导航切页」），断言只换结构表达、不删不改宽。

运行：``pytest tests/test_gui_live_plugin_install.py -q``。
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
from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from src import models  # noqa: E402
from src.app.service import AppService  # noqa: E402
from src.config import Config  # noqa: E402
from src.ui import theme  # noqa: E402
from src.ui.live_battle import (  # noqa: E402
    PLUGIN_INSTALLED_FMT,
    PLUGIN_REASON_MISMATCH,
    PLUGIN_REASON_NOT_INSTALLED,
    PLUGIN_REASON_OK,
    PLUGIN_REASON_TOKEN_MISSING,
    PLUGIN_REASON_VERSION_UPDATED,
    LiveBattlePage,
    PluginConsentDialog,
)
from src.ui.main_window import PAGE_INDEX, PAGE_LIVE, PAGE_REPLAY, MainWindow  # noqa: E402

GAME_VERSION = "2.4.2.0"
# 发行目录里现在的真实插件版本是 0.2.0（``plugin_dist/wotban_bridge_0.2.0_2.4.2.0.wotmod``），
# tmp 假发行目录同步跟真源一致（旧值 0.1.1 已随插件 0.2.0 发布下线）。
PLUGIN_NAME = "wotban_bridge_0.2.0_2.4.2.0.wotmod"
TARGET_WINDOW_SIZE = (1600, 900)


# ---------------------------------------------------------------- 通用等待
def settle(app, rounds: int = 4) -> None:
    for _ in range(rounds):
        app.processEvents()
        time.sleep(0.02)


def wait_until(app, predicate, timeout_s: float = 15.0) -> bool:
    """驱动 Qt 事件循环直到条件成立或超时。"""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return bool(predicate())


@pytest.fixture(scope="session")
def qapp():
    """会话级 QApplication（offscreen），应用浅色主题基线。"""
    app = QApplication.instance() or QApplication([])
    theme.configure_application(app)
    yield app


@pytest.fixture(autouse=True)
def restore_light_theme(qapp):
    yield
    theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)


# ---------------------------------------------------------------- 假环境（tmp，绝不写真实游戏目录）
def make_cfg(tmp_path, installed: bool = False, with_game_dir: bool = True,
             with_dist: bool = True, with_token: bool = None) -> Config:
    """构造假配置：tmp 项目根（plugin_dist）+ tmp 假游戏目录（version.xml / mods）。

    ``with_token``：已安装时是否同时放回环鉴权 token（默认 True，对应 reason=ok；
    传 False 用来构造 2026-12-02 新增的 ``token_missing`` 场景）。
    """
    project_root = tmp_path / "proj"
    project_root.mkdir(parents=True, exist_ok=True)
    if with_dist:
        dist = project_root / "plugin_dist"
        dist.mkdir(parents=True, exist_ok=True)
        (dist / PLUGIN_NAME).write_bytes(b"fake-wotmod-content")
    game_dir = tmp_path / "game"
    game_dir.mkdir(parents=True, exist_ok=True)
    (game_dir / "version.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<version> v.2.4.2.0 #1005 </version>\n',
        encoding="utf-8")
    mods_dir = game_dir / "mods" / GAME_VERSION
    mods_dir.mkdir(parents=True, exist_ok=True)
    if installed:
        (mods_dir / PLUGIN_NAME).write_bytes(b"fake-wotmod-content")
        if with_token is None or with_token:
            (mods_dir / "wotban_bridge.token").write_text("a" * 32 + "\n", encoding="utf-8")
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Config(
        project_root=project_root,
        game_dir=game_dir if with_game_dir else None,
        data_dir=data_dir,
        log_dir=tmp_path / "log",
        db_path=data_dir / "wotban.db",
        archive_dir=tmp_path / "archive",
    )


def make_upgraded_cfg(tmp_path, *, old_plugin: bool = True) -> Config:
    """假配置：游戏刚升到 2.4.2.1（旧目录 2.4.2.0 装过插件、新目录还没有）。"""
    project_root = tmp_path / "proj-upgraded"
    dist = project_root / "plugin_dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "wotban_bridge_0.2.0_2.4.2.1.wotmod").write_bytes(b"fake-wotmod-content")
    game_dir = tmp_path / "game-upgraded"
    (game_dir / "mods" / "2.4.2.0").mkdir(parents=True, exist_ok=True)
    (game_dir / "mods" / "2.4.2.1").mkdir(parents=True, exist_ok=True)
    (game_dir / "version.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<version> v.2.4.2.1 #1013 </version>\n',
        encoding="utf-8")
    if old_plugin:
        (game_dir / "mods" / "2.4.2.0" / "wotban_bridge_0.1.1_2.4.2.0.wotmod").write_bytes(
            b"old-installed-plugin")
    data_dir = tmp_path / "data-upgraded"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Config(
        project_root=project_root, game_dir=game_dir, data_dir=data_dir,
        log_dir=tmp_path / "log-upgraded", db_path=data_dir / "wotban.db",
        archive_dir=tmp_path / "archive-upgraded",
    )


def make_page(qapp, service=None) -> LiveBattlePage:
    """构造并显示实时页（默认无 controller，不占端口；插件检测走 fake cfg）。"""
    page = LiveBattlePage(service=service)
    page.resize(*TARGET_WINDOW_SIZE)
    page.show()
    settle(qapp, 4)
    return page


def close_page(page) -> None:
    page.shutdown()
    page.close()
    page.deleteLater()
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


class FakeController(QObject):
    """最小 fake controller（同 T20 信号契约，不绑端口）。"""

    battle_started = Signal(dict)
    battle_ended = Signal(dict)
    status_changed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._latest = None
        self.stop_calls = 0

    def start(self, port: int = 39301) -> bool:
        self.status_changed.emit("listening:%d" % int(port or 39301))
        return True

    def stop(self) -> None:
        self.stop_calls += 1
        self.status_changed.emit("stopped")

    def is_running(self) -> bool:
        return False

    def latest_battle(self):
        return self._latest

    def push_battle_started(self, payload) -> None:
        self._latest = dict(payload)
        self.battle_started.emit(dict(payload))


# ---------------------------------------------------------------- 1) 检测状态展示
def test_not_installed_shows_prompt_and_install_button(qapp, tmp_path):
    """未安装：状态行中文提示（含「安装插件」）+ 按钮可见且为 Primary 主按钮。"""
    page = make_page(qapp, SimpleNamespace(cfg=make_cfg(tmp_path)))
    try:
        label = page.plugin_label.text()
        assert "未安装" in label, label
        assert "安装插件" in label, label
        assert page.plugin_label.objectName() == "MetaHint"
        button = page.install_plugin_button
        assert isinstance(button, QPushButton)
        assert button.text() == "安装插件"
        assert button.objectName() == "Primary"
        assert button.isHidden() is False
        assert button.isEnabled() is True
        # 用户可见名称统一「实时对局」：两个 tooltip 均不得再出现旧称「对局中」
        assert "实时对局插件" in page.plugin_label.toolTip(), page.plugin_label.toolTip()
        assert "实时对局插件" in button.toolTip(), button.toolTip()
        assert "对局中" not in (page.plugin_label.toolTip() + button.toolTip())
    finally:
        close_page(page)


def test_installed_hides_button_and_shows_version(qapp, tmp_path):
    """已安装（reason=ok）：按钮隐藏 + 状态行显示「已安装 · 游戏版本 X」。"""
    page = make_page(qapp, SimpleNamespace(cfg=make_cfg(tmp_path, installed=True)))
    try:
        label = page.plugin_label.text()
        assert "已安装" in label, label
        assert GAME_VERSION in label, label
        assert page.install_plugin_button.isHidden() is True
    finally:
        close_page(page)


def test_mismatch_reason_shows_install_button_and_fixes(qapp, tmp_path, monkeypatch):
    """已装版本不匹配（installed=True 但 reason=mismatch）：按 reason 显示安装按钮可一键修复；
    点击安装 → **先过知情同意闸** → 同意后成功 → 重检变 ok → 按钮隐藏、显示已安装。

    2026-12-01 迁移（``04-shell-report`` §10 第 11 条）：旧断言「点击安装直接开工」改为
    「点击只弹同意窗（worker 仍 None、install_plugin 零调用）→ 点「我了解，继续安装」
    才开工」；mismatch 必弹窗、必带「游戏版本已更新」短文案这两条**新增**锁在同一用例里
    （用户口径：绝不允许静默安装）。
    """
    import src.plugin_install as plugin_install

    cfg = make_cfg(tmp_path, installed=True)
    mismatch_message = (
        "已安装的实时对局插件版本较旧（已装 wotban_bridge_0.1.0_2.4.2.0.wotmod，可更新为 "
        "%s）：点击「安装插件」更新" % PLUGIN_NAME)
    fixed = {"done": False}
    install_calls = []

    def fake_detect(cfg_arg=None, project_root=None, **kwargs):
        if fixed["done"]:
            return SimpleNamespace(
                game_dir=str(cfg.game_dir), game_version=GAME_VERSION,
                installed=True, installed_files=(PLUGIN_NAME,), dist_dir="",
                dist_files=(PLUGIN_NAME,),
                message="实时对局插件已安装（%s），无需重复安装" % PLUGIN_NAME,
                can_install=True, reason=PLUGIN_REASON_OK)
        return SimpleNamespace(
            game_dir=str(cfg.game_dir), game_version=GAME_VERSION,
            installed=True, installed_files=("wotban_bridge_0.1.0_2.4.2.0.wotmod",),
            dist_dir="", dist_files=(PLUGIN_NAME,),
            message=mismatch_message, can_install=True, reason=PLUGIN_REASON_MISMATCH)

    def fake_install(cfg=None, project_root=None, logger=None, timeout_s=30.0,
                     cancel_cb=None):
        install_calls.append(1)
        fixed["done"] = True  # 安装成功后重检变 ok
        return {"ok": True, "message": "实时对局插件安装完成", "game_version": GAME_VERSION,
                "target": str(Path(cfg.game_dir) / "mods" / GAME_VERSION / PLUGIN_NAME),
                "installed": True, "source": "local"}

    monkeypatch.setattr(plugin_install, "detect_plugin_state", fake_detect)
    monkeypatch.setattr(plugin_install, "install_plugin", fake_install)
    page = make_page(qapp, SimpleNamespace(cfg=cfg))
    try:
        button = page.install_plugin_button
        # mismatch 时状态行直接用 T2 message（含点击安装引导），按钮必须可见
        assert "点击「安装插件」" in page.plugin_label.text(), page.plugin_label.text()
        assert button.isHidden() is False, "mismatch 必须显示「安装插件」按钮（可一键修复版本）"
        button.click()
        # 2026-12-01：第一道闸 —— 只弹知情同意窗，不静默开工
        dialog = page._consent_dialog
        assert isinstance(dialog, PluginConsentDialog), page._consent_dialog
        assert dialog.isVisible() is True
        assert dialog.isModal() is True
        assert dialog.default_button() is dialog.cancel_button, "安全默认必须是「取消」"
        assert page._plugin_install_worker is None
        assert install_calls == [], "未同意前不得调用 install_plugin"
        # 版本不匹配同样是同一条闸门，只是文案切成「游戏版本已更新」
        assert dialog._is_mismatch() is True
        body = dialog.body_text()
        assert "游戏版本已更新" in body, body
        assert GAME_VERSION in dialog.intro_label.text(), dialog.intro_label.text()
        # 第二道闸：点「我了解，继续安装」
        dialog.install_button.click()
        assert wait_until(
            qapp,
            lambda: "安装完成" in page.plugin_label.text()
            and page._plugin_install_worker is None), page.plugin_label.text()
        settle(qapp, 4)
        assert button.isHidden() is True, "安装成功后按钮必须隐藏"
        assert len(install_calls) == 1, install_calls
        # 安装后重检：reason=ok ⇒ 已安装提示 + 按钮保持隐藏
        page.refresh_plugin_state()
        settle(qapp, 4)
        label = page.plugin_label.text()
        assert "已安装" in label and GAME_VERSION in label, label
        assert button.isHidden() is True
    finally:
        close_page(page)


def test_no_game_dir_guides_manual_select_and_hides_button(qapp, tmp_path):
    """无游戏目录：引导「手动选择游戏目录」+ 安装按钮隐藏。"""
    page = make_page(qapp, SimpleNamespace(cfg=make_cfg(tmp_path, with_game_dir=False)))
    try:
        assert "手动选择游戏目录" in page.plugin_label.text(), page.plugin_label.text()
        assert page.install_plugin_button.isHidden() is True
    finally:
        close_page(page)


def test_missing_install_module_degrades_and_hides_button(qapp, tmp_path, monkeypatch):
    """安装模块不可用：中文降级提示、按钮隐藏、页面不崩。"""
    import src.ui.live_battle as live_battle

    monkeypatch.setattr(live_battle, "_plugin_install_module", lambda: None)
    page = make_page(qapp, SimpleNamespace(cfg=make_cfg(tmp_path)))
    try:
        assert "插件安装模块不可用" in page.plugin_label.text(), page.plugin_label.text()
        assert page.install_plugin_button.isHidden() is True
        # 页面主体仍可用
        assert page.title_label.text() == "实时对局"
    finally:
        close_page(page)


def test_detect_exception_degrades_without_crash(qapp, tmp_path, monkeypatch):
    """检测异常：状态行显示中文失败原因、按钮隐藏、不抛异常。"""
    import src.plugin_install as plugin_install

    def boom(cfg=None, project_root=None):
        raise RuntimeError("模拟探测失败")

    monkeypatch.setattr(plugin_install, "detect_plugin_state", boom)
    page = make_page(qapp, SimpleNamespace(cfg=make_cfg(tmp_path)))
    try:
        label = page.plugin_label.text()
        assert "检测失败" in label and "模拟探测失败" in label, label
        assert page.install_plugin_button.isHidden() is True
    finally:
        close_page(page)


# ---------------------------------------------------------------- 2) 安装点击链路
def test_install_success_hides_button_and_shows_success_message(qapp, tmp_path, monkeypatch):
    """成功路径：点安装 → 同意窗 → 置忙 → 后台 worker → 成功信息（版本/目标路径/重启生效）+ 按钮隐藏。

    2026-12-01 迁移（``04-shell-report`` §10 第 12 条）：「立即置忙」的断言点整体后移到
    「点完同意」之后（点主按钮当下只弹窗）；并**新增**锁住「点主按钮 ⇒ worker 仍 None、
    ``install_plugin`` 零调用、按钮尚未置忙」这条同意闸。
    """
    import src.plugin_install as plugin_install

    calls = []

    def fake_install(cfg=None, project_root=None, logger=None, timeout_s=30.0,
                     cancel_cb=None):
        calls.append(cfg)
        target = Path(cfg.game_dir) / "mods" / GAME_VERSION / PLUGIN_NAME
        return {
            "ok": True,
            "message": "实时对局插件安装完成",
            "game_version": GAME_VERSION,
            "target": str(target),
            "installed": True,
            "source": "local",
        }

    monkeypatch.setattr(plugin_install, "install_plugin", fake_install)
    cfg = make_cfg(tmp_path)
    page = make_page(qapp, SimpleNamespace(cfg=cfg))
    try:
        button = page.install_plugin_button
        assert button.isHidden() is False
        button.click()
        # 2026-12-01：点主按钮只弹知情同意窗 —— 未同意前不许开工
        dialog = page._consent_dialog
        assert isinstance(dialog, PluginConsentDialog)
        assert page._plugin_install_worker is None
        assert calls == [], "未同意前不得调用 install_plugin"
        assert button.isEnabled() is True, "未同意前按钮不得进入「正在安装…」置忙态"
        assert button.text() == "安装插件"
        dialog.install_button.click()      # 「我了解，继续安装」
        # 立即置忙（worker 还在后台线程跑）
        assert button.isEnabled() is False
        assert button.text() == "正在安装…"
        assert "正在准备插件" in page.plugin_label.text(), page.plugin_label.text()
        assert wait_until(qapp, lambda: "安装完成" in page.plugin_label.text()), \
            page.plugin_label.text()
        settle(qapp, 4)
        label = page.plugin_label.text()
        assert GAME_VERSION in label, label
        assert "重启游戏后生效" in label, label
        assert str(Path(cfg.game_dir)) in label, label
        assert button.isHidden() is True
        assert button.text() == "安装插件"
        assert len(calls) == 1, calls
    finally:
        close_page(page)


def test_install_failure_shows_chinese_reason_and_button_can_retry(qapp, tmp_path, monkeypatch):
    """失败路径：中文原因回显、按钮恢复可点，再点（再同意）会重新调用（可重试）。

    2026-12-01 迁移（``04-shell-report`` §10 第 13 条）：两次点安装都要先过同意闸；
    「重试会再次调用」的断言原样保留（第二次也要点确认才算数）。
    """
    import src.plugin_install as plugin_install

    calls = []

    def fake_install(cfg=None, project_root=None, logger=None, timeout_s=30.0,
                     cancel_cb=None):
        calls.append(1)
        return {
            "ok": False,
            "message": "从远端下载插件文件失败：网络不可用（模拟）",
            "game_version": "",
            "target": "",
            "installed": False,
            "source": "none",
        }

    monkeypatch.setattr(plugin_install, "install_plugin", fake_install)
    page = make_page(qapp, SimpleNamespace(cfg=make_cfg(tmp_path)))
    try:
        button = page.install_plugin_button
        button.click()
        assert page._plugin_install_worker is None and calls == []
        page._consent_dialog.install_button.click()
        assert wait_until(
            qapp,
            lambda: "网络不可用" in page.plugin_label.text()
            and page._plugin_install_worker is None)
        settle(qapp, 4)
        assert "网络不可用" in page.plugin_label.text(), page.plugin_label.text()
        assert button.isHidden() is False
        assert button.isEnabled() is True
        assert button.text() == "安装插件"
        # 可再点（重试）：同样先弹同意窗、同意后才真正再调用一次
        button.click()
        retry_dialog = page._consent_dialog
        assert isinstance(retry_dialog, PluginConsentDialog)
        assert len(calls) == 1, "第二次点击未同意前不得再次调用"
        retry_dialog.install_button.click()
        assert wait_until(qapp, lambda: len(calls) == 2), calls
        # 兜底失败文案同样是统一后的「实时对局插件」
        page._on_plugin_install_failed("")
        assert "安装实时对局插件失败" in page.plugin_label.text(), page.plugin_label.text()
        assert "对局中" not in page.plugin_label.text()
    finally:
        close_page(page)


# ---------------------------------------------------------------- 3) 切页重新检测
def test_switch_page_redetects_plugin_state(qapp, tmp_path, monkeypatch):
    """从录像回放页切到实时对局页（每次 showEvent）都会重新检测插件状态；未安装按钮可见。

    2026-12-01 迁移（``04-shell-report`` §10 第 14 条）：切页入口由顶栏按钮改为
    左侧导航「实时对局 / 录像回放」；「每切一次重检一次」的计数断言原样保留，
    并新增断言导航选中态与 ``page_stack`` 同步。
    """
    import src.plugin_install as plugin_install

    calls = []
    real_detect = plugin_install.detect_plugin_state

    def counting(cfg=None, project_root=None):
        calls.append(1)
        return real_detect(cfg=cfg, project_root=project_root)

    monkeypatch.setattr(plugin_install, "detect_plugin_state", counting)
    service = AppService(cfg=make_cfg(tmp_path), mock=True)
    window = MainWindow(service)
    window.resize(*TARGET_WINDOW_SIZE)
    window.show()
    settle(qapp, 4)
    try:
        baseline = len(calls)
        assert baseline >= 1, "初始化应检测一次插件状态"
        window.sidebar.button(PAGE_LIVE).click()   # -> 实时对局页
        settle(qapp, 4)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_LIVE]
        assert window.sidebar.current_key() == PAGE_LIVE
        first_show = len(calls)
        assert first_show > baseline, "切到实时对局页应重新检测"
        page = window.live_battle_page
        assert page.install_plugin_button.isHidden() is False
        window.sidebar.button(PAGE_REPLAY).click()  # -> 录像回放页
        settle(qapp, 4)
        assert window.page_stack.currentIndex() == PAGE_INDEX[PAGE_REPLAY]
        window.sidebar.button(PAGE_LIVE).click()    # -> 实时对局页（再次检测）
        settle(qapp, 4)
        assert len(calls) > first_show, "再次切回应再次检测"
        assert page.install_plugin_button.isHidden() is False
    finally:
        window.shutdown()
        window.close()
        service.dispose()
        qapp.processEvents()


# ---------------------------------------------------------------- 4) 与匹配 worker / 监听互不影响
def test_install_worker_does_not_block_battle_rendering(qapp, tmp_path, monkeypatch):
    """安装 worker 在跑时，实时对局仍能接收名册并渲染（两个 worker 相互独立）。

    2026-12-01 迁移（``04-shell-report`` §10 第 15 条）：安装启动改为「点主按钮 → 点同意」，
    「安装期间名册 / 监听不受影响」的断言原样保留。
    """
    import src.plugin_install as plugin_install

    def slow_install(cfg=None, project_root=None, logger=None, timeout_s=30.0,
                     cancel_cb=None):
        time.sleep(0.2)  # 模拟后台耗时（不联网）
        return {"ok": True, "message": "实时对局插件安装完成",
                "game_version": GAME_VERSION, "target": "", "installed": True,
                "source": "local"}

    monkeypatch.setattr(plugin_install, "install_plugin", slow_install)
    cfg = make_cfg(tmp_path)
    controller = FakeController()
    matched = models.MatchedPlayer(nickname="测试玩家", dbid=7048614299, team=1,
                                   tank="E 100", clan_abbrev="T01")
    service = SimpleNamespace(cfg=cfg, match_live_roster=lambda players: [matched],
                              current_environment=lambda: None)
    page = LiveBattlePage(service=service, controller=controller)
    page.resize(*TARGET_WINDOW_SIZE)
    page.show()
    settle(qapp, 4)
    try:
        assert page.start_listener() is True
        controller.push_battle_started({
            "battle_id": "t4-1", "map": "费舍尔湾", "own_team": 1,
            "players": [{"name": "测试玩家", "dbid": 7048614299, "team": 1,
                         "tank": "E 100", "clan": "T01"}],
        })
        assert wait_until(qapp, lambda: bool(page.get_matches())), "实时名册未渲染"
        page.install_plugin_button.click()   # 先过同意闸
        assert page._consent_dialog is not None
        assert page.install_plugin_button.isEnabled() is True, "未同意前不得置忙"
        page._consent_dialog.install_button.click()
        assert page.install_plugin_button.isEnabled() is False
        # 安装期间实时对局数据仍在（监听 / 匹配不受安装 worker 影响）
        assert page.get_battle()["battle_id"] == "t4-1"
        assert page.teams_panel.total_count() == 1
        assert page.is_listening() is True
        assert wait_until(qapp, lambda: "安装完成" in page.plugin_label.text()), \
            page.plugin_label.text()
        assert page.get_battle()["battle_id"] == "t4-1"
        assert page.teams_panel.total_count() == 1
    finally:
        close_page(page)


# ---------------------------------------------------------------- 5) 三态固定值（去环境依赖）
def _pinned_state(reason: str, **overrides) -> SimpleNamespace:
    """构造一个插件状态替身（字段与 ``PluginState`` 一致，纯内存、不碰文件系统）。"""
    installed = bool(overrides.pop("installed", reason == PLUGIN_REASON_OK))
    can_install = bool(overrides.pop("can_install",
                                     reason in (PLUGIN_REASON_NOT_INSTALLED,
                                                PLUGIN_REASON_MISMATCH)))
    default_message = {
        PLUGIN_REASON_OK: "实时对局插件已安装（%s），无需重复安装" % PLUGIN_NAME,
        PLUGIN_REASON_NOT_INSTALLED: "插件：未安装（游戏版本 %s）· 点击「安装插件」一键安装"
                                     % GAME_VERSION,
        PLUGIN_REASON_MISMATCH: (
            "已安装的实时对局插件版本较旧（已装 wotban_bridge_0.1.0_2.4.2.0.wotmod，可更新为 "
            "%s）：点击「安装插件」更新" % PLUGIN_NAME),
    }.get(reason, "")
    payload = dict(
        game_dir="X:/fake/game", game_version=GAME_VERSION, installed=installed,
        installed_files=(PLUGIN_NAME,) if installed else (),
        dist_dir="X:/fake/proj/plugin_dist", dist_files=(PLUGIN_NAME,),
        message=default_message, can_install=can_install, reason=reason,
    )
    payload.update(overrides)
    return SimpleNamespace(**payload)


@pytest.mark.parametrize("reason", [PLUGIN_REASON_OK, PLUGIN_REASON_NOT_INSTALLED,
                                    PLUGIN_REASON_MISMATCH])
def test_plugin_state_three_reasons_pinned_without_real_game_dir(qapp, tmp_path, monkeypatch,
                                                                reason):
    """插件三态显示契约：``ok`` / ``not_installed`` / ``mismatch`` **全部打固定值**。

    任务 ③（去环境依赖）：旧写法靠「本机 mods 里装没装某个版本的插件」反推状态 ——
    本机 mods 还是 0.1.1、发行目录已升 0.2.0 ⇒ 状态变成 ``mismatch``、文案变中文修复引导，
    用例随机飘红。本用例把 ``plugin_dist`` 路径与 ``detect_plugin_state`` 的返回**都钉死**
    （``project_root`` 指向不存在的 tmp 路径 + 探测函数直接返回常量），三态各跑一遍，
    真实游戏目录 / 真实发行包一个字节都不读。

    判据（弄红法）：
    - ``ok`` ⇒ 状态行 == ``PLUGIN_INSTALLED_FMT % 版本``、按钮隐藏；
      把 ``refresh_plugin_state`` 的 ``reason == ok`` 分支改掉 ⇒ 必红。
    - ``not_installed`` ⇒ 状态行含「未安装」「安装插件」、按钮可见可点；改 ``can_install``
      判定或删 ``button.show()`` ⇒ 必红。
    - ``mismatch`` ⇒ 状态行直接用 ``state.message``（含「点击「安装插件」」）、按钮可见；
      把 mismatch 从 ``PLUGIN_INSTALLABLE_REASONS`` 里去掉 ⇒ 必红。
    """
    import src.plugin_install as plugin_install

    pinned = _pinned_state(reason)
    # ① plugin_dist 路径钉死到不存在的 tmp 目录（真实发行目录 / 真实游戏目录都不参与）
    monkeypatch.setattr(plugin_install, "PLUGIN_DIST_DIR_NAME",
                        "plugin_dist_missing_%s" % reason)
    # ② 探测返回值钉死
    monkeypatch.setattr(plugin_install, "detect_plugin_state",
                        lambda cfg=None, project_root=None: pinned)
    cfg = make_cfg(tmp_path, installed=False)
    # 假 cfg 的游戏目录 / 项目根也指到不存在的路径：任何写文件或退回真实目录的动作都会立刻暴露
    game_dir = tmp_path / "game-empty"
    project_root = tmp_path / "proj-empty"
    cfg = Config(project_root=project_root, game_dir=game_dir,
                 data_dir=cfg.data_dir, log_dir=cfg.log_dir, db_path=cfg.db_path,
                 archive_dir=cfg.archive_dir)
    assert not game_dir.exists() and not project_root.exists()
    page = make_page(qapp, SimpleNamespace(cfg=cfg))
    try:
        button = page.install_plugin_button
        label = page.plugin_label.text()
        assert page._plugin_state is pinned
        if reason == PLUGIN_REASON_OK:
            assert label == PLUGIN_INSTALLED_FMT % GAME_VERSION, label
            assert button.isHidden() is True, "ok 时不得显示安装按钮"
        elif reason == PLUGIN_REASON_NOT_INSTALLED:
            assert "未安装" in label and "安装插件" in label, label
            assert button.isHidden() is False
            assert button.isEnabled() is True
            assert button.text() == "安装插件"
        else:  # mismatch
            assert page._plugin_state.reason == PLUGIN_REASON_MISMATCH
            assert label == pinned.message, label
            assert "点击「安装插件」" in label, label
            assert "版本较旧" in label, label
            assert button.isHidden() is False, "mismatch 必须给出修复入口"
        # 三种状态都不许在磁盘上留下任何东西（游戏目录 / 发行目录都不存在）
        assert not (tmp_path / "game-empty").exists()
        assert not (tmp_path / "proj-empty").exists()
    finally:
        close_page(page)

# ---------------------------------------------------------------- 6) 2026-12-02 新状态：版本更新 / token 缺失
def test_token_missing_shows_install_button_and_repairs(qapp, tmp_path):
    """已装 wotmod 但 token 缺失：按钮必须可见（P1-1），点一次安装补写 token 后变「已安装」。

    弄红：把 ``token_missing`` 从 ``PLUGIN_INSTALLABLE_REASONS`` 去掉（或让 ok 分支吞掉）
    ⇒ 按钮隐藏、本条断言失败。
    """
    import src.plugin_install as plugin_install

    cfg = make_cfg(tmp_path, installed=True, with_token=False)
    token_path = Path(cfg.game_dir) / "mods" / GAME_VERSION / "wotban_bridge.token"
    assert not token_path.exists()
    page = make_page(qapp, SimpleNamespace(cfg=cfg))
    try:
        label = page.plugin_label.text()
        assert label == plugin_install.TOKEN_MISSING_MESSAGE, label
        assert page._plugin_state.reason == PLUGIN_REASON_TOKEN_MISSING
        button = page.install_plugin_button
        assert button.isHidden() is False, "token 缺失必须保留「安装插件」补装入口"
        assert button.isEnabled() is True
        button.click()
        dialog = page._consent_dialog
        assert isinstance(dialog, PluginConsentDialog)
        assert dialog.install_button is not None
        dialog.install_button.click()   # 「我了解，继续安装」
        assert wait_until(qapp, lambda: token_path.is_file()), "安装动作必须写 token"
        assert wait_until(qapp, lambda: "安装完成" in page.plugin_label.text()), \
            page.plugin_label.text()
        token = token_path.read_text(encoding="utf-8").strip()
        assert len(token) == 32 and all(c in "0123456789abcdef" for c in token), token
        # 补装后重检：reason=ok ⇒ 已安装 + 按钮隐藏
        page.refresh_plugin_state(force=True)
        settle(qapp, 3)
        assert "已安装" in page.plugin_label.text(), page.plugin_label.text()
        assert button.isHidden() is True
    finally:
        close_page(page)


def test_version_updated_shows_notice_and_install_button(qapp, tmp_path):
    """游戏 2.4.2.0 -> 2.4.2.1 后新目录为空：状态行提示「请安装新版本插件」、按钮可见、
    同意窗用「游戏版本已更新」文案；装完落 mods\\2.4.2.1\\，旧目录不动（A1 + A3）。

    弄红：删掉旧目录里的插件（从没装过）⇒ 状态变 not_installed、文案不含「游戏版本已更新」。
    """
    cfg = make_upgraded_cfg(tmp_path)
    old_plugin = Path(cfg.game_dir) / "mods" / "2.4.2.0" / "wotban_bridge_0.1.1_2.4.2.0.wotmod"
    page = make_page(qapp, SimpleNamespace(cfg=cfg))
    try:
        label = page.plugin_label.text()
        assert "检测到游戏版本已更新（2.4.2.0 → 2.4.2.1）" in label, label
        assert "请安装新版本插件" in label, label
        assert page._plugin_state.reason == PLUGIN_REASON_VERSION_UPDATED
        button = page.install_plugin_button
        assert button.isHidden() is False, "版本更新后必须显示「安装插件」按钮"
        button.click()
        dialog = page._consent_dialog
        assert isinstance(dialog, PluginConsentDialog)
        assert dialog._is_mismatch() is True, "版本更新走「需要重装」短文案"
        assert "游戏版本已更新" in dialog.body_text(), dialog.body_text()
        assert "2.4.2.1" in dialog.intro_label.text(), dialog.intro_label.text()
        assert dialog.default_button() is dialog.cancel_button
        dialog.install_button.click()
        target = Path(cfg.game_dir) / "mods" / "2.4.2.1" / "wotban_bridge_0.2.0_2.4.2.1.wotmod"
        assert wait_until(qapp, lambda: target.is_file()), "安装必须落到新版本目录"
        assert wait_until(qapp, lambda: "安装完成" in page.plugin_label.text()), \
            page.plugin_label.text()
        assert old_plugin.read_bytes() == b"old-installed-plugin", "旧版本目录不得被改动"
        assert not (Path(cfg.game_dir) / "mods" / "2.4.2.0" / "wotban_bridge.token").exists(), \
            "不得往旧版本目录写 token"
        # 重检：新目录有插件 + token ⇒ 已安装
        page.refresh_plugin_state(force=True)
        settle(qapp, 3)
        assert page._plugin_state.reason == PLUGIN_REASON_OK, page._plugin_state.reason
        assert button.isHidden() is True
    finally:
        close_page(page)


def test_version_warning_surfaced_when_xml_conflicts(qapp, tmp_path):
    """version.xml 与 mods 实际目录冲突：按实际目录显示「已安装」，同时把告警显示出来（P1-2）。

    弄红：让 ok 分支丢掉 ``state.version_warning``（旧实现）⇒ 状态行不含
    「version.xml 写的是 2.4.2.1」，本条失败。
    """
    project_root = tmp_path / "proj-conflict"
    (project_root / "plugin_dist").mkdir(parents=True)
    game_dir = tmp_path / "game-conflict"
    mods_dir = game_dir / "mods" / "2.4.2.0"
    mods_dir.mkdir(parents=True)
    (game_dir / "version.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<version> v.2.4.2.1 #1013 </version>\n',
        encoding="utf-8")
    (mods_dir / PLUGIN_NAME).write_bytes(b"fake-wotmod-content")
    (mods_dir / "wotban_bridge.token").write_text("b" * 32 + "\n", encoding="utf-8")
    data_dir = tmp_path / "data-conflict"
    data_dir.mkdir()
    cfg = Config(project_root=project_root, game_dir=game_dir, data_dir=data_dir,
                 log_dir=tmp_path / "log-conflict", db_path=data_dir / "wotban.db",
                 archive_dir=tmp_path / "archive-conflict")
    page = make_page(qapp, SimpleNamespace(cfg=cfg))
    try:
        label = page.plugin_label.text()
        assert "已安装" in label and "2.4.2.0" in label, label
        assert "version.xml 写的是 2.4.2.1" in label, "版本口径告警必须在界面上显示：%s" % label
        assert page.install_plugin_button.isHidden() is True
    finally:
        close_page(page)


@pytest.mark.parametrize("reason", [PLUGIN_REASON_VERSION_UPDATED, PLUGIN_REASON_TOKEN_MISSING])
def test_new_reasons_pinned_show_button_and_message(qapp, tmp_path, monkeypatch, reason):
    """新 reason（version_updated / token_missing）打固定值：状态行 = state.message、按钮可见。"""
    import src.plugin_install as plugin_install

    message = {
        PLUGIN_REASON_VERSION_UPDATED: (
            "检测到游戏版本已更新（2.4.2.0 → 2.4.2.1），请安装新版本插件。"
            "点击「安装插件」将复制 %s 到 <游戏目录>\\mods\\2.4.2.1\\"
            % "wotban_bridge_0.2.0_2.4.2.1.wotmod"),
        PLUGIN_REASON_TOKEN_MISSING: plugin_install.TOKEN_MISSING_MESSAGE,
    }[reason]
    pinned = _pinned_state(reason, message=message, can_install=True,
                           installed=(reason == PLUGIN_REASON_TOKEN_MISSING))
    monkeypatch.setattr(plugin_install, "detect_plugin_state",
                        lambda cfg=None, project_root=None: pinned)
    page = make_page(qapp, SimpleNamespace(cfg=make_cfg(tmp_path)))
    try:
        assert page._plugin_state is pinned
        assert page.plugin_label.text() == message, page.plugin_label.text()
        button = page.install_plugin_button
        assert button.isHidden() is False, "新 reason 必须显示「安装插件」按钮"
        assert button.isEnabled() is True
    finally:
        close_page(page)
