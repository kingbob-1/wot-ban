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
5. **真实用户数据隔离**（2026-12-01 加）：``load_config()`` 默认返回**真实**本机配置，
   于是用例一路 ``db.connect()`` 就把用户的 ``data/wotban.db`` 建库 / 迁移 / 读写了
   （实测：跑一次全量 pytest 就把 ``replays`` 三列迁进了真实库）。这里用 autouse
   fixture 把所有测试的四条路径改到 ``tmp_path``（``replay_dir`` / ``game_dir`` 保持
   真实、只读），并在 ``db._resolve_db_path`` 上加硬护栏；判据见
   ``tests/test_no_real_db_touch.py``（会话结束比对真实库 / ``config.local.json`` 的
   mtime + 大小）。需要真实配置的**只读**用例可显式 ``@pytest.mark.real_user_data``。
"""
import copy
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


# ------------------------------------------------------- 真实用户数据隔离（设计说明）
# 背景（2026-12-01 实测）：GUI 用例直接 ``load_config()``，拿到的是**真实** data_dir /
# db_path，于是建库、schema 迁移、读写全落在用户数据上 —— 跑一次全量 pytest 就把
# ``data/wotban.db`` 迁移了（replays 三列已加、13,033 行全 NULL，其余数据原样）；
# 同类问题还出现过真实 ``data/live_last_battle.json`` 被「恢复上一局」覆盖而变红。
#
# 兜底策略（autouse，覆盖**所有**测试，见 ``_isolate_real_user_data``）：
#   data_dir    → <tmp>            db_path     → <tmp>/wotban.db
#   log_dir     → <tmp>/log        archive_dir → <tmp>/archive
#   replay_dir / game_dir **保持真实**（有些用例要读真实录像；只读，不许写）
# 另外两层硬护栏：
#   a) ``load_config()``（不带路径）返回隔离配置；``save_config(cfg)``（不带路径）写 <tmp>；
#   b) ``db._resolve_db_path`` 包一层：真实库路径一律改道 <tmp>/wotban.db 并打印告警。
# 需要**真实**配置的只读用例可显式 opt-out：``@pytest.mark.real_user_data``（必须写明理由）。
# 判据见 ``tests/test_no_real_db_touch.py``：本文件 import 时（早于收集测试模块）先给
# 真实库 / config.local.json 拍指纹，会话最后一条用例再比对 mtime + 大小。
REAL_DB_PATH = PROJECT_ROOT / "data" / "wotban.db"
REAL_CONFIG_PATH = PROJECT_ROOT / "config.local.json"
# 判定「这个模块属于本仓库」的前缀（用于给模块级 ``from src.config import load_config``
# 的绑定改道；Windows 路径大小写不敏感，统一转小写比较）。
_REPO_PREFIX = str(PROJECT_ROOT.absolute()).lower() + os.sep


def _file_fingerprint(path) -> dict:
    """文件指纹（大小 + mtime_ns）；文件不存在也记录，便于「从无到有」同样能判红。"""
    try:
        stat = Path(path).stat()
    except OSError:
        return {"exists": False, "size": None, "mtime_ns": None}
    return {"exists": True, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


# 收集期（import 各 test 模块）就可能发生写入，因此指纹在 conftest import 时立刻拍。
SESSION_START_FINGERPRINTS = {
    "真实库 data/wotban.db": {"path": REAL_DB_PATH, "fingerprint": _file_fingerprint(REAL_DB_PATH)},
    "本机配置 config.local.json": {"path": REAL_CONFIG_PATH,
                                   "fingerprint": _file_fingerprint(REAL_CONFIG_PATH)},
}

_REAL_CONFIG_CACHE: dict = {}


def real_user_config():
    """真实本机配置（**严格只读**：临时把 ``strip_app_constants_from_file`` 换 no-op）。

    只用来自取 ``replay_dir`` / ``game_dir`` 和各配置项数值：读文件、不探测、不写盘。
    """
    cached = _REAL_CONFIG_CACHE.get("cfg")
    if cached is not None:
        return cached
    from src import config as config_module

    original_strip = config_module.strip_app_constants_from_file
    config_module.strip_app_constants_from_file = lambda *args, **kwargs: False
    try:
        cfg = config_module.load_config(auto_detect=False, verbose=False)
    finally:
        config_module.strip_app_constants_from_file = original_strip
    _REAL_CONFIG_CACHE["cfg"] = cfg
    return cfg


def _build_isolated_config(tmp_path: Path):
    """按真实配置造一份「路径全在 tmp」的配置（其余配置项照真实值）。"""
    cfg = copy.deepcopy(real_user_config())
    cfg.data_dir = Path(tmp_path)
    cfg.db_path = Path(tmp_path) / "wotban.db"
    cfg.log_dir = Path(tmp_path) / "log"
    cfg.archive_dir = Path(tmp_path) / "archive"
    # 真实用户拖过的列布局不参与测试，否则本机拖一次列就能让布局断言随机变红。
    cfg.column_layouts = {}
    cfg.auto_detect = False
    return cfg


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

    # ------------------------------------------------------------ 真实用户数据隔离
    _REBIND_SCOPE_CACHE: dict = {}

    def _module_in_repo(module) -> bool:
        """模块文件是否在本仓库内（覆盖 ``src.*`` 与**无包的顶层测试模块**）。

        注意：``tests/`` 没有 ``__init__.py``，测试模块是以 ``test_xxx`` 顶层名导入的，
        所以不能按 ``模块名前缀`` 判断 —— 必须看文件路径。
        """
        filename = getattr(module, "__file__", None)
        if not filename:
            return False
        key = str(filename)
        cached = _REBIND_SCOPE_CACHE.get(key)
        if cached is None:
            cached = str(Path(filename).absolute()).lower().startswith(_REPO_PREFIX)
            _REBIND_SCOPE_CACHE[key] = cached
        return cached

    def _rebind_config_functions(monkeypatch, original, patched) -> None:
        """把已 ``from src.config import load_config / save_config`` 的模块改绑到隔离版。

        模块级 ``from … import …`` 把函数对象钉在各自模块里，只改 ``src.config`` 属性
        不够 —— 这里扫一遍已导入模块逐个改绑（``monkeypatch`` 负责用例结束后复原）。
        """
        for module in list(sys.modules.values()):
            if module is None or not _module_in_repo(module):
                continue
            for attr, old_value in original.items():
                if getattr(module, attr, None) is old_value:
                    monkeypatch.setattr(module, attr, patched[attr])

    @pytest.fixture(autouse=True)
    def _isolate_real_user_data(request, tmp_path, monkeypatch):
        """所有测试默认用 tmp 下的库 / 数据 / 日志 / 归档目录，不碰用户真实数据。

        opt-out：``@pytest.mark.real_user_data``（需要真实配置的**只读**验证，理由写在用例
        docstring 里）。``replay_dir`` / ``game_dir`` 不隔离（真录像只读），但任何写盘
        路径都由 fixture 改到 ``tmp_path`` 或被 ``db._resolve_db_path`` 护栏改道。
        """
        if request.node.get_closest_marker("real_user_data") is not None:
            yield None  # 显式 opt-out：用例自己负责只读（generator 必须 yield）
            return

        from src import config as config_module
        from src.store import db as db_module

        original_load = config_module.load_config
        original_save = config_module.save_config
        original_resolve = db_module._resolve_db_path
        original_default_root = config_module._default_project_root
        original_paths = config_module._config_file_paths
        isolated_cfg = _build_isolated_config(tmp_path)

        def isolated_load_config(config_path=None, auto_detect=None, verbose=True):
            """不带路径 ⇒ 隔离配置；显式路径 ⇒ 原逻辑（用例自己的临时配置文件）。"""
            if config_path is None or not str(config_path).strip():
                # 用例自己改写了「项目根 / 配置文件来源」（如 test_config 的隔离式断言）：
                # 说明它已经在管落盘位置，放行真实逻辑，避免与它抢配置来源。
                if (config_module._default_project_root is not original_default_root
                        or config_module._config_file_paths is not original_paths):
                    return original_load(config_path, auto_detect=auto_detect, verbose=verbose)
                fresh = copy.deepcopy(isolated_cfg)
                if auto_detect is not None:
                    fresh.auto_detect = bool(auto_detect)
                return fresh
            try:
                if Path(config_path).resolve() == REAL_CONFIG_PATH.resolve():
                    return copy.deepcopy(isolated_cfg)  # 真实本机配置也隔离
            except OSError:
                pass
            return original_load(config_path, auto_detect=auto_detect, verbose=verbose)

        def isolated_save_config(config, config_path=None):
            """不带路径 ⇒ 写 ``<tmp>/config.local.json``，绝不写真实 config.local.json。"""
            if config_path is None or not str(config_path).strip():
                # 用例若已把模块属性换成自己的桩（如 test_theme 拦截落盘），尊重它的桩。
                current = config_module.save_config
                actual = original_save if current is isolated_save_config else current
                return actual(config, Path(tmp_path) / "config.local.json")
            return original_save(config, config_path)

        monkeypatch.setattr(config_module, "load_config", isolated_load_config)
        monkeypatch.setattr(config_module, "save_config", isolated_save_config)
        _rebind_config_functions(
            monkeypatch,
            {"load_config": original_load, "save_config": original_save},
            {"load_config": isolated_load_config, "save_config": isolated_save_config},
        )

        # 硬护栏：任何代码路径拿真实库路径开库 ⇒ 改道 tmp 并打印告警（不让写入落到用户库）。
        real_db_paths = {REAL_DB_PATH.resolve()}
        try:
            real_db_paths.add(Path(real_user_config().db_path).resolve())
        except (OSError, TypeError, ValueError):
            pass

        def guarded_resolve(db_path=None):
            path = original_resolve(db_path)
            if str(path) != ":memory:":
                try:
                    resolved = Path(path).resolve()
                except OSError:
                    resolved = Path(path)
                if resolved in real_db_paths:
                    fallback = Path(tmp_path) / "wotban.db"
                    print("[pytest] 已拦截真实库访问：%s → %s（测试必须用 tmp 库）"
                          % (path, fallback))
                    return fallback
            return path

        monkeypatch.setattr(db_module, "_resolve_db_path", guarded_resolve)
        yield isolated_cfg

    @pytest.fixture(scope="session")
    def real_user_data_watch():
        """真实用户数据比对工具（会话级：路径 + 开场指纹 + 取当前指纹的函数）。"""
        return {
            "entries": copy.deepcopy(SESSION_START_FINGERPRINTS),
            "fingerprint": _file_fingerprint,
            "db_path": REAL_DB_PATH,
            "config_path": REAL_CONFIG_PATH,
        }

    # ------------------------------------------------------------ 真实游戏本地化守卫
    @pytest.fixture(scope="session")
    def real_game_localization():
        """需要真实游戏客户端本地化（地图 / 车辆 ``.mo``）的用例：探测不到就 **skip**。

        为什么要有它：这类用例断言的是**中文名**（``99_poland`` → ``斯杜季昂奇``、
        ``japan:J20_Type_2605`` → ``五式重战``），干净克隆 / CI 上没有游戏客户端 ⇒ 只能
        拿到原始英文代号 ⇒ 必然红。此前 ``.github/workflows/ci.yml`` 用 4 条 ``--deselect``
        把这 4 条挖掉（永久盲区），现改为按 ``tests/test_game_names.py`` 的既有写法在用例侧
        skip：**只跳过、不静默 pass**，本机有游戏目录时照常跑（覆盖不降）。

        判据同 ``src/game_names.py``：``map_name()`` / ``vehicle_name()`` 拿不到中文名即视为
        「本机没有可用的官方本地化资源」（该模块失败一律返回 ``None``，本身不抛异常）。
        """
        try:
            from src import game_names
        except ImportError:  # pragma: no cover - 仓库内恒定可导入
            pytest.skip("src.game_names 不可用：跳过需要游戏本地化的用例")
        game_dir = game_names.resolve_game_dir()
        if game_dir is None or not Path(game_dir).is_dir():
            pytest.skip("未检测到本机游戏安装目录：跳过需要游戏本地化的用例")
        if game_names.map_name("99_poland", game_dir) is None:
            pytest.skip("游戏目录缺官方地图本地化（arenas.mo）：跳过需要游戏本地化的用例")
        if game_names.vehicle_name("japan:J20_Type_2605", game_dir) is None:
            pytest.skip("游戏目录缺官方车辆本地化（*_vehicles.mo）：跳过需要游戏本地化的用例")
        return Path(game_dir)

    def pytest_configure(config):
        config.addinivalue_line(
            "markers",
            "real_user_data: 需要真实本机配置 / 真实库的只读用例（显式 opt-out 隔离，须写明理由）",
        )

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(session, config, items):
        """把「整场跑完真实库没被碰」的收尾判据排到最后一条执行。"""
        tail_name = "test_real_user_data_untouched_by_whole_session"
        tail = [item for item in items if item.name == tail_name]
        if tail:
            items[:] = [item for item in items if item not in tail] + tail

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
