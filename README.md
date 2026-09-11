# agent-skill-pdf-lecture-notes

> 把中文 PDF 课件（大学课程讲义 / 幻灯片）提炼成结构清晰的中文 Markdown 学习笔记，并在**必要处嵌入完整图例**。
>
> 一个给 AI Agent 用的 Agent Skill（skill 名：`pdf-lecture-notes-zh`），也可纯手工按流程执行。

---

## 它解决什么问题

用大模型把课件 PDF"变成笔记"很容易，但两份东西几乎总是做不好：

1. **图例裁剪** —— 截出来的图例被切掉一半标题、半根箭头、断掉的边框，或者混进页脚校徽、页面正文的半行字；
2. **知识点归纳** —— 只是把 PPT 文字重新排一遍，重点难点没有注解，复习时还得回去翻原课件。

这个 Skill 把这两件事的**判据和算法都写死了**：什么时候该截、边界怎么定、裁完怎么验证、笔记该长成什么结构。

## 特点

- **零截断的裁剪算法**：图形对象联合 bbox → 文字吸收到不动点 → 截断词校验到零截断，并有针对"整块位图型图例"和"固定角标压住图例"的专门处理路径。
- **有完整性证明**：`check_figures.py` 校验路径 + PIL 可加载性 + 逐行/逐列墨迹扫描，能程序化确认"没有裁到下方的正文"。
- **只截真图**：明确列出不该截的情形（纯文字页、与正文重复的内容、目录页），以及"同一张图在多页重复出现时只截一次"。
- **结构化的笔记模板**：固定要求「重点回顾与易混淆点」+「课后自检清单」，让笔记能直接拿来复习自测。
- **依赖极简**：`pdfplumber` + `pypdfium2` + `Pillow`，仅此三个，无需 OCR、无需 numpy、无需云端服务。

## 安装

```bash
git clone https://github.com/wonder37-debug/agent-skill-pdf-lecture-notes.git
cd agent-skill-pdf-lecture-notes

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt          # Linux / macOS
# .venv\Scripts\pip install -r requirements.txt    # Windows
```

作为 Agent Skill 使用（WorkBuddy / Claude Code 等）：把整个目录放进你的 skills 目录即可，例如 `~/.workbuddy/skills/pdf-lecture-notes-zh/`。

## 快速开始

```bash
# 1) 提取全文 + 图形统计，渲染所有页面，并自动诊断固定角标（校徽/页眉）
python scripts/extract_and_render.py 课件.pdf -o _tmp --scale 3 --diagnose-deco

# 2) 翻看 _tmp/pages/*.png，按 SKILL.md 第 3 步的判据挑出值得截的图例页

# 3) 写裁剪配置，批量裁剪（auto = 矢量图例；bbox = 整块位图；masks = 局部遮盖）
python scripts/crop_figures.py 课件.pdf figures.json -o figures --scale 3

# 4) 交付前校验
python scripts/check_figures.py 笔记.md
python scripts/check_figures.py 笔记.md --ink figures/fig_a.png --y0 69 --scale 3
```

`figures.json` 示例（完整版见 [`examples/figures.example.json`](./examples/figures.example.json)）：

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
   ]}
]
```

- `mode: "auto"` —— 图例由矢量线条 + 文字标签绘制时用（脚本实现 SKILL.md 的确定性 bbox 算法，含通栏装饰线剔除与角标护栏）。`deco` 字段务必用 `--diagnose-deco` 的输出填全。
- `mode: "bbox"` —— 图例是一整块嵌入位图时用（PPT 导出型课件多为这种）。给出精确框即可。
- `masks` —— 裁完再局部遮盖，用来清掉压在图例角上的校徽：`fill: "bg"` 会自动取图中出现次数最多的颜色作为页面背景色（这类课件背景常是 `(242,242,242)` 而非纯白）。**遮盖框只能落在图例本体之外**，否则会把图例啃出缺口。

## 工作流

```
① 抽文本 + 图形统计 ──► ② 整页渲染 ──► ③ 挑图例页（只截真图）
                                              │
                                              ▼
        ⑤ 写 Markdown 笔记 ◄── ④ 裁剪图例（判据分支 + 零截断校验）
                                              │
                                              ▼
                        ⑥ 校验图片路径与完整性 ──► ⑦ 清理中间文件
```

每一步的判据、代码和踩坑对策都在 [`SKILL.md`](./SKILL.md) 里。

## 脚本

| 脚本 | 作用 |
| --- | --- |
| `scripts/extract_and_render.py` | 步骤 1+2：提取每页文本与 `images/curves/rects/lines` 计数，整页渲染；`--diagnose-deco` 自动诊断页眉/页脚固定角标 |
| `scripts/crop_figures.py` | 步骤 4：配置驱动裁剪。`auto` 用确定性 bbox 算法（含通栏装饰线剔除、角标护栏、重叠告警），`bbox` 用精确框，支持 `masks` 局部遮盖 |
| `scripts/check_figures.py` | 步骤 6：图片路径 / 可加载性校验、孤儿文件检查、逐行（`--ink`）与逐列（`--col`）墨迹扫描 |

## 关于图例完整性

这是本项目最在意的一件事。取 SKILL.md 里的两条真实教训：

- **图例底部与下方图注重叠 1.6pt**：某页图例图片的 bbox 下界比图注文字的 `top` 还低 1.6pt，直接按 bbox 裁会带出半个字。用逐行墨迹扫描定位到"图例墨迹止于 330.3pt、图注起于 339.4pt"，取 332pt 后干净且完整。
- **校徽压住流程图右下角**：某页流程图右下角被学校校徽压住。整体裁窄会切掉图例另一侧的独立图元，于是改为局部遮盖——采样页面背景色覆盖校徽区，压在彩色方框边框上的部分改用该边框色补齐。遮盖后复扫一遍，确认剩余深色像素属于图例本身（箭头笔尖）。

## 适用与限制

- ✅ 适合：有文本层的课件 PDF（PPT/LaTeX 导出），图例由位图或矢量图形构成。
- ❌ 不适合：纯扫描件（无文本层，需先 OCR）；图例本身就是照片/自然图像（没有"完整边框"的概念）。

## 已验证范围

已在多门大学课程的课件上跑通：编译原理、数据管理基础、操作系统、计算机网络、机器学习等，页数跨度 30~150 页。代表性产出：编译原理某章 37 页课件 → 22 节笔记 + 17 张图例；机器学习某章 33 页课件 → 6 张图例（公式密集，整块位图型图例）。

## License

[MIT](./LICENSE)
