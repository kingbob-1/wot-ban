# -*- coding: utf-8 -*-
"""模组侧逻辑测试：假 BigWorld 桩 + 名册提取 + 状态机（无需游戏）。

说明：用 Python 3 跑模组的 py2/py3 双兼容源码；打包后的 py2.7 字节码由
tests/py27_smoke.py 在 Python 2.7 下另测。
"""

from __future__ import annotations

import importlib.util
import sys
import types
from types import SimpleNamespace

import pytest

from conftest import MOD_CLIENT_DIR

BIGWORLD = types.ModuleType("BigWorld")
BIGWORLD.player_value = None
BIGWORLD.scheduled = []
BIGWORLD.cancelled = []
BIGWORLD._next_id = 0


def _fake_player():
    return BIGWORLD.player_value


def _fake_callback(seconds, function):
    BIGWORLD._next_id += 1
    BIGWORLD.scheduled.append((BIGWORLD._next_id, seconds, function))
    return BIGWORLD._next_id


def _fake_cancel(callback_id):
    BIGWORLD.cancelled.append(callback_id)


BIGWORLD.player = _fake_player
BIGWORLD.callback = _fake_callback
BIGWORLD.cancelCallback = _fake_cancel
sys.modules["BigWorld"] = BIGWORLD

from wotban_bridge import app as mod_app  # noqa: E402
from wotban_bridge import config as mod_config  # noqa: E402
from wotban_bridge import protocol as mod_protocol  # noqa: E402
from wotban_bridge import roster as mod_roster  # noqa: E402


class RecordingClient:
    """记录 enqueue 的假 socket 客户端。"""

    def __init__(self):
        self.messages = []
        self.closed = False

    def enqueue(self, payload):
        self.messages.append(payload)
        return True

    def pump(self, now):
        return None

    def close(self):
        self.closed = True

    def stats(self):
        return {"queued": len(self.messages), "closed": self.closed}


@pytest.fixture(autouse=True)
def reset_fake_bigworld():
    BIGWORLD.player_value = None
    BIGWORLD.scheduled = []
    BIGWORLD.cancelled = []
    yield
    BIGWORLD.player_value = None


def make_arena(vehicles, own_team=1, arena_unique_id=123456789, map_name="map_demo"):
    return SimpleNamespace(
        vehicles=vehicles,
        players={},
        arenaUniqueID=arena_unique_id,
        arenaType=SimpleNamespace(name=map_name),
    )


def make_player(arena, own_vehicle_id=100, team=1):
    return SimpleNamespace(arena=arena, team=team, playerVehicleID=own_vehicle_id)


def fire_last_tick():
    assert BIGWORLD.scheduled, "no scheduled callback"
    _callback_id, _seconds, function = BIGWORLD.scheduled[-1]
    function()


def test_extract_battle_dict_style():
    vehicles = {
        100: {
            "name": "Alpha",
            "accountDBID": 1001,
            "team": 1,
            "vehicleType": SimpleNamespace(type="germany:G177_E65_Zwilling"),
            "clanAbbrev": "TST",
            "isAlive": True,
        },
        200: {
            "name": "Bravo",
            "accountDBID": 1002,
            "team": 2,
            "vehicleType": SimpleNamespace(type="ussr:R158_Object_705A"),
            "clanAbbrev": "",
            "isAlive": False,
        },
    }
    player = make_player(make_arena(vehicles))
    battle = mod_roster.extract_battle(player)
    assert battle["battle_id"] == "123456789"
    assert battle["map"] == "map_demo"
    assert battle["own_team"] == 1
    assert battle["vehicle_count"] == 2
    by_name = {entry["name"]: entry for entry in battle["players"]}
    assert by_name["Alpha"]["dbid"] == 1001
    assert by_name["Alpha"]["tank"] == "germany:G177_E65_Zwilling"
    assert by_name["Alpha"]["clan"] == "TST"
    assert by_name["Bravo"]["team"] == 2
    assert by_name["Bravo"]["alive"] is False


def test_extract_battle_nested_player_and_anonymous():
    vehicles = {
        300: {
            "player": {"name": "Nested", "accountDBID": 0, "fakeName": "FakeName", "clanAbbrev": "CLN"},
            "team": 2,
            "vehicleType": SimpleNamespace(typeDescriptor=SimpleNamespace(type="usa:A100_T95E6")),
        },
        301: {"name": ":bot_007:", "accountDBID": 0, "team": 1},
    }
    player = make_player(make_arena(vehicles), own_vehicle_id=301)
    battle = mod_roster.extract_battle(player)
    by_name = {entry["name"]: entry for entry in battle["players"]}
    nested = by_name["Nested"]
    assert nested["dbid"] == 0
    assert nested["anonymous"] is True
    assert nested["clan"] == "CLN"
    assert nested["tank"] == "usa:A100_T95E6"
    bot = by_name[":bot_007:"]
    assert bot["bot"] is True
    assert bot["anonymous"] is False


