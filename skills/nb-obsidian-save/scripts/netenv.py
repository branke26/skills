# -*- coding: utf-8 -*-
"""取回脚本共用：死代理自动直连（2026-10-18，P0-1）。

背景：宿主环境常驻 HTTP_PROXY/HTTPS_PROXY（如 127.0.0.1:7892），但代理进程不一定
在运行——端口拒连（WinError 10061）让脚本还没碰到抖音就挂；代理活着但出口在海外时，
抖音国内 CDN 又会出现「HTTP 200 但 0 字节」。两条坑的共性：是否走代理，脚本过去只能
赌默认（douyin-http.md §4 的坑，10-07 靠 LLM 手工 env -u / NO_PROXY 绕过）。

这里对环境变量声明的代理端点做一次 TCP 握手探测：
- 全部拒连/超时 = 代理已死 → 摘除全部 *proxy* 环境变量，设 NO_PROXY='*' 强制直连
- 任一存活 = 环境原样不动（与过去行为完全一致，不替用户选出口）

幂等可重复调用；探测超时 1.5s/端点；自身异常静默跳过，绝不阻塞主流程。
"""
import os, socket, sys
from urllib.parse import urlparse


def _proxy_endpoints():
    """从环境变量收集代理 (host, port) 去重集合（跳过 NO_PROXY 本身）。"""
    eps = set()
    for k, v in os.environ.items():
        lk = k.lower()
        if "proxy" not in lk or lk.startswith("no_"):
            continue
        u = urlparse(v if "//" in v else "//" + v)
        if u.hostname:
            eps.add((u.hostname, u.port or (443 if "https" in lk else 80)))
    return eps


_CHECKED = False


def ensure_direct_if_proxy_dead(timeout=0.4, force=False):
    """代理全死时切换直连。返回 True=已切直连，False=环境未动。
    同一进程默认只探测一次（force=True 可强制重检）。"""
    global _CHECKED
    if _CHECKED and not force:
        return False
    _CHECKED = True
    try:
        eps = _proxy_endpoints()
        if not eps:
            return False
        for host, port in sorted(eps):
            try:
                with socket.create_connection((host, port), timeout=timeout):
                    return False  # 任一端点可达 → 保持原环境
            except OSError:
                continue
        for k in [k for k in os.environ if "proxy" in k.lower()]:
            del os.environ[k]
        os.environ["NO_PROXY"] = "*"
        detail = ", ".join(f"{h}:{p}" for h, p in sorted(eps))
        print(f"[net] 代理 {detail} 拒连/超时（进程未运行）→ 已自动切直连", file=sys.stderr)
        return True
    except Exception:
        return False  # 自愈逻辑自身出错时绝不阻塞主流程
