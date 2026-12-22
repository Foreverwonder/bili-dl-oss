"""共享数据类（接口契约冻结版，见设计文档第六节）。

本文件由主会话预先创建并冻结，任何代理不得直接修改；
如需变更字段，必须回报主会话统一修订。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class MediaStream:
    """一条 DASH 流（视频或音频）。"""

    url: str
    backup_urls: list[str] = field(default_factory=list)
    codec: str = ""
    quality_id: int = 0
    bandwidth: int = 0
    size_hint: int | None = None


@dataclass
class ChunkPlan:
    """一个分片计划。start/end 为含端字节偏移。"""

    index: int
    start: int
    end: int


@dataclass
class PostFlags:
    """后处理开关快照（与原项目 Config 开关字段同名）。"""

    auto_merge: bool = True
    embed_chapter: bool = True
    embed_skip: bool = True
    download_xml_danmaku: bool = True
    download_ass_danmaku: bool = True
    download_json_danmaku: bool = True
    download_subtitle: bool = True
    download_cover: bool = True
    download_nfo: bool = True
    download_json: bool = True


@dataclass
class StreamProgress:
    """单条流的下载进度（音视频各自独立续传）。"""

    stream_kind: str  # "video" | "audio"
    selected: MediaStream
    total_size: int | None = None
    completed_chunks: set[int] = field(default_factory=set)


@dataclass
class TaskProgress:
    """下载任务的持久化进度。"""

    task_id: str
    episode_type: str  # "normal" | "bangumi" | "cheese"
    aid: int
    cid: int
    episode_dir: str
    filename: str
    video_task: StreamProgress | None = None
    audio_task: StreamProgress | None = None
    post_flags: PostFlags = field(default_factory=PostFlags)

    def match_key(self, video_quality: str = "", codec_type: str = "", audio_quality: str = "") -> tuple:
        """断点续传匹配键：episode_type+aid+cid+画质+编码+音质。"""
        return (self.episode_type, self.aid, self.cid, video_quality, codec_type, audio_quality)


@dataclass
class PostprocessInput:
    """后处理总入口的输入。"""

    video_path: Path | None
    audio_path: Path | None
    chapters: list[tuple[int, int, str]]  # (start_sec, end_sec, title)
    skip_segments: list[tuple[int, int, str]]
    danmaku_xml: Path | None
    subtitle_srt: Path | None
    cover_bytes: tuple[bytes, str] | None  # (数据, 扩展名)
    nfo_meta: dict | None
    flags: PostFlags


@dataclass
class FmtParams:
    """命名模板变量（字段名与源码 FmtParams 完全一致）。"""

    task_id: str
    episode_type: str
    aid: int
    bvid: str | None
    cid: int
    ep_id: int | None
    duration: int
    pub_ts: int
    collection_title: str
    episode_title: str
    episode_order: int
    part_title: str | None
    part_order: int | None
    up_name: str | None
    up_uid: int | None
    create_ts: int
    video_quality: str
    codec_type: str
    audio_quality: str


@dataclass
class SearchTarget:
    """统一解析结果。kind in {"video","bangumi","cheese","user","fav"}。"""

    kind: str
    id: str
    raw: str = ""


@dataclass
class CanvasConfig:
    """弹幕 ass 渲染样式（与源码 CanvasConfig 一致，13 项）。"""

    duration: float = 15.0
    width: int = 1280
    height: int = 720
    font: str = "黑体"
    font_size: int = 25
    width_ratio: float = 1.2
    horizontal_gap: float = 20.0
    lane_size: int = 32
    float_percentage: float = 0.5
    alpha: float = 0.7
    bold: bool = False
    outline: float = 0.8
    time_offset: float = 0.0
