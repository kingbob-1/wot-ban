# -*- coding: utf-8 -*-
"""「对局中」页左右双队改版 · 测试夹具（QA task-3 新增）。

提供
----
1. **30 人真实协议名册**（15v15，``own_team`` 故意 = 2，敌我交替排列）：验证「左侧固定我方」
   与游戏内红绿无关；混合命中：我方红标 1 + 黄标 2（含本人）+ 敌方红标 1 + 黄标 1，
   另有匿名玩家 / 机器人各 1，其余干净；车型真实坦克代码、军团真实 TAG 格式。
2. ``MatchedPlayer`` 同构匹配结果工厂（与 ``AppService.match_live_roster`` 输出同构）。
3. fake controller（``QObject`` 三信号，同 ``LiveBattleController`` 契约）。
4. fake service：``make_stub_service``（轻量纯 stub，页面级测试用）/ ``make_fake_service``
   （真实 ``AppService(mock=True)`` + 注入，主窗口级测试用）；``current_environment``
   的 account_id / account_name 可注入，用于本人识别三级降级。
5. 复用型 Qt helpers：``make_page`` / ``make_window`` / ``push_battle_and_wait`` /
   ``settle`` / ``wait_until`` / ``close_page`` / ``close_window``。

纪律：只读 wot-ban 代码；不启动游戏、不占真实 39301 端口、不写游戏目录。
期望值（``EXPECTED`` / ``EXPECTED_COLUMN_TITLES`` / ``expected_side_order``）在本文件
独立固化，不从被测实现 import，避免「期望与实现同源」的恒真判据。
"""
from __future__ import annotations

import os
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtCore import QObject, Signal  # noqa: E402

from src import models  # noqa: E402

AUTO = object()  # 「按本人身份自动取值」哨兵（区别于显式 None / ""）

# =============================================================== 名册常量
OWN_TEAM = 2          # 故意取 2：验证「左侧固定我方」与游戏内红绿（1/2）无关
ENEMY_TEAM = 1
PLAYER_COUNT = 30
TEAM_SIZE = 15
SELF_INDEX = 21
BATTLE_ID = "1494779263765941"
MAP_NAME = "费舍尔湾"

EXPECTED_COLUMN_TITLES = ["昵称", "车型", "军团缩写", "封禁次数", "最近封禁日期", "原因", "时长"]

DBID_BASE = 7048614300
VEHICLE_ID_BASE = 1621471

TANK_CODES = [
    "germany:G177_E65_Zwilling",
    "ussr:R158_Object_705A",
    "usa:A100_T95E6",
    "china:Ch41_WZ_111_5A",
    "france:F73_AMX_13_105",
    "uk:GB75_Centurion_Mk7",
    "japan:J28_O_I",
    "ussr:R45_IS_7",
    "germany:G56_E_100",
    "germany:G42_Maus",
    "germany:G55_Pz_Kpfw_55",
    "japan:J20_Type_2605",
]
CLAN_TAGS = ["HARDY", "☆PLA☆", "T-34", "KGB-1", "=WTB=", "WN8", "TG-0", "MOW", "SALT", "1TOP"]

