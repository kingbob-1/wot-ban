# -*- coding: utf-8 -*-
"""工具内嵌的本机监听服务（后台线程，不阻塞 Qt UI）。

- 只监听 ``127.0.0.1``，接收游戏内 mod 推送的 JSON Lines（协议见 ``protocol.py``）；
- 同一时刻只服务一个 mod 连接（游戏进程），断开后继续等待重连；
- 单实例端口冲突在 ``start()`` 同步返回中文错误（供控制器转成 ``error:<中文>`` 状态）；
- 不写游戏目录、不读内存、不发起任何外网请求。
"""

from __future__ import annotations

import copy
import socket
import sys
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple

try:
    from ..logger import get_logger
except ImportError:  # 直接以脚本方式运行时兜底
    import logging

    def get_logger(name: Optional[str] = None):  # type: ignore[misc]
        return logging.getLogger("wotban.%s" % (name or "live"))

from . import protocol, roster

DEFAULT_LIVE_PORT = 39301

MessageCallback = Callable[[str, Dict[str, Any]], None]


class LiveBattleServer:
    """后台线程 TCP 监听器（mod → 工具进程内）。"""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = DEFAULT_LIVE_PORT,
        on_message: Optional[MessageCallback] = None,
        logger: Any = None,
    ) -> None:
        self._host = host
        self._port = int(port)
        self._on_message = on_message
        self._logger = logger or get_logger("live.server")
        self._lock = threading.RLock()
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._latest_battle: Optional[Dict[str, Any]] = None
        self._connected = False
        self._last_error = ""
        self._message_count = 0
        self._started_at = 0.0

    # ------------------------------------------------------------ 生命周期
    def start(self, port: Optional[int] = None) -> Tuple[bool, str]:
        """同步 bind 后启动后台线程；返回 ``(成功, 状态/中文错误)``。"""
        if self.is_running:
            return True, "listening:%d" % self._port
        target_port = int(port or self._port)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            # Windows：SO_REUSEADDR 允许重复 bind 同一端口（会让第二个实例静默共存），
            # 单实例语义必须用 SO_EXCLUSIVEADDRUSE 独占端口；非 Windows 用 SO_REUSEADDR。
            if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self._host, target_port))
            sock.listen(2)
            sock.settimeout(0.5)
        except OSError as exc:
            try:
                sock.close()
            except OSError:
                pass
            message = "端口 %d 已被占用（可能工具已在运行）或无法监听：%s" % (
                target_port,
                getattr(exc, "strerror", None) or exc,
            )
            self._last_error = message
            self._logger.warning("对局中监听启动失败：%s", message)
            return False, message
        self._sock = sock
        self._port = int(sock.getsockname()[1])
        self._stop.clear()
        self._connected = False
        self._started_at = time.time()
        self._thread = threading.Thread(target=self._run, name="wotban-live-listener", daemon=True)
        self._thread.start()
        self._logger.info("对局中监听已启动 %s:%d", self._host, self._port)
        return True, "listening:%d" % self._port

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        sock = self._sock
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout)
        self._thread = None
        self._sock = None
        self._connected = False
        self._logger.info("对局中监听已停止")

    # ------------------------------------------------------------ 状态
    @property
    def is_running(self) -> bool:
        return self._sock is not None and self._thread is not None and self._thread.is_alive()

    @property
    def port(self) -> int:
        return self._port

    @property
    def connected(self) -> bool:
        return self._connected

    def last_error(self) -> str:
        return self._last_error

    def latest_battle(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._latest_battle) if self._latest_battle is not None else None

    def stats(self) -> Dict[str, Any]:
        return {
            "host": self._host,
            "port": self._port,
            "running": self.is_running,
            "connected": self._connected,
            "messages": self._message_count,
            "started_at": self._started_at,
            "last_error": self._last_error,
        }

    # ------------------------------------------------------------ 内部
    def _run(self) -> None:
        while not self._stop.is_set():
            sock = self._sock
            if sock is None:
                break
            try:
                connection, address = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self._handle_client(connection, address)

    def _handle_client(self, connection: socket.socket, address: Any) -> None:
        self._connected = True
        self._logger.info("游戏内 mod 已连接：%s", address)
        connection.settimeout(0.5)
        decoder = protocol.LineDecoder()
        try:
            while not self._stop.is_set():
                try:
                    chunk = connection.recv(65536)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                try:
                    lines = decoder.feed(chunk)
                except protocol.ProtocolError as exc:
                    self._logger.warning("丢弃超长消息：%s", exc)
                    continue
                for line in lines:
                    self._dispatch(line)
        finally:
            self._connected = False
            try:
                connection.close()
            except OSError:
                pass
            self._logger.info("游戏内 mod 连接已断开：%s", address)

    def _dispatch(self, line: bytes) -> None:
        try:
            message = protocol.decode_message(line)
        except protocol.ProtocolError as exc:
            self._logger.warning("丢弃非法消息：%s", exc)
            return
        self._message_count += 1
        message_type = message["type"]
        if message_type == protocol.TYPE_BATTLE_START:
            battle = roster.battle_from_message(message)
            with self._lock:
                self._latest_battle = battle
            self._logger.info(
                "收到本局名册：battle_id=%s map=%s players=%d",
                battle.get("battle_id"),
                battle.get("map"),
                len(battle.get("players") or []),
            )
            self._notify(protocol.TYPE_BATTLE_START, battle)
        elif message_type == protocol.TYPE_BATTLE_END:
            with self._lock:
                if self._latest_battle is not None:
                    battle = dict(self._latest_battle)
                    battle["ended"] = True
                    battle["end_reason"] = message.get("reason", "")
                    self._latest_battle = battle
            self._logger.info(
                "对局结束：battle_id=%s reason=%s", message.get("battle_id"), message.get("reason")
            )
            self._notify(
                protocol.TYPE_BATTLE_END,
                {"battle_id": message.get("battle_id", ""), "reason": message.get("reason", "")},
            )
        elif message_type == protocol.TYPE_HELLO:
            self._notify(protocol.TYPE_HELLO, message)
        else:
            self._notify(protocol.TYPE_HEARTBEAT, message)

    def _notify(self, kind: str, payload: Dict[str, Any]) -> None:
        callback = self._on_message
        if callback is None:
            return
        try:
            callback(kind, payload)
        except Exception:  # noqa: BLE001 - UI 回调异常不得影响监听线程
            self._logger.exception("监听回调异常：%s", kind)
