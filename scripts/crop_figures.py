#!/usr/bin/env python3
"""步骤 3：配置驱动的图例裁剪（auto / bbox / masks / embedded / grid + 背景感知裁边）。

用法:
    python scripts/crop_figures.py 课件.pdf figures.json -o figures --scale 3
    python scripts/crop_figures.py 课件.pdf figures.json -o figures --scale 3 --trim --pad 12

figures.json 为数组，每项支持以下配置：

    [
      {"page": 19, "name": "fig_b", "mode": "auto", "margin": 40},
      {"page": 3,  "name": "fig_a", "mode": "bbox", "box": [173, 68, 524, 221]},
      {"page": 29, "name": "fig_c", "mode": "bbox", "box": [58, 206, 650, 386],
       "masks": [
         {"box": [608.5, 366, 650, 386],   "fill": "bg"},
         {"box": [601, 382, 608.5, 386],   "fill": [0, 112, 192]}
       ]},
      {"page": 15, "name": "fig_alg_1", "mode": "bbox", "box": [48, 72, 672, 368],
       "trim": true, "pad": 12},
      {"page": 37, "name": "fig_alg_raw", "mode": "embedded", "trim": true, "pad": 16},
      {"page": 44, "name": "fig_iter", "mode": "grid", "cols": 2,
       "order": [1, 2, 0, 3], "min_size": [300, 250], "pad": 24}
    ]

字段说明:
    page        1 起的页码
    name        输出文件名（不含扩展名），建议 fig_<语义名> 或 fig_alg_<语义名>
    mode        "auto"     = 矢量/图文联合 bbox + 文字吸收到不动点（零截断）
                "bbox"     = 直接给定精确框（整块嵌入位图/算法框用这个）
                "embedded" = 直接提取 PDF 底层原生高清位图（绕开上层批注框/水印遮挡）
                "grid"     = 提取同页多张原生子图并按指定顺序拼成 N 列网格
    box         mode=bbox 时的裁剪框 [x0, y0, x1, y1]，单位 pt
    margin      mode=auto 时的外扩缓冲（默认 40pt）
    deco        mode=auto 时排除的固定角标 bbox 列表，如 [[826.8, 9.8, 956.3, 63.2]]
    masks       可选（auto/bbox）。裁剪后局部遮盖：fill 为 "bg"（采样背景色）或 [r, g, b]
    trim        可选（auto/bbox 默认 false；embedded/grid 默认 true）。
                自动检测局部背景色（兼容非纯白底如 #F5F5F5/#F2F2F2），裁去多余边距并补齐留白
    pad         可选（auto/bbox 默认 12，embedded 默认 16，grid 默认 24）。外留白/子图间距（px）
    trim_tol    可选（默认 16）。trim=true 时判定背景色的 RGB 容差
    image_index 可选（embedded）。0 起索引指定原生位图；不填则自动选面积最大者
    cols        可选（grid，默认 2）。网格列数
    order       可选（grid）。筛选后子图的排列顺序（0 起索引列表）
    min_size    可选（embedded/grid）。过滤小图标的最小宽高 [w, h]（px）
"""
from __future__ import annotations

import argparse
from collections import Counter
import io
import json
import math
import os

import pdfplumber
import pypdfium2 as pdfium
from PIL import Image, ImageChops, ImageDraw, ImageOps, PngImagePlugin

BG_META_KEY = "pdf_lecture_notes_bg"


class NoFigureObjects(Exception):
    """某页未找到可用图例对象（跳过该项而非中断整批）。"""


# ---------- 几何与色彩工具 ----------
def union(a, b):
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def inflate(b, m):
    return (b[0] - m, b[1] - m, b[2] + m, b[3] + m)


def intersects(a, b):
    return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])


def contains(outer, inner):
    return (outer[0] <= inner[0] and outer[1] <= inner[1]
            and outer[2] >= inner[2] and outer[3] >= inner[3])


