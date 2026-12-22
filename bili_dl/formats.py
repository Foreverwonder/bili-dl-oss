"""DASH 流选择：画质 → 编码 → 音频三级优先级匹配（净室复刻原项目行为）。

契约见设计文档第六节：
  select(dash, quality_priority, codec_priority, audio_priority) -> (video: MediaStream, audio: MediaStream)
  available_formats(dash) -> dict    # 供 info 命令展示

`dash` 参数兼容两种输入：playurl 响应的 data（含 "dash" 键）或其 "dash" 子对象。
降级规则：
  - 画质：按优先级列表顺序找第一个有候选的 id；列表耗尽仍未命中则取 DASH 列表第一项；
  - 编码：在命中画质内按优先级找第一个匹配的 codecs；全部未命中则取该画质下第一项；
  - 音频：按优先级列表顺序找第一个有候选的 id；列表耗尽仍未命中则取 DASH 列表第一项。
"""
from __future__ import annotations

from bili_dl.models import MediaStream

# 画质 id 映射（名称 ↔ id），供 CLI --quality 与匹配键归一化使用
QUALITY_ID_MAP: dict[str, int] = {
    "8K": 127,
    "杜比视界": 126,
    "HDR": 125,
    "4K": 120,
    "1080P60": 116,
    "1080P+": 112,
    "1080P": 80,
    "AI修复": 118,
    "720P60": 74,
    "720P": 64,
    "480P": 32,
    "360P": 16,
    "240P": 6,
}
QUALITY_NAMES: dict[int, str] = {v: k for k, v in QUALITY_ID_MAP.items()}

# 音质 id 映射
AUDIO_ID_MAP: dict[str, int] = {
    "HiRes": 30251,
    "杜比": 30250,
    "192K": 30216,
    "132K": 30232,
    "64K": 30280,
}
AUDIO_NAMES: dict[int, str] = {v: k for k, v in AUDIO_ID_MAP.items()}


def codec_family(codec: str) -> str:
    """把 codecs 字符串归一化为 avc / hev / av01 家族标识；无法识别时原样小写返回。"""
    s = (codec or "").lower()
    if "avc" in s:
        return "avc"
    if "hev" in s or "hvc" in s:
        return "hev"
    if "av01" in s or "av1" in s:
        return "av01"
    return s


def _dash_nodes(dash: dict) -> tuple[list[dict], list[dict]]:
    """取出 video / audio 两个原始列表，兼容 data 与 dash 子对象两种入参。"""
    node: object = dash.get("dash") if isinstance(dash, dict) else None
    if not isinstance(node, dict):
        node = dash
    videos = node.get("video") or []  # type: ignore[union-attr]
    audios = node.get("audio") or []  # type: ignore[union-attr]
    return list(videos), list(audios)


def _parse_stream(item: dict) -> MediaStream:
    backups = item.get("backup_url") or []
    if isinstance(backups, str):
        backups = [backups]
    size = item.get("size")
    return MediaStream(
        url=str(item.get("base_url") or ""),
        backup_urls=[str(u) for u in backups],
        codec=str(item.get("codecs") or item.get("codec") or ""),
        quality_id=int(item.get("id") or 0),
        bandwidth=int(item.get("bandwidth") or 0),
        size_hint=int(size) if size is not None else None,
    )


def _to_id(entry: object, mapping: dict[str, int]) -> int | None:
    """优先级条目 → id：支持数字、数字字符串与名称（如 "1080P" / "192K"）。"""
    if isinstance(entry, bool):  # bool 是 int 子类，显式排除
        return None
    if isinstance(entry, int):
        return entry
    s = str(entry).strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    return mapping.get(s)


def _codec_accepted(entry: object, codecs: str) -> bool:
    """编码优先级条目是否命中 codecs 字符串（按家族归一化匹配）。"""
    want = str(entry).strip().lower()
    if not want:
        return True
    family = codec_family(codecs)
    want_family = codec_family(want)
    if family in {"avc", "hev", "av01"} and want_family == family:
        return True
    return want in codecs.lower()


def _select_video(videos: list[MediaStream], quality_priority: list, codec_priority: list) -> MediaStream:
    for entry in quality_priority:
        qid = _to_id(entry, QUALITY_ID_MAP)
        if qid is None:
            continue
        cands = [v for v in videos if v.quality_id == qid]
        if not cands:
            continue
        for codec_entry in codec_priority:
            matched = [v for v in cands if _codec_accepted(codec_entry, v.codec)]
            if matched:
                return matched[0]
        return cands[0]  # 该画质下编码优先级全部未命中，降级取第一个
    return videos[0]  # 画质优先级全部未命中，降级取 DASH 列表第一项（通常为最高画质）


def _select_audio(audios: list[MediaStream], audio_priority: list) -> MediaStream:
    for entry in audio_priority:
        aid = _to_id(entry, AUDIO_ID_MAP)
        if aid is None:
            continue
        cands = [a for a in audios if a.quality_id == aid]
        if cands:
            return cands[0]
    return audios[0]  # 音频优先级全部未命中，降级取 DASH 列表第一项


def select(dash: dict, quality_priority: list, codec_priority: list,
           audio_priority: list) -> tuple[MediaStream, MediaStream]:
    """按画质→编码→音频三级优先级从 DASH JSON 选出 (视频流, 音频流)。"""
    raw_videos, raw_audios = _dash_nodes(dash)
    videos = [_parse_stream(v) for v in raw_videos]
    audios = [_parse_stream(a) for a in raw_audios]
    if not videos:
        raise ValueError("DASH 中没有可用的视频流，无法选择画质")
    if not audios:
        raise ValueError("DASH 中没有可用的音频流，无法选择音质")
    return (
        _select_video(videos, list(quality_priority), list(codec_priority)),
        _select_audio(audios, list(audio_priority)),
    )


def available_formats(dash: dict) -> dict:
    """返回可格式清单（按画质/音质 id 降序分组，含名称与编码列表），供 info 命令展示。"""
    raw_videos, raw_audios = _dash_nodes(dash)

    video_groups: dict[int, dict] = {}
    for item in raw_videos:
        stream = _parse_stream(item)
        group = video_groups.setdefault(
            stream.quality_id,
            {
                "id": stream.quality_id,
                "name": QUALITY_NAMES.get(stream.quality_id, str(stream.quality_id)),
                "codecs": [],
                "bandwidth": 0,
            },
        )
        if stream.codec and stream.codec not in group["codecs"]:
            group["codecs"].append(stream.codec)
        group["bandwidth"] = max(group["bandwidth"], stream.bandwidth)

    audio_groups: dict[int, dict] = {}
    for item in raw_audios:
        stream = _parse_stream(item)
        group = audio_groups.setdefault(
            stream.quality_id,
            {
                "id": stream.quality_id,
                "name": AUDIO_NAMES.get(stream.quality_id, str(stream.quality_id)),
                "codecs": [stream.codec] if stream.codec else [],
                "bandwidth": stream.bandwidth,
            },
        )
        group["bandwidth"] = max(group["bandwidth"], stream.bandwidth)

    return {
        "video": [video_groups[k] for k in sorted(video_groups, reverse=True)],
        "audio": [audio_groups[k] for k in sorted(audio_groups, reverse=True)],
    }


__all__ = [
    "AUDIO_ID_MAP",
    "AUDIO_NAMES",
    "QUALITY_ID_MAP",
    "QUALITY_NAMES",
    "available_formats",
    "codec_family",
    "select",
]
