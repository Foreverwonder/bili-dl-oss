"""wbi 签名单元测试：固定 img_key/sub_key + 固定 wts，断言黄金值与确定性。"""
from __future__ import annotations

import pytest

from bili_dl.wbi import get_mixin_key, get_url_encoded, sign

IMG_KEY = "0123456789abcdef0123456789abcdef"
SUB_KEY = "fedcba9876543210fedcba9876543210"
WTS = 1700000000

# 黄金值：按算法独立手算一次（MIXIN_KEY_ENC_TAB 前 32 位重排 + 参数排序
# + RFC 风格编码（过滤 '!'()*）+ md5(query + mixin_key)）。
GOLDEN_MIXIN = "1022a87ffdaf532cb45ee953dce8c96d"
GOLDEN_QUERY = "bar=Two%20%E4%B8%89&filter=ab&foo=one&wts=1700000000"
GOLDEN_W_RID = "52f4166255cc04baac7550cfc8766598"

PARAMS = [("foo", "one"), ("bar", "Two 三"), ("filter", "a!'()*b")]


def _signed(p: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return sign(list(p), img_key=IMG_KEY, sub_key=SUB_KEY, wts=WTS)


def test_mixin_key_golden() -> None:
    assert get_mixin_key(IMG_KEY + SUB_KEY) == GOLDEN_MIXIN


def test_sign_appends_wts_and_w_rid() -> None:
    out = _signed(PARAMS)
    keys = [k for k, _ in out]
    assert keys == ["bar", "filter", "foo", "wts", "w_rid"]


def test_sign_w_rid_golden() -> None:
    out = dict(_signed(PARAMS))
    assert out["wts"] == str(WTS)
    assert out["w_rid"] == GOLDEN_W_RID


def test_sign_is_deterministic_with_fixed_wts() -> None:
    assert _signed(PARAMS) == _signed(PARAMS)
    assert _signed(PARAMS) == _signed(list(reversed(PARAMS)))


def test_sign_does_not_mutate_input() -> None:
    p = [("b", "2"), ("a", "1")]
    _signed(p)
    assert p == [("b", "2"), ("a", "1")]


def test_filtered_chars_dropped_not_encoded() -> None:
    """'!'()* 六字符应被直接过滤（而非编码或转义）。"""
    assert get_url_encoded("a!'()*b") == "ab"


def test_unreserved_chars_kept() -> None:
    assert get_url_encoded("A-z_0.9~") == "A-z_0.9~"


def test_reserved_chars_percent_encoded() -> None:
    assert get_url_encoded("a b&c=d/e") == "a%20b%26c%3Dd%2Fe"
    assert get_url_encoded("三") == "%E4%B8%89"


def test_sign_wts_defaults_to_int_time() -> None:
    out = dict(sign([("k", "v")], img_key=IMG_KEY, sub_key=SUB_KEY))
    assert out["wts"].isdigit()


def _raising_fetcher() -> tuple[str, str]:
    raise ValueError("获取wbi keys失败(测试注入)")


def test_sign_requires_keys_or_fetchable_nav() -> None:
    """未提供 key 且注入的取键函数失败时，应抛出中文错误而非继续签名。"""
    with pytest.raises(ValueError, match="wbi"):
        sign([("k", "v")], wts=WTS, key_fetcher=_raising_fetcher)
