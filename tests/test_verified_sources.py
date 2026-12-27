"""搜索只提供线索。写作和下载必须对应同一份可定位的 PDF。"""

import asyncio
import io
import json
from urllib.parse import unquote
from zipfile import ZipFile

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient

from litresearch.workbench.agent.report import display_report
from litresearch.workbench.api import create_app
from litresearch.workbench.engine import Engine
from litresearch.workbench.model import ModelClient
from litresearch.workbench.reading import read_paper
from litresearch.workbench.schemas import Paper, Reading, Relevance, Request, Settings
from litresearch.workbench.sources import ScholarSearch, arxiv_id, select
from litresearch.workbench.store import Store


def article(index, title="Transformer pruning"):
    return Paper(
        id=f"{index:016x}",
        source="arxiv",
        title=f"{title} {index}",
        year=2024,
        url=f"https://arxiv.org/abs/2402.{index:05d}v1",
        pdf_url=f"https://example.org/{title} {index}",
        abstract="Abstract for screening only.",
    )


def test_mixed_language_ranking_and_arxiv_version_deduplication():
    request = Request(topic="Transformer核心组件的压缩技术", max_papers=2)
    best = article(1)
    renamed = article(2, "Edited title")
    renamed.url = "https://arxiv.org/abs/2402.00001v2"
    distractor = article(3, "Pruning efficiency evaluation")
    ranked = select([distractor, best, renamed], request, ["compression", "efficiency evaluation"])
    assert [p.id for p in ranked] == [best.id, distractor.id]


@pytest.mark.parametrize(
    "url",
    [
        "https://arxiv.org.example.net/abs/2301.01234",
        "https://user@arxiv.org/pdf/2301.01234",
        "http://arxiv.org/abs/../2301.01234",
        "https://example.org/?url=https://arxiv.org/pdf/2301.01234",
        "https://arxiv.org/abs/2301.01234/other",
    ],
)
def test_discovery_ignores_untrusted_urls(url):
    assert not arxiv_id(url)


def configured():
    settings = Settings()
    provider = settings.providers["default"]
    provider.base_url = "https://api.deepseek.com"
    provider.api_key = "test-only"
    return settings


def test_web_search_only_uses_selected_academic_metadata():
    requests = []

    def handle(req):
        requests.append(req.url.host)
        if req.url.host == "api.deepseek.com":
            assert req.headers["Authorization"] == "Bearer test-only"
            assert json.loads(req.content)["count"] == 20
            urls = [
                "https://ar5iv.labs.arxiv.org/html/2401.01234v1#1",
                "https://arxiv.org/pdf/2401.01234.pdf",
                "https://arxiv.org/abs/1001.1234",
                "https://untrusted.org/pdf/1234.56789",
            ]
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"title": "Unverified title", "url": url, "summary": "Fabricated web text"}
                        for url in urls
                    ]
                },
            )
        assert req.url.host == "export.arxiv.org" and "authorization" not in req.headers
        assert req.url.params["id_list"] == "2401.01234,1001.1234"
        rows = [
            f"<entry><id>http://arxiv.org/abs/{key}v2</id><title>Verified title</title>"
            f"<summary>Academic abstract</summary><published>{year}-02-01</published></entry>"
            for key, year in [("2401.01234", 2024), ("1001.1234", 2010), ("2401.00000", 2024)]
        ]
        return httpx.Response(
            200, text='<feed xmlns="http://www.w3.org/2005/Atom">' + "".join(rows) + "</feed>"
        )

    search = ScholarSearch(configured(), transport=httpx.MockTransport(handle))
    request = Request(topic="相关文献", sources=["arxiv"], year_from=2020, year_to=2024)
    papers, notes = asyncio.run(search.discover("Transformer pruning", request))
    assert requests == ["api.deepseek.com", "export.arxiv.org"]
    assert len(papers) == 1 and notes[0]["excluded_by_year"] == 1
    assert papers[0].web_discovered
    assert papers[0].abstract == "Academic abstract" and papers[0].title == "Verified title"
    assert papers[0].pdf_url == "https://arxiv.org/pdf/2401.01234v2"
    assert "test-only" not in str(notes)


@pytest.mark.parametrize("bad_id", [True, False])
def test_website_metadata_if_arxiv_api_limited(monkeypatch, bad_id):
    calls = []

    async def no_wait():
        pass

    def get(req):
        calls.append(req.url.host)
        key = "2402.00010"
        if req.url.host == "api.deepseek.com":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "untrusted",
                            "url": "https://arxiv.org/abs/" + key,
                            "summary": "not a verified abstract",
                        }
                    ]
                },
            )
        assert "authorization" not in req.headers
        if req.url.host == "export.arxiv.org":
            return httpx.Response(429)
        assert str(req.url) == "https://arxiv.org/abs/" + key
        return httpx.Response(
            200,
            text=f"""
            <meta name="citation_title" content="Metadata title" />
            <meta name="citation_author" content="Test Author" />
            <meta name="citation_date" content="2024/02/02" />
            <meta name="citation_pdf_url" content="https://arxiv.org/pdf/{key}" />
            <meta name="citation_arxiv_id" content="{"2402.12345" if bad_id else key}" />
            <meta name="citation_abstract" content="verified abstract" />""",
        )

    search = ScholarSearch(configured(), transport=httpx.MockTransport(get))
    monkeypatch.setattr(search, "pace_arxiv", no_wait)
    papers, notes = asyncio.run(search.discover("topic", Request(topic="官网获取")))
    assert calls == ["api.deepseek.com", "export.arxiv.org", "arxiv.org"]
    assert notes[0]["api_status"] == "http_429" and notes[0]["verification"] == "arXiv 官网"
    if bad_id:
        assert not papers
    else:
        assert (
            len(papers) == 1
            and papers[0].abstract == "verified abstract"
            and papers[0].year == 2024
        )
        assert papers[0].pdf_url == "https://arxiv.org/pdf/2402.00010"


