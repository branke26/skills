# 存词规则

用户在扫描结果后明确回复要存的编号时读取本文件。

## 落点与原则

- 明确要存的命名统一写入 `00-Inbox/!Treasure.md`（与概念等其他类型同表，类型为 `命名`），不另建文件。需要展开的长文链接已有整篇正文；修改旧行交 `nb-obsidian-tender` 预览。
- **禁止手改 `!Treasure.md` 或手算编号**，统一调用确定性写入内核 `vault_write.py`（自动校验表头、跨类型查重、取 `TYYMMDD-N`、转义 `|` 与换行、原子写盘与回读校验）。

## 字段写法

- `--type`: 固定 `命名`
- `--content`: `**准确叫法**（English）· 简短释义`（无通用英文则省略）；按需保留领域、对比锚词与易混区别；仅在明确改变词义边界时标注「概念重定义」
- `--context`: 保留用户原句，不润色；补充解释与引文分开
- `--related`: 能联想到的知识、概念、现象、问题与领域，无依据留空
- `--ref`: 关联笔记（整篇短链 `[[笔记]]`，不写 `#章节` 锚点）与本地日期/场景

## 写入命令

```powershell
$WR = "$env:USERPROFILE\.agents\skills\nb-obsidian-tender\scripts\vault_write.py"
python -B $WR treasure-add --type "命名" --content "**准确叫法**（English）· 简短释义" --context "「用户原话」" --related "关联领域或概念" --ref "YYYY-MM-DD · 场景或 [[笔记]]" --json
```

若返回 `duplicate_found` 或 `similar` 命中同义旧条目，回报已有编号不重复写入。写入成功后按返回 JSON 合并回显编号、类型、新行原文与位置，流程即结束。
