"""即梦（Dreamina / Jimeng）官方 CLI 平台适配器。

底层调用本机已安装的 `dreamina-canvas` 官方二进制（--format json --non-interactive）：
- 零第三方 Python 依赖（纯标准库 subprocess + json）
- 专用画布隔离（不调用 --use，绝不修改用户当前绑定的业务画布）
- 支持生成前权威报价（node create draft -> node quote，0 扣费）
- 严格遵守官方积分闸门（退出码 10）与登录过期熔断（退出码 11）
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from typing import Any

from .base import Provider, ProviderError, Task

SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_CANVAS_CACHE = os.path.join(SKILL_ROOT, ".jimeng_canvas.json")

_SUCCESS_STATES = {"SUCCESS", "SUCCEEDED", "COMPLETED", "DONE"}
_FAILED_STATES = {"FAILURE", "FAILED", "ERROR", "REVOKED", "CANCELED", "CANCELLED", "EXPIRED", "REJECTED"}


def normalize_ratio(ratio: str) -> str:
    """兼容献丑连字符写法（9-16）与即梦冒号写法（9:16）。"""
    s = (ratio or "").strip()
    if not s:
        return ""
    if "-" in s and ":" not in s:
        return s.replace("-", ":", 1)
    return s


def normalize_resolution(res: str) -> str:
    s = (res or "").strip()
    if not s:
        return ""
    return s.upper()


def _extract_json(stdout: str) -> dict[str, Any]:
    text = (stdout or "").strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    return {}


def _format_error(payload: dict[str, Any], stderr: str, code: int) -> str:
    err = payload.get("error") or {}
    parts: list[str] = []
    if isinstance(err, dict):
        msg = err.get("message")
        if msg:
            parts.append(str(msg))
        for diag in err.get("diagnostics") or []:
            if isinstance(diag, dict) and diag.get("detail"):
                parts.append(str(diag["detail"]))
    if not parts and stderr.strip():
        parts.append(stderr.strip()[:500])
    if not parts:
        parts.append(f"dreamina-canvas 退出码 {code}")
    return "；".join(parts)


class JimengProvider(Provider):
    name = "jimeng"

    required_fields = (
        "prompt", "model_id", "ratio", "resolution", "number",
    )

    def __init__(self, provider_config: dict[str, Any], policy: dict[str, Any] | None = None):
        super().__init__(provider_config, policy)
        self.cli_path = str(self.cfg.get("cli_path") or "dreamina-canvas")
        self.profile = str(self.cfg.get("profile") or "").strip()
        self.region = str(self.cfg.get("region") or "").strip()
        self.canvas_name = str(self.cfg.get("canvas_name") or "nb-image-gen 出图库").strip()
        self.default_model = str(self.cfg.get("default_model") or "seedream_5.0_pro").strip()
        self.default_ratio = normalize_ratio(str(self.cfg.get("default_ratio") or "1:1"))
        self.default_resolution = normalize_resolution(str(self.cfg.get("default_resolution") or "2K"))
        raw_ceiling = self.cfg.get("credit_ceiling")
        self.default_credit_ceiling: int | None = (
            int(raw_ceiling) if raw_ceiling not in ("", None, 0) else None
        )
        self.project_id = str(self.cfg.get("project_id") or "").strip()
        self.web_url = str(self.cfg.get("web_url") or "").strip()
        self._canvas_cache_path = str(self.cfg.get("canvas_cache_path") or DEFAULT_CANVAS_CACHE)

        self._upload_cache: dict[str, str] = {}
        self._lock = threading.Lock()

        if not self.project_id:
            self._load_cached_canvas()

    def _check_cli(self) -> None:
        if not (os.path.isfile(self.cli_path) or shutil.which(self.cli_path)):
            raise ProviderError(
                f"未找到即梦 CLI（{self.cli_path}），请先安装 dreamina-canvas 或在 config.yaml 指定 cli_path"
            )

    def _run_cli(
        self,
        sub_args: list[str],
        *,
        timeout: float = 120.0,
        allow_codes: tuple[int, ...] = (0,),
    ) -> tuple[int, dict[str, Any], str]:
        self._check_cli()
        cmd = [self.cli_path, *sub_args, "--format", "json", "--non-interactive"]
        if self.profile:
            cmd.extend(["--profile", self.profile])
        if self.region:
            cmd.extend(["--region", self.region])

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            raise ProviderError(f"调用即梦 CLI 超时（>{timeout:.0f}s）：{' '.join(sub_args[:3])}", transient=True) from None
        except OSError as exc:
            raise ProviderError(f"无法启动即梦 CLI：{exc}") from None

        payload = _extract_json(proc.stdout)
        if proc.returncode == 11:
            raise ProviderError(
                "即梦登录态缺失或已过期，请先运行 `dreamina-canvas auth login` 完成授权后再试。",
                status=11,
                transient=False,
            )
        if proc.returncode not in allow_codes:
            msg = _format_error(payload, proc.stderr, proc.returncode)
            raise ProviderError(msg, status=proc.returncode, transient=(proc.returncode == 20))
        return proc.returncode, payload, proc.stderr

    # ---- 专用画布隔离 ----------------------------------------------------
    def _load_cached_canvas(self) -> None:
        if not os.path.isfile(self._canvas_cache_path):
            return
        try:
            with open(self._canvas_cache_path, "r", encoding="utf-8") as fh:
                cached = json.load(fh)
            if isinstance(cached, dict) and cached.get("project_id"):
                self.project_id = str(cached["project_id"]).strip()
                self.web_url = str(cached.get("web_url") or "").strip()
        except Exception:
            pass

    def _save_cached_canvas(self, project_id: str, web_url: str) -> None:
        try:
            os.makedirs(os.path.dirname(self._canvas_cache_path), exist_ok=True)
            with open(self._canvas_cache_path, "w", encoding="utf-8") as fh:
                json.dump(
                    {"project_id": project_id, "web_url": web_url, "name": self.canvas_name},
                    fh,
                    ensure_ascii=False,
                    indent=2,
                )
        except OSError:
            pass

    def ensure_canvas(self, override_project_id: str = "") -> tuple[str, str]:
        """获取专用画布 ID；首次使用时自动新建，且绝不加 --use，不干扰用户当前绑定画布。"""
        if override_project_id:
            return override_project_id, f"https://jimeng.jianying.com/ai-tool/ai-canvas/{override_project_id}"
        with self._lock:
            if self.project_id:
                url = self.web_url or f"https://jimeng.jianying.com/ai-tool/ai-canvas/{self.project_id}"
                return self.project_id, url
            _, payload, _ = self._run_cli(["canvas", "create", self.canvas_name])
            proj = (payload.get("data") or {}).get("project") or {}
            pid = str(proj.get("projectId") or "").strip()
            web_url = str(proj.get("webUrl") or "").strip()
            if not pid:
                raise ProviderError("自动创建即梦专用画布失败：未返回 projectId")
            self.project_id = pid
            self.web_url = web_url or f"https://jimeng.jianying.com/ai-tool/ai-canvas/{pid}"
            self._save_cached_canvas(self.project_id, self.web_url)
            return self.project_id, self.web_url

    def account_info(self) -> dict[str, Any]:
        _, payload, _ = self._run_cli(["auth", "account"])
        return payload.get("data") or {}

    def available_credits(self) -> int | None:
        try:
            info = self.account_info()
            raw = info.get("availableCredits") or (info.get("credits") or {}).get("available")
            return int(raw) if raw not in (None, "") else None
        except Exception:
            return None

    # ---- 能力声明 -------------------------------------------------------
    def describe(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "cli_path": self.cli_path,
            "project_id": self.project_id or "(首次使用时自动创建专用画布)",
            "web_url": self.web_url,
            "supports": [
                "text-to-image (t2i)",
                "image-to-image (i2i, via resource upload)",
                "pre-generation quote (--quote, 0 credits)",
                "credit ceiling gate (--credit-ceiling)",
                "resume quoted node (--node-id)",
            ],
            "required_fields": list(self.required_fields),
        }

    def list_models(self) -> dict[str, Any]:
        _, payload, _ = self._run_cli(["model", "ls", "--type", "image"])
        items = (payload.get("data") or {}).get("items") or []
        models: list[dict[str, Any]] = []
        for item in items:
            modes = item.get("modes") or []
            ratios: list[str] = []
            resolutions: list[str] = []
            tags: list[str] = []
            for md in modes:
                mname = md.get("name") or ""
                ref_max = ((md.get("references") or {}).get("max")) or 0
                if mname:
                    tags.append(f"{mname}(ref<={ref_max})" if ref_max else mname)
                for fl in md.get("flags") or []:
                    if fl.get("flag") == "--ratio" and not ratios:
                        ratios = list(fl.get("values") or [])
                    if fl.get("flag") == "--resolution" and not resolutions:
                        resolutions = list(fl.get("values") or [])
            models.append(
                {
                    "provider_id": "jimeng",
                    "provider_name": "即梦",
                    "model_id": item.get("model") or "",
                    "model_name": item.get("displayName") or item.get("model") or "",
                    "channels": [],
                    "credits": None,
                    "ratios_image": ratios,
                    "resolutions": resolutions,
                    "output_formats": ["png"],
                    "tags": tags,
                }
            )
        return {
            "project_id": self.project_id,
            "defaults": {
                "provider_id": "jimeng",
                "model_id": self.default_model,
                "ratio": self.default_ratio,
                "resolution": self.default_resolution,
                "output_format": "png",
                "number": 1,
            },
            "models": models,
        }

    def default_params(self) -> dict[str, Any]:
        return {
            "provider_id": "jimeng",
            "model_id": self.default_model,
            "channel": "",
            "ratio": self.default_ratio,
            "resolution": self.default_resolution,
            "output_format": "png",
            "number": 1,
            "_catalog": {},
        }

    # ---- 上传 -----------------------------------------------------------
    def upload(self, local_path: str, *, project_id: str = "") -> str:
        pid, _ = self.ensure_canvas(project_id)
        if local_path.lower().startswith(("http://", "https://")):
            stamp = f"{pid}|url|{local_path}"
            with self._lock:
                if stamp in self._upload_cache:
                    return self._upload_cache[stamp]
            _, payload, _ = self._run_cli(
                ["resource", "upload", "--source-url", local_path, "--project-id", pid],
                timeout=180.0,
            )
        else:
            path = os.path.abspath(local_path)
            if not os.path.isfile(path):
                raise ProviderError(f"素材不存在：{path}")
            stamp = f"{pid}|{path}|{os.path.getsize(path)}|{int(os.path.getmtime(path))}"
            with self._lock:
                if stamp in self._upload_cache:
                    return self._upload_cache[stamp]
            _, payload, _ = self._run_cli(
                ["resource", "upload", "--file", path, "--project-id", pid],
                timeout=180.0,
            )

        res_id = str((payload.get("data") or {}).get("resourceId") or "").strip()
        if not res_id:
            raise ProviderError("即梦上传参考图失败：未返回 resourceId")
        ref_token = f"res:{res_id}"
        with self._lock:
            self._upload_cache[stamp] = ref_token
        return ref_token

    def resolve_refs(self, refs: list[str], *, project_id: str = "") -> list[str]:
        out: list[str] = []
        for ref in refs:
            if ref.startswith(("res:", "node:")):
                out.append(ref)
            else:
                out.append(self.upload(ref, project_id=project_id))
        return out

    # ---- 草稿创建 + 权威报价（0 扣费） -----------------------------------
    def _create_draft_node(self, params: dict[str, Any]) -> tuple[str, str, str]:
        pid, web_url = self.ensure_canvas(str(params.get("project_id") or ""))
        refs = list(params.get("image_urls") or [])
        mode = "i2i" if refs else "t2i"
        model_id = str(params.get("model_id") or self.default_model).strip()
        ratio = normalize_ratio(str(params.get("ratio") or self.default_ratio))
        resolution = normalize_resolution(str(params.get("resolution") or self.default_resolution))
        count = int(params.get("number") or 1)
        prompt = str(params.get("prompt") or "").strip()
        title = str(params.get("title") or "").strip() or prompt[:24]

        args = [
            "node", "create", "image",
            "--project-id", pid,
            "--mode", mode,
            "--model", model_id,
            "--ratio", ratio,
            "--resolution", resolution,
            "--count", str(count),
            "--prompt", prompt,
            "--title", title,
        ]
        for ref in refs:
            args.extend(["--ref", ref])

        _, payload, _ = self._run_cli(args, timeout=120.0)
        node = (payload.get("data") or {}).get("node") or {}
        node_id = str(node.get("nodeId") or "").strip()
        if not node_id:
            raise ProviderError("创建即梦图片节点草稿失败：未返回 nodeId")
        return node_id, pid, web_url

    def _quote_node(self, project_id: str, node_id: str) -> dict[str, Any]:
        _, payload, _ = self._run_cli(
            ["node", "quote", "--project-id", project_id, "--node-id", node_id],
            timeout=60.0,
        )
        data = payload.get("data") or {}
        items = data.get("items") or []
        for item in items:
            if isinstance(item, dict) and item.get("error"):
                err = item["error"]
                detail = "; ".join(
                    str(d.get("detail")) for d in (err.get("diagnostics") or []) if isinstance(d, dict) and d.get("detail")
                )
                msg = err.get("message") or "节点报价失败"
                raise ProviderError(f"{msg}（{detail}）" if detail else str(msg))
        return data

    def quote(self, params: dict[str, Any]) -> dict[str, Any]:
        node_id, pid, web_url = self._create_draft_node(params)
        qdata = self._quote_node(pid, node_id)
        avail = self.available_credits()
        total = qdata.get("totalMaxCredits")
        return {
            "provider": self.name,
            "project_id": pid,
            "web_url": web_url,
            "node_id": node_id,
            "max_credits": int(total) if total is not None else None,
            "available_credits": avail,
            "confirmation_required": bool(qdata.get("confirmationRequired")),
            "confirmable": bool(qdata.get("confirmable", True)),
            "items": qdata.get("items") or [],
        }

    # ---- 运行节点（严格遵守积分闸门） ------------------------------------
    def run_quoted(
        self,
        node_id: str,
        *,
        credit_ceiling: int | None = None,
        project_id: str = "",
    ) -> Task:
        pid, web_url = self.ensure_canvas(project_id)
        qdata = self._quote_node(pid, node_id)
        avail = self.available_credits()
        raw_total = qdata.get("totalMaxCredits")
        max_credits = int(raw_total) if raw_total is not None else None
        confirm_required = bool(qdata.get("confirmationRequired"))
        eff_ceiling = credit_ceiling if credit_ceiling is not None else self.default_credit_ceiling

        if max_credits is not None:
            bal_str = f"（当前可用余额 {avail} 积分）" if avail is not None else ""
            print(
                f"[nbgen:jimeng] 权威报价：本次最多消耗 {max_credits} 积分{bal_str}",
                file=sys.stderr,
                flush=True,
            )

        # 显式上限检查：超限立即暂停，绝不扣费
        if eff_ceiling is not None and max_credits is not None and max_credits > eff_ceiling:
            return Task(
                task_id="",
                state="NEED_APPROVAL",
                detail=f"本次最多消耗 {max_credits} 积分，超过设定上限 {eff_ceiling}；节点已保存未扣费。",
                node_id=node_id,
                project_id=pid,
                web_url=web_url,
                max_credits=max_credits,
                available_credits=avail,
                approval={
                    "reason": "exceeds_credit_ceiling",
                    "required_ceiling": max_credits,
                    "provided_ceiling": eff_ceiling,
                    "node_id": node_id,
                    "project_id": pid,
                },
            )

        # 服务端要求确认且未提供批准上限时，暂停并汇报精确积分
        if confirm_required and eff_ceiling is None:
            return Task(
                task_id="",
                state="NEED_APPROVAL",
                detail=f"即梦要求确认积分消耗（本次最多 {max_credits} 积分）；节点已保存未扣费。",
                node_id=node_id,
                project_id=pid,
                web_url=web_url,
                max_credits=max_credits,
                available_credits=avail,
                approval={
                    "reason": "confirmation_required",
                    "required_ceiling": max_credits,
                    "node_id": node_id,
                    "project_id": pid,
                },
            )

        credit_token = ""
        if confirm_required or eff_ceiling is not None:
            ceiling_to_confirm = eff_ceiling if eff_ceiling is not None else max_credits
            if ceiling_to_confirm is None:
                return Task(
                    task_id="",
                    state="NEED_APPROVAL",
                    detail="服务端未返回明确报价，需要人工确认本次积分上限。",
                    node_id=node_id,
                    project_id=pid,
                    web_url=web_url,
                    max_credits=max_credits,
                    available_credits=avail,
                    approval={"reason": "occupancy_unknown", "node_id": node_id, "project_id": pid},
                )
            _, cpayload, _ = self._run_cli(
                [
                    "node", "confirm",
                    "--project-id", pid,
                    "--node-id", node_id,
                    "--credit-ceiling", str(ceiling_to_confirm),
                ],
                timeout=60.0,
            )
            credit_token = str((cpayload.get("data") or {}).get("creditConfirmationToken") or "").strip()

        run_args = ["node", "run", "--project-id", pid, "--node-id", node_id]
        if credit_token:
            run_args.extend(["--credit-token", credit_token])

        code, rpayload, rstderr = self._run_cli(run_args, timeout=120.0, allow_codes=(0, 10))
        if code == 10:
            cc = rpayload.get("creditConfirmation") or {}
            req_ceil = cc.get("minimumCreditCeiling") or max_credits
            return Task(
                task_id="",
                state="NEED_APPROVAL",
                detail=f"服务端要求确认积分消耗（最低上限 {req_ceil} 积分）；节点已保存未扣费。",
                node_id=node_id,
                project_id=pid,
                web_url=web_url,
                max_credits=int(req_ceil) if req_ceil is not None else max_credits,
                available_credits=avail,
                approval={
                    "reason": cc.get("reason") or "unconfirmed",
                    "required_ceiling": req_ceil,
                    "node_id": node_id,
                    "project_id": pid,
                },
            )

        items = (rpayload.get("data") or {}).get("items") or []
        first = items[0] if items else {}
        if first.get("error"):
            err = first["error"]
            raise ProviderError(str(err.get("message") or "提交运行失败"))
        submit_id = str(first.get("submitId") or "").strip()
        if not submit_id:
            raise ProviderError(f"即梦 node run 未返回 submitId：{rstderr[:300]}")

        return Task(
            task_id=submit_id,
            state="SUBMITTED",
            detail="",
            node_id=node_id,
            project_id=pid,
            web_url=web_url,
            max_credits=max_credits,
            available_credits=avail,
        )

    def submit(self, params: dict[str, Any]) -> Task:
        node_id, pid, _ = self._create_draft_node(params)
        ceiling = params.get("credit_ceiling")
        ceiling_int = int(ceiling) if ceiling not in (None, "") else None
        return self.run_quoted(node_id, credit_ceiling=ceiling_int, project_id=pid)

    # ---- 等待 / 查询 -----------------------------------------------------
    def _parse_operation(self, submit_id: str, payload: dict[str, Any], project_id: str, web_url: str = "") -> Task:
        data = payload.get("data") or {}
        raw_state = str(data.get("state") or "PENDING").upper()
        resources = data.get("resources") or []

        if data.get("awaitingConfirmation"):
            ac = data["awaitingConfirmation"]
            return Task(
                task_id=submit_id,
                state="NEED_APPROVAL",
                detail=f"任务等待积分确认（最多 {ac.get('totalMaxCredits')} 积分）",
                node_id=str(ac.get("nodeId") or ""),
                project_id=project_id,
                web_url=web_url,
                max_credits=ac.get("totalMaxCredits"),
                approval=ac,
            )

        ok_res: list[str] = []
        fail_msgs: list[str] = []
        for res in resources:
            if not isinstance(res, dict):
                continue
            rstate = str(res.get("state") or "").upper()
            rid = str(res.get("resourceId") or "").strip()
            if rstate in _FAILED_STATES:
                diag_txt = "; ".join(
                    str(d.get("detail")) for d in (res.get("diagnostics") or []) if isinstance(d, dict) and d.get("detail")
                )
                fail_msgs.append(diag_txt or str(res.get("message") or f"资源状态 {rstate}"))
            elif rid and (rstate in _SUCCESS_STATES or raw_state in _SUCCESS_STATES):
                ok_res.append(rid)

        sub_err = data.get("submissionError") or {}
        if isinstance(sub_err, dict) and sub_err.get("message"):
            diag_txt = "; ".join(
                str(d.get("detail")) for d in (sub_err.get("diagnostics") or []) if isinstance(d, dict) and d.get("detail")
            )
            fail_msgs.append(f"{sub_err['message']}（{diag_txt}）" if diag_txt else str(sub_err["message"]))

        if raw_state in _SUCCESS_STATES and ok_res:
            state = "SUCCESS"
        elif raw_state in _FAILED_STATES or (raw_state in _SUCCESS_STATES and not ok_res):
            state = "FAILURE"
        else:
            state = raw_state

        return Task(
            task_id=submit_id,
            state=state,
            detail="；".join(fail_msgs),
            image_urls=ok_res,  # 存 resourceId 供 download_to 消费
            project_id=project_id,
            web_url=web_url,
        )

    def fetch(self, task_id: str, *, project_id: str = "") -> Task:
        pid, web_url = self.ensure_canvas(project_id)
        _, payload, _ = self._run_cli(
            ["operation", "status", task_id, "--project-id", pid],
            timeout=60.0,
            allow_codes=(0, 20),
        )
        return self._parse_operation(task_id, payload, pid, web_url)

    def wait(
        self,
        task: Task,
        *,
        timeout: float = 600.0,
        interval: float = 5.0,
        log_fn=None,
    ) -> Task:
        pid = task.project_id or self.project_id
        if not pid:
            pid, _ = self.ensure_canvas()
        web_url = task.web_url or self.web_url or f"https://jimeng.jianying.com/ai-tool/ai-canvas/{pid}"
        if log_fn:
            log_fn(f"等待即梦生成完成（submitId={task.task_id}，最长 {int(timeout)}s）")
        wait_args = [
            "operation", "wait", task.task_id,
            "--project-id", pid,
            "--timeout", f"{int(timeout)}s",
            "--interval", f"{max(2, int(interval))}s",
        ]
        code, payload, _ = self._run_cli(wait_args, timeout=timeout + 30.0, allow_codes=(0, 20))
        parsed = self._parse_operation(task.task_id, payload, pid, web_url)
        parsed.node_id = task.node_id or parsed.node_id
        parsed.max_credits = task.max_credits if task.max_credits is not None else parsed.max_credits
        parsed.available_credits = task.available_credits
        if code == 20 and not parsed.done and not parsed.failed:
            parsed.state = "TIMEOUT"
            parsed.detail = parsed.detail or f"等待超过 {int(timeout)}s 仍未完成；可用 task 子命令继续查"
        return parsed

    # ---- 下载原图 -------------------------------------------------------
    def download_to(self, item: str, dst_path: str, *, project_id: str = "") -> str:
        pid = project_id or self.project_id
        if not pid:
            pid, _ = self.ensure_canvas()
        target = os.path.abspath(dst_path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        tmp = target + ".downloading"
        try:
            self._run_cli(
                ["resource", "download", item, "--project-id", pid, "--output", tmp],
                timeout=300.0,
            )
            os.replace(tmp, target)
            return target
        except Exception:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            raise

    def download(self, url: str) -> bytes:
        raise ProviderError("JimengProvider 请使用 download_to(resource_id, dst_path) 下载产物")
