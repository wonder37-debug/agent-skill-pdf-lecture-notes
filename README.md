# agent-skill-pdf-lecture-notes

把中文 PDF 课件（大学课程讲义/幻灯片）提炼为结构化、直白易懂的中文 Markdown 学习笔记的 Agent Skill（skill 名：`pdf-lecture-notes-zh`），在对应知识点下嵌入完整裁剪的图例与算法流程原图，并支持一键校验与 ZIP 打包交付。也可按 [SKILL.md](./SKILL.md) 的流程纯手工执行。

## 特性

- **算法流程框图优先截原图**：规范伪代码/算法流程（输入 / 过程 / 输出）直接截取课件原图嵌入，避免手写重抄；正文聚焦直观机制解读与易错点。
- **四种图例裁剪模式**：
  - `auto`：图形对象联合 bbox → 文字吸收到不动点 → 截断词校验到零截断；
  - `bbox` + `masks`：整块位图精确裁切与局部角标遮盖；
  - `embedded`：直接提取 PDF 底层原生高清位图并自动去边留白，绕开 PPT 放大批注框或校徽遮挡；
  - `grid`：将同页多张错位迭代子图按指定顺序拼成紧凑的多列网格图。
- **可程序化校验与一键打包**：图片路径与可加载性检查、孤儿文件检查、四边墨迹客观检测（`--edges`）、逐行/逐列墨迹扫描（`--ink`/`--col`）、总览缩略图拼图（`--contact-sheet`），以及 ZIP 打包加解压实测（`--zip`）。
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

# 2) 翻看 _tmp/pages/*.png，按 SKILL.md 第 2 步的标准挑出值得截的图例页与算法框图页

# 3) 编写裁剪配置并批量裁剪（auto / bbox / masks / embedded / grid）
python scripts/crop_figures.py 课件.pdf figures.json -o figures --scale 3

# 4) 交付前校验、生成总览拼图、按需打包 ZIP 并解压验证
python scripts/check_figures.py 笔记.md --edges
python scripts/check_figures.py 笔记.md --contact-sheet _tmp/qa.png
python scripts/check_figures.py 笔记.md --zip 章节名_学习笔记.zip
```

## 工作流

```
① 抽文本 + 图形统计 + 整页渲染 ──► ② 挑图例页（含算法流程框图）
                                          │
                                          ▼
      ⑤ 写直白易懂的 Markdown ◄── ③④ 裁剪/提取图例 + 拼图与目视复核
                                          │
                                          ▼
        ⑥ 校验引用 / 四边墨迹 / 打包 ZIP ──► ⑦ 清理中间文件
```

每一步的判据与操作细节见 [SKILL.md](./SKILL.md)。

## 脚本

| 脚本 | 作用 |
| --- | --- |
| `scripts/extract_and_render.py` | 提取每页文本与 `images/curves/rects/lines` 计数，整页渲染；`--diagnose-deco` 诊断页眉/页脚固定角标，输出可直接填入配置的 bbox 列表 |
| `scripts/crop_figures.py` | 配置驱动裁剪：`auto` 确定性零截断 bbox、`bbox` 精确框 + `masks` 局部遮盖、`embedded` 底层原生高清位图提取、`grid` 多子图网格拼接；单项出错跳过、不中断整批 |
| `scripts/check_figures.py` | 图片路径与可加载性校验、孤儿文件检查、四边墨迹检测（`--edges`）、逐行/逐列墨迹扫描（`--ink`/`--col`）、总览拼图（`--contact-sheet`）与 ZIP 打包解压实测（`--zip`） |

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

  {"page": 37, "name": "fig_alg_example_embedded", "mode": "embedded",
   "trim": true, "pad": 16},

  {"page": 44, "name": "fig_example_grid", "mode": "grid",
   "cols": 2, "order": [1, 2, 0, 3], "min_size": [300, 250], "pad": 24}
]
```

- `mode: "auto"`：图例由矢量线条 + 文字标签绘制时用，脚本执行确定性 bbox 算法。`deco` 用 `--diagnose-deco` 的输出填全，漏填会使裁剪边界扩到页边。
- `mode: "bbox"`：图例是一整块嵌入位图时用（PPT 导出型课件常见），直接给精确框。
- `masks`：裁剪后局部遮盖，用于清除压在图例角上的校徽。`fill: "bg"` 自动取图中出现次数最多的颜色作为背景色（这类课件背景常是 `(242, 242, 242)` 而非纯白）。遮盖框只能落在图例本体之外，否则会啃掉图例边框。
- `mode: "embedded"`：直接提取 PDF 页面底层的原生高清位图并自动去边留白，适合算法框图被上层 PPT 批注框或校徽遮挡的情形。
- `mode: "grid"`：提取同页多张原生子图并按 `order` 顺序拼成紧凑的 `cols` 列网格，适合多轮迭代过程图。

## 适用范围

- 适用：有文本层的课件 PDF（PPT / LaTeX 导出），图例由位图或矢量图形构成。已在多门大学课程课件（编译原理、机器学习等，30~150 页）上验证。
- 不适用：纯扫描件（无文本层，需先 OCR）；图例本身是照片/自然图像（没有"完整边框"的概念）。

## License

[MIT](./LICENSE)
