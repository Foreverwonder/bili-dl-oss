"""任务持久化：进度 JSON 存 .下载任务/ 目录（净室复刻 + 本设计新增的匹配键）。

契约见设计文档第六节：
  save_progress(progress: TaskProgress) -> None          # .下载任务/<task_id>.json
  load_progress(task_dir: Path, match_key: dict) -> TaskProgress | None
  list_tasks() -> list[TaskProgress]

匹配键 = episode_type + aid + cid + video_quality + codec_type + audio_quality（六元组）。
video_quality / audio_quality 支持 id 或名称（如 80 或 "1080P"），codec_type 按
avc / hev / av01 家族归一化后比较；匹配键中省略的字段视为通配。
"""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from bili_dl.formats import AUDIO_ID_MAP, AUDIO_NAMES, QUALITY_ID_MAP, QUALITY_NAMES, codec_family
from bili_dl.models import MediaStream, PostFlags, StreamProgress, TaskProgress

DEFAULT_TASK_DIR: Path = Path(__file__).resolve().parent.parent / ".下载任务"

_MATCH_FIELDS: tuple[str, ...] = ("episode_type", "aid", "cid", "video_quality", "codec_type", "audio_quality")
_QUALITY_FIELD = "video_quality"
_AUDIO_FIELD = "audio_quality"
_CODEC_FIELD = "codec_type"


def build_match_key(progress: TaskProgress) -> dict[str, Any]:
    """从任务进度推导六元组匹配键（画质/音质取名称，编码取家族标识）。"""

    def _name(mapping: dict[int, str], qid: int | None) -> str:
        if qid is None:
            return ""
        return mapping.get(qid, str(qid))

    video = progress.video_task
    audio = progress.audio_task
    return {
        "episode_type": progress.episode_type,
        "aid": progress.aid,
        "cid": progress.cid,
        _QUALITY_FIELD: _name(QUALITY_NAMES, video.selected.quality_id if video else None),
        _CODEC_FIELD: codec_family(video.selected.codec) if video else "",
        _AUDIO_FIELD: _name(AUDIO_NAMES, audio.selected.quality_id if audio else None),
    }


def _quality_tokens(value: object, id_map: dict[str, int]) -> set[str]:
    """把画质/音质字段展开成可比较的等价 token 集合（id 与名称互通）。"""
    s = str(value).strip() if value is not None else ""
    if not s:
        return {""}
    if s.isdigit():
        return {s}
    qid = id_map.get(s)
    if qid is not None:
        return {s, str(qid)}
    return {s.lower()}


def _codec_tokens(value: object) -> set[str]:
    s = str(value).strip() if value is not None else ""
    return {codec_family(s)} if s else {""}


def _matches(stored: dict[str, Any], match_key: dict[str, Any]) -> bool:
    """按匹配键比较；键缺失视为通配，空值只与空值相等。"""
    for field in _MATCH_FIELDS:
        if field not in match_key:
            continue
        key_value = match_key[field]
        stored_value = stored.get(field)
        if field in ("episode_type", "aid", "cid"):
            if str(key_value) != str(stored_value):
                return False
        elif field == _QUALITY_FIELD:
            if not (_quality_tokens(key_value, QUALITY_ID_MAP) & _quality_tokens(stored_value, QUALITY_ID_MAP)):
                return False
        elif field == _AUDIO_FIELD:
            if not (_quality_tokens(key_value, AUDIO_ID_MAP) & _quality_tokens(stored_value, AUDIO_ID_MAP)):
                return False
        elif field == _CODEC_FIELD:
            if not (_codec_tokens(key_value) & _codec_tokens(stored_value)):
                return False
    return True


def _stream_to_dict(stream: StreamProgress) -> dict[str, Any]:
    return {
        "stream_kind": stream.stream_kind,
        "selected": asdict(stream.selected),
        "total_size": stream.total_size,
        "completed_chunks": sorted(stream.completed_chunks),
    }


def _progress_to_dict(progress: TaskProgress) -> dict[str, Any]:
    return {
        "task_id": progress.task_id,
        "episode_type": progress.episode_type,
        "aid": progress.aid,
        "cid": progress.cid,
        "episode_dir": progress.episode_dir,
        "filename": progress.filename,
        "video_task": _stream_to_dict(progress.video_task) if progress.video_task else None,
        "audio_task": _stream_to_dict(progress.audio_task) if progress.audio_task else None,
        "post_flags": asdict(progress.post_flags),
        "match": build_match_key(progress),
    }


def _stream_from_dict(data: dict[str, Any]) -> StreamProgress:
    selected = data.get("selected") or {}
    return StreamProgress(
        stream_kind=str(data.get("stream_kind") or ""),
        selected=MediaStream(
            url=str(selected.get("url") or ""),
            backup_urls=[str(u) for u in (selected.get("backup_urls") or [])],
            codec=str(selected.get("codec") or ""),
            quality_id=int(selected.get("quality_id") or 0),
            bandwidth=int(selected.get("bandwidth") or 0),
            size_hint=selected.get("size_hint"),
        ),
        total_size=data.get("total_size"),
        completed_chunks={int(i) for i in (data.get("completed_chunks") or [])},
    )


