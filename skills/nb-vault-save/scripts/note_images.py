# -*- coding: utf-8 -*-
"""图文笔记图片下载器（形态 D1 专用）。2026-12-05 新增。

背景：fetch_http.py 只把 images[].url_list 打进 detail.json 并打印张数，
真正的下载过去每次由 LLM 现写一段一次性脚本——重复劳动、且每个模型版本
写法不一，最容易踩的三个坑都是它：

1. **CDN 返回 WebP 但扩展名假 .jpeg**（douyin-http.md §4）→ 读图工具按扩展名
   解码头失败（"extension declares image/jpeg, but bytes use a different format"）。
   解法：请求带 `Accept: image/jpeg`，落盘前**嗅探 magic bytes 定扩展名**，
   不以 Content-Type、更不以 URL 后缀为准。不重编码（WebP 通常比 JPEG 还小）。
2. **代理污染**：0 字节 / 连接重置。入口调 netenv 死代理自愈，Header 显式声明。
3. **静默半成品**：某张 0 字节或张数不足，LLM 却照常写笔记。
   这里逐张校验（字节数下限 + 张数核对），有缺口就非零退出并列明。

用法:
  python note_images.py <工作目录> [--attachments "<Vault>\\90 Attachments"]
                                 [--outdir <目录>] [--min-bytes 5120]

  工作目录里需有 detail.json（fetch_http.py 产出）；aweme_id 缺失时读 meta.json。
  默认落 <attachments>\\douyin-<aweme_id>\\douyin-<aweme_id>-NN.<ext>。

产物:
  - 图片文件本体
  - <工作目录>\\images-manifest.tsv —— 序号 / 扩展名 / 字节 / 绝对路径
  - stdout 末尾打印可直接粘进笔记的 ![[...]] 引用块

退出码: 0 全部成功 | 1 有缺图或张数不符 | 2 参数/输入错误
"""
import concurrent.futures
import json
import os
import sys
import urllib.request

try:
    import requests as _requests
except ImportError:
    _requests = None

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netenv  # noqa: E402  死代理自愈

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
REFERER = "https://www.douyin.com/"
ACCEPT = "image/jpeg,image/webp,image/png,image/*;q=0.8"   # 优先 JPEG，见文件头坑 1
MIN_BYTES = 5120
TIMEOUT = 60


