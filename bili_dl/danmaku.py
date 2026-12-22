"""弹幕处理：protobuf 手写解码 → xml/json 合成 → danmu2ass 算法行为复刻转 ass。

只处理 wire type 0（varint）与 2（length-delimited），
DmSegMobileReply{ elems: repeated DanmakuElem }；
DanmakuElem 字段号：id=1 / progress=2 / mode=3 / fontsize=4 / color=5 /
content=7；field 6 是 mid_hash（发送者哈希），跳过不解析。
"""
from __future__ import annotations

import json
import logging
import unicodedata
import xml.etree.ElementTree as ET

from .models import CanvasConfig

logger = logging.getLogger(__name__)

__all__ = ["decode_seg", "to_xml", "to_json", "xml_to_elems", "xml_to_ass"]

_WIRE_VARINT = 0
_WIRE_LD = 2

# 弹幕模式：1-3 滚动、4 底部固定、5 顶部固定，其余丢弃
_SCROLL_MODES = {1, 2, 3}
_BOTTOM_MODE = 4
_TOP_MODE = 5


# ---------- protobuf 解码（纯手写，无第三方依赖） ----------

def _read_varint(data: bytes, pos: int) -> tuple[int, int]:
    """从 data[pos:] 读一个 varint，返回 (值, 新位置)。"""
    result = 0
    shift = 0
    while True:
        if pos >= len(data):
            raise ValueError("protobuf 解码失败：varint 数据越界")
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, pos
        shift += 7
        if shift >= 70:
            raise ValueError("protobuf 解码失败：varint 过长")


