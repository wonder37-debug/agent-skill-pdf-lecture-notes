---
name: pdf-lecture-notes-zh
description: 把中文 PDF 课件（大学课程讲义/幻灯片）提炼为结构化中文 Markdown 学习笔记，并在必要处嵌入完整图例。触发词：课件笔记、学习笔记、PDF 转 Markdown、提炼课件、讲义整理、章节笔记。
version: 1.0.0
license: MIT
agent_created: true
---

# 中文 PDF 课件 → Markdown 学习笔记

把课程 PDF 课件转化为结构清晰、可直接复习的中文 Markdown 笔记，并嵌入图例辅助理解重难点。

## 适用场景

- 用户给出课件 PDF，要求"提炼笔记 / 导出 Markdown / 做学习笔记"
- 用户要求嵌入图例（流程图、结构图、示意图）

## 前提与限制

| 前提 | 说明 |
| --- | --- |
| PDF 有**文本层** | 本工作流依赖 `pdfplumber.extract_text()`。纯扫描件（无文本层）需先 OCR，不适用本流程 |
| 图例由**图形对象**构成 | 位图（images）或矢量（curves/lines/rects）均可；两者处理路径不同，见第 4 步"情形 A/B" |
| 需要能读取页面尺寸 | 不同课件页面尺寸不同（常见 960×540、720×405、1280×720），脚本从文件动态读取，不要硬编码 |

## 环境准备

```bash
python3 -m venv .venv

# Linux / macOS
.venv/bin/pip install -r requirements.txt
# Windows (PowerShell) —— 注意 Windows 下解释器在 Scripts/，不是 bin/
# .venv\Scripts\pip install -r requirements.txt
```

依赖仅三个（**不需要 numpy**，逐行/逐列像素统计用 PIL 的 `histogram()` 即可）：

```
pdfplumber   # 文本 + 图形对象坐标
pypdfium2    # 整页渲染
Pillow       # 裁剪与像素统计
```

## 工作流

### 第 1 步：文本提取 + 图形页识别

一次性提取全部文本，同时统计每页的 `images / curves / rects / lines` 数量——图形对象多的页大概率含图例。

```python
import pdfplumber, sys
sys.stdout.reconfigure(encoding='utf-8')
with pdfplumber.open('input.pdf') as pdf:
    for i, page in enumerate(pdf.pages):
        print(f'### PAGE {i+1}')
        print(page.extract_text() or '')
        print(f'--[images]-- {len(page.images)} --[curves]-- {len(page.curves)} '
              f'--[rects]-- {len(page.rects)} --[lines]-- {len(page.lines)}')
```

> 输出到临时文件（如 `_tmp/text_raw.txt`），再整体阅读。注意：ppt 类课件的文本抽取顺序常常错乱（标题与正文穿插），需结合渲染图判断真实版面。

一键脚本（步骤 1+2，**强烈建议带上 `--diagnose-deco`**）：

```bash
python scripts/extract_and_render.py 课件.pdf -o _tmp --scale 3 --diagnose-deco
```

`--diagnose-deco` 会输出"在多数页面上重复出现在相同坐标"的图形对象——也就是页眉校名、页脚校徽这类**固定角标**，并直接给出一行可粘进裁剪配置的 bbox 列表：

```
[诊断] 共 33 页；出现在 ≥16 页且坐标固定的图形对象（疑似固定角标）：
       出现   33 页  bbox=(0.0, 0.0, 720.0, 404.9)  尺寸 720x405  ← 已被面积/通栏规则自动排除
       出现   32 页  bbox=(599.3, 368.4, 697.0, 399.6)  尺寸 98x31
       出现   32 页  bbox=(17.8, 20.2, 103.4, 60.7)  尺寸 86x40
       -> 必须填进 figures.json 各项 "deco" 字段的是：
          [[599.3, 368.4, 697.0, 399.6], [17.8, 20.2, 103.4, 60.7]]
```

