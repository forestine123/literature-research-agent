import pymupdf
from fastapi.testclient import TestClient

from litresearch.workbench.api import create_app
from litresearch.workbench.pdf_export import publication_markdown, report_pdf
from litresearch.workbench.schemas import Request
from litresearch.workbench.store import Store


def test_publication_citations_preserve_paragraphs_and_provenance():
    state = {
        "papers": [{"id": "p1", "title": "测试文献", "url": "https://example.org/paper"}],
        "evidence": [
            {"id": "E-long-1", "paper_id": "p1", "quote": "第一条原文", "page": 2},
            {"id": "E-long-2", "paper_id": "p1", "quote": "第二条原文", "page": 3},
        ],
        "report": "## 摘要\n\n已有研究。 [E-long-1]\n\n关键词：测试\n\n"
        "## 调研范围与来源\n\n- 检索来源 arxiv：ok\n\n"
        "## 方法\n\n第一段。 [E-long-1] [E-long-2]\n\n第二段。 [E-missing]\n\n"
        "## 证据索引\n\n旧索引\n\n## 结论与展望\n\n综合推断。 [E-long-2]",
    }
    result = publication_markdown(state)
    assert "第一段。 [1]\n\n第二段。 （引用待核验）" in result
    assert "E-long" not in result
    assert "第一条原文" in result and "第二条原文" in result
    assert result.index("## 结论") < result.index("## 参考文献") < result.index("## 附录")
    assert "检索来源" not in result
    assert "[1]" not in result.split("## 文献范围")[0]
    assert "[E-long-1]" in state["report"]
    pdf = report_pdf({"id": "test", "topic": "引用测试", "request": {}, "state": state})
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    assert any(page.get_links() for page in doc)


def test_pdf_export_navigation_and_safe_text(tmp_path):
    store = Store(tmp_path)
    tid = store.create(Request(topic="论文导出测试"))
    with TestClient(create_app(tmp_path)) as client:
        assert client.get(f"/api/tasks/{tid}/export/pdf").status_code == 409
        store.checkpoint(
            tid,
            {
                "report": "# 标题\n\n## 摘要\n\n原文 <script> 不执行。\n\n## 结论\n\n有依据的结论。",
                "papers": [],
                "evidence": [],
            },
            "write",
        )
        store.status(tid, "completed")
        response = client.get(f"/api/tasks/{tid}/export/pdf")
        assert response.status_code == 200
        assert response.content.startswith(b"%PDF")
        assert "attachment" in response.headers["content-disposition"]
        doc = pymupdf.open(stream=response.content, filetype="pdf")
        assert len(doc) >= 1
        assert "摘要" in doc[0].get_text()
        assert len(doc.get_toc()) == 2
        assert all(
            page.rect.width == 595.2755737304688 or 595 < page.rect.width < 596 for page in doc
        )


def test_legacy_run_notes_stay_out_of_article_and_exports(tmp_path):
    store = Store(tmp_path)
    tid = store.create(Request(topic="旧论文导出验证"))
    report = (
        "# 旧论文导出验证\n\n调研初稿，引用与综合判断仍需人工核验。\n\n"
        "## 摘要\n\n比较数据集。\n\n## 调研范围与来源\n\n- 检索来源 arxiv：http_429\n\n"
        "## 方法与局限\n\n单一数据集限制了外推。\n\n## 证据索引\n\n原始记录\n\n"
        "## 结论与展望\n\n保持谨慎。\n\n## 参考文献\n\n文献甲\n\n"
        "## 局限与运行说明\n\n- 模型审查失败\n- 解析通知\n\n## 致谢\n\n保留后续章节。\n"
    ).replace("\n", "\r\n")
    state = dict(
        report=report,
        papers=[],
        evidence=[],
        warnings=["解析通知"],
        diagnostics=[{"source": "arxiv", "status": "http_429"}],
    )
    store.checkpoint(tid, state, "write")
    store.status(tid, "completed")
    with TestClient(create_app(tmp_path)) as client:
        url = f"/api/tasks/{tid}"
        article = client.get(url).raise_for_status().json()["state"]
        exported = client.get(url + "/export/json").raise_for_status().json()["state"]
        assert article == exported and article["warnings"] == ["解析通知"]
        assert article["diagnostics"] == state["diagnostics"]
        md = client.get(url + "/export/md").raise_for_status().text
        assert article["report"] == md
        html = client.get(url + "/export/html").raise_for_status().text
        pdf = client.get(url + "/export/pdf").raise_for_status().content
        with pymupdf.open(stream=pdf, filetype="pdf") as doc:
            text = "".join(page.get_text() for page in doc)
            titles = [entry[1] for entry in doc.get_toc()]
            assert not any("核验说明" in title or "运行说明" in title for title in titles)
        for body in (md, html, text, publication_markdown(state)):
            assert "单一数据集限制了外推" in body and "保留后续章节" in body
            for needle in (
                "局限与运行说明",
                "模型审查失败",
                "解析通知",
                "http_429",
                "调研初稿",
                "阅读覆盖",
            ):
                assert needle not in body
        with store.connect() as db:
            raw = db.execute("select state from tasks where id=?", (tid,)).fetchone()[0]
            assert "局限与运行说明" in raw
