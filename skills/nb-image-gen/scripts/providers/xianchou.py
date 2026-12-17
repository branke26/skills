"""献丑（Xianchou）平台适配器。

契约来源：官方 `@xianchou/cli@0.1.3` 的 dist 源码，不是网页文档。
端点：
    GET  /api/cli/models/image?project_id=...
    POST /api/cli/images/generate
    GET  /api/cli/tasks/{task_id}
    POST /api/cli/tasks/{task_id}/settle
    POST /api/cli/upload          (multipart, 字段名 file)
鉴权：Authorization: Bearer <access_key>

只用标准库（urllib），不依赖 httpx / requests。
"""
from __future__ import annotations

import json
import mimetypes
import os
import random
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any

from .base import Provider, ProviderError, Task

# 表示"平台忙，等会儿再来"的错误特征（中英混合，命中即视为可重试）
_TRANSIENT_KEYWORDS = (
    "queue", "busy", "concurren", "too many", "rate limit", "limit",
    "队列", "繁忙", "并发", "已满", "限额", "频繁", "稍后",
)
_TRANSIENT_STATUS = {408, 425, 429, 500, 502, 503, 504}


def _is_transient(message: str, status: int) -> bool:
    if status in _TRANSIENT_STATUS:
        return True
    low = (message or "").lower()
    return any(k in low for k in _TRANSIENT_KEYWORDS)


