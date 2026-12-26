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
    required_check = [k for k in ("provider_id", "model_id") if k in provider.required_fields]
    missing = [k for k in required_check if not params[k]]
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


def save_image(provider, item: str, outdir: str, prefix: str, index: int, fmt: str) -> str:
    ext = os.path.splitext(item.split("?")[0])[1].lower() if "://" in item else ""
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        ext = f".{(fmt or 'png').lower()}"
        if ext == ".jpeg":
            ext = ".jpg"
    filename = f"{prefix}_{index:02d}{ext}" if index else f"{prefix}{ext}"
    target = os.path.join(outdir, filename)
    return provider.download_to(item, target)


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
    if getattr(args, "canvas", None):
        provider.project_id = args.canvas

    # 续跑已报价草稿节点（不重复创建节点）
    if getattr(args, "node_id", None):
        params = {
            "provider_id": provider.name,
            "model_id": args.model or "",
            "output_format": args.format or "png",
        }
        task = provider.run_quoted(
            args.node_id,
            credit_ceiling=args.credit_ceiling,
            project_id=getattr(args, "canvas", "") or "",
        )
        if task.needs_approval:
            emit(
                {
                    "ok": False,
                    "state": "NEED_APPROVAL",
                    "provider": provider.name,
                    "node_id": task.node_id,
                    "project_id": task.project_id,
                    "web_url": task.web_url,
                    "max_credits": task.max_credits,
                    "available_credits": task.available_credits,
                    "error": task.detail,
                    "approval": task.approval,
                }
            )
            raise SystemExit(10)
    else:
        params, _ = resolve_params(provider, args, config)

        max_images = int(policy.get("max_images_per_call", 4))
        if params["number"] > max_images and not args.force:
            raise SystemExit(
                f"本次要生成 {params['number']} 张，超过单次上限 {max_images}。"
                f"先跟用户确认消耗，确认后加 --force 再跑。"
            )

        if not (args.prompt or "").strip():
            raise SystemExit("--prompt 不能为空")

        if args.dry_run:
            disp_ratio = params["ratio"]
            if provider.name == "jimeng" and "-" in disp_ratio and ":" not in disp_ratio:
                disp_ratio = disp_ratio.replace("-", ":", 1)
            request = {
                "project_id": getattr(args, "canvas", "") or provider.project_id or "<auto>",
                "prompt": args.prompt.strip(),
                "provider_id": params["provider_id"],
                "model_id": params["model_id"],
                "channel": params["channel"],
                "ratio": disp_ratio,
                "resolution": params["resolution"],
                "output_format": params["output_format"],
                "number": params["number"],
                "refs": list(args.ref or []),
            }
            request = {k: v for k, v in request.items() if v not in ("", None, [])}
            emit({"ok": True, "dry_run": True, "provider": provider.name, "request": request})
            return

        ref_urls = provider.resolve_refs(args.ref or []) if args.ref else []
        if args.ref:
            log(f"已上传 {len(ref_urls)} 张参考图")

        request = {
            "project_id": getattr(args, "canvas", "") or provider.project_id,
            "prompt": args.prompt.strip(),
            "provider_id": params["provider_id"],
            "model_id": params["model_id"],
            "channel": params["channel"],
            "ratio": params["ratio"],
            "resolution": params["resolution"],
            "output_format": params["output_format"],
            "number": params["number"],
        }
        if getattr(args, "credit_ceiling", None) is not None:
            request["credit_ceiling"] = args.credit_ceiling
        if getattr(args, "name", None):
            request["title"] = args.name
        # 空字符串等于"不指定"：丢掉，避免服务端把 "" 当成非法枚举值
        request = {k: v for k, v in request.items() if v not in ("", None)}
        if ref_urls:
            request["image_urls"] = ref_urls

        # 仅报价模式（0 扣费，返回精确消耗积分与续跑 node_id）
        if getattr(args, "quote", False):
            q = provider.quote(request)
            emit({"ok": True, "quoted": True, "params": params, **q})
            return

        ch_desc = f" · 通道 {params['channel']}" if params.get("channel") else ""
        log(
            f"提交：{params['provider_id']}/{params['model_id']}"
            f"{ch_desc} · {params['ratio']} · {params['resolution']}"
            f" · {params['output_format']} · {params['number']} 张"
        )
        task = provider.submit(request)
        if task.needs_approval:
            emit(
                {
                    "ok": False,
                    "state": "NEED_APPROVAL",
                    "provider": provider.name,
                    "node_id": task.node_id,
                    "project_id": task.project_id,
                    "web_url": task.web_url,
                    "max_credits": task.max_credits,
                    "available_credits": task.available_credits,
                    "error": task.detail,
                    "approval": task.approval,
                }
            )
            raise SystemExit(10)

    log(f"任务已受理：{task.task_id}")

    if args.no_wait:
        out = {"ok": True, "task_id": task.task_id, "state": "SUBMITTED", "provider": provider.name}
        if task.node_id:
            out["node_id"] = task.node_id
        if task.web_url:
            out["web_url"] = task.web_url
        if task.max_credits is not None:
            out["max_credits"] = task.max_credits
        emit(out)
        return

    timeout = float(policy.get("poll_timeout_seconds", 600))
    interval = float(policy.get("poll_interval_seconds", 5))
    current = provider.wait(task, timeout=timeout, interval=interval, log_fn=log)

    if current.done:
        try:
            provider.settle(current.task_id)
        except Exception as exc:  # 结算失败不影响取图
            log(f"结算失败（不影响取图）：{exc}")
    elif current.needs_approval:
        emit(
            {
                "ok": False,
                "state": "NEED_APPROVAL",
                "provider": provider.name,
                "task_id": current.task_id,
                "node_id": current.node_id,
                "project_id": current.project_id,
                "web_url": current.web_url,
                "max_credits": current.max_credits,
                "error": current.detail,
                "approval": current.approval,
            }
        )
        raise SystemExit(10)
    else:
        raise SystemExit(
            json.dumps(
                {
                    "ok": False,
                    "task_id": current.task_id,
                    "state": current.state,
                    "error": current.detail,
                },
                ensure_ascii=False,
            )
        )

    urls = current.image_urls or []
    if not urls:
        raise SystemExit(
            json.dumps(
                {"ok": False, "task_id": current.task_id, "error": "任务成功但没有返回任何产物"},
                ensure_ascii=False,
            )
        )

    outdir = outdir_for(args)
    prefix = args.name or "img"
    images = []
    for idx, url in enumerate(urls, start=1):
        local = save_image(provider, url, outdir, prefix, idx, params.get("output_format") or "png")
        log(f"已保存 {local}")
        entry = {"path": local}
        if "://" in url:
            entry["url"] = url
        else:
            entry["resource_id"] = url
        images.append(entry)

    result = {
        "ok": True,
        "task_id": current.task_id,
        "provider": provider.name,
        "model": f"{params['provider_id']}/{params['model_id']}",
        "params": params,
        "outdir": outdir,
        "images": images,
    }
    if current.node_id:
        result["node_id"] = current.node_id
    if current.web_url:
        result["web_url"] = current.web_url
    if current.max_credits is not None:
        result["max_credits"] = current.max_credits
    if current.available_credits is not None:
        result["available_credits"] = current.available_credits
    emit(result)


