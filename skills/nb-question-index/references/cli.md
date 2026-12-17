# 脚本命令参考

脚本路径（相对本 Skill 目录）：`scripts/question_index.py`。
所有子命令支持全局参数 `--vault <仓库路径>`（省略时自动向上探测含 `30-Resources/` 与 `AGENTS.md` 的目录）与 `--json`（结构化输出）。

```powershell
# 1. 初始化 / 旧表无损升级为 5 列
python scripts/question_index.py init --json
python scripts/question_index.py migrate --json

# 2. 新增单条问题（可选同步生成仓库任意路径的独立笔记）
python scripts/question_index.py add `
  --topic "独立站" `
  --question "WordPress 怎么付费？自定义主题需要付费吗" `
  --context "选型阶段，需摸清自建与托管成本边界" `
  --note-path "20-Areas/独立站/WordPress付费模式与自定义主题成本.md" `
  --note-body-file "tmp.md" `
  --json

# 3. 批量写入多条拆解后的复合问题
# batch.json 为数组，每项字段：topic, question, context, notes, note_path, note_body / note_body_file
# context、notes、note_body 中可用 @1、@2 自动替换为本次生成的真实 ID
python scripts/question_index.py add-batch --file "batch.json" --json

# 4. 更新条目（改主题、补情境、追加笔记链接）
python scripts/question_index.py update --id Q261207-1 --topic "知识库" --append-note "[[新笔记]]" --json

# 5. 检索、统计、批量改主题、同步搬家后的链接
python scripts/question_index.py list --topic "独立站" --json
python scripts/question_index.py list --search "关键词" --json
python scripts/question_index.py stats --json
python scripts/question_index.py retag --map-file "map.json" --json
python scripts/question_index.py sync-link --old "00-Inbox/旧笔记" --new "20-Areas/独立站/旧笔记" --json
```
