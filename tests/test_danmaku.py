"""danmaku 模块离线测试：protobuf 手工字节流解码、xml/json 往返、ass 黄金用例。"""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET

import pytest

from bili_dl.danmaku import decode_seg, to_json, to_xml, xml_to_ass
from bili_dl.models import CanvasConfig


# ---------- protobuf 字节流手工构造 ----------

def _varint(n: int) -> bytes:
    """按 varint 规则编码非负整数。"""
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _vint(field: int, value: int) -> bytes:
    """wire type 0：varint 字段。"""
    return _varint((field << 3) | 0) + _varint(value)


def _ld(field: int, payload: bytes) -> bytes:
    """wire type 2：length-delimited 字段。"""
    return _varint((field << 3) | 2) + _varint(len(payload)) + payload


def _make_elem(*, id_: int, progress: int, mode: int, size: int,
               color: int, content: str) -> bytes:
    """构造一个 DanmakuElem（含 field 6 mid_hash，应被跳过）。"""
    return (
        _vint(1, id_)
        + _vint(2, progress)
        + _vint(3, mode)
        + _vint(4, size)
        + _vint(5, color)
        + _ld(6, b"mid_hash_should_be_skipped")
        + _ld(7, content.encode("utf-8"))
    )


class TestDecodeSeg:
    def test_basic(self):
        e1 = _make_elem(id_=42, progress=12345, mode=1, size=25,
                        color=0xFFFFFF, content="你好")
        e2 = _make_elem(id_=2 ** 40, progress=0, mode=4, size=18,
                        color=0x000000, content="x")
        body = _ld(1, e1) + _ld(1, e2)
        assert decode_seg(body) == [
            {"id": 42, "progress": 12345, "mode": 1, "size": 25,
             "color": 0xFFFFFF, "content": "你好"},
            {"id": 2 ** 40, "progress": 0, "mode": 4, "size": 18,
             "color": 0x000000, "content": "x"},
        ]

    def test_empty_body(self):
        assert decode_seg(b"") == []

    def test_content_field_is_7_not_6(self):
        # field 6 是 mid_hash，content 必须取 field 7
        e = _vint(1, 1) + _ld(6, b"hash") + _ld(7, "正文".encode("utf-8"))
        elems = decode_seg(_ld(1, e))
        assert elems[0]["content"] == "正文"


# ---------- to_xml / to_json 往返 ----------

ELEMS: list[dict] = [
    {"id": 1, "progress": 0, "mode": 1, "size": 25, "color": 16777215, "content": "滚动<弹幕>"},
    {"id": 2, "progress": 1500, "mode": 4, "size": 18, "color": 0xFFFFFF, "content": "底部"},
]


class TestToXmlToJson:
    def test_to_xml_roundtrip(self):
        xml = to_xml(ELEMS)
        root = ET.fromstring(xml)
        ds = root.findall(".//d")
        assert [d.get("p") for d in ds] == ["0,1,25,16777215", "1500,4,18,16777215"]
        assert [d.text for d in ds] == ["滚动<弹幕>", "底部"]

    def test_to_json_roundtrip(self):
        assert json.loads(to_json(ELEMS)) == ELEMS


# ---------- xml_to_ass 黄金用例 ----------

class TestXmlToAss:
    def test_golden(self):
        xml = to_xml([
            {"id": 1, "progress": 0, "mode": 1, "size": 25, "color": 0xFFFFFF, "content": "测试"},
            {"id": 2, "progress": 500, "mode": 1, "size": 25, "color": 0xFFFFFF, "content": "测试"},
            {"id": 3, "progress": 1000, "mode": 1, "size": 25, "color": 0xFFFFFF, "content": "测试"},
            {"id": 4, "progress": 2000, "mode": 4, "size": 25, "color": 0xFFFFFF, "content": "底部"},
            {"id": 5, "progress": 2000, "mode": 5, "size": 25, "color": 0xFFFFFF, "content": "顶部"},
        ])
        out = xml_to_ass(xml, CanvasConfig())
        dialogues = [ln for ln in out.splitlines() if ln.startswith("Dialogue:")]
        # 前两条滚动弹幕间隔 0.5s < (宽+gap)/速度，第二条顺延到轨道 1；
        # 第三条 1.0s 时轨道 0 已腾出，回到轨道 0
        assert dialogues == [
            "Dialogue: 0,0:00:00.00,0:00:15.00,弹幕,,0,0,0,,{\\move(1280,0,-60,0)}测试",
            "Dialogue: 0,0:00:00.50,0:00:15.50,弹幕,,0,0,0,,{\\move(1280,32,-60,32)}测试",
            "Dialogue: 0,0:00:01.00,0:00:16.00,弹幕,,0,0,0,,{\\move(1280,0,-60,0)}测试",
            "Dialogue: 0,0:00:02.00,0:00:17.00,弹幕,,0,0,0,,{\\an2\\pos(640,720)}底部",
            "Dialogue: 0,0:00:02.00,0:00:17.00,弹幕,,0,0,0,,{\\an8\\pos(640,0)}顶部",
        ]
        assert "PlayResX: 1280" in out
        assert "PlayResY: 720" in out
        assert ("Style: 弹幕,黑体,25,&H4DFFFFFF,&H4DFFFFFF,&H4D000000,&H4D000000,"
                "0,0,0,0,100,100,0,0,1,0.8,0,7,0,0,0,1") in out

    def test_lane_overflow_drops(self):
        # 默认画布滚动轨道数 = int(720*0.5/32) = 11，同时刻 12 条弹幕应丢弃 1 条
        xml = to_xml([
            {"id": i, "progress": 0, "mode": 1, "size": 25, "color": 0xFFFFFF, "content": "测"}
            for i in range(12)
        ])
        out = xml_to_ass(xml, CanvasConfig())
        dialogues = [ln for ln in out.splitlines() if ln.startswith("Dialogue:")]
        assert len(dialogues) == 11

    def test_sorts_by_time(self):
        xml = to_xml([
            {"id": 1, "progress": 2000, "mode": 4, "size": 25, "color": 0xFFFFFF, "content": "b"},
            {"id": 2, "progress": 1000, "mode": 4, "size": 25, "color": 0xFFFFFF, "content": "a"},
        ])
        out = xml_to_ass(xml, CanvasConfig())
        dialogues = [ln for ln in out.splitlines() if ln.startswith("Dialogue:")]
        assert dialogues[0].split(",")[1] == "0:00:01.00"
        assert dialogues[1].split(",")[1] == "0:00:02.00"

    def test_time_offset(self):
        xml = to_xml([
            {"id": 1, "progress": 0, "mode": 4, "size": 25, "color": 0xFFFFFF, "content": "x"},
        ])
        out = xml_to_ass(xml, CanvasConfig(time_offset=2.5))
        assert "Dialogue: 0,0:00:02.50," in out

    def test_unknown_mode_dropped(self):
        xml = to_xml([
            {"id": 1, "progress": 0, "mode": 9, "size": 25, "color": 0xFFFFFF, "content": "BAS"},
        ])
        out = xml_to_ass(xml, CanvasConfig())
        assert not [ln for ln in out.splitlines() if ln.startswith("Dialogue:")]