def cmd_task(args, config):
    provider = build_provider(args, config)
    if getattr(args, "canvas", None):
        provider.project_id = args.canvas
    task = provider.fetch(args.task_id)
    out = {
        "ok": True,
        "provider": provider.name,
        "task_id": task.task_id,
        "state": task.state,
        "detail": task.detail,
        "image_urls": task.image_urls,
    }
    if task.web_url:
        out["web_url"] = task.web_url
    emit(out)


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

    p_gen = sub.add_parser("generate", help="生成图片（上传→提交→等待→下载；即梦支持 --quote 先看积分）")
    p_gen.add_argument("--prompt", default="", help="提示词（续跑 --node-id 时可省略）")
    p_gen.add_argument("--ref", action="append", default=[], help="参考图，本地路径或 URL，可重复")
    p_gen.add_argument("--ratio", help="比例，兼容 9-16 与 9:16")
    p_gen.add_argument("--resolution", help="如 1K / 2K / 4K")
    p_gen.add_argument("--format", help="输出格式，如 png / jpg")
    p_gen.add_argument("--number", type=int, help="张数")
    p_gen.add_argument("--model-provider", help="模型的 provider_id（献丑需要，即梦可省略）")
    p_gen.add_argument("--model", help="model_id，如 nano-banana-2.1 / seedream_5.0_pro")
    p_gen.add_argument("--channel", help="生成通道（献丑用，如 official / economy）")
    p_gen.add_argument("--outdir", help="产物目录，默认 ./nbgen-out/<时间戳>")
    p_gen.add_argument("--name", help="文件名前缀，默认 img")
    p_gen.add_argument("--canvas", help="即梦专用：临时指定画布 ID")
    p_gen.add_argument("--quote", action="store_true", help="即梦专用：生成前精准报价（0 扣费，返回消耗积分与 node_id）")
    p_gen.add_argument("--node-id", help="即梦专用：续跑已报价的草稿 node_id，不重复创建")
    p_gen.add_argument("--credit-ceiling", type=int, help="即梦专用：本次允许消耗的最大积分上限")
    p_gen.add_argument("--dry-run", action="store_true", help="只打印最终请求体，不上传也不消耗额度")
    p_gen.add_argument("--no-wait", action="store_true", help="只提交不等待")
    p_gen.add_argument("--force", action="store_true", help="张数超过上限时的显式放行")

    p_task = sub.add_parser("task", help="查询任务状态")
    p_task.add_argument("task_id")
    p_task.add_argument("--canvas", help="即梦专用：指定画布 ID")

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
