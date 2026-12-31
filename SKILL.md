---
name: pdf-lecture-notes-zh
display_name: 中文PDF课件学习笔记
display_name_en: Chinese PDF Lecture Notes
description: 把中文或双语 PDF 课件（大学课程讲义/幻灯片/教材章节）提炼为结构化、直白易懂的中文 Markdown 学习笔记，裁剪并嵌入完整图例与算法流程原图，并支持拼图总览与 ZIP 打包复验。当用户提供课件 PDF 并要求提炼笔记、导出 Markdown、整理讲义、做章节笔记、嵌入图例或打包 ZIP 时使用。
description_zh: 将中文/双语 PDF 课件提炼为结构化 Markdown 学习笔记，自动裁剪并嵌入完整图例与算法原图，支持拼图总览与 ZIP 打包复验。
description_en: Convert Chinese or bilingual PDF lecture slides into structured Markdown study notes with cropped figures, original algorithm-box screenshots, contact-sheet QA, and verified ZIP packaging.
category: writing
version: 1.1.0
author: 汪一航
license: MIT
compatibility: 需要 python3 及 pdfplumber、pypdfium2、Pillow、pypdf（见 requirements.txt）
---

# 中文 PDF 课件 → Markdown 学习笔记

把课程 PDF 课件（幻灯片、讲义、教材章节）转化为结构化、直白易懂、可直接复习的中文 Markdown 笔记；将图形图例与规范算法流程框图裁剪为完整图片，嵌入对应知识点下方，并支持拼图总览、四边墨迹检测与 ZIP 打包复验。

## 适用条件

| 条件 | 说明 |
| --- | --- |
| PDF 有文本层 | 文本提取依赖 `pdfplumber`；纯扫描件需先 OCR，不适用本流程 |
| 图例由图形对象构成 | 位图（images）或矢量（curves/lines/rects）均可，按类型选对应裁剪模式，见第 3 步 |
| 页面尺寸动态读取 | 常见 960×540、720×405、1280×720，用 `page.width/height` 读取，不要硬编码 |

## 环境准备

```bash
python3 -m venv .venv

# Linux / macOS
.venv/bin/pip install -r requirements.txt
# Windows (PowerShell)
# .venv\Scripts\pip install -r requirements.txt
```

依赖共四个：`pdfplumber`（文本与图形对象坐标）、`pypdfium2`（整页渲染）、`Pillow`（裁剪、拼图与像素统计）、`pypdf`（`mode: "embedded"` / `"grid"` 提取 PDF 底层原生高清位图）。不需要 numpy，逐行/逐列像素统计用 PIL 的 `histogram()` 即可。

## 工作流

```
- [ ] 1. 提取文本 + 渲染页面 + 诊断固定角标
- [ ] 2. 挑选图例页（图形图例 + 形式化算法框图）
- [ ] 3. 裁剪图例（figures.json 驱动：auto / bbox / masks / trim / embedded / grid）
- [ ] 4. 生成拼图总览并目视复核
- [ ] 5. 撰写直白易懂的 Markdown 笔记（含课件勘误标注）
- [ ] 6. 校验图片引用与四边墨迹（--edges）
- [ ] 7. （可选）打包 ZIP 并自动解压复验，最后清理中间文件
```

### 第 1 步：提取文本 + 渲染页面

```bash
python scripts/extract_and_render.py 课件.pdf -o _tmp --scale 3 --diagnose-deco
```

产出：

- `_tmp/text_raw.txt`：每页文本 + `images/curves/rects/lines` 计数，计数高的页大概率含图例；
- `_tmp/pages/pNN.png`：整页渲染图（scale=3，保证裁剪后仍清晰）；
- `--diagnose-deco`：找出"在多数页面相同坐标重复出现"的图形对象（页眉校名、页脚校徽这类固定角标），直接输出可粘进 `figures.json` 各项 `deco` 字段的 bbox 列表。

PPT 型课件通常有两个固定角标（页眉 + 页脚），诊断结果要全部填入 `deco`；漏填会使 `auto` 模式的裁剪边界一路扩到页边。