def to_rgb(im: Image.Image, bg: tuple[int, int, int] = (255, 255, 255)) -> Image.Image:
    """将任意模式图像安全转为 RGB，避免透明通道转 RGB 变黑底。"""
    if im.mode == "RGB":
        return im
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        canvas = Image.new("RGB", rgba.size, bg)
        canvas.paste(rgba, mask=rgba.split()[3])
        return canvas
    return im.convert("RGB")


def _ring_counter(px, w: int, h: int, inset: int) -> Counter:
    """统计距外边界 inset 像素的矩形环像素颜色分布。"""
    c: Counter = Counter()
    if w <= 2 * inset or h <= 2 * inset:
        return c
    x0, x1 = inset, w - 1 - inset
    y0, y1 = inset, h - 1 - inset
    for x in range(x0, x1 + 1):
        c[px[x, y0]] += 1
        if y1 != y0:
            c[px[x, y1]] += 1
    for y in range(y0 + 1, y1):
        c[px[x0, y]] += 1
        if x1 != x0:
            c[px[x1, y]] += 1
    return c


def _color_dist(a: tuple[int, int, int], b: tuple[int, int, int]) -> int:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2]))


def _is_enclosing_frame(rgb: Image.Image, tol: int = 16) -> tuple[bool, tuple[int, int, int] | None]:
    """检测图像最外 1~2px 是否为闭合细边框（例如紧贴算法框外沿裁剪的 1px 黑框）。

    若外圈像素高度一致且与紧邻内圈颜色明显不同，说明外圈是图例边框而非页面背景，
    返回 (True, 内圈背景色) 以便保留边框并用内圈背景色补白。
    """
    w, h = rgb.size
    if w < 6 or h < 6:
        return False, None
    px = rgb.load()
    outer = _ring_counter(px, w, h, 0)
    if not outer:
        return False, None
    outer_color, outer_cnt = outer.most_common(1)[0]
    outer_total = sum(outer.values())
    if outer_cnt / outer_total < 0.90:
        return False, None

    # 向内探测 1~2px，看是否存在与外圈颜色明显不同的背景环
    for inset in (1, 2):
        inner = _ring_counter(px, w, h, inset)
        if not inner:
            continue
        inner_color, inner_cnt = inner.most_common(1)[0]
        inner_total = sum(inner.values())
        if _color_dist(outer_color, inner_color) > tol and inner_cnt / inner_total >= 0.70:
            return True, inner_color
    return False, None


def detect_bg_color(img: Image.Image, tol: int = 16) -> tuple[int, int, int]:
    """检测图像局部背景色，兼容非纯白课件底色（如 #F5F5F5 / #F2F2F2）。

    要点：
      * 先检测最外圈是否为闭合细边框（防止紧贴 1px 黑框裁剪时把黑框误判为背景色）；
      * 否则优先取外圈像素众数（避开图内大面积深色色块）；
      * 若外圈像素高度杂乱（众数占比 <50%），退化为整图众数。
    """
    rgb = to_rgb(img)
    is_frame, inner_bg = _is_enclosing_frame(rgb, tol=tol)
    if is_frame and inner_bg is not None:
        return inner_bg

    w, h = rgb.size
    px = rgb.load()
    border = _ring_counter(px, w, h, 0)
    if border:
        top_color, top_cnt = border.most_common(1)[0]
        if top_cnt / sum(border.values()) >= 0.50:
            return top_color

    colors = rgb.getcolors(maxcolors=1 << 24)
    if colors:
        return max(colors, key=lambda t: t[0])[1]
    return px[min(2, w - 1), min(2, h - 1)]


