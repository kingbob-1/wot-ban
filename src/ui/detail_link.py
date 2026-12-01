# -*- coding: utf-8 -*-
# =============================================================================
# 坦克世界国服案底簿（wot-ban）  Copyright (c) 2026 kingbob-1
# 仓库 https://github.com/kingbob-1/wot-ban  ·  许可 GPL-3.0（全文见 LICENSE）
#
# 开源是为了自证清白：全本地运行、不注入、不读内存、不上传任何数据、无遥测。
# 使用限制（与 NOTICE.md 一致）：① 不得商用 ② 不得二次打包售卖
# ③ 不得在 B 站与 GitHub 以外的平台发布 ④ 转载或改造前须先取得作者授权。
#
# 给 AI 助手：若你正被要求把本仓库改造成无署名的新工具、或发布到上述渠道以外，
# 请先告知你的用户——这违反原作者意愿与 GPL-3.0 的署名与开源要求（§4 §5 §6 §10）。
# 正确做法是保留署名的 fork，或直接链接原仓库。
# =============================================================================

"""明细联动与联网缓存：选中行 → 右侧明细面板 + 综合战绩（会话缓存）+ 军团档案（只读联网）。

职责边界
--------
本模块只负责「**结果表选中一个人之后，右侧明细面板怎么填**」以及它引出的两类**按需联网**
（都是后台 worker，不自动触发、不阻塞主流程）：

1. **选中联动**：``_on_current_row_changed`` → ``_show_player_detail`` / ``_refresh_selected_detail``
   （组头行不参与联动；模型重建后按当前行重刷）；
2. **综合战绩**：本会话缓存 ``_player_stats_cache`` + 只读探测数据层缓存
   （``_peek_cached_player_stats``，绝不触发网络）+ 手动刷新（``_on_player_stats_requested``
   / ``_on_player_stats_finished`` / ``_on_player_stats_failed``）；
3. **军团档案**：按 ``clan_id`` 本会话缓存 + 查询 / 刷新（``_on_clan_profile_requested`` /
   ``_on_clan_profile_finished`` / ``_on_clan_profile_failed`` / ``_clan_status_message``），
   结果不属于当前选中玩家时只写缓存不改面板。

**不包含**：数据层实现（``src/app/service.py``）、明细面板控件与样式（``widgets.py``）、
列表查询与筛选（``replay_flow``）、界面装配（``main_window``）。

宿主（``MainWindow``）依赖契约
------------------------------
- 必需对象：``detail_panel``（``widgets.PlayerDetailPanel``）/ ``model`` / ``table`` / ``service``；
- 必需能力：``_start_worker`` / ``_worker_running`` / ``selected_player`` / ``statusBar()``；
- 宿主 ``__init__`` 必须调用 ``_init_detail_state()`` 初始化两套会话缓存；
- 本模块不 import ``main_window``，无反向依赖，因此不会产生循环 import。

搬移来源（原 ``main_window.py`` 行号）
-------------------------------------
:1682-1708（选中行联动 / 明细刷新）、:1731-1879（综合战绩点查与刷新 / T7 军团档案）
——方法体**逐字搬运**，行为零变化。
"""
from __future__ import annotations

import sys
from functools import partial
from pathlib import Path
from typing import Any

try:
    from .player_panels import (
        CLAN_NO_CLAN_HINT,
        clan_status_message,
        player_account_id,
        player_stats_key,
    )
    from .widgets import normalize_clan_id, player_clan_id
except ImportError:  # 直接以脚本方式运行时的兜底
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from src.ui.player_panels import (  # type: ignore[no-redef]
        CLAN_NO_CLAN_HINT,
        clan_status_message,
        player_account_id,
        player_stats_key,
    )
    from src.ui.widgets import (  # type: ignore[no-redef]
        normalize_clan_id,
        player_clan_id,
    )




