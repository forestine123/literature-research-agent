"""用测试专用响应替代外部服务，工作台执行真实图与校验流程。"""

import json

import pymupdf
import pytest

from litresearch.workbench.model import ModelClient
from litresearch.workbench.schemas import Paper, Settings
from litresearch.workbench.sources import ScholarSearch
from litresearch.workbench.store import Store


@pytest.fixture
def pdf_server(monkeypatch):
    """模拟下载地址，后续题名校验、PDF 解析、落盘以及引文核验均走真实路径。"""

    async def download(url, destination):
        title = url.rsplit("/", 1)[1]
        with pymupdf.open() as doc:
            doc.new_page().insert_text(
                (32, 48), title + "\nA reproducible passage about evidence retrieval."
            )
            doc.save(str(destination))

    monkeypatch.setattr("litresearch.workbench.reading.download", download)


@pytest.fixture
def research_services(monkeypatch, tmp_path, pdf_server):
    settings = Settings()
    settings.providers["default"].model = "test-model"
    Store(tmp_path).save_settings(settings)

    async def search(self, queries, request):
        papers = [
            Paper(
                id=f"{i:016x}",
                title=f"Evidence retrieval {i}",
                pdf_url=f"https://example.org/Evidence retrieval {i}",
                year=2024,
                source="arxiv",
                abstract=f"材料{i}通过保留论文原文来研究证据定位。",
            )
            for i in range(1, 4)
        ]
        return papers, [{"status": "ok", "source": "arxiv", "count": 3, "query": queries[0]}]

    async def post(self, provider, payload):
        parsed = json.loads(payload)
        schema, data = parsed["schema"]["title"], parsed["data"]
        if schema == "Plan":
            result = {"queries": ["证据定位"], "subtopics": ["方法"]}
        elif schema == "Relevance":
            result = {"relevant": True, "reason": "符合检索条件"}
        elif schema == "Extraction":
            result = {
                "findings": [
                    {
                        "dimension": "方法",
                        "claim": b["text"],
                        "quote": b["text"],
                        "block_id": b["id"],
                    }
                    for b in data["blocks"]
                ]
            }
        elif schema == "EvidenceAudit":
            result = {
                "corrections": [
                    {k: e[k] for k in ("id", "claim", "quote")} for e in data["evidence"]
                ]
            }
        elif schema == "Review":
            result = {"approved": True}
        else:
            ids = [e["id"] for e in data["evidence"]]
            claim = {"text": "可通过保留原文定位证据。", "evidence_ids": ids[:2]}
            result = {
                "Analysis": {"claims": [claim]},
                "Outline": {"sections": [{"title": "方法", "evidence_ids": ids}]},
                "Section": {"paragraphs": [claim]},
                "FrontMatter": {
                    "abstract": claim,
                    "keywords": ["证据", "引文", "方法"],
                    "introduction": [claim],
                    "conclusion": [claim],
                },
            }[schema]
        return json.dumps(result, ensure_ascii=False), (20, 4)

    monkeypatch.setattr(ScholarSearch, "search", search)
    monkeypatch.setattr(ModelClient, "_post", post)
