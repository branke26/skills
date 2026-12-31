# linear-clean · Linear 极简工具风设计规范

> 定位：面向高信息密度技术文档、机制对照、产品巡览与决策说明的工具系单页视觉（Linear / Raycast / Stripe Docs 气质）。核心目标是 **5 秒扫读、克制冷静、亮/暗主题双兼容、零外部依赖**。

---

## 一、6 条核心设计法则

### 1. 双层语义 Token + 浅色兜底（绝不覆写 `:root`）
不在 `:root` 重定义宿主变量；在局部容器 `.clean-doc` 内把宿主变量映射到内部语义 Token，并全部附带浅色兜底值：

- 文本：`--ink: var(--foreground, #171717)`（主墨，不用纯黑 `#000`）、`--sub: var(--muted-foreground, #6b7280)`（次级灰）
- 表面与描边：`--panel: var(--card, #ffffff)`（卡片白底）、`--soft: var(--muted, #f6f7f9)`（浅灰托盘/胶囊底）、`--line: var(--border, #e5e7eb)`（1px 细线）
- 语义强调色（全页不超过 2–3 种）：`--c1: var(--chart-1, #2563eb)`（主蓝）、`--c2: var(--chart-4, #7c3aed)`（对照紫）、`--ok: var(--chart-2, #16a34a)`（核对/正向绿）

效果：在 Orca 聊天窗自动跟随亮/暗模式丝滑变色；在浏览器单独双击打开呈现干净的浅灰白卡片风。

### 2. `color-mix()` 低浓度轻染配方
全页彩色面积控制在 5% 以内，绝不用高饱和实心色块，所有彩色强调统一用 `color-mix(in srgb, ...)` 混入 `--panel` 或 `--line`：

| 元素 | CSS 配方 | 用途 |
|---|---|---|
| 状态胶囊底 `.pill.*` | `color-mix(in srgb, var(--c1) 9%, var(--panel))` | 极浅染色底，暗色模式下不发脏 |
| 高亮节点底 `.chip.hl` | `color-mix(in srgb, var(--c1) 10%, var(--panel))` | 流程链中轻轻跳出的关键节点 |
| 步骤圆徽章 `.stp .no` | `color-mix(in srgb, var(--c1) 14%, var(--panel))` | 浅染圆底配主色数字 |
| 状态胶囊描边 `.pill.*` | `color-mix(in srgb, var(--c1) 35%, var(--line))` | 柔和彩边，不抢正文焦点 |
| 高亮节点描边 `.chip.hl` | `color-mix(in srgb, var(--c1) 45%, var(--line))` | 比普通白胶囊略清晰的边界 |
| 卡片 2px 顶边条 `.accent-*` | `color-mix(in srgb, var(--c1) 60%, var(--line))` | 左右对照时区分阵营，不动卡片底色 |

### 3. 彻底零阴影（Shadowless）：1px 细线 + 表面灰度阶梯
整页 **0 行 `box-shadow`**。靠两层手段拉开层次：
1. `1px solid var(--line)` 低对比细描边勾勒边界；
2. 表面灰度差：`transparent` / `#fafafa` 页底 → `--panel`（白卡）→ `--soft`（浅灰托盘/标签），决策区用 `--soft` 浅灰大框嵌白色子卡。

### 4. 同心圆角与精密微几何
- 外层卡片：`--r: var(--radius, 12px)`
- 内嵌截图：`--r-in: calc(var(--r) - 4px)`（自动算出 `8px`），配 `background: #0d0d0d` + `1px solid var(--line)` 防止深色截图露白边
- 灰托盘内子卡：`--r-sub: calc(var(--r) - 3px)`（自动算出 `9px`）
- 等宽双栏网格始终给子栏加 `min-width: 0`，防止长路径或代码撑歪布局；键值行使用 `1px dashed var(--line)` 虚线分隔，轻于实线表格。

### 5. 工具级紧缩字号标尺 + “灰字黑重”扫视法

| 层级 | 字号与字重 | 细节 | 作用 |
|---|---|---|---|
| 眉标（Eyebrow） | `11px` / `700` | `letter-spacing: .12em`, `uppercase` | 立住左上角分类锚点 |
| 主标题 `h1` | `20–23px` / `650–700` | `line-height: 1.25`, `letter-spacing: -.01em` | 紧致利落，拒绝营销巨字 |
| 区块标题 `h2` | `16px` / `650–700` | `letter-spacing: -.005em` | 节制递增，靠留白分层 |
| 卡片标题 `h3` | `12.5–15px` / `650` | 可附 `10px` 小 `.tag` | 快速识别卡片职责 |
| 导语 / 正文 | `13.5–14px` / `400` | `line-height: 1.55–1.6` | 信息密度高但不挤 |
| 列表 / 键值 / 图注 | `12–13px` / `400` | `line-height: 1.55–1.62` | 紧凑承接多条细节 |
| 胶囊 / 脚标 | `11–12px` | `white-space: nowrap`（胶囊） | 与正文拉开体量差 |

