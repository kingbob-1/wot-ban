# -*- coding: utf-8 -*-
"""拆分后的**结构契约**测试（2026-12-01「主窗口按功能拆分」批次）。

为什么单独一个文件
------------------
``main_window.py`` 从 2158 行拆成「外壳 + 6 个混入类」后，行为由既有 91 个 GUI 用例
（``test_gui.py`` 59 + ``test_theme.py`` 18 + ``test_gui_clan.py`` 14）继续守护；
本文件只锁**这次拆分本身**的结构约定，防止后人把方法搬回去而不自知：

1. 每个模块只负责一件职责 —— 方法定义在对应混入类里，**不再重复定义在 ``MainWindow``**；
2. 混入类**不反向 import** ``main_window``（否则就是循环 import）；
3. 每个模块 docstring 必须写清「职责边界 / 搬移来源」（可追溯性）；
4. 混入类自管状态（``_init_*_state``），宿主 ``__init__`` 负责调用；
5. 拆分不改对外可 import 的名字（``StatusHintLabel`` / ``ResultRowDelegate`` /
   ``SCAN_MODE_LABELS`` / ``MainWindow._localized_map_name`` 等）；
6. 提示条语义与失败保留窗口语义保持原样（notice_bar 的两条硬契约）。

运行：``pytest tests/test_main_split.py -q``（offscreen，不弹窗口）。
"""
import ast
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

UI_DIR = PROJECT_ROOT / "src" / "ui"

# 拆分后每个模块 = (混入类名, 必须定义在该混入类里的方法, 状态初始化方法)
SPLIT_CONTRACT = {
    "notice_bar": (
        "NoticeMixin",
        (
            "_show_status_message",
            "_on_status_message_changed",
            "_mark_update_failure",
            "_clear_update_failure",
            "_update_failure_visible",
            "_show_error",
        ),
        "_init_notice_state",
    ),
    "progress_controller": (
        "ProgressControllerMixin",
        (
            "_setup_update_timer",
            "_on_scheduled_update",
            "_start_update_check",
            "_on_update_finished",
            "_on_update_failed",
            "_sync_action_buttons",
            "start_scan",
            "_on_scan_finished",
            "_on_scan_failed",
            "_on_cancel_clicked",
            "open_replay_path",
            "_on_manual_finished",
        ),
        "_init_progress_state",
    ),
    "replay_flow": (
        "ReplayFlowMixin",
        (
            "_on_replay_index_changed",
            "_start_query",
            "_on_query_finished",
            "_on_query_failed",
            "_request_battle_stats",
            "_on_battle_finished",
            "_set_battle_unavailable",
            "_set_outcome_title",
            "_apply_group_spans",
            "_apply_filters",
            "_on_filter_changed",
            "_refresh_summary",
            "_show_empty",
            "_select_first_player",
        ),
        "_init_replay_flow_state",
    ),
    "detail_link": (
        "DetailLinkMixin",
        (
            "_on_current_row_changed",
            "_show_player_detail",
            "_refresh_selected_detail",
            "_player_stats_key",
            "_peek_cached_player_stats",
            "_show_cached_player_stats",
            "_on_player_stats_requested",
            "_show_cached_clan_profile",
            "_on_clan_profile_requested",
            "_on_clan_profile_finished",
            "_clan_status_message",
        ),
        "_init_detail_state",
    ),
    "display_names": (
        "DisplayNamesMixin",
        (
            "_game_names_module",
            "_game_vehicle_name",
            "_localized_map_name",
            "_recorder_vehicle_name",
            "_vehicle_name_from_replay_path",
            "_localized_replay_label",
        ),
        None,
    ),
    "library_ops": (
        "LibraryOpsMixin",
        (
            "_refresh_data_status",
            "open_data_status",
            "_refresh_status_dialog",
            "_first_run_flow_state",
            "_start_first_run_flow",
            "_after_scan_completed",
            "_on_clear_library_requested",
        ),
        "_init_library_state",
    ),
}


@pytest.fixture(scope="module")
def qapp():
    """模块级 QApplication（offscreen，会话内复用）。"""
    app = QApplication.instance() or QApplication([])
    from src.ui import theme

    theme.configure_application(app)
    return app


