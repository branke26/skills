# 脚本命令参考

脚本路径（相对本 Skill 目录）：`scripts/question_index.py`（建议使用 `python -B` 运行，避免产生字节码缓存）。

## 仓库解析与统一校验

所有子命令支持全局参数 `--vault <仓库路径>` 与 `--json`（结构化输出）。仓库根目录按以下优先级解析，兼容新旧目录布局，**不依赖 `30-Resources/`**：

1. 显式参数 `--vault <仓库路径>`
2. 环境变量 `NB_OBSIDIAN_VAULT`
3. 从当前工作目录（`cwd`）向上逐级探测

**统一校验规则**：命中目录必须同时满足 `AGENTS.md` 为文件且 `00-Inbox` 为目录。显式指定的路径无效或向上探测未找到时直接报错（非零退出码），**不回退桌面路径或当前目录**。

## 权限与调用边界

- **缺省只读**：`list`、`stats` 属于只读查询，可直接调用。
- **先预览、获批后再写**：`init`、`migrate`、`add`、`add-batch`、`update`、`retag`、`sync-link` 均会改写 `00-Inbox/Question-Index.md`，必须在 Agent 输出一次统一预览并获用户明确确认后，严格按获批范围调用。
- **台账与归位分工**：本脚本独管问题总台账 `00-Inbox/Question-Index.md`；已有行绝不删除，只更新链接与字段；正式笔记的创建归位、查重、重命名、深化与领域 Index 维护交由 `nb-vault-tender` 完成，归位成功后再用 `update` 或 `sync-link` 回写台账链接。

## 常用命令

```powershell
# 1. 初始化 / 旧表无损升级为 5 列
python -B scripts/question_index.py --vault "<仓库路径>" init --json
python -B scripts/question_index.py --vault "<仓库路径>" migrate --json

# 2. 新增单条问题：可暂空链接（省略 --notes），或复用已有笔记的指定 #章节
python -B scripts/question_index.py --vault "<仓库路径>" add `
  --topic "独立站" `
  --question "WordPress 怎么付费？自定义主题需要付费吗" `
  --context "选型阶段，需摸清自建与托管成本边界" `
  --notes "[[20-Areas/WRK-WEB-独立站/WordPress建站选型#付费模式]]" `
  --json

# 尚无答案或暂未生成笔记时，可先空链接记账，后续再回填
python -B scripts/question_index.py --vault "<仓库路径>" add `
  --topic "独立站" `
  --question "独立站冷启动阶段先投广告还是先做 SEO" `
  --context "预算有限，尚未定论，先记问题待调研" `
  --json

# 3. 批量写入多条拆解后的复合问题
# batch.json 为数组，每项字段：topic, question, context, notes（可选）
# context、notes 中可用 @1、@2 自动替换为本次生成的真实 ID
python -B scripts/question_index.py --vault "<仓库路径>" add-batch --file "batch.json" --json

# 4. 更新条目（已有行不删：改主题、补情境、回填或追加笔记/章节链接）
python -B scripts/question_index.py --vault "<仓库路径>" update `
  --id Q261207-1 `
  --topic "独立站" `
  --append-note "[[20-Areas/WRK-WEB-独立站/WordPress建站选型#自定义主题成本]]" `
  --json

# 5. 只读检索、统计、批量改主题、同步搬家后的链接
python -B scripts/question_index.py --vault "<仓库路径>" list --topic "独立站" --json
python -B scripts/question_index.py --vault "<仓库路径>" list --search "WordPress" --json
python -B scripts/question_index.py --vault "<仓库路径>" stats --json
python -B scripts/question_index.py --vault "<仓库路径>" retag --map-file "map.json" --json
python -B scripts/question_index.py --vault "<仓库路径>" sync-link `
  --old "00-Inbox/旧笔记" `
  --new "20-Areas/WRK-WEB-独立站/旧笔记" `
  --json
```
