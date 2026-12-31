# agent-skill-pdf-lecture-notes

把中文或双语 PDF 课件（大学课程讲义、幻灯片、教材章节）提炼为结构化中文 Markdown 学习笔记的 Agent Skill（skill 名：`pdf-lecture-notes-zh`，v1.1.0），高清晰裁剪并嵌入完整图例与形式化算法框原图，并支持一键打包复验为独立 ZIP 归档。也可按 [SKILL.md](./SKILL.md) 的流程纯手工执行。

## 特性

- **双类视觉提取标准**：同时覆盖「图形图例（流程图、控制流图、结构图、曲线图、迭代表等）」与「形式化算法框（Input / Procedure / Output 带框伪代码）」——算法框一律截原图嵌入，不手敲替代、不重复抄写。
- **确定性图例裁剪算法**：图形对象联合 bbox → 文字吸收到不动点 → 截断词校验到零截断；支持整块位图精确框、角标压图局部遮盖（`masks`），以及**背景感知自动裁边**（`trim`，兼容 `#F5F5F5` / `#F2F2F2` 等非纯白底色并补齐统一留白）。
- **拼图总览 + 程序化校验**：一键生成带文件名与尺寸标注的网格拼图总览（`--contact-sheet`），配合图片路径与可加载性检查、孤儿文件检查、四边墨迹检测（`--edges`）及逐行/逐列墨迹扫描。
- **高质量笔记与勘误规范**：通俗易懂的中文改写、原课件公式/笔误勘误标注、章末「重点回顾与易混淆点」+「课后自检清单」。
- **自包含 ZIP 打包复验**：`scripts/package_notes.py` 自动完成打包前校验、打包相对路径归档、解压到临时目录复验三步闭环。
- **依赖极简**：仅 `pdfplumber` + `pypdfium2` + `Pillow` 三个，无需 OCR、numpy 或云端服务。

## 安装

```bash
git clone https://github.com/wonder37-debug/agent-skill-pdf-lecture-notes.git
cd agent-skill-pdf-lecture-notes

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt          # Linux / macOS
# .venv\Scripts\pip install -r requirements.txt    # Windows
```

作为 Agent Skill 使用（Claude Code / WorkBuddy / Gemini 等）：把整个目录放进对应的 skills 目录即可，例如 `~/.claude/skills/pdf-lecture-notes-zh/`。

## 快速开始

```bash
# 1) 提取全文 + 图形统计，渲染所有页面，诊断固定角标（页眉/页脚校徽）
python scripts/extract_and_render.py 课件.pdf -o _tmp --scale 3 --diagnose-deco

# 2) 翻看 _tmp/pages/*.png，按 SKILL.md 第 2 步挑出图例与算法框页

# 3) 编写裁剪配置并批量裁剪（auto = 矢量图例，bbox = 位图/算法框，masks = 局部遮盖，trim = 背景感知裁边）
python scripts/crop_figures.py 课件.pdf figures.json -o figures --scale 3

# 4) 生成拼图总览目视复核
python scripts/check_figures.py --dir figures --contact-sheet _tmp/contact_sheet.png

# 5) 撰写笔记后执行交付前校验
python scripts/check_figures.py 笔记.md --edges
python scripts/check_figures.py 笔记.md --ink figures/fig_a.png --y0 69 --scale 3

# 6) （可选）打包独立 ZIP 并自动解压复验
python scripts/package_notes.py 笔记.md -o 笔记.zip --check-edges
```

## 工作流

```
① 抽文本 + 图形统计 + 整页渲染 ──► ② 挑图例与算法框页
                                          │
                                          ▼
      ⑤ 写中文 Markdown 笔记 ◄── ③④ 裁剪图例 + 拼图总览目视复核
                                          │
                                          ▼
            ⑥ 引用校验 + 四边墨迹检测 ──► ⑦ 可选打包 ZIP 复验 + 清理 _tmp
```

每一步的判据与操作细节见 [SKILL.md](./SKILL.md)。

## 脚本

| 脚本 | 作用 |
| --- | --- |
| `scripts/extract_and_render.py` | 提取每页文本与 `images/curves/rects/lines` 计数，整页渲染；`--diagnose-deco` 诊断页眉/页脚固定角标，输出可直接填入配置的 bbox 列表 |
| `scripts/crop_figures.py` | 配置驱动裁剪：`auto` 确定性 bbox 算法（通栏装饰线剔除、角标护栏、重叠告警），`bbox` 精确框，`masks` 局部遮盖，`trim`/`pad` 背景感知自动裁边；单项出错跳过、不中断整批 |
| `scripts/check_figures.py` | 拼图总览（`--contact-sheet`）、图片路径与可加载性校验、孤儿文件检查（`--strict-orphans`）、四边墨迹检测（`--edges`）、逐行（`--ink`）/逐列（`--col`）墨迹扫描 |
| `scripts/package_notes.py` | 打包前校验 + 生成含相对路径配图的独立 ZIP + 解压到临时目录自动复验 |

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
   "box": [48, 72, 672, 368], "trim": true, "pad": 12}
]
```

- `mode: "auto"`：图例由矢量线条 + 文字标签绘制时用，脚本执行确定性 bbox 算法。`deco` 用 `--diagnose-deco` 的输出填全，漏填会使裁剪边界扩到页边。
- `mode: "bbox"`：图例是一整块嵌入位图或形式化算法框时用，直接给精确框。
- `masks`：裁剪后局部遮盖，用于清除压在图例角上的校徽。`fill: "bg"` 自动取图中出现次数最多的颜色作为背景色（这类课件背景常是 `(242, 242, 242)` 而非纯白）。遮盖框只能落在图例本体之外，否则会啃掉图例边框。
- `trim` / `pad`：可选背景感知自动裁边，自动检测局部背景色（兼容 `#F5F5F5` 等非纯白底色），裁去多余边距并在四周补齐统一留白 `pad` 像素。

## 适用范围

- 适用：有文本层的课件 PDF、幻灯片或教材章节（PPT / LaTeX 导出），图例由位图、矢量图形或形式化算法框构成。已在多门大学课程课件上验证，验证页数跨度 30~150 页。
- 不适用：纯扫描件（无文本层，需先 OCR）；图例本身是照片/自然图像（没有"完整边框"的概念）。

## License

[MIT](./LICENSE)
