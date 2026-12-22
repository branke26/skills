# -*- coding: utf-8 -*-
"""
Playwright 无头浏览器抓取抖音视频详情。
核心思路：打开视频页，让页面自己生成 a_bogus 签名，拦截 `aweme/v1/web/aweme/detail`
API 响应，把 JSON 落盘，后续从 JSON 里取标题、作者、播放地址、字幕等。

用法: python capture.py <视频ID> <工作目录>
产物（写入工作目录）:
  detail.json    aweme_detail 顶层 JSON（原始 API 数据）
  meta.json      提取后的元数据摘要（标题/作者/统计/时长/播放地址/字幕）
"""
import asyncio, json, os, re, sys

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import netenv  # noqa: E402  死代理自动直连

# playwright 延迟到 main() 里导入：让本模块可被 fetch_http.py 等纯 HTTP 路径
# import extract_meta 而不强制安装 playwright

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


def deep_find(obj, keys):
    """在任意嵌套结构里找 keys 中第一个命中的值。"""
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                if k in keys:
                    return v
                stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)
    return None


def deep_find_all(obj, key):
    """收集所有命中 key 的值列表。"""
    out = []
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                if k == key:
                    out.append(v)
                else:
                    stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)
    return out


def extract_meta(detail):
    """从 aweme_detail 提取结构化元数据。"""
    def get(path):
        node = detail
        for p in path:
            if isinstance(node, dict) and p in node:
                node = node[p]
            else:
                return None
        return node

    meta = {
        "aweme_id": get(["aweme_id"]) or get(["item_id"]),
        "desc": get(["desc"]),
        "create_time": get(["create_time"]),
        "author": (get(["author", "nickname"]) or ""),
        "author_id": (get(["author", "uid"]) or get(["author", "sec_uid"]) or ""),
        "follower_count": (get(["author", "follower_count"]) or 0),
        "statistics": get(["statistics"]) or {},
        "duration_ms": (get(["video", "duration"]) or 0),
    }
    # 播放地址（无水印）
    play_urls = deep_find_all(detail, "url_list")
    play_addr = deep_find(detail, ["play_addr"])
    if isinstance(play_addr, dict) and play_addr.get("url_list"):
        meta["play_url"] = play_addr["url_list"][0]
    elif play_urls:
        # 兜底：找 h264 的那个
        h264 = deep_find(detail, ["play_addr_h264"])
        if isinstance(h264, dict) and h264.get("url_list"):
            meta["play_url"] = h264["url_list"][0]
        else:
            meta["play_url"] = play_urls[0]
    # 封面
    cover = deep_find(detail, ["origin_cover", "cover"])
    if isinstance(cover, dict) and cover.get("url_list"):
        meta["cover_url"] = cover["url_list"][0]
    # 官方字幕（部分视频有）
    subs = deep_find_all(detail, "subtitle_infos") or deep_find_all(detail, "captions")
    if subs:
        meta["subtitles"] = subs
    # 音乐
    music = get(["music", "title"])
    if music:
        meta["music"] = music
    return meta


async def main(video_id, workdir):
    from playwright.async_api import async_playwright
    os.makedirs(workdir, exist_ok=True)
    url = f"https://www.douyin.com/video/{video_id}"
    captured = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        ctx = await browser.new_context(
            user_agent=UA,
            viewport={"width": 1366, "height": 900},
            locale="zh-CN",
        )
        page = await ctx.new_page()

        async def on_response(resp):
            try:
                u = resp.url
                if "aweme" in u and ("detail" in u or "post" in u or "feed" in u):
                    body = await resp.text()
                    captured.append({"url": u, "body": body})
            except Exception:
                pass

        page.on("response", lambda r: asyncio.ensure_future(on_response(r)))

        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        except Exception as e:
            print(f"[warn] goto: {e}")

        # 等待可能的 detail API 响应
        for _ in range(12):
            await page.wait_for_timeout(1500)
            if captured:
                break
        # 尝试触发播放（用精确选择器，找不到就跳过，不猜坐标）
        try:
            player = page.locator("video, [data-e2e='video-player'], .xgplayer")
            if await player.count() > 0:
                await player.first.click(timeout=3000)
        except Exception:
            pass
        await page.wait_for_timeout(3000)
        await browser.close()

    print(f"[info] 捕获 {len(captured)} 个 API 响应")

    detail = None
    for c in captured:
        try:
            data = json.loads(c["body"])
        except Exception:
            continue
        if isinstance(data, dict) and "aweme_detail" in data:
            d = data["aweme_detail"]
            if isinstance(d, dict) and d.get("aweme_id"):
                detail = d
                break
        # 部分接口返回 item_list
        if isinstance(data, dict) and isinstance(data.get("item_list"), list) and data["item_list"]:
            it = data["item_list"][0]
            if isinstance(it, dict) and it.get("aweme_id"):
                detail = it
                break

    if not detail:
        print("[error] 未捕获到视频详情（可能需要登录 / 风控）。", file=sys.stderr)
        # 保留原始捕获供调试
        for i, c in enumerate(captured[:5]):
            with open(os.path.join(workdir, f"raw_{i}.json"), "w", encoding="utf-8") as f:
                json.dump({"url": c["url"], "body": c["body"][:20000]}, f, ensure_ascii=False)
        sys.exit(1)

    with open(os.path.join(workdir, "detail.json"), "w", encoding="utf-8") as f:
        json.dump(detail, f, ensure_ascii=False, indent=1)

    meta = extract_meta(detail)
    with open(os.path.join(workdir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)

    print(f"[ok] aweme_id: {meta['aweme_id']}")
    print(f"[ok] 标题: {meta['desc']}")
    print(f"[ok] 作者: {meta['author']} (粉丝 {meta['follower_count']})")
    st = meta["statistics"]
    print(f"[ok] 数据: 赞 {st.get('digg_count',0)} 评 {st.get('comment_count',0)} "
          f"藏 {st.get('collect_count',0)} 转 {st.get('share_count',0)}")
    print(f"[ok] 时长: {meta['duration_ms']/1000:.1f}s")
    print(f"[ok] 字幕: {'有' if meta.get('subtitles') else '无（回退 Whisper 转写）'}")
    print(f"[ok] 播放地址: {meta.get('play_url','(缺失)')[:80]}")

    if not meta.get("play_url"):
        print("[error] 未提取到播放地址。", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("用法: python capture.py <视频ID> <工作目录>")
    netenv.ensure_direct_if_proxy_dead()
    asyncio.run(main(sys.argv[1], sys.argv[2]))
