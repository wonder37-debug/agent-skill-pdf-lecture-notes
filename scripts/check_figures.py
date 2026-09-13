#!/usr/bin/env python3
"""步骤 6：交付前校验 —— 图片路径 + 可加载性 + 墨迹扫描自检。

用法:
    python scripts/check_figures.py 笔记.md
    python scripts/check_figures.py 笔记.md --edges              # 四边墨迹检测（推荐）
    python scripts/check_figures.py 笔记.md --ink figures/fig_lda.png --y0 69 --scale 3
    python scripts/check_figures.py 笔记.md --col figures/fig_ecoc_flow.png --x0 58 --scale 3

四种用途:
    1) 默认：校验笔记里引用的图片全部存在且能被 PIL 打开（0 缺失才算通过），
       并列出 figures 目录下未被引用的孤儿文件。
    2) --edges：检查每张图**四边最外 3px 内是否有墨迹**。边缘有墨迹 = 要么混入了
       页外元素（正文列、校徽、页脚色带），要么图例内容被裁掉；四边全 0 才干净。
       ⚠️ 这是**不受图片查看工具缓存影响**的客观判据——看图工具可能返回缓存旧图，
       重裁后立刻看图会误判，务必用本检测交叉验证。
    3) --ink：打印某张图底部若干行的暗像素数，用于找图例墨迹的真实下界
       （把 y0 设为该裁剪框的页面 y 起点）。**扫出"连续空白行区间"再取边界**，
       不要凭肉眼估计——图注与正文之间通常只有 4~8pt 的空白带。
    4) --col：按列从右往左打印暗像素数，用于判断图例本体右边界 / 校徽墨迹起始列。
"""
from __future__ import annotations

import argparse
import os
import re
import sys


def check_refs(md_path: str) -> int:
    with open(md_path, encoding="utf-8") as f:
        text = f.read()
    # 兼容 ./figures/xxx.png 与 figures/xxx.png
    refs = re.findall(r"!\[[^\]]*\]\(\.?/?([^)]+\.png)\)", text, re.I)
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

    为什么需要它：目视复核可能失效——Read 类工具会**返回缓存的旧图**，
    重新裁剪后立刻看图，看到的可能还是上一版。程序化检测不受缓存影响，
    应当作为"目视之外"的第二道客观证据。
    """
    from PIL import Image

    base = os.path.dirname(os.path.abspath(md_path))
    with open(md_path, encoding="utf-8") as f:
        refs = re.findall(r"!\[[^\]]*\]\(\.?/?([^)]+\.png)\)", f.read(), re.I)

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
    ap = argparse.ArgumentParser(description="交付前校验图片路径与完整性")
    ap.add_argument("md", help="Markdown 笔记路径")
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

    rc = check_refs(args.md)
    if args.edges:
        print()
        rc = max(rc, edge_scan(args.md, band=args.band))
    if args.ink:
        print()
        ink_scan(args.ink, args.y0, args.scale, args.rows, args.thresh, "ink")
    if args.col:
        print()
        ink_scan(args.col, 0.0, args.scale, args.rows, args.thresh, "col", x0=args.x0)
    return rc


if __name__ == "__main__":
    sys.exit(main())
