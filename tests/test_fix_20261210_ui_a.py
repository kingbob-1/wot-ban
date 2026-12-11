# -*- coding: utf-8 -*-
"""2026-12-10 修复轮判据（切片 ui-a：主窗口 / 实时对局 / 玩家面板 / 主题组件）。

背景
----
审计报告 ``temp/audit-20261210/ui-a.md`` 的 P1（7 条）+ 用户可见文案（5 组，2026-12-10
主人定稿，以视频稿为准）。本文件只做**新增判据**，不改 ``tests/`` 既有文件；既有用例里
检查旧文案的断言（``不承诺零风险`` 等）按报告「文案连带断言清单」交给文档成员统一改。

覆盖
----
| 编号 | 判据 | 弄红法（改坏哪一处 ⇒ 必红） |
|---|---|---|
| P1-1 | ``auto_start`` 的环境探测不在主线程跑，且真的起了后台 worker | 改回 ``service.detect_environment(apply=True)`` 同步调用 ⇒ ``detect_environment`` 出现在主线程、``_env_worker`` 为 None |
| P1-1b | 后台探测晚到时不得覆盖首启流程写的「首次使用：…」提示 | 去掉 ``_startup_hint_shown`` 判断 ⇒ 提示被改成「录像目录：…」 |
| P1-2 | 启动路径只同步读一次 ``get_data_status``（构造 1 次、``auto_start`` 0 次） | ``auto_start`` 里改回 ``_refresh_data_status()`` ⇒ 计数 2 |
| P1-3 | 勾一次筛选 = 每侧只重建 1 次（共 2 次 ``modelReset``） | 页面槽里加回 ``apply_filters()`` ⇒ 4 次 |
| P1-4 | 几何没变的重复重排整轮跳过；只改高度时不动字号 / 列宽 | 去掉 ``_density_signature`` 闸 / ``apply_density`` 幂等 ⇒ 重复调用仍跑 8 次、整表 ``dataChanged`` |
| P1-5 | 匹配 worker 结束后被 ``deleteLater``（页面下不再残留 QThread） | 去掉 ``_release_worker(worker)`` ⇒ ``findChildren(ServiceWorker)`` 仍为 1 |
| P1-6 | ``shutdown()`` 对慢 worker 等待到结束（原 1.5s 上限会放弃 2s 的活） | 把等待改回 1500ms ⇒ worker 仍在跑 |
| P1-7 | 全局提示条显隐（高度变化）不再触发双队表整表刷新 | 去掉幂等 / 几何闸 ⇒ 显隐一次就有 ``dataChanged`` |
| P2-1 | 点表头排序后右侧明细的选中玩家不丢，汇总口径跟着排序变 | 去掉 ``modelAboutToBeReset``/``modelReset`` 选中恢复 + ``sort_hint`` ⇒ 选中为 None、汇总仍写「默认按封禁次数降序」 |
| P2-2 | 主窗口构造后提示条就是隐藏的（空文本不占位） | ``StatusHintLabel`` 去掉构造期 ``setVisible`` ⇒ ``isHidden()`` 为 False |
| 文案 1-5 | 插件同意弹窗 / 首启弹窗②/ 页脚免责声明 / 无旧口径残留 | 把任一段旧文案改回来 ⇒ 对应字面量断言红 |

运行：``$env:QT_QPA_PLATFORM='offscreen'; python -m pytest tests/test_fix_20261210_ui_a.py -q``
（不写真实 ``data\\wotban.db``、不触网：配置 / 库路径由 ``tests/conftest.py`` 隔离到 tmp。）
"""
import os
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEvent, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from src import models  # noqa: E402
from src.app.workers import ServiceWorker  # noqa: E402
from src.ui import live_battle as live_battle_module  # noqa: E402
from src.ui import theme  # noqa: E402
from src.ui.live_teams import COLUMN_INDEX, LiveTeamsPanel, SelfIdentity  # noqa: E402

# 审计报告 + 主人定稿文案里出现过的旧口径：任何一条都不许再回到用户可见文案里。
LEGACY_PHRASES = (
    "未明文表态",
    "检测标准不透明",
    "不承诺零风险",
    "训练局使用",
    "只在训练局",
    "下载官方封禁名单",
    "约 5–6 分钟",
    "约 5-6 分钟",
    "不能承诺的部分",
)

