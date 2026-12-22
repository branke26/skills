# -*- coding: utf-8 -*-
"""
批量转写多个音频窗口，只加载一次模型。

用法:
  python verify.py <音频> <输出> 95-130 590-630 [--model auto|medium|turbo]
                   [--prompt-file f.txt] [--cpu] [--beam N]

为什么要有它（2026-11-10）：术语核对的常规做法是"切一个片段 → 起一个 python →
加载模型 → 转 10 秒 → 退出"，重复十几次。每次模型加载到 CUDA 要 6-10 秒，最后
加载耗时远超转写本身。本脚本一次加载，循环转完所有窗口。

输出格式（按窗口分段，带绝对时间戳，便于直接替换回主转写稿）：
  === 95.0-130.0s ===
  [  95.00-  98.20] ...
"""
import argparse, os, sys

sys.modules.setdefault("torch", None)

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import netenv  # noqa: E402
import asr_groq  # noqa: E402

from transcribe import _enable_gpu_dlls, load_whisper, slice_wav, fmt_lines  # noqa: E402


def parse_window(text):
    """"95-130" / "95.5-130.2" → (95.5, 130.2)。解析失败抛 ValueError。"""
    try:
        a, b = text.replace("~", "-").split("-")
        start, end = float(a), float(b)
    except Exception:
        raise ValueError(f"窗口格式应为 start-end，收到: {text!r}")
    if end <= start:
        raise ValueError(f"窗口结束必须大于开始: {text!r}")
    return start, end


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("audio")
    ap.add_argument("out")
    ap.add_argument("windows", nargs="+", help="窗口，形如 95-130（秒）")
    ap.add_argument("--model", default="auto")
    ap.add_argument("--language", default="auto", help="语种（默认 auto，修复英文音频被强转中文的问题）")
    ap.add_argument("--backend", choices=("auto", "groq", "whisper"), default="auto")
    ap.add_argument("--prompt", default="")
    ap.add_argument("--prompt-file", default="")
    ap.add_argument("--cpu", action="store_true")
    ap.add_argument("--beam", type=int, default=None)
    args = ap.parse_args()

    wins = [parse_window(w) for w in args.windows]

    prompt = args.prompt
    if args.prompt_file and os.path.exists(args.prompt_file):
        with open(args.prompt_file, encoding="utf-8") as f:
            prompt = f.read().strip() or prompt

    workdir = os.path.dirname(os.path.abspath(args.audio))
    blocks = []

    # 优先走 Groq（有 Key 时每个窗口 ~0.4s，且原生支持多语种）
    if args.backend in ("auto", "groq") and asr_groq.has_groq_key():
        print(f"[..] 使用 Groq 核对 {len(wins)} 个窗口 ...", flush=True)
        groq_ok = True
        for start, end in wins:
            tmp = os.path.join(workdir, f"_vw_{int(start)}_{int(end)}.mp3")
            try:
                asr_groq._encode_mp3(args.audio, tmp, start=start, duration=end - start)
                segs, _ = asr_groq.transcribe_groq(tmp, prompt=prompt, language=args.language)
                for s in segs:
                    s.start += start
                    s.end += start
                blocks.append(f"=== {start:.1f}-{end:.1f}s ===")
                blocks.extend(fmt_lines(segs))
            except Exception as e:
                print(f"[warn] Groq 窗口 {start}-{end}s 失败: {str(e)[:100]}", file=sys.stderr)
                groq_ok = False
                break
            finally:
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
        if groq_ok:
            text = "\n".join(blocks)
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(text)
            print(text)
            print(f"\n[ok] 已保存 {args.out}", flush=True)
            return
        blocks = []

    device = "cpu" if args.cpu else "cuda"
    if device == "cuda":
        _enable_gpu_dlls()
    compute = "float16" if device == "cuda" else "int8"
    beam = args.beam if args.beam else (5 if device == "cuda" else 3)
    model_name = args.model
    if model_name == "auto":
        model_name = "turbo" if device == "cuda" else "medium"
    lang_arg = None if args.language == "auto" else args.language

    print(f"[..] 加载 {model_name} ({device}/{compute})，{len(wins)} 个窗口 ...", flush=True)
    try:
        model = load_whisper(model_name, device, compute)
    except Exception as e:
        if device != "cuda":
            raise
        print(f"[..] GPU 加载失败（{str(e)[:80]}），自动回退 CPU medium ...", flush=True)
        device, compute, model_name = "cpu", "int8", "medium"
        model = load_whisper(model_name, device, compute)

    for start, end in wins:
        tmp = os.path.join(workdir, f"_vw_{int(start)}_{int(end)}.wav")
        try:
            slice_wav(args.audio, start, end, tmp)
            try:
                segs, _ = model.transcribe(
                    tmp, language=lang_arg, vad_filter=False, beam_size=beam,
                    temperature=0.0, initial_prompt=prompt if prompt else None)
                segs = list(segs)
            except Exception as e:
                if device != "cuda":
                    raise
                print(f"[..] GPU 推理失败（{str(e)[:80]}），自动回退 CPU medium ...", flush=True)
                device, compute, model_name = "cpu", "int8", "medium"
                model = load_whisper(model_name, device, compute)
                segs, _ = model.transcribe(
                    tmp, language=lang_arg, vad_filter=False, beam_size=3,
                    temperature=0.0, initial_prompt=prompt if prompt else None)
                segs = list(segs)
            for s in segs:
                s.start += start
                s.end += start
            blocks.append(f"=== {start:.1f}-{end:.1f}s ===")
            blocks.extend(fmt_lines(segs))
        except Exception as e:
            print(f"[warn] 窗口 {start}-{end}s 失败: {str(e)[:100]}", file=sys.stderr)
            blocks.append(f"=== {start:.1f}-{end:.1f}s (失败) ===")
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    text = "\n".join(blocks)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(text)
    print(text)
    print(f"\n[ok] 已保存 {args.out}", flush=True)


if __name__ == "__main__":
    netenv.ensure_direct_if_proxy_dead()
    main()