# 索引 0..29 固定；奇数索引 = 我方 team=2，偶数索引 = 敌方 team=1（敌我交替）。
_ROSTER_SPEC: List[Dict[str, Any]] = [
    {"name": "复仇-沃尔特", "team": ENEMY_TEAM},
    {"name": "Shadow_Knife", "team": OWN_TEAM},
    {"name": "Sky_Raider", "team": ENEMY_TEAM},
    {"name": "铁血战狼", "team": OWN_TEAM},
    {"name": "沉默的羔羊", "team": ENEMY_TEAM},
    {"name": "PVP_老六", "team": OWN_TEAM},                 # 5 我方红标（ID 确认 2 条）
    {"name": "☆战狼☆", "team": ENEMY_TEAM},
    {"name": "NoobMaster69", "team": OWN_TEAM},
    {"name": "荒原狼", "team": ENEMY_TEAM},                  # 8 敌方红标（ID 确认 2 条）
    {"name": "钢铁洪流", "team": OWN_TEAM},
    {"name": "一只小菜鸟", "team": ENEMY_TEAM},
    {"name": "E-100之神", "team": OWN_TEAM},
    {"name": "夜战之王", "team": ENEMY_TEAM},
    {"name": "丛林猎手", "team": OWN_TEAM},                  # 13 我方黄标（昵称匹配）
    {"name": "Aquila_77", "team": ENEMY_TEAM},
    {"name": "雷霆万钧", "team": OWN_TEAM},
    {"name": ":bot_001:", "team": ENEMY_TEAM, "bot": True, "dbid": 0},
    {"name": "八百里开外", "team": OWN_TEAM},
    {"name": "ColdSteel", "team": ENEMY_TEAM},               # 18 敌方黄标（昵称匹配）
    {"name": "Desert_Fox", "team": OWN_TEAM},
    {"name": "萌新请指教", "team": ENEMY_TEAM},
    {"name": "爱睡觉的猫", "team": OWN_TEAM},                 # 21 本人（黄标、ID 确认）
    {"name": "重装推进", "team": ENEMY_TEAM},
    {"name": "Vlad_2024", "team": OWN_TEAM},
    {"name": "The_Watcher", "team": ENEMY_TEAM},
    {"name": "冰封之心", "team": OWN_TEAM},
    {"name": "NotSoPro", "team": ENEMY_TEAM},
    {"name": ":匿名玩家:", "team": OWN_TEAM, "anonymous": True, "dbid": 0},
    {"name": "Rookie_One", "team": ENEMY_TEAM},
    {"name": "这是一个非常非常长的玩家昵称", "team": OWN_TEAM},
]

BAN_SPEC: Dict[int, Tuple[str, str, int]] = {
    5: (models.LEVEL_RED, models.MATCH_TYPE_ID, 2),
    21: (models.LEVEL_YELLOW, models.MATCH_TYPE_ID, 1),
    13: (models.LEVEL_YELLOW, models.MATCH_TYPE_NICKNAME, 1),
    8: (models.LEVEL_RED, models.MATCH_TYPE_ID, 2),
    18: (models.LEVEL_YELLOW, models.MATCH_TYPE_NICKNAME, 1),
}

_BAN_RECORD_SPEC: Dict[int, List[Dict[str, str]]] = {
    5: [
        {"batch_day": "2026-11-06", "reason": "违规使用脚本", "duration": "永久"},
        {"batch_day": "2026-08-19", "reason": "使用非法插件", "duration": "30天"},
    ],
    21: [{"batch_day": "2026-11-06", "reason": "违规使用脚本", "duration": "永久"}],
    13: [{"batch_day": "2026-10-21", "reason": "使用非法插件", "duration": "7天"}],
    8: [
        {"batch_day": "2026-11-06", "reason": "违规使用外挂", "duration": "永久"},
        {"batch_day": "2026-09-10", "reason": "违规使用脚本", "duration": "永久"},
    ],
    18: [{"batch_day": "2026-06-12", "reason": "挂机", "duration": "15天"}],
}


def _raw_player_from_spec(index: int, spec: Dict[str, Any]) -> Dict[str, Any]:
    dbid = spec.get("dbid", DBID_BASE + index)
    clan = "" if spec.get("bot") or spec.get("anonymous") else CLAN_TAGS[index % len(CLAN_TAGS)]
    return {
        "vehicle_id": VEHICLE_ID_BASE + index,
        "name": spec["name"],
        "dbid": dbid,
        "team": int(spec["team"]),
        "tank": TANK_CODES[index % len(TANK_CODES)],
        "clan": clan,
        "bot": bool(spec.get("bot", False)),
        "anonymous": bool(spec.get("anonymous", False)),
        "alive": True,
    }