PPT 类课件的文本抽取顺序常常错乱（标题与正文穿插），需结合渲染图判断真实版面。

### 第 2 步：挑选图例页

只截两类视觉内容，其余不截：

1. **形式化算法框 / 伪代码框（硬性优先截原图）**：课件中带边框或上下横线的规范算法流程（含「输入 / 过程 / 输出」或编号步骤，如 `图 10.5 PCA 算法`、`图 13.4 TSVM 算法`、`图 16.12 Sarsa 算法`），**必须直接截取课件原图**嵌入笔记，禁止手敲 Markdown 代码块或纯文本步骤替代。嵌入原图后，正文只补充核心思想、关键步骤直觉、复杂度或适用场景，不要把图里的每一行文字重复抄一遍。
2. **图形化图例**：流程图、结构图、语法树、状态机、时序图、架构图、几何/函数示意图、多轮迭代子图、带标注的代码对比图、表格化的映射关系图。

以下情况不截：

- 纯文字页（包括带项目符号的要点罗列）；
- 与正文文字完全重复的内容；
- 目录页、章节分隔页、参考文献页（除非含图）。

同一张图在多页重复出现时只截一次；同一页有多个独立图例时分开裁剪保存，不要合并成一张（但同一过程的多轮迭代子图可用 `mode: "grid"` 拼成一张紧凑网格图）。

### 第 3 步：裁剪图例

核心原则：**宁可截大，不可截破**。裁剪过紧导致标题、箭头、边框、图注被切掉，是最常见的返工原因。不要用手工比例坐标直接下刀。

先区分图例形态，再选对应模式：

| 场景 | 推荐模式 | 说明 |
| --- | --- | --- |
| 矢量线条 + 文字标签绘制（树、自动机、流程图等） | `auto` | 图形对象联合 bbox + 文字吸收到不动点，零截断 |
| 整块嵌入位图 / 形式化算法框（`page.images` 有面积 >10% 的大图） | `bbox`（可选 `trim: true`） | 直接给精确框，避免外扩误截邻近公式；配合 `trim` 自动识别非纯白底色并补齐统一留白 |
| 角标/校徽压住图例一角 | `bbox` + `masks` | 局部遮盖角标区域，避免裁窄伤及图例本体 |
| 算法框图被 PPT 放大批注框遮挡，或原图被校徽/水印压住 | `embedded` | 用 `pypdf` 直接提取 PDF 底层原生高清位图并自动去边留白，绕开所有上层遮挡 |
| 同页有多张错位排列的迭代子图（如 4 轮迭代过程） | `grid` | 提取同页原生子图并按 `order` 顺序拼成紧凑的 `cols` 列网格 |

编写裁剪配置（完整示例见 [examples/figures.example.json](examples/figures.example.json)），然后执行：

```bash
python scripts/crop_figures.py 课件.pdf figures.json -o figures --scale 3
# 如需全局开启背景感知自动裁边并统一留白：
python scripts/crop_figures.py 课件.pdf figures.json -o figures --scale 3 --trim --pad 12
```

```json
[
  {"page": 19, "name": "fig_b", "mode": "auto", "margin": 40,
   "deco": [[17.8, 20.2, 103.4, 60.7], [599.3, 368.4, 697.0, 399.6]]},
  {"page": 3,  "name": "fig_a", "mode": "bbox", "box": [173, 68, 524, 221]},
  {"page": 29, "name": "fig_c", "mode": "bbox", "box": [58, 206, 650, 386],
   "masks": [
     {"box": [608.5, 366, 650, 386], "fill": "bg"},
     {"box": [601, 382, 608.5, 386], "fill": [0, 112, 192]}
   ]},
  {"page": 15, "name": "fig_alg_1", "mode": "bbox", "box": [48, 72, 672, 368],
   "trim": true, "pad": 12},
  {"page": 37, "name": "fig_alg_raw", "mode": "embedded", "trim": true, "pad": 16},
  {"page": 44, "name": "fig_iter_grid", "mode": "grid", "cols": 2,
   "order": [1, 2, 0, 3], "min_size": [300, 250], "pad": 24}
]
```

#### mode: "auto" 的算法

