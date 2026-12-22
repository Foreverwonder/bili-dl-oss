"""bili-dl 配置管理：自有 config.json + 首次运行自动从 exe 配置导入。

设计文档第八节约定：
- 自有配置位于 Skill 根目录 config.json；
- 首次运行时若自有配置不存在，自动从
  %APPDATA%/com.lanyeeee.bilibili-video-downloader/config.json 导入
  原项目 Config 全部 31 个字段，缺字段用 DEFAULTS 补齐；
- enable_file_logger 照常导入，但在 CLI 场景不生效（仅为兼容保留）；
- 凭证安全：导入/读取/保存过程不得打印 sessdata。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

# 路径常量（允许硬编码路径，禁止硬编码凭证值）
SKILL_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = SKILL_ROOT / "config.json"
EXE_CONFIG_DIR = Path(os.environ.get("APPDATA", "")) / "com.lanyeeee.bilibili-video-downloader"
EXE_CONFIG_PATH = EXE_CONFIG_DIR / "config.json"

# CLI 场景导入但不生效的字段（标注）
NON_EFFECTIVE_FIELDS: tuple[str, ...] = ("enable_file_logger",)

# 弹幕样式 13 项（与源码 CanvasConfig 一致；bottom_percentage 因 serde skip 不入配置文件）
DANMAKU_CONFIG_DEFAULTS: dict[str, Any] = {
    "duration": 15.0,
    "width": 1280,
    "height": 720,
    "font": "黑体",
    "font_size": 25,
    "width_ratio": 1.2,
    "horizontal_gap": 20.0,
    "lane_size": 32,
    "float_percentage": 0.5,
    "alpha": 0.7,
    "bold": False,
    "outline": 0.8,
    "time_offset": 0.0,
}

# 原项目 Config 全部 31 个字段的合理默认值（照抄 exe 配置的键名）
DEFAULTS: dict[str, Any] = {
    "download_dir": "",
    "enable_file_logger": False,  # 仅兼容保留，CLI 场景不生效
    "sessdata": "",
    "video_quality_priority": [
        "720P", "8K", "Dolby", "HDR", "4K", "1080P60", "1080P+",
        "1080P", "AiRepair", "720P60", "480P", "360P", "240P",
    ],
    "codec_type_priority": ["AVC", "HEVC", "AV1"],
    "audio_quality_priority": ["HiRes", "Dolby", "192K", "132K", "64K"],
    "download_video": True,
    "download_audio": True,
    "auto_merge": True,
    "embed_chapter": True,
    "embed_skip": True,
    "download_xml_danmaku": True,
    "download_ass_danmaku": True,
    "download_json_danmaku": True,
    "download_subtitle": True,
    "download_cover": True,
    "download_nfo": True,
    "download_json": True,
    "dir_fmt": "{collection_title}/{episode_title}",
    "dir_fmt_for_part": "{collection_title}/{episode_title}/{episode_title}-P{part_order} {part_title}",
    "time_fmt": "%Y-%m-%d_%H-%M-%S",
    "proxy_mode": "NoProxy",
    "proxy_host": "127.0.0.1",
    "proxy_port": 7890,
    "task_concurrency": 3,
    "task_download_interval_sec": 0,
    "chunk_concurrency": 16,
    "chunk_download_interval_sec": 0,
    "danmaku_config": dict(DANMAKU_CONFIG_DEFAULTS),
    "file_exist_action": "Overwrite",
    "auto_start_download_task": True,
}

FIELD_NAMES: tuple[str, ...] = tuple(DEFAULTS)

LOGIN_HINT = (
    "尚未登录：未找到可导入的 exe 配置文件。"
    "请先打开一次 bilibili-video-downloader exe 完成登录"
    "（下次运行 bili-dl 会自动导入其配置），或运行 bili-dl login 扫码登录。"
)


class ConfigError(Exception):
    """配置读写错误（中文提示）。"""


def default_config() -> dict[str, Any]:
    """返回 DEFAULTS 的深拷贝，避免调用方污染模块级默认值。"""
    return json.loads(json.dumps(DEFAULTS, ensure_ascii=False))


def _normalize(raw: dict[str, Any]) -> dict[str, Any]:
    """补齐缺失字段为默认值；danmaku_config 按字段单独补齐；未知字段原样保留。"""
    cfg = default_config()
    for key, value in raw.items():
        if key == "danmaku_config" and isinstance(value, dict):
            merged = dict(DANMAKU_CONFIG_DEFAULTS)
            merged.update(value)
            cfg[key] = merged
        else:
            cfg[key] = value
    return cfg


def load_config(
    config_path: Path | None = None,
    exe_config_path: Path | None = None,
) -> dict[str, Any]:
    """读取配置。

    优先级：自有 config.json > exe 配置（仅首次导入一次）> 纯默认值。
    exe 配置不存在时生成默认配置并向 stderr 输出中文提示。
    全程不打印 sessdata。
    """
    path = Path(config_path) if config_path else CONFIG_PATH
    if path.exists():
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
        except (json.JSONDecodeError, OSError) as exc:
            raise ConfigError(f"读取配置文件失败：{path}（{exc}）") from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"配置文件格式异常（应为 JSON 对象）：{path}")
        return _normalize(raw)

    exe_path = Path(exe_config_path) if exe_config_path else EXE_CONFIG_PATH
    if exe_path.exists():
        try:
            with open(exe_path, encoding="utf-8") as f:
                raw = json.load(f)
        except (json.JSONDecodeError, OSError) as exc:
            raise ConfigError(f"读取 exe 配置文件失败：{exe_path}（{exc}）") from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"exe 配置文件格式异常（应为 JSON 对象）：{exe_path}")
        cfg = _normalize(raw)
        save_config(cfg, path)
        print(
            f"已从 exe 配置导入 {len(FIELD_NAMES)} 个字段到 {path}"
            f"（{', '.join(NON_EFFECTIVE_FIELDS)} 已导入但在 CLI 场景不生效）。",
            file=sys.stderr,
        )
        return cfg

    # exe 配置也不存在：生成默认配置并给出中文提示
    cfg = default_config()
    save_config(cfg, path)
    print(LOGIN_HINT, file=sys.stderr)
    return cfg


def save_config(config: dict[str, Any], config_path: Path | None = None) -> None:
    """保存配置到本地文件（原子写入，凭证只落本地磁盘，不做任何输出）。"""
    path = Path(config_path) if config_path else CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
        tmp.replace(path)
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        raise ConfigError(f"写入配置文件失败：{path}（{exc}）") from exc
