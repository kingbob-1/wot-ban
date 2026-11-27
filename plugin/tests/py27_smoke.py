# -*- coding: utf-8 -*-
"""Python 2.7 冒烟测试（游戏内同版本解释器/字节码）：

1. 从 build/staging 里「只有 .pyc」的目录导入 wotban_bridge 包（验证 py2.7 字节码可导入）；
2. 用假 BigWorld/arena 对象跑名册提取与协议编码；
3. 起一个本机 TCP 收集器，跑 BridgeApp → SocketClient 发送 hello/battle_start/battle_end；
4. 校验打出的 .wotmod 包结构、meta.xml、入口 pyc magic（03f30d0a）。

由 scripts/build_wotmod.py 在 Python 2.7 下调用；不触碰游戏目录。
"""

from __future__ import print_function

import json
import os
import shutil
import socket
import sys
import threading
import time
import types
import zipfile


def assert_true(condition, message):
    if not condition:
        raise AssertionError(message)


def install_fake_bigworld():
    """把假 BigWorld 模块塞进 sys.modules（必须在导入 wotban_bridge 前调用）。"""
    module = types.ModuleType("BigWorld")
    state = {"player": None, "callbacks": {}, "next_id": 0}

    def player():
        return state["player"]

    def callback(seconds, function):
        state["next_id"] += 1
        state["callbacks"][state["next_id"]] = function
        return state["next_id"]

    def cancel_callback(callback_id):
        state["callbacks"].pop(callback_id, None)

    module.player = player
    module.callback = callback
    module.cancelCallback = cancel_callback
    sys.modules["BigWorld"] = module
    return state


class LineCollector(object):
    """最小 TCP 收集器：收 JSON Lines，供冒烟测试断言。"""

    def __init__(self):
        self.lines = []
        self.port = 0
        self._server = None
        self._thread = None

    def start(self):
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(1)
        self.port = self._server.getsockname()[1]
        self._thread = threading.Thread(target=self._run)
        self._thread.daemon = True
        self._thread.start()
        return self

    def _run(self):
        try:
            connection, _ = self._server.accept()
        except Exception:
            return
        connection.settimeout(15.0)
        buffer = b""
        try:
            while True:
                try:
                    chunk = connection.recv(4096)
                except socket.timeout:
                    break
                except Exception:
                    break
                if not chunk:
                    break
                buffer += chunk
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    line = line.strip()
                    if line:
                        self.lines.append(line)
        finally:
            try:
                connection.close()
            except Exception:
                pass

    def wait_lines(self, count, timeout=10.0):
        deadline = time.time() + timeout
        while time.time() < deadline and len(self.lines) < count:
            time.sleep(0.02)
        return len(self.lines) >= count

    def types(self):
        result = []
        for line in self.lines:
            try:
                result.append(json.loads(line.decode("utf-8"))["type"])
            except Exception:
                result.append("<invalid>")
        return result


class ArenaType(object):
    name = "py27_map"


class VehicleTypeDescriptor(object):
    def __init__(self, user_string, name=""):
        if user_string:
            self.userString = user_string
        if name:
            self.name = name


class VehicleType(object):
    def __init__(self, descriptor):
        self.type = descriptor


class VehicleDescriptor(object):
    def __init__(self, vehicle_type):
        self.type = vehicle_type


def make_vehicle_descriptor(user_string="", name=""):
    return VehicleDescriptor(VehicleType(VehicleTypeDescriptor(user_string, name)))


class Arena(object):
    pass


class Player(object):
    pass


