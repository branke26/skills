# -*- coding: utf-8 -*-
"""
Groq 云端高速语音转写（whisper-large-v3-turbo，免费额度 8 小时/天，约 200x~300x 实时率）。

特点：
- 纯 Python 标准库 + ffmpeg，零第三方依赖，启动 <50ms（任意 Python 解释器均可直接运行）
- 原生返回精确逐句时间戳（verbose_json）+ 支持 prompt 术语偏置 + 自动语种检测（中/英/中英混说通用）
- Key 只读环境变量 GROQ_API_KEY 或用户目录外置文件 %USERPROFILE%\\.nb-vault-save\\config.json，
  绝不放在 skill 目录内，防止同步发布时泄露。
- 音频 >20MB 或 >35 分钟时自动压缩/切片并多线程并发请求，合并偏移时间戳。

用法:
  python asr_groq.py <音频路径> <输出txt> [--prompt "..."] [--prompt-file f] [--language auto|zh|en]
  python asr_groq.py --set-key <YOUR_GROQ_KEY>   # 将 Key 写入 %USERPROFILE%\\.nb-vault-save\\config.json
  python asr_groq.py --check                     # 检查 Key 配置状态
"""
import argparse
import concurrent.futures
import json
import mimetypes
import os
import subprocess
import sys
import tempfile
import time
import uuid
import urllib.error
import urllib.request
from types import SimpleNamespace

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netenv  # noqa: E402

CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".nb-vault-save")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_MODEL = "whisper-large-v3-turbo"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # Groq 上限 25MB，留足余量
CHUNK_SEC = 1800  # 单片最长 30 分钟（24kbps mp3 约 5.4MB）
DIRECT_EXTS = {".mp3", ".ogg", ".m4a", ".opus", ".webm", ".flac"}


def load_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8-sig") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_api_key(api_key, base_url=None, model=None):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    cfg = load_config()
    cfg["groq_api_key"] = api_key.strip()
    if base_url:
        cfg["groq_base_url"] = base_url.strip().rstrip("/")
    if model:
        cfg["groq_model"] = model.strip()
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return CONFIG_PATH


def get_groq_settings(api_key=None, base_url=None, model=None):
    cfg = load_config()
    key = (api_key or os.environ.get("GROQ_API_KEY") or cfg.get("groq_api_key") or "").strip()
    url = (base_url or os.environ.get("GROQ_BASE_URL") or cfg.get("groq_base_url") or DEFAULT_BASE_URL).strip().rstrip("/")
    mdl = (model or os.environ.get("GROQ_ASR_MODEL") or cfg.get("groq_model") or DEFAULT_MODEL).strip()
    return key, url, mdl


def has_groq_key(api_key=None):
    key, _, _ = get_groq_settings(api_key=api_key)
    return bool(key)


def probe_duration(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def _encode_mp3(src, dst, start=None, duration=None):
    cmd = ["ffmpeg", "-y", "-nostdin", "-loglevel", "error"]
    if start is not None:
        cmd += ["-ss", f"{start:.2f}"]
    if duration is not None:
        cmd += ["-t", f"{duration:.2f}"]
    cmd += ["-i", src, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "24k", dst]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(dst):
        raise RuntimeError(f"ffmpeg 压缩音频失败: {(r.stderr or '')[-200:]}")


def _build_multipart(fields, file_field, file_path):
    boundary = f"----nbVaultSave{uuid.uuid4().hex}"
    parts = []
    for k, v in fields.items():
        if v is None or v == "":
            continue
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
            f"{v}\r\n".encode("utf-8")
        )
    fname = os.path.basename(file_path)
    ctype = mimetypes.guess_type(fname)[0] or "application/octet-stream"
    with open(file_path, "rb") as f:
        fdata = f.read()
    parts.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{file_field}"; filename="{fname}"\r\n'
        f"Content-Type: {ctype}\r\n\r\n".encode("utf-8")
    )
    parts.append(fdata)
    parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)
    return body, f"multipart/form-data; boundary={boundary}"


def _post_chunk(file_path, offset_sec, api_key, base_url, model, prompt="", language="", timeout=120):
    fields = {
        "model": model,
        "response_format": "verbose_json",
        "temperature": "0",
    }
    if language and language.lower() != "auto":
        fields["language"] = language
    if prompt:
        # Groq/Whisper prompt 建议控制在 ~224 tokens 以内，截断过长文本避免超限
        fields["prompt"] = prompt[:450]

    body, ctype = _build_multipart(fields, "file", file_path)
    endpoint = f"{base_url}/audio/transcriptions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": ctype,
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) nb-obsidian-save/0.8",
        "Accept": "application/json",
    }

    last_err = None
    for attempt in (1, 2):
        req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw)
            break
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", errors="ignore")[:240]
            except Exception:
                pass
            last_err = RuntimeError(f"Groq HTTP {e.code}: {err_body}")
            # 401/403/400 不重试，立刻抛出以触发本地兜底
            if e.code in (400, 401, 403, 413):
                raise last_err
            if attempt == 1:
                time.sleep(1.5)
        except Exception as e:
            last_err = RuntimeError(f"Groq 请求失败: {e}")
            if attempt == 1:
                time.sleep(1.5)
    else:
        raise last_err

    segs = []
    raw_segs = data.get("segments") or []
    if raw_segs:
        for s in raw_segs:
            txt = (s.get("text") or "").strip()
            if not txt:
                continue
            segs.append(SimpleNamespace(
                start=float(s.get("start", 0.0)) + offset_sec,
                end=float(s.get("end", 0.0)) + offset_sec,
                text=txt,
            ))
    else:
        txt = (data.get("text") or "").strip()
        if txt:
            dur = float(data.get("duration") or 0.0)
            segs.append(SimpleNamespace(start=offset_sec, end=offset_sec + dur, text=txt))

    return segs, data.get("language") or "", float(data.get("duration") or 0.0)