# 本切片写作用域内的 8 个界面文件（旧口径扫描范围；别的文件由各自成员负责）。
UI_A_SCOPE_FILES = (
    "src/ui/main_window.py",
    "src/ui/live_battle.py",
    "src/ui/live_teams.py",
    "src/ui/player_panels.py",
    "src/ui/sidebar.py",
    "src/ui/notice_bar.py",
    "src/ui/theme.py",
    "src/ui/widgets.py",
)


# ---------------------------------------------------------------- 通用辅助
def wait_until(app, predicate, timeout_s: float = 10.0) -> bool:
    """驱动 Qt 事件循环（含 DeferredDelete）直到条件成立或超时。"""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        _process_events(app)
        if predicate():
            return True
        time.sleep(0.01)
    _process_events(app)
    return bool(predicate())


def _process_events(app) -> None:
    """processEvents + 立即处理 DeferredDelete（让 deleteLater 真的落地）。"""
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


def make_mock_service():
    """mock 模式业务门面（配置 / 库被 conftest 隔离到 tmp，不碰真实数据）。"""
    from src.app.service import AppService
    from src.config import load_config

    return AppService(cfg=load_config(), mock=True)


def make_window(app, monkeypatch=None):
    """构造并显示主窗口（停掉 6h 更新定时器；扫描 / 名单检查默认拦截）。"""
    from src.ui.main_window import MainWindow

    service = make_mock_service()
    window = MainWindow(service)
    window.resize(1920, 1080)
    window.show()
    app.processEvents()
    if window._update_timer is not None:
        window._update_timer.stop()
    return window, service


def make_live_page(app, monkeypatch):
    """构造实时对局页（插件安装模块打桩为「不可用」，避免读本机游戏目录）。"""
    monkeypatch.setattr(live_battle_module, "_plugin_install_module", lambda: None)
    service = make_mock_service()
    page = live_battle_module.LiveBattlePage(service)
    page.resize(1200, 700)
    page.show()
    app.processEvents()
    return page, service


def make_rows(count: int, team: int = 1, hit: bool = False) -> list:
    """构造 ``MatchedPlayer`` 行（命中行带封禁记录 / 标色）。"""
    rows = []
    for index in range(count):
        level = models.LEVEL_RED if hit and index % 2 == 0 else (
            models.LEVEL_YELLOW if hit else models.LEVEL_NONE)
        records = []
        if hit:
            records = [models.BanRecord(batch_day="2026-11-06", nickname="玩家%d" % index,
                                        reason="使用违规插件", duration="永久")]
        rows.append(models.MatchedPlayer(
            nickname="玩家%d" % index,
            dbid=1000 + index if team == 1 else 2000 + index,
            clan_abbrev="CLAN%d" % (index % 3),
            team=team,
            tank="ussr:R90_IS_4M",
            match_type=models.MATCH_TYPE_ID if hit else models.MATCH_TYPE_NONE,
            ban_count=1 if hit else 0,
            latest_ban_day="2026-11-06" if hit else None,
            level=level,
            records=records,
        ))
    return rows


def instrument(block, name: str, calls: list) -> None:
    """包一层 ``TeamBlock`` / 模型方法，记录 (方法名, 返回值)。"""
    original = getattr(block, name)

    def wrapper(*args, **kwargs):
        result = original(*args, **kwargs)
        calls.append((name, result))
        return result

    setattr(block, name, wrapper)