def build_raw_players() -> List[Dict[str, Any]]:
    """30 人协议名册（每次返回独立 dict，可安全改 team / dbid 造降级场景）。"""
    return [_raw_player_from_spec(index, spec) for index, spec in enumerate(_ROSTER_SPEC)]


RAW_PLAYERS: List[Dict[str, Any]] = build_raw_players()
SELF_NAME = str(RAW_PLAYERS[SELF_INDEX]["name"])
SELF_DBID = int(RAW_PLAYERS[SELF_INDEX]["dbid"])

EXPECTED: Dict[str, Any] = {
    "total": PLAYER_COUNT,
    "own_team": OWN_TEAM,
    "own_rows": TEAM_SIZE,
    "enemy_rows": TEAM_SIZE,
    "hits": 5,
    "id_hits": 3,
    "nickname_hits": 2,
    "red": 2,
    "yellow": 3,
    "own_hits": 3,
    "enemy_hits": 2,
    "own_red": 1,
    "own_yellow": 2,
    "enemy_red": 1,
    "enemy_yellow": 1,
    "self_name": SELF_NAME,
    "self_dbid": SELF_DBID,
}


# =============================================================== 匹配结果工厂
def make_record(batch_day: str, nickname: str, reason: str = "违规使用脚本",
                duration: str = "永久", wgid: Optional[int] = None) -> Any:
    """造一条 ``models.BanRecord``（与名单库同构）。"""
    return models.BanRecord(
        batch_day=batch_day,
        nickname=nickname,
        source_type=models.SOURCE_TYPE_CSV,
        reason=reason,
        duration=duration,
        wgid=wgid,
        source_url="https://profile.wg.360.cn/wstop/down?day=%s" % batch_day,
    )


def build_matches(raw_players: Optional[List[Dict[str, Any]]] = None) -> List[Any]:
    """按名册造 ``list[models.MatchedPlayer]``（与 ``match_live_roster`` 输出同构）。"""
    source = RAW_PLAYERS if raw_players is None else raw_players
    index_by_name = {str(item["name"]): index for index, item in enumerate(RAW_PLAYERS)}
    rows: List[Any] = []
    for raw in source:
        name = str(raw.get("name") or "（未知玩家）")
        dbid_value = raw.get("dbid")
        try:
            dbid = int(dbid_value) if dbid_value else None
        except (TypeError, ValueError):
            dbid = None
        row = models.MatchedPlayer(
            nickname=name,
            dbid=dbid,
            clan_abbrev=str(raw.get("clan") or "") or None,
            team=int(raw["team"]) if raw.get("team") is not None else None,
            tank=str(raw.get("tank") or "") or None,
        )
        index = index_by_name.get(name)
        if index is not None and index in BAN_SPEC:
            level, match_type, _count = BAN_SPEC[index]
            records = [
                make_record(item["batch_day"], name, item["reason"], item["duration"],
                            wgid=(dbid if match_type == models.MATCH_TYPE_ID else None))
                for item in _BAN_RECORD_SPEC.get(index, [])
            ]
            row.records = records
            row.match_type = match_type
            row.ban_count = len(records)
            row.latest_ban_day = records[0].batch_day if records else None
            row.level = level
        rows.append(row)
    return rows


def match_map(matches: Optional[List[Any]] = None) -> Dict[str, Any]:
    return {str(item.nickname): item for item in
            (matches if matches is not None else build_matches())}


def hit_matches(matches: Optional[List[Any]] = None) -> List[Any]:
    return [item for item in (matches if matches is not None else build_matches())
            if getattr(item, "is_hit", False)]


def player_by_level(matches: Optional[List[Any]], level: str,
                    team: Optional[int] = None) -> Optional[Any]:
    """按命中档位（red/yellow）+ 队伍取第一个玩家。"""
    for item in (matches if matches is not None else build_matches()):
        if getattr(item, "level", "") != level:
            continue
        if team is not None and getattr(item, "team", None) != team:
            continue
        return item
    return None


