# -*- coding: utf-8 -*-
"""
统一语音转写入口（三级高速梯队：Groq 云端 200x → 本地 sherpa-onnx SenseVoice 多核 25x → faster-whisper 兜底）。

用法:
  python transcribe.py <音频路径> <输出txt> [--backend auto|groq|local-fast|whisper]
                       [--model auto|medium|turbo] [--prompt "术语,偏置"] [--prompt-file f]
                       [--language auto|zh|en] [--cpu] [--vad] [--beam N]

产物: [start-end] text 格式的带时间戳转写文本

梯队路由（--backend auto，默认）：
1. Groq 云端（whisper-large-v3-turbo，免费 8h/天）：已配置 GROQ_API_KEY 或
   %USERPROFILE%\\.nb-vault-save\\config.json 时优先使用，10 分钟音频 ~2-4 秒，
   原生精确时间戳 + 术语 prompt 偏置 + 复读自检。失败自动无感回退第 2 级。
2. 本地高速（sherpa-onnx SenseVoiceSmall int8 多核并行）：无 Key / 断网 / 限流时自动启用，
   不丢弃垫乐段、不复读、天然简体、token 级精确时间戳，10 分钟音频 ~15-25 秒。
   若当前 Python 没装 sherpa_onnx，自动转调本地 whisper-venv 解释器。
3. faster-whisper（终极零依赖兜底）：保留原有 GPU/CPU + 空洞补转 + 复读修复逻辑。
"""
import argparse, ctypes, glob, os, re, subprocess, sys, time

# 仅在真正走 faster-whisper 后端时才延迟加载（Groq / local-fast 启动 <50ms 且无需装 faster_whisper）
sys.modules.setdefault("torch", None)

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import netenv  # noqa: E402  死代理自动直连
import asr_groq  # noqa: E402

GAP_SEC = 8.0  # 空洞阈值：两段语音间隔超过它视为"漏了内容"（而非正常停顿）
WHISPER_VENV_CANDIDATES = (
    os.path.join(os.path.expanduser("~"), ".dsh", "whisper-venv", "Scripts", "python.exe"),
    r"C:\tmp\fw-venv\Scripts\python.exe",
)


def _find_whisper_venv_python():
    env_py = os.environ.get("NB_WHISPER_PYTHON", "").strip()
    if env_py and os.path.exists(env_py):
        return env_py
    for p in WHISPER_VENV_CANDIDATES:
        if os.path.exists(p):
            return p
    return None


def _enable_gpu_dlls():
    """把 pip 安装的 nvidia-cublas/cudnn 运行库挂进进程，供 CTranslate2 加载。

    必须在 CTranslate2 实际执行前调用（进程 PATH + 按依赖顺序预加载 DLL）。
    没装这些库时静默跳过，不影响 CPU 回退。
    """
    try:
        import sysconfig
        nv = os.path.join(sysconfig.get_paths()["purelib"], "nvidia")
        bins = [d for d in glob.glob(os.path.join(nv, "*", "bin")) if os.path.isdir(d)]
        if not bins:
            return
        os.environ["PATH"] = os.pathsep.join(bins) + os.pathsep + os.environ.get("PATH", "")
        # 先 cublas 后 cudnn（依赖顺序）；加载失败的不影响其余
        for dll in sorted(glob.glob(os.path.join(nv, "cublas", "bin", "*.dll"))) + \
                   sorted(glob.glob(os.path.join(nv, "cudnn", "bin", "*.dll"))):
            try:
                ctypes.CDLL(dll)
            except OSError:
                pass
    except Exception:
        pass


def _run(model, audio, kw):
    """转写并具体化 segment 列表（faster-whisper 解码错误发生在迭代时）。"""
    segments, info = model.transcribe(audio, **kw)
    return list(segments), info


