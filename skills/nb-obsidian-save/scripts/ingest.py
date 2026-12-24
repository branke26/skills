# -*- coding: utf-8 -*-
"""
nb-obsidian-save 一键高速取回管线（替代多轮 resolve → fetch_http → download → transcribe / note_images）。

用法:
  # 抖音单链接 / 分享口令 / 多链接文本（自动提取并全并发处理）
  python ingest.py "<链接或口令文本>" [--vault "<Obsidian根目录>"] [--save-video] [--backend auto|groq|local-fast|whisper]

  # 多个链接显式传入
  python ingest.py "<链接1>" "<链接2>" ...

  # 本地录音或文稿文件
  python ingest.py --file "<本地音频或文稿路径>" [--vault "<Obsidian根目录>"]

产物与输出:
  - 每个条目独立临时工作目录（<TMP>\\dy-<6位> 或 <TMP>\\tp-<6位>）
  - 视频：meta.json + subtitles.txt（有官方字幕时跳过下载）或 audio.mp3 + transcript.txt + transcript_numbered.txt
  - 图文：meta.json + detail.json + 90 Attachments\\douyin-<id>\\* + images-manifest.tsv
  - 末尾打印 JSON 摘要（含每个条目的 workdir、元数据、文案路径/图片路径列表、当前 !Index-Raw 已有聚类列表）
"""
import argparse
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(SCRIPT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import netenv  # noqa: E402
import extract_links  # noqa: E402
import fetch_http  # noqa: E402
import download as dl_mod  # noqa: E402
import note_images  # noqa: E402
import asr_groq  # noqa: E402

AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac", ".wma", ".opus", ".mp4", ".mkv", ".mov"}
TEXT_EXTS = {".txt", ".md", ".srt", ".vtt"}
DEFAULT_VAULT = os.environ.get("OBSIDIAN_VAULT_PATH") or os.path.join(os.path.expanduser("~"), "Desktop", "Obsidian")


def get_tmp_root():
    for cand in (r"C:\tmp", tempfile.gettempdir()):
        if os.path.isdir(cand):
            return cand
    return tempfile.gettempdir()


def make_workdir(prefix):
    root = get_tmp_root()
    wd = os.path.join(root, f"{prefix}-{uuid.uuid4().hex[:6]}")
    os.makedirs(wd, exist_ok=True)
    return wd


def read_raw_index_clusters(vault):
    """按表格首次出现顺序返回主题。仅新索引不存在时回读旧聚类。"""
    from pathlib import Path
    inbox = Path(vault) / "00-Inbox"
    index = inbox / "!Index-Raw.md"
    legacy = not index.exists()
    try:
        lines = (inbox / "Raw-Index.md" if legacy else index).read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return []
    topics = {}
    section = False
    for line in lines:
        s = line.strip()
        if s.startswith("## "):
            section = legacy and s == "## 按主题聚类"
        elif section and s.startswith("### "):
            topics[s[4:].strip()] = None
        elif s.startswith("|"):
            cells = [c.strip() for c in re.split(r"(?<!\\)\|", s.strip("|"))]
            if len(cells) != 4:
                continue
            if re.fullmatch(r"R\d{6}-[1-9]\d*", cells[0]) and cells[1].startswith("[[") and cells[2]:
                topics[cells[2]] = None
            elif cells[0].startswith("[[") and cells[1]:
                topics[cells[1]] = None
    return list(topics)


def fmt_mmss(sec):
    s = max(0, int(round(sec)))
    m, r = divmod(s, 60)
    return f"{m:02d}:{r:02d}"


def build_numbered_transcript(transcript_path, out_path):
    """将 [  12.30-  15.80] text 转为带行号和 MM:SS 的紧凑阅读稿，便于快速切章节。"""
    line_re = re.compile(r"^\[\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*\]\s*(.*)$")
    out_lines = []
    with open(transcript_path, encoding="utf-8") as f:
        for idx, raw in enumerate(f, 1):
            raw = raw.strip()
            if not raw:
                continue
            m = line_re.match(raw)
            if m:
                st = float(m.group(1))
                txt = m.group(3).strip()
                out_lines.append(f"{idx:04d} [{fmt_mmss(st)}|{int(st)}s] {txt}")
            else:
                out_lines.append(f"{idx:04d} {raw}")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(out_lines))
    return len(out_lines)


