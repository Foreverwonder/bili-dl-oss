"""tasks.save_progress / load_progress / list_tasks 的单测（全离线，tmp_path）。

覆盖：保存落盘、按六元组匹配键命中/未命中、名称与 id 等价匹配、损坏文件跳过、默认目录。
"""
from __future__ import annotations

import json

from bili_dl import tasks
from bili_dl.models import MediaStream, PostFlags, StreamProgress, TaskProgress


def make_progress(task_id: str = "task-1", aid: int = 42, cid: int = 7,
                  episode_type: str = "normal") -> TaskProgress:
    return TaskProgress(
        task_id=task_id, episode_type=episode_type, aid=aid, cid=cid,
        episode_dir="合集A", filename="第1话.mp4",
        video_task=StreamProgress(
            "video",
            MediaStream(url="http://v", backup_urls=["http://vb"], codec="avc1.640032",
                        quality_id=80, bandwidth=99, size_hint=10),
            total_size=100, completed_chunks={0, 1},
        ),
        audio_task=StreamProgress(
            "audio",
            MediaStream(url="http://a", codec="mp4a.40.2", quality_id=30216),
            total_size=50, completed_chunks={0},
        ),
        post_flags=PostFlags(auto_merge=True, embed_chapter=False),
    )


def make_key(**over) -> dict:
    key = {
        "episode_type": "normal", "aid": 42, "cid": 7,
        "video_quality": "1080P", "codec_type": "AVC", "audio_quality": "192K",
    }
    key.update(over)
    return key


class TestSaveLoad:
    def test_保存到指定目录并落盘为json(self, tmp_path) -> None:
        tasks.save_progress(make_progress(), tmp_path)
        path = tmp_path / "task-1.json"
        assert path.exists()
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["task_id"] == "task-1"
        assert payload["match"]["video_quality"] == "1080P"
        assert payload["match"]["codec_type"] == "avc"
        assert payload["match"]["audio_quality"] == "192K"

    def test_保存到默认目录_可由DEFAULT_TASK_DIR覆盖(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setattr(tasks, "DEFAULT_TASK_DIR", tmp_path / "默认")
        tasks.save_progress(make_progress())
        assert (tmp_path / "默认" / "task-1.json").exists()

    def test_按匹配键命中并完整还原(self, tmp_path) -> None:
        tasks.save_progress(make_progress(), tmp_path)
        loaded = tasks.load_progress(tmp_path, make_key())
        assert loaded is not None
        assert loaded.task_id == "task-1"
        assert loaded.episode_dir == "合集A"
        assert loaded.filename == "第1话.mp4"
        assert loaded.video_task is not None
        assert loaded.video_task.completed_chunks == {0, 1}
        assert loaded.video_task.selected.backup_urls == ["http://vb"]
        assert loaded.video_task.selected.quality_id == 80
        assert loaded.audio_task is not None
        assert loaded.audio_task.selected.quality_id == 30216
        assert loaded.post_flags.auto_merge is True
        assert loaded.post_flags.embed_chapter is False

    def test_名称与数字id等价命中(self, tmp_path) -> None:
        tasks.save_progress(make_progress(), tmp_path)
        assert tasks.load_progress(tmp_path, make_key(video_quality=80)) is not None
        assert tasks.load_progress(tmp_path, make_key(codec_type="avc")) is not None
        assert tasks.load_progress(tmp_path, make_key(audio_quality=30216)) is not None

    def test_匹配键未命中返回None(self, tmp_path) -> None:
        tasks.save_progress(make_progress(), tmp_path)
        assert tasks.load_progress(tmp_path, make_key(cid=999)) is None
        assert tasks.load_progress(tmp_path, make_key(video_quality="720P")) is None
        assert tasks.load_progress(tmp_path, make_key(codec_type="hevc")) is None
        assert tasks.load_progress(tmp_path, make_key(episode_type="bangumi")) is None
        assert tasks.load_progress(tmp_path, make_key(audio_quality="64K")) is None

    def test_目录不存在或为空返回None(self, tmp_path) -> None:
        assert tasks.load_progress(tmp_path / "不存在", make_key()) is None
        assert tasks.load_progress(tmp_path, make_key()) is None

    def test_空匹配键视为通配(self, tmp_path) -> None:
        tasks.save_progress(make_progress(), tmp_path)
        assert tasks.load_progress(tmp_path, {}) is not None


class TestListTasks:
    def test_列出全部任务(self, tmp_path) -> None:
        tasks.save_progress(make_progress("task-1", aid=1), tmp_path)
        tasks.save_progress(make_progress("task-2", aid=2), tmp_path)
        got = tasks.list_tasks(tmp_path)
        assert {t.task_id for t in got} == {"task-1", "task-2"}

    def test_损坏的进度文件被跳过不抛异常(self, tmp_path) -> None:
        tasks.save_progress(make_progress(), tmp_path)
        (tmp_path / "broken.json").write_text("{不是json", encoding="utf-8")
        (tmp_path / "备注.txt").write_text("非任务文件", encoding="utf-8")
        got = tasks.list_tasks(tmp_path)
        assert [t.task_id for t in got] == ["task-1"]

    def test_空目录返回空列表(self, tmp_path) -> None:
        assert tasks.list_tasks(tmp_path) == []
