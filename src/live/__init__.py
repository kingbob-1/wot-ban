# -*- coding: utf-8 -*-
"""工具内嵌「对局中」实时桥接（Phase 0/INT1）。

模块
----
- ``protocol``：JSON Lines v1 解码/校验（与 plugin mod v0.1.1 对应）；
- ``roster``：战局 dict / 匹配用玩家对象转换；
- ``server``：后台线程 TCP 监听（127.0.0.1:39301，端口可配）；
- ``controller``：``LiveBattleController(QObject)`` 稳定契约（供「对局中」页面消费）。

合规红线：只监听回环地址；不写游戏目录、不读内存、不注入、不模拟输入。
"""

from .controller import LiveBattleController
from .server import DEFAULT_LIVE_PORT, LiveBattleServer

__all__ = ["LiveBattleController", "LiveBattleServer", "DEFAULT_LIVE_PORT"]
