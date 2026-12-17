---
name: nb-desktop-clean
description: 清理 Windows 桌面。用户说「清理桌面」「桌面太乱」「把桌面的东西收走」「归档桌面文件」「保留这几个，其他都收进 mix_valut」时使用。按固定名单 keep.txt 和文件夹策略 folders.txt，把不在固定里的顶层文件与文件夹移入桌面下的 mix_valut；先出按类型分类的演练清单，用户确认后才执行，支持撤销。不删除任何文件。首次使用先运行 Init；说「保留 X」用 AddKeep 自动写入固定名单；说「查看固定」按分类展示固定项并附快捷操作清单。
version: 0.4.0
date: 2026-12-07
tags: [desktop, cleanup, archive, powershell, windows]
---

# nb-desktop-clean

## Role

**桌面收容层：先列清单，再移动。** 把桌面顶层不在「固定」里的文件与文件夹，移进 `mix_valut`。只做「移动」，不做删除、不改名、不整理文件内部结构。

核心安全原则：**先演练后执行，绝不删除。** 未在 `folders.txt` 固定且未命中 `keep.txt` 的文件夹，默认随本次清理一起移入 `mix_valut`；只有显式登记为 `固定`（或在 `keep.txt` 中）的才留在桌面，登记为 `ask` 的才进入「待确认」。

## 术语

| 词 | 含义 |
|---|---|
| 固定 | 留在桌面、永远不移动。文件存在 `keep.txt`，文件夹在 `folders.txt` 写 `固定` |
| 待确认 | `folders.txt` 没登记的文件夹，默认不动，每次演练单独列出来问 |
| 移动 | 文件或 `move` 文件夹被收进 `mix_valut` |

## 首次使用（换电脑 / 给别人）