**“灰字黑重”扫视法**：列表和说明文字默认使用 `--sub` 灰色，只将每条的核心主语或结论词包进 `<b>` 拉回 `--ink`（`font-weight: 600`），让读者顺着黑字 5 秒扫完全页。

> 这套字号标尺的字体搭配已单独收录为 `fonts/sys-sans-mono/`（另有「大字长图版」阶梯）；要换字体或出大字长图时看那里。

### 6. 零外部依赖优先
使用系统无衬线 + 系统等宽字体栈；纯 HTML/CSS 能表达的结构不写 JS、不引入任何 CDN 框架。

### 7. 全屏铺满的容器
这套模板的容器本身是全屏设计：`width: 100%; max-width: none; margin: 0; padding: 28px 24px 44px;`，左右只留 24px 内边距，不做 `1080px` 居中窄栏。

---

## 二、Anti-Slop 严格禁用清单

- **禁止** `box-shadow` 卡片浮起投影（极特殊浮层除外）。
- **禁止** 渐变背景（`linear-gradient` / `radial-gradient`）、黑金配色、毛玻璃（`backdrop-filter`）、霓虹发光边框。
- **禁止** 高饱和实心彩色大按钮、大块彩色 Hero 横幅（Banner）。
- **禁止** 营销感超大字号（`h1 > 28px`）和无意义的 Emoji 刷屏。
- **禁止** `100vh` 锁死页面高度，禁止无理由的悬浮弹跳动效。
- **禁止** 覆写 `:root` 宿主变量。
- **禁止** 抄袭 `samples/` 中的旧业务文案，或把单线内容强行套进左右双栏布局。

---

## 三、7 个原子积木选型指南

实际编写时从 `tokens-and-blocks.css` 按需挑选并内联，只保留本次用到的积木：

| # | 积木名 | 核心类名 | 适用内容 |
|---|---|---|---|
| 1 | **Hero 眉标头** | `.hero` `.eyebrow` `.lede` `.pills` `.pill` | 页面开篇：一句话讲清对象、范围与核对标签 |
| 2 | **双栏对照卡** | `.compare` `.col` `.colhead` `.card.accent-c1/.accent-c2` `.tag` | A vs B 机制对照、两套方案横向拆解 |
| 3 | **自适应图卡网格** | `.card-grid` `.shot-card` `.shot-cap` `.shot-num` | 产品界面巡览、多案例图文卡片展示 |
| 4 | **编号步骤流** | `.steps` `.stp` `.no` `.ttl` `.body` | 有先后顺序的主流程、操作链路、生命周期 |
| 5 | **虚线键值清单** | `.kv-list` `.kv` `code` | 目录结构、参数表、配置项、字段说明 |
| 6 | **灰底托盘决策区** | `.tray` `.tray-grid` `.tray-col` `.tray-steps` | 适合/不适合判断、方案取舍、最小起步步骤 |
| 7 | **轻量流程链与结论条** | `.chip-flow` `.chip` `.arrow` `.takeaway` `.doc-foot` | 共同骨架抽象、左竖线重点结论、事实来源脚标 |

> **独立交付长文档扩展**：Standalone 模式下内容超过 4 节时，可启用 `tokens-and-blocks.css` 里的 `.doc-shell` + `.doc-toc` 左侧吸顶大纲栏（`220px + 1fr`）。

### 常见内容组合配方
- **A vs B 机制/方案对比**：`Hero 眉标头` + `双栏对照卡`（内嵌 `步骤流` / `虚线键值清单`）+ `轻量流程链与结论条` + `核对脚标`
- **产品/界面/案例巡览**：`Hero 眉标头` + `自适应图卡网格` + `灰底托盘决策区` + `核对脚标`
- **流程/手册/复盘报告**：`Hero 眉标头` + `编号步骤流` + `虚线键值清单` + `灰底托盘决策区`（行动清单）+ `核对脚标`

---

## 四、已归档样板（仅作结构参考，不抄文案）

- `samples/compare-2col.html`：双栏对照 + 编号步骤流 + 虚线键值清单 + 共同骨架流程链 + 左竖线结论条 + 核对脚标。
- `samples/tour-cards-decide.html`：2×2 同心圆角图卡网格 + 圆形编号图注 + 灰底托盘双栏决策卡与最小起步步骤。
