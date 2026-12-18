# nb-vault-save 迭代记录

> 仅供维护迭代参考，**运行时不读取**。约定：每次改脚本/文档/排障，在顶部追加一条（背景与踩坑 → 改了什么 → 解决了什么 → 遗留）。

---

## 2026-12-18 · v0.8.2：知识库新目录口径与能力交接对齐（零改动 v0.8.1 脚本）

### 背景

配合知识库目录治理升级，需要对齐 `SKILL.md` 与 `evals/evals.json` 的目录地址、交接边界声明，并消除 `validate_skill_project.py` 对文档行内链接示例的 2 处误报；同时按用户明确要求，**完整保留 v0.8.1 实测通过的视频下载、解析、三级高速转写与 Groq 并发精修脚本，一字不改**。

### 改了什么

- **`SKILL.md`**：新增 `metadata.nb-handoff`（声明输入、产出、边界与交给 `nb-vault-tender` / `Bacon` / `nb-dialogue-capture` / `nb-question-index` 的分工）；对齐新目录口径（`00-Inbox/Raw/`、`90 Attachments/`、`10-Projects/`、`20-Areas/`、`21-计算机指南/`、`30-Resources/` 迁并后停用、`40-Archives/` 冻结、`50-MOC/`、Binder 仅按需只读，以及 `00-Inbox/BrAn.KE` / 回收站 / 冻结区 / 凭证红线）；修正第 176 行行内绝对路径链接示例写法以通过校验器。
- **`evals/evals.json`**：将旧名称 `nb-transcribe-note` 与过时路径 旧版 Inbox 路径示例 更新为 `nb-vault-save` 与 `00-Inbox/Raw/`。
- **`CHANGELOG.md`**：修正第 464 行历史条目中的行内链接示例写法以通过校验器。
- **`scripts/*` 与 `references/*`**：全部保持 v0.8.1 原版，逐字节未改动。

---

## 2026-12-18 · v0.8.1：同 Key 免费 Groq 并发正文精修（补齐 2A 正文润色差距）

### 背景

对比旧版成品与 v0.8.0 2A 机械拼装正文，发现 2A 在「偶发同音错字（路口→入口/内侧→内测）、口吃重复（下载下载）、引号破折号、核心短语加粗」上略逊于主模型全文润色。

### 改了什么

- **新增 `scripts/polish_groq.py`**：复用同一免费 `GROQ_API_KEY`，默认调用 Groq 免费 `qwen/qwen3.8-27b`（~485 tok/s）按章分块并发精修（max_workers=3）；遇 429 自动零等待溢出到 `openai/gpt-oss-120b`（`reasoning_effort="low"`），整池均满时读 `retry-after` 短暂退避重试；内置防偷懒字数护栏（返回字数 <70% 或 >138% 自动回退本地拼装原文），绝不丢字、不脑补未确认专名。
- **升级 `scripts/assemble.py`**：新增 `--polish auto|groq|none`（默认 `auto`，有 Groq Key 自动并发精修；图文模式不动逐图忠实转写）；加固 `Raw-Index.md`「最后更新」行正则，不再依赖原行尾部空白。
- **加固 `scripts/ingest.py` & `scripts/fetch_http.py`**：将当前视频标题/简介或录音文件名自动注入转写 `prompt` 前置（源头显著提升专名识别率）；为 `ttwid` 缓存读写加 `threading.Lock` + 临时文件 `os.replace` 原子写，防止多链接并发竞争。

### 实测结果（同条 14:16 视频 `7712371455731780915`）

- `ingest.py`（命中 `ttwid` 缓存）：元数据 **2.61s** + 拉音轨 **14.02s** + Groq 转写 **8.78s** = **25.43s**
- `assemble.py --polish auto`（6,000 字 7 块并发精修 + 落盘 + Raw-Index 同步 + 清理）：**11.13s**
- **14 分钟长视频端到端总计 ~36.6s**，成稿可读性（去口吃、上下文纠错、标点分段、核心短语加粗）追平旧版主模型全文润色。

---

## 2026-12-18 · v0.8.0：全链路极速重构（1A+2A+3X）——三级转写梯队 + 一键取回 + 毫秒级组装

### 背景

在无 CUDA 的老多核机器（Xeon E5-2666 v3 + AMD RX 580）上，一条 10~15 分钟无字幕抖音视频全流程需 **12~20 分钟**：
- 85% 耗时卡在 CPU 单流跑自回归 `faster-whisper medium`（14:16 视频需 15~20 分钟）；
- 10% 耗时卡在主大模型逐字复写几千字全文 + 手动 patch `Raw-Index.md`；
- 剩余耗时来自多轮起进程、重复展开短链、无 `ttwid` 缓存、有官方字幕仍继续下音轨、`note_images.py` 串行下载等冗余 IO。

### 改了什么

