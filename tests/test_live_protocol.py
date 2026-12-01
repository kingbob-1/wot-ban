# -*- coding: utf-8 -*-
"""对局中实时协议测试（JSON Lines v1/v2 解码 / 校验 / 回环 token 鉴权 / 两端一致性）。

覆盖两件事：
1. **接收端**（``src/live/protocol.py``）：v2 必须带 token、伪造 token 必须被拒、
   ``hmac.compare_digest`` 真的被调用、v1 老插件走显式降级；
2. **发送端**（``plugin/mod/.../wotban_bridge/{config,protocol}.py``，Python 2.7 源码）：
   有 token ⇒ v2 + token 字段；无 token ⇒ 自动降级 v1；两端兜在一起能跑通。

弄红法见各用例 docstring（每条都写明「怎么弄红」）。
"""

import json
import sys

import pytest

from src.live import protocol

PROJECT_ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
MOD_CLIENT_DIR = (
    PROJECT_ROOT / "plugin" / "mod" / "wotban_bridge" / "src" / "res" / "scripts" / "client"
)
TOKEN = "0123456789abcdef0123456789abcdef"
OTHER_TOKEN = "ffffffffffffffffffffffffffffffff"


# ============================================================ 两端加载工具
def _load_mod_package():
    """把插件（Py2.7 源码，同时兼容 Py3）的协议/配置模块加载进来（不启动任何东西）。"""
    if not MOD_CLIENT_DIR.is_dir():
        pytest.skip("插件源码目录不存在：%s" % MOD_CLIENT_DIR)
    if str(MOD_CLIENT_DIR) not in sys.path:
        sys.path.insert(0, str(MOD_CLIENT_DIR))
    from wotban_bridge import config as mod_config  # noqa: PLC0415 - 需要先改 sys.path
    from wotban_bridge import protocol as mod_protocol  # noqa: PLC0415

    return mod_config, mod_protocol


def _mod_config_with_token(tmp_path, token):
    """构造一个「读 tmp token 文件」的插件配置（不碰真实游戏目录）。"""
    mod_config, mod_protocol = _load_mod_package()
    token_file = tmp_path / "wotban_bridge.token"
    if token is not None:
        token_file.write_text(token + "\n", encoding="utf-8")
    config = mod_config.Config()
    config.TOKEN_FILE = str(token_file)
    config._load_token(force=True)
    return config, mod_protocol, token_file


# ============================================================ 基础编解码（v1/v2）
def test_encode_decode_battle_start_roundtrip():
    payload = {
        "v": 1,
        "type": "battle_start",
        "battle_id": "b-1",
        "map": "费舍尔湾",
        "own_team": 2,
        "players": [
            {"vehicle_id": 1, "name": "玩家甲", "dbid": 1000000003, "team": 2, "tank": "E 100", "clan": "TST"}
        ],
        "vehicle_count": 1,
    }
    line = protocol.encode_message(payload).strip()
    message = protocol.decode_message(line)
    assert message["type"] == protocol.TYPE_BATTLE_START
    assert message["battle_id"] == "b-1" and message["own_team"] == 2
    player = message["players"][0]
    assert player["name"] == "玩家甲" and player["dbid"] == 1000000003 and player["tank"] == "E 100"


def test_line_decoder_split_chunks_and_empty_lines():
    decoder = protocol.LineDecoder()
    assert decoder.feed(b'{"v":1,"type":"hello","mod":') == []
    lines = decoder.feed(b'"wotban_bridge","mod_version":"0.1.1"}\n\n{"v":1,')
    assert len(lines) == 1
    assert json.loads(lines[0].decode("utf-8"))["type"] == "hello"
    lines = decoder.feed(b'"type":"battle_end","battle_id":"b","reason":"fini"}\n')
    assert len(lines) == 1


def test_line_decoder_oversize_raises():
    decoder = protocol.LineDecoder(max_line_bytes=16)
    with pytest.raises(protocol.ProtocolError):
        decoder.feed(b"0123456789abcdefghij")


