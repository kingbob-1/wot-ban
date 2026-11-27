# -*- coding: utf-8 -*-
"""对 BigWorld 引擎 API 的唯一薄封装（便于本机用假对象做单测）。

只使用官方 mod 层公开的 stable API：
- BigWorld.player()
- BigWorld.callback(seconds, function) / BigWorld.cancelCallback(callback_id)
"""

from __future__ import absolute_import

try:
    import BigWorld  # noqa: F401 - 游戏内由客户端提供
except ImportError:  # 本机单测环境
    BigWorld = None


def available():
    return BigWorld is not None


def player():
    if BigWorld is None:
        return None
    try:
        return BigWorld.player()
    except Exception:
        return None


def callback(seconds, function):
    if BigWorld is None:
        raise RuntimeError("BigWorld unavailable")
    return BigWorld.callback(seconds, function)


def cancel_callback(callback_id):
    if BigWorld is None or callback_id is None:
        return
    try:
        BigWorld.cancelCallback(callback_id)
    except Exception:
        pass
