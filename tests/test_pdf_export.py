import re

import pymupdf
from fastapi.testclient import TestClient

from litresearch.workbench.api import create_app
from litresearch.workbench.manuscript import publication_markdown
from litresearch.workbench.pdf_export import report_pdf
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
        "## 证据索引\n\n旧索引\n\n## 结论与展望\n\n综合推断。 [E-long-2]\n\n"
        "## 参考文献\n\n- 测试文献 (2024). https://example.org/paper",
    }
    result = publication_markdown(state)
    assert "第一段。 [证据 1] [证据 2]\n\n第二段。 [证据 E-missing]" in result
    assert "已有研究。 [证据 1]\n\n关键词：测试" in result
    assert result.endswith("- 测试文献 (2024). https://example.org/paper")
    assert "E-long" not in result and "旧索引" not in result
    assert all(text not in result for text in ("第一条原文", "第二条原文", "## 附录", "检索来源"))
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
        assert "原始记录" not in md and "## 证据索引" not in md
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


def test_all_formats_follow_selected_version_and_same_visible_manuscript(tmp_path):
    store = Store(tmp_path)
    original = store.create(Request(topic="原有题名"))
    store.checkpoint(original, {"report": "# 原有题名\n\n## 研究设计\n\n旧版研究内容"}, "write")
    store.status(original, "completed")
    tid = store.create(Request(topic="本版题名", session_id=original))
    abstract = "比较样本。限定条件。检验指标。第四句不能删除。"
    source = (
        "# 本版题名\n\n## 摘要\n\n" + abstract + " [E-a]\n\n关键词：模型的可解释性（限定）\n\n"
        "## 文献比较\n\n| 文献 | 方法 | 数据集 | 实验结果 | 局限 |\n"
        "|---|---|---|---|---|\n| 甲 | 对照实验 | 样本乙 | 提升 3% [E-b] [E-a] | 仅限本组 |\n\n"
        "## 证据索引\n\n仅索引展示的引文\n\n## 结论与展望\n\n限定结论。 [E-b]\n\n"
        "## 参考文献\n\n- 甲 (2024). https://example.org/a\n\n## 致谢\n\n感谢参与者。"
    )
    evidence = [
        {"id": f"E-{k}", "paper_id": "p", "page": i, "quote": "仅索引展示的引文"}
        for i, k in enumerate(("a", "b"), 1)
    ]
    paper = {"id": "p", "title": "甲", "url": "https://example.org/a", "authors": ["不应补写"]}
    store.checkpoint(tid, dict(report=source, papers=[paper], evidence=evidence), "write")
    store.status(tid, "completed")
    with TestClient(create_app(tmp_path)) as client:
        path = f"/api/tasks/{tid}"
        task = client.get(path).raise_for_status().json()

        def export(fmt):
            return client.get(f"{path}/export/{fmt}").raise_for_status()

        md = export("md").text
        assert task["state"]["report"] == export("json").json()["state"]["report"] == md
        assert export("json").json()["state"]["evidence"] == evidence
        assert md == (
            source.replace("## 证据索引\n\n仅索引展示的引文\n\n", "")
            .replace("[E-a]", "[证据 1]")
            .replace("[E-b]", "[证据 2]")
        )
        html = export("html").text
        assert '<article class="report">' + task["report_html"] + "</article>" in html
        assert 'data-evidence="E-b"' in html and html.count("<td>") == 5
        assert "旧版研究内容" in client.get(f"/api/tasks/{original}/export/md").text
        with pymupdf.open(stream=export("pdf").content, filetype="pdf") as pdf:
            text = "".join(p.get_text(clip=pymupdf.Rect(0, 0, 595, 800)) for p in pdf)
            assert [item[1] for item in pdf.get_toc()] == [
                "摘要",
                "文献比较",
                "结论与展望",
                "参考文献",
                "致谢",
            ]
            assert any(p.get_links() for p in pdf)
        for result in (md, html, text):
            clean = re.sub(r"\s+", "", result)
            for item in (
                abstract,
                "模型的可解释性（限定）",
                "对照实验",
                "样本乙",
                "提升3%",
                "仅限本组",
                "感谢参与者",
            ):
                assert item in clean
            assert re.findall(r"\[证据(\d+)\]", clean) == ["1", "2", "1", "2"]
            assert all(
                s not in clean
                for s in ("附录", "仅索引展示的引文", "旧版研究内容", "不应补写", "运行说明")
            )


def test_very_tall_five_column_row_keeps_both_ends():
    cell = "首个字段" + "对照实验。" * 500 + "末尾字段"
    table = "## 比较\n\n| 文献 | 方法 | 数据集 | 结果 | 局限 |\n|---|---|---|---|---|\n"
    data = report_pdf(
        {"topic": "长表格", "state": {"report": table + f"| 甲 | {cell} | 乙 | 丙 | 丁 |"}}
    )
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        assert len(doc) > 1
        text = "".join(page.get_text() for page in doc)
        assert "首个字段" in text and "末尾字段" in text