def _check_boundary_ink(rgb: Image.Image, bg: tuple[int, int, int], tol: int = 16) -> dict[str, int]:
    """检查图像四条最外边界（1px）上有多少前景像素触边。"""
    w, h = rgb.size
    px = rgb.load()

    def is_ink(x: int, y: int) -> bool:
        c = px[x, y]
        return _color_dist(c, bg) > tol

    return {
        "上": sum(1 for x in range(w) if is_ink(x, 0)),
        "下": sum(1 for x in range(w) if is_ink(x, h - 1)),
        "左": sum(1 for y in range(h) if is_ink(0, y)),
        "右": sum(1 for y in range(h) if is_ink(w - 1, y)),
    }


def auto_trim_with_meta(
    img: Image.Image,
    pad: int = 12,
    tol: int = 16,
    preserve_clip_evidence: bool = True,
) -> tuple[Image.Image, tuple[int, int], list[str], tuple[int, int, int]]:
    """背景感知自动裁边并补齐统一留白，同时返回坐标偏移、触边告警与背景色。

    返回:
        (output_img, (dx_px, dy_px), clipped_sides, bg_color)
        其中 (dx_px, dy_px) 为新图左上角相对原图左上角的像素偏移：
        new_x0_pt = orig_x0_pt + dx_px / scale
        new_y0_pt = orig_y0_pt + dy_px / scale

    安全机制：
        当 preserve_clip_evidence=True 且原图并非完整闭合边框、却有前景像素触及
        裁剪边界时，对触边方向**不补白**，避免补白把被裁切的内容掩盖成 --edges
        通过的假象。
    """
    rgb = to_rgb(img)
    is_frame, inner_bg = _is_enclosing_frame(rgb, tol=tol)
    bg = inner_bg if (is_frame and inner_bg is not None) else detect_bg_color(rgb, tol=tol)

    clipped_sides: list[str] = []
    if preserve_clip_evidence and not is_frame:
        edge_hits = _check_boundary_ink(rgb, bg, tol=tol)
        clipped_sides = [side for side, cnt in edge_hits.items() if cnt > 0]

    bg_img = Image.new("RGB", rgb.size, bg)
    diff = ImageChops.difference(rgb, bg_img)
    r, g, b = diff.split()
    mask = ImageChops.lighter(ImageChops.lighter(r, g), b).point(
        lambda v: 255 if v > tol else 0
    )
    bbox = mask.getbbox()
    if not bbox:
        return rgb, (0, 0), clipped_sides, bg

    bx0, by0, bx1, by1 = bbox
    trimmed = rgb.crop(bbox)

    pad_left = 0 if "左" in clipped_sides else max(0, pad)
    pad_top = 0 if "上" in clipped_sides else max(0, pad)
    pad_right = 0 if "右" in clipped_sides else max(0, pad)
    pad_bottom = 0 if "下" in clipped_sides else max(0, pad)

    if any((pad_left, pad_top, pad_right, pad_bottom)):
        trimmed = ImageOps.expand(
            trimmed, border=(pad_left, pad_top, pad_right, pad_bottom), fill=bg
        )

    dx_px = bx0 - pad_left
    dy_px = by0 - pad_top
    return trimmed, (dx_px, dy_px), clipped_sides, bg


def auto_trim(img: Image.Image, pad: int = 12, tol: int = 16) -> Image.Image:
    """背景感知自动裁边并补齐统一留白的简化接口。"""
    trimmed, _, _, _ = auto_trim_with_meta(img, pad=pad, tol=tol, preserve_clip_evidence=True)
    return trimmed


def _save_png(img: Image.Image, path: str, bg: tuple[int, int, int] | None = None) -> None:
    """保存 PNG；如提供 bg 则写入元数据，供 check_figures.py --edges 保持一致背景基准。"""
    if bg is not None:
        meta = PngImagePlugin.PngInfo()
        meta.add_text(BG_META_KEY, f"{bg[0]},{bg[1]},{bg[2]}")
        img.save(path, pnginfo=meta)
    else:
        img.save(path)