def test_extract_battle_attribute_style_vehicle():
    class VehicleInfo(object):
        def __init__(self):
            self.name = "AttrGuy"
            self.accountDBID = 4242
            self.team = 1
            self.clanAbbrev = "ATTR"
            self.isAlive = True
            self.vehicleType = SimpleNamespace(shortName="GB75_Centurion_Mk7")

    player = make_player(make_arena({400: VehicleInfo()}))
    battle = mod_roster.extract_battle(player)
    entry = battle["players"][0]
    assert entry["name"] == "AttrGuy"
    assert entry["dbid"] == 4242
    assert entry["tank"] == "GB75_Centurion_Mk7"
    assert entry["clan"] == "ATTR"


def test_extract_battle_waiting_states():
    assert mod_roster.extract_battle(None) is None
    lobby = SimpleNamespace()
    assert mod_roster.extract_battle(lobby) is None
    empty = make_player(make_arena({}))
    battle = mod_roster.extract_battle(empty)
    assert battle["vehicle_count"] == 0


def test_dump_specimen_is_readonly_strings():
    vehicles = {100: {"name": "Alpha", "accountDBID": 1001, "team": 1, "vehicleType": SimpleNamespace(type="tank")}}
    player = make_player(make_arena(vehicles))
    lines = mod_roster.dump_specimen(player)
    text = "\n".join(lines)
    assert "arena_type" in text
    assert "vehicle[100]" in text
    assert "field name" in text


def test_protocol_build_start_payload():
    config = mod_config.Config()
    battle = {
        "battle_id": "b-1",
        "map": "map_x",
        "own_team": 1,
        "vehicle_count": 1,
        "players": [{"vehicle_id": 1, "name": "Alpha", "dbid": 5, "team": 1, "tank": "t", "clan": "c", "bot": False, "anonymous": False, "alive": True}],
    }
    payload = mod_protocol.build_battle_start(config, battle)
    assert payload["v"] == 1
    assert payload["type"] == "battle_start"
    assert payload["players"][0]["name"] == "Alpha"
    line = mod_protocol.encode_line(payload)
    assert line.endswith(b"\n")
    assert "Alpha".encode("utf-8") in line


def test_app_state_machine():
    config = mod_config.Config()
    config.DEBUG_DUMP_SPECIMEN = False
    config.HEARTBEAT_INTERVAL = 0.0
    client = RecordingClient()
    application = mod_app.BridgeApp(config, client=client)
    application.start()
    assert [message["type"] for message in client.messages] == ["hello"]
    # 大厅：不应产生对局消息
    BIGWORLD.player_value = None
    fire_last_tick()
    assert [message["type"] for message in client.messages] == ["hello"]
    # 进入战斗：名册到达 → battle_start
    vehicles = {
        100: {"name": "Alpha", "accountDBID": 1001, "team": 1, "vehicleType": SimpleNamespace(type="tank_a")},
        200: {"name": "Bravo", "accountDBID": 1002, "team": 2, "vehicleType": SimpleNamespace(type="tank_b")},
    }
    BIGWORLD.player_value = make_player(make_arena(vehicles))
    fire_last_tick()
    types_seen = [message["type"] for message in client.messages]
    assert types_seen[-1] == "battle_start"
    assert client.messages[-1]["players"][0]["name"] == "Alpha"
    # 心跳（HEARTBEAT_INTERVAL=0）
    fire_last_tick()
    assert [message["type"] for message in client.messages][-1] == "heartbeat"
    # 战斗结束：连续两拍无 arena → battle_end
    BIGWORLD.player_value = None
    fire_last_tick()
    assert [message["type"] for message in client.messages][-1] != "battle_end"
    fire_last_tick()
    assert [message["type"] for message in client.messages][-1] == "battle_end"
    assert application.state_name() == "idle"
    application.stop()
    assert client.closed is True


def test_entry_init_fini():
    entry_path = MOD_CLIENT_DIR / "gui" / "mods" / "mod_wotban_bridge.py"
    spec = importlib.util.spec_from_file_location("mod_wotban_bridge", entry_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    BIGWORLD.player_value = None
    module.init()
    assert module._instance[0] is not None
    module.init()  # 幂等
    module.fini()
    assert module._instance[0] is None
    module.fini()  # 幂等