> ⚠️ **这一步最容易漏，代价很大**：PPT 型课件通常有**两个**固定角标（页眉校名 + 页脚校徽）。只填一个，或者干脆不填，裁剪框会被一路拉到页边，整张图作废。

### 第 2 步：渲染全部页面

`scale=3` 渲染，保证裁剪后仍清晰。

```python
import pypdfium2 as pdfium
pdf = pdfium.PdfDocument('input.pdf')
for i in range(len(pdf)):
    pdf[i].render(scale=3).to_pil().save(f'_tmp/pages/p{i+1:02d}.png')
```

### 第 3 步：挑选图例页（判断标准）

**只截真图**，以下情况不截图：

- 纯文字页（哪怕是带项目符号的要点罗列）
- 与正文文字完全重复的内容
- 课件的目录页 / 章节分隔页 / 参考文献页（除非有图）

**值得截的**：流程图、结构图、语法树、状态机、时序图、架构图、示意图、带标注的代码对比图、表格化的映射关系图。

> **同一张图在多页重复出现时只截一次**（例如同一组"分类 vs 回归"示意图在"基本形式"页和"线性模型做分类"页各出现一次）。

### 第 4 步：裁剪图例（**最关键，务必遵守**）

> **核心原则：宁可截大，不可截破。**
> 图例必须展示**完整内容**。裁剪边界卡得太紧导致文字标题、箭头、边框、图注被切掉，是最常见的返工原因。

**禁止使用手工比例坐标下刀**。先用下面两条判据区分"情形 A / 情形 B"，再选对应算法。

**判据**：打开该页 `page.images`，看有没有**面积占比 >10% 的单张大图**（PPT 导出型课件典型 15%~40%）。
- **有** → 大概率是**情形 B（整块嵌入位图）**，直接取它的 bbox；
- **没有**，图形由一堆小对象组成 → **情形 A（矢量线条 + 文字标签绘制）**，用联合 bbox 算法。

#### 情形 A：图例由矢量线条/文字标签绘制

**确定性 bbox 算法**：

1. **种子 bbox = 全部图形对象的联合**，不是只有 images！课件里的树/自动机/流程图常常是**矢量线条（curves/lines/rects）+ 文字标签**绘制的，只看 images 必然切掉大半。
   - images / curves / lines / rects 全部纳入
   - **排除装饰性角标 logo**（每页固定位置，用 `--diagnose-deco` 自动诊断，别手工猜）
   - **排除面积 >70% 页面的大背景框**（否则种子框变成整页）
   - **排除"通栏装饰线"**：一维极薄（≤8pt）且另一维横跨 >60% 页面的对象，如**标题下划线、页脚色带**。这类对象面积接近 0，**不会被面积阈值挡掉**，一旦并入种子框会把裁剪框拉到接近整页。
     > 这是实测踩到的坑：某页唯有标题下划线一条横线混入，`auto` 结果变成 `(0, 0, 706, 405)` —— 几乎整页。所以"装饰线无害"的说法是**错的**，必须在并集之前剔除。
2. **迭代吸收相邻文字**：与当前 bbox 膨胀 6pt 相交的 word 全部并入，循环到不动点（图例旁注、轴标、箭头文字都在这一步保住）。
3. **外扩 30~40pt 缓冲**，clamp 到页面边界，**但被通栏装饰线与角标挡住**：
   - 通栏装饰线：位于图例上/下/左/右的横线或竖线，把该侧边界压到线的近侧边缘，避免把页脚色带带进来；
   - 角标护栏：**把角标排除出种子框，并不能阻止它落进最终的裁剪范围**——它与图例不重叠时，还要拿它压住外扩边界。
   - 若角标**与图例区域重叠**（真的压在图例一角上），外扩无论如何避不开，脚本会打印 `[警告]`，此时改用 `masks` 局部遮盖（见下）。
4. **截断词校验吸收到不动点**：任何 word 与最终裁剪框**相交但不被完全包含** → 并入并外扩 4pt，循环直到零截断。⚠️ 只做一轮吸收不够——扩张边界后会**新切到别的词**。
5. 无图像查看能力时，上述程序化保证（矢量全包含 + 文字零截断）就是完整性证明；能目视时仍应逐张打开复核。
6. **同页多个独立图例 → 分开裁剪保存**，不要合并成一张。

