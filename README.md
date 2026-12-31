# agent-skill-pdf-lecture-notes

把中文或双语 PDF 课件（大学课程讲义/幻灯片/教材章节）提炼为结构化、直白易懂的中文 Markdown 学习笔记的 Agent Skill（skill 名：`pdf-lecture-notes-zh`），在对应知识点下嵌入完整裁剪的图例与算法流程原图，并支持网格拼图总览与 ZIP 打包复验。也可按 [SKILL.md](./SKILL.md) 的流程纯手工执行。

## 特性

- **双类视觉提取规范**：明确区分「图形图例」与「形式化算法框（输入 / 过程 / 输出）」，算法流程一律裁剪课件原图嵌入，禁止手写代码块替代或重复抄写。
- **四种裁剪模式 + 背景感知自动裁边**：
  - `auto`：图形对象联合 bbox → 文字吸收到不动点 → 截断词校验到零截断；
  - `bbox` + `masks`：整块位图精确裁切与局部角标遮盖；
  - `trim` / `pad`（支持单图配置或 `--trim --pad` 全局参数）：自动识别局部背景色（兼容 `#F5F5F5` / `#F2F2F2` 等非纯白底色，自动避开闭合细边框），裁去多余白边并补齐统一留白；
  - `embedded`：直接提取 PDF 底层原生高清位图，绕开 PPT 放大批注框或校徽遮挡；
  - `grid`：将同页多张错位迭代子图按指定顺序拼成紧凑的多列网格图。
- **网格拼图总览与客观校验**：支持 `--dir <目录> --contact-sheet` 在写笔记前一次性目视复核所有裁剪图，配合引用校验、分目录孤儿图片检查（`--strict-orphans`）、四边墨迹检测（`--edges`）与逐行/逐列墨迹扫描（`--ink`/`--col`）。
- **独立 ZIP 打包与解压复验**：`scripts/package_notes.py`（也可通过 `check_figures.py --zip` 调用）打包前严格校验引用、目录内路径安全与可选四边墨迹，生成 ZIP 后自动解压到临时目录逐张复验像素可读。
- **面向复习的笔记结构**：直白中文概括 + 重点难点注解 + 课件勘误注 + 对比表格 + 章末「重点回顾与易混淆点」与「课后自检清单」。
- **依赖轻量**：`pdfplumber` + `pypdfium2` + `Pillow` + `pypdf`，无需 OCR、numpy 或云端服务。

## 安装

```bash
git clone https://github.com/wonder37-debug/agent-skill-pdf-lecture-notes.git
cd agent-skill-pdf-lecture-notes

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt          # Linux / macOS
# .venv\Scripts\pip install -r requirements.txt    # Windows
```

作为 Agent Skill 使用（Claude Code / WorkBuddy 等）：把整个目录放进对应的 skills 目录即可，例如 `~/.claude/skills/pdf-lecture-notes-zh/`。

## 快速开始

```bash
# 1) 提取全文 + 图形统计，渲染所有页面，诊断固定角标（页眉/页脚校徽）
python scripts/extract_and_render.py 课件.pdf -o _tmp --scale 3 --diagnose-deco

# 2) 翻看 _tmp/pages/*.png，按 SKILL.md 第 2 步的标准挑出图形图例页与算法框图页

# 3) 编写裁剪配置并批量裁剪（auto / bbox / masks / trim / embedded / grid）
python scripts/crop_figures.py 课件.pdf figures.json -o figures --scale 3

# 4) 生成网格拼图总览一次性目视复核
python scripts/check_figures.py --dir figures --contact-sheet _tmp/contact_sheet.png

# 5) 撰写 Markdown 笔记后执行交付前校验
python scripts/check_figures.py 笔记.md --strict-orphans --edges

# 6) （可选）打包独立 ZIP 并自动解压复验
python scripts/package_notes.py 笔记.md -o 章节名_学习笔记.zip --check-edges
```

## 工作流

```
① 抽文本 + 图形统计 + 整页渲染 ──► ② 挑图例页（图形图例 + 算法框图）
                                          │
                                          ▼
      ⑤ 写直白易懂的 Markdown ◄── ③④ 裁剪/提取图例 + 拼图总览目视复核
                                          │
                                          ▼
        ⑥ 校验引用与四边墨迹 ──► ⑦ （可选）打包 ZIP 复验并清理中间文件
```

每一步的判据与操作细节见 [SKILL.md](./SKILL.md)。

## 脚本

| 脚本 | 作用 |
| --- | --- |
| `scripts/extract_and_render.py` | 提取每页文本与 `images/curves/rects/lines` 计数，整页渲染；`--diagnose-deco` 诊断页眉/页脚固定角标，输出可直接填入配置的 bbox 列表 |
| `scripts/crop_figures.py` | 配置驱动裁剪：`auto` 确定性零截断 bbox、`bbox` 精确框 + `masks` 局部遮盖、`trim`/`pad` 背景感知自动裁边、`embedded` 底层原生高清位图提取、`grid` 多子图网格拼接；单项出错跳过、不中断整批 |
| `scripts/check_figures.py` | 网格拼图总览（`--dir` / `--contact-sheet`）、引用与分目录孤儿图片校验（`--strict-orphans`）、四边墨迹检测（`--edges`）、逐行/逐列墨迹扫描（`--ink`/`--col`）与可选 `--zip` |
| `scripts/package_notes.py` | 将 Markdown 笔记与配图按相对路径打包为 ZIP，校验路径安全且不覆盖输入文件，并自动解压到临时目录复验 |

## 裁剪配置

`figures.json` 为数组，每项一张图，完整示例见 [examples/figures.example.json](./examples/figures.example.json)：

```json
[
  {"page": 29, "name": "fig_example_auto", "mode": "auto", "margin": 40,
   "deco": [[17.8, 20.2, 103.4, 60.7], [599.3, 368.4, 697.0, 399.6]]},

  {"page": 11, "name": "fig_example_bbox", "mode": "bbox",
   "box": [388, 148, 652, 368]},

  {"page": 29, "name": "fig_example_mask", "mode": "bbox",
   "box": [58, 206, 650, 386],
   "masks": [
     {"box": [608.5, 366, 650, 386], "fill": "bg"},
     {"box": [601, 382, 608.5, 386], "fill": [0, 112, 192]}
   ]},

  {"page": 15, "name": "fig_alg_example", "mode": "bbox",
   "box": [48, 72, 672, 368], "trim": true, "pad": 12},

  {"page": 37, "name": "fig_alg_example_embedded", "mode": "embedded",
   "trim": true, "pad": 16},

  {"page": 44, "name": "fig_example_grid", "mode": "grid",
   "cols": 2, "order": [1, 2, 0, 3], "min_size": [300, 250], "pad": 24}
]
```

## 适用范围

- 适用：有文本层的课件 PDF（PPT / LaTeX 导出），图例由位图或矢量图形构成。已在多门大学课程课件（编译原理、机器学习等，30~150 页）上验证。
- 不适用：纯扫描件（无文本层，需先 OCR）；图例本身是照片/自然图像（没有"完整边框"的概念）。

## License

[MIT](./LICENSE)
