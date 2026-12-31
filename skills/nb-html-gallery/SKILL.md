---
name: nb-html-gallery
disable-model-invocation: true
description: 仅限用户明确调用 nb-html-gallery 时使用的单页 HTML 风格库。禁止根据任务内容自动启用。
---

# nb-html-gallery（多风格单页 HTML 风格库与生产工坊）

## 调用条件

仅当用户在当前任务中主动输入 `$nb-html-gallery`、`/nb-html-gallery`，或明确要求“使用 nb-html-gallery”时，才执行下方流程。通用 HTML 需求、风格描述、历史使用记录、引用文本和其他工具的推荐均不构成授权。未明确调用时，不读取样式或样板，不执行本技能。

本 Skill 是单页 HTML 视觉风格库与生产工坊，采用**渐进式加载**：只在本文件维护精简的风格索引表和字体索引表；执行具体任务时，**只按需读取所选风格的 `STYLE.md` 与 `tokens-and-blocks.css`（或所选字体的 `FONT.md` 与 `font.css`）**，绝不一次性读取所有风格或所有样本 HTML，确保未来扩充到几十套风格依然保持低上下文占用。

人类可直接双击浏览本目录下的 [`gallery.html`](./gallery.html)（零外部依赖单页展厅），查看已收录风格、色板、积木、字体搭配与可点击打开的样板。

---

## 风格索引表

| 风格 ID | 名称 | 适用场景 | 目录路径 | 已归档样板 |
|---|---|---|---|---|
| `linear-clean` | Linear 极简工具风 | 机制/方案左右对照、产品界面巡览、流程步骤手册、键值清单、适用性决策卡（默认首选） | `styles/linear-clean/` | `compare-2col.html`、`tour-cards-decide.html` |

> 用户问「看看我收藏了哪些 HTML 版式」时：直接输出上方风格索引表，并附上 `gallery.html` 的本地路径供双击浏览，无需打开所有样本。

## 字体索引表

| 字体 ID | 名称 | 组成（Windows 命中 / macOS 预期） | 字号阶梯 | 目录路径 |
|---|---|---|---|---|
| `sys-sans-mono` | 系统无衬线 + 等宽小标 | 中文微软雅黑/苹方 · 拉丁与数字 Segoe UI/SF Pro · 等宽 JetBrains Mono/SF Mono | 常规网页版 + 大字长图版 | `fonts/sys-sans-mono/` |

> 字体搭配是**独立资产**，可配任意风格：用户指定字体（如「用 sys-sans-mono」）时，按需读 `fonts/<id>/FONT.md` 与 `font.css`，把字体栈和字号阶梯换进该风格 CSS；未指定则沿用风格自带字体栈。

---

## 模式 A｜按风格生产单页 HTML

1. **选定风格**：用户未指定风格或提到「清爽单页 / Linear 风」时默认使用 `linear-clean`；已有多种风格且场景不明确时，先简短确认再开工。
2. **按需读真源**：只读取目标风格的 `styles/<style>/STYLE.md` 与 `styles/<style>/tokens-and-blocks.css`。仅当用户明确指明「参考某个样板结构」时，才额外查看对应单个 `samples/<layout>.html`。若用户指定了字体搭配（`fonts/` 里的 ID），再读 `fonts/<id>/FONT.md` 与 `font.css`，把 `--font-sans` / `--font-mono` 与字号阶梯替换进该风格 CSS；没指定就沿用风格自带字体栈。
3. **按内容选积木（严禁抄旧）**：
   - 根据当前信息结构自由拼装该风格的原子积木，只把本次用到的 CSS 内联进 `<style>`，不塞无用类。
   - **禁止**抄袭 `samples/` 里的旧业务文案、无关栏位（如旧核对日期或无关脚注）。
   - **禁止**硬套不匹配的旧布局（如把线性流程强拆成左右双栏）。
4. **选择输出外壳（二选一）**：

| 场景 | 外壳模式 | 必须遵守的规则 |
|---|---|---|
| **Orca 聊天内联展示**（配合 `orca-chat-visuals`） | **Inline 壳** | 1. 存入 `$env:ORCA_CHAT_SCRATCH_DIR`，每次用新文件名（如 `topic-slug-4a1b.html`，`< 512 KB`）。<br>2. `body { background: transparent; margin: 0; padding: 0; }`；**不加外框、不设 `max-width` / 左右居中留白、不锁 `100vh`**。<br>3. **绝不覆写 `:root`** 宿主主题变量，全部走局部容器语义变量 + 浅色兜底值，自动跟随 Orca 亮/暗主题。<br>4. 若含本地图片，先复制到 `ORCA_CHAT_SCRATCH_DIR` 再用相对路径引用（且含本地图的页面不可加载外链 CDN 库或脚本）。<br>5. 回复中单独成行输出 `::orca-visual{file="文件名.html" title="标题"}`（`file` 仅写裸文件名）。 |
| **独立文件交付**（发合作伙伴 / 存桌面 / 项目留档） | **Standalone 壳** | 1. 完整 `<!doctype html>` 文档，零外部依赖，双击浏览器即看。<br>2. `body` 浅灰底 `var(--background, #fafafa)`；容器全屏铺满：`width: 100%; max-width: none; margin: 0; padding: 28px 24px 48px;`（该模板本身的设计特征就是全屏，不做 1080px 居中窄栏）。<br>3. 内容超过 4 节且面向深度阅读/交付时，可选左侧吸顶大纲栏（`220px + 1fr`，移动端折叠）。 |

