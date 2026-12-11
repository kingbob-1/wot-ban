# -*- coding: utf-8 -*-
"""2026-12-10 代码审计 core-c 切片（插件安装 / 实时协议 / 战绩 / 配置）的修复判据。

覆盖（逐条对应 ``temp/audit-20261210/core-c.md``）
--------------------------------------------------
- P0-1 畸形消息打死监听线程（``protocol._as_float`` / ``decode_message`` 收口 /
  ``server._run`` 兜底 / ``controller`` 存活看门狗）；
- P0-2 token 旁路（按连接定鉴权等级 + 降级状态不洗白 + ``degraded_count`` 进 stats/状态栏）；
- P0-3 配置半写（原子写 + 读侧兜错 + ``main`` 把加载移进 try）；
- P1-1 ``record_downloaded_entry`` 把「缺 size 的老条目」写成 0；
- P1-2 监听线程里做全量环境探测（启动时解析一次路径，连接只重读文件）；
- P1-3 单连接无空闲超时；
- P1-4 安装先写 token 后复制 wotmod；
- P1-5 ``mismatch`` 分支吞掉版本口径告警；
- P1-6 ``--no-cache`` 仍读写真实库；
- P1-7 只读探测会写 ``config.local.json``；
- 两条文案/口径：``version_updated`` 补「游戏更新后重装一次即可」、``src/live`` 合规口径。

纪律：回环服务器一律**临时端口**；配置/缓存一律 ``tmp_path`` 或 ``:memory:``；
⛔ 不写真实 ``data/wotban.db``、⛔ 不触网、⛔ 不写真实游戏目录。
每条用例都写「弄红」：把实现改坏哪一处会让它变红。
"""
from __future__ import annotations

import json
import socket
import time
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from src import config as config_module
from src import main as main_module
from src import models
from src import plugin_install as pi
from src.live import LiveBattleController, protocol
from src.live.server import EVENT_AUTH_REJECTED, LiveBattleServer
from src.stats import box_client

TOKEN = "0123456789abcdef0123456789abcdef"
VERSION_XML = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    "<version.xml>\n\t<version> v.%s #1005 </version>\n</version.xml>\n"
)
PAYLOAD = b"fake wotmod payload for fix judging"

# conftest 的 autouse 隔离 fixture 会把 ``src.config.load_config`` 换成固定签名的包装
# （只认 config_path / auto_detect / verbose）。本文件的只读用例要验 ``persist_cleanup``
# 这个新参数，因此在**收集期**（fixture 生效前）先抓住原始函数；用例一律传显式 tmp 路径，
# 不涉及用户真实配置。
_REAL_LOAD_CONFIG = config_module.load_config


# ============================================================ 工具
def free_port() -> int:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


def wait_until(predicate, timeout: float = 5.0, interval: float = 0.05) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def send(sock: socket.socket, payload: dict) -> None:
    sock.sendall(protocol.encode_message(payload))


def connect(port: int) -> socket.socket:
    return socket.create_connection(("127.0.0.1", port), timeout=5)


def no_token() -> str:
    """确定的「本机没有 token」provider：绝不读机器上的真实游戏目录。"""
    return ""


def battle_payload(**overrides) -> dict:
    payload = {
        "v": 2,
        "type": "battle_start",
        "battle_id": "fix-20261210",
        "map": "费舍尔湾",
        "own_team": 2,
        "players": [{"vehicle_id": 1, "name": "玩家甲", "dbid": 1, "team": 2}],
        "vehicle_count": 1,
        "token": TOKEN,
    }
    payload.update(overrides)
    return payload


def make_game_dir(root: Path, version: str = "2.4.2.0",
                  xml_version: str = "") -> Path:
    """假游戏目录：version.xml（可指定不同版本）+ ``mods/<version>`` 目录。"""
    game_dir = root / "game"
    (game_dir / "mods" / version).mkdir(parents=True, exist_ok=True)
    text = VERSION_XML % (xml_version or version)
    (game_dir / "version.xml").write_bytes(text.encode("utf-8"))
    return game_dir