def test_no_web_when_disabled_or_outside_sources():
    def unexpected(_):
        raise AssertionError("不应发送搜索请求")

    settings = configured()
    search = ScholarSearch(settings, transport=httpx.MockTransport(unexpected))
    for req in [
        Request(topic="本地材料", uploads=["local"]),
        Request(topic="限来源", sources=["openalex"]),
    ]:
        assert asyncio.run(search.discover("topic", req)) == ([], [])
    settings.web_search_enabled = False
    assert asyncio.run(search.discover("topic", Request(topic="禁用搜索"))) == ([], [])


def test_search_failure_does_not_leak_key():
    search = ScholarSearch(
        configured(), transport=httpx.MockTransport(lambda _: httpx.Response(429, text="test-only"))
    )
    papers, notes = asyncio.run(search.discover("topic", Request(topic="网络失败")))
    assert not papers and "429" in notes[0]["status"] and "test-only" not in str(notes)


def test_fulltext_mandatory_even_with_abstract_and_legacy_cache(tmp_path):
    p = article(1)
    p.pdf_url = p.url = ""
    old = Reading(paper_id=p.id, level="abstract", blocks=[{"id": "abstract", "text": p.abstract}])
    (tmp_path / f"{p.id}.json").write_text(old.model_dump_json(), encoding="utf-8")
    reading = asyncio.run(read_paper(p, tmp_path, tmp_path))
    assert reading.level == "unavailable" and not reading.blocks
    assert "来源未提供" in reading.warnings[0]
    with pytest.raises(ValueError, match="全文处理暂停"):
        asyncio.run(read_paper(p, tmp_path, tmp_path, True))


def test_mismatched_pdf_not_admitted_and_retry_can_recover(tmp_path, pdf_server):
    p = article(1)
    p.url = ""
    p.pdf_url = "https://example.org/Another paper"
    reading = asyncio.run(read_paper(p, tmp_path, tmp_path))
    assert reading.level == "unavailable" and "标题不匹配" in reading.warnings[0]
    assert not list(tmp_path.glob("*.pdf")) and not list(tmp_path.glob("*.candidate"))
    p.pdf_url = "https://example.org/" + p.title
    reading = asyncio.run(read_paper(p, tmp_path, tmp_path))
    assert reading.level == "fulltext" and reading.pages == 1 and reading.pdf_sha256


@pytest.mark.parametrize("include_abstract", [False, True])
def test_title_or_abstract_only_is_not_a_paper(tmp_path, monkeypatch, include_abstract):
    paper = article(1)

    async def download(url, destination):
        with pymupdf.open() as doc:
            doc.new_page().insert_text(
                (72, 72), paper.title + ("\n" + paper.abstract if include_abstract else "")
            )
            doc.save(str(destination))

    monkeypatch.setattr("litresearch.workbench.reading.download", download)
    result = asyncio.run(read_paper(paper, tmp_path, tmp_path))
    assert result.level == "unavailable" and not result.blocks
    assert not list(tmp_path.glob("*.pdf"))


def test_arxiv_alternate_when_primary_fails(tmp_path, monkeypatch):
    p = article(1)
    urls = []

    async def download(url, destination):
        urls.append(url)
        if len(urls) == 1:
            raise httpx.ConnectTimeout("sensitive url")
        with pymupdf.open() as doc:
            doc.new_page().insert_text(
                (42, 48), p.title + "\nThe tested method preserves exact evidence."
            )
            doc.save(str(destination))

    monkeypatch.setattr("litresearch.workbench.reading.download", download)
    reading = asyncio.run(read_paper(p, tmp_path, tmp_path, True))
    assert urls == [p.pdf_url, "https://arxiv.org/pdf/2402.00001"]
    assert reading.level == "fulltext" and not reading.warnings


