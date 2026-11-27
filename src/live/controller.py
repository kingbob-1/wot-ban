# -*- coding: utf-8 -*-
"""对局中实时桥接控制器（工具进程内，供「对局中」页面 T21 直接消费）。

稳定契约（T21 依赖，字段/信号名不再随意改）
--------------------------------------------
``LiveBattleController(QObject)``：

- 信号：
  - ``battle_started(dict)``：``{battle_id, map, own_team, players:[...], vehicle_count, received_at}``；
  - ``battle_ended(dict)``：``{battle_id, reason}``；
  - ``status_changed(str)``：``"listening:<port>"`` / ``"stopped"`` / ``"error:<中文>"``；
- 方法：
  - ``start(port=39301) -> bool``：启动（同步 bind，端口冲突返回 False 并发出 ``error:<中文>``）；
  - ``stop()``；
  - ``is_running() -> bool``；
  - ``latest_battle() -> dict | None``（最新一局，含 ``ended`` 标记；无则 None）。

实现要点
--------
- 监听在后台 daemon 线程（``src.live.server.LiveBattleServer``），不阻塞 UI；
- 信号可能从监听线程 emit：Qt 自动连接（默认 AutoConnection）会在接收方线程排队执行，
  页面槽函数无需自己处理线程切换（测试里的普通 Python 回调会同步执行）；
- 只监听 ``127.0.0.1``；不写游戏目录；不读内存；不联网。
"""

from __future__ import annotations

import copy
import threading
from typing import Any, Dict, Optional

from PySide6.QtCore import QObject, Signal

from .server import DEFAULT_LIVE_PORT, LiveBattleServer

try:
    from ..logger import get_logger
except ImportError:  # 直接以脚本方式运行时兜底
    import logging

    def get_logger(name: Optional[str] = None):  # type: ignore[misc]
        return logging.getLogger("wotban.%s" % (name or "live"))


class LiveBattleController(QObject):
    """工具内嵌的本机桥接控制器（对局中页面数据源）。"""

    battle_started = Signal(dict)
    battle_ended = Signal(dict)
    status_changed = Signal(str)

    def __init__(
        self,
        parent: Optional[QObject] = None,
        host: str = "127.0.0.1",
        port: int = DEFAULT_LIVE_PORT,
        logger: Any = None,
    ) -> None:
        super().__init__(parent)
        self._logger = logger or get_logger("live.controller")
        self._lock = threading.RLock()
        self._status = "stopped"
        self._server = LiveBattleServer(
            host=host,
            port=int(port),
            on_message=self._on_server_message,
            logger=self._logger,
        )

    # ------------------------------------------------------------ 契约方法
    def start(self, port: Optional[int] = None) -> bool:
        if self._server.is_running:
            return True
        ok, message = self._server.start(port)
        if ok:
            self._set_status("listening:%d" % self._server.port)
        else:
            self._set_status("error:%s" % message)
        return ok

    def stop(self) -> None:
        if not self._server.is_running:
            self._set_status("stopped")
            return
        self._server.stop()
        self._set_status("stopped")

    def is_running(self) -> bool:
        return self._server.is_running

    def latest_battle(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            battle = self._server.latest_battle()
            return copy.deepcopy(battle) if battle is not None else None

    # ------------------------------------------------------------ 附加只读信息
    @property
    def port(self) -> int:
        return self._server.port

    def status(self) -> str:
        with self._lock:
            return self._status

    def stats(self) -> Dict[str, Any]:
        return {"status": self.status(), "server": self._server.stats()}

    # ------------------------------------------------------------ 内部
    def _on_server_message(self, kind: str, payload: Dict[str, Any]) -> None:
        if kind == "battle_start":
            self.battle_started.emit(payload)
        elif kind == "battle_end":
            self.battle_ended.emit(payload)
        else:
            self._logger.debug("忽略事件：%s", kind)

    def _set_status(self, text: str) -> None:
        with self._lock:
            self._status = text
        self._logger.info("对局中桥接状态：%s", text)
        self.status_changed.emit(text)