def build_fake_battle():
    arena = Arena()
    arena.arenaUniqueID = 987654321
    arena.arenaType = ArenaType()
    arena.players = {}
    # 真机构型：vehicleType 为 VehicleDescriptor 对象链；fakeName 对普通玩家等于 name。
    arena.vehicles = {
        101: {
            "name": "Py27Alpha",
            "fakeName": "Py27Alpha",
            "accountDBID": 1001,
            "team": 1,
            "vehicleType": make_vehicle_descriptor("E 100", "G56_E_100"),
            "clanAbbrev": "TST",
            "isAlive": True,
        },
        202: {
            "name": ":bot_1:",
            "fakeName": ":bot_1:",
            "accountDBID": 0,
            "team": 2,
            "vehicleType": make_vehicle_descriptor("T-62A", "R112_T62A"),
            "isAlive": True,
        },
        303: {
            "name": "NoIdPlayer",
            "fakeName": "NoIdPlayer",
            "accountDBID": 0,
            "team": 2,
            "vehicleType": make_vehicle_descriptor("Object 279", "R157_Object_279_R"),
            "isAlive": True,
        },
    }
    player = Player()
    player.arena = arena
    player.team = 1
    player.playerVehicleID = 101
    return player


def fire_latest_callback(state):
    if not state["callbacks"]:
        return False
    latest_id = sorted(state["callbacks"].keys())[-1]
    state["callbacks"][latest_id]()
    return True


def test_roster_and_protocol():
    from wotban_bridge import config, protocol, roster

    config_instance = config.Config()
    config_instance.LOG_FILE_ENABLED = False
    player = build_fake_battle()
    battle = roster.extract_battle(player)
    assert_true(battle is not None, "extract_battle returned None")
    assert_true(battle["battle_id"] == "987654321", "unexpected battle_id: %r" % (battle["battle_id"],))
    assert_true(battle["vehicle_count"] == 3, "unexpected vehicle_count")
    by_name = {}
    for entry in battle["players"]:
        by_name[entry["name"]] = entry
    assert_true("Py27Alpha" in by_name, "missing Py27Alpha")
    assert_true(":bot_1:" in by_name, "missing bot")
    alpha = by_name["Py27Alpha"]
    assert_true(alpha["tank"] == "E 100", "tank not readable: %r" % (alpha["tank"],))
    assert_true("object at 0x" not in alpha["tank"], "tank contains object repr")
    assert_true(alpha["anonymous"] is False, "fakeName mirror wrongly marked anonymous")
    assert_true(by_name[":bot_1:"]["bot"] is True, "bot not detected")
    assert_true(by_name[":bot_1:"]["anonymous"] is False, "bot marked anonymous")
    assert_true(by_name["NoIdPlayer"]["anonymous"] is True, "no-dbid player should be anonymous")
    payload = protocol.build_battle_start(config_instance, battle)
    line = protocol.encode_line(payload)
    decoded = json.loads(line.decode("utf-8"))
    assert_true(decoded["type"] == "battle_start", "bad payload type")
    payload_names = [player["name"] for player in decoded["players"]]
    assert_true("Py27Alpha" in payload_names, "bad player name: %r" % (payload_names,))
    for entry in decoded["players"]:
        assert_true("object at 0x" not in entry["tank"], "payload tank contains object repr")
    print("[py27] roster/protocol OK (tank readable, anonymous calibrated)")


def test_app_socket_roundtrip(state):
    from wotban_bridge import app as app_module
    from wotban_bridge import config

    collector = LineCollector().start()
    config_instance = config.Config()
    config_instance.LOG_FILE_ENABLED = False
    config_instance.HOST = "127.0.0.1"
    config_instance.PORT = collector.port
    config_instance.CONNECT_RETRY_INTERVAL = 0.0
    config_instance.HEARTBEAT_INTERVAL = 0.0
    config_instance.DEBUG_DUMP_SPECIMEN = False
    application = app_module.BridgeApp(config_instance)
    state["player"] = build_fake_battle()
    application.start()
    deadline = time.time() + 10.0
    while time.time() < deadline and not collector.wait_lines(2, timeout=0.1):
        fire_latest_callback(state)
        time.sleep(0.05)
    application.stop()
    types_seen = collector.types()
    assert_true("hello" in types_seen, "hello not received: %r" % (types_seen,))
    assert_true("battle_start" in types_seen, "battle_start not received: %r" % (types_seen,))
    print("[py27] app->socket OK types=%r" % (types_seen,))