def make_project(root: Path) -> Path:
    """假项目根（含空的 plugin_dist）。"""
    project_root = root / "proj"
    (project_root / "plugin_dist").mkdir(parents=True, exist_ok=True)
    return project_root


def make_cfg(project_root: Path, game_dir: Path) -> config_module.Config:
    cfg = config_module.Config(project_root=project_root, game_dir=game_dir)
    cfg.auto_detect = False
    return cfg


@pytest.fixture()
def degrade_server():
    events = []
    instance = LiveBattleServer(
        port=free_port(),
        token_provider=no_token,
        on_message=lambda kind, payload: events.append((kind, payload)),
    )
    ok, message = instance.start()
    assert ok, message
    instance.events = events
    yield instance
    instance.stop()


# ============================================================ P0-1
def test_bad_ts_fields_never_escape_as_raw_exception():
    """P0-1：``ts`` 是字符串/数组/对象/bool 时不得抛裸 ValueError/TypeError。

    弄红：把 ``validate_message`` 的 ``_as_float(...)`` 改回 ``float(data.get("ts") or 0.0)``
    ⇒ 前四个 case 直接抛 ValueError / TypeError，本条必红。
    """
    for bad_ts in ("abc", [1, 2], {"a": 1}, True, None):
        message = protocol.decode_message(
            json.dumps({"v": 2, "type": "hello", "ts": bad_ts}).encode("utf-8")
        )
        assert message["ts"] == 0.0, "非法 ts 必须兜成 0.0：%r" % (bad_ts,)
    # 正常数值仍然照读
    ok = protocol.decode_message(
        json.dumps({"v": 2, "type": "hello", "ts": 123.5}).encode("utf-8"))
    assert ok["ts"] == 123.5


def test_structure_errors_are_protocol_error_not_bare():
    """P0-1：结构非法一律 ``ProtocolError``（调用方只需捕一种异常）。

    弄红：让 ``decode_message`` 只包 ``json.loads``（旧行为）⇒ ``v: true`` / 坏 players
    会抛裸异常或走通 v1，本条必红。
    """
    # bool 版本号不得被当成 v1（int(True) == 1 是 P0-2 的旁路之一）
    with pytest.raises(protocol.ProtocolError):
        protocol.decode_message(b'{"v": true, "type": "hello"}')
    with pytest.raises(protocol.ProtocolError):
        protocol.decode_message(b'{"v": 2, "type": "battle_start", "players": {}}')
    with pytest.raises(protocol.ProtocolError):
        protocol.decode_message(b'{"v": 2, "type": "unknown_type"}')


def test_listener_thread_survives_bad_message(degrade_server):
    """P0-1：一条畸形消息之后监听线程必须还活着、还能收下一局名册。

    弄红：去掉 ``_run`` / ``_handle_client`` 的兜底并把 ``_as_float`` 改回裸 ``float()``
    ⇒ 线程被打死，后面那条合法 battle_start 永不进业务链路，本条必红。
    """
    client = connect(degrade_server.port)
    try:
        client.sendall(b'{"v": 1, "type": "hello", "ts": "not-a-number"}\n')
        time.sleep(0.2)
        assert degrade_server.is_running is True, "畸形消息不得打死监听线程"
        send(client, {"v": 1, "type": "battle_start", "battle_id": "after-bad",
                      "players": [{"name": "甲", "dbid": 1}]})
        assert wait_until(
            lambda: (degrade_server.latest_battle() or {}).get("battle_id") == "after-bad"
        ), "畸形消息之后仍必须收得到下一局"
    finally:
        client.close()


