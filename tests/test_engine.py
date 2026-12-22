"""engine.download_stream 的单测（全离线）。

用 httpx.MockTransport 模拟支持 Range 的服务器字节流；client 尚未就绪（代理 A 并行开发），
故对 engine.get_content_length / engine.get_media_chunk 打桩，桩内部走 MockTransport 验证 206。
覆盖：分片切分、并发下载、断点续传跳过已完成分片、限速参数、backup 线路切换与全线路耗尽。
"""
from __future__ import annotations

import random

import httpx
import pytest

from bili_dl import engine
from bili_dl.models import MediaStream, StreamProgress

MB = 1024 * 1024


def make_data(size: int, seed: int = 42) -> bytes:
    return random.Random(seed).randbytes(size)


class FakeMediaServer:
    """模拟支持 Range 的媒体服务器；fail_prefixes 命中的 URL 一律返回 502。"""

    def __init__(self, data: bytes, fail_prefixes: tuple[str, ...] = ()) -> None:
        self.data = data
        self.fail_prefixes = fail_prefixes
        self.requests: list[tuple[str, int, int]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            url = str(request.url)
            range_header = request.headers.get("Range", "bytes=0-")
            start_s, _, end_s = range_header.removeprefix("bytes=").partition("-")
            start = int(start_s)
            end = min(int(end_s), len(self.data) - 1) if end_s else len(self.data) - 1
            self.requests.append((url, start, end))  # 记录全部尝试（含失败）
            if any(p in url for p in self.fail_prefixes):
                return httpx.Response(502, text="bad gateway")
            return httpx.Response(
                206,
                headers={"Content-Range": f"bytes {start}-{end}/{len(self.data)}"},
                content=self.data[start:end + 1],
            )

        self.http = httpx.Client(transport=httpx.MockTransport(handler))

    # 以下两个方法与代理 A 的 client 契约签名一致，仅作桩
    def get_content_length(self, url: str) -> int | None:
        return len(self.data)

    def get_media_chunk(self, url: str, start: int, end: int) -> bytes:
        resp = self.http.get(url, headers={"Range": f"bytes={start}-{end}"})
        if resp.status_code != 206:
            raise RuntimeError(f"媒体分片响应非 206：{resp.status_code}")
        return resp.content


@pytest.fixture
def patch_client(monkeypatch: pytest.MonkeyPatch):
    def _patch(server: FakeMediaServer) -> FakeMediaServer:
        monkeypatch.setattr(engine, "get_content_length", server.get_content_length)
        monkeypatch.setattr(engine, "get_media_chunk", server.get_media_chunk)
        monkeypatch.setattr(engine.time, "sleep", lambda _s: None)  # 跳过重试退避，加速测试
        return server

    return _patch


def make_stream(url: str = "mock://primary/v.m4s", backup_urls: list[str] | None = None) -> MediaStream:
    return MediaStream(url=url, backup_urls=backup_urls if backup_urls is not None else [], codec="avc1", quality_id=80)


class TestDownloadFull:
    def test_分片切分与结果正确(self, tmp_path, patch_client) -> None:
        data = make_data(5 * MB)
        server = patch_client(FakeMediaServer(data))
        dest = tmp_path / "out.mp4"
        progress = StreamProgress(stream_kind="video", selected=make_stream())

        out = engine.download_stream(make_stream(), dest, progress)

        assert out == dest
        assert dest.read_bytes() == data
        assert not dest.with_name("out.mp4.part").exists()  # 成功后临时文件转正
        # 2MB 固定分片：5MB → (0, 2M-1), (2M, 4M-1), (4M, 5M-1)，含端偏移
        assert [(s, e) for (_u, s, e) in server.requests] == [
            (0, 2 * MB - 1), (2 * MB, 4 * MB - 1), (4 * MB, 5 * MB - 1),
        ]
        assert progress.total_size == len(data)
        assert progress.completed_chunks == {0, 1, 2}

    def test_总大小取自进度时不再探测(self, tmp_path, patch_client) -> None:
        data = make_data(MB)
        server = patch_client(FakeMediaServer(data))
        dest = tmp_path / "out.mp4"
        progress = StreamProgress(stream_kind="video", selected=make_stream(), total_size=len(data))
        engine.download_stream(make_stream(), dest, progress)
        assert dest.read_bytes() == data

    def test_零字节流(self, tmp_path, patch_client) -> None:
        patch_client(FakeMediaServer(b""))
        dest = tmp_path / "empty.mp4"
        out = engine.download_stream(make_stream(), dest, StreamProgress("video", make_stream()))
        assert out == dest and dest.read_bytes() == b""

    def test_并发1与并发8结果一致(self, tmp_path, patch_client) -> None:
        data = make_data(3 * MB, seed=7)
        for conc in (1, 8):
            server = patch_client(FakeMediaServer(data))
            dest = tmp_path / f"c{conc}" / "out.mp4"
            engine.download_stream(make_stream(), dest, StreamProgress("video", make_stream()),
                                   chunk_concurrency=conc)
            assert dest.read_bytes() == data


class TestResume:
    def test_断点续传跳过已完成分片(self, tmp_path, patch_client) -> None:
        data = make_data(5 * MB)
        server = patch_client(FakeMediaServer(data))
        dest = tmp_path / "out.mp4"
        tmp = dest.with_name("out.mp4.part")
        tmp.write_bytes(data)  # 预置等长临时文件，模拟上次中断后的落盘
        progress = StreamProgress(stream_kind="video", selected=make_stream(),
                                  total_size=len(data), completed_chunks={0, 2})

        engine.download_stream(make_stream(), dest, progress, chunk_concurrency=4)

        assert dest.read_bytes() == data
        # 只补拉了分片 1
        assert {(s, e) for (_u, s, e) in server.requests} == {(MB * 2, MB * 4 - 1)}

    def test_临时文件长度不符时重新预分配(self, tmp_path, patch_client) -> None:
        data = make_data(2 * MB, seed=9)
        patch_client(FakeMediaServer(data))
        dest = tmp_path / "out.mp4"
        dest.with_name("out.mp4.part").write_bytes(b"stale")  # 脏临时文件
        out = engine.download_stream(make_stream(), dest, StreamProgress("video", make_stream()))
        assert out.read_bytes() == data

    def test_进度与文件全丢时报错而非静默(self, tmp_path, patch_client) -> None:
        data = make_data(MB)
        patch_client(FakeMediaServer(data))
        dest = tmp_path / "out.mp4"
        # 进度声称分片已完成，但临时文件与最终文件都不存在 → 必须报错
        progress = StreamProgress("video", make_stream(), total_size=len(data), completed_chunks={0})
        with pytest.raises(RuntimeError, match="数据文件"):
            engine.download_stream(make_stream(), dest, progress)


class TestLimitAndBackup:
    def test_限速参数不炸且结果正确(self, tmp_path, patch_client) -> None:
        data = make_data(MB)
        patch_client(FakeMediaServer(data))
        dest = tmp_path / "out.mp4"
        # 50MB/s 足够大，不会真的慢
        out = engine.download_stream(make_stream(), dest, StreamProgress("video", make_stream()),
                                     limit_bps=50_000_000)
        assert out.read_bytes() == data

    def test_主线路重试耗尽后切换backup(self, tmp_path, patch_client) -> None:
        data = make_data(MB)
        server = patch_client(FakeMediaServer(data, fail_prefixes=("primary",)))
        dest = tmp_path / "out.mp4"
        out = engine.download_stream(
            make_stream(backup_urls=["mock://backup/v.m4s"]), dest,
            StreamProgress("video", make_stream(backup_urls=["mock://backup/v.m4s"])),
        )
        assert out.read_bytes() == data
        primaries = [u for (u, _s, _e) in server.requests if "primary" in u]
        backups = [u for (u, _s, _e) in server.requests if "backup" in u]
        assert len(primaries) == engine.MAX_RETRIES  # 主 URL 恰好重试 3 次后切换
        assert len(backups) >= 1

    def test_backup_urls参数覆盖流自带列表(self, tmp_path, patch_client) -> None:
        data = make_data(MB)
        server = patch_client(FakeMediaServer(data, fail_prefixes=("primary",)))
        dest = tmp_path / "out.mp4"
        engine.download_stream(make_stream(), dest, StreamProgress("video", make_stream()),
                               backup_urls=["mock://param-backup/v.m4s"])
        assert dest.read_bytes() == data
        assert any("param-backup" in u for (u, _s, _e) in server.requests)

    def test_全部线路耗尽报中文错误(self, tmp_path, patch_client) -> None:
        data = make_data(MB)
        server = patch_client(FakeMediaServer(data, fail_prefixes=("mock://",)))
        dest = tmp_path / "out.mp4"
        with pytest.raises(RuntimeError, match="仍失败"):
            engine.download_stream(
                make_stream(backup_urls=["mock://backup/v.m4s"]), dest,
                StreamProgress("video", make_stream(backup_urls=["mock://backup/v.m4s"])),
            )
        # 主 + backup 各重试 3 次
        assert len(server.requests) == engine.MAX_RETRIES * 2

    def test_部分分片失败时不覆盖已完成进度(self, tmp_path, patch_client, monkeypatch) -> None:
        data = make_data(5 * MB)
        server = patch_client(FakeMediaServer(data))
        good_get = server.get_media_chunk

        def flaky_chunk(url: str, start: int, end: int) -> bytes:
            if start >= 4 * MB:  # 最后一个分片持续失败
                raise RuntimeError("模拟网络故障")
            return good_get(url, start, end)

        monkeypatch.setattr(engine, "get_media_chunk", flaky_chunk)
        dest = tmp_path / "out.mp4"
        progress = StreamProgress("video", make_stream())
        with pytest.raises(RuntimeError, match="下载未完成"):
            engine.download_stream(make_stream(), dest, progress)
        # 已完成分片已记录，可用于续传；最终文件不应转正
        assert progress.completed_chunks == {0, 1}
        assert not dest.exists()