def transcribe_groq(audio_path, prompt="", language="auto", api_key=None, base_url=None, model=None):
    """用 Groq API 转写音频，返回 (segments, info_namespace)。"""
    key, url, mdl = get_groq_settings(api_key=api_key, base_url=base_url, model=model)
    if not key:
        raise RuntimeError(f"未配置 GROQ_API_KEY（环境变量或 {CONFIG_PATH}）")

    dur = probe_duration(audio_path) or 0.0
    ext = os.path.splitext(audio_path)[1].lower()
    size = os.path.getsize(audio_path)

    tmp_files = []
    chunks = []  # [(path, offset_sec)]
    try:
        if ext in DIRECT_EXTS and size <= MAX_UPLOAD_BYTES and (dur == 0.0 or dur <= CHUNK_SEC + 300):
            chunks.append((audio_path, 0.0))
        else:
            tmp_dir = tempfile.mkdtemp(prefix="groq-asr-")
            tmp_files.append(tmp_dir)
            if dur > CHUNK_SEC + 300:
                offset = 0.0
                idx = 0
                while offset < dur:
                    span = min(CHUNK_SEC, dur - offset)
                    out_p = os.path.join(tmp_dir, f"part_{idx:02d}.mp3")
                    _encode_mp3(audio_path, out_p, start=offset, duration=span)
                    chunks.append((out_p, offset))
                    offset += span
                    idx += 1
            else:
                out_p = os.path.join(tmp_dir, "audio.mp3")
                _encode_mp3(audio_path, out_p)
                chunks.append((out_p, 0.0))

        all_segs = []
        detected_lang = ""
        total_dur = 0.0

        if len(chunks) == 1:
            p, off = chunks[0]
            all_segs, detected_lang, total_dur = _post_chunk(
                p, off, key, url, mdl, prompt=prompt, language=language
            )
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(chunks))) as pool:
                futs = [
                    pool.submit(_post_chunk, p, off, key, url, mdl, prompt, language)
                    for p, off in chunks
                ]
                for fut in futs:
                    segs, lang, cdur = fut.result()
                    all_segs.extend(segs)
                    if not detected_lang and lang:
                        detected_lang = lang
                    total_dur += cdur
            all_segs.sort(key=lambda s: s.start)

        info = SimpleNamespace(
            duration=dur or total_dur,
            language=detected_lang or ("auto" if not language else language),
            backend="groq",
            model=mdl,
        )
        return all_segs, info
    finally:
        for d in tmp_files:
            try:
                import shutil
                shutil.rmtree(d, ignore_errors=True)
            except Exception:
                pass


def fmt_lines(segs):
    return [f"[{s.start:7.2f}-{s.end:7.2f}] {s.text.strip()}" for s in segs]


def main():
    ap = argparse.ArgumentParser(description="Groq whisper-large-v3-turbo 高速转写")
    ap.add_argument("audio", nargs="?", help="输入音频文件")
    ap.add_argument("out", nargs="?", help="输出转写 txt 路径")
    ap.add_argument("--prompt", default="", help="术语偏置 prompt")
    ap.add_argument("--prompt-file", default="", help="术语偏置文件")
    ap.add_argument("--language", default="auto", help="语种（默认 auto 自动检测）")
    ap.add_argument("--model", default="", help=f"模型名（默认 {DEFAULT_MODEL}）")
    ap.add_argument("--api-key", default="", help="显式传入 Groq API Key")
    ap.add_argument("--set-key", default="", help=f"保存 API Key 到 {CONFIG_PATH}")
    ap.add_argument("--check", action="store_true", help="检查当前 Key 配置状态")
    args = ap.parse_args()

    if args.set_key:
        p = save_api_key(args.set_key, model=args.model or None)
        print(f"[ok] Groq API Key 已保存到外置配置: {p}")
        return

    if args.check:
        key, url, mdl = get_groq_settings(api_key=args.api_key or None)
        if key:
            masked = key[:6] + "..." + key[-4:] if len(key) > 12 else "***"
            print(f"[ok] Groq 已配置 | key={masked} | model={mdl} | base={url}")
        else:
            print(f"[info] Groq 未配置（环境变量 GROQ_API_KEY 与 {CONFIG_PATH} 均为空）")
        return

    if not args.audio or not args.out:
        ap.error("需要提供 <音频路径> <输出txt>（或使用 --check / --set-key）")

    netenv.ensure_direct_if_proxy_dead()
    prompt = args.prompt
    if args.prompt_file and os.path.exists(args.prompt_file):
        with open(args.prompt_file, encoding="utf-8") as f:
            prompt = f.read().strip() or prompt

    t0 = time.time()
    segs, info = transcribe_groq(
        args.audio, prompt=prompt, language=args.language,
        api_key=args.api_key or None, model=args.model or None
    )
    lines = fmt_lines(segs)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    for line in lines:
        print(line)
    print(f"\n[ok] Groq 完成: {len(lines)} 段, 耗时 {time.time()-t0:.2f}s, "
          f"音频 {info.duration:.1f}s ({info.duration/max(time.time()-t0, 0.01):.0f}x), "
          f"语言: {info.language}, 模型: {info.model}", flush=True)


if __name__ == "__main__":
    main()