def test_controller_status_goes_error_after_listener_dies():
    """P0-1：监听线程死了，``status()`` 必须从 ``listening:`` 纠正成 ``error:``。

    这里直接停 server（模拟「线程被打死但 controller 状态没刷新」）。
    弄红：去掉 ``_guard_listener_alive`` ⇒ 状态永远是 ``listening:<port>``（界面假报监听中），
    本条必红。
    """
    controller = LiveBattleController(port=free_port(), token_provider=no_token)
    statuses = []
    controller.status_changed.connect(
        lambda text: statuses.append(text), Qt.ConnectionType.DirectConnection)
    assert controller.start() is True
    assert controller.status().startswith("listening:")
    controller._server.stop()  # 绕过 controller.stop()：状态仍停在 listening
    status = controller.status()
    assert status.startswith("error:"), status
    assert "监听" in status or "退出" in status
    assert statuses[-1] == status, "纠正状态必须再发一次 status_changed"


# ============================================================ P0-2
def _token_server(events: list) -> LiveBattleServer:
    instance = LiveBattleServer(
        port=free_port(), token=TOKEN,
        on_message=lambda kind, payload: events.append((kind, payload)))
    ok, message = instance.start()
    assert ok, message
    return instance


def test_degraded_state_is_not_washed_by_later_valid_message():
    """P0-2：先放行一条 v1（降级）再来一条合法 token 消息，降级状态**不得被洗白**。

    弄红：``_dispatch`` 成功分支无条件 ``self._auth_mode = AUTH_MODE_TOKEN``（旧行为）
    ⇒ 第二次断言里的 ``no_auth`` 变 ``token``，本条必红。
    """
    events: list = []
    server = _token_server(events)
    try:
        client = connect(server.port)
        try:
            send(client, {"v": 1, "type": "hello", "mod_version": "0.1.1"})
            assert wait_until(lambda: server.stats()["auth"]["degraded"] == 1)
            assert server.auth_mode() == protocol.AUTH_MODE_NO_AUTH
            send(client, battle_payload())
            assert wait_until(lambda: server.latest_battle() is not None)
            assert server.auth_mode() == protocol.AUTH_MODE_NO_AUTH, "降级状态被洗白了"
            assert server.stats()["auth"]["degraded"] == 1
            assert "无鉴权" in server.auth_note()
        finally:
            client.close()
    finally:
        server.stop()


def test_same_connection_cannot_downgrade_after_token_auth():
    """P0-2：本连接用合法 token 通过后，同一连接再发「自称 v1 / 无 token」必须被拒。

    弄红：删掉 ``_dispatch`` 里的 ``AUTH_REJECT_DOWNGRADE`` 分支（旧行为）⇒ 那条 v1
    heartbeat 会被降级放行，``last_reject`` 不是 downgrade 且 ``degraded`` 变 1，本条必红。
    """
    events: list = []
    server = _token_server(events)
    try:
        client = connect(server.port)
        try:
            send(client, battle_payload())
            assert wait_until(lambda: server.latest_battle() is not None)
            assert server.auth_mode() == protocol.AUTH_MODE_TOKEN
            send(client, {"v": 1, "type": "heartbeat", "battle_id": "x", "seq": 1})
            assert wait_until(
                lambda: server.stats()["auth"]["last_reject"] == protocol.AUTH_REJECT_DOWNGRADE
            ), server.stats()["auth"]
            assert server.stats()["auth"]["degraded"] == 0, "不该把伪造消息算成放行"
            # 2026-12-10 文档成员补：``_dispatch`` 先把 last_reject 写进锁内统计、再调
            # ``_notify`` 发事件 —— 两条语句之间没有 happens-before，全量回归（机器负载高）
            # 时 stats 已被读到、事件回调还没跑完 ⇒ 原来的一枪 ``assert any(...)`` 会偶发红
            # （单跑 21/21 绿、全量跑第 1 轮红第 2 轮绿，属竞态不是回归）。改成等事件到位：
            assert wait_until(lambda: any(kind == EVENT_AUTH_REJECTED for kind, _ in events)), \
                events
        finally:
            client.close()
    finally:
        server.stop()


