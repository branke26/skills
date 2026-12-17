#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
kpv — 快跑 (kuaipao.pro) 视频生成 CLI

零依赖，只用标准库。适合「本地图片 + 一句话 -> 一条视频」。

用法:
    python kpv.py setkey sk-xxx          # 存到 ~/.kuaipao/key.txt，只需一次
    python kpv.py gen -i a.png -p "镜头缓慢推进，人物回头微笑" -o out.mp4
    python kpv.py status <task_id>
    python kpv.py models

默认模型 seedance-2.5-按次（一条一次计价）。
环境变量:
    KUAIPAO_API_KEY    令牌，优先级高于 key.txt
    KUAIPAO_BASE_URL   可选，默认 https://kuaipao.pro
    KUAIPAO_KEY_FILE   可选，自定义 key.txt 路径
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# Windows 控制台默认 cp936，强制 UTF-8 避免中文报错
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

BASE = os.environ.get("KUAIPAO_BASE_URL", "https://kuaipao.pro").rstrip("/")
DEFAULT_MODEL = "seedance-2.5-按次"
KEY_FILE = Path(os.environ.get("KUAIPAO_KEY_FILE",
                               str(Path.home() / ".kuaipao" / "key.txt")))


def resolve_key() -> str:
    """优先级：环境变量 > ~/.kuaipao/key.txt。"""
    env = os.environ.get("KUAIPAO_API_KEY", "").strip()
    if env:
        return env
    try:
        if KEY_FILE.is_file():
            return KEY_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


API_KEY = resolve_key()

SUCCESS_STATES = {"succeeded", "success", "completed", "complete", "done", "finished"}
FAIL_STATES = {"failed", "failure", "error", "cancelled", "canceled", "timeout", "expired"}


def die(msg: str, code: int = 1):
    print(f"错误: {msg}", file=sys.stderr)
    sys.exit(code)


def http(method: str, url: str, body=None, timeout: int = 180, raw: bool = False):
    """返回 (status, payload)。payload 是 dict，或 raw=True 时的 bytes。"""
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if API_KEY:
        headers["Authorization"] = f"Bearer {API_KEY}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = resp.read()
            return resp.status, (payload if raw else _parse(payload))
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        return exc.code, (payload if raw else _parse(payload))
    except urllib.error.URLError as exc:
        die(f"网络错误: {exc.reason}")


def _parse(payload: bytes):
    if not payload:
        return {}
    try:
        return json.loads(payload)
    except Exception:
        return {"_raw": payload.decode("utf-8", "replace")}


def show_error(context: str, status: int, payload):
    print(f"\n{context} 失败 HTTP {status}", file=sys.stderr)
    print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)
    if status == 401:
        print("\n提示: 401 = 令牌无效/过期/额度耗尽/未绑定分组", file=sys.stderr)
    elif status == 400:
        print("\n提示: 400 通常是字段名或参数不被该模型支持，"
              "看返回里的 unsupported_parameter 说明", file=sys.stderr)
    elif status == 403:
        msg = json.dumps(payload, ensure_ascii=False)
        if "insufficient_user_quota" in msg or "预扣" in msg:
            print("\n提示: 余额不足以预扣。充值后再跑，或换更便宜的模型/更短时长",
                  file=sys.stderr)
        else:
            print("\n提示: 403 = 无权限或额度不足", file=sys.stderr)
    elif status == 429:
        print("\n提示: 429 = 限流，降低并发或稍后重试", file=sys.stderr)


def to_data_url(path: str) -> str:
    p = Path(path)
    if not p.is_file():
        die(f"图片不存在: {path}")
    size = p.stat().st_size
    if size > 20 * 1024 * 1024:
        die(f"图片 {size/1048576:.1f} MB 偏大，先压到 20 MB 以内再传")
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()


def collect_media(args) -> list:
    items = [to_data_url(p) for p in (args.image or [])]
    items += list(args.image_url or [])
    return items


