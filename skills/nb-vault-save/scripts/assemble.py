# -*- coding: utf-8 -*-
"""
nb-vault-save 毫秒级文案组装、落盘、Raw-Index 同步与工作目录清理器（方案 2A 核心）。

核心思想：
LLM 不再花 60~120 秒把几千字逐字稿一字不差重新打一遍，而是只输出一份 300~500 tokens 的
轻量结构化 plan.json（标题、聚类、章节切分点+一句话要点、术语替换表、可选关系图），
本脚本在 ~10ms 内完成：
  1. 对原始逐字稿应用术语替换表（按词长降序替换）
  2. 按章节切分点分组，自动将逐句片段合并为自然流畅的段落（剥离时间戳）
  3. 套用 references/template.md & polish_prompt.md 规范生成完整 Markdown（无 H1、无冗余 frontmatter）
  4. 按 Windows 安全规则清理文件名（含全角冒号 `：` → `·`，防 NTFS ADS 0 字节 bug）
  5. 落盘到目标路径（默认 <Vault>\\00-Inbox\\Raw\\{标题}-{后缀}.md）
  6. 若落入 00-Inbox\\Raw：机械同步 Raw-Index.md（查重 / 表头首行插入 / 聚类追加或新建 / 统计精确更新）
  7. 默认清理临时工作目录（传 --keep-workdir 保留）

用法:
  python assemble.py --workdir <工作目录> --plan <plan.json> [--vault <Vault根目录>]
                     [--out <显式输出md路径>] [--keep-workdir]

plan.json 示例（视频 / 录音 / 文稿模式）:
{
  "title": "标题（可选，默认从 meta.desc 生成）",
  "cluster": "AI 工作流 · 常驻 Bot 与一人公司",
  "cluster_one_liner": "核心命题定位句（用于 Raw-Index.md 聚类区）",
  "replacements": {"大医社群": "答疑社群", "公寓": "公域"},
  "uncertain_terms": ["某存疑人名"],
  "chapters": [
    {"start_sec": 0, "title": "开场与核心问题", "summary": "一句20~40字主命题要点"},
    {"start_sec": 95, "title": "三层架构拆解", "summary": "另一句主命题要点"}
  ],
  "diagram_md": ""
}

plan.json 示例（图文笔记 D1 模式）:
{
  "title": "标题",
  "cluster": "商业 · 商业模式设计",
  "cluster_one_liner": "核心命题定位句",
  "sections": [
    {"nn": "01", "text": "图 1 忠实转写正文..."},
    {"nn": "02", "text": "图 2 忠实转写正文..."}
  ]
}
"""
import argparse
import datetime
import json
import os
import re
import shutil
import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import asr_groq  # noqa: E402
import polish_groq  # noqa: E402

DEFAULT_VAULT = os.environ.get("OBSIDIAN_VAULT_PATH") or os.path.join(os.path.expanduser("~"), "Desktop", "Obsidian")

# Windows 非法字符 + 含全角变体（特别是全角冒号 `：` 会触发 NTFS ADS 0 字节隐藏流 bug）
COLON_RE = re.compile(r"[:：]")
ILLEGAL_RE = re.compile(r'[/\\*?"<>|／＼＊？＂＜＞｜\r\n\t]+')
TAG_RE = re.compile(r"#\S+")
SEG_RE = re.compile(r"^\[\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*\]\s*(.*)$")
SRT_TIME_RE = re.compile(r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})")
END_PUNCT = set("。！？!?.…")
MID_PUNCT = set("，,、；;：:")


def sanitize_title(raw_title, max_len=40):
    s = (raw_title or "").strip()
    # 去掉抖音文案尾部的 #话题 标签，但保留纯标签标题
    no_tags = TAG_RE.sub("", s).strip()
    if len(no_tags) >= 4:
        s = no_tags
    # 只取首行
    s = s.splitlines()[0].strip() if s else ""
    s = COLON_RE.sub("·", s)
    s = ILLEGAL_RE.sub(" ", s)
    s = re.sub(r"[“”\"'‘’〈〉《》【】]", "", s)
    s = re.sub(r"\s+", " ", s).strip(" .·-_")
    if len(s) > max_len:
        s = s[:max_len].rstrip(" .·-_，,")
    return s or "未命名内容"