def split_matches(matches: Optional[List[Any]] = None,
                  own_team: int = OWN_TEAM) -> Tuple[List[Any], List[Any]]:
    """按 own_team 拆左右（独立实现，不调用被测 split_sides）。"""
    rows = matches if matches is not None else build_matches()
    own = [item for item in rows if getattr(item, "team", None) == own_team]
    enemy = [item for item in rows if getattr(item, "team", None) != own_team]
    return own, enemy


def expected_side_order(players: Iterable[Any]) -> List[str]:
    """默认排序期望（独立重写 recon §2.6）：封禁次数↓ → 最近封禁日期↓ → 昵称↑。"""

    def sort_key(item: Any) -> Tuple[int, int, str]:
        count = int(getattr(item, "ban_count", 0) or 0)
        latest = str(getattr(item, "latest_ban_day", "") or "")
        date_rank = -int(latest.replace("-", "") or 0)
        nickname = unicodedata.normalize("NFKC", str(getattr(item, "nickname", "") or ""))
        return (-count, date_rank, nickname.strip().casefold())

    return [str(getattr(item, "nickname", "")) for item in sorted(list(players), key=sort_key)]


# =============================================================== battle / 环境
def make_battle(players: Optional[List[Dict[str, Any]]] = None,
                own_team: Optional[int] = OWN_TEAM,
                battle_id: str = BATTLE_ID,
                map_name: str = MAP_NAME,
                ended: bool = False,
                **overrides: Any) -> Dict[str, Any]:
    """造一局 ``battle_started`` 负载（controller 契约 dict）。"""
    payload: Dict[str, Any] = {
        "battle_id": battle_id,
        "map": map_name,
        "own_team": own_team,
        "vehicle_count": len(players) if players is not None else PLAYER_COUNT,
        "players": [dict(item) for item in (players if players is not None else RAW_PLAYERS)],
        "ended": bool(ended),
    }
    payload.update(overrides)
    return payload


def raw_players_without_team() -> List[Dict[str, Any]]:
    """名册全缺队伍字段（team=0）的降级场景。"""
    players = build_raw_players()
    for item in players:
        item["team"] = 0
    return players


def make_environment(account_id: Any = AUTO, account_name: Any = AUTO,
                     detected: bool = True) -> Any:
    """造 ``EnvironmentInfo``：默认本人；``account_id=None, account_name=""`` = 探测失败。"""
    from src.app.service import EnvironmentInfo

    resolved_id = SELF_DBID if account_id is AUTO else account_id
    resolved_name = SELF_NAME if account_name is AUTO else account_name
    return EnvironmentInfo(
        game_dir=r"F:\World_of_Tanks_CN",
        replay_dir=r"F:\World_of_Tanks_CN\replays",
        account_id=resolved_id,
        account_name=resolved_name,
        detected=bool(detected),
        account_source="录像 meta 校准",
    )


def make_no_identity_environment() -> Any:
    return make_environment(account_id=None, account_name="", detected=False)


