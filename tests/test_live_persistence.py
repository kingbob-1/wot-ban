# -*- coding: utf-8 -*-
"""实时对局离线缓存测试（纯标准库，不联网、不写仓库 data/）。

覆盖 task-3 持久化层验收：
1. ``save_last_battle`` / ``load_last_battle`` 往返（含原始名册嵌套结构、ended / end_reason /
   received_at 保留）；schema / saved_at 元信息写入但不混进战局 dict；
2. 白名单裁剪：未知字段 / vehicle_count 丢弃，controller 老口径 ``reason`` 归一为 ``end_reason``；
3. 空 / 非法战局不写盘、不抛异常；
4. 损坏缓存容错：坏 JSON / 非 dict / schema 不符 / schema:true / players 非非空 list 一律 None；
5. 原子写：残留 .tmp 不被当作缓存、save 后 .tmp 消失、写盘失败返回 None 不抛异常；
6. clear 幂等（含缺失目录 / None data_dir / 残留 .tmp）；
7. UTF-8 无 BOM（中文可读），load 容忍手工编辑留下的 BOM。
"""
import json
from pathlib import Path

import pytest

from src.live import persistence

BATTLE = {
    "battle_id": "1494779263765941",
    "map": "费舍尔湾",
    "own_team": 2,
    "players": [
        {"vehicle_id": 1621471, "name": "红名玩家01", "dbid": 1000000003, "team": 2,
         "tank": "E 100", "clan": "HARDY", "bot": False, "anonymous": False, "alive": True},
        {"vehicle_id": 1621472, "name": "干净玩家02", "dbid": 7048614299, "team": 1,
         "tank": "Object 705A", "clan": "T02", "bot": False, "anonymous": False, "alive": True},
    ],
    "ended": False,
    "received_at": 1790000000.0,
}


def cache_file(data_dir) -> Path:
    return Path(data_dir) / persistence.DEFAULT_FILE_NAME


def read_record(data_dir) -> dict:
    return json.loads(cache_file(data_dir).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 1) 常量 / 往返
def test_schema_constants():
    """缓存契约常量：schema=1、文件名 live_last_battle.json（文档/审计口径依赖）。"""
    assert persistence.SCHEMA_VERSION == 1
    assert persistence.DEFAULT_FILE_NAME == "live_last_battle.json"


def test_save_load_roundtrip_keeps_roster_and_ended_fields(tmp_path):
    """save → load 往返：名册嵌套原样保留、ended/end_reason/received_at 保留，元信息不混入。"""
    battle = dict(BATTLE)
    battle.update({"ended": True, "end_reason": "arena_gone"})
    path = persistence.save_last_battle(tmp_path, battle)
    assert isinstance(path, Path), path
    assert path == cache_file(tmp_path)
    assert path.is_file()

    loaded = persistence.load_last_battle(tmp_path)
    assert loaded is not None
    assert loaded["battle_id"] == battle["battle_id"]
    assert loaded["map"] == "费舍尔湾"
    assert loaded["own_team"] == 2
    assert loaded["players"] == battle["players"], "原始名册必须逐字段保留"
    assert loaded["ended"] is True
    assert loaded["end_reason"] == "arena_gone"
    assert loaded["received_at"] == 1790000000.0
    # schema / saved_at 是文件元信息，不进入战局 dict
    assert "schema" not in loaded and "saved_at" not in loaded

    record = read_record(tmp_path)
    assert record["schema"] == 1
    assert isinstance(record["saved_at"], str) and "T" in record["saved_at"]


def test_save_latest_battle_overwrites_previous(tmp_path):
    """再次收到新一局：缓存覆盖为最新一局（load 只返回最近一次）。"""
    first = dict(BATTLE, battle_id="old-1")
    second = dict(BATTLE, battle_id="new-2", map="拉斯威利")
    assert persistence.save_last_battle(tmp_path, first) is not None
    assert persistence.save_last_battle(tmp_path, second) is not None
    loaded = persistence.load_last_battle(tmp_path)
    assert loaded is not None and loaded["battle_id"] == "new-2"
    assert loaded["map"] == "拉斯威利"


# ---------------------------------------------------------------- 2) 白名单
def test_save_strips_unknown_fields_and_maps_reason_to_end_reason(tmp_path):
    """白名单：vehicle_count / 未知字段不落盘；battle_ended 老口径 reason → end_reason。"""
    battle = dict(BATTLE)
    battle.update({
        "vehicle_count": len(BATTLE["players"]),   # 派生字段
        "unknown_field": {"evil": True},           # 未知字段
        "reason": "arena_gone",                    # controller battle_ended 老口径
    })
    path = persistence.save_last_battle(tmp_path, battle)
    assert path is not None
    record = read_record(tmp_path)
    assert set(record) == {
        "schema", "saved_at", "battle_id", "map", "own_team", "players",
        "ended", "end_reason", "received_at",
    }, sorted(record)
    assert record["end_reason"] == "arena_gone"
    assert "vehicle_count" not in record and "unknown_field" not in record and "reason" not in record


def test_load_drops_unknown_file_fields(tmp_path):
    """载入侧同样只取白名单：被手改/未来版本写入的未知字段不进页面。"""
    record = dict(BATTLE)
    record.update({"schema": 1, "saved_at": "2026-11-28T00:00:00+08:00",
                   "vehicle_count": 2, "evil_field": "x", "reason": "old"})
    cache_file(tmp_path).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    loaded = persistence.load_last_battle(tmp_path)
    assert loaded is not None
    for key in ("schema", "saved_at", "vehicle_count", "evil_field", "reason"):
        assert key not in loaded, key
    assert loaded["battle_id"] == BATTLE["battle_id"]