def auto_bbox(page, deco, margin):
    """情形 A：图形对象联合 -> 吸收相邻文字 -> 外扩 -> 截断词吸收到不动点。

    要点：
      * 排除面积 >70% 页面的大背景框；
      * 排除通栏装饰线（很细且横跨/纵贯大半页的标题下划线、页脚色带）。
        这类对象面积接近 0，面积阈值挡不住，一旦并入种子框会把裁剪框
        拉到接近整页，必须在求并集之前剔除；
      * 外扩时用检测到的通栏装饰线作为护栏，不让缓冲越进页脚色带之类区域。
    """
    PW, PH = page.width, page.height

    def is_deco(b, tol=4):
        return any(abs(b[0] - a) < tol and abs(b[1] - c) < tol
                   and abs(b[2] - d) < tol and abs(b[3] - e) < tol
                   for (a, c, d, e) in deco)

    def is_ruler(b):
        """通栏装饰线：一维极薄、另一维横跨大半页。"""
        w, h = b[2] - b[0], b[3] - b[1]
        return (h <= 8 and w > 0.6 * PW) or (w <= 8 and h > 0.6 * PH)

    words = [(w["x0"], w["top"], w["x1"], w["bottom"]) for w in page.extract_words()]

    boxes, rulers = [], []
    for im in page.images:
        b = (im["x0"], im["top"], im["x1"], im["bottom"])
        if not is_deco(b) and not is_ruler(b):
            boxes.append(b)
    for coll in (page.curves, page.lines, page.rects):
        for o in coll:
            b = (o["x0"], o["top"], o["x1"], o["bottom"])
            if is_deco(b):
                continue
            if is_ruler(b):
                rulers.append(b)          # 不进种子框，但留作外扩护栏
                continue
            if (b[2] - b[0]) * (b[3] - b[1]) > 0.7 * PW * PH:
                continue                  # 大背景框
            boxes.append(b)

    if not boxes:
        raise NoFigureObjects("未找到任何图形对象（仅有装饰线/背景框）："
                              "该页可能没有图例，或应改用 mode=bbox")

    bbox = boxes[0]
    for b in boxes[1:]:
        bbox = union(bbox, b)

    # 吸收相邻文字 -> 不动点
    changed = True
    while changed:
        changed = False
        for w in words:
            if intersects(w, inflate(bbox, 6)) and not contains(bbox, w):
                bbox = union(bbox, w)
                changed = True

    # 外扩，但被通栏装饰线挡住 —— 避免把页脚色带、标题下划线区域带进来
    x0 = max(0, bbox[0] - margin)
    y0 = max(0, bbox[1] - margin)
    x1 = min(PW, bbox[2] + margin)
    y1 = min(PH, bbox[3] + margin)
    for b in rulers:
        if b[3] <= bbox[1] and b[2] - b[0] > 0.6 * PW:   # 上方横线 -> 压 y0
            y0 = max(y0, b[3])
        if b[1] >= bbox[3] and b[2] - b[0] > 0.6 * PW:   # 下方横线 -> 压 y1
            y1 = min(y1, b[1])
        if b[2] <= bbox[0] and b[3] - b[1] > 0.6 * PH:   # 左侧竖线 -> 压 x0
            x0 = max(x0, b[2])
        if b[0] >= bbox[2] and b[3] - b[1] > 0.6 * PH:   # 右侧竖线 -> 压 x1
            x1 = min(x1, b[0])

    # 角标护栏：把角标排除出种子框并不能阻止它进入最终裁剪范围，
    # 所以对"与图例完全不重叠"的角标，还要用它压住外扩边界。
    for b in deco:
        if intersects(b, bbox):
            print(f"    [警告] 角标 {tuple(round(v, 1) for v in b)} 与图例区域重叠，"
                  f"外扩无法避开 —— 请在配置里为该图加 masks 手动遮盖"
                  f"（参考 examples/figures.example.json 第 3 项）")
            continue
        if b[1] >= bbox[3]:
            y1 = min(y1, b[1])
        elif b[3] <= bbox[1]:
            y0 = max(y0, b[3])
        if b[0] >= bbox[2]:
            x1 = min(x1, b[0])
        elif b[2] <= bbox[0]:
            x0 = max(x0, b[2])

    final = (x0, y0, x1, y1)

    # 截断词吸收 -> 不动点（零截断保证）
    while True:
        cut = [w for w in words if intersects(w, final) and not contains(final, w)]
        if not cut:
            break
        for w in cut:
            final = union(final, w)
        final = (max(0, final[0] - 4), max(0, final[1] - 4),
                 min(PW, final[2] + 4), min(PH, final[3] + 4))

    return final


