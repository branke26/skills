# -*- coding: utf-8 -*-
"""
纯 HTTP 一站式抓取抖音条目元数据（视频 / 图文笔记通用），配方见 references/douyin-http.md。
这是文档「D1 纯 HTTP 优先」路径的脚本化封装，替代手工 ttwid + SSR + 拼 meta.json。

用法: python fetch_http.py "<链接或口令或条目ID>" <工作目录>
产物（写入工作目录，schema 与 capture.py 完全一致，download.py/compose.py 直接可用）:
  detail.json    aweme 条目顶层 JSON（原始 SSR 数据）
  meta.json      提取后的元数据摘要（标题/作者/统计/时长/播放地址/字幕）

失败信号（按 douyin-http.md 判错表，ttwid 失效自动重注册重试一次）:
  - WAF 质询页（约 2.4KB 含 wafchallenge）
  - SSR 有 _ROUTER_DATA 但无条目数据（约 33KB，ttwid 缺失/失效）
"""
import json, os, re, sys, tempfile, threading, time, urllib.request

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import netenv  # noqa: E402  死代理自动直连
from resolve import extract_link, expand_short, id_and_type_from_url  # noqa: E402
from capture import extract_meta  # noqa: E402

IPHONE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")


def http_req(url, data=None, headers=None, timeout=30):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    return urllib.request.urlopen(req, timeout=timeout)


TTWID_CACHE_PATH = os.path.join(tempfile.gettempdir(), "nb-obsidian-save-ttwid.json")
TTWID_TTL_SEC = 86400  # ttwid 实测数天有效，本地缓存 24h，失效自动刷新
_TTWID_LOCK = threading.Lock()


def load_cached_ttwid():
    """读取未过期的本地 ttwid 缓存；失败或过期返回 None。"""
    try:
        with open(TTWID_CACHE_PATH, encoding="utf-8") as f:
            obj = json.load(f)
        cookie = obj.get("ttwid") or ""
        ts = float(obj.get("ts") or 0)
        if cookie.startswith("ttwid=") and (time.time() - ts) < TTWID_TTL_SEC:
            return cookie
    except Exception:
        pass
    return None


def save_cached_ttwid(cookie):
    """原子写入本地 ttwid 缓存（防多链接并发写冲突）。"""
    try:
        tmp = f"{TTWID_CACHE_PATH}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"ttwid": cookie, "ts": time.time()}, f)
        os.replace(tmp, TTWID_CACHE_PATH)
    except Exception:
        pass


def get_or_register_ttwid(force_refresh=False):
    """线程安全地获取或刷新 ttwid（多链接冷启动并发时只注册一次）。"""
    with _TTWID_LOCK:
        if not force_refresh:
            cached = load_cached_ttwid()
            if cached:
                return cached, True
        return register_ttwid(), False


def register_ttwid():
    """注册设备凭证。注意：redirect_url 在响应**顶层**，不在 data 下（2026-09-28 实测）。"""
    body = json.dumps({
        "region": "cn", "aid": 1768, "needFid": False, "service": "www.douyin.com",
        "migrate_info": {"ticket": "", "source": "node"},
        "cbUrlProtocol": "https", "union": True,
    }).encode()
    r = http_req("https://ttwid.bytedance.com/ttwid/union/register/", data=body,
                 headers={"Content-Type": "application/json"})
    resp = json.loads(r.read().decode("utf-8"))
    redirect = resp.get("redirect_url") or (resp.get("data") or {}).get("redirect_url")
    if not redirect:
        raise RuntimeError(f"ttwid 注册无 redirect_url: {str(resp)[:200]}")
    r = http_req(redirect, headers={"User-Agent": IPHONE_UA})
    for c in (r.headers.get_all("Set-Cookie") or []):
        if c.startswith("ttwid="):
            cookie = c.split(";")[0]
            save_cached_ttwid(cookie)
            return cookie
    raise RuntimeError("回调响应未下发 ttwid Cookie")


def fetch_share_html(item_id, kind, ttwid_cookie):
    """抓分享页 SSR HTML。kind: video / note。"""
    url = f"https://www.iesdouyin.com/share/{kind}/{item_id}/"
    r = http_req(url, headers={
        "User-Agent": IPHONE_UA,
        "Cookie": ttwid_cookie,
    })
    return r.read().decode("utf-8", errors="ignore")


