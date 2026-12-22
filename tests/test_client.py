"""client 协议层单元测试：全部离线，用 httpx.MockTransport 模拟响应。

覆盖：206 校验、HEAD 降级、API 错误码判定、番剧 DRM 降级、
404 跳过段、playurl 参数表、弹幕分段、backup_url 解析。
"""
from __future__ import annotations

import json

import httpx
import pytest

from bili_dl.client import (
    CHROME_UA,
    REFERER,
    BiliApiError,
    BiliClient,
    MediaChunkError,
    parse_media_streams,
)

SESSDATA = "test_sessdata_value"


class Router:
    """记录请求并按 (host, path) 路由的最小 mock 服务器。

    responder 返回 dict/list 时包装为 200 JSON 响应；
    返回 httpx.Response 时原样返回；返回 None 时 404。
    """

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.routes: dict[tuple[str, str], object] = {}

    def add(self, path: str, responder: object, host: str = "api.bilibili.com") -> None:
        self.routes[(host, path)] = responder

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        responder = self.routes.get((request.url.host, request.url.path))
        if responder is None:
            return httpx.Response(404, json={"code": -404, "message": "route not mocked"})
        result = responder(request) if callable(responder) else responder  # type: ignore[operator]
        if isinstance(result, httpx.Response):
            return result
        if result is None:
            return httpx.Response(404, json={"code": -404, "message": "not found"})
        return httpx.Response(200, json=result)

    def last(self) -> httpx.Request:
        return self.requests[-1]


def make_client(router: Router) -> BiliClient:
    return BiliClient(
        sessdata=SESSDATA,
        transport=httpx.MockTransport(router),
        retry_backoff_base=0.001,
    )


# ---------- 公共请求头 / Cookie ----------

def test_common_headers_and_cookie_only_sessdata() -> None:
    router = Router()
    router.add("/x/player/wbi/v2", {"code": 0, "data": {}})
    client = make_client(router)
    client.get_player_info(aid=1, cid=2)

    req = router.last()
    assert req.headers["User-Agent"] == CHROME_UA
    assert req.headers["Referer"] == REFERER == "https://www.bilibili.com/"
    cookie = req.headers["Cookie"]
    assert cookie == f"SESSDATA={SESSDATA}"


# ---------- BiliResp 解析 ----------

def test_api_error_raises_with_code() -> None:
    router = Router()
    router.add("/x/player/wbi/v2", {"code": -101, "message": "账号未登录"})
    client = make_client(router)
    with pytest.raises(BiliApiError) as ei:
        client.get_player_info(aid=1, cid=2)
    assert ei.value.code == -101
    assert "账号未登录" in str(ei.value)


def test_result_alias_accepted() -> None:
    router = Router()
    router.add("/x/player/wbi/v2", {"code": 0, "result": {"subtitle": {"subtitles": []}}})
    client = make_client(router)
    assert client.get_player_info(aid=1, cid=2) == {"subtitle": {"subtitles": []}}


def test_http_status_error_raises() -> None:
    router = Router()
    client = make_client(router)  # 无路由 → 404
    with pytest.raises(Exception, match="状态码"):
        client.get_player_info(aid=1, cid=2)


# ---------- 信息接口 ----------

def test_get_normal_info_bvid() -> None:
    router = Router()
    router.add("/x/web-interface/view", {"code": 0, "data": {"bvid": "BV1xx411c7mD"}})
    client = make_client(router)
    assert client.get_normal_info(bvid="BV1xx411c7mD") == {"bvid": "BV1xx411c7mD"}
    params = router.last().url.params
    assert params["bvid"] == "BV1xx411c7mD"


def test_get_normal_info_requires_bvid_or_aid() -> None:
    client = make_client(Router())
    with pytest.raises(ValueError):
        client.get_normal_info()


def test_get_bangumi_info_by_ep_id() -> None:
    router = Router()
    router.add("/pgc/view/web/season", {"code": 0, "data": {"season_id": 9}})
    client = make_client(router)
    assert client.get_bangumi_info(ep_id=123) == {"season_id": 9}
    assert router.last().url.params["ep_id"] == "123"


def test_get_cheese_info_by_season_id() -> None:
    router = Router()
    router.add("/pugv/view/web/season", {"code": 0, "data": {"season_id": 8}})
    client = make_client(router)
    assert client.get_cheese_info(season_id=8) == {"season_id": 8}
    assert router.last().url.params["season_id"] == "8"


# ---------- playurl 参数表（严格按第七节） ----------

def test_playurl_normal_params() -> None:
    router = Router()
    router.add("/x/player/wbi/playurl", {"code": 0, "data": {"dash": {}}})
    client = make_client(router)
    client.get_playurl_normal(bvid="BV1xx411c7mD", cid=42)

    req = router.last()
    params = req.url.params
    assert params["bvid"] == "BV1xx411c7mD"
    assert params["cid"] == "42"
    assert params["qn"] == "127"
    assert params["fnval"] == "4048"
    assert "platform" not in params