1. **新增三级高速转写梯队**（`scripts/asr_groq.py`、`scripts/asr_local_fast.py`、升级 `scripts/transcribe.py` & `scripts/verify.py`）：
   - **Tier 1**：Groq 免费云端 `whisper-large-v3-turbo`（200×~300×，每天免费 8 小时；纯标准库零依赖，自动 mp3 压缩与超长音频切片并发；Key 外置读 `GROQ_API_KEY` 或 `%USERPROFILE%\.nb-vault-save\config.json`，绝不放 skill 目录内防发布泄露）。
   - **Tier 2**：本地 `sherpa-onnx` + `SenseVoiceSmall` (int8) 多核并行（模型外置 `%USERPROFILE%\.nb-vault-save\models\`；24s 能量谷值软切片不丢弃垫乐段、多进程吃满 10 核 20 线程、token 级精确时间戳、天然简体、不复读）。
   - **Tier 3**：原 `faster-whisper` 兜底；`transcribe.py` 支持任意 Python 解释器调用并自动跨解释器转调 `whisper-venv`；同步修复 `verify.py` 的 V1（无 CPU 回退）与 V2（硬编码 `language="zh"`）遗留问题。
2. **新增一键并发取回管线 `scripts/ingest.py`**：合并短链解析、SSR 抓取（24h 缓存 `ttwid`）、音频/图文下载与转写为单条命令；多链接进程内全并发；附带输出 `Raw-Index.md` 现有聚类清单与带 `MM:SS` 的 `transcript_numbered.txt`。
3. **新增毫秒级组装器 `scripts/assemble.py`（方案 2A）**：LLM 仅输出 300~500 tokens 的轻量 `plan.json`（标题/聚类/章节起点与一句话要点/术语替换表/可选关系图），脚本 ~0.24s 完成术语词边界替换、自然段合并、去时间戳、全角冒号安全落盘、机械同步 `Raw-Index.md`（含查重）与清理临时目录（兼容 PowerShell UTF-8 BOM）。
4. **底层 IO 加速**：
   - `scripts/download.py`：有官方字幕且非 `--save-video` 直接跳过音轨下载；直抽优先 `480p/540p` 低码率流 + 支持 `--format mp3`（体积缩 8 倍）。
   - `scripts/fetch_http.py`：24h `ttwid` 本地缓存（`%TEMP%\nb-vault-save-ttwid.json`），失效自动重注册。
   - `scripts/note_images.py`：改为 8 线程并发下载 + `requests.Session` 连接池复用。
   - `scripts/netenv.py`：进程内幂等防重，本地死代理探测超时 1.5s → 0.4s。
5. **文档更新**：更新 `SKILL.md` 为 2 轮极速标准流（图文改为单轮并发批量读图），更新 `references/local-env.md`。

### 实测验证（同一条 14 分 16 秒 / 856.1s 真实抖音视频 `7712371455731780915`）

| 环节 | 改前 | 改后实测 | 提速 |
|---|---:|---:|---:|
| 语音转写（Tier 1：Groq `whisper-large-v3-turbo`） | ~900–1200s（medium CPU） | **9.69s**（88.4× 实时率，3.27MB mp3 直传） | **~95× ~ 120×** |
| 语音转写（Tier 2：无 Key 本地 `sherpa-onnx` SenseVoice） | ~900–1200s | **20.25s**（42.3× 实时率，5w×4t） | **~45× ~ 60×** |
| 端到端一键取回 `ingest.py`（抓元数据 5.18s + 拉音轨 25.31s + Groq 9.69s） | ~1000–1300s | **40.19s**（14 分钟视频；有官方字幕约 5s） | **~25× ~ 32×** |
| 全文组装 + 落盘 + Raw-Index 同步（`assemble.py`） | ~60–120s（主模型逐字重写） | **0.24s**（237ms，15.3KB 笔记 + 查重通过） | **~250× ~ 500×** |

### 遗留

- 已于 `~/.nb-vault-save/config.json` 配置免费 Groq API Key（Tier 1 默认生效，异常时自动回退 Tier 2 本地 42× 高速兜底）。

---

## 2026-12-05 · v0.7.0：内置图文图片下载器 + 兜底降码率 + SKILL.md 瘦身 40%

### 背景

一次双链接任务（一条 614s 视频 + 一条 11 图图文）跑完后复盘 token 账本，暴露三个结构问题：

1. **图文没有下载脚本**：`fetch_http.py:145-147` 只打印「图文图片: N 张（从 detail.json images[].url_list 下载）」就结束，真下载每次由 LLM 现写一次性脚本。本次那份带 Pillow 转码的脚本用完即删，下次还得重写。
2. **直抽失败无记录**：`download.py` 回退兜底时把 `errs` 留在内存里，临时目录一删就无从查证「为什么直抽失败」；且兜底复用 `quality_candidates` 先要原始分辨率——为一条音轨下了 **317MB / 1920×1440** 的源片。
3. **SKILL.md 臃肿**：267 行 / 23.8KB ≈ 6.5K tokens，每次触发全量加载；其中约 3K 是排障、范例、本机环境与版本演进史，且 Raw 索引规则、`90 Attachments` 规则、「不要手写 meta.json」各有重复。

### 踩到的坑

| # | 现象 | 根因 |
|---|---|---|
| E1 | `read_image` 报 "extension declares image/jpeg, but the bytes use a different image format" | 抖音 CDN 返回 **WebP 字节**但扩展名假 `.jpeg`；`douyin-http.md:63` 早写了应对法（请求带 `Accept: image/jpeg`），但下载那步没有脚本可用，手工脚本没带 |
| E2 | 用 Pillow 把 11 张 WebP 转成 JPEG 后才可读 | 这是**补救不是解法**：重编码有损，且同画质 WebP 通常比 JPEG 小 25–35%，转完反而变大 |
| E3 | 兜底下 317MB mp4 抽完音轨立刻删 | 兜底只要音轨，却按 `--save-video` 的画质阶梯取原始分辨率 |

### 改了什么

- **新增 `scripts/note_images.py`**：读 `detail.json` 的 `images[].url_list`（含 `download_url_list` 备选、多镜像去重保序）→ 带 `Accept: image/jpeg` + `Referer` 请求 → **按 magic bytes 定扩展名**（jpeg/png/webp/gif/heic），不信 Content-Type 也不信 URL 后缀 → 落 `90 Attachments\douyin-<aweme_id>\douyin-<aweme_id>-NN.<ext>` → 写 `images-manifest.tsv` → 打印可直接粘进笔记的 `![[...]]` 块 → 逐张校验（<5KB 视为风控页/空响应，张数不足非零退出并列明缺口）。入口调 `netenv.ensure_direct_if_proxy_dead()`。同序号旧扩展名文件只 warn 不删（遵守「不删除资源」约束）。
- **`scripts/download.py`**：① 直抽失败时把 `errs[-12:]` 落 `<工作目录>\dy-direct.err`；② 新增 `low_quality_candidates()`（720p→540p→480p→原地址），兜底改 `download_video(url, video_path, None, low=True)`，不再要原始分辨率、也不再报分辨率告警。
- **SKILL.md 拆分**：新增 `references/local-env.md`（解释器路径、CT2 4.4/4.5 可用 4.9 必崩、setuptools==75.6.0、av==13.1.0、GPU 不可用）、`references/troubleshooting.md`（原「常见问题处理」12 条 + 图片/代理坑）、`references/examples.md`（原 7 例 + 带完整命令行）；正文只留指针。删除「Related」版本演进史、D1 的 ttwid 要点复述，去掉三处重复。D1 改为「`fetch_http` → `note_images` → 逐图读 → 写」，不再讲手工下载配方。

### 解决了什么

- 图文下载从「每次现写脚本」变成一条命令，且自带 WebP 名实不符、0 字节、代理死链三道防护。
- 兜底流量从「源片级」降到「转码版」，且失败可复查（`dy-direct.err`）。
- SKILL.md 267 行 / 23.8KB → **214 行 / 18.2KB**（≈6.5K → 5.0K tokens，降约 23%）；排障、范例、本机环境改为按需读。
  - **首次估的 40% 没做到**：剩下的骨架（两种形态的流程、索引同步、汇报规则、约束）都是执行时必须常驻的；再往下压就只能靠频繁跳 references 来回读，反而更贵。要再降得先改流程本身（例如把 D1/D2 的细节整体搬进 examples 当「配方」），留待需要时再做。

### 遗留

- `verify.py` 仍硬编码 `language="zh"`、仍无 CPU 回退（V1/V2 未修，见 2026-11-27 条目）。
- `note_images.py` 未做图片尺寸/EXIF 校验；`--min-bytes` 对超小图标型长图可能误判，目前只影响提示不影响落盘。
- 未跑跨模型 eval；本次改动以真实图文链接冒烟验证为准。

---

## 2026-11-27 · 30 分钟英文视频转写排障：verify.py 硬编码 language="zh" + 无 CPU 回退

### 背景

保存一条 30 分 26 秒的**全英文**抖音视频（作者「肖恩君Sean」，`aweme_id=7674444484993699098`，主题是五种 Agent 记忆架构）。抓取链路一次通过（`resolve.py` → `fetch_http.py` → `download.py` 直抽音轨 55.7MB / 1826.4s，无官方字幕），主转写 `transcribe.py --cpu --model medium` 耗时约 28 分钟、产出 1171 段，**主稿是干净的英文**。卡点全在 `verify.py` 补录环节。

### 踩到的坑

| # | 现象 | 根因 | 解法（本次未改代码，仅记录） |
|---|---|---|---|
| V1 | `verify.py` 一跑就 `RuntimeError: CUDA failed with error CUDA driver version is insufficient for CUDA runtime version` | `verify.py:60` 默认 `device="cuda"`，**没有 transcribe.py 那样的无 GPU 自动回退**，本机无独立显卡直接崩 | 显式加 `--cpu --model medium`（`--model auto` 在 CPU 下也会选 medium，可省） |
| V2 | verify 窗口输出全变成中文（音频明明是英文），且同一句中文复读上百次 | `verify.py:80` **硬编码 `language="zh"`**，强制把英文音频识别成中文；主稿 `transcribe.py` 是自动检测语言，所以不受影响 | 英文素材不要依赖 `verify.py` 的默认语言；临时办法是转写窗口后按上下文人工还原，或改脚本加 `--language` 参数 |
| V3 | verify 传 `--prompt-file`（中文 initial_prompt）时复读塌陷更严重，实测 26 秒窗口塌成同一句中文重复 100+ 次 | 中文 prompt 与 `language="zh"` 叠加双重偏置 | **verify 补录时不要传中文 prompt-file**；不带 prompt 的那次反而给出了可用英文 |
| V4 | 主稿 1669.36–1673.44s 有 **4 秒整段空洞**未补 | `transcribe.py` 的覆盖度兜底只查 **>8s** 空洞，4 秒级漏网 | 单点缺口用 `verify.py` 单独开窗重转（见 V1/V2 的参数） |

### 可复用配方（本机，无 GPU）

```powershell
& "$env:USERPROFILE\.dsh\whisper-venv\Scripts\python.exe" "<SKILL_DIR>\scripts\verify.py" audio.wav out.txt 1665-1678 --cpu --model medium
```

**注意：主稿（`transcribe.py`）的中文 prompt-file 不影响英文视频输出；出问题的是 verify 窗口模式。** 下次给英文长视频补录，直接带上 `--cpu --model medium`、先不带 `--prompt-file` 试一次。

### 遗留

- `verify.py` 建议加 `--language` 参数（默认 `auto`），并像 `transcribe.py` 那样在无 GPU 时自动回退 CPU。
- `transcribe.py` 的覆盖度兜底阈值（>8s）是否应下调到 ~3s，待观察误报成本。

---

## 2026-11-18 · D2 变体：无口播 BGM-only 视频 + 转写环境再排障（ct2 4.5.0 亦可用）

### 背景

保存一条 2 分钟抖音视频（作者「一杯甜周（AI版）」，`aweme_id=7705765766158732580`，话题「用 vibecoding 做生日网站」）。抓取链路（`resolve.py` → `fetch_http.py` 纯 HTTP → `download.py --save-video`）一次通过，卡点仍在转写：**DSH 自带 python 的 faster_whisper 一加载模型即段错误**（`ctranslate2 4.9.0`，exit code `-1073741819` / 0xC0000005）。

### 踩到的坑

| # | 现象 | 根因 | 解法 |
|---|---|---|---|
| E1 | 用 DSH 自带 python 跑 `transcribe.py` 必崩 | DSH runtime 里已装的 `ctranslate2` 是 4.9.0，本机加载即段错误（与 2026-11-17 同因） | 用独立 venv 且钉版本：`ctranslate2==4.5.0` + `setuptools==75.6.0` + `av==13.1.0` + `faster-whisper==1.2.1` |
| E2 | 新建 venv 时 `pip install ctranslate2==4.5.0` 装完仍报 `ModuleNotFoundError: pkg_resources` | ct2 4.5.0 仍 `import pkg_resources`，新版 setuptools 已移除该模块 | 同 venv 内钉 `setuptools==75.6.0` |
| E3 | 建 venv 慢（pip 解析依赖久） | pip 求解 + 下载慢 | 用 `uv venv` + `uv pip install`（`%LOCALAPPDATA%\uv\uv.exe`），秒级完成 |

### 可复用的环境配方（本机，现成可用）

```powershell
# 首选：已建好并验证过
& "$env:USERPROFILE\.dsh\whisper-venv\Scripts\python.exe" "<SKILL_DIR>\scripts\transcribe.py" audio.wav transcript.txt --cpu --model medium --prompt-file prompt.txt
# 备选（CHANGELOG 2026-11-17 配方，ct 4.4.0 + av 13.1.0，已验证存在）
& C:\tmp\fw-venv\Scripts\python.exe "<SKILL_DIR>\scripts\transcribe.py" audio.wav transcript.txt --cpu --model medium --prompt-file prompt.txt
# 重建（uv，秒级）
uv venv "$env:USERPROFILE\.dsh\whisper-venv"
uv pip install --python "$env:USERPROFILE\.dsh\whisper-venv\Scripts\python.exe" "ctranslate2==4.5.0" "setuptools==75.6.0" "av==13.1.0" "faster-whisper==1.2.1"
```

**结论：`ctranslate2` 4.4.0 与 4.5.0 在本机都可用，4.9.0 必崩。** 下次跑形态 D 直接用上面两个现成 venv，不要再从零排障，也不要用 DSH 自带 python。

### 新形态：D2 变体「无口播 BGM-only 视频」

本片全片**没有任何人声口播**，BGM 是作者 AI 创作的原声歌曲（Whisper 转出来 49 段全是歌词，含对林俊杰《1000年以后》的引用）。此时：
- 逐字稿 = 歌词，**不要当作口播文案去做章节切分**；
- 正确做法＝**以简介全文为主体文案**（抖音简介往往比口播信息密度更高），Whisper 转写只用来标注「原声歌词」并作为补充；
- 章节要点靠**抽帧看画面**（ffmpeg 抽 6~8 帧：3/12/28/45/62/85/100/115 秒）反推环节顺序。本次据此还原出 6 个环节：许愿开场 → 胶卷日常 → 世界地图航线 → 刮刮乐彩票 → 拍立得「再来一张」→ 最后一关「去门口看看」。

### 改了什么

- `CHANGELOG`：新增本条；SKILL.md 环境段补上两个现成 venv 路径与 uv 重建命令（下次直接复用）。

### 遗留

- `install.py` 仍可能把 `ctranslate2 4.9.0` 装进 DSH 自带 python（必崩路径）；建议 install.py 钉 `ctranslate2<=4.5.0` + `av==13.1.0`，或改为直接建独立 venv。
- 形态 D 判别「无口播」目前靠人工看转写内容，可加一条 heuristic：转写文本与简介重合度极低且时长接近全片 → 判为 BGM-only。

---

## 2026-11-17 · 转写环境排障：本机 ctranslate2 段错误 / PyAV 不兼容 / 无 D 盘

### 背景

保存一条 43 分钟的抖音视频（作者「骄阳（短视频咨询）」，`aweme_id=7701579268198829321`）。抓取链路一切正常（`resolve.py` → `fetch_http.py` 纯 HTTP 拿到元数据 → `download.py` 直抽音轨 78.9MB），**卡在转写这一步**：本机（Intel Xeon E5-2666 v3，10 核 20 线程，31.9GB 内存，**无 GPU**）跑 `transcribe.py` 必崩。

### 踩到的三个坑

| # | 现象 | 根因 | 解法 |
|---|---|---|---|
| E1 | `WhisperModel(...)` 一加载模型就进程崩，exit code `-1073741819`（0xC0000005 访问冲突） | **ctranslate2 4.9.0 在本机加载模型即段错误**。tiny/medium × int8/float32 全崩；单独测 `tokenizers` 正常 → 崩溃点确定在 ct2 的模型加载，不是 whisper 侧 | 降级 `ctranslate2==4.4.0`（**必须在独立 venv 里装**，且需配套 `setuptools==75.6.0`：ct2 4.4.0 仍 `import pkg_resources`，新版 setuptools 已移除该模块） |
| E2 | `TypeError: open() got an unexpected keyword argument 'metadata_errors'` | **PyAV 19.x 与 faster-whisper 不兼容**（`faster_whisper/audio.py: decode_audio` 用的参数在 av 19 已删） | venv 内 `pip install "av==13.1.0"` |
| E3 | 脚本建工作目录失败 | SKILL.md 写死 `d:\tmp\`，**本机没有 D 盘** | 改用 `%TEMP%`（本机 `C:\tmp\`）；已把 SKILL.md 的 `d:\tmp\` 改成 `<TMP>` 并注明回退规则 |

### 可复用的环境配方（本机）

```powershell
# 独立 venv（DSH 自带 python 无 faster-whisper，且不要污染它）
& C:\tmp\fw-venv\Scripts\python.exe -m pip install faster-whisper "ctranslate2==4.4.0" "setuptools==75.6.0" "av==13.1.0"
& C:\tmp\fw-venv\Scripts\python.exe "<SKILL_DIR>\scripts\transcribe.py" audio.wav transcript.txt --prompt-file prompt.txt
```

- 速度：medium / int8 / CPU，**120 秒音频耗时 84.1 秒（约 0.7 倍速）**；43 分钟音频实测约 30 分钟转完，606 段，43.6KB。
- 无 GPU 时模型回落 medium 是对的；本次转写无空洞、无复读，未触发兜底路径。

### 改了什么

- `SKILL.md`：工作目录路径 `d:\tmp\` → `<TMP>`（附「D 盘不存在就用 `%TEMP%`」说明），形态 E 第 1 步同步。

### 遗留

- `install.py` 是否会自动装出可用 ct2 版本未知——本次是手工建 venv 绕过的；若下次跑 `install.py` 装到 ct2 4.9 + av 19，大概率复现同样的段错误，值得让 install.py 钉版本。
- 转写 43 分钟音频要 30 分钟，长视频建议提前把 `transcribe.py` 放后台跑。

---

## 2026-11-10 · 代码审查：2 个真 bug + 1 个改写时弄丢的功能（v0.6.9）

### 背景

用户要求做一次 code-simplifier 审查，明确「不要硬优化、不要改变已有功能、先给说明不改」。逐文件过了一遍（AST 扫死 import + 逐行读 + 实测复现），发现 3 个**会出错**的问题，不是风格问题。

### 改了什么

| # | 位置 | 问题 | 修法 |
|---|---|---|---|
| B1 | `scripts/transcribe.py:316` | **GPU 回退到 CPU 后 `compute` 仍是 `float16`**。第 328 行空洞补转 `load_whisper("turbo", device, compute)` 无 try/except → 直接崩；第 347 行复读修复有 try/except → 静默失效。实测 `ctranslate2.get_supported_compute_types('cpu')` = `{int8, float32, int16, int8_float32}`（**不含 float16**），`WhisperModel('medium', device='cpu', compute_type='float16')` → `ValueError: Requested float16 compute type...`。触发条件：GPU 转写失败 + 检测到 >8s 空洞——**兜底路径本身一崩就等于兜底失效** | 回退时同步 `compute = "int8"` |
| B2 | `scripts/download.py:273` | **`--save-video` 在目录已有音轨时静默不产出视频**。幂等早退写在 `save_video` 分支之前。实测：目录放合格 `audio.wav` + 假 `play_url`，跑 `--save-video` → 打印「音轨已存在」后 return，假 URL 都没报错。**先跑默认再补跑 `--save-video` 永远拿不到视频** | 早退加 `save_video` 例外；已有合格音轨时提示「仍需下载视频」并继续 |
| B3 | `scripts/download.py:253` | **`want_res` 恒为 `None`，「该档 720p < 源 2160p」告警从来没触发过**。v0.6.7 改写时从 `detail.json` 换成了 `meta.json`，但 `extract_meta()` 产出的 meta.json 只有 11 个字段、**没有 `video` 字段**，源分辨率只存在于 detail.json | 新增 `source_resolution(workdir)` 读 detail.json，两条分支共用 |
| R1 | `scripts/verify.py:17,21` | 死 import `subprocess`、`WhisperModel`（AST 全文件扫描确认从未引用） | 删除 |
| R2 | `scripts/download.py` | 死变量 `errs, best = [], None`，还配注释 `# best = (像素数, 路径)`，误导后来人 | 删除 |
| R3 | `scripts/download.py` | `want_res` 三行块在两处完全重复 | 提取为 `source_resolution()`，只算一次 |
| R4 | `scripts/download.py:301` | 注释编号重复（285 行已是 `# 3.`，这里又是 `# 3.`） | 改为 `# 4.` |

