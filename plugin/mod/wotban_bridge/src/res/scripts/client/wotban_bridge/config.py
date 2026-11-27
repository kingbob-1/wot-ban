# -*- coding: utf-8 -*-
"""wotban_bridge 模组配置（唯一可变配置入口）。

说明：游戏内 Python 2.7 环境没有 dataclass，这里用一个普通类承载全部可调项；
默认值即 Phase 0 原型口径。可选配置文件（相对游戏根目录）若存在则覆盖对应字段，
读取失败一律静默回退默认值（不写任何文件）。
"""

import io
import json
import os


class Config(object):
    """模组运行参数（集中管理，禁止散落在业务代码里）。"""

    def __init__(self):
        self.MOD_NAME = "wotban_bridge"
        self.MOD_VERSION = "0.1.1"
        self.PROTOCOL_VERSION = 1
        # 本机桥接地址：只允许回环地址，不做任何外网通信。
        self.HOST = "127.0.0.1"
        self.PORT = 39301
        # 主轮询间隔（秒）：只用 BigWorld.callback + 属性读取，开销极低。
        self.POLL_INTERVAL = 1.0
        self.HEARTBEAT_INTERVAL = 5.0
        self.CONNECT_RETRY_INTERVAL = 3.0
        self.QUEUE_MAX = 64
        self.ARENA_EMPTY_TIMEOUT = 90.0
        self.END_CONFIRM_POLLS = 2
        # 首局校准：把名册对象的字段结构打到 python.log（只打印字段名/短 repr，不落盘）。
        self.DEBUG_DUMP_SPECIMEN = True
        self.SPECIMEN_LIMIT = 2
        self.LOG_PREFIX = "[wotban_bridge]"
        # 日志策略（真机 2026-11-27 校准）：客户端写 game.log；另可选写自有文件便于用户取日志。
        self.LOG_FILE_ENABLED = True
        self.LOG_FILE_DIR = u""  # 空 = %APPDATA%\Wargaming.net\WorldOfTanks\mods\wotban_bridge
        self.LOG_FILE_MAX_BYTES = 2 * 1024 * 1024
        self.CONFIG_FILE_CANDIDATES = (
            "mods/configs/wotban_bridge/config.json",
            "res_mods/configs/wotban_bridge/config.json",
        )
        self._apply_env_overrides()
        self._load_overrides()

    def _apply_env_overrides(self):
        """环境变量覆盖（仅用于开发/测试环境；游戏内通常不存在这些变量）。

        WOTBAN_BRIDGE_LOG_FILE=0/off/false → 关闭自有文件日志（本机单测禁止写用户目录）。
        """
        try:
            value = os.environ.get("WOTBAN_BRIDGE_LOG_FILE", u"")
            if value and value.strip().lower() in (u"0", u"off", u"false", u"no"):
                self.LOG_FILE_ENABLED = False
        except Exception:
            pass

    def _load_overrides(self):
        """读取可选覆盖配置；任何异常都静默忽略。"""
        for relative in self.CONFIG_FILE_CANDIDATES:
            try:
                if not os.path.isfile(relative):
                    continue
                with io.open(relative, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                if not isinstance(data, dict):
                    continue
                self._apply(data)
                return
            except Exception:
                continue

    def _apply(self, data):
        """把 JSON 覆盖项应用到实例（只接受已声明的同类型字段）。"""
        fields = {
            "HOST": str,
            "PORT": int,
            "POLL_INTERVAL": float,
            "HEARTBEAT_INTERVAL": float,
            "CONNECT_RETRY_INTERVAL": float,
            "QUEUE_MAX": int,
            "DEBUG_DUMP_SPECIMEN": bool,
            "LOG_FILE_ENABLED": bool,
            "LOG_FILE_MAX_BYTES": int,
        }
        for key, caster in fields.items():
            if key not in data:
                continue
            try:
                setattr(self, key, caster(data[key]))
            except Exception:
                continue
        if self.HOST != "127.0.0.1":
            # 合规/安全硬约束：桥接只允许回环地址。
            self.HOST = "127.0.0.1"