```python
import pypdfium2 as pdfium, pdfplumber

# 每页固定角标（校徽/页脚 logo）——用 extract_and_render.py --diagnose-deco 诊断，
# 通常有**两个**（页眉校名 + 页脚校徽），漏填会把裁剪框拉到页边
DECO = [(17.8, 20.2, 103.4, 60.7), (599.3, 368.4, 697.0, 399.6)]
MARGIN, SCALE = 40, 3

def is_deco(b, tol=4):
    return any(abs(b[0]-a) < tol and abs(b[1]-c) < tol
               and abs(b[2]-d) < tol and abs(b[3]-e) < tol for (a, c, d, e) in DECO)

def is_ruler(b, PW, PH):
    """通栏装饰线：一维极薄、另一维横跨大半页（标题下划线、页脚色带）。"""
    w, h = b[2]-b[0], b[3]-b[1]
    return (h <= 8 and w > 0.6 * PW) or (w <= 8 and h > 0.6 * PH)

def union(a, b): return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
def inflate(b, m): return (b[0]-m, b[1]-m, b[2]+m, b[3]+m)
def intersects(a, b): return not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1])
def contains(o, i): return o[0] <= i[0] and o[1] <= i[1] and o[2] >= i[2] and o[3] >= i[3]

def crop_smart(page, pdf_doc, pno0, out_path, margin=MARGIN, scale=SCALE):
    PW, PH = page.width, page.height          # 动态读取，勿硬编码
    words = [(w['x0'], w['top'], w['x1'], w['bottom']) for w in page.extract_words()]

    boxes, rulers = [], []
    for im in page.images:
        b = (im['x0'], im['top'], im['x1'], im['bottom'])
        if not is_deco(b) and not is_ruler(b, PW, PH):
            boxes.append(b)
    for coll in (page.curves, page.lines, page.rects):
        for o in coll:
            b = (o['x0'], o['top'], o['x1'], o['bottom'])
            if is_deco(b):
                continue
            if is_ruler(b, PW, PH):
                rulers.append(b)              # 不进种子框，留作外扩护栏
                continue
            if (b[2]-b[0]) * (b[3]-b[1]) > 0.7 * PW * PH:
                continue                      # 大背景框
            boxes.append(b)

    bbox = boxes[0]
    for b in boxes[1:]:
        bbox = union(bbox, b)

    changed = True                            # 吸收相邻文字 -> 不动点
    while changed:
        changed = False
        for w in words:
            if intersects(w, inflate(bbox, 6)) and not contains(bbox, w):
                bbox = union(bbox, w); changed = True

    # 外扩，被通栏装饰线 + 不重叠的角标挡住
    x0, y0 = max(0, bbox[0]-margin), max(0, bbox[1]-margin)
    x1, y1 = min(PW, bbox[2]+margin), min(PH, bbox[3]+margin)
    for b in rulers:
        if b[3] <= bbox[1] and b[2]-b[0] > 0.6*PW: y0 = max(y0, b[3])
        if b[1] >= bbox[3] and b[2]-b[0] > 0.6*PW: y1 = min(y1, b[1])
        if b[2] <= bbox[0] and b[3]-b[1] > 0.6*PH: x0 = max(x0, b[2])
        if b[0] >= bbox[2] and b[3]-b[1] > 0.6*PH: x1 = min(x1, b[0])
    for b in DECO:
        if intersects(b, bbox):
            print(f'    [警告] 角标 {b} 与图例区域重叠 -> 需用 masks 手动遮盖')
            continue
        if b[1] >= bbox[3]:   y1 = min(y1, b[1])
        elif b[3] <= bbox[1]: y0 = max(y0, b[3])
        if b[0] >= bbox[2]:   x1 = min(x1, b[0])
        elif b[2] <= bbox[0]: x0 = max(x0, b[2])
    final = (x0, y0, x1, y1)

    while True:                               # 截断词吸收 -> 不动点（零截断保证）
        cut = [w for w in words if intersects(w, final) and not contains(final, w)]
        if not cut:
            break
        for w in cut:
            final = union(final, w)
        final = (max(0, final[0]-4), max(0, final[1]-4),
                 min(PW, final[2]+4), min(PH, final[3]+4))

    img = pdf_doc[pno0].render(scale=scale).to_pil()
    img.crop((int(final[0]*scale), int(final[1]*scale),
              int(final[2]*scale), int(final[3]*scale))).save(out_path)
    return final
```

