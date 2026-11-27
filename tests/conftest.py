# -*- coding: utf-8 -*-
"""pytest 引导 + Qt 顶层窗口泄漏清理 + Windows/Qt 退出崩溃防护（**保留真实退出码**）。

1. 把项目根加入 sys.path，使测试可直接 import src.*；
2. **Qt 顶层窗口清理**（2026-11-27 PERF 修复）：GUI 测试用 ``close()`` 关闭窗口时
   Qt 默认只隐藏不销毁，pytest 进程又只有一个 QApplication，导致越跑残留窗口越多
   （实测 test_gui 单跑后残留 136 个顶层窗口）。残留窗口会让 ``apply_theme`` 的
   ``setStyleSheet`` 全量重抛光从 0.4s 涨到 4.4–5.0s，全量测试 589s。这里用
   autouse fixture 在每个用例收尾后 close + deleteLater 所有残留顶层窗口（保留
   QApplication 本身），并处理 DeferredDelete 事件让 C++ 对象立即释放；
3. **Qt 析构崩溃防护**（2026-11-18 实测）：Windows + PySide6 6.12 + 测试进程退出阶段
   偶发 ``Qt6Core.dll`` 崩溃（异常 0xc0000409 BEX64，进程退出瞬间），系统会弹
   「python.exe 已停止工作」。``pytest_sessionfinish`` 里先把汇总统计打印并 flush，
   再用 ``os._exit(exitstatus)`` 直接结束进程，跳过 Python 解释器退出阶段的 Qt 全局析构。
4. **退出码保持 pytest 真实值**：全绿=0、有失败=1、内部错误=2/3…（由 ``session.exitstatus``
   透传），因此公开仓库 / CI 不会出现「失败也返回 0」的假绿；仅在 ``session.exitstatus``
   不可读时回退 0 并打印警告。
"""
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    import pytest
except ImportError:  # 非 pytest 环境（如直接运行测试文件）时跳过防护
    pytest = None

_PASSED_KEYS = ("passed", "failed", "error", "skipped", "xfailed", "xpassed", "warnings")


# ---------------------------------------------------------------- Qt 顶层窗口清理
def _qt_process_deferred_deletes(app) -> None:
    """处理事件队列 + DeferredDelete，让 deleteLater 的 C++ 对象立即释放（异常忽略）。"""
    try:
        app.processEvents()
    except Exception:  # noqa: BLE001 - 清理失败不得影响测试结果
        return
    try:
        from PySide6.QtCore import QCoreApplication, QEvent

        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    except Exception:  # noqa: BLE001 - 无 PySide6 / 旧版本时跳过
        pass
    try:
        app.processEvents()
    except Exception:  # noqa: BLE001
        pass


def _qt_stop_running_threads(widgets: list) -> None:
    """兜底：窗口内仍有 QThread 在跑时先 cancel + wait，避免 deleteLater 时析构运行中线程。"""
    try:
        from PySide6.QtCore import QThread
    except ImportError:  # 无 PySide6 环境
        return
    for widget in widgets:
        try:
            threads = list(widget.findChildren(QThread))
        except (RuntimeError, AttributeError):
            continue
        for thread in threads:
            try:
                if thread.isRunning():
                    cancel = getattr(thread, "cancel", None)
                    if callable(cancel):
                        cancel()
            except RuntimeError:
                continue
    for widget in widgets:
        try:
            threads = list(widget.findChildren(QThread))
        except (RuntimeError, AttributeError):
            continue
        for thread in threads:
            try:
                if thread.isRunning():
                    thread.wait(1500)
            except RuntimeError:
                continue


def _cleanup_qt_top_level_widgets() -> int:
    """关闭并销毁所有残留顶层窗口（保留 QApplication 自身），返回处理的窗口数。

    无 PySide6 / 尚未创建 QApplication（纯逻辑测试）时直接返回 0，几乎零开销。
    """
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:  # 无 PySide6 环境
        return 0
    app = QApplication.instance()
    if app is None:
        return 0
    try:
        widgets = list(app.topLevelWidgets())
    except RuntimeError:  # QApplication 已销毁
        return 0
    if not widgets:
        _qt_process_deferred_deletes(app)
        return 0
    # 1) 有显式 shutdown() 的窗口先停后台线程（MainWindow / BanSearchDialog 等）
    for widget in widgets:
        try:
            shutdown = getattr(widget, "shutdown", None)
            if callable(shutdown):
                shutdown()
        except Exception:  # noqa: BLE001 - 单个窗口清理失败不影响其它窗口
            pass
    # 2) 兜底停掉窗口内仍在运行的 QThread（避免析构运行中线程导致 abort）
    _qt_stop_running_threads(widgets)
    # 3) close + deleteLater
    cleaned = 0
    for widget in widgets:
        try:
            widget.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            widget.deleteLater()
            cleaned += 1
        except Exception:  # noqa: BLE001
            pass
    _qt_process_deferred_deletes(app)
    return cleaned


def _resolve_exitstatus(session, exitstatus):
    """取 pytest 真实退出码；不可用时回退 0 并打印警告。"""
    try:
        value = getattr(session, "exitstatus", exitstatus)
        return int(value)
    except Exception:  # noqa: BLE001 - 退出码读取失败不得阻断收尾
        print("[pytest] 警告：无法读取 pytest 退出码，按 0 结束（Qt 析构防护）")
        return 0


if pytest is not None:

    @pytest.fixture(autouse=True)
    def _qt_top_level_widget_cleanup():
        """每个测试结束后清理残留顶层窗口（防 GUI 窗口泄漏拖慢后续测试）。"""
        yield
        _cleanup_qt_top_level_widgets()

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(session, exitstatus):
        """打印汇总后按 pytest 真实退出码 os._exit，规避 Qt 析构崩溃。"""
        code = _resolve_exitstatus(session, exitstatus)
        try:
            reporter = session.config.pluginmanager.get_plugin("terminalreporter")
            stats = getattr(reporter, "stats", {}) or {}
            counts = {key: len(stats.get(key, [])) for key in _PASSED_KEYS if stats.get(key)}
            print("")
            print("[pytest 汇总] exitstatus=%d 统计=%s" % (code, counts or "{}"))
            if code != 0:
                print("[pytest] 存在未通过用例：进程退出码=%d（真实退出码，非假绿）" % code)
            print("[pytest] Qt 析构防护已启用：跳过解释器退出阶段 Qt 全局析构，退出码保持 %d" % code)
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:  # noqa: BLE001 - 防护本身不得影响测试结果输出
            pass
        os._exit(code)
