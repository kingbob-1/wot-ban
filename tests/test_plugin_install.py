# -*- coding: utf-8 -*-
"""实时对局插件安装核心（src/plugin_install.py）回归测试。

覆盖
----
- 游戏版本探测：version.xml 的 ``v.X.Y.Z.W``（含 BOM / UTF-16 变体）、
  ``mods`` 目录回退、损坏/缺失返回 ``None``、本机真实游戏目录只读探测（目录不存在则 skip）；
- 安装状态 ``detect_plugin_state``：无游戏目录 / 游戏目录不存在 / 无法确认版本 /
  未安装 / 已安装 / 已装版本与当前版本不匹配 / 本地 index.json 损坏容错；
- ``ensure_plugin_file``：本地 plugin_dist 命中（**不联网**）、本地无 index 直接可用、
  本地校验失败回退远端、远端 ``file://`` 拉取、sha256 / size 校验失败、索引缺条目、
  索引非法 JSON、下载目标缺失、非法游戏版本号；
- ``install_plugin``：复制到临时假游戏目录、幂等（第二次不重复写盘）、
  远端来源、覆盖损坏目标、保留无关文件与旧版本文件；
- ``plugin_dist`` 索引工具：build/load/write index、sync 工具幂等与 --check 语义。

约束：⛔ 测试**禁止真连 GitHub**（远端一律用 ``file://`` 假 index + payload，或 monkeypatch
``open_url``）；⛔ 禁止写真实游戏目录（只对 ``F:\\World_of_Tanks_CN`` 做一次只读探测）。
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import re
import sys
import zipfile
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SYNC_SCRIPT = PROJECT_ROOT / "scripts" / "sync_plugin_dist.py"
SYNC_MODULE_NAME = "wot_ban_sync_plugin_dist"
# 本机真实游戏目录：只读探测用例（Lead 已实测当前版本 2.4.2.0）
REAL_GAME_DIR = Path(r"F:\World_of_Tanks_CN")
REAL_GAME_VERSION = "2.4.2.0"
PLUGIN_FILE_NAME = "wotban_bridge_1.0.0_2.4.2.0.wotmod"
OLD_PLUGIN_FILE_NAME = "wotban_bridge_0.1.0_2.4.2.0.wotmod"
PAYLOAD = b"fake wotmod payload for tests"
VERSION_XML_TEMPLATE = """<?xml version="1.0" encoding="utf-8"?>
<version.xml>
\t<appname>\t#menu:login/version\t</appname>
\t<version> v.%s #1005 </version>
\t<showLicense> 42 </showLicense>
</version.xml>
"""


# ============================================================ 夹具 / 工具
def _make_game_dir(root: Path, version: str = REAL_GAME_VERSION,
                   write_version_xml: bool = True, encoding: str = "utf-8") -> Path:
    """构造假游戏目录：version.xml（可关）+ 空 mods 目录。"""
    game_dir = root / "game"
    (game_dir / "mods").mkdir(parents=True, exist_ok=True)
    if write_version_xml:
        text = VERSION_XML_TEMPLATE % version
        (game_dir / "version.xml").write_bytes(text.encode(encoding))
    return game_dir


def _make_project(root: Path) -> Path:
    """构造假项目根（含 plugin_dist 目录）。"""
    project_root = root / "proj"
    (project_root / "plugin_dist").mkdir(parents=True, exist_ok=True)
    return project_root


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _make_entry(file_name: str, payload: bytes, sha256: str = "",
                size: int = -1, game_version: str = "", mod_version: str = "") -> dict:
    """构造一条 index 条目（默认 sha/size 与 payload 一致）。

    ``file_name`` 不合 ``wotban_bridge_<mod>_<game>.wotmod`` 命名时的兜底版本号
    跟着真源 ``plugin_dist/index.json`` 的 ``mod_version`` 走（当前 0.2.0）。
    """
    match = re.match(
        r"^wotban_bridge_(\d+\.\d+\.\d+)_(\d+\.\d+\.\d+\.\d+)\.wotmod$", file_name)
    default_mod = match.group(1) if match else "0.2.0"
    default_game = match.group(2) if match else REAL_GAME_VERSION
    return {
        "file": file_name,
        "mod_version": mod_version or default_mod,
        "game_version": game_version or default_game,
        "sha256": sha256 or _sha256(payload),
        "size": size if size >= 0 else len(payload),
    }


def _write_index(dist_dir: Path, entries: list, schema: int = 1) -> Path:
    """写 plugin_dist/index.json。"""
    dist_dir.mkdir(parents=True, exist_ok=True)
    index_path = dist_dir / "index.json"
    payload = {"schema": schema, "updated_at": "2026-11-28", "plugins": entries}
    index_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")
    return index_path


def _make_local_dist(project_root: Path, payload: bytes = PAYLOAD,
                     file_name: str = PLUGIN_FILE_NAME,
                     with_index: bool = True, sha256: str = "", size: int = -1,
                     overwrite_file: bytes = b"") -> Path:
    """在 plugin_dist 造本地插件文件（可选 index）；返回 wotmod 路径。"""
    dist_dir = project_root / "plugin_dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    wotmod = dist_dir / file_name
    wotmod.write_bytes(payload)
    if overwrite_file:
        wotmod.write_bytes(overwrite_file)
    if with_index:
        _write_index(dist_dir, [_make_entry(file_name, payload, sha256=sha256, size=size)])
    return wotmod


def _make_remote(root: Path, payload: bytes = PAYLOAD,
                 file_name: str = PLUGIN_FILE_NAME, sha256: str = "",
                 size: int = -1, write_payload: bool = True,
                 schema: int = 1) -> dict:
    """构造 file:// 假远端：index.json + payload；返回 index_url / base_url。"""
    remote_dir = root / "remote"
    remote_dir.mkdir(parents=True, exist_ok=True)
    if write_payload:
        (remote_dir / file_name).write_bytes(payload)
    entry = _make_entry(file_name, payload, sha256=sha256, size=size)
    (remote_dir / "index.json").write_text(
        json.dumps({"schema": schema, "updated_at": "2026-11-28", "plugins": [entry]},
                   ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "dir": remote_dir,
        "index_url": (remote_dir / "index.json").resolve().as_uri(),
        "base_url": remote_dir.resolve().as_uri(),
    }


def _make_cfg(project_root: Path, game_dir) -> object:
    """构造最小 Config（直接构造不会触发自动探测）。"""
    from src.config import Config

    kwargs = {"project_root": project_root}
    if game_dir is not None:
        kwargs["game_dir"] = game_dir
    return Config(**kwargs)


def _forbid_network(url, timeout_s=30.0):
    """monkeypatch open_url：任何网络/URL 读取都判失败（证明走本地分支）。"""
    raise AssertionError("测试禁止联网，但代码尝试打开 URL：%s" % url)


def _independent_read_version_xml(version_xml: Path) -> str:
    """测试侧独立解析 version.xml（不 import 被测代码，避免同源自证）。"""
    try:
        text = version_xml.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    match = re.search(r"v\.(\d+\.\d+\.\d+\.\d+)", text)
    return match.group(1) if match else ""


def _load_sync_module():
    """按文件路径加载 scripts/sync_plugin_dist.py（scripts 非包）。"""
    if SYNC_MODULE_NAME in sys.modules:
        return sys.modules[SYNC_MODULE_NAME]
    spec = importlib.util.spec_from_file_location(SYNC_MODULE_NAME, str(SYNC_SCRIPT))
    if spec is None or spec.loader is None:
        raise AssertionError("无法加载同步脚本：%s" % SYNC_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[SYNC_MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


# ============================================================ 游戏版本探测
def test_detect_game_version_from_version_xml(tmp_path):
    """version.xml 的 v.X.Y.Z.W 优先解析（末尾 #1005 构建号不影响）。"""
    from src import plugin_install as pi

    game_dir = _make_game_dir(tmp_path)
    assert pi.detect_game_version(game_dir) == "2.4.2.0"
    assert pi.detect_game_version(str(game_dir)) == "2.4.2.0"


def test_detect_game_version_tolerates_bom_and_utf16(tmp_path):
    """version.xml 带 UTF-8 BOM / UTF-16 编码时仍能解析出版本。"""
    from src import plugin_install as pi

    bom_dir = tmp_path / "bom_game"
    bom_dir.mkdir()
    (bom_dir / "version.xml").write_bytes(
        (VERSION_XML_TEMPLATE % "2.1.0.2").encode("utf-8-sig"))
    assert pi.detect_game_version(bom_dir) == "2.1.0.2"

    utf16_dir = tmp_path / "utf16_game"
    utf16_dir.mkdir()
    (utf16_dir / "version.xml").write_bytes(
        (VERSION_XML_TEMPLATE % "2.4.2.0").encode("utf-16"))
    assert pi.detect_game_version(utf16_dir) == "2.4.2.0"


def test_detect_game_version_falls_back_to_latest_mods_dir(tmp_path):
    """version.xml 缺失/无版本号时，回退 mods 下最新的 4 段数字目录。"""
    from src import plugin_install as pi

    game_dir = _make_game_dir(tmp_path, write_version_xml=False)
    for name in ("2.3.0.0", "2.4.2.0", "2.4.10.0", "not-a-version", "2.4.2"):
        (game_dir / "mods" / name).mkdir()
    assert pi.detect_game_version(game_dir) == "2.4.10.0"

    broken_dir = tmp_path / "broken_game"
    (broken_dir / "mods").mkdir(parents=True)
    (broken_dir / "version.xml").write_text("<version.xml>no version</version.xml>",
                                            encoding="utf-8")
    (broken_dir / "mods" / "2.4.2.0").mkdir()
    assert pi.detect_game_version(broken_dir) == "2.4.2.0"


def test_detect_game_version_returns_none(tmp_path):
    """目录不存在 / 空目录 / 无版本信息时返回 None（不抛异常）。"""
    from src import plugin_install as pi

    assert pi.detect_game_version(tmp_path / "not_exists") is None
    empty = tmp_path / "empty"
    empty.mkdir()
    assert pi.detect_game_version(empty) is None
    assert pi.detect_game_version(None) is None
    assert pi.detect_game_version("") is None


@pytest.mark.skipif(not REAL_GAME_DIR.is_dir(), reason="本机没有真实游戏目录，跳过只读探测")
def test_real_game_dir_version_readonly():
    """真实游戏目录只读探测：探测版本 == version.xml 的独立解析值，且探测前后目录内容不变。

    2026-12-02（T1 P2-4）：不再写死 2.4.2.0 —— 游戏升到 2.4.2.1 时旧写法会 skip，
    真机覆盖率归零。现在期望值由测试侧独立解析 version.xml 得到（不 import 被测代码）。
    """
    from src import plugin_install as pi

    version_xml = REAL_GAME_DIR / "version.xml"
    if not version_xml.is_file():
        pytest.skip("真实游戏目录下没有 version.xml：%s" % version_xml)
    expected = _independent_read_version_xml(version_xml)
    if not expected:
        pytest.skip("真实 version.xml 里没有可解析的 X.Y.Z.W 版本号")
    mods_dir = REAL_GAME_DIR / "mods"
    before = sorted(path.name for path in mods_dir.iterdir()) if mods_dir.is_dir() else []
    assert pi.detect_game_version(REAL_GAME_DIR) == expected
    after = sorted(path.name for path in mods_dir.iterdir()) if mods_dir.is_dir() else []
    assert before == after, "只读探测不得改写真实游戏目录"


# ============================================================ 安装状态
def test_state_no_game_dir(tmp_path):
    """未检测到游戏目录：中文提示引导「手动选择游戏目录」，不可安装。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    state = pi.detect_plugin_state(cfg=_make_cfg(project_root, None))
    assert state.reason == pi.REASON_NO_GAME_DIR
    assert state.can_install is False
    assert state.installed is False
    assert "未检测到游戏目录" in state.message
    assert "手动选择游戏目录" in state.message


def test_state_game_dir_missing(tmp_path):
    """配置的游戏目录不存在：同样给出「重新手动选择游戏目录」提示。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    state = pi.detect_plugin_state(
        cfg=_make_cfg(project_root, tmp_path / "vanished_game"))
    assert state.reason == pi.REASON_NO_GAME_DIR
    assert "不存在" in state.message


def test_state_no_version(tmp_path):
    """游戏目录存在但无法确认版本：不可安装并给出中文原因。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path, write_version_xml=False)
    state = pi.detect_plugin_state(cfg=_make_cfg(project_root, game_dir))
    assert state.reason == pi.REASON_NO_VERSION
    assert state.can_install is False
    assert "无法确认游戏版本" in state.message


def test_state_not_installed_with_local_dist(tmp_path):
    """未安装 + 本地发行目录有适配版本：提示可点「安装插件」并给出文件名。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path)
    _make_local_dist(project_root)
    state = pi.detect_plugin_state(cfg=_make_cfg(project_root, game_dir))
    assert state.reason == pi.REASON_NOT_INSTALLED
    assert state.installed is False
    assert state.can_install is True
    assert state.game_version == REAL_GAME_VERSION
    assert state.game_dir == str(game_dir)
    assert state.installed_files == ()
    assert PLUGIN_FILE_NAME in state.dist_files
    assert "未安装" in state.message
    assert PLUGIN_FILE_NAME in state.message


def test_state_not_installed_without_dist_mentions_remote(tmp_path):
    """未安装 + 本地发行目录为空：提示将尝试从远端获取。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path)
    state = pi.detect_plugin_state(cfg=_make_cfg(project_root, game_dir))
    assert state.reason == pi.REASON_NOT_INSTALLED
    assert state.can_install is True
    assert "远端" in state.message


def test_state_installed_ok(tmp_path):
    """当前版本 mods 目录已有同名插件 + token 齐备：reason=ok，message 说明无需重复安装。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path)
    _make_local_dist(project_root)
    mods_dir = game_dir / "mods" / REAL_GAME_VERSION
    mods_dir.mkdir(parents=True)
    (mods_dir / PLUGIN_FILE_NAME).write_bytes(PAYLOAD)
    # 2026-12-02：已装 wotmod 但 token 缺失现在是独立的 reason=token_missing，
    # 「已安装」状态必须同时有合法 token（见 test_state_token_missing_keeps_install_action）。
    pi.write_bridge_token(pi.bridge_token_path(game_dir, REAL_GAME_VERSION))
    state = pi.detect_plugin_state(cfg=_make_cfg(project_root, game_dir))
    assert state.reason == pi.REASON_OK
    assert state.installed is True
    assert state.installed_files == (PLUGIN_FILE_NAME,)
    assert "已安装" in state.message


def test_state_mismatch_wrong_game_version(tmp_path):
    """已装插件文件名里的游戏版本与当前版本不同：reason=mismatch。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path)
    _make_local_dist(project_root)
    mods_dir = game_dir / "mods" / REAL_GAME_VERSION
    mods_dir.mkdir(parents=True)
    (mods_dir / "wotban_bridge_0.1.1_2.3.0.0.wotmod").write_bytes(PAYLOAD)
    state = pi.detect_plugin_state(cfg=_make_cfg(project_root, game_dir))
    assert state.reason == pi.REASON_MISMATCH
    assert state.installed is True
    assert "不匹配" in state.message


def test_state_mismatch_older_installed_version(tmp_path):
    """已装插件版本比本地发行版本旧：reason=mismatch，提示可更新。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path)
    _make_local_dist(project_root)  # 发行 0.2.0
    mods_dir = game_dir / "mods" / REAL_GAME_VERSION
    mods_dir.mkdir(parents=True)
    (mods_dir / OLD_PLUGIN_FILE_NAME).write_bytes(PAYLOAD)  # 已装 0.1.0
    state = pi.detect_plugin_state(cfg=_make_cfg(project_root, game_dir))
    assert state.reason == pi.REASON_MISMATCH
    assert state.installed is True
    assert "更新" in state.message