def _progress_from_dict(data: dict[str, Any]) -> TaskProgress:
    return TaskProgress(
        task_id=str(data["task_id"]),
        episode_type=str(data["episode_type"]),
        aid=int(data["aid"]),
        cid=int(data["cid"]),
        episode_dir=str(data.get("episode_dir") or ""),
        filename=str(data.get("filename") or ""),
        video_task=_stream_from_dict(data["video_task"]) if data.get("video_task") else None,
        audio_task=_stream_from_dict(data["audio_task"]) if data.get("audio_task") else None,
        post_flags=PostFlags(**(data.get("post_flags") or {})),
    )


def _normalize_match_key(match_key: object) -> dict[str, Any]:
    """兼容 dict 与六元组 list/tuple 两种匹配键形态。"""
    if isinstance(match_key, (list, tuple)):
        return dict(zip(_MATCH_FIELDS, match_key))
    return dict(match_key or {})


def save_progress(progress: TaskProgress, task_dir: Path | None = None) -> None:
    """保存任务进度到 <task_dir>/<task_id>.json（原子写入，可指定目录覆盖默认值）。"""
    directory = Path(task_dir) if task_dir is not None else DEFAULT_TASK_DIR
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{progress.task_id}.json"
    tmp = directory / f"{progress.task_id}.json.tmp"
    tmp.write_text(json.dumps(_progress_to_dict(progress), ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_progress(task_dir: Path, match_key: dict[str, Any]) -> TaskProgress | None:
    """扫描 task_dir，按六元组匹配键命中第一条任务进度；未命中返回 None。"""
    directory = Path(task_dir)
    if not directory.is_dir():
        return None
    key = _normalize_match_key(match_key)
    for path in sorted(directory.glob("*.json")):
        try:
            progress = _progress_from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue  # 损坏的进度文件跳过，不中断扫描
        if _matches(build_match_key(progress), key):
            return progress
    return None


def list_tasks(task_dir: Path | None = None) -> list[TaskProgress]:
    """列出 task_dir 下全部任务进度（损坏文件跳过）。"""
    directory = Path(task_dir) if task_dir is not None else DEFAULT_TASK_DIR
    if not directory.is_dir():
        return []
    tasks: list[TaskProgress] = []
    for path in sorted(directory.glob("*.json")):
        try:
            tasks.append(_progress_from_dict(json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue
    return tasks


# ---------- 任务生命周期（CLI 语义：marker 标记 + 进度重置） ----------

def _find_progress_path(task_id: str, task_dir: Path | None = None) -> Path | None:
    directory = Path(task_dir) if task_dir is not None else DEFAULT_TASK_DIR
    if not directory.is_dir():
        return None
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if str(data.get("task_id", "")) == str(task_id):
            return path
    return None


def _marker_path(task_id: str, task_dir: Path | None = None) -> Path:
    directory = Path(task_dir) if task_dir is not None else DEFAULT_TASK_DIR
    return directory / f"{task_id}.paused"


def is_paused(task_id: str, task_dir: Path | None = None) -> bool:
    """任务是否处于暂停状态（marker 文件存在即暂停）。"""
    return _marker_path(task_id, task_dir).exists()


def pause_task(task_id: str, task_dir: Path | None = None) -> bool:
    """暂停任务：写 marker；download 命中暂停任务时跳过。"""
    path = _find_progress_path(task_id, task_dir)
    if path is None:
        raise ValueError(f"未找到任务：{task_id}")
    marker = _marker_path(task_id, task_dir)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("", encoding="utf-8")
    return True


def resume_task(task_id: str, task_dir: Path | None = None) -> bool:
    """恢复任务：移除暂停 marker。"""
    marker = _marker_path(task_id, task_dir)
    if marker.exists():
        marker.unlink()
        return True
    return False


def restart_task(task_id: str, task_dir: Path | None = None) -> bool:
    """重来任务：清零两条流的已完成分片（.part 临时文件等长复用，不用删）。"""
    path = _find_progress_path(task_id, task_dir)
    if path is None:
        raise ValueError(f"未找到任务：{task_id}")
    data = json.loads(path.read_text(encoding="utf-8"))
    for stream_key in ("video_task", "audio_task"):
        stream = data.get(stream_key)
        if isinstance(stream, dict):
            stream["completed_chunks"] = []
            stream["total_size"] = None
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    resume_task(task_id, task_dir)
    return True


def delete_task(task_id: str, task_dir: Path | None = None) -> bool:
    """删除任务：移除进度文件与暂停 marker。"""
    path = _find_progress_path(task_id, task_dir)
    if path is None:
        raise ValueError(f"未找到任务：{task_id}")
    path.unlink()
    marker = _marker_path(task_id, task_dir)
    if marker.exists():
        marker.unlink()
    return True


__all__ = [
    "DEFAULT_TASK_DIR", "build_match_key", "list_tasks", "load_progress", "save_progress",
    "is_paused", "pause_task", "resume_task", "restart_task", "delete_task",
]
