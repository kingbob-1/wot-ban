# -*- coding: utf-8 -*-
"""极简日志：写客户端 game.log（print 由客户端接管），并可选写自有日志文件。

真机 2026-11-27 结论：当前国服客户端把 Python 输出写到游戏根目录 **game.log**
（python.log 已停更于 2026-09-02）。因此：
- 主策略仍是 print（game.log 中可检索 `[wotban_bridge]`，保留为证据）；
- 额外可选写自有文件（默认开启）：`%APPDATA%\\Wargaming.net\\WorldOfTanks\\mods\\wotban_bridge\\wotban_bridge.log`，
  方便用户直接取日志，不必翻 16MB 的 game.log；
- 任何日志失败都静默降级，绝不影响游戏。
"""

from __future__ import print_function

import io
import os
import time
import traceback

_PREFIX = "[wotban_bridge]"
_warn_last = {}

_file_path = u""
_file_enabled = False
_file_failed = False
_file_max_bytes = 2 * 1024 * 1024


def set_prefix(prefix):
    global _PREFIX
    _PREFIX = prefix


def configure(config):
    """按配置初始化日志（前缀 + 可选文件日志）。任何异常都不会抛出。"""
    global _PREFIX, _file_path, _file_enabled, _file_failed, _file_max_bytes
    try:
        _PREFIX = getattr(config, "LOG_PREFIX", _PREFIX)
        _file_max_bytes = int(getattr(config, "LOG_FILE_MAX_BYTES", _file_max_bytes) or _file_max_bytes)
        _file_failed = False
        _file_enabled = bool(getattr(config, "LOG_FILE_ENABLED", True))
        directory = getattr(config, "LOG_FILE_DIR", u"") or u""
        if not directory:
            appdata = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
            if appdata:
                directory = os.path.join(appdata, "Wargaming.net", "WorldOfTanks", "mods", "wotban_bridge")
        if not directory:
            _file_enabled = False
            _file_path = u""
        else:
            _file_path = os.path.join(directory, u"wotban_bridge.log")
            if _file_enabled:
                try:
                    if not os.path.isdir(directory):
                        os.makedirs(directory)
                except OSError:
                    if not os.path.isdir(directory):
                        _file_enabled = False
    except Exception:
        _file_enabled = False
        _file_path = u""
    info("log_file=%s file_logging=%s" % (_file_path or u"-", _file_enabled))


def log_file_path():
    return _file_path if _file_enabled else u""


def _write_file(level, message):
    global _file_failed
    if not _file_enabled or _file_failed or not _file_path:
        return
    try:
        if os.path.isfile(_file_path) and os.path.getsize(_file_path) > _file_max_bytes:
            backup = _file_path + u".1"
            try:
                if os.path.isfile(backup):
                    os.remove(backup)
                os.rename(_file_path, backup)
            except OSError:
                pass
        line = u"%s %s %s: %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), _PREFIX, level, message)
        with io.open(_file_path, "a", encoding="utf-8") as handle:
            handle.write(line + u"\n")
    except Exception:
        # 文件日志失败一次后本轮不再尝试，避免影响游戏。
        _file_failed = True


def _emit(level, message):
    try:
        text = u"%s: %s" % (level, message)
        print("%s %s" % (_PREFIX, text))
    except Exception:
        pass
    _write_file(level, message)


def info(message):
    _emit("INFO", message)


def debug(message):
    _emit("DEBUG", message)


def warn(message, key=None, min_interval=10.0):
    """按 key 限流地告警，避免高频刷日志。"""
    try:
        now = time.time()
        if key is not None:
            last = _warn_last.get(key, 0.0)
            if now - last < min_interval:
                return
            _warn_last[key] = now
        _emit("WARN", message)
    except Exception:
        pass


def exception(message):
    try:
        _emit("ERROR", message)
        _emit("ERROR", traceback.format_exc())
    except Exception:
        pass