def test_state_corrupt_index_does_not_raise(tmp_path):
    """本地 index.json 损坏时状态检测降级：不抛异常，仍能判断未安装。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path)
    _make_local_dist(project_root, with_index=False)
    (project_root / "plugin_dist" / "index.json").write_text("{broken json",
                                                             encoding="utf-8")
    state = pi.detect_plugin_state(cfg=_make_cfg(project_root, game_dir))
    assert state.reason == pi.REASON_NOT_INSTALLED
    assert state.can_install is True


def test_plugin_state_to_dict_json_serializable(tmp_path):
    """PluginState.to_dict 可 JSON 序列化且 tuple 转 list（供 UI/日志消费）。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path)
    _make_local_dist(project_root)
    state = pi.detect_plugin_state(cfg=_make_cfg(project_root, game_dir))
    payload = state.to_dict()
    text = json.dumps(payload, ensure_ascii=False)
    restored = json.loads(text)
    assert isinstance(restored["dist_files"], list)
    assert restored["reason"] == pi.REASON_NOT_INSTALLED


# ============================================================ ensure_plugin_file
def test_ensure_local_hit_does_not_use_network(tmp_path, monkeypatch):
    """本地命中（index sha256 一致）直接返回 source=local，全程不打开任何 URL。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    wotmod = _make_local_dist(project_root)
    monkeypatch.setattr(pi, "open_url", _forbid_network)
    result = pi.ensure_plugin_file(REAL_GAME_VERSION, project_root=project_root)
    assert result["ok"] is True, result
    assert result["source"] == "local"
    assert Path(result["path"]) == wotmod
    assert "本地" in result["message"]


def test_ensure_local_file_without_index_accepted(tmp_path):
    """index.json 缺失时本地文件直接可用（只提示跳过哈希校验，不联网）。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    _make_local_dist(project_root, with_index=False)
    result = pi.ensure_plugin_file(REAL_GAME_VERSION, project_root=project_root)
    assert result["ok"] is True
    assert result["source"] == "local"


