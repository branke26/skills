# 指定范围体检与验收（依铁律）

[vault_ops.py](../scripts/vault_ops.py) 只读、不跑笔记查询、不联网。`VO`=`python -B scripts/vault_ops.py --vault "<库根>"`。

## 何时用
定向体检、影响摸底、拉取 Inbox 队列、增量巡检，或归位/移文/改文/删后正式验收。

## 先跑什么
单次组合所需 `--checks` 加 `--compact`，把多轮查证压成 **1 轮取证 + 1 轮预览**：
- 队列/巡检：`VO --checks inbox-queue,domains --compact`；`VO --checks area-index,links-headings --scope <域> --changed-since 7d --compact`
- 影响摸底：`VO --checks impact --target <件> --scope <域> --scope 00-Inbox/Question-Index.md --compact`

## 读哪几篇
仅按命中问题、候选或引用核读对应正文、章节或台账行，不预读全目录。

## 判定规则
- **三个增效只读选项**：
  - `--checks inbox-queue`：盘点 `00-Inbox/Raw/` 龄期、待处理对话捕获与 `10-Projects/` 顶层停滞项目（跳过敏感区），供 Inbox 首轮取证与 Binder 巡检。
  - `--changed-since <ISO|Nd>`：仅对 `mtime` 晚于指定时间（如 `7d`、`2026-12-01`）的源文件做 `links-headings` 出链检查（stem 索引仍用完整 scope），供增量巡检；**不能替代正式验收**（改标题/移文后须去掉该项跑完整 `links-headings` 或 `post-move`）。
  - `--compact`：text/json 仅输出统计与已确认问题，省略 `unverified_links` 等长列表；配合多 `--checks` 一次拿齐取证（1 轮取证 + 1 轮预览）。
- **其余检查项**：
  - `domains`：查 `--areas-root`（默认 `20-Areas`）一级目录与根层带标识目录；看 `domains`/`code_conflicts`，无标识领域可用。
  - `area-index`：查 `--scope` 本层 Index、命名与链接（`issues`/`unverified_links`/`notes`/`dataview_blocks`）；不替语义质量、动态效果与人工保留验收。
  - `links-headings`：查双链/嵌入/别名/嵌套标题/块锚点/标题结构（略行内代码与围栏）；重写另核 Markdown 外链、Dataview 与 `.base`。
  - `duplicates`：同名与归一化近似名；精确重复用只读哈希复核，零字节单列（不可直合并）；近似走[integration](integration.md)。
  - `raw-index` / `question-index`：前者对账 `Raw-Index.md` 与 `00-Inbox/Raw/` 实存（未找到或已迁出；领域 Raw 由所属 Index 核）；后者验五列表/ID/笔记链/锚点，不删行。
  - `impact`：`--target`（相对文件，可重复）+ `--scope`（目录/文件，可重复）；正文复核命中，核双链/嵌入/Markdown 链/锚点/别名/Dataview/`.base`/Index/台账；范围不足/跳过/无法消歧/未覆盖/零命中均不足判可删。
  - `post-move`：多 `--scope`、`--map 旧=新` 或 `--map-file`（JSON `{"旧":"新"}` 或 `[{"old":"","new":""}]`）；查新文件、移后链与旧残留，默认含两台账（可 `--no-check-indexes`）；保留历史指针单列。
  - `moc-coverage`：仅指定评估时跑（`--moc <图> --scope <域>`）；覆盖率与裸链仅参考，未挂载无需处理。
- **判读与删前删后**：支持 `--format text|json`、`--fail-on-issues`。`unverified_out_of_scope` 与 `frozen_target_unchecked` 不判死链；核 `broken_path` 属占位/拼写错/真残留，不擅删链或建空文件。删前核原件/落点/前置/引用，删后核源状态/保留内容/引用/查询/台账/可恢复方式。

## 交付模板
只读报告列：范围、数量、未检与跳过原因、确定问题与只读建议；前后对比区分「既有/新增/未验」。新改动走[模板 A / B](templates.md)。

## 验收命令
正式验收**去掉 `--changed-since`**，覆完整范围：
`VO --checks post-move --scope <域> --scope 30-MOC --map <旧=新> --fail-on-issues`
`VO --checks area-index,links-headings,raw-index,question-index --scope <域> --fail-on-issues`
