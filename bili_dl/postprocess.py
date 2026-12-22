"""后处理：ffmpeg 合并、章节/广告段嵌入（FFMETADATA1）、NFO 刮削产物、总入口 run。

纯函数（build_metadata_text / merge_chapters）与 ffmpeg 调用严格分离，保证离线可测。
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as _xml_escape

import httpx

from .danmaku import to_json, xml_to_ass, xml_to_elems
from .models import CanvasConfig, PostprocessInput

logger = logging.getLogger(__name__)

__all__ = [
    "merge", "embed_chapters", "write_nfo", "run",
    "merge_chapters", "build_metadata_text",
]

_FFMPEG_FALLBACK = os.environ.get("BILI_DL_FFMPEG_FALLBACK", "")


# ---------- ffmpeg 路径与命令（命令拼接为纯函数，离线可测） ----------

def _find_ffmpeg() -> str:
    """优先从 PATH 找 ffmpeg，找不到则尝试 BILI_DL_FFMPEG_FALLBACK 环境变量。"""
    found = shutil.which("ffmpeg")
    if found:
        return found
    if _FFMPEG_FALLBACK and Path(_FFMPEG_FALLBACK).exists():
        logger.info("PATH 中未找到 ffmpeg，回退使用指定 ffmpeg：%s", _FFMPEG_FALLBACK)
        return _FFMPEG_FALLBACK
    raise FileNotFoundError(
        "未找到 ffmpeg：请确保 ffmpeg 在 PATH 中，或设置环境变量 BILI_DL_FFMPEG_FALLBACK。"
    )


def _build_merge_cmd(ffmpeg: str, video: Path, audio: Path, out: Path) -> list[str]:
    return [ffmpeg, "-y", "-i", str(video), "-i", str(audio), "-c", "copy", str(out)]


def _build_embed_cmd(ffmpeg: str, video: Path, meta_file: Path, out: Path) -> list[str]:
    return [ffmpeg, "-y", "-i", str(video), "-i", str(meta_file),
            "-map_metadata", "1", "-c", "copy", str(out)]


def _run_ffmpeg(cmd: list[str]) -> None:
    logger.info("执行 ffmpeg：%s", " ".join(cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"ffmpeg 执行失败（退出码 {proc.returncode}）：{proc.stderr[-2000:]}"
        )


# ---------- 纯函数：章节合并与 FFMETADATA1 文本生成 ----------

def merge_chapters(
    chapters: list[tuple[int, int, str]],
    skip_segments: list[tuple[int, int, str]],
) -> list[tuple[int, int, str]]:
    """章节列表与跳过段合并：新段（skip）覆盖旧段的重叠区、旧段剩余部分保留，
    结果按 start 升序。相邻相接不算重叠。"""
    result: list[tuple[int, int, str]] = sorted(chapters, key=lambda c: c[0])
    for ns, ne, ntitle in skip_segments:
        next_result: list[tuple[int, int, str]] = []
        for s, e, t in result:
            if ne <= s or ns >= e:  # 无重叠
                next_result.append((s, e, t))
                continue
            if s < ns:
                next_result.append((s, ns, t))
            if ne < e:
                next_result.append((ne, e, t))
        next_result.append((ns, ne, ntitle))
        result = sorted(next_result, key=lambda c: c[0])
    return result


def build_metadata_text(
    chapters: list[tuple[int, int, str]],
    total_duration: int | None = None,
) -> str:
    """生成 FFMETADATA1 文本：头部 ;FFMETADATA1，每章 [CHAPTER] TIMEBASE=1/1
    START/END/title（时间单位秒）；空隙用标题为单个空格的段补齐，
    尾段补到 total_duration（缺省时不补尾）。
    """
    chapters = sorted(chapters, key=lambda c: c[0])
    padded: list[tuple[int, int, str]] = []
    prev_end = 0
    for s, e, t in chapters:
        if s > prev_end:  # 开头/中间空隙补单个空格标题段
            padded.append((prev_end, s, " "))
        padded.append((s, e, t))
        prev_end = max(prev_end, e)
    if total_duration is not None and prev_end < total_duration:  # 尾段补齐
        padded.append((prev_end, total_duration, " "))

    lines = [";FFMETADATA1"]
    for s, e, t in padded:
        lines.append("[CHAPTER]")
        lines.append("TIMEBASE=1/1")
        lines.append(f"START={s}")
        lines.append(f"END={e}")
        lines.append(f"title={t}")
    return "\n".join(lines) + "\n"


# ---------- ffmpeg 实际调用（集成阶段测试） ----------

def merge(video: Path, audio: Path, out: Path) -> Path:
    """音视频合并：ffmpeg -i video -i audio -c copy out。"""
    ffmpeg = _find_ffmpeg()
    out.parent.mkdir(parents=True, exist_ok=True)
    _run_ffmpeg(_build_merge_cmd(ffmpeg, video, audio, out))
    return out


def embed_chapters(
    video: Path,
    chapters: list[tuple[int, int, str]],
    out: Path,
    total_duration: int | None = None,
) -> Path:
    """把章节元数据写入视频：生成 FFMETADATA1 临时文件后
    ffmpeg -i video -i meta.txt -map_metadata 1 -c copy out。"""
    ffmpeg = _find_ffmpeg()
    out.parent.mkdir(parents=True, exist_ok=True)
    meta_text = build_metadata_text(chapters, total_duration)
    tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", suffix=".txt", encoding="utf-8", delete=False, dir=out.parent,
        ) as f:
            f.write(meta_text)
            tmp = Path(f.name)
        _run_ffmpeg(_build_embed_cmd(ffmpeg, video, tmp, out))
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return out


# ---------- NFO ----------

_NFO_FIELDS = ("title", "duration", "plot", "pubdate", "uploader", "aid", "bvid", "cid")

_ILLEGAL_FILENAME_CHARS = '\\/:*?"<>|'


def _nfo_value(meta: dict, key: str) -> Any:
    if key == "plot":
        return meta.get("plot") or meta.get("desc")
    if key == "uploader":
        owner = meta.get("owner")
        if isinstance(owner, dict) and owner.get("name"):
            return owner["name"]
        return meta.get("uploader") or meta.get("up_name")
    return meta.get(key)


def _safe_stem(meta: dict) -> str:
    stem = str(meta.get("bvid") or meta.get("ep_id") or meta.get("aid") or "video")
    for ch in _ILLEGAL_FILENAME_CHARS:
        stem = stem.replace(ch, "_")
    return stem


def _download_bytes(url: str) -> bytes:
    """下载图片（B 站图床需要 Referer，否则 403）。"""
    resp = httpx.get(
        url,
        headers={"Referer": "https://www.bilibili.com/"},
        follow_redirects=True,
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.content


def write_nfo(meta: dict, dest_dir: Path) -> list[Path]:
    """写视频 NFO + poster.jpg + fanart.jpg；meta 未给对应 URL 则跳过并写日志。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    lines = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>', "<movie>"]
    for key in _NFO_FIELDS:
        val = _nfo_value(meta, key)
        if val is None or val == "":
            continue
        lines.append(f"  <{key}>{_xml_escape(str(val))}</{key}>")
    lines.append("</movie>")
    nfo_path = dest_dir / f"{_safe_stem(meta)}.nfo"
    nfo_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    written.append(nfo_path)

    image_keys: list[tuple[str, tuple[str, ...]]] = [
        ("poster.jpg", ("poster_url", "pic", "cover", "cover_url")),
        ("fanart.jpg", ("fanart_url", "fanart")),
    ]
    for name, keys in image_keys:
        url = next((meta[k] for k in keys if meta.get(k)), None)
        if not url:
            logger.info("NFO 元数据未提供 %s 的 URL，跳过下载 %s", name, name)
            continue
        data = _download_bytes(str(url))
        img_path = dest_dir / name
        img_path.write_bytes(data)
        written.append(img_path)
        logger.info("已下载 %s（%d 字节）", name, len(data))
    return written