@pytest.mark.parametrize(
    "raw",
    [
        b"not-json",
        b"[]",
        b'{"v":3,"type":"hello"}',          # v3 未支持（v1 兼容、v2 现行）
        b'{"v":0,"type":"hello"}',
        b'{"v":1,"type":"unknown"}',
        b'{"v":1,"type":"battle_start","players":"bad"}',
    ],
)
def test_decode_invalid_raises(raw):
    with pytest.raises(protocol.ProtocolError):
        protocol.decode_message(raw)


def test_decode_accepts_v1_and_v2_and_keeps_wire_version():
    """v1/v2 都收；``v`` 保留对端实际发的版本（鉴权判定依赖它区分新旧插件）。"""
    v1 = protocol.decode_message(b'{"v":1,"type":"heartbeat","battle_id":"b","seq":1}')
    v2 = protocol.decode_message(
        ('{"v":2,"type":"heartbeat","battle_id":"b","seq":1,"token":"%s"}' % TOKEN).encode()
    )
    assert v1["v"] == 1 and v2["v"] == 2
    assert protocol.PROTOCOL_VERSION == 2 and protocol.MIN_SUPPORTED_VERSION == 1


def test_battle_start_sanitize_and_repr_defense():
    raw = protocol.encode_message(
        {
            "v": 1,
            "type": "battle_start",
            "battle_id": "b-2",
            "players": [
                {"name": "旧版", "dbid": 1, "tank": "<items.vehicles.VehicleType object at 0x0000000164A27C78>"},
                {"name": "<items.vehicles.Player object at 0x1234>", "dbid": 2},
                {"name": "", "dbid": 0},
                "not-a-dict",
            ],
        }
    ).strip()
    message = protocol.decode_message(raw)
    players = message["players"]
    assert len(players) == 2  # 空名 + 0 ID 被丢弃，非 dict 被丢弃
    assert players[0]["tank"] == ""  # 对象 repr 被清空
    assert players[1]["name"] == ""
    assert players[1]["anonymous"] is False  # dbid=2 有账号 ID → 非匿名


def test_battle_end_and_heartbeat():
    end = protocol.decode_message(
        protocol.encode_message({"v": 1, "type": "battle_end", "battle_id": "b-3", "reason": "arena_gone"}).strip()
    )
    assert end["reason"] == "arena_gone"
    beat = protocol.decode_message(
        protocol.encode_message({"v": 1, "type": "heartbeat", "battle_id": "b-3", "seq": 7}).strip()
    )
    assert beat["seq"] == 7
    assert "heartbeat" in protocol.summarize_message(beat)


# ============================================================ 鉴权：token 格式
def test_token_format_helpers():
    """32 位十六进制才合法；归一为小写。弄红：去掉长度/字符集校验 ⇒ 下面断言必红。"""
    assert protocol.normalize_token(TOKEN) == TOKEN
    assert protocol.normalize_token("  %s\n" % TOKEN.upper()) == TOKEN
    assert protocol.normalize_token("") == ""
    assert protocol.normalize_token(None) == ""
    assert protocol.normalize_token(TOKEN[:-1]) == ""          # 31 位
    assert protocol.normalize_token(TOKEN + "a") == ""         # 33 位
    assert protocol.normalize_token("z" * 32) == ""            # 非十六进制
    assert protocol.is_valid_token(TOKEN) is True
    assert protocol.is_valid_token("bad") is False


# ============================================================ 鉴权：核心判定
def test_verify_auth_accepts_matching_token():
    message = protocol.decode_message(
        ('{"v":2,"type":"hello","mod":"wotban_bridge","token":"%s"}' % TOKEN).encode()
    )
    verdict = protocol.verify_auth(message, TOKEN)
    assert verdict.ok is True
    assert verdict.mode == protocol.AUTH_MODE_TOKEN
    assert verdict.reason == protocol.AUTH_OK
    assert verdict.degraded is False


def test_verify_auth_rejects_forged_token():
    """**关键用例：伪造 token 必须被拒。**

    弄红：把 ``src/live/protocol.py::tokens_equal`` 里的 ``hmac.compare_digest`` 改成恒 ``True``
    （或把 ``verify_auth`` 的 mismatch 分支改回 ``ok=True``）⇒ 本条断言必红。
    """
    message = protocol.decode_message(
        ('{"v":2,"type":"battle_start","battle_id":"forged","players":[],"token":"%s"}'
         % OTHER_TOKEN).encode()
    )
    verdict = protocol.verify_auth(message, TOKEN)
    assert verdict.ok is False
    assert verdict.reason == protocol.AUTH_REJECT_MISMATCH
    assert verdict.mode != protocol.AUTH_MODE_TOKEN
    assert "不一致" in verdict.detail


