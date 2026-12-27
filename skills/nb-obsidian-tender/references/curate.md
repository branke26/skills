# 路径 C / D / E：归位迁移、合并撤回与领域导读

命中 **路径 C（归位与迁移）**、**路径 D（合并与改/撤旧记录）** 或 **路径 E（领域导读）** 时读取本文件。

## 路径 C：消化 `Raw/`、定去向、归位与迁移

1. **去锚定定去向**：不沿用 `Raw/` 原文件名或原题，通读正文后从**具体作业对象与核心工序**反推所属领域，核对目标目录实存邻篇。回复列出推荐目录的 **2–4 篇实存邻篇**；当「具体作业领域」与「外层方法维度」竞争时，给 1 个主推 + 1 个备选及各自邻篇供一轮拍板。新建独立领域按 `LIF-/LRN-/THK-/WRK-` 前缀定名并注明「尚无邻篇参考」。
2. **去向未定先落 Raw**：按库根直写授权落 `00-Inbox/Raw/` 并调 `vault_write.py raw-add` 登记，同一条回复直接附建议位置、建议标题与归位预览（注明「尚未移动，确认后归位」）。
3. **进 `20-Areas/` 原子归位**：核对标题（必要时按 `writing.md` 提改题），查重并检查同名冲突。文件仍在 `00-Inbox/`（含 `Raw/`）且对话目标含存哪或归位时，中途改题或改目录只刷新**同一份统一归位预览**（改题 + 移动 + `!Index-Raw.md` 移除 + 入链更新），**不拆成先在 Raw 原地改名再移动两步**（明确要求留 Raw 除外）。
4. **预览与执行**：预览阶段跑 `vault_write.py safe-move --src "<原>" --dst "<新>"`，获批加 `--apply` 落盘，自动修全库短链与 `!Index-Raw.md`。

## 路径 D：判断合并、修改或撤回旧记录

### 判断两篇能否合并（三比原则）
1. **比对象**：是否讲同一概念或问题（标题相似只触发比较）。
2. **比粒度**：平级概念、父子主题、总览与细节各自独立，互链即可。
3. **比语境**：适用对象、前提与判断相容才可合并并保留来源；互斥语境分别保留；同前提冲突列双方依据请用户裁决，不按时间定夺。合并与原件去向分别确认。

### 修改或撤回旧捕获
- **`!Treasure.md` / `!Index-Raw.md`**：先跑 `vault_write.py treasure-update / treasure-remove / raw-rename / raw-remove`（不加 `--apply`）预览编号、变动格、文本提及与 `max-seq` 保护，获批加 `--apply` 落盘。
- **年度随记 / 沟通表达抽屉**：只删指定捕获小节或锚点条目，逐字保留主人手写段落与其余内容；撤回单独列出授权。
- **项目结项归档**：一次预览经验回流、`40-Archives/` 封存路径（`safe-move --allow-archive`）与引用去向，获批后执行。

## 路径 E：领域导读 `!Index-*` 与短链规范

- 新独立领域默认配 `!Index-<领域名>.md`，结构固定为「最近更新（Dataview 5 篇）」「内容列表（Dataview 精简 4 列表：笔记 / 子目录 / 标注 / 更新，覆盖全部非索引笔记）」「主题浏览（两列纯链接表 `| 主题 | 笔记 |`，子主题写 `主主题 / 子主题`）」。不写导语与说明句，必要提示可留 callout。
- **全库短链**：统一写最短形式 `[[文件名]]`（仅全库重名时保留路径），保留 `|别名`、`\|`、`!` 与 `#锚点`。

```dataview
TABLE WITHOUT ID file.link AS "笔记", dateformat(file.mtime, "yyyy-MM-dd HH:mm") AS "修改时间"
WHERE startswith(file.path, this.file.folder + "/") AND file.path != this.file.path
SORT file.mtime DESC, file.name ASC
LIMIT 5
```

```dataview
TABLE WITHOUT ID
  file.link AS "笔记",
  choice(file.folder = this.file.folder, "—", replace(file.folder, this.file.folder + "/", "")) AS "子目录",
  join(nonnull(list(type, status, source)), " · ") AS "标注",
  dateformat(file.mtime, "yyyy-MM-dd") AS "更新"
WHERE startswith(file.path, this.file.folder + "/") AND !startswith(file.name, "!Index-")
SORT file.mtime DESC
```
