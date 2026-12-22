"""auth 单元测试：exe 配置导入、扫码登录、nav 校验（-101 判定）。

红线：任何错误信息/返回值都不得包含完整 Cookie。
"""
from __future__ import annotations

import json

import httpx
import pytest

from bili_dl.auth import (
    CookieInvalidError,
    generate_qrcode,
    get_user_info,
    import_sessdata_from_exe_config,
    poll_qrcode,
)

SESSDATA = "secret_sessdata_value,with_comma"


class Router:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.routes: dict[str, object] = {}

    def add(self, path: str, responder: object) -> None:
        self.routes[path] = responder

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        responder = self.routes.get(request.url.path)
        if responder is None:
            return httpx.Response(404, json={"code": -404, "message": "not mocked"})
        result = responder(request) if callable(responder) else responder  # type: ignore[operator]
        if isinstance(result, httpx.Response):
            return result
        return httpx.Response(200, json=result)


# ---------- exe 配置导入 ----------

def test_import_sessdata_from_exe_config(tmp_path) -> None:
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"sessdata": SESSDATA, "download_dir": "D:/x"}), encoding="utf-8")
    assert import_sessdata_from_exe_config(cfg) == SESSDATA


def test_import_sessdata_strips_whitespace(tmp_path) -> None:
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"sessdata": "  abc  "}), encoding="utf-8")
    assert import_sessdata_from_exe_config(cfg) == "abc"


def test_import_missing_file_raises(tmp_path) -> None:
    with pytest.raises(FileNotFoundError, match="配置"):
        import_sessdata_from_exe_config(tmp_path / "nope.json")


def test_import_missing_field_returns_empty(tmp_path) -> None:
    cfg = tmp_path / "config.json"
    cfg.write_text("{}", encoding="utf-8")
    assert import_sessdata_from_exe_config(cfg) == ""


# ---------- nav 校验 ----------

def test_get_user_info_ok() -> None:
    router = Router()
    router.add("/x/web-interface/nav", {"code": 0, "data": {"isLogin": True, "mid": 1}})
    info = get_user_info(SESSDATA, transport=httpx.MockTransport(router))
    assert info == {"isLogin": True, "mid": 1}
    assert router.requests[-1].headers["Cookie"] == f"SESSDATA={SESSDATA}"


def test_get_user_info_invalid_cookie() -> None:
    router = Router()
    router.add("/x/web-interface/nav", {"code": -101, "message": "账号未登录"})
    with pytest.raises(CookieInvalidError) as ei:
        get_user_info(SESSDATA, transport=httpx.MockTransport(router))
    # 错误信息不得泄露完整 Cookie
    assert SESSDATA not in str(ei.value)
    assert SESSDATA not in repr(ei.value)


def test_get_user_info_other_api_error() -> None:
    from bili_dl.client import BiliApiError

    router = Router()
    router.add("/x/web-interface/nav", {"code": -400, "message": "请求错误"})
    with pytest.raises(BiliApiError):
        get_user_info(SESSDATA, transport=httpx.MockTransport(router))


# ---------- 扫码登录 ----------

def test_generate_qrcode() -> None:
    router = Router()
    data = {"url": "https://passport.bilibili.com/h5-app/passport/login/scan?navhide=1&qrcode_key=abc", "qrcode_key": "abc"}
    router.add("/x/passport-login/web/qrcode/generate", {"code": 0, "data": data})
    result = generate_qrcode(transport=httpx.MockTransport(router))
    assert result["qrcode_key"] == "abc"
    assert result["url"]


def test_poll_confirmed_parses_sessdata_cookie() -> None:
    router = Router()
    router.add(
        "/x/passport-login/web/qrcode/poll",
        httpx.Response(
            200,
            headers=[
                ("Set-Cookie", "DedeUserID=1; Path=/"),
                (f"Set-Cookie", f"SESSDATA={SESSDATA}; Path=/; HttpOnly; SameSite=Lax"),
            ],
            json={"code": 0, "message": "0", "data": {"code": 0, "url": "https://bilibili.com"}},
        ),
    )
    status, sessdata = poll_qrcode("key", transport=httpx.MockTransport(router))
    assert status == "confirmed"
    assert sessdata == SESSDATA
    assert router.requests[-1].url.params["qrcode_key"] == "key"


def test_poll_states() -> None:
    cases = [(86090, "scanned"), (86101, "waiting"), (86038, "expired")]
    for code, expected in cases:
        router = Router()
        router.add(
            "/x/passport-login/web/qrcode/poll",
            {"code": 0, "message": "0", "data": {"code": code, "message": str(code)}},
        )
        status, sessdata = poll_qrcode("key", transport=httpx.MockTransport(router))
        assert status == expected
        assert sessdata is None


def test_poll_confirmed_without_sessdata_raises() -> None:
    router = Router()
    router.add(
        "/x/passport-login/web/qrcode/poll",
        {"code": 0, "message": "0", "data": {"code": 0, "url": "https://bilibili.com"}},
    )
    with pytest.raises(RuntimeError, match="SESSDATA"):
        poll_qrcode("key", transport=httpx.MockTransport(router))


# ---- 回归：双层响应结构 + SESSDATA 三路兜底解析（2026-10-16 实弹抓包后补） ----
# 真实结构：外层 code 恒为 0，扫码状态在 data.code（86101 未扫码 / 0 确认）。

def _make_confirm_transport(mode: str) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if mode == "redirect":
            return httpx.Response(
                302,
                headers={"Set-Cookie": "SESSDATA=abc%2Cdef; Max-Age=100", "Location": "https://x/"},
                json={"code": 0, "data": {"code": 0, "url": "https://x/crossDomain?SESSDATA=abc%2Cdef"}},
            )
        if mode == "cookiejar":
            return httpx.Response(
                200,
                headers=[("Set-Cookie", "SESSDATA=jj%2Ckk; Max-Age=100")],
                json={"code": 0, "data": {"code": 0, "url": "https://x/crossDomain?SESSDATA=jj%2Ckk"}},
            )
        if mode == "urlonly":
            return httpx.Response(
                200,
                json={"code": 0, "data": {"code": 0, "url": "https://x/crossDomain?DiliDiliVi=x&SESSDATA=mm%2Cnn"}},
            )
        if mode == "waiting":  # 2026-10-16 真实抓包原文形状
            return httpx.Response(
                200,
                json={"code": 0, "message": "OK", "ttl": 1,
                      "data": {"url": "", "refresh_token": "", "timestamp": 0, "code": 86101, "message": "未扫码"}},
            )
        raise AssertionError(mode)
    return httpx.MockTransport(handler)


@pytest.mark.parametrize("mode,expect", [
    ("redirect", "abc%2Cdef"),
    ("cookiejar", "jj%2Ckk"),
    ("urlonly", "mm,nn"),  # 第三路走 unquote，%2C 会被解码
])
def test_poll_qrcode_confirmed_parses_sessdata_all_paths(mode: str, expect: str) -> None:
    status, sessdata = poll_qrcode("key", transport=_make_confirm_transport(mode))
    assert status == "confirmed"
    assert sessdata == expect


def test_poll_qrcode_waiting_uses_inner_code_not_outer() -> None:
    # 外层 code=0 但 data.code=86101：必须判 waiting 而不是 confirmed
    status, sessdata = poll_qrcode("key", transport=_make_confirm_transport("waiting"))
    assert status == "waiting"
    assert sessdata is None
