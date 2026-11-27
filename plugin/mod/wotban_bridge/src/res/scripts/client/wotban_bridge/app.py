# -*- coding: utf-8 -*-
"""桥接模组主逻辑：轮询战局状态 → 提取名册 → 本机 socket 发送事件。

只用 BigWorld.callback 做节拍；不 hook 任何战斗逻辑、不修改 UI、不读写游戏文件。
"""

from __future__ import absolute_import

import time

from wotban_bridge import config as config_module
from wotban_bridge import game
from wotban_bridge import log
from wotban_bridge import protocol
from wotban_bridge import roster
from wotban_bridge.client import SocketClient

STATE_IDLE = 0
STATE_ACTIVE = 1


class BridgeApp(object):
    """模组生命周期与轮询状态机。"""

    def __init__(self, mod_config=None, client=None):
        self._config = mod_config or config_module.Config()
        log.configure(self._config)
        self._client = client or SocketClient(
            self._config.HOST,
            self._config.PORT,
            self._config.QUEUE_MAX,
            self._config.CONNECT_RETRY_INTERVAL,
        )
        self._running = False
        self._callback_id = None
        self._state = STATE_IDLE
        self._battle = None
        self._battle_id = u""
        self._battle_started_at = 0.0
        self._last_heartbeat = 0.0
        self._lost_polls = 0
        self._seq = 0
        self._hello_sent = False
        self._specimen_dumped = False
        self._battles_started = 0

    # ---- 生命周期 ----

    def start(self):
        if self._running:
            return
        self._running = True
        log.info(
            "mod started version=%s bridge=%s:%d protocol=%d"
            % (
                self._config.MOD_VERSION,
                self._config.HOST,
                self._config.PORT,
                self._config.PROTOCOL_VERSION,
            )
        )
        self._send_hello()
        self._schedule()

    def stop(self):
        if not self._running:
            return
        self._running = False
        if self._callback_id is not None:
            game.cancel_callback(self._callback_id)
            self._callback_id = None
        if self._state == STATE_ACTIVE and self._battle_id:
            self._send(protocol.build_battle_end(self._config, self._battle_id, "fini"))
        self._state = STATE_IDLE
        try:
            self._client.close()
        except Exception:
            pass
        log.info("mod stopped battles_started=%d" % self._battles_started)

    # ---- 节拍 ----

    def _schedule(self):
        if not self._running:
            return
        try:
            self._callback_id = game.callback(self._config.POLL_INTERVAL, self._tick)
        except Exception:
            log.exception("schedule failed; mod disabled")
            self._running = False

    def _tick(self):
        self._callback_id = None
        if not self._running:
            return
        now = time.time()
        try:
            self._client.pump(now)
            if not self._hello_sent:
                self._send_hello()
            self._scan(now)
        except Exception:
            log.exception("tick failed")
        finally:
            self._schedule()

    def _scan(self, now):
        player = game.player()
        battle = roster.extract_battle(player) if player is not None else None
        if not battle or battle.get("vehicle_count", 0) <= 0:
            self._on_no_battle()
            return
        battle_id = battle.get("battle_id") or u""
        if self._state == STATE_ACTIVE and battle_id and battle_id == self._battle_id:
            self._lost_polls = 0
            if now - self._last_heartbeat >= self._config.HEARTBEAT_INTERVAL:
                self._seq += 1
                self._send(protocol.build_heartbeat(self._config, self._battle_id, self._seq))
                self._last_heartbeat = now
            return
        self._begin_battle(battle, now)

    def _on_no_battle(self):
        if self._state != STATE_ACTIVE:
            return
        self._lost_polls += 1
        if self._lost_polls < self._config.END_CONFIRM_POLLS:
            return
        self._send(protocol.build_battle_end(self._config, self._battle_id, "arena_gone"))
        log.info(
            "battle end battle_id=%s vehicles=%d duration=%.1fs"
            % (
                self._battle_id,
                self._battle.get("vehicle_count", 0) if self._battle else 0,
                time.time() - self._battle_started_at,
            )
        )
        self._reset_battle()

    def _begin_battle(self, battle, now):
        if self._state == STATE_ACTIVE and self._battle_id and self._battle_id != battle.get("battle_id"):
            self._send(protocol.build_battle_end(self._config, self._battle_id, "battle_changed"))
            log.info("battle changed: %s -> %s" % (self._battle_id, battle.get("battle_id")))
        self._battle = battle
        self._battle_id = battle.get("battle_id") or u""
        self._battle_started_at = now
        self._last_heartbeat = now
        self._lost_polls = 0
        self._state = STATE_ACTIVE
        self._battles_started += 1
        payload = protocol.build_battle_start(self._config, battle)
        self._send(payload)
        log.info(
            "battle start battle_id=%s map=%s vehicles=%d own_team=%d"
            % (
                self._battle_id,
                battle.get("map", u""),
                battle.get("vehicle_count", 0),
                battle.get("own_team", 0),
            )
        )
        if self._config.DEBUG_DUMP_SPECIMEN and not self._specimen_dumped:
            self._specimen_dumped = True
            try:
                lines = roster.dump_specimen(game.player())
                log.info("SPECIMEN BEGIN")
                for line in lines:
                    log.info(line)
                log.info("SPECIMEN END")
            except Exception:
                log.exception("specimen dump failed")

    def _reset_battle(self):
        self._state = STATE_IDLE
        self._battle = None
        self._battle_id = u""
        self._lost_polls = 0
        self._seq = 0

    # ---- 发送 ----

    def _send_hello(self):
        self._hello_sent = self._send(protocol.build_hello(self._config))

    def _send(self, payload):
        try:
            return self._client.enqueue(payload)
        except Exception:
            log.exception("send failed")
            return False

    # ---- 供单测/诊断 ----

    def state_name(self):
        return "active" if self._state == STATE_ACTIVE else "idle"

    def stats(self):
        data = self._client.stats()
        data.update(
            {
                "running": self._running,
                "state": self.state_name(),
                "battle_id": self._battle_id,
                "battles_started": self._battles_started,
                "hello_sent": self._hello_sent,
            }
        )
        return data