def apply_masks(img, masks, scale, ox, oy):
    """裁剪后局部遮盖（用于清除混入的校徽/装饰）。坐标以页面 pt 给出。

    fill="bg" 时取整图中出现次数最多的颜色作为页面背景色，比固定采样某个
    像素更稳（这类课件背景常是 (242,242,242) 而非纯白，且图例可能贴到角落）。
    """
    if not masks:
        return
    rgb = to_rgb(img)
    colors = rgb.getcolors(maxcolors=1 << 24)
    if colors:
        bg = max(colors, key=lambda t: t[0])[1]
    else:
        bg = rgb.getpixel((min(2, rgb.width - 1), min(2, rgb.height - 1)))
    d = ImageDraw.Draw(img)
    for m in masks:
        x0, y0, x1, y1 = m["box"]
        if x1 <= x0 or y1 <= y0:
            print(f"    [错误] 掩膜框写反了：{m['box']}（要求 x1>x0 且 y1>y0），已跳过该掩膜")
            continue
        if x1 <= ox or y1 <= oy or x0 >= ox + img.width / scale or y0 >= oy + img.height / scale:
            print(f"    [提示] 掩膜框 {m['box']} 与裁剪框(原点 {ox},{oy})无交集，"
                  f"说明本图不需要这块遮盖，可以从配置里删掉")
            continue
        fill = m.get("fill", "bg")
        if fill == "bg":
            fill = bg
        d.rectangle([int((x0 - ox) * scale), int((y0 - oy) * scale),
                     int((x1 - ox) * scale), int((y1 - oy) * scale)], fill=tuple(fill))


def _load_embedded_images(reader_box: dict, pdf_path: str, pno: int) -> list[Image.Image]:
    """惰性加载 pypdf 并提取指定页的全部原生嵌入位图（按 PDF 内部顺序）。"""
    if "reader" not in reader_box:
        try:
            from pypdf import PdfReader
        except ImportError as e:
            raise NoFigureObjects(
                "mode=embedded/grid 需要安装 pypdf（pip install pypdf）"
            ) from e
        reader_box["reader"] = PdfReader(pdf_path)

    page = reader_box["reader"].pages[pno - 1]
    imgs: list[Image.Image] = []
    for im_obj in page.images:
        try:
            with Image.open(io.BytesIO(im_obj.data)) as pil_im:
                imgs.append(to_rgb(pil_im).copy())
        except Exception:  # noqa: BLE001
            continue
    return imgs


