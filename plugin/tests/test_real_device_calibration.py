# -*- coding: utf-8 -*-
"""真机校准回归测试（fixture 来自 2026-11-27 用户真机日志，昵称/军团/accountDBID 已脱敏）。

accountDBID 已替换为合成 ID（1000000001–1000000005，保持 long/非 0 类型与回归语义），
不包含任何真实账号 ID。

覆盖 task-19 三个问题的回归判据：
1) tank 必须是可读字符串，绝不出现 `<... object at 0x...>`；
2) fakeName 非空 ≠ 匿名；有 accountDBID 的普通玩家必须 anonymous=False；
3) 日志策略/指引（客户端写 game.log）—— 由文档断言 + fixture 记录，不依赖游戏。
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "real_device_20261127"
SPECIMEN_PATH = FIXTURE_DIR / "vehicle_specimen.json"
EXCERPT_PATH = FIXTURE_DIR / "specimen_excerpt_sanitized.txt"


def load_fixture_module():
    path = FIXTURE_DIR / "real_vehicle_types.py"
    spec = importlib.util.spec_from_file_location("real_vehicle_types", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


REAL_TYPES = load_fixture_module()


@pytest.fixture(scope="module")
def specimen():
    return json.loads(SPECIMEN_PATH.read_text(encoding="utf-8"))


def make_arena(vehicles, own_team=2, arena_unique_id="1494779263765940"):
    return SimpleNamespace(
        vehicles=vehicles,
        players={},
        arenaUniqueID=arena_unique_id,
        arenaType=SimpleNamespace(name="费舍尔湾"),
    )


def make_player(arena, own_vehicle_id=1621459, team=2):
    return SimpleNamespace(arena=arena, team=team, playerVehicleID=own_vehicle_id)


def make_vinfo(entry, user_string="E 100", internal_name="G56_E_100"):
    """按真机 SPECIMEN 字段结构构造 vinfo dict。"""
    return {
        "name": entry["name"],
        "fakeName": entry["fakeName"],
        "accountDBID": entry["accountDBID"],
        "team": entry["team"],
        "clanAbbrev": entry["clanAbbrev"],
        "isAlive": entry["isAlive"],
        "botDisplayStatus": 0,
        "vehicleType": REAL_TYPES.make_vehicle_descriptor(user_string, internal_name),
    }


def test_real_specimen_fixture_shape(specimen):
    """fixture 必须忠实保留真机证据的关键事实。"""
    assert specimen["observed_buggy_report"]["anonymous_count"] == 30
    assert "VehicleType object" in specimen["observed_buggy_report"]["tank_repr_sample"]
    assert specimen["vehicles_count"] == 30
    for entry in specimen["vehicles"]:
        assert entry["fakeName_equals_name"] is True
        assert entry["accountDBID"] > 0
        assert entry["accountDBID_type"] == "long"
        assert "VehicleDescriptor object" in entry["vehicleType_repr"]
        assert entry["bot_field_present"] is False
        assert entry["player_field_present"] is False
    excerpt = EXCERPT_PATH.read_text(encoding="utf-8")
    assert "field fakeName" in excerpt
    assert "field vehicleType = <items.vehicles.VehicleDescriptor object" in excerpt
    assert "field bot = u'<absent>'" in excerpt


def test_tank_readable_and_not_object_repr(specimen):
    from wotban_bridge import roster

    vehicles = {}
    for index, entry in enumerate(specimen["vehicles"], start=1):
        vehicles[entry["vehicle_id"]] = make_vinfo(entry, user_string="坦克%d" % index, internal_name="G56_E_100")
    battle = roster.extract_battle(make_player(make_arena(vehicles)))
    assert battle is not None
    tanks = [player["tank"] for player in battle["players"]]
    assert tanks == ["坦克1", "坦克2"]
    for tank in tanks:
        assert "object at 0x" not in tank
        assert not tank.startswith("<")


def test_tank_internal_name_fallback(specimen):
    from wotban_bridge import roster

    entry = specimen["vehicles"][0]
    vinfo = make_vinfo(entry, user_string="", internal_name="G56_E_100")
    battle = roster.extract_battle(make_player(make_arena({entry["vehicle_id"]: vinfo})))
    assert battle["players"][0]["tank"] == "G56_E_100"


def test_tank_unknown_object_is_empty_not_repr(specimen):
    from wotban_bridge import roster

    entry = specimen["vehicles"][0]
    vinfo = make_vinfo(entry)
    vinfo["vehicleType"] = object()  # 完全未知对象：只允许保守空串
    battle = roster.extract_battle(make_player(make_arena({entry["vehicle_id"]: vinfo})))
    tank = battle["players"][0]["tank"]
    assert tank == ""
    assert "object at 0x" not in tank


def test_tank_legacy_string_shape_still_works():
    """老式/其他版本若 vehicleType 可直接拿到字符串，也应保留可用。"""
    from wotban_bridge import roster

    vinfo = {
        "name": "玩家甲",
        "fakeName": "玩家甲",
        "accountDBID": 1000000001,
        "team": 1,
        "vehicleType": SimpleNamespace(type="germany:G177_E65_Zwilling"),
    }
    battle = roster.extract_battle(make_player(make_arena({100: vinfo})))
    assert battle["players"][0]["tank"] == "germany:G177_E65_Zwilling"


def test_fake_name_mirror_is_not_anonymous(specimen):
    """真机 bug 回归：普通玩家 fakeName == name 且 accountDBID>0 → 非匿名。"""
    from wotban_bridge import roster

    vehicles = {entry["vehicle_id"]: make_vinfo(entry) for entry in specimen["vehicles"]}
    battle = roster.extract_battle(make_player(make_arena(vehicles)))
    assert battle is not None
    for player in battle["players"]:
        assert player["anonymous"] is False
        assert player["bot"] is False
    count_anonymous = sum(1 for player in battle["players"] if player["anonymous"])
    assert count_anonymous == 0


def test_identity_semantics_bot_and_unknown_dbid():
    from wotban_bridge import roster

    vehicles = {
        1: {"name": ":bot_001:", "fakeName": ":bot_001:", "accountDBID": 0, "team": 1},
        2: {"name": "无ID玩家", "fakeName": "无ID玩家", "accountDBID": 0, "team": 2},
    }
    battle = roster.extract_battle(make_player(make_arena(vehicles)))
    by_name = {player["name"]: player for player in battle["players"]}
    assert by_name[":bot_001:"]["bot"] is True
    assert by_name[":bot_001:"]["anonymous"] is False
    assert by_name["无ID玩家"]["bot"] is False
    assert by_name["无ID玩家"]["anonymous"] is True


def test_specimen_v2_contains_calibration_fields(specimen):
    from wotban_bridge import roster

    vehicles = {entry["vehicle_id"]: make_vinfo(entry) for entry in specimen["vehicles"]}
    lines = roster.dump_specimen(make_player(make_arena(vehicles)))
    text = "\n".join(lines)
    assert "vehicleType_chain_begin" in text
    assert "vehicleType_chain_end" in text
    assert "tank_readable=" in text
    assert "equals_name=True" in text
    assert "accountDBID" in text and "botDisplayStatus" in text
    assert "identity_guess:" in text


def test_bridge_rejects_object_repr_from_old_mod():
    """接收端兼容：即使旧版 0.1.0 mod 发来对象 repr，报告里也不得出现。"""
    import json as json_module

    from bridge import protocol

    raw = json_module.dumps(
        {
            "v": 1,
            "type": "battle_start",
            "battle_id": "b-1",
            "map": "费舍尔湾",
            "own_team": 2,
            "players": [
                {
                    "vehicle_id": 1,
                    "name": "<items.vehicles.Player object at 0x1234>",
                    "dbid": 1000000003,
                    "team": 1,
                    "tank": "<items.vehicles.VehicleType object at 0x0000000164A27C78>",
                    "clan": "军团甲",
                }
            ],
        }
    ).encode("utf-8")
    message = protocol.decode_message(raw)
    player = message["players"][0]
    assert player["tank"] == ""
    assert player["name"] == ""
    assert player["clan"] == "军团甲"


def test_lookup_safe_text_rejects_repr():
    from bridge.lookup import _safe_text

    assert _safe_text("<items.vehicles.VehicleType object at 0x0000000164A27C78>") == ""
    assert _safe_text("E 100") == "E 100"


def test_mod_version_is_0_1_1():
    from wotban_bridge import config

    assert config.Config().MOD_VERSION == "0.1.1"
