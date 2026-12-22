"""运行时单例：按配置懒加载 BiliClient，并为 engine 提供模块级委托函数。

cli / engine 都从这里拿共享客户端实例，避免重复建连与凭证散落。
"""
from __future__ import annotations

import threading

from .client import BiliClient
from .config import load_config

_lock = threading.Lock()
_client: BiliClient | None = None


def _proxy_from_config(cfg: dict) -> str | None:
    """代理模式映射：NoProxy/System 直连（httpx 默认跟随环境变量），Custom 用显式地址。"""
    mode = str(cfg.get("proxy_mode", "NoProxy"))
    if mode == "Custom":
        return f"http://{cfg.get('proxy_host', '127.0.0.1')}:{cfg.get('proxy_port', 7890)}"
    return None


def get_client() -> BiliClient:
    """按当前配置懒加载共享 BiliClient（sessdata 变更需调 reset_client）。"""
    global _client
    if _client is None:
        with _lock:
            if _client is None:
                cfg = load_config()
                _client = BiliClient(
                    sessdata=str(cfg.get("sessdata", "")),
                    proxy=_proxy_from_config(cfg),
                )
    return _client


def reset_client() -> None:
    """登录后或配置变更后重建客户端。"""
    global _client
    with _lock:
        if _client is not None:
            _client.close()
        _client = None


def get_content_length(url: str) -> int | None:
    """engine 用：探测流总大小（HEAD 优先，降级 Range bytes=0-0）。"""
    return get_client().get_content_length(url)


def get_media_chunk(url: str, start: int, end: int) -> bytes:
    """engine 用：按 Range 拉一个分片（必须 206）。"""
    return get_client().get_media_chunk(url, start, end)
