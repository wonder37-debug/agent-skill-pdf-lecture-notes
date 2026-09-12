#!/usr/bin/env python3
"""步骤 1：提取全文与图形对象统计，并渲染整页图供复核。

用法:
    python scripts/extract_and_render.py 课件.pdf -o _tmp --scale 3
    python scripts/extract_and_render.py 课件.pdf -o _tmp --diagnose-deco

产出:
    _tmp/text_raw.txt     每页文本 + images/curves/rects/lines 计数
    _tmp/pages/pNN.png    整页渲染图（scale 倍）

图形对象计数用于筛选图例页：计数高的页大概率含图例。
--diagnose-deco 会额外找出"在多数页面上重复出现在相同坐标"的对象（页眉校名、
页脚校徽），把这些 bbox 填进裁剪配置的 deco 字段；漏填会使 auto 模式的
裁剪边界一路扩到页边。
"""
from __future__ import annotations

import argparse
import json
import os

import pdfplumber
import pypdfium2 as pdfium


def _deco_candidate(b, PW, PH):
    """粗筛：固定角标/通栏装饰线只会落在页面边缘带内。

    课件里的表格动辄上千个格线 rect（实测遇过单页 10052 个），全量统计会慢到超时
    （60 页含大表格的课件上直接跑不完）。装饰物位置有强先验——页眉、页脚、左右窄边，
    或细长的通栏线——先用这个剪枝，再统计跨页重复。
    """
    x0, y0, x1, y1 = b
    w, h = x1 - x0, y1 - y0
    return (y1 <= 0.18 * PH or y0 >= 0.82 * PH
            or x1 <= 0.08 * PW or x0 >= 0.92 * PW
            or (h <= 8 and w > 0.6 * PW) or (w <= 8 and h > 0.6 * PH))


def diagnose_deco(pdf_path: str, min_ratio: float = 0.5, tol: float = 2.0) -> list[tuple]:
    """找出"在多数页面上重复出现在相同坐标"的图形对象 —— 页眉校名/页脚校徽等。

    PPT 型课件通常有两个固定角标（如左上角校名 + 右下角校徽），需全部填入
    figures.json 的 deco 字段；漏填会使裁剪边界一路扩到页边。
    返回可直接粘进 figures.json 的 bbox 列表。
    """
    counter: dict[tuple, list[int]] = {}
    page_sizes: dict[int, tuple[float, float]] = {}

    def add(key, idx):
        counter.setdefault(key, []).append(idx)

    with pdfplumber.open(pdf_path) as pdf:
        n = len(pdf.pages)
        for idx, page in enumerate(pdf.pages):
            page_sizes[idx] = (page.width, page.height)
            PW, PH = page.width, page.height
            seen = set()
            for im in page.images:
                seen.add((round(im["x0"], 1), round(im["top"], 1),
                          round(im["x1"], 1), round(im["bottom"], 1)))
            for coll in (page.curves, page.lines, page.rects):
                for o in coll:
                    key = (round(o["x0"], 1), round(o["top"], 1),
                           round(o["x1"], 1), round(o["bottom"], 1))
                    if _deco_candidate(key, PW, PH):
                        seen.add(key)
            for key in seen:
                add(key, idx)

    # 近似聚类（坐标互相在 tol 内则视为同一装饰）
    clusters: list[dict] = []
    for key, pages in counter.items():
        for c in clusters:
            if all(abs(key[i] - c["key"][i]) <= tol for i in range(4)):
                c["pages"].update(pages)
                break
        else:
            clusters.append({"key": key, "pages": set(pages)})

    thr = max(2, int(n * min_ratio))
    hits = sorted((c for c in clusters if len(c["pages"]) >= thr),
                  key=lambda c: -len(c["pages"]))
    print(f"[诊断] 共 {n} 页；出现在 ≥{thr} 页且坐标固定的图形对象（疑似固定角标）：")
    if not hits:
        print("       无 —— 本文件没有固定角标，deco 可留空。")

    deco_needed = []
    for c in hits:
        x0, y0, x1, y1 = c["key"]
        w, h = x1 - x0, y1 - y0
        # 用该对象所在页的实际尺寸判据，不再硬编码 720x405
        pw, ph = page_sizes[min(c["pages"])]
        note = ""
        if (w * h > 0.7 * pw * ph or (h <= 8 and w > 0.6 * pw)
                or (w <= 8 and h > 0.6 * ph)):
            note = "  ← 已被面积/通栏规则自动排除，无需填 deco"
        else:
            deco_needed.append(c["key"])
        print(f"       出现 {len(c['pages']):>4} 页  bbox=({x0}, {y0}, {x1}, {y1})"
              f"  尺寸 {w:.0f}x{h:.0f}{note}")

    print("       -> 需填进 figures.json 各项 \"deco\" 字段的是：")
    print(f"          {json.dumps([list(k) for k in deco_needed])}")
    print("       （漏填会使 auto 模式的裁剪边界扩到页边，通常有两个角标。）")
    return deco_needed


def main() -> None:
    ap = argparse.ArgumentParser(description="提取课件文本/图形统计并渲染整页")
    ap.add_argument("pdf", help="输入 PDF 路径")
    ap.add_argument("-o", "--out", default="_tmp", help="输出目录（默认 _tmp）")
    ap.add_argument("--scale", type=float, default=3.0, help="渲染倍率（默认 3）")
    ap.add_argument("--diagnose-deco", action="store_true",
                    help="额外诊断固定角标（校徽/页脚），输出可直接填进 figures.json")
    args = ap.parse_args()

    pages_dir = os.path.join(args.out, "pages")
    os.makedirs(pages_dir, exist_ok=True)

    # --- 步骤 1：文本 + 图形对象统计 ---
    txt_path = os.path.join(args.out, "text_raw.txt")
    sizes: set[tuple[int, int]] = set()
    with pdfplumber.open(args.pdf) as pdf:
        n_pages = len(pdf.pages)
        with open(txt_path, "w", encoding="utf-8") as f:
            for i, page in enumerate(pdf.pages):
                sizes.add((round(page.width), round(page.height)))
                f.write(
                    f"\n========== 第{i + 1}页 "
                    f"(images={len(page.images)} curves={len(page.curves)} "
                    f"rects={len(page.rects)} lines={len(page.lines)}) ==========\n"
                )
                f.write((page.extract_text() or "") + "\n")

    print(f"[1/3] 共 {n_pages} 页；页面尺寸(pt)：{sorted(sizes)}")
    print(f"      文本与图形统计 -> {txt_path}")

    # --- 步骤 2：整页渲染 ---
    doc = pdfium.PdfDocument(args.pdf)
    for i in range(len(doc)):
        doc[i].render(scale=args.scale).to_pil().save(
            os.path.join(pages_dir, f"p{i + 1:02d}.png")
        )

    print(f"[2/3] 整页渲染 -> {pages_dir}/p01.png ... p{len(doc):02d}.png (scale={args.scale})")

    if args.diagnose_deco:
        print()
        diagnose_deco(args.pdf)

    print("[3/3] 下一步：翻看渲染图挑图例页（只截真图），再按 SKILL.md 第 3 步裁剪。")
    if len(sizes) > 1:
        print("      注意：本文件页宽高不一致，裁剪时请按页动态读取 page.width/height。")


if __name__ == "__main__":
    main()