# ---------------------------------------------------------------- 3) 空 / 非法战局
@pytest.mark.parametrize("battle", [
    None,
    {},
    {"battle_id": "only-id"},
    {"players": []},
    {"players": None},
    {"players": "not-a-list"},
    {"players": {}},
])
def test_save_rejects_empty_or_invalid_battle(tmp_path, battle):
    """空 / 无 players 名册 / players 非 list 的战局不写盘且不抛异常。"""
    assert persistence.save_last_battle(tmp_path, battle) is None
    assert not cache_file(tmp_path).exists()


@pytest.mark.parametrize("data_dir", [None, "", "   "])
def test_save_without_data_dir_returns_none(data_dir):
    """data_dir 为空 ⇒ 不持久化（不同步报错），返回 None。"""
    assert persistence.save_last_battle(data_dir, BATTLE) is None
    assert persistence.load_last_battle(data_dir) is None


# ---------------------------------------------------------------- 4) 损坏容错
@pytest.mark.parametrize("raw", [
    "{broken",
    "[]",
    "null",
    '"text"',
    json.dumps({"schema": 2, "players": BATTLE["players"]}),
    json.dumps({"schema": True, "players": BATTLE["players"]}),
    json.dumps({"schema": 1, "players": "bad"}),
    json.dumps({"schema": 1, "players": []}),
    json.dumps({"schema": 1, "battle_id": "x"}),
])
def test_load_corrupt_cache_returns_none(tmp_path, raw):
    """损坏 / schema 不符 / 名册非法的缓存文件：返回 None，不抛异常（页面按空态处理）。"""
    cache_file(tmp_path).write_text(raw, encoding="utf-8")
    assert persistence.load_last_battle(tmp_path) is None


def test_load_missing_file_or_dir_returns_none(tmp_path):
    """缺文件 / 目录不存在：load 返回 None（首次启动的常态路径）。"""
    assert persistence.load_last_battle(tmp_path) is None
    assert persistence.load_last_battle(tmp_path / "no-such-dir") is None


# ---------------------------------------------------------------- 5) 原子写
def test_stale_tmp_is_ignored_and_replaced_by_atomic_save(tmp_path):
    """残留 .tmp 不参与读取；下一次 save 用原子写替换目标并清掉 .tmp。"""
    target = cache_file(tmp_path)
    stale = target.with_name(target.name + ".tmp")
    stale.write_text('{"schema": 1, "battle_id": "stale"', encoding="utf-8")
    assert persistence.load_last_battle(tmp_path) is None, "残留 .tmp 不得被当作缓存"
    path = persistence.save_last_battle(tmp_path, BATTLE)
    assert path is not None and path.is_file()
    assert not stale.exists(), "原子写完成后不得残留 .tmp"
    loaded = persistence.load_last_battle(tmp_path)
    assert loaded is not None and loaded["battle_id"] == BATTLE["battle_id"]


def test_save_failure_returns_none_without_raising(tmp_path):
    """写盘失败（data_dir 被同名文件占住 ⇒ mkdir 失败）：返回 None，不抛异常。"""
    blocker = tmp_path / "blocked"
    blocker.write_text("not a directory", encoding="utf-8")
    assert persistence.save_last_battle(blocker, BATTLE) is None


# ---------------------------------------------------------------- 6) clear
def test_clear_is_idempotent_and_removes_stale_tmp(tmp_path):
    """clear：已存在则删除，不存在 / 目录不存在 / data_dir None 均不抛异常。"""
    assert persistence.save_last_battle(tmp_path, BATTLE) is not None
    target = cache_file(tmp_path)
    stale = target.with_name(target.name + ".tmp")
    stale.write_text("{broken", encoding="utf-8")

    persistence.clear_last_battle(tmp_path)
    assert not target.exists() and not stale.exists()
    persistence.clear_last_battle(tmp_path)  # 幂等：第二次不抛
    persistence.clear_last_battle(tmp_path / "no-such-dir")
    persistence.clear_last_battle(None)
    assert persistence.load_last_battle(tmp_path) is None


# ---------------------------------------------------------------- 7) 编码
def test_save_utf8_without_bom_and_chinese_readable(tmp_path):
    """落盘 UTF-8 无 BOM、中文不转义（人工排查可读）；load 能读回。"""
    path = persistence.save_last_battle(tmp_path, BATTLE)
    assert path is not None
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "缓存文件不得带 BOM"
    assert "费舍尔湾".encode("utf-8") in raw, "中文应直出（ensure_ascii=False）"
    assert json.loads(raw.decode("utf-8"))["battle_id"] == BATTLE["battle_id"]
    assert persistence.load_last_battle(tmp_path)["map"] == "费舍尔湾"


def test_load_tolerates_utf8_bom(tmp_path):
    """手工编辑留下 BOM 时仍能读取（写盘侧无 BOM，读取侧容错）。"""
    record = dict(BATTLE, schema=1, saved_at="2026-11-28T00:00:00+08:00")
    payload = json.dumps(record, ensure_ascii=False).encode("utf-8")
    cache_file(tmp_path).write_bytes(b"\xef\xbb\xbf" + payload)
    loaded = persistence.load_last_battle(tmp_path)
    assert loaded is not None and loaded["battle_id"] == BATTLE["battle_id"]