def build_transcribe_prompt(title_hint=""):
    """组合简体引导 + 当前视频标题/简介/文件名（含专名线索）+ references/terms.md 偏置。
    Groq/Whisper prompt 建议控制在 ~420 字以内，把当前条目的标题放在最前权重最高。"""
    base = "以下是简体中文的普通话口播转写。"
    clean_hint = re.sub(r"\s+", " ", (title_hint or "")).strip()[:150]
    head = f"{base}主题：{clean_hint}。" if clean_hint else base
    terms_path = os.path.join(SKILL_DIR, "references", "terms.md")
    bias = ""
    if os.path.exists(terms_path):
        try:
            with open(terms_path, encoding="utf-8") as f:
                txt = f.read()
            m = re.search(r"```[^\n]*\n(.*?)```", txt, re.S)
            if m:
                bias = m.group(1).strip().replace("\n", " ")
        except Exception:
            pass
    combined = f"{head} {bias}".strip() if bias else head
    return combined[:420]


def run_transcribe(audio_path, out_txt, backend="auto", language="auto", prompt=""):
    """调用 transcribe.py（自动走 Groq → local-fast → whisper），返回 (engine_label, elapsed_sec)。"""
    t0 = time.time()
    cmd = [
        sys.executable,
        os.path.join(SCRIPT_DIR, "transcribe.py"),
        audio_path,
        out_txt,
        "--backend", backend,
        "--language", language,
        "--quiet",
    ]
    if prompt:
        cmd += ["--prompt", prompt]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    elapsed = time.time() - t0
    if r.returncode != 0 or not os.path.exists(out_txt):
        err = (r.stderr or r.stdout or "")[-400:]
        raise RuntimeError(f"转写失败 (rc={r.returncode}): {err}")
    stdout = r.stdout or ""
    if "完成(groq)" in stdout:
        engine = "Groq whisper-large-v3-turbo 云端转写"
    elif "完成(local-fast)" in stdout or "local-fast 完成" in stdout:
        engine = "本地 sherpa-onnx SenseVoiceSmall 转写"
    else:
        engine = "faster-whisper 本地转写"
    return engine, round(elapsed, 2)