# =============================================================== fake controller
class FakeController(QObject):
    """模拟 ``LiveBattleController``：三信号 + start/stop/is_running/latest_battle（不绑端口）。"""

    battle_started = Signal(dict)
    battle_ended = Signal(dict)
    status_changed = Signal(str)

    def __init__(self, start_result: bool = True, error_text: str = "",
                 port: int = 39301) -> None:
        super().__init__()
        self.start_result = bool(start_result)
        self.error_text = str(error_text or "")
        self.start_calls: List[int] = []
        self.stop_calls = 0
        self.running = False
        self.port = int(port or 39301)
        self._latest: Optional[Dict[str, Any]] = None

    def start(self, port: Optional[int] = None) -> bool:
        self.start_calls.append(int(port or 39301))
        if not self.start_result:
            self.running = False
            message = self.error_text or (
                "端口 %d 已被占用（可能工具已在运行）" % self.start_calls[-1])
            self.status_changed.emit("error:%s" % message)
            return False
        self.running = True
        self.port = int(port or 39301)
        self.status_changed.emit("listening:%d" % self.port)
        return True

    def stop(self) -> None:
        self.stop_calls += 1
        self.running = False
        self.status_changed.emit("stopped")

    def is_running(self) -> bool:
        return bool(self.running)

    def latest_battle(self) -> Optional[Dict[str, Any]]:
        return dict(self._latest) if self._latest else None

    def push_battle_started(self, payload: Optional[Dict[str, Any]] = None) -> None:
        self._latest = dict(payload if payload is not None else make_battle())
        self.battle_started.emit(dict(self._latest))

    def push_battle_ended(self, payload: Optional[Dict[str, Any]] = None) -> None:
        self.battle_ended.emit(dict(payload or {"battle_id": BATTLE_ID,
                                                "reason": "arena_gone"}))

    def push_status(self, text: str) -> None:
        self.status_changed.emit(str(text))


def make_fake_controller(start_result: bool = True, error_text: str = "") -> FakeController:
    return FakeController(start_result=start_result, error_text=error_text)


# =============================================================== fake service
class StubService:
    """纯 stub 业务门面（不构造 AppService；页面级测试用，快）。"""

    def __init__(self, matches: Optional[List[Any]] = None,
                 environment: Any = None,
                 with_matcher: bool = True) -> None:
        self.cfg = None
        self._rows = list(matches if matches is not None else build_matches())
        self.environment = environment if environment is not None else make_environment()
        self.match_calls: List[Any] = []
        self.current_calls = 0
        self.match_live_roster = self._match if with_matcher else None

    def _match(self, players: Any) -> List[Any]:
        self.match_calls.append(list(players or []))
        by_name = {str(item.nickname): item for item in self._rows}
        result = []
        for raw in players or []:
            name = raw.get("name") if isinstance(raw, dict) else getattr(raw, "nickname", None)
            result.append(by_name.get(str(name))
                          or models.MatchedPlayer(nickname=str(name or "（未知玩家）")))
        return result

    def current_environment(self) -> Any:
        self.current_calls += 1
        return self.environment

    def dispose(self) -> None:
        return None


def make_stub_service(matches: Optional[List[Any]] = None,
                      environment: Any = AUTO,
                      with_matcher: bool = True) -> StubService:
    env = environment if environment is not AUTO else make_environment()
    return StubService(matches=matches, environment=env, with_matcher=with_matcher)


def make_fake_service(matches: Optional[List[Any]] = None,
                      environment: Any = AUTO,
                      account_id: Any = AUTO,
                      account_name: Any = AUTO,
                      with_matcher: bool = True) -> Any:
    """真实 ``AppService(mock=True)`` + 注入 ``match_live_roster`` / ``current_environment``。"""
    from src.app.service import AppService
    from src.config import load_config

    rows = list(matches if matches is not None else build_matches())
    by_name = {str(item.nickname): item for item in rows}
    resolved_environment = (
        environment if environment is not AUTO
        else make_environment(account_id=account_id, account_name=account_name))

    def default_match(players: Any) -> List[Any]:
        result = []
        for raw in players or []:
            if isinstance(raw, dict):
                name = raw.get("name")
                dbid = raw.get("dbid")
                team = raw.get("team")
                tank = raw.get("tank")
                clan = raw.get("clan")
            else:
                name = getattr(raw, "nickname", None)
                dbid = getattr(raw, "dbid", None)
                team = getattr(raw, "team", None)
                tank = getattr(raw, "tank", None)
                clan = getattr(raw, "clan_abbrev", None)
            row = by_name.get(str(name))
            if row is None:
                row = models.MatchedPlayer(nickname=str(name or "（未知玩家）"),
                                           dbid=dbid, team=team, tank=tank,
                                           clan_abbrev=clan)
            result.append(row)
        return result

    service = AppService(cfg=load_config(), mock=True)
    service.match_live_roster = default_match if with_matcher else None
    service.current_environment = lambda: resolved_environment
    service.fake_matches = rows
    service.fake_environment = resolved_environment
    return service


