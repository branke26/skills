# -*- coding: utf-8 -*-
"""
nb-obsidian-save 依赖自检与安装。
- Python 包: playwright, faster-whisper
- 系统工具: ffmpeg, curl
- Playwright 浏览器: chromium
- faster-whisper 模型: medium (按需下载)

用法: python install.py [--model medium]
退出码: 0 = 全部就绪; 1 = 有依赖缺失无法自动修复
"""
import subprocess, sys, shutil, os, platform

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

PY = sys.executable
MISSING = []

def sh(cmd, **kw):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, **kw)
    return r.returncode, (r.stdout + r.stderr).strip()

def check_python_pkg(name):
    code, out = sh(f'"{PY}" -m pip show {name}')
    if code == 0:
        ver = [l.split()[-1] for l in out.splitlines() if l.lower().startswith("version")][0]
        print(f"[OK] pip: {name} {ver}")
        return True
    print(f"[MISS] pip: {name}")
    MISSING.append(("pip", name))
    return False

def install_python_pkg(name):
    print(f"[..] 安装 {name} ...")
    code, out = sh(f'"{PY}" -m pip install -U {name}')
    if code != 0:
        print(f"[FAIL] pip install {name}: {out[-500:]}")
        return False
    print(f"[OK] 已安装 {name}")
    return True

def ensure_playwright_browser():
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            p.chromium.launch(headless=True)
            print("[OK] playwright chromium 可启动")
            return True
    except Exception as e:
        print(f"[..] playwright chromium 未就绪，安装中 ... ({str(e)[:80]})")
        code, out = sh(f'"{PY}" -m playwright install chromium')
        if code != 0:
            print(f"[FAIL] playwright install: {out[-500:]}")
            return False
        print("[OK] playwright chromium 已安装")
        return True

def check_ffmpeg():
    p = shutil.which("ffmpeg")
    if p:
        print(f"[OK] ffmpeg: {p}")
        return True
    print("[MISS] ffmpeg")
    MISSING.append(("system", "ffmpeg"))
    return False

def check_curl():
    p = shutil.which("curl")
    if p:
        print(f"[OK] curl: {p}")
        return True
    # Windows 自带 curl.exe
    return True

def check_gpu():
    """检测 NVIDIA 独显（GPU 转写可提速 ~10 倍且质量不降）。"""
    try:
        r = subprocess.run(["nvidia-smi"], capture_output=True, text=True)
        if r.returncode == 0:
            print("[OK] NVIDIA GPU 检测到，转写默认走 GPU（快 ~10 倍）")
            return True
    except Exception:
        pass
    print("[MISS] 未检测到 NVIDIA GPU（转写将回退 CPU int8，慢一些）")
    return False

def ensure_gpu_runtime():
    """GPU 转写需要的 cuBLAS/cuDNN 运行库（pip wheel 自带 DLL，经 transcribe.py 挂载）。"""
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() == 0:
            return True
    except Exception:
        return True  # faster-whisper 还没装，稍后装完再判断
    ok = True
    for pkg in ("nvidia-cublas-cu12", "nvidia-cudnn-cu12"):
        if check_python_pkg(pkg):
            continue
        ok = install_python_pkg(pkg) and ok
    return ok

def ensure_whisper_model(model="medium"):
    try:
        from faster_whisper import WhisperModel
        try:
            import ctranslate2
            use_gpu = ctranslate2.get_cuda_device_count() > 0
        except Exception:
            use_gpu = False
        if use_gpu:
            # 把 pip 的 nvidia DLL 目录加进进程 PATH（供 CTranslate2 加载）
            try:
                import glob, sysconfig
                nv = os.path.join(sysconfig.get_paths()["purelib"], "nvidia")
                bins = [d for d in glob.glob(os.path.join(nv, "*", "bin")) if os.path.isdir(d)]
                if bins:
                    os.environ["PATH"] = os.pathsep.join(bins) + os.pathsep + os.environ.get("PATH", "")
            except Exception:
                pass
        dev, comp = ("cuda", "float16") if use_gpu else ("cpu", "int8")
        print(f"[..] 加载/下载 faster-whisper 模型 {model} ({dev}/{comp}) 首次约需 1.5GB，请耐心 ...")
        WhisperModel(model, device=dev, compute_type=comp)
        print(f"[OK] faster-whisper 模型 {model} 就绪（{dev}）")
        return True
    except Exception as e:
        print(f"[FAIL] 模型 {model}: {str(e)[:200]}")
        return False

def main():
    print("=== nb-obsidian-save 环境自检 ===")
    print(f"平台: {platform.platform()}")
    print(f"Python: {sys.version.split()[0]} @ {PY}")

    # 1. Python 包
    check_python_pkg("playwright")
    check_python_pkg("faster-whisper")

    # 2. 系统工具
    check_ffmpeg()
    check_curl()

    # 3. 缺失自动安装
    for kind, name in MISSING:
        if kind == "pip":
            if not install_python_pkg(name):
                print(f"[ERROR] 无法自动安装 {name}，请手动执行: {PY} -m pip install {name}")
                sys.exit(1)
        elif kind == "system" and name == "ffmpeg":
            print("[ERROR] ffmpeg 未安装。请手动安装后重试：")
            print("  推荐: 下载 https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip 并加入 PATH")
            sys.exit(1)

    # 3.5 GPU 转写运行库（有独显才需要）
    if check_gpu():
        if not ensure_gpu_runtime():
            print("[WARN] GPU 运行库安装失败，转写将回退 CPU int8")

    # 4. playwright 浏览器
    if not ensure_playwright_browser():
        sys.exit(1)

    # 5. whisper 模型
    model = sys.argv[1] if len(sys.argv) > 1 else "medium"
    if not ensure_whisper_model(model):
        print("[WARN] 模型加载失败，可用 --model tiny 指定更小模型。")
        sys.exit(1)

    print("\n=== 环境就绪 ===")

if __name__ == "__main__":
    main()
