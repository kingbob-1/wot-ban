# -*- coding: utf-8 -*-
"""明细面板两块补全（2026-12-01 批次）：军团档案 + 综合战绩在**三处**共用同一份组件。

覆盖（对齐任务书 任务 1 / 任务 2）
---------------------------------
1. **组件单一来源**：``player_panels.ClanProfileCard`` / ``PlayerStatsCard`` 被
   录像回放（``widgets.PlayerDetailPanel``）、实时对局（``LiveBattlePage.detail_panel``）、
   查昵称（``BanSearchCore.panels_view``）三处复用（同一类，不是复制粘贴的第二份）；
   ``widgets`` 仍重导出旧常量 / 辅助函数（既有 import 路径不变）。
2. **实时对局页**：右侧明细在「封禁记录」下方补上两块（只隐藏没有数据的「当局战绩」）；
   无账号 ID / 军团 ID 时军团卡给「无账号 ID，无法查询军团」而不是卡住；
   综合战绩按昵称查询、点「刷新」才联网、显示缓存时间；对局结束后结果保留。
3. **查昵称页**：搜到人后右侧显示同一份两块；选中哪条结果就显示哪个人的两块
   （同名不同人按行区分）；**一进页面零请求**，选中后自动点查一次综合战绩、
   相邻请求 ≥2 秒、显示缓存时间；查昵称结果没有军团 ID ⇒ 军团卡给中文说明、零请求。
4. **联网编排**（``PlayerPanelQuery``）：单飞（同一时刻一个 worker）、结果归属校验
   （结果不属于当前选中玩家时只写缓存）、默认限流 ≥2 秒、能力缺失时中文降级。
5. **不联网**：全程用替身 service（记录调用 + 返回契约数据），不读本机游戏目录、
   不占 39301 端口、不发任何 HTTP。

弄红法（判据必须能失败，逐条写在各用例 docstring 里）
--------------------------------------------------
- 把三处任一改回自建 ``QFrame`` ⇒ ``test_three_pages_share_same_component_classes`` 红；
- 把实时页两张卡也 ``setVisible(False)`` ⇒ 实时页用例红；
- 改成「查询成功即批量请求全部结果」⇒ ``test_ban_search_page_no_requests_until_selection`` 红；
- 把 ``_throttle`` 删掉（直接请求）⇒ 限流用例红；
- 忽略「结果属于当前玩家」判断 ⇒ ``test_panel_query_result_belongs_to_current_player`` 红。
"""
import os
import sys
import threading
import time
import json
import urllib.error
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
for _path in (str(PROJECT_ROOT), str(TESTS_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import live_team_fixtures as lf  # noqa: E402
from src import models  # noqa: E402
from src.app.service import AppService, PlayerStatsResult  # noqa: E402
from src.config import Config  # noqa: E402
from src.ui import player_panels, theme, widgets  # noqa: E402
from src.ui.ban_search import BanSearchDialog, BanSearchPage  # noqa: E402
from src.ui.live_battle import LiveBattlePage  # noqa: E402
from src.ui.player_panels import (  # noqa: E402
    CLAN_NO_CLAN_HINT,
    CLAN_NO_ID_HINT_LIVE,
    CLAN_NO_ID_HINT_SEARCH,
    PLAYER_PANELS_MIN_REQUEST_INTERVAL_S,
    ClanProfileCard,
    PlayerPanelQuery,
    PlayerPanelsView,
    PlayerStatsCard,
    search_hit_to_player,
)

TARGET_WINDOW_WIDTH = 1920
TARGET_WINDOW_HEIGHT = 1080


# ---------------------------------------------------------------- 通用等待
def wait_until(app, predicate, timeout_s: float = 10.0) -> bool:
    """驱动 Qt 事件循环直到条件成立或超时。"""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return bool(predicate())


def settle(app, rounds: int = 4) -> None:
    """让布局 / 信号处理跑完。"""
    for _ in range(rounds):
        app.processEvents()
        time.sleep(0.02)


@pytest.fixture(scope="session")
def qapp():
    """会话级 QApplication（offscreen），并应用浅色主题基线。"""
    app = QApplication.instance() or QApplication([])
    theme.configure_application(app)
    yield app


@pytest.fixture(autouse=True)
def restore_light_theme(qapp):
    """每个用例后恢复浅色主题，避免污染其它 GUI 测试。"""
    yield
    theme.apply_theme(qapp, theme.THEME_MODE_LIGHT)


# ---------------------------------------------------------------- 造数：契约数据
def make_stats_result(account_id: int = 1000000006, combat_power: float = 5100.0,
                      win_rate: float = 52.5, avg_damage: float = 1234.0,
                      battles: int = 1500,
                      fetched_at: str = "2026-12-01T12:00:00+08:00",
                      update_time: str = "2026-11-30T08:00:00+08:00",
                      message: str = "数据来自偶游盒子 index（最近 1500 场标准局口径，仅供参考、非官方数据）",
                      ) -> PlayerStatsResult:
    """构造 ``PlayerStatsResult``（含缓存时间 / 数据更新时间，零网络）。"""
    stats = models.PlayerStats(
        account_id=int(account_id), source="box_index", fetched_at=fetched_at,
        update_time=update_time, combat_power=combat_power, win_rate=win_rate,
        avg_damage=avg_damage, battles_hint=battles)
    return PlayerStatsResult(stats=stats, available=True, message=message)


def make_clan_profile(clan_id: int = 38954, members: int = 48, hits: int = 3,
                      permanent: int = 1):
    """构造军团档案契约对象（``ClanProfile`` 同构，零网络）。"""
    hit_members = [
        SimpleNamespace(account_id=1000000006, account_name="红名玩家", role_label="队员",
                        ban_count=2, permanent_count=1, latest_ban_day="2026-11-06",
                        match_type=models.MATCH_TYPE_ID),
    ]
    return SimpleNamespace(
        clan_id=int(clan_id), tag="HARDY", name="硬核军团", members_count=int(members),
        hits=int(hits), permanent_hits=int(permanent), hit_members=hit_members,
        fetched_at="2026-12-01T10:00:00+08:00", stale=False, status="ok", error="",
        source="api", matched_by={models.MATCH_TYPE_ID: 1}, message="军团档案（测试替身）",
        ttl_hours=24.0, hit_rate_text="6.3%",
    )


def make_account_clan_none(account_id: int) -> dict:
    """账号→军团反查结果：查了但没军团（官方 clan_id 为空）。"""
    return {
        "account_id": int(account_id), "clan_id": None, "status": "none",
        "fetched_at": "2026-12-01T12:00:00+08:00", "source": "api",
        "message": player_panels.CLAN_NO_CLAN_HINT, "error": "", "ttl_hours": 24.0,
    }


def make_account_clan_found(account_id: int, clan_id: int = 38954) -> dict:
    """账号→军团反查结果：查到军团 ID。"""
    return {
        "account_id": int(account_id), "clan_id": int(clan_id), "status": "ok",
        "fetched_at": "2026-12-01T12:00:00+08:00", "source": "api",
        "message": "已按账号 ID 反查到军团（官方公开账号信息，只读 GET）", "error": "",
        "ttl_hours": 24.0,
    }


def make_hit(nickname: str, wgid, match_mode: str = models.BAN_SEARCH_MODE_EXACT,
             batch_day: str = "2026-11-06") -> models.BanPlayerHit:
    """构造一个昵称分组（名单检索结果）。"""
    record = models.BanRecord(batch_day=batch_day, nickname=nickname, reason="违规使用脚本",
                              duration="永久", wgid=wgid,
                              source_url="https://example.invalid/ban.csv")
    return models.BanPlayerHit(
        nickname=nickname, matched_nickname=nickname, wgid=wgid, record_count=1,
        first_batch_day=batch_day, latest_batch_day=batch_day,
        match_mode=match_mode, records=[record])


# ---------------------------------------------------------------- 替身 service
class PanelServiceStub:
    """明细两块的数据层替身：记录调用、返回契约数据，**绝不联网**。"""

    def __init__(self, matches=None, environment=None, data_dir=None,
                 stats_factory=None, clan_factory=None, resolve_factory=None) -> None:
        self.cfg = None
        self.matches = list(matches or [])
        self.environment = environment if environment is not None else lf.make_environment()
        self._data_dir = Path(data_dir) if data_dir is not None else None
        self.stats_calls: list = []
        self.clan_calls: list = []
        self.resolve_calls: list = []
        self._stats_factory = stats_factory or (
            lambda player, force: make_stats_result(
                account_id=getattr(player, "dbid", None) or 1000000006))
        self._clan_factory = clan_factory or (
            lambda clan_id, force: make_clan_profile(clan_id))
        # 默认「查了但没军团」：与真实官方返回 clan_id=None 的行为一致。
        self._resolve_factory = resolve_factory or (
            lambda account_id, force: make_account_clan_none(account_id))

    # 实时对局页需要的方法
    def data_dir(self):
        return self._data_dir

    def current_environment(self):
        return self.environment

    def match_live_roster(self, players):
        by_name = {str(item.nickname): item for item in self.matches}
        rows = []
        for raw in players or []:
            name = raw.get("name") if isinstance(raw, dict) else getattr(raw, "nickname", None)
            rows.append(by_name.get(str(name)) or models.MatchedPlayer(nickname=str(name)))
        return rows

    # 明细两块
    def get_player_stats(self, player, force: bool = False):
        self.stats_calls.append((player, bool(force), time.monotonic()))
        return self._stats_factory(player, bool(force))

    def get_clan_profile(self, clan_id, force: bool = False):
        self.clan_calls.append((clan_id, bool(force), time.monotonic()))
        return self._clan_factory(clan_id, bool(force))

    def resolve_account_clan(self, account_id, force: bool = False):
        self.resolve_calls.append((account_id, bool(force), time.monotonic()))
        return self._resolve_factory(account_id, bool(force))


class SearchServiceStub:
    """名单检索页替身：``search_bans`` / ``get_data_status`` + 两块卡片数据源。"""

    def __init__(self, players, status=None, stats_factory=None,
                 resolve_factory=None, clan_factory=None) -> None:
        self.players = list(players)
        self.status = status or SimpleNamespace(available=True, record_count=322806,
                                                batch_count=114)
        self.search_calls: list = []
        self.stats_calls: list = []
        self.clan_calls: list = []
        self.resolve_calls: list = []
        self._stats_factory = stats_factory or (
            lambda player, force: make_stats_result(
                account_id=int(getattr(player, "dbid", 0) or 0),
                combat_power=float(int(getattr(player, "dbid", 0) or 0) % 9000) + 100.0))
        self._resolve_factory = resolve_factory or (
            lambda account_id, force: make_account_clan_none(account_id))
        self._clan_factory = clan_factory or (lambda clan_id, force: make_clan_profile(clan_id))

    def search_bans(self, keyword, limit=None, offset=0):
        self.search_calls.append({"keyword": keyword, "limit": limit, "offset": offset})
        return models.BanSearchResult(
            keyword=str(keyword), players=list(self.players),
            total_players=len(self.players),
            total_records=sum(len(item.records) for item in self.players),
            limit=int(limit or 50), offset=int(offset),
            message="命中 %d 名玩家" % len(self.players))

    def get_data_status(self):
        return self.status

    def get_player_stats(self, player, force: bool = False):
        self.stats_calls.append((player, bool(force), time.monotonic()))
        return self._stats_factory(player, bool(force))

    def get_clan_profile(self, clan_id, force: bool = False):
        self.clan_calls.append((clan_id, bool(force), time.monotonic()))
        return self._clan_factory(clan_id, bool(force))

    def resolve_account_clan(self, account_id, force: bool = False):
        self.resolve_calls.append((account_id, bool(force), time.monotonic()))
        return self._resolve_factory(account_id, bool(force))

    def dispose(self):
        return None


class _GatedStatsService:
    """可控阻塞的统计 service（验证结果归属 / 单飞；release 前 worker 不返回）。"""

    def __init__(self, release: threading.Event, delay: float = 0.0) -> None:
        self.release = release
        self.delay = delay
        self.calls: list = []

    def get_player_stats(self, player, force: bool = False):
        self.calls.append((player, time.monotonic()))
        if self.delay:
            time.sleep(self.delay)
        self.release.wait(5.0)
        return make_stats_result(account_id=int(getattr(player, "dbid", 0) or 1))


# ---------------------------------------------------------------- service 层 HTTP 替身
class _FakeHttpResponse:
    def __init__(self, payload=None, status: int = 200) -> None:
        self.status = status
        self._raw = payload if isinstance(payload, bytes) else json.dumps(
            payload or {}, ensure_ascii=False).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def read(self):
        return self._raw


class _FakeHttpOpener:
    def __init__(self, payload=None, error=None) -> None:
        self.payload = payload
        self.error = error
        self.calls = 0

    def open(self, request, timeout=None):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return _FakeHttpResponse(self.payload)


class _FakeClanHttpClient:
    """service._make_clan_client 替身：只提供 account/info 请求所需的 opener / timeout / headers。"""

    def __init__(self, payload=None, error=None) -> None:
        self.config = SimpleNamespace(clan_headers=lambda: {"Accept": "application/json"})
        self.opener = _FakeHttpOpener(payload, error)
        self.timeout = 10.0


def _make_account_service(tmp_path):
    return AppService(cfg=Config(db_path=tmp_path / "account-clan.db"))


def _install_account_client(service, client, monkeypatch):
    monkeypatch.setattr(service, "_wait_clan_rate_limit", lambda: None)
    monkeypatch.setattr(service, "_make_clan_client", lambda module: client)
    return client


# ---------------------------------------------------------------- 页面构造 / 清理
def make_live_page(qapp, tmp_path, matches=None, resolve_factory=None):
    """构造并显示真实 ``LiveBattlePage``（替身 service + fake controller，不占端口）。"""
    service = PanelServiceStub(matches=matches if matches is not None else lf.build_matches(),
                               data_dir=tmp_path, resolve_factory=resolve_factory)
    controller = lf.make_fake_controller()
    page = LiveBattlePage(service=service, controller=controller)
    page.resize(TARGET_WINDOW_WIDTH, TARGET_WINDOW_HEIGHT)
    page.show()
    settle(qapp, 6)
    return page, controller, service


def speed_up_panel_query(owner) -> None:
    """测试提速：把该页 ``PlayerPanelQuery`` 的间隔降到 0.02s。

    「≥2 秒限流」由 ``test_panel_query_default_interval_is_at_least_two_seconds`` 与
    ``test_three_consecutive_selections_rate_limit_at_least_two_seconds`` 用**默认值**单独锁；
    其余用例只验证业务分支，缩短间隔避免整套测试被 2 秒×N 拖慢。
    """
    query = getattr(owner, "_panel_query", None)
    if query is not None:
        query._minimum_interval_s = 0.02


def close_live_page(page) -> None:
    lf.close_page(page)


def make_search_page(qapp, players):
    """构造并显示真实 ``BanSearchPage``（替身检索 service）。"""
    service = SearchServiceStub(players)
    page = BanSearchPage(service)
    page.resize(TARGET_WINDOW_WIDTH, TARGET_WINDOW_HEIGHT)
    page.show()
    settle(qapp, 6)
    wait_until(qapp, lambda: page._status_worker is None, timeout_s=10.0)
    speed_up_panel_query(page)
    return page, service


def close_search_page(page) -> None:
    try:
        page.shutdown()
    except Exception:  # noqa: BLE001 - 清理路径不得抛异常
        pass
    page.close()
    page.deleteLater()
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


# ================================================================ 1) 组件单一来源
def test_three_pages_share_same_component_classes(qapp):
    """录像回放 / 实时对局 / 查昵称三处用的是 ``player_panels`` 里同一对卡片类。

    弄红法：把任意一处改回「自建 QFrame + 复制一份逻辑」⇒ ``isinstance`` / 模块断言红。
    """
    detail = widgets.PlayerDetailPanel()
    view = PlayerPanelsView()
    search_page = BanSearchPage(SearchServiceStub([]))
    live_page = LiveBattlePage(service=PanelServiceStub(), controller=lf.make_fake_controller())
    try:
        assert isinstance(detail.clan_card, ClanProfileCard)
        assert isinstance(detail.player_stats_card, PlayerStatsCard)
        assert isinstance(view.clan_card, ClanProfileCard)
        assert isinstance(view.player_stats_card, PlayerStatsCard)
        assert isinstance(search_page.panels_view.clan_card, ClanProfileCard)
        assert isinstance(search_page.panels_view.player_stats_card, PlayerStatsCard)
        assert isinstance(live_page.detail_panel.clan_card, ClanProfileCard)
        assert isinstance(live_page.detail_panel.player_stats_card, PlayerStatsCard)
        # 三处的类型完全相同（同一份实现，不是同名不同类）
        clan_types = {type(detail.clan_card), type(view.clan_card),
                      type(search_page.panels_view.clan_card),
                      type(live_page.detail_panel.clan_card)}
        stats_types = {type(detail.player_stats_card), type(view.player_stats_card),
                       type(search_page.panels_view.player_stats_card),
                       type(live_page.detail_panel.player_stats_card)}
        assert clan_types == {ClanProfileCard}, clan_types
        assert stats_types == {PlayerStatsCard}, stats_types
        for card in (detail.clan_card, view.clan_card,
                     search_page.panels_view.clan_card, live_page.detail_panel.clan_card):
            assert type(card).__module__ == "src.ui.player_panels"
        for card in (detail.player_stats_card, view.player_stats_card,
                     search_page.panels_view.player_stats_card,
                     live_page.detail_panel.player_stats_card):
            assert type(card).__module__ == "src.ui.player_panels"
    finally:
        close_search_page(search_page)
        close_live_page(live_page)
        detail.deleteLater()
        view.deleteLater()
        qapp.processEvents()


def test_widgets_reexports_keep_old_import_paths():
    """``widgets`` 仍重导出 ``CLAN_*`` 常量与军团 ID 辅助函数（既有 import 路径不变）。

    弄红法：删掉 ``widgets.py`` 里从 ``player_panels`` 的 import ⇒ 本用例 AttributeError 红。
    """
    assert widgets.CLAN_SCOPE_NOTE == player_panels.CLAN_SCOPE_NOTE
    assert widgets.CLAN_MATCH_NOTE_UI == player_panels.CLAN_MATCH_NOTE_UI
    assert widgets.CLAN_NO_ID_HINT == player_panels.CLAN_NO_ID_HINT
    assert widgets.CLAN_QUERY_BUTTON_TEXT == player_panels.CLAN_QUERY_BUTTON_TEXT
    assert widgets.CLAN_REFRESH_BUTTON_TEXT == player_panels.CLAN_REFRESH_BUTTON_TEXT
    assert widgets.CLAN_NO_CLAN_HINT == player_panels.CLAN_NO_CLAN_HINT
    assert widgets.PLAYER_STATS_SCOPE == player_panels.PLAYER_STATS_SCOPE
    assert widgets.normalize_clan_id is player_panels.normalize_clan_id
    assert widgets.player_clan_id is player_panels.player_clan_id
    assert widgets.player_account_id is player_panels.player_account_id
    # 常量本身仍是「官方只提供当前成员快照 / 不代表军团整体违规」的原口径
    assert "不代表军团整体违规" in widgets.CLAN_SCOPE_NOTE
    assert "昵称匹配" in widgets.CLAN_MATCH_NOTE_UI


# ================================================================ 2) 实时对局页
def test_live_page_detail_below_records_shows_both_cards(qapp, tmp_path):
    """实时页明细：「封禁记录」下方依次是军团档案 / 当局战绩 / 综合战绩；只隐藏当局战绩。

    弄红法：把两张卡也 ``setVisible(False)``（改回旧 live 模式）⇒ 可见性断言红；
    把两张卡移到封禁记录上方 / 其它位置 ⇒ 布局顺序断言红。
    """
    page, controller, service = make_live_page(qapp, tmp_path)
    try:
        assert page.start_listener() is True
        assert lf.push_battle_and_wait(qapp, page, controller)
        detail = page.detail_panel
        assert detail._live_mode is True
        assert detail.battle_card.isHidden() is True
        assert detail.clan_card.isHidden() is False
        assert detail.player_stats_card.isHidden() is False
        # 布局顺序：封禁记录卡 < 军团档案 < 当局战绩（隐藏但仍在布局里）< 综合战绩
        content = detail.scroll_area.widget()
        layout = content.layout()
        record_card = detail.record_table.parentWidget()
        assert layout.indexOf(record_card) < layout.indexOf(detail.clan_card)
        assert layout.indexOf(detail.clan_card) < layout.indexOf(detail.battle_card)
        assert layout.indexOf(detail.battle_card) < layout.indexOf(detail.player_stats_card)
        # 既无账号 ID 又无军团 ID：军团卡给中文说明（不卡住、零请求）
        player = next(item for item in page.get_matches()
                      if player_panels.player_account_id(item) is None)
        page.teams_panel.select_player(player)
        settle(qapp, 6)
        assert "无账号 ID" in detail.clan_status_label.text(), detail.clan_status_label.text()
        assert "无法查询军团" in detail.clan_status_label.text()
        assert detail.clan_query_button.isEnabled() is False
        assert detail.account_id() is None
        assert service.clan_calls == [] and service.resolve_calls == []
    finally:
        close_live_page(page)


def test_clan_card_uses_roster_dbid_when_no_clan_id(qapp, tmp_path):
    """名册有 dbid、但没有 clan_id：顶部与军团卡都算「有账号 ID」，按钮可用（修截图自相矛盾）。

    弄红法：军团卡只认 ``clan_id``（不看账号 ID）⇒ 状态行出现「无账号 ID」/按钮禁用 ⇒ 红。
    """
    dbid = 7200000001
    match = models.MatchedPlayer(nickname="有ID无军团", dbid=dbid, team=lf.OWN_TEAM,
                                 match_type=models.MATCH_TYPE_ID)
    page, controller, service = make_live_page(qapp, tmp_path, matches=[match])
    try:
        assert page.start_listener() is True
        battle = lf.make_battle(players=[{"name": "有ID无军团", "team": lf.OWN_TEAM,
                                          "tank": "japan:J20_Type_2605", "clan": ""}])
        assert lf.push_battle_and_wait(qapp, page, controller, battle=battle)
        page.teams_panel.select_player(page.get_matches()[0])
        settle(qapp, 6)
        detail = page.detail_panel
        assert detail.account_id() == dbid
        assert ("账号 ID：%d" % dbid) in detail.sub_label.text()
        assert "无账号 ID" not in detail.clan_status_label.text()
        assert "按账号 ID 反查" in detail.clan_status_label.text()
        assert detail.clan_query_button.isEnabled() is True
    finally:
        close_live_page(page)


def test_clan_card_uses_ban_record_wgid_when_roster_lacks_id(qapp, tmp_path):
    """名册无 ID、但命中的封禁记录带 wgid：军团卡必须按这个 ID 可查，不许说「无账号 ID」。

    判据（Lead 2026-12-01）：顶部明细与军团卡对 ID 的判定一致；点击后按 wgid 反查军团。
    弄红法：只认名册来源（不看 ``records[*].wgid``）⇒ 显示「无账号 ID」⇒ 红。
    """
    wgid = 1000000006
    record = models.BanRecord(batch_day="2026-11-06", nickname="记录带ID", reason="违规使用脚本",
                              duration="永久", wgid=wgid)
    match = models.MatchedPlayer(nickname="记录带ID", dbid=None, team=lf.OWN_TEAM,
                                 match_type=models.MATCH_TYPE_NICKNAME, ban_count=1,
                                 level=models.LEVEL_YELLOW, records=[record])
    page, controller, service = make_live_page(
        qapp, tmp_path, matches=[match],
        resolve_factory=lambda account_id, force: make_account_clan_found(account_id, 38954))
    try:
        assert page.start_listener() is True
        battle = lf.make_battle(players=[{"name": "记录带ID", "team": lf.OWN_TEAM,
                                          "tank": "japan:J20_Type_2605", "clan": ""}])
        assert lf.push_battle_and_wait(qapp, page, controller, battle=battle)
        page.teams_panel.select_player(page.get_matches()[0])
        settle(qapp, 6)
        detail = page.detail_panel
        assert detail.account_id() == wgid
        assert detail.wgid() == wgid
        assert ("账号 ID：%d" % wgid) in detail.sub_label.text()
        assert "无账号 ID" not in detail.clan_status_label.text()
        assert detail.clan_query_button.isEnabled() is True
        detail.clan_query_button.click()
        assert wait_until(qapp, lambda: not page._panel_query.is_clan_running(),
                          timeout_s=10.0)
        settle(qapp, 4)
        assert service.resolve_calls and service.resolve_calls[0][0] == wgid
        assert service.clan_calls and service.clan_calls[0][0] == 38954
        assert detail.clan_values["name"].text() == "硬核军团"
    finally:
        close_live_page(page)


def test_live_page_stats_query_by_nickname_and_cache_time(qapp, tmp_path):
    """实时页综合战绩：无账号 ID 时按昵称查、点「刷新」才联网（force=True）、显示缓存时间。

    弄红法：把 force 传成 False（不强制刷新）⇒ force 断言红；
    把「按昵称查」改成要求 dbid ⇒ ``stats_calls`` 为空 ⇒ 红。
    """
    nickname = "无ID玩家"
    match = models.MatchedPlayer(nickname=nickname, dbid=None, team=lf.OWN_TEAM,
                                 match_type=models.MATCH_TYPE_NICKNAME, ban_count=1,
                                 level=models.LEVEL_YELLOW)
    page, controller, service = make_live_page(qapp, tmp_path, matches=[match])
    try:
        assert page.start_listener() is True
        battle = lf.make_battle(players=[{"name": nickname, "team": lf.OWN_TEAM,
                                          "tank": "japan:J20_Type_2605", "clan": ""}])
        assert lf.push_battle_and_wait(qapp, page, controller, battle=battle)
        page.teams_panel.select_player(page.get_matches()[0])
        settle(qapp, 6)
        detail = page.detail_panel
        assert detail.refresh_player_stats_button.isEnabled() is True
        detail.refresh_player_stats_button.click()
        assert wait_until(qapp, lambda: not page._panel_query.is_stats_running(),
                          timeout_s=10.0)
        settle(qapp, 4)
        assert len(service.stats_calls) == 1, service.stats_calls
        called_player, force, _ts = service.stats_calls[0]
        assert called_player.nickname == nickname
        assert called_player.dbid is None
        assert force is True, "「刷新」= force_refresh（口径与录像页一致）"
        assert detail.player_values["combat_power"].text() == "5,100"
        assert "缓存时间" in detail.player_stats_meta.text(), detail.player_stats_meta.text()
    finally:
        close_live_page(page)


def test_live_page_clan_query_cached_and_refresh(qapp, tmp_path):
    """实时页军团档案：有 clan_id 时可查 / 可刷新；切走再回来用本会话缓存（零请求）。

    弄红法：删掉 ``PlayerPanelQuery`` 的军团缓存 ⇒ 第二次回填时 ``clan_calls`` 增加 ⇒ 红。
    """
    clan_id = 38954
    match = models.MatchedPlayer(nickname="军团玩家", dbid=7200000001, clan_abbrev="HARDY",
                                 clan_id=clan_id, team=lf.OWN_TEAM,
                                 match_type=models.MATCH_TYPE_ID)
    page, controller, service = make_live_page(qapp, tmp_path, matches=[match])
    try:
        assert page.start_listener() is True
        battle = lf.make_battle(players=[{"name": "军团玩家", "team": lf.OWN_TEAM,
                                          "tank": "japan:J20_Type_2605", "clan": "HARDY"}])
        assert lf.push_battle_and_wait(qapp, page, controller, battle=battle)
        player = page.get_matches()[0]
        page.teams_panel.select_player(player)
        settle(qapp, 6)
        detail = page.detail_panel
        assert detail.clan_query_button.isEnabled() is True
        detail.clan_query_button.click()
        assert wait_until(qapp, lambda: not page._panel_query.is_clan_running(),
                          timeout_s=10.0)
        settle(qapp, 4)
        assert len(service.clan_calls) == 1
        called_clan, force, _ts = service.clan_calls[0]
        assert called_clan == clan_id and force is False
        assert detail.clan_values["name"].text() == "硬核军团"
        assert detail.clan_values["members"].text() == "48 人"
        assert detail.clan_values["hits"].text().startswith("3 人")
        # 再点 = 刷新（force=True）
        detail.clan_query_button.click()
        assert wait_until(qapp, lambda: not page._panel_query.is_clan_running(),
                          timeout_s=10.0)
        assert len(service.clan_calls) == 2 and service.clan_calls[-1][1] is True
        # 切走（清空）再回来：本会话缓存直接回填，不再请求
        detail.clear()
        page._show_player_detail(player)
        settle(qapp, 4)
        assert detail.clan_values["name"].text() == "硬核军团"
        assert len(service.clan_calls) == 2
    finally:
        close_live_page(page)


def test_live_page_battle_end_keeps_both_cards(qapp, tmp_path):
    """对局结束后结果仍保留：明细封禁记录 + 综合战绩数值都不被清空。

    弄红法：在 ``_on_battle_ended`` 里调 ``detail_panel.clear()`` ⇒ 本用例红。
    """
    page, controller, service = make_live_page(qapp, tmp_path)
    try:
        assert page.start_listener() is True
        assert lf.push_battle_and_wait(qapp, page, controller)
        player = page.get_matches()[0]
        page.teams_panel.select_player(player)
        settle(qapp, 6)
        detail = page.detail_panel
        detail.refresh_player_stats_button.click()
        assert wait_until(qapp, lambda: not page._panel_query.is_stats_running(),
                          timeout_s=10.0)
        settle(qapp, 4)
        assert detail.player_values["combat_power"].text() == "5,100"
        controller.push_battle_ended()
        settle(qapp, 6)
        assert page.battle_badge_text() == "对局已结束"
        assert detail.name_label.text() == player.nickname
        assert detail.player_values["combat_power"].text() == "5,100"
        assert detail.clan_card.isHidden() is False
        assert detail.player_stats_card.isHidden() is False
    finally:
        close_live_page(page)


# ================================================================ 3) 查昵称页
def test_ban_search_page_no_requests_until_selection(qapp):
    """查昵称页：一进页面零请求；搜到人后自动点查一次综合战绩 + 一次账号→军团反查。

    判据（Lead 2026-12-01）：有 ``wgid`` 但官方无军团 ⇒ 显示「该账号无军团或军团信息不可得」，
    不是「无账号 ID」；军团档案本身零请求（反查没返回 clan_id）。
    弄红法：进页面 / 搜索成功就批量请求全部结果 ⇒ 次数断言红；把自动点查删掉 ⇒ 次数红。
    """
    page, service = make_search_page(qapp, [make_hit("幽灵猎手", 1000000006)])
    try:
        assert page.panels_view.isHidden() is True
        assert service.stats_calls == []
        assert service.resolve_calls == [] and service.clan_calls == []
        page.input_edit.setText("幽灵")
        assert page.start_search() is True
        assert wait_until(qapp, lambda: not page.is_searching(), timeout_s=10.0)
        assert wait_until(
            qapp,
            lambda: not page._panel_query.is_stats_running()
            and not page._panel_query.is_clan_running(),
            timeout_s=10.0)
        settle(qapp, 4)
        assert page.panels_view.isHidden() is False
        assert page.table.currentRow() == 0, "页面版自动选中第一条结果"
        assert len(service.stats_calls) == 1, "只允许自动点查一次（不批量请求）"
        assert len(service.resolve_calls) == 1, "选中后只自动反查一次"
        assert service.resolve_calls[0][0] == 1000000006
        assert service.clan_calls == [], "反查没有 clan_id：不得再查军团档案"
        panels = page.panels_view
        assert panels.player_values["combat_power"].text() == _expected_combat(1000000006)
        assert "缓存时间" in panels.player_stats_meta.text(), panels.player_stats_meta.text()
        assert "该账号无军团或军团信息不可得" in panels.clan_status_label.text(), \
            panels.clan_status_label.text()
        assert "无账号 ID" not in panels.clan_status_label.text()
        assert panels.clan_query_button.isEnabled() is True
    finally:
        close_search_page(page)


def test_ban_search_selection_switches_between_same_name_people(qapp):
    """同名不同人：选中哪个分组就显示哪个人的综合战绩；切回已查过的用缓存（不再请求）。

    弄红法：只按昵称做缓存键 / 忽略 ``wgid`` ⇒ 两条同名结果只能查到一个人 ⇒ 红；
    删掉本会话缓存 ⇒ 切回时 ``stats_calls`` 增加 ⇒ 红。
    """
    hit_a = make_hit("同名玩家", 1000000006)
    hit_b = make_hit("同名玩家", 1000000007, match_mode=models.BAN_SEARCH_MODE_CONTAINS,
                     batch_day="2026-10-21")
    page, service = make_search_page(qapp, [hit_a, hit_b])
    try:
        page.input_edit.setText("同名")
        page.start_search()
        assert wait_until(qapp, lambda: not page.is_searching(), timeout_s=10.0)
        assert wait_until(
            qapp,
            lambda: not page._panel_query.is_stats_running()
            and not page._panel_query.is_clan_running(),
            timeout_s=10.0)
        settle(qapp, 4)
        assert page.table.rowCount() == 4, "2 个组头 + 2 条记录"
        assert len(service.stats_calls) == 1
        assert service.stats_calls[0][0].dbid == 1000000006
        assert len(service.resolve_calls) == 1
        assert service.resolve_calls[0][0] == 1000000006
        first_value = page.panels_view.player_values["combat_power"].text()
        assert first_value == _expected_combat(1000000006)
        # 选中第二个分组（行 2 = 第二个组头）：显示另一个人的战绩 + 另一次账号反查
        page.table.selectRow(2)
        settle(qapp, 2)
        assert wait_until(
            qapp,
            lambda: not page._panel_query.is_stats_running()
            and not page._panel_query.is_clan_running(),
            timeout_s=10.0)
        settle(qapp, 4)
        assert len(service.stats_calls) == 2
        assert service.stats_calls[-1][0].dbid == 1000000007
        assert len(service.resolve_calls) == 2
        assert service.resolve_calls[-1][0] == 1000000007
        assert page.panels_view.player_values["combat_power"].text() == \
            _expected_combat(1000000007)
        # 切回第一个分组：命中本会话缓存，不再请求
        page.table.selectRow(0)
        settle(qapp, 4)
        assert len(service.stats_calls) == 2, "缓存命中不得再发请求"
        assert len(service.resolve_calls) == 2, "反查缓存命中不得再发请求"
        assert page.panels_view.player_values["combat_power"].text() == first_value
    finally:
        close_search_page(page)


def test_ban_search_dialog_keeps_panels_manual_only(qapp):
    """旧窗口版（主界面不再调用）：两块卡片同样显示，但**不自动联网**（不破坏既有脚本）。

    弄红法：把 ``auto_query_panels`` 默认值改成 True ⇒ 本用例 ``stats_calls == []`` 红。
    """
    service = SearchServiceStub([make_hit("幽灵猎手", 1000000006)])
    dialog = BanSearchDialog(service)
    dialog.resize(1280, 800)
    dialog.show()
    settle(qapp, 6)
    speed_up_panel_query(dialog)
    try:
        wait_until(qapp, lambda: dialog._status_worker is None, timeout_s=10.0)
        dialog.input_edit.setText("幽灵")
        dialog.start_search()
        assert wait_until(qapp, lambda: not dialog.is_searching(), timeout_s=10.0)
        settle(qapp, 4)
        assert dialog.panels_view.isHidden() is False
        assert service.stats_calls == [], "旧窗口版不得自动联网"
        dialog.table.selectRow(0)
        settle(qapp, 4)
        assert service.stats_calls == [], "选中也不得自动联网"
        assert service.resolve_calls == [], "选中也不得自动反查军团"
        # 手动点「刷新」才联网（用户主动操作）
        dialog.panels_view.refresh_player_stats_button.click()
        assert wait_until(qapp, lambda: not dialog._panel_query.is_stats_running(),
                          timeout_s=10.0)
        assert len(service.stats_calls) == 1
        # 手动点「查询军团档案」才反查（有 wgid → 官方无军团 → 状态 2）
        dialog.panels_view.clan_query_button.click()
        assert wait_until(qapp, lambda: not dialog._panel_query.is_clan_running(),
                          timeout_s=10.0)
        settle(qapp, 4)
        assert len(service.resolve_calls) == 1
        assert service.clan_calls == []
        assert "该账号无军团或军团信息不可得" in \
            dialog.panels_view.clan_status_label.text()
    finally:
        dialog.shutdown()
        dialog.close()
        dialog.deleteLater()
        qapp.processEvents()


# ================================================================ 4) 联网编排
def test_panel_query_default_interval_is_at_least_two_seconds():
    """默认限流常量 ≥2 秒（任务书硬约束）；``PlayerPanelQuery`` 默认就用它。

    弄红法：把 ``PLAYER_PANELS_MIN_REQUEST_INTERVAL_S`` 改成 0.5 ⇒ 本用例红。
    """
    assert PLAYER_PANELS_MIN_REQUEST_INTERVAL_S >= 2.0
    view = PlayerPanelsView()
    query = PlayerPanelQuery(SimpleNamespace(), view)
    try:
        assert query._minimum_interval_s >= 2.0
    finally:
        query.shutdown()
        view.deleteLater()


def test_panel_query_throttles_and_single_flight(qapp):
    """同一时刻只跑一个 worker；相邻请求间隔 ≥ 注入的最小间隔（默认 2 秒）。

    弄红法：删掉 ``_throttle``（直接调 service）⇒ 间隔断言红；
    删掉单飞判断（飞行中再起一个 worker）⇒ ``request_stats`` 第二次返回 True ⇒ 红。
    """
    service = _GatedStatsService(release=threading.Event())
    service.release.set()  # 立即放行（只验证间隔 / 单飞）
    view = PlayerPanelsView()
    view.show()
    query = PlayerPanelQuery(service, view, minimum_interval_s=0.2)
    player_a = models.MatchedPlayer(nickname="甲", dbid=1000000001)
    player_b = models.MatchedPlayer(nickname="乙", dbid=1000000002)
    try:
        query.select(player_a)
        assert query.request_stats(player_a, force=True) is True
        assert query.request_stats(player_b, force=True) is False, \
            "飞行中不得再起第二个 worker（单飞）"
        query.select(player_b)  # 用户切到乙：甲的结果只写缓存，不覆盖乙的面板
        assert wait_until(qapp, lambda: len(service.calls) == 2 and not query.is_stats_running(),
                          timeout_s=10.0)
        gap = service.calls[1][1] - service.calls[0][1]
        assert gap >= 0.19, "相邻请求间隔不足：%.3f" % gap
        assert query.cached_stats(player_a) is not None
        assert view.player_values["combat_power"].text() == "5,100"
    finally:
        query.shutdown()
        view.close()
        view.deleteLater()
        qapp.processEvents()


def test_panel_query_result_belongs_to_current_player(qapp):
    """结果到达时已切到别人：只写缓存、不改当前面板；切回来再展示（零新请求）。

    弄红法：删掉 ``_on_stats_succeeded`` 里的「当前玩家键一致」判断 ⇒ 乙的面板被甲的数据覆盖 ⇒ 红。
    """
    release = threading.Event()
    service = _GatedStatsService(release=release)
    view = PlayerPanelsView()
    view.show()
    query = PlayerPanelQuery(service, view, minimum_interval_s=0.0)
    player_a = models.MatchedPlayer(nickname="甲", dbid=1000000001)
    player_b = models.MatchedPlayer(nickname="乙", dbid=1000000002)
    try:
        query.select(player_a)
        assert query.request_stats(player_a, force=True) is True
        query.select(player_b)
        release.set()
        assert wait_until(qapp, lambda: not query.is_stats_running(), timeout_s=10.0)
        settle(qapp, 4)
        # 甲的结果只进缓存；乙的面板仍是「未查询」空态（没有 5,100）
        assert query.cached_stats(player_a) is not None
        assert view.player_values["combat_power"].text() == "—"
        # 切回甲：直接展示缓存，不再请求
        calls_before = len(service.calls)
        query.select(player_a)
        settle(qapp, 2)
        assert view.player_values["combat_power"].text() == "5,100"
        assert len(service.calls) == calls_before
    finally:
        release.set()
        query.shutdown()
        view.close()
        view.deleteLater()
        qapp.processEvents()


def test_panel_query_missing_service_method_degrades_in_chinese(qapp):
    """数据层没有对应接口时：中文说明 + 不发请求、不崩（测试替身 / 降级路径）。

    弄红法：把能力探测删掉（直接调用不存在的方法）⇒ AttributeError / 面板无提示 ⇒ 红。
    """
    view = PlayerPanelsView()
    view.show()
    query = PlayerPanelQuery(SimpleNamespace(), view)
    player = models.MatchedPlayer(nickname="甲", dbid=1000000001)
    try:
        query.select(player)
        assert query.request_stats(player) is False
        assert "数据层未提供综合战绩接口" in view.player_stats_meta.text()
        # 有账号 ID、无 clan_id、且 service 没有反查方法 ⇒ 明确中文降级（不是死按钮）
        assert query.request_clan(player) is False
        assert "数据层未提供账号→军团反查接口" in view.clan_status_label.text()
    finally:
        query.shutdown()
        view.close()
        view.deleteLater()
        qapp.processEvents()


# ================================================================ 5) 账号→军团反查（三态 + 限流）
def _open_panels_query(service, minimum_interval_s: float = 0.0):
    view = PlayerPanelsView()
    view.show()
    QApplication.instance().processEvents()
    query = PlayerPanelQuery(service, view, minimum_interval_s=minimum_interval_s)
    return view, query


def _close_panels_query(view, query) -> None:
    query.shutdown()
    view.close()
    view.deleteLater()
    app = QApplication.instance()
    if app is not None:
        app.processEvents()


def test_account_clan_lookup_found_shows_clan_name(qapp):
    """状态 1：有 wgid 且官方返回军团 ⇒ 卡片显示军团名（先反查再查军团档案）。

    判据（Lead）：有 ``wgid`` 且接口返回军团 ⇒ 卡片显示军团名。
    弄红法：把反查映射写死成空（resolver 永远 None）⇒ 军团名断言红。
    """
    service = PanelServiceStub(
        resolve_factory=lambda account_id, force: make_account_clan_found(account_id, 38954))
    view, query = _open_panels_query(service)
    player = models.MatchedPlayer(nickname="有ID玩家", dbid=7200000001)
    try:
        query.select(player)
        assert view.clan_query_button.isEnabled() is True
        assert "按账号 ID 反查" in view.clan_status_label.text()
        view.clan_query_button.click()
        assert wait_until(qapp, lambda: not query.is_clan_running(), timeout_s=10.0)
        settle(qapp, 4)
        assert len(service.resolve_calls) == 1
        assert service.resolve_calls[0][0] == 7200000001
        assert len(service.clan_calls) == 1
        assert service.clan_calls[0][0] == 38954
        assert view.clan_values["name"].text() == "硬核军团"
        assert "官方公开 API" in view.clan_status_label.text()
    finally:
        _close_panels_query(view, query)


def test_account_clan_lookup_none_shows_no_clan_text(qapp):
    """状态 2：有 wgid 但官方没返回军团 ⇒ 「该账号无军团或军团信息不可得」，不是「无账号 ID」。

    判据（Lead）：有 ``wgid`` 但无军团 ⇒ 显示「无军团」（弄红：显示「无账号 ID」⇒ 红）。
    """
    service = PanelServiceStub()  # 默认 resolver 返回 clan_id=None
    view, query = _open_panels_query(service)
    player = models.MatchedPlayer(nickname="有ID无军团", dbid=7200000002)
    try:
        query.select(player)
        view.clan_query_button.click()
        assert wait_until(qapp, lambda: not query.is_clan_running(), timeout_s=10.0)
        settle(qapp, 4)
        assert "该账号无军团或军团信息不可得" in view.clan_status_label.text()
        assert "无账号 ID" not in view.clan_status_label.text()
        assert service.clan_calls == []
        assert view.clan_values["name"].text() == "—"
    finally:
        _close_panels_query(view, query)


def test_account_clan_without_any_id_zero_requests(qapp):
    """状态 3：昵称 / 名册 / 封禁记录都拿不到账号 ID ⇒ 「无账号 ID」且零请求。

    判据（Lead）：无 ``wgid`` ⇒ 显示「无账号 ID」且零请求（弄红：触发请求 ⇒ 断言红）。
    """
    service = PanelServiceStub()
    view, query = _open_panels_query(service)
    player = models.MatchedPlayer(nickname="只有昵称", dbid=None, records=[])
    try:
        query.select(player)
        assert "无账号 ID" in view.clan_status_label.text()
        assert view.clan_query_button.isEnabled() is False
        assert service.resolve_calls == [] and service.clan_calls == []
        assert query.request_clan(player) is False
        assert service.resolve_calls == [] and service.clan_calls == []
    finally:
        _close_panels_query(view, query)


def test_three_consecutive_selections_rate_limit_at_least_two_seconds(qapp):
    """连续选中 3 个不同玩家：相邻账号反查请求间隔 ≥2 秒（默认值，不注入短间隔）。

    判据（Lead）：相邻请求间隔 ≥2 秒（弄红：去掉 ``_throttle`` ⇒ 间隔断言红）。
    """
    service = PanelServiceStub()
    view, query = _open_panels_query(service, minimum_interval_s=2.0)
    players = [models.MatchedPlayer(nickname="玩家%d" % index, dbid=7200000100 + index)
               for index in range(3)]
    try:
        for index, player in enumerate(players):
            query.select(player)  # 等价「连续选中」
            assert query.request_clan(player) is True
            assert wait_until(
                qapp,
                lambda: len(service.resolve_calls) >= index + 1
                and not query.is_clan_running(),
                timeout_s=15.0)
        assert len(service.resolve_calls) == 3
        gaps = [service.resolve_calls[index + 1][2] - service.resolve_calls[index][2]
                for index in range(2)]
        assert all(gap >= 1.9 for gap in gaps), gaps
    finally:
        _close_panels_query(view, query)


# ================================================================ 6) service.resolve_account_clan
def test_service_account_clan_lookup_cache_and_negative_cache(tmp_path, monkeypatch):
    """service：查到军团写 24h 缓存；force 后「无军团」也写负缓存；两次只发 1 次请求。"""
    service = _make_account_service(tmp_path)
    client = _install_account_client(service, _FakeClanHttpClient({
        "status": "ok",
        "data": {"123": {"account_id": 123, "clan_id": 38954, "nickname": "x"}},
    }), monkeypatch)
    try:
        first = service.resolve_account_clan(123)
        assert first["status"] == "ok" and first["clan_id"] == 38954
        assert first["fetched_at"] and first["source"] == "api"
        second = service.resolve_account_clan(123)
        assert second["status"] == "cached" and second["clan_id"] == 38954
        assert second["source"] == "cache"
        assert client.opener.calls == 1, "缓存命中不得二次请求"
        # force + 官方无军团 → status=none（负缓存），再查命中缓存
        client2 = _install_account_client(service, _FakeClanHttpClient({
            "status": "ok", "data": {"123": {"account_id": 123, "clan_id": None}},
        }), monkeypatch)
        third = service.resolve_account_clan(123, force=True)
        assert third["status"] == "none" and third["clan_id"] is None
        assert "该账号无军团或军团信息不可得" in third["message"]
        fourth = service.resolve_account_clan(123)
        assert fourth["status"] == "cached" and fourth["clan_id"] is None
        assert client2.opener.calls == 1
    finally:
        service.dispose()


def test_service_account_clan_lookup_invalid_mock_and_error(tmp_path, monkeypatch):
    """service：非法 ID 零请求；mock 模式零请求；网络失败单次尝试、返回中文 error。"""
    service = _make_account_service(tmp_path)
    client = _install_account_client(service, _FakeClanHttpClient({
        "status": "ok", "data": {"123": {"account_id": 123, "clan_id": 38954}},
    }), monkeypatch)
    try:
        for bad in ("abc", "", None, 0, -3):
            result = service.resolve_account_clan(bad)
            assert result["status"] == "invalid"
            assert "账号 ID" in result["error"]
        assert client.opener.calls == 0
        error_client = _install_account_client(
            service, _FakeClanHttpClient(error=urllib.error.URLError("timed out")),
            monkeypatch)
        failed = service.resolve_account_clan(456)
        assert failed["status"] == "error" and failed["clan_id"] is None
        assert "联网失败" in failed["message"]
        assert error_client.opener.calls == 1, "失败默认不重试"
    finally:
        service.dispose()
    mock_service = AppService(mock=True)
    try:
        result = mock_service.resolve_account_clan(123)
        assert result["status"] == "empty"
        assert "演示模式" in result["error"]
    finally:
        mock_service.dispose()


# ================================================================ 7) 纯函数 / 文案
def test_search_hit_maps_to_queryable_player():
    """名单检索结果 -> 可查询玩家：wgid 当 dbid，无 wgid 走昵称口径，且不带军团 ID。"""
    player = search_hit_to_player(make_hit("测试玩家", 1000000006))
    assert player.nickname == "测试玩家" and player.dbid == 1000000006
    assert player.clan_id is None
    assert player.match_type == models.MATCH_TYPE_ID
    player_no_id = search_hit_to_player(make_hit("无ID玩家", None))
    assert player_no_id.dbid is None
    assert player_no_id.match_type == models.MATCH_TYPE_NICKNAME


def test_no_id_hints_are_explicit_and_do_not_guess():
    """三种状态文案互斥且明确：无账号 ID / 查了但没军团 / 查到军团，都不按缩写猜。"""
    assert "无账号 ID，无法查询军团" in CLAN_NO_ID_HINT_LIVE
    assert "不按军团缩写猜测" in CLAN_NO_ID_HINT_LIVE
    assert "无账号 ID" in CLAN_NO_ID_HINT_SEARCH
    assert CLAN_NO_ID_HINT_LIVE != CLAN_NO_ID_HINT_SEARCH
    assert "该账号无军团或军团信息不可得" in CLAN_NO_CLAN_HINT
    assert "无账号 ID" not in CLAN_NO_CLAN_HINT


def _expected_combat(wgid: int) -> str:
    """与 ``SearchServiceStub`` 默认 stats_factory 同口径的展示值（千分位）。"""
    value = float(int(wgid) % 9000) + 100.0
    return "{:,}".format(int(round(value)))
