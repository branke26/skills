---
name: nb-obsidian-tender
description: 在 Obsidian 查找和对照已有笔记、基于库内材料起草正式笔记、起或优化笔记标题、生成或维护 MOC、消化 Inbox、修改或撤回旧捕获、合并迁移、维护领域导读、归档及核验引用时使用。先只读，提出分项预览，当次获批后执行。判断笔记存哪、放哪、归位、移动、改名或改状态时也先用本 Skill 只读核对。
---

# 整理已有材料与正式笔记（路由入口）

全局边界与直写例外以库根 `AGENTS.md` 为准；CLI 完整参数以 `vault_ops.py --help`、`vault_write.py --help` 为准。外部采集交 `nb-obsidian-save`，Treasure 非命名直写追加交 `nb-obsidian-capture`，精准命名交 `nb-precise-naming`。

## 第 0 步：按场景分流（只读命中参考，跳过其余）

进门先判定本次属于哪一类场景，**只读取对应的一份参考文档并按其步骤走**，不加载无关场景细则：

| 路径 | 你想做的事 | 按需读取 | 说明与复合分流 |
| --- | --- | --- | --- |
| **A** | 查库对照 / 起草正文（不动旧文件） | [references/writing.md](references/writing.md) | 主题查找优先跑 `vault_ops.py recall`；起草结果先留对话 |
| **B** | **起或优化笔记标题、正式区原地改名** | [references/writing.md](references/writing.md) | 若文件仍在 `00-Inbox/Raw/` 且目标是归位，直接走 **C** 合并预览 |
| **C** | **消化 `Raw/`、判断放哪、归位或迁移目录** | [references/curate.md](references/curate.md) | 含进 `20-Areas/` 前审题改名（标题细则按需补读 `writing.md`） |
| **D** | **判断两篇合并、修改或撤回旧记录/旧捕获** | [references/curate.md](references/curate.md) | 撤回/删除单列，与改文分别授权 |
| **E** | **新建或维护领域导读 `!Index-*`** | [references/curate.md](references/curate.md) | 含精简 4 列 Dataview 模板与短链规范 |
| **F** | **新建或维护 MOC（思维地图）** | [references/moc.md](references/moc.md) | 先锁目的与口径，**先交骨架拍板**，再写正文 |

## 公共底线（所有路径共用）

- **库根与硬禁区**：优先取 `$env:OBSIDIAN_VAULT_PATH`（默认 `%USERPROFILE%\Desktop\Obsidian`）。禁区（`00-Inbox/BrAn.KE/`、`.obsidian/`、`.git/`、`.trash/`、`40-Archives/`）由脚本代码层硬拦截。
- **只读预览不二次征询**：预览本身只读。当用户问「存哪／归位／帮想标题」且已有主推方案时，本轮直接给出完整预览，不先问「需要出预览吗」。
- **禁止手改托管表与裸删文件**：对 `!Treasure.md`、`!Index-Raw.md` 的修改/撤回，以及文件移动、改名、删除，全部通过 `vault_write.py`（默认 `--dry-run` 预览，获批后加 `--apply` 落盘）。

## 统一预览与确定性 CLI 底座

```powershell
$OPS = "$env:USERPROFILE\.agents\skills\nb-obsidian-tender\scripts\vault_ops.py"
$WR  = "$env:USERPROFILE\.agents\skills\nb-obsidian-tender\scripts\vault_write.py"
```

| 动作 | 预览要求 | 对应确定性命令（预览省略 `--apply`） |
| --- | --- | --- |
| 正式区新建 / 改正文或属性 | 路径、查重冲突、变动前后对照（MOC 先拍板骨架再出全文预览） | 获批后定向写入；从 Raw 归位直接 `safe-move` |
| 改名、移动、归位、迁移 | 先跑 `safe-move` 预览精确路径、全部短链改写与 Raw 同步 | `python -B $WR safe-move --src "<原>" --dst "<新>"` |
| 改/撤 Treasure 或 Raw 台账 | 先跑 CLI 预览编号、变动格、文本提及与 `max-seq` 处理 | `python -B $WR treasure-update / treasure-remove / raw-rename / raw-remove` |
| 删除、撤回旧捕获 | 单独列出、与改文分别授权；展示入链与 `.trash/` 去向 | `python -B $WR safe-trash --target "<相对路径>"` |

## 分级验收（结束时合并汇报一次）

- **直写新增**（Raw 新建登记、capture/naming 追加）：凭脚本返回 JSON 回读回显位置、编号与内容，不跑全库 `diff`/`links`。
- **纯正文/单元格修改**（不动路径与双链）：改前库外留 `$state` 基线，动笔前与改后各跑一次 `vault_ops.py diff` 防漂移。
- **路径、引用、MOC 新建/改写或删除**：执行 `safe-move` / `safe-trash`（内置 `post_check`）；涉及新建或手改链接（含 MOC）补跑 `vault_ops.py links --json` 确认零新增断链。
