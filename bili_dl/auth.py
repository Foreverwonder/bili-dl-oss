"""凭证管理：exe 配置导入、扫码登录、nav 校验；任何路径都不打印完整 Cookie。"""
from __future__ import annotations

import json
import os
from pathlib import Path

import httpx

from .client import CHROME_UA, REFERER, BiliApiError, cookie_header

# 原 GUI exe 的配置文件位置（首次导入凭证的来源）
EXE_CONFIG_PATH = (
    Path(os.environ.get("APPDATA", "")) / "com.lanyeeee.bilibili-video-downloader" / "config.json"
)

_GENERATE_URL = "https://passport.bilibili.com/x/passport-login/web/qrcode/generate"
_POLL_URL = "https://passport.bilibili.com/x/passport-login/web/qrcode/poll"
_NAV_URL = "https://api.bilibili.com/x/web-interface/nav"

# 扫码状态码（照搬源码语义）
_QR_SCANNED = 86090
_QR_WAITING = 86101
_QR_EXPIRED = 86038


class CookieInvalidError(Exception):
    """Cookie 失效（nav 接口 code == -101）。"""


def import_sessdata_from_exe_config(config_path: Path | None = None) -> str:
    """从原 GUI exe 的 config.json 读取 sessdata 字段。

    只返回凭证字符串本身，不做任何日志输出。
    """
    path = Path(config_path) if config_path else EXE_CONFIG_PATH
    if not path.is_file():
        raise FileNotFoundError(f"未找到原 exe 配置文件: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    return str(data.get("sessdata", "")).strip()


def _make_client(transport: httpx.BaseTransport | None) -> httpx.Client:
    return httpx.Client(
        timeout=3.0,
        headers={"User-Agent": CHROME_UA, "Referer": REFERER},
        transport=transport,
    )


def get_user_info(sessdata: str, transport: httpx.BaseTransport | None = None) -> dict:
    """通过 nav 接口校验凭证，返回用户信息原始 data。

    code == -101 判定 Cookie 失效，抛出 CookieInvalidError。
    错误信息只包含掩码提示，绝不包含完整 Cookie。
    """
    with _make_client(transport) as client:
        resp = client.get(_NAV_URL, headers={"Cookie": cookie_header(sessdata)})
    if resp.status_code != 200:
        raise BiliApiError(-1, f"校验登录状态失败: 预料之外的状态码({resp.status_code})")
    body = resp.json()
    code = body.get("code", -1)
    if code == -101:
        raise CookieInvalidError("Cookie 已失效或未登录，请扫码重新登录")
    if code != 0:
        raise BiliApiError(int(code), str(body.get("message") or body.get("msg") or ""))
    data = body.get("data")
    return dict(data) if isinstance(data, dict) else {}


def generate_qrcode(transport: httpx.BaseTransport | None = None) -> dict:
    """生成登录二维码，返回 {"url": str, "qrcode_key": str}。"""
    with _make_client(transport) as client:
        resp = client.get(_GENERATE_URL)
    if resp.status_code != 200:
        raise BiliApiError(-1, f"生成二维码失败: 预料之外的状态码({resp.status_code})")
    body = resp.json()
    if body.get("code") != 0:
        raise BiliApiError(int(body.get("code", -1)), str(body.get("message") or ""))
    data = body.get("data") or {}
    return {"url": str(data.get("url", "")), "qrcode_key": str(data.get("qrcode_key", ""))}


def poll_qrcode(
    qrcode_key: str, transport: httpx.BaseTransport | None = None
) -> tuple[str, str | None]:
    """轮询扫码状态。

    返回 (状态, SESSDATA 或 None)；状态 in {"confirmed","scanned","waiting","expired"}。
    仅 confirmed 时解析 SESSDATA，三路兜底：set-cookie 头 → cookie jar → 响应体 data.url 参数。
    解析不到则报错。
    """
    with _make_client(transport) as client:
        # 禁止跟随重定向：Set-Cookie 挂在第一跳响应上，跟完就丢了
        resp = client.get(
            _POLL_URL, params={"qrcode_key": qrcode_key}, follow_redirects=False
        )
    if resp.status_code not in (200, 301, 302):
        raise BiliApiError(-1, f"查询扫码状态失败: 预料之外的状态码({resp.status_code})")

    sessdata: str | None = None

    # 路径1：set-cookie 响应头
    for cookie in resp.headers.get_list("set-cookie"):
        if cookie.startswith("SESSDATA="):
            pair = cookie.split(";", 1)[0]
            sessdata = pair.partition("=")[2] or None
            break

    # 路径2：客户端 cookie jar（httpx 已代为解析）
    if not sessdata:
        sessdata = client.cookies.get("SESSDATA") or None

    body = resp.json()
    # 2026-10-16 实弹抓包确认：该接口是双层结构，外层 code 恒为 0（HTTP 层成功），
    # 真正的扫码状态在 data.code（86101 未扫码 / 86090 已扫待确认 / 0 确认成功 / 86038 过期）。
    if body.get("code", -1) != 0:
        raise BiliApiError(int(body.get("code", -1)), f"查询扫码状态失败: {body.get('message', '')}")
    data = body.get("data") or {}
    code = int(data.get("code", -1))

    # 路径3：确认响应里的 data.url 是跨域跳转链接，查询参数里带 SESSDATA
    if not sessdata and code == 0:
        from urllib.parse import parse_qs, urlparse

        query = parse_qs(urlparse(str(data.get("url", ""))).query)
        values = query.get("SESSDATA")
        if values:
            from urllib.parse import unquote

            sessdata = unquote(values[0]) or None

    if code == 0:
        if not sessdata:
            raise RuntimeError("扫码成功但响应中未解析到 SESSDATA，无法完成登录")
        return "confirmed", sessdata
    if code == _QR_SCANNED:
        return "scanned", None
    if code == _QR_WAITING:
        return "waiting", None
    if code == _QR_EXPIRED:
        return "expired", None
    raise BiliApiError(code, f"查询扫码状态失败: {data.get('message', '')}")