### 解决了什么

回归验证（B1 用 harness 强制 `_run` 抛异常模拟 CUDA 失败 + 强制 `detect_gaps` 返回空洞，精确命中第 328 行那条路径）：

| 用例 | 改前 | 改后 |
|---|---|---|
| GPU 失败回退 + 空洞补转 | `ValueError: Requested float16 compute type` 崩溃 | 回退成功，`[ok] 补回 2 段`，不崩 |
| 已有音轨再跑 `--save-video` | 静默跳过，无 video.mp4 | 正常下载，产出 video.mp4 |
| 低码率源告警 | 从不触发 | `[warn] 该档 720p < 源 2160p` 正常出现 |
| 正常路径（turbo + 复读自检） | — | 45s / 77 段，无异常 |
| `verify.py` | — | 删 import 后仍正常 |

### 遗留事项

- **新发现（未修，超出本次授权范围）**：空洞补转会插入**重复内容**。turbo 在某些提示词下会把 195.7–255.7s 切成带 30s 时间洞的两段（内容其实没丢），`fill_gaps` 补转时模型在孤立切片上把同一段输出两遍，其中一遍的时间戳塌成 0.02s，最终稿出现「同一段落连续出现两次 + 一个畸形零长段」。A/B 实测：长提示词 → 66 段无空洞；短提示词 → 2 个假空洞 + 重复；medium → 419 段无空洞。**这是 `fill_gaps` 的老问题，不是 v0.6.7/v0.6.9 引入的**，且已交付的两篇笔记用的是 medium 稿、不受影响。修法待定（拟：对补转结果做相邻文本去重 + 丢弃 <0.2s 的畸形段），需用户确认后再动
- 复读检测阈值（6 次 / 12 字 / 2s）仍只照两条样本定
- `--beam 1` 会明显提高复读概率，长口播别用
- ffmpeg 直抽依赖抖音放行 `-headers`，改策略就回退下载路径（兜底已在）