def parse_start_sec(val):
    """支持秒数（int/float）或 'MM:SS' / 'HH:MM:SS' 字符串。"""
    if val is None or val == "":
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if ":" in s:
        parts = [float(p) for p in s.split(":")]
        if len(parts) == 2:
            return parts[0] * 60 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return float(s)


def fmt_mmss(sec):
    s = max(0, int(round(float(sec))))
    m, r = divmod(s, 60)
    return f"{m:02d}:{r:02d}"


def fmt_date_from_ts(ts):
    if not ts:
        return ""
    try:
        dt = datetime.datetime.fromtimestamp(int(ts))
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return ""


def load_segments(workdir, ingest_meta):
    """加载逐字稿片段，返回 (segments, has_timestamps)。
    每条 segment = {'start': float|None, 'end': float|None, 'text': str}。"""
    sub_p = os.path.join(workdir, "subtitles.txt")
    tr_p = os.path.join(workdir, "transcript.txt")
    src = sub_p if os.path.exists(sub_p) else tr_p
    if not os.path.exists(src):
        raise FileNotFoundError(f"工作目录缺少 transcript.txt / subtitles.txt: {workdir}")

    with open(src, encoding="utf-8", errors="ignore") as f:
        raw = f.read()

    # 1. [start-end] text 格式（Whisper / Groq / SenseVoice 产物）
    segs = []
    timed_hits = 0
    lines = [l.strip() for l in raw.splitlines() if l.strip()]
    for line in lines:
        m = SEG_RE.match(line)
        if m:
            timed_hits += 1
            segs.append({
                "start": float(m.group(1)),
                "end": float(m.group(2)),
                "text": m.group(3).strip(),
            })
    if timed_hits >= max(1, len(lines) // 2):
        return segs, True

    # 2. SRT 格式
    if "-->" in raw:
        srt_segs = []
        blocks = re.split(r"\r?\n\r?\n", raw.strip())
        for blk in blocks:
            blines = [x.strip() for x in blk.splitlines() if x.strip()]
            for i, bl in enumerate(blines):
                tm = SRT_TIME_RE.search(bl)
                if tm:
                    st = int(tm.group(1)) * 3600 + int(tm.group(2)) * 60 + int(tm.group(3)) + int(tm.group(4)) / 1000.0
                    ed = int(tm.group(5)) * 3600 + int(tm.group(6)) * 60 + int(tm.group(7)) + int(tm.group(8)) / 1000.0
                    txt = " ".join(blines[i + 1:]).strip()
                    if txt:
                        srt_segs.append({"start": st, "end": ed, "text": txt})
                    break
        if srt_segs:
            return srt_segs, True

    # 3. 纯文本（按行或自然段）
    plain_segs = [{"start": None, "end": None, "text": l} for l in lines]
    return plain_segs, False


def apply_replacements(text, replacements):
    if not replacements:
        return text
    # 按键长度降序替换，避免短词破坏长专名；纯 ASCII 词用词边界防止 "bo" 误伤 "bot"
    for old in sorted(replacements.keys(), key=len, reverse=True):
        new = replacements[old]
        if not old or new is None or old == new:
            continue
        if old.isascii():
            pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(old)}(?![A-Za-z0-9])")
            text = pat.sub(lambda _m, rep=str(new): rep, text)
        else:
            text = text.replace(old, str(new))
    return text


def is_cjk(ch):
    return "\u4e00" <= ch <= "\u9fff"


