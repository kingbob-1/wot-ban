# -*- coding: utf-8 -*-
"""配置层回归：程序常量（``app_name`` / ``app_version``）不参与本机配置持久化。

背景（真实事故形状）
------------------
``app_name`` / ``app_version`` 是**程序常量**（由代码决定），早期版本却把它们当普通配置项
写进了 ``config.local.json``；而读取顺序是「内置默认 -> config.json -> config.local.json
（后者优先）」。结果是：**任何跑过旧版本的用户，升级后顶栏 / 窗口标题 / ``--version``
仍然显示旧名**，直到他手动删掉本机配置。

现在的三条口径（本文件逐条锁死）
------------------------------
1. ``load_config()`` 对 ``app_name`` / ``app_version`` **强制校正**：不是「文件里没有才用默认」，
   而是「文件里有也丢掉」；
2. ``save_config()`` **不再写出**这两个键（本机配置只存可变项：路径 / 主题 / 窗口尺寸…）；
3. 读到旧配置里的这两个键时，**静默**从 ``config.local.json`` 摘掉（不弹窗、不打印；
   仓库内的 ``config.json`` 一律不改）。

弄红法
------
- 把 ``load_config()`` 里的 ``APP_CONSTANT_FIELD_NAMES`` 清理循环删掉（恢复「文件优先」）
  ⇒ ``test_load_config_ignores_legacy_app_constants`` / ``..._strips_constants_...`` 变红；
- 把 ``save_config()`` 里的 ``payload.pop(...)`` 循环删掉（常量重回字段表）
  ⇒ ``test_save_config_omits_app_constants`` / ``..._drops_legacy_constants_...`` 变红；
- 把 ``strip_app_constants_from_file()`` 的调用删掉 ⇒ 文件清理类断言变红。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src import config as config_module  # noqa: E402
from src.config import (  # noqa: E402
    APP_CONSTANT_FIELD_NAMES,
    CONFIG_LOCAL_FILE_NAME,
    Config,
    load_config,
    save_config,
    strip_app_constants_from_file,
)

# 本次改名的目标名（改名回退会在这里立刻暴露）
CURRENT_APP_NAME = "坦克世界国服案底簿"
OLD_APP_NAME = "坦克世界封号案底查询工具"
OLD_APP_VERSION = "0.2.0"


def _write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# ------------------------------------------------------------------ 常量口径
def test_app_constant_fields_contract():
    """程序常量清单固定为 app_name + app_version（新增/删除都要显式改这里）。"""
    assert APP_CONSTANT_FIELD_NAMES == ("app_name", "app_version"), APP_CONSTANT_FIELD_NAMES
    for name in APP_CONSTANT_FIELD_NAMES:
        assert name in Config.__dataclass_fields__, "%s 仍是 Config 字段（只是不再持久化）" % name


def test_default_app_name_is_current_product_name():
    """改名不回退：内置默认应用名必须是当前产品名（不是旧名）。"""
    assert Config().app_name == CURRENT_APP_NAME, Config().app_name
    assert Config().app_name != OLD_APP_NAME


# ------------------------------------------------------------------ 加载：强制校正
def test_load_config_ignores_legacy_app_constants(tmp_path):
    """旧配置文件里的旧名 / 旧版本号必须被内置默认值覆盖（判据 1）。"""
    path = tmp_path / CONFIG_LOCAL_FILE_NAME
    _write_json(path, {"app_name": OLD_APP_NAME, "app_version": OLD_APP_VERSION})
    cfg = load_config(config_path=path, auto_detect=False, verbose=False)
    defaults = Config()
    assert cfg.app_name == defaults.app_name == CURRENT_APP_NAME, cfg.app_name
    assert cfg.app_version == defaults.app_version, cfg.app_version
    # 顺手清理：两个键已从文件里摘掉
    data = _read_json(path)
    assert "app_name" not in data, data
    assert "app_version" not in data, data


def test_load_config_cleanup_keeps_other_keys(tmp_path):
    """清理只摘这两个键：主题 / 窗口尺寸 / 未知字段一律原样保留。"""
    path = tmp_path / CONFIG_LOCAL_FILE_NAME
    _write_json(path, {
        "app_name": OLD_APP_NAME,
        "app_version": OLD_APP_VERSION,
        "ui_theme": "dark",
        "window_width": 1600,
        "hand_written": {"keep": True},
    })
    cfg = load_config(config_path=path, auto_detect=False, verbose=False)
    assert cfg.app_name == CURRENT_APP_NAME
    assert cfg.ui_theme == "dark"
    assert cfg.window_width == 1600
    data = _read_json(path)
    assert "app_name" not in data and "app_version" not in data, data
    assert data["ui_theme"] == "dark"
    assert data["window_width"] == 1600
    assert data["hand_written"] == {"keep": True}


def test_load_config_strips_constants_from_project_local_file(tmp_path, monkeypatch):
    """默认加载路径（项目根 config.local.json）同样会被强制校正 + 清理。"""
    local_file = tmp_path / CONFIG_LOCAL_FILE_NAME
    _write_json(local_file, {
        "app_name": OLD_APP_NAME,
        "app_version": OLD_APP_VERSION,
        "ui_theme": "light",
    })
    monkeypatch.setattr(config_module, "_default_project_root", lambda: tmp_path)
    cfg = config_module.load_config(auto_detect=False, verbose=False)
    assert cfg.app_name == CURRENT_APP_NAME, cfg.app_name
    assert cfg.app_version == Config().app_version, cfg.app_version
    assert Path(cfg.project_root) == tmp_path
    data = _read_json(local_file)
    assert "app_name" not in data and "app_version" not in data, data
    assert data["ui_theme"] == "light"


def test_load_config_does_not_touch_repo_config_json(tmp_path, monkeypatch):
    """仓库内的 config.json（入库文件）不参与清理，只做内存层面的校正。"""
    tracked = tmp_path / "config.json"
    _write_json(tracked, {"app_name": OLD_APP_NAME, "ui_theme": "dark"})
    monkeypatch.setattr(config_module, "_default_project_root", lambda: tmp_path)
    cfg = config_module.load_config(auto_detect=False, verbose=False)
    assert cfg.app_name == CURRENT_APP_NAME
    # 入库文件保持原样（若被改写会污染 git 工作区）
    assert _read_json(tracked)["app_name"] == OLD_APP_NAME


# ------------------------------------------------------------------ 保存：不落盘
def test_save_config_omits_app_constants(tmp_path):
    """save_config 写出的 JSON 不含 app_name / app_version（判据 2）。"""
    cfg = Config(project_root=tmp_path, auto_detect=False)
    target = save_config(cfg, tmp_path / CONFIG_LOCAL_FILE_NAME)
    data = _read_json(target)
    assert "app_name" not in data, data
    assert "app_version" not in data, data
    for key in ("ui_theme", "db_path", "archive_dir", "window_width", "project_root"):
        assert key in data, "可变配置项 %s 必须继续持久化：%s" % (key, sorted(data))


def test_save_config_drops_legacy_constants_and_keeps_unknown(tmp_path):
    """目标文件里的旧常量键在本次写入即被清除；未知字段照旧保留。"""
    path = tmp_path / CONFIG_LOCAL_FILE_NAME
    _write_json(path, {
        "app_name": OLD_APP_NAME,
        "app_version": OLD_APP_VERSION,
        "hand_written": {"a": 1},
    })
    save_config(Config(project_root=tmp_path, auto_detect=False), path)
    data = _read_json(path)
    assert "app_name" not in data and "app_version" not in data, data
    assert data["hand_written"] == {"a": 1}, data


def test_roundtrip_never_resurrects_constants(tmp_path):
    """load -> save -> load 三趟之后，旧名/旧版本号都不会"复活"。"""
    path = tmp_path / CONFIG_LOCAL_FILE_NAME
    _write_json(path, {"app_name": OLD_APP_NAME, "app_version": OLD_APP_VERSION})
    first = load_config(config_path=path, auto_detect=False, verbose=False)
    save_config(first, path)
    second = load_config(config_path=path, auto_detect=False, verbose=False)
    assert first.app_name == second.app_name == CURRENT_APP_NAME
    assert second.app_version == Config().app_version
    assert OLD_APP_NAME not in path.read_text(encoding="utf-8")
    assert "app_version" not in _read_json(path)


# ------------------------------------------------------------------ 清理工具本身
def test_strip_app_constants_from_file_returns_change_flag(tmp_path):
    """清理工具：有键返回 True 且摘掉；没键返回 False 且不改文件内容。"""
    path = tmp_path / CONFIG_LOCAL_FILE_NAME
    _write_json(path, {"app_name": OLD_APP_NAME, "ui_theme": "dark"})
    assert strip_app_constants_from_file(path) is True
    assert "app_name" not in _read_json(path)
    before = path.read_text(encoding="utf-8")
    assert strip_app_constants_from_file(path) is False
    assert path.read_text(encoding="utf-8") == before


def test_strip_app_constants_from_file_is_silent_on_missing_file(tmp_path):
    """静默失败：文件不存在 / 非法 JSON 都不抛异常（不打扰用户，不阻断启动）。"""
    missing = tmp_path / "nope.json"
    assert strip_app_constants_from_file(missing) is False
    broken = tmp_path / CONFIG_LOCAL_FILE_NAME
    broken.write_text("{not json", encoding="utf-8")
    assert strip_app_constants_from_file(broken) is False
    assert broken.read_text(encoding="utf-8") == "{not json"


# ------------------------------------------------------------------ 边界：to_dict 仍是全量
def test_to_dict_still_exports_full_config():
    """过滤只发生在持久化路径（save_config）；to_dict 仍是全量导出，不改既有语义。"""
    cfg = Config()
    payload = cfg.to_dict()
    assert payload["app_name"] == cfg.app_name
    assert payload["app_version"] == cfg.app_version
    assert payload["ui_theme"] == cfg.ui_theme
