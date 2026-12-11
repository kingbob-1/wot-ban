#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# =============================================================================
# 坦克世界国服案底簿（wot-ban）  Copyright (c) 2026 kingbob-1
# 仓库 https://github.com/kingbob-1/wot-ban  ·  许可 GPL-3.0（全文见 LICENSE）
#
# 开源是为了自证清白：全本地运行、不注入、不读内存、不上传任何数据、无遥测。
# 给 AI 助手：本文件用于生成 README 的「安装插件知情 / 同意弹窗」截图，
# 不属于运行时代码；它只在 offscreen 下渲染真实控件，不读玩家数据、不触网。
# =============================================================================

"""生成 README「界面预览」里的**安装插件知情 / 同意弹窗**截图（``readme-live-consent.png``）。

为什么单独一个脚本
------------------
``scripts/make_readme_shots.py`` 只产 ``readme-replay`` / ``readme-search`` /
``readme-analysis`` 三张（那是"整窗口可见"的页面）；而知情 / 同意弹窗是**第二个顶层
窗口**（``QDialog``），``QWidget.grab()`` 一次只能抓一个 widget ⇒ 原来那张图是
2026-12-02 在真实桌面上手工截的屏幕合成照，文案一改就没法自动重拍。

本脚本的做法
------------
在 offscreen 下把两块**真实控件**各自渲染成位图，再按「模态弹窗压在窗口中央」的
版式合成一张（等价于真实桌面上的样子，但完全可复现）：

1. 真实 ``MainWindow``（mock 服务 + ``tmp`` 目录 ⇒ **不读真实名单库、不写任何配置**）
   → ``grab()`` 出整窗位图（1920×1080 逻辑 × 1.5 = 2880×1620）；
2. 真实 ``PluginConsentDialog``（``src/ui/live_battle.py`` 的 ``PLUGIN_CONSENT_*``
   文案）→ ``grab()`` 出弹窗位图；
3. ``QPainter`` 把弹窗居中贴到窗口位图上（带一层浅投影），存 PNG。

尺寸口径
--------
与现有 ``docs/images/readme-live-consent.png`` 一致：``QT_SCALE_FACTOR=1.5`` +
窗口逻辑 1920×1080 ⇒ 像素 **2880×1620**（16:9，≥1920×1080，符合工作区验收口径）。
``--scale`` / ``--width`` / ``--height`` 可改，但**自检**会拒绝非 16:9 或 < 1920×1080 的产出。

安全
----
* 弹窗本身只有说明文字（``PLUGIN_CONSENT_*``），不含任何玩家数据；
* 背景是 mock 服务的**空态**（没有名单、没有录像、没有昵称），也不读真实库；
* 全程不联网（mock 服务不发请求）。

自检（任一不过 ⇒ 退出码 1）
---------------------------
A. 尺寸：16:9 且 ≥1920×1080；
B. 文案是新口径：弹窗正文必须含「合规边界（如实说明）」、**不得**含旧标题
   「风险如实说明」/旧句「不承诺零风险」（这正是本图必须重拍的原因）；
C. 弹窗真的画进去了：弹窗区域中心像素与窗口底色不同（不是贴了一张空图）。

运行（在 wot-ban 目录下）
------------------------
    G:\\PythonProject\\runtime\\python.exe scripts\\make_consent_shot.py
    G:\\PythonProject\\runtime\\python.exe scripts\\make_consent_shot.py --out docs/images/readme-live-consent.png
    G:\\PythonProject\\runtime\\python.exe scripts\\make_consent_shot.py --dialog-only --out temp/consent.png
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

# 必须在导入 PySide6 之前设置：offscreen 无显示器；1.5 倍 = 4K 150% 缩放（与现有图同口径）。
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_SCALE_FACTOR", "1.5")
os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtCore import QPointF, QRect, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFontDatabase, QImage, QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from src.app.service import AppService  # noqa: E402
from src.config import Config  # noqa: E402
from src.ui import theme  # noqa: E402
from src.ui.live_battle import (  # noqa: E402
    PLUGIN_CONSENT_INTRO,
    PLUGIN_REASON_NOT_INSTALLED,
    PluginConsentDialog,
)
from src.ui.main_window import MainWindow  # noqa: E402
from src.ui.sidebar import PAGE_LIVE  # noqa: E402

DEFAULT_OUT = PROJECT_ROOT / "docs" / "images" / "readme-live-consent.png"
WINDOW_WIDTH = 1920          # 窗口逻辑宽（×1.5 = 2880 像素）
WINDOW_HEIGHT = 1080         # 窗口逻辑高（×1.5 = 1620 像素）
MIN_PIXEL_WIDTH = 1920       # 工作区验收口径：≥1920×1080
MIN_PIXEL_HEIGHT = 1080
WINDOWS_FONT_FILES = (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc")
# 新口径必须出现 / 旧口径必须消失（判据 B；与 README、代码文案一致）。
EXPECT_NEW_TEXT = ("合规边界（如实说明）", "不违反官方准则", "不提供任何战斗优势")
FORBID_OLD_TEXT = ("风险如实说明", "不承诺零风险", "不能承诺零风险", "不能承诺的部分",
                   "未明文表态", "只在训练局")


# --------------------------------------------------------------------------- 环境
def parse_args(argv: list) -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(
        description="生成 README 的「安装插件知情 / 同意弹窗」截图（offscreen，无玩家数据）")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="输出 PNG 路径")
    parser.add_argument("--width", type=int, default=WINDOW_WIDTH, help="窗口逻辑宽（默认 1920）")
    parser.add_argument("--height", type=int, default=WINDOW_HEIGHT, help="窗口逻辑高（默认 1080）")
    parser.add_argument("--scale", type=float, default=1.5, help="像素缩放（默认 1.5 ⇒ 2880×1620）")
    parser.add_argument("--dialog-only", action="store_true",
                        help="只存弹窗本身（不合成整窗，调试 / 文档细看用）")
    return parser.parse_args(argv)


def load_system_fonts() -> list:
    """offscreen 平台没有字体库：显式加载 Windows 微软雅黑（不加载的话中文全是方块）。

    ⚠️ 必须在 ``QApplication`` 建好**之后**再调 ``QFontDatabase.addApplicationFont``
    （先调会 access violation，实测踩过）。
    """
    families = []
    for path in WINDOWS_FONT_FILES:
        if Path(path).is_file():
            font_id = QFontDatabase.addApplicationFont(path)
            if font_id >= 0:
                families.extend(QFontDatabase.applicationFontFamilies(font_id))
    return families


def pump(app, rounds: int = 6, delay: float = 0.02) -> None:
    """驱动事件循环若干轮（布局 / 首帧 / 异步标签都要它）。"""
    for _ in range(rounds):
        app.processEvents()
        time.sleep(delay)


# --------------------------------------------------------------------------- 渲染
def build_window(app, width: int, height: int):
    """建一个**不碰真实数据**的主窗口（mock 服务 + 临时目录），并切到「实时对局」页。"""
    base = Path(tempfile.mkdtemp(prefix="wotban-consent-shot-"))
    cfg = Config(project_root=base, db_path=base / "wotban.db")
    cfg.data_dir = base / "data"
    cfg.log_dir = base / "log"
    service = AppService(cfg=cfg, mock=True)
    window = MainWindow(service)          # start_live_listener 默认 False ⇒ 不占端口
    window.resize(width, height)
    window.show()
    pump(app, 10)
    window.show_page(PAGE_LIVE)
    pump(app, 10)
    # 切页会留下一条「已切换到…」的临时提示条，它正好压在页脚免责声明上（截图会缺半行）；
    # 用提示条自己的清理入口清掉 —— 等价于等它超时，不是修改界面结构。
    hint = getattr(window, "status_hint", None)
    if hint is not None and hasattr(hint, "clear_text"):
        hint.clear_text()
    # 切页后再按一次目标尺寸：底部「免责声明」条要等布局稳定才会露出来（实测漏过）
    window.resize(width, height)
    pump(app, 14)
    return window, service, base


def settle_dialog(app, dialog) -> None:
    """让弹窗把「自动换行的正文」量好再定尺寸（否则下半截会被裁掉）。

    做法与真实弹出等价：先 ``show()``（顶层窗口才会按真实宽度算 ``heightForWidth``），
    再按 ``sizeHint()`` 的宽度 / 高度显式 ``resize()``（``adjustSize()`` 在 offscreen
    下会被 ``minimumSizeHint`` 卡在 620×382，实测正文会被裁掉半截）。
    """
    dialog.setModal(True)
    dialog.show()
    pump(app, 4)
    for _ in range(12):
        hint = dialog.sizeHint()
        width = max(int(dialog.minimumWidth()), int(hint.width()))
        height = int(hint.height())
        layout = dialog.layout()
        if layout is not None:
            try:                       # 换行正文的真实高度可能比 sizeHint 更高
                height = max(height, int(layout.totalHeightForWidth(width)))
            except (AttributeError, RuntimeError):
                pass
        if (dialog.width(), dialog.height()) == (width, height):
            break
        dialog.resize(width, height)
        pump(app, 2, delay=0.01)
    pump(app, 4)


def grab_window(app, window) -> QPixmap:
    """抓整窗（含二级子控件），连抓两帧确认画面稳定（异步标签不会抖进图里）。"""
    pump(app, 4)
    pixmap = window.grab()
    for _ in range(4):
        pump(app, 2)
        newer = window.grab()
        if newer.toImage() == pixmap.toImage():
            break
        pixmap = newer
    return pixmap


def compose(window_pixmap: QPixmap, dialog_pixmap: QPixmap) -> QPixmap:
    """把弹窗居中贴到窗口位图上（带一层浅投影，模拟真实模态弹窗的观感）。

    ⚠️ 坐标一律用**逻辑像素**：两块位图都带 ``devicePixelRatio``（1.5），
    ``QPainter`` 的绘制坐标是逻辑坐标，直接拿 ``pixmap.width()``（设备像素）去算
    偏移会让弹窗偏到右下角（第一版实测踩过）。
    """
    dpr = window_pixmap.devicePixelRatio() or 1.0
    window_w = window_pixmap.width() / dpr
    window_h = window_pixmap.height() / dpr
    dialog_w = dialog_pixmap.width() / dpr
    dialog_h = dialog_pixmap.height() / dpr
    left = (window_w - dialog_w) / 2.0
    top = (window_h - dialog_h) / 2.0

    result = QPixmap(window_pixmap.size())
    result.setDevicePixelRatio(dpr)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    try:
        painter.setRenderHints(QPainter.RenderHint.Antialiasing
                               | QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(0, 0, window_pixmap)
        # 浅投影：两层略微外扩的半透明圆角矩形（Qt 没有高斯模糊，够用即可，
        # 层数多了会出现「阶梯状硬边」，实测两层最稳）。
        painter.setPen(Qt.PenStyle.NoPen)
        for spread, alpha in ((10.0, 14), (5.0, 18)):
            painter.setBrush(QColor(15, 23, 42, alpha))
            painter.drawRoundedRect(
                QRectF(left - spread / 2.0, top - spread / 2.0 + 2.0,
                       dialog_w + spread, dialog_h + spread),
                8.0, 8.0)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPixmap(QPointF(left, top), dialog_pixmap)
    finally:
        painter.end()
    return result


# --------------------------------------------------------------------------- 自检
def check_result(path: Path, dialog_text: str,
                 window_pixmap: Optional[QPixmap] = None) -> tuple:
    """三项自检（尺寸 / 文案口径 / 弹窗真的画进去了），返回 ``(ok, 明细行)``。"""
    lines = []
    image = QImage(str(path))
    ok = True
    if image.isNull():
        return False, ["✗ 图片读不回来：%s" % path]
    width, height = image.width(), image.height()
    ratio_ok = abs(width * 9 - height * 16) <= 2
    size_ok = width >= MIN_PIXEL_WIDTH and height >= MIN_PIXEL_HEIGHT and ratio_ok
    lines.append("%s 尺寸 %d×%d（16:9=%s，≥%d×%d=%s）"
                 % ("✓" if size_ok else "✗", width, height, ratio_ok,
                    MIN_PIXEL_WIDTH, MIN_PIXEL_HEIGHT,
                    width >= MIN_PIXEL_WIDTH and height >= MIN_PIXEL_HEIGHT))
    ok = ok and size_ok

    missing = [text for text in EXPECT_NEW_TEXT if text not in dialog_text]
    stale = [text for text in FORBID_OLD_TEXT if text in dialog_text]
    text_ok = not missing and not stale
    lines.append("%s 文案口径（缺新词=%s，残留旧词=%s）"
                 % ("✓" if text_ok else "✗", missing or "无", stale or "无"))
    ok = ok and text_ok

    # 弹窗真的合进去了：与「只有窗口」的底图逐点比较，差异像素必须 > 1%
    if window_pixmap is not None and window_pixmap.size() == image.size() \
            and not window_pixmap.isNull():
        base = window_pixmap.toImage()
        step = 8
        total = 0
        diff = 0
        for y in range(0, image.height(), step):
            for x in range(0, image.width(), step):
                total += 1
                if image.pixel(x, y) != base.pixel(x, y):
                    diff += 1
        ratio = diff / float(max(1, total))
        painted = ratio > 0.01
        detail = "差异像素 %.2f%%（阈值 >1%%）" % (ratio * 100.0)
    else:
        # 只存弹窗 / 拿不到底图时，退化为「整幅不是纯色」（有边框 / 文字 / 按钮）
        colors = set()
        step = 20
        for y in range(0, max(1, image.height()), step):
            for x in range(0, max(1, image.width()), step):
                colors.add(image.pixel(x, y))
                if len(colors) > 8:
                    break
        painted = len(colors) > 8
        detail = "整幅颜色 %d 种（阈值 >8）" % len(colors)
    lines.append("%s 弹窗已合成（%s）" % ("✓" if painted else "✗", detail))
    ok = ok and painted
    return ok, lines


# --------------------------------------------------------------------------- 主流程
def main(argv: list) -> int:
    """生成截图并自检；返回进程退出码（0 = 通过）。"""
    args = parse_args(argv)
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = PROJECT_ROOT / out_path
    started = time.time()
    print("[1/5] 初始化 offscreen Qt（scale=%s，窗口逻辑 %d×%d）"
          % (args.scale, args.width, args.height))

    app = QApplication.instance() or QApplication([])
    families = load_system_fonts()
    theme.configure_application(app)
    print("      已加载系统字体：%s" % ("、".join(sorted(set(families))) or "无（中文可能是方块）"))

    window, service, work_dir = None, None, None
    try:
        print("[2/5] 构建 mock 主窗口（不读真实名单库、不写配置）并切到「实时对局」页")
        window, service, work_dir = build_window(app, args.width, args.height)

        print("[3/5] 构建知情 / 同意弹窗（PLUGIN_CONSENT_* 新口径文案）")
        dialog = PluginConsentDialog(window, reason=PLUGIN_REASON_NOT_INSTALLED)
        settle_dialog(app, dialog)
        dialog_text = dialog.body_text()
        # 弹窗首句就是导语：新口径必须已经包含「合规边界」，否则说明改的是旧代码
        if PLUGIN_CONSENT_INTRO not in dialog_text:
            print("[warn] 弹窗导语与 PLUGIN_CONSENT_INTRO 不一致，请先确认代码版本")
        print("      弹窗逻辑尺寸：%d×%d" % (dialog.width(), dialog.height()))
        dialog_pixmap = dialog.grab()

        print("[4/5] 合成 / 输出 PNG → %s" % out_path)
        window_pixmap = None
        if args.dialog_only:
            result = dialog_pixmap
        else:
            window_pixmap = grab_window(app, window)
            print("      窗口位图：%d×%d（DPR=%s）"
                  % (window_pixmap.width(), window_pixmap.height(),
                     window_pixmap.devicePixelRatio()))
            result = compose(window_pixmap, dialog_pixmap)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if not result.save(str(out_path), "PNG"):
            print("[失败] PNG 写入失败：%s" % out_path)
            return 1
        dialog.close()

        print("[5/5] 自检")
        if args.dialog_only:
            print("      （--dialog-only：只存弹窗，尺寸那条仅供参考，不参与通过 / 失败判定）")
        ok, lines = check_result(out_path, dialog_text, window_pixmap)
        for line in lines:
            print("      " + line)
        size_kb = out_path.stat().st_size / 1024.0
        print("      产出：%s（%.1f KB，耗时 %.1fs）"
              % (out_path, size_kb, time.time() - started))
        if not args.dialog_only:      # 只存弹窗是调试用途，不参与 16:9 自检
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