def join_clause(prev, nxt):
    """把两个口播片段自然拼接：中文之间补合适标点或直连，英文词之间补空格。"""
    if not prev:
        return nxt
    if not nxt:
        return prev
    last_c = prev[-1]
    first_c = nxt[0]
    if last_c in END_PUNCT or last_c in MID_PUNCT:
        if first_c.isascii() and first_c.isalnum() and last_c in ",.;:!?":
            return prev + " " + nxt
        return prev + nxt
    if last_c.isascii() and last_c.isalnum() and first_c.isascii() and first_c.isalnum():
        return prev + " " + nxt
    if is_cjk(last_c) and is_cjk(first_c):
        return prev + "，" + nxt
    return prev + " " + nxt


def merge_segments_to_paragraphs(segs, replacements, max_para_chars=230):
    """将一章内的逐句片段合并成自然流畅的段落（无时间戳）。"""
    paras = []
    cur = ""
    prev_end = None

    for s in segs:
        txt = apply_replacements(s["text"], replacements).strip()
        if not txt:
            continue
        gap = (s["start"] - prev_end) if (s["start"] is not None and prev_end is not None) else 0.0
        # 长停顿 (>1.8s) 或当前段落已够长且以句末标点结尾 → 换段
        if cur and (
            (gap >= 1.8 and len(cur) >= 70)
            or (len(cur) >= max_para_chars and cur[-1] in END_PUNCT)
            or len(cur) >= max_para_chars + 110
        ):
            if cur[-1] not in END_PUNCT:
                cur = cur.rstrip("，,、；;：:") + "。"
            paras.append(cur)
            cur = txt
        else:
            cur = join_clause(cur, txt)
        if s["end"] is not None:
            prev_end = s["end"]

    if cur:
        if cur[-1] not in END_PUNCT:
            cur = cur.rstrip("，,、；;：:") + "。"
        paras.append(cur)
    return paras


def build_callout(mode, meta, ingest_meta, char_count, is_note=False, polished=False):
    lines = []
    if mode == "douyin":
        lines.append("> [!info] 视频信息" if not is_note else "> [!info] 图文信息")
        author = meta.get("author") or "未知作者"
        followers = meta.get("follower_count") or 0
        author_line = f"{author}（粉丝 {followers}）" if followers else author
        lines.append(f"> - **作者**：{author_line}")
        pub = fmt_date_from_ts(meta.get("create_time"))
        if pub:
            lines.append(f"> - **发布时间**：{pub}")
        dur_ms = meta.get("duration_ms") or 0
        if not is_note and dur_ms:
            lines.append(f"> - **时长**：{fmt_mmss(dur_ms / 1000.0)}")
        st = meta.get("statistics") or {}
        if st:
            lines.append(
                f"> - **数据**：点赞 {st.get('digg_count', 0)} · 评论 {st.get('comment_count', 0)} "
                f"· 收藏 {st.get('collect_count', 0)} · 转发 {st.get('share_count', 0)}"
            )
        aweme_id = meta.get("aweme_id") or ""
        src_link = meta.get("source_link") or ""
        web_kind = "note" if is_note else "video"
        web_url = f"https://www.douyin.com/{web_kind}/{aweme_id}" if aweme_id else ""
        if src_link and web_url and src_link != web_url:
            lines.append(f"> - **链接**：{src_link} （网页版：{web_url} ）")
        elif web_url or src_link:
            lines.append(f"> - **链接**：{web_url or src_link}")
        src_label = ingest_meta.get("source_label") or ("图文 OCR" if is_note else "语音转写")
        if "转写" in src_label:
            suffix = "，已按上下文纠错并并发精修标点与分段" if polished else "，已按上下文修正明显同音误听"
            lines.append(f"> - **文案来源**：{src_label}（视频无官方字幕）{suffix}")
        else:
            lines.append(f"> - **文案来源**：{src_label}")
    else:
        lines.append("> [!info] 文稿信息")
        src_label = ingest_meta.get("source_label") or "原始文稿"
        is_tr = "是" if ingest_meta.get("is_transcribed") else "否"
        lines.append(f"> - **来源**：{src_label}")
        lines.append(f"> - **字数**：{char_count} 字")
        lines.append(f"> - **是否转写**：{is_tr}")
    return "\n".join(lines)