def extract_embedded(
    reader_box: dict, pdf_path: str, pno: int, it: dict
) -> tuple[Image.Image, str, tuple[int, int, int] | None]:
    """mode=embedded：提取底层原生高清位图，绕开上层 PPT 批注框/校徽遮挡。"""
    imgs = _load_embedded_images(reader_box, pdf_path, pno)
    if not imgs:
        raise NoFigureObjects("该页未找到任何 PDF 原生嵌入位图")

    min_w, min_h = it.get("min_size", [200, 120])
    if "image_index" in it and it["image_index"] is not None:
        idx = int(it["image_index"])
        try:
            chosen = imgs[idx]
        except IndexError as e:
            raise NoFigureObjects(
                f"image_index={idx} 越界（该页共 {len(imgs)} 张嵌入位图）"
            ) from e
        note = f"idx={idx}/{len(imgs)}"
    else:
        candidates = [(i, im) for i, im in enumerate(imgs)
                      if im.width >= min_w and im.height >= min_h]
        if not candidates:
            candidates = list(enumerate(imgs))
        idx, chosen = max(candidates, key=lambda t: t[1].width * t[1].height)
        note = f"auto_idx={idx}/{len(imgs)}"

    pad = int(it.get("pad", 16))
    tol = int(it.get("trim_tol", 16))
    bg: tuple[int, int, int] | None = None
    if it.get("trim", True):
        # 原生整图本身已是完整 XObject，无需把原生图边缘误判为手工裁切
        chosen, _, _, bg = auto_trim_with_meta(
            chosen, pad=pad, tol=tol, preserve_clip_evidence=False
        )
    elif pad > 0:
        bg = detect_bg_color(chosen, tol=tol)
        chosen = ImageOps.expand(chosen, border=pad, fill=bg)
    return chosen, note, bg


def extract_grid(
    reader_box: dict, pdf_path: str, pno: int, it: dict
) -> tuple[Image.Image, str, tuple[int, int, int]]:
    """mode=grid：将同页多张原生子图按指定顺序拼成紧凑的 N 列网格图。"""
    imgs = _load_embedded_images(reader_box, pdf_path, pno)
    min_w, min_h = it.get("min_size", [200, 150])
    filtered = [im for im in imgs if im.width >= min_w and im.height >= min_h]
    if not filtered:
        raise NoFigureObjects(
            f"该页没有尺寸 >= {min_w}x{min_h} 的原生嵌入子图（共 {len(imgs)} 张小图）"
        )

    order = it.get("order")
    if order is not None:
        panels = []
        for idx in order:
            try:
                panels.append(filtered[int(idx)])
            except IndexError as e:
                raise NoFigureObjects(
                    f"order 中的索引 {idx} 越界（筛选后共 {len(filtered)} 张子图）"
                ) from e
    else:
        panels = filtered

    tol = int(it.get("trim_tol", 16))
    if it.get("trim", True):
        panels = [
            auto_trim_with_meta(p, pad=8, tol=tol, preserve_clip_evidence=False)[0]
            for p in panels
        ]

    cols = max(1, int(it.get("cols", 2)))
    rows = math.ceil(len(panels) / cols)
    pad = int(it.get("pad", 24))
    bg = tuple(it.get("bg", [255, 255, 255]))

    cell_w = max(p.width for p in panels)
    cell_h = max(p.height for p in panels)
    canvas_w = cols * cell_w + (cols + 1) * pad
    canvas_h = rows * cell_h + (rows + 1) * pad
    canvas = Image.new("RGB", (canvas_w, canvas_h), bg)

    for i, panel in enumerate(panels):
        r, c = divmod(i, cols)
        x = pad + c * (cell_w + pad) + (cell_w - panel.width) // 2
        y = pad + r * (cell_h + pad) + (cell_h - panel.height) // 2
        canvas.paste(panel, (x, y))

    return canvas, f"panels={len(panels)} {rows}x{cols}", bg