---

## 2026-11-10 · 章节要点写成了逐字稿的缩写版（v0.6.8）

### 背景

用户问「准备这个章节节点会不会很浪费时间」。复查两篇 16 分钟视频的产出：

| | 实际 | 规范 |
|---|---|---|
| 条目数 | 11 条/篇 | 3–6 条/篇 |
| 每条字数 | 60–120 字，含案例、引语 | 一句话 |

根因不是规范要求太多，是**执行时没按规范来**。而且写出来的内容与逐字稿大量重复（案例细节、关键引语都原样演了一遍），章节要点失去了「决定读不读」的导航作用，退化成「摘要」。

成本实测：约 2300 字 / 5–6 分钟。按规范应为约 600 字 / 1.5–2 分钟。

### 改了什么

| 位置 | 改动 |
|---|---|
| `references/polish_prompt.md` · 步骤 2 | 「3-6 个章节」→ **不硬卡数量**，按内容走（一般 4–8），判据是「能据此决定读哪段/跳过哪段」 |
| `references/polish_prompt.md` · 步骤 3 | 补三条硬约束：一条只写一个主命题、20–40 字、**不复述案例/引语/论证**；加正反例对照 |

### 解决了什么

章节要点回到「索引」定位：读者扫一遍要点就能决定跳哪段，细节去逐字稿里看。写作环节省约 4 分钟/篇，同时消除了要点与正文重复的质量问题。

### 遗留

- 已产出的两篇（`如何在AI时代找到真实并且有价值的需求`、`烧完数千亿Meta放弃元宇宙·伪需求为何难识别`）仍是用旧标准写的，内容没错只是偏长，**不返工**
- 条文里没给「最多几条」的硬上限——用户明确要求不要约束死，靠内容自然收敛

---

## 2026-11-10 · 两条 16 分钟视频存了 30 分钟：下载 16 次 / 转写重跑两遍（v0.6.7）

### 背景

用户存两条同作者（课代表立正）的 16 分钟口播，全程 30 分钟，其中抓取环节占 16 分钟。逐环节复盘：

| 环节 | 实际 | 应有 |
|---|---|---|
| 下载 | 16 次、约 1.5GB | 2 次、约 150MB |
| 转写 | turbo 全段 + medium 全段 + 15 次片段独立启动 | turbo 全段 + 2 次局部重转 |

三个根因：

1. **`download_video()` 画质闸门没有兜底**。源分辨率 3840×2160 / 2560×1440，CDN 只给 720p 转码版；脚本每档「下成功 → 发现 720 < 2160 → 删文件 → 换下一档」，4 档全不达标后**删光文件并抛 `视频下载全部失败: None`**（`last_err` 此时仍是 None，报错等于没说）。两条视频各撞一轮。注意：这不是 2026-11-09 那个校验的错——那次它成功拿到了 4K，**错的是「全部档位都不达标」这一分支没有保底**。
2. **我为了让流程跑通写的包装脚本也犯了同样的错**：遍历候选时 `break` 只跳出重试内层，外层继续把 4 档全下了一遍。等于同样 350MB 下了两次。
3. **turbo 复读塌陷被当成「模型选错了」**：turbo 在 315–346s 把整段 Lululemon 讲解塌成 `"Lululemon," ×28`、片尾塌成 `"导致" ×28`；当时的处置是**整段换 medium 重转**（+207s），而实际只需要重转那 30 秒。实测对照：同一段音频 turbo 第二次跑并没有复读——**是偶发的解码退化，不是模型能力问题**，所以正解是检测+局部修复，不是换模型。

