# -*- coding: utf-8 -*-
"""T4 实时对局页插件安装 UI 测试（offscreen；tmp 假游戏目录/发行目录；不联网、不写真实游戏目录、不占端口）。

覆盖（对齐 task-4 验收）
------------------------
1. 切到「实时对局」页先检测插件状态：
   - 未安装 ⇒ 中文提示（含「安装插件」）+ 按钮可见（Primary 主按钮）；
   - 已安装 ⇒ 按钮隐藏 + 「已安装 · 游戏版本 X」；
   - 无游戏目录 ⇒ 引导「手动选择游戏目录」+ 按钮隐藏；
   - 安装模块不可用 / 检测异常 ⇒ 中文降级、不崩；
2. 「安装插件」点击链路：立即置忙（禁用 + 文本「正在安装…」+ 提示「正在准备插件…」）→
   ``ServiceWorker`` 后台调 ``install_plugin``（monkeypatch 替身，不联网）→
   成功：按钮隐藏 + 成功信息（游戏版本 / 目标路径 / 重启游戏后生效）；
   失败：中文原因回显 + 按钮恢复可再点（重试会再次调用）；
3. 切页（返回录像再切回实时对局）每次都会重新检测（monkeypatch 计数断言）；
4. 安装 worker 与匹配 worker 相互独立：安装期间实时对局渲染 / 监听状态不受影响；
5. 不写真实游戏目录、不真连 GitHub（全部 tmp 假目录 + monkeypatch 替身）。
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
from src.ui.live_battle import LiveBattlePage  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402

GAME_VERSION = "2.4.2.0"
PLUGIN_NAME = "wotban_bridge_0.1.1_2.4.2.0.wotmod"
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
             with_dist: bool = True) -> Config:
    """构造假配置：tmp 项目根（plugin_dist）+ tmp 假游戏目录（version.xml / mods）。"""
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
    点击安装成功 → 重检变 ok → 按钮隐藏、显示已安装。"""
    import src.plugin_install as plugin_install

    cfg = make_cfg(tmp_path, installed=True)
    mismatch_message = (
        "已安装的对局中插件版本较旧（已装 wotban_bridge_0.1.0_2.4.2.0.wotmod，可更新为 "
        "%s）：点击「安装插件」更新" % PLUGIN_NAME)
    fixed = {"done": False}
    install_calls = []

    def fake_detect(cfg_arg=None, project_root=None, **kwargs):
        if fixed["done"]:
            return SimpleNamespace(
                game_dir=str(cfg.game_dir), game_version=GAME_VERSION,
                installed=True, installed_files=(PLUGIN_NAME,), dist_dir="",
                dist_files=(PLUGIN_NAME,),
                message="对局中插件已安装（%s），无需重复安装" % PLUGIN_NAME,
                can_install=True, reason="ok")
        return SimpleNamespace(
            game_dir=str(cfg.game_dir), game_version=GAME_VERSION,
            installed=True, installed_files=("wotban_bridge_0.1.0_2.4.2.0.wotmod",),
            dist_dir="", dist_files=(PLUGIN_NAME,),
            message=mismatch_message, can_install=True, reason="mismatch")

    def fake_install(cfg=None, project_root=None, logger=None, timeout_s=30.0):
        install_calls.append(1)
        fixed["done"] = True  # 安装成功后重检变 ok
        return {"ok": True, "message": "对局中插件安装完成", "game_version": GAME_VERSION,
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
    """成功路径：点击后置忙 → 后台 worker → 成功信息（版本/目标路径/重启生效）+ 按钮隐藏。"""
    import src.plugin_install as plugin_install

    calls = []

    def fake_install(cfg=None, project_root=None, logger=None, timeout_s=30.0):
        calls.append(cfg)
        target = Path(cfg.game_dir) / "mods" / GAME_VERSION / PLUGIN_NAME
        return {
            "ok": True,
            "message": "对局中插件安装完成",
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
    """失败路径：中文原因回显、按钮恢复可点，再点会重新调用（可重试）。"""
    import src.plugin_install as plugin_install

    calls = []

    def fake_install(cfg=None, project_root=None, logger=None, timeout_s=30.0):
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
        assert wait_until(
            qapp,
            lambda: "网络不可用" in page.plugin_label.text()
            and page._plugin_install_worker is None)
        settle(qapp, 4)
        assert "网络不可用" in page.plugin_label.text(), page.plugin_label.text()
        assert button.isHidden() is False
        assert button.isEnabled() is True
        assert button.text() == "安装插件"
        # 可再点（重试）
        button.click()
        assert wait_until(qapp, lambda: len(calls) == 2), calls
        # 兜底失败文案同样是统一后的「实时对局插件」
        page._on_plugin_install_failed("")
        assert "安装实时对局插件失败" in page.plugin_label.text(), page.plugin_label.text()
        assert "对局中" not in page.plugin_label.text()
    finally:
        close_page(page)


# ---------------------------------------------------------------- 3) 切页重新检测
def test_switch_page_redetects_plugin_state(qapp, tmp_path, monkeypatch):
    """从录像页切到实时对局页（每次 showEvent）都会重新检测插件状态；未安装按钮可见。"""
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
        window.live_battle_button.click()   # -> 实时对局页
        settle(qapp, 4)
        assert window.page_stack.currentIndex() == 1
        first_show = len(calls)
        assert first_show > baseline, "切到实时对局页应重新检测"
        page = window.live_battle_page
        assert page.install_plugin_button.isHidden() is False
        window.live_battle_button.click()   # -> 录像页
        settle(qapp, 4)
        assert window.page_stack.currentIndex() == 0
        window.live_battle_button.click()   # -> 实时对局页（再次检测）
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
    """安装 worker 在跑时，实时对局仍能接收名册并渲染（两个 worker 相互独立）。"""
    import src.plugin_install as plugin_install

    def slow_install(cfg=None, project_root=None, logger=None, timeout_s=30.0):
        time.sleep(0.2)  # 模拟后台耗时（不联网）
        return {"ok": True, "message": "对局中插件安装完成",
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
        page.install_plugin_button.click()   # 后台安装进行中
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
