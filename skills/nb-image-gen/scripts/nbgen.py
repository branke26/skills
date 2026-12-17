#!/usr/bin/env python
"""nb-image-gen —— 单一入口。

    描述平台能力    python scripts/nbgen.py describe
    看模型与默认值  python scripts/nbgen.py models
    上传素材        python scripts/nbgen.py upload <path>
    生成（全流程）  python scripts/nbgen.py generate --prompt "..." [--ref a.jpg ...]
    查任务          python scripts/nbgen.py task <task_id>

stdout 只输出一个 JSON 结果；进度与告警全部走 stderr。
只用标准库，不需要 pip 装任何东西。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

SKILL_ROOT = os.path.dirname(HERE)

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except AttributeError:  # pragma: no cover
    pass


# --------------------------------------------------------------------------
# 迷你 YAML 读取（只支持本 skill 用到的嵌套 mapping，避免引入依赖）
# --------------------------------------------------------------------------
def _parse_scalar(raw: str):
    s = raw.strip()
    if not s:
        return ""
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        return s[1:-1]
    low = s.lower()
    if low in ("true", "false"):
        return low == "true"
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        pass
    return s


def load_config(path: str | None = None) -> dict:
    path = path or os.path.join(SKILL_ROOT, "config.yaml")
    if not os.path.isfile(path):
        raise SystemExit(f"找不到配置文件：{path}")
    root: dict = {}
    stack: list[tuple[int, dict]] = [(-1, root)]
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            stripped = line.split("#", 1)[0].rstrip()
            if not stripped.strip():
                continue
            indent = len(stripped) - len(stripped.lstrip())
            key, _, val = stripped.strip().partition(":")
            while stack and stack[-1][0] >= indent:
                stack.pop()
            parent = stack[-1][1]
            key = key.strip()
            if val.strip() == "":
                child: dict = {}
                parent[key] = child
                stack.append((indent, child))
            else:
                parent[key] = _parse_scalar(val)
    return root


def log(msg: str) -> None:
    print(f"[nbgen] {msg}", file=sys.stderr, flush=True)


def emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


# --------------------------------------------------------------------------
# 参数解析
# --------------------------------------------------------------------------
def build_provider(args, config: dict):
    from providers import get_provider  # noqa: PLC0415

    platform = args.platform or config.get("default_provider") or "xianchou"
    providers_cfg = config.get("providers") or {}
    if platform not in providers_cfg:
        raise SystemExit(f"config.yaml 里没有平台 '{platform}' 的配置")
    return get_provider(platform, providers_cfg[platform], config.get("policy") or {})


def resolve_params(provider, args, config: dict) -> dict:
    """把未指定的项用 config overrides → 平台 catalog defaults 补齐。"""
    plat_name = provider.name
    overrides = (config.get("overrides") or {}).get(plat_name) or {}
    defaults = provider.default_params()

    def pick(explicit, override_key, default_key):
        if explicit:
            return explicit
        ov = overrides.get(override_key)
        if ov:
            return ov
        return defaults.get(default_key) or ""

    params = {
        "provider_id": pick(args.model_provider, "provider_id", "provider_id"),
        "model_id": pick(args.model, "model_id", "model_id"),
        "channel": pick(args.channel, "channel", "channel"),
        "ratio": pick(args.ratio, "ratio", "ratio"),
        "resolution": pick(args.resolution, "resolution", "resolution"),
        "output_format": pick(args.format, "output_format", "output_format"),
        "number": args.number or int(defaults.get("number") or 1),
    }
    missing = [k for k in ("provider_id", "model_id") if not params[k]]
    if missing:
        raise SystemExit(f"平台没有给出以下的默认值，需要显式指定：{', '.join(missing)}")
    return params, defaults.get("_catalog") or {}


def outdir_for(args) -> str:
    if args.outdir:
        path = os.path.abspath(args.outdir)
    else:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = os.path.join(os.getcwd(), "nbgen-out", stamp)
    os.makedirs(path, exist_ok=True)
    return path


def save_image(provider, url: str, outdir: str, prefix: str, index: int, fmt: str) -> str:
    ext = os.path.splitext(url.split("?")[0])[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        ext = f".{(fmt or 'png').lower()}"
        if ext == ".jpeg":
            ext = ".jpg"
    filename = f"{prefix}_{index:02d}{ext}" if index else f"{prefix}{ext}"
    target = os.path.join(outdir, filename)
    blob = provider.download(url)
    tmp = target + ".downloading"
    with open(tmp, "wb") as fh:
        fh.write(blob)
    os.replace(tmp, target)
    return target


# --------------------------------------------------------------------------
# 子命令
# --------------------------------------------------------------------------
def cmd_describe(args, config):
    provider = build_provider(args, config)
    info = provider.describe()
    info["config_path"] = os.path.join(SKILL_ROOT, "config.yaml")
    info["policy"] = config.get("policy") or {}
    emit({"ok": True, **info})


def cmd_models(args, config):
    provider = build_provider(args, config)
    catalog = provider.list_models()
    defaults = catalog.get("defaults") or {}
    rows = []
    for model in catalog.get("models") or []:
        rows.append(
            {
                "provider_id": model.get("provider_id"),
                "provider_name": model.get("provider_name"),
                "model_id": model.get("model_id"),
                "model_name": model.get("model_name"),
                "channels": model.get("channels") or [],
                "credits": model.get("credits"),
                "ratios": model.get("ratios_image") or [],
                "resolutions": model.get("resolutions") or [],
                "formats": model.get("output_formats") or [],
                "tags": model.get("tags") or [],
                "is_default": (
                    model.get("provider_id") == defaults.get("provider_id")
                    and model.get("model_id") == defaults.get("model_id")
                ),
            }
        )
    if getattr(args, "brief", False):
        lines = []
        for m in rows:
            bits = []
            if m["is_default"]:
                bits.append("默认")
            if m["credits"]:
                bits.append(f"{m['credits']}cr")
            if m["resolutions"]:
                bits.append("/".join(m["resolutions"]))
            if m["channels"]:
                bits.append("/".join(m["channels"]))
            if m["tags"]:
                bits.append(",".join(m["tags"]))
            lines.append(f"{m['provider_id']}/{m['model_id']}" + (f"  [{'; '.join(bits)}]" if bits else ""))
        emit({"ok": True, "defaults": defaults, "count": len(rows), "brief": lines})
        return
    emit(
        {
            "ok": True,
            "project_id": catalog.get("project_id"),
            "defaults": defaults,
            "count": len(rows),
            "models": rows,
        }
    )


def cmd_upload(args, config):
    provider = build_provider(args, config)
    url = provider.upload(args.path)
    emit({"ok": True, "local_path": os.path.abspath(args.path), "url": url})


def cmd_generate(args, config):
    provider = build_provider(args, config)
    policy = config.get("policy") or {}
    params, catalog = resolve_params(provider, args, config)

    max_images = int(policy.get("max_images_per_call", 4))
    if params["number"] > max_images and not args.force:
        raise SystemExit(
            f"本次要生成 {params['number']} 张，超过单次上限 {max_images}。"
            f"先跟用户确认消耗，确认后加 --force 再跑。"
        )

    if not (args.prompt or "").strip():
        raise SystemExit("--prompt 不能为空")

    ref_urls = provider.resolve_refs(args.ref or []) if args.ref else []
    if args.ref:
        log(f"已上传 {len(ref_urls)} 张参考图")

    request = {
        "project_id": provider.project_id,
        "prompt": args.prompt.strip(),
        "provider_id": params["provider_id"],
        "model_id": params["model_id"],
        "channel": params["channel"],
        "ratio": params["ratio"],
        "resolution": params["resolution"],
        "output_format": params["output_format"],
        "number": params["number"],
    }
    # 空字符串等于"不指定"：丢掉，避免服务端把 "" 当成非法枚举值
    request = {k: v for k, v in request.items() if v not in ("", None)}
    if ref_urls:
        request["image_urls"] = ref_urls

    if args.dry_run:
        emit({"ok": True, "dry_run": True, "request": request})
        return

    log(
        f"提交：{params['provider_id']}/{params['model_id']}"
        f" · 通道 {params['channel']} · {params['ratio']} · {params['resolution']}"
        f" · {params['output_format']} · {params['number']} 张"
    )
    task = provider.submit(request)
    log(f"任务已受理：{task.task_id}")

    if args.no_wait:
        emit({"ok": True, "task_id": task.task_id, "state": "SUBMITTED", "request": request})
        return

    timeout = float(policy.get("poll_timeout_seconds", 600))
    interval = float(policy.get("poll_interval_seconds", 5))
    deadline = time.time() + timeout
    last_state = None
    while True:
        current = provider.fetch(task.task_id)
        if current.state != last_state:
            log(f"任务状态：{current.state}")
            last_state = current.state
        if current.done:
            try:
                provider.settle(current.task_id)
            except Exception as exc:  # 结算失败不影响取图
                log(f"结算失败（不影响取图）：{exc}")
            break
        if current.failed:
            raise SystemExit(
                json.dumps(
                    {"ok": False, "task_id": current.task_id, "state": current.state, "error": current.detail},
                    ensure_ascii=False,
                )
            )
        if time.time() > deadline:
            raise SystemExit(
                json.dumps(
                    {
                        "ok": False,
                        "task_id": current.task_id,
                        "state": current.state,
                        "error": f"轮询超过 {timeout:.0f}s 仍未完成；未自动重提，可用 task 子命令继续查",
                    },
                    ensure_ascii=False,
                )
            )
        time.sleep(current.poll_interval or interval)

    urls = current.image_urls or []
    if not urls:
        raise SystemExit(
            json.dumps(
                {"ok": False, "task_id": current.task_id, "error": "任务成功但没有返回任何 image_urls"},
                ensure_ascii=False,
            )
        )

    outdir = outdir_for(args)
    prefix = args.name or "img"
    images = []
    for idx, url in enumerate(urls, start=1):
        local = save_image(provider, url, outdir, prefix, idx, params["output_format"])
        log(f"已保存 {local}")
        images.append({"url": url, "path": local})

    emit(
        {
            "ok": True,
            "task_id": current.task_id,
            "provider": provider.name,
            "model": f"{params['provider_id']}/{params['model_id']}",
            "params": params,
            "outdir": outdir,
            "images": images,
        }
    )


def cmd_task(args, config):
    provider = build_provider(args, config)
    task = provider.fetch(args.task_id)
    emit(
        {
            "ok": True,
            "task_id": task.task_id,
            "state": task.state,
            "detail": task.detail,
            "image_urls": task.image_urls,
        }
    )


# --------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nbgen", description="nb-image-gen 统一入口")
    parser.add_argument("--platform", help="平台名，默认取 config.yaml 的 default_provider")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("describe", help="描述当前平台能力与必填字段")

    p_models = sub.add_parser("models", help="列出可用的图像模型与平台默认值")
    p_models.add_argument("--brief", action="store_true", help="每个模型压成一行，省 token")

    p_upload = sub.add_parser("upload", help="上传本地素材换取公网 URL")
    p_upload.add_argument("path")

    p_gen = sub.add_parser("generate", help="生成图片（上传→提交→轮询→结算→下载）")
    p_gen.add_argument("--prompt", required=True)
    p_gen.add_argument("--ref", action="append", default=[], help="参考图，本地路径或 URL，可重复")
    p_gen.add_argument("--ratio", help="比例，连字符写法如 9-16 / 16-9 / 1-1")
    p_gen.add_argument("--resolution", help="如 1K / 2K / 4K")
    p_gen.add_argument("--format", help="输出格式，如 png / jpg")
    p_gen.add_argument("--number", type=int, help="张数")
    p_gen.add_argument("--model-provider", help="模型的 provider_id，如 gemini")
    p_gen.add_argument("--model", help="model_id，如 nano-banana-2.1")
    p_gen.add_argument("--channel", help="生成通道，如 economy")
    p_gen.add_argument("--outdir", help="产物目录，默认 ./nbgen-out/<时间戳>")
    p_gen.add_argument("--name", help="文件名前缀，默认 img")
    p_gen.add_argument("--dry-run", action="store_true", help="只打印最终请求体，不消耗额度")
    p_gen.add_argument("--no-wait", action="store_true", help="只提交不等待")
    p_gen.add_argument("--force", action="store_true", help="张数超过上限时的显式放行")

    p_task = sub.add_parser("task", help="查询任务状态")
    p_task.add_argument("task_id")

    args = parser.parse_args(argv)
    config = load_config(getattr(args, "config", None))

    handlers = {
        "describe": cmd_describe,
        "models": cmd_models,
        "upload": cmd_upload,
        "generate": cmd_generate,
        "task": cmd_task,
    }
    try:
        handlers[args.command](args, config)
    except SystemExit:
        raise
    except Exception as exc:  # 统一成 JSON 失败体，方便调用方解析
        emit({"ok": False, "error": str(exc), "error_type": type(exc).__name__})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
