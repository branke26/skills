---
name: nb-vault-tender
description: 用户说“帮我消化 Inbox”“清理积压”“项目进行中提炼”，或主动要求保存 Markdown、命名归位、查重整合、处理原件、维护目录或领域 Index、归档项目、检查引用或写入知识地图时使用。结合实际索引和正文判断增量、处理方式与原件去向，统一预览，经确认后按项执行。
metadata:
  nb-handoff: |
    - 输入：笔记、Guide 草稿、Binder 交接单、明确项目/目录/索引、映射或检查范围。
    - 产出：有正文依据的增量/处理/去向、统一预览或只读报告；获批执行后报结果与验收。
    - 边界：默认只读；改文与删除分授；漂移或欠依赖留原件；禁全库遍历、敏感区、自动 MOC/SOT、定时任务；冻结区仅定向归档/验收/回顾。
    - 分工：探索/草稿交 nb-vault-curator（只读）；采集交 nb-vault-save，捕获交 nb-dialogue-capture，问题交 nb-question-index。Binder 负责跨会话记忆、待办账本和节奏提醒，只读；它出标准交接单，由本 Skill 出统一预览，获批后执行并验收。
---

# 知识库治理

## 铁律（唯一真源，各参考仅引用不复述）

1. **只读预览、获批执行**：先读 `AGENTS.md`；组合变更一次分项预览（勾选框仅排版，口头/文字同意均有效），确认仅限当次；改文与删除分授；部分批只做依赖齐全项，漂移/冲突/缺依赖留原件重预览。
2. **禁区与冻结区**：禁触 `00-Inbox/BrAn.KE`、隐藏目录、`.trash/`、凭证、越界路径、软链/联接点；无默认全库；`40-Archives/` 仅点名定向归档、验收或回顾。
3. **可恢复删除**：先验毕前置保留与引用，再仅对获批项可恢复删；不可恢复留原件，禁清空回收站；移文/合并/拒新建≠删文许可。
4. **动态定位与克制**：从实际领域与 `!Index-*.md` 核读 1–3 篇相关正文（单次 1 篇或点名 2–5 篇），不写死领域名单；默认不读 MOC/判断库/问题台账，不建 MOC/SOT，无定时任务。
5. **保留人工与形态**：保原文形态、自然主题与人工说明；无重复文件名 H1，默认无 frontmatter（确需沿用现名少量用）；附件放 `90 Attachments/`。
6. **分工与验收**：探索/草稿委派 `nb-vault-curator`（只读，回答引导≠授权）；收 Binder 交接单跳过重扫直取证；执行后 `vault_ops.py` 验收并报改动/跳过/未验项（新发现另预览）。

## 场景路由

Skill 目录跑 `VO`=`python -B scripts/vault_ops.py --vault "<库根>"`（取证均加 `--compact`）；模板见[templates](references/templates.md)。

| 场景 | 首选 `VO --checks` | 委派 Guide | 参考与模板 |
| --- | --- | --- | --- |
| 消化 Inbox/积压/进行中提炼 | `inbox-queue,domains` | 模糊/多篇梳理/起草经验 | [归位](references/placement.md)+[整合](references/integration.md)+[关联](references/relation.md)；A+B |
| 保存 md/归位/命名/原件 | `domains`；`area-index,duplicates --scope <域>` | 否（草稿作输入） | [归位](references/placement.md)；A/B |
| 比较/增补/提炼/合并/冲突 | `duplicates,links-headings --scope <域>`（拟删加 `impact`） | 跨篇草稿/理分歧 | [整合](references/integration.md)；B |
| 目录增移改合拆/独立回归 | `domains`；`impact --target <源> --scope <域>` | 否 | [目录](references/directory.md)；A |
| 维护领域 Index（含领域 Raw） | `area-index --scope <域>` | 否 | [索引](references/index.md)；B |
| 项目结项/封存/点名回顾 | `domains,impact --target <项> --scope <域>`（回顾不跑） | 结项必主动起草 | [归档](references/archive.md)；A+B（含静态 Index） |
| 引用台账联动/明确要求 MOC | `impact --target <件> --scope <域>`（评图 `moc-coverage --moc <图>`） | MOC 未清先出小样 | [关联](references/relation.md)；并入 A/B |
| 定向体检/变更验收 | `<项> --scope <域> [--changed-since <ISO\|Nd>]`；移文 `post-move` | 否 | [检查](references/inspection.md)；只读报告 |
| 收 Binder 交接单 | 按交接单 `--scope` 跑对应检查，跳过重扫 | 仅需草稿时 | [交接单](references/templates.md)+对应参考；A/B |