def test_playurl_bangumi_v2_no_drm_returns_video_info() -> None:
    router = Router()
    video_info = {"dash": {"video": []}}
    router.add(
        "/pgc/player/web/v2/playurl",
        {"code": 0, "result": {"is_drm": False, "video_info": video_info}},
    )
    v1_called: list[httpx.Request] = []

    def v1_responder(req: httpx.Request) -> dict:
        v1_called.append(req)
        return {"code": 0, "data": {}}

    router.add("/pgc/player/web/playurl", v1_responder)
    client = make_client(router)
    assert client.get_playurl_bangumi(cid=42, ep_id=123) == video_info
    assert v1_called == []

    params = router.last().url.params
    assert params["cid"] == "42"
    assert params["qn"] == "127"
    assert params["fnval"] == "4048"
    assert params["drm_tech_type"] == "2"
    assert params["from_client"] == "BROWSER"


def test_playurl_bangumi_drm_falls_back_to_v1() -> None:
    router = Router()
    router.add(
        "/pgc/player/web/v2/playurl",
        {"code": 0, "result": {"is_drm": True, "video_info": {}}},
    )
    v1_data = {"dash": {"video": ["v1"]}}
    router.add("/pgc/player/web/playurl", {"code": 0, "data": v1_data})
    client = make_client(router)
    assert client.get_playurl_bangumi(cid=42, ep_id=123) == v1_data

    v1_req = router.last()
    assert v1_req.url.path == "/pgc/player/web/playurl"
    params = v1_req.url.params
    assert params["drm_tech_type"] == "2"
    assert "from_client" not in params  # 降级 v1 去掉 from_client
    assert params["qn"] == "127"


def test_playurl_bangumi_region_limit_message() -> None:
    router = Router()
    router.add("/pgc/player/web/v2/playurl", {"code": -10403, "message": "区域限制"})
    client = make_client(router)
    with pytest.raises(BiliApiError) as ei:
        client.get_playurl_bangumi(cid=42, ep_id=123)
    assert ei.value.code == -10403
    assert "地区限制" in str(ei.value)
    assert "代理" in str(ei.value)


def test_playurl_cheese_params_and_not_purchased() -> None:
    router = Router()
    router.add("/pugv/player/web/playurl", {"code": 0, "data": {"dash": {}}})
    client = make_client(router)
    client.get_playurl_cheese(ep_id=777)

    params = router.last().url.params
    assert params["ep_id"] == "777"
    assert params["qn"] == "127"
    assert params["fnval"] == "4048"
    assert params["drm_tech_type"] == "2"

    router.add("/pugv/player/web/playurl", {"code": -403, "message": "无权限"})
    with pytest.raises(BiliApiError) as ei:
        client.get_playurl_cheese(ep_id=777)
    assert "购买" in str(ei.value)


# ---------- 媒体分片与长度探测 ----------

def test_media_chunk_requires_206() -> None:
    router = Router()
    router.add(
        "/media/file.m4s",
        httpx.Response(200, content=b"full"),
        host="cdn.example.com",
    )
    client = make_client(router)
    with pytest.raises(MediaChunkError) as ei:
        client.get_media_chunk("https://cdn.example.com/media/file.m4s", 0, 9)
    assert "206" in str(ei.value)


def test_media_chunk_ok() -> None:
    router = Router()
    router.add(
        "/media/file.m4s",
        httpx.Response(206, content=b"0123456789"),
        host="cdn.example.com",
    )
    client = make_client(router)
    data = client.get_media_chunk("https://cdn.example.com/media/file.m4s", 2, 5)
    assert data == b"0123456789"
    assert router.last().headers["Range"] == "bytes=2-5"


def test_media_chunk_retry_same_url() -> None:
    attempts = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise httpx.ConnectError("transient", request=request)
        return httpx.Response(206, content=b"ok")

    router = Router()
    router.add("/media/file.m4s", flaky, host="cdn.example.com")
    client = make_client(router)
    assert client.get_media_chunk("https://cdn.example.com/media/file.m4s", 0, 1) == b"ok"
    assert attempts["n"] == 3


