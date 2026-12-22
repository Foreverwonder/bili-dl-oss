"""naming.render / filename_filter 的单测（全离线，黄金用例）。

filename_filter 字符集固化自源码
lanyeeee/bilibili-video-downloader main 分支 src-tauri/src/utils.rs：
  \\ / \\n → 空格；: → ：；* → ⭐；? → ？；" → '；< → 《；> → 》；| → 丨
  之后 trim → 去尾部 '.' → 再 trim。源码未过滤其余控制字符，本实现照搬。
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from bili_dl.models import FmtParams
from bili_dl.naming import filename_filter, render


def make_params(**over) -> FmtParams:
    base = dict(
        task_id="t-1", episode_type="normal", aid=42, bvid="BV1xx411c7mD", cid=7,
        ep_id=None, duration=600, pub_ts=1700000000, collection_title="合集A",
        episode_title="第1话 开场", episode_order=1, part_title=None, part_order=None,
        up_name="UP主", up_uid=5, create_ts=1700000100,
        video_quality="720P", codec_type="AVC", audio_quality="192K",
    )
    base.update(over)
    return FmtParams(**base)


class TestFilenameFilter:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("a<b>c:d\"e/f\\g|h?i*j", "a《b》c：d'e f g丨h？i⭐j"),
            ("视频名...", "视频名"),
            ("...  ", ""),
            ("  两端空格  ", "两端空格"),
            ("换行\n名", "换行 名"),
            ("正常名字-1_2.3", "正常名字-1_2.3"),
            ("《已合法》『』", "《已合法》『』"),
            ("", ""),
        ],
    )
    def test_黄金用例(self, raw: str, expected: str) -> None:
        assert filename_filter(raw) == expected


class TestRender:
    CFG = {"dir_fmt": "{collection_title}/{episode_title}", "time_fmt": "%Y-%m-%d"}

    def test_基础渲染_最后一段是文件名(self) -> None:
        d, fn = render(make_params(), self.CFG)
        assert d == Path("合集A")
        assert fn == "第1话 开场"

    def test_时间按time_fmt本地时区格式化(self) -> None:
        cfg = {"dir_fmt": "{pub_ts}/{create_ts}", "time_fmt": "%Y年%m月%d日"}
        d, fn = render(make_params(), cfg)
        # 期望值用同一 strftime 口径计算（验证格式串透传与变量接入；时区取本机）
        exp_dir = time.strftime("%Y年%m月%d日", time.localtime(1700000000))
        exp_fn = time.strftime("%Y年%m月%d日", time.localtime(1700000100))
        assert str(d) == exp_dir
        assert fn == exp_fn

    def test_变量值中的非法字符被过滤且不产生新层(self) -> None:
        d, fn = render(make_params(collection_title="A/B:C?"), self.CFG)
        assert str(d) == "A B：C？"
        assert fn == "第1话 开场"

    def test_None变量渲染为空串且空段剔除(self) -> None:
        d, fn = render(make_params(bvid=None),
                       {"dir_fmt": "{bvid}/{collection_title}/{episode_title}", "time_fmt": "%Y-%m-%d"})
        assert str(d) == "合集A"
        assert fn == "第1话 开场"

    def test_整段为空时目录退化为当前目录(self) -> None:
        d, fn = render(make_params(bvid=None),
                       {"dir_fmt": "{bvid}/{episode_title}", "time_fmt": "%Y-%m-%d"})
        assert str(d) == "."
        assert fn == "第1话 开场"

    def test_分P时切换dir_fmt_for_part(self) -> None:
        cfg = {
            "dir_fmt": "{collection_title}/{episode_title}",
            "dir_fmt_for_part": "{collection_title}/P{part_order}-{part_title}/{episode_title}",
            "time_fmt": "%Y-%m-%d",
        }
        d, fn = render(make_params(part_title="第二P", part_order=2), cfg)
        assert d == Path("合集A") / "P2-第二P"
        assert fn == "第1话 开场"

    def test_part_title为空串时仍用dir_fmt(self) -> None:
        cfg = {
            "dir_fmt": "{collection_title}/{episode_title}",
            "dir_fmt_for_part": "{part_title}/{episode_title}",
            "time_fmt": "%Y-%m-%d",
        }
        d, _fn = render(make_params(part_title=""), cfg)
        assert str(d) == "合集A"

    def test_未知变量替换为空串不抛异常(self) -> None:
        d, fn = render(make_params(),
                       {"dir_fmt": "{不存在的变量}/{episode_title}", "time_fmt": "%Y-%m-%d"})
        assert str(d) == "."
        assert fn == "第1话 开场"

    def test_配置缺模板不抛异常(self) -> None:
        d, fn = render(make_params(), {})
        assert fn == "第1话 开场"  # 缺省模板退化为 {episode_title}

    def test_数字字段与混合模板(self) -> None:
        d, fn = render(make_params(),
                       {"dir_fmt": "[{pub_ts:%Y}]{collection_title}-{aid}/{episode_order}.{episode_title}",
                        "time_fmt": "%Y-%m-%d"})
        exp_year = time.strftime("%Y", time.localtime(1700000000))
        assert str(d) == f"[{exp_year}]合集A-42"
        assert fn == "1.第1话 开场"