顺带实测澄清：**ffmpeg 直抽并不比「下载 mp4 + 本地抽」快**（20.6s vs 18–23s，瓶颈是网络 3–4 MB/s）。它真正的价值是省掉 73MB 磁盘和两次 probe 子进程。

### 改了什么

| 位置 | 改动 |
|---|---|
| `scripts/download.py` · `fetch_audio_direct()` | **新增主路径**：ffmpeg 直接从 `play_addr` 抽 16kHz 单声道 wav，不落盘 mp4。无水印变体优先，全部变体失败才回退 |
| `scripts/download.py` · `main()` | 重排：`--save-video` 直接走下载；否则先直抽、失败再回退「下载 → 抽音轨 → 删 mp4」。音轨时长对照 `meta.json` 的 `duration_ms`，< 95% 判截断。已有合格音轨直接复用（幂等重跑 0.24s） |
| `scripts/download.py` · `download_video()` | **删掉画质阶梯里的删档逻辑**：第一份下载成功即用；低于源分辨率只 warn 并**保留**，不再删光自杀。失败时抛出每个 URL 的失败原因 |
| `scripts/download.py` · `build_candidates()` | 改名为 `quality_candidates()`，仅供 `--save-video` 使用（要视频时才在乎 4K） |
| `scripts/transcribe.py` · `detect_loops()` | 新增复读检测，覆盖两种形态：**段内**（单段文本里同一短语占比 >50% 且 ≥6 次）和**跨段**（同一短文本连续 ≥6 段） |
| `scripts/transcribe.py` · `repair_loops()` | 新增：对塌陷窗口**前后各外扩 2s** 切片、换另一个模型（turbo↔medium）重转、按外扩范围替换原段。外扩是因为塌陷段的时间戳本身不可靠，贴边切会切掉词首（实测 316s 起切丢了「lululemon 做了一个」）；片段无上下文会飘成繁体，用简体中文 prompt 压回 |
| `scripts/transcribe.py` · `main()` | 空洞补转之后接复读自检，`--no-loop-fix` 可关 |
| `scripts/verify.py` | **新增**：一次加载模型批量转多个时间窗口（术语核对用），输出按 `=== start-end s ===` 分段 |
| `SKILL.md` | D2 第 3 步重写（默认只出 `audio.wav`，`--save-video` 才留 mp4）；术语校对段补「先推断再重转」+ `verify.py` 用法；FAQ 补复读与「下载慢属正常」两条 |

### 解决了什么

| 场景 | 改前 | 改后 |
|---|---|---|
| 16 分钟视频取音轨 | ~8 分钟 / 4 档 / 350MB | **22.7s / 1 次 / 29MB** |
| 同素材重跑 | 重新下 | **0.24s**（复用音轨） |
| 15s 的 4K 竖屏源只要音轨 | 下 43MB 4K | **1.5s / 0.5MB** |
| 4K 源要视频文件 | 需要 4 档比对 | **1 次即 2156×3840**（旧能力保留） |
| 低码率源 `--save-video` | 删光文件 + `last_err=None` | **保留 720p + warn，正常产出** |
| 复读塌陷 | 整段换 medium 重转（+207s） | 局部重转 30s（+约 10s） |
| 核对 4 个片段 | 4 次进程 + 4 次加载（约 40s） | 1 次加载（9.5s） |

回归验证：两条低码率源端到端跑通；2026-11-09 那条 4K 源（aweme 7705301535131061531）`--save-video` 仍拿到 2156×3840；复读检测用构造样本验证（段内 `"Lululemon,"×28` 与跨段 `"导致"×28` 均命中，正常短句/长段不误判）；`repair_loops` 用真实音频验证中文恢复、简体、边界词不丢。

### 遗留事项

- 复读检测的阈值（6 次 / 12 字 / 2s）是照这两条样本定的，遇到语速极慢或大量英文夹中文的素材可能需要调
- `--beam 1` 会明显提高复读概率（文档早已提示质量下降），长口播建议保持默认 beam 5
- ffmpeg 直抽依赖 CDN 对 `-headers` 的放行，抖音若改策略需回到下载路径（兜底已保留）
- 段落级时间戳仍是 Whisper 原生粒度，不要拿它做精确字幕对齐

---

## 2026-11-09 · 下载的其实是 720p 转码版，不是源视频（v0.6.6）

### 背景

用户下载一条抖音视频后反馈：「我觉得你压缩他了，这不是源视频」。

实测该条 aweme=7705301535131061531（航仔AI日记，15.08s）：

| 变体 | 分辨率 | 体积 | 视频码率 | 时长 |
|---|---|---|---|---|
| SSR `play_addr.url_list[0]`（`ratio=720p`） | 720×1282 | 1.9 MB | 1.09 Mbps | 15.08s |
| `ratio=default` | **2156×3840** | **43.4 MB** | **23.86 Mbps** | 15.08s |

`detail.json` 里 `video.width/height` 写的明明是 2156×3840（上传原图尺寸），但 `capture.py:83` 取的 `play_addr.url_list[0]` 自带 `ratio=720p`，CDN 据此只给 720p 转码版。**下载全程没有任何报错**——Content-Length 校验能过、ffmpeg 提音轨正常、时长正确——所以静默降质，肉眼只看出「有点糊」。

另发现：`playwm`（带水印）变体时长是 18.10s（比正片长 3s，末尾有水印停留），`play`（无水印）变体才是 15.08s。两者画质档位行为一致。

### 改了什么

| 位置 | 改动 |
|---|---|
| `scripts/download.py` · `build_candidates()` | 新增画质阶梯：把 URL 的 `ratio=` 参数改写为 `default`（无该参数则追加），排在 SSR 原地址之前；每档再排「无水印 `play` 变体 → 带水印 `playwm` 变体」 |
| `scripts/download.py` · `source_resolution()` | 新增：从 `detail.json` 的 `video.width/height` 读源分辨率 |
| `scripts/download.py` · `probe_resolution()` | 新增：ffprobe 读实收文件的实际分辨率 |
| `scripts/download.py` · `download_video()` | 改为按阶梯下载 + 校验：实收分辨率 < 源分辨率则删档、换下一档；打印实收分辨率与码率 |
| `scripts/download.py` · `main()` | 下载前打印源分辨率，下载后做音轨/时长校验（原逻辑保留） |

### 解决了什么

同一条视频重跑，新脚本自动取到 **2156×3840 / 43.4 MB / 23.86 Mbps / 无水印**，与手写 `ratio=default` 探测结果一致。全程无需人工干预，也不再出现「静默降质」——分辨率不符会显式告警并自动换档。

### 遗留事项

- `ratio=default` 是抖音当前把「原上传对象」映射到该档位的行为，非官方保证；**真正的兜底是分辨率校验**：即使 default 档位失效，至少会降级而不是误报成功。
- `capture.py` 仍只写单个 `play_url`。若 SSR 的 `url_list` 有多档位（`bit_rate[]` 在本条数据里为 `null`），阶梯逻辑要靠 `ratio` 参数而非列表枚举——未来遇到 SSR 返回完整 `bit_rate[]` 时可再收紧候选集。
- 未验证 `ratio=default` 对图文笔记是否有副作用（图文走 D1 分支，不经过 download.py）。

---

## 2026-11-05 · 触发权从规则文件移回 skill description（v0.6.5）

### 背景

用户提问：「能不能不靠 `AGENTS.md` 规则、发个抖音链接就自动转录？」原 description 虽然写了触发语，但触发条件埋在一段长句末尾，skill 列表里容易被截断/稀释；规则文件承担的其实是「确定性触发 + 排除 dbs-video-extract」两件事，重复维护。

### 改了什么

