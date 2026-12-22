"""文件命名：模板渲染 + 文件名非法字符过滤（净室复刻原项目 fmt_params.rs + utils.rs 行为）。

契约见设计文档第六节：
  render(params: FmtParams, config: dict) -> tuple[Path, str]   # (episode_dir, filename)

行为说明：
- config["dir_fmt"] 为目录模板；params.part_title 非空时改用 config["dir_fmt_for_part"]；
- pub_ts / create_ts 按 config["time_fmt"]（strftime 格式）本地时区格式化；
  模板里也支持内联格式 {pub_ts:%Y%m%d}（覆盖 time_fmt）；
- 模板按 "/" 分层，逐层渲染、逐层过滤非法字符、剔除空段；最后一段是文件名，其余拼 episode_dir；
- 未知变量 / None 变量替换为空串，渲染全程不抛异常中断下载。
"""
from __future__ import annotations

import dataclasses
import re
import time
from pathlib import Path

from bili_dl.models import FmtParams

# 非法字符映射表，固化自源码 utils.rs 的 filename_filter：
#   \ / \n → 空格；: → ：；* → ⭐；? → ？；" → '；< → 《；> → 》；| → 丨
# 其余控制字符源码未处理，照搬不过滤。
_FILENAME_TRANS: dict[str, str] = {
    "\\": " ",
    "/": " ",
    "\n": " ",
    ":": "：",
    "*": "⭐",
    "?": "？",
    '"': "'",
    "<": "《",
    ">": "》",
    "|": "丨",
}

_VAR_RE = re.compile(r"\{(\w+)(?::([^{}]*))?\}")
_DEFAULT_TIME_FMT = "%Y-%m-%d"


def filename_filter(s: str) -> str:
    """过滤文件名非法字符（照搬源码：映射 → trim → 去尾部 '.' → 再 trim）。"""
    out = "".join(_FILENAME_TRANS.get(ch, ch) for ch in s)
    return out.strip().rstrip(".").strip()


def _format_ts(ts: int, time_fmt: str) -> str:
    try:
        return time.strftime(time_fmt, time.localtime(int(ts)))
    except (ValueError, TypeError, OverflowError):
        return str(ts)  # 时间格式化失败时退回原始时间戳，不中断下载


def _render_segment(template: str, params: FmtParams, time_fmt: str) -> str:
    """渲染单层模板：变量缺失 / None / 未知一律替换为空串。"""

    def _sub(match: re.Match[str]) -> str:
        name, inline_fmt = match.group(1), match.group(2)
        if name in ("pub_ts", "create_ts"):
            return _format_ts(getattr(params, name, 0), inline_fmt or time_fmt)
        value = getattr(params, name, None)
        return "" if value is None else str(value)

    return _VAR_RE.sub(_sub, template)


def render(params: FmtParams, config: dict) -> tuple[Path, str]:
    """渲染命名模板，返回 (episode_dir, filename)。episode_dir 为相对目录结构。"""
    config = config or {}
    time_fmt = str(config.get("time_fmt") or _DEFAULT_TIME_FMT)
    if params.part_title:
        template = str(config.get("dir_fmt_for_part") or config.get("dir_fmt") or "{episode_title}")
    else:
        template = str(config.get("dir_fmt") or "{episode_title}")

    segments: list[str] = []
    for raw_segment in template.split("/"):
        segment = filename_filter(_render_segment(raw_segment, params, time_fmt))
        if segment:
            segments.append(segment)

    if not segments:
        return Path("."), ""
    filename = segments[-1]
    episode_dir = "/".join(segments[:-1])
    return (Path(episode_dir) if episode_dir else Path(".")), filename


def param_names() -> list[str]:
    """返回 FmtParams 全部字段名（可用于校验模板变量拼写）。"""
    return [f.name for f in dataclasses.fields(FmtParams)]


__all__ = ["filename_filter", "param_names", "render"]
