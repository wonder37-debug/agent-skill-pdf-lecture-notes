#!/usr/bin/env python3
"""步骤 4 / 步骤 6：图例目视总览（contact sheet）、交付前校验与可选 ZIP 打包。

用法:
    python scripts/check_figures.py 笔记.md
    python scripts/check_figures.py 笔记.md --edges                      # 四边墨迹检测（推荐）
    python scripts/check_figures.py --dir figures --contact-sheet _tmp/contact_sheet.png
    python scripts/check_figures.py 笔记.md --contact-sheet _tmp/contact_sheet.png
    python scripts/check_figures.py 笔记.md --zip 笔记.zip               # 打包 ZIP 并解压复验
    python scripts/check_figures.py 笔记.md --ink figures/fig_lda.png --y0 69 --scale 3
    python scripts/check_figures.py 笔记.md --col figures/fig_ecoc_flow.png --x0 58 --scale 3

六种用途:
    1) 默认：校验笔记里引用的图片全部存在且能被 PIL 打开（0 缺失才算通过），
       并列出图片目录下未被引用的孤儿图片文件（--strict-orphans 可使其返回非零）。
    2) --edges：检查每张图**四边最外 3px 内是否有墨迹**。边缘有墨迹 = 要么混入了
       页外元素（正文列、校徽、页脚色带），要么图例内容被裁掉；四边全 0 才干净。
       ⚠️ 这是**不受图片查看工具缓存影响**的客观判据——看图工具可能返回缓存旧图，
       重裁后立刻看图会误判，务必用本检测交叉验证。
    3) --contact-sheet：将所有裁剪图拼成带文件名与尺寸标注的网格总览图，方便
       在步骤 4 一次性目视排查裁切缺陷、水印残留与文字截断。
    4) --zip：调用 package_notes.py 将笔记与全部引用图片打包为 ZIP 并解压复验。
    5) --ink：打印某张图底部若干行的暗像素数，用于找图例墨迹的真实下界
       （把 y0 设为该裁剪框的页面 y 起点；若开启了 --trim，请用 crop_figures.py
       输出的 origin y0 或在未裁边图上扫描）。
    6) --col：按列从右往左打印暗像素数，用于判断图例本体右边界 / 校徽墨迹起始列。
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import math
import os
import re
import sys

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
BG_META_KEY = "pdf_lecture_notes_bg"

# 匹配 Markdown 图片语法：![alt](dest) 或 ![alt](dest "title") / ![alt](<dest with spaces> 'title')
MD_IMG_TOKEN_RE = re.compile(r"!\[[^\]]*\]\(([^)\r\n]+)\)")
TITLE_TAIL_RE = re.compile(r'^(?:"[^"]*"|\'[^\']*\'|\([^)]*\))$')
WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


def _parse_md_img_target(inner: str) -> tuple[str | None, str | None]:
    """解析 Markdown 图片括号内的目标路径，兼容可选标题与尖括号路径。

    返回 (dest, error_msg)。若为外部 URL（http/https/data）则返回 (None, None)。
    """
    s = inner.strip()
    if not s:
        return None, "空图片路径"

    if s.startswith("<"):
        end = s.find(">")
        if end == -1:
            return None, f"未闭合的尖括号图片路径：{inner}"
        dest = s[1:end].strip()
        tail = s[end + 1:].strip()
    else:
        parts = s.split(None, 1)
        dest = parts[0]
        tail = parts[1].strip() if len(parts) > 1 else ""

    if tail and not TITLE_TAIL_RE.match(tail):
        return None, f"无法解析的 Markdown 图片语法：{inner}"

    low = dest.lower()
    if low.startswith(("http://", "https://", "data:")):
        return None, None

    if not low.endswith(IMAGE_EXTS):
        return None, f"不支持或非图片扩展名的本地引用：{dest}"

    return dest, None


def extract_md_refs_checked(md_path: str) -> tuple[list[str], list[str]]:
    """提取 Markdown 中所有本地图片引用（保留原始路径语义，含带标题语法）。

    返回 (refs, syntax_errors)。
    """
    with open(md_path, encoding="utf-8") as f:
        text = f.read()

    refs: list[str] = []
    errors: list[str] = []
    for m in MD_IMG_TOKEN_RE.finditer(text):
        dest, err = _parse_md_img_target(m.group(1))
        if err:
            errors.append(err)
        elif dest is not None:
            refs.append(dest)
    return refs, errors


def extract_md_refs(md_path: str) -> list[str]:
    """提取 Markdown 中的本地图片引用列表（向后兼容接口）。"""
    refs, _ = extract_md_refs_checked(md_path)
    return refs


def resolve_local_ref(base: str, raw_ref: str) -> str:
    """按真实相对/绝对路径语义解析引用（不破坏 `../` 或前导 `/`）。"""
    if os.path.isabs(raw_ref) or raw_ref.startswith("/") or WIN_DRIVE_RE.match(raw_ref):
        return os.path.normpath(raw_ref)
    return os.path.normpath(os.path.join(base, raw_ref))


def validate_contained_rel_ref(base: str, raw_ref: str) -> tuple[str | None, str | None]:
    """校验图片引用是否安全位于笔记目录内部（拒绝绝对路径与 `..` 越界）。

    返回 (archive_rel_posix, error_msg)。
    对于 `figures/a.png` 或 `./figures/a.png`，返回 `("figures/a.png", None)`。
    """
    if os.path.isabs(raw_ref) or raw_ref.startswith("/") or WIN_DRIVE_RE.match(raw_ref):
        return None, f"禁止绝对路径图片引用：{raw_ref}"

    raw_posix = raw_ref.replace("\\", "/")
    norm = os.path.normpath(raw_posix).replace("\\", "/")
    if norm == ".." or norm.startswith("../"):
        return None, f"禁止越出笔记目录的相对路径引用：{raw_ref}"

    base_abs = os.path.abspath(base)
    target_abs = os.path.abspath(os.path.join(base_abs, raw_ref))
    try:
        common = os.path.commonpath([base_abs, target_abs])
    except ValueError:
        return None, f"禁止跨盘符/目录外图片引用：{raw_ref}"
    if common != base_abs:
        return None, f"禁止越出笔记目录的相对路径引用：{raw_ref}"

    rel = os.path.relpath(target_abs, base_abs).replace("\\", "/")
    if rel == "." or rel == ".." or rel.startswith("../"):
        return None, f"非法图片相对路径：{raw_ref}"
    return rel, None


def _is_image_file(full_dir: str, name: str) -> bool:
    return (
        not name.startswith(".")
        and name.lower().endswith(IMAGE_EXTS)
        and os.path.isfile(os.path.join(full_dir, name))
    )


def check_refs(md_path: str, strict_orphans: bool = False) -> int:
    refs, syntax_errors = extract_md_refs_checked(md_path)
    base = os.path.dirname(os.path.abspath(md_path))

    print(f"笔记引用图片数: {len(refs)}")
    for err in syntax_errors:
        print(f"  [语法/类型错误] {err}")

    missing, broken = [], []
    used_by_dir: dict[str, set[str]] = defaultdict(set)
    for r in refs:
        p = resolve_local_ref(base, r)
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
            continue

        rel_ok, _ = validate_contained_rel_ref(base, r)
        if rel_ok is not None:
            d = os.path.dirname(rel_ok)
            used_by_dir[d].add(os.path.basename(rel_ok))

    # 孤儿图片检查：仅检查普通图片文件，且按各目录独立比对已引用文件名
    fig_dirs = set(used_by_dir.keys()) if used_by_dir else {"figures"}
    all_orphans: list[str] = []
    for d in sorted(fig_dirs):
        full = os.path.join(base, d) if d else base
        if not os.path.isdir(full):
            continue
        used_in_dir = used_by_dir.get(d, set())
        orphans = sorted(
            f for f in os.listdir(full)
            if _is_image_file(full, f) and f not in used_in_dir
        )
        if orphans:
            label_dir = f"{d}/" if d else "./"
            all_orphans.extend(os.path.join(d, f) if d else f for f in orphans)
            print(f"  未被引用（{label_dir}）: {orphans}")

    if syntax_errors or missing or broken:
        print(f"\n未通过：语法错误 {len(syntax_errors)}，缺失 {len(missing)}，损坏 {len(broken)}")
        return 1
    if strict_orphans and all_orphans:
        print(f"\n未通过：存在 {len(all_orphans)} 个未被引用的孤儿图片文件。")
        return 1
    print("\n通过：全部图片存在且可加载。")
    return 0


def _read_bg_meta(im) -> tuple[int, int, int] | None:
    """读取由 crop_figures.py 写入的 PNG 背景色元数据（仅裁剪/补白图携带）。"""
    raw = im.info.get(BG_META_KEY)
    if not raw:
        return None
    try:
        parts = [int(v.strip()) for v in str(raw).split(",")]
        if len(parts) == 3 and all(0 <= v <= 255 for v in parts):
            return (parts[0], parts[1], parts[2])
    except ValueError:
        return None
    return None


def edge_scan(md_path: str, band: int = 3, tol: int = 28) -> int:
    """客观完整性判据：检查每张图**四边最外 band 像素内是否有墨迹**。

    边缘 3px 内有墨迹 = 要么混入了页外元素（正文列、校徽、页脚色带），
    要么图例内容被裁掉了。四边全 0 才算干净。
    若图片由 crop_figures.py 自动裁边/补白生成并记录了背景色元数据，则使用该
    记录的背景色作为基准，避免深色大块图元在裁边后成为全图众数导致误报。
    """
    from PIL import Image

    base = os.path.dirname(os.path.abspath(md_path))
    refs = extract_md_refs(md_path)

    bad = []
    print(f"=== 四边墨迹检测（每边最外 {band}px，容差 {tol}）===")
    for r in refs:
        p = resolve_local_ref(base, r)
        if not os.path.exists(p):
            continue
        with Image.open(p) as raw_im:
            meta_bg = _read_bg_meta(raw_im)
            im = raw_im.convert("RGB")
        px = im.load()
        w, h = im.size
        if meta_bg is not None:
            bg = meta_bg
        else:
            colors = im.getcolors(maxcolors=1 << 24)
            bg = max(colors, key=lambda t: t[0])[1] if colors else (255, 255, 255)

        def ink(x, y):
            c = px[x, y]
            return (abs(c[0] - bg[0]) > tol or abs(c[1] - bg[1]) > tol
                    or abs(c[2] - bg[2]) > tol)

        e = {
            "上": sum(1 for x in range(w) for y in range(0, min(band, h)) if ink(x, y)),
            "下": sum(1 for x in range(w) for y in range(max(0, h - band), h) if ink(x, y)),
            "左": sum(1 for y in range(h) for x in range(0, min(band, w)) if ink(x, y)),
            "右": sum(1 for y in range(h) for x in range(max(0, w - band), w) if ink(x, y)),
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

    valid = list(dict.fromkeys(p for p in image_paths if os.path.isfile(p)))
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
        draw.rectangle([x0, y0, x0 + cell_w, y0 + header_h + cell_h],
                       fill=(255, 255, 255), outline=(180, 185, 195), width=2)
        with Image.open(p) as im:
            orig_w, orig_h = im.size
            label = f"{idx + 1}. {os.path.basename(p)}  ({orig_w}x{orig_h})"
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
    ap = argparse.ArgumentParser(description="图例拼图总览、交付前校验与可选 ZIP 打包")
    ap.add_argument("md", nargs="?", help="Markdown 笔记路径（仅使用 --dir + --contact-sheet 时可省略）")
    ap.add_argument("--dir", metavar="DIR",
                    help="图片目录路径（与 --contact-sheet 配合，在写笔记前生成总览图）")
    ap.add_argument("--contact-sheet", metavar="OUT_PNG",
                    help="生成带文件名与尺寸标注的网格拼图总览")
    ap.add_argument("--cols", type=int, default=3, help="拼图总览列数（默认 3）")
    ap.add_argument("--strict-orphans", action="store_true",
                    help="存在未被笔记引用的孤儿图片时返回非零退出码")
    ap.add_argument("--zip", metavar="OUT_ZIP",
                    help="将笔记与全部引用图片打包为 ZIP 并解压逐张验证（复用 package_notes.py）")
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
    if args.zip and not args.md:
        ap.error("使用 --zip 时必须提供 Markdown 笔记路径。")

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
                if _is_image_file(args.dir, f)
            )
        else:
            base = os.path.dirname(os.path.abspath(args.md))
            imgs = [resolve_local_ref(base, r) for r in extract_md_refs(args.md)]
        print()
        rc = max(rc, build_contact_sheet(imgs, args.contact_sheet, cols=args.cols))

    if args.zip:
        from package_notes import package_and_verify
        print()
        rc = max(rc, package_and_verify(
            md_path=args.md,
            zip_path=args.zip,
            allow_orphans=not args.strict_orphans,
            check_edges=args.edges,
        ))

    if args.ink:
        print()
        ink_scan(args.ink, args.y0, args.scale, args.rows, args.thresh, "ink")
    if args.col:
        print()
        ink_scan(args.col, 0.0, args.scale, args.rows, args.thresh, "col", x0=args.x0)
    return rc


if __name__ == "__main__":
    sys.exit(main())