def build_body(args) -> dict:
    """把命令行参数翻译成 /v2/videos 的请求体。

    图片字段经 /v2/videos/models 核对：该模型的图片输入是 reference_images
    （max 30，数组）。input_reference（首帧）在这个模型上是 unknown，所以默认不走。
    """
    media = collect_media(args)

    if args.mode == "content":
        content = [{"type": "text", "text": args.prompt}]
        for m in media:
            content.append({"type": "image_url", "image_url": {"url": m}})
        body = {"model": args.model, "content": content}
    else:
        body = {"model": args.model, "prompt": args.prompt}
        if media:
            # reference_images 要数组；其它字段单图时用字符串
            if args.image_key == "reference_images" or len(media) > 1:
                body[args.image_key] = media
            else:
                body[args.image_key] = media[0]

    if args.seconds is not None:
        body["seconds"] = args.seconds
    if args.ratio:
        body["aspect_ratio"] = args.ratio
    if args.resolution:
        body["resolution"] = args.resolution
    if args.draft:
        body["draft"] = True
    if args.extra:
        try:
            body.update(json.loads(args.extra))
        except json.JSONDecodeError as exc:
            die(f"--extra 不是合法 JSON: {exc}")
    return body


def dig(obj, keys):
    """在嵌套 dict/list 里找第一个命中的 key。"""
    if isinstance(obj, dict):
        for k in keys:
            if k in obj and obj[k]:
                return obj[k]
        for v in obj.values():
            found = dig(v, keys)
            if found:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = dig(v, keys)
            if found:
                return found
    return None


def extract_task_id(payload):
    return dig(payload, ["task_id", "video_id", "id", "taskId", "videoId"])


def extract_status(payload) -> str:
    st = dig(payload, ["status", "state", "task_status", "taskStatus"])
    return str(st).lower() if st else ""


def extract_video_url(payload):
    url = dig(payload, ["video_url", "videoUrl", "output_url", "outputUrl",
                        "url", "uri", "download_url", "downloadUrl"])
    if isinstance(url, str) and url.startswith("http"):
        return url
    # 有些接口把结果放在 data/output 数组里
    for key in ("data", "output", "result", "videos"):
        node = payload.get(key) if isinstance(payload, dict) else None
        if isinstance(node, list):
            for item in node:
                if isinstance(item, str) and item.startswith("http"):
                    return item
                if isinstance(item, dict):
                    u = extract_video_url(item)
                    if u:
                        return u
    return None


def cmd_gen(args):
    body = build_body(args)

    if args.dry_run:
        def mask(node):
            if isinstance(node, dict):
                return {k: mask(v) for k, v in node.items()}
            if isinstance(node, list):
                return [mask(v) for v in node]
            if isinstance(node, str) and node.startswith("data:"):
                return node[:80] + f"...({len(node)} chars)"
            return node

        preview = mask(body)
        print(f"POST {BASE}/v2/videos")
        print(json.dumps(preview, ensure_ascii=False, indent=2))
        return

    if not API_KEY:
        die("没有 API Key。先跑 `python scripts/kpv.py setkey sk-xxx`，"
            "或设置环境变量 KUAIPAO_API_KEY")

    print(f"提交 {args.model} ...", flush=True)
    status, payload = http("POST", f"{BASE}/v2/videos", body)
    if status not in (200, 201, 202):
        show_error("提交任务", status, payload)
        sys.exit(2)

    task_id = extract_task_id(payload)
    if not task_id:
        print("没从响应里找到 task_id，原始响应如下：", file=sys.stderr)
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)
        sys.exit(2)
    print(f"已提交，task_id = {task_id}")
    print(f"查询: python kpv.py status {task_id}")

    if args.no_wait:
        if args.json:
            print(json.dumps({"task_id": task_id, "status": "submitted"},
                             ensure_ascii=False))
        return

    video_url = poll(task_id, args.interval, args.timeout)
    path = download(video_url, args.out) if args.out else None

    if args.json:
        print(json.dumps({
            "task_id": task_id,
            "model": args.model,
            "seconds": args.seconds,
            "aspect_ratio": args.ratio,
            "resolution": args.resolution,
            "path": path,
            "url": video_url,
        }, ensure_ascii=False))


def poll(task_id, interval: float, timeout: float) -> str:
    url = f"{BASE}/v2/videos/{task_id}"
    start = time.time()
    last = ""
    while True:
        elapsed = time.time() - start
        if elapsed > timeout:
            die(f"等待超时（{timeout:.0f}s），任务可能还在跑，用 status 继续查: {task_id}")
        status, payload = http("GET", url, timeout=60)
        if status != 200:
            show_error("查询任务", status, payload)
            sys.exit(2)

        state = extract_status(payload)
        if state != last:
            print(f"  [{elapsed:5.0f}s] {state or 'pending'}")
            last = state

        if state in SUCCESS_STATES:
            vurl = extract_video_url(payload)
            if vurl:
                return vurl
            # 没有直链就试内容下载口
            return f"{BASE}/v2/videos/{task_id}/content"
        if state in FAIL_STATES:
            print("任务失败，原始响应：", file=sys.stderr)
            print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)
            sys.exit(3)

        time.sleep(interval)