def test_ensure_local_sha_mismatch_falls_back_to_remote(tmp_path):
    """本地文件与 index 登记的 sha256 不一致 -> 回退远端下载并覆盖坏文件。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    # 本地文件被篡改（同长度不同内容），index 记录正确 sha256
    _make_local_dist(project_root, overwrite_file=b"FAKE wotmod payload for tests")
    remote = _make_remote(tmp_path)
    result = pi.ensure_plugin_file(
        REAL_GAME_VERSION, project_root=project_root,
        index_url=remote["index_url"], base_url=remote["base_url"])
    assert result["ok"] is True, result
    assert result["source"] == "remote"
    target = Path(result["path"])
    assert target.read_bytes() == PAYLOAD, "远端下载内容应覆盖本地坏文件"
    assert not list(target.parent.glob("*.part")), "不得残留 .part 临时文件"


def test_ensure_remote_file_url(tmp_path):
    """本地发行目录为空时，用 file:// 假远端拉取 index + payload（sha256 校验通过）。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    remote = _make_remote(tmp_path)
    result = pi.ensure_plugin_file(
        REAL_GAME_VERSION, project_root=project_root,
        index_url=remote["index_url"], base_url=remote["base_url"])
    assert result["ok"] is True, result
    assert result["source"] == "remote"
    target = project_root / "plugin_dist" / PLUGIN_FILE_NAME
    assert Path(result["path"]) == target
    assert target.is_file() and target.read_bytes() == PAYLOAD
    assert not list(target.parent.glob("*.part")), "不得残留 .part 临时文件"
    assert "远端" in result["message"]


def test_ensure_remote_sha256_mismatch_reports_and_cleans(tmp_path):
    """远端 index 的 sha256 与实际文件不符：ok=False、中文报错、删除下载文件。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    remote = _make_remote(tmp_path, sha256="0" * 64)
    result = pi.ensure_plugin_file(
        REAL_GAME_VERSION, project_root=project_root,
        index_url=remote["index_url"], base_url=remote["base_url"])
    assert result["ok"] is False
    assert result["source"] == "none"
    assert "sha256" in result["message"]
    target = project_root / "plugin_dist" / PLUGIN_FILE_NAME
    assert not target.exists(), "校验失败不得保留目标文件"
    assert not list((project_root / "plugin_dist").glob("*.part")), "不得残留 .part"


def test_ensure_remote_size_mismatch_reports(tmp_path):
    """远端 index 的 size 与实际文件不符：ok=False、中文报错。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    remote = _make_remote(tmp_path, size=len(PAYLOAD) + 1)
    result = pi.ensure_plugin_file(
        REAL_GAME_VERSION, project_root=project_root,
        index_url=remote["index_url"], base_url=remote["base_url"])
    assert result["ok"] is False
    assert "大小" in result["message"]


def test_ensure_remote_without_matching_game_version(tmp_path):
    """远端索引没有适配当前游戏版本的条目：ok=False + 中文提示。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    remote = _make_remote(tmp_path, file_name="wotban_bridge_0.1.1_2.3.0.0.wotmod")
    result = pi.ensure_plugin_file(
        REAL_GAME_VERSION, project_root=project_root,
        index_url=remote["index_url"], base_url=remote["base_url"])
    assert result["ok"] is False
    assert result["source"] == "none"
    assert "没有适配" in result["message"] or "不匹配" in result["message"]


def test_ensure_remote_invalid_index_json(tmp_path):
    """远端索引不是合法 JSON：ok=False 中文报错（不抛异常）。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    remote = _make_remote(tmp_path)
    (remote["dir"] / "index.json").write_text("<html>404</html>", encoding="utf-8")
    result = pi.ensure_plugin_file(
        REAL_GAME_VERSION, project_root=project_root,
        index_url=remote["index_url"], base_url=remote["base_url"])
    assert result["ok"] is False
    assert "JSON" in result["message"]


def test_ensure_remote_payload_missing(tmp_path):
    """远端索引存在但 wotmod 文件缺失：ok=False 中文报错、不留目标文件。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    remote = _make_remote(tmp_path, write_payload=False)
    result = pi.ensure_plugin_file(
        REAL_GAME_VERSION, project_root=project_root,
        index_url=remote["index_url"], base_url=remote["base_url"])
    assert result["ok"] is False
    assert "下载" in result["message"]
    assert not (project_root / "plugin_dist" / PLUGIN_FILE_NAME).exists()


def test_ensure_invalid_game_version(tmp_path):
    """非法游戏版本号：直接 ok=False，不访问网络。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    for bad in ("", "2.4.2", "abc", "v2.4.2.0"):
        result = pi.ensure_plugin_file(bad, project_root=project_root)
        assert result["ok"] is False
        assert "版本号无效" in result["message"]
    result = pi.ensure_plugin_file(None, project_root=project_root)
    assert result["ok"] is False


def test_ensure_real_plugin_dist_integrity():
    """仓库真实 plugin_dist/index.json 与入库 wotmod 一致：本地命中且不联网。"""
    from src import plugin_install as pi

    result = pi.ensure_plugin_file(REAL_GAME_VERSION, project_root=PROJECT_ROOT)
    assert result["ok"] is True, result
    assert result["source"] == "local"
    assert Path(result["path"]).name == PLUGIN_FILE_NAME


# ============================================================ install_plugin
def test_install_copies_to_game_dir_and_is_idempotent(tmp_path):
    """安装复制到临时假游戏目录；再次安装内容一致 -> 已安装且不重复写盘。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path)
    _make_local_dist(project_root)
    cfg = _make_cfg(project_root, game_dir)

    result = pi.install_plugin(cfg=cfg)
    assert result["ok"] is True, result
    target = Path(result["target"])
    assert target == game_dir / "mods" / REAL_GAME_VERSION / PLUGIN_FILE_NAME
    assert target.read_bytes() == PAYLOAD
    assert result["installed"] is True
    assert result["game_version"] == REAL_GAME_VERSION
    assert result["source"] == "local"
    assert "安装完成" in result["message"]

    mtime_before = target.stat().st_mtime_ns
    again = pi.install_plugin(cfg=cfg)
    assert again["ok"] is True, again
    assert "已安装" in again["message"]
    assert target.stat().st_mtime_ns == mtime_before, "幂等安装不应重复写盘"
    assert not list(target.parent.glob("*.part")), "安装不得残留 .part 临时文件"


def test_install_remote_source(tmp_path, monkeypatch):
    """本地发行目录为空时从 file:// 远端拉取后再复制安装（source=remote）。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path)
    remote = _make_remote(tmp_path)
    monkeypatch.setattr(pi, "PLUGIN_REMOTE_INDEX_URL", remote["index_url"])
    monkeypatch.setattr(pi, "PLUGIN_REMOTE_BASE_URL", remote["base_url"])

    result = pi.install_plugin(cfg=_make_cfg(project_root, game_dir), timeout_s=10.0)
    assert result["ok"] is True, result
    assert result["source"] == "remote", "本地无文件时应走远端来源"
    assert result["installed"] is True
    target = game_dir / "mods" / REAL_GAME_VERSION / PLUGIN_FILE_NAME
    assert target.read_bytes() == PAYLOAD
    assert (project_root / "plugin_dist" / PLUGIN_FILE_NAME).is_file(), \
        "远端拉取的文件应落在 plugin_dist/"
    assert not list(target.parent.glob("*.part"))


def test_install_replaces_corrupted_target(tmp_path):
    """目标位置已有同名但内容损坏的文件：安装覆盖为正确内容并提示已更新。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path)
    _make_local_dist(project_root)
    target = game_dir / "mods" / REAL_GAME_VERSION / PLUGIN_FILE_NAME
    target.parent.mkdir(parents=True)
    target.write_bytes(b"corrupted old content")
    result = pi.install_plugin(cfg=_make_cfg(project_root, game_dir))
    assert result["ok"] is True, result
    assert target.read_bytes() == PAYLOAD
    assert "已更新" in result["message"]


def test_install_keeps_unrelated_files(tmp_path):
    """安装不删除/不改动无关文件，也不动其它版本目录。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path)
    _make_local_dist(project_root)
    mods_dir = game_dir / "mods" / REAL_GAME_VERSION
    mods_dir.mkdir(parents=True)
    unrelated = mods_dir / "other_mod.wotmod"
    unrelated.write_bytes(b"unrelated")
    old_plugin = mods_dir / OLD_PLUGIN_FILE_NAME
    old_plugin.write_bytes(b"old plugin")
    other_version_dir = game_dir / "mods" / "2.3.0.0"
    other_version_dir.mkdir()
    other_file = other_version_dir / "keep_me.wotmod"
    other_file.write_bytes(b"keep")
    result = pi.install_plugin(cfg=_make_cfg(project_root, game_dir))
    assert result["ok"] is True, result
    assert unrelated.read_bytes() == b"unrelated", "不得改动无关文件"
    assert old_plugin.read_bytes() == b"old plugin", "不得删除旧版本插件文件"
    assert other_file.read_bytes() == b"keep", "不得改动其它游戏版本目录"
    assert (mods_dir / PLUGIN_FILE_NAME).is_file()


def test_install_no_game_dir(tmp_path):
    """无游戏目录：ok=False，中文提示，不写盘。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    result = pi.install_plugin(cfg=_make_cfg(project_root, None))
    assert result["ok"] is False
    assert "游戏目录" in result["message"]
    assert result["target"] == ""
    assert result["game_version"] == ""


def test_install_no_version(tmp_path):
    """无法确认游戏版本：ok=False，中文提示，不写盘。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path, write_version_xml=False)
    result = pi.install_plugin(cfg=_make_cfg(project_root, game_dir))
    assert result["ok"] is False
    assert "版本" in result["message"]
    assert not list(game_dir.rglob("*.wotmod")), "失败时不得往游戏目录写文件"