def audio_duration_sec(path):
    """估算音频时长。16kHz mono 16bit wav = 32000 B/s；其余格式用 ffprobe 兜底。"""
    if path.lower().endswith(".wav") and os.path.exists(path):
        size = os.path.getsize(path)
        # 跳过 wav 头（44 字节），纯按 PCM 速率估算；失败就按整文件算
        est = max(0, size - 44) / 32000.0
        if 0.5 < est:
            return est
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True, text=True)
        return float(r.stdout.strip())
    except Exception:
        return None


def detect_gaps(segs, total_sec):
    """找内容空洞。返回 ([可补转空洞(start,end)], [仅警告空洞])。
    可补转 = 开头或中间 >GAP_SEC 的空洞；结尾空洞只警告（片尾音乐正常）。"""
    fillable, warn = [], []
    if not segs:
        return [], []
    first = segs[0]
    if first.start > GAP_SEC:
        fillable.append((0.0, first.start))
    for a, b in zip(segs, segs[1:]):
        if b.start - a.end > GAP_SEC:
            fillable.append((a.end, b.start))
    last = segs[-1]
    if total_sec and (total_sec - last.end) > GAP_SEC:
        warn.append((last.end, total_sec))
    return fillable, warn


def slice_wav(src, start, end, tmp):
    """ffmpeg 切片一段音频到临时 wav。"""
    r = subprocess.run(
        ["ffmpeg", "-y", "-ss", f"{start:.2f}", "-t", f"{end-start:.2f}",
         "-i", src, "-ac", "1", "-ar", "16000", tmp],
        capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(tmp):
        raise RuntimeError(f"切片失败 {start:.1f}-{end:.1f}s: {r.stderr[-200:]}")


def fill_gaps(segs, gaps, audio, model, prompt):
    """对每个空洞切片补转（vad 关），按偏移合并回。返回补回的新段列表。"""
    extra, workdir = [], os.path.dirname(os.path.abspath(audio))
    for gs, ge in gaps:
        tmp = os.path.join(workdir, f"_gap_{int(gs)}.wav")
        try:
            slice_wav(audio, gs, ge, tmp)
            got, _ = _run(model, tmp, dict(
                language="zh", vad_filter=False,
                beam_size=5, temperature=0.0,
                initial_prompt=prompt if prompt else None,
            ))
            for s in got:
                s.start += gs
                s.end += gs
                extra.append(s)
        except Exception as e:
            print(f"[warn] 空洞 {gs:.1f}-{ge:.1f}s 补转失败: {str(e)[:120]}", file=sys.stderr)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    return extra


def detect_loops(segs, min_repeat=6, max_len=12, min_span=2.0):
    """找"复读塌陷"窗口：模型在长静音/垫乐处退化成同一句重复输出。

    实测（2026-11-10，课代表立正的两条 16 分钟口播）：
    - 315.96-345.96s 整段 Lululemon 讲解塌成**单段内** "Lululemon," ×28
    - 片尾塌成**跨段** "导致" ×28（每段一个，1 秒）

    所以要检两种形态：
    A. 段内复读：单个 segment 的文本里，同一短语（按逗号/顿号切词）占比 >50% 且 ≥min_repeat 次
    B. 跨段复读：同一短文本连续出现在 ≥min_repeat 个 segment

    返回 [(start, end, text)]，只保留时长 >min_span 的窗口（太短的不值得重转）。
    """
    runs = []

    # A. 段内复读
    for s in segs:
        raw = s.text.strip()
        if not raw:
            continue
        parts = [p for p in re.split(r"[，,、。\s]+", raw) if p]
        if len(parts) < min_repeat:
            continue
        from collections import Counter
        token, cnt = Counter(parts).most_common(1)[0]
        if cnt >= min_repeat and len(token) <= max_len and cnt / len(parts) > 0.5:
            if s.end - s.start > min_span:
                runs.append((s.start, s.end, token))

    # B. 跨段复读（跳过已在 A 里报过的段）
    a_spans = [(a, b) for a, b, _ in runs]
    i = 0
    while i < len(segs):
        text = segs[i].text.strip()
        j = i + 1
        if text and len(text) <= max_len:
            while j < len(segs) and segs[j].text.strip() == text:
                j += 1
        if j - i >= min_repeat:
            start, end = segs[i].start, segs[j - 1].end
            overlap = any(not (end <= a or start >= b) for a, b in a_spans)
            if end - start > min_span and not overlap:
                runs.append((start, end, text))
            i = j
        else:
            i += 1
    return sorted(runs)


def repair_loops(segs, runs, audio, model, prompt, pad=2.0):
    """对每个复读窗口切片重转，替换原段。返回 (新 segs, 修好的窗口列表)。

    pad：窗口前后各外扩的秒数。塌陷段的时间戳本身不可靠（模型在复读时也不会
    正确推进时间），贴着边界切容易把词切成两半——实测 316s 起切会丢掉
    "lululemon 做了一个"。外扩 2 秒再切，替换时按同样的外扩范围删段，不会重叠。
    """
    if not runs:
        return segs, []
    fixed, workdir, repaired = [], os.path.dirname(os.path.abspath(audio)), []
    total = audio_duration_sec(audio) or 0
    for gs, ge, text in runs:
        ss, se = max(0.0, gs - pad), (ge + pad)
        if total:
            se = min(se, total)
        tmp = os.path.join(workdir, f"_loop_{int(gs)}.wav")
        try:
            slice_wav(audio, ss, se, tmp)
            # 片段没有上下文，medium 会飘成繁体；用简体中文 prompt 把语域压回来
            seg_prompt = "以下是简体中文的普通话口播转写。" + (prompt or "")
            got, _ = _run(model, tmp, dict(
                language="zh", vad_filter=False,
                beam_size=5, temperature=0.0,
                initial_prompt=seg_prompt,
            ))
            for s in got:
                s.start += ss
                s.end += ss
                fixed.append(s)
            repaired.append((ss, se))
            print(f"[ok] 复读窗口 {gs:.1f}-{ge:.1f}s（\"{text}\"）已重转修复: {len(got)} 段",
                  file=sys.stderr)
        except Exception as e:
            print(f"[warn] 复读窗口 {gs:.1f}-{ge:.1f}s 重转失败，保留原文: {str(e)[:120]}",
                  file=sys.stderr)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    if not repaired:
        return segs, []

    def inside(s):
        mid = (s.start + s.end) / 2
        return any(ss <= mid <= se for ss, se in repaired)

    kept = [s for s in segs if not inside(s)]
    return sorted(kept + fixed, key=lambda s: s.start), repaired


def fmt_lines(segs):
    return [f"[{s.start:7.2f}-{s.end:7.2f}] {s.text.strip()}" for s in segs]


def load_whisper(name, device, compute):
    """加载模型：先只查本地缓存（省掉 HF 联网检查 ~1s，代理挂了也不会卡），
    本地没有模型（首次运行）再走联网下载。

    cpu_threads=0 必须传给构造函数（transcribe() 不接受这个参数）：0 = 用满所有逻辑核，
    默认只开 4 线程是 CPU 转写慢的常见原因。
    """
    from faster_whisper import WhisperModel
    extra = {"cpu_threads": 0} if device == "cpu" else {}
    try:
        return WhisperModel(name, device=device, compute_type=compute,
                            local_files_only=True, **extra)
    except Exception:
        return WhisperModel(name, device=device, compute_type=compute, **extra)


def _repair_groq_loops(segs, runs, audio, prompt, language, pad=2.0):
    """Groq 命中复读窗口时，切片单独重转修复（仅耗时 ~0.5s）。"""
    if not runs:
        return segs, []
    workdir = os.path.dirname(os.path.abspath(audio))
    total = audio_duration_sec(audio) or 0
    fixed, repaired = [], []
    for gs, ge, text in runs:
        ss, se = max(0.0, gs - pad), ge + pad
        if total:
            se = min(se, total)
        tmp = os.path.join(workdir, f"_gloop_{int(gs)}.mp3")
        try:
            asr_groq._encode_mp3(audio, tmp, start=ss, duration=se - ss)
            got, _ = asr_groq.transcribe_groq(tmp, prompt=prompt, language=language)
            for s in got:
                s.start += ss
                s.end += ss
                fixed.append(s)
            repaired.append((ss, se))
            print(f"[ok] Groq 复读窗口 {gs:.1f}-{ge:.1f}s（\"{text}\"）已重转修复: {len(got)} 段",
                  file=sys.stderr)
        except Exception as e:
            print(f"[warn] Groq 复读窗口修复失败，保留原文: {str(e)[:120]}", file=sys.stderr)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    if not repaired:
        return segs, []
    kept = [s for s in segs if not any(ss <= (s.start + s.end) / 2 <= se for ss, se in repaired)]
    return sorted(kept + fixed, key=lambda s: s.start), repaired


def _run_local_fast_backend(audio, out, language="auto", quiet=False):
    """优先进程内跑 sherpa-onnx SenseVoiceSmall；若当前解释器缺包则自动转调 whisper-venv。"""
    try:
        import asr_local_fast
        if asr_local_fast.is_available():
            t0 = time.time()
            print("[..] 使用本地高速引擎 sherpa-onnx SenseVoiceSmall (多核并行) ...", flush=True)
            segs, info = asr_local_fast.transcribe_local_fast(audio, language=language)
            lines = fmt_lines(segs)
            with open(out, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
            if not quiet:
                for line in lines:
                    print(line)
            elapsed = time.time() - t0
            print(f"\n[ok] 完成(local-fast): {len(lines)} 段, 耗时 {elapsed:.2f}s, "
                  f"音频 {info.duration:.1f}s ({info.duration/max(elapsed, 0.01):.1f}x), "
                  f"模型: {info.model}, 已保存 {out}", flush=True)
            return True
    except Exception as e:
        print(f"[warn] 进程内 local-fast 不可用: {str(e)[:120]}", file=sys.stderr)

    # 跨解释器自动转调（例如调用方用的是 pyJianYingDraft Python，而 sherpa-onnx 装在 whisper-venv）
    venv_py = _find_whisper_venv_python()
    if venv_py and os.path.normcase(os.path.abspath(venv_py)) != os.path.normcase(os.path.abspath(sys.executable)):
        script = os.path.join(SCRIPT_DIR, "asr_local_fast.py")
        cmd = [venv_py, script, audio, out, "--language", language]
        if quiet:
            cmd.append("--quiet")
        print("[..] 转调 whisper-venv 运行本地高速引擎 SenseVoiceSmall ...", flush=True)
        r = subprocess.run(cmd)
        if r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0:
            return True
    return False


def _run_whisper_backend(args, prompt):
    """兜底：原 faster-whisper 路径（缺依赖时自动转调 whisper-venv）。"""
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        venv_py = _find_whisper_venv_python()
        if venv_py and os.path.normcase(os.path.abspath(venv_py)) != os.path.normcase(os.path.abspath(sys.executable)):
            cmd = [venv_py, os.path.abspath(__file__), args.audio, args.out,
                   "--backend", "whisper", "--model", args.model, "--language", args.language]
            if args.prompt:
                cmd += ["--prompt", args.prompt]
            if args.prompt_file:
                cmd += ["--prompt-file", args.prompt_file]
            if args.cpu:
                cmd.append("--cpu")
            if args.vad:
                cmd.append("--vad")
            if args.beam:
                cmd += ["--beam", str(args.beam)]
            if args.no_loop_fix:
                cmd.append("--no-loop-fix")
            if args.quiet:
                cmd.append("--quiet")
            print("[..] 当前解释器无 faster-whisper，转调 whisper-venv ...", flush=True)
            r = subprocess.run(cmd)
            if r.returncode != 0:
                sys.exit(r.returncode)
            return
        raise

    device = "cpu" if args.cpu else "cuda"
    if device == "cuda":
        _enable_gpu_dlls()
    compute = "float16" if device == "cuda" else "int8"
    beam = args.beam if args.beam else (5 if device == "cuda" else 3)

    model_name = args.model
    if model_name == "auto":
        model_name = "turbo" if device == "cuda" else "medium"

    lang_arg = None if args.language == "auto" else args.language
    kw = dict(
        language=lang_arg,
        vad_filter=args.vad,
        vad_parameters=dict(min_silence_duration_ms=400) if args.vad else None,
        beam_size=beam,
        temperature=0.0,
        initial_prompt=prompt if prompt else None,
    )

    print(f"[..] 加载模型 {model_name} ({device}/{compute})...", flush=True)
    t0 = time.time()
    try:
        model = load_whisper(model_name, device, compute)
    except Exception as e:
        if device != "cuda":
            raise
        print(f"[..] GPU 加载失败（{str(e)[:80]}），回退 CPU int8 ...", flush=True)
        device, compute, model_name = "cpu", "int8", "medium"
        model = load_whisper(model_name, device, compute)

    print(f"[..] 转写 {args.audio} ...", flush=True)
    try:
        segs, info = _run(model, args.audio, kw)
    except Exception as e:
        if device != "cuda":
            raise
        print(f"[..] GPU 转写失败（{str(e)[:80]}），回退 CPU int8 ...", flush=True)
        device = "cpu"
        compute = "int8"
        model_name = "medium"
        model = load_whisper(model_name, "cpu", "int8")
        segs, info = _run(model, args.audio, kw)

    total_sec = audio_duration_sec(args.audio)
    fillable, warn = detect_gaps(segs, total_sec)
    if fillable:
        print(f"[..] 检测到 {len(fillable)} 个空洞（> {args.gap_sec:.0f}s，疑似漏段），用 turbo 补转中 ...", flush=True)
        retry_model = model if model_name == "turbo" else load_whisper("turbo", device, compute)
        extra = fill_gaps(segs, fillable, args.audio, retry_model, prompt)
        if extra:
            segs = sorted(segs + extra, key=lambda s: s.start)
            print(f"[ok] 补回 {len(extra)} 段（空洞: "
                  + ", ".join(f"{a:.1f}-{b:.1f}s" for a, b in fillable) + "）", flush=True)
    if warn:
        print(f"[info] 片尾 {warn[0][0]:.1f}-{warn[0][1]:.1f}s 无语音（片头片尾音乐属正常，未补）", file=sys.stderr)

    if not args.no_loop_fix:
        runs = detect_loops(segs)
        if runs:
            print(f"[..] 检测到 {len(runs)} 处复读塌陷（"
                  + ", ".join(f"{a:.0f}-{b:.0f}s \"{t}\"" for a, b, t in runs)
                  + "），换模型局部重转 ...", flush=True)
            fix_model_name = "medium" if model_name == "turbo" else "turbo"
            try:
                fix_model = load_whisper(fix_model_name, device, compute)
            except Exception as e:
                print(f"[warn] 复读修复模型 {fix_model_name} 加载失败，跳过: {str(e)[:80]}",
                      file=sys.stderr)
                fix_model = None
            if fix_model is not None:
                segs, fixed = repair_loops(segs, runs, args.audio, fix_model, prompt)
                if fixed:
                    print(f"[ok] 复读修复完成: {len(fixed)} 处", flush=True)

    lines = fmt_lines(segs)
    if not args.quiet:
        for line in lines:
            print(line, flush=True)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    print(f"\n[ok] 完成(whisper): {len(lines)} 段, {time.time()-t0:.0f}s, 已保存 {args.out}", flush=True)
    print(f"[info] 音频时长: {info.duration:.1f}s, 语言: {info.language}, 设备: {device}, 模型: {model_name}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("audio")
    ap.add_argument("out")
    ap.add_argument("--backend", choices=("auto", "groq", "local-fast", "whisper"), default="auto",
                    help="转写引擎：auto(默认: Groq→local-fast→whisper) | groq | local-fast | whisper")
    ap.add_argument("--model", default="auto", help="faster-whisper 模型：auto / medium / turbo")
    ap.add_argument("--language", default="auto", help="语种（默认 auto 自动检测）")
    ap.add_argument("--prompt", default="", help="initial_prompt 术语偏置，逗号分隔")
    ap.add_argument("--prompt-file", default="", help="从文件读取 initial_prompt")
    ap.add_argument("--cpu", action="store_true", help="强制 faster-whisper 用 CPU（int8）")
    ap.add_argument("--beam", type=int, default=None, help="faster-whisper beam size")
    ap.add_argument("--vad", action="store_true", help="开启 VAD（默认关闭）")
    ap.add_argument("--gap-sec", type=float, default=GAP_SEC, help="空洞判定阈值（秒），默认 8")
    ap.add_argument("--no-loop-fix", action="store_true", help="跳过复读塌陷检测与局部重转")
    ap.add_argument("--quiet", action="store_true", help="不在 stdout 打印逐行转写，仅落盘与打摘要")
    args = ap.parse_args()

    if not os.path.exists(args.audio):
        raise SystemExit(f"[error] 音频文件不存在: {args.audio}")

    prompt = args.prompt
    if args.prompt_file and os.path.exists(args.prompt_file):
        with open(args.prompt_file, encoding="utf-8") as f:
            prompt = f.read().strip() or prompt

    # Tier 1: Groq 云端高速转写（200x~300x）
    if args.backend in ("auto", "groq"):
        if asr_groq.has_groq_key():
            try:
                t0 = time.time()
                print("[..] 使用 Groq 云端高速引擎 (whisper-large-v3-turbo) ...", flush=True)
                segs, info = asr_groq.transcribe_groq(args.audio, prompt=prompt, language=args.language)
                if not args.no_loop_fix:
                    runs = detect_loops(segs)
                    if runs:
                        print(f"[..] Groq 检测到 {len(runs)} 处复读，局部重转修复 ...", flush=True)
                        segs, _ = _repair_groq_loops(segs, runs, args.audio, prompt, args.language)
                lines = fmt_lines(segs)
                with open(args.out, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines))
                if not args.quiet:
                    for line in lines:
                        print(line)
                elapsed = time.time() - t0
                print(f"\n[ok] 完成(groq): {len(lines)} 段, 耗时 {elapsed:.2f}s, "
                      f"音频 {info.duration:.1f}s ({info.duration/max(elapsed, 0.01):.0f}x), "
                      f"语言: {info.language}, 模型: {info.model}, 已保存 {args.out}", flush=True)
                return
            except Exception as e:
                if args.backend == "groq":
                    raise
                print(f"[warn] Groq 转写失败（{str(e)[:140]}），自动回退本地高速引擎 ...", file=sys.stderr)
        elif args.backend == "groq":
            raise SystemExit(f"[error] 指定了 --backend groq 但未配置 Key（环境变量 GROQ_API_KEY 或 {asr_groq.CONFIG_PATH}）")

    # Tier 2: 纯本地高速引擎（sherpa-onnx SenseVoiceSmall 多核并行，~25x-40x）
    if args.backend in ("auto", "local-fast"):
        ok = _run_local_fast_backend(args.audio, args.out, language=args.language, quiet=args.quiet)
        if ok:
            return
        if args.backend == "local-fast":
            raise SystemExit("[error] local-fast 不可用（请确认 whisper-venv 已装 sherpa-onnx 且模型存在）")
        print("[warn] local-fast 不可用，自动回退 faster-whisper ...", file=sys.stderr)

    # Tier 3: faster-whisper 兜底
    _run_whisper_backend(args, prompt)


if __name__ == "__main__":
    netenv.ensure_direct_if_proxy_dead()
    main()