def test_graph_replaces_rejected_and_missing_pdfs_and_exports_only_verified(
    tmp_path, research_services, monkeypatch
):
    store = Store(tmp_path)
    cfg = store.settings()
    cfg.providers["default"].base_url = "https://api.deepseek.com"
    cfg.providers["default"].api_key = "test-only"
    store.save_settings(cfg)
    rejected, missing, valid, extra = [article(i) for i in range(1, 5)]
    missing.pdf_url = missing.url = ""
    discoveries = []

    async def search(self, queries, request):
        return [rejected, missing, valid], []

    async def discover(self, query, request):
        discoveries.append(query)
        return [rejected, extra], [
            {"source": "DeepSeek → arXiv", "status": "ok", "count": 2, "query": query}
        ]

    original = ModelClient.json

    async def screen(self, stage, instruction, data, schema, validator=None):
        if schema == Relevance and data["paper"]["id"] == rejected.id:
            return Relevance(relevant=False, reason="模型压缩与图像压缩的研究对象不同")
        return await original(self, stage, instruction, data, schema, validator)

    monkeypatch.setattr(ScholarSearch, "search", search)
    monkeypatch.setattr(ScholarSearch, "discover", discover)
    monkeypatch.setattr(ModelClient, "json", screen)

    with TestClient(create_app(tmp_path)) as client:
        task = (
            client.post("/api/tasks", json={"topic": "模型压缩", "max_papers": 2})
            .raise_for_status()
            .json()
        )
        path = f"/api/tasks/{task['id']}"
        assert "event: done" in client.get(path + "/events").text
        current = client.get(path).json()
        assert current["status"] == "completed", current["error"]
        state = current["state"]
        assert len(discoveries) == 1
        assert [p["kind"] for p in state["skipped_papers"]] == ["excluded", "unavailable"]
        assert set(state["readings"]) == {valid.id, extra.id}
        assert all(e["page"] == 1 and e["block_id"] == "p1-b1" for e in state["evidence"])
        assert all(p.title not in state["report"] for p in (missing, rejected))
        assert "0/0" not in state["report"] and "unavailable" not in state["report"]
        assert client.get(path + f"/papers/{rejected.id}/pdf").status_code == 404
        pdf = path + f"/papers/{valid.id}/pdf"
        assert client.get(pdf).headers["content-disposition"].startswith("inline")
        assert (
            client.get(pdf + "?download=true")
            .headers["content-disposition"]
            .startswith("attachment")
        )
        archive = client.get(path + "/export/sources").raise_for_status()
        assert unquote(archive.headers["Content-Disposition"]).endswith("模型压缩-参考文献.zip")
        with ZipFile(io.BytesIO(archive.content)) as batch:
            assert len(batch.namelist()) == 2
            for name in batch.namelist():
                with pymupdf.open(stream=batch.read(name), filetype="pdf") as doc:
                    assert len(doc) == 1 and "Transformer pruning" in doc[0].get_text()
        engine = Engine(store, task["id"])
        engine.tools.verify_fulltexts(state)
        state["evidence"][0]["page"] = 2
        with pytest.raises(ValueError, match="原页定位"):
            engine.tools.verify_fulltexts(state)
        (engine.folder / "papers" / f"{valid.id}.pdf").write_bytes(b"%PDF-wrong")
        assert (
            client.get(pdf).status_code == 409
            and client.get(path + "/export/sources").status_code == 409
        )
        with pytest.raises(ValueError, match="丢失或变更"):
            engine.tools.verify_fulltexts(state)


def test_no_abstract_report_when_all_candidates_fail(tmp_path, research_services, monkeypatch):
    async def search(self, queries, request):
        papers = [article(i) for i in range(12)]
        for paper in papers:
            paper.url = paper.pdf_url = ""
        return papers, []

    monkeypatch.setattr(ScholarSearch, "search", search)
    store = Store(tmp_path)
    tid = store.create(Request(topic="全文不可用", max_papers=1))
    assert store.claim(tid)
    asyncio.run(Engine(store, tid).run())
    current = store.get(tid)
    assert current["status"] == "failed" and not current["state"].get("report")
    assert len(current["state"]["skipped_papers"]) == 3
    assert not current["state"]["evidence"] and not current["state"]["papers"]

    async def recovered(self, queries, request):
        return [article(1)], []

    monkeypatch.setattr(ScholarSearch, "search", recovered)
    assert store.claim(tid)
    asyncio.run(Engine(store, tid).run())
    task = store.get(tid)
    assert task["status"] == "completed", task["error"]
    assert (
        task["state"]["round"] == 1
        and task["state"]["readings"][article(1).id]["level"] == "fulltext"
    )
    assert task["state"]["usage"]["read"]["calls"] > current["state"]["usage"]["read"]["calls"]


def test_legacy_report_removes_only_the_generated_coverage_table():
    row = "| 旧论文 | 2024 | unavailable | 0/0 |"
    text = (
        "## 文献比较\n\n| 文献 | 年份 | 阅读层级 | 已分析块/全部块 |\n|---|---|---|---|\n"
        + row
        + "\n\n正文\n"
        + row
    )
    state = {
        "report": text,
        "papers": [{"id": "p", "title": "旧论文", "year": 2024}],
        "readings": {"p": {"level": "unavailable", "warnings": ["摘要筛选不相关"]}},
    }
    report = display_report(state)
    assert "阅读层级" not in report and report.count(row) == 1 and report.endswith(row)
    assert "正文" in report and state["readings"]["p"]["level"] == "unavailable"
    assert state["report"] == text