# ---------- 总入口 ----------

def run(
    input: PostprocessInput,
    out_dir: Path,
    canvas: CanvasConfig | None = None,
) -> dict[str, Any]:
    """按 flags 逐项执行后处理，返回产物路径表。

    canvas 为弹幕 ass 渲染配置，缺省用 CanvasConfig() 默认值。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    flags = input.flags
    products: dict[str, Any] = {}

    # 1. 音视频合并
    if input.video_path is None:
        logger.info("无视频流（可能是 audio-only 任务），跳过合并与章节嵌入")
    elif flags.auto_merge and input.audio_path is not None:
        out = out_dir / f"{input.video_path.stem}.mp4"
        products["video"] = merge(input.video_path, input.audio_path, out)
    else:
        logger.info("未开启自动合并或缺少音频流，直接使用视频文件：%s", input.video_path)
        products["video"] = input.video_path

    # 2. 章节 / 广告跳过段嵌入
    if input.video_path is not None and (flags.embed_chapter or flags.embed_skip):
        chapters = list(input.chapters)
        if flags.embed_skip and input.skip_segments:
            chapters = merge_chapters(chapters, input.skip_segments)
        if chapters:
            target = Path(products.get("video", input.video_path))
            out = out_dir / f"{target.stem}.mp4"
            products["video"] = embed_chapters(target, chapters, out)
        else:
            logger.info("无章节数据，跳过章节嵌入")

    # 3. 弹幕（xml / ass / json 都由 xml 源出发）
    if input.danmaku_xml is not None:
        xml_text = input.danmaku_xml.read_text(encoding="utf-8")
        stem = input.danmaku_xml.stem
        if flags.download_xml_danmaku:
            dest = out_dir / f"{stem}.xml"
            dest.write_text(xml_text, encoding="utf-8")
            products["danmaku_xml"] = dest
        if flags.download_ass_danmaku:
            dest = out_dir / f"{stem}.ass"
            dest.write_text(xml_to_ass(xml_text, canvas or CanvasConfig()), encoding="utf-8")
            products["danmaku_ass"] = dest
        if flags.download_json_danmaku:
            dest = out_dir / f"{stem}.json"
            dest.write_text(to_json(xml_to_elems(xml_text)), encoding="utf-8")
            products["danmaku_json"] = dest
    else:
        logger.info("无弹幕数据，跳过弹幕输出")

    # 4. 字幕
    if input.subtitle_srt is not None:
        if flags.download_subtitle:
            dest = out_dir / input.subtitle_srt.name
            if dest.resolve() != input.subtitle_srt.resolve():
                shutil.copyfile(input.subtitle_srt, dest)
            products["subtitle"] = dest
    elif flags.download_subtitle:
        logger.info("无字幕数据，跳过字幕输出")

    # 5. 封面
    if input.cover_bytes is not None:
        if flags.download_cover:
            data, ext = input.cover_bytes
            dest = out_dir / f"cover.{ext}"
            dest.write_bytes(data)
            products["cover"] = dest
    elif flags.download_cover:
        logger.info("无封面数据，跳过封面输出")

    # 6. NFO 与视频信息 JSON
    if flags.download_nfo:
        if input.nfo_meta:
            products["nfo"] = write_nfo(input.nfo_meta, out_dir)
        else:
            logger.info("无 NFO 元数据，跳过 NFO 生成")
    if flags.download_json:
        if input.nfo_meta:
            dest = out_dir / "video.json"
            dest.write_text(
                json.dumps(input.nfo_meta, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            products["info_json"] = dest
        else:
            logger.info("无视频信息，跳过 info JSON 输出")

    return products