def download(url: str, out: str) -> str:
    print(f"下载 -> {out}", flush=True)
    status, data = http("GET", url, timeout=600, raw=True)
    if status != 200:
        show_error("下载", status, _parse(data))
        sys.exit(2)
    dest = Path(out)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    mb = len(data) / 1048576
    print(f"完成: {out} ({mb:.1f} MB)")
    return str(dest.resolve())


def cmd_setkey(args):
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    KEY_FILE.write_text(args.key.strip(), encoding="utf-8")
    try:
        KEY_FILE.chmod(0o600)
    except OSError:
        pass
    print(f"已写入 {KEY_FILE}（{len(args.key.strip())} 字符）")


def cmd_status(args):
    if not API_KEY:
        die("没有 API Key。先跑 `python scripts/kpv.py setkey sk-xxx`，"
            "或设置环境变量 KUAIPAO_API_KEY")
    status, payload = http("GET", f"{BASE}/v2/videos/{args.task_id}", timeout=60)
    if status != 200:
        show_error("查询任务", status, payload)
        sys.exit(2)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    vurl = extract_video_url(payload)
    if vurl and args.out:
        download(vurl, args.out)


def cmd_models(args):
    if not API_KEY:
        die("没有 API Key。先跑 `python scripts/kpv.py setkey sk-xxx`，"
            "或设置环境变量 KUAIPAO_API_KEY")
    for path in ("/v2/videos/models", "/v2/videos/model-capabilities"):
        status, payload = http("GET", f"{BASE}{path}", timeout=60)
        if status == 200:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return
    print("两个候选路径都不通，直接问客服要模型能力表", file=sys.stderr)
    sys.exit(2)


def main():
    p = argparse.ArgumentParser(
        prog="kpv",
        description="快跑视频生成 CLI（本地图片 -> 视频）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"默认模型: {DEFAULT_MODEL}\n"
               "示例: python kpv.py gen -i a.png -p \"镜头缓慢推进\" -o out.mp4",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("gen", help="提交生成任务")
    g.add_argument("-i", "--image", action="append",
                   help="本地图片路径，可重复：-i a.png -i b.png")
    g.add_argument("--image-url", action="append",
                   help="图片公网直链，可重复，和 -i 可混用")
    g.add_argument("-p", "--prompt", required=True, help="提示词")
    g.add_argument("-m", "--model", default=DEFAULT_MODEL, help=f"默认 {DEFAULT_MODEL}")
    g.add_argument("-o", "--out", default="out.mp4", help="下载保存路径")
    g.add_argument("-s", "--seconds", type=int, default=5, help="时长 4-30，默认 5")
    g.add_argument("--ratio", default="16:9",
                   help="宽高比 16:9 / 9:16 / 1:1 / 4:3 / 3:4")
    g.add_argument("--resolution", default="720p", help="该模型仅支持 720p")
    g.add_argument("--draft", action="store_true", help="草稿模式（更快更便宜，音画质量低）")
    g.add_argument("--mode", choices=["flat", "content"], default="flat",
                   help="图片字段写法，默认 flat；400 时换 content")
    g.add_argument("--image-key", default="reference_images",
                   help="图片字段名，默认 reference_images（该模型核实过的字段）")
    g.add_argument("--extra", help="附加字段，JSON 字符串，如 '{\"seed\":123}'")
    g.add_argument("--dry-run", action="store_true", help="只打印请求体，不发送")
    g.add_argument("--json", action="store_true", help="结束时打一行 JSON（给脚本用）")
    g.add_argument("--no-wait", action="store_true", help="提交后立即返回 task_id")
    g.add_argument("--interval", type=float, default=5.0, help="轮询间隔秒，默认 5")
    g.add_argument("--timeout", type=float, default=1800, help="最长等待秒，默认 1800")
    g.set_defaults(func=cmd_gen)

    st = sub.add_parser("status", help="查询任务 / 下载结果")
    st.add_argument("task_id")
    st.add_argument("-o", "--out", help="完成后顺便下载到这个路径")
    st.set_defaults(func=cmd_status)

    ms = sub.add_parser("models", help="查询视频模型支持参数")
    ms.set_defaults(func=cmd_models)

    sk = sub.add_parser("setkey", help="把令牌存到 ~/.kuaipao/key.txt")
    sk.add_argument("key")
    sk.set_defaults(func=cmd_setkey)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
