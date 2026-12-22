"""subtitle-only 命令离线测试：无字幕分支与兜底开关（不联网，全 mock）。"""
import pytest

import bili_dl.cli as cli


@pytest.fixture
def patched(monkeypatch):
    """把 subtitle-only 的外部依赖全部换成离线桩。"""
    calls: dict = {"subtitle_list": 0, "fallback": 0}

    monkeypatch.setattr(cli, "load_config", lambda: {"sessdata": "x", "download_dir": "D:/dl"})
    monkeypatch.setattr(cli, "_require_auth", lambda cfg: True)
    monkeypatch.setattr(cli._search, "parse", lambda t: type("T", (), {"kind": "video", "id": t})())
    monkeypatch.setattr(cli, "_fetch_info", lambda parsed: {"title": "测试视频", "pages": [{"cid": 1}]})
    monkeypatch.setattr(
        cli, "_normalize_episodes",
        lambda parsed, info: [{"episode_type": "normal", "aid": 1, "bvid": "BVx", "cid": 1,
                               "episode_title": info["title"], "part_order": None}],
    )
    monkeypatch.setattr(
        cli, "_call_client",
        lambda name, *a, **kw: calls.__setitem__("subtitle_list", calls["subtitle_list"] + 1) or [],
    )
    monkeypatch.setattr(
        cli, "_fallback_transcribe",
        lambda ep, out_dir, stem, cfg: calls.__setitem__("fallback", calls["fallback"] + 1) or None,
    )
    return calls


def _run(patched, extra_args):
    args = cli.build_parser().parse_args(["subtitle-only", "BVx", "--dir", "D:/out", *extra_args])
    return cli._cmd_subtitle_only(args)


def test_no_subtitle_without_fallback(patched, capsys):
    """无字幕 + 关闭兜底：不算失败，给出可能原因提示。"""
    assert _run(patched, ["--no-fallback-transcribe"]) == cli.EXIT_OK
    assert patched["subtitle_list"] == 1
    assert patched["fallback"] == 0
    assert "无字幕轨道" in capsys.readouterr().err


def test_no_subtitle_with_fallback_env_missing(patched):
    """无字幕 + 兜底开启但桩返回 None（模拟环境缺失）：跳过，不算失败。"""
    assert _run(patched, []) == cli.EXIT_OK
    assert patched["fallback"] == 1


def test_subtitle_present(patched, monkeypatch, tmp_path):
    """有字幕轨道：走抓取路径，srt + 文稿落盘。"""
    track = {"lan": "ai-zh", "subtitle_url": "//x/zh.json", "ai_status": 2}
    body = {"body": [{"from": 0.0, "to": 1.0, "content": "你好"}]}

    def fake_call(name, *a, **kw):
        return [track] if name == "get_subtitle_list" else body

    monkeypatch.setattr(cli, "_call_client", fake_call)
    out_dir = tmp_path / "out"
    assert _run(patched, ["--dir", str(out_dir).replace("\\", "/")]) == cli.EXIT_OK
    assert (out_dir / "测试视频.ai-zh.srt").exists()
    assert (out_dir / "测试视频_文稿.txt").exists()
    assert "你好" in (out_dir / "测试视频_文稿.txt").read_text(encoding="utf-8")