# ---------------------------------------------------------------- P1-1 环境探测转后台
def test_p1_1_auto_start_detects_environment_in_worker_thread(qapp, monkeypatch):
    """判据：``auto_start`` 起的是**后台**环境探测 worker，主线程不再同步探测。

    弄红法：把 ``auto_start`` 里那句 ``self.start_environment_detect(...)`` 换回
    ``env = self.service.detect_environment(apply=True); self._apply_environment(env)``
    ⇒ ① ``detect_environment`` 出现在主线程 ② ``_env_worker`` 为 None ⇒ 两条断言都红。
    """
    window, service = make_window(qapp, monkeypatch)
    threads = []

    def fake_detect(*args, **kwargs):
        threads.append(threading.current_thread())
        return SimpleNamespace(
            game_dir="X:/FakeGame", replay_dir="X:/FakeGame/replays",
            account_id=1000000004, account_name="测试玩家",
            game_dir_source="registry", account_source="replay_meta",
            game_dir_text="X:/FakeGame", account_text="测试玩家",
            source_text="", message="测试：假环境", detected=True)

    monkeypatch.setattr(service, "detect_environment", fake_detect)
    monkeypatch.setattr(window, "start_scan", lambda mode="latest": None)
    monkeypatch.setattr(window, "_start_update_check", lambda *a, **k: None)
    monkeypatch.setattr(window, "_first_run_flow_state", lambda: {"active": False})
    try:
        window.auto_start()
        worker = window._env_worker
        assert worker is not None, "auto_start 必须起后台环境探测 worker（P1-1）"
        # 探测只能发生在后台线程：主线程一次都不许出现。
        assert all(thread is not threading.main_thread() for thread in threads), \
            "环境探测仍在主线程执行：%r" % (threads,)
        assert wait_until(qapp, lambda: not worker.isRunning(), 10), "环境探测 worker 未结束"
        # 结果仍然要落到界面（按钮 tooltip 带上探测出的目录 / 账号）。
        assert wait_until(
            qapp, lambda: "FakeGame" in window.manual_game_button.toolTip(), 10), \
            window.manual_game_button.toolTip()
    finally:
        window.close()
        service.dispose()


def test_p1_1b_late_environment_detect_keeps_first_run_hint(qapp, monkeypatch):
    """判据：后台探测晚到时，不得覆盖首启流程刚写下的「首次使用：…」提示。

    弄红法：去掉 ``_apply_replay_dir_state`` 里的 ``_startup_hint_shown()`` 判断 ⇒ 提示被
    改成「录像目录：…」⇒ 断言红。
    """
    window, service = make_window(qapp, monkeypatch)

    def fake_detect(*args, **kwargs):
        time.sleep(0.15)  # 保证「首启提示先写、探测后到」
        return SimpleNamespace(
            game_dir="X:/FakeGame", replay_dir="X:/FakeGame/replays",
            game_dir_text="X:/FakeGame", account_text="测试玩家",
            source_text="", message="测试：假环境", detected=True)

    monkeypatch.setattr(service, "detect_environment", fake_detect)
    monkeypatch.setattr(window, "start_scan", lambda mode="latest": None)
    monkeypatch.setattr(window, "_start_update_check", lambda *a, **k: None)

    def fake_first_run_flow(flow=None):
        window.progress_label.setText("首次使用：已跳过扫描（下次启动会再次提示）")
        return {"active": True, "need_scan": True, "need_update": False}

    monkeypatch.setattr(window, "_first_run_flow_state", fake_first_run_flow)
    monkeypatch.setattr(window, "_start_first_run_flow", lambda flow: None)
    try:
        window.auto_start()
        assert "首次使用：" in window.progress_label.text()
        assert wait_until(qapp, lambda: "FakeGame" in window.manual_game_button.toolTip(), 10)
        settle(qapp)
        assert window.progress_label.text().startswith("首次使用："), \
            "后台环境探测覆盖了首启提示：%r" % window.progress_label.text()
    finally:
        window.close()
        service.dispose()


# ---------------------------------------------------------------- P1-2 名单库状态只读一次
def test_p1_2_startup_reads_data_status_once(qapp, monkeypatch):
    """判据：构造期读 1 次，``auto_start`` 复用缓存（不再对 bans 表重复聚合）。

    弄红法：``auto_start`` 的 ``self._ensure_data_status()`` 改回 ``self._refresh_data_status()``
    ⇒ 计数变 2 ⇒ 断言红。（第 3 次读取在 ``library_ops._safe_data_status``，不属本片写作用域。）
    """
    window, service = make_window(qapp, monkeypatch)
    calls = {"n": 0}
    real = service.get_data_status

    def counted(*args, **kwargs):
        calls["n"] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(service, "get_data_status", counted)
    monkeypatch.setattr(window, "start_scan", lambda mode="latest": None)
    monkeypatch.setattr(window, "_start_update_check", lambda *a, **k: None)
    monkeypatch.setattr(window, "_first_run_flow_state", lambda: {"active": False})
    try:
        window._refresh_data_status()
        assert calls["n"] == 1
        window.auto_start()
        settle(qapp)
        assert calls["n"] == 1, "启动流程重复读取了名单库状态：%d 次" % calls["n"]
    finally:
        window.close()
        service.dispose()