def test_entry_module(client_dir):
    """直接 exec 编译后的入口 pyc（模拟客户端加载 mod_*.pyc 后调用 init/fini）。"""
    import marshal

    from wotban_bridge import log as mod_log

    # 冒烟环境不写用户 %APPDATA%：把文件日志关掉（真实游戏里默认开启）。
    original_configure = mod_log.configure
    mod_log.configure = lambda config_instance: mod_log.set_prefix(config_instance.LOG_PREFIX)
    try:
        entry_path = os.path.join(client_dir, "gui", "mods", "mod_wotban_bridge.pyc")
        assert_true(os.path.isfile(entry_path), "entry pyc not found: %s" % entry_path)
        handle = open(entry_path, "rb")
        try:
            header = handle.read(8)
            assert_true(header[:4] == "\x03\xf3\x0d\x0a", "entry pyc magic mismatch")
            code = marshal.load(handle)
        finally:
            handle.close()
        namespace = {"__name__": "mod_wotban_bridge_smoke", "__file__": entry_path}
        exec(code, namespace)
        namespace["init"]()
        namespace["fini"]()
    finally:
        mod_log.configure = original_configure
    print("[py27] entry init/fini OK")


def test_file_logging(project_root):
    """日志策略回归：自有文件日志可写、可读、含时间戳（写入项目 build/ 下，不碰用户目录）。"""
    from wotban_bridge import config, log

    directory = os.path.join(project_root, "build", "smoke_log")
    if os.path.isdir(directory):
        shutil.rmtree(directory)
    config_instance = config.Config()
    config_instance.LOG_FILE_ENABLED = True
    config_instance.LOG_FILE_DIR = directory
    log.configure(config_instance)
    log.info("smoke file log line")
    path = log.log_file_path()
    assert_true(bool(path), "file logging path empty")
    assert_true(os.path.isfile(path), "log file not created: %s" % path)
    handle = open(path, "rb")
    try:
        content = handle.read().decode("utf-8")
    finally:
        handle.close()
    assert_true("smoke file log line" in content, "log line missing in file")
    assert_true("2026-" in content or "-" in content.split(" ")[0], "log line missing timestamp")
    print("[py27] file logging OK path=%s" % path)


def test_wotmod(zip_path):
    archive = zipfile.ZipFile(zip_path, "r")
    try:
        names = archive.namelist()
        assert_true("meta.xml" in names, "meta.xml missing in wotmod")
        meta = archive.read("meta.xml").decode("utf-8")
        assert_true("com.wotban.bridge" in meta, "meta.xml id missing")
        entries = [name for name in names if name.endswith("mod_wotban_bridge.pyc")]
        assert_true(bool(entries), "entry pyc missing")
        header = archive.read(entries[0])[:4]
        assert_true(header == "\x03\xf3\x0d\x0a", "entry pyc magic mismatch: %r" % (header,))
        print("[py27] wotmod OK entries=%d entry=%s" % (len(names), entries[0]))
    finally:
        archive.close()


def parse_args(argv):
    args = {"client_dir": "", "zip": ""}
    index = 0
    while index < len(argv):
        key = argv[index]
        if key == "--client-dir" and index + 1 < len(argv):
            args["client_dir"] = argv[index + 1]
            index += 2
        elif key == "--zip" and index + 1 < len(argv):
            args["zip"] = argv[index + 1]
            index += 2
        else:
            index += 1
    return args


def main(argv):
    args = parse_args(argv)
    assert_true(args["client_dir"], "--client-dir is required")
    assert_true(os.path.isdir(args["client_dir"]), "client dir not found")
    # 冒烟测试禁止写用户 %APPDATA%：默认关闭 mod 自有文件日志（test_file_logging 会单独开启到项目 build/ 下）。
    os.environ["WOTBAN_BRIDGE_LOG_FILE"] = "0"
    sys.path.insert(0, args["client_dir"])
    state = install_fake_bigworld()
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    test_roster_and_protocol()
    test_app_socket_roundtrip(state)
    test_entry_module(args["client_dir"])
    test_file_logging(project_root)
    if args["zip"]:
        test_wotmod(args["zip"])
    print("PY27_SMOKE_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