`data\` 里的 `settings.txt` 保存的是**上一台电脑的绝对路径**。别人拿到本 skill 后直接运行会提示「来源目录不存在」，此时不要改代码，按下面处理：

1. 先看提示：`首次使用：还没有配置目录` 或 `来源目录不存在`。
2. 生成本机配置：

```powershell
pwsh -File "<skill>/scripts/desktop-clean.ps1" -Action Init
```

3. 若已有旧配置（来自原电脑），Init 默认**拒绝覆盖**并列出文件；确认重建后加 `-Force`。日志会保留。

初始化只做三件事：写入本机桌面路径和目标 `桌面\mix_valut`，创建空的 `keep.txt` 与 `folders.txt`。**不会移动任何文件。**

### 第一次使用时要向用户说明

- 这个 skill **只移动，不删除**；目标固定为「桌面\mix_valut」。
- 默认行为是**先出演练清单**，用户确认后才执行；可随时用 `UndoLast` 撤回。
- **未固定文件夹默认随清理移入 `mix_valut`**：只有登记为 `固定` 或命中 `keep.txt` 的文件夹会留在桌面；登记为 `ask` 的才会进入「待确认」。
- 固定名单在 `data\keep.txt`；说「保留 X」会自动写入固定。
- 演练默认**不展开固定明细**，只报数量；用户要看时加 `-ShowFixed`。
- 快捷方式、`.exe` 等程序文件、`desktop.ini` 永远不动。

> 分发前建议清空 `data\`（或至少清掉 `keep.txt`、`folders.txt`、`settings.txt` 和 `logs\`），避免把原用户的路径和记录带出去。

## 路径

- 来源：系统桌面（`Init` 时写入 `settings.txt`；留空则自动读取，兼容 OneDrive 重定向）
- 目标：`<桌面>\mix_valut`
- 配置与日志：`<skill>\data\`（全部在 skill 目录内，不写到电脑其他位置）
  - `data\keep.txt` — 固定名单（文件/文件夹/通配符，绝对路径或名字）
  - `data\folders.txt` — 文件夹策略表
  - `data\settings.txt` — source / target
  - `data\logs\` — plan、run、undo 日志
- 脚本：`scripts/desktop-clean.ps1`（PowerShell 7）

> `data\` 会随 skill 目录一起存在。重新安装或覆盖本 skill 前，先备份 `data\`。

## 工作流程

### 1. 用户说「保留 X」时：自动进固定

不要手工编辑配置，运行：

```powershell
pwsh -File "<skill>/scripts/desktop-clean.ps1" -Action AddKeep -Names "X","Y"
```

脚本自动判断：

- 文件 → 追加绝对路径到 `keep.txt`
- 文件夹 → 写入 `folders.txt`，模式为 `固定`；原先是 `move`/`extract`/`ask` 会改写为 `固定`
- 已经是固定 → 不重复添加
- 快捷方式、程序文件 → 本来就固定，直接说明
- 名字不存在 → 报「未找到」

完成后只汇报新增/改动了哪几项，**不要列出整份固定名单**。

用户说「X 可以移走」时：从 `keep.txt` 删掉对应行；文件夹则把 `folders.txt` 里的模式改为 `move`。

### 2. 先演练（默认）

```powershell
pwsh -File "<skill>/scripts/desktop-clean.ps1" -Action Plan
```

输出几块内容，汇报给用户：

- **将移动**：顶部统一标明目标目录 `mix_valut`（不在每条重复写目标路径，仅重名改名时标注 `→ 新名`），按 **文件夹** 与 **文件扩展名**（如 `.mp4`、`.jpg`、`.md` 等）分类列出
- **待确认文件夹**：仅当 `folders.txt` 显式写为 `ask` 时出现（默认跳过）
- **固定 N 项**：只报一行原因汇总（固定文件夹 / 固定名单 / 快捷方式 / 程序文件 / 系统文件），**默认不展开明细**
- 清单 JSON 路径

只有用户明确说「查看固定 / 给我看固定名单 / 看明细」时，才加 `-ShowFixed` 重新列：**按分类（固定文件夹 / 固定名单 / 快捷方式 / 程序文件 / 系统与目标目录）展开**，并在末尾附上**快捷操作清单**（保留、取消固定、查看固定、执行、撤回）。

### 3. 等用户确认

必须得到明确的「执行 / 可以 / ok」才进入 Apply。用户要改名单时，回到第 1 步重新 Plan。

### 4. 执行

```powershell
pwsh -File "<skill>/scripts/desktop-clean.ps1" -Action Apply -PlanFile "<上一步的 plan 路径>"
```

- 只执行清单里 `Action=Move` 的项，不重新扫描，保证「看到的」和「执行的」是同一份
- 源已不存在、目标已存在 → 跳过该条并报告，不覆盖
- 单条失败不影响其余项
- 写 `logs\run-<时间>.json`（原路径 ↔ 新路径）

### 5. 撤销

```powershell
pwsh -File "<skill>/scripts/desktop-clean.ps1" -Action UndoLast
```

按最近一次 run 日志反向移动。原位置已有同名项时跳过，不覆盖。

## 规则

### 永远不动（硬编码）

- 目标目录 `mix_valut` 自身
- `desktop.ini`、隐藏/系统项、junction/符号链接
- `.lnk`、`.url` 快捷方式
- 程序类：`.exe` `.msi` `.bat` `.cmd` `.com` `.ps1` `.reg` `.vbs` `.jar`
- `keep.txt` 命中的任何项（优先级高于 `folders.txt`）

### 文件夹策略（`folders.txt`）

| 模式 | 行为 |
|---|---|
| `固定`（旧写法 `skip` 兼容） | 原地不动 |
| `move` | 整个文件夹移入 `mix_valut\<文件夹名>`，保留内部结构 |
| `extract` | 只收第一层媒体/文档，文件夹本身保留 |
| `ask` | 列为待确认，默认不动 |
| 未登记（默认） | 随本次清理一起移入 `mix_valut/<文件夹名>`，保留内部结构 |

### 冲突与命名

- 保持原文件名，不重命名
- 目标重名追加 ` (2)`、` (3)`
- 绝不覆盖、绝不删除

## 汇报格式

执行后报告：成功 / 失败 / 跳过数量，失败原因，日志路径，以及「如需撤回」命令。不要只回复「已完成」。固定项除非用户要求，不逐条列出。
