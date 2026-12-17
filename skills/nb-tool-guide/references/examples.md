# claude plugin validate

## 一、工具说明

**这条 Claude Code 命令能在提交插件前，帮你找出清单里写错的字段和路径。** 你给它一个插件目录，它会在终端报告问题。

以下示例需要先安装 Claude Code。假设当前目录下有 `my-plugin/.claude-plugin/plugin.json`。请把 `my-plugin` 换成实际插件目录名。

## 二、常规用法

### ① 检查刚写好的插件清单

在插件目录的上一级运行以下命令。

```sh
claude plugin validate ./my-plugin
```

**看结果**　终端会报告通过、带警告通过或失败。带警告时，先检查是否有配置被忽略。[【官方示例】清单校验说明](https://code.claude.com/docs/en/plugins/manifest-reference)

---

### ② 提交前要求零警告

团队要求先处理所有警告时，在同一位置加上 `--strict`。

```sh
claude plugin validate ./my-plugin --strict
```

**看结果**　哪怕只有警告，检查也会失败。[【官方示例】严格模式](https://code.claude.com/docs/en/plugins/cli-reference#plugin-validate)

---

## 三、非常规用法

### ① 在打包前单独检查一组 Skill

这条命令会根据目录名选择检查内容。假设当前目录下有一个真实的 `skills` 文件夹，包含待查的 Skill，没有插件或市场清单。

```sh
claude plugin validate ./skills
```

**预期结果**　终端列出校验结果。注意符号链接可能导致跳过或报错，先看警告确认文件是否读到。[【机制推导，未实测】目录识别规则](https://code.claude.com/docs/en/plugins/cli-reference#validate-a-directory)

---

### ② 对照两版插件，找出新增警告

用 `--json` 让修改前后的报告格式一致。需要 Claude Code 2.1.259 或更新版本。在两个插件目录的共同上一级运行，将 `before` 和 `after` 换成实际目录名。

```sh
claude plugin validate ./before --json
claude plugin validate ./after --json
```

**预期结果**　终端依次显示两份 JSON 报告。对照警告内容即可判断哪些是新增的，命令本身不会自动比较。[【机制推导，未实测】JSON 输出说明](https://code.claude.com/docs/en/plugins/cli-reference#plugin-validate)

## 四、它最值得注意的能力边界

| 需求 | 能否实现 | 关键条件 |
| --- | --- | --- |
| 检查插件清单 | ✅ 原生支持 | 指定插件目录或清单文件 |
| 有警告时让检查失败 | ✅ 原生支持 | 加 `--strict` |
| 检查失败时自动阻止提交 | 🟡 需要配合 | 提交流程须按退出码拦截 |
| 校验市场时一并检查外部插件的 Skill 文件 | ❌ 不支持 | 需逐个校验对应插件目录 |
| 确保 Skill 能正确回答追问 | ⚠️ 无法保证 | 需用真实的多轮问题测试 |

**容易混淆**　`--strict` 只改变警告的判定，不会扩大[校验范围](https://code.claude.com/docs/en/plugins/cli-reference#plugin-validate)。

---

**上面是单条 CLI 命令的精简示例。下面是同时带对话 Skill 与底层脚本的工具首次介绍示例（演示如何按主入口组织常规用法、用「去工具名检验」选真实任务，以及如何配图与标注改写来源）。**

# book-to-skill

v2.1.0（开源 MIT，含对话 Skill 与底层提取脚本）

## 一、工具说明

**`book-to-skill` 能把一整本专业书、长文档或专题文件夹，抽成 AI 可以按需反复调用的结构化 Skill，省去每次对话重复投喂原文。**

假设你读完一本产品方法论或系统架构书，以后写方案时总想让 AI 严格按书里的框架和反模式来审查。把书交给它转换一次，以后在新对话里直接调用生成的 Skill 即可。

**它是怎么工作的？**

```text
本地文档 / 文件夹（或远程 MCP 搜书） → 按文本/技术型提取正文 → 抽离框架、原则、技法与反模式 → 写入 ~/.agents/skills/<skill-name>/
```

**最终得到什么？**

```text
~/.agents/skills/<skill-name>/
├── SKILL.md        主入口、触发条件与核心心智模型
├── chapters/       按章拆分的按需参考文件
├── glossary.md     作者原话术语表
├── patterns.md     可复用套路与反模式清单
└── cheatsheet.md   速查卡片
```

| 适合使用 | 不太适合使用 |
| --- | --- |
| 方法论清晰、需要反复拿来审稿或决策的专业书与规范文档 | 只想临时查一句定义或看一遍梗概的一次性阅读 |
| 同一主题攒了多份资料，希望持续并入同一套知识框架 | 纯画册、扫描版无文字图层且不想配 OCR 的文件 |

**前提**　支持 PDF、EPUB、DOCX、Markdown、TXT、HTML、RTF、MOBI/AZW 等本地格式；远程搜书模式需额外配置图书 MCP 服务（如 `libgen-mcp`），默认本地转换无需 MCP。虽然底层带有 Python 提取命令，但日常直接通过 AI 对话调用即可。

## 二、常规用法

### ① 把一本专业书转成可反复调用的审核 Skill

假设你手头有一份 `~/books/pro-git.pdf`，想把它做成平时审查 Git 流程和分支策略的长期 Skill。

> 请用 book-to-skill 转换 `~/books/pro-git.pdf`，按技术类资料处理，重点保留书里的分支管理原则、常见误操作反模式和命令速查，生成到个人跨 Agent Skill 目录。

**得到什么**　在 `~/.agents/skills/<书名-slug>/` 生成完整目录（含 `SKILL.md`、`chapters/`、`glossary.md`、`patterns.md`、`cheatsheet.md`）。生成后可直接这样接着用：

> 调用刚生成的 Pro Git Skill，按书里的分支策略原则审查下面这份发布流程，指出哪一步踩了反模式。

【基于官方能力改写】依据：`book-to-skill/SKILL.md`「Modes of Operation · 1. Full Conversion」与「Step 0 / Step 1.5」

---

### ② 先只抽框架清单审阅，确认值得再生成 Skill

面对一本不熟悉的新书或长报告，不确定里面有没有足够多可复用的方法，可以先要求只做结构提取、不写 Skill 文件。

> 请用 book-to-skill 先对 `~/docs/design-handbook.epub` 只做分析提取（不要生成 Skill 文件），把抽出来的核心框架、原则和反模式列成一份审阅报告给我看。

**得到什么**　在对话中直接返回一份结构化提取报告，不会往 Skill 目录写入文件。看完觉得干货够足，再回复：

> 这份分析报告可以，请直接基于刚才的提取结果生成正式 Skill。

【基于官方能力改写】依据：`book-to-skill/SKILL.md`「Modes of Operation · 2. Analyze Only & 3. Generate from Prior Analysis」

---

### ③ 把后续新读到的同主题文章并进已有 Skill

同一主题后来又添了新论文或笔记时，不需要推倒重来，可以直接增量并入已有 Skill。

> 请把 `~/notes/new-case-study.md` 增量并入我现有的 `pro-git` Skill，只更新受影响的章节参考和术语/模式索引，保留原有结构。

**得到什么**　原有 Skill 目录被增量更新，新内容并入对应章节文件并同步合并索引与术语表。【基于官方能力改写】依据：`book-to-skill/SKILL.md`「Modes of Operation · 4. Update / Fold-in」

---

## 三、非常规用法

### ① 不保存原书文件，通过 MCP 远程搜书并按章边读边转 Skill

当本地没有电子书文件、且宿主已配置图书检索 MCP（如 `libgen-mcp`）时，可以直接让它走远程搜书模式，分章增量合成 Skill，而不在本地落盘整本原始书籍文件。

> 请用 `/book-to-skill search "Pro Git"` 查找目标书籍，确认版本后按章增量提取框架并生成 Skill。

**分工与限制**　MCP 服务负责检索与按章读取文本，`book-to-skill` 负责把章节内容沉淀为统一结构的 Skill；未配置图书 MCP 时会自动停下提示安装或改回本地路径，不会静默失败。【官方示例】依据：`book-to-skill/SKILL.md`「Modes of Operation · 5. Search & Read」与「Step 0」

---

**以上是两类完整介绍示例。下面是独立的追问与对话示例，不追加到首次回答中。**

**问　没懂，加不加 `--strict` 到底差在哪？**

**差在警告会不会让检查失败。** 假设同一份清单只缺 `description`，没有其他问题。默认检查会通过并提示警告，加上 `--strict` 就会失败。[清单校验规则](https://code.claude.com/docs/en/plugins/manifest-reference)

---

**问　那通过了就说明没有 hook 吗？**

**不能这样判断。** 要确认插件有没有配置自动执行的动作，还要查看插件清单的 `hooks` 字段和默认的 `hooks/hooks.json`。[插件清单说明](https://code.claude.com/docs/en/plugins/manifest-reference)

---

**问　怎么让 nb-tool-guide 只讲这一个开关？**

在已启用 `nb-tool-guide` 的对话里，可以直接发这句话。

> 请对比 `claude plugin validate` 加和不加 `--strict` 的结果。用同一个只有警告的插件清单举例，附官方依据。

按 [nb-tool-guide 的追问规则](../SKILL.md#追问与特定问题)，预期会围绕同一个例子解释区别，省去整份插件介绍。【机制推导，未实测】

---

**问　Windows 版 Excel 里，能同时固定表头第一行和左边两列吗？**

**可以。** 在普通视图中选中 `C2`，点「视图 → 冻结窗格 → 冻结窗格」。向下、向右滚动，第一行和 A、B 两列应始终可见。选 `C2` 是因为 Excel 会固定它上方的行和左侧的列。[【机制推导，未实测】微软的冻结窗格说明](https://support.microsoft.com/zh-cn/excel/get-started/freeze-panes-to-lock-rows-and-columns)

---

**问　FFmpeg 能不重新编码视频，还保证从我指定的任意一帧开始吗？**

**无法保证。** 把 `-ss` 放在 `-i` 前并用 `-c copy` 时，许多格式会先定位到目标时间之前，直接复制可能保留多出的片段。若必须从指定画面开始，通常要放宽「不重新编码」这条限制，转码后再核对首帧。[FFmpeg 的 `-ss` 和 `-c` 说明](https://ffmpeg.org/ffmpeg.html#Main-options)
