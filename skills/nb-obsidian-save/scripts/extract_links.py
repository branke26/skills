# -*- coding: utf-8 -*-
"""
从文本/文件中批量提取抖音链接（去重、保持顺序）。

用法:
  python extract_links.py --text "<粘贴的文章或口令文本>"
  python extract_links.py --file <文件路径>        # 支持 txt/md 文件
  python extract_links.py --dir <文件夹>           # 扫描文件夹下所有 .md/.txt
输出: 每行一个链接
"""
import argparse, os, re, sys

sys.stdout.reconfigure(encoding="utf-8")

# 短链码限定 [A-Za-z0-9_-]，避免 \S+ 贪婪把链接后的中文/标点一并吞入
# video = 视频（D2），note = 图文笔记（D1）
URL_RE = re.compile(r'https?://(?:v\.douyin\.com/[A-Za-z0-9_\-]+|www\.douyin\.com/(?:video|note)/\d+|'
                    r'www\.iesdouyin\.com/share/(?:video|note)/\d+)', re.I)


def extract(text: str):
    seen = set()
    out = []
    for m in URL_RE.finditer(text):
        url = m.group(0).rstrip('.,，。;；!！?？)]}>"\'')
        if url.startswith("https://v.douyin.com/"):
            url += "/"  # 短链补回尾斜杠
        if url not in seen:
            seen.add(url)
            out.append(url)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", default="")
    ap.add_argument("--file", default="")
    ap.add_argument("--dir", default="")
    args = ap.parse_args()

    all_text = args.text
    if args.file and os.path.exists(args.file):
        with open(args.file, encoding="utf-8", errors="ignore") as f:
            all_text += "\n" + f.read()
    if args.dir and os.path.isdir(args.dir):
        for root, _, files in os.walk(args.dir):
            for fn in files:
                if fn.lower().endswith((".md", ".txt")):
                    p = os.path.join(root, fn)
                    try:
                        with open(p, encoding="utf-8", errors="ignore") as f:
                            all_text += "\n" + f.read()
                    except Exception:
                        pass

    links = extract(all_text)
    if not links:
        print("[info] 未找到抖音链接", file=sys.stderr)
        sys.exit(1)
    print(f"[info] 提取到 {len(links)} 个链接", file=sys.stderr)
    for u in links:
        print(u)


if __name__ == "__main__":
    main()
