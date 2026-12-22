# -*- coding: utf-8 -*-
"""
取音轨 / 取视频。

用法: python download.py <工作目录> [--save-video]

产物（工作目录）:
  audio.wav     16kHz 单声道音轨（默认唯一产物）
  subtitles.txt 官方字幕文本（如有）
  video.mp4     仅当传 --save-video 时保留

默认路径（2026-11-10 重构，起因：16 分钟视频下了 16 次共 1.5GB，耗时 16 分钟）:
1. **ffmpeg 直接从 play_addr 抽音轨**——一次请求、边下边解码、不落盘 mp4。
   旧流程"下 73MB mp4 → probe 分辨率 → 抽 wav → 删 mp4"在网络 3-4 MB/s 下耗时相同，
   但多占 73MB 磁盘、多两次子进程。
2. 音频时长对照 meta.json 的 duration_ms 校验，低于 95% 视为截断，换 URL 重试一次。

--save-video 路径（要视频文件的场景，2026-11-09 用户反馈"这不是源视频"）:
- 走画质阶梯（ratio=default 优先，拿原始分辨率），下载成功即用**第一档**，不逐档比对；
- 源分辨率拿不到时**保留实际拿到的最好那份**并 warn，不再删光自杀。

失败阶梯：ffmpeg 直抽所有 URL 变体失败 → --save-video 式的下载兜底 → 仍失败才抛错，
错误信息带上每个 URL 的失败原因（旧版抛 last_err=None，等于没说）。
"""
import json, os, re, subprocess, sys, urllib.request

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import netenv  # noqa: E402  死代理自动直连

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
REFERER = "https://www.douyin.com/"
DUR_RATIO = 0.95  # 音轨短于 meta 时长的这个比例 → 判定截断


# ---------- 通用 ----------

