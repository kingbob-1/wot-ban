# -*- coding: utf-8 -*-
"""wotban_bridge 模组入口（客户端自动加载 gui/mods 下的 mod_*.pyc 并调用 init/fini）。

安装：把打包出的 .wotmod 放进 <游戏目录>\\mods\\<版本>\\；
卸载：删除该 .wotmod（或把本文件改名为 .pyc_dis 可禁用）。
"""

from __future__ import absolute_import

from wotban_bridge import app as app_module
from wotban_bridge import log

_instance = [None]


def init():
    try:
        if _instance[0] is not None:
            return
        instance = app_module.BridgeApp()
        instance.start()
        _instance[0] = instance
    except Exception:
        # 任何异常都不允许影响游戏加载。
        log.exception("mod init failed")
        _instance[0] = None


def fini():
    instance = _instance[0]
    _instance[0] = None
    if instance is None:
        return
    try:
        instance.stop()
    except Exception:
        log.exception("mod fini failed")
