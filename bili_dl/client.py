"""B 站 API 协议封装：三个客户端档位（API/媒体/探测）与全部接口调用。

端点与参数严格按设计文档第七节参数表；BiliResp 兼容 data/result 别名。
"""
from __future__ import annotations

import math
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx

from .models import MediaStream

# 统一伪装 Chrome UA + Referer（照搬原项目，Cookie 只带 SESSDATA）
CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
)
REFERER = "https://www.bilibili.com/"

# 三个客户端档位（照搬源码行为）
API_TIMEOUT_SEC = 3.0           # API 客户端超时
API_RETRY_TOTAL_SEC = 5.0       # API 客户端总重试时长上限
MEDIA_MAX_RETRIES = 3           # 媒体客户端同 URL 重试次数
PROBE_TIMEOUT_SEC = 5.0         # 探测客户端超时（不重试）

_VIEW_URL = "https://api.bilibili.com/x/web-interface/view"
_PGC_SEASON_URL = "https://api.bilibili.com/pgc/view/web/season"
_PUGV_SEASON_URL = "https://api.bilibili.com/pugv/view/web/season"
_PLAYURL_NORMAL_URL = "https://api.bilibili.com/x/player/wbi/playurl"
_PLAYURL_BANGUMI_V2_URL = "https://api.bilibili.com/pgc/player/web/v2/playurl"
_PLAYURL_BANGUMI_V1_URL = "https://api.bilibili.com/pgc/player/web/playurl"
_PLAYURL_CHEESE_URL = "https://api.bilibili.com/pugv/player/web/playurl"
_PLAYER_INFO_URL = "https://api.bilibili.com/x/player/wbi/v2"
_DANMAKU_SEG_URL = "https://api.bilibili.com/x/v2/dm/web/seg.so"
_SKIP_SEGMENTS_URL = "https://bsbsb.top/api/skipSegments"


def cookie_header(sessdata: str) -> str:
    """把配置里的 sessdata 字段归一化为 Cookie 头。

    exe 配置里可能存的是整条 Cookie 串（含 buvid3/SESSDATA/bili_jct 等），
    也可能只是纯 SESSDATA 值；前者直接当 Cookie 头用，后者包一层 SESSDATA=。
    """
    s = sessdata.strip().rstrip(";")
    if not s:
        return ""
    if "SESSDATA=" in s:
        return s
    return f"SESSDATA={s}"
_SPACE_SEARCH_URL = "https://api.bilibili.com/x/space/wbi/arc/search"
_FAV_FOLDERS_URL = "https://api.bilibili.com/x/v3/fav/folder/created/list-all"
_FAV_LIST_URL = "https://api.bilibili.com/x/v3/fav/resource/list"
_WATCHLATER_URL = "https://api.bilibili.com/x/v2/history/toview"
_HISTORY_SEARCH_URL = "https://api.bilibili.com/x/web-interface/history/search"
_BANGUMI_FOLLOW_URL = "https://api.bilibili.com/x/space/bangumi/follow/list"


class BiliApiError(Exception):
    """B 站接口返回非 0 code。"""

    def __init__(self, code: int, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"接口返回错误(code={code}): {message}")


class MediaChunkError(Exception):
    """媒体分片响应状态码异常（期望 206）。"""


def decode_danmaku_segment(body: bytes) -> list[dict]:
    """弹幕 protobuf 解码骨架（占位实现）。

    按契约 client 层只负责拿到原始 bytes 分段并原样返回（见
    ``BiliClient.get_danmaku_segments``），protobuf 解码主体归
    ``danmaku.decode_seg``（代理 C）实现，字段表见设计文档第六节：
    DmSegMobileReply{ elems: repeated DanmakuElem }，
    DanmakuElem{ id=1, progress=2, mode=3, fontsize=4, color=5, content=7 }。
    """
    return []