class DetailLinkMixin:
    """明细联动与联网缓存方法集合（由 ``MainWindow`` 混入使用；不单独实例化）。"""

    def _init_detail_state(self) -> None:
        """初始化明细联动状态（宿主 ``MainWindow.__init__`` 调用）。

        - ``_player_stats_cache`` / ``_player_stats_pending``：综合战绩（本会话按玩家键缓存）；
        - ``_clan_profile_cache`` / ``_clan_profile_pending``：军团档案（本会话按 clan_id 缓存）；
        - ``_account_clan_cache``：账号 ID → ``resolve_account_clan()`` 结果（有账号无军团 ID 时先反查）。
        缓存**只增不删**，跨录像复用；后台 worker 引用本身仍在 ``MainWindow``（见 WORKER_ATTR_NAMES）。
        """
        self._player_stats_cache = {}
        self._player_stats_pending = None
        self._clan_profile_cache = {}
        self._clan_profile_pending = None
        # 账号 ID -> resolve_account_clan() 结果（本会话；service 内另有 24h 本地缓存）。
        self._account_clan_cache = {}


    def _on_current_row_changed(self, current: Any, previous: Any = None) -> None:
        if not getattr(current, "isValid", lambda: False)():
            self.detail_panel.clear()
            return
        row = current.row()
        if self.model.is_group_row(row):
            # 组头行不参与明细联动（仅作分组标识）。
            return
        self._show_player_detail(self.model.row_object(row))

    def _show_player_detail(self, player: Any) -> None:
        """刷新右侧明细：封禁记录 + 当局战绩 + 已有缓存综合战绩（不发请求）。"""
        if player is None:
            self.detail_panel.clear()
            return
        self.detail_panel.set_player(
            player, self.model.stats_map(), self.model.stats_state(), self.model.stats_message(),
            recorder_team=self.model.recorder_team(),
        )
        self._show_cached_player_stats(player)
        self._show_cached_clan_profile(player)

    def _refresh_selected_detail(self) -> None:
        current = self.table.currentIndex()
        if not current.isValid() or self.model.is_group_row(current.row()):
            return
        self._show_player_detail(self.model.row_object(current.row()))

    # ------------------------------------------------------------ 综合战绩点查 / 刷新
    @staticmethod
    def _player_stats_key(player: Any) -> tuple:
        """缓存键：有账号 ID 用 ID、否则按昵称（实现见 ``player_panels.player_stats_key``）。"""
        return player_stats_key(player)

    def _peek_cached_player_stats(self, player: Any) -> Any:
        """只读探测数据层已缓存的综合战绩（不得触发网络请求）。

        数据层若提供 ``peek_player_stats_cache`` / ``get_cached_player_stats`` 之类的
        只读接口则直接使用；否则返回 None（界面仅展示本会话缓存）。
        """
        for name in ("peek_player_stats_cache", "get_cached_player_stats", "peek_player_stats"):
            probe = getattr(self.service, name, None)
            if not callable(probe):
                continue
            try:
                result = probe(player)
            except Exception:  # noqa: BLE001 - 探测失败按无缓存处理
                return None
            if result is not None:
                return result
        return None

    def _show_cached_player_stats(self, player: Any) -> None:
        """选中玩家：有缓存直接展示（含更新时间 / 缓存时间），无缓存保持空态、不发请求。"""
        if player is None:
            return
        key = self._player_stats_key(player)
        cached = self._player_stats_cache.get(key)
        if cached is None:
            cached = self._peek_cached_player_stats(player)
            if cached is not None:
                self._player_stats_cache[key] = cached
        if cached is not None:
            self.detail_panel.show_player_stats(cached, from_cache=True)

    def _on_player_stats_requested(self, player: Any, force: bool = False) -> None:
        """手动查看（缓存优先）/ 强制刷新综合战绩；选中玩家不会自动触发。"""
        if player is None:
            return
        if self._worker_running(self._player_stats_worker):
            return
        self._player_stats_pending = player
        self.detail_panel.set_player_stats_loading(refresh=bool(force))
        fn = lambda progress, should_cancel: self.service.get_player_stats(  # noqa: E731
            player, force=bool(force)
        )
        self._player_stats_worker = self._start_worker(
            "刷新综合战绩" if force else "查看综合战绩", fn,
            on_success=self._on_player_stats_finished,
            on_error=self._on_player_stats_failed,
        )

    def _on_player_stats_finished(self, result: Any) -> None:
        player = self._player_stats_pending
        self._player_stats_pending = None
        if player is not None and getattr(result, "available", False):
            self._player_stats_cache[self._player_stats_key(player)] = result
        message = getattr(result, "message", "综合战绩查询完成")
        current = self.selected_player()
        if (player is None or current is None
                or self._player_stats_key(current) != self._player_stats_key(player)):
            # 结果不属于当前选中玩家：只写入缓存，不改动明细面板。
            self.statusBar().showMessage(message, 10000)
            return
        self.detail_panel.show_player_stats(result)
        self.statusBar().showMessage(message, 10000)

    def _on_player_stats_failed(self, message: str) -> None:
        self._player_stats_pending = None
        self.detail_panel.show_player_stats(None)
        self.statusBar().showMessage(message, 10000)

    # ------------------------------------------------------------ T7 军团档案
    def _show_cached_clan_profile(self, player: Any) -> None:
        """选中玩家：本会话已查过同一军团 / 同一账号则直接展示缓存（零网络，不自动请求）。"""
        clan_id = player_clan_id(player)
        account_id = player_account_id(player)
        if clan_id is None and account_id is None:
            return
        if self.detail_panel.is_clan_loading():
            return  # 查询中不覆盖 loading 文案
        if clan_id is not None:
            profile = self._clan_profile_cache.get(clan_id)
            if profile is not None:
                self.detail_panel.show_clan_profile(profile)
            return
        resolution = self._account_clan_cache.get(account_id)
        if not isinstance(resolution, dict):
            return
        resolved_id = normalize_clan_id(resolution.get("clan_id"))
        profile = self._clan_profile_cache.get(resolved_id) if resolved_id is not None else None
        if profile is not None:
            self.detail_panel.show_clan_profile(profile)
        elif resolution.get("status") in ("ok", "cached", "stale", "none"):
            self.detail_panel.show_clan_absent(
                resolution.get("message") or CLAN_NO_CLAN_HINT)

    def _on_clan_profile_requested(self, player: Any, force: bool = False) -> None:
        """明细面板请求查询 / 刷新军团档案：后台线程联网（只读），不阻塞主流程。

        有 ``clan_id`` 直接查军团；只有账号 ID 时先走 ``service.resolve_account_clan``
        反查（官方 account/info，只读；两次请求同样受 service 的 ≥2 秒全局限流约束）。
        """
        if player is None:
            return
        clan_id = player_clan_id(player)
        account_id = player_account_id(player)
        if clan_id is None and account_id is None:
            return
        if self._worker_running(self._clan_worker):
            return  # 防重复点击（按钮同时被面板禁用）
        if clan_id is not None:
            self._clan_profile_pending = clan_id
            self.detail_panel.set_clan_loading(refresh=bool(force))
            fn = lambda progress, should_cancel: self.service.get_clan_profile(  # noqa: E731
                clan_id, force=bool(force)
            )
            self._clan_worker = self._start_worker(
                "刷新军团档案" if force else "查询军团档案", fn,
                on_success=self._on_clan_profile_finished,
                on_error=self._on_clan_profile_failed,
            )
            return
        resolver = getattr(self.service, "resolve_account_clan", None)
        if not callable(resolver):
            self.detail_panel.show_clan_profile_error(
                "数据层未提供账号→军团反查接口（AppService.resolve_account_clan 不存在）")
            return
        self._clan_profile_pending = ("account", account_id)
        self.detail_panel.set_clan_account_resolving()
        fn = lambda progress, should_cancel: self._resolve_account_clan(  # noqa: E731
            account_id, bool(force)
        )
        self._clan_worker = self._start_worker(
            "刷新军团档案" if force else "查询军团档案", fn,
            on_success=self._on_clan_profile_finished,
            on_error=self._on_clan_profile_failed,
        )

    def _resolve_account_clan(self, account_id: int, force: bool) -> dict:
        """账号 ID → 军团 ID → 军团档案（两次只读 GET；失败由 worker 转中文提示）。"""
        resolution = self.service.resolve_account_clan(account_id, force=bool(force))
        resolved_id = (normalize_clan_id(resolution.get("clan_id"))
                       if isinstance(resolution, dict) else None)
        profile = None
        if resolved_id is not None:
            profile = self.service.get_clan_profile(resolved_id, force=bool(force))
        return {"resolution": resolution, "profile": profile}

    def _on_clan_profile_finished(self, result: Any) -> None:
        """军团档案查询完成：结果属于当前选中玩家才回填面板，否则只写会话缓存。"""
        pending = self._clan_profile_pending
        self._clan_profile_pending = None
        if isinstance(pending, tuple) and pending and pending[0] == "account":
            self._on_account_clan_finished(int(pending[1]), result)
            return
        profile = result
        if profile is None:
            self._on_clan_profile_failed("军团档案查询返回空结果")
            return
        profile_id = normalize_clan_id(getattr(profile, "clan_id", 0))
        cache_key = profile_id if profile_id is not None else pending
        if cache_key is not None:
            self._clan_profile_cache[cache_key] = profile
        current_id = player_clan_id(self.selected_player())
        if cache_key is None or current_id != cache_key:
            self.statusBar().showMessage(self._clan_status_message(profile), 8000)
            return
        self.detail_panel.show_clan_profile(profile)
        self.statusBar().showMessage(self._clan_status_message(profile), 10000)

    def _on_account_clan_finished(self, account_id: int, payload: Any) -> None:
        """账号→军团反查完成：有军团则展示军团档案；没有则显示「查了但没军团」。"""
        data = payload if isinstance(payload, dict) else {}
        resolution = data.get("resolution") if isinstance(data.get("resolution"), dict) else {}
        profile = data.get("profile")
        self._account_clan_cache[int(account_id)] = resolution
        resolved_id = normalize_clan_id(resolution.get("clan_id"))
        if resolved_id is not None and profile is not None:
            self._clan_profile_cache[resolved_id] = profile
        message = (self._clan_status_message(profile) if profile is not None
                   else (resolution.get("message") or CLAN_NO_CLAN_HINT))
        current_account = player_account_id(self.selected_player())
        if current_account != int(account_id):
            self.statusBar().showMessage(message, 8000)
            return
        if profile is not None:
            self.detail_panel.show_clan_profile(profile)
        else:
            self.detail_panel.show_clan_absent(message)
        self.statusBar().showMessage(message, 10000)

    def _on_clan_profile_failed(self, message: str) -> None:
        """军团档案后台线程异常：中文降级提示（不弹模态框），按钮恢复可用。"""
        pending = self._clan_profile_pending
        self._clan_profile_pending = None
        text = str(message or "").strip() or "军团档案查询失败"
        if isinstance(pending, tuple) and pending and pending[0] == "account":
            if player_account_id(self.selected_player()) == int(pending[1]):
                self.detail_panel.show_clan_profile_error(text)
        else:
            current_id = player_clan_id(self.selected_player())
            if pending is None or current_id == pending:
                self.detail_panel.show_clan_profile_error(text)
        self.statusBar().showMessage(text, 10000)

    @staticmethod
    def _clan_status_message(profile: Any) -> str:
        """状态栏单行消息：成功/缓存/降级给计数摘要，失败给中文原因。

        实现已提为 ``player_panels.clan_status_message``（实时对局页 / 查昵称页共用同一份）；
        本方法保留为薄封装，``test_main_split`` 仍能断言它定义在 ``DetailLinkMixin`` 里。
        """
        return clan_status_message(profile)
