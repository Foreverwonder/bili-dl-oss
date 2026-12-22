"""config 导入与 argparse 解析测试（TDD，纯解析不发网络请求）。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from bili_dl import cli, config

FAKE_SESSDATA = "test_fake_sessdata_value_1234567890"


# ---- 测试夹具 ----

def _full_exe_config(**overrides: object) -> dict:
    """构造含全部 31 字段的伪造 exe 配置。"""
    cfg: dict = {
        "download_dir": r"D:\B站视频下载",
        "enable_file_logger": True,
        "sessdata": FAKE_SESSDATA,
        "video_quality_priority": ["720P", "1080P"],
        "codec_type_priority": ["AVC", "HEVC"],
        "audio_quality_priority": ["HiRes", "192K"],
        "download_video": True,
        "download_audio": False,
        "auto_merge": True,
        "embed_chapter": False,
        "embed_skip": True,
        "download_xml_danmaku": False,
        "download_ass_danmaku": True,
        "download_json_danmaku": False,
        "download_subtitle": True,
        "download_cover": False,
        "download_nfo": True,
        "download_json": False,
        "dir_fmt": "{collection_title}/{episode_title}",
        "dir_fmt_for_part": "{collection_title}/{episode_title}-P{part_order}",
        "time_fmt": "%Y%m%d",
        "proxy_mode": "Custom",
        "proxy_host": "127.0.0.1",
        "proxy_port": 7890,
        "task_concurrency": 2,
        "task_download_interval_sec": 1,
        "chunk_concurrency": 8,
        "chunk_download_interval_sec": 0,
        "danmaku_config": dict(config.DANMAKU_CONFIG_DEFAULTS, duration=12.0),
        "file_exist_action": "Skip",
        "auto_start_download_task": False,
    }
    cfg.update(overrides)
    return cfg


def _write_json(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


# ---- 字段清单 ----

def test_field_manifest_complete() -> None:
    """设计文档第八节要求：31 个字段，无重名，关键项齐备。"""
    assert len(config.FIELD_NAMES) == 31
    assert len(set(config.FIELD_NAMES)) == 31
    for name in (
        "download_dir", "enable_file_logger", "sessdata", "video_quality_priority",
        "codec_type_priority", "audio_quality_priority", "download_video", "download_audio",
        "auto_merge", "embed_chapter", "embed_skip", "download_xml_danmaku",
        "download_ass_danmaku", "download_json_danmaku", "download_subtitle",
        "download_cover", "download_nfo", "download_json", "dir_fmt", "dir_fmt_for_part",
        "time_fmt", "proxy_mode", "proxy_host", "proxy_port", "task_concurrency",
        "task_download_interval_sec", "chunk_concurrency", "chunk_download_interval_sec",
        "danmaku_config", "file_exist_action", "auto_start_download_task",
    ):
        assert name in config.FIELD_NAMES
    # 弹幕样式 13 项
    assert len(config.DANMAKU_CONFIG_DEFAULTS) == 13


# ---- 首次导入 ----

def test_import_full_31_fields(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    own = tmp_path / "config.json"
    exe = _write_json(tmp_path / "exe" / "config.json", _full_exe_config())
    cfg = config.load_config(config_path=own, exe_config_path=exe)

    # 31 字段不丢、值正确
    assert set(config.FIELD_NAMES) <= set(cfg)
    assert cfg["download_dir"] == r"D:\B站视频下载"
    assert cfg["sessdata"] == FAKE_SESSDATA
    assert cfg["video_quality_priority"] == ["720P", "1080P"]
    assert cfg["danmaku_config"]["duration"] == 12.0
    assert cfg["proxy_mode"] == "Custom"
    assert cfg["file_exist_action"] == "Skip"

    # 导入后落盘自有配置，落盘文件同样包含全部字段
    assert own.exists(), "首次导入后应落盘自有配置"
    saved = json.loads(own.read_text(encoding="utf-8"))
    assert set(config.FIELD_NAMES) <= set(saved)

    # 导入过程不得打印 sessdata
    captured = capsys.readouterr()
    assert FAKE_SESSDATA not in captured.out
    assert FAKE_SESSDATA not in captured.err


def test_missing_fields_filled_with_defaults(tmp_path: Path) -> None:
    """缺字段用合理默认值补齐；danmaku_config 按字段粒度补齐。"""
    own = tmp_path / "config.json"
    partial = {"download_dir": r"E:\dl", "sessdata": FAKE_SESSDATA,
               "danmaku_config": {"width": 1920}}
    exe = _write_json(tmp_path / "exe" / "config.json", partial)
    cfg = config.load_config(config_path=own, exe_config_path=exe)

    assert set(config.FIELD_NAMES) <= set(cfg)
    assert cfg["download_dir"] == r"E:\dl"
    assert cfg["video_quality_priority"] == config.DEFAULTS["video_quality_priority"]
    assert cfg["task_concurrency"] == config.DEFAULTS["task_concurrency"]
    assert cfg["dir_fmt"] == config.DEFAULTS["dir_fmt"]
    assert cfg["danmaku_config"]["width"] == 1920
    assert cfg["danmaku_config"]["height"] == config.DANMAKU_CONFIG_DEFAULTS["height"]


def test_existing_config_not_reimported(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """自有 config.json 已存在时不再从 exe 导入。"""
    own = tmp_path / "config.json"
    _write_json(own, {**config.default_config(),
                      "download_dir": "D:/marker", "sessdata": "own_sessdata_marker"})
    exe = _write_json(tmp_path / "exe" / "config.json", _full_exe_config())

    cfg = config.load_config(config_path=own, exe_config_path=exe)

    assert cfg["download_dir"] == "D:/marker"
    assert cfg["sessdata"] == "own_sessdata_marker"
    out = capsys.readouterr()
    assert FAKE_SESSDATA not in out.out + out.err
    assert "已从 exe 配置导入" not in out.out + out.err


def test_no_config_creates_defaults_with_chinese_hint(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """exe 配置不存在：生成默认配置并给出中文提示（引导开 exe 或 bili-dl login）。"""
    own = tmp_path / "config.json"
    cfg = config.load_config(config_path=own, exe_config_path=tmp_path / "exe" / "config.json")

    assert cfg["sessdata"] == ""
    assert set(config.FIELD_NAMES) <= set(cfg)
    assert own.exists()
    out = capsys.readouterr()
    assert "先打开一次" in out.err
    assert "bili-dl login" in out.err
    assert FAKE_SESSDATA not in out.out + out.err


# ---- 保存与凭证安全 ----

def test_save_load_roundtrip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    own = tmp_path / "config.json"
    cfg = config.default_config()
    cfg["sessdata"] = FAKE_SESSDATA

    config.save_config(cfg, own)
    loaded = config.load_config(config_path=own, exe_config_path=tmp_path / "none.json")

    assert loaded["sessdata"] == FAKE_SESSDATA
    # 凭证只存本地文件，不出现在任何输出
    assert FAKE_SESSDATA in own.read_text(encoding="utf-8")
    out = capsys.readouterr()
    assert FAKE_SESSDATA not in out.out + out.err


def test_config_show_masks_sessdata(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                    monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = config.default_config()
    cfg["sessdata"] = FAKE_SESSDATA
    monkeypatch.setattr(cli, "load_config", lambda: cfg)

    rc = cli.main(["config", "show"])

    assert rc == 0
    out = capsys.readouterr()
    assert FAKE_SESSDATA not in out.out
    assert "已隐藏" in out.out


# ---- argparse 参数解析（纯解析，不触发网络） ----

def test_parse_download_full() -> None:
    parser = cli.build_parser()
    args = parser.parse_args([
        "download", "BV1abc", "https://www.bilibili.com/video/BV1xyz",
        "--quality", "720P", "--codec", "AVC", "--audio-only", "--no-merge",
        "--danmaku", "xml", "--no-subtitle", "--cover", "--nfo",
        "--embed-chapter", "--no-embed-skip",
        "--dir", "D:/out", "--limit", "5M", "--json", "--all",
    ])
    assert args.urls == ["BV1abc", "https://www.bilibili.com/video/BV1xyz"]
    assert args.all is True
    assert args.quality == "720P"
    assert args.codec == "AVC"
    assert args.audio_only is True
    assert args.no_merge is True
    assert args.danmaku == "xml"
    assert args.subtitle is False
    assert args.cover is True
    assert args.nfo is True
    assert args.embed_chapter is True
    assert args.embed_skip is False
    assert args.download_dir == "D:/out"
    assert args.limit == 5 * 1024 * 1024
    assert args.json is True


def test_parse_download_defaults() -> None:
    args = cli.build_parser().parse_args(["download", "BV1abc"])
    assert args.urls == ["BV1abc"]
    assert args.all is False
    assert args.audio_only is False
    assert args.no_merge is False
    assert args.danmaku is None
    assert args.subtitle is None
    assert args.embed_chapter is None
    assert args.embed_skip is None
    assert args.cover is None
    assert args.nfo is None
    assert args.limit is None
    assert args.download_dir is None
    assert args.json is False


def test_parse_limit_units() -> None:
    parse = cli.build_parser().parse_args
    assert parse(["download", "u", "--limit", "500K"]).limit == 500 * 1024
    assert parse(["download", "u", "--limit", "1G"]).limit == 1024**3
    assert parse(["download", "u", "--limit", "1024"]).limit == 1024
    assert parse(["download", "u", "--limit", "2MiB"]).limit == 2 * 1024**2
    with pytest.raises(SystemExit):
        parse(["download", "u", "--limit", "abc"])


def test_parse_resume_variants() -> None:
    parse = cli.build_parser().parse_args
    a = parse(["resume", "--all"])
    assert a.all is True and a.task_id is None
    b = parse(["resume", "task-1"])
    assert b.task_id == "task-1" and b.all is False


def test_parse_other_commands() -> None:
    parse = cli.build_parser().parse_args
    assert parse(["whoami"]).command == "whoami"
    assert parse(["login"]).command == "login"
    assert parse(["info", "BV1abc"]).url == "BV1abc"
    assert parse(["search-user", "42"]).uid == 42
    assert parse(["favs"]).uid is None
    assert parse(["fav", "12345"]).fid == 12345
    assert parse(["watchlater", "3"]).page == 3
    assert parse(["watchlater"]).page == 1
    assert parse(["history", "--keyword", "猫"]).keyword == "猫"
    assert parse(["bangumi-follow", "42"]).uid == 42
    assert parse(["pause", "t1"]).task_id == "t1"
    assert parse(["restart", "t1"]).task_id == "t1"
    assert parse(["delete", "t1"]).task_id == "t1"


def test_parse_config_subcommands() -> None:
    parse = cli.build_parser().parse_args
    a = parse(["config", "set", "task_concurrency", "5"])
    assert a.config_command == "set" and a.key == "task_concurrency" and a.value == "5"
    b = parse(["config", "show"])
    assert b.config_command == "show"
    with pytest.raises(SystemExit):
        parse(["config"])  # config 必须携带子命令


def test_parse_invalid_choices_rejected() -> None:
    parse = cli.build_parser().parse_args
    with pytest.raises(SystemExit):
        parse(["download", "u", "--danmaku", "bogus"])