def test_controller_keeps_degraded_count_for_status_bar():
    """P0-2：降级条数要能常驻显示（``degraded_count()`` + ``auth_note()`` + stats）。

    弄红：去掉 ``_mark_no_auth`` 里的 ``_auth_degraded_count += 1`` / ``auth_note`` 的累计拼接
    ⇒ ``degraded_count() == 2`` 与「2 条未鉴权消息」都拿不到，本条必红。
    """
    controller = LiveBattleController(port=free_port(), token_provider=no_token)
    texts = []
    controller.auth_state_changed.connect(
        lambda text: texts.append(text), Qt.ConnectionType.DirectConnection)
    assert controller.start() is True
    try:
        client = connect(controller.port)
        try:
            send(client, {"v": 1, "type": "heartbeat", "battle_id": "a", "seq": 1})
            send(client, {"v": 1, "type": "heartbeat", "battle_id": "a", "seq": 2})
            assert wait_until(lambda: controller.degraded_count() == 2)
            assert "无鉴权" in controller.auth_note()
            assert "2 条未鉴权消息" in controller.auth_note()
            assert controller.stats()["server"]["auth"]["degraded"] == 2
            assert any("未鉴权" in text for text in texts), texts
        finally:
            client.close()
    finally:
        controller.stop()


# ============================================================ P0-3
def test_save_config_failure_does_not_truncate_existing_file(tmp_path, monkeypatch):
    """P0-3：写配置失败（模拟写盘途中出异常）不得留下截断的 ``config.local.json``。

    弄红：把 ``_atomic_write_text`` 换回 ``target.write_text(...)`` ⇒ 目标文件先被清空再抛，
    内容断言必红。
    """
    target = tmp_path / "config.local.json"
    cfg = config_module.Config(project_root=tmp_path)
    cfg.ui_theme = "dark"
    config_module.save_config(cfg, target)
    before = target.read_text(encoding="utf-8")
    assert '"ui_theme": "dark"' in before

    def boom(*args, **kwargs):
        raise OSError("模拟写盘途中断电")

    cfg.ui_theme = "light"
    monkeypatch.setattr(config_module.os, "fsync", boom)
    with pytest.raises(OSError):
        config_module.save_config(cfg, target)
    assert target.read_text(encoding="utf-8") == before, "半写把原配置截断了"
    assert not (tmp_path / "config.local.json.tmp").exists(), "必须清理临时文件"


def test_load_config_tolerates_broken_json(tmp_path):
    """P0-3：坏 JSON 不再抛异常（旧行为让 ``main`` 带英文 traceback 起不来）。

    弄红：``load_config`` 里去掉 ``except ValueError`` ⇒ 本条的 ``load_config`` 直接抛
    ``ValueError``，必红。
    """
    target = tmp_path / "config.local.json"
    target.write_text('{"ui_theme": "dark",', encoding="utf-8")
    with pytest.warns(UserWarning):
        cfg = config_module.load_config(target, auto_detect=False)
    assert isinstance(cfg, config_module.Config)
    assert not target.exists(), "损坏文件应改名留证（不删）"
    broken = list(tmp_path.glob("config.local.json.broken-*"))
    assert broken, "必须留下 .broken-<时间戳> 证据文件"


def test_main_turns_config_crash_into_chinese_message(monkeypatch, capsys):
    """P0-3：``main`` 里配置加载已在 try 内（失败给中文提示 + 退出码 1，不裸崩）。

    弄红：把 ``cfg = load_config(...)`` 移回 try 之外 ⇒ 异常直接冒出 ``main``，
    ``pytest.raises`` 外的断言全红。
    """

    def boom(*args, **kwargs):
        raise ValueError("配置文件不是合法 JSON")

    monkeypatch.setattr(main_module, "load_config", boom)
    code = main_module.main(["--version"])
    out = capsys.readouterr().out
    assert code == 1
    assert "读取配置失败" in out