# ---------------------------------------------------------------- P1-3 一次交互只重建一遍
def test_p1_3_filter_toggle_rebuilds_each_block_once(qapp, monkeypatch):
    """判据：勾一次「只看命中」= 左右各 1 次 ``modelReset``（共 2 次，不是 4 次）。

    弄红法：在 ``LiveBattlePage._on_filters_changed`` 里加回
    ``self.teams_panel.apply_filters()`` ⇒ 变成 4 次 ⇒ 断言红。
    """
    page, service = make_live_page(qapp, monkeypatch)
    try:
        panel = page.teams_panel
        panel.set_matches(make_rows(6), make_rows(6, team=2), SelfIdentity(), 1,
                          nickname_overrides={})
        settle(qapp)
        resets = []
        for block in (panel.own_block, panel.enemy_block):
            block.model.modelAboutToBeReset.connect(
                lambda b=block: resets.append(b.side))
        panel.hits_only_check.setChecked(True)
        settle(qapp)
        assert resets == ["own", "enemy"], "一次筛选重建了 %d 次：%r" % (len(resets), resets)
        resets.clear()
        panel.level_combo.setCurrentIndex(1)  # 红标筛选
        settle(qapp)
        assert resets == ["own", "enemy"], "第二次筛选重建了 %d 次：%r" % (len(resets), resets)
    finally:
        page.shutdown()
        page.deleteLater()
        service.dispose()


# ---------------------------------------------------------------- P1-4 重排幂等
def test_p1_4_repeated_layout_apply_is_noop(qapp, monkeypatch):
    """判据：① 几何没变的重复重排整轮跳过；② 只改高度时不动字号 / 列宽。

    弄红法：删掉 ``LiveTeamsPanel._density_signature`` 闸 ⇒ ① 仍会跑 8 次 ``apply_density``；
    删掉 ``TeamBlock.apply_density`` / ``apply_column_widths`` 的幂等比较 + ``set_base_font``
    「字号没变就跳过」⇒ ② 出现整表 ``dataChanged``。
    """
    panel = LiveTeamsPanel()
    try:
        # 15v15 = 真实对局行数：行高不会被 clamp 到 26/84 边界，高度变化才真的会让行高变
        # （8 行时 900+ 像素视口会把行高顶到上限 84，行高不再随高度变 ⇒ 判据会变成假阴性）。
        panel.set_matches(make_rows(15), make_rows(15, team=2), SelfIdentity(), 1)
        panel.resize(1400, 800)
        panel.show()
        settle(qapp)

        calls = []
        for block in (panel.own_block, panel.enemy_block):
            instrument(block, "apply_density", calls)
            instrument(block, "apply_column_widths", calls)
        # 表头高度会在「落密度」之后才稳定：允许 1 次收尾重排，之后必须整轮跳过。
        settled = False
        for _attempt in range(3):
            if panel._apply_density_and_widths() is False:
                settled = True
                break
            settle(qapp, 2)
        assert settled, "几何稳定后仍每轮都重排（幂等闸失效）"
        calls.clear()
        assert panel._apply_density_and_widths() is False
        assert calls == [], "几何没变仍调用了 %r" % (calls,)

        # ② 高度变化（全局提示条显隐的实际效果）：允许重算行高，但不许动字号 / 列宽
        changed = {"n": 0}
        for block in (panel.own_block, panel.enemy_block):
            block.model.dataChanged.connect(
                lambda *args, c=changed: c.__setitem__("n", c["n"] + 1))
        calls.clear()
        panel.resize(1400, 760)
        settle(qapp)
        assert all(result is False for name, result in calls if name == "apply_column_widths"), \
            "只改高度却重铺了列宽：%r" % (calls,)
        assert changed["n"] == 0, "只改高度却让模型整表刷新 %d 次（字号被重设）" % changed["n"]
    finally:
        panel.close()
        panel.deleteLater()


