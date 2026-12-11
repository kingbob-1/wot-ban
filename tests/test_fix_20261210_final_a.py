# -*- coding: utf-8 -*-
"""收尾修复判据（2026-12-10 · fix-final-a）。

覆盖 `temp/audit-20261210/audit-fix.md` 留下的四条尾巴：

1. **P0 尾巴**：未鉴权 / 降级必须在界面上常驻可见（禁止静默）
   - `LiveBattlePage` 订阅 `auth_state_changed`，降级时状态区出现「已降级 + 条数 + 来源」；
   - `protocol.verify_auth(allow_legacy_no_token=False)` 时 v1 无 token 被拒（中文原因）；
   - 正常 token 消息不误报「已降级」；
   - `Config.allow_legacy_no_token` 默认 True、可持久化关闭，CLI 自检打印当前口径。
2. **P1-7**：提示条改成覆盖式浮层（overlay），显隐前后 `page_stack.height()` 不变。
3. **P2**：`_set_token` 说明文案不再自我嵌套（审计 P2-1）；
   `_swap_bans_from_temp_db` 的 `BEGIN IMMEDIATE` 裸 `sqlite3` 异常转 `ServiceError`（P2-4）。

测试纪律：offscreen；只用本机回环 socket（不联网）；库 / 配置全部落 `tmp_path`
（`tests/conftest.py` 已把真实库与真实配置隔离）。
"""
import socket
import sqlite3
import time

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRect
from PySide6.QtWidgets import QApplication

from src import config as config_module
from src.live import LiveBattleController, protocol
from src.live.server import LiveBattleServer
from src.ui import live_battle as live_battle_module
from src.ui import theme

TOKEN = "0123456789abcdef0123456789abcdef"
WRONG_TOKEN = "ffffffffffffffffffffffffffffffff"

TARGET_WINDOW_WIDTH = 1600
TARGET_WINDOW_HEIGHT = 900


# ---------------------------------------------------------------- 通用辅助
def free_port() -> int:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def connect(port: int) -> socket.socket:
    return socket.create_connection(("127.0.0.1", port), timeout=5)


def send(sock: socket.socket, payload: dict) -> None:
    sock.sendall(protocol.encode_message(payload))


