---
name: nb-skills-sync
description: >
  维护 skill 双端布局：真源 ~/.agents/skills，挂载 ~/.claude/skills 用 junction 指向真源；
  同时支持全量盘点本机所有 skill（自建 nb-* 与全部第三方，按领域分类呈现与关键词检索），以及将自建 skill 同步发布到 GitHub 公开仓库（带隐私安检、自动生成按领域分组的 README.md 与工作台机读索引 registry.json、维护 CHANGELOG）。
  同时管理项目级布局：<项目>/.agents/skills → <项目>/.claude/skills（项目技能在 Claude Code 里不加载时用它）。
  同时同步自定义斜杠命令（Commands）：真源 ~/.agents/commands/*.md，渲染同步到 Claude Code（~/.claude/commands）、Codex CLI（~/.codex/prompts）、Antigravity CLI（~/.gemini/config/skills/<name>/SKILL.md）。
  用于新建、安装、部署、下载 skill（GitHub / zip / 本机目录），同步 skill，检测或修复两端不一致，迁移修复误建目录，按领域盘点或检索我有哪些 skill，以及把本地 skill 与全量目录同步/发布到 GitHub。
  触发词：加个 skill、创建 skill、安装 skill、部署 skill、装一下这个 skill、下载 skill、从 GitHub 装 skill、挂 junction、skill 同步、两边对一下、两边不一致、reconcile、项目技能不加载、项目里的 skill 看不到、.agents 里的技能没生效、我现在有哪些 skill、盘点 skill、按领域看我的 skill、查一下我有没有做 XX 的 skill、给 skill 分类、同步到 GitHub、把本地 skill 同步到 GitHub、发布 skill、更新 GitHub 技能仓、发新版 skill、同步命令、命令同步、commands 同步、斜杠命令同步。
---

# nb-skills-sync

**布局**：真源唯一可写，挂载侧是 junction。同一套规则管两级。

```
全局  真源: ~/.agents/skills/<name>/
      挂载: ~/.claude/skills/<name>      -> junction 指向真源

项目  真源: <项目>/.agents/skills/<name>/
      挂载: <项目>/.claude/skills/<name> -> junction 指向真源
```

新建目录不会自动桥接，所以需要本 skill。

**Claude Code 只从 `.claude/skills/` 读取项目技能**。项目里 `.agents/skills/` 有一堆技能却调不到，就是缺挂载侧的 junction——这是项目级最常遇到的故障。

## 真源定位（不写死路径）

脚本按以下顺序定位，换人/换盘符无需改代码：

1. `-Scope project` 或 `-Root <项目根目录>`：真源/挂载都落在项目内（优先于环境变量）；
2. 环境变量 `NB_AGENTS_SKILLS_ROOT` / `NB_CLAUDE_SKILLS_ROOT`（仅全局）；
3. 否则从脚本自身真实路径推断：`<真源根>/<skill>/scripts/skills.ps1`，穿透 junction 后取 skill 目录的父目录；
4. 挂载侧默认 `~/.claude/skills`（兼容 `CLAUDE_CONFIG_DIR`）。

## 三种模式

| 意图 | 命令 |
|------|------|
| 新建 skill | `.\scripts\skills.ps1 -Action add -Name <name> [-Init]` |
| 只查看 | `.\scripts\skills.ps1 -Action status` |
| 检测并修复 | `.\scripts\skills.ps1 -Action reconcile [-DryRun] [-Force]` |

### add

先建真源 `~/.agents/skills/<name>/`，再在 `~/.claude/skills/<name>` 建 junction。**绝不在挂载侧直接建真目录。**

### 从外部来源安装（GitHub / zip / 本机目录）

外部来源走同一套落位，**不要直接把文件复制进 `~/.claude/skills`**：

1. 下载或解压到独立空临时目录，检查 `SKILL.md`、脚本和任何外部调用。
2. 把 skill 内容放进真源 `~/.agents/skills/<name>/`。`<name>` 取 `SKILL.md` frontmatter 的 `name`，不是仓库里的目录名。
3. 跑 `skills.ps1 -Action add -Name <name>`。真源已存在时它只补挂载侧 junction，不会覆盖内容。
4. 校验三件事：frontmatter 的 `name`/`description`、`LinkType = Junction`、经 junction 读取的文件 SHA-256 与真源一致。

```powershell
# 下载并检查后，放进真源
New-Item -ItemType Directory -Force "$env:USERPROFILE\.agents\skills\ux-writer" | Out-Null
Copy-Item <临时目录>\SKILL.md, <临时目录>\README.md "$env:USERPROFILE\.agents\skills\ux-writer\"

# 只补挂载侧 junction；已是 junction 会跳过
.\scripts\skills.ps1 -Action add -Name ux-writer
```

### reconcile

| 类型 | 现象 | 动作 |
|------|------|------|
| A | 挂载侧真目录、真源缺 | 自动迁移到真源并转 junction |
| B | 真源有、挂载侧缺 | 自动补 junction |
| C | 死链 | 需 `-Force` |
| D | 两边都有、挂载侧是真目录 | 需 `-Force`：先备份，再把独有文件并入真源，最后转 junction |

首次使用先跑 `-DryRun`。

### status

只读，输出：仅真源 / 仅挂载侧 / 应为 junction 却是真目录 / 死链。

## 项目级 skills

**症状**：项目目录里有 `.agents/skills/<name>/SKILL.md`，但在这个项目里技能不触发、列表里也不出现。

**原因**：项目里没有 `.claude/skills/`，或者那里的目录是真副本而不是 junction。

**一条命令修好**（在项目根目录执行，或用 `-Root` 指过去）：

```powershell
# 先看
.\scripts\skills.ps1 -Action status -Scope project -Root D:\work\some-project

# 再修（B 型自动补 junction；A/C/D 同全局规则）
.\scripts\skills.ps1 -Action reconcile -Scope project -Root D:\work\some-project

# 项目内新建技能：真源先放进 <项目>/.agents/skills/<name>/，再补挂载
.\scripts\skills.ps1 -Action add -Name <name> -Scope project
```

`-Root` 接受项目根目录，也接受 `<项目>/.agents`、`<项目>/.agents/skills`，脚本会归一到项目根。不传 `-Root` 时用当前目录。

修完同样校验三件事：frontmatter 的 `name`/`description`、`LinkType = Junction`、经 junction 读到的文件 SHA-256 与真源一致。

**改完要重开 session**，Claude Code 的可用技能清单在启动时载入，当前会话不会热更新。

## 第三方安装器写入挂载侧 = 直接写进真源

挂载侧是 NTFS junction，**不是副本**。任何按 `~/.claude/skills/<name>` 路径写入的安装器（例如 `npx -y skills add <repo> -g --all`），字节都会由文件系统在 IO 层重定向到 `~/.agents/skills/<name>`。安装器本身感知不到，也没有做任何搬运。

验证方式：

```powershell
Get-Item "$env:USERPROFILE\.claude\skills\<name>" -Force | Select-Object LinkType, Target
# 期望 LinkType = Junction，Target = C:\Users\<user>\.agents\skills\<name>
```

补充判断：

- 两侧同文件 mtime 一致 → 说明写入确实穿透到了真源；
- 跑 `-Action status`，若 **D 型偏差为 0**，说明没有在挂载侧生成真目录副本。

注意事项：

- 不要把 `~/.claude/skills/<name>` 当备份，它和真源是同一份数据；
- 在挂载侧编辑内容等于直接改真源（允许），但在挂载侧**新建目录**会产生 D 型偏差，必须用 `-Action reconcile -Force` 修回；
- 汇报口径说「真源已更新」，不要说「Claude Code 侧已更新」，否则容易被理解为在 `.claude` 下建了独立副本。

## 卸载 Skill（本地 + GitHub 发布一起清）

用户说「卸载 <name>」「删掉 <name> skill」时，**默认连 GitHub 发布目录一起清**，不用再问要不要同步；用户明确说「只本地卸载」才跳过第 3–5 步。

1. 先删挂载侧 junction（若 `~/.claude/skills/<name>` 是 junction）：`[System.IO.Directory]::Delete($p)` 只删链接本身，**不要** `Remove-Item -Recurse`（会删进真源）。项目级同理：`<项目>/.claude/skills/<name>`。
2. 删真源 `~/.agents/skills/<name>/`：整目录移入回收站——`Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory($p, 'OnlyErrorDialogs', 'SendToRecycleBin')`。
3. 若 `~/Desktop/Branke_Dev/skills/catalog.json` 的 `skills` 里有同名条目，删掉该块，用 `ConvertFrom-Json` 验一下合法。
4. 跑 `publish.ps1 -Action sync`：确认摘要 `StaleInCatalog` 不含它、`Privacy Scan : PASS`。
5. 跑 `publish.ps1 -Action push` 推送到 GitHub。回复时说明：GitHub 当前文件已无它，旧 commit 历史里仍有；要抹历史得重写并强推，单独确认。

自建 `nb-*` 同样适用：sync 会自动删仓库 `skills/<name>/` 并在 CHANGELOG 记「移除」。

## 边界

- Skill 布局只写真源，不碰 `.codex` / `.workbuddy` / `.grok`；命令文件同步见下节（只写命令目录，不碰各端 `skills/`）。
- 除用户明确要求卸载外不自动删除；C/D 必须显式 `-Force`。卸载见上一节。
- 跳过单侧独有：`find-skills`、`prd`、`mobile-app-ui-design`、`senior-designer`、`chatcut-*`。
- 可直接在挂载侧编辑（字节同步），但不要在那里新建目录。
- 项目级只读写该项目自己的 `.agents/skills` 与 `.claude/skills`，不碰全局，也不跨项目扫描。

## Commands（斜杠命令）同步（`scripts/commands.ps1`）

把常用提示词作为手动斜杠命令在三个 CLI 间同步；只做文件渲染复制，不进 Skill 发现系统。

| 端 | 目标路径 | 调用方式 | 渲染差异 |
|---|---|---|---|
| Claude Code | `~/.claude/commands/<name>.md` | `/name` | 自动加 `disable-model-invocation: true`（模型不可见，纯手动） |
| Codex CLI | `~/.codex/prompts/<name>.md` | `/prompts:<name>` | 仅保留 `description`、`argument-hint`；不进上下文 |
| Antigravity CLI | `~/.gemini/config/skills/<name>/SKILL.md` | `/name` | 渲染成全局 Skill：frontmatter 写 `name`（=目录名）+ `description`；正文的 `$ARGUMENTS` 换成一句说明（agy Skill 不做占位符替换）；同名内置命令则跳过 |

- **唯一真源**：`~/.agents/commands/<name>.md`（frontmatter 用 `description`、`argument-hint`；正文用 `$ARGUMENTS`，且工具无关，不要写死 `AskUserQuestion` / `Agent` 等某一端的工具名）。
- **Antigravity 为什么走 Skill**：agy 1.6+ 已废弃 legacy workflows，`~/.gemini/config/global_workflows/*.md` 不再出现在 `/` 菜单里；所有 Skill 会自动变成斜杠命令，且 `~/.gemini/config/skills/` 优先于 `~/.agents/skills/`。所以命令不放进 `~/.agents/skills`（否则 Claude Code 会同时看到命令和同名 Skill）。
- **跳过名单**：`~/.agents/commands/.commands-sync.json` 的 `antigravitySkip`（默认 `["grill-me"]`，因 Antigravity CLI 内置同名 `/grill-me`；实测同名 Skill 会与内置命令并列出现两条，不去覆盖）。
- **漂移处理**：目标端被手改或落后 → `drift`，`sync` 覆盖回真源版本；目标端有真源里没有的命令只报 `extra`，不删除（Antigravity 的 skills 目录混着全部全局 Skill，不做 extra 检查）。
- **生效时机**：Codex 自定义 prompt 改完要新开 chat 或重启才重新加载；agy 改完在会话里跑 `/skills reload` 或重开。
- 这里只写各端的**命令文件**，不动各端 `skills/` 目录。

```powershell
# 看各端状态（ok / missing / drift / skip / extra）
powershell -ExecutionPolicy Bypass -File .\scripts\commands.ps1 -Action status

# 同步（幂等，只增改不删除；内容一致跳过）
powershell -ExecutionPolicy Bypass -File .\scripts\commands.ps1 -Action sync

# 只处理某个命令或某几端
powershell -ExecutionPolicy Bypass -File .\scripts\commands.ps1 -Action sync -Name grill-me -Target claude,codex
```

## 全量 Skill 盘点与发布到 GitHub（`scripts/publish.ps1`）

当用户想**按领域查看/检索本机全部 Skill**，或要把**本地自建 Skill 与全量分类目录同步发布到 GitHub** 时走这里（与本机挂载脚本 `skills.ps1` 互不干扰）。

### 唯一分类真源与定位规则（不写死个人路径）

- **真源目录**：按 `-SourceRoot` → 环境变量 `NB_AGENTS_SKILLS_ROOT` → 脚本所在目录自动穿透 junction 推断 → `~/.agents/skills`。
- **本地发布中转仓**：按 `-RepoRoot` → 环境变量 `NB_SKILLS_PUBLISH_REPO` → `~/Desktop/Branke_Dev/skills`。
- **唯一分类真源**：发布仓根目录的 `catalog.json`（覆盖全部本机 Skill——自建 `nb-*` 与第三方——的领域分类、一句话简介、标签、精选标记与上游源链接）。**本机对话盘点与 GitHub 生成共用同一份 `catalog.json`，只改一处、两边天然同步。**
- **发布配置**：同目录的 `publish-config.json`（自建收录规则、排除目录/文件、自定义敏感词规则）。

### 模式 1：本机全量盘点与检索（只读，不改文件、不推送）

用户问「我现在有哪些 skill」「按领域看看我的 skill」「我有没有做 XX 的 skill」时执行：

```powershell
# 按领域列出本机全部 Skill（含新增未分类 Uncategorized 与本地已删 StaleInCatalog 提醒）
powershell -ExecutionPolicy Bypass -File .\scripts\publish.ps1 -Action list

# 按关键词检索（匹配名称、简介、标签、领域）
powershell -ExecutionPolicy Bypass -File .\scripts\publish.ps1 -Action list -Query "视频"

# 只看某个领域，或只看自建 nb-*
powershell -ExecutionPolicy Bypass -File .\scripts\publish.ps1 -Action list -Category "知识库"
powershell -ExecutionPolicy Bypass -File .\scripts\publish.ps1 -Action list -OnlySelf
```

若输出提示 `Uncategorized`（新装尚未归类）或 `StaleInCatalog`（本地已删除的旧条目），主动提示用户是否顺手补录/清理 `catalog.json`。

### 模式 2：同步并发布到 GitHub（必须先演练，确认后再推）

```powershell
# 第 1 步：本地同步 + 全量盘点检测 + 隐私安检 + 生成 README.md 与 registry.json（不提交、不推送）
powershell -ExecutionPolicy Bypass -File .\scripts\publish.ps1 -Action sync

# 第 2 步：把改动清单、未归类/已删条目与安检结果给用户确认后，再提交并推送
# （-Message 可省略：省略时自动生成中立提交说明；CHANGELOG 永远只记自建 Skill 的更新）
powershell -ExecutionPolicy Bypass -File .\scripts\publish.ps1 -Action push
```

**新 Skill 先告知分类再 push**：push 前若 sync 摘要里出现 `Uncategorized`（本机有、catalog.json 还没有条目的新 skill），**不要直接 push**，也不要自行归类后默默推。先读该 skill 的 `SKILL.md` description，参考现有 `categories` 给出建议（分到哪个分类、tagline ≤50 字、tags，一句理由），在最终消息里明确告诉主人「新 skill X → 建议分到 Y 类」，等主人确认后再写入 `catalog.json`、重新 sync 并 push。不要为它新建分类，除非主人指定。

其他只读子命令：
- `-Action scan`：只跑隐私与密钥安检（拦截 API Key / Token / 硬编码本机绝对路径），不改文件。
- `-Action status`：查看发布仓当前 `git status`。

### 公开记录规则

- **CHANGELOG.md 只记自建 `nb-*` Skill 的内容更新**（自动归类为「新增 / 更新 / 移除」，如 `- 新增：nb-x`）。
- **改 README、调同步脚本（`nb-skills-sync` 默认排除）、装删第三方、整理目录等个人操作照常同步到仓库，但不写进 CHANGELOG，也不写进自动提交说明**（这类推送统一用 `chore: 同步仓库更新`）。
- 需要自定义提交说明时才传 `-Message`；`publish-config.json` 的 `changelogExclude` 可配置不写进记录的 Skill 名列表（默认 `["nb-skills-sync"]`）。

### 发布底线

- 安检未通过（退出码非 0）时**禁止推送**，先按报错行号清理或加入排除名单再重跑 `-Action sync`。
- 第三方 Skill 一律只通过 `catalog.json` 记录领域分类、一句话简介与原仓链接（不搬运第三方源码进 `skills/`）；若本机新装了尚未归类的 Skill 或删了旧 Skill，`-Action sync` / `-Action list` 会自动提示 `Uncategorized` / `StaleInCatalog` 名单，补录或清理 `catalog.json` 即可。
- 每次推送前必须向用户展示本次改动摘要与安检结果，获确认后再执行 `-Action push`（用户已授权定时自动同步时除外）。