# ---------------------------------------------------------------- P1-5 worker 结束即回收
def test_p1_5_match_worker_is_deleted_after_finish(qapp, monkeypatch):
    """判据：一次匹配结束并处理 DeferredDelete 后，页面下不再残留该 QThread。

    弄红法：``_on_match_worker_finished`` 去掉 ``self._release_worker(worker)`` ⇒
    ``page.findChildren(ServiceWorker)`` 仍为 1 ⇒ 断言红。
    """
    page, service = make_live_page(qapp, monkeypatch)
    monkeypatch.setattr(
        service, "match_live_roster",
        lambda players: [live_battle_module.unmatched_player(item) for item in players])
    try:
        players = [{"name": "玩家%d" % i, "dbid": 100 + i, "team": 1} for i in range(3)]
        page._schedule_match(players, page._battle_seq)
        assert wait_until(qapp, lambda: page._match_worker is None, 10), "匹配 worker 未结束"
        assert wait_until(qapp, lambda: len(page.findChildren(ServiceWorker)) == 0, 10), \
            "匹配结束后仍有 %d 个 QThread 挂在页面上" % len(page.findChildren(ServiceWorker))
    finally:
        page.shutdown()
        page.deleteLater()
        service.dispose()


# ---------------------------------------------------------------- P1-6 关窗等待慢 worker
def test_p1_6_shutdown_waits_for_slow_worker(qapp, monkeypatch):
    """判据：2 秒的 worker 在 ``shutdown()`` 返回时已结束（原实现只等 1.5s 就丢引用）。

    弄红法：把 ``MainWindow.shutdown`` 的等待改回 ``worker.wait(1500)`` ⇒ worker 仍在跑 ⇒ 红。
    """
    window, service = make_window(qapp, monkeypatch)
    started = {"ok": False}

    def slow(progress, should_cancel):
        started["ok"] = True
        time.sleep(2.0)
        return "done"

    try:
        worker = window._start_worker("慢任务", slow, on_success=lambda result: None)
        assert wait_until(qapp, lambda: started["ok"], 5), "慢 worker 未启动"
        begin = time.monotonic()
        window.shutdown()
        elapsed = time.monotonic() - begin
        try:
            running = bool(worker.isRunning())
        except RuntimeError:  # 已被 deleteLater 销毁 = 已结束
            running = False
        assert running is False, "shutdown() 返回时慢 worker 仍在运行（只等了 %.2fs）" % elapsed
        assert elapsed >= 1.5, "shutdown 没有等待慢 worker：只用了 %.2fs" % elapsed
    finally:
        window.close()
        service.dispose()


# ---------------------------------------------------------------- P1-7 提示条显隐不再整表刷新
def test_p1_7_notice_hint_toggle_does_not_refresh_tables(qapp, monkeypatch):
    """判据：全局提示条显示 / 隐藏（页面高度变化）不再触发双队表整表刷新。

    弄红法：去掉 ``_apply_density_and_widths`` 的几何闸与 ``apply_density`` / ``set_base_font``
    的幂等 ⇒ 每次显隐都会 ``set_base_font``（整表 ``dataChanged``）⇒ 断言红。
    """
    from src.ui.sidebar import PAGE_LIVE

    window, service = make_window(qapp, monkeypatch)
    try:
        window.show_page(PAGE_LIVE)
        settle(qapp)
        page = window.live_battle_page
        panel = page.teams_panel
        # 15v15：行高不贴上下限，提示条那 16–20px 的高度变化才真的会改行高（否则判据假阴性）。
        panel.set_matches(make_rows(15), make_rows(15, team=2), SelfIdentity(), 1)
        settle(qapp)
        changed = {"n": 0}
        for block in (panel.own_block, panel.enemy_block):
            block.model.dataChanged.connect(
                lambda *args, c=changed: c.__setitem__("n", c["n"] + 1))
        # 提示条出现（页面变矮）→ 再隐藏（页面变高）
        window._show_status_message("提示条显隐判据：这是一条临时消息", 8000)
        settle(qapp)
        assert window.status_hint.isVisible() is True, "提示条应可见（判据前置）"
        window.statusBar().clearMessage()
        settle(qapp)
        assert window.status_hint.isHidden() is True, "提示条应隐藏（判据前置）"
        assert changed["n"] == 0, "提示条显隐让双队表整表刷新了 %d 次" % changed["n"]
    finally:
        window.close()
        service.dispose()


