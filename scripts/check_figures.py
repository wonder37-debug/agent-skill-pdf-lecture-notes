#!/usr/bin/env python3
"""步骤 4 / 步骤 6：图例目视总览（contact sheet）与交付前校验（路径 + 可加载性 + 墨迹扫描）。

用法:
    python scripts/check_figures.py 笔记.md
    python scripts/check_figures.py 笔记.md --edges              # 四边墨迹检测（推荐）
    python scripts/check_figures.py --dir figures --contact-sheet _tmp/contact_sheet.png
    python scripts/check_figures.py 笔记.md --contact-sheet _tmp/contact_sheet.png
    python scripts/check_figures.py 笔记.md --ink figures/fig_lda.png --y0 69 --scale 3
    python scripts/check_figures.py 笔记.md --col figures/fig_ecoc_flow.png --x0 58 --scale 3

五种用途:
    1) 默认：校验笔记里引用的图片全部存在且能被 PIL 打开（0 缺失才算通过），
       并列出图片目录下未被引用的孤儿文件。
    2) --edges：检查每张图**四边最外 3px 内是否有墨迹**。边缘有墨迹 = 要么混入了
       页外元素（正文列、校徽、页脚色带），要么图例内容被裁掉；四边全 0 才干净。
       ⚠️ 这是**不受图片查看工具缓存影响**的客观判据——看图工具可能返回缓存旧图，
       重裁后立刻看图会误判，务必用本检测交叉验证。
    3) --contact-sheet：将所有裁剪图拼成带文件名与尺寸标注的网格总览图，方便
       在步骤 4 一次性目视排查裁切缺陷、水印残留与文字截断。
    4) --ink：打印某张图底部若干行的暗像素数，用于找图例墨迹的真实下界
       （把 y0 设为该裁剪框的页面 y 起点）。**扫出"连续空白行区间"再取边界**，
       不要凭肉眼估计——图注与正文之间通常只有 4~8pt 的空白带。
    5) --col：按列从右往左打印暗像素数，用于判断图例本体右边界 / 校徽墨迹起始列。
"""
from __future__ import annotations

import argparse
import math
import os
import re
import sys

IMG_REF_RE = re.compile(r"!\[[^\]]*\]\(\.?/?([^)]+\.(?:png|jpe?g|webp))\)", re.I)


def extract_md_refs(md_path: str) -> list[str]:
    with open(md_path, encoding="utf-8") as f:
        text = f.read()
    return IMG_REF_RE.findall(text)


def check_refs(md_path: str, strict_orphans: bool = False) -> int:
    refs = extract_md_refs(md_path)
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
    all_orphans: list[str] = []
    for d in sorted(fig_dirs):
        full = os.path.join(base, d)
        if not os.path.isdir(full):
            continue
        orphans = sorted(
            f for f in os.listdir(full)
            if not f.startswith(".") and f not in used
        )
        if orphans:
            all_orphans.extend(os.path.join(d, f) for f in orphans)
            print(f"  未被引用（{d}/）: {orphans}")

    if missing or broken:
        print(f"\n未通过：缺失 {len(missing)}，损坏 {len(broken)}")
        return 1
    if strict_orphans and all_orphans:
        print(f"\n未通过：存在 {len(all_orphans)} 个未被引用的孤儿文件。")
        return 1
    print("\n通过：全部图片存在且可加载。")
    return 0


def edge_scan(md_path: str, band: int = 3, tol: int = 28) -> int:
    """客观完整性判据：检查每张图**四边最外 band 像素内是否有墨迹**。

    边缘 3px 内有墨迹 = 要么混入了页外元素（正文列、校徽、页脚色带），
    要么图例内容被裁掉了。四边全 0 才算干净。

    为什么需要它：目视复核可能失效——Read 类工具会**返回缓存的旧图**，
    重新裁剪后立刻看图，看到的可能还是上一版。程序化检测不受缓存影响，
    应当作为"目视之外"的第二道客观证据。
    """
    from PIL import Image

    base = os.path.dirname(os.path.abspath(md_path))
    refs = extract_md_refs(md_path)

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