#### 情形 B：图例是**整块嵌入位图**（PPT 导出的 PDF 多为这种）

**优先直接取该图例自身的 image bbox + 2~4pt 内边距**，不要盲目套用"联合 + 40pt 外扩"：

- 40pt 外扩会把**邻近的公式小图**一起框进来，而公式是 image **不是 word**，截断词校验**管不到它**，结果图里出现半个公式；
- 也不要用"整页图形联合"，否则会把页眉装饰线、页脚横幅全并进去。

**整块位图的精确切边**：用 PIL 逐行/逐列统计暗像素，找出图例墨迹的真实起止位置，再与邻近文字/校徽的行区间比对，确定既不截断图例、也不带入邻物的边界。

```python
from PIL import Image

def rowink(path, y0pt, rows=70, scale=3, thresh=200):
    """打印底部 rows 行的暗像素数，用于找图例墨迹的真实下界。"""
    im = Image.open(path).convert('L')
    w, h = im.size
    for r in range(max(0, h-rows), h):
        hist = im.crop((0, r, w, r+1)).histogram()
        print(f'row{r} y≈{y0pt + r/scale:.1f}pt dark={sum(hist[:thresh])}')

def colink(path, x0pt, ytop_px=0, scale=3, thresh=200):
    """按列统计，用于找图例右边界 / 校徽墨迹起始列。"""
    im = Image.open(path).convert('L')
    w, h = im.size
    for c in range(w-1, -1, -1):
        hist = im.crop((c, ytop_px, c+1, h)).histogram()
        d = sum(hist[:thresh])
        if d:
            print(f'col{c} x≈{x0pt + c/scale:.1f}pt dark={d}')
```

**典型用法**：图例墨迹止于 330.3pt，下方图注 word 的 `top` 是 339.4pt → 取 332pt 作为下边界，既完整又不带半个字。

#### 固定角标（校徽/logo）与图例重叠时的处理

课件每页右下/右上常有固定校徽，其 bbox 可能**压住图例的一角**。此时不要整体裁窄（会切掉图例另一侧的独立图元），改为**局部遮盖**：

- 先量出"图例本体右边界"与"校徽墨迹起始列"，确认遮盖区片内**没有图例内容**；
- 用 `image.getpixel()` **采样页面背景色**（这类课件常是 `(242, 242, 242)` 而非纯白），用背景色 fill；
- 若校徽压在彩色方框的**边框**上，用**该框的边框色**补一小块，视觉上自然融合（比留白缺口或紫色残斑好）；
- 遮盖后**复扫一遍**该区域，剩余的深色像素要能确认属于图例本身（如箭头笔尖），否则继续修。

> ⚠️ **遮盖矩形绝不能压进图例本体**。踩过的坑：把遮盖框从"图例右边界"直接开到页面右边（`[598, 366, 698, 401]`），结果**把彩色方框右下角啃掉一个缺口**，补色也救不回来。正确做法是**只遮图例本体边界之外的区域**——先用列扫描确认方框右边框的确切列（如 607.0~608.0pt）、校徽墨迹的起始列（如 608.3pt），遮盖从 **608.5pt 起**，边框完好无损。