实现见 `scripts/crop_figures.py` 的 `auto_bbox()`，确定性流程：

1. 种子 bbox = 全部图形对象的联合（images/curves/lines/rects 全部纳入，不只 images——树图、自动机、流程图常由矢量线条 + 文字标签绘制）。并入前排除三类对象：
   - `deco` 中的固定角标；
   - 面积 >70% 页面的大背景框；
   - 通栏装饰线（一维 ≤8pt 且另一维横跨 >60% 页面，如标题下划线、页脚色带）。装饰线面积接近 0，面积阈值挡不住，一旦并入会把裁剪框拉到接近整页，必须在求并集之前剔除。
2. 迭代吸收相邻文字：与 bbox 膨胀 6pt 相交的 word 全部并入，循环到不动点（图例旁注、轴标、箭头文字在这一步保住）。
3. 外扩 30~40pt 缓冲，clamp 到页面边界；通栏装饰线与不重叠的角标作为护栏压住外扩边界（把角标排除出种子框并不能阻止它进入最终裁剪范围）。角标与图例重叠时脚本打印 `[警告]`，改用 `masks` 局部遮盖或 `embedded` 提取底层原图。
4. 截断词吸收到不动点：任何 word 与裁剪框相交但未被完全包含，则并入并外扩 4pt，循环直到零截断。只做一轮不够——扩张边界后可能切到新的词。

#### mode: "bbox"、背景感知裁边（trim）与 masks

- **精确切边**：整块位图不要套用"联合 + 40pt 外扩"（外扩容易带进邻近的公式小图）。用 `--ink` / `--col` 逐行/逐列扫描暗像素找真实边界，再与邻近文字的行区间比对定 `box`。
- **背景感知自动裁边（`trim: true` / `--trim`）**：自动识别局部背景色（兼容 `#F5F5F5` / `#F2F2F2` 等非纯白底色，且自动避开 1~2px 闭合细边框不被误判为背景），裁去多余白边并补齐 `pad` 像素留白，同时将背景色写入 PNG 元数据供 `--edges` 保持一致基准。若裁边前已有前景触边，脚本会打印告警并保留触边方向不补白，防止掩盖裁切缺陷；同时输出 `[trim origin=(x0,y0)]` 方便需要 `--ink`/`--col` 精调时换算真实页坐标（或直接在未裁边图上扫描）。
- **局部遮盖（`masks`）**：固定校徽压住图例一角时，用列扫描确认图例本体边界后在本体外侧起笔遮盖。`fill: "bg"` 取图中主背景色，压在彩色边框上时用 `[r, g, b]` 补色。

#### mode: "embedded" 与 mode: "grid"：提取原生高清位图

PPT 导出为 PDF 时，许多教材原图和算法框图以独立的原生 XObject 位图嵌入在底层，上层再叠加讲课用的放大批注框、红圈或页脚校徽：

- `mode: "embedded"` 直接读取该页底层原生位图（默认过滤掉小图标后取面积最大者，也可用 `image_index` 指定 0 起索引），自动去边留白，彻底消除上层批注遮挡。
- `mode: "grid"` 将同页中满足 `min_size` 的多张原生子图按 `order` 指定的逻辑顺序拼成 `cols` 列网格，适合多轮迭代演进图，避免原页面错位排版和大片留白。

#### 命名

脚本把配置中的 `name` 原样用作文件名。例如 `"name": "fig_alg_pca"` 会生成 `figures/fig_alg_pca.png`。建议用英文小写和下划线，普通图例用 `fig_<语义名>`，算法框图用 `fig_alg_<语义名>`。

### 第 4 步：生成拼图总览并目视复核

在写笔记之前即可直接对输出目录生成带文件名和像素尺寸标注的网格拼图总览，一次目视排查所有图例：

```bash
python scripts/check_figures.py --dir figures --contact-sheet _tmp/contact_sheet.png
```

复核要点：