# ============================================================ 索引 / 同步工具
def test_build_and_load_plugin_index_roundtrip(tmp_path):
    """build/load/write index：排序稳定、字段由文件名推导、可 JSON 读取。"""
    from src import plugin_install as pi

    dist_dir = tmp_path / "plugin_dist"
    entries = [
        {"file": "wotban_bridge_0.1.1_2.4.2.0.wotmod", "sha256": "a" * 64, "size": 53432},
        {"file": "wotban_bridge_0.1.0_2.3.0.0.wotmod", "sha256": "b" * 64, "size": 100},
    ]
    payload = pi.build_plugin_index(entries, updated_at="2026-11-28")
    assert payload["schema"] == 1
    assert payload["updated_at"] == "2026-11-28"
    assert [item["file"] for item in payload["plugins"]] == [
        "wotban_bridge_0.1.0_2.3.0.0.wotmod",
        "wotban_bridge_0.1.1_2.4.2.0.wotmod",
    ]
    assert payload["plugins"][1]["mod_version"] == "0.1.1"
    assert payload["plugins"][1]["game_version"] == "2.4.2.0"
    written = pi.write_plugin_index(dist_dir, entries, updated_at="2026-11-28")
    loaded = pi.load_plugin_index(dist_dir)
    assert loaded == payload
    assert written.name == "index.json"
    assert pi.parse_wotmod_filename("not_a_wotmod.wotmod") is None
    assert pi.version_key("2.4.10.0") > pi.version_key("2.4.2.0")


def test_sync_plugin_dist_selects_latest_and_rebuilds_index(tmp_path):
    """sync 工具：每个游戏版本取最新插件版本、复制进 plugin_dist、重建 index（幂等）。

    插件版本跟真源升到 0.2.0 后（``plugin/dist/`` 与 ``plugin_dist/`` 里都只有 0.2.0），
    假源目录同步补一份 0.2.0，仍保持「同一游戏版本只取最新那一个」的原判据，
    并额外断言被淘汰的两个旧版本都没有被复制进来。
    """
    sync = _load_sync_module()
    project_root = tmp_path / "fake_project"
    source = project_root / "plugin" / "dist"
    source.mkdir(parents=True)
    (source / "wotban_bridge_0.1.0_2.4.2.0.wotmod").write_bytes(b"old")
    (source / "wotban_bridge_0.1.1_2.4.2.0.wotmod").write_bytes(b"older")
    (source / PLUGIN_FILE_NAME).write_bytes(PAYLOAD)
    (source / "wotban_bridge_0.1.1_2.3.0.0.wotmod").write_bytes(b"other game")
    (source / "res_mods_0.1.1_2.4.2.0.zip").write_bytes(b"ignored zip")
    dist = project_root / "plugin_dist"

    first = sync.sync_plugin_dist(source_dir=source, dist_dir=dist)
    assert first["ok"] is True, first
    assert first["index_action"] == "written"
    assert (dist / PLUGIN_FILE_NAME).read_bytes() == PAYLOAD
    assert not (dist / OLD_PLUGIN_FILE_NAME).exists(), "同游戏版本旧插件不复制"
    assert not (dist / "wotban_bridge_0.1.1_2.4.2.0.wotmod").exists(), "同游戏版本旧插件不复制"
    assert (dist / "wotban_bridge_0.1.1_2.3.0.0.wotmod").is_file()
    assert not (dist / "res_mods_0.1.1_2.4.2.0.zip").exists()

    index = json.loads((dist / "index.json").read_text(encoding="utf-8"))
    assert index["schema"] == 1
    files = [item["file"] for item in index["plugins"]]
    assert PLUGIN_FILE_NAME in files
    entry = [item for item in index["plugins"] if item["file"] == PLUGIN_FILE_NAME][0]
    assert entry["sha256"] == _sha256(PAYLOAD)
    assert entry["size"] == len(PAYLOAD)
    assert entry["game_version"] == REAL_GAME_VERSION

    second = sync.sync_plugin_dist(source_dir=source, dist_dir=dist)
    assert second["ok"] is True
    assert second["index_action"] == "skipped", "内容一致时不应重写 index.json"
    assert all(item["action"] == "skipped" for item in second["entries"])


def test_sync_check_detects_sha_mismatch(tmp_path):
    """sync --check 语义：index 与文件 sha256 不一致时 ok=False 并列出问题。"""
    sync = _load_sync_module()
    project_root = tmp_path / "fake_project"
    source = project_root / "plugin" / "dist"
    source.mkdir(parents=True)
    (source / PLUGIN_FILE_NAME).write_bytes(PAYLOAD)
    dist = project_root / "plugin_dist"
    sync.sync_plugin_dist(source_dir=source, dist_dir=dist)
    assert sync.check_plugin_dist(source_dir=source, dist_dir=dist)["ok"] is True

    (dist / PLUGIN_FILE_NAME).write_bytes(b"FAKE wotmod payload for tests")  # 同长度篡改
    report = sync.check_plugin_dist(source_dir=source, dist_dir=dist)
    assert report["ok"] is False
    assert any("sha256" in problem for problem in report["problems"]), report["problems"]

    (dist / "index.json").unlink()
    report = sync.check_plugin_dist(source_dir=source, dist_dir=dist)
    assert report["ok"] is False
    assert any("索引缺失" in problem for problem in report["problems"])

# ============================================================ 版本目录口径（实机观测加固）
def _make_game_dir_with_mods(root: Path, xml_version, mods_dirs) -> Path:
    """构造假游戏目录：可指定 version.xml 版本（None=不写）与 mods 下实际版本目录。"""
    game_dir = root / "game"
    (game_dir / "mods").mkdir(parents=True, exist_ok=True)
    if xml_version is not None:
        (game_dir / "version.xml").write_bytes((VERSION_XML_TEMPLATE % xml_version).encode("utf-8"))
    for name in mods_dirs:
        (game_dir / "mods" / name).mkdir(parents=True, exist_ok=True)
    return game_dir


def test_version_prefers_actual_mods_dir_over_version_xml(tmp_path):
    """**同行踩坑复刻**：version.xml 写 2.4.1.1，mods 实际只有 2.4.1.0 ⇒ 必须选 2.4.1.0。

    实机观测（见 plugin_install 模块 docstring）：客户端只认 mods/ 实际目录，
    按 version.xml 装进 mods/2.4.1.1 会让插件永远不被加载。

    弄红：把 ``detect_game_version`` 改回「version.xml 优先」（或让 detail 的 mods 分支失效）
    ⇒ 本条返回 2.4.1.1，断言必红。
    """
    from src import plugin_install as pi

    game_dir = _make_game_dir_with_mods(tmp_path, "2.4.1.1", ["2.4.1.0"])
    assert pi.detect_game_version(game_dir) == "2.4.1.0"
    detail = pi.detect_game_version_detail(game_dir)
    assert detail["source"] == pi.VERSION_SOURCE_MODS_DIR
    assert detail["mods_version"] == "2.4.1.0"
    assert detail["xml_version"] == "2.4.1.1"
    assert "2.4.1.0" in detail["warning"] and "2.4.1.1" in detail["warning"]
    assert "实机观测" in detail["warning"]


def test_version_prefers_newest_actual_mods_dir_even_if_xml_stale(tmp_path):
    """mods 有 2.4.1.0 + 2.4.2.0 而 version.xml 落后写 2.4.1.0 ⇒ 取 2.4.2.0（最新实际目录）。

    弄红：把 ``list_mods_version_dirs`` 的排序改成取第一个 ⇒ 本条必红。
    """
    from src import plugin_install as pi

    game_dir = _make_game_dir_with_mods(tmp_path, "2.4.1.0", ["2.4.1.0", "2.4.2.0"])
    assert pi.detect_game_version(game_dir) == "2.4.2.0"
    assert pi.list_mods_version_dirs(game_dir) == ["2.4.1.0", "2.4.2.0"]


def test_version_ignores_non_version_dirs(tmp_path):
    """mods 下非 4 段数字目录（configs/temp/1.2.3）一律不算版本目录。"""
    from src import plugin_install as pi

    game_dir = _make_game_dir_with_mods(
        tmp_path, None, ["configs", "temp", "2.4.0.9", "1.2.3"]
    )
    assert pi.list_mods_version_dirs(game_dir) == ["2.4.0.9"]
    assert pi.detect_game_version(game_dir) == "2.4.0.9"


def test_version_falls_back_to_version_xml_when_mods_empty(tmp_path):
    """**分支一**：mods 为空 + version.xml 有值 ⇒ 用 XML 兜底，并标明来源与「安装时建目录」。"""
    from src import plugin_install as pi

    game_dir = _make_game_dir_with_mods(tmp_path, "2.4.2.0", [])
    assert pi.detect_game_version(game_dir) == "2.4.2.0"
    detail = pi.detect_game_version_detail(game_dir)
    assert detail["source"] == pi.VERSION_SOURCE_VERSION_XML
    assert detail["mods_version"] == ""
    assert "兜底" in detail["warning"]