def main() -> None:
    ap = argparse.ArgumentParser(description="配置驱动的 PDF 图例裁剪")
    ap.add_argument("pdf", help="输入 PDF 路径")
    ap.add_argument("config", help="裁剪配置 JSON 路径")
    ap.add_argument("-o", "--out", default="figures", help="图例输出目录")
    ap.add_argument("--scale", type=float, default=3.0, help="渲染倍率（默认 3）")
    ap.add_argument("--margin", type=float, default=40, help="mode=auto 的外扩缓冲 pt")
    ap.add_argument("--trim", action="store_true",
                    help="全局开启背景感知自动裁边并补齐统一留白（单图也可通过 trim 字段开启）")
    ap.add_argument("--pad", type=int, default=12,
                    help="开启自动裁边时四周补齐的统一留白像素数（默认 12）")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    with open(args.config, encoding="utf-8") as f:
        items = json.load(f)

    doc = pdfium.PdfDocument(args.pdf)
    reader_box: dict = {}
    skipped: list[tuple[int, str, str]] = []
    n_ok = 0
    with pdfplumber.open(args.pdf) as plumb:
        for it in items:
            pno = int(it["page"])
            name = it.get("name", "?")
            page = plumb.pages[pno - 1]
            mode = it.get("mode", "auto")
            deco = [tuple(b) for b in it.get("deco", [])]

            try:
                path = os.path.join(args.out, f"{name}.png")
                if mode in ("auto", "bbox"):
                    if mode == "auto":
                        box = auto_bbox(page, deco, it.get("margin", args.margin))
                    else:
                        box = tuple(float(v) for v in it["box"])
                    x0, y0, x1, y1 = box
                    img = doc[pno - 1].render(scale=args.scale).to_pil()
                    crop = img.crop((int(x0 * args.scale), int(y0 * args.scale),
                                     int(x1 * args.scale), int(y1 * args.scale)))
                    apply_masks(crop, it.get("masks"), args.scale, x0, y0)

                    do_trim = it.get("trim", args.trim)
                    bg_meta: tuple[int, int, int] | None = None
                    adj_x0, adj_y0 = x0, y0
                    trim_note = ""
                    if do_trim:
                        pad = int(it.get("pad", args.pad))
                        tol = int(it.get("trim_tol", 16))
                        crop, (dx_px, dy_px), clipped, bg_meta = auto_trim_with_meta(
                            crop, pad=pad, tol=tol, preserve_clip_evidence=True
                        )
                        adj_x0 = x0 + dx_px / args.scale
                        adj_y0 = y0 + dy_px / args.scale
                        if clipped:
                            print(f"    [警告] P{pno} {name} 裁边前边界触墨（{','.join(clipped)}），"
                                  f"已保留触边方向不补白以防掩盖裁切，请放宽 box 后重裁")
                        trim_note = f" [trim origin=({adj_x0:.1f},{adj_y0:.1f})]"

                    _save_png(crop, path, bg=bg_meta)
                    print(f"P{pno:<3} {name:<28} {mode:<8} "
                          f"box=({x0:.1f},{y0:.1f},{x1:.1f},{y1:.1f}) "
                          f"{crop.size[0]}x{crop.size[1]}{trim_note} -> {path}")
                elif mode == "embedded":
                    crop, note, bg_meta = extract_embedded(reader_box, args.pdf, pno, it)
                    _save_png(crop, path, bg=bg_meta)
                    print(f"P{pno:<3} {name:<28} {mode:<8} "
                          f"{note:<26} {crop.size[0]}x{crop.size[1]} -> {path}")
                elif mode == "grid":
                    crop, note, bg_meta = extract_grid(reader_box, args.pdf, pno, it)
                    _save_png(crop, path, bg=bg_meta)
                    print(f"P{pno:<3} {name:<28} {mode:<8} "
                          f"{note:<26} {crop.size[0]}x{crop.size[1]} -> {path}")
                else:
                    raise NoFigureObjects(
                        f'未知 mode: {mode}（应为 "auto"、"bbox"、"embedded" 或 "grid"）')
                n_ok += 1
            except NoFigureObjects as e:
                skipped.append((pno, name, str(e)))
                print(f"P{pno:<3} {name:<28} [跳过] {e}")
                continue

    print(f"\n共 {len(items)} 项，成功 {n_ok}，跳过 {len(skipped)}。")
    if skipped:
        print("跳过明细：")
        for pno, name, msg in skipped:
            print(f"  P{pno} {name}: {msg}")
    if n_ok:
        print("请用 check_figures.py --dir <目录> --contact-sheet 生成拼图总览并目视复核："
              "四周无半个字、无断掉的边框/箭头、无混入的校徽或正文残片。")


if __name__ == "__main__":
    main()
