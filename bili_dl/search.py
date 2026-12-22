"""统一入口：URL/ID 识别分流（BV/av/ep/ss/uid/fid/cheese），脏输入抛 ValueError。"""
from __future__ import annotations

import re

from .models import SearchTarget

_BV_FULL = re.compile(r"BV1[0-9A-Za-z]{9}")
_AV_FULL = re.compile(r"av\d+")
_EP_SS_FULL = re.compile(r"(ep|ss)(\d+)")
_DIGITS_FULL = re.compile(r"\d+")

# URL 形态（宽松匹配查询参数与结尾斜杠）
_VIDEO_URL_RE = re.compile(r"(?:www\.)?bilibili\.com/video/(BV1[0-9A-Za-z]{9}|av(\d+))", re.IGNORECASE)
_B23_VIDEO_URL_RE = re.compile(r"b23\.tv/(BV1[0-9A-Za-z]{9}|av(\d+))")
_BANGUMI_URL_RE = re.compile(r"bilibili\.com/bangumi/play/(ep|ss)(\d+)", re.IGNORECASE)
_CHEESE_URL_RE = re.compile(r"bilibili\.com/cheese/play/(ep|ss)(\d+)", re.IGNORECASE)
_SPACE_URL_RE = re.compile(r"space\.bilibili\.com/(\d+)")
_FAV_URL_RE = re.compile(r"space\.bilibili\.com/\d+/favlist\b[^#]*\bfid=(\d+)")


def _require_digits(value: str, label: str) -> None:
    if not value.isdigit():
        raise ValueError(f"无效的{label}编号: {value!r}")


def parse(target: str, *, hint: str | None = None) -> SearchTarget:
    """识别下载目标并分流。

    支持形态：
    - 视频：BV 号 / av 号（裸 ID、bilibili.com/video、b23.tv 链接）
    - 番剧：ep/ss（裸 ID、bilibili.com/bangumi 链接）；默认按番剧处理
    - 课程：bilibili.com/cheese 链接、``cheese:ep123`` 前缀，
      或 ``hint="cheese"`` 显式指定（课程与番剧共享 ep/ss 形态）
    - UP 主：裸数字 uid、``uid:123`` 前缀、space.bilibili.com 链接
    - 收藏夹：``fid:123`` 前缀、space.bilibili.com/.../favlist?fid=123 链接

    无法识别的输入抛 ValueError（中文错误信息）。
    """
    original = target
    text = (target or "").strip()
    if not text:
        raise ValueError("下载目标不能为空")

    kind_hint = hint
    if kind_hint is not None and kind_hint not in {"bangumi", "cheese"}:
        raise ValueError(f"无效的提示类型: {hint!r}（只支持 bangumi/cheese）")

    # cheese: 前缀显式指定课程
    if text.lower().startswith("cheese:"):
        kind_hint = "cheese"
        text = text.split(":", 1)[1].strip()
        if not text:
            raise ValueError(f"无法识别的下载目标: {original!r}")

    # 显式前缀：uid:/user:/fid:/fav:
    prefixed = re.fullmatch(r"(uid|user|fid|fav)[:：](\S+)", text, re.IGNORECASE)
    if prefixed:
        label = prefixed.group(1).lower()
        value = prefixed.group(2)
        if label in ("uid", "user"):
            _require_digits(value, "uid")
            return SearchTarget("user", value, original)
        _require_digits(value, "fid")
        return SearchTarget("fav", value, original)

    # URL 形态（cheese 优先于 bangumi，favlist 优先于普通空间链接）
    if (m := _CHEESE_URL_RE.search(text)) :
        return SearchTarget("cheese", f"{m.group(1).lower()}{m.group(2)}", original)
    if m := _BANGUMI_URL_RE.search(text):
        return SearchTarget("bangumi", f"{m.group(1).lower()}{m.group(2)}", original)
    if m := _FAV_URL_RE.search(text):
        return SearchTarget("fav", m.group(1), original)
    if m := _SPACE_URL_RE.search(text):
        return SearchTarget("user", m.group(1), original)
    if m := _VIDEO_URL_RE.search(text):
        if kind_hint == "cheese":
            raise ValueError("课程(cheese)目标只接受 ep/ss 编号")
        token = m.group(1)
        return SearchTarget("video", token if token.lower().startswith("bv") else f"av{m.group(2)}", original)
    if m := _B23_VIDEO_URL_RE.search(text):
        if kind_hint == "cheese":
            raise ValueError("课程(cheese)目标只接受 ep/ss 编号")
        token = m.group(1)
        return SearchTarget("video", token if token.lower().startswith("bv") else f"av{m.group(2)}", original)

    # 裸 ID 形态
    if _BV_FULL.fullmatch(text):
        if kind_hint == "cheese":
            raise ValueError("课程(cheese)目标只接受 ep/ss 编号")
        return SearchTarget("video", text, original)
    if _AV_FULL.fullmatch(text):
        if kind_hint == "cheese":
            raise ValueError("课程(cheese)目标只接受 ep/ss 编号")
        return SearchTarget("video", text, original)
    if m := _EP_SS_FULL.fullmatch(text):
        kind = "cheese" if kind_hint == "cheese" else "bangumi"
        return SearchTarget(kind, f"{m.group(1).lower()}{m.group(2)}", original)
    if _DIGITS_FULL.fullmatch(text):
        if kind_hint == "cheese":
            raise ValueError("课程(cheese)目标只接受 ep/ss 编号")
        return SearchTarget("user", text, original)

    raise ValueError(
        f"无法识别的下载目标: {original!r}"
        "（支持 BV/av/ep/ss/uid/fid 或对应 B 站链接，课程可用 cheese: 前缀）"
    )