# ---------------------------------------------------------------- P2-1 排序不丢明细 / 汇总口径
def test_p2_1_sort_keeps_selection_and_updates_summary(qapp, monkeypatch):
    """判据：点表头排序后 ① 右侧明细的选中玩家还在 ② 汇总里的排序口径跟着变。

    弄红法：去掉 ``TeamBlock._on_model_about_to_be_reset`` / ``_on_model_reset`` 的选中恢复
    ⇒ 选中变 None；去掉 ``sort_hint`` ⇒ 汇总仍写「默认按封禁次数降序」。
    """
    page, service = make_live_page(qapp, monkeypatch)
    try:
        panel = page.teams_panel
        panel.set_matches(make_rows(6), make_rows(6, team=2), SelfIdentity(), 1)
        settle(qapp)
        block = panel.own_block
        target = block.model.player_at(1)
        block.select_player(target)
        settle(qapp)
        assert panel.selected_player() is target, "判据前置：选中未生效"
        emitted = []
        panel.player_selected.connect(lambda player: emitted.append(player))
        # 用户点表头「车型」排序（排序指示器变化 + 视图重建模型）
        block.table.sortByColumn(COLUMN_INDEX["vehicle"], Qt.SortOrder.AscendingOrder)
        settle(qapp)
        assert None not in emitted, "排序把「清空选中」当成用户操作发了出去：%r" % (emitted,)
        assert panel.selected_player() is target, "排序后右侧明细的选中玩家丢了"
        assert "按 车型 ↑" in panel.summary_label.text(), panel.summary_label.text()
        assert "默认按封禁次数降序" not in panel.summary_label.text(), panel.summary_label.text()
    finally:
        page.shutdown()
        page.deleteLater()
        service.dispose()


# ---------------------------------------------------------------- P2-2 提示条构造即隐藏
def test_p2_2_status_hint_hidden_until_first_message(qapp, monkeypatch):
    """判据：主窗口构造后提示条处于隐藏态（空文本不占位），第一条消息才显示。

    弄红法：删掉 ``StatusHintLabel.__init__`` 里的 ``setVisible(bool(text.strip()))`` ⇒
    ``QLabel("")`` 默认不隐藏 ⇒ ``isHidden()`` 为 False ⇒ 断言红。
    """
    window, service = make_window(qapp, monkeypatch)
    try:
        assert window.status_hint.text() == ""
        assert window.status_hint.isHidden() is True, "空文本的提示条不应占位（P2-2）"
        window._show_status_message("第一条消息", 8000)
        settle(qapp, 2)
        assert window.status_hint.isVisible() is True
        assert window.status_hint.text() == "第一条消息"
    finally:
        window.close()
        service.dispose()


def test_p2_2b_status_hint_clears_to_hidden_while_parent_hidden(qapp):
    """判据：父窗口还没显示时清空消息，也要落到「显式隐藏」态（否则窗口一显示就留一条空白）。

    弄红法：``setText`` 里的可见性判断改回 ``isVisible()`` 比较 ⇒ 父窗口未显示时
    ``isVisible()`` 恒 False，空文本不会 ``setVisible(False)`` ⇒ ``isHidden()`` 为 False ⇒ 红。
    """
    from src.ui.notice_bar import StatusHintLabel

    label = StatusHintLabel("有消息")
    try:
        assert label.isHidden() is False
        label.setText("")
        assert label.isHidden() is True, "空文本必须变成显式隐藏态"
        label.setText("又来一条")
        assert label.isHidden() is False
    finally:
        label.deleteLater()