| 位置 | 改动 |
|---|---|
| `SKILL.md` · `description` | 触发词前置改写：以 `v.douyin.com 短链、抖音分享口令、抖音视频或图文笔记` 开头，后接录音/文稿与「存到库里」类口语触发；能力描述压缩到后半句 |
| `SKILL.md` · `version` | 0.6.2 → 0.6.5（补上 changelog 已记录但 frontmatter 未同步的 0.6.3/0.6.4 落差） |
| 本库 `AGENTS.md` · Skill 分工 | `nb-vault-save` 条目由 2 行压缩为「默认入口 + 排除项 + 落盘路径」指针，触发条件改为「以该 Skill 的 description 为准」 |

### 解决了什么

skill 自身承担触发主判断；规则文件只保留 skill 管不到的排除规则（不走 `dbs-video-extract`）与落盘约定，两处不再重复。

### 遗留

- 说明：description 触发是概率判断，规则文件是确定性约束。若后续仍偶发误选 WebFetch / `dbs-video-extract`，再考虑加 hook，而不是把整段规则抄回来。
- frontmatter `version` 与 CHANGELOG 曾长期不同步（0.6.2 vs 0.6.4），后续改动务必同步两处。

## 2026-11-04 · 汇报位置改用 Obsidian 双链（v0.6.4）

### 背景

v0.6.2 要求「可点击的 Markdown 链接」、v0.6.3 去掉 `%20` 编码后，用户仍然反馈「还是点不开」。两次都卡在同一个误判：**绝对路径 Markdown 链接在本机客户端（Obsidian / agent 应用）根本不解析**。客户端认的是 Obsidian 自己的 `[[双链]]`。

### 改了什么

| 位置 | 改动 |
|---|---|
| `SKILL.md` · After write — report 第 1 条 | 首选项改为 `[[文件名]]`（或 `[[00-Inbox/Raw/文件名.md]]`）；明确写「绝对路径 Markdown 链接在本客户端点不开，不要再作为唯一写法」；Vault 外路径另给代码块 |
| `SKILL.md` · Constraints | 「汇报位置必须可点击」改为双链口径；「用户说点不开 → 第一反应换双链，而不是继续调 Markdown 链接格式」 |
| `SKILL.md` · 汇报段末尾 | 区分 Vault 内文件（给双链）与 Vault 外路径（代码块文本） |

### 解决了什么

汇报里的笔记、索引都能点一下直接打开；不用再猜空格/编码/斜杠方向。

### 遗留

- 双链要求文件名在 Vault 内唯一；重名时需带目录前缀（规则里已注明可带 `00-Inbox/Raw/`）

---

## 2026-11-04 · 链接目标禁止 URL 编码（v0.6.3）

### 背景

v0.6.2 立了「路径必须可点击」的规则，但实际执行时把含空格/中文的文件名做了 URL 编码（`0-1%20还原%20UI` → `%20`），用户点击打不开，当场退回：「最后路径要有超链接，我点一下就能打开文件」。规则本身没错，缺的是**链接目标该怎么写**的细则。

### 改了什么

| 位置 | 改动 |
|---|---|
| `SKILL.md` · After write — report 第 1 条 | 补三条细则：路径原样写（空格不转 `%20`）、不包尖括号、不套反引号、不省 `.md`；`·`／全角括号等字符同样不转义 |
| `SKILL.md` · Constraints | 「汇报路径必须可点击」后加一条：链接里不做任何转义；用户说点不开先查编码 |

### 解决了什么

汇报里的链接在 Obsidian / agent 应用里点一下就能打开文件，含空格的中文路径不再失效。

### 遗留

- 仍无法在本机自动验证渲染结果（不同客户端解析器差异），只能靠「原样写」这一稳健写法；用户再退回就优先怀疑斜杠方向或客户端限制

---

## 2026-11-04 · 汇报格式硬规则：路径必须可点击（v0.6.2）

### 背景

用户要求：交付汇报里的文件位置必须是可点击链接，能在 Obsidian / agent 应用里直接打开，不要纯文本路径。

### 改了什么

| 位置 | 改动 |
|---|---|
| `SKILL.md` · After write — report | 第 1 条从「绝对路径」改为必须写成 `[文件名]` + `(绝对路径)`（Windows 正斜杠），并举例；末尾补一句"每个路径都给链接，多文件列清单" |
| `SKILL.md` · Constraints | 新增「汇报路径必须可点击——不写裸路径、不写相对路径」 |

### 遗留

- `nb-vault-tender` 也会汇报归档位置，如需统一口径要单独改它（本次未动）

---

## 2026-11-04 · 转写提速：GPU 换 turbo + 砍掉 3s 无用启动（v0.6.1）

### 背景

用户问转录能否更快。用两支真实素材（各 ~4 分钟，RTX 3060 12G / faster-whisper 1.2.1 / ctranslate2 4.8.1）实测。

### 实测数据（4 分钟音频，带术语 prompt）

| 方案 | 转写耗时 | 结论 |
|---|---|---|
| medium beam5（原默认） | 28.3s | 基线 |
| **turbo beam5（新默认）** | **9.9s** | 2.9x，质量不降 |
| turbo beam3 | 9.2s | 3.1x |
| turbo beam1 | 7.4s | 3.8x，作为 `--beam 1` 备选 |
| turbo 批量切块（BatchedInferencePipeline） | 3.4–3.7s | **弃用**：30s 硬切 + 贪心解码会静默丢整段（实测丢了 101 字，时间戳连续，空洞检测抓不到） |

### 改了什么

| 文件 | 改动 |
|---|---|
| `scripts/transcribe.py` | `--model` 默认 `auto`：GPU→turbo / CPU→medium；GPU 失败回退 CPU 时模型也切 medium（turbo 的 large 编码器在 CPU 上更慢） |
| 同上 | 空洞补转：主模型已是 turbo 时直接复用它，省掉一次 ~3s 模型加载 |
| 同上 | `load_whisper()`：先 `local_files_only=True`（省 HF 联网检查 ~1s，死代理不卡），本地无模型再联网 |
| 同上 | `sys.modules.setdefault("torch", None)`：ctranslate2 顶层 import converters 会连带 import torch（~3s），转写用不到；ctranslate2 有 `try/except ImportError` 保护。import 3.9s → 0.65s |
| 同上 | **修 bug**：`cpu_threads=0` 原来传给 `transcribe()`，但它是构造函数参数 → CPU 路径必然 `TypeError`，等于从没跑通过。移到 `WhisperModel(...)` |
| `SKILL.md` | D2 第 4 步改为 auto 模型说明 + `--beam 1` 提示；version 0.6.1 |

### 解决了什么

- 同一条 4 分钟视频端到端：~39s → **15s**（转写 28.3s→9.9s，启动 ~8s→~4s）
- CPU 回退路径从"必崩"变成可用（25s 素材实测 21s）

### 遗留

- 批量切块在多文件场景能到 3.5s/4min，但静默丢内容不可接受；除非后续加"二次覆盖校验"，否则不启用
- 模型加载仍占 2.7s/次；真正多文件批量时可考虑单进程顺序转写摊薄，暂未做

---

## 2026-11-04 · 与 tender 解耦：本 skill 只做转录与写入（v0.6.0）

### 背景

用户明确：`nb-vault-save` 的定位是**转录信息**（链接 / 录音 / 文稿 → 文案），不应该跟 `nb-vault-tender` 绑在一起。原文里 tender 出现在 description、Role、Raw 角色、附件规则、文件名、Frontmatter、Constraints、Pairing、Related 共 10 余处，读起来像"tender 的下级执行器"，与"转录 skill"的定位不符。

### 改了什么

