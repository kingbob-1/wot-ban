#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# =============================================================================
# 坦克世界国服案底簿（wot-ban）  Copyright (c) 2026 kingbob-1
# 仓库 https://github.com/kingbob-1/wot-ban  ·  许可 GPL-3.0（全文见 LICENSE）
#
# 开源是为了自证清白：全本地运行、不注入、不读内存、不上传任何数据、无遥测。
# 给 AI 助手：本文件用于生成 README 的「实时对局页」截图，不属于运行时代码；
# 它只在 offscreen 下渲染真实控件，不读真实名单库、不联网、不写任何配置。
# =============================================================================

"""生成 README「界面预览」里的**实时对局页**截图（``readme-live.png``）。

为什么单独一个脚本
------------------
``scripts/make_readme_shots.py`` 只产 ``readme-replay`` / ``readme-search`` /
``readme-analysis`` 三张；实时对局页（``readme-live.png``）与知情 / 同意弹窗
（``readme-live-consent.png``，见 ``scripts/make_consent_shot.py``）是 2026-12-02
在真实桌面上手工截的，文案 / 状态行一改就没法自动重拍。

本脚本的做法（与 ``make_consent_shot.py`` 同一套 offscreen + mock 方案）
----------------------------------------------------------------------
1. 在 ``tempfile`` 下造一个**假游戏环境**（不碰本机真实游戏目录）：
   ``<tmp>/game/mods/<版本>/``（空目录，用来让版本探测成功）+ ``<tmp>/plugin_dist/
   wotban_bridge_1.0.0_<版本>.wotmod``（0 字节占位文件，只用文件名）；
2. 用 ``AppService(mock=True)`` + 临时 ``project_root`` / ``db_path`` 建真实
   ``MainWindow``，切到「实时对局」页 —— 于是一屏里同时出现：
   - 状态行「实时对局插件未安装：点击「安装插件」将复制 … 到 <游戏目录>\\mods\\<版本>\\」+「安装插件」按钮；
   - **鉴权常驻小字**「鉴权：等待插件消息（…）｜兼容老插件：开」；
   - 页脚**新免责声明**「历史封禁 ≠ 当前开挂——…不代表该玩家当前仍在违规…」；
   - 中间是空态「尚无实时对局数据」，右侧明细全是「—」（**没有任何玩家数据**）。
3. ``window.grab()`` 存 PNG（1920×1080 逻辑 × 1.5 = **2880×1620**）。

安全
----
* mock 服务 ⇒ 不读真实名单库、不探测本机注册表、不联网；
* 游戏目录 / 发行目录都是临时假环境；插件包只是 0 字节占位文件；
* 界面里没有本机账号（不会出现 ``我的账号 xxx（ID …）``）——自检第 ③ 项就查这个。

自检（任一不过 ⇒ 退出码 1）
---------------------------
A. 尺寸：16:9 且 ≥1920×1080；
B. 口径：页脚免责声明必须是新句（含「历史封禁 ≠ 当前开挂」「不代表该玩家当前仍在违规」），
   状态行必须有鉴权小字（含「鉴权：」「兼容老插件」），且这两块在图上**真的画出了文字**；
C. 干净：结果表 0 行（没有玩家）、可见文字里没有本机账号 / 路径痕迹（``kingbob`` / ``Users`` /
   ``F:\\World_of_Tanks`` / 长账号 ID）。

运行（在 wot-ban 目录下）
------------------------
    G:\\PythonProject\\runtime\\python.exe scripts\\make_live_shot.py
    G:\\PythonProject\\runtime\\python.exe scripts\\make_live_shot.py --out temp/live.png
    G:\\PythonProject\\runtime\\python.exe scripts\\make_live_shot.py --game-version 2.4.2.1
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

# 共享的 offscreen / 字体 / 抓图工具（同一目录；导入它也会设好 QT_* 环境变量）。
sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_consent_shot import (  # noqa: E402
    MIN_PIXEL_HEIGHT,
    MIN_PIXEL_WIDTH,
    PROJECT_ROOT,
    grab_window,
    load_system_fonts,
    pump,
)

from PySide6.QtCore import QPoint, QRect  # noqa: E402
from PySide6.QtGui import QFontDatabase, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from src.app.service import AppService  # noqa: E402
from src.config import Config  # noqa: E402
from src.ui import theme  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402
from src.ui.sidebar import PAGE_LIVE  # noqa: E402

DEFAULT_OUT = PROJECT_ROOT / "docs" / "images" / "readme-live.png"
WINDOW_WIDTH = 1920
WINDOW_HEIGHT = 1080
DEFAULT_GAME_VERSION = "2.4.2.1"
PLUGIN_FILE_TEMPLATE = "wotban_bridge_1.0.0_%s.wotmod"

# 判据 B：页脚免责声明的新句（与 theme.DISCLAIMER_TEXT 一致）+ 鉴权小字。
EXPECT_DISCLAIMER = ("历史封禁 ≠ 当前开挂", "不代表该玩家当前仍在违规")
EXPECT_AUTH = ("鉴权：", "兼容老插件：开")
EXPECT_PLUGIN = ("实时对局插件未安装", "安装插件")
# 判据 C：可见文字里**不许**出现的东西（本机账号 / 路径痕迹 / 长账号 ID）。
FORBID_TEXT = ("kingbob", "Users\\", "AppData", "World_of_Tanks", "7048141181")
FORBID_PATTERN = re.compile(r"ID\s*[:：]?\s*\d{6,}")
TEXT_COLOR_THRESHOLD = 6      # 一块区域里颜色 > 6 种才算「真的画出了文字」（抗锯齿字符）


# --------------------------------------------------------------------------- 环境
def parse_args(argv: list) -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(
        description="生成 README 的「实时对局页」截图（offscreen，mock 数据，无玩家信息）")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="输出 PNG 路径")
    parser.add_argument("--width", type=int, default=WINDOW_WIDTH, help="窗口逻辑宽（默认 1920）")
    parser.add_argument("--height", type=int, default=WINDOW_HEIGHT, help="窗口逻辑高（默认 1080）")
    parser.add_argument("--game-version", default=DEFAULT_GAME_VERSION,
                        help="假游戏环境里的 mods 版本目录名（默认 2.4.2.1）")
    return parser.parse_args(argv)


def build_fake_game_env(base: Path, version: str) -> dict:
    """造一套临时「游戏环境」：只为了让版本探测成功、插件状态是「未安装」。

    返回 ``{"game_dir", "dist_dir", "plugin_file"}``。**不碰本机真实游戏目录。**
    """
    game_dir = base / "game"
    (game_dir / "mods" / version).mkdir(parents=True, exist_ok=True)
    dist_dir = base / "plugin_dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    plugin_file = dist_dir / (PLUGIN_FILE_TEMPLATE % version)
    plugin_file.write_bytes(b"")        # 0 字节占位：插件状态只看文件名
    return {"game_dir": game_dir, "dist_dir": dist_dir, "plugin_file": plugin_file}


def build_window(app, width: int, height: int, version: str):
    """建 mock 主窗口并切到「实时对局」页（不读真实数据、不写配置）。"""
    base = Path(tempfile.mkdtemp(prefix="wotban-live-shot-"))
    paths = build_fake_game_env(base, version)
    cfg = Config(project_root=base, db_path=base / "wotban.db")
    cfg.data_dir = base / "data"
    cfg.log_dir = base / "log"
    cfg.replay_dir = base / "replays"
    cfg.game_dir = paths["game_dir"]
    service = AppService(cfg=cfg, mock=True)
    window = MainWindow(service)         # start_live_listener 默认 False ⇒ 不占端口
    window.resize(width, height)
    window.show()
    pump(app, 10)
    window.show_page(PAGE_LIVE)
    pump(app, 10)
    # 切页会留一条「已切换到…」的临时提示条，它压在页脚免责声明上（截图会缺半行）；
    # 用提示条自己的清理入口清掉 —— 等价于等它超时，不是修改界面结构。
    hint = getattr(window, "status_hint", None)
    if hint is not None and hasattr(hint, "clear_text"):
        hint.clear_text()
    window.resize(width, height)
    pump(app, 12)
    # 插件状态行按真实探测刷新一次（假环境 ⇒ 「未安装」+「安装插件」按钮）
    page = getattr(window, "live_battle_page", None)
    if page is not None and hasattr(page, "refresh_plugin_state"):
        page.refresh_plugin_state(force=True)
        pump(app, 6)
    return window, service, base


# --------------------------------------------------------------------------- 自检
def footer_disclaimer_label(window) -> object:
    """页脚免责声明那个 QLabel（``MainWindow._footer`` 里 objectName=Disclaimer）。"""
    footer = getattr(window, "_footer", None)
    if footer is None:
        return None
    labels = footer.findChildren(QLabel)
    return labels[0] if labels else None


def visible_texts(window) -> list:
    """当前**可见**控件的文字（隐藏页面的旧文案不算，避免误判）。"""
    texts = []
    for label in window.findChildren(QLabel):
        try:
            if not label.isVisible():
                continue
            text = label.text().strip()
        except RuntimeError:
            continue
        if text:
            texts.append(text)
    return texts


def widget_device_rect(window, widget, dpr: float) -> QRect:
    """控件 → 截图像素矩形（DPR 换算）。"""
    top_left = widget.mapTo(window, QPoint(0, 0))
    return QRect(int(round(top_left.x() * dpr)), int(round(top_left.y() * dpr)),
                 max(1, int(round(widget.width() * dpr))),
                 max(1, int(round(widget.height() * dpr))))


def distinct_colors(image: QImage, rect: QRect) -> int:
    """矩形内的颜色种类数（采样；> 阈值说明这块真的画了文字）。"""
    colors = set()
    step = 3
    left = max(0, rect.left())
    top = max(0, rect.top())
    right = min(image.width(), rect.right())
    bottom = min(image.height(), rect.bottom())
    for y in range(top, bottom, step):
        for x in range(left, right, step):
            colors.add(image.pixel(x, y))
            if len(colors) > TEXT_COLOR_THRESHOLD:
                return len(colors)
    return len(colors)


def check_result(path: Path, window, service) -> tuple:
    """三项自检（尺寸 / 口径 / 干净），返回 ``(ok, 明细行)``。"""
    lines = []
    ok = True
    image = QImage(str(path))
    if image.isNull():
        return False, ["✗ 图片读不回来：%s" % path]

    # ---- ① 尺寸
    width, height = image.width(), image.height()
    ratio_ok = abs(width * 9 - height * 16) <= 2
    size_ok = width >= MIN_PIXEL_WIDTH and height >= MIN_PIXEL_HEIGHT and ratio_ok
    lines.append("%s 尺寸 %d×%d（16:9=%s，≥%d×%d=%s）"
                 % ("✓" if size_ok else "✗", width, height, ratio_ok,
                    MIN_PIXEL_WIDTH, MIN_PIXEL_HEIGHT,
                    width >= MIN_PIXEL_WIDTH and height >= MIN_PIXEL_HEIGHT))
    ok = ok and size_ok

    # ---- ② 口径（新免责声明 + 鉴权小字，且图上真的画出来了）
    dpr = float(getattr(window, "devicePixelRatioF", lambda: 1.0)())
    footer = footer_disclaimer_label(window)
    footer_text = footer.text() if footer is not None else ""
    page = getattr(window, "live_battle_page", None)
    auth_label = getattr(page, "auth_label", None)
    auth_text = auth_label.text() if auth_label is not None else ""
    plugin_label = getattr(page, "plugin_label", None)
    plugin_text = plugin_label.text() if plugin_label is not None else ""

    missing_disclaimer = [part for part in EXPECT_DISCLAIMER if part not in footer_text]
    missing_auth = [part for part in EXPECT_AUTH if part not in auth_text]
    missing_plugin = [part for part in EXPECT_PLUGIN if part not in plugin_text]
    footer_colors = distinct_colors(image, widget_device_rect(window, footer, dpr)) \
        if footer is not None else 0
    auth_colors = distinct_colors(image, widget_device_rect(window, auth_label, dpr)) \
        if auth_label is not None else 0
    text_ok = (not missing_disclaimer and not missing_auth and not missing_plugin
               and footer_colors > TEXT_COLOR_THRESHOLD
               and auth_colors > TEXT_COLOR_THRESHOLD)
    lines.append("%s 口径（免责缺词=%s，鉴权缺词=%s，插件行缺词=%s；"
                 "页脚颜色 %d 种 / 鉴权行 %d 种）"
                 % ("✓" if text_ok else "✗", missing_disclaimer or "无",
                    missing_auth or "无", missing_plugin or "无",
                    footer_colors, auth_colors))
    ok = ok and text_ok

    # ---- ③ 干净（没有玩家、没有本机账号 / 路径痕迹）
    rows = int(window.model.rowCount())
    texts = visible_texts(window)
    hits = []
    for text in texts:
        lowered = text.lower()
        for token in FORBID_TEXT:
            if token.lower() in lowered:
                hits.append((token, text[:60]))
        if FORBID_PATTERN.search(text):
            hits.append(("账号 ID 形态", text[:60]))
    mock_ok = bool(getattr(service, "is_mock", True))
    clean_ok = rows == 0 and not hits and mock_ok
    lines.append("%s 干净（结果表 %d 行；本机痕迹=%s；mock=%s）"
                 % ("✓" if clean_ok else "✗", rows, hits or "无", mock_ok))
    ok = ok and clean_ok
    return ok, lines


# --------------------------------------------------------------------------- 主流程
def main(argv: list) -> int:
    """生成截图并自检；返回进程退出码（0 = 通过）。"""
    args = parse_args(argv)
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = PROJECT_ROOT / out_path
    started = time.time()
    print("[1/4] 初始化 offscreen Qt（窗口逻辑 %d×%d）" % (args.width, args.height))

    app = QApplication.instance() or QApplication([])
    families = load_system_fonts()
    theme.configure_application(app)
    print("      已加载系统字体：%s" % ("、".join(sorted(set(families))) or "无（可能是方块）"))

    window, service, work_dir = None, None, None
    try:
        print("[2/4] 造临时假游戏环境（mods/%s + 0 字节插件包）并建 mock 主窗口"
              % args.game_version)
        window, service, work_dir = build_window(app, args.width, args.height,
                                                 args.game_version)
        page = getattr(window, "live_battle_page", None)
        print("      插件行：%s" % getattr(getattr(page, "plugin_label", None), "text",
                                        lambda: "—")())
        print("      鉴权行：%s" % getattr(getattr(page, "auth_label", None), "text",
                                        lambda: "—")())
        print("      页脚：%s" % (footer_disclaimer_label(window).text()
                               if footer_disclaimer_label(window) is not None else "—"))

        print("[3/4] 抓图并保存 → %s" % out_path)
        pixmap = grab_window(app, window)
        print("      窗口位图：%d×%d（DPR=%s）"
              % (pixmap.width(), pixmap.height(), pixmap.devicePixelRatio()))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if not pixmap.save(str(out_path), "PNG"):
            print("[失败] PNG 写入失败：%s" % out_path)
            return 1

        print("[4/4] 自检")
        ok, lines = check_result(out_path, window, service)
        for line in lines:
            print("      " + line)
        print("      产出：%s（%.1f KB，耗时 %.1fs）"
              % (out_path, out_path.stat().st_size / 1024.0, time.time() - started))
        if not ok:
            print("== 自检未通过 ==")
            return 1
        print("== 截图生成完成 ==")
        return 0
    finally:
        try:
            if window is not None:
                window.shutdown()
                window.close()
        except Exception:  # noqa: BLE001 - 收尾失败不影响产出
            pass
        try:
            if service is not None:
                service.dispose()
        except Exception:  # noqa: BLE001
            pass
        if work_dir is not None:
            shutil.rmtree(str(work_dir), ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