class BiliClient:
    """B 站 API 客户端（协议层唯一入口）。

    三个内部 HTTP 客户端档位：
    - API：3 秒超时、指数退避、总重试时长上限 5 秒；
    - 媒体：无超时、同 URL 重试 3 次；
    - 探测：5 秒超时、不重试。
    """

    def __init__(
        self,
        sessdata: str = "",
        proxy: str | None = None,
        transport: httpx.BaseTransport | None = None,
        retry_backoff_base: float = 1.0,
    ) -> None:
        self._sessdata = sessdata
        self._backoff_base = retry_backoff_base
        headers = self._base_headers()

        def make_client(timeout: float | None) -> httpx.Client:
            kwargs: dict[str, Any] = {
                "timeout": timeout,
                "headers": headers,
                "follow_redirects": True,
            }
            if transport is not None:
                kwargs["transport"] = transport
            else:
                kwargs["http2"] = True  # 必须启用 http2，否则静默降级 1.1
            if proxy:
                kwargs["proxy"] = proxy
            return httpx.Client(**kwargs)

        self._api = make_client(API_TIMEOUT_SEC)
        self._media = make_client(None)
        self._probe = make_client(PROBE_TIMEOUT_SEC)

    def close(self) -> None:
        self._api.close()
        self._media.close()
        self._probe.close()

    def __enter__(self) -> BiliClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # ---------- 内部工具 ----------

    def _base_headers(self) -> dict[str, str]:
        headers = {"User-Agent": CHROME_UA, "Referer": REFERER}
        if self._sessdata:
            headers["Cookie"] = cookie_header(self._sessdata)
        return headers

    def _api_get(self, url: str, params: dict[str, Any] | None = None) -> httpx.Response:
        """API 客户端：指数退避重试，总重试时长上限 5 秒。"""
        deadline = time.monotonic() + API_RETRY_TOTAL_SEC
        attempt = 0
        while True:
            try:
                return self._api.get(url, params=params)
            except httpx.TransportError:
                now = time.monotonic()
                if now >= deadline:
                    raise
                time.sleep(min(self._backoff_base * (2**attempt), deadline - now))
                attempt += 1

    def _media_get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
        """媒体客户端：无超时，同一 URL 重试 3 次。"""
        last_exc: Exception | None = None
        for _ in range(MEDIA_MAX_RETRIES + 1):
            try:
                return self._media.get(url, headers=headers)
            except httpx.TransportError as exc:
                last_exc = exc
        raise last_exc  # type: ignore[misc]

    def _request_bili(self, url: str, params: dict[str, Any]) -> Any:
        """请求 B 站 JSON 接口并取 data（兼容 result 别名），code != 0 抛错。"""
        resp = self._api_get(url, params)
        if resp.status_code != 200:
            raise BiliApiError(-1, f"预料之外的状态码({resp.status_code}): {resp.text[:200]}")
        body = resp.json()
        code = body.get("code", -1)
        if code != 0:
            raise BiliApiError(int(code), str(body.get("message") or body.get("msg") or ""))
        if body.get("data") is not None:
            return body["data"]
        return body.get("result")

    @staticmethod
    def _require(condition: bool, message: str) -> None:
        if not condition:
            raise ValueError(message)

    # ---------- 信息接口 ----------

    def get_normal_info(self, bvid: str | None = None, aid: int | None = None) -> dict:
        """普通视频信息（view 接口原始 data）。bvid/aid 二选一。"""
        self._require(bool(bvid) != (aid is not None), "get_normal_info 需要 bvid 或 aid 二选一")
        params: dict[str, Any] = {"bvid": bvid} if bvid else {"aid": aid}
        data = self._request_bili(_VIEW_URL, params)
        return dict(data)

    def get_bangumi_info(self, ep_id: int | None = None, season_id: int | None = None) -> dict:
        """番剧信息（pgc/view/web/season 原始 data）。ep_id/season_id 二选一。"""
        self._require(bool(ep_id) != (season_id is not None), "get_bangumi_info 需要 ep_id 或 season_id 二选一")
        params: dict[str, Any] = {"ep_id": ep_id} if ep_id else {"season_id": season_id}
        data = self._request_bili(_PGC_SEASON_URL, params)
        return dict(data)

    def get_cheese_info(self, ep_id: int | None = None, season_id: int | None = None) -> dict:
        """课程信息（pugv/view/web/season 原始 data）。ep_id/season_id 二选一。"""
        self._require(bool(ep_id) != (season_id is not None), "get_cheese_info 需要 ep_id 或 season_id 二选一")
        params: dict[str, Any] = {"ep_id": ep_id} if ep_id else {"season_id": season_id}
        data = self._request_bili(_PUGV_SEASON_URL, params)
        return dict(data)

    def get_player_info(self, aid: int, cid: int) -> dict:
        """播放器信息 v2（含 view_points、字幕列表）。"""
        data = self._request_bili(_PLAYER_INFO_URL, {"aid": aid, "cid": cid})
        return dict(data)

    # ---------- playurl（参数严格按设计文档第七节） ----------

    def get_playurl_normal(self, bvid: str, cid: int) -> dict:
        """普通视频播放地址：qn=127、fnval=4048、不发送 platform 参数。"""
        params = {"bvid": bvid, "cid": cid, "qn": 127, "fnval": 4048}
        data = self._request_bili(_PLAYURL_NORMAL_URL, params)
        return dict(data)

    def get_playurl_bangumi(self, cid: int, ep_id: int | None = None) -> dict:
        """番剧播放地址：v2 优先，is_drm 降级 v1（去掉 from_client）。

        返回非 DRM 时 v2 的 video_info，DRM 降级时返回 v1 的 data。
        """
        v2_params = {
            "cid": cid,
            "qn": 127,
            "fnval": 4048,
            "drm_tech_type": 2,
            "from_client": "BROWSER",
        }
        try:
            result = self._request_bili(_PLAYURL_BANGUMI_V2_URL, v2_params)
        except BiliApiError as exc:
            if exc.code == -10403:
                raise BiliApiError(-10403, "地区限制，请使用代理或切换线路后重试") from exc
            raise
        result = result if isinstance(result, dict) else {}
        if result.get("is_drm"):
            v1_params = {"cid": cid, "qn": 127, "fnval": 4048, "drm_tech_type": 2}
            try:
                return dict(self._request_bili(_PLAYURL_BANGUMI_V1_URL, v1_params))
            except BiliApiError as exc:
                if exc.code == -10403:
                    raise BiliApiError(-10403, "地区限制，请使用代理或切换线路后重试") from exc
                raise
        video_info = result.get("video_info", result)
        return dict(video_info)

    def get_playurl_cheese(self, ep_id: int) -> dict:
        """课程播放地址：qn=127、fnval=4048、drm_tech_type=2。"""
        params = {"ep_id": ep_id, "qn": 127, "fnval": 4048, "drm_tech_type": 2}
        try:
            data = self._request_bili(_PLAYURL_CHEESE_URL, params)
        except BiliApiError as exc:
            if exc.code == -403:
                raise BiliApiError(-403, "没有观看权限，请先购买") from exc
            raise
        return dict(data)

    # ---------- 媒体探测与分片 ----------

    def get_content_length(self, url: str) -> int | None:
        """探测内容总大小：HEAD 优先，失败降级 Range: bytes=0-0。

        两条路径都失败时返回 None（调用方据此丢弃该候选线路）。
        """
        try:
            resp = self._probe.head(url)
        except httpx.TransportError:
            resp = None
        if resp is not None and resp.status_code == 200:
            length = self._parse_int(resp.headers.get("Content-Length"))
            if length is not None:
                return length

        try:
            resp = self._probe.get(url, headers={"Range": "bytes=0-0"})
        except httpx.TransportError:
            return None
        if resp.status_code == 206:
            content_range = resp.headers.get("Content-Range", "")
            _, _, total = content_range.partition("/")
            return self._parse_int(total)
        if resp.status_code == 200:
            return self._parse_int(resp.headers.get("Content-Length"))
        return None

    def get_media_chunk(self, url: str, start: int, end: int) -> bytes:
        """拉取一个分片（含端偏移），响应必须是 206。"""
        resp = self._media_get(url, headers={"Range": f"bytes={start}-{end}"})
        if resp.status_code != 206:
            raise MediaChunkError(
                f"媒体分片响应状态码异常({resp.status_code})，期望 206: {url}"
            )
        return resp.content

    # ---------- 弹幕 / 字幕 / 封面 / 跳过段 ----------

    def get_danmaku_segments(self, aid: int, cid: int, duration_sec: int) -> list[bytes]:
        """按 6 分钟分段（div_ceil(360)）并发拉取弹幕 protobuf 原始分段。

        按契约返回原始 bytes 列表（段序号升序），protobuf 解码交由
        ``danmaku.decode_seg``（代理 C）完成。
        """
        seg_count = math.ceil(duration_sec / 360) if duration_sec > 0 else 0
        if seg_count <= 0:
            return []

        def fetch(segment_index: int) -> bytes:
            resp = self._api_get(
                _DANMAKU_SEG_URL,
                {"type": 1, "oid": cid, "pid": aid, "segment_index": segment_index},
            )
            if resp.status_code != 200:
                raise BiliApiError(
                    -1, f"弹幕分段拉取失败(第 {segment_index} 段): 状态码 {resp.status_code}"
                )
            return resp.content

        with ThreadPoolExecutor(max_workers=min(seg_count, 8)) as pool:
            return list(pool.map(fetch, range(1, seg_count + 1)))

    def get_subtitle_list(self, aid: int, cid: int) -> list[dict]:
        """CC 字幕列表（来自播放器信息 v2 的 subtitle.subtitles）。"""
        data = self.get_player_info(aid, cid)
        subtitle = data.get("subtitle") or {}
        subs = subtitle.get("subtitles") or []
        return [dict(s) for s in subs]

    @staticmethod
    def _absolutize(url: str) -> str:
        """相对地址补全：// 开头补 https:，/ 开头补 aisubtitle.hdslb.com 域名。"""
        url = str(url)
        if url.startswith("//"):
            return "https:" + url
        if url.startswith("/"):
            return "https://aisubtitle.hdslb.com" + url
        return url

    def fetch_subtitle(self, url: str) -> dict:
        """下载字幕 JSON（bcc）。相对路径需补全域名（2026-10-16 验收发现 AI 字幕返回 /bfs/... 相对路径）。"""
        resp = self._api_get(self._absolutize(url))
        if resp.status_code != 200:
            raise BiliApiError(-1, f"字幕下载失败: 状态码 {resp.status_code}")
        result: dict = resp.json()
        return result

    def fetch_cover(self, url: str) -> tuple[bytes, str]:
        """下载封面，按 Content-Type 推断扩展名（默认 jpg）。"""
        resp = self._api_get(self._absolutize(url))
        if resp.status_code != 200:
            raise BiliApiError(-1, f"封面下载失败: 状态码 {resp.status_code}")
        content_type = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
        ext = {"image/png": "png", "image/webp": "webp", "image/avif": "avif"}.get(
            content_type, "jpg"
        )
        return resp.content, ext

    def get_skip_segments(self, bvid: str, cid: int) -> list[tuple[int, int, str]]:
        """广告跳过段（bsbsb.top），404 静默返回空列表。

        返回 (start_sec, end_sec, category) 元组列表。
        """
        resp = self._api_get(
            _SKIP_SEGMENTS_URL,
            {"videoID": bvid, "actionType": "skip", "cid": cid},
        )
        if resp.status_code == 404:
            return []
        if resp.status_code != 200:
            raise BiliApiError(-1, f"跳过段获取失败: 状态码 {resp.status_code}")
        segments: list[tuple[int, int, str]] = []
        for item in resp.json():
            if "segment" in item:
                start, end = item["segment"][0], item["segment"][1]
            else:
                start, end = item.get("startTime"), item.get("endTime")
            title = str(item.get("category") or item.get("title") or "")
            segments.append((int(start), int(end), title))
        return segments

    # ---------- DASH 流解析 ----------

    # ---------- 列表与空间接口（联调补齐，行为参照 bili_client.rs） ----------

    def search_user(self, mid: int, keyword: str = "", page: int = 1) -> dict:
        """UP 主投稿列表：wbi 签名 + dm_img_* 反风控指纹参数（照搬源码）。"""
        import base64
        import random

        from . import wbi as _wbi

        rand_b64 = base64.b64encode(bytes(random.randrange(32, 128) for _ in range(48))).decode()
        dm_img_str = rand_b64[:-2]
        params: list[tuple[str, str]] = [
            ("pn", str(page)),
            ("ps", "42"),
            ("mid", str(mid)),
            ("dm_img_list", "[]"),
            ("dm_img_str", dm_img_str),
            ("dm_cover_img_str", dm_img_str),
            ("dm_img_inter", '{"ds":[],"wh":[0,0,0],"of":[0,0,0]}'),
        ]
        if keyword:
            params.append(("keyword", keyword))
        signed = _wbi.sign(params)
        query = "&".join(
            f"{_wbi.get_url_encoded(k)}={_wbi.get_url_encoded(v)}" for k, v in signed
        )
        resp = self._api_get(f"{_SPACE_SEARCH_URL}?{query}")
        if resp.status_code != 200:
            raise BiliApiError(-1, f"预料之外的状态码({resp.status_code}): {resp.text[:200]}")
        body = resp.json()
        code = int(body.get("code", -1))
        if code != 0:
            raise BiliApiError(code, str(body.get("message") or body.get("msg") or ""))
        return dict(body.get("data") or {})

    def get_fav_folders(self, up_mid: int | None = None) -> list:
        """收藏夹列表；up_mid 为空时按当前登录用户（接口默认行为）。"""
        params: dict[str, Any] = {}
        if up_mid is not None:
            params["up_mid"] = up_mid
        data = self._request_bili(_FAV_FOLDERS_URL, params)
        return list(data) if isinstance(data, list) else []

    def get_fav_videos(self, media_id: int, page: int = 1, page_size: int = 36) -> dict:
        """收藏夹内容列表（platform=web，与源码一致）。"""
        data = self._request_bili(_FAV_LIST_URL, {
            "media_id": media_id,
            "pn": page,
            "ps": page_size,
            "platform": "web",
        })
        return dict(data) if isinstance(data, dict) else {}

    def get_watchlater(self, page: int = 1, page_size: int = 20) -> dict:
        """稍后再看列表。"""
        data = self._request_bili(_WATCHLATER_URL, {"ps": page_size, "pn": page})
        return dict(data) if isinstance(data, dict) else {}

    def get_history(self, keyword: str = "", page: int = 1) -> dict:
        """历史记录搜索（business=archive，与源码一致）。"""
        data = self._request_bili(_HISTORY_SEARCH_URL, {
            "pn": page,
            "keyword": keyword,
            "business": "archive",
        })
        return dict(data) if isinstance(data, dict) else {}

    def get_bangumi_follow(
        self, vmid: int, page: int = 1, page_size: int = 24, follow_status: int = 2
    ) -> dict:
        """追番/追剧列表（type=1 番剧）。"""
        data = self._request_bili(_BANGUMI_FOLLOW_URL, {
            "vmid": vmid,
            "type": 1,
            "pn": page,
            "ps": page_size,
            "follow_status": follow_status,
        })
        return dict(data) if isinstance(data, dict) else {}

    @staticmethod
    def _parse_int(value: Any) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _to_stream(item: dict) -> MediaStream:
        return MediaStream(
            url=str(item.get("base_url", "")),
            backup_urls=[str(u) for u in (item.get("backup_url") or [])],
            codec=str(item.get("codecs", "")),
            quality_id=int(item.get("id", 0)),
            bandwidth=int(item.get("bandwidth", 0)),
            size_hint=BiliClient._parse_int(item.get("size")),
        )


def parse_media_streams(dash: dict) -> tuple[list[MediaStream], list[MediaStream]]:
    """从 DASH 响应解析视频/音频流，base_url 与 backup_url 列表一并放入 MediaStream。"""
    videos = [BiliClient._to_stream(v) for v in dash.get("video", [])]
    audios = [BiliClient._to_stream(a) for a in dash.get("audio", [])]
    return videos, audios
