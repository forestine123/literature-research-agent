"""调研节点可调用的工具。只将输入与结果摘要写入执行链路。"""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from uuid import uuid4

from ..chat.web_search import search_provider
from ..reading import pdf_digest, read_paper
from ..schemas import Paper, Reading, Request, Settings
from ..sources import ScholarSearch
from ..vectors import VectorIndex


class ResearchTools:
    def __init__(
        self, root: Path, task_id: str, request: Request, settings: Settings, emit, search=None
    ):
        self.root, self.task_id = root, task_id
        self.request, self.settings = request, settings
        self.emit = emit
        self.searcher = search or ScholarSearch(settings)
        self.index: VectorIndex | None = None

    async def call[T](
        self,
        name: str,
        stage: str,
        inputs: dict,
        operation: Callable[[], Awaitable[T]],
        summarize: Callable[[T], dict],
    ) -> T:
        """只保存可公开的工具参数和结果摘要，不记录凭据或原始网络响应。"""
        detail = {"call_id": uuid4().hex, "tool": name, "input": inputs, "status": "running"}
        started = time.monotonic()
        self.emit("tool", stage, f"正在执行 {name}", detail)
        try:
            result = await operation()
            output = summarize(result)
        except BaseException as exc:
            detail.update(
                status="cancelled" if isinstance(exc, asyncio.CancelledError) else "failed",
                elapsed_ms=round((time.monotonic() - started) * 1000),
                output={"error_type": type(exc).__name__},
            )
            self.emit("tool", stage, f"{name} 未完成，查看阶段错误与恢复入口", detail)
            raise
        detail.update(
            status="completed", elapsed_ms=round((time.monotonic() - started) * 1000), output=output
        )
        self.emit("tool", stage, f"{name} 已返回结果，详情见输出摘要", detail)
        return result

    def uploads(self) -> list[Paper]:
        papers = []
        for upload_id in self.request.uploads:
            path = self.root / "uploads" / f"{upload_id}.json"
            meta = json.loads(path.read_text(encoding="utf-8"))
            papers.append(
                Paper(
                    id=upload_id, title=meta["name"], source="upload", local_file=f"{upload_id}.pdf"
                )
            )
        return papers

    async def search(
        self, queries: list[str], *, stage: str = "search"
    ) -> tuple[list[Paper], list[dict]]:
        request = self.request
        return await self.call(
            "学术检索",
            stage,
            {
                "queries": queries,
                "sources": request.sources,
                "years": [request.year_from, request.year_to],
            },
            lambda: self.searcher.search(queries, request),
            lambda value: {"candidates": len(value[0]), "sources": value[1]},
        )

    async def discover(
        self, queries: list[str], *, stage: str = "search"
    ) -> tuple[list[Paper], list[dict]]:
        request = self.request
        if (
            not request.include_online
            or "arxiv" not in request.sources
            or not search_provider(self.settings)
        ):
            return [], []
        query = "site:arxiv.org " + " ".join(queries[:2])[:240]
        return await self.call(
            "联网检索论文",
            stage,
            {"query": query, "source": "arxiv"},
            lambda: self.searcher.discover(query, request),
            lambda value: {"candidates": len(value[0]), "sources": value[1]},
        )

    async def read(self, paper: Paper) -> Reading:
        return await self.call(
            "论文获取与 PDF 解析",
            "read",
            {"paper_id": paper.id, "title": paper.title},
            lambda: read_paper(
                paper,
                self.root / "tasks" / self.task_id / "papers",
                self.root / "uploads",
                self.request.fulltext_required,
            ),
            lambda value: {
                "level": value.level,
                "pages": value.pages,
                "blocks": len(value.blocks),
                "warnings": value.warnings,
            },
        )

    def verify_fulltexts(self, state: dict) -> None:
        """恢复旧任务和归档前都要能从相同 PDF 回查每条引文。"""
        blocks = {}
        for item in state["papers"]:
            paper = Paper.model_validate(item)
            reading = state["readings"].get(paper.id, {})
            path = (
                self.root / "uploads" / paper.local_file
                if paper.local_file
                else self.root / "tasks" / self.task_id / "papers" / f"{paper.id}.pdf"
            )
            if reading.get("level") != "fulltext" or not reading.get("pdf_sha256"):
                raise ValueError(f"《{paper.title}》缺少可核验的 PDF，请追加调研重新获取全文")
            if not path.is_file() or pdf_digest(path) != reading["pdf_sha256"]:
                raise ValueError(f"《{paper.title}》PDF 已丢失或变更，请恢复原件后继续")
            for block in reading["blocks"]:
                blocks[paper.id, block["id"]] = block
        for evidence in state["evidence"]:
            block = blocks.get((evidence["paper_id"], evidence["block_id"]))
            if (
                not block
                or not block["page"]
                or block["page"] != evidence["page"]
                or not evidence["quote"].strip()
                or evidence["quote"] not in block["text"]
            ):
                raise ValueError(f"证据 {evidence['id']} 无法在 PDF 原页定位，已停止生成报告")

    @property
    def vector_mode(self) -> str:
        return "semantic" if self.settings.embedding_provider else "lexical_hash"

    async def _index(self) -> VectorIndex:
        if self.index is None:
            self.index = await asyncio.to_thread(
                VectorIndex, self.root, self.task_id, self.settings
            )
        return self.index

    async def index_blocks(self, reading: Reading) -> None:
        async def add():
            index = await self._index()
            await index.add(reading.paper_id, reading.blocks)

        await self.call(
            "文献片段索引",
            "read",
            {"paper_id": reading.paper_id, "blocks": len(reading.blocks), "mode": self.vector_mode},
            add,
            lambda _: {"indexed_blocks": len(reading.blocks)},
        )

    async def related_blocks(self, paper_id: str, limit: int = 18) -> list[dict]:
        topic = self.request.topic
        query = f"{topic} {self.request.focus} method dataset experiments results limitations"

        async def retrieve():
            index = await self._index()
            return await index.query(query, limit, paper_id=paper_id)

        return await self.call(
            "相关片段检索",
            "read",
            {"paper_id": paper_id, "topic": topic, "limit": limit},
            retrieve,
            lambda hits: {"hits": len(hits), "block_ids": [hit["block_id"] for hit in hits]},
        )
