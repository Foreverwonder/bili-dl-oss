"""search.parse 单元测试：BV/av/ep/ss/uid/fid/cheese 全覆盖 + 脏输入。"""
from __future__ import annotations

import pytest

from bili_dl.search import parse


class TestVideo:
    def test_bv_bare(self) -> None:
        t = parse("BV1xx411c7mD")
        assert (t.kind, t.id) == ("video", "BV1xx411c7mD")

    def test_bv_in_url(self) -> None:
        t = parse("https://www.bilibili.com/video/BV1GJ411x7h7/?spm_id_from=1")
        assert (t.kind, t.id) == ("video", "BV1GJ411x7h7")

    def test_b23_tv_video_url(self) -> None:
        t = parse("https://b23.tv/BV1GJ411x7h7")
        assert (t.kind, t.id) == ("video", "BV1GJ411x7h7")

    def test_av_bare(self) -> None:
        t = parse("av170001")
        assert (t.kind, t.id) == ("video", "av170001")

    def test_av_in_url(self) -> None:
        t = parse("https://www.bilibili.com/video/av170001")
        assert (t.kind, t.id) == ("video", "av170001")


class TestBangumi:
    def test_ep_bare(self) -> None:
        t = parse("ep123456")
        assert (t.kind, t.id) == ("bangumi", "ep123456")

    def test_ss_bare(self) -> None:
        t = parse("ss789")
        assert (t.kind, t.id) == ("bangumi", "ss789")

    def test_ep_url(self) -> None:
        t = parse("https://www.bilibili.com/bangumi/play/ep123456")
        assert (t.kind, t.id) == ("bangumi", "ep123456")

    def test_ss_url(self) -> None:
        t = parse("https://www.bilibili.com/bangumi/play/ss789")
        assert (t.kind, t.id) == ("bangumi", "ss789")


class TestCheese:
    def test_cheese_url_ep(self) -> None:
        t = parse("https://www.bilibili.com/cheese/play/ep111")
        assert (t.kind, t.id) == ("cheese", "ep111")

    def test_cheese_url_ss(self) -> None:
        t = parse("https://www.bilibili.com/cheese/play/ss222")
        assert (t.kind, t.id) == ("cheese", "ss222")

    def test_cheese_prefix(self) -> None:
        t = parse("cheese:ep333")
        assert (t.kind, t.id) == ("cheese", "ep333")

    def test_hint_switches_bare_ep_to_cheese(self) -> None:
        t = parse("ep333", hint="cheese")
        assert (t.kind, t.id) == ("cheese", "ep333")


class TestUserAndFav:
    def test_uid_bare_digits(self) -> None:
        t = parse("946974")
        assert (t.kind, t.id) == ("user", "946974")

    def test_uid_prefix(self) -> None:
        t = parse("uid:946974")
        assert (t.kind, t.id) == ("user", "946974")

    def test_space_url(self) -> None:
        t = parse("https://space.bilibili.com/946974")
        assert (t.kind, t.id) == ("user", "946974")

    def test_fid_prefix(self) -> None:
        t = parse("fid:123456")
        assert (t.kind, t.id) == ("fav", "123456")

    def test_fav_url(self) -> None:
        t = parse("https://space.bilibili.com/946974/favlist?fid=123456")
        assert (t.kind, t.id) == ("fav", "123456")


class TestDirtyInput:
    @pytest.mark.parametrize(
        "target",
        [
            "",
            "   ",
            "hello world",
            "bv1xx411c7mD",  # 小写 bv 不是合法 BV 号
            "av12ab",
            "ep1x3",
            "https://example.com/video/BV1GJ411x7h7",
            "fid:",  # 前缀缺号码
            "cheese:av1",  # cheese 前缀只接受 ep/ss
        ],
    )
    def test_value_error(self, target: str) -> None:
        with pytest.raises(ValueError):
            parse(target)


def test_raw_field_preserved() -> None:
    t = parse("BV1xx411c7mD")
    assert t.raw == "BV1xx411c7mD"
