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
    python kpv.py price [模型] [--seconds 30] [--video-input]   # 实时查价、算一次多少钱

默认模型 seedance-2.5-按次（一条一次计价）。价格常变，报价一律先跑 price。
环境变量:
    KUAIPAO_API_KEY    令牌，优先级高于 key.txt
    KUAIPAO_BASE_URL   可选，默认 https://kuaipao.pro
    KUAIPAO_KEY_FILE   可选，自定义 key.txt 路径
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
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


# ---------------------------------------------------------------------------
# 实时报价（price 子命令）
#
# 快跑的价格常变，真源是公开接口 GET {BASE}/api/pricing 里每个模型的
# billing_expr（一段 expr-lang 表达式）。这里实现它用到的语法子集，
# 按给的参数现算一次生成多少钱，不在脚本和文档里写死价格。
#
# 换算（2026-12-26 与站内公告核对过）：
#   不带 token 变量的表达式（按次/按秒/任务类）：usd = 表达式结果
#   带 token 变量的表达式（引用 c / p 等）：      usd = 表达式结果 / 1_000_000
#   人民币 = usd × 分组倍率(group_ratio) × 充值折扣(group_ratio_discount)
#   视频分组 2.5 × 0.4 = 1，所以表达式里的数字正好就是元。
# ---------------------------------------------------------------------------

_TOKEN_VARS = {"p", "c", "cr", "cc", "cc1h", "cc12h", "img", "img_cr",
               "img_o", "ai", "ao", "len"}


def _tokenize_expr(src: str):
    toks = []
    i, n = 0, len(src)
    while i < n:
        ch = src[i]
        if ch.isspace():
            i += 1
            continue
        if ch.isdigit() or (ch == "." and i + 1 < n and src[i + 1].isdigit()):
            j = i
            while j < n and (src[j].isdigit() or src[j] == "."):
                j += 1
            text = src[i:j]
            toks.append(("num", float(text) if "." in text else int(text)))
            i = j
            continue
        if ch in "\"'":
            quote, j, buf = ch, i + 1, []
            while j < n and src[j] != quote:
                if src[j] == "\\" and j + 1 < n:
                    buf.append(src[j + 1])
                    j += 2
                else:
                    buf.append(src[j])
                    j += 1
            if j >= n:
                raise ValueError("字符串没闭合")
            toks.append(("str", "".join(buf)))
            i = j + 1
            continue
        if ch.isalpha() or ch == "_":
            j = i
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            toks.append(("ident", src[i:j]))
            i = j
            continue
        two = src[i:i + 2]
        if two in ("??", "||", "&&", "==", "!=", ">=", "<="):
            toks.append(("op", two))
            i += 2
            continue
        if ch in "?:+-*/%(),.!><":
            toks.append(("op", ch))
            i += 1
            continue
        raise ValueError(f"表达式里有不认识的字符 {ch!r}")
    toks.append(("eof", None))
    return toks


class _ExprParser:
    """把 billing_expr 解析成小 AST：?: ?? || && 比较 四则 ! () 函数调用。"""

    def __init__(self, src: str):
        self.toks = _tokenize_expr(src)
        self.pos = 0

    def _peek(self):
        return self.toks[self.pos]

    def _take(self):
        t = self.toks[self.pos]
        self.pos += 1
        return t

    def _accept(self, kind, val=None):
        t = self._peek()
        if t[0] == kind and (val is None or t[1] == val):
            self.pos += 1
            return t
        return None

    def _expect(self, kind, val=None):
        t = self._accept(kind, val)
        if t is None:
            raise ValueError(
                f"表达式语法错误：期望 {val or kind}，实际 {self._peek()[1]!r}")
        return t

    def parse(self):
        node = self._ternary()
        if self._peek()[0] != "eof":
            raise ValueError(f"表达式里有没解析完的内容：{self._peek()[1]!r}")
        return node

    def _ternary(self):
        cond = self._coalesce()
        if self._accept("op", "?"):
            a = self._ternary()
            self._expect("op", ":")
            b = self._ternary()
            return ("tern", cond, a, b)
        return cond

    def _coalesce(self):
        left = self._or()
        if self._accept("op", "??"):
            return ("coal", left, self._coalesce())
        return left

    def _or(self):
        node = self._and()
        while self._accept("op", "||"):
            node = ("bin", "||", node, self._and())
        return node

    def _and(self):
        node = self._cmp()
        while self._accept("op", "&&"):
            node = ("bin", "&&", node, self._cmp())
        return node

    def _cmp(self):
        node = self._add()
        while True:
            t = self._peek()
            if t[0] == "op" and t[1] in ("==", "!=", ">=", "<=", ">", "<"):
                self._take()
                node = ("bin", t[1], node, self._add())
            else:
                return node

    def _add(self):
        node = self._mul()
        while True:
            t = self._peek()
            if t[0] == "op" and t[1] in ("+", "-"):
                self._take()
                node = ("bin", t[1], node, self._mul())
            else:
                return node

    def _mul(self):
        node = self._unary()
        while True:
            t = self._peek()
            if t[0] == "op" and t[1] in ("*", "/", "%"):
                self._take()
                node = ("bin", t[1], node, self._unary())
            else:
                return node

    def _unary(self):
        t = self._peek()
        if t[0] == "op" and t[1] in ("!", "-"):
            self._take()
            return ("un", t[1], self._unary())
        return self._primary()

    def _primary(self):
        t = self._take()
        if t[0] == "num":
            return ("num", t[1])
        if t[0] == "str":
            return ("str", t[1])
        if t[0] == "ident":
            if self._accept("op", "("):
                args = []
                if not self._accept("op", ")"):
                    while True:
                        args.append(self._ternary())
                        if self._accept("op", ","):
                            continue
                        self._expect("op", ")")
                        break
                return ("call", t[1], args)
            return ("ident", t[1])
        if t[0] == "op" and t[1] == "(":
            node = self._ternary()
            self._expect("op", ")")
            return node
        raise ValueError(f"表达式语法错误：意外的 {t[1]!r}")