- 对照 `_tmp/pages/pXX.png` 确认图例与邻近文字的真实版面关系；
- 通过 `_tmp/contact_sheet.png`（必要时逐张打开原图）确认：四周无半个字、无断掉的边框/箭头、无混入的校徽或正文残片、算法步骤行无遮挡；
- 顺带核准公式：课件公式常为嵌入图片，纯文本抽取易丢失或下标错位，关键公式必须对照渲染页确认后再写入笔记；
- 发现问题按 `bbox`/`masks`/`embedded`/`grid` 重裁，不要带问题交付。

### 第 5 步：撰写 Markdown 笔记

内容完整性与语言风格要求：

- **知识点全覆盖、逻辑连贯**：完整覆盖全部章节与重点难点，不因过度精简造成逻辑断层；仅剔除冗余背景和过于冗长的中间代数推演。
- **直白易懂的中文概括**：用自然流畅、通俗准确的中文讲清概念与原理，不必照搬原课件生硬晦涩的句子；保留准确的专业术语（首次出现可附英文/缩写），保留或借用课件中有帮助的实例与直观比喻。
- **算法原图不重复抄写**：形式化算法框直接嵌入原图，下方用简洁中文讲清「核心思想 / 关键步骤直觉 / 复杂度或局限」，不要把图内伪代码逐行重抄一遍。
- **课件勘误标注**：若原课件存在明显笔误（如公式下标/符号写错、术语误写、或不同轮次误贴同一张重复子图），正文直接写出数学/逻辑正确的表述，并用简短的 `> **课件勘误注**：...` 注明原课件页码与差异。

推荐结构模板：

- 一级标题：`课程名 · 第X章 章节名 · 学习笔记`；
- 开头用 `>` 引用块注明来源与笔记定位，附目录（锚点链接）；
- 标题层级合理（`##` / `###`），章节编号清晰；
- 重点、难点加粗，并用 `>` 引用块附加解释与注解（如 `> **理解要点**`、`> **难点提示**`、`> **课件勘误注**`）；
- 善用 Markdown 表格对比方法、公式、优缺点与适用场景；
- 图例放在对应知识点正下方，用相对路径 `![说明](figures/xxx.png)`；
- 章末附「重点回顾与易混淆点」与「课后自检清单」（`- [ ]` 形式）。

### 第 6 步：校验图片引用与四边墨迹

```bash
python scripts/check_figures.py 笔记.md --strict-orphans               # 路径、可加载性与严格孤儿图片校验
python scripts/check_figures.py 笔记.md --edges                        # 四边墨迹检测（推荐，必跑）
python scripts/check_figures.py 笔记.md --contact-sheet _tmp/qa.png    # 按笔记引用顺序生成总览拼图
```

- **默认校验**：解析笔记内所有本地图片引用（含带标题语法 `![alt](path "title")`），逐张用 Pillow `verify()` 检查存在与可读性，并按目录独立检查未被引用的孤儿图片文件（忽略 `.md`/`.zip`/子目录等非图片文件）；加 `--strict-orphans` 在存在孤儿图片时返回非零退出码。
- **`--edges`（客观完整性判据，必跑）**：检查每张图**四边最外 3px 内是否有墨迹**，四边全 0 才算干净。
  > ⚠️ 为什么必须跑：看图工具（Read 等）可能**返回缓存的旧图**——重新裁剪后立刻看图，看到的可能仍是上一版。`--edges` 直接读磁盘像素，不受缓存影响。

墨迹扫描（`bbox` 模式定边界、`masks` 遮盖后复查时使用；建议在未裁边图上扫描，或传入 `crop_figures.py` 打印的 `[trim origin=(x0,y0)]`）：

```bash
python scripts/check_figures.py 笔记.md --ink figures/fig_a.png --y0 69 --scale 3   # 逐行：找图例墨迹下界
python scripts/check_figures.py 笔记.md --col figures/fig_a.png --x0 58 --scale 3   # 逐列：找右边界 / 校徽起始列
```

**用 `--ink` 找上下边界时，要扫出"连续空白行区间"再取边界值**，不要凭肉眼估——正文行之间、图注与正文之间通常都只有 **4~8pt** 的空白带。

### 第 7 步：（可选）打包 ZIP 复验并清理中间文件

