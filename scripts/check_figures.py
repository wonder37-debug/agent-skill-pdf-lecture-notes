#!/usr/bin/env python3
"""步骤 6：交付前校验 —— 图片路径 + 可加载性 + 墨迹扫描 + 拼图 QA + ZIP 打包验证。

用法:
    python scripts/check_figures.py 笔记.md
    python scripts/check_figures.py 笔记.md --edges                      # 四边墨迹检测（推荐）
    python scripts/check_figures.py 笔记.md --contact-sheet _tmp/qa.png  # 生成带文件名标注的总览拼图
    python scripts/check_figures.py 笔记.md --zip 笔记.zip               # 打包 ZIP 并解压验证
    python scripts/check_figures.py 笔记.md --ink figures/fig_lda.png --y0 69 --scale 3
    python scripts/check_figures.py 笔记.md --col figures/fig_ecoc_flow.png --x0 58 --scale 3

六种用途:
    1) 默认：校验笔记里引用的图片全部存在且能被 PIL 打开（0 缺失才算通过），
       并列出 figures 目录下未被引用的孤儿文件。
    2) --edges：检查每张图**四边最外 3px 内是否有墨迹**。边缘有墨迹 = 要么混入了
       页外元素（正文列、校徽、页脚色带），要么图例内容被裁掉；四边全 0 才干净。
       ⚠️ 这是**不受图片查看工具缓存影响**的客观判据——看图工具可能返回缓存旧图，
       重裁后立刻看图会误判，务必用本检测交叉验证。
    3) --contact-sheet：将所有引用图片拼成一张带文件名和尺寸标注的缩略图总览，
       便于一次性目视抽检有无截断、遮挡或重复图。
    4) --zip：将 Markdown 笔记与全部引用图片按相对路径打包为 ZIP，并在临时目录
       解压后用 Pillow 逐张 load() 实测，确认压缩包可直接交付使用。
    5) --ink：打印某张图底部若干行的暗像素数，用于找图例墨迹的真实下界
       （把 y0 设为该裁剪框的页面 y 起点）。**扫出"连续空白行区间"再取边界**，
       不要凭肉眼估计——图注与正文之间通常只有 4~8pt 的空白带。
    6) --col：按列从右往左打印暗像素数，用于判断图例本体右边界 / 校徽墨迹起始列。
"""
from __future__ import annotations

import argparse
import math
import os
import re
import sys
import tempfile
import zipfile

IMG_REF_RE = re.compile(r"!\[[^\]]*\]\(\.?/?([^)]+\.(?:png|jpe?g|webp))\)", re.I)


def extract_refs(md_path: str) -> list[str]:
    with open(md_path, encoding="utf-8") as f:
        return IMG_REF_RE.findall(f.read())


def check_refs(md_path: str) -> int:
    refs = extract_refs(md_path)
    base = os.path.dirname(os.path.abspath(md_path))

    print(f"笔记引用图片数: {len(refs)}")
    missing, broken = [], []
    for r in refs:
        p = os.path.join(base, r.lstrip("./"))
        if not os.path.exists(p):
            missing.append(r)
            print(f"  [缺失] {r}")
            continue
        try:
            from PIL import Image
            with Image.open(p) as im:
                size = im.size
                im.verify()
            print(f"  [OK] {r}  {size[0]}x{size[1]}  {os.path.getsize(p) // 1024}KB")
        except Exception as e:  # noqa: BLE001
            broken.append(r)
            print(f"  [损坏] {r}: {e}")

    # 孤儿文件检查
    fig_dirs = {os.path.dirname(r.lstrip("./")) for r in refs} or {"figures"}
    used = {os.path.basename(r) for r in refs}
    for d in fig_dirs:
        full = os.path.join(base, d)
        if not os.path.isdir(full):
            continue
        orphans = sorted(set(os.listdir(full)) - used)
        if orphans:
            print(f"  未被引用（{d}/）: {orphans}")

    if missing or broken:
        print(f"\n未通过：缺失 {len(missing)}，损坏 {len(broken)}")
        return 1
    print("\n通过：全部图片存在且可加载。")
    return 0


