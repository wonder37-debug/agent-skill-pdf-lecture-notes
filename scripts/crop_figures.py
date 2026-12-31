#!/usr/bin/env python3
"""步骤 3：配置驱动的图例裁剪（auto / bbox / masks / embedded / grid）。

用法:
    python scripts/crop_figures.py 课件.pdf figures.json -o figures --scale 3

figures.json 为数组，每项支持四种模式：

    [
      {"page": 19, "name": "fig_b", "mode": "auto", "margin": 40},
      {"page": 3,  "name": "fig_a", "mode": "bbox", "box": [173, 68, 524, 221]},
      {"page": 29, "name": "fig_c", "mode": "bbox", "box": [58, 206, 650, 386],
       "masks": [
         {"box": [608.5, 366, 650, 386],   "fill": "bg"},
         {"box": [601, 382, 608.5, 386],   "fill": [0, 112, 192]}
       ]},
      {"page": 37, "name": "fig_alg", "mode": "embedded", "trim": true, "pad": 16},
      {"page": 44, "name": "fig_iter", "mode": "grid", "cols": 2,
       "order": [1, 2, 0, 3], "min_size": [300, 250], "pad": 24}
    ]

字段说明:
    page        1 起的页码
    name        输出文件名（不含扩展名），建议 fig_<语义名>
    mode        "auto"     = 矢量/图文联合 bbox + 文字吸收到不动点（零截断）
                "bbox"     = 直接给定精确框（整块嵌入位图用这个）
                "embedded" = 直接提取 PDF 底层原生高清位图（绕开上层批注框/水印遮挡）
                "grid"     = 提取同页多张原生子图并按指定顺序拼成 N 列网格
    box         mode=bbox 时的裁剪框 [x0, y0, x1, y1]，单位 pt
    margin      mode=auto 时的外扩缓冲（默认 40pt）
    deco        mode=auto 时排除的固定角标 bbox 列表，如 [[826.8, 9.8, 956.3, 63.2]]
    masks       可选（auto/bbox）。裁剪后局部遮盖：fill 为 "bg"（采样背景色）或 [r, g, b]
    image_index 可选（embedded）。0 起索引指定原生位图；不填则自动选面积最大者
    trim        可选（embedded/grid，默认 true）。是否按背景色自动裁去多余白边
    pad         可选（embedded 默认 16，grid 默认 24）。外留白/子图间距（px）
    cols        可选（grid，默认 2）。网格列数
    order       可选（grid）。筛选后子图的排列顺序（0 起索引列表）
    min_size    可选（embedded/grid）。过滤小图标的最小宽高 [w, h]（px）
"""
from __future__ import annotations

import argparse
import io
import json
import math
import os

import pdfplumber
import pypdfium2 as pdfium
from PIL import Image, ImageChops, ImageDraw


class NoFigureObjects(Exception):
    """某页未找到可用图例对象（跳过该项而非中断整批）。"""


# ---------- 几何工具 ----------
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


def dominant_bg(im: Image.Image) -> tuple[int, int, int]:
    """取整图中出现次数最多的颜色作为背景色。"""
    rgb = to_rgb(im)
    colors = rgb.getcolors(maxcolors=1 << 24)
    if colors:
        return max(colors, key=lambda t: t[0])[1]
    return rgb.getpixel((2, 2))


def auto_trim(im: Image.Image, pad: int = 16, tol: int = 20) -> Image.Image:
    """按主导背景色裁去多余留白，并补齐四边均匀内边距。"""
    rgb = to_rgb(im)
    bg = dominant_bg(rgb)
    diff = ImageChops.difference(rgb, Image.new("RGB", rgb.size, bg)).convert("L")
    mask = diff.point(lambda v: 255 if v > tol else 0)
    bbox = mask.getbbox()
    cropped = rgb.crop(bbox) if bbox else rgb
    if pad <= 0:
        return cropped
    out = Image.new("RGB", (cropped.width + 2 * pad, cropped.height + 2 * pad), bg)
    out.paste(cropped, (pad, pad))
    return out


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
    bg = dominant_bg(img)
    d = ImageDraw.Draw(img)
    for m in masks:
        x0, y0, x1, y1 = m["box"]
        # 校验：掩膜框必须"正着写"（x1>x0、y1>y0），且应与裁剪框有交集。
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


def extract_embedded(reader_box: dict, pdf_path: str, pno: int, it: dict) -> tuple[Image.Image, str]:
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
    if it.get("trim", True):
        chosen = auto_trim(chosen, pad=pad)
    elif pad > 0:
        bg = dominant_bg(chosen)
        canvas = Image.new("RGB", (chosen.width + 2 * pad, chosen.height + 2 * pad), bg)
        canvas.paste(chosen, (pad, pad))
        chosen = canvas
    return chosen, note


def extract_grid(reader_box: dict, pdf_path: str, pno: int, it: dict) -> tuple[Image.Image, str]:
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

    if it.get("trim", True):
        panels = [auto_trim(p, pad=8) for p in panels]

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

    return canvas, f"panels={len(panels)} {rows}x{cols}"


def main() -> None:
    ap = argparse.ArgumentParser(description="配置驱动的 PDF 图例裁剪")
    ap.add_argument("pdf", help="输入 PDF 路径")
    ap.add_argument("config", help="裁剪配置 JSON 路径")
    ap.add_argument("-o", "--out", default="figures", help="图例输出目录")
    ap.add_argument("--scale", type=float, default=3.0, help="渲染倍率（默认 3）")
    ap.add_argument("--margin", type=float, default=40, help="mode=auto 的外扩缓冲 pt")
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
                    crop.save(path)
                    print(f"P{pno:<3} {name:<28} {mode:<8} "
                          f"box=({x0:.1f},{y0:.1f},{x1:.1f},{y1:.1f}) "
                          f"{crop.size[0]}x{crop.size[1]} -> {path}")
                elif mode == "embedded":
                    crop, note = extract_embedded(reader_box, args.pdf, pno, it)
                    crop.save(path)
                    print(f"P{pno:<3} {name:<28} {mode:<8} "
                          f"{note:<26} {crop.size[0]}x{crop.size[1]} -> {path}")
                elif mode == "grid":
                    crop, note = extract_grid(reader_box, args.pdf, pno, it)
                    crop.save(path)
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
        print("请逐张目视复核（或用 check_figures.py --contact-sheet 生成缩略图拼图）："
              "四周无半个字、无断掉的边框/箭头、无混入的校徽或正文残片。")


if __name__ == "__main__":
    main()