# ---------------------------------------------------------------- 文案 1/2：插件同意弹窗
def test_wording_plugin_consent_compliance_block():
    """判据（主人定稿，2026-12-10）：第三块换成「合规边界（如实说明）」，旧口径一个字不留。

    弄红法：把 ``PLUGIN_CONSENT_SECTIONS`` 第三块改回「风险如实说明 / 未明文表态 /
    不承诺零风险 / 训练局」⇒ 下面的标题 / 字面量 / 旧口径断言全红。
    """
    dialog = live_battle_module.PluginConsentDialog()
    try:
        sections = dialog.consent_sections()
        assert len(sections) == 4, sections
        assert sections[2][0] == "合规边界（如实说明）", sections[2][0]
        body = sections[2][1]
        for claim in ("信息展示类", "只读", "本机回环", "不修改游戏数据",
                      "不提供任何战斗优势", "不违反官方准则", "标准对局中使用",
                      "去草 / 压树 / 激光炮线", "自瞄、透视", "可以不装插件"):
            assert claim in body, (claim, body)
        assert "功能不受影响" in body, body
        # ② 简介：旧「不能承诺的部分」→「合规边界」，第二句（确认后才复制）保留
        intro = live_battle_module.PLUGIN_CONSENT_INTRO
        assert "以及合规边界。" in intro, intro
        assert "确认后才会把插件文件复制到游戏目录。" in intro, intro
        # 整份弹窗正文里不许再有旧口径
        text = dialog.body_text()
        for phrase in LEGACY_PHRASES:
            assert phrase not in text, "旧口径又回来了：%r" % phrase
        assert "风险如实说明" not in text, "旧标题「风险如实说明」应已换成「合规边界」"
        # 安全默认不变
        assert dialog.default_button() is dialog.cancel_button
    finally:
        dialog.deleteLater()


# ---------------------------------------------------------------- 文案 3：首启弹窗②
def test_wording_first_run_update_dialog_imports_archive():
    """判据（主人定稿，2026-12-10）：弹窗② 改成「导入官方封禁名单（包内归档本地导入）」。

    弄红法：把 title / heading / body / consent_text 任一项改回「下载官方封禁名单 / 约 5–6
    分钟」⇒ 对应字面量断言红。
    """
    from src.ui.widgets import FirstRunUpdateDialog

    dialog = FirstRunUpdateDialog()
    try:
        assert dialog.windowTitle() == "首次使用 · 导入官方封禁名单", dialog.windowTitle()
        assert dialog.heading_label.text() == "名单库为空：需要导入 360 官方公开封禁名单", \
            dialog.heading_label.text()
        body = dialog.body_label.text()
        for claim in ("data\\archive\\", "官方名单归档本地导入全部期次", "约 16 MB", "不用联网",
                      "几秒到十几秒", "导入完成后才去官方接口做增量检查",
                      "403/412/429/503", "不绕过风控",
                      "名单数据只保存在本机，不上传、不导出",
                      "历史记录不代表当前违规，非官方处罚依据"):
            assert claim in body, (claim, body)
        assert dialog.consent_label.text() == "导入期间可点「取消」中止；之后的增量检查需要网络。", \
            dialog.consent_label.text()
        for phrase in ("下载官方封禁名单", "约 5–6 分钟", "约 5-6 分钟"):
            assert phrase not in body, "旧说法又回来了：%r" % phrase
    finally:
        dialog.deleteLater()


# ---------------------------------------------------------------- 文案 4：页脚免责声明
def test_wording_disclaimer_history_not_current_cheating():
    """判据（主人定稿，2026-12-10）：「历史封禁 ≠ 当前开挂」放在最前面，承诺一条不少。

    弄红法：把 ``theme.DISCLAIMER_TEXT`` 改回旧句（历史封禁不代表当前违规…）⇒ 逐字断言红。
    """
    expected = (
        "免责声明：历史封禁 ≠ 当前开挂——本工具仅呈现官方公开的历史封禁记录，"
        "不代表该玩家当前仍在违规；数据为非官方整理、仅供参考，"
        "不得用于挂人、骚扰或任何处罚依据。"
        "partial 录像只能按昵称匹配，可能存在同名不同人；完整录像才能核对全部账号 ID。"
    )
    assert theme.DISCLAIMER_TEXT == expected, theme.DISCLAIMER_TEXT


# ---------------------------------------------------------------- 文案 5：全文件旧口径扫描
def test_wording_no_legacy_phrases_left_in_ui_a_files():
    """判据：本切片 8 个界面文件里不再出现旧口径 / 旧说法（注释与文案一起扫）。

    弄红法：把任意一条旧口径写回任一文件 ⇒ 该条断言红。
    """
    offenders = []
    for relative in UI_A_SCOPE_FILES:
        path = PROJECT_ROOT / relative
        text = path.read_text(encoding="utf-8")
        for phrase in LEGACY_PHRASES:
            if phrase in text:
                offenders.append((relative, phrase))
    assert offenders == [], "仍残留旧口径：%r" % (offenders,)