def test_verify_auth_rejects_v2_without_token():
    """v2 必须带 token：缺字段 ⇒ 拒绝。弄红：把「version >= 2 且无 token」分支改成放行 ⇒ 必红。"""
    message = protocol.decode_message(b'{"v":2,"type":"hello","mod":"wotban_bridge"}')
    verdict = protocol.verify_auth(message, TOKEN)
    assert verdict.ok is False and verdict.reason == protocol.AUTH_REJECT_MISSING


def test_verify_auth_rejects_malformed_token():
    """token 格式非法 ⇒ 拒绝（不是「格式不对就当没有」）。"""
    message = protocol.decode_message(
        b'{"v":2,"type":"hello","token":"not-a-hex-token"}'
    )
    verdict = protocol.verify_auth(message, TOKEN)
    assert verdict.ok is False and verdict.reason == protocol.AUTH_REJECT_MALFORMED


def test_verify_auth_legacy_v1_is_explicitly_degraded():
    """v1 老插件：放行但**必须**标成无鉴权模式（禁止静默接受）。"""
    message = protocol.decode_message(b'{"v":1,"type":"hello","mod":"wotban_bridge"}')
    verdict = protocol.verify_auth(message, TOKEN)
    assert verdict.ok is True
    assert verdict.mode == protocol.AUTH_MODE_NO_AUTH
    assert verdict.reason == protocol.AUTH_OK_LEGACY
    assert verdict.degraded is True
    assert "未携带 token" in verdict.detail


def test_verify_auth_server_without_token_accepts_degraded():
    """本机没有 token 文件（服务端无凭据可比）：放行 + 显式降级，并说明缺什么。"""
    message = protocol.decode_message(
        ('{"v":2,"type":"hello","token":"%s"}' % TOKEN).encode()
    )
    verdict = protocol.verify_auth(message, "")
    assert verdict.ok is True
    assert verdict.mode == protocol.AUTH_MODE_NO_AUTH
    assert verdict.reason == protocol.AUTH_OK_SERVER_NO_TOKEN
    assert "token 文件" in verdict.detail


def test_verify_auth_uses_hmac_compare_digest(monkeypatch):
    """必须走 ``hmac.compare_digest``（常量时间），不许用 ``==``。

    弄红：把 ``tokens_equal`` 改成 ``left == right`` ⇒ ``calls`` 为空 ⇒ 断言必红。
    """
    import hmac

    calls = []
    real_compare = hmac.compare_digest

    def spy(left, right):
        calls.append((left, right))
        return real_compare(left, right)

    monkeypatch.setattr(protocol.hmac, "compare_digest", spy)
    message = protocol.decode_message(
        ('{"v":2,"type":"hello","token":"%s"}' % TOKEN).encode()
    )
    verdict = protocol.verify_auth(message, TOKEN)
    assert verdict.ok is True
    assert calls == [(TOKEN, TOKEN)]


def test_verify_auth_length_mismatch_is_not_equal():
    """不同长度的 token 也走 compare_digest（合法校验先挡掉非法长度）。"""
    assert protocol.tokens_equal(TOKEN, TOKEN) is True
    assert protocol.tokens_equal(TOKEN, OTHER_TOKEN) is False
    assert protocol.tokens_equal(TOKEN, "") is False
    assert protocol.tokens_equal("", "") is False


def test_protocol_note_marks_no_auth():
    """给界面/日志的文案必须显式写出「无鉴权模式」。"""
    assert "无鉴权模式" in protocol.protocol_note("")
    assert "已启用" in protocol.protocol_note(TOKEN)