```python
from PIL import Image, ImageDraw
img = Image.open(f'{out}/fig_xxx.png').convert('RGB')
# 用"出现次数最多的颜色"当背景色，比采样某个像素稳（图例可能贴到角落）
colors = img.getcolors(maxcolors=1 << 24)
bg = max(colors, key=lambda t: t[0])[1] if colors else img.getpixel((2, 2))
d = ImageDraw.Draw(img)
d.rectangle([xa, ya, xb, yb], fill=bg)                        # 只遮图例本体之外
d.rectangle([xa2, ya2, xb2, yb2], fill=(0, 112, 192))         # 按需：补彩框边框色
img.save(f'{out}/fig_xxx.png')
```

批量裁剪可用配置驱动脚本：

```bash
python scripts/crop_figures.py 课件.pdf figures.json -o figures --scale 3
```

`figures.json` 三种模式：

```json
[
  {"page": 3,  "name": "fig_a", "mode": "bbox", "box": [173, 68, 524, 221]},
  {"page": 19, "name": "fig_b", "mode": "auto", "margin": 40,
   "deco": [[17.8, 20.2, 103.4, 60.7], [599.3, 368.4, 697.0, 399.6]]},
  {"page": 29, "name": "fig_c", "mode": "bbox", "box": [58, 206, 650, 386],
   "masks": [
     {"box": [608.5, 366, 650, 386],   "fill": "bg"},
     {"box": [601, 382, 608.5, 386],   "fill": [0, 112, 192]}
   ]}
]
```

- `mode: "auto"` → 情形 A（矢量联合 bbox 算法）。**`deco` 必须填全**，用 `--diagnose-deco` 的输出即可。
- `mode: "bbox"` → 情形 B（直接给定精确框）
- `masks[].fill` → `"bg"` 表示取图中出现次数最多的颜色作为页面背景色，也可给 `[r, g, b]`

**命名**：`figures/fig_<语义名>.png`，用英文小写下划线，名字要能体现图例内容。

### 第 5 步：撰写 Markdown 笔记

结构与风格要求：

- **一级标题**：`课程名 · 第X章 章节名 · 学习笔记`
- 开头用 `>` 引用块注明来源与笔记定位；附**目录**（锚点链接）
- **标题层级合理**，章节编号清晰
- **优先引用课件原文**（中文）概括，不要擅自改写术语
- **重点/难点加粗**，并附加解释与注解（用 `>` 引用块做"难点提示 / 注"）
- **善用表格**做对比归纳
- **图例放在对应知识点正下方**，配 `![说明](figures/xxx.png)`、**相对路径**
- 章末附「**重点回顾与易混淆点**」+「**课后自检清单**」（`- [ ]` 形式）

### 第 6 步：校验图片路径

交付前必须跑校验，确认 0 缺失：

```python
import os, re
md = open('笔记.md', encoding='utf-8').read()
refs = re.findall(r'!\[[^\]]*\]\((figures/[^)]+)\)', md)
missing = [r for r in refs if not os.path.exists(r)]
print(f'{len(refs)} refs, missing: {len(missing)}', missing)
```

一键脚本（路径校验 + PIL 可加载性 + 未被引用文件检查）：

```bash
python scripts/check_figures.py 笔记.md          # 默认匹配 ./figures/ 与 figures/
python scripts/check_figures.py 笔记.md --ink 图例.png --y0 0 --scale 3
```

**若当前模型/工具链能用 Read 类工具查看图片**（能看图时务必用满这一能力，成本远低于返工）：

- 先看整页渲染图（`_tmp/pages/pXX.png`）筛图例、判断图例与邻近文字的真实版面关系；
- 再看 **每一张**裁剪结果，逐张确认：四周无半个字、无断掉的边框/箭头、无混入的校徽或正文残片；
- 发现问题立刻按"情形 B"重裁或遮盖，**不要将就交付**。
- 顺带用这一能力确认公式：本类课件公式多为图片，纯文本抽取常丢失或乱序（如 `∑` 结构散架、下标错位），**关键公式必须看渲染页核准再落笔**。

### 第 7 步：清理中间文件

删除 `_tmp/` 等全部中间产物，**只保留最终 Markdown + `figures/`**。