def _parse_fields(data: bytes) -> dict[int, list[int | bytes]]:
    """按字段号解析一条 message，只支持 varint 与 length-delimited。"""
    fields: dict[int, list[int | bytes]] = {}
    pos = 0
    while pos < len(data):
        tag, pos = _read_varint(data, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if field_num == 0:
            raise ValueError("protobuf 解码失败：非法字段号 0")
        if wire_type == _WIRE_VARINT:
            varint_val, pos = _read_varint(data, pos)
            value: int | bytes = varint_val
        elif wire_type == _WIRE_LD:
            length, pos = _read_varint(data, pos)
            if pos + length > len(data):
                raise ValueError("protobuf 解码失败：length-delimited 长度越界")
            value = data[pos:pos + length]
            pos += length
        else:
            raise ValueError(
                f"protobuf 解码失败：不支持的 wire type {wire_type}"
                "（只处理 varint 与 length-delimited）"
            )
        fields.setdefault(field_num, []).append(value)
    return fields


def decode_seg(body: bytes) -> list[dict]:
    """解码一段弹幕 protobuf（DmSegMobileReply）为 elem 字典列表。

    返回元素形如 {id, progress, mode, size, color, content}，
    progress 为相对段内毫秒。
    """
    elems: list[dict] = []
    for raw in _parse_fields(body).get(1, []):  # field 1 = repeated DanmakuElem
        if not isinstance(raw, bytes):
            raise ValueError("protobuf 解码失败：elems 应为嵌套 message")
        f = _parse_fields(raw)
        content_raw = f.get(7, [b""])[0]
        if not isinstance(content_raw, bytes):
            raise ValueError("protobuf 解码失败：content 应为 string（field 7）")
        elems.append({
            "id": int(f.get(1, [0])[0]),
            "progress": int(f.get(2, [0])[0]),
            "mode": int(f.get(3, [0])[0]),
            "size": int(f.get(4, [0])[0]),
            "color": int(f.get(5, [0])[0]),
            "content": content_raw.decode("utf-8"),
        })
    return elems


# ---------- xml / json 合成 ----------

def _xml_escape_text(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def to_xml(elems: list[dict]) -> str:
    """把 elem 列表合成为 B 站弹幕 XML（<d p="progress,mode,size,color">）。"""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<i>",
        "<chatserver>chat.bilibili.com</chatserver>",
        "<chatid>0</chatid>",
        "<source>k-v</source>",
    ]
    for e in elems:
        p = f"{e['progress']},{e['mode']},{e['size']},{e['color']}"
        lines.append(f'<d p="{p}">{_xml_escape_text(str(e["content"]))}</d>')
    lines.append("</i>")
    return "\n".join(lines) + "\n"


def to_json(elems: list[dict]) -> str:
    """把 elem 列表合成为 JSON（对象数组）。"""
    return json.dumps(elems, ensure_ascii=False, indent=2)


def xml_to_elems(xml: str) -> list[dict]:
    """把弹幕 XML（含 to_xml 的输出与 B 站历史 xml）解析回 elem 列表。

    注意：p[0] 按毫秒解释（与 to_xml 输出的约定一致）。
    """
    root = ET.fromstring(xml)
    elems: list[dict] = []
    for d in root.iter("d"):
        p = (d.get("p") or "").split(",")
        if len(p) < 4:
            logger.warning("弹幕 XML 中存在 p 属性不完整的 <d>，已跳过：%r", d.get("p"))
            continue
        elems.append({
            "id": 0,
            "progress": int(float(p[0])),
            "mode": int(p[1]),
            "size": int(p[2]),
            "color": int(p[3]),
            "content": d.text or "",
        })
    return elems


# ---------- danmu2ass 算法行为复刻 ----------

def _text_width(text: str, font_size: int, width_ratio: float) -> float:
    """估算文本宽度：全角字符按 font_size，半角按 font_size/2，乘 width_ratio。"""
    width = 0.0
    for ch in text:
        width += float(font_size) if unicodedata.east_asian_width(ch) in ("F", "W") else font_size / 2
    return width * width_ratio


def _fmt_num(value: float) -> str:
    return f"{value:g}"


def _ass_time(seconds: float) -> str:
    """秒 → ASS 时间 H:MM:SS.cc。"""
    cs = max(0, round(seconds * 100))
    h, rem = divmod(cs, 360_000)
    m, rem = divmod(rem, 6_000)
    s, c = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{c:02d}"


def _ass_escape(text: str) -> str:
    return text.replace("\r", "").replace("\n", "\\N").replace("{", "（").replace("}", "）")


def _scroll_lane_free(lane: list[tuple[float, float]], t: float, canvas: CanvasConfig) -> bool:
    """滚动弹幕同轨碰撞判定：上一条尾部完全进入屏幕并留出 horizontal_gap 后才可入轨。"""
    if not lane:
        return True
    last_t, last_w = lane[-1]
    if t - last_t >= canvas.duration:
        return True  # 滚动弹幕占用轨道时长为 duration 秒，已完全离屏
    speed = (canvas.width + last_w) / canvas.duration
    return t >= last_t + (last_w + canvas.horizontal_gap) / speed


def _fixed_lane_free(lane: list[tuple[float, float]], t: float, canvas: CanvasConfig) -> bool:
    """固定弹幕同轨碰撞判定：时间窗不重叠即可。"""
    return not lane or t >= lane[-1][0] + canvas.duration


def _ass_header(canvas: CanvasConfig) -> str:
    transparency = int(round((1.0 - canvas.alpha) * 255))
    primary = f"&H{transparency:02X}FFFFFF"
    outline_colour = f"&H{transparency:02X}000000"
    bold = "-1" if canvas.bold else "0"
    return (
        "[Script Info]\n"
        "; 由 bili-dl 生成（danmu2ass 算法行为复刻）\n"
        "ScriptType: v4.00+\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n"
        f"PlayResX: {canvas.width}\n"
        f"PlayResY: {canvas.height}\n"
        "\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
        "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding\n"
        f"Style: 弹幕,{canvas.font},{canvas.font_size},{primary},{primary},"
        f"{outline_colour},{outline_colour},{bold},0,0,0,100,100,0,0,1,"
        f"{canvas.outline:g},0,7,0,0,0,1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )


def xml_to_ass(xml: str, canvas: CanvasConfig) -> str:
    """弹幕 XML → ass 字幕（danmu2ass 行为复刻）。

    弹幕按出现时间排序后逐条入轨；水平轨道数 = int(height * float_percentage
    / lane_size)；滚动弹幕占用轨道 duration 秒，按屏幕通过时间与
    horizontal_gap 判定同轨碰撞，碰撞时顺延下一轨、轨道满则丢弃；
    模式 1-3 滚动、4 底部固定、5 顶部固定，其余丢弃。
    事件时间 = progress 毫秒 + time_offset 偏移。
    """
    elems = xml_to_elems(xml)
    elems.sort(key=lambda e: e["progress"])  # 稳定排序，同刻保持原顺序
    lane_count = int(canvas.height * canvas.float_percentage / canvas.lane_size)
    scroll_lanes: list[list[tuple[float, float]]] = [[] for _ in range(lane_count)]
    top_lanes: list[list[tuple[float, float]]] = [[] for _ in range(lane_count)]
    bottom_lanes: list[list[tuple[float, float]]] = [[] for _ in range(lane_count)]

    dialogues: list[str] = []
    for e in elems:
        mode = e["mode"]
        t = e["progress"] / 1000 + canvas.time_offset
        text = _ass_escape(e["content"])
        width = _text_width(e["content"], canvas.font_size, canvas.width_ratio)
        start = _ass_time(t)
        end = _ass_time(t + canvas.duration)

        if mode in _SCROLL_MODES:
            for idx, lane in enumerate(scroll_lanes):
                if not _scroll_lane_free(lane, t, canvas):
                    continue
                lane.append((t, width))
                y = idx * canvas.lane_size
                effect = f"\\move({canvas.width},{y},{_fmt_num(-width)},{y})"
                break
            else:
                logger.debug("滚动弹幕轨道已满，丢弃：%s", e["content"])
                continue
        elif mode == _BOTTOM_MODE:
            for idx, lane in enumerate(bottom_lanes):
                if not _fixed_lane_free(lane, t, canvas):
                    continue
                lane.append((t, width))
                y = canvas.height - idx * canvas.lane_size
                effect = f"\\an2\\pos({_fmt_num(canvas.width / 2)},{y})"
                break
            else:
                logger.debug("底部固定弹幕轨道已满，丢弃：%s", e["content"])
                continue
        elif mode == _TOP_MODE:
            for idx, lane in enumerate(top_lanes):
                if not _fixed_lane_free(lane, t, canvas):
                    continue
                lane.append((t, width))
                y = idx * canvas.lane_size
                effect = f"\\an8\\pos({_fmt_num(canvas.width / 2)},{y})"
                break
            else:
                logger.debug("顶部固定弹幕轨道已满，丢弃：%s", e["content"])
                continue
        else:
            logger.debug("不支持的弹幕模式 mode=%s，丢弃：%s", mode, e["content"])
            continue

        dialogues.append(f"Dialogue: 0,{start},{end},弹幕,,0,0,0,,{{{effect}}}{text}")

    return _ass_header(canvas) + "".join(line + "\n" for line in dialogues)