@pytest.fixture
def window(qapp):
    """建立一次主窗口（mock 业务门面）供单条用例使用。

    必须是 function 作用域：``tests/conftest.py`` 的 autouse fixture 会在**每条用例
    收尾后**关闭并销毁所有残留顶层窗口（防 Qt 窗口泄漏），模块级窗口会被提前删掉
    C++ 对象，后续用例一碰就 ``RuntimeError: already deleted``。
    """
    from src.app.service import AppService
    from src.config import load_config
    from src.ui.main_window import MainWindow

    win = MainWindow(AppService(cfg=load_config(), mock=True))
    yield win
    try:
        win.shutdown()
        win.close()
    except RuntimeError:  # 已被 conftest 清理
        pass


def _mixin_class(module: str, name: str):
    module_object = __import__("src.ui.%s" % module, fromlist=[name])
    return getattr(module_object, name)


def _module_tree(module: str) -> ast.Module:
    path = UI_DIR / ("%s.py" % module)
    return ast.parse(path.read_text(encoding="utf-8"))


def test_mixins_are_bases_of_main_window():
    """6 个混入类都在 ``MainWindow`` 的继承链上（否则方法整体丢失）。

    判据 / 弄红：把任一类从 ``class MainWindow(...)`` 的基类列表里删掉 ⇒ 本用例红
    （同时 ``test_gui.py`` 里对应功能会大面积 NameError/AttributeError）。
    """
    from src.ui.main_window import MainWindow

    for module, (name, _methods, _init) in SPLIT_CONTRACT.items():
        mixin = _mixin_class(module, name)
        assert issubclass(MainWindow, mixin), "%s 未混入 MainWindow" % name


def test_methods_live_in_their_own_module_only():
    """方法定义在对应混入类里，且**没有**在 ``MainWindow`` 里重复定义。

    判据 / 弄红：把 ``_show_status_message`` 再复制一份进 ``MainWindow`` 类体
    ⇒ ``"_show_status_message" in MainWindow.__dict__`` 为真 ⇒ 本用例红（重复实现
    会出现「改一处不生效」）。反过来把方法从混入类里挪回 MainWindow 也红。
    """
    from src.ui.main_window import MainWindow

    for module, (name, methods, _init) in SPLIT_CONTRACT.items():
        mixin = _mixin_class(module, name)
        for method in methods:
            assert method in mixin.__dict__, "%s.%s 丢了" % (name, method)
            assert method not in MainWindow.__dict__, \
                "%s 仍重复定义在 MainWindow（拆分搬迁未删干净）" % method


def test_split_modules_do_not_import_main_window():
    """拆分出的模块**不得**反向 import ``main_window``（否则是循环 import）。

    判据 / 弄红：在 ``src/ui/replay_flow.py`` 顶部加 ``from .main_window import MainWindow``
    ⇒ 本用例红（真跑起来也会 ImportError/半初始化）。
    """
    for module in SPLIT_CONTRACT:
        tree = _module_tree(module)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                target = node.module or ""
                assert "main_window" not in target, \
                    "%s.py 反向 import 了 %s" % (module, target)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    assert "main_window" not in alias.name, \
                        "%s.py 反向 import 了 %s" % (module, alias.name)


def test_split_modules_document_boundary_and_source():
    """每个新模块的 docstring 必须写清「职责边界」与「搬移来源（原行号）」。

    判据 / 弄红：删掉 ``notice_bar.py`` docstring 里的「搬移来源」段 ⇒ 本用例红。
    """
    for module in SPLIT_CONTRACT:
        text = (UI_DIR / ("%s.py" % module)).read_text(encoding="utf-8")
        tree = ast.parse(text)
        doc = ast.get_docstring(tree) or ""
        assert "职责边界" in doc, "%s.py 缺少「职责边界」段" % module
        assert "搬移来源" in doc, "%s.py 缺少「搬移来源」段" % module


def test_state_initializers_called_by_host(window):
    """宿主 ``__init__`` 调用了每个 ``_init_*_state``，默认值与拆分前一致。

    判据 / 弄红：删掉 ``MainWindow.__init__`` 里的 ``self._init_detail_state()``
    ⇒ ``window._player_stats_cache`` 不存在 ⇒ 本用例红（同时选玩家明细会 AttributeError）。
    """
    assert window._summary_text == "—"
    assert window._query_seq == 0
    assert window._current_replays == []
    assert window._update_failure_message == ""
    assert window._update_failure_until == 0.0
    assert window._player_stats_cache == {}
    assert window._clan_profile_cache == {}
    assert window._data_status is not None or window._data_status is None  # 已初始化
    assert window._scan_mode == "latest"
    assert window._update_timer is not None