def test_version_none_when_both_missing(tmp_path):
    """**分支二**：mods 无版本目录 + 无 version.xml ⇒ None（不猜版本）。"""
    from src import plugin_install as pi

    game_dir = _make_game_dir_with_mods(tmp_path, None, [])
    assert pi.detect_game_version(game_dir) is None
    detail = pi.detect_game_version_detail(game_dir)
    assert detail == {"version": "", "source": "", "mods_version": "", "xml_version": "",
                      "warning": ""}
    state = pi.detect_plugin_state(cfg=_make_cfg(_make_project(tmp_path), game_dir))
    assert state.reason == pi.REASON_NO_VERSION
    assert state.can_install is False
    assert "mods" in state.message and "version.xml" in state.message


def test_state_surfaces_version_mismatch_warning(tmp_path):
    """版本不一致必须出现在界面可见的 message 里（不能被"版本已确认"掩盖）。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir_with_mods(tmp_path, "2.4.1.1", ["2.4.1.0"])
    _make_local_dist(project_root, file_name="wotban_bridge_0.2.0_2.4.1.0.wotmod")
    state = pi.detect_plugin_state(cfg=_make_cfg(project_root, game_dir))
    assert state.game_version == "2.4.1.0"
    assert state.game_version_source == pi.VERSION_SOURCE_MODS_DIR
    assert "version.xml" in state.message
    assert "2.4.1.1" in state.message


def test_wotmod_name_regex_accepts_new_mod_version():
    """0.2.0 的新产物名必须能被解析（版本段仍是 3 段数字 ⇒ 正则无需改）。

    弄红：把 ``_WOTMOD_NAME_RE`` 的插件版本段改成 ``{3}``（必须 4 段）⇒ 本条必红。
    """
    from src import plugin_install as pi

    parsed = pi.parse_wotmod_filename("wotban_bridge_0.2.0_2.4.2.0.wotmod")
    assert parsed == ("0.2.0", "2.4.2.0")
    # 反例：段数不对 / 非数字 / 前缀不对，都不该被认成发布文件
    assert pi.parse_wotmod_filename("wotban_bridge_0.2_2.4.2.0.wotmod") is None
    assert pi.parse_wotmod_filename("wotban_bridge_0.2.0.1_2.4.2.0.wotmod") is None
    assert pi.parse_wotmod_filename("wotban_bridge_0.2.0_2.4.2.wotmod") is None
    assert pi.parse_wotmod_filename("other_mod_0.2.0_2.4.2.0.wotmod") is None


def test_mod_source_version_matches_meta_xml():
    """插件源码 MOD_VERSION 必须与 meta.xml 一致（同行工具的版本号漂移反面教材）。

    弄红：只改 ``meta.xml`` 的 <version>（或只改 config.MOD_VERSION）⇒ 本条必红。
    """
    import re as _re

    client_config = (PROJECT_ROOT / "plugin" / "mod" / "wotban_bridge" / "src" / "res"
                     / "scripts" / "client" / "wotban_bridge" / "config.py")
    meta_xml = PROJECT_ROOT / "plugin" / "mod" / "wotban_bridge" / "meta.xml"
    source_version = _re.search(r'MOD_VERSION\s*=\s*"([^"]+)"',
                                client_config.read_text(encoding="utf-8")).group(1)
    meta_version = _re.search(r"<version>([^<]+)</version>",
                              meta_xml.read_text(encoding="utf-8")).group(1)
    assert source_version == meta_version == "1.0.0"


# ============================================================ 回环鉴权 token
def test_generate_bridge_token_format():
    """token = 32 位十六进制（``secrets.token_hex(16)``），每次不同。弄红：把长度改成 8 ⇒ 必红。"""
    from src import plugin_install as pi

    first = pi.generate_bridge_token()
    second = pi.generate_bridge_token()
    assert len(first) == pi.BRIDGE_TOKEN_HEX_LENGTH == 32
    assert re.fullmatch(r"[0-9a-f]{32}", first)
    assert first != second, "token 必须是随机值（固定值等于没有鉴权）"
    assert pi.normalize_bridge_token(first.upper()) == first


def test_bridge_token_path_and_roundtrip(tmp_path):
    """``<游戏目录>/mods/<版本>/wotban_bridge.token`` 写入后能读回；大写/带 BOM 也认。"""
    from src import plugin_install as pi

    game_dir = _make_game_dir_with_mods(tmp_path, None, ["2.4.2.0"])
    path = pi.bridge_token_path(game_dir, "2.4.2.0")
    assert path == game_dir / "mods" / "2.4.2.0" / pi.BRIDGE_TOKEN_FILE_NAME
    assert pi.read_bridge_token(path) == "", "文件不存在应返回空串"

    written = pi.write_bridge_token(path, "ABCDEF0123456789ABCDEF0123456789")
    assert written["ok"] is True, written
    assert pi.read_bridge_token(path) == "abcdef0123456789abcdef0123456789"
    assert not list(path.parent.glob("*.part")), "写入不得残留 .part"

    path.write_bytes(b"\xef\xbb\xbf" + b"0123456789abcdef0123456789abcdef\r\n")
    assert pi.read_bridge_token(path) == "0123456789abcdef0123456789abcdef"

    path.write_text("garbage\n", encoding="utf-8")
    assert pi.read_bridge_token(path) == "", "内容非法应视为无 token"


def test_ensure_bridge_token_is_idempotent(tmp_path):
    """已存在合法 token ⇒ 沿用不轮换（轮换会让正在跑的插件立刻被拒）。"""
    from src import plugin_install as pi

    game_dir = _make_game_dir_with_mods(tmp_path, None, ["2.4.2.0"])
    first = pi.ensure_bridge_token(game_dir, "2.4.2.0")
    assert first["ok"] is True and first["created"] is True
    second = pi.ensure_bridge_token(game_dir, "2.4.2.0")
    assert second["ok"] is True
    assert second["created"] is False and second["rotated"] is False
    assert second["token"] == first["token"]


def test_ensure_bridge_token_rotates_broken_file(tmp_path):
    """token 文件被改坏 ⇒ 重建并标明 rotated（不是静默当成没有）。"""
    from src import plugin_install as pi

    game_dir = _make_game_dir_with_mods(tmp_path, None, ["2.4.2.0"])
    path = pi.bridge_token_path(game_dir, "2.4.2.0")
    path.write_text("not-a-token\n", encoding="utf-8")
    result = pi.ensure_bridge_token(game_dir, "2.4.2.0")
    assert result["ok"] is True and result["rotated"] is True
    assert pi.read_bridge_token(path) == result["token"]


def test_install_writes_token_next_to_wotmod(tmp_path):
    """安装插件时把 token 落到 ``mods/<版本>/``（与 wotmod 同目录），且安装结果带回 token 信息。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path)
    _make_local_dist(project_root)

    result = pi.install_plugin(cfg=_make_cfg(project_root, game_dir))
    assert result["ok"] is True, result
    token_path = game_dir / "mods" / REAL_GAME_VERSION / pi.BRIDGE_TOKEN_FILE_NAME
    assert token_path.is_file()
    token = pi.read_bridge_token(token_path)
    assert re.fullmatch(r"[0-9a-f]{32}", token)
    assert result["token_path"] == str(token_path)
    assert result["token_present"] is True
    assert result["token_created"] is True
    assert "token" in result["message"]


def test_reinstall_keeps_existing_token(tmp_path):
    """重复安装沿用同一 token（否则游戏里正在跑的插件下一局就被拒）。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path)
    _make_local_dist(project_root)
    cfg = _make_cfg(project_root, game_dir)

    first = pi.install_plugin(cfg=cfg)
    token_path = game_dir / "mods" / REAL_GAME_VERSION / pi.BRIDGE_TOKEN_FILE_NAME
    token = pi.read_bridge_token(token_path)
    second = pi.install_plugin(cfg=cfg)
    assert second["ok"] is True
    assert pi.read_bridge_token(token_path) == token
    assert first["token_path"] == second["token_path"]
    assert "沿用" in second["message"]


def test_reinstall_regenerates_missing_token_when_wotmod_exists(tmp_path):
    """wotmod 已存在（走幂等提前返回）但 token 文件丢了 ⇒ 仍必须补写 token。

    弄红：把 ``ensure_bridge_token`` 挪到幂等 return 之后 ⇒ 本条必红（token 不会重建）。
    """
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path)
    _make_local_dist(project_root)
    cfg = _make_cfg(project_root, game_dir)

    assert pi.install_plugin(cfg=cfg)["ok"] is True
    token_path = game_dir / "mods" / REAL_GAME_VERSION / pi.BRIDGE_TOKEN_FILE_NAME
    old_token = pi.read_bridge_token(token_path)
    token_path.unlink()

    again = pi.install_plugin(cfg=cfg)
    assert again["ok"] is True
    assert "已安装" in again["message"], "wotmod 内容一致仍应走幂等分支"
    assert token_path.is_file(), "token 缺失时必须补写，不能因为 wotmod 已存在就跳过"
    assert pi.read_bridge_token(token_path) != old_token or old_token == ""


def test_resolve_bridge_token_reads_installed_token(tmp_path):
    """监听服务用 ``resolve_bridge_token`` 拿到插件同款 token；只读、不生成。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path)
    _make_local_dist(project_root)
    cfg = _make_cfg(project_root, game_dir)

    assert pi.resolve_bridge_token(cfg) == "", "未安装时不应凭空生成 token"
    assert not (game_dir / "mods" / REAL_GAME_VERSION / pi.BRIDGE_TOKEN_FILE_NAME).exists()

    pi.install_plugin(cfg=cfg)
    token = pi.read_bridge_token(
        game_dir / "mods" / REAL_GAME_VERSION / pi.BRIDGE_TOKEN_FILE_NAME)
    assert pi.resolve_bridge_token(cfg) == token
    # 只读语义：再调一次不会改文件内容
    assert pi.resolve_bridge_token(cfg) == token