def media_duration(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def expected_duration(meta):
    """meta.json 的 duration_ms（秒）。没有则返回 None（不做时长校验）。"""
    ms = meta.get("duration_ms")
    if isinstance(ms, (int, float)) and ms > 0:
        return ms / 1000.0
    return None


def source_resolution(workdir):
    """detail.json 里的源分辨率（抖音写的是上传原始尺寸，可能远大于 CDN 转码版）。
    仅 --save-video 用于提示"拿到的比源分辨率低"。拿不到返回 None。

    注意：meta.json 没有 video 字段（只有 aweme_id/desc/play_url 等 11 项），
    源分辨率只在 detail.json 里。
    """
    try:
        with open(os.path.join(workdir, "detail.json"), encoding="utf-8") as f:
            detail = json.load(f)
    except Exception:
        return None
    v = detail.get("video") or {}
    w, h = v.get("width"), v.get("height")
    if isinstance(w, int) and isinstance(h, int) and h > 0:
        return (w, h)
    return None


def url_variants(url):
    """无水印 play 变体优先，其次 SSR 原地址（playwm）。去重保序。"""
    out = []
    for u in (url.replace("playwm", "play"), url):
        if u and u not in out:
            out.append(u)
    return out


def subtitle_text(meta):
    """尝试抓官方字幕。优先内嵌文本字段；否则从 subtitle url 下载 srt 并剥掉时间轴。
    成功返回纯文本，失败返回 None（交给 Whisper 回退）。"""
    subs = meta.get("subtitles")
    if not subs:
        return None
    for s in subs:
        if isinstance(s, dict):
            text = s.get("text") or s.get("url_text") or s.get("caption_text")
            if text:
                return text
    for s in subs:
        url = s.get("url") if isinstance(s, dict) else None
        if not url or not url.startswith("http"):
            continue
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": REFERER})
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read().decode("utf-8", errors="ignore")
            lines = []
            for line in raw.splitlines():
                t = line.strip()
                if not t or re.match(r'^\d+$', t) or "-->" in t:
                    continue  # 剥掉 srt 序号和时间轴行
                lines.append(t)
            if lines:
                return "\n".join(lines)
            print(f"[warn] 字幕文件无有效文本: {url[:80]}", file=sys.stderr)
        except Exception as e:
            print(f"[warn] 字幕下载失败: {str(e)[:80]}", file=sys.stderr)
    return None


# ---------- 主路径：ffmpeg 直抽 ----------

def _audio_codec_args(audio_format):
    """mp3(32k 16kHz mono) 比 wav 小 ~8 倍，Groq/Whisper 均原生直吃。"""
    if audio_format == "mp3":
        return ["-vn", "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "32k"]
    return ["-vn", "-ac", "1", "-ar", "16000"]


def fetch_audio_direct(url, audio_path, want_dur=None, audio_format="wav", prefer_low=True):
    """ffmpeg 直接从 CDN 抽 16kHz 单声道音频，不落盘 mp4。
    prefer_low=True 优先拉 480p/540p 低码率流（音轨完全无损，视频体积小 60%~80%，下载快 3~5x）。
    返回 (成功?, 失败原因列表)。时长不达标视为失败并换候选重试。"""
    errs = []
    cands = low_quality_candidates(url) if prefer_low else url_variants(url)
    # 最多尝试前 4 个最具代表性的 URL（480p play / 540p play / 720p play / 原地址 play）避免过长串行重试
    seen_ratios = []
    for c in cands:
        if "playwm" not in c and c not in seen_ratios:
            seen_ratios.append(c)
    for c in url_variants(url):
        if c not in seen_ratios:
            seen_ratios.append(c)
    codec_args = _audio_codec_args(audio_format)

    for cand in seen_ratios[:5]:
        if os.path.exists(audio_path):
            os.remove(audio_path)
        # -headers 需要 CRLF 结尾；ffmpeg 自己不吃系统代理，靠环境变量
        r = subprocess.run(
            ["ffmpeg", "-y", "-nostdin", "-loglevel", "error",
             "-headers", f"Referer: {REFERER}\r\nUser-Agent: {UA}\r\n",
             "-i", cand, *codec_args, audio_path],
            capture_output=True, text=True)
        if r.returncode != 0 or not os.path.exists(audio_path):
            msg = (r.stderr or "").strip()[-160:] or f"ffmpeg rc={r.returncode}"
            errs.append(f"[直抽] {cand[:60]}: {msg}")
            continue
        got = media_duration(audio_path)
        if want_dur and got and got < want_dur * DUR_RATIO:
            errs.append(f"[直抽] 音频 {got:.1f}s < 预期 {want_dur:.1f}s，疑似截断")
            continue
        size = os.path.getsize(audio_path)
        dur = f"{got:.1f}s" if got else "时长未知"
        print(f"[ok] 音轨已取回（ffmpeg 直抽 {audio_format}，{size/1048576:.2f} MB，{dur}）")
        return True, errs
    if os.path.exists(audio_path):
        os.remove(audio_path)
    return False, errs


# ---------- 兜底 / 要视频：下载 mp4 ----------

def download_once(url, path):
    """下载并按 Content-Length 校验完整性。返回字节数；截断抛 RuntimeError。"""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": REFERER})
    with urllib.request.urlopen(req, timeout=120) as r, open(path, "wb") as f:
        expect = r.headers.get("Content-Length")
        total = 0
        while True:
            chunk = r.read(1024 * 256)
            if not chunk:
                break
            f.write(chunk)
            total += len(chunk)
    if expect and abs(total - int(expect)) > 1024:
        raise RuntimeError(f"下载不完整: 实收 {total} / 应为 {expect} 字节")
    return total


def probe_resolution(path):
    """返回 (宽, 高)；探测失败返回 None。仅 --save-video 需要。"""
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", path],
        capture_output=True, text=True)
    m = re.search(r"(\d+)x(\d+)", r.stdout or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def quality_candidates(url):
    """画质阶梯：先把 ratio 改 default（拿原始分辨率），再退回 SSR 原地址；
    每档无水印 play 变体在前。仅 --save-video 使用。"""
    default_url = re.sub(r"([?&])ratio=[^&]*", r"\1ratio=default", url)
    if default_url == url:
        default_url = url + ("&" if "?" in url else "?") + "ratio=default"
    ordered = []
    for u in (default_url, url):
        for cand in url_variants(u):
            if cand not in ordered:
                ordered.append(cand)
    return ordered


def low_quality_candidates(url):
    """只要音轨时优先最小码率档（480p → 540p → 720p → 原地址），省带宽提速 3~5x。"""
    ordered = []
    for ratio in ("480p", "540p", "720p"):
        u = re.sub(r"([?&])ratio=[^&]*", rf"\1ratio={ratio}", url)
        if u == url:
            u = url + ("&" if "?" in url else "?") + f"ratio={ratio}"
        for cand in url_variants(u):
            if cand not in ordered:
                ordered.append(cand)
    for cand in url_variants(url):
        if cand not in ordered:
            ordered.append(cand)
    return ordered


def download_video(url, video_path, want_res=None, low=False):
    """下载 mp4。**第一份成功即用**，不逐档比对分辨率（2026-11-10 重构：
    旧版发现画质不达标就删档重下，4 档全不达标时删光并抛 last_err=None）。

    want_res 只用于提示：拿到低于源分辨率的版本时 warn，但**保留**而不是删掉。
    low=True 走低码率阶梯（兜底抽音轨场景），此时不报分辨率告警。
    """
    errs = []
    for cand in (low_quality_candidates(url) if low else quality_candidates(url)):
        for attempt in (1, 2):
            try:
                total = download_once(cand, video_path)
            except Exception as e:
                errs.append(f"[下载/{attempt}] {cand[:60]}: {str(e)[:120]}")
                if os.path.exists(video_path):
                    os.remove(video_path)
                continue
            res = probe_resolution(video_path)
            dims = f"{res[0]}x{res[1]}" if res else "分辨率未知"
            print(f"[ok] 视频已下载: {video_path} ({total/1048576:.1f} MB, {dims}, "
                  f"{'有水印' if 'playwm' in cand else '无水印'})")
            if want_res and res and res[1] < want_res[1]:
                # 拿不到源分辨率时不再删档：保留能拿到的最好那份继续，仅告警
                print(f"[warn] 该档 {res[1]}p < 源 {want_res[1]}p（CDN 可能只提供转码版）",
                      file=sys.stderr)
            return total
    raise RuntimeError("视频下载失败:\n  " + "\n  ".join(errs[-4:]))


def extract_audio(video_path, audio_path, audio_format="wav"):
    codec_args = _audio_codec_args(audio_format)
    r = subprocess.run(
        ["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-i", video_path, *codec_args, audio_path],
        capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(audio_path):
        raise RuntimeError(f"提音轨失败: {(r.stderr or '')[-300:]}")
    if "partial file" in (r.stderr or "").lower():
        if os.path.exists(audio_path):
            os.remove(audio_path)
        raise RuntimeError("视频文件不完整（ffmpeg: partial file）")


# ---------- 入口 ----------

def main(workdir, save_video=False, audio_format="wav", force_audio=False):
    with open(os.path.join(workdir, "meta.json"), encoding="utf-8") as f:
        meta = json.load(f)

    sub_path = None
    sub_text = subtitle_text(meta)
    if sub_text:
        sub_path = os.path.join(workdir, "subtitles.txt")
        with open(sub_path, "w", encoding="utf-8") as f:
            f.write(sub_text)
        print(f"[ok] 官方字幕已保存 ({len(sub_text)} 字)")
        print(f"内容预览: {sub_text[:120]}")
        # 已有官方字幕且不需要保存原视频 → 直接跳过音轨下载（省去整条视频下载与转写）
        if not save_video and not force_audio:
            print("[ok] 已有官方字幕，跳过音轨下载")
            return {"subtitles": sub_path, "audio": None, "video": None}

    url = meta.get("play_url")
    ext = "mp3" if audio_format == "mp3" else "wav"
    audio_path = os.path.join(workdir, f"audio.{ext}")
    video_path = os.path.join(workdir, "video.mp4")
    want_dur = expected_duration(meta)
    want_res = source_resolution(workdir)

    # 已有音轨：合格就复用（幂等，支持重跑），不合格就删掉重来。
    # --save-video 例外：它要的是视频文件，音频已有不能代替，仍需往下走下载。
    if os.path.exists(audio_path) and os.path.getsize(audio_path) > 1000:
        got = media_duration(audio_path)
        if not want_dur or (got and got >= want_dur * DUR_RATIO):
            if save_video:
                print(f"[ok] 音轨已存在: {audio_path}（--save-video 仍需下载视频）")
            else:
                print(f"[ok] 音轨已存在: {audio_path}")
                return {"subtitles": sub_path, "audio": audio_path, "video": None}
        else:
            print("[warn] 已有音轨时长不足，重新取回", file=sys.stderr)
            os.remove(audio_path)

    if not url:
        print("[warn] meta.json 无播放地址，跳过取回", file=sys.stderr)
        return {"subtitles": sub_path, "audio": None, "video": None}

    # 1. --save-video：直接走下载（要视频文件，直抽不产出 mp4）
    ok = False
    if save_video:
        download_video(url, video_path, want_res)
        if not os.path.exists(audio_path) or os.path.getsize(audio_path) < 1000:
            extract_audio(video_path, audio_path, audio_format=audio_format)
            print(f"[ok] 音轨: {audio_path}")
        ok = True
    else:
        # 2. 主路径：ffmpeg 低码率优先直抽（不落盘 mp4）
        ok, errs = fetch_audio_direct(url, audio_path, want_dur, audio_format=audio_format, prefer_low=True)

        # 3. 兜底：下载 mp4 → 抽音轨 → 删掉 mp4
        if not ok:
            diag = os.path.join(workdir, "dy-direct.err")
            try:
                with open(diag, "w", encoding="utf-8") as f:
                    f.write("\n".join(errs[-12:]) + "\n")
                print(f"[warn] 直抽失败原因已存: {diag}", file=sys.stderr)
            except Exception:
                pass
            print("[..] 直抽失败，回退下载 mp4（低码率档，只要音轨）...", file=sys.stderr)
            try:
                download_video(url, video_path, None, low=True)
                extract_audio(video_path, audio_path, audio_format=audio_format)
                ok = True
            except Exception as e:
                errs.append(f"[兜底] {str(e)[:200]}")
            finally:
                if os.path.exists(video_path):
                    os.remove(video_path)  # 只要音轨，mp4 是耗材

    if not ok:
        raise RuntimeError("音轨取回失败:\n  " + "\n  ".join(errs[-6:]))

    # 4. 最终时长校验
    got = media_duration(audio_path)
    if want_dur and got and got < want_dur * DUR_RATIO:
        raise RuntimeError(f"音轨时长异常: {got:.1f}s / 预期 {want_dur:.1f}s —— 疑似截断")
    print(f"[ok] 音轨: {audio_path} ({os.path.getsize(audio_path)/1048576:.2f} MB)")
    return {"subtitles": sub_path, "audio": audio_path, "video": video_path if save_video else None}


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("workdir")
    ap.add_argument("--save-video", action="store_true")
    ap.add_argument("--format", choices=("wav", "mp3"), default="wav",
                    help="音频输出格式：mp3(32k 极轻，云端/本地通用) 或 wav(默认兼容)")
    ap.add_argument("--force-audio", action="store_true", help="即使已有官方字幕也强制取音轨")
    args = ap.parse_args()
    netenv.ensure_direct_if_proxy_dead()
    main(args.workdir, save_video=args.save_video, audio_format=args.format, force_audio=args.force_audio)