def edge_scan(md_path: str, band: int = 3, tol: int = 28) -> int:
    """客观完整性判据：检查每张图**四边最外 band 像素内是否有墨迹**。

    边缘 3px 内有墨迹 = 要么混入了页外元素（正文列、校徽、页脚色带），
    要么图例内容被裁掉了。四边全 0 才算干净。
    """
    from PIL import Image

    base = os.path.dirname(os.path.abspath(md_path))
    refs = extract_refs(md_path)

    bad = []
    print(f"=== 四边墨迹检测（每边最外 {band}px，容差 {tol}）===")
    for r in refs:
        p = os.path.join(base, r.lstrip("./"))
        if not os.path.exists(p):
            continue
        im = Image.open(p).convert("RGB")
        px = im.load()
        w, h = im.size
        colors = im.getcolors(maxcolors=1 << 24)
        bg = max(colors, key=lambda t: t[0])[1] if colors else (255, 255, 255)

        def ink(x, y):
            c = px[x, y]
            return (abs(c[0] - bg[0]) > tol or abs(c[1] - bg[1]) > tol
                    or abs(c[2] - bg[2]) > tol)

        e = {
            "上": sum(1 for x in range(w) for y in range(0, band) if ink(x, y)),
            "下": sum(1 for x in range(w) for y in range(h - band, h) if ink(x, y)),
            "左": sum(1 for y in range(h) for x in range(0, band) if ink(x, y)),
            "右": sum(1 for y in range(h) for x in range(w - band, w) if ink(x, y)),
        }
        hits = [k for k, v in e.items() if v]
        name = os.path.basename(r)
        if hits:
            bad.append((name, e))
            print(f"  [贴边] {name:28} {w}x{h}  " +
                  "  ".join(f"{k}={e[k]}" for k in hits))
        else:
            print(f"  [干净] {name:28} {w}x{h}")

    if bad:
        print(f"\n{len(bad)} 张图四边有墨迹 —— 需逐一目视判断是"
              f"「混入外物」还是「内容被裁」，然后调整 box 或加 masks。")
        return 1
    print("\n全部图例四边干净（无外物混入、无边缘裁切）。")
    return 0