def sniff_ext(b):
    """按 magic bytes 定扩展名。认不出返回 None（多半是错误页/风控页）。"""
    if b[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "webp"
    if b[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if b[4:8] == b"ftyp":
        return "heic"
    return None


def fetch_bytes(url, session=None):
    headers = {"User-Agent": UA, "Referer": REFERER, "Accept": ACCEPT}
    if session is not None:
        r = session.get(url, headers=headers, timeout=TIMEOUT)
        r.raise_for_status()
        return r.content
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read()


def load_detail(workdir):
    path = os.path.join(workdir, "detail.json")
    if not os.path.exists(path):
        raise SystemExit(f"[error] 缺 {path}——先跑 fetch_http.py 抓 detail.json")
    with open(path, encoding="utf-8") as f:
        detail = json.load(f)
    images = detail.get("images") or []
    if not images:
        raise SystemExit("[error] detail.json 里没有 images[]——这条是视频，走形态 D2")
    aweme_id = str(detail.get("aweme_id") or "")
    if not aweme_id:
        mp = os.path.join(workdir, "meta.json")
        if os.path.exists(mp):
            with open(mp, encoding="utf-8") as f:
                aweme_id = str((json.load(f) or {}).get("aweme_id") or "")
    if not aweme_id:
        raise SystemExit("[error] detail.json / meta.json 都没有 aweme_id，无法命名附件")
    return images, aweme_id


def pick_urls(img):
    """url_list 可能有多个镜像；download_url_list 是备选结构。去重保序。"""
    urls = []
    for key in ("url_list", "download_url_list"):
        for u in (img.get(key) or []):
            if u and u not in urls:
                urls.append(u)
    return urls


def main(workdir, attachments=None, outdir=None, min_bytes=MIN_BYTES):
    images, aweme_id = load_detail(workdir)

    if outdir:
        dest = outdir
    elif attachments:
        dest = os.path.join(attachments, f"douyin-{aweme_id}")
    else:
        dest = os.path.join(workdir, "images")
        print("[warn] 没给 --attachments，图片落工作目录（临时目录会被清理！）"
              "——正式写笔记务必传 Vault 的 90 Attachments", file=sys.stderr)
    os.makedirs(dest, exist_ok=True)

    stamp = f"douyin-{aweme_id}"
    width = max(2, len(str(len(images))))
    session = _requests.Session() if _requests is not None else None
    if session is not None:
        adapter = _requests.adapters.HTTPAdapter(pool_connections=8, pool_maxsize=8)
        session.mount("http://", adapter)
        session.mount("https://", adapter)

    def _download_one(idx, img):
        nn = str(idx).zfill(width)
        urls = pick_urls(img)
        if not urls:
            return (idx, None, f"图 {nn}: images[{idx-1}] 无 url_list", [])
        last = ""
        warns = []
        for u in urls:
            try:
                data = fetch_bytes(u, session=session)
            except Exception as e:
                last = f"{type(e).__name__}: {str(e)[:120]}"
                continue
            if len(data) < min_bytes:
                last = f"仅 {len(data)} 字节（疑似风控页/空响应）"
                continue
            ext = sniff_ext(data)
            if not ext:
                last = f"magic bytes 认不出（前 16 字节 {data[:16]!r}）"
                continue
            fname = f"{stamp}-{nn}.{ext}"
            fpath = os.path.join(dest, fname)
            with open(fpath, "wb") as f:
                f.write(data)
            # 同序号旧扩展名（早先误存成 .jpeg 的 WebP）留一份提示，不擅自删
            for other in ("jpeg", "jpg", "webp", "png", "gif", "heic"):
                stale = os.path.join(dest, f"{stamp}-{nn}.{other}")
                if other != ext and os.path.exists(stale):
                    warns.append(f"[warn] 同序号存在旧文件 {os.path.basename(stale)}（未删除，"
                                 f"引用请以 manifest 为准）")
            return (idx, (nn, ext, len(data), fname, fpath), None, warns)
        return (idx, None, f"图 {nn}: {last or '全部 URL 失败'}", warns)

    max_workers = min(8, max(1, len(images)))
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [pool.submit(_download_one, i, img) for i, img in enumerate(images, 1)]
        for fut in concurrent.futures.as_completed(futs):
            results.append(fut.result())
    results.sort(key=lambda x: x[0])

    rows, ok, failed = [], 0, []
    for _idx, row, err, warns in results:
        for w in warns:
            print(w, file=sys.stderr)
        if row:
            nn, ext, nbytes, fname, fpath = row
            print(f"[ok] 图 {nn}: {ext} {nbytes/1024:.0f} KB -> {fpath}")
            rows.append(row)
            ok += 1
        elif err:
            failed.append(err)

    manifest = os.path.join(workdir, "images-manifest.tsv")
    with open(manifest, "w", encoding="utf-8") as f:
        f.write("nn\text\tbytes\tfilename\tpath\n")
        for nn, ext, n, fname, fpath in rows:
            f.write(f"{nn}\t{ext}\t{n}\t{fname}\t{fpath}\n")

    print(f"\n[summary] 成功 {ok}/{len(images)} 张 -> {dest}")
    print(f"[summary] manifest: {manifest}")
    if rows:
        print("\n# 可直接粘进笔记的引用（Obsidian 按文件名解析，笔记换目录不影响）")
        for nn, ext, _n, fname, _p in rows:
            print(f"![[{fname}]]")

    if failed:
        print("\n[error] 下列图片未取到：", file=sys.stderr)
        for line in failed:
            print(f"  - {line}", file=sys.stderr)
        if ok == 0:
            print("[hint] 全失败先查代理：python -c \"import netenv; netenv."
                  "ensure_direct_if_proxy_dead()\"；仍失败见 references/troubleshooting.md",
                  file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    argv = sys.argv[1:]
    if not argv or argv[0].startswith("-"):
        raise SystemExit("用法: python note_images.py <工作目录> "
                         "[--attachments <目录>] [--outdir <目录>] [--min-bytes N]")
    kw = {}
    rest = argv[:]
    workdir = rest.pop(0)
    i = 0
    while i < len(rest):
        k = rest[i]
        if k == "--attachments" and i + 1 < len(rest):
            kw["attachments"] = rest[i + 1]
            i += 2
        elif k == "--outdir" and i + 1 < len(rest):
            kw["outdir"] = rest[i + 1]
            i += 2
        elif k == "--min-bytes" and i + 1 < len(rest):
            kw["min_bytes"] = int(rest[i + 1])
            i += 2
        else:
            raise SystemExit(f"[error] 无法识别的参数: {k}")
    netenv.ensure_direct_if_proxy_dead()
    sys.exit(main(workdir, **kw))
