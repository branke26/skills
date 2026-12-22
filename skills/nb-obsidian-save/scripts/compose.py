# -*- coding: utf-8 -*-
"""
把转写/字幕整理成**带逐行时间戳的中间稿**，供 Claude 定位章节起点。

【已弃用 2026-09-28】实际流程无消费者——polish 阶段直接读 transcript.txt/subtitles.txt，
本脚本不再维护，保留仅为兼容。原因见 CHANGELOG.md。

用法: python compose.py <工作目录> <中间稿md路径>
读取工作目录的 meta.json + transcript.txt(或 subtitles.txt)，
生成带时间戳的中间稿 markdown，写入指定路径。

注意：这是**中间产物**，建议写到工作目录（如 timed_transcript.md），
**不要写进 Vault**。最终 md 由 Claude 按 references/template.md 章节化，
结构不同（无 H1、逐字稿不带时间戳、含章节要点与关系图）。

中间稿结构:
  # 标题（抖音文案）        ← 仅中间稿可见，最终稿无 H1
  > 来源：抖音视频 · 作者：xxx
  > 链接：...
  > 数据：点赞 x · 评论 x · 收藏 x · 分享 x · 时长 x 分 x 秒
  ## 完整文案
  带时间戳的逐字稿
"""
import json, os, sys

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")


def fmt_duration(ms):
    s = round(ms / 1000)
    m, sec = divmod(s, 60)
    return f"{m} 分 {sec} 秒" if m else f"{sec} 秒"


def build_transcript(workdir):
    """优先字幕，其次转写。返回 (带时间戳文本, 纯文本)。"""
    sub = os.path.join(workdir, "subtitles.txt")
    tr = os.path.join(workdir, "transcript.txt")
    if os.path.exists(sub):
        with open(sub, encoding="utf-8") as f:
            text = f.read().strip()
        return text, text, "官方字幕"
    if os.path.exists(tr):
        with open(tr, encoding="utf-8") as f:
            lines = [l.strip() for l in f if l.strip()]
        timed = "\n".join(lines)
        # 纯文本 = 去掉时间戳
        import re
        plain = re.sub(r'^\[[0-9.\- ]+\]\s*', '', timed, flags=re.M)
        return timed, plain, "Whisper 转写"
    return None, None, None


def main(workdir, out_md):
    with open(os.path.join(workdir, "meta.json"), encoding="utf-8") as f:
        meta = json.load(f)

    timed, plain, source = build_transcript(workdir)
    if not timed:
        print("[error] 工作目录既无字幕也无转写。", file=sys.stderr)
        sys.exit(1)

    title = meta.get("desc") or "抖音视频"
    author = meta.get("author") or "未知作者"
    st = meta.get("statistics") or {}
    duration = fmt_duration(meta.get("duration_ms") or 0)
    play_url = meta.get("play_url") or ""

    md = []
    md.append(f"# {title}（抖音文案）")
    md.append("")
    md.append("> 来源：抖音视频 · 作者：" + author)
    md.append("> 链接：" + play_url)
    md.append(f"> 数据：点赞 {st.get('digg_count',0)} · 评论 {st.get('comment_count',0)} · "
              f"收藏 {st.get('collect_count',0)} · 分享 {st.get('share_count',0)} · 时长 {duration}")
    md.append(f"> 文案来源：{source}")
    md.append("")
    md.append("## 完整文案")
    md.append("")
    md.append(timed)
    md.append("")

    with open(out_md, "w", encoding="utf-8") as f:
        f.write("\n".join(md))
    print(f"[ok] 中间稿已保存: {out_md}（仅供定位章节，最终 md 按 template.md 另写）")
    print(f"[info] 标题: {title}")
    print(f"[info] 作者: {author}")
    print(f"[info] 来源: {source}, {len(plain)} 字")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("用法: python compose.py <工作目录> <保存到md文件路径>")
    main(sys.argv[1], sys.argv[2])