def process_douyin_link(link, vault, save_video=False, backend="auto", language="auto"):
    t_start = time.time()
    workdir = make_workdir("dy")
    res = {
        "input": link,
        "mode": "douyin",
        "workdir": workdir,
        "fallback_playwright": False,
        "timings": {},
    }

    # 1. 元数据抓取（纯 HTTP 优先，视频失败兜底 Playwright）
    t0 = time.time()
    try:
        meta, detail, kind = fetch_http.fetch(link, workdir)
    except Exception as http_err:
        # 尝试解析 ID 判断是否为视频，仅视频兜底 capture.py
        print(f"[warn] HTTP 抓取失败({str(http_err)[:100]})，尝试判断能否走 Playwright 兜底...", file=sys.stderr)
        try:
            from resolve import resolve as resolve_link
            rkind, item_id = resolve_link(link)
        except Exception:
            raise http_err
        if rkind != "video":
            raise http_err
        cap = subprocess.run(
            [sys.executable, os.path.join(SCRIPT_DIR, "capture.py"), item_id, workdir],
            capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
        if cap.returncode != 0:
            raise RuntimeError(f"HTTP 与 Playwright 兜底均失败: {(cap.stderr or cap.stdout)[-240:]}")
        with open(os.path.join(workdir, "meta.json"), encoding="utf-8") as f:
            meta = json.load(f)
        meta["item_kind"] = "video"
        meta["source_link"] = link
        with open(os.path.join(workdir, "meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=1)
        kind = "video"
        res["fallback_playwright"] = True

    res["timings"]["fetch_meta_sec"] = round(time.time() - t0, 2)
    res["kind"] = kind
    res["meta"] = {
        "aweme_id": meta.get("aweme_id"),
        "desc": meta.get("desc") or "",
        "author": meta.get("author") or "",
        "follower_count": meta.get("follower_count") or 0,
        "create_time": meta.get("create_time"),
        "duration_ms": meta.get("duration_ms") or 0,
        "statistics": meta.get("statistics") or {},
        "source_link": meta.get("source_link") or link,
    }

    # 2A. 图文笔记 → 并发下载图片
    if kind == "note":
        t1 = time.time()
        attachments = os.path.join(vault, "90 Attachments")
        rc = note_images.main(workdir, attachments=attachments)
        res["timings"]["download_images_sec"] = round(time.time() - t1, 2)
        manifest = os.path.join(workdir, "images-manifest.tsv")
        imgs = []
        if os.path.exists(manifest):
            with open(manifest, encoding="utf-8") as f:
                for line in f.read().splitlines()[1:]:
                    parts = line.split("\t")
                    if len(parts) >= 5:
                        imgs.append({
                            "nn": parts[0],
                            "ext": parts[1],
                            "bytes": int(parts[2]),
                            "filename": parts[3],
                            "path": parts[4],
                        })
        res["images"] = imgs
        res["images_ok"] = (rc == 0)
        res["source_label"] = "图文 OCR"
        res["timings"]["total_sec"] = round(time.time() - t_start, 2)
        with open(os.path.join(workdir, "ingest_meta.json"), "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        return res

    # 2B. 视频 → 官方字幕优先，否则低码率直抽 mp3 + 高速转写
    t1 = time.time()
    dl_out = dl_mod.main(workdir, save_video=save_video, audio_format="mp3")
    res["timings"]["download_sec"] = round(time.time() - t1, 2)

    if dl_out.get("subtitles"):
        res["source_label"] = "官方字幕"
        res["transcript_path"] = dl_out["subtitles"]
        with open(dl_out["subtitles"], encoding="utf-8") as f:
            txt = f.read()
        res["char_count"] = len(txt)
        res["has_timestamps"] = False
    else:
        audio_path = dl_out.get("audio")
        if not audio_path or not os.path.exists(audio_path):
            raise RuntimeError("未获取到字幕也未获取到音轨")
        tr_path = os.path.join(workdir, "transcript.txt")
        prompt = build_transcribe_prompt(meta.get("desc") or "")
        engine, tr_sec = run_transcribe(
            audio_path, tr_path, backend=backend, language=language, prompt=prompt
        )
        res["timings"]["transcribe_sec"] = tr_sec
        res["source_label"] = engine
        res["transcript_path"] = tr_path
        num_path = os.path.join(workdir, "transcript_numbered.txt")
        n_segs = build_numbered_transcript(tr_path, num_path)
        res["numbered_transcript_path"] = num_path
        res["segment_count"] = n_segs
        with open(tr_path, encoding="utf-8") as f:
            res["char_count"] = len(f.read())
        res["has_timestamps"] = True

    if dl_out.get("video"):
        res["video_path"] = dl_out["video"]

    # 持久化一份 ingest_meta.json 供 assemble.py 读取文案来源与链接
    with open(os.path.join(workdir, "ingest_meta.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)

    res["timings"]["total_sec"] = round(time.time() - t_start, 2)
    return res


def process_local_file(file_path, backend="auto", language="auto"):
    t_start = time.time()
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"文件不存在: {file_path}")
    workdir = make_workdir("tp")
    ext = os.path.splitext(file_path)[1].lower()
    base_name = os.path.splitext(os.path.basename(file_path))[0]
    res = {
        "input": file_path,
        "mode": "local",
        "workdir": workdir,
        "title_hint": base_name,
        "timings": {},
    }

    if ext in AUDIO_EXTS:
        res["kind"] = "audio"
        tr_path = os.path.join(workdir, "transcript.txt")
        prompt = build_transcribe_prompt(base_name)
        engine, tr_sec = run_transcribe(
            file_path, tr_path, backend=backend, language=language, prompt=prompt
        )
        res["timings"]["transcribe_sec"] = tr_sec
        res["source_label"] = engine
        res["is_transcribed"] = True
        res["transcript_path"] = tr_path
        num_path = os.path.join(workdir, "transcript_numbered.txt")
        res["segment_count"] = build_numbered_transcript(tr_path, num_path)
        res["numbered_transcript_path"] = num_path
        with open(tr_path, encoding="utf-8") as f:
            res["char_count"] = len(f.read())
        res["has_timestamps"] = True
    else:
        res["kind"] = "text"
        dst = os.path.join(workdir, "transcript.txt")
        shutil.copy2(file_path, dst)
        with open(dst, encoding="utf-8", errors="ignore") as f:
            raw = f.read()
        res["source_label"] = f"原始文稿（{os.path.basename(file_path)}）"
        res["is_transcribed"] = False
        res["transcript_path"] = dst
        res["char_count"] = len(raw)
        res["has_timestamps"] = (ext in (".srt", ".vtt") or bool(re.search(r"^\[\s*\d+", raw, re.M)))

    with open(os.path.join(workdir, "ingest_meta.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)

    res["timings"]["total_sec"] = round(time.time() - t_start, 2)
    return res


def main():
    ap = argparse.ArgumentParser(description="nb-obsidian-save 一键高速取回管线")
    ap.add_argument("inputs", nargs="*", help="抖音链接、分享口令文本或本地文件路径")
    ap.add_argument("--file", dest="files", action="append", default=[], help="显式指定本地音频/文稿文件")
    ap.add_argument("--vault", default=DEFAULT_VAULT, help="Obsidian Vault 根目录")
    ap.add_argument("--save-video", action="store_true", help="同时保留原始视频 mp4")
    ap.add_argument("--backend", choices=("auto", "groq", "local-fast", "whisper"), default="auto")
    ap.add_argument("--language", default="auto", help="转写语种（默认 auto）")
    ap.add_argument("--json-out", default="", help="将结果摘要同时写入指定 JSON 文件")
    args = ap.parse_args()

    netenv.ensure_direct_if_proxy_dead()

    links = []
    local_files = list(args.files)
    for item in args.inputs:
        if os.path.exists(item):
            local_files.append(item)
        else:
            found = extract_links.extract(item)
            if found:
                for u in found:
                    if u not in links:
                        links.append(u)
            elif re.fullmatch(r"\d{15,25}", item.strip()):
                links.append(item.strip())

    if not links and not local_files:
        raise SystemExit("[error] 未检测到有效抖音链接或本地文件")

    t_all = time.time()
    results = []
    errors = []

    tasks = [("douyin", u) for u in links] + [("local", f) for f in local_files]
    if len(tasks) == 1:
        kind, val = tasks[0]
        try:
            if kind == "douyin":
                results.append(process_douyin_link(val, args.vault, args.save_video, args.backend, args.language))
            else:
                results.append(process_local_file(val, args.backend, args.language))
        except Exception as e:
            errors.append({"input": val, "error": str(e)})
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(tasks))) as pool:
            fut_map = {}
            for kind, val in tasks:
                if kind == "douyin":
                    fut = pool.submit(process_douyin_link, val, args.vault, args.save_video, args.backend, args.language)
                else:
                    fut = pool.submit(process_local_file, val, args.backend, args.language)
                fut_map[fut] = val
            for fut in concurrent.futures.as_completed(fut_map):
                val = fut_map[fut]
                try:
                    results.append(fut.result())
                except Exception as e:
                    errors.append({"input": val, "error": str(e)})

    summary = {
        "vault": args.vault,
        "groq_configured": asr_groq.has_groq_key(),
        "raw_index_clusters": read_raw_index_clusters(args.vault),
        "total_elapsed_sec": round(time.time() - t_all, 2),
        "items": results,
        "errors": errors,
    }
    out_json = json.dumps(summary, ensure_ascii=False, indent=2)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            f.write(out_json)
    print("\n=== INGEST_SUMMARY_JSON ===")
    print(out_json)
    if errors and not results:
        sys.exit(1)


if __name__ == "__main__":
    main()
