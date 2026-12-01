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
import json
import re
import sys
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
    """真实游戏目录只读探测：当前版本 2.4.2.0，且探测前后目录内容不变。"""
    from src import plugin_install as pi

    version_xml = REAL_GAME_DIR / "version.xml"
    if not version_xml.is_file():
        pytest.skip("真实游戏目录下没有 version.xml：%s" % version_xml)
    expected = _independent_read_version_xml(version_xml)
    if expected != REAL_GAME_VERSION:
        pytest.skip("本机游戏版本已变化（%s），跳过固定期望 %s"
                    % (expected, REAL_GAME_VERSION))
    mods_dir = REAL_GAME_DIR / "mods"
    before = sorted(path.name for path in mods_dir.iterdir()) if mods_dir.is_dir() else []
    assert pi.detect_game_version(REAL_GAME_DIR) == REAL_GAME_VERSION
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
    """当前版本 mods 目录已有同名插件：reason=ok，message 说明无需重复安装。"""
    from src import plugin_install as pi

    project_root = _make_project(tmp_path)
    game_dir = _make_game_dir(tmp_path)
    _make_local_dist(project_root)
    mods_dir = game_dir / "mods" / REAL_GAME_VERSION
    mods_dir.mkdir(parents=True)
    (mods_dir / PLUGIN_FILE_NAME).write_bytes(PAYLOAD)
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