注意：**不要删用户的历史产出**（如旧版笔记 PDF）或原始课件，那些不是临时文件。

## 常见坑

| 坑 | 对策 |
|----|------|
| 裁剪过紧导致内容截断 | 确定性 bbox 算法 + 30~40pt 缓冲 + 截断词吸收到不动点（本 skill 的**第一红线**） |
| 只按 images bbox 裁剪，矢量图被切掉大半 | 种子框必须纳入 curves/lines/rects——课件树图/自动机常为矢量绘制 |
| **通栏标题装饰线混入种子框，裁剪框被拉到接近整页** | 装饰线面积接近 0，面积阈值挡不住。必须单独判"一维 ≤8pt 且另一维 >60% 页面"并剔除；外扩时还要拿它当护栏（**实测教训**：某页因此得到 `(0,0,706,405)`） |
| **只填了一个固定角标（漏掉页眉校名或页脚校徽）** | 跑 `--diagnose-deco` 自动诊断；PPT 型课件通常有**两个**角标，漏填会把裁剪框拉到页边 |
| **以为"把角标排除出种子框"就万事大吉** | 排除种子框 ≠ 不会出现在最终裁剪范围内。与图例**不重叠**的角标要压住外扩边界；**重叠**的必须用 `masks` 遮盖 |
| **遮盖矩形压进图例本体，把彩色方框啃掉一个缺口** | 遮盖只能从"图例本体边界之外"起笔：先列扫描量出方框右边框列（如 607~608pt）与校徽墨迹起始列（如 608.3pt），从 608.5pt 起遮 |
| 整块位图型图例套用"联合+40pt 外扩"，把邻近公式小图截半个进来 | 见"情形 B"：直接取该图例自身 image bbox；公式是 image，截断词校验抓不到 |
| 图例底部与下方正文/图注重叠 1~2pt，裁出半个字 | 用逐行像素统计找图例墨迹真实下界，与正文 word 的 `top` 比对后定边界 |
| 固定校徽压住图例一角 | 局部遮盖：用"出现次数最多的颜色"当背景色 + 压住彩框边框时改用边框色；遮盖区必须确认无图例内容 |
| 修复只做一轮吸收，扩张后又切到新词 | 吸收必须循环到不动点，直到零截断 |
| ppt 文本抽取顺序错乱 | 结合渲染图判断真实阅读顺序 |
| 公式文字抽取丢失/下标错位 | 公式多为图片；**必须看渲染页核准公式原形**再写入笔记 |
| 截了纯文字页 | 严格执行第 3 步的"只截真图"标准 |
| 图例与正文重复 | 图能表达文字无法表达的结构时才截；同一张图在多页重复出现时只截一次 |
| 图片路径用了绝对路径 | 用 `figures/xxx.png` 相对路径，便于笔记整体移动 |
| 忘了清理 `_tmp/` | 第 7 步强制检查 |
| 页面尺寸硬编码 | 用 `page.width / page.height` 动态读取（960×540、720×405、1280×720 都可能遇到） |

## 验证过的适用范围

已在多门大学课程的课件上跑通：编译原理、数据管理基础、操作系统、计算机网络、机器学习等，页数跨度 30~150 页。代表性产出：

- 编译原理某章：37 页课件 → 22 节笔记 + 17 张图例（矢量图型图例为主）
- 机器学习某章：33 页课件 → 6 张图例（整块位图型图例 + 校徽遮盖，公式密集）

## 仓库结构

```
.
├── SKILL.md                    # 本文件：完整工作流（agent 加载此文件即可工作）
├── README.md                   # 面向人的介绍与快速开始
├── requirements.txt            # pdfplumber / pypdfium2 / Pillow
└── scripts/
    ├── extract_and_render.py   # 步骤 1+2：抽文本+图形统计 + 整页渲染
    ├── crop_figures.py         # 步骤 4：配置驱动的图例裁剪（auto/bbox + masks）
    └── check_figures.py        # 步骤 6：图片路径校验 + PIL 可加载性 + 墨迹扫描
```