# ============================================================ P1-1
def test_record_downloaded_entry_keeps_unknown_size_unknown(tmp_path):
    """P1-1：登记别的文件时，「缺 size 的老条目」必须保持「未知」，不得被写成 0。

    弄红：``build_plugin_index`` 的 ``size`` 兜回 ``0``（旧行为）⇒ 该条目 ``size: 0``，
    ``_verify_local_candidate`` 报「期望 0 字节」，本条必红。
    """
    dist = tmp_path / "plugin_dist"
    dist.mkdir()
    wotmod = dist / "wotban_bridge_1.0.0_2.4.2.0.wotmod"
    wotmod.write_bytes(PAYLOAD)
    # 手写/老脚本生成的条目：只有文件名（没有 size / sha256）
    (dist / "index.json").write_text(
        json.dumps({"schema": 1, "updated_at": "2026-12-01",
                    "plugins": [{"file": wotmod.name}]}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    assert pi._verify_local_candidate(wotmod, pi.load_plugin_index(dist))[0] is True

    written = pi.record_downloaded_entry(
        dist, "wotban_bridge_1.0.0_2.4.2.1.wotmod", "a" * 64, 10)
    assert written
    index = pi.load_plugin_index(dist)
    entry = next(item for item in index["plugins"] if item["file"] == wotmod.name)
    assert "size" not in entry, "缺失 size 不许物化成 0：%r" % (entry,)
    assert "sha256" not in entry, "缺失 sha256 不许物化成空串：%r" % (entry,)
    ok, detail = pi._verify_local_candidate(wotmod, index)
    assert ok is True, "回写其它文件不得让本地包校验失败：%s" % detail


# ============================================================ P1-2
def test_token_provider_not_called_for_each_connection(tmp_path):
    """P1-2：token 环境探测只在 ``start()`` 一次；新连接不得再跑整条探测链。

    弄红：``_handle_client`` 里改回 ``_refresh_token("新连接")``（旧行为）⇒ 两个连接后
    ``provider`` 调用次数 = 3，本条必红。
    """
    token_file = tmp_path / "wotban_bridge.token"
    token_file.write_text(TOKEN + "\n", encoding="utf-8")
    calls = {"provider": 0, "file": 0}

    def provider() -> str:
        calls["provider"] += 1
        return TOKEN

    def file_provider():
        calls["file"] += 1
        return str(token_file)

    server = LiveBattleServer(port=free_port(), token_provider=provider,
                              token_file_provider=file_provider)
    ok, message = server.start()
    assert ok, message
    try:
        for expected in (1, 2):
            client = connect(server.port)
            try:
                send(client, battle_payload())
                assert wait_until(lambda: server.stats()["messages"] >= expected)
            finally:
                client.close()
            assert wait_until(lambda: server.connected is False)
        assert calls["provider"] == 1, "新连接不得再跑全量 token 探测：%r" % (calls,)
        assert calls["file"] == 1, "路径只解析一次：%r" % (calls,)
    finally:
        server.stop()


def test_new_connection_reads_token_file_written_after_start(tmp_path):
    """P1-2：装完插件（token 文件后出现）在下一个连接就生效 —— 只重读文件、不再探测。

    弄红：把 ``_refresh_token_for_connection`` 改成「只在 start 时读一次、连接不刷新」
    ⇒ 后写入的 token 拿不到，``auth_mode`` 永远不是 token，本条必红。
    """
    token_file = tmp_path / "wotban_bridge.token"
    server = LiveBattleServer(
        port=free_port(), token_provider=no_token,
        token_file_provider=lambda: str(token_file))
    ok, message = server.start()
    assert ok, message
    try:
        assert server.token_present() is False
        token_file.write_text(TOKEN + "\n", encoding="utf-8")  # 相当于「刚装完插件」
        client = connect(server.port)
        try:
            send(client, battle_payload())
            assert wait_until(lambda: server.latest_battle() is not None)
            assert server.auth_mode() == protocol.AUTH_MODE_TOKEN
            assert server.stats()["auth"]["degraded"] == 0
        finally:
            client.close()
    finally:
        server.stop()


def test_resolve_bridge_token_path_works_without_token_file(tmp_path):
    """P1-2：路径解析与「token 文件是否存在」无关（启动时解析一次的前提）。

    弄红：把 ``resolve_bridge_token_path`` 改成「文件不存在就返回 None」⇒ 首次启动
    （还没装插件）就永远拿不到路径，本条必红。
    """
    game_dir = make_game_dir(tmp_path, "2.4.2.0")
    project_root = make_project(tmp_path)
    cfg = make_cfg(project_root, game_dir)
    path = pi.resolve_bridge_token_path(cfg=cfg, project_root=project_root)
    assert path is not None
    assert Path(path) == game_dir / "mods" / "2.4.2.0" / pi.BRIDGE_TOKEN_FILE_NAME
    assert not Path(path).exists(), "此时 token 文件还不存在"
    assert pi.resolve_bridge_token(cfg=cfg, project_root=project_root) == ""


# ============================================================ P1-3
def test_idle_connection_is_released_and_next_client_is_served():
    """P1-3：不发一个字节的连接不能永久占住监听（空闲超时后会释放）。

    弄红：把 ``socket.timeout`` 分支改回单纯的 ``continue``（旧行为）⇒ 连接永远不释放，
    ``connected`` 一直 True、第二个客户端进不来，本条必红。
    """
    server = LiveBattleServer(port=free_port(), token_provider=no_token,
                              idle_timeout_s=0.6)
    ok, message = server.start()
    assert ok, message
    try:
        idle = connect(server.port)
        try:
            assert wait_until(lambda: server.connected is True)
            assert wait_until(lambda: server.connected is False, timeout=6.0), \
                "空闲连接没有被释放"
            assert "空闲" in server.last_error()
            client = connect(server.port)
            try:
                send(client, {"v": 1, "type": "battle_start", "battle_id": "idle-2",
                              "players": [{"name": "乙", "dbid": 2}]})
                assert wait_until(
                    lambda: (server.latest_battle() or {}).get("battle_id") == "idle-2")
            finally:
                client.close()
        finally:
            idle.close()
    finally:
        server.stop()


# ============================================================ P1-4
def test_copy_failure_leaves_no_token_in_game_dir(tmp_path, monkeypatch):
    """P1-4：复制 wotmod 失败时，游戏目录里不得留下 token（失败路径零写入）。

    弄红：把 ``ensure_bridge_token`` 移回复制之前（旧行为）⇒ token 文件已落盘，本条必红。
    """
    project_root = make_project(tmp_path)
    game_dir = make_game_dir(tmp_path, "2.4.2.0")
    (project_root / "plugin_dist" / "wotban_bridge_1.0.0_2.4.2.0.wotmod").write_bytes(PAYLOAD)

    def fake_copy(source, target):
        return False, "复制插件文件失败：模拟保存失败/磁盘只读"

    monkeypatch.setattr(pi, "_copy_file_atomic", fake_copy)
    result = pi.install_plugin(cfg=make_cfg(project_root, game_dir),
                               project_root=project_root)
    assert result["ok"] is False, result
    token_path = pi.bridge_token_path(game_dir, "2.4.2.0")
    assert token_path is not None
    assert not Path(token_path).exists(), "复制失败时不得留下 token：%s" % token_path
    assert not list((game_dir / "mods" / "2.4.2.0").glob("*.wotmod"))


# ============================================================ P1-5
def test_mismatch_state_includes_version_xml_warning(tmp_path):
    """P1-5：已装插件全不匹配时，状态文案也必须带上 ``version.xml`` 与 mods 冲突的告警。

    弄红：把该分支 ``message`` 末尾的 ``%s`` / ``warning_suffix`` 去掉（旧行为）
    ⇒ 文案里没有「version.xml 写的是」，本条必红。
    """
    project_root = make_project(tmp_path)
    game_dir = make_game_dir(tmp_path, "2.4.2.1", xml_version="2.4.2.0")
    (game_dir / "mods" / "2.4.2.1" / "wotban_bridge_0.1.1_2.4.2.0.wotmod").write_bytes(PAYLOAD)
    state = pi.detect_plugin_state(cfg=make_cfg(project_root, game_dir),
                                   project_root=project_root)
    assert state.reason == pi.REASON_MISMATCH, state
    assert "version.xml 写的是" in state.message, state.message
    assert "2.4.2.0" in state.message


# ============================================================ P1-6
def test_no_cache_never_creates_or_touches_real_db(tmp_path):
    """P1-6：``use_cache=False``（CLI ``--no-cache``）不得建/写用户真实库。

    弄红：``_connection()`` 里去掉 ``use_cache`` 判断（旧行为）⇒ 写缓存时真库被创建，
    ``db_path.exists()`` 变 True，本条必红。
    """
    db_path = tmp_path / "real" / "wotban.db"
    cfg = config_module.Config(project_root=tmp_path, db_path=db_path,
                               data_dir=tmp_path / "data", log_dir=tmp_path / "log")
    cfg.auto_detect = False
    client = box_client.BoxClient(config=cfg, session=object(), use_cache=False)
    try:
        stats = models.BattleStats(arena_id="9", replay_id=None, fetched_at="2026-12-10T12:00:00",
                                   source="box", status=models.STATS_STATUS_OK,
                                   players=[], raw_json="{}")
        client._cache_put_battle_stats(stats)
        assert client._conn is None, "no-cache 不许自建真实库连接"
        assert not db_path.exists(), "no-cache 写缓存不得创建真实库文件"
        assert client._connection() is client._connection(), "缓存连接应是同一个一次性内存库"
    finally:
        client.close()


# ============================================================ P1-7
def test_readonly_config_load_does_not_write(tmp_path):
    """P1-7：只读路径（``persist_cleanup=False``）不得重写 ``config.local.json``。

    弄红：``load_config`` 忽略 ``persist_cleanup`` 参数（旧行为）⇒ 加载即摘键写盘，
    「文件内容不变」断言必红。
    """
    target = tmp_path / "config.local.json"
    original = {"app_name": "旧名字", "app_version": "0.9.0", "ui_theme": "dark"}
    target.write_text(json.dumps(original, ensure_ascii=False, indent=2) + "\n",
                      encoding="utf-8")
    before = target.read_text(encoding="utf-8")
    cfg = _REAL_LOAD_CONFIG(target, auto_detect=False, persist_cleanup=False)
    assert target.read_text(encoding="utf-8") == before, "只读探测写盘了"
    assert cfg.ui_theme == "dark"
    assert cfg.app_name != "旧名字", "程序常量不取配置文件"

    # 正常启动路径（默认 True）仍会静默收敛掉残留键
    _REAL_LOAD_CONFIG(target, auto_detect=False)
    after = json.loads(target.read_text(encoding="utf-8"))
    assert "app_name" not in after and "app_version" not in after
    assert after["ui_theme"] == "dark"


# ============================================================ 文案 / 口径
def test_version_updated_message_says_reinstall_once(tmp_path):
    """文案①：游戏版本更新后的提示必须含「游戏更新后重装一次即可」。

    弄红：删掉这句 ⇒ 本条必红。
    """
    project_root = make_project(tmp_path)
    game_dir = make_game_dir(tmp_path, "2.4.2.1")
    (game_dir / "mods" / "2.4.2.0").mkdir(parents=True, exist_ok=True)
    (game_dir / "mods" / "2.4.2.0" / "wotban_bridge_1.0.0_2.4.2.0.wotmod").write_bytes(PAYLOAD)
    state = pi.detect_plugin_state(cfg=make_cfg(project_root, game_dir),
                                   project_root=project_root)
    assert state.reason == pi.REASON_VERSION_UPDATED, state
    assert "游戏更新后重装一次即可" in state.message, state.message


def test_live_package_states_compliance_wording():
    """文案②：``src/live`` 的合规口径是新版（信息展示类 / 只读 / 不提供战斗优势）。

    弄红：把 ``src/live/__init__.py`` 的 docstring 改回旧口径 ⇒ 本条必红。
    """
    from src import live

    doc = live.__doc__ or ""
    assert "信息展示类" in doc
    assert "只读" in doc
    assert "不提供任何战斗优势" in doc
    assert "不修改游戏数据" in doc
