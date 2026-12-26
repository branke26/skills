"""Provider 抽象层。

新增平台（即梦 / 自有 API / …）时只需实现这里的接口，再注册到 providers/__init__.py。
上层 scripts/nbgen.py 不感知任何平台细节。
"""
from __future__ import annotations

import dataclasses
import os
import time
from typing import Any


class ProviderError(Exception):
    """平台侧错误。transient=True 表示值得退避重试。"""

    def __init__(self, message: str, status: int = 0, transient: bool = False):
        super().__init__(message)
        self.message = message
        self.status = status
        self.transient = transient

    def __str__(self) -> str:  # pragma: no cover - 直观输出
        return self.message


@dataclasses.dataclass
class Task:
    """一次生成任务的状态快照。"""

    task_id: str
    state: str
    detail: str = ""
    image_urls: list[str] = dataclasses.field(default_factory=list)
    video_urls: list[str] = dataclasses.field(default_factory=list)
    poll_interval: float | None = None
    settled: bool = False
    node_id: str = ""
    project_id: str = ""
    web_url: str = ""
    max_credits: int | None = None
    available_credits: int | None = None
    approval: dict[str, Any] = dataclasses.field(default_factory=dict)

    @property
    def done(self) -> bool:
        return self.state == "SUCCESS"

    @property
    def failed(self) -> bool:
        return self.state in ("FAILURE", "REVOKED", "EXPIRED")

    @property
    def needs_approval(self) -> bool:
        return self.state == "NEED_APPROVAL"


class Provider:
    """所有平台适配器的基类。"""

    name: str = "base"

    #: 平台的项目/工作区标识，有些平台不需要就留空
    project_id: str = ""

    #: 该平台跑一次生成必须确定的字段。
    #: 这是给 agent 看的清单 —— 每一项都要自己想办法定下来，不是拿去问用户。
    required_fields: tuple[str, ...] = ("prompt",)

    def __init__(self, provider_config: dict[str, Any], policy: dict[str, Any] | None = None):
        self.cfg = provider_config or {}
        self.policy = policy or {}

    # ---- 能力声明 -------------------------------------------------------
    def describe(self) -> dict[str, Any]:
        """这个平台支持什么。"""
        raise NotImplementedError

    def list_models(self) -> dict[str, Any]:
        """原始模型目录（未加工）。"""
        raise NotImplementedError

    def default_params(self) -> dict[str, Any]:
        """平台默认的一整套参数，用于补齐未指定的项。"""
        raise NotImplementedError

    # ---- 主流程 ---------------------------------------------------------
    def upload(self, local_path: str) -> str:
        """把本地文件换成平台可取用的标识（公网 URL 或平台资源引用）。"""
        raise NotImplementedError

    def resolve_refs(self, refs: list[str]) -> list[str]:
        """把本地路径或远程 URL 转换为平台可接受的参考图引用列表。"""
        out: list[str] = []
        for ref in refs:
            if ref.lower().startswith(("http://", "https://")):
                out.append(ref)
            else:
                out.append(self.upload(ref))
        return out

    def quote(self, params: dict[str, Any]) -> dict[str, Any]:
        """生成前报价（0 扣费）。不支持的平台抛出 ProviderError。"""
        raise ProviderError(f"平台 '{self.name}' 不支持生成前报价接口")

    def run_quoted(
        self,
        node_id: str,
        *,
        credit_ceiling: int | None = None,
        project_id: str = "",
    ) -> Task:
        """续跑已报价草稿节点。不支持的平台抛出 ProviderError。"""
        raise ProviderError(f"平台 '{self.name}' 不支持续跑已报价节点")

    def submit(self, params: dict[str, Any]) -> Task:
        """提交一次生成，返回带 task_id 的 Task。"""
        raise NotImplementedError

    def fetch(self, task_id: str) -> Task:
        """查询一次任务状态。"""
        raise NotImplementedError

    def wait(
        self,
        task: Task,
        *,
        timeout: float = 600.0,
        interval: float = 5.0,
        log_fn=None,
    ) -> Task:
        """等待任务到达终态。默认走轮询 fetch，子类可覆盖为原生阻塞等待。"""
        deadline = time.time() + timeout
        last_state = None
        while True:
            current = self.fetch(task.task_id)
            if current.state != last_state:
                if log_fn:
                    log_fn(f"任务状态：{current.state}")
                last_state = current.state
            if current.done or current.failed:
                return current
            if time.time() > deadline:
                return Task(
                    task_id=current.task_id,
                    state="TIMEOUT",
                    detail=f"轮询超过 {timeout:.0f}s 仍未完成；未自动重提，可用 task 子命令继续查",
                    node_id=task.node_id,
                    project_id=task.project_id,
                    web_url=task.web_url,
                )
            time.sleep(current.poll_interval or interval)

    def settle(self, task_id: str) -> dict[str, Any]:
        """任务成功后结算（平台不需要时默认空操作）。"""
        return {}

    def download(self, url: str) -> bytes:
        """下载产物字节流。"""
        raise NotImplementedError

    def download_to(self, item: str, dst_path: str) -> str:
        """原子下载单个产物到本地路径，返回最终文件路径。"""
        blob = self.download(item)
        target = os.path.abspath(dst_path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        tmp = target + ".downloading"
        with open(tmp, "wb") as fh:
            fh.write(blob)
        os.replace(tmp, target)
        return target
