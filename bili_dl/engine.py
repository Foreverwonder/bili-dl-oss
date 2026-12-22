"""分片并发下载引擎（净室复刻原项目 downloader/ 的行为，含本设计增强项）。

契约见设计文档第六节：
  download_stream(stream, dest, progress, chunk_concurrency=16, limit_bps=None,
                  backup_urls=None) -> Path

实现要点：
- 分片固定 2MB（CHUNK_SIZE），含端字节偏移；
- ThreadPoolExecutor 控制分片并发（默认 16）；
- 每个分片经 client.get_media_chunk 下载（client 由代理 A 提供，206 之外视为失败）；
- 断点续传：progress.completed_chunks 已有分片跳过，从临时文件对应偏移写入；
  临时文件 <dest>.part 等长复用，先按 total_size 预分配；
- 限速：简单令牌桶（容量 1 秒突发）；
- backup_urls 增强：主 URL 重试 3 次耗尽后切换下一线路，全部线路耗尽才报错；
- 完整性校验按设计允许简化：全部分片完成即视为完整。
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bili_dl.models import ChunkPlan, MediaStream, StreamProgress

try:  # 走 runtime 单例（内部按配置懒加载代理 A 的 BiliClient）
    from bili_dl.runtime import get_content_length, get_media_chunk
except ImportError:  # 并行开发期间允许缺失，调用时给出明确报错；测试中会被打桩覆盖
    def get_content_length(url: str) -> int | None:
        raise RuntimeError("bili_dl.client 尚未就绪：get_content_length 不可用（代理 A 未交付或导入失败）")

    def get_media_chunk(url: str, start: int, end: int) -> bytes:
        raise RuntimeError("bili_dl.client 尚未就绪：get_media_chunk 不可用（代理 A 未交付或导入失败）")

CHUNK_SIZE: int = 2 * 1024 * 1024
MAX_RETRIES: int = 3
_BACKOFF_SEC: tuple[float, ...] = (0.5, 1.0, 2.0)  # 指数退避：第 2/3 次重试前等待


class _TokenBucket:
    """简单令牌桶：以 limit_bps 速率补充令牌，容量为 1 秒突发量。"""

    def __init__(self, limit_bps: float) -> None:
        self._limit = max(float(limit_bps), 1.0)
        self._capacity = self._limit
        self._tokens = self._capacity  # 起始满桶
        self._updated = time.monotonic()
        self._lock = threading.Lock()

    def acquire(self, n: int) -> None:
        while True:
            with self._lock:
                now = time.monotonic()
                self._tokens = min(self._capacity, self._tokens + (now - self._updated) * self._limit)
                self._updated = now
                if self._tokens >= n:
                    self._tokens -= n
                    return
                deficit = n - self._tokens
            time.sleep(min(deficit / self._limit, 1.0))


def plan_chunks(total_size: int, chunk_size: int = CHUNK_SIZE) -> list[ChunkPlan]:
    """把 total_size 切成固定大小分片，end 为含端字节偏移。"""
    plans: list[ChunkPlan] = []
    start = 0
    index = 0
    while start < total_size:
        end = min(start + chunk_size, total_size) - 1
        plans.append(ChunkPlan(index=index, start=start, end=end))
        start = end + 1
        index += 1
    return plans


def _download_chunk(plan: ChunkPlan, urls: list[str], limiter: _TokenBucket | None) -> bytes:
    """下载单个分片：每条线路重试 MAX_RETRIES 次，耗尽后切换下一线路。"""
    last_exc: Exception | None = None
    for url in urls:
        for attempt in range(MAX_RETRIES):
            try:
                if limiter is not None:
                    limiter.acquire(plan.end - plan.start + 1)
                return get_media_chunk(url, plan.start, plan.end)
            except Exception as exc:  # noqa: BLE001 - 任何传输错误都按重试策略处理
                last_exc = exc
                if attempt < MAX_RETRIES - 1:
                    time.sleep(_BACKOFF_SEC[attempt])
    raise RuntimeError(
        f"分片 {plan.index}（字节 {plan.start}-{plan.end}）在全部 {len(urls)} 条线路上"
        f"各重试 {MAX_RETRIES} 次后仍失败：{last_exc}"
    ) from last_exc


def download_stream(
    stream: MediaStream,
    dest: Path,
    progress: StreamProgress,
    chunk_concurrency: int = 16,
    limit_bps: int | None = None,
    backup_urls: list[str] | None = None,
) -> Path:
    """并发分片下载一条流到 dest，支持断点续传 / 限速 / backup 线路切换。"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")

    total = progress.total_size
    if total is None:
        total = get_content_length(stream.url)
    if total is None:
        total = stream.size_hint
    if total is None:
        raise RuntimeError(f"无法确定流的总大小（url={stream.url}），下载中止")
    total = int(total)
    progress.total_size = total

    if total <= 0:
        dest.write_bytes(b"")
        return dest

    chunks = plan_chunks(total, CHUNK_SIZE)
    todo = [c for c in chunks if c.index not in progress.completed_chunks]

    if not todo:
        if tmp.exists() and tmp.stat().st_size == total:
            tmp.replace(dest)
            return dest
        if dest.exists():
            return dest  # 上次已成功转正，直接复用
        raise RuntimeError("进度显示分片已全部完成，但本地找不到已下载的数据文件")

    # 临时文件等长复用实现续传；长度不符或不存在则按 total_size 预分配
    if not (tmp.exists() and tmp.stat().st_size == total):
        with open(tmp, "wb") as f:
            f.truncate(total)

    lines = [stream.url]
    lines.extend(backup_urls if backup_urls is not None else stream.backup_urls)

    limiter = _TokenBucket(limit_bps) if limit_bps and limit_bps > 0 else None
    lock = threading.Lock()
    errors: list[str] = []

    def _worker(plan: ChunkPlan) -> None:
        try:
            data = _download_chunk(plan, lines, limiter)
        except Exception as exc:  # noqa: BLE001 - 重试耗尽的任何异常都归入失败集合
            with lock:
                errors.append(str(exc))
            return
        expected = plan.end - plan.start + 1
        if len(data) != expected:
            with lock:
                errors.append(f"分片 {plan.index} 返回字节数不符：期望 {expected}，实际 {len(data)}")
            return
        with lock:
            with open(tmp, "r+b") as f:
                f.seek(plan.start)
                f.write(data)
            progress.completed_chunks.add(plan.index)

    with ThreadPoolExecutor(max_workers=max(1, int(chunk_concurrency))) as pool:
        for _future in pool.map(_worker, todo):
            pass

    if errors:
        raise RuntimeError(
            f"下载未完成：{len(errors)}/{len(chunks)} 个分片失败。{'；'.join(errors[:3])}"
        )

    # 全部分片完成即视为完整（按设计允许的简化版完整性校验）
    tmp.replace(dest)
    return dest


__all__ = ["CHUNK_SIZE", "MAX_RETRIES", "download_stream", "plan_chunks"]