def test_state_reports_token_presence(tmp_path):
    """安装状态里带 token 有无（界面据此提示「无鉴权模式」），但绝不暴露 token 值。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path)
    _make_local_dist(project_root)
    cfg = _make_cfg(project_root, game_dir)

    before = pi.detect_plugin_state(cfg=cfg)
    assert before.token_present is False
    assert before.token_path.endswith(pi.BRIDGE_TOKEN_FILE_NAME)

    pi.install_plugin(cfg=cfg)
    after = pi.detect_plugin_state(cfg=cfg)
    assert after.token_present is True
    token = pi.read_bridge_token(after.token_path)
    assert token and token not in json.dumps(after.to_dict(), ensure_ascii=False)

# ============================================================ 2.4.2.1 兼容复制 / 版本更新 / token 缺失
# 用户 2026-12-02 定稿：① 游戏更新后新版本目录没插件、旧目录装过 ⇒ version_updated；
# ② 本地无精确匹配条目时**兼容复制**（旧包改名进新目录），判据 = 包内 pyc magic 与游戏运行时
#    一致（当前：win64\python27.dll 存在 + magic 03 f3 0d 0a），不通过则拒绝等待适配；
# ③ 安装目标只能是 mods 实际版本目录，绝不落旧目录；④ 已装但 token 缺失 ⇒ token_missing；
# ⑤ 远端下载成功回写 index.json（之后本地命中仍校验 sha256）。
UPGRADED_VERSION = "2.4.2.1"
PREVIOUS_VERSION = "2.4.2.0"
PY27_MAGIC = b"\x03\xf3\r\n"
PY312_MAGIC = b"\xcb\x0d\x0d\x0a"


def _make_wotmod(pyc_magic: bytes = PY27_MAGIC) -> bytes:
    """造一个最小可解包 wotmod（zip：meta.xml + 一个 pyc，pyc 头 = 指定 magic）。"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("meta.xml", '<?xml version="1.0" encoding="utf-8"?><root/>')
        archive.writestr(
            "res/scripts/client/gui/mods/mod_wotban_bridge.pyc",
            pyc_magic + b"\x2e\x7f\x0e\x6b\x63" + b"\x00" * 8)
    return buffer.getvalue()


def _make_upgraded_game_dir(root: Path, mods_dirs=("2.4.2.0", "2.4.2.1"),
                            xml_version: str = UPGRADED_VERSION,
                            with_runtime: bool = True) -> Path:
    """造「游戏刚升级」的假游戏目录：win64/python27.dll + version.xml + mods 版本目录。"""
    game_dir = root / "game-upgraded"
    (game_dir / "mods").mkdir(parents=True, exist_ok=True)
    if with_runtime:
        (game_dir / "win64").mkdir(parents=True, exist_ok=True)
        (game_dir / "win64" / "python27.dll").write_bytes(b"fake py27 runtime dll")
    (game_dir / "version.xml").write_bytes(
        (VERSION_XML_TEMPLATE % xml_version).encode("utf-8"))
    for name in mods_dirs:
        (game_dir / "mods" / name).mkdir(parents=True, exist_ok=True)
    return game_dir


def _install_old_plugin(game_dir: Path, version: str = PREVIOUS_VERSION,
                        mod_version: str = "1.0.0") -> Path:
    """在旧版本目录放一个已装的 wotban 插件（证明「之前装过」）。"""
    path = game_dir / "mods" / version / ("wotban_bridge_%s_%s.wotmod" % (mod_version, version))
    path.write_bytes(b"old installed plugin package")
    return path


