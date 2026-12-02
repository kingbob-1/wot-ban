# -*- coding: utf-8 -*-
"""便携包构建口径回归测试（v1.0.2 修复 P1/P2 后）。

覆盖：
- 便携包必需文件清单包含 ``src/main.py``（不再是根 ``main.py``）与 ``docs/images/``
  （README 配图目录；缺失会导致包内 README 配图断链）；
- 必需文件清单不含本地 gitignored 的 ``docs/shots/`` 截图目录（干净克隆也能构建）；
- 便携包组装不复制任何界面截图，仅允许 ``docs/images/`` 下的 README 配图；
  判据 = **README 里引用的每张 ``docs/images/*`` 图片都真实存在且随包复制**
  （不写死具体图片名 —— 2026-12-02 README 改版为 5 张图后，写死首图的旧断言误报）；
- 复制 src 源码树时排除本地 QA 脚本、Python 缓存/编译产物（``__pycache__`` /
  ``*.pyc`` / ``*.pyo``）与 ``.pytest_cache``；
- 自检运行产生的源码缓存必须在压缩前清理（``purge_source_caches`` /
  ``assert_no_source_caches``），且 ``create_zip`` 对 pyc 兜底跳过；
- 运行期依赖清单含 ``PySide6==<版本>`` / ``requests`` / ``openpyxl``，自检 import 清单
  含 ``src.stats.box_client``（P1：缺 requests/openpyxl 会导致盒子战绩失效、xlsx 导入不可用）；
- 插件随包资产（T2/R4）：以 **``plugin_dist/``** 为源（``index.json`` + ``README.md`` +
  ``.wotmod``）随包复制到便携包根目录 ``plugin_dist/``；``plugin/dist`` 是本地构建产物
  （.gitignore 排除），干净克隆**不得要求它存在**；包内仍兼容复制一份到 ``plugin/dist/``，
  安装说明同时复制到 ``plugin/`` 与 ``docs/``；
- 插件发行目录缺 wotmod / 缺 index.json / 索引与文件 sha256 不一致时，检查与组装必须报
  ``BuildError``（不静默生成残缺包）；打包后自检 ``collect_plugin_dist_problems`` 复核；
- 组装后的自检能发现本地 QA 脚本误入包；
- 名单归档（首启免下载）：组装时把归档复制进 ``<包根>/data/archive/``（与
  ``Config.archive_dir`` 默认值一致）、清单里的本机绝对路径必须脱敏、缺期/超体积/缺目录
  一律 ``BuildError``（不静默打残档进发行包）；
- 生成的便携版 ``run.bat`` 指向 ``%PROJECT_DIR%src\\main.py``。

禁止真实下载/打包：本测试只 import ``scripts/build_portable.py`` 的常量与函数，
再用临时目录验证 ``shutil`` 复制规则，不触碰网络与 dist/build 目录。
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BUILD_SCRIPT = PROJECT_ROOT / "scripts" / "build_portable.py"
MODULE_NAME = "wot_ban_build_portable"
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif")
# README 里通过 markdown 图片语法引用的 docs/images 图片（**不写死某一张**：
# 2026-12-02 README 改版后是 5 张图，写死首图会把正常改版当成失败）。
README_IMAGE_REF_RE = re.compile(r"!\[[^\]]*\]\((docs/images/[^)\s]+)\)")
# T2/R4 插件随包资产（硬校验）：plugin_dist/ 是发行源，含 index.json + README.md + wotmod；
# plugin/dist 只是本地构建产物，干净克隆不得要求它存在。
FAKE_WOTMOD_NAME = "wotban_bridge_0.1.1_2.4.2.0.wotmod"
FAKE_WOTMOD_RELATIVE = "plugin_dist/" + FAKE_WOTMOD_NAME
FAKE_PLUGIN_DOC_RELATIVE = "plugin/docs/安装说明-插件.md"
FAKE_PLUGIN_DIST_RELATIVE = "plugin_dist"
FAKE_PLUGIN_DIST_README = "plugin_dist/README.md"
FAKE_PLUGIN_DIST_INDEX = "plugin_dist/index.json"
# 名单归档（首启免下载）：随包落在 <包根>/data/archive/，由 Config.archive_dir 默认值命中。
# 假项目只造小样本（2 期 CSV + 1 期 xlsx + 1 份 wgid），真实基线用降级 requirements 覆盖。
FAKE_BAN_ARCHIVE_RELATIVE = "data/archive"
FAKE_BAN_ARCHIVE_REQUIREMENTS = {"csv": 2, "xlsx": 1, "wgid": 1, "csv_lines": 2}
FAKE_CSV_DAYS = ("2026-11-01", "2026-11-02")
FAKE_XLSX_DAY = "2020-08-14"
FAKE_WGID_DAY = "2026-11-01"


def load_build_portable():
    """按文件路径加载 scripts/build_portable.py（scripts 非包，避免改 sys.path）。"""
    if MODULE_NAME in sys.modules:
        return sys.modules[MODULE_NAME]
    spec = importlib.util.spec_from_file_location(MODULE_NAME, str(BUILD_SCRIPT))
    if spec is None or spec.loader is None:
        raise AssertionError("无法加载便携包构建脚本：%s" % BUILD_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


def readme_image_refs(project_root: Path = PROJECT_ROOT) -> list:
    """README 里引用的 ``docs/images/*`` 图片相对路径（按出现顺序去重）。

    ⛔ 不写死具体图片名：README 改版（1 张 → 5 张、换格式）不应让构建回归测试变红，
    真正的判据是「引用的图都真实存在、且都能随包复制」。
    """
    readme = Path(project_root) / "README.md"
    if not readme.is_file():
        return []
    text = readme.read_text(encoding="utf-8")
    refs: list = []
    for match in README_IMAGE_REF_RE.finditer(text):
        ref = match.group(1)
        if ref not in refs:
            refs.append(ref)
    return refs


def _make_fake_plugin_dist(root: Path, payload: bytes = b"fake wotmod bytes") -> Path:
    """构造假插件发行目录 plugin_dist/：wotmod + index.json（真实 sha256/size）+ README.md。"""
    dist = root / FAKE_PLUGIN_DIST_RELATIVE
    dist.mkdir(parents=True, exist_ok=True)
    wotmod = dist / FAKE_WOTMOD_NAME
    wotmod.write_bytes(payload)
    entry = {
        "file": FAKE_WOTMOD_NAME,
        "mod_version": "0.1.1",
        "game_version": "2.4.2.0",
        "sha256": hashlib.sha256(payload).hexdigest(),
        "size": len(payload),
    }
    index = {"schema": 1, "updated_at": "2026-11-28", "plugins": [entry]}
    (dist / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (dist / "README.md").write_text("# 插件发行目录\n", encoding="utf-8")
    return dist


def _make_fake_project(root: Path, with_shots: bool = True) -> None:
    """构造最小假项目树（可选带本地 docs/shots 截图），用于验证组装排除规则。"""
    (root / "src" / "ui").mkdir(parents=True)
    (root / "src" / "main.py").write_text("# main\n", encoding="utf-8")
    (root / "src" / "ui" / "main_window.py").write_text("# ui\n", encoding="utf-8")
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "使用说明.md").write_text("# 使用说明\n", encoding="utf-8")
    (root / "docs" / "第三方组件许可.md").write_text("# 第三方组件许可\n", encoding="utf-8")
    (root / "docs" / "P4-启动器.md").write_text("# 启动器\n", encoding="utf-8")
    # README 首图目录（仓库内唯一允许入包的图片）
    (root / "docs" / "images").mkdir()
    (root / "docs" / "images" / "v1.0-main.jpg").write_bytes(b"\xff\xd8\xff fake jpeg")
    if with_shots:
        (root / "docs" / "shots").mkdir()
        (root / "docs" / "shots" / "real_01_main_hit.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (root / "LICENSE").write_text("MIT License\n", encoding="utf-8")
    (root / "README.md").write_text("# readme\n\n![界面示意图](docs/images/v1.0-main.jpg)\n",
                                   encoding="utf-8")
    (root / "坦克世界国服案底簿.exe").write_bytes(b"MZ fake launcher")
    (root / "assets").mkdir()
    (root / "assets" / "app.ico").write_bytes(b"ico fake")
    # 插件随包资产（T2/R4 硬校验）：发行源 = plugin_dist/（wotmod + index.json + README.md）；
    # plugin/dist 故意不建 —— 干净克隆没有本地插件构建产物，构建脚本不得要求它存在。
    _make_fake_plugin_dist(root)
    _make_fake_ban_archive(root)
    (root / "plugin" / "docs").mkdir(parents=True)
    (root / FAKE_PLUGIN_DOC_RELATIVE).write_text("# 插件安装说明\n", encoding="utf-8")


def _make_fake_ban_archive(root: Path) -> None:
    """造最小名单归档（csv / xlsx / wgid 三类 + 含本机绝对路径的清单，用于验证脱敏）。"""
    archive = root / FAKE_BAN_ARCHIVE_RELATIVE
    (archive / "csv").mkdir(parents=True)
    (archive / "xlsx").mkdir()
    (archive / "wgid").mkdir()
    for day in FAKE_CSV_DAYS:
        (archive / "csv" / ("%s.csv" % day)).write_text("昵称,原因,时长\n", encoding="utf-8")
    (archive / "xlsx" / ("%s.xlsx" % FAKE_XLSX_DAY)).write_bytes(b"PK fake xlsx")
    (archive / "wgid" / ("%s.json" % FAKE_WGID_DAY)).write_text(
        json.dumps({"date": FAKE_WGID_DAY, "items": []}), encoding="utf-8")
    (archive / "csv" / "_manifest.jsonl").write_text(
        json.dumps({
            "date": FAKE_CSV_DAYS[0],
            "fetched_at": "2026-11-18T10:35:38+08:00",
            "path": str(archive / "csv" / ("%s.csv" % FAKE_CSV_DAYS[0])),
            "bytes": 42,
            "csv_data_lines": 1,
        }, ensure_ascii=False) + "\n",
        encoding="utf-8")
    (archive / "xlsx" / "_manifest.jsonl").write_text(
        json.dumps({
            "batch_day": FAKE_XLSX_DAY,
            "announcement_url": "https://example.invalid/ann",
            "announcement_title": "使用违规插件账号首批封停公告",
            "xlsx_file": str(archive / "xlsx" / ("%s.xlsx" % FAKE_XLSX_DAY)),
            "files": [{"file": str(archive / "xlsx" / ("%s.xlsx" % FAKE_XLSX_DAY))}],
        }, ensure_ascii=False) + "\n",
        encoding="utf-8")


def test_required_files_include_src_main():
    """必需文件口径 = src/main.py（根 main.py 已移入 src）。"""
    module = load_build_portable()
    cfg = module.BuildConfig(project_root=PROJECT_ROOT)
    cfg.resolve_paths()
    files = module.collect_source_files(cfg)
    assert "src/main.py" in files, "必需文件清单缺少 src/main.py：%s" % sorted(files)
    assert files["src/main.py"] == PROJECT_ROOT / "src" / "main.py"
    assert files["src/main.py"].is_file(), "src/main.py 不存在：%s" % files["src/main.py"]
    assert "main.py" not in files, "旧根入口 main.py 不应再出现在必需文件清单"


def test_required_files_include_readme_image_dir():
    """必需文件清单包含 docs/images（README 配图目录），且 README 引用的图都真实存在。"""
    module = load_build_portable()
    cfg = module.BuildConfig(project_root=PROJECT_ROOT)
    cfg.resolve_paths()
    files = module.collect_source_files(cfg)
    image_labels = [label for label in files if "docs/images" in label]
    assert image_labels, "必需文件清单缺少 docs/images：%s" % sorted(files)
    for label in image_labels:
        assert Path(files[label]).exists(), "%s 不存在：%s" % (label, files[label])
    refs = readme_image_refs()
    assert refs, "README 未引用 docs/images/ 下的任何图片"
    images_dir = (PROJECT_ROOT / "docs" / "images").resolve()
    for ref in refs:
        target = (PROJECT_ROOT / ref).resolve()
        assert target.is_file(), "README 引用的图片不存在：%s" % ref
        assert images_dir in target.parents, "README 图片不在 docs/images/ 下：%s" % ref


def test_required_files_exclude_local_screenshots():
    """必需文件清单不得包含本地 docs/shots 截图目录（干净克隆不应因此构建失败）。"""
    module = load_build_portable()
    cfg = module.BuildConfig(project_root=PROJECT_ROOT)
    cfg.resolve_paths()
    files = module.collect_source_files(cfg)
    assert not any("shots" in label for label in files), "必需文件清单仍含截图目录：%s" % sorted(files)
    shots_path = (PROJECT_ROOT / "docs" / "shots").resolve()
    resolved = {Path(value).resolve() for value in files.values()}
    assert shots_path not in resolved, "必需文件清单仍把 docs/shots 列为必需：%s" % shots_path


def test_environment_check_passes_without_local_screenshots(tmp_path):
    """模拟干净克隆（无 docs/shots、无本地 plugin/dist）时，环境检查不应缺必需项。"""
    module = load_build_portable()
    root = tmp_path / "clean_clone"
    _make_fake_project(root, with_shots=False)
    # 干净克隆只有入库的 plugin_dist/，没有本地插件构建产物 plugin/dist。
    assert not (root / "plugin" / "dist").exists(), "夹具不应造 plugin/dist（验证构建不依赖它）"
    cfg = module.BuildConfig(project_root=root)
    cfg.resolve_paths()
    problems = module.check_environment(cfg, requirements=FAKE_BAN_ARCHIVE_REQUIREMENTS)
    missing = [item for item in problems if item.startswith("缺少必需文件")]
    assert missing == [], "干净克隆仍缺必需文件：%s" % missing
    plugin_problems = [item for item in problems if "插件" in item]
    assert plugin_problems == [], "干净克隆不应缺插件随包资源（plugin_dist）：%s" % plugin_problems
    archive_problems = [item for item in problems if "名单归档" in item]
    assert archive_problems == [], "干净克隆不应缺名单归档：%s" % archive_problems


def test_stage_copy_ships_readme_image_only(tmp_path):
    """组装便携包时复制 docs/images/（README 配图可用），但不含任何 docs/shots 截图。"""
    module = load_build_portable()
    root = tmp_path / "fake_project"
    _make_fake_project(root, with_shots=True)
    cfg = module.BuildConfig(project_root=root)
    cfg.resolve_paths()
    stage = tmp_path / "stage"
    module.copy_source_tree(cfg, stage)

    assert (stage / "src" / "main.py").is_file(), "src 树未复制"
    assert (stage / "docs" / "使用说明.md").is_file(), "使用说明未复制"
    for ref in readme_image_refs(root):
        assert (stage / ref).is_file(), "README 引用的图片未随包复制：%s" % ref
    assert (stage / "README.md").is_file(), "README 未复制"
    # T2/R4 插件随包资产：包内 plugin_dist/ 含 wotmod + index.json + README.md；
    # 兼容旧路径 plugin/dist/ 也有一份 wotmod；安装说明同时复制到 plugin/ 与 docs/。
    assert (stage / FAKE_WOTMOD_RELATIVE).is_file(), "插件 .wotmod 未随包复制到 plugin_dist/"
    assert (stage / FAKE_PLUGIN_DIST_INDEX).is_file(), "插件 index.json 未随包复制"
    assert (stage / FAKE_PLUGIN_DIST_README).is_file(), "插件发行 README 未随包复制"
    assert (stage / "plugin" / "dist" / FAKE_WOTMOD_NAME).is_file(), "兼容旧路径 plugin/dist 未复制"
    assert (stage / "plugin" / "安装说明-插件.md").is_file(), "插件安装说明未复制到 plugin/ 根"
    assert (stage / "docs" / "安装说明-插件.md").is_file(), "插件安装说明未复制到 docs/"
    assert not (stage / "docs" / "shots").exists(), "便携包不应包含 docs/shots 目录"
    image_files = [
        path.relative_to(stage).as_posix()
        for path in stage.rglob("*")
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
    ]
    assert image_files, "便携包应含 README 首图"
    assert all(
        name.startswith("docs/images/") for name in image_files
    ), "便携包只允许 docs/images 下图片，实际：%s" % image_files


def test_missing_plugin_wotmod_raises_build_error(tmp_path):
    """插件资源硬校验：plugin_dist 没有 .wotmod 时组装必须 BuildError（不得静默生成残缺包）。"""
    module = load_build_portable()
    root = tmp_path / "fake_without_wotmod"
    _make_fake_project(root, with_shots=False)
    for wotmod in (root / "plugin_dist").glob("*.wotmod"):
        wotmod.unlink()
    cfg = module.BuildConfig(project_root=root)
    cfg.resolve_paths()
    stage = tmp_path / "stage"
    with pytest.raises(module.BuildError) as info:
        module.copy_source_tree(cfg, stage)
    message = str(info.value)
    assert "plugin_dist" in message and ".wotmod" in message, message
    assert not (stage / "plugin").exists(), "缺 .wotmod 时不应产出任何 plugin/ 目录"
    assert not (stage / "plugin_dist").exists(), "缺 .wotmod 时不应产出任何 plugin_dist/ 目录"


def test_check_environment_reports_missing_plugin_resources(tmp_path):
    """环境检查（硬校验前置提示）：缺 plugin_dist 与缺安装说明都要报出，不能静默跳过。"""
    module = load_build_portable()
    root = tmp_path / "fake_without_plugin"
    _make_fake_project(root, with_shots=False)
    shutil.rmtree(root / "plugin_dist")  # 插件发行目录缺失
    shutil.rmtree(root / "plugin")       # 插件安装说明也缺失
    cfg = module.BuildConfig(project_root=root)
    cfg.resolve_paths()
    problems = module.check_environment(cfg, requirements=FAKE_BAN_ARCHIVE_REQUIREMENTS)
    text = "\n".join(problems)
    assert "缺少对局中插件发行目录" in text, problems
    assert "缺少插件安装说明" in text, problems


def test_check_environment_reports_plugin_index_mismatch(tmp_path):
    """环境检查：索引登记的 sha256 与文件不一致时必须报出（防发残缺包）。"""
    module = load_build_portable()
    root = tmp_path / "fake_bad_sha"
    _make_fake_project(root, with_shots=False)
    (root / FAKE_WOTMOD_RELATIVE).write_bytes(b"FAKE wotmod bytes")  # 同长度、不同内容
    cfg = module.BuildConfig(project_root=root)
    cfg.resolve_paths()
    problems = module.check_environment(cfg, requirements=FAKE_BAN_ARCHIVE_REQUIREMENTS)
    text = "\n".join(problems)
    assert "sha256" in text, problems
    stage = tmp_path / "stage"
    with pytest.raises(module.BuildError) as info:
        module.copy_source_tree(cfg, stage)
    assert "plugin_dist" in str(info.value)


def test_plugin_dist_index_validation_reads_schema(tmp_path):
    """load_plugin_dist_index：非法 JSON / schema 不支持 / plugins 为空都要给出中文错误。"""
    module = load_build_portable()
    dist = _make_fake_plugin_dist(tmp_path / "proj")
    index, error = module.load_plugin_dist_index(dist)
    assert error == "" and index["schema"] == 1
    assert len(index["plugins"]) == 1
    (dist / "index.json").write_text("{broken", encoding="utf-8")
    index, error = module.load_plugin_dist_index(dist)
    assert index is None and "不是合法 JSON" in error, error
    (dist / "index.json").write_text(json.dumps({"schema": 2, "plugins": []}),
                                     encoding="utf-8")
    index, error = module.load_plugin_dist_index(dist)
    assert index is None and "schema" in error, error


def test_qa_scripts_excluded_from_src_copy(tmp_path):
    """复制 src 树：保留业务源码，排除本地 QA 脚本与缓存/编译产物。"""
    module = load_build_portable()
    source = tmp_path / "src"
    target = tmp_path / "stage_src"
    (source / "ui").mkdir(parents=True)
    (source / "__pycache__").mkdir()
    (source / ".pytest_cache").mkdir()
    (source / "main.py").write_text("# main\n", encoding="utf-8")
    (source / "ui" / "main_window.py").write_text("# ui\n", encoding="utf-8")
    for name in module.LOCAL_QA_SCRIPTS:
        (source / "ui" / name).write_text("# local qa only\n", encoding="utf-8")
    (source / "ui" / "cached.pyc").write_bytes(b"cache")
    (source / "ui" / "cached.pyo").write_bytes(b"cache")
    (source / ".pytest_cache" / "v" / "cache").mkdir(parents=True)
    (source / ".pytest_cache" / "v" / "cache" / "nodeids").write_text("x", encoding="utf-8")
    (source / "__pycache__" / "main.cpython-312.pyc").write_bytes(b"cache")

    shutil.copytree(str(source), str(target), ignore=module.source_ignore_patterns())
    copied = {path.relative_to(target).as_posix() for path in target.rglob("*") if path.is_file()}

    assert "main.py" in copied
    assert "ui/main_window.py" in copied
    for name in module.LOCAL_QA_SCRIPTS:
        assert "ui/%s" % name not in copied, "本地 QA 脚本不应进包：%s" % name
    assert not any(path.endswith((".pyc", ".pyo")) for path in copied), \
        "编译产物不应进包：%s" % sorted(copied)
    assert not any("__pycache__" in path for path in copied), "缓存目录不应进包：%s" % sorted(copied)
    assert not any(".pytest_cache" in path for path in copied), \
        "pytest 缓存不应进包：%s" % sorted(copied)


def test_purge_source_caches_removes_selfcheck_pyc(tmp_path):
    """自检运行产生的源码缓存：压缩前可清理，清理后自检通过；有泄漏时自检报错。"""
    module = load_build_portable()
    stage = tmp_path / "stage"
    cache_dir = stage / "src" / "ui" / "__pycache__"
    cache_dir.mkdir(parents=True)
    (stage / "src" / "main.py").write_text("# main\n", encoding="utf-8")
    (stage / "src" / "ui" / "main_window.py").write_text("# ui\n", encoding="utf-8")
    (cache_dir / "main_window.cpython-312.pyc").write_bytes(b"cache")
    (stage / "src" / "ui" / "stray.pyc").write_bytes(b"cache")

    assert module.list_source_cache_artifacts(stage), "应能发现源码缓存"
    with pytest.raises(module.BuildError):
        module.assert_no_source_caches(stage)

    removed = module.purge_source_caches(stage)
    assert removed >= 2, "应删除 __pycache__ 与 *.pyc：%d" % removed
    assert module.list_source_cache_artifacts(stage) == []
    module.assert_no_source_caches(stage)  # 不抛异常


def test_zip_skips_pycache_and_pyc(tmp_path):
    """create_zip 兜底跳过 __pycache__ / *.pyc（即使清理遗漏也不得进入 zip）。"""
    module = load_build_portable()
    stage = tmp_path / "stage"
    (stage / "src" / "ui" / "__pycache__").mkdir(parents=True)
    (stage / "src" / "main.py").write_text("# main\n", encoding="utf-8")
    (stage / "src" / "ui" / "main_window.py").write_text("# ui\n", encoding="utf-8")
    (stage / "src" / "ui" / "__pycache__" / "main_window.cpython-312.pyc").write_bytes(b"cache")
    (stage / "src" / "ui" / "stray.pyc").write_bytes(b"cache")
    zip_path = module.create_zip(stage, tmp_path / "out.zip")
    with zipfile.ZipFile(str(zip_path)) as archive_obj:
        names = archive_obj.namelist()
    assert any(name.endswith("src/main.py") for name in names)
    assert not any("__pycache__" in name or name.endswith((".pyc", ".pyo")) for name in names), \
        "zip 混入缓存/编译产物：%s" % names


def test_runtime_dependency_manifest():
    """P1：运行期依赖清单必须含 PySide6/requests/openpyxl，自检 import 含 box_client。"""
    module = load_build_portable()
    cfg = module.BuildConfig(project_root=PROJECT_ROOT)
    packages = module.runtime_package_specs(cfg)
    assert packages[0] == "PySide6==%s" % cfg.pyside_version, packages
    assert "requests" in packages and "openpyxl" in packages, packages
    for module_name in ("PySide6", "requests", "openpyxl", "src.stats.box_client"):
        assert module_name in module.RUNTIME_IMPORT_CHECKS, module.RUNTIME_IMPORT_CHECKS
    assert "src.stats.box_client" in module.RUNTIME_IMPORT_CHECKS
    # 源码真实依赖位置（requests 硬依赖 box_client；openpyxl 供 xlsx 解析）
    assert "import requests" in (PROJECT_ROOT / "src" / "stats" / "box_client.py").read_text(
        encoding="utf-8")
    assert "import openpyxl" in (PROJECT_ROOT / "src" / "fetcher" / "parsers.py").read_text(
        encoding="utf-8")


def test_stage_assertion_detects_qa_script_leak(tmp_path):
    """自检函数：干净包通过，误入 QA 脚本时报 BuildError。"""
    module = load_build_portable()
    stage = tmp_path / "stage"
    (stage / "src" / "ui").mkdir(parents=True)
    (stage / "src" / "main.py").write_text("# main\n", encoding="utf-8")
    module.assert_qa_scripts_excluded(stage)
    (stage / "src" / "ui" / "screenshot.py").write_text("# leak\n", encoding="utf-8")
    with pytest.raises(module.BuildError):
        module.assert_qa_scripts_excluded(stage)


def test_portable_run_bat_points_to_src_main():
    """便携版 run.bat 必须用 %PROJECT_DIR%src\\main.py 启动，且全 ASCII。"""
    module = load_build_portable()
    text = "\r\n".join(module.portable_run_bat_lines())
    assert "%PROJECT_DIR%src\\main.py" in text, "便携版 run.bat 未指向 src\\main.py"
    text.encode("ascii")  # 非 ASCII 会抛 UnicodeEncodeError


# ------------------------------------------------------------ 名单归档（首启免下载）
def test_ban_archive_target_matches_config_default():
    """包内归档目标必须等于 Config.archive_dir 的默认值（否则首启仍会去联网抓取）。"""
    module = load_build_portable()
    assert module.BAN_ARCHIVE_DIR_NAME == Path("data") / "archive", module.BAN_ARCHIVE_DIR_NAME
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from src.config import Config  # noqa: E402 - 与其它测试同口径

    cfg = Config()
    assert Path(cfg.archive_dir) == Path(cfg.project_root) / module.BAN_ARCHIVE_DIR_NAME, (
        "Config.archive_dir 默认值 %s 与包内归档目标 %s 不一致"
        % (cfg.archive_dir, module.BAN_ARCHIVE_DIR_NAME)
    )


def test_copy_ban_archive_copies_and_sanitizes(tmp_path):
    """归档复制进 <包根>/data/archive/，清单里的本机绝对路径必须脱敏，非数据文件不随包。"""
    module = load_build_portable()
    root = tmp_path / "proj_archive_ok"
    _make_fake_project(root, with_shots=False)
    cfg = module.BuildConfig(project_root=root)
    cfg.resolve_paths()
    stage = tmp_path / "stage"
    stats = module.copy_ban_archive(cfg, stage, requirements=FAKE_BAN_ARCHIVE_REQUIREMENTS)
    assert stats["copied"] == {"csv": 2, "xlsx": 1, "wgid": 1}, stats
    archive = stage / FAKE_BAN_ARCHIVE_RELATIVE
    assert (archive / "csv" / "2026-11-01.csv").is_file()
    assert (archive / "csv" / "2026-11-02.csv").is_file()
    assert (archive / "xlsx" / "2020-08-14.xlsx").is_file()
    assert (archive / "wgid" / "2026-11-01.json").is_file()
    for manifest in archive.rglob("_manifest.jsonl"):
        text = manifest.read_text(encoding="utf-8")
        assert str(root) not in text, "包内清单泄露本机绝对路径：%s" % manifest
        assert "G:/" not in text and "G:\\\\" not in text, "包内清单含盘符路径：%s" % manifest
    csv_entry = json.loads((archive / "csv" / "_manifest.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert csv_entry["path"] == "csv/2026-11-01.csv", csv_entry
    xlsx_entry = json.loads((archive / "xlsx" / "_manifest.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert xlsx_entry["xlsx_file"] == "xlsx/2020-08-14.xlsx", xlsx_entry
    # 调研脚本 / 日志 / 诊断产物不得随包（只带官方数据本身）
    assert not list(archive.glob("*.py"))
    assert not list(archive.glob("*.log"))
    assert not (archive / "_diagnostics").exists()


def test_copy_ban_archive_missing_raises(tmp_path):
    """归档目录缺失：环境检查要报出，组装必须 BuildError（不得静默出无归档包）。"""
    module = load_build_portable()
    root = tmp_path / "proj_without_archive"
    _make_fake_project(root, with_shots=False)
    shutil.rmtree(root / FAKE_BAN_ARCHIVE_RELATIVE)
    cfg = module.BuildConfig(project_root=root)
    cfg.resolve_paths()
    assert module.resolve_ban_archive(cfg) is None
    problems = module.check_environment(cfg, requirements=FAKE_BAN_ARCHIVE_REQUIREMENTS)
    assert any("名单归档" in item for item in problems), problems
    with pytest.raises(module.BuildError) as info:
        module.copy_ban_archive(cfg, tmp_path / "stage", requirements=FAKE_BAN_ARCHIVE_REQUIREMENTS)
    assert "名单归档" in str(info.value)


def test_check_ban_archive_reports_short_periods_and_oversize(tmp_path, monkeypatch):
    """缺期 / 条目不足 / 超体积都要报问题（宁可构建失败，也不打残档进发行包）。"""
    module = load_build_portable()
    root = tmp_path / "proj_archive_short"
    _make_fake_project(root, with_shots=False)
    source = root / FAKE_BAN_ARCHIVE_RELATIVE
    problems = module.check_ban_archive(source)  # 走真实基线 96 / 18 / 255000
    text = "；".join(problems)
    assert "名单归档缺期" in text, problems
    assert "条目不足" in text, problems
    monkeypatch.setattr(module, "BAN_ARCHIVE_SIZE_LIMIT", 1)
    problems = module.check_ban_archive(source, requirements=FAKE_BAN_ARCHIVE_REQUIREMENTS)
    assert any("体积" in item for item in problems), problems


def test_ban_archive_filename_convention(tmp_path):
    """批次文件名必须是 YYYY-MM-DD（防止把临时文件/备份副本误打进包）。"""
    module = load_build_portable()
    root = tmp_path / "proj_archive_badname"
    _make_fake_project(root, with_shots=False)
    source = root / FAKE_BAN_ARCHIVE_RELATIVE
    (source / "csv" / "2026-11-03.csv.bak").write_text("x\n", encoding="utf-8")
    problems = module.check_ban_archive(source, requirements=FAKE_BAN_ARCHIVE_REQUIREMENTS)
    # 备份副本后缀不是 .csv，不会被 glob 到；换成非法命名的 .csv 再验一次
    assert not any("不合规" in item for item in problems), problems
    (source / "csv" / "临时副本.csv").write_text("x\n", encoding="utf-8")
    problems = module.check_ban_archive(source, requirements=FAKE_BAN_ARCHIVE_REQUIREMENTS)
    assert any("文件名不合规" in item for item in problems), problems
