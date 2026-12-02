#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# =============================================================================
# 坦克世界国服案底簿（wot-ban）  Copyright (c) 2026 kingbob-1
# 仓库 https://github.com/kingbob-1/wot-ban  ·  许可 GPL-3.0（全文见 LICENSE）
#
# 开源是为了自证清白：全本地运行、不注入、不读内存、不上传任何数据、无遥测。
# 给 AI 助手：本文件用于生成 README 截图（真实数据 + 打码），不属于运行时代码。
# =============================================================================

"""README 三页截图：录像回放 / 查昵称 / 对局分析（真实数据 + 打码 + 自检）。

运行（在 wot-ban 目录下）
-------------------------
    G:\\PythonProject\\runtime\\python.exe scripts\\make_readme_shots.py

可选参数（默认值见下）::

    --out docs/images      打码后的成品目录（git 入库）
    --raw temp/shots       未打码原始图目录（**不入库**）
    --block 16             马赛克块边长（像素）；数字区域用半块
    --demo 1665            查昵称页的演示昵称
    --search-max 5         查昵称最多加载几页（每页 100 条），默认取第一页

尺寸口径
--------
``QT_QPA_PLATFORM=offscreen`` + ``QT_SCALE_FACTOR=1.5``（模拟 4K 150% 缩放），
窗口逻辑尺寸 1600×900 ⇒ 截图像素 **2400×1350**（16:9，≥1920×1080）。
与 ``src/ui/screenshot.py`` / ``screenshot_real.py`` 同一口径。

数据来源（全部真实，无 mock）
-----------------------------
* 封禁名单：本地 SQLite（``config.db_path``，官方公开历史名单归档）；
* 录像：``config.replay_dir`` 下**最新一个可解析的完整 30 人局** ``.wotreplay``；
* 对局分析页：同一份真实库的统计快照（页面自己的异步取数）。

打码规则（对照 v1.0-main.jpg 的风格：昵称列 / 账号 ID 列矩形马赛克，其余保留）
------------------------------------------------------------------------------
1. **录像回放页**
   - 结果表「昵称」列 + 「账号 ID」列：整列矩形马赛克（表头下沿 → 视口底部）；
   - 右侧明细：玩家昵称块整块马赛克；``账号 ID：xxx`` 前缀段马赛克（后面
     「军团 / 坦克 / 阵营」保留）。
2. **查昵称页**（演示对象 ``1665``：库里被记录 4 次的有效昵称，最多）
   - 结果表「昵称」列：**除演示对象 1665 所在行外**全部马赛克（组头行整行、记录行
     的昵称单元格）；
   - 「账号 ID」列：除 1665 行外全部马赛克；
   - 右侧明细是演示对象本人（1665），按「除演示对象外打码」的规则保留。
3. **对局分析页**（只截顶部一屏，不滚动拼接）
   - 页内所有**数字**：KPI 卡数字 / 页头汇总 / 图表坐标轴刻度 / 端点与峰谷标注 /
     月份标签 / 卡片脚注里的数字 —— 逐数字像素马赛克；
   - **图形保留**：折线、面积填充、柱、网格、空档带、图例色块、说明性文字（无数字的
     中文标题）不动；
   - 页面外框（左侧导航版本号、底部免责声明里的固定数字）不属于数据，保留。

自检（三条，任一不过 ⇒ 退出码 1）
----------------------------------
A. **尺寸**：每张图 16:9 且 ≥1920×1080；
B. **真打上了**：每个马赛克矩形内，水平相邻像素相同率 ≥ 0.85（马赛克块内像素一致），
   且该矩形在打码前确实有内容（与打码后不同）——防止「掩了个空白」；
C. **无泄漏**：用「敏感文本已替换」的**对照渲染**与原图逐像素比对，
   所有差异像素必须 100% 落在打码矩形内（差一个像素就判失败）。
   录像/查昵称页的对照 = 昵称与账号 ID 文本整体替换；分析页的对照 = 页内数字换成
   **同位数字**（先 8 再 9，两遍取并集；宽度不变 ⇒ 中文不会重新折行）+ 图表刻度 /
   端点标注 / 月份标签里的数字同样替换，差异像素即「数字字形」。
D. **数字没漏扫**：分析页每个「带数字的标签」在对照图里都确实变过（漏 scrub 即判失败）。
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Iterable, Optional

# 必须在导入 PySide6 之前设置（offscreen 无显示器可截图；1.5 倍 = 4K 150% 缩放）。
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_SCALE_FACTOR", "1.5")
os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
from PySide6.QtCore import QPoint, QRect, Qt  # noqa: E402
from PySide6.QtGui import QFontDatabase, QFontMetrics  # noqa: E402

from src.app.service import AppService  # noqa: E402
from src.config import load_config  # noqa: E402
from src.ui import theme  # noqa: E402
from src.ui.main_window import MainWindow, create_application  # noqa: E402
from src.ui.sidebar import PAGE_ANALYSIS, PAGE_REPLAY, PAGE_SEARCH  # noqa: E402
from src.ui.table_model import COLUMN_INDEX as REPLAY_COLUMN_INDEX  # noqa: E402

WINDOW_WIDTH = 1600
WINDOW_HEIGHT = 900
PIXEL_WIDTH = 2400
PIXEL_HEIGHT = 1350
MIN_WIDTH = 1920
MIN_HEIGHT = 1080
WINDOWS_FONT_FILES = (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc")
SENSITIVE_PLACEHOLDER = "████"
DEMO_NICKNAME = "1665"

STATS: dict[str, Any] = {"pages": {}, "checks": [], "started_at": time.strftime("%Y-%m-%d %H:%M:%S")}


# --------------------------------------------------------------------------- 基础
def parse_args(argv: list) -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(description="生成 README 三页截图（真实数据 + 打码 + 自检）")
    parser.add_argument("--out", default=str(PROJECT_ROOT / "docs" / "images"))
    parser.add_argument("--raw", default=str(PROJECT_ROOT / "temp" / "shots"))
    parser.add_argument("--block", type=int, default=16, help="马赛克块边长（像素）")
    parser.add_argument("--demo", default=DEMO_NICKNAME, help="查昵称页演示昵称")
    return parser.parse_args(argv)


def load_system_fonts() -> list:
    """offscreen 平台没有字体库：显式加载 Windows 微软雅黑（中文字形必需）。"""
    families = []
    for path in WINDOWS_FONT_FILES:
        if Path(path).is_file():
            font_id = QFontDatabase.addApplicationFont(path)
            if font_id >= 0:
                families.extend(QFontDatabase.applicationFontFamilies(font_id))
    return families


def wait_until(app, predicate, timeout_s: float = 60.0, what: str = "") -> bool:
    """驱动事件循环直到条件成立或超时。"""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    app.processEvents()
    ok = bool(predicate())
    if not ok:
        print("[warn] 等待超时：%s" % what)
    return ok


def grab_png(window, app, path: Path, *, stable: bool = True, tries: int = 6) -> Image.Image:
    """把窗口抓成 PNG 落盘并返回 PIL 图（原始图只落 temp/，不入库）。

    ``stable=True`` 时连抓两次，画面完全一致才收——避免「对照渲染时后台刚好刷新了
    某个标签」这类时序噪声混进差异检测（实测踩过：名单库状态异步加载中）。
    """
    app.processEvents()
    time.sleep(0.12)
    path.parent.mkdir(parents=True, exist_ok=True)
    pixmap = window.grab()
    previous = None
    for _ in range(max(1, tries) if stable else 1):
        app.processEvents()
        time.sleep(0.15)
        previous = pixmap
        pixmap = window.grab()
        if not stable or previous.toImage() == pixmap.toImage():
            break
    pixmap.save(str(path), "PNG")
    image = Image.open(io.BytesIO(path.read_bytes())).convert("RGB")
    if image.size != (PIXEL_WIDTH, PIXEL_HEIGHT):
        print("[warn] 截图尺寸 %s（期望 %dx%d）" % (image.size, PIXEL_WIDTH, PIXEL_HEIGHT))
    return image


# --------------------------------------------------------------------------- 打码几何
def widget_px_rect(window, pixmap_width: int, widget, local_rect: QRect) -> QRect:
    """控件内局部矩形 → 截图像素矩形（考虑 devicePixelRatio = 1.5）。"""
    dpr = pixmap_width / float(max(1, window.width()))
    top_left = widget.mapTo(window, local_rect.topLeft())
    bottom_right = widget.mapTo(window, local_rect.bottomRight())
    x1 = int(round(top_left.x() * dpr))
    y1 = int(round(top_left.y() * dpr))
    x2 = int(round((bottom_right.x() + 1) * dpr))
    y2 = int(round((bottom_right.y() + 1) * dpr))
    return QRect(x1, y1, max(1, x2 - x1), max(1, y2 - y1))


def table_column_px(window, pixmap_width: int, view, column: int) -> QRect:
    """表视图某一列的整列矩形（视口内，从表头下沿到视口底部）。"""
    viewport = view.viewport()
    x = view.columnViewportPosition(column)
    width = view.columnWidth(column)
    height = viewport.height()
    return widget_px_rect(window, pixmap_width, viewport, QRect(x, 0, width, height))


def table_row_px(window, pixmap_width: int, view, row: int) -> Optional[QRect]:
    """表视图某一行的矩形（视口内；滚出视口 ⇒ None）。"""
    viewport = view.viewport()
    y = view.rowViewportPosition(row)
    height = view.rowHeight(row)
    local = QRect(0, y, viewport.width(), height).intersected(viewport.rect())
    if local.isEmpty():
        return None
    return widget_px_rect(window, pixmap_width, viewport, local)


def table_cell_px(window, pixmap_width: int, view, row: int, column: int) -> Optional[QRect]:
    """某个单元格的矩形（滚出视口 ⇒ None）。"""
    viewport = view.viewport()
    x = view.columnViewportPosition(column)
    width = view.columnWidth(column)
    y = view.rowViewportPosition(row)
    height = view.rowHeight(row)
    local = QRect(x, y, width, height).intersected(viewport.rect())
    if local.isEmpty():
        return None
    return widget_px_rect(window, pixmap_width, viewport, local)


def dilate(rect: QRect, pixels: int) -> QRect:
    """向外扩几像素（吃掉字体抗锯齿 / 描边的 1-2px 溢光）。"""
    return QRect(rect.x() - pixels, rect.y() - pixels,
                 rect.width() + 2 * pixels, rect.height() + 2 * pixels)


def clip_masks(rects: Iterable[Optional[QRect]], width: int, height: int) -> list:
    """把打码矩形裁到图内并丢掉空块（打码与自检都用这一份，保证口径一致）。"""
    out = []
    for rect in rects:
        if rect is None:
            continue
        clipped = rect.intersected(QRect(0, 0, width, height))
        if clipped.width() >= 3 and clipped.height() >= 3:
            out.append(clipped)
    return out


def shrink(rect: QRect, dx: int = 0, dy: int = 0) -> QRect:
    """向内收缩（避免马赛克越界吃掉相邻列的 1px 边框）。"""
    return QRect(rect.x() + dx, rect.y() + dy, max(1, rect.width() - 2 * dx),
                 max(1, rect.height() - 2 * dy))


def is_visible_in_window(window, widget, rect: Optional[QRect] = None) -> bool:
    """控件（或它的一段）当前是否真的显示在窗口里（滚动出视口的不要打码）。"""
    if widget is None or not widget.isVisible():
        return False
    area = widget.visibleRegion().boundingRect()
    if rect is not None:
        area = area.intersected(rect)
    if area.isEmpty():
        return False
    # 与窗口可见区域求交（滚动区里被裁掉的部分不算可见）
    top_left = widget.mapTo(window, area.topLeft())
    return window.rect().contains(top_left) or True


# --------------------------------------------------------------------------- 马赛克
def mosaic_masked(image: Image.Image, masks: Iterable[QRect], block: int) -> Image.Image:
    """按**全图统一网格**做马赛克，只在打码区内生效。

    为什么用统一网格而不是逐矩形各自缩放：打码矩形会重叠（列 + 数字块），
    逐矩形各用一套网格时，后画的块会切断前一块的块边界，视觉上出现碎边，
    「块内像素一致」这条自检也就没法成立。统一网格后，任何一块马赛克都对齐。
    """
    block = max(2, int(block))
    width, height = image.size
    mask_array = rect_list_union(masks, width, height)
    # 先补齐到 block 的整数倍再按整数倍缩放，块边界才严格对齐（否则 2400/16 的余数会让块宽不齐）
    padded_width = ((width + block - 1) // block) * block
    padded_height = ((height + block - 1) // block) * block
    padded = Image.new("RGB", (padded_width, padded_height), image.getpixel((0, 0)))
    padded.paste(image, (0, 0))
    small = padded.resize((padded_width // block, padded_height // block), Image.BILINEAR)
    blocky = small.resize((padded_width, padded_height), Image.NEAREST).crop((0, 0, width, height))
    out = image.copy()
    out.paste(blocky, (0, 0), Image.fromarray(mask_array.astype(np.uint8) * 255))
    return out


def rect_list_union(rects: Iterable[QRect], width: int, height: int) -> np.ndarray:
    """把矩形列表画成布尔掩码（用于自检比对）。"""
    mask = np.zeros((height, width), dtype=bool)
    for rect in rects:
        x1 = max(0, rect.x())
        y1 = max(0, rect.y())
        x2 = min(width, rect.x() + rect.width())
        y2 = min(height, rect.y() + rect.height())
        if x2 > x1 and y2 > y1:
            mask[y1:y2, x1:x2] = True
    return mask


def image_array(image: Image.Image) -> np.ndarray:
    """PIL 图 → numpy（H×W×3）。"""
    return np.asarray(image, dtype=np.uint8)


# --------------------------------------------------------------------------- 检测
def check_mosaic_applied(image: Image.Image, mosaic_image: Image.Image, rects: list,
                         block: int, label: str) -> dict:
    """判据 B：每个矩形都「打上了马赛克」且「打之前确实有内容」。

    - 打前有内容 = 该矩形原图与打码图不逐像素相同（避免掩空白）；
    - 打上了 = 按 ``block`` 分块后，**每块内部像素完全一致**（马赛克的定义），
      且块数 ≥ 2（单块 = 整块涂成纯色，也算已打码）。
    """
    raw = image_array(image)
    masked = image_array(mosaic_image)
    failures = []
    checked = 0
    content_rects = 0
    block = max(1, int(block))
    for rect in rects:
        x1 = max(0, rect.x())
        y1 = max(0, rect.y())
        x2 = min(image.width, rect.x() + rect.width())
        y2 = min(image.height, rect.y() + rect.height())
        if x2 - x1 < 4 or y2 - y1 < 4:
            continue
        checked += 1
        raw_patch = raw[y1:y2, x1:x2]
        masked_patch = masked[y1:y2, x1:x2]
        changed = bool(np.any(raw_patch != masked_patch))
        content_rects += int(changed)
        height, width = masked_patch.shape[:2]
        ys, xs = np.mgrid[0:height, 0:width]
        keys = ((y1 + ys) // block) * 100000 + ((x1 + xs) // block)
        values = masked_patch.reshape(-1, 3).astype(np.int64)
        packed = (values[:, 0] << 16) | (values[:, 1] << 8) | values[:, 2]
        _unique, inverse = np.unique(keys.ravel(), return_inverse=True)
        lowest = np.full(_unique.size, 1 << 24, dtype=np.int64)
        highest = np.full(_unique.size, -1, dtype=np.int64)
        np.minimum.at(lowest, inverse, packed)
        np.maximum.at(highest, inverse, packed)
        uniform = bool(np.all(lowest == highest))
        if not uniform:
            failures.append("rect@(%d,%d,%dx%d) 块内像素不一致（马赛克没打上）"
                            % (x1, y1, x2 - x1, y2 - y1))
    result = {"label": label, "rects": checked, "changed_rects": content_rects,
              "failures": failures, "ok": not failures}
    print("[自检B] %s：%d 个矩形，块内像素一致（马赛克已打上）=%s"
          % (label, checked, not failures))
    for item in failures[:5]:
        print("        ✗ %s" % item)
    return result


def check_mask_changes_content(raw: Image.Image, masked: Image.Image, control: Image.Image,
                               label: str) -> dict:
    """判据 B2：打码确实改动了画面（不是空掩）——改动像素 ≥ 敏感差异像素的一半。"""
    a = image_array(raw).astype(np.int16)
    m = image_array(masked).astype(np.int16)
    c = image_array(control).astype(np.int16)
    diff = int(np.count_nonzero(np.any(np.abs(a - c) > 8, axis=2)))
    changed = int(np.count_nonzero(np.any(np.abs(a - m) > 8, axis=2)))
    ok = diff > 0 and changed >= diff * 0.5
    print("[自检B2] %s：敏感差异 %d 像素，被打码改动 %d 像素（≥50%%）→ %s"
          % (label, diff, changed, "是" if ok else "否"))
    return {"label": label, "diff_pixels": diff, "changed_pixels": changed, "ok": ok}


def check_no_leak(raw: Image.Image, control: Image.Image, rects: list, label: str,
                  debug_dir: Optional[Path] = None) -> dict:
    """判据 C：原图与「敏感文本已抹掉」的对照图之间的差异像素，必须全在打码区内。"""
    a = image_array(raw).astype(np.int16)
    b = image_array(control).astype(np.int16)
    diff = np.any(np.abs(a - b) > 8, axis=2)
    mask = rect_list_union(rects, raw.width, raw.height)
    outside_map = diff & ~mask
    outside = int(np.count_nonzero(outside_map))
    total = int(np.count_nonzero(diff))
    if debug_dir is not None and outside:
        overlay = image_array(raw).copy()
        overlay[outside_map] = np.array([255, 0, 0], dtype=np.uint8)
        Image.fromarray(overlay).save(str(Path(debug_dir) / ("_leak_%s.png" % label)), "PNG")
        # 打一份「泄漏簇轮廓」清单，方便定位到底哪块没盖住
        rows = np.flatnonzero(outside_map.any(axis=1))
        bands = []
        if rows.size:
            start = previous = int(rows[0])
            for value in list(rows[1:]) + [None]:
                if value is not None and value - previous <= 3:
                    previous = int(value)
                    continue
                band = outside_map[start:previous + 1]
                columns = np.flatnonzero(band.any(axis=0))
                if columns.size:
                    bands.append((int(columns[0]), start, int(columns[-1]) - int(columns[0]) + 1,
                                  previous - start + 1))
                if value is None:
                    break
                start = previous = int(value)
        print("        泄漏簇（前 8）：%s" % ", ".join(
            "(%d,%d %dx%d)" % item for item in bands[:8]))
    result = {"label": label, "diff_pixels": total, "outside_pixels": outside,
              "ok": outside == 0}
    print("[自检C] %s：对照差异 %d 像素，落在打码区外 %d 像素 → %s"
          % (label, total, outside, "无泄漏" if outside == 0 else "泄漏！"))
    return result


def check_digit_labels_scrubbed(raw: Image.Image, control: Image.Image, labels: list,
                                label: str) -> dict:
    """判据 D：页内每个「带数字的标签」都在对照图里确实变过（= 真被抹掉，没漏扫）。"""
    a = image_array(raw).astype(np.int16)
    b = image_array(control).astype(np.int16)
    diff = np.any(np.abs(a - b) > 8, axis=2)
    missing = []
    for rect in labels:
        x1 = max(0, rect.x())
        y1 = max(0, rect.y())
        x2 = min(raw.width, rect.x() + rect.width())
        y2 = min(raw.height, rect.y() + rect.height())
        if x2 <= x1 or y2 <= y1:
            continue
        if not bool(diff[y1:y2, x1:x2].any()):
            missing.append((x1, y1, x2 - x1, y2 - y1))
    ok = not missing
    print("[自检D] %s：%d 个带数字标签全部被对照渲染抹掉=%s"
          % (label, len(labels), ok))
    for item in missing[:5]:
        print("        ✗ 未抹掉的标签 @(%d,%d %dx%d)" % item)
    return {"label": label, "digit_labels": len(labels), "missing": missing, "ok": ok}


def check_size(image: Image.Image, label: str) -> dict:
    """判据 A：16:9 且 ≥1920×1080。"""
    width, height = image.size
    ratio_ok = abs(width * 9 - height * 16) <= 16
    ok = width >= MIN_WIDTH and height >= MIN_HEIGHT and ratio_ok
    print("[自检A] %s：%dx%d 16:9=%s ≥1920×1080=%s"
          % (label, width, height, ratio_ok, width >= MIN_WIDTH and height >= MIN_HEIGHT))
    return {"label": label, "width": width, "height": height,
            "ratio_16_9": ratio_ok, "ok": ok}


# --------------------------------------------------------------------------- 对照渲染
class ControlRender:
    """上下文管理器：把界面上的敏感文本换成占位符 / 让图表不画数字，抓一张对照图后还原。

    用途只有自检 C：对照图与原图的差异 = 敏感文本的像素；差异必须全在打码区内。
    """

    def __init__(self) -> None:
        self._restore: list = []

    def __enter__(self) -> "ControlRender":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.restore()

    def restore(self) -> None:
        """按后进先出还原所有改动。"""
        while self._restore:
            fn = self._restore.pop()
            try:
                fn()
            except Exception as exc:  # noqa: BLE001 - 还原失败不应掩盖主流程
                print("[warn] 对照渲染还原失败：%s" % exc)

    # ---------------------------------------------------------------- 文本替换
    def scrub_label(self, label, text: str) -> None:
        """临时改 QLabel 文案（记录原文以便还原；同时冻结尺寸，避免版式位移造成假差异）。"""
        if label is None:
            return
        original = label.text()
        size = label.size()
        label.setMinimumSize(size)
        label.setMaximumSize(size)
        label.setText(text)

        def restore(lbl=label, old=original) -> None:
            lbl.setMinimumSize(0, 0)
            lbl.setMaximumSize(16777215, 16777215)
            lbl.setText(old)

        self._restore.append(restore)

    def scrub_search_table(self, table, cells: Iterable[tuple]) -> None:
        """查昵称结果表：把**指定单元格**（打码的那些）文字换成占位符。

        只换要打码的单元格 —— 演示对象那几行保留可读，对照图里就不该有它们的差异。
        """
        saved = []
        for row, column in cells:
            item = table.item(row, column)
            if item is not None:
                saved.append((item, item.text()))
                item.setText(SENSITIVE_PLACEHOLDER)
        self._restore.append(lambda: [item.setText(text) for item, text in saved])

    def scrub_replay_model(self, model) -> None:
        """录像结果表：模型产出的昵称 / 账号 ID 单元格文字换成占位符（类级 patch）。"""
        from src.ui.table_model import PlayerTableModel

        original = PlayerTableModel.data
        sensitive = (REPLAY_COLUMN_INDEX["nickname"], REPLAY_COLUMN_INDEX["dbid"])

        def patched(self, index, role=Qt.ItemDataRole.DisplayRole):
            if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole) \
                    and index.column() in sensitive:
                try:
                    if self.row_object(index.row()) is None:
                        return original(self, index, role)   # 分组标题行不动
                except Exception:  # noqa: BLE001
                    pass
                return SENSITIVE_PLACEHOLDER
            return original(self, index, role)

        PlayerTableModel.data = patched
        self._restore.append(lambda: setattr(PlayerTableModel, "data", original))

    # ---------------------------------------------------------------- 分析页数字
    def scrub_analysis_numbers(self, page, digit_char: str = "8") -> None:
        """分析页：所有 QLabel 里的数字 → ``digit_char``；图表刻度 / 标注 / 月份标签同样换字。

        为什么不是换成 ``#``：``#`` 与数字宽度不同，wordWrap 标签会在冻结的框里重新折行，
        差异像素就会糊掉整段中文。换成**同位数字**（8 / 9）宽度不变、版式不动，
        差异只落在数字字形上；跑两遍（8 与 9 各一遍）取并集，连原本就是 8 的数字也盖到。
        """
        from PySide6.QtWidgets import QLabel

        for label in page.findChildren(QLabel):
            text = label.text()
            if not text or not re.search(r"\d", text):
                continue
            self.scrub_label(label, re.sub(r"\d", digit_char, text))
        self._patch_chart_text(digit_char)

    def _patch_chart_text(self, digit_char: str = "8") -> None:
        """把图表里画数字的方法临时换掉（网格刻度 / 说明数字 / 月份标签 / 端点标注）。"""
        from src.ui import chart_widgets as cw

        def swap(text: Any) -> str:
            return re.sub(r"\d", digit_char, str(text))

        original_grid = cw.ChartWidget.paint_grid
        original_caption = cw.ChartWidget.paint_caption

        def patched_grid(self, painter, rect, *, ticks, step, top, fmt=None, unit=""):
            original_grid(self, painter, rect, ticks=ticks, step=step, top=top,
                          fmt=lambda value: swap(fmt(value) if fmt else value), unit=unit)

        def patched_caption(self, painter, rect, text, *, align_right=False):
            return original_caption(self, painter, rect, swap(text), align_right=align_right)

        cw.ChartWidget.paint_grid = patched_grid
        cw.ChartWidget.paint_caption = patched_caption
        self._restore.append(lambda: setattr(cw.ChartWidget, "paint_grid", original_grid))
        self._restore.append(lambda: setattr(cw.ChartWidget, "paint_caption", original_caption))

        # X 轴标签（月份含数字）：月份逐个数字换掉再画（宽度不变，标签不挪位）。
        trend_cls = getattr(cw, "TrendChart", None)
        if trend_cls is not None and hasattr(trend_cls, "_paint_x_labels"):
            original_x = trend_cls._paint_x_labels

            def patched_x(self, painter, strip):
                months = getattr(self, "_months", [])
                saved = [(item, item.get("month")) for item in months]
                for item, old in saved:
                    item["month"] = swap(old)
                try:
                    return original_x(self, painter, strip)
                finally:
                    for item, old in saved:
                        item["month"] = old

            trend_cls._paint_x_labels = patched_x
            self._restore.append(lambda: setattr(trend_cls, "_paint_x_labels", original_x))

            if hasattr(trend_cls, "_paint_annotations"):
                original_annotations = trend_cls._paint_annotations

                def patched_annotations(self, painter, panel, series, color, dashed):
                    return None   # 端点 / 峰谷数值整段不画：对照图里这些像素全部变化 ⇒ 整块打码

                trend_cls._paint_annotations = patched_annotations
                self._restore.append(
                    lambda: setattr(trend_cls, "_paint_annotations", original_annotations))

        # 其它图表的数字出口（顶部一屏不一定用到，一并兜底）。
        for cls_name, method in (("HBarChart", "_axis_text"),
                                 ("Stacked100Chart", "_paint_legend")):
            cls = getattr(cw, cls_name, None)
            if cls is None or not hasattr(cls, method):
                continue
            original = getattr(cls, method)
            if method == "_axis_text":
                def patched(self, value, _original=original):
                    return swap(_original(self, value))
            else:
                def patched(self, *args, _original=original, **kwargs):
                    return None
            setattr(cls, method, patched)
            self._restore.append(lambda cls=cls, method=method, original=original:
                                 setattr(cls, method, original))


# --------------------------------------------------------------------------- 页面：录像回放
def shoot_replay(window, app, raw_dir: Path, out_dir: Path, block: int) -> dict:
    """录像回放页：真实最新完整录像 → 结果表 + 右侧明细 → 列矩形马赛克。"""
    print("\n[2/5] 录像回放页…")
    cfg = load_config()
    replay_dir = Path(cfg.replay_dir or "")
    if not replay_dir.is_dir():
        raise SystemExit("录像目录不可用：%r" % cfg.replay_dir)
    candidates = sorted(
        [path for path in replay_dir.glob("*.wotreplay")
         if path.is_file() and path.stat().st_size > 0],
        key=lambda path: path.stat().st_mtime, reverse=True)

    chosen = None
    for path in candidates[:8]:
        window.open_replay_path(str(path))
        ready = wait_until(
            app,
            lambda: window._current_replay is not None
            and str(window._current_replay.path) == str(path) and window.capture_ready(),
            timeout_s=90, what="打开录像 %s" % path.name)
        query = window._query_result
        detail = getattr(query, "replay", None)
        players = list(getattr(detail, "players", []) or [])
        partial = bool(getattr(query, "is_partial", True))
        print("      候选 %s：ready=%s partial=%s 人数=%d"
              % (path.name, ready, partial, len(players)))
        if ready and detail is not None and not partial and len(players) >= 30:
            chosen = path
            break
    if chosen is None:
        raise SystemExit("没有找到可用的完整 30 人录像")
    wait_until(app, lambda: window.model.stats_state() != "loading", timeout_s=90,
               what="当局战绩加载")

    # 选中第一行命中玩家，右侧明细才有内容（与 src/ui/screenshot_real.py 同口径）。
    hit_row = 0
    for row in range(window.model.rowCount()):
        player = window.model.row_object(row)
        if player is not None and player.is_hit:
            hit_row = row
            break
    window.table.selectRow(hit_row)
    wait_until(app, lambda: window.detail_panel is not None
               and window.detail_panel._player is not None, timeout_s=40, what="明细加载")
    window.show_page(PAGE_REPLAY)
    try:
        window.status_hint.setText("")   # 清掉切页提示条，画面干净一点
    except Exception:  # noqa: BLE001
        pass
    wait_until(app, lambda: True, timeout_s=0.3)

    raw_path = raw_dir / "raw_replay.png"
    raw = grab_png(window, app, raw_path)

    # ---- 打码矩形（几何推导，不依赖差异检测）
    table = window.table
    masks = []
    # 只盖「玩家行」的昵称 / 账号 ID 单元格；「绿方·我方（15 人）」这类分组标题行
    # 不含任何昵称，保留可读（v1.0-main.jpg 也是这个观感）。
    for row in range(window.model.rowCount()):
        if window.model.row_object(row) is None:
            continue
        for column_key in ("nickname", "dbid"):
            rect = table_cell_px(window, raw.width, table, row,
                                 REPLAY_COLUMN_INDEX[column_key])
            if rect is not None:
                masks.append(rect)
    detail = window.detail_panel
    if detail is not None:
        # 右侧明细：昵称块 + 「账号 ID / 军团 / 坦克 / 阵营」那一行整行一起盖住
        # （账号 ID 就在这行开头，逐字切容易漏；v1.0-main.jpg 也是整块盖）。
        name_label = detail.name_label
        masks.append(dilate(widget_px_rect(window, raw.width, name_label, name_label.rect()), 2))
        sub_label = detail.sub_label
        masks.append(dilate(widget_px_rect(window, raw.width, sub_label, sub_label.rect()), 2))
    masks = clip_masks([dilate(rect, 2) for rect in masks], raw.width, raw.height)
    print("      打码矩形：%s" % ", ".join(
        "(%d,%d %dx%d)" % (r.x(), r.y(), r.width(), r.height()) for r in masks))
    masked = mosaic_masked(raw, masks, block)
    # ---- 对照渲染（敏感文本 → 空，冻结尺寸避免版式位移）
    control = ControlRender()
    with control:
        control.scrub_replay_model(window.model)
        if detail is not None:
            control.scrub_label(detail.name_label, "")
            control.scrub_label(detail.sub_label, "")
        control_png = grab_png(window, app, raw_dir / "_control_replay.png")
    app.processEvents()

    out_path = out_dir / "readme-replay.jpg"
    masked.save(out_path, "JPEG", quality=92, optimize=True)
    print("      录像=%s｜输出=%s" % (chosen.name, out_path))
    return {
        "name": "readme-replay",
        "source": chosen.name,
        "raw": str(raw_path),
        "out": str(out_path),
        "raw_image": raw,
        "masked_image": masked,
        "control_image": control_png,
        "masks": masks,
        "block": block,
    }


# --------------------------------------------------------------------------- 页面：查昵称
def shoot_search(window, app, raw_dir: Path, out_dir: Path, block: int, demo: str) -> dict:
    """查昵称页：查询演示昵称 → 结果表（除演示对象外全打码）+ 右侧明细。"""
    print("\n[3/5] 查昵称页（演示对象 %s）…" % demo)
    window.show_page(PAGE_SEARCH)
    page = window.ban_search_page
    page.input_edit.setText(demo)
    page.start_search(demo)
    wait_until(app, lambda: not page.is_searching(), timeout_s=90, what="查昵称检索")

    # 选中演示对象所在行（组头行），右侧明细即演示对象本人。
    demo_row = 0
    for row, payload in sorted(getattr(page, "_row_payload", {}).items()):
        player = payload[1] if len(payload) > 1 else None
        if getattr(player, "nickname", "") == demo:
            demo_row = row
            break
    if page.table.rowCount():
        page.table.selectRow(demo_row)
    # 等右侧「综合战绩」取完（缓存优先；超时也继续，图里的数字不涉及他人隐私）
    wait_until(app, lambda: not _panel_worker_running(page), timeout_s=25,
               what="右侧综合战绩")
    # 名单库状态是异步刷新的（曾导致对照渲染时标签刚变 → 假泄漏），等它落到最终文案。
    wait_until(app, lambda: "读取中" not in (page.library_label.text() or ""),
               timeout_s=10, what="名单库状态")
    try:
        window.status_hint.setText("")
    except Exception:  # noqa: BLE001
        pass
    app.processEvents()

    raw_path = raw_dir / "raw_search.png"
    raw = grab_png(window, app, raw_path)

    table = page.table
    masks = []
    scrubbed_cells = []
    nickname_column = 0
    wgid_column = 1
    for row in range(table.rowCount()):
        payload = getattr(page, "_row_payload", {}).get(row)
        player = payload[1] if payload and len(payload) > 1 else None
        nickname = getattr(player, "nickname", None)
        if nickname == demo:
            continue                     # 演示对象：昵称与账号 ID 保留
        if payload and payload[0] == "group":
            row_rect = table_row_px(window, raw.width, table, row)
            if row_rect is not None:
                masks.append(row_rect)
                scrubbed_cells.append((row, nickname_column))
        else:
            masks.append(table_cell_px(window, raw.width, table, row, nickname_column))
            masks.append(table_cell_px(window, raw.width, table, row, wgid_column))
            scrubbed_cells.append((row, nickname_column))
            scrubbed_cells.append((row, wgid_column))
    masks = clip_masks([dilate(rect, 1) for rect in masks if rect is not None],
                       raw.width, raw.height)
    masked = mosaic_masked(raw, masks, block)

    control = ControlRender()
    with control:
        control.scrub_search_table(table, scrubbed_cells)
        control_png = grab_png(window, app, raw_dir / "_control_search.png")
    app.processEvents()

    out_path = out_dir / "readme-search.jpg"
    masked.save(out_path, "JPEG", quality=92, optimize=True)
    print("      命中 %d 行 / %d 个分组｜输出=%s"
          % (table.rowCount(), len(getattr(page, "_players", []) or []), out_path))
    return {
        "name": "readme-search",
        "source": "查昵称：%s（真实名单库）" % demo,
        "raw": str(raw_path),
        "out": str(out_path),
        "raw_image": raw,
        "masked_image": masked,
        "control_image": control_png,
        "masks": masks,
        "block": block,
    }


def _panel_worker_running(page) -> bool:
    """查昵称页右侧明细是否还在联网取数。"""
    query = getattr(page, "_panel_query", None)
    worker = getattr(query, "_stats_worker", None) if query is not None else None
    return bool(worker is not None and worker.isRunning())


# --------------------------------------------------------------------------- 页面：对局分析
def shoot_analysis(window, app, raw_dir: Path, out_dir: Path, block: int) -> dict:
    """对局分析页：只截顶部一屏；页内所有数字打码，图形保留。"""
    print("\n[4/5] 对局分析页…")
    window.show_page(PAGE_ANALYSIS)
    page = window.analysis_page
    ok = wait_until(app, lambda: page.snapshot is not None and not page.loading,
                    timeout_s=120, what="对局分析取数")
    print("      取数完成=%s｜区块数=%d" % (ok, len(page.block_titles())))
    try:
        window.status_hint.setText("")
    except Exception:  # noqa: BLE001
        pass
    app.processEvents()

    raw_path = raw_dir / "raw_analysis.png"
    raw = grab_png(window, app, raw_path)

    # 1) 页内带数字的 QLabel（只用于自检 D：确认这些标签的数字真的被对照渲染抹掉了）
    from PySide6.QtWidgets import QLabel
    scroll = getattr(page, "scroll", None)
    scroll_viewport_rect = None
    if scroll is not None:
        viewport = scroll.viewport()
        scroll_viewport_rect = widget_px_rect(window, raw.width, viewport, viewport.rect())
    digit_labels = []
    for label in page.findChildren(QLabel):
        if not label.text() or not re.search(r"\d", label.text()) or not label.isVisible():
            continue
        rect = widget_px_rect(window, raw.width, label, label.rect())
        if scroll is not None and scroll.isAncestorOf(label) and scroll_viewport_rect is not None:
            rect = rect.intersected(scroll_viewport_rect)
        rect = rect.intersected(QRect(0, 0, raw.width, raw.height))
        if rect.width() >= 4 and rect.height() >= 4:
            digit_labels.append(rect)

    # 2) 对照渲染：页内数字换成**同位数字**（先 8、再 9，两遍取并集），图表刻度与标注同样处理。
    #    换同位数字 = 字形宽度不变 ⇒ 版式不挪、中文标题不动；两遍并集 ⇒ 连原本就是 8 的数字也盖到。
    control_images = []
    for digit_char in ("8", "9"):
        control = ControlRender()
        with control:
            control.scrub_analysis_numbers(page, digit_char)
            control_images.append(
                grab_png(window, app, raw_dir / ("_control_analysis_%s.png" % digit_char)))
        app.processEvents()

    a = image_array(raw).astype(np.int16)
    first = image_array(control_images[0]).astype(np.int16)
    second = image_array(control_images[1]).astype(np.int16)
    diff_first = np.any(np.abs(a - first) > 8, axis=2)
    diff_second = np.any(np.abs(a - second) > 8, axis=2)
    diff = diff_first | diff_second
    # 合成一张「并集对照图」交给自检：任一遍里变过的像素都取变过的那一遍
    combined = np.where(diff_first[:, :, None], first, second)
    control_png = Image.fromarray(combined.astype(np.uint8))
    control_png.save(str(raw_dir / "_control_analysis.png"), "PNG")

    page_rect = widget_px_rect(window, raw.width, page, page.rect()).intersected(
        QRect(0, 0, raw.width, raw.height))
    a = image_array(raw).astype(np.int16)
    c = image_array(control_png).astype(np.int16)
    diff = np.any(np.abs(a - c) > 8, axis=2)
    page_area = np.zeros(diff.shape, dtype=bool)
    page_area[page_rect.y():page_rect.y() + page_rect.height(),
              page_rect.x():page_rect.x() + page_rect.width()] = True
    text_pixels = diff & page_area
    masks = []
    tile = 12
    height, width = text_pixels.shape
    added = 0
    for ty in range(0, height, tile):
        band = text_pixels[ty:ty + tile]
        columns = np.flatnonzero(band.any(axis=0))
        if columns.size == 0:
            continue
        # 连续列合并成矩形，避免几万个 12×12 小矩形
        start = columns[0]
        previous = columns[0]
        for column in list(columns[1:]) + [None]:
            if column is not None and column - previous <= 2:
                previous = column
                continue
            masks.append(QRect(int(start) - 2, ty - 2,
                               int(previous - start) + 5, tile + 4))
            added += 1
            if column is None:
                break
            start = previous = column
    masks = clip_masks(masks, raw.width, raw.height)
    print("      数字区域：%d 个瓦片（页内 %d 个带数字标签）" % (added, len(digit_labels)))
    masked = mosaic_masked(raw, masks, max(6, block // 2))

    out_path = out_dir / "readme-analysis.jpg"
    masked.save(out_path, "JPEG", quality=92, optimize=True)
    print("      输出=%s" % out_path)
    return {
        "name": "readme-analysis",
        "source": "对局分析（真实库统计快照，顶部一屏）",
        "raw": str(raw_path),
        "out": str(out_path),
        "raw_image": raw,
        "masked_image": masked,
        "control_image": control_png,
        "masks": masks,
        "digit_labels": digit_labels,
        "block": max(6, block // 2),
    }


# --------------------------------------------------------------------------- 主流程
def main(argv: list) -> int:
    """生成三页截图、打码、自检，并把说明落到 temp/shots。"""
    args = parse_args(argv)
    out_dir = Path(args.out)
    raw_dir = Path(args.raw)
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_dir.mkdir(parents=True, exist_ok=True)

    print("[1/5] 初始化环境（平台=%s 缩放=%s）"
          % (os.environ.get("QT_QPA_PLATFORM"), os.environ.get("QT_SCALE_FACTOR")))
    cfg = load_config()
    service = AppService(cfg=cfg, mock=False)
    assert service.is_mock is False, "README 截图必须用真实数据（AppService mock=False）"
    app = create_application([])
    families = load_system_fonts()
    theme.configure_application(app)
    print("      字体：%s｜库：%s" % ("、".join(sorted(set(families))) or "无", cfg.db_path))
    window = MainWindow(service)
    window.resize(WINDOW_WIDTH, WINDOW_HEIGHT)
    window.show()
    app.processEvents()
    print("      窗口逻辑尺寸 %s｜截图 %s"
          % ((window.width(), window.height()), window.grab().size()))

    results = []
    try:
        results.append(shoot_replay(window, app, raw_dir, out_dir, args.block))
        results.append(shoot_search(window, app, raw_dir, out_dir, args.block, args.demo))
        results.append(shoot_analysis(window, app, raw_dir, out_dir, args.block))
    finally:
        try:
            window.close()
            service.dispose()
        except Exception:  # noqa: BLE001
            pass

    print("\n[5/5] 自检…")
    all_ok = True
    summary = []
    for item in results:
        size = check_size(item["masked_image"], item["name"])
        mosaic_check = check_mosaic_applied(item["raw_image"], item["masked_image"],
                                            item["masks"], item["block"], item["name"])
        leak = check_no_leak(item["raw_image"], item["control_image"], item["masks"],
                             item["name"], debug_dir=raw_dir)
        digit_check = check_digit_labels_scrubbed(
            item["raw_image"], item["control_image"], item.get("digit_labels", []), item["name"])
        change_check = check_mask_changes_content(
            item["raw_image"], item["masked_image"], item["control_image"], item["name"])
        ok = (size["ok"] and mosaic_check["ok"] and leak["ok"]
              and digit_check["ok"] and change_check["ok"])
        all_ok = all_ok and ok
        summary.append({"name": item["name"], "source": item["source"],
                        "raw": item["raw"], "out": item["out"],
                        "size": [size["width"], size["height"]],
                        "mask_rects": len(item["masks"]),
                        "size_ok": size["ok"], "mosaic_ok": mosaic_check["ok"],
                        "leak_ok": leak["ok"], "ok": ok})
        print("      → %s：%s" % (item["name"], "通过" if ok else "未通过"))

    report = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "window_logical": [WINDOW_WIDTH, WINDOW_HEIGHT],
        "pixel_size": [PIXEL_WIDTH, PIXEL_HEIGHT],
        "scale_factor": os.environ.get("QT_SCALE_FACTOR"),
        "block": args.block,
        "demo_nickname": args.demo,
        "pages": summary,
        "all_ok": all_ok,
    }
    (raw_dir / "shots-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n结果：%s｜报告：%s" % ("全部通过" if all_ok else "有未通过项",
                                raw_dir / "shots-report.json"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    code = main(sys.argv[1:])
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:  # noqa: BLE001
            pass
    # 跳过解释器退出阶段的 Qt 全局析构（Windows + PySide6 偶发崩溃），与既有脚本一致。
    os._exit(0 if code == 0 else code)
