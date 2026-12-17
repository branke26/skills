# 调用范例

七种输入形态各一条。都是真实跑过的路径，照抄能通。

## 例 1：完整指令（形态 A）

Caller 给全目标路径 + Markdown（含可选 frontmatter）→ `write_file` → 报告路径与字节数。

## 例 2：增量追加（形态 C）

Caller：「在 `XX/_SOP.md` 的 `## 维护规则` 节后追加……」→ 读文件定位锚点 → `patch` 插入 → 报告改动行。

## 例 3：从上下文接管（形态 B）

Caller：「把刚才那段排障写进排障记录」→ 从上文拼内容、定路径 → `write_file` → 报告。

## 例 4：写入 Raw + 同步索引

Caller：「把这段存进库里」（没给路径）→ 默认落 `00-Inbox\Raw\<标题>.md` → `write_file` → `patch` 更新索引（清单加行 + 归聚类 + 统计 +1）→ 汇报两处改动。

## 例 5：抖音图文链接（形态 D1）

Caller 丢来分享文案（含 `v.douyin.com` 短链，落地为 `share/note/`）：

```bash
python "$SKILL_DIR/scripts/fetch_http.py" "<链接>" "C:\tmp\dy-xxxx"     # detail.json + meta.json + 张数
python "$SKILL_DIR/scripts/note_images.py" "C:\tmp\dy-xxxx" \
       --attachments "<OBSIDIAN_VAULT>\90 Attachments"   # 图片 + manifest + 引用块
```

→ 逐张 `read_image`（原图，不缩）→ 按 manifest 写 `### 图 N` 转写 → `write_file` 笔记 → `patch` 索引 → 汇报。
`note_images.py` 打印的 `![[...]]` 直接粘进笔记，不要手打文件名。

## 例 6：抖音视频链接（形态 D2）

```bash
python "$SKILL_DIR/scripts/resolve.py" "<链接>"                       # ID + type
python "$SKILL_DIR/scripts/fetch_http.py" "<链接>" "C:\tmp\dy-xxxx"    # 失败才用 capture.py
python "$SKILL_DIR/scripts/download.py" "C:\tmp\dy-xxxx"               # 只出 audio.wav
& "$env:USERPROFILE\.dsh\whisper-venv\Scripts\python.exe" `
  "$SKILL_DIR\scripts\transcribe.py" "C:\tmp\dy-xxxx\audio.wav" "C:\tmp\dy-xxxx\transcript.txt" `
  --cpu --model medium --prompt-file "C:\tmp\dy-xxxx\prompt.txt"
```

→ 读 transcript → 术语校对（内嵌进最终稿）→ `write_file`（callout + 章节要点 + 逐字稿 + 关系图）→ 同步索引 → 清理工作目录。

## 例 7：录音 / 文稿（形态 E）

Caller：「把这段录音整理成文案」→ 建 `tp-` 工作目录 → `transcribe.py` 转写（文稿跳过这步）→ 按 `references/polish_prompt.md` 梳理 + 术语校对 → `write_file` `{标题}-文稿梳理.md` → 同步索引 → 交付存疑术语清单 → 清理工作目录。