# =============================================================== Qt helpers
def settle(app: Any, rounds: int = 4, delay: float = 0.02) -> None:
    for _ in range(max(1, int(rounds))):
        app.processEvents()
        time.sleep(delay)


def wait_until(app: Any, predicate: Any, timeout_s: float = 20.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return bool(predicate())


def make_page(app: Any, service: Any = None, controller: Any = None,
              width: int = 1920, height: int = 1080) -> Any:
    """构造并显示真实 ``LiveBattlePage``（默认轻量 stub service + fake controller）。"""
    from src.ui.live_battle import LiveBattlePage

    page = LiveBattlePage(
        service=service if service is not None else make_stub_service(),
        controller=controller if controller is not None else make_fake_controller())
    page.resize(int(width), int(height))
    page.show()
    settle(app, 6)
    return page


def make_window(app: Any, service: Any = None, controller: Any = None,
                width: int = 1920, height: int = 1080) -> Tuple[Any, Any]:
    """构造并显示真实 ``MainWindow``（默认真实 AppService(mock=True) + fake controller）。"""
    from src.ui.main_window import MainWindow

    service = service if service is not None else make_fake_service()
    window = MainWindow(service, live_controller=controller
                        if controller is not None else make_fake_controller())
    window.resize(int(width), int(height))
    window.show()
    settle(app, 6)
    return window, service


def push_battle_and_wait(app: Any, page: Any, controller: Any,
                         battle: Optional[Dict[str, Any]] = None,
                         listen: bool = True, timeout_s: float = 25.0) -> bool:
    """启动监听（可选）+ 推送一局名册，等到页面 ``get_matches()`` 非空。"""
    if listen and not bool(getattr(page, "is_listening", lambda: False)()):
        if page.start_listener() is False:
            return False
    controller.push_battle_started(battle if battle is not None else make_battle())
    ok = wait_until(app, lambda: bool(page.get_matches()), timeout_s=timeout_s)
    settle(app, 6)
    return ok


def load_live_battle(app: Any, page: Any, controller: Any,
                     battle: Optional[Dict[str, Any]] = None,
                     expected_rows: int = PLAYER_COUNT,
                     timeout_s: float = 25.0) -> bool:
    """启动监听 + 推一局，并等到左右两块行数都渲染完成（比 get_matches 更严）。"""
    if not push_battle_and_wait(app, page, controller, battle=battle, timeout_s=timeout_s):
        return False
    panel = page.teams_panel
    ok = wait_until(
        app,
        lambda: (panel.own_block.model.rowCount() + panel.enemy_block.model.rowCount())
        >= expected_rows,
        timeout_s=timeout_s)
    settle(app, 8)
    return ok


def close_page(page: Any) -> None:
    from PySide6.QtWidgets import QApplication

    try:
        page.shutdown()
    except Exception:  # noqa: BLE001 - 清理路径不得抛异常
        pass
    try:
        page.close()
        page.deleteLater()
    except Exception:  # noqa: BLE001
        pass
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


def close_window(window: Any, service: Any = None) -> None:
    from PySide6.QtWidgets import QApplication

    try:
        window.shutdown()
    except Exception:  # noqa: BLE001
        pass
    try:
        window.close()
        window.deleteLater()
    except Exception:  # noqa: BLE001
        pass
    if service is not None:
        try:
            service.dispose()
        except Exception:  # noqa: BLE001
            pass
    app = QApplication.instance()
    if app is not None:
        app.processEvents()