def build_contact_sheet(md_path: str, out_path: str, cols: int = 3) -> int:
    """将笔记引用的全部图例拼成一张带文件名和尺寸标注的 QA 缩略图总览。"""
    from PIL import Image, ImageDraw

    base = os.path.dirname(os.path.abspath(md_path))
    refs = list(dict.fromkeys(extract_refs(md_path)))
    existing = []
    for r in refs:
        p = os.path.join(base, r.lstrip("./"))
        if os.path.exists(p):
            existing.append((os.path.basename(r), p))

    if not existing:
        print("没有可用于生成拼图的有效图片。")
        return 1

    cols = max(1, cols)
    rows = math.ceil(len(existing) / cols)
    cell_w, cell_h, label_h, pad = 520, 340, 32, 20
    canvas_w = cols * cell_w + (cols + 1) * pad
    canvas_h = rows * (cell_h + label_h) + (rows + 1) * pad
    sheet = Image.new("RGB", (canvas_w, canvas_h), (245, 246, 248))
    draw = ImageDraw.Draw(sheet)

    for idx, (name, p) in enumerate(existing):
        r, c = divmod(idx, cols)
        x0 = pad + c * (cell_w + pad)
        y0 = pad + r * (cell_h + label_h + pad)
        draw.rectangle([x0 - 1, y0 - 1, x0 + cell_w + 1, y0 + cell_h + 1],
                       fill=(255, 255, 255), outline=(210, 214, 220))
        with Image.open(p) as raw:
            orig_w, orig_h = raw.size
            im = raw.convert("RGB")
            im.thumbnail((cell_w - 16, cell_h - 16))
            px = x0 + (cell_w - im.width) // 2
            py = y0 + (cell_h - im.height) // 2
            sheet.paste(im, (px, py))
        draw.text((x0 + 4, y0 + cell_h + 8),
                  f"{idx + 1}. {name} ({orig_w}x{orig_h})",
                  fill=(30, 35, 45))

    parent = os.path.dirname(os.path.abspath(out_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    sheet.save(out_path)
    print(f"已生成图例总览拼图：{out_path}（{len(existing)} 张，{sheet.width}x{sheet.height}）")
    return 0


def package_zip(md_path: str, zip_path: str) -> int:
    """将 Markdown 笔记与全部引用图片打包为 ZIP，并解压实测每张图片可加载。"""
    from PIL import Image

    md_abs = os.path.abspath(md_path)
    base = os.path.dirname(md_abs)
    md_name = os.path.basename(md_abs)
    refs = list(dict.fromkeys(r.lstrip("./") for r in extract_refs(md_abs)))

    missing = [r for r in refs if not os.path.exists(os.path.join(base, r))]
    if missing:
        print(f"打包中止：存在缺失图片 {missing}")
        return 1

    parent = os.path.dirname(os.path.abspath(zip_path))
    if parent:
        os.makedirs(parent, exist_ok=True)

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(md_abs, arcname=md_name)
        for r in refs:
            arc = r.replace("\\", "/")
            zf.write(os.path.join(base, r), arcname=arc)

    # 解压至临时目录实测加载
    with tempfile.TemporaryDirectory() as td:
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(td)
        extracted_md = os.path.join(td, md_name)
        if not os.path.exists(extracted_md):
            print("ZIP 解压校验失败：缺少 Markdown 主文件")
            return 1
        for r in refs:
            img_path = os.path.join(td, r.replace("\\", "/"))
            with Image.open(img_path) as im:
                im.load()

    size_kb = os.path.getsize(zip_path) / 1024
    print(f"ZIP 打包与解压加载校验通过：{zip_path}（1 份笔记 + {len(refs)} 张图，{size_kb:.1f} KB）")
    return 0


def ink_scan(path: str, y0: float, scale: float, rows: int, thresh: int, mode: str,
             x0: float = 0.0) -> None:
    from PIL import Image

    im = Image.open(path).convert("L")
    w, h = im.size
    if mode == "ink":
        print(f"=== {path} 尺寸 {w}x{h}，裁剪框 y0={y0}pt，底部 {rows} 行 ===")
        print("（图例墨迹行 dark>0；连续多行 dark=0 后再次出现 dark>0，通常就是下方正文/图注）")
        for r in range(max(0, h - rows), h):
            hist = im.crop((0, r, w, r + 1)).histogram()
            print(f"  row{r:5d}  y≈{y0 + r / scale:7.1f}pt  dark={sum(hist[:thresh])}")
    else:
        print(f"=== {path} 尺寸 {w}x{h}，裁剪框 x0={x0}pt，从右往左 ===")
        print("（找图例本体右边界与校徽墨迹起始列的落差）")
        for c in range(w - 1, -1, -1):
            hist = im.crop((c, 0, c + 1, h)).histogram()
            d = sum(hist[:thresh])
            if d:
                print(f"  col{c:5d}  x≈{x0 + c / scale:7.1f}pt  dark={d}")


def main() -> int:
    ap = argparse.ArgumentParser(description="交付前校验图片路径、完整性与打包验证")
    ap.add_argument("md", help="Markdown 笔记路径")
    ap.add_argument("--ink", metavar="IMG", help="对某张图做逐行墨迹扫描")
    ap.add_argument("--col", metavar="IMG", help="对某张图做逐列墨迹扫描")
    ap.add_argument("--edges", action="store_true",
                    help="四边墨迹检测（客观完整性判据，不受图片查看工具缓存影响）")
    ap.add_argument("--contact-sheet", metavar="OUT_PNG",
                    help="生成带文件名和尺寸标注的图例总览拼图，便于一次性目视复核")
    ap.add_argument("--cols", type=int, default=3, help="--contact-sheet 的列数（默认 3）")
    ap.add_argument("--zip", metavar="OUT_ZIP",
                    help="将笔记与全部引用图片打包为 ZIP 并解压逐张验证可加载")
    ap.add_argument("--band", type=int, default=3, help="--edges 的边缘带宽度(px，默认 3)")
    ap.add_argument("--y0", type=float, default=0.0, help="--ink 时该裁剪框的页面 y 起点(pt)")
    ap.add_argument("--x0", type=float, default=0.0, help="--col 时该裁剪框的页面 x 起点(pt)")
    ap.add_argument("--scale", type=float, default=3.0, help="渲染倍率（与裁剪时一致）")
    ap.add_argument("--rows", type=int, default=70, help="--ink 扫描的行数（默认 70）")
    ap.add_argument("--thresh", type=int, default=200, help="暗像素阈值（默认 200）")
    args = ap.parse_args()

    rc = check_refs(args.md)
    if args.edges:
        print()
        rc = max(rc, edge_scan(args.md, band=args.band))
    if args.contact_sheet:
        print()
        rc = max(rc, build_contact_sheet(args.md, args.contact_sheet, cols=args.cols))
    if args.zip:
        print()
        rc = max(rc, package_zip(args.md, args.zip))
    if args.ink:
        print()
        ink_scan(args.ink, args.y0, args.scale, args.rows, args.thresh, "ink")
    if args.col:
        print()
        ink_scan(args.col, 0.0, args.scale, args.rows, args.thresh, "col", x0=args.x0)
    return rc


if __name__ == "__main__":
    sys.exit(main())