def test_state_version_updated_when_new_version_dir_empty(tmp_path):
    """游戏升级后（旧目录装过、新目录没有）：reason=version_updated + 中文「请安装新版本插件」。

    弄红：把旧目录里的插件删掉（用户从没装过）⇒ 必须回到 not_installed。
    """
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_upgraded_game_dir(tmp_path)
    _install_old_plugin(game_dir)
    _make_local_dist(project_root, payload=_make_wotmod(),
                     file_name="wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION)
    state = pi.detect_plugin_state(cfg=_make_cfg(project_root, game_dir))
    assert state.game_version == UPGRADED_VERSION
    assert state.reason == pi.REASON_VERSION_UPDATED
    assert state.can_install is True
    assert state.installed is False
    assert "检测到游戏版本已更新（%s → %s），请安装新版本插件" % (
        PREVIOUS_VERSION, UPGRADED_VERSION) in state.message, state.message
    assert "wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION in state.message

    # 弄红对照：旧目录没有插件 ⇒ 不是「版本更新」而是「未安装」
    (game_dir / "mods" / PREVIOUS_VERSION / (
        "wotban_bridge_1.0.0_%s.wotmod" % PREVIOUS_VERSION)).unlink()
    plain = pi.detect_plugin_state(cfg=_make_cfg(project_root, game_dir))
    assert plain.reason == pi.REASON_NOT_INSTALLED, plain.reason


def test_state_token_missing_keeps_install_action(tmp_path):
    """已装 wotmod 但 token 缺失：reason=token_missing、可安装、文案要求补装一次。

    弄红：把 token 写回去 ⇒ 必须变回 ok（按钮隐藏由界面侧锁，见 GUI 用例）。
    """
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_upgraded_game_dir(tmp_path, mods_dirs=(UPGRADED_VERSION,))
    payload = _make_wotmod()
    _make_local_dist(project_root, payload=payload,
                     file_name="wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION)
    (game_dir / "mods" / UPGRADED_VERSION / (
        "wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION)).write_bytes(payload)
    cfg = _make_cfg(project_root, game_dir)

    state = pi.detect_plugin_state(cfg=cfg)
    assert state.installed is True
    assert state.reason == pi.REASON_TOKEN_MISSING
    assert state.can_install is True
    assert state.message.startswith(pi.TOKEN_MISSING_MESSAGE), state.message

    # 安装动作真的把 token 补上
    result = pi.install_plugin(cfg=cfg)
    assert result["ok"] is True, result
    assert result["token_created"] is True
    token_path = game_dir / "mods" / UPGRADED_VERSION / pi.BRIDGE_TOKEN_FILE_NAME
    assert token_path.is_file()
    assert re.fullmatch(r"[0-9a-f]{32}", pi.read_bridge_token(token_path))

    after = pi.detect_plugin_state(cfg=cfg)
    assert after.reason == pi.REASON_OK, after.reason


def test_install_compatible_copy_renames_into_new_version_dir(tmp_path):
    """本地无 2.4.2.1 精确条目：把 2.4.2.0 的兼容包复制改名进 mods\\2.4.2.1\\。

    判据：目标名 = wotban_bridge_<插件版本>_2.4.2.1.wotmod、字节与源包一致、source=compatible、
    旧版本目录（2.4.2.0 的包与 token）一个字节都不动、新目录写出 token。
    """
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_upgraded_game_dir(tmp_path)
    old_plugin = _install_old_plugin(game_dir)
    old_token = game_dir / "mods" / PREVIOUS_VERSION / pi.BRIDGE_TOKEN_FILE_NAME
    old_token.write_text("a" * 32 + "\n", encoding="utf-8")
    old_token_bytes = old_token.read_bytes()

    package = _make_wotmod()
    _make_local_dist(project_root, payload=package,
                     file_name="wotban_bridge_1.0.0_%s.wotmod" % PREVIOUS_VERSION)

    cfg = _make_cfg(project_root, game_dir)
    before = pi.detect_plugin_state(cfg=cfg)
    assert before.reason == pi.REASON_VERSION_UPDATED
    assert "可兼容复制" in before.message, before.message
    assert "wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION in before.message

    result = pi.install_plugin(cfg=cfg)
    assert result["ok"] is True, result
    assert result["source"] == "compatible", result
    assert result["game_version"] == UPGRADED_VERSION
    target = Path(result["target"])
    assert target == game_dir / "mods" / UPGRADED_VERSION / (
        "wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION), target
    assert target.read_bytes() == package, "兼容复制必须是原包字节（sha256 不变）"
    assert "兼容复制" in result["message"], result["message"]
    # 审计后修订：兼容包先物化成「当前版本文件名」落进 plugin_dist（字节不变），
    # 之后本地精确命中即可走普通 sha256 校验/安装。
    materialized = project_root / "plugin_dist" / (
        "wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION)
    assert materialized.is_file(), "兼容包必须物化成当前版本文件名"
    assert materialized.read_bytes() == package
    index = pi.load_plugin_index(project_root / "plugin_dist")
    assert pi._find_index_entry(index, materialized.name) is not None, \
        "物化后的兼容包也要登记进 index.json（否则本地命中零校验）"
    # 旧版本目录原样不动（不删旧包、不改旧 token）
    assert old_plugin.read_bytes() == b"old installed plugin package"
    assert old_token.read_bytes() == old_token_bytes
    # 新版本目录写出 token
    assert (game_dir / "mods" / UPGRADED_VERSION / pi.BRIDGE_TOKEN_FILE_NAME).is_file()
    assert not list((game_dir / "mods" / UPGRADED_VERSION).glob("*.part"))

    after = pi.detect_plugin_state(cfg=cfg)
    assert after.reason == pi.REASON_OK
    assert after.installed_files == ("wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION,)


def test_install_after_version_update_uses_new_dir_not_old(tmp_path):
    """本地已有 2.4.2.1 精确条目：安装只落 mods\\2.4.2.1\\，旧目录（2.4.2.0）不新增不改动。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_upgraded_game_dir(tmp_path)
    old_plugin = _install_old_plugin(game_dir)
    old_files_before = sorted(path.name for path in
                              (game_dir / "mods" / PREVIOUS_VERSION).iterdir())
    payload = _make_wotmod()
    _make_local_dist(project_root, payload=payload,
                     file_name="wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION)

    result = pi.install_plugin(cfg=_make_cfg(project_root, game_dir))
    assert result["ok"] is True, result
    target = Path(result["target"])
    assert target.parent == game_dir / "mods" / UPGRADED_VERSION
    assert target.name == "wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION
    # 旧目录：文件清单不变、旧包内容不变
    assert sorted(path.name for path in
                  (game_dir / "mods" / PREVIOUS_VERSION).iterdir()) == old_files_before
    assert old_plugin.read_bytes() == b"old installed plugin package"


def test_install_targets_actual_mods_dir_when_version_xml_conflicts(tmp_path):
    """version.xml 写 2.4.2.1 但 mods 只有 2.4.2.0：按实际目录装，且文案带告警（P1-2）。

    弄红：把安装目标改成「按 version.xml 建 mods\\2.4.2.1\\」⇒ 目标断言与
    「2.4.2.1 目录不存在」断言同时变红。
    """
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_upgraded_game_dir(tmp_path, mods_dirs=(PREVIOUS_VERSION,))
    payload = _make_wotmod()
    _make_local_dist(project_root, payload=payload,
                     file_name="wotban_bridge_1.0.0_%s.wotmod" % PREVIOUS_VERSION)
    cfg = _make_cfg(project_root, game_dir)

    state = pi.detect_plugin_state(cfg=cfg)
    assert state.game_version == PREVIOUS_VERSION, "版本口径必须以 mods 实际目录为准"
    assert state.version_warning, "version.xml 与 mods 不一致时必须给告警"
    assert "version.xml 写的是 %s" % UPGRADED_VERSION in state.message, state.message

    result = pi.install_plugin(cfg=cfg)
    assert result["ok"] is True, result
    target = Path(result["target"])
    assert target.parent == game_dir / "mods" / PREVIOUS_VERSION
    assert not (game_dir / "mods" / UPGRADED_VERSION).exists(), \
        "绝不能按 version.xml 新建/写入一个不存在的版本目录"


def test_update_plugin_dist_refused_without_game_runtime(tmp_path, monkeypatch):
    """游戏侧没有 win64\\python27.dll：兼容判据无法确认 ⇒ 拒绝兼容复制、提示等待适配。

    弄红：把 python27.dll 建出来 ⇒ 同一包必须能兼容复制成功（见上一条用例）。
    """
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_upgraded_game_dir(tmp_path, mods_dirs=(UPGRADED_VERSION,),
                                       with_runtime=False)
    _make_local_dist(project_root, payload=_make_wotmod(),
                     file_name="wotban_bridge_1.0.0_%s.wotmod" % PREVIOUS_VERSION)
    remote = _make_remote(tmp_path, payload=_make_wotmod(),
                          file_name="wotban_bridge_0.1.1_2.3.0.0.wotmod")
    monkeypatch.setattr(pi, "PLUGIN_REMOTE_INDEX_URL", remote["index_url"])
    monkeypatch.setattr(pi, "PLUGIN_REMOTE_BASE_URL", remote["base_url"])
    ensure = pi.ensure_plugin_file(
        UPGRADED_VERSION, dist_dir=project_root / "plugin_dist",
        index_url=remote["index_url"], base_url=remote["base_url"],
        allow_compatible=True, game_dir=game_dir)
    assert ensure["ok"] is False, ensure
    assert "请等待插件适配" in ensure["message"], ensure["message"]
    assert "python27.dll" in ensure["message"], ensure["message"]

    # 安装链路（GUI 点「安装插件」的同一条路）同样必须拒绝，且不往游戏目录写文件
    result = pi.install_plugin(cfg=_make_cfg(project_root, game_dir), timeout_s=10.0)
    assert result["ok"] is False, result
    assert "请等待插件适配" in result["message"], result["message"]
    assert not list((game_dir / "mods" / UPGRADED_VERSION).glob("*.wotmod"))
    assert not list(game_dir.rglob("*.part"))


def test_compatible_copy_refused_when_pyc_magic_mismatch(tmp_path):
    """包内 pyc 是 py3.12 magic：与游戏运行时（py2.7）不一致 ⇒ 拒绝，绝不硬装。

    弄红：把包换成 py2.7 magic ⇒ 同用例的 ensure 必须 ok（见兼容复制成功用例）。
    """
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_upgraded_game_dir(tmp_path, mods_dirs=(UPGRADED_VERSION,))
    _make_local_dist(project_root, payload=_make_wotmod(PY312_MAGIC),
                     file_name="wotban_bridge_1.0.0_%s.wotmod" % PREVIOUS_VERSION)
    remote = _make_remote(tmp_path, payload=_make_wotmod(),
                          file_name="wotban_bridge_0.1.1_2.3.0.0.wotmod")
    ensure = pi.ensure_plugin_file(
        UPGRADED_VERSION, dist_dir=project_root / "plugin_dist",
        index_url=remote["index_url"], base_url=remote["base_url"],
        allow_compatible=True, game_dir=game_dir)
    assert ensure["ok"] is False, ensure
    assert "pyc magic" in ensure["message"] and "不一致" in ensure["message"], ensure["message"]
    assert "请等待插件适配" in ensure["message"], ensure["message"]
    assert not list((game_dir / "mods" / UPGRADED_VERSION).glob("*.wotmod")), \
        "判据不通过时不得往游戏目录写任何 wotmod"


def test_ensure_remote_download_writes_back_index_entry(tmp_path):
    """远端下载成功后回写本地 index.json；之后本地命中会按 sha256 校验（P1-3）。

    弄红：去掉回写 ⇒ 篡改下载文件后本地命中仍被认可（ok=True、source=local）。
    """
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    dist_dir = project_root / "plugin_dist"
    _make_local_dist(project_root, payload=b"old package",
                     file_name="wotban_bridge_1.0.0_%s.wotmod" % PREVIOUS_VERSION)
    payload = _make_wotmod()
    remote = _make_remote(tmp_path, payload=payload,
                          file_name="wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION)

    result = pi.ensure_plugin_file(
        UPGRADED_VERSION, project_root=project_root,
        index_url=remote["index_url"], base_url=remote["base_url"])
    assert result["ok"] is True, result
    assert result["source"] == "remote"
    assert result.get("index_written") is True, result

    index = pi.load_plugin_index(dist_dir)
    entry = pi._find_index_entry(index, "wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION)
    assert entry is not None, "下载成功后必须把条目回写 index.json"
    assert entry["sha256"] == hashlib.sha256(payload).hexdigest()
    assert entry["size"] == len(payload)
    assert pi._find_index_entry(
        index, "wotban_bridge_1.0.0_%s.wotmod" % PREVIOUS_VERSION) is not None, \
        "回写不得丢掉原有条目"

    # 之后本地命中：篡改文件必须被 sha256 抓到（远端不可用时以失败告终，而不是 ok=local）
    target = dist_dir / ("wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION)
    target.write_bytes(b"tampered")
    dead = (tmp_path / "dead-index.json").resolve().as_uri()
    again = pi.ensure_plugin_file(
        UPGRADED_VERSION, project_root=project_root, index_url=dead, base_url=dead)
    assert again["ok"] is False, again
    assert "校验失败" in again["message"] or "sha256" in again["message"], again["message"]


def test_sync_preserves_dist_only_release_entries(tmp_path):
    """sync 重建 index 时不得丢掉「plugin_dist 有文件、plugin/dist 没有」的发行条目。

    场景：2.4.2.1 条目是 2.4.2.0 同内容改名补发的（plugin/dist 里只有 2.4.2.0），
    一次普通 sync 若把 index 重建为「只剩源目录条目」，新版本条目就没了。
    弄红：去掉 sync 的合并保留逻辑 ⇒ index 里只剩 2.4.2.0。
    """
    from src import plugin_install as pi

    sync = _load_sync_module()
    project_root = tmp_path / "fake_project"
    source = project_root / "plugin" / "dist"
    source.mkdir(parents=True)
    source_name = "wotban_bridge_1.0.0_%s.wotmod" % PREVIOUS_VERSION
    (source / source_name).write_bytes(PAYLOAD)
    dist = project_root / "plugin_dist"
    dist.mkdir(parents=True)
    upgraded_name = "wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION
    upgraded_payload = _make_wotmod()
    (dist / upgraded_name).write_bytes(upgraded_payload)
    pi.write_plugin_index(dist, [{
        "file": upgraded_name,
        "sha256": hashlib.sha256(upgraded_payload).hexdigest(),
        "size": len(upgraded_payload),
    }], updated_at="2026-12-02")

    report = sync.sync_plugin_dist(source_dir=source, dist_dir=dist)
    assert report["ok"] is True, report
    assert report["index_action"] == "written", report
    index = json.loads((dist / "index.json").read_text(encoding="utf-8"))
    files = [entry["file"] for entry in index["plugins"]]
    assert upgraded_name in files, "重建 index 不得丢掉手工补发的 2.4.2.1 条目"
    assert source_name in files
    assert sync.check_plugin_dist(source_dir=source, dist_dir=dist)["ok"] is True

    # 幂等：条目齐全后再次 sync 不重写
    again = sync.sync_plugin_dist(source_dir=source, dist_dir=dist)
    assert again["ok"] is True and again["index_action"] == "skipped", again

# ============================================================ 审计后修订（2026-12-02 T5b）
# ① 兼容复制的**方向**：只允许「游戏版本 ≤ 当前客户端版本」的包；只有更新版本的包 ⇒ 拒绝；
# ② A3 硬校验（起错名/游戏版本不匹配 ⇒ 拒绝）必须有能弄红的用例；
# ③ 远端条目缺 sha256/size ⇒ 直接拒绝下载，不再「跳过校验放行」；
# ④ CLI `--ensure` 与安装/GUI 对齐：同样启用兼容复制。
def test_compatible_copy_refused_when_only_newer_package_exists(tmp_path, monkeypatch):
    """目标客户端 2.4.1.0、本地只有 2.4.2.1 的包：**不能**把它装进旧客户端。

    期望：拒绝并提示「请先更新游戏或等待插件适配」，游戏目录零写入；远端也无匹配条目。

    弄红：去掉 `_list_compatible_candidates` 的方向过滤（把更新版本包也当候选）⇒
    兼容复制会成功，本条必红。
    """
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    older_client = "2.4.1.0"
    game_dir = tmp_path / "game-241"
    (game_dir / "mods" / older_client).mkdir(parents=True)
    (game_dir / "win64").mkdir()
    (game_dir / "win64" / "python27.dll").write_bytes(b"fake py27 runtime dll")
    (game_dir / "version.xml").write_bytes(
        (VERSION_XML_TEMPLATE % older_client).encode("utf-8"))
    # 本地发行目录只有「比客户端更新」的 2.4.2.1 包（真实 py2.7 wotmod，内容本身兼容）
    _make_local_dist(project_root, payload=_make_wotmod(),
                     file_name="wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION)
    remote = _make_remote(tmp_path, payload=_make_wotmod(),
                          file_name="wotban_bridge_0.1.1_2.3.0.0.wotmod")
    cfg = _make_cfg(project_root, game_dir)

    state = pi.detect_plugin_state(cfg=cfg)
    assert state.game_version == older_client
    assert "请先更新游戏或等待插件适配" in state.message, state.message

    ensure = pi.ensure_plugin_file(
        older_client, dist_dir=project_root / "plugin_dist",
        index_url=remote["index_url"], base_url=remote["base_url"],
        allow_compatible=True, game_dir=game_dir)
    assert ensure["ok"] is False, ensure
    assert "请先更新游戏或等待插件适配" in ensure["message"], ensure["message"]

    monkeypatch.setattr(pi, "PLUGIN_REMOTE_INDEX_URL", remote["index_url"])
    monkeypatch.setattr(pi, "PLUGIN_REMOTE_BASE_URL", remote["base_url"])
    result = pi.install_plugin(cfg=cfg, timeout_s=10.0)
    assert result["ok"] is False, result
    assert "请先更新游戏或等待插件适配" in result["message"], result["message"]
    assert not list((game_dir / "mods" / older_client).glob("*.wotmod")), "不得写入旧客户端目录"
    assert not list((game_dir / "mods" / older_client).glob("*.token"))
    assert not (project_root / "plugin_dist" / (
        "wotban_bridge_1.0.0_%s.wotmod" % older_client)).exists(), \
        "拒绝时不得在发行目录物化当前版本文件"


@pytest.mark.parametrize("bad_name, expected_word", [
    ("wotban_bridge_1.0.0_%s.wotmod" % PREVIOUS_VERSION, "不匹配"),
    ("mod_payload.bin", "不合法"),
])
def test_install_rejects_bad_target_name(tmp_path, monkeypatch, bad_name, expected_word):
    """A3 硬校验：ensure 返回的目标名「游戏版本不对/不合命名」时必须拒绝、零写入。

    弄红（审计实测的洞）：把 `parsed_target is None or parsed_target[1] != version`
    改成恒 False ⇒ 会把起错名的文件复制进新版本目录，本条必红。
    """
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_upgraded_game_dir(tmp_path, mods_dirs=(UPGRADED_VERSION,))
    staged = tmp_path / "staged" / ("wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION)
    staged.parent.mkdir(parents=True)
    staged.write_bytes(_make_wotmod())

    def fake_ensure(game_version, **kwargs):
        return {"ok": True, "path": str(staged), "source": "compatible",
                "target_name": bad_name, "message": "fake ensure"}

    monkeypatch.setattr(pi, "ensure_plugin_file", fake_ensure)
    result = pi.install_plugin(cfg=_make_cfg(project_root, game_dir))
    assert result["ok"] is False, result
    assert expected_word in result["message"], result["message"]
    version_dir = game_dir / "mods" / UPGRADED_VERSION
    assert not list(version_dir.glob("*.wotmod")), "硬校验失败不得往游戏目录写 wotmod"
    assert not list(version_dir.glob("*.token")), "硬校验失败不得写 token"
    assert str(version_dir) not in result["target"]


def test_ensure_remote_entry_without_sha256_is_rejected(tmp_path):
    """远端条目缺 sha256：直接拒绝下载（不再「跳过校验放行」），目标文件不落盘。

    弄红：把 `if not expected_sha or expected_size < 0:` 改成恒 False ⇒ 会下载并
    返回 ok=True，本条必红。
    """
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    remote = _make_remote(tmp_path, payload=_make_wotmod(),
                          file_name="wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION)
    index_path = remote["dir"] / "index.json"
    payload = json.loads(index_path.read_text(encoding="utf-8"))
    payload["plugins"][0]["sha256"] = ""
    index_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                          encoding="utf-8")

    result = pi.ensure_plugin_file(
        UPGRADED_VERSION, project_root=project_root,
        index_url=remote["index_url"], base_url=remote["base_url"])
    assert result["ok"] is False, result
    assert "缺少 sha256" in result["message"], result["message"]
    assert not (project_root / "plugin_dist" / (
        "wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION)).exists()
    assert not list((project_root / "plugin_dist").glob("*.part"))


def test_cli_ensure_uses_compatible_copy(tmp_path, capsys):
    """CLI `--ensure` 与安装/GUI 对齐：本地只有 2.4.2.0 包时也应兼容复制出 2.4.2.1 文件。

    判据：exit=0、`source="compatible"`、plugin_dist 里出现 wotban_bridge_1.0.0_2.4.2.1.wotmod，
    index.json 也登记了该文件（之后本地命中走 sha256 校验）。

    弄红：`_cmd_ensure` 不传 `allow_compatible=True` ⇒ 会走远端并失败，本条必红。
    """
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_upgraded_game_dir(tmp_path, mods_dirs=(UPGRADED_VERSION,))
    package = _make_wotmod()
    _make_local_dist(project_root, payload=package,
                     file_name="wotban_bridge_1.0.0_%s.wotmod" % PREVIOUS_VERSION)
    remote = _make_remote(tmp_path, payload=_make_wotmod(),
                          file_name="wotban_bridge_0.1.1_2.3.0.0.wotmod")

    code = pi.main([
        "--ensure", "--json",
        "--game-version", UPGRADED_VERSION,
        "--game-dir", str(game_dir),
        "--project-root", str(project_root),
        "--index-url", remote["index_url"],
        "--base-url", remote["base_url"],
    ])
    output = json.loads(capsys.readouterr().out)
    assert code == 0, output
    assert output["ok"] is True, output
    assert output["source"] == "compatible", output
    materialized = project_root / "plugin_dist" / (
        "wotban_bridge_1.0.0_%s.wotmod" % UPGRADED_VERSION)
    assert materialized.is_file(), "CLI --ensure 必须把兼容包物化成当前版本文件名"
    assert materialized.read_bytes() == package
    index = pi.load_plugin_index(project_root / "plugin_dist")
    entry = pi._find_index_entry(index, materialized.name)
    assert entry is not None and entry["sha256"] == hashlib.sha256(package).hexdigest()