class XianchouProvider(Provider):
    name = "xianchou"

    #: 献丑跑一次图片生成必须确定的七项
    required_fields = (
        "prompt", "image_urls", "ratio", "resolution", "number",
        "provider_id", "model_id", "channel",
    )

    def __init__(self, provider_config: dict[str, Any], policy: dict[str, Any] | None = None):
        super().__init__(provider_config, policy)
        self.api_url = str(self.cfg.get("api_url") or "").rstrip("/")
        self.access_key = str(self.cfg.get("access_key") or "")
        self.project_id = str(self.cfg.get("project_id") or "")
        if not self.api_url or not self.access_key or not self.project_id:
            raise SystemExit(
                "config.yaml 里 xianchou 的 api_url / access_key / project_id 必须有值。"
            )
        self._upload_cache: dict[str, str] = {}

    # ---- 底层 HTTP ------------------------------------------------------
    def _request(
        self,
        pathname: str,
        method: str = "GET",
        body: dict[str, Any] | None = None,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        url = f"{self.api_url}{pathname}"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.access_key}")
        if body is not None:
            req.add_header("Content-Type", "application/json")

        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            payload: dict[str, Any] = {}
            try:
                payload = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                payload = {"message": raw[:500]}
            msg = payload.get("message") or payload.get("detail") or f"HTTP {exc.code} {exc.reason}"
            raise ProviderError(str(msg), status=exc.code, transient=_is_transient(str(msg), exc.code)) from None
        except urllib.error.URLError as exc:
            raise ProviderError(f"网络错误：{exc.reason}", status=0, transient=True) from None

    # ---- 能力声明 -------------------------------------------------------
    def describe(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "project_id": self.project_id,
            "api_url": self.api_url,
            "supports": ["text-to-image", "image-to-image (via image_urls)", "batch (number)"],
            "does_not_support": ["video (v1 未接入)"],
            "required_fields": list(self.required_fields),
        }

    def list_models(self) -> dict[str, Any]:
        res = self._request(f"/api/cli/models/image?project_id={urllib.parse.quote(self.project_id)}")
        if not res.get("success", True):
            raise ProviderError(res.get("error_message") or "拉取模型列表失败")
        return res

    def default_params(self) -> dict[str, Any]:
        catalog = self.list_models()
        defaults = catalog.get("defaults") or {}
        provider_id = defaults.get("provider_id") or ""
        model_id = defaults.get("model_id") or ""
        channel = ""
        for model in catalog.get("models") or []:
            if model.get("provider_id") == provider_id and model.get("model_id") == model_id:
                channels = model.get("channels") or []
                channel = channels[0] if channels else ""
                break
        return {
            "provider_id": provider_id,
            "model_id": model_id,
            "channel": channel,
            "ratio": defaults.get("ratio") or "",
            "resolution": defaults.get("resolution") or "",
            "output_format": defaults.get("output_format") or "",
            "number": int(defaults.get("number") or 1),
            "_catalog": catalog,
        }

    # ---- 上传 -----------------------------------------------------------
    def upload(self, local_path: str) -> str:
        path = os.path.abspath(local_path)
        if not os.path.isfile(path):
            raise ProviderError(f"素材不存在：{path}")

        stamp = f"{path}|{os.path.getsize(path)}|{int(os.path.getmtime(path))}"
        cached = self._upload_cache.get(stamp)
        if cached:
            return cached

        filename = os.path.basename(path)
        ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        boundary = "----nbgen" + uuid.uuid4().hex
        with open(path, "rb") as fh:
            content = fh.read()

        body = b"".join(
            [
                f"--{boundary}\r\n".encode(),
                f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode("utf-8"),
                f"Content-Type: {ctype}\r\n\r\n".encode(),
                content,
                b"\r\n",
                f"--{boundary}--\r\n".encode(),
            ]
        )

        req = urllib.request.Request(f"{self.api_url}/api/cli/upload", data=body, method="POST")
        req.add_header("Authorization", f"Bearer {self.access_key}")
        req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")

        try:
            with urllib.request.urlopen(req, timeout=300) as resp:
                raw = resp.read().decode("utf-8", "replace")
                data = json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                data = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                data = {"message": raw[:500]}
            msg = data.get("message") or data.get("detail") or f"HTTP {exc.code} {exc.reason}"
            raise ProviderError(f"上传失败：{msg}", status=exc.code) from None
        except urllib.error.URLError as exc:
            raise ProviderError(f"上传网络错误：{exc.reason}", status=0, transient=True) from None

        if not data.get("success") or not data.get("url"):
            raise ProviderError(f"上传失败：{data.get('error_message') or data.get('message') or '未返回 url'}")
        url = str(data["url"])
        self._upload_cache[stamp] = url
        return url

    def resolve_refs(self, refs: list[str]) -> list[str]:
        """本地路径 → 上传换 URL；已经是 http(s) 的原样返回。"""
        out: list[str] = []
        for ref in refs:
            if ref.lower().startswith(("http://", "https://")):
                out.append(ref)
            else:
                out.append(self.upload(ref))
        return out

    # ---- 提交（带退避重试） ---------------------------------------------
    def submit(self, params: dict[str, Any]) -> Task:
        attempts = int(self.policy.get("submit_max_attempts", 5))
        base_wait = float(self.policy.get("submit_base_wait_seconds", 45))
        max_wait = float(self.policy.get("submit_max_wait_seconds", 240))

        wait = base_wait
        last_error: ProviderError | None = None

        for attempt in range(1, attempts + 1):
            try:
                res = self._request("/api/cli/images/generate", "POST", params)
            except ProviderError as exc:
                if not exc.transient or attempt >= attempts:
                    raise
                last_error = exc
            else:
                if res.get("success") and res.get("task_id"):
                    return Task(
                        task_id=str(res["task_id"]),
                        state="SUBMITTED",
                        detail=str(res.get("estimated_duration") or ""),
                    )
                msg = str(res.get("error_message") or "提交被拒绝")
                if not _is_transient(msg, 0) or attempt >= attempts:
                    raise ProviderError(f"提交失败：{msg}")
                last_error = ProviderError(f"提交失败：{msg}", transient=True)

            jittered = wait * random.uniform(0.8, 1.2)
            print(
                f"[nbgen] 第 {attempt}/{attempts} 次被拒（{last_error}），{jittered:.0f}s 后重试",
                flush=True,
            )
            time.sleep(jittered)
            wait = min(wait * 2, max_wait)

        raise last_error or ProviderError("提交失败（已用尽重试）")

    # ---- 查询 / 结算 -----------------------------------------------------
    def fetch(self, task_id: str) -> Task:
        res = self._request(f"/api/cli/tasks/{urllib.parse.quote(task_id)}")
        if not res.get("success", True):
            raise ProviderError(res.get("error_message") or "查询任务失败")
        interval = res.get("poll_interval")
        return Task(
            task_id=str(res.get("task_id") or task_id),
            state=str(res.get("state") or "PENDING"),
            detail=str(res.get("detail") or ""),
            image_urls=list(res.get("image_urls") or []),
            video_urls=list(res.get("video_urls") or []),
            poll_interval=float(interval) / 1000.0 if interval else None,
        )

    def settle(self, task_id: str) -> dict[str, Any]:
        return self._request(f"/api/cli/tasks/{urllib.parse.quote(task_id)}/settle", "POST")

    def download(self, url: str) -> bytes:
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=300) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            raise ProviderError(f"下载失败：HTTP {exc.code} {exc.reason}", status=exc.code) from None
        except urllib.error.URLError as exc:
            raise ProviderError(f"下载网络错误：{exc.reason}", status=0, transient=True) from None
