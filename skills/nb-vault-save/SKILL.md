---
name: nb-vault-save
description: 收到 v.douyin.com 短链、抖音分享口令、抖音视频或图文笔记，或本地录音（.wav/.mp3/.m4a）、文稿（.txt/.md/.srt），或用户说"存到库里 / 转成文案 / 转写一下 / 保存抖音文案"时使用。纯 HTTP 抓取图文并逐图 OCR，视频官方字幕优先、无则走高速转写梯队，录音/文稿梳理成章节化文案，写入给定路径或 00-Inbox/Raw 并同步 Raw-Index.md；不负责命名裁决、PARA 归位或 MOC 维护。
version: 0.8.2
date: 2026-12-18
tags: [Obsidian, notes, vault, action, douyin, transcription]
compatibility: 需要 Python 3.10+、ffmpeg；转写采用三级自动梯队（Groq 免费云端 whisper-large-v3-turbo → 本地 sherpa-onnx SenseVoiceSmall 多核并行 → faster-whisper 兜底）；正文组装默认启用同 Key Groq 并发精修（可 --polish none 关闭）；Playwright 仅作视频抓取兜底。
metadata:
  nb-handoff: |
    - 输入：抖音链接/分享口令、本地录音（.wav/.mp3/.m4a 等）或文稿（.txt/.md/.srt），以及可选目标路径
    - 产出：章节化 Markdown 笔记（默认落 00-Inbox/Raw 并同步 00-Inbox/Raw-Index.md；图文原图落 90 Attachments/douyin-<id>/；非 Raw 路径不动索引）并回报双链与来源
    - 边界：只负责外部素材取回、转写/整理与落盘；不替 caller 决定最终命名、目录归位或挂 MOC；不删除文件；严禁读取、扫描、引用或写入 00-Inbox/BrAn.KE、回收站（.trash/）、40-Archives 冻结区或凭证
    - 交给谁由意图决定。原始材料归位、整合、领域 Index 与指定的 MOC 维护交 nb-vault-tender，知识探索交 nb-vault-curator，单句认知捕获交 nb-dialogue-capture，问题台账交 nb-question-index。Binder 负责跨会话记忆、待办账本与节奏提醒（灰度期仅点名运行，试跑 2 轮无误报后可由用户开启每周 1–2 次只读静默巡检），全程零写库，只输出标准交接单交 nb-vault-tender 预览并执行。
  hermes:
    tags: [Obsidian, notes, vault, action, douyin, transcription]
---

# nb-vault-save

## Role

**转录层：取回 → 转写 / 整理 → 写入。** 拿到输入（抖音链接 / 录音 / 文稿）和落盘路径，产出一篇可读文案，报告结果。不判断：该不该存、叫什么标题、放哪个 PARA 文件夹、挂哪个 MOC、跟哪些笔记关联——**这些都是 caller 已经决定的事**。

两个附带动作用：① 写入 Raw 时机械同步 `00-Inbox\Raw-Index.md`；② 输入是抖音链接 / 录音 / 文稿时先**取回**内容——抓取、转写、OCR 属于**收件**动作（拿到 caller 已决定要存的东西），不是判断。

## Vault path resolution

按这个顺序找一个具体的绝对路径，不要把 `$OBSIDIAN_VAULT_PATH` 字面量传给文件工具：

1. 用户显式给的路径
2. 当前会话环境里的 `$OBSIDIAN_VAULT_PATH`
3. `<OBSIDIAN_VAULT>\00-Inbox\Raw`（当前用户的 Raw inbox，固定传送地址 —— 没有显式路径的内容默认落这里；本机路径可记录在 `references/local-env.md` 中）

路径含空格正常处理，文件工具比 shell 安全。

> **Raw 与知识库目录边界**。缺省只读，库内写入前统一预览，按本次确认范围执行。未指定路径的素材默认放 `00-Inbox/Raw/` 并同步 `00-Inbox/Raw-Index.md`，附件在 `90 Attachments/`。后续 `nb-vault-tender` 按实际项目、`20-Areas/` 及独立领域定位，维护领域 Index。MOC 仅用户主动调用；本 Skill 不跑定时巡检（低频只读静默巡检由 Binder 按灰度规则承接）。

## Inputs the caller must provide

`nb-vault-save` 不假设任何固定字段。五种输入形态都接受：

