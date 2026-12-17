"""Provider 抽象层。

新增平台（即梦 / 自有 API / …）时只需实现这里的接口，再注册到 providers/__init__.py。
上层 scripts/nbgen.py 不感知任何平台细节。
"""
from __future__ import annotations

import dataclasses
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

    @property
    def done(self) -> bool:
        return self.state == "SUCCESS"

    @property
    def failed(self) -> bool:
        return self.state in ("FAILURE", "REVOKED", "EXPIRED")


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
        """把本地文件换成平台可取用的公网 URL。"""
        raise NotImplementedError

    def submit(self, params: dict[str, Any]) -> Task:
        """提交一次生成，返回带 task_id 的 Task。"""
        raise NotImplementedError

    def fetch(self, task_id: str) -> Task:
        """查询一次任务状态。"""
        raise NotImplementedError

    def settle(self, task_id: str) -> dict[str, Any]:
        """任务成功后结算（平台要求），返回结算结果。"""
        raise NotImplementedError

    def download(self, url: str) -> bytes:
        """下载产物字节流。"""
        raise NotImplementedError
