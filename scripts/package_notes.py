#!/usr/bin/env python3
"""步骤 7（可选）：将 Markdown 学习笔记与配图打包为独立 ZIP 并自动解压复验。

用法:
    python scripts/package_notes.py 笔记.md
    python scripts/package_notes.py 笔记.md -o 输出/笔记.zip --check-edges

功能:
    1) 打包前校验：确认笔记中每一条本地图片引用语法有效、均位于笔记目录内部、
       存在且可被 Pillow 正常打开，且配图目录无多余孤儿图片（可用 --allow-orphans 放宽）；
    2) 打包归档：校验输出路径不会覆盖任何输入文件后，按相对路径把 Markdown 与
       所有引用图片写入 ZIP（保留 figures/ 或 images/ 子目录结构）；
    3) 解压复验：将生成的 ZIP 解压到临时目录，重新校验解压后的 Markdown 与
       全部图片引用，并用 Pillow load() 实测像素数据可读。
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import zipfile

from PIL import Image

from check_figures import (
    check_refs,
    edge_scan,
    extract_md_refs_checked,
    validate_contained_rel_ref,
)


def package_and_verify(
    md_path: str,
    zip_path: str,
    allow_orphans: bool = False,
    check_edges: bool = False,
) -> int:
    md_abs = os.path.abspath(md_path)
    if not os.path.isfile(md_abs):
        print(f"[错误] 找不到 Markdown 文件：{md_path}")
        return 1

    base = os.path.dirname(md_abs)
    md_name = os.path.basename(md_abs)

    print("=== [1/3] 打包前校验 ===")
    rc = check_refs(md_abs, strict_orphans=not allow_orphans)
    if check_edges:
        print()
        rc = max(rc, edge_scan(md_abs))
    if rc != 0:
        print("\n[中止] 打包前校验未通过，未生成 ZIP。")
        return rc

    refs, syntax_errors = extract_md_refs_checked(md_abs)
    if syntax_errors:
        print("\n[中止] 存在无法解析或不支持的本地图片引用，未生成 ZIP。")
        return 1

    seen: set[str] = set()
    rel_imgs: list[str] = []
    for r in refs:
        rel, err = validate_contained_rel_ref(base, r)
        if err or rel is None:
            print(f"[错误] {err}，无法安全打包进 ZIP。")
            return 1
        if rel not in seen:
            seen.add(rel)
            rel_imgs.append(rel)

    print("\n=== [2/3] 生成 ZIP 归档 ===")
    zip_abs = os.path.abspath(zip_path)
    zip_real = os.path.normcase(os.path.realpath(zip_abs))
    for src in [md_abs] + [os.path.join(base, rel) for rel in rel_imgs]:
        src_real = os.path.normcase(os.path.realpath(src))
        if zip_real == src_real or (
            os.path.exists(zip_abs) and os.path.exists(src) and os.path.samefile(zip_abs, src)
        ):
            print(f"[错误] 输出 ZIP 与输入文件为同一文件，已拒绝覆盖：{zip_path}")
            return 1

    os.makedirs(os.path.dirname(zip_abs), exist_ok=True)
    with zipfile.ZipFile(zip_abs, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(md_abs, arcname=md_name)
        for rel in rel_imgs:
            zf.write(os.path.join(base, rel), arcname=rel)
    print(f"已写入 {zip_path}（1 份笔记 + {len(rel_imgs)} 张图片，"
          f"{os.path.getsize(zip_abs) / 1024:.1f} KB）")

    print("\n=== [3/3] 解压到临时目录复验 ===")
    with tempfile.TemporaryDirectory(prefix="verify_notes_zip_") as tmpdir:
        with zipfile.ZipFile(zip_abs, "r") as zf:
            zf.extractall(tmpdir)
        extracted_md = os.path.join(tmpdir, md_name)
        if not os.path.isfile(extracted_md):
            print("[错误] 解压后未找到 Markdown 笔记文件。")
            return 1
        v_rc = check_refs(extracted_md, strict_orphans=True)
        for rel in rel_imgs:
            with Image.open(os.path.join(tmpdir, rel)) as im:
                im.load()
        if v_rc != 0:
            print("\n[失败] 解压复验未通过。")
            return v_rc

    print(f"\n[完成] 归档校验全部通过：{zip_path}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="将 Markdown 笔记与配图打包为 ZIP 并解压复验")
    ap.add_argument("md", help="Markdown 笔记路径")
    ap.add_argument("-o", "--out", help="输出 ZIP 路径（默认与笔记同名 .zip）")
    ap.add_argument("--allow-orphans", action="store_true",
                    help="允许图片目录存在未被笔记引用的孤儿图片（默认严格禁止）")
    ap.add_argument("--check-edges", action="store_true",
                    help="打包前额外执行四边墨迹检测（--edges）")
    args = ap.parse_args()

    out_zip = args.out or f"{os.path.splitext(args.md)[0]}.zip"
    return package_and_verify(
        md_path=args.md,
        zip_path=out_zip,
        allow_orphans=args.allow_orphans,
        check_edges=args.check_edges,
    )


if __name__ == "__main__":
    sys.exit(main())