| 形态 | 字段 |
|---|---|
| A. 完整指令 | 目标路径 + Markdown（可选 frontmatter） |
| B. 上下文接管 | "把上一轮那段写到 XX"——AI 自己从上文拼 |
| C. 增量指令 | "追加到 XX 文件的 ## 教训 节"——AI 自己定位锚点 |
| D. 抖音链接 | 短链 / 视频页 / 分享口令 / 一段话里多个链接——先抓取（图文 OCR / 视频转写）再写 |
| E. 录音 · 文稿 | 本地 .txt/.md/.srt 或 .wav/.mp3/.m4a/.flac/.ogg/.aac/.wma，或"把这段录音整理成文案" |

缺必要字段就问，不猜。

**自动触发**：检测到抖音链接 / 录音文件 / 文稿文件 / 转写文本，或"整理成文案 / 梳理一下 / 转写一下 / 保存抖音文案"类意图 → 直接执行，不被动等待点名。需求清晰 → 直接做；表达模糊或问"你能干什么" → 先摆出能力清单再执行。

## 工作目录与脚本（形态 D / E 的中间产物）

每个取回任务用一个**临时工作目录**，方便失败重试，不污染 Vault。完成后自动清理（用户明确说"保留原始数据/视频"才留着）：

- **抖音·视频**：`<TMP>\dy-<随机后缀>\`——`detail.json`、`meta.json`、`ingest_meta.json`、`subtitles.txt`（有官方字幕时跳过音轨下载）或 `audio.mp3` + `transcript.txt` + `transcript_numbered.txt`、`plan.json`、`dy-direct.err`（直抽失败时才生成）；传 `--save-video` 时才留 `video.mp4`
- **抖音·图文**：`<TMP>\dy-<随机后缀>\`——`detail.json`、`meta.json`、`ingest_meta.json`、`images-manifest.tsv`、`plan.json`
- **文稿·录音**：`<TMP>\tp-<随机后缀>\`——`transcript.txt`、`transcript_numbered.txt`、`ingest_meta.json`、`plan.json`

> `<TMP>` = 临时根目录。优先 `C:\tmp\`，不存在时改用 `%TEMP%`（`ingest.py` 自动选择）。

所有脚本按 `python "$SKILL_DIR/scripts/<名>.py"` 调用，不写死绝对路径。`$SKILL_DIR` = `~/.agents/skills/nb-vault-save`（Windows 为 `%USERPROFILE%\.agents\skills\nb-vault-save`；`~/.claude/skills/nb-vault-save` 是指向它的 junction）。

> [!tip] 高速转写三级梯队（详见 `references/local-env.md`）
> `transcribe.py` 与 `ingest.py` 默认 `--backend auto`，**任意 Python 解释器直接调用均可**：
> 1. **Groq 云端 `whisper-large-v3-turbo`**（免费 8 小时/天，200×~300× 实时率，10 分钟视频 2~4 秒；Key 读环境变量 `GROQ_API_KEY` 或外置 `%USERPROFILE%\.nb-vault-save\config.json`，绝不放 skill 目录内）
> 2. **本地 `sherpa-onnx` SenseVoiceSmall (int8) 多核并行**（无 Key / 断网 / 限流时自动回退，~25×~40×，零漏段、不复读、天然简体；当前解释器缺包时自动转调 `whisper-venv`）
> 3. **`faster-whisper` CPU int8**（终极保底，自动转调 `whisper-venv`）

## 高速 2 轮标准流（形态 D / E 首选）

**核心原则**：不要分 5 轮手调零散脚本，也不要让大模型逐字重写几千字逐字稿或手动 patch `Raw-Index.md`。整条任务压成 **2 轮**：

### 第 1 轮：一键取回（`ingest.py`）

```powershell
python "$SKILL_DIR/scripts/ingest.py" "<链接/口令/多链接文本>" --vault "<Vault>"
# 本地录音或文稿：
python "$SKILL_DIR/scripts/ingest.py" --file "<本地音频或文稿路径>" --vault "<Vault>"
```

`ingest.py` 在单进程内并发完成：短链展开 + **24h 缓存 `ttwid`** 抓 SSR（视频失败自动走 `capture.py` 兜底）→ 自动判 `video / note`：
- **视频**：有官方字幕则**直接跳过音轨下载与转写**；无字幕则优先拉 `480p/540p` 低码率流直抽 `audio.mp3` → 走三级转写梯队产出 `transcript.txt` + 带行号与 `MM:SS` 的 `transcript_numbered.txt`
- **图文**：8 线程并发下载全部原图到 `90 Attachments\douyin-<id>\`（按 magic bytes 定扩展名、逐张校验字节数）并产出 `images-manifest.tsv`
- **附带返回**：JSON 摘要内已包含 `meta`、文案/图片路径，以及 `Raw-Index.md` 现有聚类清单（**无需再单独读 `Raw-Index.md`**）

### 第 2 轮：轻量规划 + 毫秒级组装落盘（`assemble.py`）

- **视频 / 录音 / 文稿（D2 / E）**：
  1. 读 `transcript_numbered.txt`（或 `subtitles.txt`），对照 `references/terms.md` 与上下文做术语校对与语义切章
  2. 只写一份 300~500 tokens 的轻量 `<工作目录>\plan.json`（用 `write_file`）：
     ```json
     {
       "title": "精炼标题（可省，默认取 meta.desc 清理非法字符）",
       "cluster": "从 raw_index_clusters 选最贴近的，或新建",
       "cluster_one_liner": "一句核心命题定位句（用于 Raw-Index 聚类区）",
       "replacements": {"误听词": "正确词"},
       "uncertain_terms": ["存疑专名（无则空数组）"],
       "chapters": [
         {"start_sec": 0, "title": "章节名（不带时间戳）", "summary": "20~40字主命题要点，不复述案例"}
       ],
       "diagram_md": ""
     }
     ```
     （无时间戳纯文稿可用 `start_line` 替代 `start_sec`）
  3. 跑一条命令自动完成**全文组装 + 免费 Groq 并发精修（`qwen/qwen3.8-27b` 纠错/去口吃/标点/适度加粗，防偷懒字数护栏，无 Key 自动回退本地拼装）+ 落盘 + 同步 `Raw-Index.md`（含查重）+ 清理工作目录**：
     ```powershell
     python "$SKILL_DIR/scripts/assemble.py" --workdir "<工作目录>" --plan "<工作目录>\plan.json" --vault "<Vault>"
     ```
     （用户显式给路径时加 `--out "<目标路径>"`；要保留临时目录加 `--keep-workdir`；需纯原文不精修加 `--polish none`）

- **图文笔记（D1，并发批量看图）**：
  1. **在同一轮并行调用多个 Read 工具**一次性读完所有原图（不缩图、不逐张串行往返；超 12 张可分两批并行），忠实转写每张图文字（保留顺序、重点加粗、原文错字不代改）
  2. 写 `<工作目录>\plan.json`（含 `title`、`cluster`、`cluster_one_liner`、`sections: [{"nn":"01","text":"..."}]`）后调 `assemble.py` 一次完成图文落盘 + 同步 `Raw-Index.md` + 清理

## 单步脚本与失败阶梯（仅排障/按需单跑）

原有独立脚本（`resolve.py` / `fetch_http.py` / `download.py` / `note_images.py` / `transcribe.py` / `verify.py`）均保留兼容并已内置加速（`ttwid` 缓存、官方字幕跳过音频、低码率直抽、`note_images` 8 线程并发、`transcribe` 三级梯队）。

**失败阶梯**：HTTP 失败（WAF / ttwid 失效）→ `fetch_http.py` 自动重注册 ttwid 重试一次 → 视频自动交 `capture.py`（Playwright）兜底，并在汇报注明；图文无 Playwright 兜底，直接报告卡在哪一步与响应特征，不静默降级。

## 术语校对（LLM 纠错，形态 D2 / E 共用）

Whisper 对专有名词容易听错（"答疑社群→大医社群"、"公域→公寓"）。**这一步是 LLM 的活，不是脚本的**：读 `references/terms.md` 的常见误听对照表，结合内容自身线索（视频标题/简介/评论区高频词；文稿的文件名/首句/上下文），在**写最终 md 时内嵌完成校对**。只在有把握时改；存疑的保留原文并在交付时列出。

**先推断，再重转**：大部分专名靠上下文就够——`Kornel + 全美第一酒店管理学院` = Cornell，`VR 音游 + Big Saber` = Beat Saber，`the memtest + 那本非常薄的书` = The Mom Test。**只有无解的人名/产品名才值得重转**，别为每个音译词起一次转写。确需核实就批量跑一次：

```bash
python "$SKILL_DIR/scripts/verify.py" <工作目录>/audio.wav <输出> 96-102 590-606 700-712 --prompt-file <术语表>
```

一次加载模型转完所有窗口（4 个窗口约 10s；逐个起进程光加载就要 6-10s/次）。输出按 `=== start-end s ===` 分段、带绝对时间戳，可直接替换回主稿。英文素材不要指望 verify 的默认语言（见 `references/troubleshooting.md`）。

## 产出约定（形态 D / E）

文案结构统一按 `references/polish_prompt.md`；本 skill 附加的 Vault 规则：

- 不加 `#` H1（文件名即标题）；不堆 frontmatter（caller 显式给的保留）
- 图文笔记：正文为 `### 图 N` 逐图忠实转写；视频/录音：章节要点（带 `MM:SS`）+ 逐字稿 + 可选关系图
- 抖音模式顶部 `> [!info]` callout：作者/发布时间/数据/链接/文案来源（官方字幕 or Whisper or 图文OCR）；文稿模式简化为「来源 / 字数 / 是否转写」
- **图片附件统一落 `90 Attachments\douyin-<id>\douyin-<id>-NN.<ext>`**（`90 Attachments` = Obsidian `attachmentFolderPath` 配置目录；按 aweme id 命名，笔记改名/换目录都不影响引用），扩展名以 `images-manifest.tsv` 为准，笔记内 `![[douyin-<id>-NN.<ext>]]` 引用（Obsidian 按名解析）。**不建 `Raw\assets\` 本地附件目录**——附件一律进 `90 Attachments/`，不随笔记建平行的 `assets/` 子目录

## Operations

| 动作 | 工具 | 何时 |
|---|---|---|
| 新建笔记 | `write_file` | 文件不存在 / 显式覆盖 |
| 全量改写 | `write_file` | 已有内容要整体重写 |
| 定点追加/替换 | `patch` | 有稳定锚点的局部修改 |
| 追加章节 | `patch` 锚定最后一个 `##` 标题后插入 | 在文末加新一节 |

