"""大文件跨越旧上限、坏响应清理及阅读阶段原地恢复。"""

import asyncio
from collections import Counter

import httpx
import pytest

from litresearch.workbench import reading
from litresearch.workbench.engine import Engine
from litresearch.workbench.schemas import STAGES, Request
from litresearch.workbench.store import Store


class PdfStream(httpx.AsyncByteStream):
    def __init__(self, chunks, cancel=False):
        self.chunks = chunks
        self.cancel = cancel

    async def __aiter__(self):
        chunk = b"%PDF-" + b"x" * (reading.DOWNLOAD_CHUNK_BYTES - 5)
        for _ in range(self.chunks):
            yield chunk
        if self.cancel:
            raise asyncio.CancelledError


def test_online_download_exceeds_local_upload_limit(tmp_path):
    target = tmp_path / "large.candidate"
    size = 31 * 1024 * 1024
    assert reading.MAX_UPLOAD_BYTES < size < reading.MAX_DOWNLOAD_BYTES
    response = httpx.Response(
        200,
        headers={"content-length": str(size)},
        stream=PdfStream(size // reading.DOWNLOAD_CHUNK_BYTES),
    )
    asyncio.run(reading.stream_pdf(response, target))
    assert target.stat().st_size == size
    assert not target.with_suffix(".part").exists()


@pytest.mark.parametrize("case", ["length", "stream", "short", "partial", "html", "cancel"])
def test_invalid_or_cancelled_stream_keeps_previous_file(tmp_path, monkeypatch, case):
    path = tmp_path / "paper.pdf"
    path.write_bytes(b"previous")
    monkeypatch.setattr(reading, "MAX_DOWNLOAD_BYTES", reading.DOWNLOAD_CHUNK_BYTES)
    opts = {
        "length": {"headers": {"content-length": "200000"}, "stream": PdfStream(1)},
        "stream": {"stream": PdfStream(2)},
        "short": {"headers": {"content-length": "200"}, "content": b"%PDF-short"},
        "partial": {"stream": PdfStream(1)},
        "html": {"content": b"<html>no access</html>"},
        "cancel": {"stream": PdfStream(1, cancel=True)},
    }[case]
    response = httpx.Response(206 if case == "partial" else 200, **opts)
    with pytest.raises(asyncio.CancelledError if case == "cancel" else ValueError):
        asyncio.run(reading.stream_pdf(response, path))
    assert path.read_bytes() == b"previous"
    assert not path.with_suffix(".part").exists()


@pytest.mark.parametrize("legacy", [False, True])
def test_required_pdf_pauses_then_resumes_without_rescreening(
    tmp_path, research_services, monkeypatch, legacy
):
    download = reading.download
    calls = []

    async def interrupted(url, destination):
        calls.append(url)
        if len(calls) == 2:
            raise ValueError("来源暂不可用")
        await download(url, destination)

    monkeypatch.setattr(reading, "download", interrupted)
    store = Store(tmp_path)
    tid = store.create(Request(topic="核验全文恢复", fulltext_required=True, max_papers=3))
    assert store.claim(tid)
    asyncio.run(Engine(store, tid).run())
    task = store.get(tid)
    state = task["state"]
    assert task["status"] == "paused" and "来源暂不可用" in task["error"]
    assert state["done"] == ["search"] and len(state["screenings"]) == 2
    assert len(state["readings"]) == 1 and not state.get("report")
    if legacy:
        state.pop("screenings")
        store.checkpoint(tid, state, "read")
    assert store.claim(tid)
    asyncio.run(Engine(store, tid).run())
    task = store.get(tid)
    assert task["status"] == "completed", task["error"]
    assert task["state"]["done"] == list(STAGES)
    assert len(calls) == 4 and calls[1] == calls[2] and calls.count(calls[0]) == 1
    events = store.events(tid)
    assert [e["stage"] for e in events if e["kind"] == "stage"] == ["search", "read", *STAGES[1:]]
    decisions = Counter(e["detail"]["paper_id"] for e in events if e["kind"] == "relevance")
    assert len(decisions) == 3 and set(decisions.values()) == {1}
