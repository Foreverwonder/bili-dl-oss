"""命令行门面：argparse 参数解析 + 调度（设计文档第八节，23 项能力全映射）。

本模块只做参数解析与调度，业务逻辑全部调用 bili_dl 下各模块，
接口按设计文档第六节契约盲写；其余模块由其他代理并行开发中，
顶部 import 缺失不中断开发（模块引用保持 None，联调由主会话负责）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from bili_dl import models
from bili_dl.config import (
    FIELD_NAMES,
    LOGIN_HINT,
    ConfigError,
    load_config,
    save_config,
)

# ---- 并行开发中的业务模块：顶部导入，缺失则置 None（联调时自然恢复） ----
try:
    from bili_dl import auth as _auth
except ImportError:
    _auth = None  # type: ignore[assignment]
try:
    from bili_dl import client as _client
except ImportError:
    _client = None  # type: ignore[assignment]
try:
    from bili_dl import search as _search
except ImportError:
    _search = None  # type: ignore[assignment]
try:
    from bili_dl import formats as _formats
except ImportError:
    _formats = None  # type: ignore[assignment]
try:
    from bili_dl import engine as _engine
except ImportError:
    _engine = None  # type: ignore[assignment]
try:
    from bili_dl import tasks as _tasks
except ImportError:
    _tasks = None  # type: ignore[assignment]
try:
    from bili_dl import naming as _naming
except ImportError:
    _naming = None  # type: ignore[assignment]
try:
    from bili_dl import postprocess as _postprocess
except ImportError:
    _postprocess = None  # type: ignore[assignment]
try:
    from bili_dl import danmaku as _danmaku
except ImportError:
    _danmaku = None  # type: ignore[assignment]
try:
    from bili_dl import subtitle as _subtitle
except ImportError:
    _subtitle = None  # type: ignore[assignment]

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_INTERRUPTED = 130

_VIDEO_QUALITY_NAMES: dict[int, str] = {
    127: "8K", 126: "Dolby", 125: "HDR", 120: "4K", 116: "1080P60",
    112: "1080P+", 100: "AiRepair", 80: "1080P", 74: "720P60", 64: "720P",
    32: "480P", 16: "360P", 6: "240P",
}
_AUDIO_QUALITY_NAMES: dict[int, str] = {
    30251: "HiRes", 30250: "Dolby", 30280: "192K", 30232: "132K", 30216: "64K",
}


class BiliDlError(Exception):
    """调度层业务错误（中文提示）。"""


# ---- 通用小工具 ----

def _require_module(mod: Any, name: str) -> bool:
    if mod is None:
        print(f"错误：模块 bili_dl.{name} 尚未就绪（并行开发中，联调阶段提供）。", file=sys.stderr)
        return False
    return True


def _require_auth(cfg: dict[str, Any]) -> bool:
    if not cfg.get("sessdata"):
        print(LOGIN_HINT, file=sys.stderr)
        return False
    return True


def _call_client(name: str, *args: Any, **kwargs: Any) -> Any:
    """调用共享 BiliClient 实例（runtime 按配置懒加载）的方法。"""
    if _client is None:
        raise BiliDlError("模块 bili_dl.client 尚未就绪（并行开发中）。")
    from bili_dl import runtime as _runtime

    func = getattr(_runtime.get_client(), name, None)
    if func is None:
        raise BiliDlError(f"bili_dl.client 尚未提供接口 {name}（联调时对齐契约）。")
    return func(*args, **kwargs)


def _task_dir_from_cfg(cfg: dict[str, Any]) -> Path:
    return Path(cfg["download_dir"]) / ".下载任务"


def _call_tasks(name: str, *args: Any, **kwargs: Any) -> Any:
    if _tasks is None:
        raise BiliDlError("模块 bili_dl.tasks 尚未就绪（并行开发中）。")
    func = getattr(_tasks, name, None)
    if func is None:
        raise BiliDlError(f"bili_dl.tasks 尚未提供接口 {name}（联调时对齐契约）。")
    return func(*args, **kwargs)


def _parse_limit(text: str) -> int:
    """解析 --limit 限速值：支持 5M / 500K / 1G / 纯字节数。"""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([KkMmGg]?)(?:i?[Bb])?\s*", text)
    if not m:
        raise argparse.ArgumentTypeError(f"无法解析限速值：{text!r}（示例：5M / 500K / 1G）")
    unit = m.group(2).upper()
    multiplier = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3}[unit]
    return int(float(m.group(1)) * multiplier)


def _quality_name(quality_id: int) -> str:
    return _VIDEO_QUALITY_NAMES.get(quality_id, str(quality_id))


def _audio_name(quality_id: int) -> str:
    return _AUDIO_QUALITY_NAMES.get(quality_id, str(quality_id))


def _codec_name(codec: str) -> str:
    c = codec.lower()
    if c.startswith("avc"):
        return "AVC"
    if c.startswith("hev") or c.startswith("hvc"):
        return "HEVC"
    if c.startswith("av01") or c.startswith("av1"):
        return "AV1"
    return codec


def _friendly_api_error(exc: BaseException) -> str:
    """把 API 异常翻译成中文提示（-101 / -10403 / -403 / DRM）。"""
    code = getattr(exc, "code", None)
    msg = str(exc)
    if code == -101:
        return "Cookie 已失效（-101），请运行 bili-dl login 重新扫码登录。"
    if code == -10403:
        return "访问被拒绝（-10403）：该内容可能有地区限制，请开启代理后重试（可运行 bili-dl config set proxy_mode Custom）。"
    if code == -403:
        return "访问被拒绝（-403）：该课程可能尚未购买，请先购买后再试。"
    if "drm" in msg.lower():
        return "该内容受 DRM 保护，不支持下载。"
    return f"请求失败：{msg}"


# ---- 信息获取与归一化（download / info 共用） ----

def _fetch_info(parsed: Any) -> dict[str, Any]:
    """按解析结果拉取信息（view / pgc / pugv）。"""
    raw = parsed.id
    if parsed.kind == "video":
        if re.fullmatch(r"\d+", raw):
            return dict(_call_client("get_normal_info", aid=int(raw)))
        return dict(_call_client("get_normal_info", bvid=raw))
    low = str(raw).lower()
    if parsed.kind == "bangumi":
        if low.startswith("ep"):
            return dict(_call_client("get_bangumi_info", ep_id=int(low[2:])))
        if low.startswith("ss"):
            return dict(_call_client("get_bangumi_info", season_id=int(low[2:])))
        return dict(_call_client("get_bangumi_info", season_id=int(low)))
    # cheese（课程）
    if low.startswith("ep"):
        return dict(_call_client("get_cheese_info", ep_id=int(low[2:])))
    return dict(_call_client("get_cheese_info", season_id=int(low)))


def _fetch_dash(ep: dict[str, Any]) -> dict[str, Any]:
    """逐分 P 请求 playurl 并返回 DASH 段（含 DRM 检查）。"""
    kind = ep["episode_type"]
    if kind == "normal":
        resp = dict(_call_client("get_playurl_normal", ep["bvid"], ep["cid"]))
    elif kind == "bangumi":
        resp = dict(_call_client("get_playurl_bangumi", ep["cid"], ep["ep_id"]))
    else:
        resp = dict(_call_client("get_playurl_cheese", ep["ep_id"]))
    if resp.get("is_drm"):
        raise BiliDlError("该内容受 DRM 保护，不支持下载。")
    dash = resp.get("dash")
    if not isinstance(dash, dict) or not dash:
        raise BiliDlError("playurl 响应中没有可用的 DASH 流。")
    return dash


def _normalize_episodes(parsed: Any, info: dict[str, Any]) -> list[dict[str, Any]]:
    """把不同类型的原始信息归一化成统一分 P 列表（字段名与 FmtParams 对齐）。"""
    episodes: list[dict[str, Any]] = []
    if parsed.kind == "video":
        pages = list(info.get("pages") or [{}])
        multi = len(pages) > 1
        for idx, page in enumerate(pages, start=1):
            episodes.append({
                "episode_type": "normal",
                "aid": int(info.get("aid", 0) or 0),
                "bvid": info.get("bvid"),
                "cid": int(page.get("cid", 0) or 0),
                "ep_id": None,
                "duration": int(page.get("duration", 0) or info.get("duration", 0) or 0),
                "pub_ts": int(info.get("pubdate", 0) or 0),
                "collection_title": info.get("title", ""),
                "episode_title": info.get("title", ""),
                "episode_order": 0,
                "part_title": page.get("part") if multi else None,
                "part_order": idx if multi else None,
                "up_name": (info.get("owner") or {}).get("name"),
                "up_uid": (info.get("owner") or {}).get("mid"),
                "create_ts": int(info.get("pubdate", 0) or 0),
                "cover": info.get("pic", ""),
            })
    elif parsed.kind == "bangumi":
        publish = info.get("publish") or {}
        pub_ts = int(publish.get("pub_time", 0) or 0) if isinstance(publish, dict) else 0
        for idx, ep in enumerate(info.get("episodes") or [], start=1):
            episodes.append({
                "episode_type": "bangumi",
                "aid": int(ep.get("aid", 0) or 0),
                "bvid": None,
                "cid": int(ep.get("cid", 0) or ep.get("id", 0) or 0),
                "ep_id": int(ep.get("id", 0) or 0),
                "duration": int(ep.get("duration", 0) or 0),
                "pub_ts": pub_ts,
                "collection_title": info.get("title", ""),
                "episode_title": ep.get("long_title") or ep.get("title", ""),
                "episode_order": idx,
                "part_title": None,
                "part_order": None,
                "up_name": None,
                "up_uid": None,
                "create_ts": pub_ts,
                "cover": ep.get("cover") or info.get("cover", ""),
            })
    else:  # cheese
        for idx, ep in enumerate(info.get("episodes") or [], start=1):
            episodes.append({
                "episode_type": "cheese",
                "aid": int(ep.get("aid", 0) or 0),
                "bvid": None,
                "cid": int(ep.get("cid", 0) or 0),
                "ep_id": int(ep.get("id", 0) or 0),
                "duration": int(ep.get("duration", 0) or 0),
                "pub_ts": int(ep.get("pub_ts", 0) or info.get("pub_ts", 0) or 0),
                "collection_title": info.get("title", ""),
                "episode_title": ep.get("title", ""),
                "episode_order": idx,
                "part_title": None,
                "part_order": None,
                "up_name": (info.get("up_info") or {}).get("uname"),
                "up_uid": (info.get("up_info") or {}).get("mid"),
                "create_ts": int(ep.get("pub_ts", 0) or 0),
                "cover": ep.get("cover") or info.get("cover", ""),
            })
    return [ep for ep in episodes if ep["cid"]]


def _resolve_flags(args: argparse.Namespace, cfg: dict[str, Any]) -> models.PostFlags:
    """按 CLI 参数覆盖配置里的后处理开关，生成 PostFlags 快照。"""
    danmaku = args.danmaku
    if danmaku == "none":
        xml_flag = ass_flag = json_flag = False
    elif danmaku in ("xml", "ass", "json"):
        xml_flag, ass_flag, json_flag = danmaku == "xml", danmaku == "ass", danmaku == "json"
    else:
        xml_flag = cfg["download_xml_danmaku"]
        ass_flag = cfg["download_ass_danmaku"]
        json_flag = cfg["download_json_danmaku"]
    return models.PostFlags(
        auto_merge=(not args.no_merge) and bool(cfg["auto_merge"]),
        embed_chapter=cfg["embed_chapter"] if args.embed_chapter is None else args.embed_chapter,
        embed_skip=cfg["embed_skip"] if args.embed_skip is None else args.embed_skip,
        download_xml_danmaku=xml_flag,
        download_ass_danmaku=ass_flag,
        download_json_danmaku=json_flag,
        download_subtitle=cfg["download_subtitle"] if args.subtitle is None else args.subtitle,
        download_cover=cfg["download_cover"] if args.cover is None else args.cover,
        download_nfo=cfg["download_nfo"] if args.nfo is None else args.nfo,
        download_json=bool(cfg["download_json"]),
    )


def _build_fmt_params(
    task_id: str, ep: dict[str, Any], video_quality: str, codec_type: str, audio_quality: str,
) -> models.FmtParams:
    return models.FmtParams(
        task_id=task_id,
        episode_type=ep["episode_type"],
        aid=ep["aid"],
        bvid=ep.get("bvid"),
        cid=ep["cid"],
        ep_id=ep.get("ep_id"),
        duration=ep.get("duration", 0),
        pub_ts=ep.get("pub_ts", 0),
        collection_title=ep.get("collection_title", ""),
        episode_title=ep.get("episode_title", ""),
        episode_order=ep.get("episode_order", 0),
        part_title=ep.get("part_title"),
        part_order=ep.get("part_order"),
        up_name=ep.get("up_name"),
        up_uid=ep.get("up_uid"),
        create_ts=ep.get("create_ts", 0),
        video_quality=video_quality,
        codec_type=codec_type,
        audio_quality=audio_quality,
    )


# ---- download 主流程 ----

def _collect_targets(args: argparse.Namespace, cfg: dict[str, Any]) -> list[str]:
    """归集下载目标：多 URL 直传；--all 时展开收藏夹等列表来源。"""
    targets = list(args.urls or [])
    if args.all:
        if not targets:
            raise BiliDlError("--all 需要一个列表来源（如收藏夹链接）：bili-dl download <收藏夹URL> --all")
        expanded: list[str] = []
        for target in targets:
            parsed = _search.parse(target)
            if parsed.kind == "fav":
                # 收藏夹内容：接口返回 dict（medias 列表），条目带 bvid/aid
                data = _call_client("get_fav_videos", int(parsed.id))
                items = data.get("medias") or data.get("items") or [] if isinstance(data, dict) else data
                for item in items:
                    if isinstance(item, dict):
                        expanded.append(str(item.get("bvid") or f"av{item.get('aid')}"))
                    else:
                        expanded.append(str(item))
            else:
                expanded.append(target)
        targets = expanded
    if not targets:
        raise BiliDlError("未提供下载目标：请给出 URL / BV / ep / ss / fid，或使用 --all 配合收藏夹链接。")
    return targets


def _collect_extras(
    ep: dict[str, Any],
    info: dict[str, Any],
    flags: models.PostFlags,
    cfg: dict[str, Any],
    episode_dir: Path,
    stem: str,
) -> tuple[list[tuple[int, int, str]], list[tuple[int, int, str]], Path | None, Path | None, tuple[bytes, str] | None]:
    """拉取章节/跳过段/弹幕/字幕/封面等后处理素材。"""
    chapters: list[tuple[int, int, str]] = []
    skips: list[tuple[int, int, str]] = []
    xml_path: Path | None = None
    srt_path: Path | None = None
    cover_data: tuple[bytes, str] | None = None

    pinfo = dict(_call_client("get_player_info", ep["aid"], ep["cid"]))
    for vp in pinfo.get("view_points") or []:
        chapters.append((int(vp.get("from", 0) or 0), int(vp.get("to", 0) or 0), str(vp.get("content", ""))))

    if flags.embed_skip and ep["episode_type"] == "normal":
        skips = [tuple(seg) for seg in _call_client("get_skip_segments", ep.get("bvid"), ep["cid"])]

    if flags.download_xml_danmaku or flags.download_ass_danmaku or flags.download_json_danmaku:
        segments = _call_client("get_danmaku_segments", ep["aid"], ep["cid"], ep.get("duration", 0))
        # client 返回原始 protobuf 分段（list[bytes]），这里解码成 elem 列表
        elems: list[dict[str, Any]] = []
        for seg in segments or []:
            elems.extend(_danmaku.decode_seg(seg))
        xml_text = _danmaku.to_xml(elems)
        if flags.download_xml_danmaku:
            xml_path = episode_dir / (stem + ".xml")
            xml_path.write_text(xml_text, encoding="utf-8")
        if flags.download_ass_danmaku:
            canvas = models.CanvasConfig(**cfg["danmaku_config"])
            ass_text = _danmaku.xml_to_ass(xml_text, canvas)
            (episode_dir / (stem + ".ass")).write_text(ass_text, encoding="utf-8")
        if flags.download_json_danmaku:
            (episode_dir / (stem + ".json")).write_text(_danmaku.to_json(elems), encoding="utf-8")

    if flags.download_subtitle:
        subs = _call_client("get_subtitle_list", ep["aid"], ep["cid"])
        if subs:
            sub = subs[0]
            url = sub.get("url") or sub.get("subtitle_url") or ""
            if url:
                srt_text = _subtitle.bcc_to_srt(dict(_call_client("fetch_subtitle", url)))
                srt_path = episode_dir / (stem + ".srt")
                srt_path.write_text(srt_text, encoding="utf-8")

    if flags.download_cover:
        cover_url = ep.get("cover") or info.get("pic") or info.get("cover") or ""
        if cover_url:
            cover_data = tuple(_call_client("fetch_cover", cover_url))  # type: ignore[assignment]

    return chapters, skips, xml_path, srt_path, cover_data


def _download_episode(
    ep: dict[str, Any],
    info: dict[str, Any],
    args: argparse.Namespace,
    cfg: dict[str, Any],
    task_dir: Path,
    started: float,
) -> dict[str, Any]:
    """单个分 P 的完整调度：选流 → 续传匹配 → 下载 → 后处理 → 报路径。"""
    dash = _fetch_dash(ep)
    quality_priority = [args.quality] if args.quality else list(cfg["video_quality_priority"])
    codec_priority = [args.codec] if args.codec else list(cfg["codec_type_priority"])
    video_stream, audio_stream = _formats.select(
        dash, quality_priority, codec_priority, list(cfg["audio_quality_priority"]),
    )
    video_quality = _quality_name(video_stream.quality_id)
    codec_type = _codec_name(video_stream.codec)
    audio_quality = _audio_name(audio_stream.quality_id)

    # 断点续传匹配键：episode_type+aid+cid+画质+编码+音质
    match_key = {
        "episode_type": ep["episode_type"],
        "aid": ep["aid"],
        "cid": ep["cid"],
        "video_quality": video_quality,
        "codec_type": codec_type,
        "audio_quality": audio_quality,
    }
    progress = _tasks.load_progress(task_dir, match_key)
    if progress is not None and _tasks.is_paused(progress.task_id, task_dir):
        return {
            "task_id": progress.task_id,
            "episode_dir": progress.episode_dir,
            "filename": progress.filename,
            "final_path": None,
            "artifacts": {},
            "elapsed_sec": round(time.monotonic() - started, 2),
            "skipped": True,
            "note": f"任务已暂停，已跳过（恢复：bili-dl resume {progress.task_id}）",
        }
    if progress is not None:
        print(f"命中断点续传：{progress.task_id}")
    else:
        task_id = uuid.uuid4().hex
        params = _build_fmt_params(task_id, ep, video_quality, codec_type, audio_quality)
        episode_dir, filename = _naming.render(params, cfg)
        # render 返回的是相对下载目录的路径，这里落库为绝对路径，续传时直接复用
        episode_dir_abs = Path(episode_dir)
        if not episode_dir_abs.is_absolute():
            episode_dir_abs = Path(cfg["download_dir"]) / episode_dir_abs
        progress = models.TaskProgress(
            task_id=task_id,
            episode_type=ep["episode_type"],
            aid=ep["aid"],
            cid=ep["cid"],
            episode_dir=str(episode_dir_abs),
            filename=filename,
            post_flags=_resolve_flags(args, cfg),
        )

    out_dir = Path(progress.episode_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = Path(progress.filename).stem
    flags = progress.post_flags
    artifacts: dict[str, Any] = {}

    if args.audio_only:
        # audio-only：直接下载音频流存为 m4a，不合并、不做视频后处理
        dest = out_dir / (stem + ".m4a")
        aprog = progress.audio_task or models.StreamProgress("audio", audio_stream, audio_stream.size_hint, set())
        progress.audio_task = aprog
        _tasks.save_progress(progress, task_dir)
        final_path = _engine.download_stream(
            audio_stream, dest, aprog,
            chunk_concurrency=cfg["chunk_concurrency"], limit_bps=args.limit,
            backup_urls=audio_stream.backup_urls,
        )
        artifacts["audio"] = str(final_path)
    else:
        video_tmp = out_dir / (stem + ".video.m4s")
        audio_tmp = out_dir / (stem + ".audio.m4s")
        vprog = progress.video_task or models.StreamProgress("video", video_stream, video_stream.size_hint, set())
        aprog = progress.audio_task or models.StreamProgress("audio", audio_stream, audio_stream.size_hint, set())
        progress.video_task, progress.audio_task = vprog, aprog
        _tasks.save_progress(progress, task_dir)

        video_path = audio_path = None
        if cfg["download_video"]:
            video_path = _engine.download_stream(
                video_stream, video_tmp, vprog,
                chunk_concurrency=cfg["chunk_concurrency"], limit_bps=args.limit,
                backup_urls=video_stream.backup_urls,
            )
        if cfg["download_audio"]:
            audio_path = _engine.download_stream(
                audio_stream, audio_tmp, aprog,
                chunk_concurrency=cfg["chunk_concurrency"], limit_bps=args.limit,
                backup_urls=audio_stream.backup_urls,
            )
        artifacts = {
            "video": str(video_path) if video_path else None,
            "audio": str(audio_path) if audio_path else None,
        }

        if args.no_merge:
            final_path = video_path or audio_path
        else:
            chapters, skips, xml_path, srt_path, cover_data = _collect_extras(
                ep, info, flags, cfg, out_dir, stem,
            )
            pinput = models.PostprocessInput(
                video_path=video_path,
                audio_path=audio_path,
                chapters=chapters,
                skip_segments=skips,
                danmaku_xml=xml_path,
                subtitle_srt=srt_path,
                cover_bytes=cover_data,
                nfo_meta=info if flags.download_nfo else None,
                flags=flags,
            )
            artifacts.update(_postprocess.run(
                pinput, out_dir=out_dir, canvas=models.CanvasConfig(**cfg["danmaku_config"]),
            ))
            final_path = out_dir / (Path(progress.filename).stem + ".mp4")
            # 合并/章节嵌入的产物名与命名模板对齐（-c copy 产物可直接改名）
            merged = artifacts.get("video")
            if merged:
                src = Path(merged)
                if src.resolve() != final_path.resolve():
                    final_path.parent.mkdir(parents=True, exist_ok=True)
                    if final_path.exists():
                        final_path.unlink()
                    src.replace(final_path)
                    artifacts["video"] = str(final_path)
            # 合并成功后清理 .m4s 中间文件
            for tmp in (video_tmp, audio_tmp):
                if tmp.exists():
                    tmp.unlink()

    # 产物已落地则清理进度文件（设计约定：任务完成即清理），否则保存进度待续传
    if final_path and Path(final_path).exists():
        _tasks.delete_task(progress.task_id, task_dir)
    else:
        _tasks.save_progress(progress, task_dir)
    return {
        "task_id": progress.task_id,
        "episode_dir": progress.episode_dir,
        "filename": progress.filename,
        "final_path": str(final_path),
        "artifacts": artifacts,
        "elapsed_sec": round(time.monotonic() - started, 2),
    }


def _cmd_download(args: argparse.Namespace) -> int:
    for mod, name in (
        (_search, "search"), (_client, "client"), (_formats, "formats"),
        (_engine, "engine"), (_tasks, "tasks"), (_naming, "naming"),
        (_postprocess, "postprocess"), (_danmaku, "danmaku"), (_subtitle, "subtitle"),
    ):
        if not _require_module(mod, name):
            return EXIT_ERROR
    cfg = load_config()
    if not _require_auth(cfg):
        return EXIT_ERROR
    if args.download_dir:
        cfg["download_dir"] = args.download_dir
    if not cfg.get("download_dir"):
        print("错误：未配置下载目录，请使用 --dir 指定，或运行 bili-dl config set download_dir <目录>。",
              file=sys.stderr)
        return EXIT_ERROR

    started = time.monotonic()
    try:
        targets = _collect_targets(args, cfg)
    except BiliDlError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_ERROR

    task_dir = Path(cfg["download_dir"]) / ".下载任务"
    results: list[dict[str, Any]] = []
    failed = 0
    for target in targets:
        try:
            parsed = _search.parse(target)
            if parsed.kind not in ("video", "bangumi", "cheese"):
                raise BiliDlError(f"不支持的下载目标类型：{parsed.kind}（{target}）")
            info = _fetch_info(parsed)
            episodes = _normalize_episodes(parsed, info)
            if not episodes:
                raise BiliDlError(f"未在该内容里找到可下载的分 P：{target}")
            for ep in episodes:
                results.append(_download_episode(ep, info, args, cfg, task_dir, started))
        except BiliDlError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            failed += 1
        except Exception as exc:  # API 异常由 client 抛出，统一翻译成中文提示
            print(_friendly_api_error(exc), file=sys.stderr)
            failed += 1

    if args.json:
        payload = {
            "ok": failed == 0,
            "count": len(results),
            "results": results,
            "elapsed_sec": round(time.monotonic() - started, 2),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    else:
        for r in results:
            print(f"完成：{r['final_path']}")
    return EXIT_ERROR if failed else EXIT_OK


# ---- subtitle-only：无 AI 字幕时的本地 Whisper 转录兜底（通过环境变量可选启用） ----

_WHISPER_PY = Path(os.environ["BILI_DL_WHISPER_PY"]) if os.environ.get("BILI_DL_WHISPER_PY") else None
_WHISPER_SCRIPT = Path(os.environ["BILI_DL_WHISPER_SCRIPT"]) if os.environ.get("BILI_DL_WHISPER_SCRIPT") else None
_WHISPER_OUT_DIR = Path(os.environ.get("BILI_DL_WHISPER_OUT_DIR", "./whisper_output"))
WHISPER_FALLBACK_LAN = "local-whisper"


def _fallback_transcribe(
    ep: dict[str, Any], out_dir: Path, stem: str, cfg: dict[str, Any],
) -> dict[str, Any] | None:
    """无字幕轨道时兜底：下载音频流 → 本地 Whisper 转写 → srt + 文稿。

    通过环境变量 BILI_DL_WHISPER_PY / BILI_DL_WHISPER_SCRIPT 配置启用。
    返回与字幕结果同构的 dict（lan=local-whisper）；本地转录环境不可用时返回 None。
    """
    if not _require_module(_formats, "formats") or not _require_module(_engine, "engine"):
        return None
    if not (_WHISPER_PY and _WHISPER_SCRIPT and _WHISPER_PY.exists() and _WHISPER_SCRIPT.exists()):
        print("  未配置本地 Whisper 转录环境（可通过 BILI_DL_WHISPER_PY / BILI_DL_WHISPER_SCRIPT 开启），跳过兜底。", file=sys.stderr)
        return None

    dash = _fetch_dash(ep)
    _, audio = _formats.select(dash, [], [], list(cfg["audio_quality_priority"]))
    m4a = out_dir / f"{stem}.m4a"
    print(f"  该分 P 无 AI 字幕，自动转本地转录：下载音频（音质 {_audio_name(audio.quality_id)}）……")
    prog = models.StreamProgress("audio", audio, audio.size_hint, set())
    _engine.download_stream(
        audio, m4a, prog,
        chunk_concurrency=cfg["chunk_concurrency"],
        backup_urls=audio.backup_urls,
    )
    print(f"  音频就绪：{m4a}")
    print("  开始本地 Whisper 转录（约 5x 实时：17 分钟视频约 3.5 分钟）……")
    try:
        subprocess.run(
            [str(_WHISPER_PY), str(_WHISPER_SCRIPT), str(m4a)],
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        raise BiliDlError(f"本地转录失败（exit={exc.returncode}），可重跑本命令续传。") from exc

    raw_srt = _WHISPER_OUT_DIR / f"{stem}.srt"
    raw_txt = _WHISPER_OUT_DIR / f"{stem}_文本.txt"
    if not raw_srt.exists() or not raw_txt.exists():
        raise BiliDlError(f"本地转录完成但未找到输出（期望 {raw_srt}），请检查 transcribe.py 输出。")
    srt_path = out_dir / f"{stem}.{WHISPER_FALLBACK_LAN}.srt"
    txt_path = out_dir / f"{stem}_文稿.txt"
    srt_path.write_text(raw_srt.read_text(encoding="utf-8"), encoding="utf-8")
    txt_path.write_text(raw_txt.read_text(encoding="utf-8"), encoding="utf-8")
    lines = sum(1 for ln in txt_path.read_text(encoding="utf-8").splitlines() if ln.strip())
    print(f"完成：{srt_path}")
    print(f"      {txt_path}（{lines} 行，本地 Whisper 转录）")
    return {
        "target": "",
        "title": ep.get("episode_title", ""),
        "lan": WHISPER_FALLBACK_LAN,
        "lan_doc": "本地 Whisper 转录",
        "lines": lines,
        "srt": str(srt_path),
        "transcript": str(txt_path),
        "audio": str(m4a),
    }


# ---- 账号类命令 ----

def _cmd_subtitle_only(args: argparse.Namespace) -> int:
    """只抓字幕不下载视频：每个分 P 输出 .srt + 带时间戳文稿（AI/CC 字幕通用）。

    典型场景：长视频/直播回放转文案。不请求 playurl，秒级完成。
    注意：AI 字幕轨道需要登录态；直播回放不一定有 AI 字幕；刚发布的视频可能还没生成完。
    """
    for mod, name in ((_search, "search"), (_client, "client"),
                      (_subtitle, "subtitle"), (_naming, "naming")):
        if not _require_module(mod, name):
            return EXIT_ERROR
    cfg = load_config()
    if not _require_auth(cfg):
        return EXIT_ERROR

    out_dir = Path(args.out_dir) if args.out_dir else (
        Path(cfg["download_dir"]) / "字幕" if cfg.get("download_dir") else Path("字幕")
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    started = time.monotonic()
    results: list[dict[str, Any]] = []
    no_subtitle: list[str] = []
    failed = 0

    for target in (args.urls or []):
        try:
            parsed = _search.parse(target)
            if parsed.kind not in ("video", "bangumi", "cheese"):
                raise BiliDlError(f"不支持的字幕目标类型：{parsed.kind}（{target}）")
            info = _fetch_info(parsed)
            episodes = _normalize_episodes(parsed, info)
            if not episodes:
                raise BiliDlError(f"未在该内容里找到分 P：{target}")
            multi = len(episodes) > 1
            for ep in episodes:
                stem = _naming.filename_filter(ep.get("episode_title") or target)
                if multi and ep.get("part_order"):
                    part = _naming.filename_filter(ep.get("part_title") or "")
                    stem += f"_P{ep['part_order']}" + (f"_{part}" if part else "")
                subs = _call_client("get_subtitle_list", ep["aid"], ep["cid"])
                if not subs:
                    print(f"无字幕轨道：{ep.get('episode_title', target)}\n"
                          "  可能原因：未登录/登录态过期（先 bili-dl whoami 校验）、"
                          "直播回放未生成 AI 字幕、视频刚发布字幕还在处理。",
                          file=sys.stderr)
                    if not args.fallback_transcribe:
                        no_subtitle.append(target)
                        continue
                    result = _fallback_transcribe(ep, out_dir, stem, cfg)
                    if result is None:
                        no_subtitle.append(target)
                    else:
                        result["target"] = target
                        results.append(result)
                    continue
                sub = _subtitle.pick_track(subs, preferred=args.lang)
                url = sub.get("url") or sub.get("subtitle_url") or ""
                if not url:
                    no_subtitle.append(target)
                    continue
                body = dict(_call_client("fetch_subtitle", url))
                srt_path = out_dir / f"{stem}.{sub.get('lan', 'und')}.srt"
                srt_path.write_text(_subtitle.bcc_to_srt(body), encoding="utf-8")
                txt_path = out_dir / f"{stem}_文稿.txt"
                txt_path.write_text(_subtitle.bcc_to_transcript(body), encoding="utf-8")
                lines = len(body.get("body") or [])
                status_note = "" if sub.get("ai_status") in (None, 2) else "（AI 字幕可能仍在生成中）"
                print(f"完成：{srt_path}")
                print(f"      {txt_path}（{lines} 条，轨道 {sub.get('lan')}）{status_note}")
                results.append({
                    "target": target,
                    "title": ep.get("episode_title", ""),
                    "lan": sub.get("lan"),
                    "lan_doc": sub.get("lan_doc"),
                    "lines": lines,
                    "srt": str(srt_path),
                    "transcript": str(txt_path),
                })
        except BiliDlError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            failed += 1
        except Exception as exc:
            print(_friendly_api_error(exc), file=sys.stderr)
            failed += 1

    if args.json:
        payload = {
            "ok": failed == 0,
            "results": results,
            "no_subtitle": no_subtitle,
            "elapsed_sec": round(time.monotonic() - started, 2),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    elif no_subtitle:
        print(f"其中 {len(no_subtitle)} 个目标没有可用字幕轨道。")
    return EXIT_ERROR if failed else EXIT_OK


def _cmd_whoami(args: argparse.Namespace) -> int:
    if not _require_module(_auth, "auth"):
        return EXIT_ERROR
    cfg = load_config()
    if not _require_auth(cfg):
        return EXIT_ERROR
    try:
        info = dict(_auth.get_user_info(cfg["sessdata"]))  # nav 接口校验，-101 抛 CookieInvalidError
    except Exception as exc:
        print(_friendly_api_error(exc), file=sys.stderr)
        return EXIT_ERROR
    print(f"当前登录：{info.get('uname', '?')}（uid={info.get('mid', '?')}）")
    return EXIT_OK


def _cmd_login(args: argparse.Namespace) -> int:
    if not _require_module(_auth, "auth"):
        return EXIT_ERROR
    import time as _time

    try:
        import qrcode
    except ImportError:
        qrcode = None  # 无 qrcode 库时退化为只打印链接

    sessdata: str | None = None
    print("请用B站App扫码登录（二维码过期会自动刷新，180 秒内有效）：")
    try:
        while sessdata is None:
            qr = _auth.generate_qrcode()
            url = str(qr.get("url") or qr.get("qrurl") or "")
            key = str(qr.get("qrcode_key") or qr.get("qrkey") or "")
            if qrcode is not None and url:
                q = qrcode.QRCode(border=1)
                q.add_data(url)
                q.print_ascii(invert=True)
            else:
                print(url or json.dumps(qr, ensure_ascii=False))
            for _ in range(90):
                status, got = _auth.poll_qrcode(key)
                if status == "confirmed" and got:
                    sessdata = got
                    break
                if status == "expired":
                    print("二维码已过期，正在刷新……")
                    _time.sleep(1)
                    break
                _time.sleep(2)
    except KeyboardInterrupt:
        print("\n已取消登录。", file=sys.stderr)
        return EXIT_ERROR
    except (BiliDlError, RuntimeError, OSError) as exc:
        print(f"登录失败：{exc}", file=sys.stderr)
        return EXIT_ERROR
    cfg = load_config()
    cfg["sessdata"] = sessdata
    save_config(cfg)
    from bili_dl import runtime as _runtime

    _runtime.reset_client()  # 凭证变更后重建共享客户端
    print("登录成功，凭证已写入本地配置文件。")
    return EXIT_OK


# ---- 信息查询类命令 ----

def _cmd_info(args: argparse.Namespace) -> int:
    if not (_require_module(_search, "search") and _require_module(_client, "client")
            and _require_module(_formats, "formats")):
        return EXIT_ERROR
    cfg = load_config()
    if not _require_auth(cfg):
        return EXIT_ERROR
    parsed = _search.parse(args.url)
    if parsed.kind not in ("video", "bangumi", "cheese"):
        raise BiliDlError(f"info 不支持该类型目标：{parsed.kind}")
    info = _fetch_info(parsed)
    for ep in _normalize_episodes(parsed, info):
        dash = _fetch_dash(ep)
        fmts = _formats.available_formats(dash)
        header = ep.get("episode_title", "")
        if ep.get("part_title"):
            header += f" - P{ep.get('part_order')} {ep['part_title']}"
        print(f"== {header} ==")
        print(json.dumps(fmts, ensure_ascii=False, indent=2, default=str))
    return EXIT_OK


def _cmd_search_user(args: argparse.Namespace) -> int:
    if not _require_module(_client, "client"):
        return EXIT_ERROR
    cfg = load_config()
    if not _require_auth(cfg):
        return EXIT_ERROR
    result = _call_client("search_user", args.uid, keyword=args.keyword, page=args.page)  # 盲写
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return EXIT_OK


def _cmd_favs(args: argparse.Namespace) -> int:
    if not _require_module(_client, "client"):
        return EXIT_ERROR
    cfg = load_config()
    if not _require_auth(cfg):
        return EXIT_ERROR
    result = _call_client("get_fav_folders", args.uid)  # 盲写：uid 为 None 时由 client 解析本人
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return EXIT_OK


def _cmd_fav(args: argparse.Namespace) -> int:
    if not _require_module(_client, "client"):
        return EXIT_ERROR
    cfg = load_config()
    if not _require_auth(cfg):
        return EXIT_ERROR
    result = _call_client("get_fav_videos", args.fid, page=args.page)  # 盲写
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return EXIT_OK


def _cmd_watchlater(args: argparse.Namespace) -> int:
    if not _require_module(_client, "client"):
        return EXIT_ERROR
    cfg = load_config()
    if not _require_auth(cfg):
        return EXIT_ERROR
    result = _call_client("get_watchlater", page=args.page)  # 盲写
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return EXIT_OK


def _cmd_history(args: argparse.Namespace) -> int:
    if not _require_module(_client, "client"):
        return EXIT_ERROR
    cfg = load_config()
    if not _require_auth(cfg):
        return EXIT_ERROR
    result = _call_client("get_history", keyword=args.keyword, page=args.page)  # 盲写
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return EXIT_OK


def _cmd_bangumi_follow(args: argparse.Namespace) -> int:
    if not _require_module(_client, "client"):
        return EXIT_ERROR
    cfg = load_config()
    if not _require_auth(cfg):
        return EXIT_ERROR
    result = _call_client("get_bangumi_follow", args.uid, page=args.page)  # 盲写
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return EXIT_OK


# ---- 任务管理类命令 ----

def _task_summary(task: Any) -> dict[str, Any]:
    def chunk_info(sp: Any) -> dict[str, Any] | None:
        if sp is None:
            return None
        return {
            "kind": getattr(sp, "stream_kind", ""),
            "total_size": getattr(sp, "total_size", None),
            "completed_chunks": len(getattr(sp, "completed_chunks", ()) or ()),
        }

    return {
        "task_id": getattr(task, "task_id", ""),
        "episode_type": getattr(task, "episode_type", ""),
        "aid": getattr(task, "aid", 0),
        "cid": getattr(task, "cid", 0),
        "episode_dir": getattr(task, "episode_dir", ""),
        "filename": getattr(task, "filename", ""),
        "video": chunk_info(getattr(task, "video_task", None)),
        "audio": chunk_info(getattr(task, "audio_task", None)),
    }


def _cmd_tasks(args: argparse.Namespace) -> int:
    cfg = load_config()
    rows = [_task_summary(t) for t in _call_tasks("list_tasks", _task_dir_from_cfg(cfg))]
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return EXIT_OK


def _cmd_pause(args: argparse.Namespace) -> int:
    cfg = load_config()
    _call_tasks("pause_task", args.task_id, _task_dir_from_cfg(cfg))
    print(f"已暂停任务 {args.task_id}")
    return EXIT_OK


def _cmd_resume(args: argparse.Namespace) -> int:
    cfg = load_config()
    task_dir = _task_dir_from_cfg(cfg)
    if args.all:
        for task in _call_tasks("list_tasks", task_dir):
            _call_tasks("resume_task", getattr(task, "task_id"), task_dir)
            print(f"已恢复任务 {getattr(task, 'task_id')}")
        return EXIT_OK
    if not args.task_id:
        print("错误：必须提供任务 ID，或使用 --all 恢复全部任务。", file=sys.stderr)
        return EXIT_USAGE
    _call_tasks("resume_task", args.task_id, task_dir)
    print(f"已恢复任务 {args.task_id}")
    return EXIT_OK


def _cmd_restart(args: argparse.Namespace) -> int:
    cfg = load_config()
    _call_tasks("restart_task", args.task_id, _task_dir_from_cfg(cfg))
    print(f"已重置任务 {args.task_id}（从头开始下载）")
    return EXIT_OK


def _cmd_delete(args: argparse.Namespace) -> int:
    cfg = load_config()
    _call_tasks("delete_task", args.task_id, _task_dir_from_cfg(cfg))
    print(f"已删除任务 {args.task_id}")
    return EXIT_OK


# ---- 配置类命令 ----

def _cmd_config_show(args: argparse.Namespace) -> int:
    cfg = load_config()
    shown = dict(cfg)
    sessdata = shown.get("sessdata")
    shown["sessdata"] = "<未设置>" if not sessdata else f"<已设置，长度 {len(sessdata)}，已隐藏>"
    print(json.dumps(shown, ensure_ascii=False, indent=2, default=str))
    print("提示：enable_file_logger 已导入但在 CLI 场景不生效。", file=sys.stderr)
    return EXIT_OK


def _cmd_config_set(args: argparse.Namespace) -> int:
    key, raw = args.key, args.value
    if key not in FIELD_NAMES:
        print(f"错误：未知配置项 {key!r}。可选配置项：{', '.join(FIELD_NAMES)}", file=sys.stderr)
        return EXIT_USAGE
    if key == "sessdata":
        print("错误：禁止通过 config set 修改凭证，请使用 bili-dl login 扫码登录。", file=sys.stderr)
        return EXIT_ERROR
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        value = raw
    cfg = load_config()
    old = cfg.get(key)
    cfg[key] = value
    save_config(cfg)
    print(f"已设置 {key}：{old!r} -> {value!r}")
    return EXIT_OK


# ---- argparse 组装 ----

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bili-dl",
        description="B站视频下载 CLI（净室复刻 lanyeeee/bilibili-video-downloader 的行为）",
    )
    sub = parser.add_subparsers(dest="command", metavar="<命令>")

    p = sub.add_parser("whoami", help="校验登录凭证")
    p.set_defaults(func=_cmd_whoami)

    p = sub.add_parser("login", help="扫码登录并写回本地配置")
    p.set_defaults(func=_cmd_login)

    p = sub.add_parser("info", help="查看视频/番剧/课程的分 P、画质、编码清单")
    p.add_argument("url", help="视频/番剧/课程链接或 ID")
    p.set_defaults(func=_cmd_info)

    p = sub.add_parser("search-user", help="查看 UP 主投稿列表")
    p.add_argument("uid", type=int, help="UP 主 uid")
    p.add_argument("--keyword", default="", help="过滤关键词")
    p.add_argument("--page", type=int, default=1)
    p.set_defaults(func=_cmd_search_user)

    p = sub.add_parser("favs", help="列出收藏夹")
    p.add_argument("uid", nargs="?", type=int, default=None, help="默认查本人")
    p.set_defaults(func=_cmd_favs)

    p = sub.add_parser("fav", help="查看收藏夹内容")
    p.add_argument("fid", type=int, help="收藏夹 fid")
    p.add_argument("--page", type=int, default=1)
    p.set_defaults(func=_cmd_fav)

    p = sub.add_parser("watchlater", help="稍后再看列表")
    p.add_argument("page", nargs="?", type=int, default=1)
    p.set_defaults(func=_cmd_watchlater)

    p = sub.add_parser("history", help="观看历史")
    p.add_argument("--keyword", default="", help="过滤关键词")
    p.add_argument("--page", type=int, default=1)
    p.set_defaults(func=_cmd_history)

    p = sub.add_parser("bangumi-follow", help="追番列表")
    p.add_argument("uid", type=int, help="用户 uid")
    p.add_argument("--page", type=int, default=1)
    p.set_defaults(func=_cmd_bangumi_follow)

    p = sub.add_parser("download", help="下载视频/番剧/课程（支持多 URL 与 --all）")
    p.add_argument("urls", nargs="*", metavar="url", help="链接或 ID（BV/av/ep/ss/fid），可给多个")
    p.add_argument("--all", action="store_true", help="展开列表来源全量下载（如收藏夹）")
    p.add_argument("--quality", help="覆盖画质优先级（置顶，如 720P）")
    p.add_argument("--codec", help="覆盖编码优先级（置顶，如 AVC）")
    p.add_argument("--audio-only", action="store_true", help="仅下载音频流存为 m4a（转文案场景）")
    p.add_argument("--no-merge", action="store_true", help="下载后不合并音视频")
    p.add_argument("--danmaku", choices=["xml", "ass", "json", "none"], default=None,
                   help="弹幕格式（默认跟随配置）")
    p.add_argument("--subtitle", action=argparse.BooleanOptionalAction, default=None,
                   help="下载 CC 字幕（--subtitle / --no-subtitle，默认跟随配置）")
    p.add_argument("--cover", action="store_true", default=None, help="下载封面（默认跟随配置）")
    p.add_argument("--nfo", action="store_true", default=None, help="生成 NFO 刮削文件（默认跟随配置）")
    p.add_argument("--embed-chapter", action=argparse.BooleanOptionalAction, default=None,
                   help="嵌入章节（--embed-chapter / --no-embed-chapter，默认跟随配置）")
    p.add_argument("--embed-skip", action=argparse.BooleanOptionalAction, default=None,
                   help="嵌入广告跳过段（--embed-skip / --no-embed-skip，默认跟随配置）")
    p.add_argument("--dir", dest="download_dir", help="覆盖下载目录")
    p.add_argument("--limit", type=_parse_limit, help="限速，如 5M / 500K / 1G")
    p.add_argument("--json", action="store_true", help="输出机器可读 JSON 结果")
    p.set_defaults(func=_cmd_download)

    p = sub.add_parser("subtitle-only", help="只抓字幕不下载视频（AI/CC 字幕 → srt + 带时间戳文稿）")
    p.add_argument("urls", nargs="*", metavar="url", help="链接或 ID（BV/av/ep/ss），可给多个")
    p.add_argument("--lang", default="ai-zh", help="优先字幕轨道（默认 ai-zh，没有则回退第一条）")
    p.add_argument("--fallback-transcribe", action=argparse.BooleanOptionalAction, default=True,
                   help="无 AI 字幕时自动转本地 Whisper 转写（--no-fallback-transcribe 关闭）")
    p.add_argument("--dir", dest="out_dir", help="输出目录（默认 <下载目录>/字幕）")
    p.add_argument("--json", action="store_true", help="输出机器可读 JSON 结果")
    p.set_defaults(func=_cmd_subtitle_only)

    p = sub.add_parser("tasks", help="列出下载任务")
    p.add_argument("--json", action="store_true", help="以 JSON 输出")
    p.set_defaults(func=_cmd_tasks)

    p = sub.add_parser("pause", help="暂停任务")
    p.add_argument("task_id")
    p.set_defaults(func=_cmd_pause)

    p = sub.add_parser("resume", help="恢复任务（--all 恢复全部）")
    p.add_argument("task_id", nargs="?", default=None)
    p.add_argument("--all", action="store_true")
    p.set_defaults(func=_cmd_resume)

    p = sub.add_parser("restart", help="重置任务（从头下载）")
    p.add_argument("task_id")
    p.set_defaults(func=_cmd_restart)

    p = sub.add_parser("delete", help="删除任务并清理进度文件")
    p.add_argument("task_id")
    p.set_defaults(func=_cmd_delete)

    p = sub.add_parser("config", help="查看/修改配置")
    config_sub = p.add_subparsers(dest="config_command", metavar="<子命令>", required=True)
    config_sub.add_parser("show", help="查看配置（sessdata 已隐藏）").set_defaults(func=_cmd_config_show)
    p_set = config_sub.add_parser("set", help="设置配置项")
    p_set.add_argument("key", help="配置项名称")
    p_set.add_argument("value", help="配置值（JSON 可解析则按类型解析，否则按字符串）")
    p_set.set_defaults(func=_cmd_config_set)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    func: Callable[[argparse.Namespace], int] | None = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return EXIT_USAGE
    try:
        return func(args)
    except (ConfigError, BiliDlError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print("\n已中断。", file=sys.stderr)
        return EXIT_INTERRUPTED