def parse_router_data(html):
    """从 SSR HTML 解析 window._ROUTER_DATA。用 raw_decode 兼容其后缀内容；
    条目在 loaderData 的 `video_(id)/page` / `note_(id)/page`（\\u002F 转义）下。"""
    i = html.find("_ROUTER_DATA")
    if i < 0:
        return None
    j = html.find("{", i)
    if j < 0:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(html[j:])
    except json.JSONDecodeError:
        return None
    loader = data.get("loaderData") or {}
    # 不猜 key 名：递归找第一个含非空 item_list 的节点
    stack = [loader]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            items = cur.get("item_list")
            if isinstance(items, list) and items:
                return items[0]
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return None


def correct_kind_from_data(detail, kind):
    """类型权威判定（douyin-http.md 分支规则）：分享页数据里有 images[] → 图文笔记（note）。
    裸 ID 输入时 kind 是默认值 video；URL 判定与实际内容不符时，同样以数据为准修正。"""
    if detail.get("images"):
        if kind != "note":
            print(f"[warn] 分享页数据含 images[]，类型按数据修正: {kind} -> note（图文）",
                  file=sys.stderr)
        return "note"
    return kind


def fetch(item, workdir):
    # 输入可以是链接/口令，也可以是裸 ID
    raw_link = ""
    if re.fullmatch(r"\d{15,25}", item.strip()):
        landing = ""
    else:
        raw_link = extract_link(item)
        landing = expand_short(raw_link) if "v.douyin.com" in raw_link else raw_link
    kind, item_id = id_and_type_from_url(landing) if landing else ("video", item.strip())

    detail = None
    ttwid_cookie, used_cache = get_or_register_ttwid(force_refresh=False)

    for attempt in (1, 2):
        html = fetch_share_html(item_id, kind, ttwid_cookie)
        if len(html) < 5000 and "wafchallenge" in html:
            raise RuntimeError(f"WAF 质询页（{len(html)} 字节）——UA 异常或频率受限，稍后再试")
        detail = parse_router_data(html)
        if detail:
            break
        src = "缓存 " if (attempt == 1 and used_cache) else ""
        print(f"[warn] SSR 无条目数据（{len(html)} 字节），{src}ttwid 失效，重注册重试 "
              f"({attempt}/2) ...", file=sys.stderr)
        if attempt == 1:
            ttwid_cookie, _ = get_or_register_ttwid(force_refresh=True)
    if not detail:
        raise RuntimeError(f"分享页 SSR 拿不到条目数据（html {len(html)} 字节）——"
                           "可能风控/需登录，改走 capture.py 兜底")

    kind = correct_kind_from_data(detail, kind)

    with open(os.path.join(workdir, "detail.json"), "w", encoding="utf-8") as f:
        json.dump(detail, f, ensure_ascii=False, indent=1)
    meta = extract_meta(detail)
    meta["item_kind"] = kind  # video / note，供 D1/D2 分支判定
    if raw_link:
        meta["source_link"] = raw_link
    with open(os.path.join(workdir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)

    st = meta.get("statistics") or {}
    print(f"[ok] 类型: {kind} | id: {meta.get('aweme_id') or item_id}")
    print(f"[ok] 标题: {(meta.get('desc') or '')[:80]}")
    print(f"[ok] 作者: {meta.get('author')}")
    print(f"[ok] 数据: 赞 {st.get('digg_count', 0)} 评 {st.get('comment_count', 0)} "
          f"藏 {st.get('collect_count', 0)} 转 {st.get('share_count', 0)}")
    print(f"[ok] 时长: {meta.get('duration_ms', 0) / 1000:.1f}s")
    print(f"[ok] 字幕: {'有' if meta.get('subtitles') else '无（回退转写）'}")
    print(f"[ok] 播放地址: {(meta.get('play_url') or '(缺失)')[:80]}")
    if kind == "note":
        imgs = detail.get("images") or []
        print(f"[ok] 图文图片: {len(imgs)} 张（从 detail.json images[].url_list 下载）")
    if not meta.get("play_url") and kind == "video":
        print("[error] 未提取到播放地址。", file=sys.stderr)
        sys.exit(1)
    return meta, detail, kind


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("用法: python fetch_http.py \"<链接或口令或ID>\" <工作目录>")
    netenv.ensure_direct_if_proxy_dead()
    item, workdir = sys.argv[1], sys.argv[2]
    os.makedirs(workdir, exist_ok=True)
    try:
        fetch(item, workdir)
    except SystemExit:
        raise
    except Exception as e:
        print(f"[error] {e}", file=sys.stderr)
        sys.exit(1)