---

## 模式 B｜丢进一个 HTML 收编提取

当用户说「把这个 HTML 风格提取/收进样式库」「收编这个版式」时，按以下 4 步执行：

### 1. 先判输入边界（3 类分流）

| 输入类型 | 处理方式 |
|---|---|
| **① 单文件自包含 HTML**（内联 CSS，零或少量本地图） | 直接从源码精确抽离 Token 映射、配色配方、字号标尺、原子积木与禁用红线。 |
| **② 外链样式 / 构建打包压缩页**（引用外部 `.css`、Tailwind 产物或混淆代码） | 提醒用户补齐关联 CSS/资源或提供可访问 URL/渲染截图；只反推语义 Token 与可读组件骨架，绝不照抄打包垃圾类名。 |
| **③ 强依赖精修图 / 3D / Canvas / 复杂动效页** | 先向用户明确边界：只抽离其**外围排版壳、字体字号、留白与容器规范**，视觉主资产（精修图/Shader/Canvas 渲染逻辑）无法靠纯 CSS 复现。 |

### 2. 判断归属：归入已有风格 vs 新开风格

- 视觉语法（色系策略、描边/阴影原则、字号密度、圆角体系）与已有风格一致 → **归入已有风格**，只补充新样本和增量积木到其 `STYLE.md` 与 `tokens-and-blocks.css`。
- 视觉语法明显独立（如杂志编辑风、暗黑终端风、暖纸简报风） → **新开 `styles/<new-style>/`**，建立 `STYLE.md`、`tokens-and-blocks.css` 和 `samples/`。

### 3. 归档样板与防破图

- **按版式结构命名样本**，绝不按当时业务话题命名（例：`compare-2col.html`、`tour-cards-decide.html`、`pricing-split.html`、`timeline-steps.html`）。
- 检查样本中所有 `<img>` / 媒体引用：把引用的本地文件拷入 `styles/<style>/samples/assets/`，并将路径改为 `./assets/<文件名>`，确保 0 破图、不拷无关冗余图。
- 若原输入只是 HTML 片段（缺 `<!doctype html>`），补上极简独立可双击查看的外壳（保留原有作用域样式和变量兜底，不改变原本观感）。

### 4. 同步更新索引与展厅

- 更新本 `SKILL.md` 的「风格索引表」。
- 更新根目录 [`gallery.html`](./gallery.html)，补齐新风格分组或新样板卡片，并核验所有相对路径链接与图片均真实存在。

---

## 模式 C｜收录字体搭配（fonts/）

当用户说「把这个字体收进来」「收录这套字体」时：

1. **取字体栈**：从源 HTML 抽 `--font-sans` / `--font-mono`；没有源文件就按用户说的字体名组装（系统字体在前，兜底在后）。
2. **实测本机命中**：用 Chrome（Playwright/CDP `CSS.getPlatformFontsForNode`）看中文、拉丁、数字、等宽各自实际命中什么，记「Windows 实测 + macOS 预期」；只写亲测结果。
3. **抽字号标尺**：按元素记字号 / 字重 / 行高 / 字距（标题、正文、说明、价格、编号、小标、脚注…）；同一套字体有多个用途（如常规网页版 / 大字长图版）就分节都收。
4. **建 `fonts/<id>/`**：`FONT.md`（分工、字体栈、字号阶梯、用法、许可）+ `font.css`（字体变量 + 工具类）+ `sample.html`（零外链样张）+ `preview.png`（样张整页截图，1280 宽）。
5. **更新索引与展厅**：`SKILL.md` 字体索引表 + `gallery.html` 新增「字体」分组卡片（真实样张截图 + 打开样张链接）。
6. **字体文件**：微软雅黑 / Segoe UI / 苹方 / SF Pro 等系统字体只登记字体名、不分发；只有开源字体（OFL / Apache，如 JetBrains Mono、Inter）才可按需打包 woff2 到 `fonts/<id>/files/`。

---

## 边界

- 只负责单页 HTML 风格沉淀、样板归档与单页 HTML 生产；不搭建前端工程（React/Vite/Tailwind）、不用于多页整站或复杂交互 Web 应用开发。
- 字体收录只收「字体搭配 + 字号阶梯（+ 可选的开源字体文件）」，不分发微软雅黑 / Segoe UI / 苹方等系统专有字体。
- 本地三端同步复用 `nb-skills-sync`（真源 `~/.agents/skills/nb-html-gallery`，挂载 `~/.claude/skills/nb-html-gallery`）；日常在真源内新增风格或样板会自动穿透到各端，无需手工复制副本。