不知道用哪个 → 默认 `write_file` 全文写入（最安全）。

## 写入与 Raw 索引同步

**文件名**：抖音链接 → `{标题}-抖音文案.md`；录音/文稿 → `{标题}-文稿梳理.md`；其余 → caller 决定。标题清理 `/\:*?"<>|` 非法字符，**含全角变体（`：`〈〉"" 等）**——全角冒号 `：` 必须替换（实测经文件工具落盘会被归一为半角 `:`，Windows 把后半段建成 NTFS ADS：主文件 0 字节、正文藏进隐藏流），建议用 `·` 代替，超长截断到 40 字左右。

**查重**：写入 Raw 前先查 `Raw-Index.md` 清单是否已有同名笔记（同一抖音链接会生成同名文件）——已存在 → `write_file` 全量改写内容，**索引不加行、统计不增**；不存在 → 正常新建并登记。

写入目标是 `00-Inbox\Raw`（显式指定或默认落入）时，写完笔记**必须**同步 `00-Inbox\Raw-Index.md`，用 `patch` 定点编辑，不全文重写：

1. **完整文件清单**：按时间倒序把新行插到表头下第一行——`| [[文件名]] | 主题聚类 | 录入日期 |`。**无序号列**：有序号就得每次全表重排，无序号则插入是真正的单行 patch
2. **按主题聚类**：归入最贴近的聚类，附一句核心命题定位句；没有合适的 → 新建聚类小节
3. **统计**：笔记数量 +1，更新「最后更新」日期
4. 写入**非 Raw** 路径 → 不动索引；`90 Attachments\` 下的图片附件不进索引

索引文件不存在 → 按「统计 / 完整文件清单 / 按主题聚类 / 处理流程 / 已处理 / 维护」骨架重建后登记，不跳过。文件名含 `.md` 以外的扩展名（如 `.js`）双链保留扩展名。

## 格式规则：Frontmatter / Wikilinks

- **Frontmatter**：caller 给的字段全保留；缺常用字段（`date`、`tags`、`status`）**不补**，留给 caller；用 `---` 包围紧贴第一行
- **Wikilinks**：caller 给的 `[[...]]` **不动**；给了文件路径没补 `.md` 的按 Obsidian 约定补上；不主动建 backlink / MOC 索引——超出本 skill 范围

## After write — report

每次写完必须汇报：

1. **位置**——Obsidian 里**首选用双链** `[[文件名]]`（可带目录：`[[00-Inbox/Raw/文件名.md]]`），点击即打开，这是本机唯一实测可点的写法。
   - 绝对路径 Markdown 链接（形如 `"[名]"` 接 `"(D:/...)"`）在本客户端点不开，空格编码成 `%20` 更会失效——不要写；需要机器可读路径时单独用代码块给出。文件名带 `·`、全角括号、空格时双链原样写、不转义。
2. **字节数**（确认非空）
3. **做了什么动作**（新建 / 全量改写 / 定点 patch / 追加章节）
4. **Frontmatter 是否完整**（缺哪些字段）
5. 用户明确要求更新其他 Index 或 MOC 时，交 `nb-vault-tender` 提供对应变更预览。本 Skill 不代写。
6. **Raw 索引**：是否已同步（清单行 / 聚类 / 统计数字）；查重命中时说明"改写已有笔记，索引未动"
7. **形态 D / E 取回情况**：图文张数与存放目录、每张是否识别成功（`images-manifest.tsv`）；视频/录音的文案来源（官方字幕 / Whisper / 文稿）与术语存疑项；多链接给清单（链接 → 文件名）；工作目录是否已清理

汇报里出现的每个 Vault 内文件（笔记、索引、附件目录）都按第 1 条给双链；临时工作目录、脚本这类 Vault 外路径直接写代码块文本即可。多文件就列成清单，不要混在句子里。

## Constraints

- **永远不用 `cat` / `echo` / heredoc**——文件工具比 shell 重定向安全，且路径含空格不出错
- **绝不猜路径**——拿不到 vault 绝对路径就问
- **汇报位置必须可点击**——Obsidian 里用 `[[文件名]]` 双链（可带 `00-Inbox/Raw/` 目录前缀），不写裸文件名、不写绝对路径 Markdown 链接；用户要能点一下直接打开
- **链接里不做任何转义**——空格原样保留（不写 `%20`）、不加尖括号、不套反引号；用户说点不开时，第一反应是换成双链，而不是继续调 Markdown 链接格式
- **绝不替 caller 决定命名/归位/MOC**——只按给定信息写入，拿不准就问
- **抖音抓取优先纯 HTTP**（ttwid + 分享页 SSR）；Playwright 仅作视频兜底，不用于图文；用了兜底要在汇报里注明
- 写完**不要**自动归档到 PARA 目录、不要挂 MOC、不要改文件名——文件落在给定的（或默认的 Raw）路径，后续怎么归由 caller 决定
- **不删除任何笔记或资源文件**，不清空 `.trash/`
- **不扫描禁区与冻结区**：严禁读取、扫描、引用或写入 `00-Inbox/BrAn.KE` 整个目录、回收站（`.trash/`）、`40-Archives/` 冻结区或任何凭证；非明确要求不扫描 `00-Inbox/Raw/` 以外目录
- **不跨 PARA 移动/重命名已有笔记**；用户要求移动时列出候选方案让用户决定

## 参考文件

| 文件 | 内容 | 何时读 |
|---|---|---|
| `references/douyin-http.md` | ttwid 注册、分享页 SSR、判错表、图片下载与代理坑 | 形态 D 动手前 |
| `references/polish_prompt.md` | 文案结构规范（章节要点 / 逐字稿 / 关系图） | 写稿前 |
| `references/template.md` | 笔记骨架模板 | 不确定结构时 |
| `references/terms.md` | 常见误听对照表 + initial_prompt 偏置 | 术语校对时 |
| `references/local-env.md` | 本机解释器路径、CT2 版本钉法、GPU 不可用 | 报依赖/段错误时 |
| `references/troubleshooting.md` | 按现象的排障清单（图片 / 音轨 / 转写 / 代理） | 出错时 |
| `references/examples.md` | 七种形态的调用范例（含完整命令行） | 拿不准顺序时 |

## 调用方式

```
caller 给：目标路径（可选）+ 标题（可选）+ 链接 / 录音 / 文稿
        → nb-vault-save 取回 · 转写 · 整理
        → 写入目标路径（没给路径 → 落 Raw）
        → 报告路径、字节数、动作、文案来源
```

形态 D / E 取回的内容没给路径时统一落 Raw；素材怎么归档、放到哪个 PARA、挂不挂 MOC，由 caller 后续决定。

## 维护约定（迭代必读）

对本 skill 的脚本 / 参考文档做过任何修改、排障或优化后，**在 `CHANGELOG.md` 顶部追加一条**（日期 / 背景与踩坑 / 改了什么 / 解决了什么 / 遗留事项），让下次迭代不用重新踩坑。此文件仅供维护迭代，运行时不读取。版本演进史只写 CHANGELOG，**不回填 SKILL.md**。
