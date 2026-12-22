"""subtitle 模块离线测试：bcc → srt 黄金用例（含毫秒进位与时间钳制）+ subtitle-only 辅助函数。"""
from bili_dl.subtitle import bcc_to_srt, bcc_to_transcript, pick_track


def test_basic_with_ms_carry():
    sub = {"body": [
        {"from": 0.5, "to": 1.99995, "content": "第一行"},
        {"from": 61.25, "to": 3661.75, "content": "第二行"},
    ]}
    expected = (
        "1\n00:00:00,500 --> 00:00:02,000\n第一行\n\n"
        "2\n00:01:01,250 --> 01:01:01,750\n第二行\n"
    )
    assert bcc_to_srt(sub) == expected


def test_clamp_negative_and_inverted():
    sub = {"body": [
        {"from": -2.0, "to": 1.0, "content": "负起点"},
        {"from": 5.0, "to": 4.0, "content": "倒置"},
    ]}
    expected = (
        "1\n00:00:00,000 --> 00:00:01,000\n负起点\n\n"
        "2\n00:00:05,000 --> 00:00:05,000\n倒置\n"
    )
    assert bcc_to_srt(sub) == expected


def test_empty_body():
    assert bcc_to_srt({"body": []}) == ""
    assert bcc_to_srt({}) == ""


# ---------- subtitle-only：轨道选择 ----------

def test_pick_track_prefers_ai_zh():
    subs = [
        {"lan": "ai-en", "subtitle_url": "//x/en.json"},
        {"lan": "ai-zh", "subtitle_url": "//x/zh.json"},
        {"lan": "zh-CN", "subtitle_url": "//x/cc.json"},
    ]
    assert pick_track(subs)["lan"] == "ai-zh"


def test_pick_track_explicit_lang():
    subs = [
        {"lan": "ai-zh", "subtitle_url": "//x/zh.json"},
        {"lan": "ai-en", "subtitle_url": "//x/en.json"},
    ]
    assert pick_track(subs, preferred="ai-en")["lan"] == "ai-en"


def test_pick_track_fallback_first():
    subs = [{"lan": "zh-CN", "subtitle_url": "//x/cc.json"}]
    assert pick_track(subs) is subs[0]


def test_pick_track_empty():
    assert pick_track([]) is None
    assert pick_track(None) is None


# ---------- subtitle-only：文稿生成 ----------

def test_transcript_basic():
    sub = {"body": [
        {"from": 5.0, "to": 7.0, "content": "大家好"},
        {"from": 3661.25, "to": 3665.0, "content": "继续讲"},
    ]}
    expected = "[00:00:05] 大家好\n[01:01:01] 继续讲\n"
    assert bcc_to_transcript(sub) == expected


def test_transcript_empty():
    assert bcc_to_transcript({"body": []}) == ""
    assert bcc_to_transcript({}) == ""
