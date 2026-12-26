"""Provider 注册表。新增平台在这里挂一行即可。"""
from __future__ import annotations

from typing import Any

from .base import Provider, ProviderError, Task
from .jimeng import JimengProvider
from .xianchou import XianchouProvider

REGISTRY: dict[str, type[Provider]] = {
    "xianchou": XianchouProvider,
    "jimeng": JimengProvider,
}

__all__ = ["REGISTRY", "Provider", "ProviderError", "Task", "get_provider"]


def get_provider(name: str, provider_config: dict[str, Any], policy: dict[str, Any] | None = None) -> Provider:
    try:
        cls = REGISTRY[name]
    except KeyError:
        raise SystemExit(
            f"未知平台 '{name}'。已注册：{', '.join(sorted(REGISTRY))}"
        ) from None
    return cls(provider_config, policy)
