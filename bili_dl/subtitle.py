"""B 站 CC 字幕（bcc JSON）→ SRT 转换 + subtitle-only 辅助函数。"""
from __future__ import annotations

from typing import Any

__all__ = ["bcc_to_srt", "pick_track", "bcc_to_transcript"]


def _fmt_srt_time(seconds: float) -> str:
    """秒 → HH:MM:SS,mmm（毫秒进位由整数除法自然处理，负值钳制为 0）。"""
    total_ms = max(0, round(seconds * 1000))
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def bcc_to_srt(sub_json: dict) -> str:
    """B 站 CC 字幕 JSON（body[].from/to/content）转 SRT 文本。

    时间溢出钳制：负起点归 0，to 小于 from 时钳为 from。
    """
    body = sub_json.get("body") or []
    blocks: list[str] = []
    for idx, item in enumerate(body, start=1):
        start = max(0.0, float(item.get("from", 0.0)))
        end = max(start, float(item.get("to", 0.0)))
        content = str(item.get("content", "")).replace("\r\n", "\n").strip()
        blocks.append(
            f"{idx}\n{_fmt_srt_time(start)} --> {_fmt_srt_time(end)}\n{content}"
        )
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def pick_track(subs: list[dict] | None, preferred: str = "ai-zh") -> dict | None:
    """从字幕轨道列表里挑一条：优先 preferred（默认 ai-zh），没有则回退第一条。

    B 站 AI 字幕轨道 lan 形如 ai-zh / ai-en；CC 字幕形如 zh-CN / en-US。
    """
    if not subs:
        return None
    for s in subs:
        if s.get("lan") == preferred:
            return s
    return subs[0]


def bcc_to_transcript(sub_json: dict) -> str:
    """bcc JSON → 带时间戳的纯文稿（每行一条：[HH:MM:SS] 内容），便于阅读与定位。"""
    body = sub_json.get("body") or []
    lines: list[str] = []
    for item in body:
        start = max(0.0, float(item.get("from", 0.0)))
        total = int(start)
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        content = str(item.get("content", "")).replace("\r\n", "\n").strip()
        if content:
            lines.append(f"[{h:02d}:{m:02d}:{s:02d}] {content}")
    return "\n".join(lines) + ("\n" if lines else "")