需要交付独立压缩包时，使用 `package_notes.py`（或 `check_figures.py 笔记.md --zip <输出.zip>`）：

```bash
python scripts/package_notes.py 笔记.md -o 章节名_学习笔记.zip --check-edges
```

脚本会自动完成三步闭环：
1. 打包前校验所有本地图片引用语法、目录内相对路径约束（拒绝 `../` 越界与绝对路径）、可加载性、孤儿图片及可选 `--check-edges`；
2. 校验输出路径不会覆盖任何输入文件，按相对路径写入 ZIP；
3. 自动解压到临时目录，重新运行严格校验并对每张图片调用 Pillow `load()` 实测像素数据可读。

最后删除 `_tmp/` 等全部中间产物，只保留最终 Markdown、`figures/`（及按需生成的 `.zip`）。不要删除用户的历史产出或原始课件。

## 常见问题

| 问题 | 处理 |
| ---- | ---- |
| 算法流程被手写成纯文本代码块 | 规范算法框图（输入/过程/输出）必须直接截原图嵌入，正文仅补充直觉与要点 |
| 算法框图被 PPT 放大批注框盖住几行 | 改用 `mode: "embedded"` 直接提取 PDF 底层原生高清位图，绕开上层遮挡 |
| 一页里有 4 张错位排列的迭代子图 | 改用 `mode: "grid"` 按 `order` 拼成 2×2 紧凑网格图 |
| 非纯白底色课件（`#F5F5F5`/`#F2F2F2`）白边不整齐 | 开启 `trim: true` / `--trim`，自动识别局部背景色并补齐统一留白 |
| 原课件公式下标打错或贴了重复子图 | 正文直接写正确表述，并用 `> **课件勘误注**` 简要标明原页码与勘误点 |
| 裁剪过紧、内容截断 | 用 `auto` 模式的零截断算法；宁可截大，不可截破 |
| 只按 images bbox 裁，矢量图被切掉大半 | 种子框必须纳入 curves/lines/rects |
| 裁剪框被拉到接近整页 | 通栏装饰线混入种子框；`auto` 模式已自动剔除 |
| 裁剪边界扩到页边、混入校徽/页眉 | `deco` 未填全；重跑 `--diagnose-deco`，通常有两个角标 |
| 外扩把邻近公式小图截进来半个 | 整块位图型图例不要套联合 + 外扩，改用 `bbox` 或 `embedded` 模式 |
| 图例底部与下方正文重叠 1~2pt，裁出半个字 | 用逐行墨迹扫描找图例墨迹真实下界，与正文 word 的 `top` 比对后定边界 |
| 遮盖矩形压进图例本体、啃掉边框 | 遮盖只能从图例本体边界之外起笔，先用列扫描量出确切列 |
| PPT 文本抽取顺序错乱、公式丢失 | 结合渲染图判断版面，关键公式对照渲染页核准 |
| 图片路径用了绝对路径或 `../` 越界路径 | 用 `figures/xxx.png` 目录内相对路径，否则 `package_notes.py` 会拒绝打包 |
| 只靠目视复核、被看图工具的缓存旧图骗了 | 重裁后必须跑 `check_figures.py --edges` 做客观像素检测 |
| 忘了清理 `_tmp/` | 第 7 步强制检查 |

## 仓库结构

```
.
├── SKILL.md                    # 本文件：完整工作流（agent 加载此文件即可工作）
├── README.md                   # 面向人的介绍与快速开始
├── requirements.txt            # pdfplumber / pypdfium2 / Pillow / pypdf
├── examples/
│   └── figures.example.json    # 裁剪配置示例（auto / bbox / masks / trim / embedded / grid）
└── scripts/
    ├── extract_and_render.py   # 第 1 步：抽文本 + 图形统计 + 整页渲染 + 角标诊断
    ├── crop_figures.py         # 第 3 步：配置驱动的图例裁剪（含背景感知裁边、原生提取与网格拼接）
    ├── check_figures.py        # 第 4/6 步：网格拼图总览 + 引用/孤儿校验 + 墨迹扫描
    └── package_notes.py        # 第 7 步（可选）：ZIP 打包与解压复验
```
