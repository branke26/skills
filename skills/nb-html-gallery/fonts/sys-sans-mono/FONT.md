# sys-sans-mono · 系统无衬线 + 等宽小标

> 定位：**零字体文件**的屏幕混排搭配——中文靠系统雅黑/苹方，英文数字走 Segoe UI / SF Pro，编号与小标用 JetBrains Mono。附「常规网页版」和「大字长图版」两套字号阶梯。
> 来源：2026-12-31 从「预见光 MEETLIGHT 价目表」Linear 风页面整理。

---

## 一、三套字体的分工

| 角色 | Windows 命中 | macOS 预期 | 用在哪 |
|---|---|---|---|
| 中文（标题 / 正文） | Microsoft YaHei 微软雅黑 | PingFang SC 苹方 | 标题、正文、交付项名称与说明 |
| 拉丁 / 数字 | Segoe UI（强调数字用 Semibold） | SF Pro（`-apple-system`） | 英文眉标、价格、天数、编号 |
| 等宽小标 | JetBrains Mono | SF Mono | 01 / 02 步骤号、「交付项」小标、微信号、页脚 meta |

**实测（Chrome · Windows 11）**：中文 = Microsoft YaHei；拉丁与数字 = Segoe UI（Regular / Semibold）；等宽 = JetBrains Mono；等宽里的中文小标（如「交付项」）回退到 NSimSun（新宋体）。
本机 `%LOCALAPPDATA%\Microsoft\Windows\Fonts\` 已装 JetBrains Mono、Inter（Inter 排在 Segoe UI 之后，只作后备，未命中）。

## 二、字体栈（原样照抄）

```css
--font-sans: -apple-system, BlinkMacSystemFont, "Segoe UI", "Inter", "PingFang SC", "Microsoft YaHei", sans-serif;
--font-mono: ui-monospace, SFMono-Regular, "SF Mono", "JetBrains Mono", Menlo, Consolas, "Liberation Mono", monospace;
```

完整变量与工具类见本目录 [`font.css`](./font.css)；可看的样张见 [`sample.html`](./sample.html)。

## 三、字号阶梯 · A 常规网页版（linear-clean 默认）

| 层级 | 字号 / 字重 | 细节 |
|---|---|---|
| 眉标 eyebrow | 11px / 700 | `letter-spacing: .12em`，大写 |
| 主标题 h1 | 20–23px / 650–700 | 行高 1.25，`letter-spacing: -.01em` |
| 区块标题 h2 | 16px / 650–700 | `letter-spacing: -.005em` |
| 卡片标题 h3 | 12.5–15px / 650 | 可配 10px 小标签 |
| 导语 / 正文 | 13.5–14px / 400 | 行高 1.55–1.6 |
| 列表 / 键值 / 图注 | 12–13px / 400 | 行高 1.55–1.62 |
| 胶囊 / 脚标 | 11–12px | 大写小字距，或等宽 |

## 四、字号阶梯 · B 大字长图版

用途：**网页 1440 宽整页截图，手机按屏宽看也清楚**（在 390pt 手机屏上，36–42px 的说明文字约相当于 10–11.5pt）。

| 元素 | 字号 | 字重 / 细节 |
|---|---|---|
| 主标题「价目表」 | 132px（`clamp(72px, 9.2vw, 132px)`） | 600，行高 1.08，字距 -.02em |
| 品牌眉标 | 34px | 600，字距 .14em |
| 页面导语 | 44px | 400，行高 1.5，max-width 26em，balance 换行 |
| 速览条 标签 / 数值 | 28px / 54px | 数值 600 + tabular-nums；「按件计价」40px |
| 区块标题 h2 | 40px | 600 |
| 档位标签（pill） | 30px | 600 |
| 档位价格 | 数字 104px / ¥ 46px | 数字 600 + tabular-nums，¥ 用主色 |
| 档位适用说明 | 36px | 400，行高 1.55 |
| 引句（左竖线） | 34px | 400，左侧强调线 4px |
| 列表小标「交付项」 | 26px | 等宽，字距 .14em |
| 交付项名称 | 42px | 600，行高 56px |
| 交付项说明 | 36px | 400，行高 1.5，次级灰 |
| 加项 名称 / 价格 / 单位 | 36px / 44px / 25px | 价格数字 600 + tabular-nums |
| 加项 说明 / 底注 | 29px / 32px | |
| 流程 编号方块 / 文字 | 70px · 26px / 37px | 编号等宽，行高 1.45 |
| 联系 标签 / 微信号 | 28px / 80px | 微信号等宽 |
| 二维码占位 方块 / 标签 | 200px / 28px | |
| 收尾句 / 页脚 meta | 46px / 28px | 收尾句 500，等宽 meta |

**版面配合**（大字版好不好看，靠这几个数）：页边 28px（顶部区域左侧再多 14px）、栏距 26px、卡片圆角 24px、并排卡片与面板 **等高对齐**（grid `align-items: stretch`）、行高压在 1.45–1.55（字大了行距别跟着放大）。

## 五、用法规则

- 中文只用 **400 / 600** 两档，标题 600 就够，不用 700+。
- 数字一律 `font-variant-numeric: tabular-nums`；价格里的 ¥ 用主色小号（0.36–0.72em）。
- 大标题字距 **-.01 ~ -.02em**；大写小标 **.12–.24em**。
- 说明文字靠颜色拉开层次（60–75% 灰），正文用 400 灰，名称用 600 白/墨。
- 等宽只给编号、小标、微信号、slug，不整段等宽；等宽里的中文会落到系统宋体（NSimSun），要么接受要么改回 sans。
- 断行保护：像「第一版图」「封装完毕」这种词用 `.nw { white-space: nowrap }` 包住，避免被拆成两行。

## 六、许可与字体文件

- **Microsoft YaHei（微软雅黑）/ Segoe UI**：微软系统字体，只能靠系统命中，**不打包、不分发**。
- **PingFang SC / SF Pro / SF Mono**：Apple 系统字体，同上。
- **JetBrains Mono**：SIL OFL 1.1，可打包（本机在 `%LOCALAPPDATA%\Microsoft\Windows\Fonts\JetBrainsMono.ttf`）。
- **Inter**：SIL OFL 1.1，可打包（本机同样已装）。
- 需要跨系统 100% 一致时：只把 JetBrains Mono 的 woff2 放进 `fonts/sys-sans-mono/files/` 用 `@font-face` 引用；本包目前不带字体文件，0 KB。

## 七、出处

- 大字长图版：预见光价目表 · Linear 风网页长图（2026-12-31 定稿：132 / 104 / 44 / 42 / 36 阶梯、两栏等高、左上 42px/76px 留白）。
- 常规网页版：`styles/linear-clean/STYLE.md` 第五节。
