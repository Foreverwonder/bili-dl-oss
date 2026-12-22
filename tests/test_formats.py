"""formats.select / available_formats 的单测（全离线）。

覆盖：三级优先级命中、画质/编码/音频降级、缺失分支、backup_url 解析、info 展示清单。
"""
from __future__ import annotations

import pytest

from bili_dl.formats import (
    AUDIO_ID_MAP,
    QUALITY_ID_MAP,
    available_formats,
    select,
)


def make_video(qid: int, codecs: str, bandwidth: int = 1000, size: int | None = None,
               base: str = "http://cdn/main", backups: list[str] | None = None) -> dict:
    return {
        "id": qid,
        "codecs": codecs,
        "base_url": f"{base}-{qid}-{codecs.split('.')[0]}",
        "backup_url": backups if backups is not None else ["http://cdn/bk"],
        "bandwidth": bandwidth,
        **({"size": size} if size is not None else {}),
    }


def make_audio(qid: int, codecs: str = "mp4a.40.2", bandwidth: int = 100) -> dict:
    return {
        "id": qid,
        "codecs": codecs,
        "base_url": f"http://cdn/audio-{qid}",
        "backup_url": None,  # B站可能返回 null
        "bandwidth": bandwidth,
    }


@pytest.fixture
def dash() -> dict:
    """模拟 playurl 返回的 data：116/80(avc,hev)/64 三档画质 + 30251/30216/30280 三档音质。"""
    return {
        "quality": 80,
        "fnval": 4048,
        "dash": {
            "video": [
                make_video(116, "avc1.640032"),
                make_video(80, "avc1.640032", backups=["http://bk1", "http://bk2"], size=12345),
                make_video(80, "hev1.1.6.L150"),
                make_video(64, "avc1.640028"),
            ],
            "audio": [make_audio(30251), make_audio(30216), make_audio(30280)],
        },
    }


class TestSelect:
    def test_三级优先级全部命中(self, dash: dict) -> None:
        video, audio = select(dash, [80, 64, 116], ["avc", "hev"], [30216, 30280])
        assert video.quality_id == 80
        assert video.codec == "avc1.640032"
        assert video.url == "http://cdn/main-80-avc1"
        assert video.backup_urls == ["http://bk1", "http://bk2"]
        assert video.size_hint == 12345
        assert audio.quality_id == 30216
        assert audio.url == "http://cdn/audio-30216"

    def test_画质降级_按优先级列表顺序(self, dash: dict) -> None:
        video, _ = select(dash, [120, 64], ["avc"], [30216])
        assert video.quality_id == 64

    def test_编码降级_同画质下偏好编码缺失时任取(self, dash: dict) -> None:
        video, _ = select(dash, [80], ["av01"], [30216])
        assert video.quality_id == 80
        # 80 画质下没有 av01，降级取该画质下第一个候选（avc）
        assert video.codec == "avc1.640032"

    def test_编码二级优先命中hev(self, dash: dict) -> None:
        video, _ = select(dash, [80], ["hev", "avc"], [30216])
        assert video.quality_id == 80
        assert video.codec == "hev1.1.6.L150"

    def test_画质优先级全部未命中_降级取列表第一个(self, dash: dict) -> None:
        video, _ = select(dash, [127, 126], ["avc"], [30216])
        assert video.quality_id == 116  # DASH video 列表第一项

    def test_音频优先级未命中_降级取列表第一个(self, dash: dict) -> None:
        _, audio = select(dash, [80], ["avc"], [30250, 30232])
        assert audio.quality_id == 30251

    def test_优先级条目支持画质与音质名称(self, dash: dict) -> None:
        video, audio = select(dash, ["1080P"], ["AVC"], ["192K"])
        assert video.quality_id == QUALITY_ID_MAP["1080P"] == 80
        assert audio.quality_id == AUDIO_ID_MAP["192K"] == 30216

    def test_空优先级列表_降级取默认(self, dash: dict) -> None:
        video, audio = select(dash, [], [], [])
        assert video.quality_id == 116
        assert audio.quality_id == 30251

    def test_缺少视频流_报错(self) -> None:
        with pytest.raises(ValueError, match="视频流"):
            select({"dash": {"video": [], "audio": [make_audio(30216)]}}, [80], ["avc"], [30216])

    def test_缺少音频流_报错(self) -> None:
        with pytest.raises(ValueError, match="音频流"):
            select({"dash": {"video": [make_video(80, "avc1")], "audio": []}}, [80], ["avc"], [30216])

    def test_backup_url为null时解析为空列表(self, dash: dict) -> None:
        _, audio = select(dash, [80], ["avc"], [30216])
        assert audio.backup_urls == []

    def test_兼容直接传入dash子对象(self, dash: dict) -> None:
        video, audio = select(dash["dash"], [64], ["avc"], [30280])
        assert video.quality_id == 64
        assert audio.quality_id == 30280


class TestAvailableFormats:
    def test_返回去重分组与名称映射(self, dash: dict) -> None:
        info = available_formats(dash)
        video_ids = [v["id"] for v in info["video"]]
        assert video_ids == sorted([116, 80, 64], reverse=True)
        q80 = next(v for v in info["video"] if v["id"] == 80)
        assert q80["name"] == "1080P"
        assert sorted(q80["codecs"]) == ["avc1.640032", "hev1.1.6.L150"]
        audio_ids = [a["id"] for a in info["audio"]]
        assert audio_ids == [30280, 30251, 30216]  # 按 id 降序
        assert {a["id"]: a["name"] for a in info["audio"]}[30216] == "192K"

    def test_未知画质id用数字命名(self) -> None:
        info = available_formats({"dash": {"video": [make_video(999, "avc1")], "audio": []}})
        assert info["video"][0]["name"] == "999"
