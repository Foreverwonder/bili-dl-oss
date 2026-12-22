"""postprocess 模块离线测试：纯函数黄金用例、ffmpeg 命令拼接、NFO 与 run 总入口。"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from bili_dl import postprocess
from bili_dl.models import PostFlags, PostprocessInput
from bili_dl.postprocess import build_metadata_text, merge_chapters


# ---------- merge_chapters（新段替换旧段重叠区、剩余保留、按 start 升序） ----------

class TestMergeChapters:
    def test_adjacent(self):
        # 相邻相接不算重叠，两段都保留
        assert merge_chapters([(0, 10, "A")], [(10, 20, "S")]) == [
            (0, 10, "A"), (10, 20, "S"),
        ]

    def test_overlap(self):
        assert merge_chapters([(0, 10, "A")], [(5, 15, "S")]) == [
            (0, 5, "A"), (5, 15, "S"),
        ]

    def test_contain(self):
        # 新段落在旧段中部，旧段被切成两截
        assert merge_chapters([(0, 10, "A")], [(2, 8, "S")]) == [
            (0, 2, "A"), (2, 8, "S"), (8, 10, "A"),
        ]

    def test_skip_contains_chapter(self):
        assert merge_chapters([(5, 8, "A")], [(0, 10, "S")]) == [(0, 10, "S")]

    def test_unsorted_input(self):
        assert merge_chapters([(20, 30, "B"), (0, 10, "A")], []) == [
            (0, 10, "A"), (20, 30, "B"),
        ]

    def test_gap_not_filled_by_merge(self):
        # 空隙补齐是 build_metadata_text 的职责，merge_chapters 不补
        assert merge_chapters([(0, 10, "A"), (20, 30, "B")], []) == [
            (0, 10, "A"), (20, 30, "B"),
        ]

    def test_two_skips_sequential(self):
        assert merge_chapters([(0, 30, "A")], [(10, 20, "S1"), (25, 35, "S2")]) == [
            (0, 10, "A"), (10, 20, "S1"), (20, 25, "A"), (25, 35, "S2"),
        ]


# ---------- build_metadata_text（FFMETADATA1 快照） ----------

class TestBuildMetadataText:
    def test_snapshot_with_gap_and_tail(self):
        chapters = [(10, 20, "第二章"), (0, 5, "第一章")]
        text = build_metadata_text(chapters, total_duration=30)
        expected = (
            ";FFMETADATA1\n"
            "[CHAPTER]\nTIMEBASE=1/1\nSTART=0\nEND=5\ntitle=第一章\n"
            "[CHAPTER]\nTIMEBASE=1/1\nSTART=5\nEND=10\ntitle= \n"
            "[CHAPTER]\nTIMEBASE=1/1\nSTART=10\nEND=20\ntitle=第二章\n"
            "[CHAPTER]\nTIMEBASE=1/1\nSTART=20\nEND=30\ntitle= \n"
        )
        assert text == expected

    def test_no_padding_needed(self):
        text = build_metadata_text([(0, 10, "A")], total_duration=10)
        assert text == ";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1\nSTART=0\nEND=10\ntitle=A\n"

    def test_head_padding(self):
        text = build_metadata_text([(5, 10, "A")], total_duration=10)
        assert text == (
            ";FFMETADATA1\n"
            "[CHAPTER]\nTIMEBASE=1/1\nSTART=0\nEND=5\ntitle= \n"
            "[CHAPTER]\nTIMEBASE=1/1\nSTART=5\nEND=10\ntitle=A\n"
        )


# ---------- ffmpeg 命令拼接与路径解析 ----------

class TestFfmpegCommands:
    def test_merge_cmd(self):
        cmd = postprocess._build_merge_cmd("ffmpeg", Path("v.mp4"), Path("a.m4a"), Path("out.mp4"))
        assert cmd == ["ffmpeg", "-y", "-i", "v.mp4", "-i", "a.m4a", "-c", "copy", "out.mp4"]

    def test_embed_cmd(self):
        cmd = postprocess._build_embed_cmd("ffmpeg", Path("v.mp4"), Path("meta.txt"), Path("out.mp4"))
        assert cmd == ["ffmpeg", "-y", "-i", "v.mp4", "-i", "meta.txt",
                       "-map_metadata", "1", "-c", "copy", "out.mp4"]

    def test_ffmpeg_fallback(self, monkeypatch, tmp_path):
        fake = tmp_path / "ffmpeg.exe"
        fake.write_bytes(b"")
        monkeypatch.setattr(postprocess.shutil, "which", lambda name: None)
        monkeypatch.setattr(postprocess, "_FFMPEG_FALLBACK", str(fake))
        assert postprocess._find_ffmpeg() == str(fake)

    def test_ffmpeg_not_found(self, monkeypatch, tmp_path):
        monkeypatch.setattr(postprocess.shutil, "which", lambda name: None)
        monkeypatch.setattr(postprocess, "_FFMPEG_FALLBACK", str(tmp_path / "missing.exe"))
        with pytest.raises(FileNotFoundError, match="ffmpeg"):
            postprocess._find_ffmpeg()


# ---------- write_nfo ----------

class TestWriteNfo:
    def test_nfo_without_urls(self, tmp_path, caplog):
        meta = {"title": "测试视频", "desc": "简介内容", "duration": 120,
                "bvid": "BV1xx411c7mD"}
        with caplog.at_level(logging.INFO, logger="bili_dl.postprocess"):
            paths = postprocess.write_nfo(meta, tmp_path)
        assert len(paths) == 1
        nfo = paths[0]
        assert nfo.name == "BV1xx411c7mD.nfo"
        content = nfo.read_text(encoding="utf-8")
        assert "<title>测试视频</title>" in content
        assert "<duration>120</duration>" in content
        assert "<plot>简介内容</plot>" in content
        assert "poster" in caplog.text  # 无 URL 跳过时必须有日志说明

    def test_nfo_with_urls(self, tmp_path, monkeypatch):
        meta = {"title": "测试", "pic": "http://example/p.jpg",
                "fanart_url": "http://example/f.jpg"}
        monkeypatch.setattr(postprocess, "_download_bytes", lambda url: b"imgdata")
        paths = postprocess.write_nfo(meta, tmp_path)
        names = sorted(p.name for p in paths)
        assert names == ["fanart.jpg", "poster.jpg", "video.nfo"]
        assert (tmp_path / "poster.jpg").read_bytes() == b"imgdata"
        assert (tmp_path / "fanart.jpg").read_bytes() == b"imgdata"


# ---------- run 总入口（离线路径：无视频流时不触发 ffmpeg） ----------

class TestRun:
    @staticmethod
    def _flags(**kw: bool) -> PostFlags:
        f = PostFlags()
        for k, v in kw.items():
            setattr(f, k, v)
        return f

    def test_media_only_flags(self, tmp_path):
        xml = tmp_path / "src.xml"
        xml.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<i><d p="0,1,25,16777215">hi</d></i>',
            encoding="utf-8",
        )
        srt = tmp_path / "src.srt"
        srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")
        out = tmp_path / "out"

        inp = PostprocessInput(
            video_path=None, audio_path=None,
            chapters=[(0, 5, "a")], skip_segments=[],
            danmaku_xml=xml, subtitle_srt=srt,
            cover_bytes=(b"\x89PNG\r\n", "png"),
            nfo_meta={"title": "t"},
            flags=PostFlags(),
        )
        result = postprocess.run(inp, out)

        assert result["danmaku_xml"] == out / "src.xml"
        assert (out / "src.xml").read_text(encoding="utf-8").startswith("<?xml")
        assert result["danmaku_ass"] == out / "src.ass"
        assert "[Script Info]" in (out / "src.ass").read_text(encoding="utf-8")
        assert result["danmaku_json"] == out / "src.json"
        assert json.loads((out / "src.json").read_text(encoding="utf-8")) == [
            {"id": 0, "progress": 0, "mode": 1, "size": 25,
             "color": 16777215, "content": "hi"}
        ]
        assert result["subtitle"] == out / "src.srt"
        assert (out / "src.srt").exists()
        assert result["cover"] == out / "cover.png"
        assert (out / "cover.png").read_bytes() == b"\x89PNG\r\n"
        assert len(result["nfo"]) == 1 and result["nfo"][0].exists()
        assert result["info_json"] == out / "video.json"
        assert json.loads((out / "video.json").read_text(encoding="utf-8")) == {"title": "t"}

    def test_no_merge_passthrough(self, tmp_path):
        v = tmp_path / "v.mp4"
        v.write_bytes(b"fake")
        inp = PostprocessInput(
            video_path=v, audio_path=None,
            chapters=[], skip_segments=[],
            danmaku_xml=None, subtitle_srt=None,
            cover_bytes=None, nfo_meta=None,
            flags=self._flags(auto_merge=False, embed_chapter=False, embed_skip=False,
                              download_xml_danmaku=False, download_ass_danmaku=False,
                              download_json_danmaku=False, download_subtitle=False,
                              download_cover=False, download_nfo=False,
                              download_json=False),
        )
        result = postprocess.run(inp, tmp_path / "out")
        assert result == {"video": v}