def _truthy(v) -> bool:
    return bool(v) if v is not None else False


def _num(v, default=0.0) -> float:
    if v is None:
        return default
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _param_lookup(body, path):
    node = body
    for part in str(path).split("."):
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list):
            try:
                node = node[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return node


def _call_fn(name, args, ctx):
    if name == "param":
        return _param_lookup(ctx["body"], args[0] if args else "")
    if name == "header":
        return ctx["headers"].get(str(args[0]) if args else "")
    if name == "has":
        src, sub = (list(args) + [None, None])[:2]
        if src is None:
            return False
        if isinstance(src, (list, dict)):
            src = json.dumps(src, ensure_ascii=False)
        return str(sub) in str(src)
    if name == "tier":
        if len(args) >= 2:
            ctx["tiers"].append(str(args[0]))
            return _num(args[1])
        return _num(args[0] if args else 0)
    if name == "fixed":
        ctx["fixed"][0] = True
        return _num(args[0]) if args else 0.0
    if name in ("float", "int"):
        v = args[0] if args else 0
        try:
            return float(v) if name == "float" else int(float(v))
        except (TypeError, ValueError):
            return 0.0 if name == "float" else 0
    if name == "min":
        return min(_num(a) for a in args)
    if name == "max":
        return max(_num(a) for a in args)
    if name == "abs":
        return abs(_num(args[0]))
    if name == "ceil":
        return float(math.ceil(_num(args[0])))
    if name == "floor":
        return float(math.floor(_num(args[0])))
    if name == "round":
        return float(round(_num(args[0])))
    if name == "len":
        return float(len(args[0])) if args and args[0] is not None else 0.0
    if name in ("hour", "minute", "weekday", "month", "day"):
        now = datetime.now()
        return {"hour": now.hour, "minute": now.minute,
                "weekday": (now.weekday() + 1) % 7,
                "month": now.month, "day": now.day}[name]
    raise ValueError(f"表达式里有不支持的函数 {name}()")


def _eval_expr(node, ctx):
    k = node[0]
    if k in ("num", "str"):
        return node[1]
    if k == "ident":
        name = node[1]
        if name not in ctx["vars"]:
            raise ValueError(f"表达式里有不认识的变量 {name}")
        ctx["used"].add(name)
        return ctx["vars"][name]
    if k == "tern":
        return (_eval_expr(node[2], ctx) if _truthy(_eval_expr(node[1], ctx))
                else _eval_expr(node[3], ctx))
    if k == "coal":
        v = _eval_expr(node[1], ctx)
        return v if v is not None else _eval_expr(node[2], ctx)
    if k == "un":
        v = _eval_expr(node[2], ctx)
        return (not _truthy(v)) if node[1] == "!" else -_num(v)
    if k == "bin":
        op = node[1]
        if op == "||":
            return _truthy(_eval_expr(node[2], ctx)) or _truthy(_eval_expr(node[3], ctx))
        if op == "&&":
            return _truthy(_eval_expr(node[2], ctx)) and _truthy(_eval_expr(node[3], ctx))
        a = _eval_expr(node[2], ctx)
        b = _eval_expr(node[3], ctx)
        if op == "==":
            return a == b
        if op == "!=":
            return a != b
        if op in (">", "<", ">=", "<="):
            a, b = _num(a), _num(b)
            return {">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b}[op]
        a, b = _num(a), _num(b)
        if op == "+":
            return a + b
        if op == "-":
            return a - b
        if op == "*":
            return a * b
        if op == "/":
            return a / b if b else 0.0
        if op == "%":
            return a % b if b else 0.0
    if k == "call":
        args = [_eval_expr(a, ctx) for a in node[2]]
        return _call_fn(node[1], args, ctx)
    raise ValueError(f"表达式里有不支持的节点 {k}")


def public_get(path: str, timeout: int = 30):
    """不带鉴权的公开 GET（/api/pricing、/api/status 不需要 key）。"""
    req = urllib.request.Request(
        f"{BASE}{path}",
        headers={"Accept": "application/json", "User-Agent": "kpv/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, _parse(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, _parse(exc.read())
    except urllib.error.URLError as exc:
        die(f"网络错误: {exc.reason}")


def load_pricing():
    """拉实时价格：返回 (模型列表, 分组倍率 dict, 充值折扣, status data)。"""
    st, pricing = public_get("/api/pricing")
    if st != 200 or not isinstance(pricing, dict) or "data" not in pricing:
        die(f"取 /api/pricing 失败 HTTP {st}")
    st2, status = public_get("/api/status")
    sdata = status.get("data", {}) if st2 == 200 and isinstance(status, dict) else {}
    group_ratio = sdata.get("group_ratio") or pricing.get("group_ratio") or {}
    discount = sdata.get("group_ratio_discount")
    if discount is None:
        discount = sdata.get("custom_currency_exchange_rate")
    if discount is None:
        discount = 1.0
    return pricing.get("data", []), group_ratio, float(discount), sdata


def is_video_model(m) -> bool:
    return any("视频" in str(g) for g in (m.get("enable_groups") or []))


def pick_group(m, group_ratio):
    groups = [g for g in (m.get("enable_groups") or []) if g in group_ratio]
    if not groups:
        return None, 1.0
    if "视频" in groups:
        return "视频", float(group_ratio["视频"])
    for g in groups:
        if "视频" in str(g):
            return g, float(group_ratio[g])
    return groups[0], float(group_ratio[groups[0]])


def build_quote_body(seconds, resolution, aspect_ratio, video_input, ref_seconds):
    """假装一次真实请求的 body，供表达式里的 param(...) 取数。"""
    ref = "https://ref.example/input.mp4"
    body = {"seconds": seconds, "duration": seconds,
            "resolution": resolution, "aspect_ratio": aspect_ratio}
    if video_input:
        body["reference_videos"] = [ref]
        body["video_url"] = ref
        body["content"] = [{"type": "video_url", "video_url": {"url": ref}}]
        body["reference_video_seconds"] = seconds if ref_seconds is None else ref_seconds
        body["metadata"] = {
            "duration": seconds,
            "resolution": resolution,
            "content": [{"type": "video_url", "video_url": {"url": ref}}],
        }
    return body


_REF_KEYS = ("reference_video_seconds", "reference_videos", "referenceVideos",
             "video_url", "content")


def _quote_raw(m, group_ratio, discount, seconds, resolution, aspect_ratio,
               video_input=False, ref_seconds=None):
    """按 billing_expr 现算一次生成的人民币价；算不了返回 {"error": ...}。"""
    expr = (m.get("billing_expr") or "").strip()
    if not expr:
        return {"model": m.get("model_name"),
                "error": "没有 billing_expr（走旧倍率计费，本脚本不估价）"}
    group, ratio = pick_group(m, group_ratio)
    ctx = {
        "body": build_quote_body(seconds, resolution, aspect_ratio,
                                 video_input, ref_seconds),
        "headers": {},
        "vars": {k: 0.0 for k in _TOKEN_VARS},
        "tiers": [],
        "used": set(),
        "fixed": [False],
    }
    try:
        raw = _eval_expr(_ExprParser(expr).parse(), ctx)
    except Exception as exc:  # noqa: BLE001 — 表达式千奇百怪，报错原样告诉调用方
        return {"model": m.get("model_name"), "error": f"表达式算不了: {exc}",
                "expr": expr}
    token_billed = bool(ctx["used"] & _TOKEN_VARS)
    usd = raw / 1_000_000 if token_billed else raw
    yuan = usd * ratio * discount
    return {
        "model": m.get("model_name"),
        "group": group,
        "group_ratio": ratio,
        "seconds": seconds,
        "resolution": resolution,
        "video_input": video_input,
        "ref_seconds": ((seconds if ref_seconds is None else ref_seconds)
                        if video_input else None),
        "tier": ctx["tiers"][-1] if ctx["tiers"] else "",
        "token_billed": token_billed,
        "yuan": round(yuan, 4),
        "per_second": round(yuan / seconds, 4) if seconds else None,
        "expr": expr,
    }


def quote_model(m, group_ratio, discount, seconds, resolution, aspect_ratio,
                video_input=False, ref_seconds=None):
    """对外报价：现算 + 判是不是固定价 + 视频输入的计费提醒。"""
    q = _quote_raw(m, group_ratio, discount, seconds, resolution, aspect_ratio,
                   video_input, ref_seconds)
    if "error" in q:
        return q
    a = _quote_raw(m, group_ratio, discount, 4, resolution, aspect_ratio)
    b = _quote_raw(m, group_ratio, discount, 30, resolution, aspect_ratio)
    q["flat"] = ("error" not in a and "error" not in b
                 and abs(a["yuan"] - b["yuan"]) < 1e-6)
    q["note"] = ""
    q["alt_yuan"] = None
    # 按秒模型如果表达式里根本没有视频输入项（如万相 3.0），带视频输入时会少算
    if video_input and not q["flat"] and not any(k in q["expr"] for k in _REF_KEYS):
        q["note"] = ("计费式里没看到视频输入项；若平台按「参考视频时长 + 输出时长」"
                     "合计计费，实际会更高")
        alt = _quote_raw(m, group_ratio, discount, seconds + q["ref_seconds"],
                         resolution, aspect_ratio)
        if "error" not in alt and abs(alt["yuan"] - q["yuan"]) > 1e-6:
            q["alt_yuan"] = alt["yuan"]
    return q


def load_capabilities():
    """有 key 时拉 /v2/videos/models，返回 {模型: supported_parameters}；拉不到就 {}。"""
    if not API_KEY:
        return {}
    req = urllib.request.Request(
        f"{BASE}/v2/videos/models",
        headers={"Accept": "application/json",
                 "Authorization": f"Bearer {API_KEY}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = _parse(resp.read())
    except Exception:  # noqa: BLE001 — 能力表只是锦上添花，拉不到不影响报价
        return {}
    out = {}
    for m in (payload.get("data") or []):
        if isinstance(m, dict) and m.get("id"):
            out[m["id"]] = m.get("supported_parameters") or {}
    return out


def annotate_caps(q, caps, seconds, video_input):
    """把能力表里的时长上限、是否支持参考视频挂到报价结果上。"""
    sp = caps.get(q.get("model") or "")
    if not sp:
        return q
    sec = sp.get("seconds") or {}
    rv = sp.get("reference_videos") or {}
    q["cap_seconds"] = ({"min": sec.get("min"), "max": sec.get("max")}
                        if sec.get("status") == "supported" else None)
    q["cap_ref_videos"] = ({"status": rv.get("status"), "max": rv.get("max")}
                           if rv else None)
    notes = []
    if q["cap_seconds"]:
        mn, mx = q["cap_seconds"]["min"], q["cap_seconds"]["max"]
        if seconds > mx or seconds < mn:
            notes.append(f"模型能力表标注时长 {mn}–{mx} 秒，{seconds} 秒超出范围，"
                         "这个报价不适用")
    expr = q.get("expr") or ""
    if (video_input and q["cap_ref_videos"]
            and q["cap_ref_videos"]["status"] != "supported"
            and not any(k in expr for k in _REF_KEYS)):
        notes.append("模型能力表没标注支持参考视频（reference_videos: unknown），"
                     "计费式里也没有视频输入项，视频输入大概率用不了")
    if notes:
        q["cap_note"] = "；".join(notes)
    return q


def _print_quote(q):
    if "error" in q:
        print(f"{q.get('model', '?')}: {q['error']}")
        if q.get("expr"):
            print(f"  表达式: {q['expr']}")
        return
    params = (f"{q['seconds']} 秒 · {q['resolution']} · "
              f"分组 {q['group']}（倍率 {q['group_ratio']:g}）")
    if q["video_input"]:
        params += f" · 含视频输入（参考视频按 {q['ref_seconds']} 秒估）"
    print(q["model"])
    print(f"  参数: {params}")
    if q["tier"]:
        print(f"  档位: {q['tier']}")
    per = f"（约 ¥{q['per_second']:.4f}/秒）" if q["per_second"] else ""
    print(f"  预计: ¥{q['yuan']:.2f} / 次{per}")
    if q.get("note"):
        extra = (f"；按合计时长粗估约 ¥{q['alt_yuan']:.2f}"
                 if q.get("alt_yuan") is not None else "")
        print(f"  注意: {q['note']}{extra}")
    if q.get("cap_note"):
        print(f"  注意: {q['cap_note']}")


def cmd_price(args):
    models, group_ratio, discount, _sdata = load_pricing()
    caps = load_capabilities()
    videos = sorted([m for m in models if is_video_model(m)
                     and "audio" not in (m.get("model_name") or "").lower()],
                    key=lambda x: x.get("model_name", ""))
    if not videos:
        die("价格表里没找到「视频」分组的模型（站点分组名可能变了）")

    if args.model:
        key = args.model.strip().lower()
        hit = [m for m in videos if (m.get("model_name") or "").lower() == key]
        if not hit:
            hit = [m for m in videos if key in (m.get("model_name") or "").lower()]
        if not hit:
            names = "、".join(m.get("model_name", "") for m in videos)
            die(f"没找到模型「{args.model}」。视频模型有：{names}")
        results = [annotate_caps(
            quote_model(m, group_ratio, discount, args.seconds,
                        args.resolution, args.ratio,
                        args.video_input, args.ref_seconds),
            caps, args.seconds, args.video_input) for m in hit]
        if args.json:
            print(json.dumps(results if len(results) > 1 else results[0],
                             ensure_ascii=False, indent=1))
            return
        for q in results:
            _print_quote(q)
            if len(results) > 1:
                print()
        return

    rows = [annotate_caps(
        quote_model(m, group_ratio, discount, args.seconds, args.resolution,
                    args.ratio, args.video_input, args.ref_seconds),
        caps, args.seconds, args.video_input) for m in videos]

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return

    desc = f"{args.seconds} 秒 · {args.resolution} · {args.ratio}"
    if args.video_input:
        ref = args.seconds if args.ref_seconds is None else args.ref_seconds
        desc += f" · 含视频输入（参考视频按 {ref} 秒估）"
    print(f"快跑实时价格（{BASE}/api/pricing）· 视频分组倍率 "
          f"{group_ratio.get('视频', '?')} × 充值折扣 {discount:g}")
    print(f"报价参数：{desc}\n")
    name_w = max(len(str(q.get("model", ""))) for q in rows) + 2
    print(f"{'模型':<{name_w}} {'一次约':>10}  说明")
    for q, m in zip(rows, videos):
        name = str(q.get("model", ""))
        if "error" in q:
            print(f"{name:<{name_w}} {'—':>10}  {q['error']}")
            continue
        cs = q.get("cap_seconds")
        if cs and not (cs["min"] <= args.seconds <= cs["max"]):
            print(f"{name:<{name_w}} {'—':>10}  "
                  f"只支持 {cs['min']}–{cs['max']} 秒，{args.seconds} 秒不可用")
            continue
        tag = "固定按次（任意时长同价）" if q.get("flat") else "按时长/素材计费"
        if q["tier"]:
            tag += f" · 档位 {q['tier']}"
        if q.get("note"):
            alt = f"，合计时长粗估 ¥{q['alt_yuan']:.2f}" if q.get("alt_yuan") is not None else ""
            tag += f" · ⚠计费式无视频输入项{alt}"
        if q.get("cap_note"):
            tag += f" · ⚠{q['cap_note']}"
        print(f"{name:<{name_w}} {'¥' + format(q['yuan'], '.2f'):>10}  {tag}")
    print("\n只列了「视频」分组的模型；带 --video-input 可看含视频输入价，"
          "加模型名可只看某个模型。")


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

    pr = sub.add_parser("price", aliases=["quote"],
                        help="实时查价并估算一次生成多少钱（公开接口，不花钱、不需要 key）")
    pr.add_argument("model", nargs="?",
                    help="模型名（可只写一部分）；不写就把视频模型全列出来")
    pr.add_argument("-s", "--seconds", type=int, default=5, help="输出时长秒数，默认 5")
    pr.add_argument("--resolution", default="720p", help="分辨率，默认 720p")
    pr.add_argument("--ratio", default="16:9", help="画幅，默认 16:9")
    pr.add_argument("--video-input", action="store_true", help="按「含视频输入」报价")
    pr.add_argument("--ref-seconds", type=int, default=None,
                    help="参考视频时长（秒），默认按输出时长估")
    pr.add_argument("--json", action="store_true", help="输出 JSON")
    pr.set_defaults(func=cmd_price)

    sk = sub.add_parser("setkey", help="把令牌存到 ~/.kuaipao/key.txt")
    sk.add_argument("key")
    sk.set_defaults(func=cmd_setkey)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