| 位置 | 改动 |
|---|---|
| frontmatter | description 改为"转录写入层"，只讲取回 / 转写 / 落盘；`related_skills: [nb-vault-tender]` 删除；version → 0.6.0 |
| Role | 「执行层，不是顾问层」→「转录层：取回 → 转写 / 整理 → 写入」；删掉"判断逻辑归 tender" |
| Raw 角色 | 去掉"留给 tender 归位 / 命名 / 挂 MOC"，改为"临时收件箱，不等于归档" |
| 附件规则 | 去掉"以 tender 硬规则为准"，直接内联 `90 Attachments/` 约定 |
| 文件名 / Frontmatter / Wikilinks | "caller / tender" → "caller"；"归 tender" → "超出本 skill 范围" |
| Constraints | 删掉"不要自动跑 nb-vault-tender"（已无对象），改为不归档 / 不挂 MOC / 不改名 |
| Pairing 段 | 整段替换为「调用方式」：caller → 本 skill，职责边界写在 skill 内部 |
| Related | 删掉 tender 双链 |

### 解决了什么

- skill 不再依赖另一个 skill 的描述来定义自己；单独 `/nb-vault-save` 也能读通
- 文件名、附件、索引规则全部内联，不靠外部文档背书

### 遗留

- `nb-vault-tender` 侧本来就未引用 save（已核实），无需对向修改
- CHANGELOG 历史条目保留原文，不改写历史

---

## 2026-10-30 · 附件目录统一到 `90 Attachments/`（与 tender 硬规则对齐）

### 背景与踩坑

抖音文案归档实战（aweme `7695483750918016291`）暴露两条 skill 约定打架：save 原写「图片附件落 `Raw\assets\douyin-<id>\`」，而用户拍板的归位硬规则是「所有附件统一进 `90 Attachments/`（Obsidian `attachmentFolderPath` 配置目录），不随笔记建本地 `assets/` 子目录」。两条同时存在 → save 写进 `Raw\assets\`，tender 归位时再搬一次，纯属白工。

同一次实战还暴露：用户说「保存到相应位置」时，save 侧没有先给候选路径就动了文件，路径与命名由 AI 猜（第一次猜到 `20-Areas/计算器指南/`，用户实际要 `30-Resources/知识库/`）。以及「主笔记 + 衍生分析笔记」这批笔记，衍生笔记被默认打包跟随，用户明确说**没有强制规定**。

### 改了什么

| 文件 | 改动 |
|---|---|
| `SKILL.md` | 「产出约定」附件落点改 `90 Attachments\douyin-<id>\douyin-<id>-NN.jpeg`，并写明「不建 `Raw\assets\` 本地附件目录」，归位规则以 tender 为准 |
| `SKILL.md` | 「写入与 Raw 索引同步」第 4 条：`assets\` 图片附件不进索引 → `90 Attachments\` |
| `SKILL.md` | 示例 5（形态 D1）下载路径 `Raw\assets\douyin-<id>\` → `90 Attachments\douyin-<id>\` |
| `../nb-vault-tender/SKILL.md` | 新增：归位先给候选（工作约束 + 笔记归位·候选怎么给）、附件归位硬规则、关联笔记不强制跟随、换目录后 Grep 旧路径同步、批量收纳归位补「给 2–3 个候选」 |

### 解决了什么

- save 与 tender 不再互相拆台：附件一次落 `90 Attachments/`，tender 归位不必再搬
- 「保存到相应位置」这类模糊指令有了明确执行路径：tender 先给 2–3 个候选 → 用户选 → 才动手
- 衍生分析笔记不再被默认打包跟随主笔记，会被单独提示、单独等用户拍板

### 遗留

- `90 Attachments/` 与 vault 里另两个附件目录（`90-Attachments/`、`Attachment/`）并存，本次未清理（不删文件原则）
- save 本身不产候选位置——它仍假设 caller/tender 已定路径；若用户直接 `/nb-vault-save` 并说「保存到相应位置」，仍需先切 tender 或由 AI 手动给候选

---

## 2026-10-23 · 文件名全角冒号陷阱（NTFS ADS 写穿）

### 背景与踩坑

D2 视频运行（《一口气看完〈塞尔达传说：旷野之息〉》，aweme `7670564092326710591`）。标题含全角冒号 `：`，`write_file` 按含 `：` 的路径落盘，报告"成功"，但磁盘上：主文件 `一口气看完《塞尔达传说` **0 字节**，正文 9593 字节整段藏进 NTFS 副流（ADS）`旷野之息》-抖音文案.md`。根因：工具链某层把全角 `：` 归一为半角 `:`，Windows 把 `file:rest` 解释成 `file` 的命名数据流。`ls`/`stat` 看似有文件实则空，后续 stat 报 No such file 才暴露。恢复手段：`Get-Item -Stream *` 确认 ADS 存在 → `Get-Content -Stream` + `[IO.File]::WriteAllText`（UTF8 无 BOM）导出正文 → 删除损坏文件。

### 改了什么

| 文件 | 改动 |
|---|---|
| `SKILL.md` | 「写入与 Raw 索引同步 · 文件名」：非法字符清理范围扩到全角变体，`：` 必须替换（建议 `·`），并写明 ADS 症状与恢复手段 |

### 解决了什么

- 标题带全角冒号的抖音文案（游戏/影视类标题极常见，如书名号配冒号）不会再写出 0 字节假文件
- 已留恢复配方：ADS 内容可 `Get-Content -Stream` 完整取回，不丢稿

### 遗留

- 其他全角字符（`〈〉""`）未逐一实测是否同样被归一，统一替换最稳
- 写入后汇报项「字节数」是当前唯一可靠的自检点：0 字节即疑似此坑

---

## 2026-10-18 · v0.5.2 死代理自愈 + 类型判定收敛（四问复盘驱动）

### 背景与踩坑

一次真实 D1 运行（单长图图文，aweme `7696398182800056945`）+ 对整个 skill 的四问复盘（最大风险 / 过程挑战 / 核心难点 / 更稳路径），落了两个 P0：

1. **死代理拒连**：宿主 `HTTP_PROXY=127.0.0.1:7892` 配置在、进程不在——`resolve.py` 首次请求直接 WinError 10061。10-07 记的是「代理活着但出口海外 → 0 字节」，这次是镜像变体「代理死了 → 连不上」，判错表没覆盖，LLM 只能手工 `env -u` 绕过，脚本不自愈。
2. **类型判定两处口径**：`resolve.py` 按 URL 判 note（对），`fetch_http.py:97` 对裸 ID 输入默认 `kind="video"`（错）——实测该条 `aweme_type: 2`、`images: 1`，video 对象只是轮播占位（duration 0）。文档分支规则「数据里有 images[] → 图文」只活在文档里，脚本没对齐，要 LLM 下钻 detail.json 人工仲裁。另外本机 Read 工具读图返回的是 CDN 上传 URL 而非图像本身，SKILL.md「Read 工具逐张看图」在本环境不成立，被迫改走 analyze_image MCP + 远程 URL——多一跳网络依赖（见遗留）。

### 改了什么

| 文件 | 改动 |
|---|---|
| `scripts/netenv.py` | **新增**：共用代理自愈——TCP 探测环境变量声明的代理端点，全死 → 摘除全部 *proxy* 变量并设 `NO_PROXY='*'` 强制直连（stderr 提示 `[net]`）；任一存活 → 环境原样不动；自身异常静默跳过不阻塞主流程 |
| `scripts/resolve.py` / `fetch_http.py` / `capture.py` / `download.py` / `transcribe.py` | `__main__` 入口统一接 `netenv.ensure_direct_if_proxy_dead()` |
| `scripts/fetch_http.py` | 新增 `correct_kind_from_data()`：SSR 数据含 `images[]` → 权威判 note（stderr `[warn]` 提示修正），修正后写进 `meta.item_kind`，后续摘要打印与 D1 分支全部用修正值 |
| `references/douyin-http.md` | §4 补记脚本内置自愈，手工排障降为背景知识 |
| `SKILL.md` | D1 网络要点 + D2 第 2 步 + 常见问题条目同步；version → 0.5.2 |

### 解决了什么

- 死代理这一失败类别清零：脚本入口自动降级直连，不再依赖 LLM 记得手工绕过（回归实测：死代理下 resolve/fetch_http 全通过，代理活着时环境零改动，无代理变量时静默）
- 类型判定收敛一处：裸 ID / URL 与数据矛盾时 fetch_http 按数据权威修正，resolve（URL 口径）与 fetch（数据口径）不再打架，LLM 无需人工仲裁
- 翻掉 10-07 遗留条「脚本未内置 NO_PROXY 处理——暂不动脚本层」：当时 D2 视频 CDN 走代理可达，但死代理让这条保守假设也失效了

### 遗留

- **P1 未做**：图文失败阶梯仍无兜底级（HTML 存档 / Playwright 拍分享页）；长图 OCR 无分块转写，视觉模型对高图可能降采样漏译（本次 2530px 长图靠二次核验兜住），下次迭代优先
- **P2 未做**：Raw-Index 索引同步 hook 化（vault 侧已有 `hook触发测试-2026-10-12`，方向已在试）
- 代理「活着但出口海外」的 0 字节坑仍只靠文档判读，脚本层保守不动（不替用户选出口）
- Read 工具读图失效是宿主环境问题，SKILL.md 的「Read 逐张看图」未改——LLM 执行时按需换 analyze_image MCP

---

## 2026-10-07 · v0.5.1 网络环境显式化 + 索引去序号

### 背景与踩坑

一次真实 D1 运行（图文 9 张，aweme `7693758607049944313`）暴露 3 个摩擦点：

1. **图片下载被代理环境变量坑了两轮**：bash curl 静默继承 `http_proxy`（海外出口）→ 请求抖音国内 CDN 失败；表象是单条 curl HTTP 200、循环下载 0 字节；`--noproxy '*'` 也不可靠。最后 Python `urllib` + `NO_PROXY='*'` 一轮全中。诊断顺序反了：先盲试两轮才想起看环境。
2. **Raw-Index 的 `#` 序号列让"定点 patch"退化**：插一行新记录要重排全部序号 → 24 行整表重写。序号在 Obsidian 里本无意义。
3. **create_time 留到最后一读**：抓完元数据没立刻消费，长任务上下文压缩后丢失，回头重读了一次 detail.json。

