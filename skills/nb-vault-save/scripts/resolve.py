# -*- coding: utf-8 -*-
"""
解析抖音链接 → 视频 ID。
支持的输入形式：
  1. 短链接   https://v.douyin.com/xxxx/
  2. 完整链接 https://www.douyin.com/video/{id}
  3. 分享口令  "4.12 :3pm OXM:/ 04/04 W@Z.md AI 博主如何设计产品 ... https://v.douyin.com/xxxx/"
     （从任意文本中提取链接）

用法: python resolve.py "<输入>"
输出: stdout = 条目 ID（一行）；stderr = [info] type: video|note（图文笔记为 note）
"""
import re, sys, urllib.request

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import netenv  # noqa: E402  死代理自动直连

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

# 短链码限定 [A-Za-z0-9_-]，避免 \S+ 贪婪把链接后的中文/标点一并吞入
# note 链接 = 图文笔记（D1），video 链接 = 视频（D2）
URL_RE = re.compile(r'https?://(?:v\.douyin\.com/([A-Za-z0-9_\-]+)|'
                    r'www\.douyin\.com/(?:video|note)/(\d+)|'
                    r'www\.iesdouyin\.com/share/(?:video|note)/(\d+))', re.I)


def extract_link(text: str) -> str:
    """从文本中提取第一个抖音链接（未展开）。"""
    m = URL_RE.search(text)
    if not m:
        raise SystemExit(f"未找到抖音链接: {text[:80]}")
    url = m.group(0)
    # 短链补回尾斜杠（与原始分享格式一致，重定向更稳）
    if url.startswith("https://v.douyin.com/"):
        url += "/"
    return url


def expand_short(url: str) -> str:
    """跟随 v.douyin.com 短链接重定向，返回最终 URL。"""
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept-Language": "zh-CN,zh;q=0.9",
    })
    try:
        resp = urllib.request.urlopen(req, timeout=20)
        return resp.geturl()
    except Exception as e:
        raise SystemExit(f"短链接解析失败: {e}")


def id_and_type_from_url(url: str):
    """返回 (类型, ID)。类型: 'video' / 'note'。"""
    m = re.search(r'/(note)/(\d+)', url)
    if m:
        return "note", m.group(2)
    m = re.search(r'/(video)/(\d+)', url)
    if m:
        return "video", m.group(2)
    raise SystemExit(f"无法从 URL 提取条目 ID（非 video/note 页面）: {url}")


def resolve(text: str):
    """返回 (类型, ID)。"""
    link = extract_link(text)
    if "v.douyin.com" in link:
        final = expand_short(link)
        print(f"[info] 短链 -> {final}", file=sys.stderr)
        return id_and_type_from_url(final)
    return id_and_type_from_url(link)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("用法: python resolve.py \"<链接或口令>\"")
    netenv.ensure_direct_if_proxy_dead()
    kind, item_id = resolve(sys.argv[1])
    print(f"[info] type: {kind}", file=sys.stderr)
    print(item_id)