def test_status_hint_label_semantics(qapp):
    """提示条契约：文本非空才显示、清空即隐藏（notice_bar 的核心语义）。

    判据 / 弄红：把 ``StatusHintLabel.setText`` 改回普通 ``QLabel.setText``（不再
    按文本切换可见性）⇒ 空文本时仍可见 ⇒ 本用例红。
    """
    from src.ui.main_window import StatusHintLabel

    label = StatusHintLabel("")
    assert label.isVisible() is False
    label.setText("扫描完成：3 个录像")
    assert label.isVisible() is True
    assert "3 个录像" in label.text()
    label.clear_text()
    assert label.isVisible() is False
    label.setText(None)
    assert label.text() == ""
    assert label.isVisible() is False


def test_status_message_mirrors_to_hint_and_keeps_failure(window, qapp):
    """状态反馈链路：状态栏消息镜像到提示条；更新失败保留期内不被静默覆盖。

    判据 / 弄红：删掉 ``_build_ui`` 里 ``messageChanged`` 的连接 ⇒ 提示条拿不到文本 ⇒ 红；
    或把 ``_show_status_message`` 里的 ``_update_failure_visible()`` 判断删掉 ⇒
    失败保留期内「其它消息」覆盖掉失败文案 ⇒ 红。
    """
    window.statusBar().showMessage("扫描完成：示例", 5000)
    assert "扫描完成：示例" in window.status_hint.text()

    window._mark_update_failure("更新名单失败：接口超时")
    assert window._update_failure_visible() is True
    window._show_status_message("正在解析录像并匹配名单…", 0)
    assert "更新名单失败" in window.statusBar().currentMessage()
    # force=True 允许强制覆盖（首启成功等关键消息）
    window._show_status_message("更新名单：检查完成", 15000, force=True)
    assert "检查完成" in window.statusBar().currentMessage()
    window._clear_update_failure()
    assert window._update_failure_visible() is False


def test_public_reimports_survive_split():
    """对外可 import 的名字保持可用（既有脚本 / 测试的 import 路径不变）。

    判据 / 弄红：把 ``StatusHintLabel`` 从 ``main_window`` 的 import 行删掉 ⇒
    ``from src.ui.main_window import StatusHintLabel`` 抛 ImportError ⇒ 红。

    末两条断言依赖真实游戏本地化（``99_poland`` → ``斯杜季昂奇``）：无游戏客户端
    （CI 干净克隆）时会 skip —— 因此本用例只保留与游戏无关的 import 契约，那两条拆到
    ``test_localized_names_after_split``（P2-2，2026-12-10 审计：不要把整条用例一起跳过）。
    """
    from src.ui import main_window as main_window_module

    assert main_window_module.StatusHintLabel is not None
    assert main_window_module.ResultRowDelegate is not None
    assert main_window_module.SCAN_MODE_LABELS == {
        "latest": "刷新录像", "all": "全部录像", "file": "手动选择",
    }
    assert main_window_module.FIRST_RUN_FLOW_META_KEY == "first_run_flow_done"


def test_localized_names_after_split(real_game_localization):
    """拆分后仍可按类访问本地化入口（依赖真实游戏本地化 ⇒ CI 干净克隆 skip、不静默 pass）。

    P2-2：这原先是 ``test_public_reimports_survive_split`` 的末两条断言，真正依赖游戏
    本地化资源；拆出来单独守，前 5 条与游戏无关的 import 契约就能在 CI 上永远跑。
    """
    from src.ui import main_window as main_window_module

    # classmethod 经混入继承后仍可按类访问（既有测试直接这样调）
    assert main_window_module.MainWindow._localized_map_name("99_poland") == "斯杜季昂奇"
    assert main_window_module.MainWindow._game_vehicle_name("") == ""


def test_page_switch_single_entry_still_single_entry(window, qapp):
    """切页仍只有 ``show_page`` 一个入口，四页索引未变（外壳职责没被搬散）。

    判据 / 弄红：把 ``show_page`` 里 ``sidebar.set_active(page_key)`` 删掉 ⇒
    切页后侧栏选中态不同步 ⇒ 本用例红。
    """
    from src.ui.sidebar import PAGE_ANALYSIS, PAGE_LIVE, PAGE_REPLAY, PAGE_SEARCH

    for key, index in ((PAGE_LIVE, 1), (PAGE_ANALYSIS, 2), (PAGE_SEARCH, 3), (PAGE_REPLAY, 0)):
        window.show_page(key)
        assert window.page_stack.currentIndex() == index
        assert window.current_page_key() == key
        assert window.sidebar.current_key() == key
    window.show_page(PAGE_REPLAY)