def build_contact_sheet(image_paths: list[str], out_path: str,
                        cols: int = 3, cell_w: int = 560, cell_h: int = 380) -> int:
    """将多张裁剪图拼为带文件名与尺寸标注的网格总览图，便于一次目视复核。"""
    from PIL import Image, ImageDraw

    valid = [p for p in image_paths if os.path.isfile(p)]
    if not valid:
        print("[提示] 未找到可拼图的图片文件，跳过 contact sheet 生成。")
        return 1

    cols = max(1, min(cols, len(valid)))
    rows = math.ceil(len(valid) / cols)
    gap = 18
    header_h = 28
    canvas_w = cols * cell_w + (cols + 1) * gap
    canvas_h = rows * (cell_h + header_h) + (rows + 1) * gap
    sheet = Image.new("RGB", (canvas_w, canvas_h), (235, 237, 240))
    draw = ImageDraw.Draw(sheet)

    for idx, p in enumerate(valid):
        r, c = divmod(idx, cols)
        x0 = gap + c * (cell_w + gap)
        y0 = gap + r * (cell_h + header_h + gap)
        # 单元格背景与边框，便于看清浅色/非纯白图例的真实边缘
        draw.rectangle([x0, y0, x0 + cell_w, y0 + header_h + cell_h],
                       fill=(255, 255, 255), outline=(180, 185, 195), width=2)
        with Image.open(p) as im:
            orig_w, orig_h = im.size
            label = f"{os.path.basename(p)}  ({orig_w}x{orig_h})"
            draw.rectangle([x0, y0, x0 + cell_w, y0 + header_h], fill=(45, 55, 72))
            draw.text((x0 + 8, y0 + 7), label, fill=(255, 255, 255))

            thumb = im.convert("RGB")
            thumb.thumbnail((cell_w - 12, cell_h - 12), Image.Resampling.LANCZOS)
            tx = x0 + (cell_w - thumb.width) // 2
            ty = y0 + header_h + (cell_h - thumb.height) // 2
            sheet.paste(thumb, (tx, ty))
            draw.rectangle([tx - 1, ty - 1, tx + thumb.width, ty + thumb.height],
                           outline=(205, 92, 92), width=1)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    sheet.save(out_path)
    print(f"[拼图总览] 共 {len(valid)} 张图 -> {out_path} ({canvas_w}x{canvas_h})")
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
    ap = argparse.ArgumentParser(description="图例拼图总览与交付前校验")
    ap.add_argument("md", nargs="?", help="Markdown 笔记路径（仅使用 --dir + --contact-sheet 时可省略）")
    ap.add_argument("--dir", metavar="DIR",
                    help="图片目录路径（与 --contact-sheet 配合，在写笔记前生成总览图）")
    ap.add_argument("--contact-sheet", metavar="OUT_PNG",
                    help="生成带文件名与尺寸标注的网格拼图总览")
    ap.add_argument("--cols", type=int, default=3, help="拼图总览列数（默认 3）")
    ap.add_argument("--strict-orphans", action="store_true",
                    help="存在未被笔记引用的孤儿图片时返回非零退出码")
    ap.add_argument("--ink", metavar="IMG", help="对某张图做逐行墨迹扫描")
    ap.add_argument("--col", metavar="IMG", help="对某张图做逐列墨迹扫描")
    ap.add_argument("--edges", action="store_true",
                    help="四边墨迹检测（客观完整性判据，不受图片查看工具缓存影响）")
    ap.add_argument("--band", type=int, default=3, help="--edges 的边缘带宽度(px，默认 3)")
    ap.add_argument("--y0", type=float, default=0.0, help="--ink 时该裁剪框的页面 y 起点(pt)")
    ap.add_argument("--x0", type=float, default=0.0, help="--col 时该裁剪框的页面 x 起点(pt)")
    ap.add_argument("--scale", type=float, default=3.0, help="渲染倍率（与裁剪时一致）")
    ap.add_argument("--rows", type=int, default=70, help="--ink 扫描的行数（默认 70）")
    ap.add_argument("--thresh", type=int, default=200, help="暗像素阈值（默认 200）")
    args = ap.parse_args()

    if not args.md and not (args.dir and args.contact_sheet):
        ap.error("请提供 Markdown 笔记路径，或同时提供 --dir 与 --contact-sheet。")

    rc = 0
    if args.md:
        rc = check_refs(args.md, strict_orphans=args.strict_orphans)
        if args.edges:
            print()
            rc = max(rc, edge_scan(args.md, band=args.band))

    if args.contact_sheet:
        if args.dir:
            imgs = sorted(
                os.path.join(args.dir, f) for f in os.listdir(args.dir)
                if f.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))
            )
        else:
            base = os.path.dirname(os.path.abspath(args.md))
            imgs = [os.path.join(base, r.lstrip("./")) for r in extract_md_refs(args.md)]
        print()
        rc = max(rc, build_contact_sheet(imgs, args.contact_sheet, cols=args.cols))

    if args.ink:
        print()
        ink_scan(args.ink, args.y0, args.scale, args.rows, args.thresh, "ink")
    if args.col:
        print()
        ink_scan(args.col, 0.0, args.scale, args.rows, args.thresh, "col", x0=args.x0)
    return rc


if __name__ == "__main__":
    sys.exit(main())
