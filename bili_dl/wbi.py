"""wbi 签名：MIXIN_KEY_ENC_TAB 重排 + md5（行为参照 wbi.rs，独立实现）。"""
from __future__ import annotations

import hashlib
import time
from typing import Callable

import httpx

from .client import CHROME_UA, REFERER, BiliApiError, cookie_header

# wbi 签名的 64 位置排表（与源码一致）
MIXIN_KEY_ENC_TAB: tuple[int, ...] = (
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
)

_NAV_URL = "https://api.bilibili.com/x/web-interface/nav"

# 默认取键函数：通过 nav 接口获取（测试可注入替身）
KeyFetcher = Callable[[], tuple[str, str]]
_default_key_fetcher: KeyFetcher | None = None


def get_mixin_key(orig: str) -> str:
    """对 imgKey + subKey 做 64 位置排表重排，取前 32 位。"""
    return "".join(orig[i] for i in MIXIN_KEY_ENC_TAB[:32] if i < len(orig))


def get_url_encoded(s: str) -> str:
    """RFC 风格 URL 编码：保留字母数字与 -_.~，过滤 '!'()* 六字符，其余百分号编码。"""
    out: list[str] = []
    for ch in s:
        if (ch.isascii() and ch.isalnum()) or ch in "-_.~":
            out.append(ch)
        elif ch in "!'()*":
            continue
        else:
            out.extend(f"%{b:02X}" for b in ch.encode("utf-8"))
    return "".join(out)


def set_default_key_fetcher(fetcher: KeyFetcher | None) -> None:
    """替换默认取键函数（供上层注入缓存或测试替身）。"""
    global _default_key_fetcher
    _default_key_fetcher = fetcher


def fetch_wbi_keys(sessdata: str = "", transport: httpx.BaseTransport | None = None) -> tuple[str, str]:
    """从 nav 接口获取 wbi keys（取 img_url/sub_url 的文件名，去掉扩展名）。"""
    headers = {"User-Agent": CHROME_UA, "Referer": REFERER}
    if sessdata:
        headers["Cookie"] = cookie_header(sessdata)
    with httpx.Client(timeout=3.0, headers=headers, transport=transport) as client:
        resp = client.get(_NAV_URL)
    if resp.status_code != 200:
        raise BiliApiError(-1, f"获取wbi keys失败：预料之外的状态码({resp.status_code})")
    body = resp.json()
    if body.get("code") != 0:
        raise BiliApiError(body.get("code", -1), f"获取wbi keys失败：{body.get('message', '')}")
    data = body.get("data") or {}
    wbi_img = data.get("wbi_img") or {}
    img_key = _take_filename(str(wbi_img.get("img_url", "")))
    sub_key = _take_filename(str(wbi_img.get("sub_url", "")))
    if not img_key or not sub_key:
        raise BiliApiError(-1, "获取wbi keys失败：无法从 img_url/sub_url 提取文件名")
    return img_key, sub_key


def _take_filename(url: str) -> str:
    """取 URL 路径最后一段的文件名并去掉扩展名。"""
    _, _, filename = url.rpartition("/")
    name, _, _ = filename.partition(".")
    return name


def sign(
    params: list[tuple[str, str]],
    *,
    img_key: str | None = None,
    sub_key: str | None = None,
    wts: int | None = None,
    key_fetcher: KeyFetcher | None = None,
) -> list[tuple[str, str]]:
    """对参数做 wbi 签名：追加 wts/w_rid 并按 key 排序后返回新列表。

    未提供 img_key/sub_key 时通过取键函数（默认 nav 接口）获取。
    """
    if img_key is None or sub_key is None:
        fetcher = key_fetcher or _default_key_fetcher or fetch_wbi_keys
        img_key, sub_key = fetcher()
    mixin_key = get_mixin_key(img_key + sub_key)

    signed = list(params)
    signed.append(("wts", str(wts if wts is not None else int(time.time()))))
    signed.sort(key=lambda kv: kv[0])

    query = "&".join(f"{get_url_encoded(k)}={get_url_encoded(v)}" for k, v in signed)
    w_rid = hashlib.md5((query + mixin_key).encode("utf-8")).hexdigest()
    signed.append(("w_rid", w_rid))
    return signed