def test_media_chunk_retry_exhausted_raises() -> None:
    attempts = {"n": 0}

    def dead(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        raise httpx.ConnectError("down", request=request)

    router = Router()
    router.add("/media/file.m4s", dead, host="cdn.example.com")
    client = make_client(router)
    with pytest.raises(httpx.TransportError):
        client.get_media_chunk("https://cdn.example.com/media/file.m4s", 0, 1)
    assert attempts["n"] == 4  # 首次 + 3 次重试


def test_content_length_via_head() -> None:
    router = Router()

    def head_only(request: httpx.Request) -> httpx.Response:
        assert request.method == "HEAD"
        return httpx.Response(200, headers={"Content-Length": "12345"})

    router.add("/media/file.m4s", head_only, host="cdn.example.com")
    client = make_client(router)
    assert client.get_content_length("https://cdn.example.com/media/file.m4s") == 12345


def test_content_length_fallback_to_range() -> None:
    router = Router()

    def responder(request: httpx.Request) -> httpx.Response:
        if request.method == "HEAD":
            return httpx.Response(405)
        assert request.method == "GET"
        assert request.headers["Range"] == "bytes=0-0"
        return httpx.Response(206, headers={"Content-Range": "bytes 0-0/9999"})

    router.add("/media/file.m4s", responder, host="cdn.example.com")
    client = make_client(router)
    assert client.get_content_length("https://cdn.example.com/media/file.m4s") == 9999


def test_content_length_returns_none_on_failure() -> None:
    router = Router()  # 全部 404
    client = make_client(router)
    assert client.get_content_length("https://cdn.example.com/media/file.m4s") is None


# ---------- 弹幕分段 ----------

def test_danmaku_segments_six_minute_split() -> None:
    router = Router()
    seen_index: list[int] = []

    def seg_responder(request: httpx.Request) -> httpx.Response:
        seen_index.append(int(request.url.params["segment_index"]))
        assert request.url.params["type"] == "1"
        assert request.url.params["oid"] == "42"
        assert request.url.params["pid"] == "1"
        return httpx.Response(200, content=b"seg%d" % seen_index[-1])

    router.add("/x/v2/dm/web/seg.so", seg_responder)
    client = make_client(router)
    segs = client.get_danmaku_segments(aid=1, cid=42, duration_sec=1000)

    # ceil(1000/360) = 3 段
    assert sorted(seen_index) == [1, 2, 3]
    assert segs == [b"seg1", b"seg2", b"seg3"]


def test_danmaku_segments_zero_duration() -> None:
    client = make_client(Router())
    assert client.get_danmaku_segments(aid=1, cid=42, duration_sec=0) == []


def test_danmaku_decode_placeholder() -> None:
    from bili_dl.client import decode_danmaku_segment

    assert decode_danmaku_segment(b"protobuf-body") == []


# ---------- 字幕 / 封面 / 跳过段 ----------

def test_subtitle_list_from_player_info() -> None:
    router = Router()
    subs = [{"lan": "zh-CN", "subtitle_url": "//example.com/sub.json"}]
    router.add(
        "/x/player/wbi/v2",
        {"code": 0, "data": {"subtitle": {"subtitles": subs}}},
    )
    client = make_client(router)
    assert client.get_subtitle_list(aid=1, cid=2) == subs


def test_fetch_subtitle() -> None:
    router = Router()
    body = {"body": [{"from": 0, "to": 1, "content": "hi"}]}
    router.add("/sub.json", body, host="example.com")
    client = make_client(router)
    assert client.fetch_subtitle("https://example.com/sub.json") == body


@pytest.mark.parametrize(
    "content_type, expected_ext",
    [
        ("image/png", "png"),
        ("image/webp", "webp"),
        ("image/avif", "avif"),
        ("image/jpeg", "jpg"),
        ("application/octet-stream", "jpg"),
    ],
)
def test_fetch_cover_ext(content_type: str, expected_ext: str) -> None:
    router = Router()
    router.add(
        "/cover.jpg",
        httpx.Response(200, content=b"img", headers={"Content-Type": content_type}),
        host="example.com",
    )
    client = make_client(router)
    data, ext = client.fetch_cover("https://example.com/cover.jpg")
    assert data == b"img"
    assert ext == expected_ext


def test_skip_segments_404_returns_empty() -> None:
    router = Router()
    router.add("/api/skipSegments", None, host="bsbsb.top")
    client = make_client(router)
    assert client.get_skip_segments("BV1xx411c7mD", 42) == []


def test_skip_segments_ok() -> None:
    router = Router()
    router.add(
        "/api/skipSegments",
        [
            {"startTime": 10, "endTime": 25, "category": "sponsor"},
            {"startTime": 60, "endTime": 70, "category": "selfpromo"},
        ],
        host="bsbsb.top",
    )
    client = make_client(router)
    segs = client.get_skip_segments("BV1xx411c7mD", 42)

    assert segs == [(10, 25, "sponsor"), (60, 70, "selfpromo")]
    req = router.last()
    assert req.url.params["videoID"] == "BV1xx411c7mD"
    assert req.url.params["cid"] == "42"
    assert req.url.params["actionType"] == "skip"


# ---------- DASH 流解析（backup_url 进 MediaStream） ----------

def test_parse_media_streams() -> None:
    dash = {
        "video": [
            {
                "id": 64,
                "codecs": "avc1.640800",
                "bandwidth": 2000000,
                "size": 1048576,
                "base_url": "https://cdn.example.com/v.m4s",
                "backup_url": ["https://backup.example.com/v.m4s"],
            }
        ],
        "audio": [
            {
                "id": 30280,
                "bandwidth": 320000,
                "base_url": "https://cdn.example.com/a.m4s",
                "backup_url": [],
            }
        ],
    }
    videos, audios = parse_media_streams(dash)

    assert len(videos) == 1 and len(audios) == 1
    v, a = videos[0], audios[0]
    assert v.url == "https://cdn.example.com/v.m4s"
    assert v.backup_urls == ["https://backup.example.com/v.m4s"]
    assert v.codec == "avc1.640800"
    assert v.quality_id == 64
    assert v.bandwidth == 2000000
    assert v.size_hint == 1048576
    assert a.url == "https://cdn.example.com/a.m4s"
    assert a.backup_urls == []
    assert a.size_hint is None