def wait_until(predicate, timeout: float = 8.0, app=None) -> bool:
    """轮询条件（有 Qt 事件循环时顺带驱动，信号跨线程排队要靠它落地）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if app is not None:
            _process_events(app)
        if predicate():
            return True
        time.sleep(0.02)
    if app is not None:
        _process_events(app)
    return bool(predicate())


def _process_events(app) -> None:
    app.processEvents()
    try:
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    except Exception:  # noqa: BLE001 - 老 Qt / 无事件循环时跳过
        pass
    app.processEvents()


def settle(app, rounds: int = 6) -> None:
    for _ in range(rounds):
        _process_events(app)
        time.sleep(0.02)


@pytest.fixture(scope="session")
def qapp():
    """会话级 QApplication（offscreen），与既有 GUI 用例同一套主题基线。"""
    app = QApplication.instance() or QApplication([])
    theme.configure_application(app)
    yield app


@pytest.fixture(autouse=True)
def _no_plugin_probe(monkeypatch):
    """插件安装探测打桩为「模块不可用」：不读本机游戏目录、不联网。"""
    monkeypatch.setattr(live_battle_module, "_plugin_install_module", lambda: None)


def make_service(allow_legacy: bool = True):
    """mock 业务门面（配置 / 库被 conftest 隔离到 tmp，不碰真实数据）。"""
    from src.app.service import AppService
    from src.config import load_config

    cfg = load_config()
    cfg.allow_legacy_no_token = bool(allow_legacy)
    return AppService(cfg=cfg, mock=True)


def make_live_page(service, controller=None):
    page = live_battle_module.LiveBattlePage(service, controller=controller)
    page.resize(1400, 800)
    page.show()
    QApplication.instance().processEvents()
    return page


def make_main_window(qapp):
    from src.ui.main_window import MainWindow

    service = make_service()
    window = MainWindow(service)
    window.resize(TARGET_WINDOW_WIDTH, TARGET_WINDOW_HEIGHT)
    window.show()
    settle(qapp)
    if window._update_timer is not None:
        window._update_timer.stop()
    return window, service


def rect_in_window(widget, window) -> QRect:
    """控件矩形换算到窗口坐标系（浮层 / 免责声明跨父子比较用）。"""
    return QRect(widget.mapTo(window, QPoint(0, 0)), widget.size())


# ================================================================ 1) P0 尾巴 · UI
def test_auth_line_shows_degraded_count_and_source(qapp):
    """P0 尾巴：降级时实时页常驻小字必须出现「已降级 + 条数 + 最近来源」。

    判据强度：走真实 socket 让真 controller 降级两次，断言文案里的计数从 1 涨到 2、
    objectName 从 MetaHint 变 WarnHint、并带「兼容老插件」开关状态。
    弄红：把 ``_connect_controller`` 里的 ``("auth_state_changed", self._on_auth_state)``
    删掉（回到审计时的「全仓零订阅」）⇒ 小字永远停在「token 正常」⇒ 本条必红。
    """
    service = make_service()
    controller = LiveBattleController(port=free_port(), token=TOKEN)
    page = make_live_page(service, controller)
    client = None
    try:
        assert page.start_listener(controller.port) is True
        settle(qapp)
        assert "token 正常" in page.auth_label.text(), page.auth_label.text()
        assert "兼容老插件：开" in page.auth_label.text(), page.auth_label.text()
        assert page.auth_label.objectName() == "MetaHint"

        client = connect(controller.port)
        send(client, {"v": 1, "type": "hello", "mod": "wotban_bridge", "mod_version": "0.1.1"})
        assert wait_until(
            lambda: "已降级" in page.auth_label.text()
            and "1 条" in page.auth_label.text(), app=qapp), page.auth_label.text()
        assert "v=1" in page.auth_label.text(), page.auth_label.text()
        assert page.auth_label.objectName() == "WarnHint", page.auth_label.objectName()
        assert page.auth_label.isVisible() is True, "降级小字必须常驻可见（禁止静默）"

        send(client, {"v": 1, "type": "heartbeat", "battle_id": "x", "seq": 1})
        assert wait_until(
            lambda: "2 条" in page.auth_label.text(), app=qapp), page.auth_label.text()
        assert "兼容老插件：开" in page.auth_label.text()
    finally:
        if client is not None:
            client.close()
        page.shutdown()
        page.close()
        page.deleteLater()
        service.dispose()
        qapp.processEvents()


def test_auth_line_normal_token_is_not_misreported(qapp):
    """P0 尾巴：合法 token 消息不得被误报成「已降级」（正常时显示「token 正常」）。"""
    service = make_service()
    controller = LiveBattleController(port=free_port(), token=TOKEN)
    page = make_live_page(service, controller)
    client = None
    try:
        assert page.start_listener(controller.port) is True
        client = connect(controller.port)
        send(client, {
            "v": 2, "type": "battle_start", "battle_id": "final-a-normal",
            "map": "费舍尔湾", "own_team": 1,
            "players": [{"name": "正常玩家", "dbid": 11, "team": 1}],
            "token": TOKEN,
        })
        assert wait_until(lambda: controller.latest_battle() is not None, app=qapp)
        assert controller.degraded_count() == 0, controller.auth_detail()
        assert wait_until(
            lambda: "token 正常" in page.auth_label.text(), app=qapp), page.auth_label.text()
        assert "已降级" not in page.auth_label.text(), page.auth_label.text()
        assert page.auth_label.objectName() == "MetaHint", page.auth_label.objectName()
    finally:
        if client is not None:
            client.close()
        page.shutdown()
        page.close()
        page.deleteLater()
        service.dispose()
        qapp.processEvents()


def test_auth_line_shows_switch_off_when_config_disables_legacy(qapp):
    """P0 尾巴：配置关掉兼容时，界面必须显示「兼容老插件：关」（用户看得见、能关）。"""
    service = make_service(allow_legacy=False)
    controller = LiveBattleController(
        port=free_port(), token=TOKEN, allow_legacy_no_token=False)
    page = make_live_page(service, controller)
    try:
        assert page.start_listener(controller.port) is True
        settle(qapp)
        assert "兼容老插件：关" in page.auth_label.text(), page.auth_label.text()
        assert controller.allow_legacy_no_token() is False
    finally:
        page.shutdown()
        page.close()
        page.deleteLater()
        service.dispose()
        qapp.processEvents()


# ================================================================ 1) P0 尾巴 · 协议
def test_allow_legacy_disabled_rejects_v1_without_token():
    """P0 尾巴：``allow_legacy_no_token=False`` 时 v1 无 token 必须拒绝，并给中文原因。

    弄红：把 ``verify_auth`` 里 ``if not allow_legacy_no_token`` 分支删掉（永远兼容）
    ⇒ ``ok`` 变 True ⇒ 本条必红。
    """
    message = protocol.decode_message(b'{"v":1,"type":"hello","mod":"wotban_bridge"}')
    verdict = protocol.verify_auth(message, TOKEN, allow_legacy_no_token=False)
    assert verdict.ok is False
    assert verdict.reason == protocol.AUTH_REJECT_LEGACY_DISABLED
    assert verdict.degraded is False
    assert "已关闭老插件兼容" in verdict.detail
    assert "allow_legacy_no_token" in verdict.detail
    # 默认口径（保持对 0.1.1 老插件的兼容）不受影响
    verdict_default = protocol.verify_auth(message, TOKEN)
    assert verdict_default.ok is True and verdict_default.degraded is True
    assert verdict_default.source == protocol.AUTH_SOURCE_LEGACY_V1


def test_server_rejects_legacy_when_compat_disabled_and_does_not_count_degraded():
    """P0 尾巴：服务端开关关闭后，v1 名册不进业务链路、也不计入 degraded。"""
    server = LiveBattleServer(
        port=free_port(), token=TOKEN, allow_legacy_no_token=False)
    ok, message = server.start()
    assert ok, message
    client = None
    try:
        client = connect(server.port)
        send(client, {"v": 1, "type": "battle_start", "battle_id": "legacy-off",
                      "players": [{"name": "老插件", "dbid": 7}]})
        assert wait_until(lambda: server.stats()["auth"]["rejected"] == 1)
        time.sleep(0.2)  # 给「万一被放行」的窗口，让断言真的来得及红
        assert server.latest_battle() is None
        auth = server.stats()["auth"]
        assert auth["last_reject"] == protocol.AUTH_REJECT_LEGACY_DISABLED
        assert auth["degraded"] == 0
        assert auth["allow_legacy_no_token"] is False
    finally:
        if client is not None:
            client.close()
        server.stop()


def test_server_legacy_default_still_degrades_and_reports_source():
    """P0 尾巴：默认（兼容开）时 v1 仍放行，但 stats 必须带降级条数 + 来源。"""
    server = LiveBattleServer(port=free_port(), token=TOKEN)
    ok, message = server.start()
    assert ok, message
    client = None
    try:
        client = connect(server.port)
        send(client, {"v": 1, "type": "hello", "mod_version": "0.1.1"})
        assert wait_until(lambda: server.degraded_count() == 1)
        auth = server.stats()["auth"]
        assert auth["mode"] == protocol.AUTH_MODE_NO_AUTH
        assert auth["degraded"] == 1
        assert auth["degraded_source"] == protocol.AUTH_SOURCE_LEGACY_V1
        assert auth["allow_legacy_no_token"] is True
    finally:
        if client is not None:
            client.close()
        server.stop()


# ================================================================ 1) P0 尾巴 · 配置
def test_config_allow_legacy_no_token_default_and_roundtrip(tmp_path, capsys):
    """P0 尾巴：配置项默认 True；写盘 / 读回 / 手工字符串 "false" / CLI 自检都正确。"""
    cfg = config_module.Config(project_root=tmp_path)
    cfg.auto_detect = False
    assert cfg.allow_legacy_no_token is True, "默认必须保留老插件兼容（不得默认关掉）"

    cfg.allow_legacy_no_token = False
    target = tmp_path / "config.local.json"
    config_module.save_config(cfg, target)
    # 注：conftest 的隔离包装器签名只有 (config_path, auto_detect, verbose)，
    # 这里不传 persist_cleanup（tmp 配置文件，清理写回不碰真实用户数据）。
    loaded = config_module.load_config(target, auto_detect=False, verbose=False)
    assert loaded.allow_legacy_no_token is False

    # 手工把配置写成字符串 "false" 也必须关掉（不能 bool("false") == True）
    target.write_text(
        '{"auto_detect": false, "project_root": "%s", "allow_legacy_no_token": "false"}'
        % str(tmp_path).replace("\\", "/"),
        encoding="utf-8",
    )
    loaded_text = config_module.load_config(target, auto_detect=False, verbose=False)
    assert loaded_text.allow_legacy_no_token is False

    config_module.main([str(target)])
    out = capsys.readouterr().out
    assert "allow_legacy_no_token=False" in out, out


# ================================================================ 2) P1-7 浮层
def test_status_hint_toggle_does_not_change_page_stack_height(qapp):
    """P1-7：提示条显隐前后 ``page_stack.height()`` 不变，且不与免责声明矩形相交。

    页脚拆两行：第一行是提示条专用固定留白行，第二行是免责声明；浮层只盖第一行。
    弄红：把提示条加回 ``content_layout``（``content_layout.addWidget(self.status_hint)``）
    ⇒ 显示提示条时页面栈被压矮 ⇒ 本条必红。
    """
    window, service = make_main_window(qapp)
    try:
        assert window._shell_content.layout().indexOf(window.status_hint) == -1, \
            "提示条不得再参与布局（必须是浮层）"
        baseline = window.page_stack.height()
        assert baseline > 0
        window._show_status_message("覆盖式提示条：显示时页面高度不变", 8000)
        settle(qapp)
        assert window.status_hint.isVisible() is True
        assert "页面高度不变" in window.status_hint.text()
        assert window.page_stack.height() == baseline, (
            "提示条显示后页面栈高度变了：%d → %d"
            % (baseline, window.page_stack.height()))
        hint_rect = rect_in_window(window.status_hint, window)
        disclaimer_rect = rect_in_window(window._disclaimer_label, window)
        assert hint_rect.top() >= window._footer.y() - 1, (
            "提示条应浮在页脚里（不盖页面内容）：hint=%r footer_y=%d"
            % (hint_rect, window._footer.y()))
        assert not hint_rect.intersects(disclaimer_rect), (
            "提示条与免责声明矩形相交（合规元素不可被遮）：hint=%r disclaimer=%r"
            % (hint_rect, disclaimer_rect))
        assert hint_rect.bottom() < disclaimer_rect.top(), (hint_rect, disclaimer_rect)
        assert window._footer_hint_slot.height() > 0
        assert window._disclaimer_label.text() == theme.DISCLAIMER_TEXT

        window.statusBar().showMessage("", 0)  # 空消息 = 超时清除
        settle(qapp)
        assert window.status_hint.isHidden() is True, "无消息时必须隐藏"
        assert window.page_stack.height() == baseline
    finally:
        window.shutdown()
        window.close()
        service.dispose()
        qapp.processEvents()


def test_status_hint_never_covers_disclaimer_for_long_messages(qapp):
    """P1-7 续（增量审计）：**15 秒长消息**（progress_controller / ``_show_error`` 的时长）
    也不得与免责声明矩形相交；页面栈高度仍恒定。

    修法：页脚改成两行 —— 第一行是提示条专用固定留白行、第二行才是免责声明；
    提示条浮层只盖第一行。弄红：把 ``_position_status_hint`` 改成贴到页脚底部
    （盖住免责声明）⇒ ``intersects`` 变 True ⇒ 本条必红。
    """
    window, service = make_main_window(qapp)
    try:
        baseline = window.page_stack.height()
        # 模拟「更新名单完成 / 更新失败」这类 15000 ms 的长消息
        window._show_status_message(
            "更新名单失败：接口超时（15 秒长消息，也不许盖住免责声明）", 15000)
        settle(qapp)
        assert window.status_hint.isVisible() is True
        assert "15 秒长消息" in window.status_hint.text()
        hint_rect = rect_in_window(window.status_hint, window)
        disclaimer_rect = rect_in_window(window._disclaimer_label, window)
        assert not hint_rect.intersects(disclaimer_rect), (
            "长消息提示条盖住了免责声明：hint=%r disclaimer=%r"
            % (hint_rect, disclaimer_rect))
        assert window._disclaimer_label.isVisible() is True
        assert window._disclaimer_label.text() == theme.DISCLAIMER_TEXT
        assert window.page_stack.height() == baseline, (
            "长消息显示后页面栈高度变了：%d → %d"
            % (baseline, window.page_stack.height()))

        window.statusBar().showMessage("", 0)
        settle(qapp)
        assert window.status_hint.isHidden() is True
        assert window.page_stack.height() == baseline
    finally:
        window.shutdown()
        window.close()
        service.dispose()
        qapp.processEvents()


def test_shutdown_flushes_pending_column_layouts(qapp):
    """P1-5 尾巴（增量审计）：拖完列宽 450 ms 内关窗，不得丢最后一次列宽。

    列布局有两级去抖（150 ms 列宽 + 300 ms 保存）；``shutdown()`` 原先没 flush，
    直接关窗时定时器未到点 ⇒ 刚拖的宽度不落盘。修法：``shutdown()`` 第一件事对
    录像结果表 / 实时双队表的 ``ColumnLayoutBinder`` 调 ``flush()``。
    弄红：删掉 ``self._flush_pending_column_layouts()`` 调用 ⇒ 配置里没有新宽度 ⇒ 本条必红。
    """
    from src.ui import live_teams as live_teams_module
    from src.ui import table_model as table_model_module

    window, service = make_main_window(qapp)
    try:
        replay_binder = window.table_panel._layout
        replay_header = window.table_panel.table.horizontalHeader()
        replay_index = table_model_module.COLUMN_INDEX["nickname"]
        replay_target = 180
        replay_header.resizeSection(replay_index, replay_target)
        assert replay_binder._pending_resize.get("nickname") == replay_target, \
            replay_binder._pending_resize

        live_panel = window.live_battle_page.teams_panel
        live_binder = live_panel._layout
        live_header = live_panel.own_block.table.horizontalHeader()
        live_index = live_teams_module.COLUMN_INDEX["nickname"]
        live_target = 190
        live_header.resizeSection(live_index, live_target)
        assert live_binder._pending_resize.get("nickname") == live_target, \
            live_binder._pending_resize

        # 模拟「resize 后立刻关窗」：中间不跑事件循环、不等 450 ms 去抖
        window.shutdown()

        layouts = service.cfg.column_layouts
        assert layouts.get("replay_result", {}).get("widths", {}).get("nickname") \
            == replay_target, layouts
        assert layouts.get("live_teams", {}).get("widths", {}).get("nickname") \
            == live_target, layouts
        assert replay_binder._pending_resize == {}
        assert live_binder._pending_resize == {}
    finally:
        window.close()
        service.dispose()
        qapp.processEvents()


# ================================================================ 3) P2 小项
def test_set_token_note_does_not_self_nest():
    """P2-1：降级后本机 token 就绪，说明文案每次从原始字段重生，不自我嵌套。

    弄红：把 ``_set_token`` 的降级分支改回
    ``% (count, self._auth_note)``（旧实现）⇒ 第二次调用把上一次整段说明再包一层，
    ``first != second`` 且「本机 token 已就绪」出现两次 ⇒ 本条必红。
    """
    server = LiveBattleServer(port=free_port(), token="")
    verdict = protocol.AuthVerdict(
        ok=True, mode=protocol.AUTH_MODE_NO_AUTH,
        reason=protocol.AUTH_OK_LEGACY,
        detail="旧版插件（协议 v1）未携带 token，已按无鉴权模式接收",
        source=protocol.AUTH_SOURCE_LEGACY_V1,
    )
    server._mark_no_auth(verdict)
    server._set_token(TOKEN, "第一次新连接")
    first = server.auth_note()
    server._set_token(TOKEN, "第二次新连接")
    second = server.auth_note()
    assert first == second, "说明文案每个新连接都在变长：%r → %r" % (first, second)
    assert first.count("本机 token 已就绪") == 1, first
    assert "旧版插件" in first and "1 条未鉴权消息" in first, first


class _BeginLockedConn:
    """假连接：PRAGMA 正常返回，``BEGIN IMMEDIATE`` 抛「database is locked」。"""

    in_transaction = False

    def __init__(self):
        self.rolled_back = 0

    def execute(self, sql, params=()):
        text = str(sql)
        if "BEGIN IMMEDIATE" in text:
            raise sqlite3.OperationalError("database is locked")
        if text.strip().upper().startswith("PRAGMA"):
            return [(-1, "nickname", "TEXT", 0, None, 0)]
        return None

    def commit(self):
        pass

    def rollback(self):
        self.rolled_back += 1


def test_leftover_sqlite_error_from_begin_immediate_becomes_service_error():
    """P2-4：``BEGIN IMMEDIATE`` 的裸 ``sqlite3`` 异常必须转成中文 ``ServiceError``。

    弄红：把 ``BEGIN IMMEDIATE`` 移出 ``try``（回到修复前）⇒ 裸
    ``sqlite3.OperationalError("database is locked")`` 穿出 ⇒ 本条必红。
    """
    from src.app.service import AppService, ServiceError

    service = AppService(cfg=config_module.load_config(), mock=True)
    conn = _BeginLockedConn()
    service._thread_conn = lambda: conn  # type: ignore[assignment]
    with pytest.raises(ServiceError) as excinfo:
        service._swap_bans_from_temp_db("unused-tmp.db", expect_rows=1)
    message = str(excinfo.value)
    assert "名单库忙或磁盘不可写" in message, message
    assert "database is locked" in message, message
    assert "主库保持原样" in message, message