### 改了什么

| 文件 | 改动 |
|---|---|
| `SKILL.md` | D1 新增「元数据第一时间消费」「图片下载先看网络环境」两条要点；索引同步规则去 `#` 序号列；常见问题加「图片 0 字节」条；version → 0.5.1 |
| `references/douyin-http.md` | 第 4 节补代理环境坑：先 `env \| grep -i proxy`、0 字节表象判读、Python NO_PROXY 正解、与 BitBrowser 排障的同构原理 |
| `00-Inbox/Raw-Index.md`（vault 内，非 skill 文件） | 清单表去 `#` 列（24 行重写一次，此后插入回归单行 patch） |

### 解决了什么

- 图片下载的失败类别「状态码 200 但内容为空」有了判读口诀和一步到位的解法
- Raw-Index 插入从整表重写回归真正的单行定点 patch
- 中间产物消费时机提前，抗上下文压缩

### 遗留

- `douyin-http.md` 顶部的「实测验证」印章（2026-09-22）依旧有时效性，反爬面漂移时优先怀疑配方过期
- `download.py` 等脚本未内置 NO_PROXY 处理——当前只有 D1 的 LLM 手写下载路径受影响；D2 视频 CDN 走代理可达，暂不动脚本层

---

## 2026-09-28 · v0.5.0 可靠性加固（nbc-review 审查驱动）

### 背景与踩坑（当天一次真实 D2 运行的实证）

用户丢来一条视频链接（`7686710896072199470`，Agent 原生 Linux），全流程跑通但踩了 4 个坑，事后用 `/nbc-review` 四问对整个 skill 做审查，把问题落成了本次优化：

1. **视频下载被静默截断**（最严重）：`download.py` 用 urllib 读流，连接中断被当正常 EOF——11MB 只下到 1MB 照样落盘。mp4 容器头仍声明 105.6s，`ffprobe format duration` 看不出异常，直到提音轨才报 `partial file`。若非人工核对时长，会把 10 秒转写残稿当完整文案写进 Vault（知识库被静默污染，零错误信号）。`transcribe.py` 的覆盖度核对防不住：它按 wav 文件大小估时长，截断音频"天然完整"。SKILL.md 写「下载超时重试一次」，但脚本里**没有任何重试代码**。
2. **纯 HTTP 路径是断头路**：SKILL.md 说元数据「优先 D1 纯 HTTP」，但 `download.py`/`compose.py` 硬依赖 `meta.json`，而它**只有 capture.py（Playwright 兜底）会生成**。走快路径就得 LLM 现场猜 schema 手拼 meta.json（当天就是这么干的）。
3. **文档两处错漏**：`douyin-http.md` 写 ttwid 注册响应在 `data.redirect_url`——实际在**顶层**（照文档写必错一次）；SSR 的 loaderData key 是 `video_(id)/page` 这种带 `\u002F` 转义的怪名字，文档没提，正则硬切 JSON 第一次解析落空。
4. **图文笔记（D1）没有工具入口**：`resolve.py`/`extract_links.py` 的 URL 正则只认 `/video/` 不认 `/note/`——短链落地为 note 页时 resolve 直接抛错，D1 只能绕开脚本手写 curl。

另发现两处小问题：分享页 SSR 的 `play_addr` 是 `playwm` **带水印**地址（与 download.py docstring 声称的"无水印"不符）；`compose.py` 的中间稿在实际流程里**无人消费**（polish 阶段直接读 transcript.txt）。

### 改了什么

| 文件 | 改动 |
|---|---|
| `scripts/fetch_http.py` | **新增**：纯 HTTP 一站式抓元数据（ttwid 注册 → 分享页 SSR → `detail.json` + `meta.json`），视频/图文通用，内部 import `capture.extract_meta` 保证 schema 一致；内置 WAF/失效判错与 ttwid 重注册重试 |
| `scripts/download.py` | 下载加固：Content-Length 与实收字节比对（不符=截断，删文件重试，候选地址×重试共 4 次）；`playwm`→`play` 自动尝试无水印地址；ffmpeg 报 `partial file` 或音轨时长 < 视频 80% → 删产物大声退出 |
| `scripts/capture.py` | playwright 改为 main() 内懒加载——模块可被 fetch_http.py `import extract_meta` 而不强制装 playwright |
| `scripts/resolve.py` | 正则支持 `/note/` 链接；`resolve()` 返回 `(type, id)`；stderr 标注 `type: video|note`；修掉冗余的重复正则 |
| `scripts/extract_links.py` | 正则同步支持 `/note/` 链接 |
| `scripts/compose.py` | **标记弃用**（docstring 注明，保留文件不删）：实际流程无消费者 |
| `references/douyin-http.md` | 修 redirect_url 位置错漏；补 raw_decode 解析法 + loader key 说明 + playwm 水印说明；新增第 5 节「meta.json 交接契约」；标注 fetch_http.py 为首选入口 |
| `references/template.md` | 顶部加 compose.py 弃用警告 |
| `SKILL.md` | v0.5.0：D2 管线第 1-3 步更新（resolve 类型标注 / fetch_http 首选 / download 加固说明）；新增「维护约定」节（本文件的存在依据） |

### 解决了什么

- 静默截断这一失败类别清零：截断文件不再落盘冒充完整，重试仍失败则大声报错
- 纯 HTTP 优先路径真正闭环：一条 `fetch_http.py` 命令直达 meta.json，不再要 LLM 现场拼契约
- D1 图文笔记有了工具入口；文档与代码的字段契约对齐（redirect_url / loader key / meta schema）

### 遗留 / 下次迭代可考虑

- **yt-dlp 原型验证**（可选架构级替换）：下载环节换 yt-dlp 可外包反爬维护（自带重试/完整性/无水印），但其抖音支持历史上时好时坏，先原型验证再决定，未动手
- `compose.py` 只是弃用未删——确认无历史流程依赖后可物理删除
- `douyin-http.md` 顶部的「实测验证」印章有时效性，反爬面漂移时优先怀疑配方本身过期
- 转写质量验证仍靠启发式（覆盖度核对 + 术语表），无 ground truth，属固有难点