def build_video_or_text_md(workdir, meta, ingest_meta, plan, polish_mode="auto"):
    segs, has_ts = load_segments(workdir, ingest_meta)
    replacements = plan.get("replacements") or {}
    chapters = plan.get("chapters") or []

    # 兜底：若 plan 未给 chapters，整篇作为单章
    if not chapters:
        chapters = [{"start_sec": 0, "title": "正文", "summary": plan.get("cluster_one_liner") or "完整内容整理"}]

    # 按章节起点切分 segments
    norm_chapters = []
    for idx, ch in enumerate(chapters):
        st = parse_start_sec(ch.get("start_sec", ch.get("start_mmss", 0)))
        start_line = ch.get("start_line")  # 1-based 行号（无时间戳文稿可用）
        norm_chapters.append({
            "idx": idx,
            "start_sec": st,
            "start_line": int(start_line) if start_line is not None else None,
            "title": (ch.get("title") or f"第 {idx + 1} 部分").strip(),
            "summary": (ch.get("summary") or "").strip(),
            "segs": [],
        })

    if has_ts:
        norm_chapters.sort(key=lambda c: c["start_sec"])
        for s in segs:
            t = s["start"] if s["start"] is not None else 0.0
            target = norm_chapters[0]
            for c in norm_chapters:
                if t >= c["start_sec"] - 0.5:
                    target = c
                else:
                    break
            target["segs"].append(s)
    else:
        # 纯文本按 start_line（1-based）切分；没给则按均分兜底
        has_lines = any(c["start_line"] is not None for c in norm_chapters)
        if has_lines:
            norm_chapters.sort(key=lambda c: c["start_line"] or 1)
            for line_no, s in enumerate(segs, 1):
                target = norm_chapters[0]
                for c in norm_chapters:
                    if line_no >= (c["start_line"] or 1):
                        target = c
                    else:
                        break
                target["segs"].append(s)
        else:
            step = max(1, len(segs) // len(norm_chapters))
            for i, s in enumerate(segs):
                ci = min(len(norm_chapters) - 1, i // step)
                norm_chapters[ci]["segs"].append(s)

    # 先本地拼出干净初稿段落
    chapter_blocks = []
    for c in norm_chapters:
        paras = merge_segments_to_paragraphs(c["segs"], replacements)
        if not paras:
            continue
        chapter_blocks.append((c, paras))

    # 方案 1：默认启用同 Key Groq 免费并发精修（失败/未配 Key 自动回退本地拼装）
    polish_stats = {"enabled": False, "reason": "disabled"}
    do_polish = (polish_mode == "groq") or (polish_mode == "auto" and asr_groq.has_groq_key())
    if do_polish and chapter_blocks:
        hint_parts = []
        if plan.get("title"):
            hint_parts.append(f"标题：{plan['title']}")
        elif meta.get("desc"):
            hint_parts.append(f"简介：{meta['desc'][:120]}")
        if replacements:
            terms = "、".join(sorted(set(str(v) for v in replacements.values() if v)))
            if terms:
                hint_parts.append(f"涉及专名：{terms[:150]}")
        context_hint = "；".join(hint_parts)
        chapter_blocks, polish_stats = polish_groq.polish_chapter_blocks(
            chapter_blocks, context_hint=context_hint, max_workers=3
        )

    total_chars = sum(sum(len(p) for p in paras) for _, paras in chapter_blocks)
    polished_ok = bool(polish_stats.get("enabled") and polish_stats.get("chunks", 0) > polish_stats.get("fallbacks", 0))

    parts = []
    fm = (plan.get("frontmatter") or "").strip()
    if fm:
        if not fm.startswith("---"):
            fm = "---\n" + fm + "\n---"
        parts.append(fm)

    mode = ingest_meta.get("mode") or ("douyin" if meta else "local")
    parts.append(build_callout(mode, meta, ingest_meta, total_chars, is_note=False, polished=polished_ok))

    # ## 章节要点
    outline_lines = ["## 章节要点", ""]
    for c, _ in chapter_blocks:
        if has_ts:
            prefix = f"**{fmt_mmss(c['start_sec'])} {c['title']}**"
        else:
            prefix = f"**{c['title']}**"
        outline_lines.append(f"- {prefix}：{c['summary']}")
    parts.append("\n".join(outline_lines))

    # ## 逐字稿
    body_lines = ["## 逐字稿", ""]
    for c, paras in chapter_blocks:
        body_lines.append(f"### {c['title']}")
        body_lines.append("")
        for p in paras:
            body_lines.append(p)
            body_lines.append("")
    parts.append("\n".join(body_lines).rstrip())

    # ## 关系图（可选）
    diag = (plan.get("diagram_md") or "").strip()
    if diag:
        if not diag.startswith("## "):
            parts.append("## 关系图\n\n" + diag)
        else:
            parts.append(diag)

    return "\n\n".join(parts).rstrip() + "\n", polish_stats


def build_note_md(workdir, meta, ingest_meta, plan):
    """图文笔记 D1 组装：保留每张图原图双链 ![[douyin-<id>-NN.<ext>]] + 逐图忠实转写。"""
    manifest = os.path.join(workdir, "images-manifest.tsv")
    img_map = {}
    if os.path.exists(manifest):
        with open(manifest, encoding="utf-8") as f:
            for line in f.read().splitlines()[1:]:
                p = line.split("\t")
                if len(p) >= 4:
                    img_map[p[0]] = p[3]
                    img_map[str(int(p[0]))] = p[3]

    sections = plan.get("sections") or []
    total_chars = sum(len(s.get("text") or "") for s in sections)

    parts = []
    fm = (plan.get("frontmatter") or "").strip()
    if fm:
        if not fm.startswith("---"):
            fm = "---\n" + fm + "\n---"
        parts.append(fm)

    parts.append(build_callout("douyin", meta, ingest_meta, total_chars, is_note=True))

    desc = (meta.get("desc") or "").strip()
    if desc:
        parts.append(f"## 配文\n\n{desc}")

    body = ["## 图文正文", ""]
    for idx, sec in enumerate(sections, 1):
        nn = str(sec.get("nn") or idx)
        fname = img_map.get(nn) or img_map.get(nn.zfill(2)) or ""
        body.append(f"### 图 {int(nn) if nn.isdigit() else idx}")
        body.append("")
        if fname:
            body.append(f"![[{fname}]]")
            body.append("")
        body.append((sec.get("text") or "").strip())
        body.append("")
    parts.append("\n".join(body).rstrip())
    return "\n\n".join(parts).rstrip() + "\n"


def ensure_raw_index_skeleton(idx_path, today):
    if os.path.exists(idx_path):
        return
    os.makedirs(os.path.dirname(idx_path), exist_ok=True)
    skeleton = f"""## 统计

| 维度 | 数量 |
|------|------|
| 笔记数量 | 0 |
| 主题聚类 | 0 |
| 最后更新 | {today} |

## 完整文件清单

| 文件 | 主题聚类 | 录入日期 |
|---|---|---|

## 按主题聚类

## 处理流程

```
新文件落入 Raw/ → nb-vault-save 同步登记到本索引
  → nb-vault-tender「批量收纳」：命名 → 查重 → 归位（PARA）→ 挂 MOC
  → 处理完一篇：从本索引移除
```

## 已处理

## 维护

- 新增文件 → 「完整文件清单」加一行（保持时间倒序）+ 归入聚类 + 统计数字 +1
- 处理完成 → 从清单移除
- 主题聚类变动 → 重排章节顺序
"""
    with open(idx_path, "w", encoding="utf-8") as f:
        f.write(skeleton)


def sync_raw_index(vault, note_stem, cluster, one_liner):
    """机械同步 00-Inbox\\Raw-Index.md：查重 / 首行插入 / 聚类挂载 / 统计+1。"""
    today = datetime.date.today().strftime("%Y-%m-%d")
    idx_path = os.path.join(vault, "00-Inbox", "Raw-Index.md")
    ensure_raw_index_skeleton(idx_path, today)

    with open(idx_path, encoding="utf-8") as f:
        content = f.read()

    wikilink = f"[[{note_stem}]]"
    # 查重：若完整文件清单中已存在该双链，直接跳过索引更新
    if f"| {wikilink} |" in content:
        return {"synced": False, "action": "dedup_skipped", "index_path": idx_path}

    cluster = (cluster or "未分类").strip()
    one_liner = (one_liner or "").strip()
    if one_liner and not one_liner.startswith("核心命题："):
        one_liner = "核心命题：" + one_liner

    # 1. 在完整文件清单表头 `|---|---|---|` 下首行插入
    sep_pat = re.compile(r"(\|\s*-+\s*\|\s*-+\s*\|\s*-+\s*\|\r?\n)")
    new_row = f"| {wikilink} | {cluster} | {today} |\n"
    if sep_pat.search(content):
        content = sep_pat.sub(lambda m: m.group(1) + new_row, content, count=1)
    else:
        content += f"\n{new_row}"

    # 2. 挂载到 ## 按主题聚类 下的 ### {cluster}（不存在则新建聚类）
    bullet = f"- {wikilink}" + (f" — {one_liner}" if one_liner else "") + "\n"
    cluster_hdr = f"### {cluster}"
    new_cluster_created = False

    lines = content.splitlines(keepends=True)
    hdr_idx = None
    for i, ln in enumerate(lines):
        if ln.strip() == cluster_hdr:
            hdr_idx = i
            break

    if hdr_idx is not None:
        # 插到该聚类小节最后一个条目之后（下一个 ### 或 ## 之前）
        insert_at = hdr_idx + 1
        while insert_at < len(lines) and not lines[insert_at].startswith(("### ", "## ")):
            insert_at += 1
        # 回退跳过尾部空行，紧跟条目后插入
        while insert_at > hdr_idx + 1 and lines[insert_at - 1].strip() == "":
            insert_at -= 1
        lines.insert(insert_at, bullet)
        content = "".join(lines)
    else:
        new_cluster_created = True
        new_sec = f"\n{cluster_hdr}\n\n{bullet}\n"
        # 插在 `## 处理流程` 之前，或文件末尾
        proc_idx = None
        for i, ln in enumerate(lines):
            if ln.strip() == "## 处理流程":
                proc_idx = i
                break
        if proc_idx is not None:
            lines.insert(proc_idx, new_sec)
            content = "".join(lines)
        else:
            content = content.rstrip() + "\n" + new_sec

    # 3. 更新统计数字（笔记数量 +1，如新建聚类则主题聚类 +1，更新最后更新日期）
    def _inc_metric(text, label, delta=1):
        pat = re.compile(rf"(\|\s*{re.escape(label)}\s*\|\s*)(\d+)(\s*\|)")
        return pat.sub(lambda m: f"{m.group(1)}{int(m.group(2)) + delta}{m.group(3)}", text, count=1)

    content = _inc_metric(content, "笔记数量", 1)
    if new_cluster_created:
        content = _inc_metric(content, "主题聚类", 1)
    content = re.sub(
        r"(\|\s*最后更新\s*\|\s*)[^|\r\n]+?(\s*\|)",
        rf"\g<1>{today}\g<2>",
        content,
        count=1,
    )

    with open(idx_path, "w", encoding="utf-8") as f:
        f.write(content)

    return {
        "synced": True,
        "action": "new_cluster_added" if new_cluster_created else "appended_to_cluster",
        "cluster": cluster,
        "index_path": idx_path,
    }


def is_in_raw_dir(out_path, vault):
    raw_dir = os.path.normcase(os.path.abspath(os.path.join(vault, "00-Inbox", "Raw")))
    parent = os.path.normcase(os.path.abspath(os.path.dirname(out_path)))
    return parent == raw_dir


def main():
    ap = argparse.ArgumentParser(description="nb-vault-save 毫秒级组装、写盘与 Raw 索引同步器")
    ap.add_argument("--workdir", required=True, help="ingest.py 生成的临时工作目录")
    ap.add_argument("--plan", default="", help="plan.json 路径（省略则从 stdin 读取）")
    ap.add_argument("--vault", default=DEFAULT_VAULT, help="Obsidian Vault 根目录")
    ap.add_argument("--out", default="", help="显式指定输出 .md 路径（默认落 Raw）")
    ap.add_argument("--polish", choices=("auto", "groq", "none"), default="auto",
                    help="正文精修模式：auto(有 Groq Key 自动用 qwen3.8-27b 并发精修) | groq | none")
    ap.add_argument("--keep-workdir", action="store_true", help="保留临时工作目录，不清理")
    args = ap.parse_args()

    if args.plan:
        with open(args.plan, encoding="utf-8-sig") as f:
            plan = json.load(f)
    else:
        plan = json.load(sys.stdin)

    meta = {}
    meta_p = os.path.join(args.workdir, "meta.json")
    if os.path.exists(meta_p):
        with open(meta_p, encoding="utf-8-sig") as f:
            meta = json.load(f)

    ingest_meta = {}
    im_p = os.path.join(args.workdir, "ingest_meta.json")
    if os.path.exists(im_p):
        with open(im_p, encoding="utf-8-sig") as f:
            ingest_meta = json.load(f)

    is_note = (ingest_meta.get("kind") == "note" or meta.get("item_kind") == "note" or bool(plan.get("sections")))
    mode = ingest_meta.get("mode") or ("douyin" if meta else "local")

    # 生成 Markdown
    polish_stats = {"enabled": False, "reason": "note_mode"}
    if is_note:
        md = build_note_md(args.workdir, meta, ingest_meta, plan)
    else:
        md, polish_stats = build_video_or_text_md(args.workdir, meta, ingest_meta, plan, polish_mode=args.polish)

    # 计算落盘路径
    if args.out:
        out_path = args.out
        if not out_path.lower().endswith(".md"):
            out_path += ".md"
    else:
        raw_title = plan.get("title") or meta.get("desc") or ingest_meta.get("title_hint") or "未命名内容"
        clean_title = sanitize_title(raw_title)
        suffix = "抖音文案" if mode == "douyin" else "文稿梳理"
        if clean_title.endswith(f"-{suffix}"):
            fname = f"{clean_title}.md"
        else:
            fname = f"{clean_title}-{suffix}.md"
        out_path = os.path.join(args.vault, "00-Inbox", "Raw", fname)

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    existed = os.path.exists(out_path)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(md)
    nbytes = os.path.getsize(out_path)

    note_stem = os.path.splitext(os.path.basename(out_path))[0]
    in_raw = is_in_raw_dir(out_path, args.vault)
    index_res = {"synced": False, "action": "non_raw_skipped"}
    if in_raw:
        index_res = sync_raw_index(
            args.vault,
            note_stem,
            plan.get("cluster") or "未分类",
            plan.get("cluster_one_liner") or "",
        )

    cleaned = False
    if not args.keep_workdir and os.path.isdir(args.workdir):
        # 仅安全清理前缀为 dy-/tp- 的临时工作目录，防止误删任意目录
        bname = os.path.basename(os.path.normpath(args.workdir))
        if bname.startswith(("dy-", "tp-")):
            shutil.rmtree(args.workdir, ignore_errors=True)
            cleaned = not os.path.exists(args.workdir)

    report = {
        "out_path": out_path,
        "wikilink": f"[[00-Inbox/Raw/{note_stem}]]" if in_raw else f"[[{note_stem}]]",
        "bytes": nbytes,
        "action": "全量改写" if existed else "新建",
        "frontmatter": "有（显式指定）" if (plan.get("frontmatter") or "").strip() else "无（按约定留空）",
        "source_label": ingest_meta.get("source_label") or ("图文 OCR" if is_note else "语音转写"),
        "polish": polish_stats,
        "uncertain_terms": plan.get("uncertain_terms") or [],
        "raw_index": index_res,
        "workdir_cleaned": cleaned,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