def test_token_file_name_consistent_across_ends():
    """三处常量必须一致（本模块 / 安装模块 / 插件配置）——否则插件永远读不到桌面端写的 token。

    弄红：任一处把文件名改成 ``token.txt`` ⇒ 本条必红。
    """
    from src import plugin_install

    mod_config, _mod_protocol = _load_mod_package()
    assert protocol.TOKEN_FILE_NAME == plugin_install.BRIDGE_TOKEN_FILE_NAME
    assert protocol.TOKEN_FILE_NAME == mod_config.TOKEN_FILE_NAME
    assert protocol.TOKEN_HEX_LENGTH == plugin_install.BRIDGE_TOKEN_HEX_LENGTH
    assert protocol.TOKEN_HEX_LENGTH == mod_config.TOKEN_HEX_LENGTH


# ============================================================ 发送端（插件侧，Py2.7 源码）
def test_mod_sender_without_token_degrades_to_v1(tmp_path):
    """插件读不到 token ⇒ 自动发 v1（无 token），不能让 v2 缺 token 被拒。

    弄红：把 ``wire_version()`` 改成恒 ``PROTOCOL_VERSION`` ⇒ 本条必红。
    """
    config, mod_protocol, _token_file = _mod_config_with_token(tmp_path, None)
    assert config.token() == ""
    hello = mod_protocol.build_hello(config)
    assert hello["v"] == mod_protocol.LEGACY_PROTOCOL_VERSION == 1
    assert protocol.TOKEN_FIELD not in hello
    assert hello["auth"] == mod_protocol.AUTH_MODE_NO_AUTH
    # 接收端按 v1 处理：放行 + 显式降级
    verdict = protocol.verify_auth(protocol.decode_message(mod_protocol.encode_line(hello).strip()), TOKEN)
    assert verdict.ok is True and verdict.mode == protocol.AUTH_MODE_NO_AUTH


def test_mod_sender_with_token_sends_v2_and_receiver_accepts(tmp_path):
    """插件读到 token ⇒ 每条消息都带 token，接收端校验通过（端到端一致性）。"""
    config, mod_protocol, _token_file = _mod_config_with_token(tmp_path, TOKEN)
    assert config.token() == TOKEN
    battle = {
        "battle_id": "b-v2",
        "map": "费舍尔湾",
        "own_team": 1,
        "players": [{"name": "玩家甲", "dbid": 123, "team": 1, "tank": "E 100"}],
    }
    for payload in (
        mod_protocol.build_hello(config),
        mod_protocol.build_battle_start(config, battle),
        mod_protocol.build_heartbeat(config, "b-v2", 1),
        mod_protocol.build_battle_end(config, "b-v2", "arena_gone"),
    ):
        assert payload["v"] == 2
        assert payload["token"] == TOKEN
        message = protocol.decode_message(mod_protocol.encode_line(payload).strip())
        verdict = protocol.verify_auth(message, TOKEN)
        assert verdict.ok is True, verdict.detail
        assert verdict.mode == protocol.AUTH_MODE_TOKEN


def test_mod_sender_forged_token_is_rejected_by_receiver(tmp_path):
    """插件手里的 token 与服务端不一致（例如 token 文件被换过）⇒ 服务端必须拒绝。"""
    config, mod_protocol, _token_file = _mod_config_with_token(tmp_path, OTHER_TOKEN)
    payload = mod_protocol.build_hello(config)
    message = protocol.decode_message(mod_protocol.encode_line(payload).strip())
    verdict = protocol.verify_auth(message, TOKEN)
    assert verdict.ok is False
    assert verdict.reason == protocol.AUTH_REJECT_MISMATCH


def test_mod_sender_normalizes_uppercase_token_file(tmp_path):
    """token 文件被手工改成大写/带 BOM 也要认（两端都做归一化）。"""
    config, mod_protocol, token_file = _mod_config_with_token(tmp_path, TOKEN.upper())
    assert config.token() == TOKEN
    assert mod_protocol.build_hello(config)["token"] == TOKEN


def test_mod_sender_ignores_malformed_token_file(tmp_path):
    """token 文件内容被改坏 ⇒ 视为没有 token（降级 v1），不会把垃圾发出去。"""
    config, mod_protocol, _token_file = _mod_config_with_token(tmp_path, "broken-token")
    assert config.token() == ""
    hello = mod_protocol.build_hello(config)
    assert hello["v"] == 1 and protocol.TOKEN_FIELD not in hello
